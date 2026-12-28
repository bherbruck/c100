#define _GNU_SOURCE
#include "tool.h"
#include <dirent.h>
#include <errno.h>
#include <elf.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <signal.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

/* Only the installed scheduler gets this adapter. It chooses source indices
 * and profiles, never arbitrary paths or compiler arguments. */
enum { COUNT=1, SAME, PREPROCESS, OBJECT, DRIVER, PUBLISH, SANITIZE };
enum { CONFIG, UNIT, INPUTS };
enum { INTERPRETER, NATIVE, HOST, SHARED, SANITIZED };
enum { MAX_SOURCES=4096 };
#define OPT "-O2","-g"
#define SAN "-O1","-g","-fno-omit-frame-pointer","-fno-pie","-fsanitize=address,undefined","-fno-sanitize-recover=all"
#define WARN "-Wall","-Wextra","-Wpedantic"
#define LIBS "-ldl"

/* Separate cache ownership and public destinations. Compile flags also
 * drive preprocessing, including __SANITIZE_ADDRESS__ and PIE macros. */
typedef struct {
    const char *cache, *owner, *stamp, *driver;
    char *compile[12], *link[10];
} Profile;
static const Profile normal = {
    "build/.rebuild","C100 stage-zero rebuild cache v1\n","build/.compile","c100",
    {"-std=c99",OPT,WARN}, {OPT}
};
static const Profile instrumented = {
    "build/.rebuild.sanitize","C100 sanitized rebuild cache v1\n","build/.sancompile","c100-sanitize",
    {"-std=c99",SAN,WARN}, {SAN,"-no-pie"}
};
/* The preprocessor emits GNU line markers and strips fallthrough comments. */
#define PREPROCESSED "-Wno-gnu-line-marker","-Wno-implicit-fallthrough"
static char *const profiles[] = {"-DC100_INTERPRETER",NULL,"-DC100_HOST","-DC100_SHARED"};
static const char *const outputs[] = {"runtime.o","host.o","shared.o","task.o","c100"};
enum { NOUTPUT = sizeof outputs/sizeof *outputs };

typedef struct {
    Context *ctx;
    const Profile *mode;
    char *cc, *exe, *tmp, *stage;
    char *sources[MAX_SOURCES+2], *objects[MAX_SOURCES+2];
    unsigned count, linked, compiled, reused, published;
    char *input, *object, *previous, *cached;
    bool pic, relink, ready;
} Rebuild;

static volatile sig_atomic_t interrupted;

static void interrupt(int sig) { interrupted = sig; }

static char *join(Context *ctx, const char *a, const char *b) {
    char *path = arena_alloc(ctx,strlen(a)+strlen(b)+1);
    return strcat(strcpy(path,a),b);
}

static char *path(Rebuild *r, const char *dir, const char *name) {
    return join(r->ctx,join(r->ctx,dir,"/"),name);
}

static bool artifact(const char *file) {
    struct stat st;
    return !lstat(file,&st) && S_ISREG(st.st_mode) && st.st_size>0;
}

static bool same_bytes(const char *a, const char *b) {
    if (!artifact(a) || !artifact(b)) return false;
    FILE *f = fopen(a,"rb"), *g = fopen(b,"rb");
    bool same = false;
    if (f && g) {
        unsigned char x[16384], y[16384];
        for (;;) {
            size_t n = fread(x,1,sizeof x,f);
            if (n!=fread(y,1,sizeof y,g) || memcmp(x,y,n)) break;
            if (n<sizeof x) {
                same = feof(f) && feof(g) && !ferror(f) && !ferror(g);
                break;
            }
        }
    }
    if (f && fclose(f)) same = false;
    if (g && fclose(g)) same = false;
    return same;
}

/* The public files must not be hard links into the cache. Another build
 * system can open an installed object for truncation. */
static bool copy_output(const char *src, const char *dst, bool executable) {
    FILE *in = fopen(src,"rb"), *out = fopen(dst,"wbx");
    bool ok = in && out;
    if (ok) {
        unsigned char buf[16384];
        for (;;) {
            size_t n = fread(buf,1,sizeof buf,in);
            if (ferror(in) || (n && fwrite(buf,1,n,out)!=n)) { ok = false; break; }
            if (n<sizeof buf) { ok = feof(in) && !ferror(out); break; }
        }
        struct stat st;
        if (executable && (fstat(fileno(in),&st) || fchmod(fileno(out),st.st_mode & 0777)))
            ok = false;
    }
    if (in && fclose(in)) ok = false;
    if (out && fclose(out)) ok = false;
    return ok;
}

