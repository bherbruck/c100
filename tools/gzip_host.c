/* Trusted local byte adapter for tools/gzip.c100. No compression policy. */
#define _POSIX_C_SOURCE 200809L
#include "../runtime/host.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { LIMIT = 256 * 1024 * 1024, WORDS = 166000 };
static unsigned char *input;
static int size, scratch[WORDS], written;
static FILE *output;
static const char *destination;
static char *stage;
static volatile sig_atomic_t pending;

static void discard(void) {
    if (pending) unlink(stage);
}

static void interrupt(int sig) {
    (void)sig;
    discard();
    _exit(2);
}

static void fail(const char *message) {
    fprintf(stderr,"c100 gzip: %s\n",message);
    exit(2);
}

static void load(const char *path) {
    int fd = open(path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
    struct stat info;
    if (fd<0 || fstat(fd,&info) || !S_ISREG(info.st_mode) ||
        info.st_size<0 || info.st_size>LIMIT)
        fail("expected a regular input file of at most 256 MiB");
    size = (int)info.st_size;
    input = malloc((size_t)size+1);
    if (!input) fail("cannot allocate input buffer");
    int used = 0;
    while (used<=size) {
        ssize_t n = read(fd,input+used,(size_t)(size-used)+1);
        if (n<0 && errno==EINTR) continue;
        if (n<0) fail("input read failed");
        if (!n) break;
        used += (int)n;
    }
    if (close(fd) || used!=size) fail("input changed or could not be closed");
}

void c100_host_init(int argc, char **argv) {
    if (argc!=3 || !*argv[2]) fail("usage: gzip INPUT NEW_OUTPUT");
    destination = argv[2];
    struct stat st;
    if (!lstat(destination,&st) || errno!=ENOENT) fail("output must be a new path");
    load(argv[1]);

    /* Keep partial output private. Block cancellation during creation until
     * the temporary file has a name the cleanup handlers can safely remove. */
    sigset_t block, old;
    sigemptyset(&block);
    sigaddset(&block,SIGINT);
    sigaddset(&block,SIGTERM);
    sigaddset(&block,SIGHUP);
    if (atexit(discard) || sigprocmask(SIG_BLOCK,&block,&old) ||
        signal(SIGINT,interrupt)==SIG_ERR || signal(SIGTERM,interrupt)==SIG_ERR ||
        signal(SIGHUP,interrupt)==SIG_ERR || signal(SIGXFSZ,SIG_IGN)==SIG_ERR)
        fail("cannot register output cleanup");
    stage = malloc(strlen(destination)+24);
    if (!stage) fail("cannot allocate output path");
    strcpy(stage,destination);
    char *slash = strrchr(stage,'/');
    strcpy(slash ? slash+1 : stage,".c100-gzip-XXXXXX");
    int fd = mkstemp(stage);
    if (fd<0) fail("cannot create temporary output");
    pending = 1;
    output = fdopen(fd,"wb");
    if (!output || sigprocmask(SIG_SETMASK,&old,NULL)) fail("cannot open output stream");
}

int io_mode(void) { return 1; }

int io_read(int i) {
    if (i==-2) return size;
    if (i<0 || i>=size) fail("input index out of bounds");
    return input[i];
}

int io_get(int bank, int i) {
    if (bank!=0 || i<0 || i>=WORDS) fail("scratch index out of bounds");
    return scratch[i];
}

int io_set(int bank, int i, int value) {
    if (bank!=0 || i<0 || i>=WORDS) fail("scratch index out of bounds");
    scratch[i] = value;
    return 0;
}

int io_write(int value) {
    if (!output || value<0 || value>255 || ++written>size+size/8+32 || fputc(value,output)==EOF)
        fail("invalid byte, output limit or write failure");
    return 0;
}

int io_finish(void) {
    if (!output || !written || fflush(output) || fsync(fileno(output)) || fclose(output))
        fail("output flush failed");
    output = NULL;
    /* link creates a fresh name atomically and cannot replace an existing
     * file, even if another invocation started with the same destination. */
    if (link(stage,destination)) fail("cannot publish new output");
    if (unlink(stage)) fail("cannot remove temporary name");
    pending = 0;
    return 0;
}
