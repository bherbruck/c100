#define _GNU_SOURCE
#include "tool.h"
#include "watch.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
enum { GET=1, REGISTER, COUNT, MODE, SELECT, INFO, EXEC, EXISTS, REPORT, ENTRY, PLAN, PIN, CHECK_ROOT, SOURCES, FORMAT };
static const ToolService api[] = {
    [GET]={"io_get",2}, [REGISTER]={"io_case",3}, [COUNT]={"io_count",0},
    [MODE]={"io_mode",0}, [SELECT]={"io_select",1}, [INFO]={"io_info",2}, [EXEC]={"io_exec",2},
    [EXISTS]={"io_exists",0}, [REPORT]={"io_report",2}, [ENTRY]={"io_entry",1},
    [PLAN]={"io_plan",1}, [PIN]={"io_pin",2}, [CHECK_ROOT]={"io_check",1},
    [SOURCES]={"io_sources",0}, [FORMAT]={"io_format",1}, {0}
};
enum { MAX_CASES=4096, MAX_ENTRIES=16384, LIMIT=1024*1024, TIMEOUT=15000 };
/* Service constants shared with tools/accept.c100. */
enum { PROJECT=5, NATIVE=6, LOCK_SET=11, VERIFY_SET=12, CHECK_PROJECT=13, FORMAT_PROJECT=14, DOC_PROJECT=15, COVER_PROJECT=16,
       ENTRY_PLAN=17, LOCK_ENTRY=18, VERIFY_ENTRY=19 };
enum { TOOL_FAILURE=8, NONZERO=11 };
typedef struct {
    char *path, *lock;
    unsigned size, expected;
    bool executed;
} Case;
typedef struct {
    unsigned char *data;
    size_t used;
} Buffer;
typedef struct {
    char *compiler;
    unsigned completed, failures, phase;
} Stage;
typedef struct {
    Context *ctx;
    const char *locks;
    LockPlan *pins;
    struct stat *roots, *lock_files;
    SourcePlan *sources;
    ToolOutput document;
    FILE *coverage;
    CoverageTotals totals;
    int proof_status;
    unsigned batch_mode, checked, rendered, changes;
    char *root, **entries, *entry, *task, *script;
    unsigned rows;
    DIR *directory;
    Stage stages[ACCEPT_ALL];
    unsigned requested, active;
    char executable[128];
    Buffer bank[6];
    Case *cases;
    unsigned registered, count, failures;
    bool project, native, lint, planned, invalid_options, failed;
    int last_exit;
} Suite;

static int64_t millis(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC,&ts)) return -1;
    return (int64_t)ts.tv_sec*1000+ts.tv_nsec/1000000;
}

/* Drain both pipes while the process runs. A process group includes the
 * compiler's assembler/linker, so deadlines apply to them as well. */
static int collect(pid_t pid, struct pollfd *pipes, Buffer *streams) {
    int64_t start = millis(), now;
    int status = 0;
    bool finished = false;
    if (start<0) goto fail;
    for (;;) {
        now = millis();
        if (now<0 || now-start>=TIMEOUT) {
            fputs("c100 test: subprocess deadline exceeded\n",stderr);
            goto fail;
        }
        if (!finished) {
            pid_t result = waitpid(pid,&status,WNOHANG);
            if (result<0 && errno!=EINTR) goto fail;
            finished = result==pid;
        }
        int delay = (int)(TIMEOUT-(now-start));
        if (pipes[0].fd<0 && pipes[1].fd<0) {
            if (finished) return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
            delay = 1;
        }
        int ready = poll(pipes,2,delay);
        if (ready<0 && errno==EINTR) continue;
        if (ready<0) goto fail;
        for (unsigned i=0; i<2; ++i) if (pipes[i].revents) {
            Buffer *b = &streams[i];
            ssize_t n = read(pipes[i].fd,b->data+b->used,LIMIT+1-b->used);
            if (n<0 && errno==EINTR) continue;
            if (n<0) goto fail;
            if (!n) {
                close(pipes[i].fd);
                pipes[i].fd = -1;
            } else if ((b->used+=(size_t)n)>LIMIT) {
                fputs("c100 test: subprocess output exceeded 1 MiB\n",stderr);
                goto fail;
            }
        }
    }
fail:
    kill(-pid,SIGKILL);
    if (!finished) while (waitpid(pid,&status,0)<0 && errno==EINTR) {}
    return -1;
}

static int invoke_case(char **args, Buffer *streams) {
    int fds[2][2]={{-1,-1},{-1,-1}};
    int code = -1;
    streams[0].used = streams[1].used = 0;
    if (pipe2(fds[0],O_CLOEXEC) || pipe2(fds[1],O_CLOEXEC)) goto done;
    posix_spawn_file_actions_t actions;
    posix_spawnattr_t attr;
    if (posix_spawnattr_init(&attr)) goto done;
    if (posix_spawn_file_actions_init(&actions)) {
        posix_spawnattr_destroy(&attr);
        goto done;
    }
    pid_t pid;
    int err = posix_spawnattr_setflags(&attr,POSIX_SPAWN_SETPGROUP);
    if (!err) err = posix_spawnattr_setpgroup(&attr,0);
    if (!err) err = posix_spawn_file_actions_addopen(&actions,0,"/dev/null",O_RDONLY,0);
    for (unsigned i=0; i<2 && !err; ++i)
        err = posix_spawn_file_actions_adddup2(&actions,fds[i][1],1+i);
    if (!err) err = posix_spawn(&pid,args[0],&actions,&attr,args,environ);
    posix_spawn_file_actions_destroy(&actions);
    posix_spawnattr_destroy(&attr);
    if (err) {
        fprintf(stderr,"c100 test: %s: %s\n",args[0],strerror(err));
        goto done;
    }
    struct pollfd pipes[2];
    for (unsigned i=0; i<2; ++i) {
        pipes[i] = (struct pollfd){.fd=fds[i][0],.events=POLLIN};
        close(fds[i][1]);
        fds[i][0] = fds[i][1] = -1;
    }
    code = collect(pid,pipes,streams);
    for (unsigned i=0; i<2; ++i) if (pipes[i].fd>=0) close(pipes[i].fd);
done:
    for (unsigned i=0; i<2; ++i)
        for (unsigned j=0; j<2; ++j) if (fds[i][j]>=0) close(fds[i][j]);
    return code;
}

