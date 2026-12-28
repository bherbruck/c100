/* Hosted C exports. The C compiler owns the platform calling convention.
 * Keep the internal LLVM slots and runtime local to this shared object. */
#define _GNU_SOURCE
#include "interop.h"
#include "numerical.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_ARGS = 64, MAX_NAME = 128, MAX_RECORDS = 64, MAX_FIELDS = 64, MAX_SYMBOL = 8192 };

typedef struct {
    const char *name, *c_type;
    char code;
    unsigned size, align, cells;
    Node *record;
} Shape;

static const Shape *scalar_type(const Type *t) {
#define SCALAR(T,C,K,N) {#T,#C,K,N,N,1,NULL}
    static const Shape types[] = {
        SCALAR(void,void,'v',0), SCALAR(bool,bool,'b',1),
        SCALAR(i8,int8_t,'a',1), SCALAR(u8,uint8_t,'A',1),
        SCALAR(i16,int16_t,'h',2), SCALAR(u16,uint16_t,'H',2),
        SCALAR(i32,int32_t,'i',4), SCALAR(u32,uint32_t,'I',4),
        SCALAR(i64,int64_t,'l',8), SCALAR(u64,uint64_t,'L',8),
        SCALAR(isize,ptrdiff_t,'z',8), SCALAR(usize,size_t,'Z',8),
        SCALAR(f32,float,'f',4), SCALAR(f64,double,'d',8)
    };
#undef SCALAR
    if (t->kind!=TY_BOOL && t->kind!=TY_VOID && t->kind!=TY_INT && t->kind!=TY_FLOAT)
        return NULL;
    for (unsigned i=0; i<sizeof types/sizeof *types; ++i)
        if (!strcmp(t->name,types[i].name)) return &types[i];
    return NULL;
}

typedef struct {
    const Shape *type;
    unsigned slot;
    bool view, mut;
} Parameter;

typedef struct {
    Function *fn;
    unsigned argc, views;
    const Shape *result;
    Parameter args[MAX_ARGS];
    char *symbol;
} Export;

typedef struct {
    char *module;
    unsigned count, records;
    Shape layouts[MAX_RECORDS];
    Export items[C_API_EXPORTS];
} Interface;

/* No source name enters a C file or a linker script without this check.
 * Module encoding reserves '_' as the unique module/function separator. */
static bool name_ok(const char *s, bool module) {
    if (!s || !*s || strlen(s)>MAX_NAME) return false;
    for (; *s; ++s)
        if (!((*s>='a' && *s<='z') || (*s>='A' && *s<='Z') ||
              (*s>='0' && *s<='9') || *s=='_' || (module && *s=='.'))) return false;
    return true;
}

static unsigned aligned(unsigned offset, unsigned align) {
    return (offset+align-1) & ~(align-1);
}

/* Flat scalar records have one private cell per field. The public record
 * follows the natural LP64 C layout, checked in both translation units. */
static const Shape *shape(Context *c, Interface *api, Type *t) {
    if (t->kind!=TY_STRUCT) return scalar_type(t);
    Node *n=t->decl;
    if (!n || n->module!=c->modules || !(n->flags & F_PUB) ||
        !n->params || !name_ok(n->name,false)) return NULL;
    for (unsigned i=0; i<api->records; ++i)
        if (api->layouts[i].record==n) return &api->layouts[i];
    if (api->records==MAX_RECORDS) return NULL;
    Shape *s=&api->layouts[api->records++];
    char *name=arena_alloc(c,sizeof "c100_record_"+strlen(n->name));
    sprintf(name,"c100_record_%s",n->name);
    *s=(Shape){n->name,name,'R',0,1,0,n};
    for (Node *f=n->params; f; f=f->next) {
        const Shape *field=scalar_type(f->type);
        if (!field || !field->size || !name_ok(f->name,false) ||
            s->cells==MAX_FIELDS || f->index!=s->cells) return NULL;
        if (field->align>s->align) s->align=field->align;
        s->size=aligned(s->size,field->align)+field->size;
        ++s->cells;
    }
    s->size=aligned(s->size,s->align);
    return s->cells==storage_cells(t) ? s : NULL;
}

static bool append(char *symbol, size_t *length, const char *fmt, ...) {
    va_list args;
    va_start(args,fmt);
    int n=vsnprintf(symbol+*length,MAX_SYMBOL-*length,fmt,args);
    va_end(args);
    if (n<0 || (size_t)n>=MAX_SYMBOL-*length) return false;
    *length+=(size_t)n;
    return true;
}

