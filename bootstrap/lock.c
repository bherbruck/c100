#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include "numerical.h"
#include "lock_stream.h"
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { COPY=1, WRITE, NEXT, EDGE, SIZE };
enum { HEADER, NAME, IMPORT, SOURCE };

typedef struct {
    Module *current, *next;
    const char *target;
    Node *edge, *pending;
    LockStream stream;
    bool failed;
} Lock;

static bool copy_field(Lock *l, uint64_t field) {
    if (field==HEADER) return lock_header(&l->stream,l->target);
    if (!l->current) return false;
    if (field==SOURCE) {
        Source *src = l->current->source;
        return lock_transfer(&l->stream,src->data,src->length);
    }
    const char *name = field==NAME ? l->current->name :
        (field==IMPORT && l->edge) ? l->edge->name : NULL;
    return name && lock_transfer(&l->stream,name,strlen(name));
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
        if (lock_transfer(&l->stream,&byte,1)) return 0;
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
    return !status && !l->failed && !l->next && l->stream.size;
}

bool check_lock(Context *ctx, const char *path, const char *target) {
    Lock l = {.next=ctx->modules,.target=target};
    if (lock_open(&l.stream,path)) {
        bool ok = emit(&l);
        int status = lock_complete(&l.stream);
        if (ok && !status) return true;
        if (ok && status==1) {
            diagnose(ctx,(Span){ctx->modules->source,0,0},"E0304",LOCK_DIAGNOSTIC);
            return false;
        }
    }
    fprintf(stderr,"c100: cannot verify dependency lock %s\n",path);
    ctx->failed = true;
    return false;
}

static bool destination(Module *root, const char *path) {
    struct stat output, source;
    if (lstat(path,&output)) return errno==ENOENT;
    if (!S_ISREG(output.st_mode) || proof_input(&output,NULL)) return false;
    for (Module *m=root; m; m=m->next)
        if (stat(m->source->path,&source) ||
            (source.st_dev==output.st_dev && source.st_ino==output.st_ino)) return false;
    return true;
}

/* Takes ownership of a newly created private file descriptor. */
bool write_lock_fd(Context *ctx, int fd, const char *target) {
    Lock l = {.next=ctx->modules,.target=target,.stream={.file=fdopen(fd,"wb"),.writing=true}};
    if (!l.stream.file) { close(fd); return false; }
    bool ok = emit(&l) && !fflush(l.stream.file) && !fsync(fd);
    if (fclose(l.stream.file)) ok = false;
    return ok;
}

int write_lock(Context *ctx, const char *path, const char *target) {
    const char suffix[] = ".tmp.XXXXXX";
    char *tmp = arena_alloc(ctx,strlen(path)+sizeof suffix);
    strcat(strcpy(tmp,path),suffix);
    int fd = mkstemp(tmp);
    if (fd>=0) {
        if (write_lock_fd(ctx,fd,target) && destination(ctx->modules,path) &&
            numerical_current(ctx) && !rename(tmp,path))
            return 0;
        unlink(tmp);
    }
    fprintf(stderr,"c100: cannot publish dependency lock %s\n",path);
    return 2;
}
