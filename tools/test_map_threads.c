/* cc -std=c99 -O2 -pthread -Iruntime -DC100_SHARED runtime/map.c runtime/trap.c \
 *    tools/test_map_threads.c -o build/test_map_threads
 * For launch/allocation/join failures also pass
 * -DMAP_INJECT -Wl,--wrap=calloc,--wrap=pthread_create,--wrap=pthread_join */
#define _POSIX_C_SOURCE 200809L
#include "map.h"
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { WIDTH = 4, N = 257, BEGIN = 100, END = 101 };
static uint64_t input[C100_MAP_MAX_JOBS], output[C100_MAP_MAX_JOBS];

static void call(Machine *m, MapJob job, const uint64_t *args) {
    if (!setjmp(m->unwind)) rt_parallel(m, job, args, BEGIN, END);
}

static void expect(MapJob job, const uint64_t *args, int trap, uint64_t start, uint64_t end) {
    Machine m = {0};
    m.fuel = 777;
    call(&m, job, args);
    assert(m.trap == trap && m.start == start && m.end == end);
    assert(!m.depth && !m.bytes && m.fuel == 777);
    rt_clear(&m);
}

static void run(MapJob job, size_t n, size_t width, int trap, uint64_t start, uint64_t end) {
    uint64_t args[] = {(uintptr_t)input, n, (uintptr_t)output, n, width};
    for (size_t i = 0; i < n; ++i) {
        input[i] = i;
        output[i] = UINT64_MAX;
    }
    expect(job, args, trap, start, end);
    for (size_t i = 0; i < n; ++i) {
        assert(input[i] == i);
        assert(output[i] == (trap ? UINT64_MAX : 3 * i + 7));
    }
}

static void calculate(Machine *m, uint64_t *out, uint64_t *args) {
    assert(m->fuel == 10000000 && !m->trap && !m->bytes && !m->depth);
    assert(args[0] == 0 && args[1] < C100_MAP_MAX_JOBS);
    m->fuel = 0; /* Every subsequent invocation starts fresh. */
    *out = 3 * args[1] + 7;
}

static void unexpected(Machine *m, uint64_t *out, uint64_t *args) {
    (void)m;
    (void)out;
    (void)args;
    abort();
}

static uint64_t try_call(Machine *m, MapJob job, uint64_t *args, int live);

static void invalid(void) {
    uint64_t a = (uintptr_t)input, b = (uintptr_t)output;
    uint64_t cases[][5] = {
        {a, 0, b, 0, 0}, {a, 1, b, 1, 17}, {a, 1, b, 1, UINT64_MAX},
        {a, 65537, b, 65537, 1}, {a, UINT64_MAX, b, UINT64_MAX, 1},
        {a, 0, b, 1, 1}, {a, 1, b, 0, 1}, {0, 1, b, 1, 1}, {a, 1, 0, 1, 1},
        {a + 1, 1, b, 1, 1}, {a, 1, b + 1, 1, 1},
        {UINTPTR_MAX - 7, 1, b, 1, 1}, {a, 1, UINTPTR_MAX - 7, 1, 1},
        {a, 1, a, 1, 1}, {a, 2, a + 8, 2, 2}, {a + 8, 2, a, 2, 1}
    };
    for (size_t i = 0; i < sizeof cases / sizeof *cases; ++i) {
        expect(unexpected, cases[i], BOUNDS, BEGIN, END);
        for (int live=0;live<=1;++live) {
            Machine m={0};
            assert(try_call(&m,unexpected,cases[i],live)==UINT64_MAX);
            assert(m.trap==BOUNDS && m.start==BEGIN && m.end==END);
            rt_clear(&m);
        }
    }
    uint64_t empty[] = {0, 0, 0, 0, 16};
    expect(unexpected, empty, 0, 0, 0);
    uint64_t adjacent[] = {a, 2, a + 16, 2, 16};
    input[0] = 2;
    input[1] = 4;
    expect(calculate, adjacent, 0, 0, 0);
    assert(input[2] == 13 && input[3] == 19);
}

