/* Linker wrappers observe the real worker boundary and inject failures.
 * The generated object itself is identical to the serial reference. */
#define _POSIX_C_SOURCE 200809L
#include "core.h"
#include "parallel.h"
#include "codes.h"
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { N = 257, WIDTH = 4, CELLS = 65536 };
static C100Job jobs[N];
static uint8_t bytes[N][8];
static C100Outcome expected[N];
static int fail_alloc, fail_create, fail_join, overlap;
static int started, joined;
static pthread_barrier_t barrier;
static uintptr_t buffers[WIDTH];
static pthread_t ids[WIDTH];

int __real_c100_run(uint64_t *, size_t, const uint8_t *, size_t, int32_t *);
void *__real_malloc(size_t);
int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
int __real_pthread_join(pthread_t, void **);

void *__wrap_malloc(size_t n) {
    if (fail_alloc && --fail_alloc == 0) return NULL;
    return __real_malloc(n);
}

int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*fn)(void *), void *p) {
    if (fail_create && --fail_create == 0) return EAGAIN;
    int rc = __real_pthread_create(t, a, fn, p);
    if (!rc && overlap != 2) ++started;
    return rc;
}

int __wrap_pthread_join(pthread_t t, void **value) {
    if (fail_join && --fail_join == 0) return EINVAL;
    int rc = __real_pthread_join(t, value);
    if (!rc && overlap != 2) ++joined;
    return rc;
}

static void rendezvous(void) {
    int rc = pthread_barrier_wait(&barrier);
    assert(rc == 0 || rc == PTHREAD_BARRIER_SERIAL_THREAD);
}

int __wrap_c100_run(uint64_t *s, size_t cells, const uint8_t *p, size_t n, int32_t *r) {
    assert(overlap >= 0); /* No dispatch on invalid arguments or failed launch. */
    if (overlap) {
        /* The first four calls must all be in flight together. This
         * checks actual overlap even when pinned to a single CPU. */
        assert(n && p[0] < WIDTH && cells == CELLS);
        buffers[p[0]] = (uintptr_t)s;
        ids[p[0]] = pthread_self();
        rendezvous();
        if (overlap == 3) rendezvous();
        for (size_t i = 0; i < WIDTH; ++i) {
            if (i == p[0]) continue;
            assert(!pthread_equal(pthread_self(), ids[i]));
            assert(buffers[i] + cells * sizeof(*s) <= (uintptr_t)s ||
                   (uintptr_t)s + cells * sizeof(*s) <= buffers[i]);
        }
        /* Keep every thread ID valid through all comparisons even
         * when the enclosing batches have different waiters. */
        if (overlap == 2) rendezvous();
    }
    return __real_c100_run(s, cells, p, n, r);
}

static void compare(size_t count, size_t width, size_t cells) {
    C100Outcome got[N];
    started = joined = 0;
    memset(got, 0xaa, sizeof got);
    assert(c100_parallel_run(jobs, count, width, cells, got) == 0);
    assert(started == joined && started == (int)(count < width ? count : width));
    for (size_t i = 0; i < count; ++i) {
        assert(got[i].trap == expected[i].trap);
        assert(got[i].value == expected[i].value);
    }
}

static void parity(size_t cells) {
    static uint64_t s[CELLS];
    for (size_t i = 0; i < N; ++i) {
        int32_t value = 42;
        int trap = __real_c100_run(s, cells, jobs[i].input, jobs[i].count, &value);
        if (trap) assert(value == 42);
        expected[i] = (C100Outcome){trap, trap ? 0 : value};
    }
    if (cells == CELLS) {
        const int traps[] = {0, OVERFLOW, ZERO, CHECK, REQUIRE, BOUNDS, STACK, 0, 0, 0};
        for (size_t i = 0; i < sizeof traps / sizeof *traps; ++i) assert(expected[i].trap == traps[i]);
        assert(expected[7].value == 511 && expected[8].value == INT32_MIN);
        assert(expected[9].value == 101 && expected[10].value == -2);
        assert(!pthread_barrier_init(&barrier, NULL, WIDTH));
        overlap = 1;
        compare(WIDTH, WIDTH, cells);
        overlap = 0;
        assert(!pthread_barrier_destroy(&barrier));
    } else {
        assert(expected[7].trap == ALLOCATION);
        assert(expected[9].trap == (cells == 1 ? ALLOCATION : 0));
    }
    compare(1, 16, cells);
    compare(N, 1, cells);
    compare(N, 3, cells);
    compare(N, C100_BATCH_MAX_WORKERS, cells);
}

static C100Outcome together[WIDTH];

static void *caller(void *arg) {
    C100Job *first = arg;
    size_t n = overlap == 2 ? WIDTH / 2 : WIDTH;
    assert(!c100_parallel_run(first, n, n, CELLS, together + (first - jobs)));
    pthread_testcancel();
    return NULL;
}