static bool encode(char *symbol, size_t *length, const Shape *s) {
    if (!s->record) return append(symbol,length,"%c",s->code);
    if (!append(symbol,length,"R%zu_%s%u_",strlen(s->name),s->name,s->cells)) return false;
    for (Node *f=s->record->params; f; f=f->next)
        if (!append(symbol,length,"%c%zu_%s",scalar_type(f->type)->code,
                    strlen(f->name),f->name)) return false;
    return true;
}

/* Preserve existing scalar symbols. In the extended ABI, names are
 * length-prefixed and every record carries its ordered field signature. */
static bool signature(Context *c, Interface *api, Export *e) {
    const char *name=e->fn->decl->name;
    bool extended=e->views || e->result->record;
    for (unsigned i=0; i<e->argc; ++i)
        if (e->args[i].type->record) extended=true;
    char symbol[MAX_SYMBOL];
    size_t len=0;
    if (extended) {
        if (!append(symbol,&len,"c100abi2_%s_%zu_%s_",api->module,strlen(name),name)) return false;
    } else if (!append(symbol,&len,"c100abi1_%s_%s_",api->module,name)) return false;
    if (!encode(symbol,&len,e->result)) return false;
    for (unsigned i=0; i<e->argc; ++i) {
        Parameter a=e->args[i];
        if (a.view && !append(symbol,&len,"%c",a.mut ? 'M' : 'S')) return false;
        if (!encode(symbol,&len,a.type)) return false;
    }
    e->symbol=arena_str(c,symbol);
    return true;
}

static bool add_export(Context *c, Interface *api, Node *n) {
    if (api->count == C_API_EXPORTS || !name_ok(n->name,false)) {
        diagnose(c,n->span,"E0400","C API limit exceeded (64 functions, 128 bytes per name)");
        return false;
    }
    Export *e=&api->items[api->count++];
    e->fn=n->codegen;
    e->result=shape(c,api,n->type->elem);
    if (!e->result) {
        diagnose(c,n->span,"E0400","C API result must be a scalar, void or public root record with 1 to 64 scalar fields");
        return false;
    }
    unsigned input=1, allowed=0;
    for (Node *a=n->params; a; a=a->next) {
        bool view=a->type->kind==TY_SLICE;
        bool mut=view && (a->type->flags & F_MUT);
        const Shape *type=shape(c,api,view ? a->type->elem : a->type);
        if (!type || !type->size || e->argc==MAX_ARGS) {
            diagnose(c,a->span,"E0400","C API accepts up to 64 arguments of scalar, public root scalar record or borrowed slice type");
            return false;
        }
        e->args[e->argc++]=(Parameter){type,input,view,mut};
        if (view) ++e->views;
        input+=view ? 2 : type->cells;
        if (mut) allowed=EFFECT_EXTERNAL;
    }
    if ((n->flags & F_ASYNC) || ((n->type->effects.inferred | n->type->effects.published) & ~allowed)) {
        diagnose(c,n->span,"E0600","C API allows no effects except external_write with a mutable view");
        return false;
    }
    if (!e->fn || e->fn->decl!=n || e->fn->input!=input || e->fn->result!=e->result->cells) {
        c->failed=true;
        fputs("c100: inconsistent C API entry layout\n",stderr);
        return false;
    }
    if (!signature(c,api,e)) {
        diagnose(c,n->span,"E0400","C API encoded signature must fit in 8191 bytes");
        return false;
    }
    return true;
}

