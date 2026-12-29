// Linux measurement driver only. No text processing happens here.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <inttypes.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifdef AUDIT
// Count the public glibc allocator calls made inside one export. Direct
// syscalls bypass libc, so the Python runner also traces mmap and munmap.
extern void *__libc_malloc(size_t);
extern void *__libc_calloc(size_t, size_t);
extern void *__libc_realloc(void *, size_t);
extern void __libc_free(void *);
static volatile int active;
static volatile size_t allocations, releases, requested;
void *malloc(size_t n) {
    if (active) { ++allocations; requested += n; }
    return __libc_malloc(n);
}
void *calloc(size_t n, size_t s) {
    if (active) { ++allocations; requested += n * s; }
    return __libc_calloc(n, s);
}
void *realloc(void *p, size_t n) {
    if (active) { ++allocations; requested += n; }
    return __libc_realloc(p, n);
}
void free(void *p) {
    if (active && p) ++releases;
    __libc_free(p);
}
#else
static uint64_t now(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock, &t)) exit(2);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}
#endif

typedef int (*kernel)(const uint8_t *, size_t, uint32_t *, size_t);
int main(int argc, char **argv) {
    if (argc != 6) return 2;
    void *lib = dlopen(argv[1], RTLD_NOW | RTLD_LOCAL);
    if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    kernel call = (kernel)dlsym(lib, argv[2]);
    if (!call) return 2;
#ifndef AUDIT
    uint64_t ready = now(CLOCK_MONOTONIC);
#endif
    uint32_t n, len;
    FILE *f = fopen(argv[3], "rb");
    if (!f || !fread(&n, 4, 1, f) || !fread(&len, 4, 1, f)) return 2;
    uint8_t *src = malloc(n + 2ul), *ref = malloc(n + 2ul);
    uint32_t *dst = malloc((len + 2ul) * 4), *expected = malloc((len + 2ul) * 4);
    if (!src || !ref || !dst || !expected) return 2;
    if (fread(ref + 1, 1, n, f) != n || fread(expected + 1, 4, len, f) != len) return 2;
    fclose(f);
    ref[0] = ref[n + 1] = 0xbd;
    memcpy(src, ref, n + 2ul);
    expected[0] = expected[len + 1] = 0xdeadbeef;
    dst[0] = dst[len + 1] = 0xdeadbeef;
    int warmup = atoi(argv[4]), reps = atoi(argv[5]);
    if (warmup < 0 || reps < 1) return 2;
    for (int i = 0; i < warmup; ++i) {
        memset(dst + 1, 0xff, len * 4ul);
        if (call(src + 1, n, dst + 1, len) || memcmp(dst, expected, (len + 2ul) * 4)
                || memcmp(src, ref, n + 2ul)) return 3;
    }
    memset(dst + 1, 0xff, len * 4ul);
#ifdef AUDIT
    if (write(2, "begin\n", 6) != 6) return 4;
    active = 1;
    int status = call(src + 1, n, dst + 1, len);
    active = 0;
    if (write(2, "end\n", 4) != 4) return 4;
    printf("%zu %zu %zu\n", (size_t)allocations, (size_t)releases, (size_t)requested);
#else
    int status = 0;
    uint64_t wall = now(CLOCK_MONOTONIC), cpu = now(CLOCK_THREAD_CPUTIME_ID);
    for (int i = 0; i < reps; ++i) status |= call(src + 1, n, dst + 1, len);
    cpu = now(CLOCK_THREAD_CPUTIME_ID) - cpu;
    wall = now(CLOCK_MONOTONIC) - wall;
    // Unlike getrusage, /proc excludes the Python parent's pre-exec RSS.
    f = fopen("/proc/self/status", "r");
    char line[256];
    unsigned peak = 0;
    while (f && fgets(line, sizeof line, f)) {
        if (sscanf(line, "VmHWM: %u kB", &peak) == 1) break;
    }
    if (!peak) return 4;
    printf("%" PRIu64 " %" PRIu64 " %" PRIu64 " %u\n", ready, wall, cpu, peak);
#endif
    if (status || memcmp(dst, expected, (len + 2ul) * 4) || memcmp(src, ref, n + 2ul)) {
        fprintf(stderr, "export status %d or invalid output\n", status);
        return 3;
    }
    return 0;
}
