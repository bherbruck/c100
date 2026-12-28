#ifndef C100_LOCK_STREAM_H
#define C100_LOCK_STREAM_H

#include "driver.h"
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define LOCK_DIAGNOSTIC "Project imports, dependency bytes or toolchain configuration differ from lock"
enum { MAX_LOCK=64*1024*1024 };
typedef struct {
    FILE *file;
    bool writing, mismatch;
    size_t size;
} LockStream;

/* Compare the canonical stream directly. A lock supplies no paths to
 * resolve, lengths to allocate or code to execute. */
static inline bool lock_transfer(LockStream *l, const char *data, size_t size) {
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

static inline bool lock_header(LockStream *l, const char *target) {
    char config[256];
    int n = snprintf(config,sizeof config,"C100-lock 1 %s %s ABI=%d effects=%d\n",
                     C100_VERSION,target ? target : C100_TARGET,C100_RUNTIME_ABI,EFFECT_SUMMARY_VERSION);
    return n>0 && (size_t)n<sizeof config && lock_transfer(l,config,(size_t)n);
}

static inline bool lock_open(LockStream *l, const char *path) {
    struct stat info;
    int fd = open(path,O_RDONLY|O_NONBLOCK|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return false;
    if (!fstat(fd,&info) && S_ISREG(info.st_mode)) l->file = fdopen(fd,"rb");
    if (!l->file) close(fd);
    return l->file!=NULL;
}

/* 0 exact match, 1 stale graph, 2 host I/O failure. Always closes. */
static inline int lock_complete(LockStream *l) {
    if (fgetc(l->file)!=EOF) l->mismatch = true;
    bool error = ferror(l->file);
    if (fclose(l->file)) error = true;
    l->file = NULL;
    return error ? 2 : l->mismatch;
}

#endif
