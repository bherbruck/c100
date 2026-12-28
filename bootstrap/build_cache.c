#define _GNU_SOURCE
#include "build_cache.h"
#include "numerical.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

/* One immutable record per key, installed by rename under a cache-directory
 * lock. Its prefix is the complete key. Two independent copies of the ELF
 * and its mode let us check every byte before publishing a restored file.
 * This detects accidental damage in a trusted cache, not malicious writers. */
struct BuildCache {
    Context *ctx;
    const Options *options;
    char **cmd;
    const char *dest;
    int lock;
    char *pending, *entry;
    FILE *stage;
    off_t prefix;
    bool ready, occupied;
    dev_t device;
    ino_t inode;
};

typedef struct {
    FILE *stage;
    uint64_t hash;
    bool compare;
} Key;

static char *join(Context *c, const char *dir, const char *file) {
    char *s = arena_alloc(c,strlen(dir)+strlen(file)+2);
    sprintf(s,"%s/%s",dir,file);
    return s;
}

/* The hash selects a candidate only. All hits require exact equality. */
static bool bytes(Key *k, const void *data, size_t size) {
    const unsigned char *p = data;
    if (k->compare) {
        unsigned char buf[8192];
        while (size) {
            size_t n = size < sizeof buf ? size : sizeof buf;
            if (fread(buf,1,n,k->stage)!=n || memcmp(p,buf,n)) return false;
            p += n;
            size -= n;
        }
        return true;
    }
    for (size_t i=0; i<size; ++i) k->hash = (k->hash ^ p[i]) * UINT64_C(1099511628211);
    return fwrite(p,1,size,k->stage)==size;
}

static bool field(Key *key, const char *s) {
    return bytes(key,s,strlen(s)+1);
}