static bool suffix(const char *name) {
    size_t n = strlen(name);
    return n>=5 && !strcmp(name+n-5,".c100");
}

/* Both the JSON manifest and the fixtures must be bounded ordinary
 * files. Open without blocking on FIFOs. JSON has its own whitespace rules,
 * so do not apply the C100 scanner's restrictions on line endings. */
static bool read_text(int dir, const char *name, size_t limit, Buffer *out) {
    int fd = openat(dir,name,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return false;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 || (uint64_t)st.st_size>limit) {
        close(fd);
        return false;
    }
    size_t size = (size_t)st.st_size, used = 0;
    unsigned char *bytes = malloc(size+1);
    while (bytes && used<=size) {
        ssize_t n = read(fd,bytes+used,size+1-used);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) {
            if (n<0) used=0;
            break;
        }
        used += (size_t)n;
    }
    if (close(fd) || used!=size || !fixture_text(bytes,size)) {
        free(bytes);
        return false;
    }
    *out = (Buffer){bytes,size};
    return true;
}

static int by_name(const void *a, const void *b) {
    return strcmp(*(char *const *)a,*(char *const *)b);
}

static const char *command_name(Suite *s) {
    if (s->batch_mode==ENTRY_PLAN) return "project";
    if (s->batch_mode==FORMAT_PROJECT) return "fmt";
    if (s->batch_mode==DOC_PROJECT) return "doc";
    if (s->batch_mode==COVER_PROJECT) return "prove";
    return s->batch_mode==CHECK_PROJECT ? "check" : s->batch_mode ? "lock" : "test";
}

/* A trailing slash moves the directory name out of the final component
 * that O_NOFOLLOW protects. Keep the original spelling for diagnostics. */
static int open_directory(Context *ctx, const char *path, int flags) {
    size_t n=strlen(path);
    if (n>1 && path[n-1]=='/') {
        char *dir=arena_str(ctx,path);
        while (n>1 && dir[n-1]=='/') dir[--n]=0;
        path=dir;
    }
    return open(path,flags);
}

/* O_NOFOLLOW protects one component at a time. Keep the enumerated
 * directory open while registering each manifest basename. */
static bool inventory(Suite *s) {
    const char *command=command_name(s);
    int flags = O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC;
    int root = open_directory(s->ctx,s->root,flags);
    if (root<0) {
        if (s->project) fprintf(stderr,"c100 %s: cannot open project %s\n",command,s->root);
        return false;
    }
    int fd = -1;
    if (s->project) {
        if (s->locks) {
            int dir = open_directory(s->ctx,s->locks,flags);
            if (dir<0 || close(dir)) {
                fprintf(stderr,"c100 %s: cannot open lock directory %s\n",command,s->locks);
                close(root);
                return false;
            }
        }
        if (s->entry) {
            s->directory=fdopendir(root);
            if (!s->directory) { close(root); return false; }
            s->entries=&s->entry;
            s->rows=s->count=1;
            return true;
        }
        fd = openat(root,"tests",flags);
        if (fd<0) fprintf(stderr,"c100 %s: cannot open %s/tests\n",command,s->root);
        s->entries = arena_alloc(s->ctx,MAX_ENTRIES*sizeof *s->entries);
    } else if (read_text(root,"manifest.json",LIMIT,&s->bank[0])) fd = openat(root,"cases",flags);
    close(root);
    if (fd<0) return false;
    s->directory = fdopendir(fd);
    if (!s->directory) { close(fd); return false; }
    for (;;) {
        errno = 0;
        struct dirent *file = readdir(s->directory);
        if (!file) {
            if (errno) return false;
            break;
        }
        const char *name = file->d_name;
        if (!strcmp(name,".") || !strcmp(name,"..")) continue;
        if (s->project) {
            if (s->rows>=MAX_ENTRIES) return false;
            s->entries[s->rows++] = arena_str(s->ctx,name);
        }
        /* Independently require a verdict for every .c100 entry. */
        if (suffix(name) && ++s->count>MAX_CASES) return false;
    }
    if (s->project) {
        qsort(s->entries,s->rows,sizeof *s->entries,by_name);
        if (!s->count) fprintf(stderr,"c100 %s: no .c100 tests found in tests/\n",command);
    }
    return s->count>0;
}

/* Registration accepts only an inventory row. The installed C100 tool
 * cannot supply a path to a child process. Preflight the complete suite
 * before launching even the first interpreter. */
