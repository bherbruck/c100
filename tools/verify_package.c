/* File adapter for C100's freestanding gzip decoder. No archive extraction.
 * The second file is a private tar freshly written by the C100 packager. */
#define _POSIX_C_SOURCE 200809L
#include "../runtime/core.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { MAX_TAR = 256 * 1024 * 1024, MAX_GZIP = 301989908, FRAME_CELLS = 524288 };

typedef struct {
    int fd;
    size_t size;
    struct stat info;
} Input;

static int open_file(Input *in, const char *path, size_t limit) {
    in->fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (in->fd < 0 || fstat(in->fd,&in->info) || !S_ISREG(in->info.st_mode) ||
        in->info.st_size < 0 || (uint64_t)in->info.st_size > limit) return 0;
    in->size = (size_t)in->info.st_size;
    return 1;
}

static int unchanged(const Input *in, const char *path) {
    struct stat now;
    return !lstat(path,&now) && in->info.st_dev == now.st_dev && in->info.st_ino == now.st_ino &&
        in->info.st_size == now.st_size && in->info.st_ctim.tv_sec == now.st_ctim.tv_sec &&
        in->info.st_ctim.tv_nsec == now.st_ctim.tv_nsec;
}

static int read_exact(int fd, unsigned char *p, size_t n) {
    while (n) {
        ssize_t count = read(fd,p,n);
        if (count < 0 && errno == EINTR) continue;
        if (count <= 0) return 0;
        n -= (size_t)count;
        p += count;
    }
    return 1;
}

static int compare(const Input *gzip, const Input *tar) {
    /* Bound memory by the trusted tar size and actual compressed length,
     * never by the size field supplied in the gzip trailer. */
    /* A fixed block needs at most nine bits per decoded byte. The
     * shortest match costs at most 25 bits for its three bytes. Stored
     * blocks need just 23 bytes of framing. Reject impossible lengths
     * before reserving scratch even for a sparse regular file. */
    if (gzip->size < 20 || gzip->size > tar->size + tar->size/8 + 32) return 1;
    size_t cells = gzip->size + tar->size + FRAME_CELLS;
    uint64_t *scratch = calloc(cells,sizeof(*scratch));
    uint8_t *input = malloc(gzip->size+1), *output = calloc(tar->size+1,1);
    int status = 2;
    if (!scratch || !input || !output || !read_exact(gzip->fd,input,gzip->size)) goto done;
    int32_t n = -1;
    int trap = c100_transform(scratch,cells,input,gzip->size,output,tar->size,&n);
    if (trap) {
        fprintf(stderr,"c100 package: decoder trap T%04d\n",trap);
        goto done;
    }
    status = 1;
    if (n < 0 || (size_t)n != tar->size) goto done;
    unsigned char expected[16384];
    for (size_t i=0; i<tar->size; i+=sizeof expected) {
        size_t len = tar->size-i;
        if (len>sizeof expected) len=sizeof expected;
        if (!read_exact(tar->fd,expected,len)) { status=2; goto done; }
        if (memcmp(expected,output+i,len)) goto done;
    }
    status = 0;
done:
    free(input);
    free(output);
    free(scratch);
    return status;
}

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    Input gzip = {.fd=-1}, tar = {.fd=-1};
    int status = 2;
    if (open_file(&gzip,argv[1],MAX_GZIP) && open_file(&tar,argv[2],MAX_TAR)) {
        status = compare(&gzip,&tar);
        if (!unchanged(&gzip,argv[1]) || !unchanged(&tar,argv[2])) status = 2;
    }
    if (gzip.fd >= 0 && close(gzip.fd)) status = 2;
    if (tar.fd >= 0 && close(tar.fd)) status = 2;
    if (status==1) fputs("c100 package: invalid gzip or contents differ from the current build\n",stderr);
    return status;
}
