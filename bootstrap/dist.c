#define _GNU_SOURCE
#include "tool.h"
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <limits.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define NAME "c100-" C100_VERSION "-linux-x86_64"
#define TAR "build/" NAME ".tar"
#define PACKED TAR ".gz"
enum { COUNT=1, COPY, JOB, NEXT, HEADER, NAME_BYTE, MODE, EXTRACT, END, COMPARE, PATH_BYTE, PROVE, CHECK_SOURCE };
enum { LIMIT=65536, MAX_FILES=16384, MAX_BYTES=256*1024*1024, MAX_ZIP=301989908 };

typedef struct {
    char src[64], out[64], list[LIMIT], *rows[MAX_FILES], name[101];
    unsigned char header[512];
    unsigned count, copied, extracted, bytes;
    FILE *tar;
    bool active, sealed, matched, failed;
} Release;

/* Recheck paths at the file boundary, even after the C100 manifest preflight.
 * Staged trees have private, newly created roots. */
static bool inventory(Release *r) {
    struct stat st;
    FILE *f = package_input("tools/distribution.txt",&st);
    if (!f) return false;
    size_t n = fread(r->list,1,LIMIT,f);
    bool ok = !ferror(f) && n && n<LIMIT && r->list[n-1]=='\n' && !memchr(r->list,0,n);
    if (fclose(f) || !ok) return false;
    char *line = r->list;
    while (line<r->list+n) {
        char *end = strchr(line,'\n');
        if (!end || end-line<3 || r->count==MAX_FILES || (line[0]!='+' && line[0]!='-') ||
            line[1]!=' ' || (size_t)(end-line-2)+sizeof NAME>100) return false;
        *end = 0;
        bool first = true;
        for (char *p=line+2; p<end; ++p) {
            if (*p<32 || *p>126 || *p=='\\' || (first && (*p=='.' || *p=='/' || *p==' '))) return false;
            first = *p=='/';
        }
        if (first || (r->count && strcmp(r->rows[r->count-1]+2,line+2)>=0)) return false;
        r->rows[r->count++] = line;
        line = end+1;
    }
    return true;
}

static bool copy_to(const char *root, const char *row, FILE *input, size_t size) {
    char path[180];
    int n = snprintf(path,sizeof path,"%s/%s",root,row+2);
    if (n<0 || (size_t)n>=sizeof path) return false;
    for (char *p=path+strlen(root)+1; *p; ++p) if (*p=='/') {
        *p = 0;
        struct stat st;
        if ((mkdir(path,0700) && errno!=EEXIST) || lstat(path,&st) || !S_ISDIR(st.st_mode)) return false;
        *p = '/';
    }
    FILE *out = fopen(path,"wbx");
    if (!out) return false;
    unsigned char data[16384];
    bool ok = !fchmod(fileno(out),*row=='+' ? 0755 : 0644);
    while (ok && size) {
        size_t len = size<sizeof data ? size : sizeof data;
        ok = fread(data,1,len,input)==len && fwrite(data,1,len,out)==len;
        size -= len;
    }
    return !fclose(out) && ok;
}

static bool source(Release *r, uint64_t index) {
    if (index!=r->copied || index>=r->count) return false;
    const char *row = r->rows[r->copied++];
    if (!strncmp(row+2,"build/",6)) return true;
    struct stat st, after;
    FILE *f = package_input(row+2,&st);
    if (!f) return false;
    bool ok = st.st_size>=0 && st.st_size<=MAX_BYTES-r->bytes &&
        copy_to(r->src,row,f,(size_t)st.st_size) && fgetc(f)==EOF && !ferror(f) &&
        !fstat(fileno(f),&after) && st.st_ctim.tv_sec==after.st_ctim.tv_sec &&
        st.st_ctim.tv_nsec==after.st_ctim.tv_nsec;
    if (ok) r->bytes += (unsigned)st.st_size;
    return !fclose(f) && ok;
}

extern char **environ;
static bool launch(const char *dir, char **args, bool quiet) {
    posix_spawn_file_actions_t actions;
    if (posix_spawn_file_actions_init(&actions)) return false;
    pid_t pid;
    int e = posix_spawn_file_actions_addchdir_np(&actions,dir);
    if (!e) e = quiet ? posix_spawn_file_actions_addopen(&actions,STDOUT_FILENO,"/dev/null",O_WRONLY,0) :
                        posix_spawn_file_actions_adddup2(&actions,STDERR_FILENO,STDOUT_FILENO);
    if (!e) e = posix_spawnp(&pid,args[0],&actions,NULL,args,environ);
    posix_spawn_file_actions_destroy(&actions);
    if (e) {
        fprintf(stderr,"c100 dist: cannot start %s: %s\n",args[0],strerror(e));
        return false;
    }
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return false;
    return WIFEXITED(status) && WEXITSTATUS(status)==0;
}