/* A successful subprocess must produce an ELF of the requested kind.
 * Keep an independent byte copy of each new artifact so a truncated or
 * damaged cache entry turns into a miss before it can be linked or run. */
static bool checked(Rebuild *r, const char *file, bool driver, bool save) {
    if (!artifact(file) || (driver && access(file,X_OK))) return false;
    FILE *f = fopen(file,"rb");
    if (!f) return false;
    Elf64_Ehdr h;
    struct stat st;
    bool ok = fread(&h,1,sizeof h,f)==sizeof h && !fstat(fileno(f),&st);
    if (fclose(f) || !ok || memcmp(h.e_ident,ELFMAG,SELFMAG) ||
        h.e_ident[EI_CLASS]!=ELFCLASS64 || h.e_ident[EI_DATA]!=ELFDATA2LSB ||
        h.e_machine!=EM_X86_64 || h.e_ehsize!=sizeof h ||
        (driver ? h.e_type!=ET_EXEC && h.e_type!=ET_DYN : h.e_type!=ET_REL) ||
        !h.e_shnum || h.e_shentsize!=sizeof(Elf64_Shdr) ||
        h.e_shoff>(uint64_t)st.st_size ||
        (uint64_t)st.st_size-h.e_shoff<(uint64_t)h.e_shnum*h.e_shentsize) return false;
    char *copy = join(r->ctx,file,".check");
    return save ? copy_output(file,copy,false) : same_bytes(file,copy);
}

static int reuse_pair(Rebuild *r, const char *before, const char *after) {
    if (link(before,after)) return -1;
    return link(join(r->ctx,before,".check"),join(r->ctx,after,".check"));
}

static int by_name(const void *a, const void *b) {
    return strcmp(*(char *const *)a,*(char *const *)b);
}

static bool discover(Rebuild *r) {
    DIR *d = opendir("bootstrap");
    if (!d) return false;
    bool ok = false;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(d);
        if (!entry) { ok = !errno; break; }
        char *s = entry->d_name;
        size_t len = strlen(s);
        if (s[0]=='.' || len<3 || strcmp(s+len-2,".c") || !strcmp(s,"host.c")) continue;
        if (r->count==MAX_SOURCES) break;
        r->sources[r->count++] = path(r,"bootstrap",s);
    }
    if (closedir(d) || !ok || !r->count) return false;
    qsort(r->sources,r->count,sizeof *r->sources,by_name);
    r->sources[r->count] = "runtime/trap.c";
    r->sources[r->count+1] = "runtime/task.c";
    for (unsigned i=0; i<r->count+2; ++i)
        if (!artifact(r->sources[i])) {
            fprintf(stderr,"c100: expected a nonempty source at %s\n",r->sources[i]);
            return false;
        }
    return true;
}

static char *resolve_cc(Rebuild *r) {
    if (strchr(r->cc,'/')) return r->cc;
    char *search = getenv("PATH");
    search = arena_str(r->ctx,search ? search : "/bin:/usr/bin");
    char *dir;
    while ((dir=strsep(&search,":"))) {
        char *name = path(r,*dir ? dir : ".",r->cc);
        struct stat st;
        if (!stat(name,&st) && S_ISREG(st.st_mode) && !access(name,X_OK)) return name;
    }
    return NULL;
}

extern char **environ;

static bool run(Rebuild *r, char **argv, const char *capture) {
    if (interrupted) return false;
    posix_spawn_file_actions_t actions;
    int e = posix_spawn_file_actions_init(&actions);
    if (e) return false;
    if (capture)
        e = posix_spawn_file_actions_addopen(&actions,STDOUT_FILENO,capture,
                                             O_WRONLY|O_CREAT|O_EXCL,0600);
    pid_t pid;
    if (!e) e = posix_spawn(&pid,r->exe,&actions,NULL,argv,environ);
    posix_spawn_file_actions_destroy(&actions);
    if (e) {
        fprintf(stderr,"c100: cannot launch %s: %s\n",r->cc,strerror(e));
        return false;
    }
    int status;
    for (;;) {
        if (interrupted) kill(pid,SIGTERM);
        if (waitpid(pid,&status,0)>=0) break;
        if (errno!=EINTR) return false;
    }
    return !interrupted && WIFEXITED(status) && !WEXITSTATUS(status);
}

/* Use exactly the option vectors recorded in the cache identity. */
static bool invoke_cc(Rebuild *r, char *const flags[], char *const args[]) {
    char *argv[MAX_SOURCES+32] = {r->cc};
    size_t n=1;
    for (size_t i=0; flags[i]; ++i) argv[n++]=flags[i];
    for (size_t i=0; args[i]; ++i) {
        if (n>=sizeof argv/sizeof *argv-1) return false;
        argv[n++]=args[i];
    }
    return run(r,argv,NULL);
}