static bool exports(Context *c, Program *p, const CExports *request, Interface *api) {
    Module *root=c->modules;
    Span start={root->source,0,0};
    if (p->tasks) {
        diagnose(c,start,"E0600","C API does not support async programs");
        return false;
    }
    if (!name_ok(root->name,true)) {
        diagnose(c,start,"E0400","C API module names must fit in 128 bytes");
        return false;
    }
    api->module=arena_alloc(c,2*strlen(root->name)+1);
    char *dest=api->module;
    for (const char *s=root->name; *s; ++s) {
        if (*s=='.' || *s=='_' || *s=='Z') *dest++='Z';
        *dest++=*s=='.' ? 'd' : *s=='_' ? 'u' : *s;
    }
    *dest=0;
    bool found[C_API_EXPORTS]={false};
    if (!request->count) {
        for (Node *n=root->templates; n; n=n->next)
            if (n->flags & F_PUB) {
                diagnose(c,n->span,"E0400","C API cannot export generic functions. Select concrete functions with --export");
                return false;
            }
    }
    for (Node *n=root->decls; n; n=n->next) {
        if (n->kind!=N_FUNC || !(n->flags & F_PUB) || n->generic_origin) continue;
        if (request->count) {
            unsigned i=0;
            while (i<request->count && strcmp(n->name,request->names[i])) ++i;
            if (i==request->count) continue;
            found[i]=true;
        }
        if (!add_export(c,api,n)) return false;
    }
    for (unsigned i=0; i<request->count; ++i)
        if (!found[i]) {
            diagnose(c,start,"E0301","Expected public, non-generic root function %s",request->names[i]);
            return false;
        }
    if (!api->count) diagnose(c,start,"E0301","C API needs at least one public root function");
    return api->count!=0;
}

static void parameters(FILE *out, const Export *e, bool context) {
    fputc('(',out);
    if (context) fputs("void *context",out);
    for (unsigned i=0; i<e->argc; ++i) {
        const Parameter *a=&e->args[i];
        if (i || context) fputs(", ",out);
        if (a->view) fprintf(out,"%s%s *a%u, size_t n%u",a->mut ? "" : "const ",a->type->c_type,i,i);
        else fprintf(out,"%s a%u",a->type->c_type,i);
    }
    if (e->result->size) fprintf(out,"%s%s *out",e->argc || context ? ", " : "",e->result->c_type);
    else if (!e->argc && !context) fputs("void",out);
    fputc(')',out);
}

/* A prior import or export header can supply the same declaration. Check
 * names, offsets and C types even if its declaration guard was already set. */
static void record_header(FILE *out, const Shape *s) {
    const char *name=s->c_type;
    fprintf(out,"\n#ifndef C100_RECORD_%s_DEFINED\n#define C100_RECORD_%s_DEFINED\n"
                "#define C100_RECORD_%s_FIELD_COUNT %u\n"
                "typedef struct %s {\n",s->name,s->name,s->name,s->cells,name);
    for (Node *f=s->record->params; f; f=f->next)
        fprintf(out,"    %s field_%s;\n",scalar_type(f->type)->c_type,f->name);
    fprintf(out,"} %s;\n#endif\n"
                "_Static_assert(C100_RECORD_%s_FIELD_COUNT==%u && sizeof(%s)==%u && "
                "_Alignof(%s)==%u, \"C100 %s layout\");\n",
                name,s->name,s->cells,name,s->size,name,s->align,name);
    unsigned offset=0;
    for (Node *f=s->record->params; f; f=f->next) {
        const Shape *field=scalar_type(f->type);
        offset=aligned(offset,field->align);
        fprintf(out,"_Static_assert(offsetof(%s,field_%s)==%u && "
                    "_Generic(&((%s *)0)->field_%s,%s *:1,default:0), \"C100 %s.field_%s\");\n",
                name,f->name,offset,name,f->name,field->c_type,name,f->name);
        offset+=field->size;
    }
}

static void arguments(FILE *out, const Export *e) {
    for (unsigned i=0; i<e->argc; ++i) {
        fprintf(out,"%sa%u",i ? ", " : "",i);
        if (e->args[i].view) fprintf(out,", n%u",i);
    }
    if (e->result->size) fprintf(out,"%sout",e->argc ? ", " : "");
}

/* Thunks live in the C caller. Only the body between enter/leave uses
 * code in a replaceable image. The exported adapter catches C100 traps. */