/* No project-defined commands or arbitrary shell strings. Only run the
 * extracted tools after the cursor has exhausted the entire archive. */
static bool job(Release *r, uint64_t id, uint64_t stage) {
    if (stage>3 || r->copied!=r->count || (id>=6 && !r->sealed)) return false;
    char number[] = {(char)('0'+stage),0};
    char *jobs[][9] = {
        {NULL},
        {"sh","bootstrap/stage0.sh","--release"},
        {"build/c100","bootstrap"},
        {"build/c100","package"},
        {"build/c100","package","--gzip"},
        {"build/c100","package","--verify"},
        {"build/c100","package","--check-manifest"},
        {"build/stage3","check","tools/dist.c100"},
        {"build/c100","test","--stage",number},
        {"build/c100","prove","std/math.c100","--certify","clamp","-o","build/clamp.cert"},
        {"build/c100","check","std/math.c100","--require-cert","clamp","build/clamp.cert"},
        {"build/c100","package","--gzip"},
        {"build/c100","package"},
        {"build/c100","test","--examples"}
    };
    if (!id || id>=sizeof jobs/sizeof *jobs) return false;
    if (launch(id<6 ? r->src : r->out,jobs[id],false)) return true;
    fprintf(stderr,"c100 dist: failed %s %s\n",jobs[id][0],jobs[id][1]);
    return false;
}

static FILE *bounded(const char *path, off_t limit) {
    int fd = open(path,O_RDONLY|O_CLOEXEC|O_NONBLOCK|O_NOFOLLOW);
    if (fd<0) return NULL;
    struct stat st;
    if (!fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size>0 && st.st_size<=limit) {
        FILE *f = fdopen(fd,"rb");
        if (f) return f;
    }
    close(fd);
    return NULL;
}

static bool next_member(Release *r, uint64_t row) {
    if (row!=r->extracted || row>=r->count || r->active) return false;
    if (!r->tar) {
        char path[128];
        snprintf(path,sizeof path,"%s/" TAR,r->src);
        r->tar = bounded(path,MAX_BYTES);
        if (!r->tar) return false;
    }
    int n = snprintf(r->name,sizeof r->name,NAME "/%s",r->rows[row]+2);
    r->active = n>0 && n<=100 && fread(r->header,1,512,r->tar)==512;
    return r->active;
}

static bool zeros(FILE *file, size_t n) {
    while (n--) if (fgetc(file)!=0) return false;
    return true;
}

static bool extract(Release *r, uint64_t size) {
    if (!r->active || size>64*1024*1024 ||
        !copy_to(r->out,r->rows[r->extracted],r->tar,(size_t)size) ||
        !zeros(r->tar,(512-size%512)%512)) return false;
    r->active = false;
    ++r->extracted;
    return true;
}

