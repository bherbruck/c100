/* Linux/glibc callback registry. Load trusted C100 libraries only. Native
 * constructors run during dlopen, before the export can be checked. */
#define _GNU_SOURCE
#include "callback.h"
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <link.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/sendfile.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

enum { MAX_IMAGE = 64 * 1024 * 1024, MAX_SYMBOL = 8191, MAX_PINS = 65536 };

typedef struct {
    int fd;
    struct stat source;
    void *library, *address;
    unsigned readers;
} Image;

struct C100Callback {
    pthread_mutex_t gate;
    pthread_cond_t drained;
    unsigned refs, current;
    uint64_t generation;
    bool writing, closed;
    Image images[2];
    char symbol[];
};

/* A control call can wait on any other callback, so prevent cross-handle
 * cycles too. Never run the loader or foreign code while holding the gate. */
static __thread int inside;
static int begin(int *prior) {
    if (inside) return C100_CB_RECURSIVE;
    if (pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, prior)) return C100_CB_INVALID;
    inside = 1;
    return 0;
}

static int finish(int status, int prior) {
    inside = 0;
    pthread_setcancelstate(prior, NULL);
    return status;
}

static bool unchanged(const char *path, const struct stat *s) {
    struct stat now;
    return !lstat(path, &now) && now.st_dev == s->st_dev && now.st_ino == s->st_ino &&
           now.st_size == s->st_size &&
           now.st_mtim.tv_sec == s->st_mtim.tv_sec && now.st_mtim.tv_nsec == s->st_mtim.tv_nsec &&
           now.st_ctim.tv_sec == s->st_ctim.tv_sec && now.st_ctim.tv_nsec == s->st_ctim.tv_nsec;
}

/* Reusing an absolute path with dlopen can silently retrieve the old
 * image. Give every candidate a private, immutable backing file. */
static bool snapshot(int source, Image *i) {
    if (fstat(source, &i->source) || !S_ISREG(i->source.st_mode) ||
        i->source.st_size <= 0 || i->source.st_size > MAX_IMAGE) return false;
    i->fd = memfd_create("c100-callback", MFD_CLOEXEC | MFD_ALLOW_SEALING);
    if (i->fd < 0) return false;
    size_t left = (size_t)i->source.st_size;
    while (left) {
        ssize_t n = sendfile(i->fd, source, NULL, left);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        left -= (size_t)n;
    }
    return !fcntl(i->fd, F_ADD_SEALS, F_SEAL_WRITE | F_SEAL_GROW | F_SEAL_SHRINK | F_SEAL_SEAL);
}

/* Do not accept a match from a dependency, or an unrelated mapping
 * cached by the loader under a recycled /proc/self/fd name. */
static bool owns_address(const Image *i) {
    struct stat st;
    if (fstat(i->fd, &st)) return false;
    FILE *maps = fopen("/proc/self/maps", "re");
    if (!maps) return false;
    char *line = NULL;
    size_t size = 0;
    bool found = false;
    while (getline(&line, &size, maps) >= 0) {
        unsigned long low, high, inode;
        unsigned maj, min;
        char mode[5];
        if (sscanf(line, "%lx-%lx %4s %*x %x:%x %lu",
                   &low, &high, mode, &maj, &min, &inode) != 6) continue;
        if ((uintptr_t)i->address >= low && (uintptr_t)i->address < high) {
            found = mode[2] == 'x' && mode[1] != 'w' && st.st_ino == inode &&
                    major(st.st_dev) == maj && minor(st.st_dev) == min;
            break;
        }
    }
    free(line);
    fclose(maps);
    return found;
}

static int load_image(Image *i, const char *path, const char *symbol) {
    i->fd = -1;
    if (!path || path[0] != '/') return C100_CB_INVALID;
    int source = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (source < 0) return C100_CB_IMAGE;
    bool ok = snapshot(source, i);
    close(source);
    if (!ok || !unchanged(path, &i->source)) return C100_CB_IMAGE;
    char name[64];
    snprintf(name, sizeof name, "/proc/self/fd/%d", i->fd);
    i->library = dlopen(name, RTLD_NOW | RTLD_LOCAL);
    if (!i->library) return C100_CB_IMAGE;
    i->address = dlsym(i->library, symbol);
    Dl_info info;
    void *metadata = NULL;
    if (!i->address || !dladdr1(i->address, &info, &metadata, RTLD_DL_SYMENT) ||
        !metadata || !info.dli_sname || strcmp(info.dli_sname, symbol) ||
        info.dli_saddr != i->address) return C100_CB_SIGNATURE;
    const Elf64_Sym *entry = metadata;
    if (ELF64_ST_TYPE(entry->st_info) != STT_FUNC ||
        ELF64_ST_BIND(entry->st_info) != STB_GLOBAL ||
        ELF64_ST_VISIBILITY(entry->st_other) != STV_DEFAULT || !owns_address(i))
        return C100_CB_SIGNATURE;
    return 0;
}

static void discard(Image *i) {
    if (i->library) dlclose(i->library);
    if (i->fd >= 0) close(i->fd);
    *i = (Image){.fd = -1};
}

static void destroy(C100Callback *c) {
    pthread_cond_destroy(&c->drained);
    pthread_mutex_destroy(&c->gate);
    free(c);
}

