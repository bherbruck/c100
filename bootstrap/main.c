#define _XOPEN_SOURCE 700
#include "tool.h"
#include "interop.h"
#include "imports.h"
#include "numerical.h"
#include "watch.h"
#include "session.h"
#include "proof.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <sys/stat.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <time.h>

#define EQS(a,b) (!strcmp((a),(b)))

static bool inside(const char *root, const char *file) {
    char dir[PATH_MAX], path[PATH_MAX];
    struct stat meta;
    if (!realpath(root,dir) || !realpath(file,path) || stat(path,&meta) ||
        !S_ISREG(meta.st_mode)) return false;
    size_t n = strlen(dir);
    return !strncmp(dir,path,n) && (n==1 || path[n]=='/');
}

static char *module_path(Context *c, const char *base, const char *name) {
    size_t length = strlen(base)+strlen(name)+8;
    char *path = arena_alloc(c,length);
    size_t n = strlen(base);
    bool separator = n && base[n-1] != '/';
    snprintf(path,length,"%s%s%s.c100",base,separator ? "/" : "",name);
    char *rel = path+n+separator;
    for (size_t i=0; name[i]; ++i) if (rel[i]=='.') rel[i]='/';
    return path;
}

bool same_file(const char *a, const char *b) {
    char first[PATH_MAX], second[PATH_MAX];
    return realpath(a,first) && realpath(b,second) && !strcmp(first,second);
}

/* Missing facilities have different remedies from unknown module names.
 * A portable codec never provides its own transport or filesystem. */
static const char *missing_facility(const char *name, bool core) {
    if (EQS(name,"std.fs"))
        return core ? "Filesystem access requires a host. Pass bytes to bytes_main and parse with std.io"
                    : "Filesystem API unavailable. Use --input-file with an async reader for file input";
    if (EQS(name,"std.net"))
        return core ? "Network transport unavailable. Supply bytes from the host to std.http or std.ws"
                    : "Socket API unavailable. Use --input-tcp with a connected descriptor for async input";
    if (EQS(name,"std.process"))
        return "Process creation unavailable. Launch child processes in the embedding host";
    if (EQS(name,"std.time"))
        return core ? "Clock unavailable. Pass elapsed ticks from the host"
                    : "Wall clock unavailable. Use sleep_ticks for virtual delays";
    if (EQS(name,"std.sync"))
        return "Thread synchronization unavailable. Use std.channels for a single coordinator";
    return "Use c100 capabilities --target with this target to list installed modules";
}

/* std.* has one toolchain root. A matching project path is a conflict,
   except when compiling examples in the distribution itself. */
static char *library(Context *c, Span where, const char *name, const char *project,
                     const Options *o) {
    char *base = sibling(c,"../std");
    if (!base) { c->failed = true; return NULL; }
    char *file = module_path(c,base,name+4);
    watch_file(c->watch,file);
    if (project && !access(project,F_OK) && !same_file(project,file)) {
        diagnose(c,where,"E0302","Project file shadows toolchain module %s",name);
        return NULL;
    }
    if (!inside(base,file) || access(file,R_OK)) {
        diagnose(c,where,"E0200","%s unavailable on %s (%s). %s",name,
                 o->target ? o->target : C100_TARGET,o->core ? "freestanding" : "hosted",
                 missing_facility(name,o->core));
        return NULL;
    }
    return file;
}

static void imports(Context *c, Module *m, const char *root, unsigned depth,
                    const struct stat *overlay, const Options *o) {
    if (depth > 128) {
        diagnose(c, (Span){m->source,0,0}, "E0303", "Import depth exceeded");
        return;
    }
    for (Node *n = m->imports; n && !c->errors && !c->failed; n = n->next) {
        Module **tail = &c->modules;
        while (*tail && !EQS((*tail)->name, n->name)) tail = &(*tail)->next;
        if (*tail) {
            if (!(*tail)->symbols) diagnose(c, n->span, "E0303", "Import cycle through %s", n->name);
        } else {
            char *path = module_path(c,root,n->name);
            watch_file(c->watch,path);
            if (!strncmp(n->name,"std.",4)) {
                path = library(c,n->span,n->name,path,o);
                if (!path) return;
            } else if (!inside(root,path) || access(path,R_OK)) {
                diagnose(c, n->span, "E0301", "Cannot find module %s", n->name);
                return;
            }
            /* Do not load the saved root again under a second name while
             * checking its overlay. A same-name edge already hit the cycle
             * check above. Match a fresh on-disk check of the edited text. */
            struct stat imported;
            if (overlay && !stat(path,&imported) && imported.st_dev==overlay->st_dev &&
                imported.st_ino==overlay->st_ino) {
                diagnose(c,n->span,"E0303","Expected module %s, found %s",n->name,c->modules->name);
                return;
            }
            *tail = parse_module(c, load_source(c, path));
            if (!*tail) return;
            if (!EQS((*tail)->name, n->name)) {
                diagnose(c, n->span, "E0303", "Expected module %s, found %s", n->name, (*tail)->name);
                return;
            }
            imports(c, *tail, root, depth+1, overlay,o);
        }
        extend_node(c,n)->detail.imported = *tail;
    }
    m->symbols = m; /* finished DFS, replaced by symbol table in sema */
}

/* A staged publication can be delayed arbitrarily. Compare complete
 * input bytes, never just a revision hash, filename or timestamp. */
bool source_current(const Source *src) {
    int fd = open(src->path,O_RDONLY|O_NONBLOCK|O_CLOEXEC);
    if (fd<0) return false;
    struct stat st;
    bool ok = !fstat(fd,&st) && S_ISREG(st.st_mode);
    size_t at=0;
    char buf[8192];
    while (ok) {
        ssize_t n=read(fd,buf,sizeof buf);
        if (n<0 && errno==EINTR) continue;
        if (!n) break;
        if (n<0 || (size_t)n>src->length-at || memcmp(buf,src->data+at,(size_t)n)) {
            ok=false;
            break;
        }
        at+=(size_t)n;
    }
    return !close(fd) && ok && at==src->length;
}

