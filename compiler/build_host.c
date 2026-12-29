/* Trusted host for compiler/build.c100. Stage numbers select fixed artifacts.
 * No project strings become shell commands or arbitrary output paths. */
#define _GNU_SOURCE
#include "../runtime/host.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static char *paths[4];
static char names[3][128];
static int ready[4], verified, full;
static struct stat built[4];

void c100_host_init(int argc, char **argv) {
    if ((argc!=3 && (argc!=4 || strcmp(argv[3],"--verify"))) || strlen(argv[2])>90 ||
        setenv("LC_ALL","C",1) || setenv("TZ","UTC",1) || setenv("SOURCE_DATE_EPOCH","0",1))
        exit(2);
    paths[0] = argv[1];
    ready[0] = 1;
    full = argc==4;
    for (int i=1; i<=3; ++i) {
        paths[i] = names[i-1];
        snprintf(paths[i],128,"%s/stage%d",argv[2],i);
    }
}

int io_build_stage(int from, int to) {
    if (from<0 || from>=3 || to!=from+1 || !ready[from] || ready[to]) return 2;
    char *cmd[] = {paths[from],"build","compiler/seed.c100","-o",paths[to],
                   "--opt","2","--host","bootstrap/host.c",NULL};
    pid_t pid;
    int err = posix_spawn(&pid,cmd[0],NULL,NULL,cmd,environ);
    if (err) { fprintf(stderr,"c100: launch stage %d: %s\n",from,strerror(err)); return 2; }
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return 2;
    if (!WIFEXITED(status) || WEXITSTATUS(status))
        return WIFEXITED(status) && WEXITSTATUS(status)==1 ? 1 : 2;
    struct stat st;
    if (lstat(paths[to],&st) || !S_ISREG(st.st_mode) || !st.st_size || access(paths[to],X_OK))
        return 2;
    built[to] = st;
    ready[to] = 1;
    printf("Built stage %d using stage %d\n",to,from);
    return 0;
}

static int identical(int a, int b) {
    unsigned char x[16384], y[16384];
    for (off_t offset=0; ; ) {
        ssize_t n=pread(a,x,sizeof x,offset);
        if (n<0 || n!=pread(b,y,sizeof y,offset) || memcmp(x,y,(size_t)n)) return 0;
        if (!n) return 1;
        offset+=n;
    }
}