static bool field(FILE *f, const char *text) {
    return fputs(text,f)>=0 && fputc(0,f)!=EOF;
}

/* NUL-delimit argument boundaries and names, including names with spaces. */
static int configuration(Rebuild *r) {
    struct stat st;
    char cwd[PATH_MAX];
    char *key = path(r,r->stage,"config");
    char *target = path(r,r->stage,"target");
    char *version[] = {r->cc,"--version",NULL};
    char *machine[] = {r->cc,"-dumpmachine",NULL};
    if (!r->exe || stat(r->exe,&st) || !S_ISREG(st.st_mode) || !getcwd(cwd,sizeof cwd) ||
        !run(r,version,key) || !artifact(key) || !run(r,machine,target) || !artifact(target)) {
        fprintf(stderr,"c100: cannot identify C compiler %s\n",r->cc);
        return -1;
    }
    FILE *f = fopen(key,"ab");
    if (!f) return -1;
    const char *args[] = {"rebuild-v2",r->cc,r->exe,cwd,r->mode->driver,"-fPIC",PREPROCESSED,LIBS,"-lm",
                          profiles[INTERPRETER],profiles[HOST],profiles[SHARED],NULL};
    bool ok = fprintf(f,"%c%ju %ju %jd %jd %ld%c",0,(uintmax_t)st.st_dev,(uintmax_t)st.st_ino,
                      (intmax_t)st.st_size,(intmax_t)st.st_ctim.tv_sec,st.st_ctim.tv_nsec,0)>0;
    for (int i=0; args[i]; ++i) if (!field(f,args[i])) ok = false;
    for (int i=0; r->mode->compile[i]; ++i) if (!field(f,r->mode->compile[i])) ok=false;
    if (!field(f,"")) ok=false;
    for (int i=0; r->mode->link[i]; ++i) if (!field(f,r->mode->link[i])) ok=false;
    if (fclose(f) || !ok) return -1;
    return same_bytes(key,path(r,r->mode->cache,"config")) &&
           same_bytes(target,path(r,r->mode->cache,"target"));
}

static int preprocess(Rebuild *r, uint64_t source, uint64_t profile) {
    if (source>=r->count+2 || r->object) return -1;
    if (r->mode==&instrumented) {
        if (profile!=SANITIZED) return -1;
        profile=INTERPRETER;
    } else if (profile>SHARED) return -1;
    char *file = r->sources[source];
    const char *base;
    r->pic = profile!=INTERPRETER;
    if (!r->pic) {
        if (source!=r->linked) return -1;
        base = source<r->count ? join(r->ctx,"bootstrap.",strrchr(file,'/')+1) :
               source==r->count ? "interp.trap" : "interp.task";
    } else if (source==r->count) base = outputs[profile-1];
    else if (source==r->count+1 && profile==NATIVE) base = outputs[3];
    else return -1;
    char *name = join(r->ctx,base,".i");
    r->input = path(r,r->stage,name);
    r->previous = path(r,r->mode->cache,name);
    const char *obj = r->pic ? base : join(r->ctx,base,".o");
    r->object = path(r,r->stage,obj);
    r->cached = path(r,r->mode->cache,obj);
    char *argv[] = {"-E",file,"-o",r->input,NULL,NULL,NULL};
    size_t n = sizeof argv/sizeof *argv-3;
    if (r->pic) argv[n++] = "-fPIC";
    argv[n] = profiles[profile];
    if (!invoke_cc(r,r->mode->compile,argv) || !artifact(r->input)) {
        fprintf(stderr,"c100: preprocessing failed for %s\n",file);
        return -1;
    }
    if (!r->pic) r->objects[r->linked++] = r->object;
    return 0;
}

static int make_object(Rebuild *r, uint64_t reuse) {
    if (!r->object || reuse>1) return -1;
    if (reuse) {
        if (reuse_pair(r,r->cached,r->object)) return -1;
        r->reused++;
    } else {
        char *argv[] = {PREPROCESSED,"-c",r->input,"-o",r->object,
                        r->pic ? "-fPIC" : NULL,NULL};
        if (!invoke_cc(r,r->mode->compile,argv) || !checked(r,r->object,false,true)) {
            fprintf(stderr,"c100: compilation failed for %s\n",r->input);
            return -1;
        }
        r->compiled++;
    }
    r->object = NULL;
    return 0;
}