static const char *project_root(Context *c, const Options *o) {
    if (o->root) return o->root;
    char *dir = arena_str(c,o->file), *slash = strrchr(dir,'/');
    if (!slash) return ".";
    slash[1]=0;
    return dir;
}

bool sources_match(Context *c, const Options *o, const Source *disk_entry) {
    if (!numerical_current(c)) return false;
    const char *root=project_root(c,o);
    for (Module *m=c->modules; m; m=m->next) {
        Source *s=m->source;
        if (!strncmp(m->name,"std.",4)) {
            const char *project=m==c->modules ? s->path : module_path(c,root,m->name);
            char *path=library(c,(Span){s,0,0},m->name,project,o);
            if (!path || !same_file(path,s->path)) return false;
        } else if (m!=c->modules && !inside(root,s->path)) return false;
        /* A project benchmark edits only its private overlay. Compare the
         * disk root to its original bytes, but check the actual candidate
         * graph (including import order) against the dependency lock. */
        if (!source_current(disk_entry && m==c->modules ? disk_entry : s)) return false;
    }
    return !o->locked || check_lock(c,o->locked,o->target);
}

bool sources_current(Context *c, const Options *o) {
    return sources_match(c,o,NULL);
}

static bool elaborate(Context *c, Options *o) {
    c->host = o->host != NULL;
    watch_file(c->watch,o->file);
    if (o->locked) watch_file(c->watch,o->locked);
    for (unsigned i=0; o->required && i<o->required->count; ++i)
        if (o->required->artifact[i]) watch_file(c->watch,o->required->artifact[i]);
    Module *root = parse_module(c, o->overlay ? o->overlay : load_source(c, o->file));
    if (!root) return false;
    c->modules = root;
    if (!strncmp(root->name,"std.",4) &&
        !library(c,(Span){root->source,0,0},root->name,root->source->path,o)) return false;
    struct stat disk;
    imports(c, root, project_root(c,o), 0, o->overlay && !stat(o->file,&disk) ? &disk : NULL,o);
    if (c->failed || c->errors || (o->locked && !check_lock(c,o->locked,o->target))) return false;
    if (o->phase && clock_gettime(CLOCK_MONOTONIC,&o->phase[0])) return false;
    /* Proof-only clauses have no executable fallback. Check them even for
     * interface queries, cached builds and candidate live generations. */
    if (!check_program(c,root,o->executable) || !validate_imports(c,o)) return false;
    if (o->phase && clock_gettime(CLOCK_MONOTONIC,&o->phase[1])) return false;
    if (!numerical_check(c,o->timeout)) return false;
    if (c->uses_parallel && (o->core || o->host || o->c_imports || o->cache_dir)) {
        diagnose(c,(Span){root->source,0,0},"E0200","Parallel batches require hosted execution without a custom adapter or build cache");
        return false;
    }
    if (c->uses_float && !rt_float_supported()) {
        diagnose(c,(Span){root->source,0,0},"E0200","Strict IEEE environment unavailable");
        return false;
    }
    if (c->uses_float && (o->core || o->host)) {
        diagnose(c,(Span){root->source,0,0},"E0200","Floating operations require a hosted target without a custom host");
        return false;
    }
    return true;
}

static bool require_certificates(Context *c, Options *o) {
    const RequiredProofs *set=o->required;
    unsigned checked;
    int rc = o->entry ? project_replay(c,o,&checked) : replay_required(c,set,&checked);
    const char *result = rc==2 ? "tool failure" : rc ? "rejected" : "checked";
    if (o->json) {
        /* Names are ASCII identifiers. Keep the original single-function
         * report and make unattempted obligations explicit for a set. */
        size_t size=192;
        for (unsigned i=0; i<set->count; ++i)
            size+=strlen(set->function[i])+96+(set->rule[i] ? strlen(set->rule[i])+24 : 0);
        char *fields=arena_alloc(c,size);
        size_t used=snprintf(fields,size,",\"certificate\":\"%s\",\"scope\":\"typed-ast\","
                                        "\"whole_program\":false,\"native_code\":false",result);
        if (set->count==1) {
            used+=snprintf(fields+used,size-used,",\"function\":\"%s\"",set->function[0]);
            if (set->rule[0])
                snprintf(fields+used,size-used,",\"requiredRule\":\"%s\"",set->rule[0]);
        } else {
            used+=snprintf(fields+used,size-used,",\"certificates\":[");
            for (unsigned i=0; i<set->count; ++i) {
                const char *status=i<checked ? "checked" : i==checked ? result : "skipped";
                used+=snprintf(fields+used,size-used,"%s{\"function\":\"%s\",\"status\":\"%s\"",
                               i?",":"",set->function[i],status);
                if (set->rule[i])
                    used+=snprintf(fields+used,size-used,",\"requiredRule\":\"%s\"",set->rule[i]);
                fields[used++]='}';
            }
            strcpy(fields+used,"]");
        }
        c->json_fields = fields;
    }
    if (!rc) return true;
    const char *name=set->function[checked];
    Node *fn = find_function(c,name);
    diagnose(c,fn ? fn->span : (Span){c->modules->source,0,0},"E0700",
             "Required certificate %s for %s",result,name);
    if (rc==2) c->failed = true;
    return false;
}