static void callback(FILE *out, const Interface *api, const Export *e) {
    char name[3*MAX_NAME+2];
    snprintf(name,sizeof name,"%s_%s",api->module,e->fn->decl->name);
    fputs("#ifdef C100_CALLBACKS\ntypedef struct {\n    int (*invoke)",out);
    parameters(out,e,true);
    fprintf(out,";\n    C100Callback *context;\n} c100cb_type_%s;\n"
                "static inline int c100cb_linked_%s",name,name);
    parameters(out,e,true);
    fputs(" {\n    if (context) return C100_CB_INVALID;\n"
          "    C100CallbackCall call;\n"
          "    int status=c100cb_borrow(&call);\n"
          "    if (status) return status;\n",out);
    fprintf(out,"    status=c100_%s(",name);
    arguments(out,e);
    fputs(");\n    c100cb_leave(&call);\n    return status;\n}\n",out);
    fprintf(out,"static inline c100cb_type_%s c100cb_borrow_%s(void) {\n"
                "    return (c100cb_type_%s){c100cb_linked_%s,NULL};\n}\n",
            name,name,name,name);
    /* Avoid the C99 4095-byte string literal limit for a large record ABI. */
    fprintf(out,"static const char c100cb_symbol_%s[]=",name);
    if (strlen(e->symbol)<=4095) fprintf(out,"\"%s\";\n",e->symbol);
    else {
        fputs("{\n",out);
        for (size_t i=0; e->symbol[i]; ++i)
            fprintf(out,"'%c',%s",e->symbol[i],i%20==19 ? "\n" : "");
        fputs("0};\n",out);
    }
    fprintf(out,"static inline int c100cb_retained_%s",name);
    parameters(out,e,true);
    fprintf(out," {\n    C100CallbackCall call;\n"
                "    int status=c100cb_enter(context,c100cb_symbol_%s,&call);\n"
                "    if (status) return status;\n    int (*fn)",name);
    parameters(out,e,false);
    fputs(";\n    memcpy(&fn,&call.address,sizeof fn);\n    status=fn(",out);
    arguments(out,e);
    fputs(");\n    c100cb_leave(&call);\n    return status;\n}\n",out);
    fprintf(out,"static inline int c100cb_register_%s(const char *path,c100cb_type_%s *out) {\n"
                "    if (!out) return C100_CB_INVALID;\n"
                "    C100Callback *context;\n"
                "    int status=c100cb_open(path,c100cb_symbol_%s,&context);\n"
                "    if (!status) *out=(c100cb_type_%s){c100cb_retained_%s,context};\n"
                "    return status;\n}\n#endif\n",name,name,name,name,name);
}

static void header(FILE *out, const Interface *api) {
    fprintf(out,"/* Generated by C100. Experimental Linux x86-64 API.\n"
                " * Status 0 succeeds. Positive codes are C100 traps. On failure\n"
                " * the result and mutable views are untouched. Call the c100_ inline functions. */\n"
                "#ifndef C100_API1_%s_H\n#define C100_API1_%s_H\n"
                "#include <stdint.h>\n#include <stddef.h>\n#include <stdbool.h>\n"
                "#ifdef C100_CALLBACKS\n#include \"callback.h\"\n#include <string.h>\n#endif\n"
                "#if !defined(__linux__) || !defined(__x86_64__) || UINTPTR_MAX != UINT64_MAX\n"
                "#error C100 API requires x86-64 Linux LP64\n#endif\n"
                "#define C100_CALL_BAD_OUTPUT (-1)\n#define C100_CALL_NO_MEMORY (-2)\n"
                "#define C100_CALL_BAD_VIEW (-3)\n#define C100_CALL_ALIAS (-4)\n",
                api->module,api->module);
    for (unsigned j=0; j<api->records; ++j) record_header(out,&api->layouts[j]);
    for (unsigned j=0; j<api->count; ++j) {
        const Export *e=&api->items[j];
        fprintf(out,"\nextern int %s",e->symbol);
        parameters(out,e,false);
        fprintf(out,";\nstatic inline int c100_%s_%s",api->module,e->fn->decl->name);
        parameters(out,e,false);
        fprintf(out," {\n    return %s(",e->symbol);
        arguments(out,e);
        fputs(");\n}\n",out);
        callback(out,api,e);
    }
    fputs("#endif\n",out);
}

/* Copy only scalar object representations. C record padding never enters
 * the runtime. All destination cells start at zero, so copying fewer than
 * eight bytes preserves the canonical little-endian low-bit representation. */
static void record_codec(FILE *out, const Shape *s) {
    fprintf(out,"static inline void pack_%s(uint64_t *to, const %s *from) {\n",
            s->name,s->c_type);
    for (Node *f=s->record->params; f; f=f->next)
        fprintf(out,"    memcpy(to+%u,&from->field_%s,%u);\n",
                f->index,f->name,scalar_type(f->type)->size);
    fprintf(out,"}\nstatic inline void unpack_%s(%s *to, const uint64_t *from) {\n",
            s->name,s->c_type);
    for (Node *f=s->record->params; f; f=f->next)
        fprintf(out,"    memcpy(&to->field_%s,from+%u,%u);\n",
                f->name,f->index,scalar_type(f->type)->size);
    fputs("}\n",out);
}