static bool project_case(Suite *s, unsigned row) {
    if (!s->planned || row>=s->rows || s->registered>=s->count) return false;
    const char *name = s->entries[row];
    if (!suffix(name)) return false;
    struct stat st;
    if (fstatat(dirfd(s->directory),name,&st,AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode)) {
        if (s->entry) fprintf(stderr,"c100 %s: missing or unsafe entry %s/%s\n",command_name(s),s->root,name);
        else fprintf(stderr,"c100 %s: missing or unsafe test tests/%s\n",command_name(s),name);
        return false;
    }
    size_t size = strlen(s->root)+strlen(name)+sizeof "/tests/";
    char *path = arena_alloc(s->ctx,size);
    snprintf(path,size,"%s/%s%s",s->root,s->entry ? "" : "tests/",name);
    if (s->registered && strcmp(s->cases[s->registered-1].path,path)>=0) return false;
    if (s->roots) s->roots[s->registered]=st;
    if (s->pins && !register_lock(s->pins,s->registered,path,&st)) return false;
    char *lock = NULL;
    if (s->locks) {
        size = strlen(s->locks)+strlen(name)+sizeof "/.lock";
        lock = arena_alloc(s->ctx,size);
        snprintf(lock,size,"%s/%s.lock",s->locks,name);
        if (lstat(lock,&st) || !S_ISREG(st.st_mode)) {
            fprintf(stderr,"c100 %s: missing or unsafe lock %s\n",command_name(s),lock);
            return false;
        }
        if (s->lock_files) s->lock_files[s->registered]=st;
    }
    s->cases[s->registered++] = (Case){.path=path,.lock=lock};
    return true;
}

static bool add_case(Suite *s, size_t first, size_t end, unsigned expected) {
    Buffer input = s->bank[0];
    if (first>=end || end>input.used || end-first>NAME_MAX+6 || s->registered>=s->count) return false;
    const unsigned char *file = input.data+first;
    size_t length = end-first, prefix = strlen(s->root)+1;
    if (length<11 || memcmp(file,"cases/",6) || memchr(file+6,'/',length-6) ||
        memchr(file,0,length) || memchr(file,'\\',length)) return false;
    char *path = arena_alloc(s->ctx,prefix+length+1);
    memcpy(path,s->root,prefix-1);
    path[prefix-1] = '/';
    memcpy(path+prefix,file,length);
    if (!suffix(path)) return false;
    for (unsigned i=0; i<s->registered; ++i)
        if (!strcmp(s->cases[i].path,path)) return false;

    Buffer fixture;
    if (!read_text(dirfd(s->directory),path+prefix+6,16*1024*1024,&fixture)) return false;
    s->cases[s->registered++] = (Case){.path=path,.size=(unsigned)fixture.used,.expected=expected};
    free(fixture.data);
    return true;
}

static bool emitted(Suite *s) {
    struct stat st;
    return !lstat(s->executable,&st);
}

/* The coordinator validates the entry and script once. Use those exact
 * arguments on every compiler invocation. No case supplies argv options. */
static int launch_project(Suite *s, Case *c, unsigned mode) {
    char *args[17] = {s->stages[s->active].compiler,mode==PROJECT ? "run" : "build",c->path};
    unsigned n = 3;
    if (mode!=PROJECT) {
        args[n++] = "-o";
        args[n++] = s->executable;
        args[n++] = "--opt";
        args[n++] = mode==1 ? "0" : "2";
    }
    args[n++] = "--print-result";
    args[n++] = "--root";
    args[n++] = s->root;
    if (c->lock) {
        args[n++] = "--locked";
        args[n++] = c->lock;
    }
    if (s->task) {
        args[n++] = "--async";
        args[n++] = s->task;
        if (s->script) {
            args[n++] = "--input-hex";
            args[n++] = s->script;
        }
    }
    args[n] = NULL;
    return invoke_case(args,s->bank+1);
}

static int execute(Suite *s, Case *c, unsigned mode) {
    if (s->lint || s->active>=ACCEPT_ALL || s->registered!=s->count) return -1;
    char *compiler = s->stages[s->active].compiler;
    if (s->project && !s->native) {
        if (mode!=PROJECT || c->executed) return -1;
        c->executed = true;
        s->last_exit = launch_project(s,c,mode);
        return s->last_exit;
    }
    if (mode>4) return -1;
    Stage *stage = &s->stages[s->active];
    if (s->native) {
        /* One build followed by one run for each optimization. A failed
         * build has no run. Neither may reuse another case's executable. */
        unsigned build = 1+2*(stage->completed%2);
        if (stage->phase>=2 || mode!=build+stage->phase) return -1;
    }
    char *check[] = {compiler,"check",c->path,"--json",NULL};
    char *build[] = {compiler,"build",c->path,"-o",s->executable,"--opt",mode==1?"0":"2",NULL};
    char *run[] = {s->executable,NULL};
    bool running = mode==2 || mode==4;
    if (running) {
        struct stat st;
        if (lstat(s->executable,&st) || !S_ISREG(st.st_mode) || !st.st_size) return -1;
    } else if (unlink(s->executable) && errno!=ENOENT) return -1;
    if (s->native && !running) s->last_exit = launch_project(s,c,mode);
    else s->last_exit = invoke_case(!mode ? check : running ? run : build,s->bank+1);
    if (s->native) stage->phase = !running && !s->last_exit ? 1 : 2;
    if (!mode && !fixture_text(s->bank[1].data,s->bank[1].used)) s->bank[1].used = 0;
    if (!running && s->last_exit==2) return -1;
    return s->last_exit;
}

/* Coverage rows can reject a proof or report unavailable tools while
 * still forming a complete inventory. Keep those statuses separate
 * from an invalid input graph or an incomplete output stream. */