static int compare(const char *left, const char *right) {
    FILE *a = bounded(left,MAX_ZIP), *b = bounded(right,MAX_ZIP);
    int status = 2;
    if (a && b) for (;;) {
        unsigned char x[16384], y[16384];
        size_t n = fread(x,1,sizeof x,a), m = fread(y,1,sizeof y,b);
        if (ferror(a) || ferror(b)) break;
        if (n!=m || memcmp(x,y,n)) { status=1; break; }
        if (!n) { status=0; break; }
    }
    if (a && fclose(a)) status = 2;
    if (b && fclose(b)) status = 2;
    return status;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Release *r = data;
    if (r->failed) return UINT32_MAX;
    if (id==COUNT) return r->count;
    if (id==COPY && source(r,args[0])) return 0;
    if (id==JOB && job(r,args[0],args[1])) return 0;
    if (id==NEXT && next_member(r,args[0])) return 0;
    if (id==HEADER && r->active && args[0]<512) return r->header[args[0]];
    if (id==NAME_BYTE && r->active && args[0]<100)
        return args[0]<strlen(r->name) ? (unsigned char)r->name[args[0]] : 0;
    if (id==MODE && r->active) return *r->rows[r->extracted]=='+' ? 0755 : 0644;
    if (id==EXTRACT && extract(r,args[0])) return 0;
    if (id==END && r->tar && r->extracted==r->count && zeros(r->tar,1024) &&
        fgetc(r->tar)==EOF && !ferror(r->tar)) {
        r->sealed=true;
        return 0;
    }
    if (id==PATH_BYTE && args[0]<r->count) {
        const char *path = r->rows[args[0]]+2;
        return args[1]<strlen(path) ? (unsigned char)path[args[1]] : UINT32_MAX;
    }
    if (id==CHECK_SOURCE && r->sealed && args[0]<r->count && args[1]<=3) {
        char *drivers[] = {"build/c100","build/stage1","build/stage2","build/stage3"};
        char *path = r->rows[args[0]]+2;
        char *check[] = {drivers[args[1]],"check",path,NULL,NULL,NULL};
        if (!strncmp(path,"tools/",6)) {
            check[3]="--root";
            check[4]=".";
        }
        if (launch(r->out,check,true)) return 0;
        fprintf(stderr,"c100 dist: %s rejected %s or failed to run\n",check[0],path);
    }
    if (id==PROVE && r->sealed && args[0]<r->count) {
        char *path = r->rows[args[0]]+2;
        char *proof[] = {"build/c100","prove",path,"--strict",NULL};
        if (!strncmp(path,"std/",4) && launch(r->out,proof,true)) return 0;
        fprintf(stderr,"c100 dist: strict verification failed for %s\n",path);
    }
    if (id==COMPARE && r->sealed) {
        char a[128], b[128];
        snprintf(a,sizeof a,"%s/" TAR,r->src);
        snprintf(b,sizeof b,"%s/" TAR,r->out);
        if (!compare(a,b)) {
            snprintf(a,sizeof a,"%s/" PACKED,r->src);
            snprintf(b,sizeof b,"%s/" PACKED,r->out);
            if (!compare(a,b)) { r->matched=true; return 0; }
        }
        fputs("c100 dist: extracted package did not reproduce the archive\n",stderr);
    }
    r->failed = true;
    return UINT32_MAX;
}

static int discard(const char *path, const struct stat *st, int type, struct FTW *ftw) {
    (void)st; (void)type; (void)ftw;
    return remove(path);
}

int dist_tool(Context *ctx, bool check) {
    static const ToolService api[] = {
        [COUNT]={"io_count",0}, [COPY]={"io_copy",1}, [JOB]={"io_job",2},
        [NEXT]={"io_next",1}, [HEADER]={"io_header",1}, [NAME_BYTE]={"io_name",1},
        [MODE]={"io_mode",0}, [EXTRACT]={"io_extract",1}, [END]={"io_end",0},
        [COMPARE]={"io_compare",0}, [PATH_BYTE]={"io_path",2}, [PROVE]={"io_prove",1},
        [CHECK_SOURCE]={"io_check",2}, {0}
    };
    char exe[PATH_MAX], local[PATH_MAX];
    struct stat st;
    if (!realpath("/proc/self/exe",exe) || !realpath("build/c100",local) ||
        strcmp(exe,local) || lstat("build",&st) || !S_ISDIR(st.st_mode)) {
        fputs("c100 dist: run build/c100 dist from its trusted source root\n",stderr);
        return 2;
    }
    if (setenv("LC_ALL","C",1)) return 2;
    char *preflight[] = {exe,"package","--check-manifest",NULL};
    int status = spawn_tool(preflight);
    if (status) return status==1 ? 1 : 2;
    Release *r = arena_alloc(ctx,sizeof(*r));
    char tmp[] = "build/.dist-XXXXXX";
    if (!inventory(r) || !mkdtemp(tmp)) return 2;
    snprintf(r->src,sizeof r->src,"%s/source",tmp);
    snprintf(r->out,sizeof r->out,"%s/install",tmp);
    ToolIO io = {.data=r,.invoke=service};
    status = 2;
    if (!mkdir(r->src,0700) && !mkdir(r->out,0700) &&
        !run_tool(ctx,"../tools/dist.c100",api,&io) && !r->failed && r->matched) {
        char packed[128];
        snprintf(packed,sizeof packed,"%s/" PACKED,r->src);
        if (check) status = compare(packed,PACKED);
        else if (!rename(packed,PACKED)) status = 0;
    }
    if (r->tar) fclose(r->tar);
    if (nftw(tmp,discard,16,FTW_DEPTH|FTW_PHYS)) perror("c100 dist: private cleanup");
    if (!status) puts(PACKED);
    else fputs(status==1 ? "c100 dist: archive differs from clean rebuild\n" :
                           "c100 dist: release failed\n",stderr);
    return status;
}