static void callers(void) {
    pthread_t a, b;
    /* Two independent batches share a rendezvous in the linked entry.
     * No global lock or shared scratch can serialize or mix them. */
    overlap = 2;
    assert(!pthread_barrier_init(&barrier, NULL, WIDTH));
    assert(!__real_pthread_create(&a, NULL, caller, jobs));
    assert(!__real_pthread_create(&b, NULL, caller, jobs + WIDTH / 2));
    assert(!__real_pthread_join(a, NULL));
    assert(!__real_pthread_join(b, NULL));
    assert(!pthread_barrier_destroy(&barrier));
    for (size_t i = 0; i < WIDTH; ++i) {
        assert(together[i].trap == expected[i].trap);
        assert(together[i].value == expected[i].value);
    }

    /* A cancelled waiting host must still join its workers before
     * unwinding the stack containing their private batch descriptors. */
    overlap = 3;
    started = joined = 0;
    assert(!pthread_barrier_init(&barrier, NULL, WIDTH + 1));
    assert(!__real_pthread_create(&a, NULL, caller, jobs));
    rendezvous();
    assert(!pthread_cancel(a));
    rendezvous();
    void *result;
    assert(!__real_pthread_join(a, &result));
    assert(result == PTHREAD_CANCELED && joined == WIDTH && started == WIDTH);
    assert(!pthread_barrier_destroy(&barrier));
    overlap = 0;
}

static void errors(void) {
    C100Outcome out[WIDTH], saved[WIDTH];
    memset(out, 0x37, sizeof out);
    memcpy(saved, out, sizeof out);
    overlap = -1;
    assert(!c100_parallel_run(NULL, 0, 1, 1, NULL));
    assert(c100_parallel_run(NULL, 1, 1, 1, out) == EINVAL);
    assert(c100_parallel_run(jobs, 1, 1, 1, NULL) == EINVAL);
    assert(c100_parallel_run(jobs, 1, 1, 1, (C100Outcome *)(UINTPTR_MAX - 3)) == EINVAL);
    assert(c100_parallel_run((C100Job *)(UINTPTR_MAX - 7), 1, 1, 1, out) == EINVAL);
    assert(c100_parallel_run(jobs, 1, 0, 1, out) == EINVAL);
    assert(c100_parallel_run(jobs, 1, 1, 0, out) == EINVAL);
    assert(c100_parallel_run(jobs, SIZE_MAX, 1, 1, out) == E2BIG);
    assert(c100_parallel_run(jobs, 1, SIZE_MAX, 1, out) == E2BIG);
    assert(c100_parallel_run(jobs, 1, 1, SIZE_MAX, out) == E2BIG);
    assert(c100_parallel_run(jobs, WIDTH, WIDTH, C100_BATCH_MAX_CELLS / WIDTH + 1, out) == E2BIG);
    assert(c100_parallel_run(jobs, WIDTH, 2, 1, (C100Outcome *)(void *)jobs) == EINVAL);
    C100Job prior = jobs[WIDTH - 1];
    const C100Job bad[] = {{NULL, 1}, {(uint8_t *)out + sizeof out - 1, 1},
                           {bytes[0], SIZE_MAX}, {(const uint8_t *)(UINTPTR_MAX - 1), 2}};
    for (size_t i = 0; i < sizeof bad / sizeof *bad; ++i) {
        jobs[WIDTH - 1] = bad[i];
        assert(c100_parallel_run(jobs, WIDTH, 2, CELLS, out) == EINVAL);
    }
    jobs[WIDTH - 1] = prior;
    for (int i = 1; i <= WIDTH + 1; ++i) {
        started = joined = 0;
        fail_alloc = i;
        assert(c100_parallel_run(jobs, WIDTH, WIDTH, CELLS, out) == ENOMEM);
        assert(joined == started && started == (i == 1 ? 0 : i - 2));
    }
    for (int i = 1; i <= WIDTH; ++i) {
        started = joined = 0;
        fail_create = i;
        assert(c100_parallel_run(jobs, WIDTH, WIDTH, CELLS, out) == EAGAIN);
        assert(joined == started && started == i - 1);
    }
    overlap = 0;
    fail_join = 2;
    assert(c100_parallel_run(jobs, WIDTH, WIDTH, CELLS, out) == EINVAL);
    assert(!memcmp(out, saved, sizeof out));
}

static void full_batch(void) {
    size_t n = C100_BATCH_MAX_JOBS;
    C100Job *empty = calloc(n, sizeof(*empty));
    C100Outcome *out = calloc(n, sizeof(*out));
    assert(empty && out);
    assert(!c100_parallel_run(empty, n, 3, 256, out));
    for (size_t i = 0; i < n; ++i) assert(!out[i].trap && out[i].value == -2);
    free(out);
    free(empty);
}

int main(void) {
    for (size_t i = 0; i < N; ++i) {
        for (size_t j = 0; j < sizeof bytes[i]; ++j) bytes[i][j] = (uint8_t)(i + 23*j);
        jobs[i] = (C100Job){bytes[i], i % 8 + 1};
    }
    jobs[10] = (C100Job){NULL, 0};
    for (size_t i = 13; i < N; i += 13) jobs[i] = jobs[8];
    parity(1);
    parity(1024);
    errors();
    parity(CELLS); /* normal dispatch also works after failed launches */
    callers();
    full_batch();
    puts("ok");
    return 0;
}
