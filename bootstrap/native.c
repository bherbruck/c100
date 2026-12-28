#define _XOPEN_SOURCE 700
#include "driver.h"
#include "../runtime/host.h"
#include <errno.h>
#include <limits.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static int spawn(char **argv) {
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

int adapter(const char *name, int argc, char **argv) {
    Context c = {0};
    char exe[PATH_MAX];
    ssize_t len = readlink("/proc/self/exe", exe, sizeof exe);
    if (len < 0 || len >= (ssize_t)sizeof exe) return 2;
    exe[len] = 0;
    char **cmd = arena_alloc(&c, sizeof(char *)*((size_t)argc+6));
    cmd[0] = "python3";
    cmd[1] = sibling(&c, !strcmp(name,"schedule") ? "../tools/schedule.py" : "../tools/service.py");
    cmd[2] = "--compiler";
    cmd[3] = exe;
    cmd[4] = (char *)name;
    for (int i=0; i<argc; i++) cmd[5+i] = argv[i];
    int r = cmd[1] ? spawn(cmd) : 2;
    context_free(&c);
    return r;
}

static bool host_integer(Type *t) {
    return t->kind == TY_INT && t->bits == 32 && t->is_signed;
}

/* LLVM bridges omit the C100 body, including its guards. Only private,
 * uncontracted stubs for the fixed by-value profile can be replaced. */
static bool host_signatures(Context *c, Program *p) {
    static const struct { const char *name; unsigned arity; } services[] = {
#define SERVICE(name, arity, args) { #name, arity },
        C100_HOST_SERVICES(SERVICE)
#undef SERVICE
    };
    for (Function *f=p->first; f; f=f->next) {
        Node *n = f->decl;
        if (!n->name || strncmp(n->name, "io_", 3)) continue;
        bool valid = n->module == c->modules && !n->flags && !n->clauses &&
                     host_integer(n->type->elem);
        unsigned count = 0;
        for (Node *arg=n->params; arg; arg=arg->next) {
            count++;
            if (!host_integer(arg->type)) valid = false;
        }
        bool found = false;
        for (size_t i=0; i<sizeof services / sizeof *services; ++i)
            if (!strcmp(n->name,services[i].name) && count == services[i].arity)
                found = true;
        if (!valid || !found)
            diagnose(c,n->span,"E0700","Invalid bootstrap host signature for %s",n->name);
    }
    return !c->errors && !c->failed;
}

/* One explicit, pointer-free C100 result. An optional bytes_main entry
 * accepts the caller's immutable bytes as a checked shared slice. */
static bool core_profile(Context *c, Program *p) {
    Node *bytes = find_function(c,"bytes_main");
    if (bytes) {
        Node *arg=bytes->params;
        if (p->entry || !arg || arg->next || arg->type->kind != TY_SLICE ||
            arg->type->flags || strcmp(arg->type->elem->name,"u8") ||
            strcmp(bytes->type->elem->name,"i32")) {
            diagnose(c,bytes->span,"E0400","Expected just i32 bytes_main(slice<u8> input) or i32 main()");
            return false;
        }
        p->entry = bytes->codegen;
    }
    if (!p->entry) {
        diagnose(c,(Span){c->modules->source,0,0},"E0301","Missing freestanding entry main or bytes_main");
        return false;
    }
    for (Function *f=p->first; f; f=f->next)
        for (unsigned i=0; i<f->count; ++i) {
            Ins x=f->code[i];
            if (x.op == K_ALLOC || x.op == K_FREE || x.op == K_MARK || x.op == K_RELEASE) {
                diagnose(c,x.span,"E0600","Freestanding code cannot use allocation, free or arenas");
                return false;
            }
        }
    return true;
}

int native(Context *c, Program *p, Options *o) {
    if (p->tasks && (o->core || o->host)) {
        diagnose(c,(Span){c->modules->source,0,0},"E0600","Async functions require the hosted task runtime");
        print_diagnostics(c,false);
        return 1;
    }
    if ((o->host && !host_signatures(c,p)) || (o->core && !core_profile(c,p))) {
        print_diagnostics(c,false);
        return c->failed ? 2 : 1;
    }
    const char *dest = o->output;
    struct stat src, dst;
    if (!stat(dest, &dst)) {
        if (o->host && !stat(o->host,&src) &&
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
    char parent[PATH_MAX], host[PATH_MAX];
    if (!realpath(dir, parent) || (o->host && !realpath(o->host, host))) {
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
    FILE *file = fopen(ll, "w");
    if (!file) { perror("c100: IR"); goto done; }
    emit_llvm(p, file, o->host != NULL, o->shared, o->core);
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
    if (o->shared) { cmd[6] = "-shared"; cmd[7] = "-fPIC"; }
    if (p->tasks) {
        cmd[8] = sibling(c,"task.o");
        if (!cmd[8]) goto done;
        if (!o->shared) { cmd[6] = cmd[8]; cmd[8] = NULL; }
    }
    if (o->core) {
        cmd[6] = "-ffreestanding";
        cmd[7] = "-nostdlib";
        cmd[8] = "-r";
        cmd[9] = "-fno-stack-protector";
        cmd[10] = "-fPIC";
        cmd[11] = "-fno-builtin";
    }
    if (spawn(cmd) || lstat(out, &dst) || !S_ISREG(dst.st_mode) || !dst.st_size ||
        (!o->core && access(out, X_OK))) {
        fputs("c100: Clang failed to produce the requested output\n", stderr);
        goto done;
    }
    if (rename(out, dest)) { perror("c100: publish"); goto done; }
    rc = 0;
done:
    unlink(ll);
    unlink(out);
    rmdir(tmp);
    return rc;
}