int io_compare_stages(int a, int b) {
    if (a!=2 || b!=3 || !ready[a] || !ready[b]) return 2;
    int left=open(paths[a],O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    if (left<0) return 2;
    int right=open(paths[b],O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    int equal=right>=0 && identical(left,right);
    if (close(left)) equal=0;
    if (right>=0 && close(right)) equal=0;
    if (!equal) { fputs("c100: bootstrap fixed point failed\n",stderr); return 2; }
    puts("Stage 2 and stage 3 executables match");
    verified = 1;
    return 0;
}

enum { SEED_TOKENS, COORDINATOR_TOKENS, GENERATED_C, LLVM_IR, COMPLETE };
enum { LIMIT = 64*1024*1024, DEADLINE = 90 };
static const char *const checks[] = {
    "seed tokens", "coordinator tokens", "generated C", "LLVM IR"
};
static int expected_kind, expected_stage;
static int reference = -1, generated = -1;

/* Bound the lifetime of a verification process and its descendants.
 * A process that stopped writing still needs a successful exit status. */
typedef struct { char reason[96]; } VerificationFailure;

static int finished(pid_t pid, VerificationFailure *failure) {
    struct timespec start, now, delay = {0, 2000000};
    if (clock_gettime(CLOCK_MONOTONIC,&start)) goto stop;
    for (;;) {
        int status;
        pid_t done = waitpid(pid,&status,WNOHANG);
        if (done==pid) {
            if (WIFEXITED(status)) {
                if (!WEXITSTATUS(status)) return 1;
                snprintf(failure->reason,sizeof failure->reason," (exit status %d)",WEXITSTATUS(status));
            } else if (WIFSIGNALED(status)) {
                snprintf(failure->reason,sizeof failure->reason," (signal %d)",WTERMSIG(status));
            }
            return 0;
        }
        if (done<0 && errno!=EINTR) return 0;
        if (clock_gettime(CLOCK_MONOTONIC,&now)) goto stop;
        if (now.tv_sec-start.tv_sec>=DEADLINE) {
            snprintf(failure->reason,sizeof failure->reason," (timed out at %d seconds)",DEADLINE);
            break;
        }
        nanosleep(&delay,NULL);
    }
stop:
    kill(-pid,SIGKILL);
    while (waitpid(pid,NULL,0)<0 && errno==EINTR) {}
    return 0;
}

/* Capture each compiler output in an anonymous Linux file. This keeps
 * working directory names out of Clang's input identity. Limit the child
 * before it starts writing and seal its result before reading it. */
static int capture(char *args[], int input, VerificationFailure *failure) {
    int out = memfd_create("c100-bootstrap",MFD_CLOEXEC|MFD_ALLOW_SEALING);
    if (out<0) return -1;
    if (out<=STDERR_FILENO) {
        int fd=fcntl(out,F_DUPFD_CLOEXEC,3);
        close(out);
        if (fd<0) return -1;
        out=fd;
    }
    posix_spawn_file_actions_t actions;
    posix_spawnattr_t attr;
    if (posix_spawn_file_actions_init(&actions)) goto fail;
    if (posix_spawnattr_init(&attr)) {
        posix_spawn_file_actions_destroy(&actions);
        goto fail;
    }
    struct rlimit saved, limit={0};
    int error = posix_spawn_file_actions_adddup2(&actions,out,STDOUT_FILENO) ||
                posix_spawnattr_setpgroup(&attr,0) ||
                posix_spawnattr_setflags(&attr,POSIX_SPAWN_SETPGROUP) ||
                (input>=0 && (lseek(input,0,SEEK_SET)<0 ||
                              posix_spawn_file_actions_adddup2(&actions,input,STDIN_FILENO))) ||
                getrlimit(RLIMIT_FSIZE,&saved);
    pid_t pid = -1;
    if (!error) {
        limit = saved;
        if (limit.rlim_cur>LIMIT) limit.rlim_cur=LIMIT;
        error = setrlimit(RLIMIT_FSIZE,&limit);
        if (!error) {
            error = posix_spawnp(&pid,args[0],&actions,&attr,args,environ);
            if (error) {
                pid=-1;
                snprintf(failure->reason,sizeof failure->reason," (launch failed, errno %d)",error);
            }
            if (setrlimit(RLIMIT_FSIZE,&saved)) error=1;
        }
    }
    posix_spawn_file_actions_destroy(&actions);
    posix_spawnattr_destroy(&attr);
    struct stat st;
    if (pid<=0 || !finished(pid,failure) || error ||
        fcntl(out,F_ADD_SEALS,F_SEAL_WRITE|F_SEAL_GROW|F_SEAL_SHRINK|F_SEAL_SEAL) ||
        fstat(out,&st)) goto fail;
    if (st.st_size<=0 || (rlim_t)st.st_size>=limit.rlim_cur) {
        snprintf(failure->reason,sizeof failure->reason,
                 " (output %lld bytes, exclusive limit %lld)",(long long)st.st_size,(long long)limit.rlim_cur);
        goto fail;
    }
    return out;
fail:
    close(out);
    return -1;
}

static int emit(int kind, int stage, VerificationFailure *failure) {
    char *clang=getenv("C100_CLANG");
    char *token[] = {paths[stage],"tokens",kind==SEED_TOKENS ?
                     "compiler/seed.c100" : "compiler/build.c100",NULL};
    char *unit[] = {paths[stage],"emit-c","compiler/seed.c100","--host","bootstrap/host.c",NULL};
    char *ir[] = {clang && *clang ? clang : "clang","-std=c99","-D_XOPEN_SOURCE=700",
                  "-DC100_HOST","-O2","-include","compiler/seed_rt.h","-x","c","-",
                  "-S","-emit-llvm","-o","-",NULL};
    if (kind==LLVM_IR) return capture(ir,generated,failure);
    return capture(kind==GENERATED_C ? unit : token,-1,failure);
}

int io_verify_all(void) { return full; }

int io_verify_stage(int kind, int stage) {
    if (!verified || kind!=expected_kind || kind>=COMPLETE ||
        stage!=expected_stage || stage<0 || stage>3 || !ready[stage]) return 2;
    VerificationFailure failure={{0}};
    int result=emit(kind,stage,&failure);
    int *base=kind==GENERATED_C ? &generated : &reference;
    if (result<0) {
        fprintf(stderr,"c100: bootstrap %s failed at stage %d%s\n",checks[kind],stage,failure.reason);
        return 2;
    }
    if (*base<0) *base=result;
    else {
        int ok=identical(*base,result);
        if (close(result) || !ok) {
            fprintf(stderr,"c100: bootstrap %s mismatch at stage %d\n",checks[kind],stage);
            return 2;
        }
    }
    /* A matching translation can reuse the sealed reference as stdin.
     * Invoke Clang independently for every stage with the same argv. */
    if (kind==GENERATED_C) expected_kind=LLVM_IR;
    else if (stage==3) {
        if (close(reference)) return 2;
        reference=-1;
        if (kind==LLVM_IR) {
            if (close(generated)) return 2;
            puts("Stage 1 through 3 generated C and LLVM IR match (optimized -O2)");
        } else printf("Stage 0 through 3 %s match\n",checks[kind]);
        ++expected_kind;
        if (expected_kind==GENERATED_C && !full) expected_kind=COMPLETE;
        expected_stage=expected_kind==GENERATED_C ? 1 : 0;
    } else {
        ++expected_stage;
        if (kind==LLVM_IR) expected_kind=GENERATED_C;
    }
    return 0;
}

/* A coordinator must request all three stages in sequence. Only the last
 * request starts publication. Serialize writers and save rollback links
 * before replacing the first public file. */
static int install(void) {
    int dir=open("build",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (dir<0 || flock(dir,LOCK_EX)) {
        if (dir>=0) close(dir);
        return 2;
    }
    char out[4][32], old[4][160];
    int saved[4]={0}, rc=2;
    for (int i=1; i<=3; ++i) {
        snprintf(out[i],sizeof out[i],"build/stage%d",i);
        snprintf(old[i],sizeof old[i],"%s.previous",paths[i]);
        struct stat st;
        if (!lstat(out[i],&st)) {
            if (!S_ISREG(st.st_mode) || link(out[i],old[i])) {
                fprintf(stderr,"c100: unsafe or unavailable %s\n",out[i]);
                goto done;
            }
            saved[i]=1;
        } else if (errno!=ENOENT) goto done;
    }
    for (int i=1; i<=3; ++i) {
        struct stat st;
        if (lstat(paths[i],&st) || !S_ISREG(st.st_mode) ||
            st.st_mode!=built[i].st_mode || st.st_dev!=built[i].st_dev ||
            st.st_ino!=built[i].st_ino || st.st_size!=built[i].st_size ||
            st.st_mtim.tv_sec!=built[i].st_mtim.tv_sec ||
            st.st_mtim.tv_nsec!=built[i].st_mtim.tv_nsec) {
            fprintf(stderr,"c100: cannot publish stage %d: changed input\n",i);
        } else if (rename(paths[i],out[i])) perror("c100: publish stage");
        else continue;
        while (--i>0) {
            if (saved[i] ? rename(old[i],out[i]) : unlink(out[i]))
                perror("c100: stage rollback");
            saved[i]=0;
        }
        goto done;
    }
    rc=0;
done:
    for (int i=1; i<=3; ++i)
        if (saved[i] && unlink(old[i])) perror("c100: remove rollback link");
    close(dir);
    return rc;
}

int io_publish_stage(int i) {
    static int next=1;
    if (!verified || expected_kind!=COMPLETE || i!=next || i>3 || !ready[i]) return 2;
    ++next;
    return i==3 ? install() : 0;
}