static bool coverage_section(Suite *s, Module *module, const char *relative) {
    if (!s->coverage) {
        s->coverage=tool_stream(&s->document);
        if (!s->coverage) return false;
        fputs("{\"schema\":1,\"scope\":\"project-source-functions\","
              "\"whole_program\":false,\"native_code\":false,\"modules\":[",s->coverage);
    }
    FILE *out=s->coverage;
    if (s->rendered) fputc(',',out);
    fputs("{\"path\":",out);
    json_string(out,relative);
    fputs(",\"coverage\":",out);
    int status=write_coverage(out,module,&s->totals);
    if (status>s->proof_status) s->proof_status=status;
    fputc('}',out);
    return !ferror(out) && !s->document.failed;
}

static int finish_coverage(Suite *s, int status) {
    FILE *out=s->coverage;
    CoverageTotals t=s->totals;
    int result=t.failed ? 2 : t.rejected ? 1 : 0;
    if (!status && (!out || result!=s->proof_status ||
        t.total!=t.checked+t.unsupported+t.rejected+t.failed)) status=2;
    if (!status) {
        fprintf(out,"],\"summary\":{\"modules\":%u,\"total\":%" PRIu64 ",\"checked\":%" PRIu64
                ",\"unsupported\":%" PRIu64 ",\"rejected\":%" PRIu64 ",\"failed\":%" PRIu64
                "},\"ok\":%s}\n",s->rendered,t.total,t.checked,t.unsupported,t.rejected,t.failed,
                result ? "false" : "true");
    }
    if (out && fclose(out)) status=2;
    status=tool_finish(&s->document,status);
    return status ? status : result;
}

/* Only the checked graph decides reachability. Stage documentation or
 * coverage while typed declarations still belong to this isolated root.
 * Formatting can wait until every root has passed its checks. */
static bool collect_sources(Suite *s, Module *root) {
    for (Module *m=root; m; m=m->next) {
        if (m!=root && !strncmp(m->name,"std.",4)) continue;
        unsigned before=source_count(s->sources);
        char *path=m->source->path;
        if (!retain_source(s->sources,m->source)) {
            fprintf(stderr,"c100 %s: cannot retain stable source %s\n",command_name(s),path);
            return false;
        }
        if (s->batch_mode==FORMAT_PROJECT || before==source_count(s->sources)) continue;
        size_t n=strlen(s->root);
        if (strncmp(path,s->root,n) || (s->root[n-1]!='/' && path[n]!='/')) return false;
        while (path[n]=='/') ++n;
        bool docs=s->batch_mode==DOC_PROJECT;
        if (!path[n] || (docs ? document_section(m,path+n,&s->document)!=0 :
                                !coverage_section(s,m,path+n))) {
            fprintf(stderr,"c100 %s: cannot %s %s\n",command_name(s),docs ? "document" : "scan",path);
            return false;
        }
        ++s->rendered;
    }
    return true;
}

/* Never select an entry or launch a child for a project check. Keep the
 * ordinary compiler diagnostics intact, including imported source spans. */
