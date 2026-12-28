#define _GNU_SOURCE
#include "tool.h"
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define NAME "c100-" C100_VERSION "-linux-x86_64"
#define OUTPUT "build/" NAME ".tar"
enum { MANIFEST=1, OPEN, NAME_BYTE, WRITE, COPY };
enum { LIMIT=64*1024, MAX_FILE=64*1024*1024, MAX_TOTAL=256*1024*1024 };
typedef struct {
    unsigned char list[LIMIT];
    size_t size, bytes;
    char name[101];
    FILE *source, *output;
    struct stat info;
    unsigned required;
    off_t second, third, stage_size;
    bool failed;
} Archive;

/* Walk each component by descriptor. Do not follow links or wait on pipes. */
FILE *package_input(const char *name, struct stat *info) {
    char path[101];
    if (strlen(name)>=sizeof path) return NULL;
    strcpy(path,name);
    char *part = path;
    int dir = AT_FDCWD;
    for (;;) {
        char *slash = strchr(part,'/');
        if (slash) *slash = 0;
        int fd = -1;
        if (*part && *part!='.')
            fd = openat(dir,part,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC|(slash?O_DIRECTORY:0));
        if (dir!=AT_FDCWD) close(dir);
        if (fd<0) return NULL;
        if (!slash) {
            if (!fstat(fd,info) && S_ISREG(info->st_mode) && info->st_size<=MAX_FILE) {
                FILE *f = fdopen(fd,"rb");
                if (f) return f;
            }
            close(fd);
            return NULL;
        }
        dir = fd;
        part = slash+1;
    }
}

static int select_file(Archive *a, uint64_t start, uint64_t end) {
    static const char *required[] = {
        "build/c100","build/stage1","build/stage2","build/stage3",
        "build/host.o","build/runtime.o","build/shared.o","build/task.o"
    };
    if (a->source || start>=end || end>a->size || end-start>100 ||
        memchr(a->list+start,0,end-start)) return -1;
    int n = snprintf(a->name,sizeof a->name,NAME "/%.*s",(int)(end-start),a->list+start);
    if (n<0 || n>100) return -1;
    const char *path = a->name+sizeof NAME;
    a->source = package_input(path,&a->info);
    if (!a->source) {
        fprintf(stderr,"c100 package: cannot read %s\n",path);
        return -1;
    }
    for (unsigned i=0; i<8; ++i) if (!strcmp(path,required[i])) {
        if (!a->info.st_size || (i<4 && !(a->info.st_mode & 0111))) return -1;
        a->required |= 1u<<i;
    }
    return (int)a->info.st_size;
}

static bool copy_file(Archive *a) {
    if (!a->source || a->bytes+a->info.st_size>MAX_TOTAL) return false;
    unsigned char buf[16384];
    const char *path = a->name+sizeof NAME;
    if (!strcmp(path,"build/stage2")) {
        a->second = (off_t)a->bytes;
        a->stage_size = a->info.st_size;
    }
    if (!strcmp(path,"build/stage3")) {
        if (a->stage_size!=a->info.st_size) return false;
        a->third = (off_t)a->bytes;
    }
    size_t left = (size_t)a->info.st_size;
    while (left) {
        size_t n = left>sizeof buf ? sizeof buf : left;
        if (fread(buf,1,n,a->source)!=n || fwrite(buf,1,n,a->output)!=n) return false;
        left -= n;
        a->bytes += n;
    }
    struct stat after;
    if (fgetc(a->source)!=EOF || ferror(a->source) || fstat(fileno(a->source),&after) ||
        after.st_ctim.tv_sec!=a->info.st_ctim.tv_sec ||
        after.st_ctim.tv_nsec!=a->info.st_ctim.tv_nsec) return false;
    int status = fclose(a->source);
    a->source = NULL;
    return !status;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Archive *a = data;
    if (a->failed) return UINT32_MAX;
    if (id==COPY) {
        if (copy_file(a)) return 0;
    } else {
        uint64_t i = args[0];
        if (id==MANIFEST) return i<a->size ? a->list[i] : UINT32_MAX;
        if (id==NAME_BYTE) return i<strlen(a->name) ? (unsigned char)a->name[i] : UINT32_MAX;
        if (id==OPEN) {
            int size = select_file(a,i,args[1]);
            if (size>=0) return (uint32_t)size;
        }
        if (id==WRITE && i<=255 && ++a->bytes<=MAX_TOTAL && fputc((int)i,a->output)!=EOF) return 0;
    }
    a->failed = true;
    return UINT32_MAX;
}

/* Compare the actual bytes in the archive, including when an unrelated
 * process replaces a stage by rename after it was read. */
