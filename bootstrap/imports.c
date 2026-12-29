/* Explicit native imports. C owns the target calling convention, including
 * arguments in registers, indirect aggregate returns and narrow extensions.
 * The bridge sees C100 frame cells only in the generated trusted shim. */
#include "imports.h"
#include <string.h>

static const char *scalar_c(Type *t) {
    if (t->kind==TY_VOID) return "void";
    if (t->kind==TY_BOOL) return "_Bool";
    if (t->kind==TY_FLOAT) return t->bits==32 ? "float" : "double";
    if (t->kind!=TY_INT) return NULL;
    if (!strcmp(t->name,"usize")) return "size_t";
    if (!strcmp(t->name,"isize")) return "ptrdiff_t";
    switch (t->bits) {
    case 8: return t->is_signed ? "int8_t" : "uint8_t";
    case 16: return t->is_signed ? "int16_t" : "uint16_t";
    case 32: return t->is_signed ? "int32_t" : "uint32_t";
    case 64: return t->is_signed ? "int64_t" : "uint64_t";
    default: return NULL;
    }
}

static bool identifier(const char *name) {
    if (!name || !*name || strlen(name)>127) return false;
    return strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")==strlen(name);
}

static bool abi(Type *t, Module *root, bool result) {
    if (scalar_c(t)) return result || t->kind!=TY_VOID;
    if (t->kind==TY_SLICE)
        return !result && t->elem->kind!=TY_SLICE && t->elem->kind!=TY_VOID &&
               abi(t->elem,root,true);
    if (t->kind!=TY_STRUCT || !(t->decl->flags&F_PUB) || node_module(t->decl)!=root || !identifier(t->decl->name) ||
        !node_extra(t->decl)->params) return false;
    unsigned count=0;
    for (Node *p=node_extra(t->decl)->params;p;p=p->next)
        if (++count>64 || !identifier(p->name) || !scalar_c(p->type) ||
            p->type->kind==TY_VOID) return false;
    return true;
}

bool validate_imports(Context *c, const Options *o) {
    if (!c->has_c_imports && !o->c_imports) return true;
    unsigned count=0, records=0;
    Type *seen[64];
    Module *root=c->modules;
    for (Node *n=root->decls;n;n=n->next) {
        if (!(n->flags & F_C_IMPORT)) continue;
        if ((!o->inspect_c && !o->c_imports) || o->core) {
            diagnose(c,n->span,"E0600","C imports require build --c-imports ADAPTER.c");
            return false;
        }
        if (++count>64 || !identifier(n->name) || !abi(n->type->elem,root,true)) {
            diagnose(c,n->span,"E0400","Unsupported C import name, count or return type");
            return false;
        }
        unsigned params=0;
        for (Node *p=node_extra(n)->params;p;p=p->next) {
            if (++params>32 || !abi(p->type,root,false)) {
                diagnose(c,p->span,"E0400","Unsupported C import parameter or argument count");
                return false;
            }
        }
        for (Node *p=n; p; p=(p==n ? node_extra(n)->params : p->next)) {
            Type *t=p==n ? n->type->elem : p->type;
            if (t->kind==TY_SLICE) t=t->elem;
            if (t->kind!=TY_STRUCT) continue;
            unsigned k=0;
            while (k<records && t!=seen[k]) ++k;
            if (k<records) continue;
            if (records==64) {
                diagnose(c,p->span,"E0400","C imports support at most 64 records");
                return false;
            }
            seen[records++]=t;
        }
    }
    if (o->c_imports && !count) {
        diagnose(c,(Span){root->source,0,0},"E0600","No #extern_c declarations for this adapter");
        return false;
    }
    return true;
}

static void typename_c(FILE *out,Type *t) {
    if (t->kind==TY_STRUCT) fprintf(out,"struct c100_record_%s",t->decl->name);
    else fputs(scalar_c(t),out);
}