static uint32_t check_root(Suite *s, unsigned i) {
    if (!s->roots || s->failed || s->registered!=s->count || i>=s->count || i!=s->checked) {
        s->failed=true;
        return 2;
    }
    Case *c=&s->cases[i];
    Context check={0};
    Options opts={.file=c->path,.root=s->root,.locked=c->lock,.timeout=-1};
    int status=check_project_root(&check,&opts,dirfd(s->directory),&s->roots[i]);
    if (!status && s->sources && !collect_sources(s,check.modules)) status=2;
    context_free(&check);
    const char *relative=c->path+strlen(s->root)+1;
    if (status==2) {
        fprintf(stderr,"c100 %s: cannot check %s\n",command_name(s),c->path);
        s->failed=true;
        return 2;
    }
    if (status) {
        fprintf(stderr,"FAIL %s: source rejected\n",relative);
        ++s->failures;
    } else if (!s->sources) printf("OK %s\n",relative);
    ++s->checked;
    return (uint32_t)status;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Suite *s = data;
    if (id==COUNT) return s->count;
    if (id==MODE) {
        if (s->batch_mode) return s->batch_mode;
        if (s->native) return NATIVE+s->requested;
        return s->project ? PROJECT : s->lint ? UINT32_MAX : s->requested;
    }
    if (id==SOURCES || id==FORMAT) {
        if (!s->sources || s->failed || s->checked!=s->count || s->failures) {
            s->failed=true;
            return UINT32_MAX;
        }
        if (id==SOURCES) return source_count(s->sources);
        if (s->batch_mode!=FORMAT_PROJECT || args[0]!=s->rendered || s->rendered>=source_count(s->sources)) {
            s->failed=true;
            return UINT32_MAX;
        }
        int status=format_index(s->sources,s->rendered);
        if (status==2) s->failed=true;
        else {
            ++s->rendered;
            if (status) ++s->changes;
        }
        return (uint32_t)status;
    }
    if (id==EXISTS) return emitted(s);
    unsigned i = (unsigned)args[0];
    if (id==PLAN) {
        if (!s->project || s->planned || i!=(s->task ? 1u : 0u)) {
            s->invalid_options = i==2 || i==3;
            if (i==2) fputs("c100 test: expected an identifier for --async\n",stderr);
            if (i==3) fputs("c100 test: --input-hex requires up to 32768 pairs of hex digits\n",stderr);
            s->failed = true;
            return UINT32_MAX;
        }
        s->planned = true;
        return 0;
    }
    if (id==GET) {
        if (i>=sizeof s->bank/sizeof *s->bank || args[1]>=s->bank[i].used) return UINT32_MAX;
        return s->bank[i].data[args[1]];
    }
    if (id==ENTRY) {
        if (!s->project || i>=s->rows) return UINT32_MAX;
        char *name = s->entries[i];
        s->bank[3] = (Buffer){(unsigned char *)name,strlen(name)};
        return (uint32_t)s->bank[3].used;
    }
    if (id==REGISTER && s->project) {
        if (project_case(s,i)) return 0;
        s->failed = true;
        return UINT32_MAX;
    }
    if (id==REGISTER) {
        if (add_case(s,i,args[1],(unsigned)args[2])) return 0;
        fprintf(stderr,"c100 test: invalid, missing or duplicate fixture at byte %u\n",i);
        s->failed = true;
        return UINT32_MAX;
    }
    if (id==CHECK_ROOT) return check_root(s,i);
    if (id==PIN) {
        if (!s->pins || s->registered!=s->count) {
            s->failed=true;
            return 2;
        }
        return (uint32_t)lock_step(s->pins,i,(unsigned)args[1]);
    }
    if (id==SELECT) {
        if (s->lint || i>=ACCEPT_ALL || !s->stages[i].compiler ||
            s->registered!=s->count || s->stages[i].completed) {
            s->failed = true;
            return UINT32_MAX;
        }
        s->active = i;
        return 0;
    }
    if (s->active>=ACCEPT_ALL || i>=s->registered) { s->failed=true; return UINT32_MAX; }
    Stage *stage = &s->stages[s->active];
    if (i!=stage->completed/(s->native ? 2 : 1)) { s->failed=true; return UINT32_MAX; }
    Case *c = &s->cases[i];
    const char *relative = c->path+strlen(s->root)+1;
    s->bank[3] = (Buffer){(unsigned char *)relative,strlen(relative)};
    if (id==INFO) return args[1] ? c->size : c->expected;
    if (id==EXEC) {
        int result = execute(s,c,(unsigned)args[1]);
        if (result<0) s->failed = true;
        return (uint32_t)result;
    }
    if (id==REPORT) {
        unsigned reason = (unsigned)args[1];
        if (s->project && (s->native ? stage->phase!=2 && reason!=TOOL_FAILURE : !c->executed)) {
            s->failed=true;
            return UINT32_MAX;
        }
        if (s->native) {
            fprintf(reason ? stderr : stdout,"Stage %u O%u: ",s->active,2*(stage->completed%2));
            stage->phase=0;
        }
        static const char *why[] = {"unknown","check status","diagnostic envelope","missing error",
            "build status","binary existence","program exit","trap code","tool failure",
            "source rejected","program trapped","nonzero result"};
        ++stage->completed;
        if (!reason) {
            if (s->project) printf("PASS %s\n",relative);
            return 0;
        }
        ++stage->failures;
        if (!s->native && s->requested==ACCEPT_ALL) fprintf(stderr,"Stage %u: ",s->active);
        if (s->project && reason==NONZERO)
            fprintf(stderr,"FAIL %s: %s returned %.*s",relative,s->task ? s->task : "main",
                    (int)s->bank[1].used,(char *)s->bank[1].data);
        else fprintf(stderr,"FAIL %s: %s (last exit %d)\n",relative,
                     reason<sizeof why/sizeof *why ? why[reason] : why[0],s->last_exit);
        Buffer *errors = &s->bank[2];
        if (errors->used) fprintf(stderr,"%.*s\n",errors->used>500 ? 500 : (int)errors->used,
                                  (char *)errors->data);
        ++s->failures;
        return 0;
    }
    return UINT32_MAX;
}