static Program *compile_candidate(Context *c, Options *o, FILE *report, bool standalone,
                                  bool *same_interface) {
    if (same_interface) *same_interface=false;
    if (!elaborate(c,o)) return NULL;
    bool reuse = o->previous && compatible(o->previous, c);
    verify(c, reuse ? o->previous : NULL, o->strict, o->timeout, report, o->json);
    if (c->errors || c->failed) return NULL;
    /* Standalone checks gate lowering itself, including every native cache
     * lookup. Live sessions replay separately after interface compatibility. */
    if (standalone && o->required && !require_certificates(c,o)) return NULL;
    if (o->phase && clock_gettime(CLOCK_MONOTONIC,&o->phase[2])) return NULL;
    /* Proof reuse still requires full compatibility. Only an editor can
     * undo a helper insertion, since it publishes no callable handles. */
    EditKind edit=EDIT_BODY;
    bool editor=o->overlay && !o->entry;
    if (!reuse && o->previous && o->cache && (o->extend || editor)) {
        if (structural_edit(o->previous,c,EDIT_HELPERS) ||
            (editor && structural_edit(c,o->previous,EDIT_HELPERS))) edit=EDIT_HELPERS;
        else if (editor && structural_edit(o->previous,c,EDIT_CONSTANTS)) edit=EDIT_CONSTANTS;
    }
    Program *prior = reuse || edit!=EDIT_BODY ? o->cache : NULL;
    bool pin = prior && (edit!=EDIT_BODY || prior->pinned);
    Program *p=lower(c,prior,pin ? o->previous->modules : NULL,edit);
    /* Verification and lowering annotate the checked tree without changing
     * its interface. Reuse this decision only for this exact comparison. */
    if (same_interface && p) *same_interface=reuse;
    return p;
}

Program *compile(Context *c, Options *o, FILE *report) {
    return compile_candidate(c,o,report,false,NULL);
}

Program *compile_update(Context *c, Options *o, bool *same_interface) {
    return compile_candidate(c,o,NULL,false,same_interface);
}

Program *compile_verified_update(Context *c, Options *o, bool *same_interface) {
    return compile_candidate(c,o,NULL,true,same_interface);
}

Node *find_function(Context *c, const char *name) {
    for (Node *n = c->modules->decls; n; n = n->next)
        if (n->kind == N_FUNC && !node_extra(n)->generic_origin && EQS(n->name,name)) return n;
    return NULL;
}

bool scalar(Type *t, const char *s, uint64_t *result) {
    if (t->kind == TY_BOOL) {
        *result = EQS(s,"true");
        return *result || EQS(s,"false");
    }
    if (t->kind != TY_INT || !*s) return false;
    bool neg = *s == '-';
    if (neg && !t->is_signed) return false;
    if (neg) ++s;
    if (*s < '0' || *s > '9') return false;
    char *end;
    errno = 0;
    uint64_t x = strtoull(s, &end, 10);
    uint64_t mask = UINT64_MAX >> (64-t->bits);
    if (*end || errno || x > (t->is_signed ? mask/2+neg : mask)) return false;
    *result = (neg ? -x : x) & mask;
    return true;
}

int invoke(Context *c, Node *fn, int argc, char **argv, bool run) {
    if (!fn) { fputs("c100: unknown function\n", stderr); return 2; }
    uint64_t *args = arena_alloc(c, sizeof(*args)*(size_t)argc);
    int i = 0;
    for (Node *p = node_extra(fn)->params; p; p = p->next) {
        if (i >= argc || !scalar(p->type, argv[i], &args[i])) {
            fprintf(stderr, "c100: expected argument %s of type %s\n", p->name, p->type->name);
            return 2;
        }
        ++i;
    }
    Type *t = fn->type->elem;
    if (argc != i || (t->kind != TY_INT && t->kind != TY_BOOL && t->kind != TY_VOID)) {
        fputs("c100: expected matching scalar interface\n", stderr); return 2;
    }
    Outcome result = evaluate(c, fn, args, UINT64_MAX);
    if (result.trap < 0) return 2;
    if (result.trap) {
        fprintf(stderr, "T%04d at [%zu,%zu)\n", result.trap, (size_t)result.span.start, (size_t)result.span.end);
        return 101;
    }
    uint64_t x = result.value;
    if (run) return x & 255;
    if (t->kind == TY_BOOL) puts(x ? "true" : "false");
    else if (t->kind == TY_VOID) puts("void");
    else if (t->is_signed && x >> (t->bits-1)) printf("-%" PRIu64 "\n", -x & (UINT64_MAX >> (64-t->bits)));
    else printf("%" PRIu64 "\n", x);
    return fflush(stdout) || ferror(stdout) ? 2 : 0;
}