static size_t serial;
static void one(Machine *m, uint64_t *out, uint64_t *args) {
    assert(args[1] == serial++);
    calculate(m, out, args);
    if (args[1] == 7) rt_fail(m, CHECK, 47, 58);
}

static pthread_barrier_t barrier;
static void meet(void) {
    int rc = pthread_barrier_wait(&barrier);
    assert(!rc || rc == PTHREAD_BARRIER_SERIAL_THREAD);
}

/* Equal arguments force dispatch by arm. A serial fallback cannot
 * pass the barrier, and neither worker sees the caller's Machine. */
static void first_arm(Machine *m, uint64_t *out, uint64_t *args) {
    meet();
    calculate(m,out,args);
}

static void second_arm(Machine *m, uint64_t *out, uint64_t *args) {
    meet();
    calculate(m,out,args);
    ++*out;
}

static void pair_call(Machine *m, MapJob a, MapJob b, size_t n, size_t width, int live) {
    uint64_t args[]={(uintptr_t)input,n,(uintptr_t)output,n,width};
    if (setjmp(m->unwind)) return;
    if (live) rt_parallel_pair_serial(m,a,b,args,BEGIN,END);
    else rt_parallel_pair(m,a,b,args,BEGIN,END);
}

static void checked_pair(void) {
    Machine m={0};
    m.fuel=777;
    input[0]=input[1]=3;
    output[0]=output[1]=0;
    assert(!pthread_barrier_init(&barrier,NULL,2));
    pair_call(&m,first_arm,second_arm,2,2,0);
    assert(!pthread_barrier_destroy(&barrier));
    assert(!m.trap && m.fuel==777 && output[0]==16 && output[1]==17);
    rt_clear(&m);
    for (int live=0;live<=1;++live) {
        for (int bad=0;bad<4;++bad) {
            Machine denied={0};
            pair_call(&denied,bad==0 ? NULL : unexpected,bad==1 ? NULL : unexpected,
                      bad==2 ? 3 : 2,bad==3 ? 1 : 2,live);
            assert(denied.trap==BOUNDS && denied.start==BEGIN && denied.end==END);
            assert(output[0]==16 && output[1]==17);
            rt_clear(&denied);
        }
    }
}

static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t done = PTHREAD_COND_INITIALIZER;
static pthread_key_t marker;
static int exited;
static pthread_t workers[WIDTH];
static uintptr_t machines[WIDTH];

/* Signal only once the high-index worker has exited the dispatch loop.
 * Its trap must have reached the coordinator before the lower one fires. */
static void signal_exit(void *p) {
    assert(p == &marker);
    pthread_mutex_lock(&gate);
    exited = 1;
    pthread_cond_broadcast(&done);
    pthread_mutex_unlock(&gate);
}

static void simultaneous(Machine *m, uint64_t *out, uint64_t *args) {
    size_t i = args[1];
    assert(i < WIDTH); /* Nothing claimed after cancellation. */
    calculate(m, out, args);
    workers[i] = pthread_self();
    machines[i] = (uintptr_t)m;
    meet();
    for (size_t j = 0; j < WIDTH; ++j) {
        if (j == i) continue;
        assert(!pthread_equal(workers[j], pthread_self()));
        assert(machines[j] != (uintptr_t)m);
    }
    meet();
    /* Exercise cleanup on success and both failure paths. */
    rt_enter(m, 32, 10, 11);
    rt_alloc(m, NULL, 5, 0, 12, 13);
    rt_alloc(m, NULL, 3, 1, 14, 15);
    if (i == WIDTH - 1) {
        assert(!pthread_setspecific(marker, &marker));
        rt_fail(m, ZERO, 30, 31);
    }
    pthread_mutex_lock(&gate);
    while (!exited) pthread_cond_wait(&done, &gate);
    pthread_mutex_unlock(&gate);
    if (i == 1) rt_fail(m, OVERFLOW, 10, 11);
}