static int suite(Context *ctx, int stage, bool lint, char *project, const char *locks,
                 char *task, char *script) {
    char tmp[] = "/tmp/c100-test-XXXXXX", exe[PATH_MAX];
    Suite s = {.ctx=ctx,.lint=lint,.requested=stage<0 ? 0 : stage,.active=ACCEPT_ALL};
    s.native = project && stage>=0;
    s.project = project!=NULL;
    s.locks = locks;
    s.task = task;
    s.script = script;
    if (task) s.bank[4] = (Buffer){(unsigned char *)task,strlen(task)};
    if (script) s.bank[5] = (Buffer){(unsigned char *)script,strlen(script)};
    s.root = project ? project : sibling(ctx,"../tests");
    if (!s.root) return 2;
    if (!lint) {
        ssize_t n = readlink("/proc/self/exe",exe,sizeof exe);
        if (n<0 || n>=(ssize_t)sizeof exe) return 2;
        exe[n] = 0;
        const char *stages[] = {NULL,"stage1","stage2","stage3"};
        /* Resolve every requested compiler before launching the first check. */
        for (unsigned i=0; i<ACCEPT_ALL; ++i) {
            if (s.requested!=ACCEPT_ALL && i!=s.requested) continue;
            char *compiler = i ? sibling(ctx,stages[i]) : exe;
            struct stat st;
            if (!compiler || stat(compiler,&st) || !S_ISREG(st.st_mode) ||
                !st.st_size || access(compiler,X_OK)) {
                fprintf(stderr,"c100 test: requested compiler unavailable (stage %u)\n",i);
                return 2;
            }
            s.stages[i].compiler = compiler;
        }
        s.bank[1].data = arena_alloc(ctx,LIMIT+1);
        s.bank[2].data = arena_alloc(ctx,LIMIT+1);
        if (!project || s.native) {
            if (!mkdtemp(tmp)) { perror("c100 test"); return 2; }
            snprintf(s.executable,sizeof s.executable,"%s/program",tmp);
        }
    }
    int result = 2;
    if (inventory(&s)) {
        s.cases = arena_alloc(ctx,sizeof(Case)*s.count);
        ToolIO io = {.data=&s,.invoke=service};
        result = run_tool(ctx,"../tools/accept.c100",api,&io);
    }
    if (s.directory && closedir(s.directory)) s.failed = true;
    free(s.bank[0].data);
    if (*s.executable) {
        unlink(s.executable);
        if (rmdir(tmp)) { perror("c100 test: cleanup"); return 2; }
    }
    if (s.invalid_options) return 2;
    if (result==2 || s.failed || s.registered!=s.count) {
        if (project) fputs("c100 test: cannot complete project tests in tests/ (invalid inventory or tool failure)\n",stderr);
        else fputs("c100 test: invalid manifest or tool failure\n",stderr);
        return 2;
    }
    for (unsigned i=0; i<ACCEPT_ALL; ++i) {
        if (s.stages[i].compiler && s.stages[i].completed!=s.count*(s.native ? 2 : 1)) {
            fprintf(stderr,"c100 test: incomplete stage %u\n",i);
            return 2;
        }
    }
    if (s.native) {
        unsigned stages = s.requested==ACCEPT_ALL ? ACCEPT_ALL : 1;
        printf("Ran %u project test%s on %u stage%s (%u results), %u failure%s\n",
               s.count,s.count==1?"":"s",stages,stages==1?"":"s",2*s.count*stages,
               s.failures,s.failures==1?"":"s");
    } else if (project) {
        printf("Ran %u project test%s, %u failure%s\n",s.count,s.count==1?"":"s",
               s.failures,s.failures==1?"":"s");
    } else if (s.requested==ACCEPT_ALL) {
        for (unsigned i=0; i<ACCEPT_ALL; ++i) {
            unsigned failures = s.stages[i].failures;
            printf("Stage %u: %u case%s, %u failure%s\n",i,s.count,s.count==1?"":"s",
                   failures,failures==1?"":"s");
        }
        printf("Ran %u case%s on %u stages (%u results), %u failure%s\n",
               s.count,s.count==1?"":"s",(unsigned)ACCEPT_ALL,s.count*ACCEPT_ALL,
               s.failures,s.failures==1?"":"s");
    } else printf("%s %u cases, %u failures\n",lint?"Linted":"Ran",s.count,s.failures);
    if (fflush(stdout) || ferror(stdout)) return 2;
    return result || s.failures ? 1 : 0;
}

int acceptance(Context *ctx, int stage, bool lint) {
    return suite(ctx,stage,lint,NULL,NULL,NULL,NULL);
}

int project_tests(Context *ctx, char *root, const char *locks, int stage, char *task, char *script) {
    return suite(ctx,stage,false,root,locks,task,script);
}

/* A complete project report requires the same root inventory and
 * lock files that authorized the source walk, even for hard-link aliases. */
static bool report_complete(Suite *s) {
    if (!s->rendered || s->rendered!=source_count(s->sources) || !plan_current(s->sources))
        return false;
    for (unsigned i=0; i<s->count; ++i) {
        Case *c=&s->cases[i];
        if (!project_file_current(c->path,&s->roots[i]) ||
            (c->lock && !project_file_current(c->lock,&s->lock_files[i]))) return false;
    }
    return project_inventory_current(s->root,dirfd(s->directory),s->count);
}

/* Read-only checks and lock planning share the installed C100 inventory.
 * Neither mode exposes a compiler or executable subprocess. */
static int project_batch(Context *ctx, char *root, char *dest, unsigned mode) {
    bool formatting=mode==FORMAT_PROJECT, docs=mode==DOC_PROJECT, scan=mode==COVER_PROJECT;
    bool report=formatting || docs || scan;
    bool checking=mode==CHECK_PROJECT || report, verify=mode==VERIFY_SET || mode==VERIFY_ENTRY;
    bool entry=mode==LOCK_ENTRY || mode==VERIFY_ENTRY;
    Suite s = {.ctx=ctx,.project=true,.root=root,.active=ACCEPT_ALL,
               .entry=entry ? "main.c100" : NULL,.batch_mode=mode,.locks=checking ? dest : NULL};
    int status=2;
    if (inventory(&s)) {
        s.cases=arena_alloc(ctx,sizeof(Case)*s.count);
        if (report) {
            s.sources=source_plan(ctx,command_name(&s));
            if (s.locks) s.lock_files=arena_alloc(ctx,sizeof *s.lock_files*s.count);
        }
        if (checking) s.roots=arena_alloc(ctx,sizeof *s.roots*s.count);
        else s.pins=lock_plan(ctx,root,dest,verify,dirfd(s.directory),s.count,entry);
        if (checking || s.pins) {
            ToolIO io = {.data=&s,.invoke=service};
            status=run_tool(ctx,"../tools/accept.c100",api,&io);
            if (s.failed || s.registered!=s.count) status=2;
            if (checking) {
                if (s.checked!=s.count || status!=((s.failures || s.changes) ? 1 : 0)) status=2;
                if (s.sources && !s.failures && !report_complete(&s)) status=2;
            } else status=finish_locks(s.pins,status);
        }
    }
    if (s.directory) {
        int error=closedir(s.directory);
        if (checking && error) status=2;
    }
    if (checking) {
        if (status==2) fprintf(stderr,"c100 %s: incomplete project check (invalid inventory or tool failure)\n",
                               command_name(&s));
        if (scan) return finish_coverage(&s,status);
        if (docs) return tool_finish(&s.document,status);
        if (status==2) return 2;
        if (formatting) {
            if (s.failures) fputs("c100 fmt: project rejected before formatting\n",stderr);
            else printf("Checked %u project file%s, %u formatting failure%s\n",
                        s.rendered,s.rendered==1 ? "" : "s",s.changes,s.changes==1 ? "" : "s");
        } else printf("Checked %u project root%s, %u failure%s\n",s.count,s.count==1 ? "" : "s",
                    s.failures,s.failures==1 ? "" : "s");
        if (fflush(stdout) || ferror(stdout) || ferror(stderr)) return 2;
        return status;
    }
    if (status==2) fprintf(stderr,"c100 lock: cannot %s project locks in %s\n",
                           verify ? "verify" : "publish",dest);
    if (!status) printf("%s %u project lock%s in %s\n",verify ? "Verified" : "Published",
                        s.count,s.count==1 ? "" : "s",dest);
    return status;
}

