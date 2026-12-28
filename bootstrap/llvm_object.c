#define _GNU_SOURCE
#include "driver.h"
#include "../runtime/runtime.h"
#include <dlfcn.h>
#include <errno.h>
#include <signal.h>
#include <stdlib.h>
#ifdef __GLIBC__
#include <malloc.h>
#endif
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/stat.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

/* Optional Linux x86-64 live backend. The normal bootstrap works without
 * LLVM headers or libraries. Use only the stable C interfaces in LLVM 17-20.
 * The single-threaded driver pins the library. One isolated worker processes
 * a bounded batch of requests, using a new context and module each time.
 * An LLVM abort rejects the pending edit without taking down the session. */
typedef struct LLVMOpaqueContext *LLVMContextRef;
typedef struct LLVMOpaqueMemoryBuffer *LLVMMemoryBufferRef;
typedef struct LLVMOpaqueModule *LLVMModuleRef;
typedef struct LLVMOpaqueTargetMachine *LLVMTargetMachineRef;
typedef struct LLVMTarget *LLVMTargetRef;

#define API(X) \
    X(void, GetVersion, (unsigned *,unsigned *,unsigned *)) \
    X(void, InitializeX86TargetInfo, (void)) \
    X(void, InitializeX86Target, (void)) \
    X(void, InitializeX86TargetMC, (void)) \
    X(void, InitializeX86AsmPrinter, (void)) \
    X(LLVMContextRef, ContextCreate, (void)) \
    X(void, ContextDispose, (LLVMContextRef)) \
    X(void, DisposeModule, (LLVMModuleRef)) \
    X(void, DisposeMessage, (char *)) \
    X(void, DisposeTargetMachine, (LLVMTargetMachineRef)) \
    X(int, CreateMemoryBufferWithContentsOfFile, (const char *,LLVMMemoryBufferRef *,char **)) \
    X(int, ParseIRInContext, (LLVMContextRef,LLVMMemoryBufferRef,LLVMModuleRef *,char **)) \
    X(int, VerifyModule, (LLVMModuleRef,int,char **)) \
    X(int, GetTargetFromTriple, (const char *,LLVMTargetRef *,char **)) \
    X(LLVMTargetMachineRef, CreateTargetMachine, (LLVMTargetRef,const char *,const char *,const char *,int,int,int)) \
    X(int, TargetMachineEmitToFile, (LLVMTargetMachineRef,LLVMModuleRef,char *,int,char **))

typedef struct {
    void *library;
#define FIELD(ret,name,args) ret (*name)args;
    API(FIELD)
#undef FIELD
} Backend;

static Backend backend;