static int inputs(Rebuild *r) {
    char *key = path(r,r->stage,"inputs");
    FILE *f = fopen(key,"wbx");
    if (!f) return -1;
    bool ok = true;
    for (unsigned i=0; i<r->linked; ++i)
        if (!field(f,strrchr(r->objects[i],'/')+1)) ok = false;
    if (fclose(f) || !ok) return -1;
    return same_bytes(key,path(r,r->mode->cache,"inputs")) &&
           checked(r,path(r,r->mode->cache,"c100"),true,false);
}

static int make_driver(Rebuild *r, uint64_t reuse) {
    if (r->linked!=r->count+2 || reuse>1) return -1;
    char *dest = path(r,r->stage,"c100");
    if (reuse) return reuse_pair(r,path(r,r->mode->cache,"c100"),dest);
    char *argv[MAX_SOURCES+7] = {0};
    unsigned n = 0;
    for (unsigned i=0; i<r->linked; ++i) argv[n++] = r->objects[i];
    argv[n++] = LIBS;
    argv[n++] = "-lm";
    argv[n++] = "-o";
    argv[n] = dest;
    r->relink = true;
    if (!invoke_cc(r,r->mode->link,argv) || !checked(r,dest,true,true)) {
        fputs("c100: driver link failed\n",stderr);
        return -1;
    }
    return 0;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Rebuild *r = data;
    if (interrupted || r->ready) return UINT32_MAX;
    switch (id) {
    case COUNT: return r->count;
    case SANITIZE: return r->mode==&instrumented;
    case SAME:
        if (args[0]==CONFIG) return configuration(r);
        if (args[0]==UNIT && r->object)
            return same_bytes(r->input,r->previous) && checked(r,r->cached,false,false);
        if (args[0]==INPUTS) return inputs(r);
        break;
    case PREPROCESS: return preprocess(r,args[0],args[1]);
    case OBJECT: return make_object(r,args[0]);
    case DRIVER: return make_driver(r,args[0]);
    case PUBLISH: r->ready = true; return 0;
    }
    return UINT32_MAX;
}

static bool directory(const char *name, bool optional) {
    struct stat st;
    return !lstat(name,&st) ? S_ISDIR(st.st_mode) : optional && errno==ENOENT;
}

/* Exchanging and discarding a previous generation is allowed only for a
 * directory explicitly claimed by this adapter. */
static bool claim(Rebuild *r) {
    char *marker = path(r,r->stage,"owner");
    FILE *f = fopen(marker,"wbx");
    if (!f) return false;
    bool ok = fputs(r->mode->owner,f)>=0;
    if (fclose(f) || !ok) return false;
    if (!directory(r->mode->cache,false)) return errno==ENOENT;
    if (same_bytes(marker,path(r,r->mode->cache,"owner"))) return true;
    fprintf(stderr,"c100: refusing to replace an unrecognized %s directory\n",r->mode->cache);
    return false;
}

/* Both private directories are flat. Never recurse into an unknown tree. */
static void discard(const char *name) {
    DIR *d = opendir(name);
    if (!d) return;
    int fd = dirfd(d);
    if (fd<0) { perror("c100: temporary directory"); closedir(d); return; }
    struct dirent *entry;
    while ((entry=readdir(d))) {
        if (!strcmp(entry->d_name,".") || !strcmp(entry->d_name,"..")) continue;
        if (unlinkat(fd,entry->d_name,0)) perror("c100: remove temporary file");
    }
    closedir(d);
    if (rmdir(name)) perror("c100: remove temporary directory");
}

/* Prepare independent public copies and rollback links first. Install the
 * driver last. Commit the entire graph together after successful publication. */