static void ordering(void) {
    assert(!pthread_barrier_init(&barrier, NULL, WIDTH));
    assert(!pthread_key_create(&marker, signal_exit));
    for (unsigned i = 0; i < 20; ++i) {
        serial = 0;
        run(one, N, 1, CHECK, 47, 58);
        assert(serial == 8);
        exited = 0;
        run(simultaneous, N, WIDTH, OVERFLOW, 10, 11);
        assert(exited);
    }
    assert(!pthread_key_delete(marker));
    assert(!pthread_barrier_destroy(&barrier));
}

/* A cancelling worker can race a trap on a different worker. The
 * destructor of the highest claimed index wakes the other workers only
 * after the coordinator has recorded that outcome and stopped dispatch. */
enum race { BOTH_CANCEL, HIGH_TRAPS, LOW_TRAPS };
static enum race race_case;
static void option_race(Machine *m, uint64_t *out, uint64_t *args) {
    size_t i=args[1];
    assert(i<WIDTH && m->fuel==10000000);
    out[0]=1;
    out[1]=i+1;
    meet();
    rt_enter(m, 16, 8, 9);
    rt_alloc(m, NULL, 4, 0, 8, 9);
    if (i==WIDTH-1) {
        assert(!pthread_setspecific(marker,&marker));
        if (race_case==HIGH_TRAPS) rt_fail(m,ZERO,30,31);
        out[0]=0;
        return;
    }
    pthread_mutex_lock(&gate);
    while (!exited) pthread_cond_wait(&done,&gate);
    pthread_mutex_unlock(&gate);
    if (i==1) {
        if (race_case==LOW_TRAPS) rt_fail(m,OVERFLOW,10,11);
        out[0]=0;
    }
}

static void optional(Machine *m, uint64_t *out, uint64_t *args) {
    (void)m;
    out[0]=1;
    out[1]=args[1]+1;
}

static void stop_at_seven(Machine *m, uint64_t *out, uint64_t *args) {
    assert(args[1]==serial++);
    optional(m,out,args);
    if (args[1]==7) out[0]=0;
}

static uint64_t try_call(Machine *m, MapJob job, uint64_t *args, int live) {
    if (setjmp(m->unwind)) return UINT64_MAX;
    if (live) return rt_parallel_try_serial(m,job,args,BEGIN,END);
    return rt_parallel_try(m,job,args,BEGIN,END);
}

static void try_batch(MapJob job, size_t n, size_t width, int live, size_t stop, int trap) {
    Machine m={0};
    uint64_t args[]={(uintptr_t)input,n,(uintptr_t)output,n,width};
    for (size_t i=0;i<n;++i) {
        input[i]=i;
        output[i]=UINT64_MAX;
    }
    uint64_t index=try_call(&m,job,args,live);
    assert(index==(trap ? UINT64_MAX : stop) && m.trap==trap);
    if (trap==OVERFLOW) assert(m.start==10 && m.end==11);
    if (trap==ALLOCATION || trap==BOUNDS) assert(m.start==BEGIN && m.end==END);
    for (size_t i=0;i<n;++i) {
        assert(input[i]==i);
        assert(output[i]==(!trap && stop==n ? i+1 : UINT64_MAX));
    }
    assert(!m.depth && !m.bytes);
    rt_clear(&m);
}

static void cooperatively_stop(void) {
    for (int live=0;live<=1;++live) {
        try_batch(unexpected,0,1,live,0,0);
        try_batch(unexpected,0,0,live,0,BOUNDS);
        serial=0;
        try_batch(stop_at_seven,N,1,live,7,0);
        assert(serial==8);
        try_batch(optional,C100_MAP_MAX_JOBS,C100_MAP_MAX_WORKERS,live,C100_MAP_MAX_JOBS,0);
    }
    assert(!pthread_barrier_init(&barrier,NULL,WIDTH));
    assert(!pthread_key_create(&marker,signal_exit));
    for (int i=0;i<21;++i) {
        race_case=i%3;
        exited=0;
        try_batch(option_race,N,WIDTH,0,1,race_case==LOW_TRAPS ? OVERFLOW : 0);
        assert(exited);
    }
    assert(!pthread_key_delete(marker));
    assert(!pthread_barrier_destroy(&barrier));
}

