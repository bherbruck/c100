#define _POSIX_C_SOURCE 200809L
#include "driver.h"
#include "../runtime/runtime.h"
#include <dlfcn.h>
#include <errno.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

/* Optional Linux x86-64 live backend. The normal bootstrap works without
 * LLVM headers or libraries. Use only the stable C interfaces in LLVM 17-20.
 * Each child creates one context and exits after writing an object, so a
 * codegen abort cannot corrupt a published snapshot. The single-threaded
 * driver keeps the library mapped and initialized between edits. */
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
    return 0;
}

int live_object(const char *path, const char *ir, char *obj, char *out, char *rt, char *tasks) {
    if (!start(path)) return 2;
    pid_t child = fork();
    if (child<0) { perror("c100: fork"); return 2; }
    if (!child) _exit(object(ir,obj));
    int status;
    while (waitpid(child,&status,0)<0) {
        if (errno!=EINTR) { perror("c100: waitpid"); return 2; }
    }
    if (!WIFEXITED(status) || WEXITSTATUS(status)) return 2;
    char *link[] = {"ld","-shared","-z","noexecstack","-o",out,obj,rt,tasks,NULL};
    return spawn_tool(link);
}