static int usage(FILE *stream) {
    fputs("usage: c100 check FILE [--json] [--root DIR] [--locked PATH] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 check --project DIR [--locked LOCKDIR]\n"
          "       c100 check --project DIR --entry [--json] [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 lock FILE [--root DIR] -o PATH\n"
          "       c100 lock --project DIR [--entry] (-o NEW_LOCKDIR | --verify LOCKDIR)\n"
          "       c100 build --project DIR -o PATH [--opt 0|2] [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 run --project DIR [--print-result] [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 check|lock|build FILE --freestanding [--target TRIPLE] ...\n"
          "       c100 rebuild [--sanitize] | bootstrap [--verify]\n"
          "       c100 ci [--plan]\n"
          "       c100 dist [--check]\n"
          "       c100 package [--manifest|--check-manifest|--gzip|--verify]\n"
          "       c100 c-header FILE\n"
          "       c100 build FILE --c-imports ADAPTER.c [--c-object PATH] --opt 0|2 -o PATH\n"
          "       c100 build FILE --c-api -o NEWDIR [--export NAME]... [--opt 0|2]\n"
          "       c100 build FILE -o PATH [--locked PATH] [--require-cert FUNCTION[@RULE] ARTIFACT]... [--opt 0|2] [--cache DIR | --host FILE.c | --shared | --freestanding]\n", stream);
    fputs("       c100 prove FILE --certificate-coverage --json [--strict]\n"
          "       c100 prove --project DIR --entry [--locked LOCKDIR] [--strict] [--timeout MS] [--json]\n"
          "       c100 prove --project DIR --certificate-coverage --json [--locked LOCKDIR]\n"
          "       c100 prove FILE --certify FUNCTION -o ARTIFACT [--proof-cache DIR] [--strict] [--json]\n"
          "       c100 replay-proof FILE FUNCTION ARTIFACT [--json]\n"
          "       c100 prove FILE [--exhaustive FUNCTION] [--strict] [--timeout MS] [--json]\n"
          "       c100 run|build FILE --async FUNCTION [--input-hex HEX | --stdin | --input-file [PATH] | --input-tcp [FD]] ...\n"
          "       c100 schedule FILE FUNCTION [--seed N] [--runs N] [--steps N] [--save PATH | --replay PATH]\n"
          "       c100 serve --project DIR --session NAME [--watch] [--locked LOCKDIR] [--extend] [--require-cert FUNCTION[@RULE] ARTIFACT | --derive-cert FUNCTION[@RULE]]... [--native [--llvm-lib ABS_PATH]]\n"
          "       c100 serve FILE --session NAME [--watch] [--extend] [--root DIR] [--require-cert FUNCTION[@RULE] ARTIFACT | --derive-cert FUNCTION[@RULE]]... [--native [--llvm-lib ABS_PATH]]\n"
          "       c100 client NAME COMMAND [ARGS...]\n"
          "       c100 bench --project DIR --replace FROM TO [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT | --derive-cert FUNCTION[@RULE]]... [--native [--llvm-lib ABS_PATH]] [--samples N] [--warmup N] --call FUNCTION [ARGS...]\n"
          "       c100 bench FILE --replace FROM TO [--native [--llvm-lib ABS_PATH]] [--samples N] [--warmup N] [--root DIR] [--locked PATH] --call FUNCTION [ARGS...]\n"
          "       c100 watch --project DIR [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]... [--extend] [--native [--llvm-lib ABS_PATH]] [--call FUNCTION ARGS... | --step FUNCTION]\n"
          "       c100 watch FILE [--extend] [--native [--llvm-lib ABS_PATH]] [--root DIR] [--require-cert FUNCTION[@RULE] ARTIFACT]... [--call FUNCTION ARGS... | --step FUNCTION]\n"
          "       c100 live FILE [--extend] [--native [--llvm-lib ABS_PATH]] [--require-cert FUNCTION[@RULE] ARTIFACT | --derive-cert FUNCTION[@RULE]]...\n"
          "       c100 run FILE [--print-result] [--locked PATH] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 ir|llvm|tokens|index FILE\n"
          "       c100 fuzz --project DIR FUNCTION [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]... [--runs N] [--seed N] [--fuel N] [--from WITNESS] [--save NEW_WITNESS]\n"
          "       c100 replay --project DIR WITNESS [--locked LOCKDIR] [--require-cert FUNCTION[@RULE] ARTIFACT]...\n"
          "       c100 eval|fuzz FILE FUNCTION [--locked PATH] ... | replay FILE WITNESS [--locked PATH]\n"
          "       c100 search|describe|examples|capabilities ...\n"
          "       c100 test [FILE | --lint | --examples | --stage 0|1|2|3|all]\n"
          "       c100 test --project DIR [--async NAME [--input-hex HEX]] [--locked LOCKDIR] [--stage 0|1|2|3|all]\n"
          "       c100 mcp [ROOT]\n"
          "       c100 fmt FILE [--check]\n"
          "       c100 fmt --project DIR --check [--locked LOCKDIR]\n"
          "       c100 doc FILE [--root DIR] [--locked PATH]\n"
          "       c100 doc --project DIR [--locked LOCKDIR]\n"
          "       c100 status ...\n"
          "       c100 lsp [--project DIR [--locked LOCKDIR]]\n", stream);
    return 2;
}

static int stage_number(const char *arg) {
    if (EQS(arg,"all")) return ACCEPT_ALL;
    return strlen(arg)==1 && *arg>='0' && *arg<='3' ? *arg-'0' : -1;
}