static void hold(Machine *m, uint64_t *out, uint64_t *args) {
    calculate(m, out, args);
    meet();
    meet();
}

static void *waiter(void *p) {
    (void)p;
    run(hold, WIDTH, WIDTH, 0, 0, 0);
    pthread_testcancel();
    return NULL;
}

static void cancellation(void) {
    /* The waiting caller cannot unwind the shared stack while live jobs
     * hold references to the map. Pending cancellation resumes after join. */
    assert(!pthread_barrier_init(&barrier, NULL, WIDTH + 1));
    pthread_t parent;
    assert(!pthread_create(&parent, NULL, waiter, NULL));
    meet();
    assert(!pthread_cancel(parent));
    meet();
    void *result;
    assert(!pthread_join(parent, &result) && result == PTHREAD_CANCELED);
    assert(!pthread_barrier_destroy(&barrier));
    for (unsigned i = 0; i < WIDTH; ++i) assert(output[i] == 3 * i + 7);
}

#ifdef MAP_INJECT
static int fail_alloc, fail_create, fail_join;
static int started, joined, injecting;
void *__real_calloc(size_t, size_t);
int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
int __real_pthread_join(pthread_t, void **);

void *__wrap_calloc(size_t n, size_t size) {
    if (fail_alloc) return NULL;
    return __real_calloc(n, size);
}

int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *a, void *(*fn)(void *), void *arg) {
    if (fail_create && --fail_create == 0) return EAGAIN;
    int rc = __real_pthread_create(t, a, fn, arg);
    if (!rc && injecting) ++started;
    return rc;
}

int __wrap_pthread_join(pthread_t t, void **result) {
    if (fail_join && --fail_join == 0) return EINVAL;
    int rc = __real_pthread_join(t, result);
    if (!rc && injecting) ++joined;
    return rc;
}

static void failures(void) {
    injecting = 1;
    fail_alloc = 1;
    run(unexpected, N, WIDTH, ALLOCATION, BEGIN, END);
    assert(!started && !joined);
    fail_alloc = 0;
    fail_create = 3;
    run(unexpected, N, WIDTH, ALLOCATION, BEGIN, END);
    assert(started == 2 && joined == 2);
    started = joined = 0;
    fail_join = 2;
    run(calculate, N, WIDTH, ALLOCATION, BEGIN, END);
    assert(started == WIDTH && joined == WIDTH - 1);
    started = joined = 0;
    fail_alloc = 1;
    try_batch(unexpected,N,WIDTH,0,0,ALLOCATION);
    assert(!started && !joined);
    fail_alloc = 0;
    fail_create = 3;
    try_batch(unexpected,N,WIDTH,0,0,ALLOCATION);
    assert(started==2 && joined==2);
    started = joined = 0;
    fail_join = 1;
    serial = 0;
    try_batch(stop_at_seven,N,1,0,0,ALLOCATION);
    assert(started==1 && joined==0 && serial==8);
    injecting = 0;
}
#endif

int main(void) {
    alarm(60);
    invalid();
    checked_pair();
    run(calculate, 1, C100_MAP_MAX_WORKERS, 0, 0, 0);
    run(calculate, N, 1, 0, 0, 0);
    run(calculate, C100_MAP_MAX_JOBS, C100_MAP_MAX_WORKERS, 0, 0, 0);
    ordering();
    cooperatively_stop();
    cancellation();
#ifdef MAP_INJECT
    failures();
#endif
    run(calculate, N, WIDTH, 0, 0, 0);
    puts("parallel_map worker isolation, ordered failure, cancellation and rollback passed");
    return 0;
}