static void transfer(FILE *out, const Shape *s, const char *object, const char *cells, bool pack) {
    const char *dst=pack ? cells : object, *src=pack ? object : cells;
    if (s->record) fprintf(out,"%spack_%s(%s,%s);\n",pack ? "" : "un",s->name,dst,src);
    else fprintf(out,"memcpy(%s,%s,%u);\n",dst,src,s->size);
}

static void preflight(FILE *out, const Export *e) {
    if (e->result->size || e->views)
        fprintf(out,"    Range ranges[%u]; size_t count=0; int error;\n",
                e->views+(e->result->size ? 1 : 0));
    if (e->result->size)
        fprintf(out,"    error=claim(ranges,&count,out,1,%u,%u,1,C100_CALL_BAD_OUTPUT);\n"
                    "    if (error) return error;\n",e->result->size,e->result->align);
    if (!e->views) return;
    fputs("    size_t total=0;\n",out);
    for (unsigned i=0; i<e->argc; ++i) {
        const Parameter *a=&e->args[i];
        if (!a->view) continue;
        fprintf(out,"    if (n%u>(1048576-total)/%u) return C100_CALL_BAD_VIEW;\n"
                    "    total+=n%u*%u;\n"
                    "    error=claim(ranges,&count,a%u,n%u,%u,%u,%d,C100_CALL_BAD_VIEW);\n"
                    "    if (error) return error;\n",
                i,a->type->cells,i,a->type->cells,i,i,a->type->size,a->type->align,a->mut);
    }
    /* Zero length views also have a valid (possibly one-past) private
     * pointer. C100 checks the bounds before it dereferences that pointer. */
    fputs("    uint64_t *buffers=calloc(total ? total : 1,sizeof *buffers);\n"
          "    if (!buffers) return C100_CALL_NO_MEMORY;\n"
          "    size_t cursor=0;\n",out);
}

static void view_copy(FILE *out, const Parameter *a, unsigned i, bool pack) {
    char object[64], cells[64];
    snprintf(object,sizeof object,"a%u+k",i);
    snprintf(cells,sizeof cells,"view%u+k*%u",i,a->type->cells);
    fprintf(out,"    %sfor (size_t k=0;k<n%u;++k) ",pack ? "" : "if (!status) ",i);
    transfer(out,a->type,object,cells,pack);
}

static void adapter(FILE *out, const Interface *api) {
    fputs("#include \"c100.h\"\n#include \"runtime.h\"\n"
          "#include <stdlib.h>\n#include <string.h>\n"
          "typedef struct { uintptr_t lo,hi; int write; } Range;\n"
          "static inline int claim(Range *r,size_t *count,const void *p,size_t n,\n"
          "                        size_t size,size_t align,int write,int bad) {\n"
          "    if (!n) return 0;\n"
          "    uintptr_t lo=(uintptr_t)p;\n"
          "    if (!p || lo%align || n>(UINTPTR_MAX-lo)/size) return bad;\n"
          "    uintptr_t hi=lo+n*size;\n"
          "    for (size_t i=0;i<*count;++i)\n"
          "        if ((write || r[i].write) && lo<r[i].hi && r[i].lo<hi) return C100_CALL_ALIAS;\n"
          "    r[(*count)++]=(Range){lo,hi,write};\n"
          "    return 0;\n}\n"
          "typedef void (*Entry)(Machine *, uint64_t *, uint64_t *);\n"
          "static int call(Entry entry, uint64_t *result, uint64_t *args) {\n"
          "    Machine *m=calloc(1,sizeof *m);\n"
          "    if (!m) return C100_CALL_NO_MEMORY;\n"
          "    m->fuel=UINT64_C(10000000);\n"
          "    if (!setjmp(m->unwind)) entry(m,result,args);\n"
          "    int status=m->trap;\n"
          "    rt_clear(m);\n    free(m);\n    return status;\n}\n",out);
    for (unsigned j=0; j<api->records; ++j) record_codec(out,&api->layouts[j]);
    for (unsigned j=0; j<api->count; ++j) {
        const Export *e=&api->items[j];
        fprintf(out,"extern void f%u(Machine *, uint64_t *, uint64_t *);\nint %s",
                e->fn->id,e->symbol);
        parameters(out,e,false);
        fputs(" {\n",out);
        preflight(out,e);
        fprintf(out,"    uint64_t value[%u]={0}, args[%u]={0};\n",e->fn->result,e->fn->input);
        for (unsigned i=0; i<e->argc; ++i) {
            const Parameter *a=&e->args[i];
            if (a->view) {
                fprintf(out,"    uint64_t *view%u=buffers+cursor; cursor+=n%u*%u;\n"
                            "    args[%u]=(uintptr_t)view%u; args[%u]=n%u;\n",
                        i,i,a->type->cells,a->slot,i,a->slot+1,i);
                view_copy(out,a,i,true);
            } else {
                char object[64],cells[64];
                snprintf(object,sizeof object,"&a%u",i);
                snprintf(cells,sizeof cells,"args+%u",a->slot);
                fputs("    ",out);
                transfer(out,a->type,object,cells,true);
            }
        }
        fprintf(out,"    int status=call(f%u,value,args);\n",e->fn->id);
        if (e->result->size) {
            fputs("    if (!status) ",out);
            transfer(out,e->result,"out","value",false);
        }
        for (unsigned i=0; i<e->argc; ++i)
            if (e->args[i].mut) view_copy(out,&e->args[i],i,false);
        if (e->views) fputs("    free(buffers);\n",out);
        fputs("    return status;\n}\n",out);
    }
}

