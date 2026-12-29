/* Linux hosted parallel_map. No scheduler, task, or live image is shared
 * across these synchronous worker calls. */
#define _POSIX_C_SOURCE 200809L
#include "map.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    MapJob job, second;
    const uint64_t *input;
    uint64_t *staged;
    size_t count, next, failed, running;
    unsigned caller_depth;
    int trap, cancellable;
    uint64_t start, end;
    pthread_mutex_t gate;
    pthread_cond_t done;
} Map;

/* Keep the Machine in the caller, outside the scope of setjmp. A trapped
 * job can leave frames and region blocks that must be released locally. */
static int invoke(Machine *m, MapJob job, uint64_t input, uint64_t *result) {
    uint64_t args[2] = {0, input};
    m->fuel = UINT64_C(10000000);
    if (!setjmp(m->unwind)) job(m, result, args);
    return m->trap;
}

static void *work(void *arg) {
    Map *map = arg;
    pthread_mutex_lock(&map->gate);
    while (!map->trap && map->failed == map->count && map->next < map->count) {
        /* Claims are strictly ascending. On a failure, all lower indices
         * have already been claimed. Let those in-flight jobs finish and
         * replace the failure only if they have an earlier index. */
        size_t i = map->next++;
        pthread_mutex_unlock(&map->gate);
        /* Account for the caller's frames without exposing its stack,
         * regions, unwind target or scheduler to the worker. */
        Machine m = {.depth = map->caller_depth};
        uint64_t option[2] = {0};
        int trap = invoke(&m, i==1 && map->second ? map->second : map->job, map->input[i],
                          map->cancellable ? option : &map->staged[i]);
        /* None and traps compete by index. An earlier None replaces a
         * later trap with zero, but failed still prevents further claims. */
        if (trap || (map->cancellable && !option[0])) {
            pthread_mutex_lock(&map->gate);
            if (i < map->failed) {
                map->failed = i;
                map->trap = trap;
                map->start = m.start;
                map->end = m.end;
            }
            pthread_mutex_unlock(&map->gate);
        } else if (map->cancellable) map->staged[i] = option[1];
        rt_clear(&m);
        pthread_mutex_lock(&map->gate);
    }
    if (!--map->running) pthread_cond_signal(&map->done);
    pthread_mutex_unlock(&map->gate);
    return NULL;
}

static int launch(Map *map, size_t width) {
    pthread_t threads[C100_MAP_MAX_WORKERS];
    pthread_attr_t attr;
    int error = pthread_attr_init(&attr);
    if (error) return error;
    error = pthread_attr_setstacksize(&attr, 8u * 1024u * 1024u);
    size_t started = 0;
    /* Hold all workers at the gate until the launch is known to have
     * succeeded. A partial launch never enters a user function. */
    pthread_mutex_lock(&map->gate);
    while (!error && started < width) {
        error = pthread_create(&threads[started], &attr, work, map);
        if (!error) ++started;
    }
    pthread_attr_destroy(&attr);
    if (error) map->trap = ALLOCATION;
    map->running = started;
    /* Establish the last worker's release of our stack and borrowed
     * buffers even if a subsequent pthread_join unexpectedly fails. */
    while (map->running) pthread_cond_wait(&map->done, &map->gate);
    pthread_mutex_unlock(&map->gate);
    for (size_t i = 0; i < started; ++i) {
        int rc = pthread_join(threads[i], NULL);
        if (rc) {
            pthread_detach(threads[i]);
            if (!error) error = rc;
        }
    }
    return error;
}

static uint64_t batch(Machine *m, MapJob job, MapJob second, const uint64_t *args,
                      uint64_t start, uint64_t end, int cancellable) {
    if (!job || !map_arguments(args)) rt_fail(m, BOUNDS, start, end);
    if (!args[1]) return 0;
    size_t count = args[1], width = args[4] < count ? args[4] : count;
    size_t bytes = count * sizeof(uint64_t);
    uint64_t in = args[0], out = args[2];

    /* Do not let cancellation at a condition wait or join unwind storage
     * while another thread can still reference it. */
    int prior;
    if (pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &prior))
        rt_fail(m, ALLOCATION, start, end);
    Map map = {
        .caller_depth = m->depth, .job = job, .second = second,
        .input = (const uint64_t *)(uintptr_t)in,
        .count = count, .failed = count, .cancellable = cancellable,
        .gate = PTHREAD_MUTEX_INITIALIZER, .done = PTHREAD_COND_INITIALIZER
    };
    map.staged = calloc(count, sizeof(uint64_t));
    int error = !map.staged || launch(&map, width);
    pthread_cond_destroy(&map.done);
    pthread_mutex_destroy(&map.gate);
    if (!error && map.failed == count) memcpy((void *)(uintptr_t)out, map.staged, bytes);
    free(map.staged);
    pthread_setcancelstate(prior, NULL);
    if (error) rt_fail(m, ALLOCATION, start, end);
    if (map.trap) rt_fail(m, map.trap, map.start, map.end);
    return map.failed;
}

void rt_parallel(Machine *m, MapJob job, const uint64_t *args,
                 uint64_t start, uint64_t end) {
    batch(m, job, NULL, args, start, end, 0);
}

void rt_parallel_pair(Machine *m, MapJob first, MapJob second, const uint64_t *args,
                      uint64_t start, uint64_t end) {
    if (!second || args[1]!=2 || args[4]!=2) rt_fail(m,BOUNDS,start,end);
    batch(m,first,second,args,start,end,0);
}

uint64_t rt_parallel_try(Machine *m, MapJob job, const uint64_t *args,
                         uint64_t start, uint64_t end) {
    return batch(m, job, NULL, args, start, end, 1);
}
