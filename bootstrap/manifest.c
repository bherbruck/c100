#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* Only these roots and literal paths are exposed to the C100 tool. No
 * program-supplied name is ever passed to a filesystem operation. */
static const char *const roots[] = {
    "bootstrap", "compiler", "runtime", "tools", "spec", "std",
    "docs", "bench", "examples", "tests"
};
static const char *const fixed[] = {
    "build/c100", "build/stage1", "build/stage2", "build/stage3",
    "build/host.o", "build/runtime.o", "build/shared.o", "build/task.o",
    "Makefile", "README.md", "tools/distribution.txt"
};
enum { BUILD_FILES=8, DISTRIBUTION=10, STAGE_SCRIPT=11 };
enum { MAX_ENTRIES=16384, MAX_PATH=512, MAX_DEPTH=32, LIMIT=65536 };
enum { FIELD=1, BYTE, COMPARE, SWAP, WRITE, READ, REPORT };
typedef struct { const char *name; size_t length; int slot; } Path;
typedef struct {
    Context *ctx;
    Path *paths;
    size_t count, visited, size;
    unsigned char disk[LIMIT];
    ToolOutput out;
    bool check, failed;
} Inventory;

/* File names can contain control bytes. Never copy those into diagnostics. */
static bool problem(const char *message, const char *path) {
    fprintf(stderr,"c100 package: %s: ",message);
    while (*path) {
        unsigned char byte = (unsigned char)*path++;
        if (byte>=32 && byte<=126) fputc(byte,stderr);
        else fprintf(stderr,"\\x%02x",(unsigned)byte);
    }
    fputc('\n',stderr);
    return false;
}

static bool add(Inventory *a, const char *name, int slot) {
    if (a->count>=MAX_ENTRIES) return false;
    a->paths[a->count++] = (Path){arena_str(a->ctx,name),strlen(name),slot};
    return true;
}

static int directory(int parent, const char *name) {
    return openat(parent,name,O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
}

static bool disposable(const char *name) {
    return !strcmp(name,"build") || !strcmp(name,"__pycache__") ||
           !strcmp(name,".git") || !strcmp(name,".c100-cache") ||
           !strcmp(name,".pytest_cache");
}

static bool walk(Inventory *a, int fd, const char *parent, unsigned depth) {
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return false; }
    bool ok = false;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) { ok = !errno; break; }
        const char *part = entry->d_name;
        if (!strcmp(part,".") || !strcmp(part,"..")) continue;
        if (++a->visited>MAX_ENTRIES) break;
        struct stat st;
        if (fstatat(fd,part,&st,AT_SYMLINK_NOFOLLOW)) break;
        char path[MAX_PATH];
        int n = snprintf(path,sizeof path,"%s/%s",parent,part);
        if (n<0 || (size_t)n>=sizeof path) break;
        if (!strcmp(path,fixed[DISTRIBUTION]) && !S_ISREG(st.st_mode)) {
            problem("unsafe manifest",path);
            break;
        }
        if (S_ISDIR(st.st_mode)) {
            if (disposable(part)) continue;
            if (depth>=MAX_DEPTH) break;
            int child = directory(fd,part);
            if (child<0 || !walk(a,child,path,depth+1)) break;
        } else if (!S_ISREG(st.st_mode)) {
            problem("symlink or special file",path);
            break;
        } else if (strcmp(path,fixed[DISTRIBUTION]) &&
                   !add(a,path,!strcmp(path,"bootstrap/stage0.sh") ? STAGE_SCRIPT : -1)) break;
    }
    return !closedir(dir) && ok;
}

static bool inventory(Inventory *a) {
    for (size_t i=0; i<sizeof roots/sizeof *roots; ++i) {
        int fd = directory(AT_FDCWD,roots[i]);
        if (fd<0 && errno==ENOENT && strcmp(roots[i],"tools")) continue;
        if (fd<0) return problem("missing or unsafe source directory",roots[i]);
        if (!walk(a,fd,roots[i],1)) return false;
    }
    /* The stage binaries are expected paths, even before bootstrap. Only
     * inspect the eight named entries in build, never walk its contents. */
    int build = directory(AT_FDCWD,"build");
    if (build<0 && errno!=ENOENT) return problem("unsafe directory","build");
    bool ok = true;
    for (size_t i=0; ok && i<DISTRIBUTION; ++i) {
        const char *path = fixed[i];
        struct stat st;
        if (i<BUILD_FILES && build<0) continue;
        if (fstatat(i<BUILD_FILES ? build : AT_FDCWD,i<BUILD_FILES ? path+sizeof("build/")-1 : path,&st,AT_SYMLINK_NOFOLLOW))
            ok = i<BUILD_FILES && errno==ENOENT;
        else ok = S_ISREG(st.st_mode);
        if (!ok) problem("missing or unsafe release file",path);
    }
    if (build>=0) close(build);
    if (!ok) return false;
    for (size_t i=0; i<sizeof fixed/sizeof *fixed; ++i)
        if (!add(a,fixed[i],(int)i)) return false;
    return true;
}