static void visibility(FILE *out, const Interface *api) {
    fputs("{ global:\n",out);
    for (unsigned j=0; j<api->count; ++j) fprintf(out,"  %s;\n",api->items[j].symbol);
    fputs("local: *; };\n",out);
}

/* Do not dlopen newly built code in the compiler. Read the ELF export
 * table to catch stale or misconfigured linker output before publication. */
static bool symbols(FILE *in, size_t size, const Interface *api) {
    Elf64_Ehdr h;
    if (fread(&h,sizeof h,1,in)!=1 || memcmp(h.e_ident,ELFMAG,SELFMAG) ||
        h.e_ident[EI_CLASS]!=ELFCLASS64 || h.e_ident[EI_DATA]!=ELFDATA2LSB ||
        h.e_machine!=EM_X86_64 || h.e_type!=ET_DYN || h.e_shentsize!=sizeof(Elf64_Shdr) ||
        h.e_shoff>size || h.e_shnum>(size-h.e_shoff)/sizeof(Elf64_Shdr) ||
        fseeko(in,(off_t)h.e_shoff,SEEK_SET)) return false;
    Elf64_Shdr table={0}, strings;
    for (unsigned i=0; i<h.e_shnum; ++i) {
        Elf64_Shdr s;
        if (fread(&s,sizeof s,1,in)!=1) return false;
        if (s.sh_type==SHT_DYNSYM) {
            if (table.sh_type) return false;
            table=s;
        }
    }
    if (table.sh_entsize!=sizeof(Elf64_Sym) || table.sh_size%sizeof(Elf64_Sym) ||
        table.sh_size>4096*sizeof(Elf64_Sym) || table.sh_offset>size ||
        table.sh_size>size-table.sh_offset || table.sh_link>=h.e_shnum ||
        fseeko(in,(off_t)(h.e_shoff+sizeof(Elf64_Shdr)*table.sh_link),SEEK_SET) ||
        fread(&strings,sizeof strings,1,in)!=1 || strings.sh_type!=SHT_STRTAB ||
        strings.sh_size>1024*1024 || strings.sh_offset>size ||
        strings.sh_size>size-strings.sh_offset ||
        fseeko(in,(off_t)strings.sh_offset,SEEK_SET)) return false;
    char *names=malloc(strings.sh_size);
    if (!names) return false;
    bool valid=fread(names,strings.sh_size,1,in)==1 && !fseeko(in,(off_t)table.sh_offset,SEEK_SET);
    bool found[C_API_EXPORTS]={false};
    unsigned count=0;
    for (size_t i=0; valid && i<table.sh_size/sizeof(Elf64_Sym); ++i) {
        Elf64_Sym s;
        if (fread(&s,sizeof s,1,in)!=1) { valid=false; break; }
        if (s.st_shndx==SHN_UNDEF || ELF64_ST_BIND(s.st_info)==STB_LOCAL) continue;
        if (ELF64_ST_TYPE(s.st_info)!=STT_FUNC || s.st_shndx>=h.e_shnum ||
            ELF64_ST_VISIBILITY(s.st_other)!=STV_DEFAULT || s.st_name>=strings.sh_size ||
            !memchr(names+s.st_name,0,strings.sh_size-s.st_name)) {
            valid=false;
            break;
        }
        unsigned j=0;
        while (j<api->count && strcmp(names+s.st_name,api->items[j].symbol)) ++j;
        if (j==api->count || found[j]) { valid=false; break; }
        found[j]=true;
        ++count;
    }
    free(names);
    return valid && count==api->count;
}