int project_coverage(Context *ctx, char *root, char *locks) {
    return project_batch(ctx,root,locks,COVER_PROJECT);
}

int project_docs(Context *ctx, char *root, char *locks) {
    return project_batch(ctx,root,locks,DOC_PROJECT);
}

int project_format(Context *ctx, char *root, char *locks) {
    return project_batch(ctx,root,locks,FORMAT_PROJECT);
}

int project_checks(Context *ctx, char *root, char *locks) {
    return project_batch(ctx,root,locks,CHECK_PROJECT);
}

int project_locks(Context *ctx, char *root, char *dest, bool verify, bool entry) {
    if (entry) return project_batch(ctx,root,dest,verify ? VERIFY_ENTRY : LOCK_ENTRY);
    return project_batch(ctx,root,dest,verify ? VERIFY_SET : LOCK_SET);
}

struct ProjectEntry {
    Source *disk_entry;
    Context *inputs;
    ProofInputs *proofs;
    struct stat root, lock, project, locks, parent, prior, planner, writer;
    const char *planner_path, *writer_path;
    const char *lock_dir, *output_dir, *leaf;
    bool replace;
};

static bool same_inode(const struct stat *a, const struct stat *b) {
    return a->st_ino==b->st_ino && a->st_dev==b->st_dev;
}

/* Subscribe before validating even the first candidate. If an editor
 * replaces a missing or invalid directory, lock, entry or tool, the
 * attempt that saw it missing must still arm a usable subscription. */
static bool live_entry_inputs(Context *ctx, struct ProjectEntry *e, const char *root, const char *locks) {
    watch_child(ctx->watch,root,"main.c100");
    if (locks) watch_child(ctx->watch,locks,"main.c100.lock");
    e->planner_path=sibling(ctx,"../tools/accept.c100");
    if (!e->planner_path) return false;
    watch_file(ctx->watch,e->planner_path);
    if (locks) {
        e->writer_path=sibling(ctx,"../tools/lock.c100");
        if (!e->writer_path) return false;
        watch_file(ctx->watch,e->writer_path);
        if (lstat(e->writer_path,&e->writer) || !S_ISREG(e->writer.st_mode)) return false;
    }
    return !lstat(e->planner_path,&e->planner) && S_ISREG(e->planner.st_mode);
}

/* The planner has its own compiler context. Only the validated entry
 * snapshot and optional canonical lock go to the ordinary driver. */
int project_entry(Context *ctx, Context *inputs, Options *o, char *root, const char *locks) {
    struct ProjectEntry *e=arena_alloc(ctx,sizeof *e);
    if (o->live_project && !live_entry_inputs(ctx,e,root,locks)) return 2;
    Case file={0};
    Suite s={.ctx=ctx,.root=root,.locks=locks,.project=true,.entry="main.c100",
             .active=ACCEPT_ALL,.batch_mode=ENTRY_PLAN,.cases=&file,.roots=&e->root,.lock_files=&e->lock};
    if (!inventory(&s)) return 2;
    ToolIO io={.data=&s,.invoke=service};
    Context planner={0};
    int status=run_tool(&planner,"../tools/accept.c100",api,&io);
    context_free(&planner);
    int fd=dirfd(s.directory);
    if (!status && !s.failed && s.planned && s.registered==1 && !fstat(fd,&e->project) &&
        (!locks || !stat(locks,&e->locks)))
        o->overlay=read_regular_source(ctx,fd,s.entry,file.path,&e->root);
    int error=closedir(s.directory);
    if (ctx->errors) return error || ctx->failed ? 2 : 1;
    if (error || !o->overlay) {
        fputs("c100: cannot load project entry main.c100\n",stderr);
        return 2;
    }
    e->disk_entry=o->overlay;
    o->entry=e;
    o->file=file.path;
    o->root=root;
    o->locked=file.lock;
    e->lock_dir=locks;
    e->inputs=inputs;
    if (o->output) {
        const char *slash=strrchr(o->output,'/');
        char *parent=arena_str(ctx,slash ? o->output : ".");
        if (slash) parent[slash-o->output+1]=0;
        e->output_dir=parent;
        e->leaf=slash ? slash+1 : o->output;
        e->replace=!lstat(o->output,&e->prior);
        if ((!e->replace && errno!=ENOENT) || !*e->leaf || stat(parent,&e->parent) ||
            !S_ISDIR(e->parent.st_mode) || (e->replace && !S_ISREG(e->prior.st_mode)) ||
            (locks && same_inode(&e->parent,&e->locks))) {
            fprintf(stderr,"c100: unsafe project output %s\n",o->output);
            return 2;
        }
    }
    return 0;
}

