#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { COPY=1, WRITE, NEXT, EDGE, SIZE };
enum { HEADER, NAME, IMPORT, SOURCE };
enum { MAX_LOCK=64*1024*1024 };

typedef struct {
    Module *current, *next;
    const char *target;
    Node *edge, *pending;
    FILE *file;
    bool writing, mismatch, failed;
    size_t size;
} Lock;

/* Compare the canonical stream directly. A lock supplies no paths to
 * resolve, lengths to allocate or code to execute. */
static bool transfer(Lock *l, const char *data, size_t size) {
    if (size>MAX_LOCK-l->size) return false;
    l->size += size;
    if (l->writing) return fwrite(data,1,size,l->file)==size;
    char bytes[8192];
    while (size && !l->mismatch) {
        size_t n = size>sizeof bytes ? sizeof bytes : size;
        size_t got = fread(bytes,1,n,l->file);
        if (ferror(l->file)) return false;
        l->mismatch = got!=n || memcmp(bytes,data,n)!=0;
        data += n;
        size -= n;
    }
    return true;
}

static bool copy_field(Lock *l, uint64_t field) {
    if (field==HEADER) {
        char config[256];
        int n = snprintf(config,sizeof config,"C100-lock 1 %s %s ABI=%d effects=%d\n",
                         C100_VERSION,l->target ? l->target : C100_TARGET,C100_RUNTIME_ABI,EFFECT_SUMMARY_VERSION);
        return n>0 && (size_t)n<sizeof config && transfer(l,config,(size_t)n);
    }
    if (!l->current) return false;
    if (field==SOURCE) {
        Source *src = l->current->source;
        return transfer(l,src->data,src->length);
    }
    const char *name = field==NAME ? l->current->name :
        (field==IMPORT && l->edge) ? l->edge->name : NULL;
    return name && transfer(l,name,strlen(name));
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Lock *l = data;
    if (l->failed) return UINT32_MAX;
    if (id==NEXT) {
        l->current = l->next;
        if (!l->current) return 0;
        l->next = l->current->next;
        l->edge = NULL;
        l->pending = l->current->imports;
        return 1;
    }
    if (id==EDGE && l->current) {
        l->edge = l->pending;
        if (!l->edge) return 0;
        l->pending = l->edge->next;
        return 1;
    }
    if (id==SIZE && l->current) return (uint32_t)l->current->source->length;
    if (id==COPY && copy_field(l,args[0])) return 0;
    if (id==WRITE && args[0]<=255) {
        char byte = (char)args[0];
        if (transfer(l,&byte,1)) return 0;
    }
    l->failed = true;
    return UINT32_MAX;
}

static bool emit(Lock *l) {
    static const ToolService api[] = {
        [COPY]={"io_copy",1}, [WRITE]={"io_write",1}, [NEXT]={"io_next",0},
        [EDGE]={"io_edge",0}, [SIZE]={"io_size",0}, {0}
    };
    Context tool = {0};
    ToolIO io = {.data=l,.invoke=service};
    int status = run_tool(&tool,"../tools/lock.c100",api,&io);
    context_free(&tool);
    return !status && !l->failed && !l->next && l->size;
}

bool check_lock(Context *ctx, const char *path, const char *target) {
    struct stat info;
    int fd = open(path,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    Lock l = {.next=ctx->modules,.target=target};
    if (fd>=0 && !fstat(fd,&info) && S_ISREG(info.st_mode)) l.file = fdopen(fd,"rb");
    if (l.file) {
        bool ok = emit(&l);
        if (fgetc(l.file)!=EOF) l.mismatch = true;
        if (ferror(l.file)) ok = false;
        if (fclose(l.file)) ok = false;
        if (ok && !l.mismatch) return true;
        if (ok) {
            diagnose(ctx,(Span){ctx->modules->source,0,0},"E0304",
                     "Project imports, dependency bytes or toolchain configuration differ from lock");
            return false;
        }
    } else if (fd>=0) close(fd);
    fprintf(stderr,"c100: cannot verify dependency lock %s\n",path);
    ctx->failed = true;
    return false;
}

static bool destination(Module *root, const char *path) {
    struct stat output, source;
    if (lstat(path,&output)) return errno==ENOENT;
    if (!S_ISREG(output.st_mode)) return false;
    for (Module *m=root; m; m=m->next)
        if (stat(m->source->path,&source) ||
            (source.st_dev==output.st_dev && source.st_ino==output.st_ino)) return false;
    return true;
}

int write_lock(Context *ctx, const char *path, const char *target) {
    const char suffix[] = ".tmp.XXXXXX";
    char *tmp = arena_alloc(ctx,strlen(path)+sizeof suffix);
    strcat(strcpy(tmp,path),suffix);
    int fd = mkstemp(tmp);
    if (fd>=0) {
        Lock l = {.next=ctx->modules,.target=target,.file=fdopen(fd,"wb"),.writing=true};
        if (l.file) {
            bool ok = emit(&l) && !fflush(l.file) && !fsync(fd);
            if (fclose(l.file)) ok = false;
            if (ok && destination(ctx->modules,path) && !rename(tmp,path)) return 0;
        } else close(fd);
        unlink(tmp);
    }
    fprintf(stderr,"c100: cannot publish dependency lock %s\n",path);
    return 2;
}