static void layout(FILE *out,Type *t) {
    if (t->kind!=TY_STRUCT) return;
    const char *name=t->decl->name;
    fprintf(out,"#ifndef C100_RECORD_%s_DEFINED\n#define C100_RECORD_%s_DEFINED\n",name,name);
    fprintf(out,"typedef struct c100_record_%s {\n",name);
    for (Node *p=node_extra(t->decl)->params;p;p=p->next)
        fprintf(out,"    %s field_%s;\n",scalar_c(p->type),p->name);
    unsigned fields=0;
    for (Node *p=node_extra(t->decl)->params;p;p=p->next) ++fields;
    fprintf(out,"} c100_record_%s;\n#define C100_RECORD_%s_FIELD_COUNT %u\n#endif\n"
                "_Static_assert(C100_RECORD_%s_FIELD_COUNT == %u,\"C100 field count\");\n",
                name,name,fields,name,fields);
    unsigned offset=0, align=1;
    for (Node *p=node_extra(t->decl)->params;p;p=p->next) {
        unsigned width=p->type->kind==TY_BOOL ? 1 : p->type->bits/8;
        if (width>align) align=width;
        offset=(offset+width-1)/width*width;
        fprintf(out,"_Static_assert(offsetof(struct c100_record_%s,field_%s)==%u,"
                    "\"C100 field layout\");\n",name,p->name,offset);
        fprintf(out,"_Static_assert(_Generic(&((c100_record_%s*)0)->field_%s,"
                    "%s*:1,default:0),\"C100 field type\");\n",name,p->name,scalar_c(p->type));
        offset+=width;
    }
    fprintf(out,"_Static_assert(sizeof(struct c100_record_%s)==%u && "
                "_Alignof(struct c100_record_%s)==%u,\"C100 record layout\");\n",
                name,(offset+align-1)/align*align,name,align);
}

static void prototype(FILE *out,Node *fn) {
    typename_c(out,fn->type->elem);
    fprintf(out," c100_import_%s(",fn->name);
    if (!node_extra(fn)->params) fputs("void",out);
    unsigned i=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next,++i) {
        if (i) fputs(", ",out);
        if (p->type->kind==TY_SLICE) {
            if (!(p->type->flags&F_MUT)) fputs("const ",out);
            typename_c(out,p->type->elem);
            fprintf(out," *a%u, size_t n%u",i,i);
        } else {
            typename_c(out,p->type);
            fprintf(out," a%u",i);
        }
    }
    fputs(");\n",out);
}

/* All frame values are little-endian words on this target. Transfer
 * fields individually so ABI padding never becomes C100 data. */
static void transfer(FILE *out,Type *t,unsigned first,unsigned arg,bool result) {
    Node *field=t->kind==TY_STRUCT ? node_extra(t->decl)->params : NULL;
    do {
        char value[160];
        snprintf(value,sizeof value,"v%u%s%s",arg,field?".field_":"",field?field->name:"");
        if (result)
            fprintf(out,"    out[%u]=0; memcpy(&out[%u],&%s,sizeof %s);\n",first,first,value,value);
        else
            fprintf(out,"    memcpy(&%s,&words[%u],sizeof %s);\n",value,first,value);
        ++first;
        if (field) field=field->next;
    } while (field);
}

static void view_copy(FILE *out,Type *elem,unsigned i,bool back) {
    unsigned width=storage_cells(elem);
    fprintf(out,"    for(size_t j=0;j<n%u;++j) {\n"
                "        uint64_t *cells=src%u+j*%u;\n",i,i,width);
    if (!back) {
        fputs("        ",out);
        typename_c(out,elem);
        fputs(" value={0};\n",out);
    }
    Node *field=elem->kind==TY_STRUCT ? node_extra(elem->decl)->params : NULL;
    unsigned j=0;
    do {
        char suffix[160];
        snprintf(suffix,sizeof suffix,"%s%s",field?".field_":"",field?field->name:"");
        if (back)
            fprintf(out,"        cells[%u]=0; memcpy(&cells[%u],&v%u[j]%s,sizeof v%u[j]%s);\n",
                    j,j,i,suffix,i,suffix);
        else
            fprintf(out,"        memcpy(&value%s,&cells[%u],sizeof value%s);\n",suffix,j,suffix);
        ++j;
        if (field) field=field->next;
    } while (field);
    if (!back) fprintf(out,"        v%u[j]=value;\n",i);
    fputs("    }\n",out);
}