static int read_manifest(Inventory *a) {
    int dir = directory(AT_FDCWD,"tools");
    if (dir<0) return 2;
    int fd = openat(dir,"distribution.txt",O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    int error = errno;
    close(dir);
    if (fd<0 && error==ENOENT) {
        fputs("c100 package: missing tools/distribution.txt\n",stderr);
        return 1;
    }
    if (fd<0) return 2;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode)) { close(fd); return 2; }
    FILE *f = fdopen(fd,"rb");
    if (!f) { close(fd); return 2; }
    a->size = fread(a->disk,1,LIMIT,f);
    bool ok = a->size<LIMIT && !ferror(f);
    return fclose(f) || !ok ? 2 : 0;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Inventory *a = data;
    uint64_t x = args[0], y = id==WRITE ? 0 : args[1];
    if (a->failed) return UINT32_MAX;
    if (id==FIELD) {
        if (x==0) return (uint32_t)a->count;
        if (x==1) return a->check;
        if (x==2) return 100-sizeof("c100-" C100_VERSION "-linux-x86_64");
        if (y<a->count && x==3) return (uint32_t)a->paths[y].length;
        if (y<a->count && x==4) return (uint32_t)a->paths[y].slot;
    }
    if (id==BYTE && x<a->count)
        return y<a->paths[x].length ? (unsigned char)a->paths[x].name[y] : UINT32_MAX;
    if (id==COMPARE && x<a->count && y<a->count) {
        int cmp = strcmp(a->paths[x].name,a->paths[y].name);
        return cmp<0 ? 0 : cmp>0 ? 2 : 1;
    }
    if (id==SWAP && x<a->count && y<a->count) {
        Path old = a->paths[x];
        a->paths[x] = a->paths[y];
        a->paths[y] = old;
        return 0;
    }
    if (id==WRITE && a->out.size<LIMIT-1) return tool_write(&a->out,x);
    if (id==READ && x==0) return y<a->out.size ? a->out.data[y] : UINT32_MAX;
    if (id==READ && x==1) return y<a->size ? a->disk[y] : UINT32_MAX;
    if (id==REPORT) {
        if (x==2) fprintf(stderr,"c100 package: invalid or unsorted manifest at byte %llu\n",
                         (unsigned long long)y);
        else if (x==3 && y<a->count) problem("invalid or oversized archive path",a->paths[y].name);
        else if (x==4) fputs("c100 package: too many differences\n",stderr);
        else {
            const unsigned char *bytes = x ? a->disk : a->out.data;
            size_t size = x ? a->size : a->out.size;
            if (x>1 || y>=size) return 2;
            const unsigned char *end = memchr(bytes+y,'\n',size-y);
            if (!end) return 2;
            fprintf(stderr,"c100 package: %s in tools/distribution.txt: %.*s\n",
                    x ? "unexpected" : "missing",(int)(end-(bytes+y)),bytes+y);
        }
        return 0;
    }
    a->failed = true;
    return UINT32_MAX;
}

int manifest_tool(Context *ctx, bool check) {
    static const ToolService api[] = {
        [FIELD]={"io_field",2}, [BYTE]={"io_byte",2}, [COMPARE]={"io_compare",2},
        [SWAP]={"io_swap",2}, [WRITE]={"io_write",1}, [READ]={"io_read",2},
        [REPORT]={"io_report",2}, {0}
    };
    Inventory a = {.ctx=ctx,.check=check,.paths=arena_alloc(ctx,MAX_ENTRIES*sizeof(Path))};
    if (!inventory(&a)) {
        fputs("c100 package: cannot scan source tree within limits\n",stderr);
        return 2;
    }
    int status = check ? read_manifest(&a) : 0;
    if (!status) {
        ToolIO io = {.data=&a,.invoke=service};
        status = run_tool(ctx,"../tools/manifest.c100",api,&io);
        if (a.failed || a.out.failed) status = 2;
    }
    if (status==2) fputs("c100 package: cannot process manifest within limits\n",stderr);
    if (check) a.out.size = 0;
    return tool_finish(&a.out,status);
}