int c100cb_open(const char *path, const char *symbol, C100Callback **out) {
    if (!out || !symbol || !*symbol || strlen(symbol) > MAX_SYMBOL) return C100_CB_INVALID;
    int prior, status = begin(&prior);
    if (status) return status;
    C100Callback *c = calloc(1, sizeof *c + strlen(symbol) + 1);
    if (!c || pthread_mutex_init(&c->gate, NULL)) {
        free(c);
        return finish(C100_CB_NO_MEMORY, prior);
    }
    if (pthread_cond_init(&c->drained, NULL)) {
        pthread_mutex_destroy(&c->gate);
        free(c);
        return finish(C100_CB_NO_MEMORY, prior);
    }
    strcpy(c->symbol, symbol);
    c->generation = c->refs = 1;
    Image *first = &c->images[0];
    status = load_image(first, path, symbol);
    if (!status && !unchanged(path, &first->source)) status = C100_CB_STALE;
    if (status) {
        discard(first);
        destroy(c);
    } else *out = c;
    return finish(status, prior);
}

uint64_t c100cb_generation(C100Callback *c) {
    if (!c) return 0;
    pthread_mutex_lock(&c->gate);
    uint64_t generation = c->closed ? 0 : c->generation;
    pthread_mutex_unlock(&c->gate);
    return generation;
}

int c100cb_retain(C100Callback *c) {
    if (inside) return C100_CB_RECURSIVE;
    if (!c) return C100_CB_INVALID;
    pthread_mutex_lock(&c->gate);
    int status = c->closed ? C100_CB_CLOSED : c->refs == MAX_PINS ? C100_CB_LIMIT : 0;
    if (!status) ++c->refs;
    pthread_mutex_unlock(&c->gate);
    return status;
}

int c100cb_borrow(C100CallbackCall *call) {
    call->owner = NULL;
    return begin(&call->cancellation);
}

/* Generation comparison and admission share the publication gate.
 * Zero is never an active generation, including for a fresh handle. */
static int enter(C100Callback *c, const char *symbol, C100CallbackCall *call,
                 bool check_generation, uint64_t expected) {
    if (!c) return C100_CB_INVALID;
    int status = begin(&call->cancellation);
    if (status) return status;
    pthread_mutex_lock(&c->gate);
    Image *image = &c->images[c->current];
    if (strcmp(c->symbol, symbol)) status = C100_CB_SIGNATURE;
    else if (c->closed) status = C100_CB_CLOSED;
    else if (check_generation && expected != c->generation) status = C100_CB_STALE;
    else if (image->readers == MAX_PINS) status = C100_CB_LIMIT;
    else {
        ++image->readers;
        call->owner = c;
        call->slot = c->current;
        call->address = image->address;
    }
    pthread_mutex_unlock(&c->gate);
    return status ? finish(status, call->cancellation) : 0;
}

int c100cb_enter(C100Callback *c, const char *symbol, C100CallbackCall *call) {
    return enter(c, symbol, call, false, 0);
}

int c100cb_enter_at(C100Callback *c, uint64_t expected, const char *symbol, C100CallbackCall *call) {
    return enter(c, symbol, call, true, expected);
}

void c100cb_leave(C100CallbackCall *call) {
    C100Callback *c = call->owner;
    if (c) {
        pthread_mutex_lock(&c->gate);
        if (!--c->images[call->slot].readers && c->writing)
            pthread_cond_signal(&c->drained);
        pthread_mutex_unlock(&c->gate);
    }
    finish(0, call->cancellation);
}

/* Exactly one writer owns the inactive slot, including during loader
 * callbacks and draining. Readers continue on the published slot. */
static int update(C100Callback *c, uint64_t expected, const char *path) {
    if (!c) return C100_CB_INVALID;
    int prior, status = begin(&prior);
    if (status) return status;
    pthread_mutex_lock(&c->gate);
    if (c->closed) status = C100_CB_CLOSED;
    else if (c->writing) status = C100_CB_BUSY;
    else if (c->generation != expected) status = C100_CB_STALE;
    else if (path && expected == UINT64_MAX) status = C100_CB_LIMIT;
    if (status) {
        pthread_mutex_unlock(&c->gate);
        return finish(status, prior);
    }
    c->writing = true;
    Image *old = &c->images[c->current];
    Image *next = &c->images[1 - c->current];
    if (path) {
        pthread_mutex_unlock(&c->gate);
        status = load_image(next, path, c->symbol);
        pthread_mutex_lock(&c->gate);
        if (!status && !unchanged(path, &next->source)) status = C100_CB_STALE;
        if (!status) {
            ++c->generation;
            c->current = 1 - c->current;
        }
    } else c->closed = true;
    while (!status && old->readers) pthread_cond_wait(&c->drained, &c->gate);
    pthread_mutex_unlock(&c->gate);
    discard(status ? next : old);
    pthread_mutex_lock(&c->gate);
    c->writing = false;
    pthread_mutex_unlock(&c->gate);
    return finish(status, prior);
}

int c100cb_replace(C100Callback *c, uint64_t expected, const char *path) {
    if (!path) return C100_CB_INVALID;
    return update(c, expected, path);
}

int c100cb_unregister(C100Callback *c, uint64_t expected) {
    return update(c, expected, NULL);
}

int c100cb_release(C100Callback *c) {
    if (!c) return C100_CB_INVALID;
    int prior, status = begin(&prior);
    if (status) return status;
    pthread_mutex_lock(&c->gate);
    if (c->refs > 1) --c->refs;
    else if (c->writing) status = C100_CB_BUSY;
    else {
        c->closed = c->writing = true;
        Image *last = &c->images[c->current];
        while (last->readers) pthread_cond_wait(&c->drained, &c->gate);
        pthread_mutex_unlock(&c->gate);
        discard(last);
        destroy(c);
        return finish(0, prior);
    }
    pthread_mutex_unlock(&c->gate);
    return finish(status, prior);
}
