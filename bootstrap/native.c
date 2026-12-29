#define _XOPEN_SOURCE 700
#include "patch.h"
#include "imports.h"
#include "numerical.h"
#include "build_cache.h"
#include "../runtime/host.h"
#include <errno.h>
#include <elf.h>
#include <limits.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

int spawn_tool(char **argv) {
    pid_t pid;
    int err = posix_spawnp(&pid, argv[0], NULL, NULL, argv, environ);
    if (err) {
        fprintf(stderr, "c100: cannot launch %s: %s\n", argv[0], strerror(err));
        return 2;
    }
    int status;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno == EINTR) continue;
        perror("c100: waitpid");
        return 2;
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    fputs("c100: subprocess failed\n", stderr);
    return 2;
}

char *sibling(Context *c, const char *name) {
    char path[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", path, sizeof(path));
    if (n < 0 || n >= (ssize_t)sizeof(path)) return NULL;
    path[n] = 0;
    char *end = strrchr(path, '/');
    if (!end) return NULL;
    end[1] = 0;
    char *result = arena_alloc(c, strlen(path)+strlen(name)+1);
    return strcat(strcpy(result, path), name);
}

static bool host_integer(Type *t) {
    return t->kind == TY_INT && t->bits == 32 && t->is_signed;
}

/* LLVM bridges omit the C100 body, including its guards. Only private,
 * uncontracted stubs for the fixed by-value profile can be replaced. */
static bool host_signatures(Context *c, Program *p, const char *host) {
    typedef struct { const char *name; unsigned arity; } Service;
    static const Service seed[] = {
#define SERVICE(name, arity, args) { #name, arity },
        C100_HOST_SERVICES(SERVICE)
    }, build[] = {
        C100_BUILD_SERVICES(SERVICE)
    }, gzip[] = {
        C100_GZIP_SERVICES(SERVICE)
#undef SERVICE
    };
    bool coordinator = !strcmp(host,"compiler/build_host.c");
    bool writer = !strcmp(host,"tools/gzip_host.c");
    const Service *services = writer ? gzip : coordinator ? build : seed;
    size_t length = (writer ? sizeof gzip : coordinator ? sizeof build : sizeof seed)/sizeof *services;
    for (Function *f=p->first; f; f=f->next) {
        Node *n = f->decl;
        if (!n->name || strncmp(n->name, "io_", 3)) continue;
        bool valid = node_module(n) == c->modules && !n->flags && !node_extra(n)->clauses &&
                     host_integer(n->type->elem);
        unsigned count = 0;
        for (Node *arg=node_extra(n)->params; arg; arg=arg->next) {
            count++;
            if (!host_integer(arg->type)) valid = false;
        }
        bool found = false;
        for (size_t i=0; i<length; ++i)
            if (!strcmp(n->name,services[i].name) && count == services[i].arity)
                found = true;
        if (!valid || !found)
            diagnose(c,n->span,"E0700","Invalid bootstrap host signature for %s",n->name);
    }
    return !c->errors && !c->failed;
}

static bool unsupported_core_instruction(Program *p, Span *where) {
    for (Function *f=p->first; f; f=f->next)
        for (unsigned i=0; i<f->count; ++i) {
            Ins *x=f->code+i;
            if (x->op==K_ALLOC || x->op==K_FREE || x->op==K_MARK || x->op==K_RELEASE) {
                if (where) *where=instruction_span(f,x);
                return true;
            }
        }
    return false;
}

bool core_ops(Program *p) {
    return !p->tasks && !unsupported_core_instruction(p,NULL);
}

static bool byte_slice(Node *arg, unsigned flags) {
    return arg && arg->type->kind==TY_SLICE && arg->type->flags==flags &&
           arg->type->elem->kind==TY_INT && !strcmp(arg->type->elem->name,"u8");
}

/* Only root declarations can select a freestanding entry. The two slice
 * entries share a first parameter, and only transform_main accepts output. */
bool core_profile(Context *c, Program *p, const char *target) {
    if (!target) target=C100_TARGET;
    if (p->tasks) {
        for (Module *m=c->modules; m; m=m->next) {
            for (Node *n=m->imports; n; n=n->next) {
                bool stream=!strcmp(n->name,"std.stream");
                if (stream || !strcmp(n->name,"std.async")) {
                    diagnose(c,n->span,"E0600",
                             "%s unavailable on freestanding %s. Async functions require the hosted task runtime. %s",
                             n->name,target,stream ? "Use std.text.parse_message on input bytes"
                                                   : "Use a synchronous entry or run on hosted " C100_TARGET);
                    return false;
                }
            }
        }
        diagnose(c,(Span){c->modules->source,0,0},"E0600",
                 "Async functions require the hosted task runtime. Use a synchronous entry on freestanding %s",target);
        return false;
    }
    for (Node *d=c->modules->templates; d; d=d->next) {
        if (!strcmp(d->name,"transform_main") || !strcmp(d->name,"bytes_main")) {
            diagnose(c,d->span,"E0400","Freestanding entry %s cannot be generic",d->name);
            return false;
        }
    }
    Node *bytes = find_function(c,"bytes_main");
    Node *transform = find_function(c,"transform_main");
    Node *entry = transform ? transform : bytes;
    if (entry) {
        Node *input=node_extra(entry)->params, *output=input ? input->next : NULL;
        if (p->entry || (bytes && transform) || !byte_slice(input,0) ||
            (transform ? (!byte_slice(output,F_MUT) || output->next) : output!=NULL) ||
            entry->type->elem->kind!=TY_INT || strcmp(entry->type->elem->name,"i32")) {
            diagnose(c,entry->span,"E0400","Expected exactly one freestanding entry: i32 main(), "
                     "i32 bytes_main(slice<u8> input), or i32 transform_main(slice<u8> input, slice_mut<u8> output)");
            return false;
        }
        p->entry = node_extra(entry)->codegen;
    }
    if (!p->entry) {
        diagnose(c,(Span){c->modules->source,0,0},"E0301","Missing freestanding entry main, bytes_main or transform_main");
        return false;
    }
    Span where;
    if (unsupported_core_instruction(p,&where)) {
        diagnose(c,where,"E0600","Freestanding code cannot use allocation, free or arenas on %s. Supply caller-owned storage",target);
        return false;
    }
    return true;
}

/* The two supported Linux linkers emit ordinary ELF64 section numbers,
 * one static symbol table and an uncompressed string table. Do not treat
 * stripped, extended-index or dynamic objects as proof of self-containment. */
static bool core_symbols(FILE *f, const Elf64_Shdr *sh, unsigned count, uint64_t size,
                         bool transform) {
    const Elf64_Shdr *table = NULL;
    if (sh[0].sh_type!=SHT_NULL || sh[0].sh_size || sh[0].sh_link || sh[0].sh_info) return false;
    for (unsigned i=1; i<count; ++i) {
        const Elf64_Shdr *section = &sh[i];
        if (section->sh_type!=SHT_NOBITS &&
            (section->sh_offset>size || section->sh_size>size-section->sh_offset)) return false;
        switch (section->sh_type) {
        case SHT_NULL: case SHT_DYNSYM: case SHT_DYNAMIC: case SHT_SYMTAB_SHNDX:
            return false;
        case SHT_SYMTAB:
            if (table) return false;
            table = section;
            break;
        }
    }
    if (!table || table->sh_entsize!=sizeof(Elf64_Sym) ||
        table->sh_size%sizeof(Elf64_Sym) || table->sh_link>=count) return false;
    uint64_t n = table->sh_size/sizeof(Elf64_Sym);
    const Elf64_Shdr *names = &sh[table->sh_link];
    if (!table->sh_info || table->sh_info>=n || n>1048576 ||
        names->sh_type!=SHT_STRTAB || !names->sh_size ||
        ((table->sh_flags|names->sh_flags)&SHF_COMPRESSED) ||
        fseeko(f,names->sh_offset,SEEK_SET) || fgetc(f)!=0 ||
        fseeko(f,names->sh_offset+names->sh_size-1,SEEK_SET) || fgetc(f)!=0 ||
        fseeko(f,table->sh_offset,SEEK_SET)) return false;

    /* Entry zero is the sole permitted undefined symbol, even for weak
     * references. Never print unchecked bytes from a backend in a terminal. */
    const char *entry = transform ? "c100_transform" : "c100_run";
    bool found = false;
    Elf64_Sym symbol, zero = {0};
    if (fread(&symbol,sizeof symbol,1,f)!=1 || memcmp(&symbol,&zero,sizeof zero)) return false;
    for (uint64_t i=1; i<n; ++i) {
        if (fread(&symbol,sizeof symbol,1,f)!=1 || symbol.st_name>=names->sh_size ||
            (ELF64_ST_BIND(symbol.st_info)==STB_LOCAL)!=(i<table->sh_info)) return false;
        if (symbol.st_shndx==SHN_UNDEF) {
            char name[128];
            size_t used = 0;
            if (!fseeko(f,names->sh_offset+symbol.st_name,SEEK_SET)) {
                int ch;
                while (used<sizeof name-1 && (ch=fgetc(f))>=32 && ch<=126)
                    name[used++] = (char)ch;
            }
            name[used] = 0;
            fprintf(stderr,"c100: undefined freestanding symbol: %s\n",used ? name : "<unnamed>");
            return false;
        }
        if (symbol.st_shndx>=count && symbol.st_shndx!=SHN_ABS) return false;

        /* ABI 2 exports exactly one of two incompatible entry points. Check
         * all nonlocal bindings, including weak or hidden lookalikes. Read
         * one byte beyond the longest spelling so prefixes cannot match. */
        if (i<table->sh_info) continue;
        char name[sizeof "c100_transform"+1] = {0};
        uint64_t bytes = names->sh_size-symbol.st_name;
        if (bytes>=sizeof name) bytes = sizeof name-1;
        if (fseeko(f,names->sh_offset+symbol.st_name,SEEK_SET) ||
            fread(name,1,bytes,f)!=bytes ||
            fseeko(f,table->sh_offset+(i+1)*sizeof symbol,SEEK_SET)) return false;
        if (strcmp(name,"c100_run") && strcmp(name,"c100_transform")) continue;
        if (found || strcmp(name,entry) || symbol.st_info!=ELF64_ST_INFO(STB_GLOBAL,STT_FUNC) ||
            symbol.st_other!=STV_DEFAULT || symbol.st_shndx>=count) return false;
        const Elf64_Shdr *code = &sh[symbol.st_shndx];
        const uint64_t flags = SHF_ALLOC|SHF_EXECINSTR;
        if (code->sh_type!=SHT_PROGBITS || (code->sh_flags&(flags|SHF_COMPRESSED))!=flags ||
            !symbol.st_size || symbol.st_value>=code->sh_size ||
            symbol.st_size>code->sh_size-symbol.st_value) return false;
        found = true;
    }
    if (!found) fprintf(stderr,"c100: missing freestanding entry: %s\n",entry);
    return found;
}

static bool core_object(const char *file, bool arm, bool transform) {
    FILE *f = fopen(file,"rb");
    if (!f) return false;
    Elf64_Ehdr h;
    struct stat st;
    bool ok = !fstat(fileno(f),&st) && S_ISREG(st.st_mode) && st.st_size>0 &&
        fread(&h,1,sizeof h,f)==sizeof h && !memcmp(h.e_ident,ELFMAG,SELFMAG) &&
        h.e_ident[EI_CLASS]==ELFCLASS64 && h.e_ident[EI_DATA]==ELFDATA2LSB &&
        h.e_ident[EI_VERSION]==EV_CURRENT && h.e_version==EV_CURRENT &&
        h.e_type==ET_REL && h.e_machine==(arm ? EM_AARCH64 : EM_X86_64) &&
        h.e_ehsize==sizeof h && !h.e_phnum && h.e_shentsize==sizeof(Elf64_Shdr) &&
        h.e_shnum>1 && h.e_shnum<SHN_LORESERVE && h.e_shstrndx<h.e_shnum &&
        h.e_shoff>=sizeof h && h.e_shoff<=(uint64_t)st.st_size &&
        h.e_shnum<=((uint64_t)st.st_size-h.e_shoff)/sizeof(Elf64_Shdr);
    if (ok) {
        Elf64_Shdr *sh = malloc(h.e_shnum*sizeof *sh);
        ok = sh && !fseeko(f,h.e_shoff,SEEK_SET) && fread(sh,sizeof *sh,h.e_shnum,f)==h.e_shnum &&
             sh[h.e_shstrndx].sh_type==SHT_STRTAB && core_symbols(f,sh,h.e_shnum,st.st_size,transform);
        free(sh);
    }
    return !fclose(f) && ok;
}

int native(Context *c, Program *p, Options *o) {
    return native_selected(c,p,o,NULL);
}

/* A separately compiled trusted dependency can use its own feature-test
 * macros and headers. Never feed text or a directory through to the linker
 * as a script. The native linker validates sections and relocations. */
static bool native_dependency(const char *path, char *resolved) {
    struct stat st;
    if (!realpath(path,resolved) || stat(resolved,&st) || !S_ISREG(st.st_mode))
        return false;
    FILE *f=fopen(resolved,"rb");
    if (!f) return false;
    Elf64_Ehdr h;
    bool ok=fread(&h,sizeof h,1,f)==1 &&
            !memcmp(h.e_ident,ELFMAG,SELFMAG) &&
            h.e_ident[EI_CLASS]==ELFCLASS64 && h.e_ident[EI_DATA]==ELFDATA2LSB &&
            h.e_machine==EM_X86_64 && (h.e_type==ET_REL || h.e_type==ET_DYN);
    return !fclose(f) && ok;
}

int native_selected(Context *c, Program *p, Options *o, const bool *selected) {
    if (o->cache_dir && (selected || o->shared || o->host || o->core || p->tasks)) {
        fputs("c100: --cache supports ordinary synchronous executable builds only\n", stderr);
        return 2;
    }
    if (selected && (!o->shared || o->core || o->host)) return 2;
    if (p->tasks && (o->host || o->c_imports)) {
        diagnose(c,(Span){c->modules->source,0,0},"E0600","Async functions require the hosted task runtime");
        print_diagnostics(c,false);
        return 1;
    }
    if ((o->host && !host_signatures(c,p,o->host)) || (o->core && !core_profile(c,p,o->target))) {
        print_diagnostics(c,false);
        return c->failed ? 2 : 1;
    }
    bool arm = o->target && !strcmp(o->target,C100_AARCH64);
    const char *dest = o->output;
    struct stat src, dst;
    if (!stat(dest, &dst)) {
        if (proof_input(&dst,o)) {
            fputs("c100: output would overwrite proof or lock input\n",stderr);
            return 2;
        }
        if (o->c_object && !stat(o->c_object,&src) &&
            src.st_ino == dst.st_ino && src.st_dev == dst.st_dev) {
            fputs("c100: output would overwrite C object\n",stderr);
            return 2;
        }
        if ((o->host || o->c_imports) && !stat(o->host ? o->host : o->c_imports,&src) &&
            src.st_ino == dst.st_ino && src.st_dev == dst.st_dev) {
            fputs("c100: output would overwrite host source\n", stderr);
            return 2;
        }
        for (Module *m = c->modules; m; m = m->next)
            if (!stat(m->source->path, &src) && src.st_ino == dst.st_ino && src.st_dev == dst.st_dev) {
                fputs("c100: output would overwrite source\n", stderr);
                return 2;
            }
    }
    char *dir = arena_str(c, dest);
    char *slash = strrchr(dir, '/');
    if (slash) slash[1] = 0; else dir = ".";
    char parent[PATH_MAX], host[PATH_MAX], object[PATH_MAX];
    if (o->c_object && !native_dependency(o->c_object,object)) {
        fputs("c100: expected a separate Linux x86-64 C object or shared library\n",stderr);
        return 2;
    }
    const char *adapter=o->host ? o->host : o->c_imports;
    if (!realpath(dir, parent) || (adapter && !realpath(adapter,host))) {
        perror("c100: path"); return 2;
    }
    size_t capacity = strlen(parent)+32;
    char *tmp = arena_alloc(c, capacity);
    snprintf(tmp, capacity, "%s/.c100-XXXXXX", parent);
    if (!mkdtemp(tmp)) { perror("c100: temporary directory"); return 2; }
    char *ll = arena_alloc(c, strlen(tmp)+16), *out = arena_alloc(c, strlen(tmp)+16);
    sprintf(ll, "%s/unit.ll", tmp);
    sprintf(out, "%s/output", tmp);
    int rc = 2;
    BuildCache *cache = NULL;
    char *header = NULL;
    FILE *file = fopen(ll, "w");
    if (!file) { perror("c100: IR"); goto done; }
    bool packed = false;
    if (selected) emit_selected(p,file,selected);
    else if ((o->core || c->uses_float) && !o->host && !o->shared && !strcmp(o->opt,"2"))
        packed = emit_optimized(p,file,o->core,o->target);
    else emit_llvm(p, file, o->host != NULL, o->shared, o->core, o->target);
    int bad = ferror(file);
    if (fclose(file) || bad) { fputs("c100: failed writing IR\n", stderr); goto done; }
    char *clang = getenv("C100_CLANG");
    char *rt = sibling(c, o->core ? "../runtime/core.c" : o->host ? "host.o" : o->shared ? "shared.o" : "runtime.o");
    if (!rt) goto done;
    char *cmd[18] = {clang ? clang : "clang", !strcmp(o->opt,"2") ? "-O2" : "-O0",
                   "-o", out, ll, rt, NULL, NULL, NULL, NULL, NULL, NULL};
    if (o->host) {
        cmd[6] = "-include";
        cmd[7] = sibling(c,"../runtime/host.h");
        if (!cmd[7]) goto done;
        cmd[8] = "-x";
        cmd[9] = "c";
        cmd[10] = host;
    }
    if (o->c_imports) {
        header=arena_alloc(c,strlen(tmp)+16);
        sprintf(header,"%s/imports.h",tmp);
        FILE *h=fopen(header,"wx");
        if (!h) { perror("c100: imports"); goto done; }
        bool ok=emit_imports(c,h,true);
        if (fclose(h) || !ok) { fputs("c100: cannot write C imports\n",stderr); goto done; }
        cmd[6]="-std=c11";
        cmd[7]="-include";
        cmd[8]=header;
        cmd[9]="-x";
        cmd[10]="c";
        cmd[11]=host;
        if (o->c_object) {
            cmd[12]="-Xlinker";
            cmd[13]=object;
        }
    }
    if (o->shared) { cmd[6] = "-shared"; cmd[7] = "-fPIC"; }
    if (p->tasks) {
        cmd[8] = sibling(c,"task.o");
        if (!cmd[8]) goto done;
        if (!o->shared) { cmd[6] = cmd[8]; cmd[8] = NULL; }
    }
    bool transform = o->core && !strcmp(p->entry->decl->name,"transform_main");
    if (o->core) {
        cmd[6] = "-ffreestanding";
        cmd[7] = "-nostdlib";
        cmd[8] = "-r";
        cmd[9] = "-fno-stack-protector";
        cmd[10] = "-fPIC";
        cmd[11] = "-fno-builtin";
        unsigned at = 12;
        if (transform)
            cmd[at++] = "-DC100_CORE_TRANSFORM";
        if (packed) cmd[at++] = "-DC100_CORE_PACKED";
        if (arm) {
            cmd[at++] = "--target=" C100_AARCH64;
            cmd[at++] = "-fuse-ld=lld";
        }
    }
    if (c->uses_parallel && !o->shared) {
        unsigned at=0;
        while (cmd[at]) ++at;
        cmd[at++]="-pthread";
        cmd[at]=sibling(c,"../runtime/map.c");
        if (!cmd[at]) goto done;
    }
    if (c->uses_float) {
        unsigned at=0;
        while (cmd[at]) ++at;
        cmd[at] = "-lm";
    }
    int hit = o->cache_dir ? build_cache_lookup(c,&cache,o,parent,cmd) : 0;
    if (hit < 0) goto done;
    int failure = 0;
    if (o->llvm_lib) {
        if (!o->shared || o->core || o->host || o->cache_dir || strcmp(o->opt,"0")) goto done;
        char *obj = arena_alloc(c,strlen(tmp)+16);
        sprintf(obj,"%s/unit.o",tmp);
        failure = live_object(c,o,ll,obj,out,rt,p->tasks ? cmd[8] : NULL);
        unlink(obj);
    } else if (!hit) failure = spawn_tool(cmd);
    if (failure || lstat(out, &dst) || !S_ISREG(dst.st_mode) || !dst.st_size ||
        (o->core ? !core_object(out,arm,transform) : access(out,X_OK))) {
        fputs(o->llvm_lib ? "c100: LLVM live build failed\n" :
              "c100: Clang failed to produce the requested output\n", stderr);
        goto done;
    }
    if (cache && !build_cache_prepare(cache,hit)) goto done;
    if (o->entry && !project_entry_current(c,o)) goto done;
    if ((!o->entry && !numerical_current(c)) || (!stat(dest,&dst) && proof_input(&dst,o))) {
        fputs("c100: stale checker or unsafe proof destination\n",stderr);
        goto done;
    }
    if (rename(out, dest)) { perror("c100: publish"); goto done; }
    rc = 0;
done:
    build_cache_close(cache,rc == 0);
    if (header) unlink(header);
    unlink(ll);
    unlink(out);
    rmdir(tmp);
    return rc;
}

/* Build the trusted tool from this driver's own checkout. The coordinator
 * decides the order, requests a fixed-point comparison and publishes only
 * after all compilers succeed. This path has no Make or Python dependency. */
int bootstrap_tool(bool verify) {
    char exe[PATH_MAX], local[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe",exe,sizeof exe);
    if (n<0 || n>=(ssize_t)sizeof exe) return 2;
    exe[n] = 0;
    if (!realpath("build/c100",local) || strcmp(exe,local)) {
        fputs("c100: run build/c100 bootstrap from its trusted source root\n",stderr);
        return 2;
    }
    char tmp[] = "build/.bootstrap-XXXXXX", tool[128];
    if (!mkdtemp(tmp)) { perror("c100: bootstrap"); return 2; }
    snprintf(tool,sizeof tool,"%s/driver",tmp);
    char *build[] = {exe,"build","compiler/build.c100","--host","compiler/build_host.c",
                     "--opt","2","-o",tool,NULL};
    int status = spawn_tool(build);
    if (!status) {
        char *run[] = {tool,exe,tmp,verify ? "--verify" : NULL,NULL};
        status = spawn_tool(run);
    }
    unlink(tool);
    for (unsigned i=1; i<=3; ++i) {
        char path[128];
        snprintf(path,sizeof path,"%s/stage%u",tmp,i);
        unlink(path);
    }
    rmdir(tmp);
    return status;
}