static bool input(Key *key, const char *path) {
    int fd = open(path,O_RDONLY|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return false;
    struct stat st;
    bool ok = !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size>0 &&
              bytes(key,&st.st_size,sizeof st.st_size);
    off_t left = ok ? st.st_size : 0;
    unsigned char buf[16384];
    while (ok) {
        ssize_t n = read(fd,buf,sizeof buf);
        if (n<0 && errno==EINTR) continue;
        if (!n) { ok = !left; break; }
        if (n<0 || n>left || !bytes(key,buf,(size_t)n)) { ok = false; break; }
        left -= n;
    }
    return !close(fd) && ok;
}

static char *locate(Context *c, char *name) {
    if (strchr(name,'/')) return name;
    const char *env = getenv("PATH");
    char *path = arena_str(c,env ? env : "/bin:/usr/bin"), *dir;
    while ((dir = strsep(&path,":"))) {
        char *file = join(c,*dir ? dir : ".",name);
        struct stat st;
        if (!stat(file,&st) && S_ISREG(st.st_mode) && !access(file,X_OK)) return file;
    }
    return NULL;
}

static bool aliases_output(BuildCache *b, const char *path) {
    struct stat src, dst;
    return !stat(b->dest,&dst) && !stat(path,&src) &&
           src.st_dev==dst.st_dev && src.st_ino==dst.st_ino;
}

/* Local identities avoid spawning version probes. Linux ctime detects
 * same-size rewrites even if the mtime has been restored. */
static bool tool(BuildCache *b, Key *k, char *name, bool required) {
    char real[PATH_MAX];
    struct stat st;
    char *file = locate(b->ctx,name);
    if (!file) return !required && field(k,"absent");
    if (access(file,X_OK) || aliases_output(b,file) || !realpath(file,real) || stat(file,&st) ||
        !S_ISREG(st.st_mode) || !st.st_size) return false;
    uint64_t identity[] = {st.st_dev,st.st_ino,st.st_size,st.st_ctim.tv_sec,
                           st.st_ctim.tv_nsec,st.st_mtim.tv_sec,st.st_mtim.tv_nsec};
    return field(k,file) && field(k,real) && bytes(k,identity,sizeof identity);
}

static bool key(BuildCache *b, bool verify) {
    static const char *const settings[] = {
        "PATH","LD_LIBRARY_PATH","LIBRARY_PATH","COMPILER_PATH","GCC_EXEC_PREFIX",
        "CLANG_CONFIG_FILE_SYSTEM_DIR","CLANG_CONFIG_FILE_USER_DIR","SOURCE_DATE_EPOCH",
        "C100_CACHE_TOOLCHAIN",NULL
    };
    char **cmd = b->cmd;
    char cwd[PATH_MAX];
    mode_t mask = umask(0);
    umask(mask);
    Key k = {b->stage,UINT64_C(14695981039346656037),verify};
    uint64_t profile[] = {C100_RUNTIME_ABI,mask};
    /* Ignore random temporary filenames. No other arguments may be omitted. */
    if (fseeko(k.stage,0,SEEK_SET) || (cmd[6] && (strcmp(cmd[6],"-lm") || cmd[7])) ||
        strcmp(cmd[2],"-o") ||
        !field(&k,"C100 native executable v1") || !field(&k,C100_VERSION) ||
        !field(&k,C100_TARGET) || !bytes(&k,profile,sizeof profile) ||
        !getcwd(cwd,sizeof cwd) || !field(&k,cwd) || !field(&k,cmd[0]) ||
        !field(&k,cmd[1]) || !field(&k,cmd[2]) || !field(&k,cmd[5]) || !field(&k,cmd[6] ? cmd[6] : "") ||
        !tool(b,&k,"/proc/self/exe",true) || !tool(b,&k,cmd[0],true) ||
        !tool(b,&k,"ld",false)) return false;
    for (int i=0; settings[i]; ++i) {
        char *s = getenv(settings[i]);
        if (!field(&k,settings[i]) || !field(&k,s ? "set" : "unset") || (s && !field(&k,s)))
            return false;
    }
    if (aliases_output(b,cmd[5]) || !input(&k,cmd[4]) || !input(&k,cmd[5])) return false;
    if (verify) return ftello(k.stage)==b->prefix;
    b->prefix = ftello(k.stage);
    if (b->prefix<=0 || fflush(k.stage)) return false;
    sprintf(b->entry,"%016" PRIx64 ".bin",k.hash);
    return true;
}

static bool transfer(FILE *from, FILE *to, off_t length, bool compare) {
    unsigned char data[16384], other[16384];
    while (length>0) {
        size_t n = length<(off_t)sizeof data ? (size_t)length : sizeof data;
        if (fread(data,1,n,from)!=n) return false;
        if (compare) {
            if (fread(other,1,n,to)!=n || memcmp(data,other,n)) return false;
        } else if (fwrite(data,1,n,to)!=n) return false;
        length -= (off_t)n;
    }
    return true;
}

static bool executable(FILE *f, uint64_t size) {
    Elf64_Ehdr h;
    return !fseeko(f,0,SEEK_SET) && fread(&h,1,sizeof h,f)==sizeof h &&
           !memcmp(h.e_ident,ELFMAG,SELFMAG) && h.e_ident[EI_CLASS]==ELFCLASS64 &&
           h.e_ident[EI_DATA]==ELFDATA2LSB && h.e_machine==EM_X86_64 &&
           (h.e_type==ET_EXEC || h.e_type==ET_DYN) && h.e_entry &&
           h.e_ehsize==sizeof h && h.e_phnum && h.e_phentsize==sizeof(Elf64_Phdr) &&
           h.e_phoff<=size && size-h.e_phoff >= (uint64_t)h.e_phnum*h.e_phentsize &&
           h.e_shnum && h.e_shentsize==sizeof(Elf64_Shdr) &&
           h.e_shoff<=size && size-h.e_shoff >= (uint64_t)h.e_shnum*h.e_shentsize;
}

static int restore(BuildCache *b, FILE *record, off_t size) {
    uint64_t info[2], check[2];
    if (size<=b->prefix || fseeko(b->stage,0,SEEK_SET) ||
        !transfer(record,b->stage,b->prefix,true) ||
        fread(info,1,sizeof info,record)!=sizeof info ||
        info[0]>0777 || !(info[0]&0100) || !info[1] || info[1]>(uint64_t)size/2 ||
        (uint64_t)(size-b->prefix)!=2*(sizeof info+info[1])) return 0;
    FILE *out = fopen(b->cmd[3],"w+bx");
    if (!out) return -1;
    bool ok = transfer(record,out,info[1],false) &&
              fread(check,1,sizeof check,record)==sizeof check &&
              !memcmp(info,check,sizeof info) && !fseeko(out,0,SEEK_SET) &&
              transfer(record,out,info[1],true) && executable(out,info[1]);
    bool failed = ferror(out) || (ok && fchmod(fileno(out),(mode_t)info[0]));
    if (fclose(out) || failed) return -1;
    if (ok) return 1;
    return unlink(b->cmd[3]) ? -1 : 0;
}

#define NAMESPACE "c100-native-v1"

static bool directory(const char *path, bool private) {
    struct stat st;
    if (mkdir(path,0700) && errno!=EEXIST) return false;
    return !lstat(path,&st) && S_ISDIR(st.st_mode) && st.st_uid==geteuid() &&
           !(st.st_mode & (private ? 0077 : 0022));
}

static int lookup(BuildCache *b, Options *o, const char *parent) {
    /* Clang can rewrite the argument list using this undocumented setting.
     * Do not cache such a build or persist arbitrary flags from the environment. */
    if (getenv("CCC_OVERRIDE_OPTIONS")) {
        fputs("c100: --cache does not support CCC_OVERRIDE_OPTIONS\n",stderr);
        return -1;
    }
    char *dir = arena_str(b->ctx,o->cache_dir);
    size_t n = strlen(dir);
    while (n>1 && dir[n-1]=='/') dir[--n] = 0;
    /* Creating a missing cache must not create the requested output as a
     * directory. Both parents may have been spelled through aliases. */
    char base[PATH_MAX];
    const char *name = strrchr(o->output,'/');
    name = name ? name+1 : o->output;
    char *last = strrchr(dir,'/');
    if (!strcmp(last ? last+1 : dir,name)) {
        char *up = arena_str(b->ctx,dir);
        if (last) up[last-dir+1] = 0;
        if (!realpath(last ? up : ".",base) || !strcmp(base,parent)) return -1;
    }
    if (!directory(dir,false) || !realpath(dir,base)) return -1;
    if (!strcmp(parent,base) && !strcmp(name,NAMESPACE)) return -1;
    char *space = join(b->ctx,base,NAMESPACE);
    if (!directory(space,true)) return -1;
    /* Never let the requested output replace a cache record. */
    if (!strncmp(parent,space,strlen(space)) &&
        (!parent[strlen(space)] || parent[strlen(space)]=='/')) return -1;
    b->lock = open(space,O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
    if (b->lock<0 || flock(b->lock,LOCK_EX)) return -1;
    char *tmp = join(b->ctx,space,".pending-XXXXXX");
    int fd = mkostemp(tmp,O_CLOEXEC);
    if (fd<0) return -1;
    b->pending = tmp;
    b->stage = fdopen(fd,"w+b");
    if (!b->stage) { close(fd); return -1; }
    b->entry = arena_alloc(b->ctx,32);
    if (!key(b,false)) return -1;
    fd = openat(b->lock,b->entry,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return errno==ENOENT ? 0 : -1;
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_nlink!=1 || st.st_uid!=geteuid() ||
        (st.st_mode&0077)) { close(fd); return -1; }
    /* A mismatched record is normally replaceable on a miss. Never replace
     * this invocation's proof input even if placed at that exact cache key. */
    if (proof_input(&st,o)) {
        close(fd);
        return -1;
    }
    b->occupied=true;
    b->device=st.st_dev;
    b->inode=st.st_ino;
    FILE *record = fdopen(fd,"rb");
    if (!record) { close(fd); return -1; }
    int result = restore(b,record,st.st_size);
    bool failed = ferror(record) || ferror(b->stage);
    return fclose(record) || failed ? -1 : result;
}

int build_cache_lookup(Context *c, BuildCache **handle, Options *o, const char *parent, char **cmd) {
    BuildCache *b = *handle = arena_alloc(c,sizeof *b);
    b->ctx = c;
    b->options = o;
    b->cmd = cmd;
    b->dest = o->output;
    b->lock = -1;
    int hit = lookup(b,o,parent);
    if (hit<0) fputs("c100: cannot open build cache or identify native build inputs\n",stderr);
    return hit;
}

static bool save(BuildCache *b) {
    struct stat st;
    FILE *out = fopen(b->cmd[3],"rb");
    if (!out) return false;
    bool ok = !fstat(fileno(out),&st) && S_ISREG(st.st_mode) && st.st_size>0 &&
              (st.st_mode&0100) && executable(out,st.st_size) && !fseeko(b->stage,b->prefix,SEEK_SET);
    if (ok) {
        uint64_t info[] = {st.st_mode&0777,st.st_size};
        for (unsigned i=0; ok && i<2; ++i)
            ok = !fseeko(out,0,SEEK_SET) && fwrite(info,1,sizeof info,b->stage)==sizeof info &&
                 transfer(out,b->stage,st.st_size,false);
    }
    if (fclose(out) || !ok || fflush(b->stage) || fsync(fileno(b->stage))) return false;
    b->ready = true;
    return true;
}

/* Even with a private cache lock, do not replace a file that appeared
 * during linking or acquired a protected alias since lookup. */
static bool replaceable(const BuildCache *b) {
    struct stat st;
    if (fstatat(b->lock,b->entry,&st,AT_SYMLINK_NOFOLLOW))
        return errno==ENOENT && !b->occupied;
    return b->occupied && b->device==st.st_dev && b->inode==st.st_ino &&
           S_ISREG(st.st_mode) && st.st_nlink==1 && !proof_input(&st,b->options);
}

bool build_cache_prepare(BuildCache *b, bool hit) {
    bool ok = key(b,true) && (hit || (save(b) && replaceable(b)));
    if (fclose(b->stage)) ok = false;
    b->stage = NULL;
    if (!ok) fputs("c100: build inputs changed or failed to stage cached executable\n",stderr);
    return ok;
}

void build_cache_close(BuildCache *b, bool published) {
    if (!b) return;
    if (b->stage) fclose(b->stage);
    if (published && b->ready) {
        if (!renameat(AT_FDCWD,b->pending,b->lock,b->entry)) b->pending = NULL;
        else perror("c100: built executable but could not publish cache record");
    }
    if (b->pending) unlink(b->pending);
    if (b->lock>=0) close(b->lock);
}