static void shim(FILE *out,Node *fn) {
    fprintf(out,"int c100_shim_%s(uint64_t *out,const uint64_t *words) {\n"
                "    (void)out; (void)words;\n",fn->name);
    unsigned i=0, at=1, views=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next,++i) {
        Type *t=p->type;
        if (t->kind==TY_SLICE) {
            unsigned width=storage_cells(t->elem);
            if (!views++) fputs("    size_t total=0;\n",out);
            fprintf(out,"    size_t n%u=words[%u];\n"
                        "    if(n%u>(1048576-total)/%u) return %u;\n"
                        "    total+=n%u*%u;\n"
                        "    uint64_t *src%u=(uint64_t *)(uintptr_t)words[%u];\n    ",
                        i,at+1,i,width,ALLOCATION,i,width,i,at);
            typename_c(out,t->elem);
            fprintf(out," *v%u=NULL;\n",i);
        } else {
            fputs("    ",out);
            typename_c(out,t);
            fprintf(out," v%u={0};\n",i);
            transfer(out,t,at,i,false);
        }
        at+=storage_cells(t);
    }
    if (views) {
        fprintf(out,"    int status=%u;\n",ALLOCATION);
        i=0;
        for (Node *p=node_extra(fn)->params;p;p=p->next,++i) if (p->type->kind==TY_SLICE) {
            fprintf(out,"    v%u=calloc(n%u ? n%u : 1,sizeof *v%u);\n"
                        "    if(!v%u) goto cleanup;\n",i,i,i,i,i);
            view_copy(out,p->type->elem,i,false);
        }
    }
    Type *result=fn->type->elem;
    fputs("    ",out);
    if (result->kind!=TY_VOID) {
        typename_c(out,result);
        fputs(" v32=",out);
    }
    fprintf(out,"c100_import_%s(",fn->name);
    i=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next,++i) {
        if (i) fputs(",",out);
        fprintf(out,"v%u",i);
        if (p->type->kind==TY_SLICE) fprintf(out,",n%u",i);
    }
    fputs(");\n",out);
    if (result->kind!=TY_VOID) transfer(out,result,0,32,true);
    if (views) {
        i=0;
        for (Node *p=node_extra(fn)->params;p;p=p->next,++i)
            if (p->type->kind==TY_SLICE && (p->type->flags&F_MUT))
                view_copy(out,p->type->elem,i,true);
        fputs("    status=0;\ncleanup:\n",out);
        i=0;
        for (Node *p=node_extra(fn)->params;p;p=p->next,++i)
            if (p->type->kind==TY_SLICE) fprintf(out,"    free(v%u);\n",i);
        fputs("    return status;\n}\n",out);
    } else fputs("    return 0;\n}\n",out);
}

bool emit_imports(Context *c,FILE *out,bool body) {
    fputs("/* Generated C100 C imports for Linux x86-64. Borrowed views expire on return. */\n"
          "#include <stdint.h>\n#include <stddef.h>\n"
          "_Static_assert(sizeof(size_t)==8 && sizeof(void *)==8 && sizeof(_Bool)==1 && "
          "sizeof(float)==4 && sizeof(double)==8,\"C100 ABI\");\n",out);
    Type *seen[64];
    unsigned count=0;
    for (Node *n=c->modules->decls;n;n=n->next) if (n->flags & F_C_IMPORT) {
        for (Node *p=n; p; p=(p==n ? node_extra(n)->params : p->next)) {
            Type *t=p==n ? n->type->elem : p->type;
            if (t->kind==TY_SLICE) t=t->elem;
            if (t->kind!=TY_STRUCT) continue;
            unsigned k=0;
            while (k<count && seen[k]!=t) ++k;
            if (k==count) {
                if (count==64) return false;
                layout(out,t);
                seen[count++]=t;
            }
        }
        prototype(out,n);
    }
    if (body) {
        fputs("#include <string.h>\n#include <stdlib.h>\n",out);
        for (Node *n=c->modules->decls;n;n=n->next)
            if (n->flags & F_C_IMPORT) shim(out,n);
    }
    return !ferror(out) && !fflush(out);
}