/* The snapshot used by a background worker must also authorize commit.
 * The entry metadata and the job refer to the same immutable inputs. */
int project_freeze(const Options *o, ProofInputs **snapshot, unsigned *failed) {
    struct ProjectEntry *e=o->entry;
    int status=freeze_proofs(e->inputs,o->required,&e->proofs,failed);
    *snapshot=e->proofs;
    return status;
}

/* Use the live compiler's evidence snapshot. Keep tool bytes out of the
 * user's revision. If an input cannot be frozen, diagnose the first
 * failure in request order without crediting an unchecked prefix. */
int project_replay(Context *ctx, const Options *o, unsigned *checked) {
    /* Repeated edit trials replay the same frozen input set against
     * independent typed candidates. No proof verdict is cached. */
    if (o->entry->proofs) return replay_frozen(ctx,o->required,o->entry->proofs,checked);
    ProofInputs *snapshot=NULL;
    unsigned failed=0;
    int status=project_freeze(o,&snapshot,&failed);
    if (!status) return replay_frozen(ctx,o->required,snapshot,checked);
    /* Include the failed slot. For example, an absent root function is
     * rejected before opening its artifact in ordinary standalone mode. */
    RequiredProofs prefix=*o->required;
    prefix.count=failed+1;
    int rc=replay_required(ctx,&prefix,checked);
    if (rc) return rc;
    /* A second read succeeded after the snapshot failed. Never publish
     * from that changed input or report that obligation as checked. */
    *checked=failed;
    return 2;
}

static bool current_directory(Context *ctx, const char *path, const struct stat *before) {
    int fd=open_directory(ctx,path,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return false;
    struct stat now;
    bool ok=!fstat(fd,&now) && same_inode(&now,before);
    return !close(fd) && ok;
}

/* A no-replace writer publishes relative to the original output directory.
 * Revalidate the full project (including this path) after staging bytes. */
int project_new_parent(const Options *o, const char **leaf) {
    struct ProjectEntry *e=o->entry;
    if (!e || !e->output_dir || e->replace) return -1;
    int fd=open(e->output_dir,O_DIRECTORY|O_CLOEXEC|O_PATH);
    struct stat st;
    if (fd<0) return -1;
    if (fstat(fd,&st) || !same_inode(&st,&e->parent)) { close(fd); return -1; }
    *leaf=e->leaf;
    return fd;
}

static bool safe_destination(Context *ctx, const Options *o) {
    struct ProjectEntry *e=o->entry;
    struct stat st;
    if (stat(e->output_dir,&st) || !same_inode(&st,&e->parent) ||
        project_shadow(ctx,o->root,e->output_dir,e->leaf)) return false;
    if (!e->replace) return lstat(o->output,&st) && errno==ENOENT;
    if (!project_file_current(o->output,&e->prior) ||
        (o->locked && same_inode(&e->lock,&e->prior))) return false;
    for (Module *m=ctx->modules; m; m=m->next)
        if (stat(m->source->path,&st) || same_inode(&st,&e->prior)) return false;
    if (o->required) {
        for (unsigned i=0; i<o->required->count; ++i)
            if (stat(o->required->artifact[i],&st) || same_inode(&st,&e->prior)) return false;
    }
    if (stat("/proc/self/exe",&st) || same_inode(&st,&e->prior)) return false;
    const char *tools[]={"../tools/accept.c100","../tools/lock.c100","../tools/cert.c100","runtime.o","task.o",NULL};
    for (unsigned i=0; tools[i]; ++i) {
        char *path=sibling(ctx,tools[i]);
        if (!path || (!stat(path,&st) ? same_inode(&st,&e->prior) : errno!=ENOENT)) return false;
    }
    return true;
}

static bool entry_paths_current(Context *ctx, const Options *o) {
    struct ProjectEntry *e=o->entry;
    return (!e->planner_path || project_file_current(e->planner_path,&e->planner)) &&
           (!e->writer_path || project_file_current(e->writer_path,&e->writer)) &&
           current_directory(ctx,o->root,&e->project) && project_file_current(o->file,&e->root) &&
           (!o->locked || (current_directory(ctx,e->lock_dir,&e->locks) &&
                           project_file_current(o->locked,&e->lock)));
}

/* A rejected editor overlay can have an incomplete graph or E0304.
 * Validate the disk inputs and lock identity before reporting errors.
 * This never authorizes a program, a symbol result or a cache update. */
bool project_rejection_current(Context *ctx, const Options *o) {
    if (!ctx->errors || !entry_paths_current(ctx,o)) return false;
    Options snapshot=*o;
    snapshot.locked=NULL;
    if (!ctx->modules) return source_current(o->entry->disk_entry);
    return sources_match(ctx,&snapshot,o->entry->disk_entry);
}

/* Check before running or launching Clang, then again before publication.
 * The lock and all imported bytes must still authorize this snapshot. */
bool project_entry_current(Context *ctx, const Options *o) {
    struct ProjectEntry *e=o->entry;
    if (!entry_paths_current(ctx,o) || !sources_match(ctx,o,e->disk_entry)) {
        fputs("c100: project entry, imports or lock changed\n",stderr);
        return false;
    }
    if (o->required && (!e->proofs || !proofs_current(e->proofs,o->required))) {
        fputs("c100: project certificate inputs changed\n",stderr);
        return false;
    }
    if (o->output && !safe_destination(ctx,o)) {
        fprintf(stderr,"c100: changed or unsafe project output %s\n",o->output);
        return false;
    }
    return true;
}
