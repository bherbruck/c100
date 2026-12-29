/* C17 and C++20 reusable thread controls. Linux x86-64. */
#define _POSIX_C_SOURCE 200809L
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef __cplusplus
#include <atomic>
using std::atomic_uint;
using std::memory_order_relaxed;
#else
#include <stdatomic.h>
#endif

enum { MAX_JOBS = 256, MAX_CALLS = 128 };
static uint32_t src[MAX_JOBS], expected[MAX_JOBS], dst[MAX_JOBS];
static atomic_uint staged[MAX_JOBS], next_index;
static pthread_barrier_t gate;
static unsigned count;

static uint64_t now(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) abort();
    return (uint64_t)ts.tv_sec * 1000000000 + ts.tv_nsec;
}

static uint32_t job(uint32_t x) {
    uint32_t y = x;
    for (uint32_t i = 0; i < x / 1024; ++i)
        y = (y % 65521) * 251 + 17;
    return y;
}

static void sync_team(void) {
    int error = pthread_barrier_wait(&gate);
    if (error && error != PTHREAD_BARRIER_SERIAL_THREAD) abort();
}

static void *worker(void *unused) {
    (void)unused;
    for (;;) {
        sync_team();
        if (!count) return NULL;
        for (;;) {
            unsigned i = atomic_fetch_add_explicit(&next_index, 1u, memory_order_relaxed);
            if (i >= count) break;
            atomic_store_explicit(&staged[i], job(src[i]), memory_order_relaxed);
        }
        sync_team();
    }
}

int main(void) {
    uint32_t header[3];
    if (fread(header, 4, 3, stdin) != 3) return 1;
    count = header[0];
    unsigned width = header[1], calls = header[2];
    if (!count || count > MAX_JOBS || (width != 1 && width != 3) ||
        !calls || calls > MAX_CALLS || fread(src, 4, count, stdin) != count ||
        fread(expected, 4, count, stdin) != count || fgetc(stdin) != EOF) return 1;
    pthread_t team[3];
    uint64_t times[MAX_CALLS];
    for (unsigned k = 0; k < calls; ++k) {
        uint64_t start = now();
        if (width == 1) {
            for (unsigned i = 0; i < count; ++i)
                atomic_store_explicit(&staged[i], job(src[i]), memory_order_relaxed);
        } else {
            if (!k) {
                if (pthread_barrier_init(&gate, NULL, width + 1)) abort();
                for (unsigned i = 0; i < width; ++i)
                    if (pthread_create(&team[i], NULL, worker, NULL)) abort();
            }
            atomic_store_explicit(&next_index, 0u, memory_order_relaxed);
            sync_team();
            sync_team();
        }
        for (unsigned i = 0; i < count; ++i)
            dst[i] = atomic_load_explicit(&staged[i], memory_order_relaxed);
        /* Make the complete published buffer observable before the clock. */
        __asm__ __volatile__("" : : "r"(dst) : "memory");
        times[k] = now() - start;
        if (memcmp(expected, dst, count * sizeof *dst)) return 2;
        memset(dst, 0, sizeof dst);
        for (unsigned i = 0; i < count; ++i)
            atomic_store_explicit(&staged[i], 0u, memory_order_relaxed);
    }
    if (width > 1) {
        count = 0;
        sync_team();
        for (unsigned i = 0; i < width; ++i)
            if (pthread_join(team[i], NULL)) abort();
        if (pthread_barrier_destroy(&gate)) abort();
    }
    if (fwrite(times, sizeof *times, calls, stderr) != calls) return 1;
    puts("42");
    return 0;
}