static bool publish(Rebuild *r) {
    char *dest[NOUTPUT], *before[NOUTPUT] = {0}, *after[NOUTPUT] = {0};
    int first = r->mode==&instrumented ? NOUTPUT-1 : 0;
    for (int i=first; i<NOUTPUT; ++i) {
        bool driver = i==NOUTPUT-1;
        char *src = path(r,r->stage,outputs[i]);
        dest[i] = path(r,"build",driver ? r->mode->driver : outputs[i]);
        if (!artifact(src) || (driver && access(src,X_OK))) return false;
        struct stat st;
        bool exists = !lstat(dest[i],&st);
        if (exists ? !S_ISREG(st.st_mode) : errno!=ENOENT) {
            fprintf(stderr,"c100: refusing to replace %s\n",dest[i]);
            return false;
        }
        if (exists && same_bytes(src,dest[i]) && (!driver || !access(dest[i],X_OK))) continue;
        after[i] = path(r,r->tmp,outputs[i]);
        if (!copy_output(src,after[i],driver)) return false;
        if (exists) {
            before[i] = join(r->ctx,after[i],".old");
            if (link(dest[i],before[i])) return false;
        }
        ++r->published;
    }
    if (interrupted) return false;
    /* Make cannot see a foreign compiler invocation in its command stamp. */
    if (r->published) {
        struct stat st;
        if (!lstat(r->mode->stamp,&st)) {
            if (!S_ISREG(st.st_mode) || unlink(r->mode->stamp)) return false;
        } else if (errno!=ENOENT) return false;
    }
    int i = first;
    for (; i<NOUTPUT; ++i)
        if (after[i] && rename(after[i],dest[i])) goto rollback;
    if (r->compiled || r->relink) {
        if (directory(r->mode->cache,false)) {
            if (renameat2(AT_FDCWD,r->stage,AT_FDCWD,r->mode->cache,RENAME_EXCHANGE)) goto rollback;
        } else if (rename(r->stage,r->mode->cache)) goto rollback;
    }
    return true;
rollback:
    perror("c100: publish");
    while (i-- > first) {
        if (!after[i]) continue;
        if (before[i] ? rename(before[i],dest[i]) : unlink(dest[i]))
            perror("c100: rollback");
    }
    return false;
}

static bool checkout(void) {
    char exe[PATH_MAX], cwd[PATH_MAX], expected[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe",exe,sizeof exe);
    if (n<0 || n>=(ssize_t)sizeof exe || !getcwd(cwd,sizeof cwd)) return false;
    exe[n] = 0;
    int len = snprintf(expected,sizeof expected,"%s/build/c100",cwd);
    if (len<0 || len>=(int)sizeof expected || strncmp(exe,expected,(size_t)len)) return false;
    /* Another rebuild can replace this invocation's executable during startup. */
    return (!exe[len] || !strcmp(exe+len," (deleted)")) && directory("build",false);
}

int rebuild_tool(Context *ctx, bool sanitize) {
    if (!checkout()) {
        fputs("c100: run build/c100 rebuild from its trusted source root\n",stderr);
        return 2;
    }
    static const ToolService api[] = {
        [COUNT]={"io_count",0}, [SAME]={"io_same",1}, [PREPROCESS]={"io_preprocess",2},
        [OBJECT]={"io_object",1}, [DRIVER]={"io_driver",1}, [PUBLISH]={"io_publish",0},
        [SANITIZE]={"io_sanitize",0}, {0}
    };
    Rebuild r = {.ctx=ctx,.cc=getenv("CC"),.mode=sanitize ? &instrumented : &normal};
    if (!r.cc || !*r.cc) r.cc = "cc";
    r.exe = resolve_cc(&r);
    char temp[] = "build/.rebuild-XXXXXX";
    int lock = open("build",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (lock<0 || flock(lock,LOCK_EX) || !directory(r.mode->cache,true)) {
        if (lock>=0) close(lock);
        fputs("c100: cannot lock build directory or invalid rebuild cache\n",stderr);
        return 2;
    }
    int status = 2;
    const int signals[] = {SIGHUP,SIGINT,SIGTERM};
    struct sigaction act = {.sa_handler=interrupt}, old[3];
    sigemptyset(&act.sa_mask);
    unsigned handled = 0;
    interrupted = 0;
    while (handled<3) {
        if (sigaction(signals[handled],&act,&old[handled])) goto done;
        ++handled;
    }
    if (!discover(&r) || !(r.tmp=mkdtemp(temp))) goto done;
    r.stage = path(&r,r.tmp,"cache");
    if (mkdir(r.stage,0700) || !claim(&r)) goto done;
    ToolIO io = {.data=&r,.invoke=service};
    if (!run_tool(ctx,"../tools/rebuild.c100",api,&io) && r.ready && publish(&r)) {
        printf("{\"schema\":1,\"compiled\":%u,\"reused\":%u,\"linked\":%s,\"published\":%u%s}\n",
               r.compiled,r.reused,r.relink ? "true" : "false",r.published,
               sanitize ? ",\"profile\":\"sanitize\"" : "");
        status = fflush(stdout) || ferror(stdout) ? 2 : 0;
    }
done:
    if (r.stage) discard(r.stage);
    if (r.tmp) discard(r.tmp);
    close(lock);
    while (handled) {
        --handled;
        sigaction(signals[handled],&old[handled],NULL);
    }
    if (status) fputs("c100: rebuild failed\n",stderr);
    return status;
}