static bool library(const char *path, const Interface *api) {
    struct stat st;
    if (lstat(path,&st) || !S_ISREG(st.st_mode) || st.st_size<=0) return false;
    FILE *in=fopen(path,"rb");
    if (!in) return false;
    bool ok=symbols(in,(size_t)st.st_size,api);
    return !fclose(in) && ok;
}

int c_api(Context *c, Program *p, const Options *o, const CExports *request) {
    Interface *api=arena_alloc(c,sizeof *api);
    if (!exports(c,p,request,api)) {
        print_diagnostics(c,false);
        return c->failed ? 2 : 1;
    }
    const char *dest=o->output;
    struct stat st;
    if (!*dest || dest[strlen(dest)-1]=='/' || !lstat(dest,&st) || errno!=ENOENT) {
        fputs("c100: --c-api requires a new output directory\n",stderr);
        return 2;
    }
    char *dir=arena_str(c,dest);
    char *slash=strrchr(dir,'/');
    if (slash) slash[1]=0; else dir=".";
    char parent[PATH_MAX];
    if (!realpath(dir,parent)) { perror("c100: C API parent"); return 2; }
    char *rt=sibling(c,"shared.o"), *headers=sibling(c,"../runtime");
    if (!rt || !headers) return 2;
    size_t capacity=strlen(parent)+48;
    char *tmp=arena_alloc(c,capacity);
    snprintf(tmp,capacity,"%s/.c100-api-XXXXXX",parent);
    if (!mkdtemp(tmp)) { perror("c100: C API staging"); return 2; }
    enum { HEADER, LIBRARY, IR, ADAPTER, MAP, FILES };
    const char *names[FILES]={"c100.h","libc100.so","unit.ll","adapter.c","exports.map"};
    char *path[FILES];
    for (unsigned i=0; i<FILES; ++i) {
        path[i]=arena_alloc(c,capacity);
        snprintf(path[i],capacity,"%s/%s",tmp,names[i]);
    }
    Program unit=*p;
    unit.entry=NULL; /* A private main is not a process entry in this profile. */
    for (unsigned i=0; i<FILES; ++i) {
        if (i==LIBRARY) continue;
        FILE *out=fopen(path[i],"w");
        if (!out) { perror("c100: C API staging"); goto cleanup; }
        if (i==HEADER) header(out,api);
        if (i==IR) emit_llvm(&unit,out,false,true,false,NULL);
        if (i==ADAPTER) adapter(out,api);
        if (i==MAP) visibility(out,api);
        int error=ferror(out);
        if (fclose(out) || error) {
            fputs("c100: error writing C API inputs\n",stderr);
            goto cleanup;
        }
    }
    char *clang=getenv("C100_CLANG");
    char *cmd[]={clang ? clang : "clang","--target=" C100_TARGET,
                 !strcmp(o->opt,"2") ? "-O2" : "-O0", "-o",path[LIBRARY],
                 "-std=c11","-I",headers,"-shared","-fPIC","-Wl,-z,defs",
                 "-Xlinker","--version-script","-Xlinker",path[MAP],
                 path[ADAPTER],path[IR],rt,c->uses_float ? "-lm" : NULL,NULL};
    if (spawn_tool(cmd) || !library(path[LIBRARY],api)) {
        fputs("c100: failed to build the requested C API exports\n",stderr);
        goto cleanup;
    }
    for (unsigned i=IR; i<FILES; ++i) {
        if (unlink(path[i])) { perror("c100: C API staging"); goto cleanup; }
    }
    /* The header and library become visible together. Never replace even
     * an empty directory or a symlink installed by a competing publisher. */
    if (!numerical_current(c)) {
        fputs("c100: stale C API numerical checker inputs\n",stderr);
        goto cleanup;
    }
    if (renameat2(AT_FDCWD,tmp,AT_FDCWD,dest,RENAME_NOREPLACE)) {
        perror("c100: C API publication");
        goto cleanup;
    }
    return 0;
cleanup:
    for (unsigned i=0; i<FILES; ++i) unlink(path[i]);
    rmdir(tmp);
    return 2;
}