static bool start(const char *path) {
    if (backend.library) return true;
    Backend b = {0};
    b.library = dlopen(path,RTLD_NOW|RTLD_LOCAL);
    if (!b.library) {
        fprintf(stderr,"c100: cannot load LLVM: %s\n",dlerror());
        return false;
    }
#define LOAD(ret,name,args) do { \
    void *fn = dlsym(b.library,"LLVM" #name); \
    if (!fn) { \
        fputs("c100: LLVM library is missing LLVM" #name "\n",stderr); \
        dlclose(b.library); \
        return false; \
    } \
    memcpy(&b.name,&fn,sizeof b.name); \
} while (0);
    API(LOAD)
#undef LOAD
    unsigned major, minor, patch;
    b.GetVersion(&major,&minor,&patch);
    if (major<17 || major>20) {
        fprintf(stderr,"c100: unsupported LLVM library version %u.%u.%u\n",major,minor,patch);
        dlclose(b.library);
        return false;
    }
    b.InitializeX86TargetInfo();
    b.InitializeX86Target();
    b.InitializeX86TargetMC();
    b.InitializeX86AsmPrinter();
    backend = b;
    return true;
}

static int object(const char *ir, char *out) {
    enum { RETURN_STATUS=2, OPT_NONE=0, RELOC_PIC=2, MODEL_DEFAULT=0, OBJECT_FILE=1 };
    LLVMContextRef ctx = backend.ContextCreate();
    LLVMMemoryBufferRef input;
    LLVMModuleRef module;
    LLVMTargetRef target;
    LLVMTargetMachineRef machine;
    char *error = NULL;
    if (!ctx || backend.CreateMemoryBufferWithContentsOfFile(ir,&input,&error) ||
        backend.ParseIRInContext(ctx,input,&module,&error) ||
        backend.VerifyModule(module,RETURN_STATUS,&error) ||
        backend.GetTargetFromTriple(C100_TARGET,&target,&error) ||
        !(machine=backend.CreateTargetMachine(target,C100_TARGET,"x86-64","",
                                             OPT_NONE,RELOC_PIC,MODEL_DEFAULT)) ||
        backend.TargetMachineEmitToFile(machine,module,out,OBJECT_FILE,&error)) {
        dprintf(STDERR_FILENO,"c100: LLVM code generation: %s\n",error ? error : "failed");
        return 2;
    }
    if (error) backend.DisposeMessage(error);
    backend.DisposeTargetMachine(machine);
    backend.DisposeModule(module);
    backend.ContextDispose(ctx);
    return 0;
}

/* Paths are private, driver-generated names under /tmp/c100-live-*.
 * Only one request is outstanding. A reply is valid only after emission
 * and cleanup. Any error closes the channel and retires this worker. */
enum { BATCH = 128, READY = 1, LAST = 2 };
typedef struct { char ir[128], obj[128]; } Request;
static struct { pid_t pid, parent; int fd; unsigned jobs; } worker;

static bool transfer(int fd, void *data, size_t n, bool write_packet) {
    ssize_t r;
    do {
        r = write_packet ? send(fd,data,n,MSG_NOSIGNAL) : recv(fd,data,n,MSG_TRUNC);
    } while (r<0 && errno==EINTR);
    return r==(ssize_t)n;
}

static void serve_objects(int fd, pid_t parent) {
    /* Never hold a client socket, proof channel, watch or terminal input
     * alive after the driver closes it. Keep stderr for LLVM diagnostics. */
    if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent ||
        dup2(fd,STDIN_FILENO)<0) _exit(2);
    close(STDOUT_FILENO);
    if (fd==STDERR_FILENO) close(fd);
    /* Older kernels may lack close_range. Preserve the one-shot path in
     * that case so no inherited descriptor outlives this compilation. */
    unsigned char done=LAST;
#ifdef SYS_close_range
    if (!syscall(SYS_close_range,3U,~0U,0U)) done=READY;
#endif
    for (;;) {
        Request r;
        if (!transfer(STDIN_FILENO,&r,sizeof r,false)) _exit(0);
        if (r.ir[sizeof r.ir-1] || r.obj[sizeof r.obj-1] || object(r.ir,r.obj)) _exit(2);
#ifdef __GLIBC__
        /* Do not retain a cold, whole-program emission's high-water mark
         * while processing small patches. This is only a memory hint. */
        struct stat st;
        if (!stat(r.ir,&st) && st.st_size>=262144) malloc_trim(0);
#endif
        if (!transfer(STDIN_FILENO,&done,sizeof done,true)) _exit(2);
        if (done==LAST) _exit(0);
    }
}

static void retire(void) {
    if (worker.pid<=0 || getpid()!=worker.parent) return;
    close(worker.fd);
    while (waitpid(worker.pid,NULL,0)<0 && errno==EINTR) {}
    worker.pid=0;
}

static bool launch(Context *next, Context *active) {
    int pair[2];
    if (!worker.parent) {
        if (atexit(retire)) return false;
        worker.parent=getpid();
    }
    if (socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,pair)) return false;
    pid_t child=fork();
    if (!child) {
        close(pair[0]);
        /* Nothing in the worker reads C100 snapshots. Free only the fork's
         * private copies, without clearing slabs for live-session reuse.
         * The worker receives the temporary paths through the socket. */
        if (next->pool) arena_pool_trim(next->pool,0);
        next->pool=NULL;
        context_free(next);
        if (active) {
            active->pool=NULL;
            context_free(active);
        }
#ifdef __GLIBC__
        malloc_trim(0);
#endif
        serve_objects(pair[1],worker.parent);
        _exit(2);
    }
    close(pair[1]);
    if (child<0) { close(pair[0]); return false; }
    worker.pid=child;
    worker.fd=pair[0];
    worker.jobs=0;
    return true;
}

int live_object(Context *ctx, Options *o, const char *ir, char *obj, char *out, char *rt, char *tasks) {
    Request r={0};
    if (strlen(ir)>=sizeof r.ir || strlen(obj)>=sizeof r.obj || !start(o->llvm_lib)) return 2;
    memcpy(r.ir,ir,strlen(ir)+1);
    memcpy(r.obj,obj,strlen(obj)+1);
    unsigned char done=0;
    if ((!worker.pid && !launch(ctx,o->previous)) || !transfer(worker.fd,&r,sizeof r,true) ||
        !transfer(worker.fd,&done,sizeof done,false) || (done!=READY && done!=LAST)) {
        retire();
        fputs("c100: LLVM worker failed\n",stderr);
        return 2;
    }
    if (done==LAST || ++worker.jobs==BATCH) retire();
    char *link[] = {"ld","-shared","-z","noexecstack","-o",out,obj,rt,tasks,NULL,NULL};
    if (ctx->uses_float) link[tasks ? 9 : 8] = "-lm";
    return spawn_tool(link);
}
