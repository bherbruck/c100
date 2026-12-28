/* Experimental, one-way hosted C interface. The C compiler owns the platform
 * calling convention. Only checked, one-cell scalar values cross the adapter.
 * Keep the internal LLVM slots and runtime local to this one shared object. */
#define _GNU_SOURCE
#include "interop.h"
#include "numerical.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_ARGS = 64, MAX_NAME = 128 };

typedef struct {
    const char *name, *c_type, *raw_type;
    char code;
} Scalar;

static const Scalar *scalar_type(const Type *t) {
    static const Scalar types[] = {
        {"void", "void", NULL, 'v'}, {"bool", "bool", NULL, 'b'},
        {"i8", "int8_t", "uint8_t", 'a'}, {"u8", "uint8_t", "uint8_t", 'A'},
        {"i16", "int16_t", "uint16_t", 'h'}, {"u16", "uint16_t", "uint16_t", 'H'},
        {"i32", "int32_t", "uint32_t", 'i'}, {"u32", "uint32_t", "uint32_t", 'I'},
        {"i64", "int64_t", "uint64_t", 'l'}, {"u64", "uint64_t", "uint64_t", 'L'},
        {"isize", "ptrdiff_t", "uint64_t", 'z'}, {"usize", "size_t", "uint64_t", 'Z'}
    };
    if (t->kind != TY_BOOL && t->kind != TY_VOID && t->kind != TY_INT) return NULL;
    for (unsigned i=0; i<sizeof types/sizeof *types; ++i)
        if (!strcmp(t->name,types[i].name)) return &types[i];
    return NULL;
}

typedef struct {
    Function *fn;
    unsigned argc;
    const Scalar *result, *args[MAX_ARGS];
    char symbol[3*MAX_NAME+MAX_ARGS+32];
} Export;