bool add_requirement(Context *c, RequiredProofs *set, const char *function, const char *path) {
    if (set->count==REQUIRED_LIMIT) return false;
    char *name=arena_str(c,function);
    char *rule=strchr(name,'@');
    if (rule) {
        *rule++=0;
        if (!certificate_rule(rule)) return false;
    }
    if (!*name || (*name>='0' && *name<='9') ||
        name[strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")] ||
        (path && (!*path || !strncmp(path,"--",2)))) return false;
    for (unsigned j=0; j<set->count; ++j)
        if (EQS(set->function[j],name)) return false;
    set->rule[set->count]=rule;
    set->function[set->count]=name;
    set->artifact[set->count++]=path;
    return true;
}

/* A project proof must name its entry. The C100 planner resolves the
 * entry and lock, exactly as for check and build. Hold even text output
 * until the project snapshot is revalidated. */
static int prove_entry(Context *c, Context *inputs, int argc, char **argv) {
    Options o={.opt="0",.executable=true,.timeout=-1};
    const char *locks=NULL;
    if (!*argv[3]) return usage(stderr);
    for (int i=5;i<argc;++i) {
        if (EQS(argv[i],"--json") && !o.json) o.json=true;
        else if (EQS(argv[i],"--strict") && !o.strict) o.strict=true;
        else if (EQS(argv[i],"--locked") && !locks && i+1<argc && *argv[i+1])
            locks=argv[++i];
        else if (EQS(argv[i],"--timeout") && o.timeout==-1 && i+1<argc) {
            char *end;
            errno=0;
            o.timeout=strtol(argv[++i],&end,10);
            if (errno || *end || !*argv[i] || o.timeout<0) return usage(stderr);
        } else return usage(stderr);
    }
    int status=project_entry(c,inputs,&o,argv[3],locks);
    if (status) {
        if (status==2) c->failed=true;
        print_diagnostics(c,o.json);
        return status;
    }
    char *text=NULL;
    size_t bytes=0;
    FILE *out=open_memstream(&text,&bytes);
    if (!out) { perror("c100: proof report"); return 2; }
    Program *p=compile_candidate(c,&o,out,true,NULL);
    int failed=ferror(out);
    if (fclose(out) || failed || c->failed ||
        !(p ? project_entry_current(c,&o) : project_rejection_current(c,&o))) {
        c->failed=true;
        c->json_fields=NULL;
        fputs("c100: could not publish a current project proof report\n",stderr);
    } else if (bytes && fwrite(text,1,bytes,stdout)!=bytes) c->failed=true;
    free(text);
    print_diagnostics(c,o.json);
    return c->failed || ferror(stdout) ? 2 : c->errors ? 1 : 0;
}

static int driver(Context *c, Context *inputs, int argc, char **argv) {
    if (argc < 2) return usage(stderr);
    const char *cmd = argv[1];
    if (EQS(cmd,"--help")) { usage(stdout); return 0; }
    if (EQS(cmd,"bench")) return bench_tool(c,argc,argv);
    if (EQS(cmd,"--version")) { puts("c100 " C100_VERSION " (stage 0, " C100_TARGET ")"); return 0; }
    if (EQS(cmd,"prove") && argc>=3 && EQS(argv[2],"--project")) {
        if (argc>=5 && EQS(argv[4],"--entry")) return prove_entry(c,inputs,argc,argv);
        if (argc<6 || !*argv[3]) return usage(stderr);
        bool scan=false, json=false;
        char *locks=NULL;
        for (int i=4; i<argc; ++i) {
            if (EQS(argv[i],"--certificate-coverage") && !scan) scan=true;
            else if (EQS(argv[i],"--json") && !json) json=true;
            else if (EQS(argv[i],"--locked") && !locks && i+1<argc && *argv[i+1])
                locks=argv[++i];
            else return usage(stderr);
        }
        return scan && json ? project_coverage(c,argv[3],locks) : usage(stderr);
    }
    if (EQS(cmd,"doc") && argc>=3 && EQS(argv[2],"--project")) {
        if ((argc!=4 && argc!=6) || !*argv[3] ||
            (argc==6 && (!EQS(argv[4],"--locked") || !*argv[5]))) return usage(stderr);
        char *locks=argc==6 ? argv[5] : NULL;
        return project_docs(c,argv[3],locks);
    }
    if (EQS(cmd,"lock") && argc>=3 && EQS(argv[2],"--project")) {
        bool entry=argc==7 && (EQS(argv[4],"--entry") || EQS(argv[6],"--entry"));
        int at=entry && EQS(argv[4],"--entry") ? 5 : 4;
        if ((!entry && argc!=6) || !*argv[3] || !*argv[at+1] ||
            (!EQS(argv[at],"-o") && !EQS(argv[at],"--verify"))) return usage(stderr);
        return project_locks(c,argv[3],argv[at+1],EQS(argv[at],"--verify"),entry);
    }
    if (EQS(cmd,"fmt")) {
        if (argc>=3 && EQS(argv[2],"--project")) {
            if (argc<5 || !*argv[3]) return usage(stderr);
            bool check=false;
            char *locks=NULL;
            for (int i=4; i<argc; ++i) {
                if (EQS(argv[i],"--check") && !check) check=true;
                else if (EQS(argv[i],"--locked") && !locks && i+1<argc && *argv[i+1])
                    locks=argv[++i];
                else return usage(stderr);
            }
            return check ? project_format(c,argv[3],locks) : usage(stderr);
        }
        if (argc==4 && EQS(argv[3],"--check") && *argv[2]) return check_file_format(c,argv[2]);
        if (argc==3) return format_source(c,argv[2]);
        if (argc==4 && EQS(argv[2],"--json")) return format_source(c,argv[3]);
        if (argc==4 && (EQS(argv[2],"--") || EQS(argv[3],"--json"))) return format_source(c,argv[2]);
        return usage(stderr);
    }
    if (argc>=5 && argv[2][0]!='-' && EQS(argv[3],"--locked")) {
        if (EQS(cmd,"test")) cmd="run";
        else if (EQS(cmd,"status")) cmd="index";
    }
    if (EQS(cmd,"test")) {
        if (argc>=3 && EQS(argv[2],"--project")) {
            if (argc<4 || !*argv[3]) return usage(stderr);
            int stage=-1;
            char *locks=NULL, *task=NULL, *script=NULL;
            for (int i=4; i<argc; i+=2) {
                if (i+1>=argc || (!*argv[i+1] && !EQS(argv[i],"--input-hex"))) return usage(stderr);
                if (EQS(argv[i],"--locked") && !locks) locks=argv[i+1];
                else if (EQS(argv[i],"--async") && !task) task=argv[i+1];
                else if (EQS(argv[i],"--input-hex") && !script) script=argv[i+1];
                else if (EQS(argv[i],"--stage") && stage<0) {
                    stage=stage_number(argv[i+1]);
                    if (stage<0) return usage(stderr);
                } else return usage(stderr);
            }
            if (script && !task) return usage(stderr);
            return project_tests(c,argv[3],locks,stage,task,script);
        }
        if (argc==2 || (argc==3 && EQS(argv[2],"--json"))) return acceptance(c,0,false);
        if (argc==3 && EQS(argv[2],"--examples")) return discovery_tool(c,argc,argv);
        if (argc==3 && EQS(argv[2],"--lint")) return acceptance(c,0,true);
        if (argc==4 && EQS(argv[2],"--stage") && stage_number(argv[3])>=0)
            return acceptance(c,stage_number(argv[3]),false);
        if (argc==4 && (EQS(argv[2],"--") || EQS(argv[2],"--json"))) {
            argv[2] = argv[3];
            argc = 3;
        } else if (argc==4 && EQS(argv[3],"--json")) argc = 3;
        else if (argc!=3 || argv[2][0]=='-') return usage(stderr);
        cmd="run";
    }
    if (argc==3 && argv[2][0]!='-' && EQS(cmd,"status")) cmd="index";
    if (EQS(cmd,"search") || EQS(cmd,"describe") || EQS(cmd,"examples") ||
        EQS(cmd,"capabilities") || EQS(cmd,"status")) return discovery_tool(c,argc,argv);
    if (EQS(cmd,"schedule")) return explore_tool(c,argc,argv);
    if (EQS(cmd,"mcp")) return argc<=3 ? mcp_server(c,argc==3 ? argv[2] : ".") : usage(stderr);
    if (EQS(cmd,"lsp")) {
        if (argc==2) return lsp_server(c,NULL,NULL);
        if ((argc!=4 && argc!=6) || !EQS(argv[2],"--project") || !*argv[3] ||
            (argc==6 && (!EQS(argv[4],"--locked") || !*argv[5]))) return usage(stderr);
        return lsp_server(c,argv[3],argc==6 ? argv[5] : NULL);
    }
    if (EQS(cmd,"rebuild")) {
        if (argc==2) return rebuild_tool(c,false);
        if (argc==3 && EQS(argv[2],"--sanitize")) return rebuild_tool(c,true);
        return usage(stderr);
    }
    if (EQS(cmd,"ci")) {
        if (argc==2 || (argc==3 && EQS(argv[2],"--plan"))) return ci_tool(c,argc==3);
        return usage(stderr);
    }
    if (EQS(cmd,"dist")) {
        if (argc==2 || (argc==3 && EQS(argv[2],"--check"))) return dist_tool(c,argc==3);
        return usage(stderr);
    }
    if (EQS(cmd,"package")) {
        if (argc==2) return package_tool(c,PACKAGE_TAR);
        if (argc==3 && EQS(argv[2],"--manifest")) return manifest_tool(c,false);
        if (argc==3 && EQS(argv[2],"--check-manifest")) return manifest_tool(c,true);
        if (argc==3 && EQS(argv[2],"--gzip")) return package_tool(c,PACKAGE_GZIP);
        if (argc==3 && EQS(argv[2],"--verify")) return package_tool(c,PACKAGE_VERIFY);
        return usage(stderr);
    }
    if (EQS(cmd,"bootstrap")) {
        if (argc==2 || (argc==3 && EQS(argv[2],"--verify"))) return bootstrap_tool(argc==3);
        return usage(stderr);
    }
    if (argc < 3) return usage(stderr);
    bool build = EQS(cmd,"build"), proof = EQS(cmd,"prove"), run = EQS(cmd,"run");
    if (EQS(cmd,"client")) return argc<4 ? usage(stderr) : session_client(argv[2],argc-3,argv+3);
    bool watching = EQS(cmd,"watch"), serving = EQS(cmd,"serve"), automatic = false;
    bool interactive = watching || serving || EQS(cmd,"live");
    const char *session = NULL;
    const char *action = NULL;
    bool eval = EQS(cmd,"eval"), fuzz = EQS(cmd,"fuzz") || EQS(cmd,"replay");
    bool replay = EQS(cmd,"replay-proof"), coverage=false;
    const char *certify = NULL, *evidence = NULL, *proof_cache = NULL;
    if (replay) {
        if (argc<5) return usage(stderr);
        certify=argv[3];
        evidence=argv[4];
    }
    bool print_result = false, interop = false, header = EQS(cmd,"c-header");
    CExports exports = {0};
    bool locking = EQS(cmd,"lock");
    bool profile = locking || build || EQS(cmd,"check");
    if (!header && !replay && !locking && !EQS(cmd,"doc") && !serving && !watching && !build && !proof && !run && !eval && !fuzz && !EQS(cmd,"check") &&
        !EQS(cmd,"index") && !EQS(cmd,"live") && !EQS(cmd,"ir") && !EQS(cmd,"llvm") && !EQS(cmd,"tokens")) return usage(stderr);
    RequiredProofs required={0};
    Options o = {.file=argv[2], .opt="0", .timeout=-1};
    if (EQS(cmd,"doc") || EQS(cmd,"index")) o.json = true;
    const char *finite = NULL, *async = NULL, *hex = NULL;
    uint64_t seed = 0;
    unsigned steps = 10000;
    bool trace = false, configured = false, use_stdin = false, file_input = false, tcp_input = false;
    const char *input_path = NULL;
    bool checking=EQS(cmd,"check");
    bool project=(run || build || checking || watching || serving || fuzz) && EQS(argv[2],"--project");
    bool entry=false, optimized=false;
    char *lock_path=NULL;
    if (project && (argc<4 || !*argv[3])) return usage(stderr);
    if ((eval || fuzz) && argc < (project ? 5 : 4)) return usage(stderr);
    /* Positional calls and witness commands keep their existing grammar.
     * Consume project options immediately after the function or witness. */
    if (eval || (fuzz && !project)) {
        while (argc>4 && (EQS(argv[4],"--locked") || EQS(argv[4],"--root"))) {
            const char **field = EQS(argv[4],"--locked") ? &o.locked : &o.root;
            if (*field || argc<6 || !*argv[5]) return usage(stderr);
            *field = argv[5];
            memmove(argv+4,argv+6,(size_t)(argc-5)*sizeof *argv);
            argc -= 2;
        }
        if (fuzz && o.locked)
            for (int i=4; i+1<argc; ++i)
                if (EQS(argv[i],"--save") && same_file(argv[i+1],o.locked)) return usage(stderr);
    }
    FuzzPlan *plan=NULL;
    if (fuzz) {
        if (project) o.live_project=argv[3];
        int first=project ? 4 : 3;
        plan=fuzz_plan(c,&o,EQS(cmd,"replay"),argc-first,argv+first);
        if (!plan) return 2;
    }
    for (int i=project ? 4 : replay ? 5 : 3; !eval && !fuzz && i<argc; i++) {
        char *arg = argv[i];
        if (checking && project && EQS(arg,"--entry") && !entry) entry=true;
        else if ((proof || replay || checking || EQS(cmd,"doc")) && EQS(arg,"--json") &&
                 (!project || !o.json)) o.json=true;
        else if ((run || (build && !project)) && EQS(arg,"--print-result") && !print_result)
            print_result=true;
        else if (!locking && !EQS(cmd,"tokens") && EQS(arg,"--locked") && !lock_path &&
                 i+1<argc && *argv[i+1]) lock_path=argv[++i];
        else if ((build || locking) && EQS(arg,"-o") && i+1<argc && !o.output) o.output=argv[++i];
        else if (build && EQS(arg,"--opt") && i+1<argc && (!project || !optimized)) {
            o.opt=argv[++i];
            optimized=true;
        }
        else if (((interactive || build || run || checking) && EQS(arg,"--require-cert")) ||
                 ((serving || EQS(cmd,"live")) && EQS(arg,"--derive-cert"))) {
            bool derive=EQS(arg,"--derive-cert");
            if (argc-i < (derive ? 2 : 3)) return usage(stderr);
            const char *name=argv[++i];
            const char *path=derive ? NULL : argv[++i];
            if (!add_requirement(c,&required,name,path)) return usage(stderr);
            o.required=&required;
        }
        /* Project entries share the ordinary option grammar above. Never
         * accept a second root, alternate ABI, hook or implicit entry. */
        else if (project && !watching && !serving) return usage(stderr);
        else if (!project && EQS(arg,"--root") && i+1<argc && !o.root) o.root = argv[++i];
        else if (proof && EQS(arg,"--proof-cache") && !proof_cache && i+1<argc && *argv[i+1])
            proof_cache=argv[++i];
        else if (proof && EQS(arg,"--certificate-coverage") && !coverage) coverage=true;
        else if (proof && EQS(arg,"--certify") && i+1<argc && !certify) certify=argv[++i];
        else if (proof && EQS(arg,"-o") && i+1<argc && !evidence) evidence=argv[++i];
        else if (proof && EQS(arg,"--exhaustive") && i+1<argc && !finite) finite = argv[++i];
        else if (proof && EQS(arg,"--strict")) o.strict = true;
        else if (proof && EQS(arg,"--timeout") && i+1<argc) {
            char *end;
            errno = 0;
            o.timeout = strtol(argv[++i],&end,10);
            if (errno || *end || !*argv[i] || o.timeout<0) return usage(stderr);
        } else if ((build || run) && EQS(arg,"--async") && i+1<argc && !async) async = argv[++i];
        else if ((build || run) && EQS(arg,"--input-hex") && i+1<argc && !hex) hex = argv[++i];
        else if ((build || run) && !file_input && !tcp_input &&
                 (EQS(arg,"--input-file") || EQS(arg,"--input-tcp"))) {
            tcp_input = EQS(arg,"--input-tcp");
            file_input = !tcp_input;
            if (run) {
                if (i+1>=argc || !*argv[i+1] || !strncmp(argv[i+1],"--",2)) return usage(stderr);
                input_path = argv[++i];
            }
        }
        else if ((build || run) && EQS(arg,"--stdin") && !use_stdin) use_stdin = true;
        else if (run && EQS(arg,"--trace")) trace = true;
        else if (run && (EQS(arg,"--seed") || EQS(arg,"--steps")) && i+1<argc) {
            char *end;
            errno = 0;
            uint64_t value = strtoull(argv[++i],&end,10);
            if (errno || *end || *argv[i]<'0' || *argv[i]>'9') return usage(stderr);
            if (EQS(arg,"--seed")) seed=value;
            else if (value && value<=10000) steps=(unsigned)value;
            else return usage(stderr);
            configured=true;
        }
        else if (build && EQS(arg,"--cache") && i+1<argc && !o.cache_dir) o.cache_dir = argv[++i];
        else if (build && EQS(arg,"--c-imports") && !o.c_imports && i+1<argc) o.c_imports=argv[++i];
        else if (build && EQS(arg,"--c-object") && !o.c_object && i+1<argc) o.c_object=argv[++i];
        else if (build && EQS(arg,"--host") && i+1<argc) o.host = argv[++i];
        else if (profile && EQS(arg,"--freestanding")) o.core = true;
        else if (profile && EQS(arg,"--target") && i+1<argc && !o.target) o.target = argv[++i];
        else if (build && EQS(arg,"--shared")) o.shared = true;
        else if (build && EQS(arg,"--c-api") && !interop) interop = true;
        else if (build && EQS(arg,"--export") && exports.count<C_API_EXPORTS &&
                 i+1<argc && *argv[i+1]) {
            const char *name=argv[++i];
            for (unsigned j=0; j<exports.count; ++j)
                if (EQS(name,exports.names[j])) return usage(stderr);
            exports.names[exports.count++]=name;
        }
        else if (serving && EQS(arg,"--watch") && !automatic) automatic=true;
        else if (serving && EQS(arg,"--session") && !session && i+1<argc) session = argv[++i];
        else if (interactive && EQS(arg,"--extend") && !o.extend) o.extend = true;
        else if (interactive && EQS(arg,"--native")) o.shared = true;
        else if (interactive && EQS(arg,"--llvm-lib") &&
                 i+1<argc && !o.llvm_lib && argv[i+1][0]=='/') o.llvm_lib = argv[++i];
        else if (watching && (EQS(arg,"--call") || EQS(arg,"--step")) && i+1<argc) {
            if (argc-i>258 || (EQS(arg,"--step") && i+2!=argc)) return usage(stderr);
            size_t size = 6;
            for (int j=i+1; j<argc; ++j) {
                if (!*argv[j] || (project && !strncmp(argv[j],"--",2)) || EQS(argv[j],"--require-cert") ||
                    EQS(argv[j],"--derive-cert") || strpbrk(argv[j]," \t\r\n"))
                    return usage(stderr);
                size += strlen(argv[j])+1;
            }
            char *line = arena_alloc(c,size);
            strcpy(line,arg+2);
            while (++i < argc) { strcat(line," "); strcat(line,argv[i]); }
            action = line;
        }
        else return usage(stderr);
    }
    if (project && checking && !entry) {
        if (o.json || o.required) return usage(stderr);
        return project_checks(c,argv[3],lock_path);
    }
    o.inspect_c = header || checking || EQS(cmd,"index") || EQS(cmd,"doc");
    if (o.c_object && (!o.c_imports || !*o.c_object)) return usage(stderr);
    if (o.c_imports && (!*o.c_imports || o.host || o.shared || o.core || o.cache_dir ||
                        o.required || async || project || interop || lock_path || o.locked))
        return usage(stderr);
    if (exports.count && !interop) return usage(stderr);
    if (interop && (o.host || o.cache_dir || o.shared || o.core || async || print_result))
        return usage(stderr);
    if (lock_path) o.locked=lock_path;
    if (build && (!o.output || !*o.output || (o.shared && o.host) || (o.core && (o.host || o.shared)) ||
                  (!EQS(o.opt,"0") && !EQS(o.opt,"2")))) return usage(stderr);
    if (project && (watching || serving)) o.live_project=argv[3];
    else if (project) {
        int status=project_entry(c,inputs,&o,argv[3],o.locked);
        if (status) {
            if (status==2) c->failed=true;
            print_diagnostics(c,o.json);
            return status;
        }
    }
    if (o.target && (!o.core || (!EQS(o.target,C100_AARCH64) && !EQS(o.target,C100_TARGET)))) {
        fputs("c100: --target requires --freestanding and " C100_AARCH64 " or " C100_TARGET "\n",stderr);
        return 2;
    }
    if (o.required) {
        if (o.host || (o.target && !EQS(o.target,C100_TARGET))) {
            fputs("c100: --require-cert requires " C100_TARGET " without --host\n",stderr);
            return 2;
        }
        struct stat dst, artifact;
        if (o.output && !stat(o.output,&dst)) {
            for (unsigned i=0; i<o.required->count; ++i)
                if (o.required->artifact[i] && !stat(o.required->artifact[i],&artifact) && dst.st_dev==artifact.st_dev &&
                    dst.st_ino==artifact.st_ino) {
                    fputs("c100: output would overwrite required certificate\n",stderr);
                    return 2;
                }
        }
    }
    if (coverage || certify || evidence || proof_cache) {
        if (coverage) {
            if (!o.json || certify || evidence || proof_cache || finite || o.timeout!=-1) return usage(stderr);
        } else if (!certify || !*certify || !evidence || !*evidence || finite || o.timeout!=-1 ||
            (!replay && o.locked && same_file(o.locked,evidence))) return usage(stderr);
        /* Replay needs checked bindings, never a solver verdict or lowered
         * program. Ordinary mandatory gates still apply during issuance. */
        if (elaborate(c,&o)) {
            if (!replay) verify(c,NULL,o.strict,o.timeout,NULL,false);
            if (!c->failed && !c->errors)
                return coverage ? certificate_coverage(c) : certificate(c,certify,evidence,replay,o.json,proof_cache);
        }
        print_diagnostics(c,o.json);
        return c->failed ? 2 : 1;
    }
    if (locking && (!o.output || !*o.output)) return usage(stderr);
    if (o.locked && (o.host || (o.output && same_file(o.output,o.locked)))) return usage(stderr);
    bool hosted_input = use_stdin || file_input || tcp_input;
    if (print_result && (trace || hosted_input || o.shared || o.host || o.cache_dir || o.core)) return usage(stderr);
    if (use_stdin && (file_input || tcp_input)) return usage(stderr);
    if (hosted_input && (!async || trace || hex)) return usage(stderr);
    if ((!async && (trace || hex)) || (!trace && configured)) return usage(stderr);
    if (o.cache_dir && (!*o.cache_dir || async || o.shared || o.core || o.host)) return usage(stderr);
    if (async && (o.shared || o.core || o.host)) return usage(stderr);
    o.executable = !async && (o.live_project || entry || run || (build && !o.shared && !o.core && !interop));
    if (o.llvm_lib && !o.shared) return usage(stderr);
    if (serving) return session ? serve(&o,session,automatic) : usage(stderr);
    if (watching) return watch(&o,action);
    if (EQS(cmd,"live")) return live(&o);
    if (EQS(cmd,"tokens")) dump_tokens(c, load_source(c,o.file), stdout);
    else {
        /* Finite-domain verification has a selected root. The ordinary
         * mandatory obligations still gate lowering of the whole program. */
        bool strict = o.strict;
        if (finite) o.strict = false;
        Program *p = compile_candidate(c, &o, proof && !finite ? stdout : NULL,true,NULL);
        if (p) {
            if (project && !project_entry_current(c,&o)) {
                c->failed=true;
                c->json_fields=NULL;
                print_diagnostics(c,o.json);
                return 2;
            }
            if (o.core && !build && !core_profile(c,p,o.target)) {
                print_diagnostics(c,o.json);
                return c->failed ? 2 : 1;
            }
            if (locking) return write_lock(c,o.output,o.target);
            if (async) {
                Node *entry = find_function(c,async);
                if (!entry || !(entry->flags & F_ASYNC) || node_extra(entry)->params ||
                    (!EQS(entry->type->elem->name,"i32") && !EQS(entry->type->elem->name,"u32"))) {
                    diagnose(c,(Span){c->modules->source,0,0},"E0400",
                             "Expected async i32 or u32 entry with no parameters");
                    print_diagnostics(c,false);
                    return 1;
                }
                p->entry = node_extra(entry)->codegen;
                p->print_result = print_result;
                p->use_stdin = use_stdin;
                p->file_input = file_input;
                p->tcp_input = tcp_input;
                p->input_path = input_path;
                if (!set_script(c,p,hex)) return usage(stderr);
                if (run) return drive_entry(c,p,trace,seed,steps);
            }
            if (finite) return exhaustive(c,find_function(c,finite),strict,o.timeout,o.json);
            if (EQS(cmd,"doc")) return document_module(c->modules);
            if (header) return emit_imports(c,stdout,false) ? 0 : 2;
            if (EQS(cmd,"index")) { index_module(c); return 0; }
            if (build) {
                if (interop) return c_api(c,p,&o,&exports);
                p->print_result=print_result;
                return native(c, p, &o);
            }
            if (run || eval) return invoke(c,find_function(c,run?"main":argv[3]),
                                            run?0:argc-4,run?NULL:argv+4,run && !print_result);
            if (fuzz) return fuzz_command(c,&o,plan);
            if (EQS(cmd,"ir")) dump_ir(p,stdout);
            if (EQS(cmd,"llvm")) emit_llvm(p,stdout,false,false,false,NULL);
        }
    }
    print_diagnostics(c,o.json);
    return c->failed || ferror(stdout) ? 2 : c->errors ? 1 : 0;
}

int main(int argc, char **argv) {
    Context c = {0}, inputs={0};
    int status = driver(&c,&inputs,argc,argv);
    context_free(&inputs);
    context_free(&c);
    return status;
}