static bool fixed_point(Archive *a) {
    if (fflush(a->output) || !a->second || !a->third) return false;
    int fd = fileno(a->output);
    unsigned char x[8192], y[8192];
    for (off_t pos=0; pos<a->stage_size; pos+=(off_t)sizeof x) {
        size_t n = (size_t)(a->stage_size-pos);
        if (n>sizeof x) n = sizeof x;
        if (pread(fd,x,n,a->second+pos)!=(ssize_t)n ||
            pread(fd,y,n,a->third+pos)!=(ssize_t)n || memcmp(x,y,n)) return false;
    }
    return true;
}

/* Compression builds and runs code from the trusted installation, just
 * like bootstrap. The user-visible file changes only after the helper
 * exits successfully with a complete, private output. */
static int verify_archive(char *exe, char *tar) {
    char tmp[] = "build/.package-verify-XXXXXX";
    if (!mkdtemp(tmp)) return 2;
    char object[128], tool[128];
    snprintf(object,sizeof object,"%s/decoder.o",tmp);
    snprintf(tool,sizeof tool,"%s/verify",tmp);
    char *clang = getenv("C100_CLANG");
    char *build[] = {exe,"build","examples/gunzip.c100","--freestanding",
                     "--opt","2","-o",object,NULL};
    char *link[] = {clang ? clang : "clang","-std=c99","-O2","tools/verify_package.c",
                    object,"-o",tool,NULL};
    char *run[] = {tool,OUTPUT ".gz",tar,NULL};
    int status = 2;
    if (!spawn_tool(build) && !spawn_tool(link)) status = spawn_tool(run);
    unlink(object);
    unlink(tool);
    rmdir(tmp);
    return status;
}

static bool compress_archive(char *exe, char *tar) {
    char tmp[] = "build/.package-gzip-XXXXXX";
    if (!mkdtemp(tmp)) return false;
    char tool[128], output[128];
    snprintf(tool,sizeof tool,"%s/writer",tmp);
    snprintf(output,sizeof output,"%s/packed",tmp);
    char *build[] = {exe,"build","tools/gzip.c100","--host","tools/gzip_host.c",
                     "--opt","2","-o",tool,NULL};
    char *run[] = {tool,tar,output,NULL};
    struct stat st;
    bool ok = !spawn_tool(build) && !spawn_tool(run) && !lstat(output,&st) &&
        S_ISREG(st.st_mode) && st.st_size>=20 && !rename(output,OUTPUT ".gz");
    unlink(output);
    unlink(tool);
    rmdir(tmp);
    return ok;
}

int package_tool(Context *ctx, PackageMode mode) {
    char exe[PATH_MAX], local[PATH_MAX];
    if (mode!=PACKAGE_TAR &&
        (!realpath("/proc/self/exe",exe) || !realpath("build/c100",local) || strcmp(exe,local))) {
        fputs("c100: run build/c100 package from its trusted source root\n",stderr);
        return 2;
    }
    static const ToolService api[] = {
        [MANIFEST]={"archive_manifest",1}, [OPEN]={"archive_open",2}, [NAME_BYTE]={"archive_name",1},
        [WRITE]={"io_write",1}, [COPY]={"archive_copy",0}, {0}
    };
    Archive a = {0};
    struct stat info;
    FILE *list = package_input("tools/distribution.txt",&info);
    if (!list) {
        fputs("c100 package: run from the source root with a distribution manifest\n",stderr);
        return 2;
    }
    a.size = fread(a.list,1,LIMIT,list);
    bool ok = !ferror(list) && a.size && a.size<LIMIT && !lstat("build",&info) && S_ISDIR(info.st_mode);
    if (fclose(list) || !ok) return 2;
    char tmp[] = "build/.package-XXXXXX";
    int fd = mkstemp(tmp);
    if (fd<0) { perror("c100 package"); return 2; }
    a.output = fdopen(fd,"wb");
    if (!a.output) { close(fd); unlink(tmp); return 2; }
    ToolIO io = {.data=&a,.invoke=service};
    int status = run_tool(ctx,"../tools/package.c100",api,&io);
    if (a.source) { fclose(a.source); a.failed = true; }
    if (!status && !a.failed && !fixed_point(&a)) a.failed = true;
    ok = !fclose(a.output) && !status && !a.failed && a.required==255;
    if (ok && mode==PACKAGE_VERIFY) {
        status = verify_archive(exe,tmp);
        unlink(tmp);
        if (!status) puts(OUTPUT ".gz");
        else if (status!=1) fputs("c100 package: verification tool or file error\n",stderr);
        return status;
    }
    if (ok) ok = mode==PACKAGE_GZIP ? compress_archive(exe,tmp) : !rename(tmp,OUTPUT);
    if (mode!=PACKAGE_TAR || !ok) unlink(tmp);
    if (!ok) {
        fputs("c100 package: invalid manifest, incomplete stages or archive failure\n",stderr);
        return 2;
    }
    puts(mode==PACKAGE_GZIP ? OUTPUT ".gz" : OUTPUT);
    return 0;
}