typedef struct {
    char *module;
    unsigned count;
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

static bool add_export(Context *c, Interface *api, Node *n) {
    if (api->count == C_API_EXPORTS || !name_ok(n->name,false)) {
        diagnose(c,n->span,"E0400","C API limit exceeded (64 functions, 128 bytes per name)");
        return false;
    }
    if ((n->flags & F_ASYNC) || n->type->effects.inferred || n->type->effects.published) {
        diagnose(c,n->span,"E0600","C API needs synchronous functions with empty inferred and published effects");
        return false;
    }
    Export *e=&api->items[api->count++];
    e->fn=n->codegen;
    e->result=scalar_type(n->type->elem);
    if (!e->result) {
        diagnose(c,n->span,"E0400","C API result must be an integer, bool or void");
        return false;
    }
    for (Node *a=n->params; a; a=a->next) {
        const Scalar *type=scalar_type(a->type);
        if (!type || type->code=='v' || e->argc==MAX_ARGS) {
            diagnose(c,a->span,"E0400","C API accepts at most 64 integer or bool arguments");
            return false;
        }
        e->args[e->argc++]=type;
    }
    if (!e->fn || e->fn->decl!=n || e->fn->input!=e->argc+1 || e->fn->result!=1) {
        c->failed=true;
        fputs("c100: inconsistent C API entry layout\n",stderr);
        return false;
    }
    /* One character per exact type. Reading from the rightmost '_'
     * recovers the entire signature independently of source spelling. */
    int size=snprintf(e->symbol,sizeof e->symbol,"c100abi1_%s_%s_%c",
                      api->module,n->name,e->result->code);
    if (size<0 || (size_t)size+e->argc>=sizeof e->symbol) {
        c->failed=true;
        return false;
    }
    for (unsigned i=0; i<e->argc; ++i) e->symbol[size++]=e->args[i]->code;
    e->symbol[size]=0;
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

static void prototype(FILE *out, const Export *e) {
    fputc('(',out);
    for (unsigned i=0; i<e->argc; ++i)
        fprintf(out,"%s%s a%u",i ? ", " : "",e->args[i]->c_type,i);
    if (e->result->code!='v') fprintf(out,"%s%s *out",e->argc ? ", " : "",e->result->c_type);
    else if (!e->argc) fputs("void",out);
    fputc(')',out);
}

static void header(FILE *out, const Interface *api) {
    fprintf(out,"/* Generated by C100. Experimental C99 ABI 1, Linux x86-64.\n"
                " * Status 0 succeeds. Positive codes are C100 traps. On failure\n"
                " * the result is untouched. Call the c100_ inline functions. */\n"
                "#ifndef C100_API1_%s_H\n#define C100_API1_%s_H\n"
                "#include <stdint.h>\n#include <stddef.h>\n#include <stdbool.h>\n"
                "#if !defined(__linux__) || !defined(__x86_64__) || UINTPTR_MAX != UINT64_MAX\n"
                "#error C100 API requires x86-64 Linux LP64\n#endif\n"
                "#define C100_CALL_BAD_OUTPUT (-1)\n#define C100_CALL_NO_MEMORY (-2)\n",
                api->module,api->module);
    for (unsigned j=0; j<api->count; ++j) {
        const Export *e=&api->items[j];
        fprintf(out,"\nextern int %s",e->symbol);
        prototype(out,e);
        fprintf(out,";\nstatic inline int c100_%s_%s",api->module,e->fn->decl->name);
        prototype(out,e);
        fprintf(out," {\n    return %s(",e->symbol);
        for (unsigned i=0; i<e->argc; ++i) fprintf(out,"%sa%u",i ? ", " : "",i);
        if (e->result->code!='v') fprintf(out,"%sout",e->argc ? ", " : "");
        fputs(");\n}\n",out);
    }
    fputs("#endif\n",out);
}

static void adapter(FILE *out, const Interface *api) {
    fputs("#include \"c100.h\"\n#include \"runtime.h\"\n"
          "#include <stdlib.h>\n#include <string.h>\n"
          "typedef void (*Entry)(Machine *, uint64_t *, uint64_t *);\n"
          "static int call(Entry entry, uint64_t *result, uint64_t *args) {\n"
          "    Machine *m=calloc(1,sizeof *m);\n"
          "    if (!m) return C100_CALL_NO_MEMORY;\n"
          "    m->fuel=UINT64_C(10000000);\n"
          "    if (!setjmp(m->unwind)) entry(m,result,args);\n"
          "    int status=m->trap;\n"
          "    rt_clear(m);\n    free(m);\n    return status;\n}\n",out);
    for (unsigned j=0; j<api->count; ++j) {
        const Export *e=&api->items[j];
        fprintf(out,"extern void f%u(Machine *, uint64_t *, uint64_t *);\nint %s",
                e->fn->id,e->symbol);
        prototype(out,e);
        fputs(" {\n",out);
        if (e->result->code!='v') fputs("    if (!out) return C100_CALL_BAD_OUTPUT;\n",out);
        fputs("    uint64_t value=0, args[]={0",out);
        for (unsigned i=0; i<e->argc; ++i) {
            const char *raw=e->args[i]->raw_type;
            fprintf(out,", (%s)a%u",raw ? raw : "bool",i);
        }
        fprintf(out,"};\n    int status=call(f%u,&value,args);\n",e->fn->id);
        if (e->result->code=='b') fputs("    if (!status) *out=value!=0;\n",out);
        else if (e->result->code!='v') {
            /* Copy two's-complement object bits, avoiding out-of-range
             * unsigned-to-signed conversions at the C boundary. */
            fprintf(out,"    if (!status) {\n        %s bits=(%s)value;\n"
                        "        memcpy(out,&bits,sizeof bits);\n    }\n",
                    e->result->raw_type,e->result->raw_type);
        }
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
                 "-std=c99","-I",headers,"-shared","-fPIC","-Wl,-z,defs",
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
