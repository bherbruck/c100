/* Linux hosted parallel_map. No scheduler, task, or live image is shared
 * across these synchronous worker calls. */
#define _POSIX_C_SOURCE 200809L
#include "map.h"
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    MapJob job;
    const uint64_t *input;
    uint64_t *staged;
    size_t count, next, failed, running;
    int trap;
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
    while (!map->trap && map->next < map->count) {
        /* Claims are strictly ascending. On a failure, all lower indices
         * have already been claimed. Let those in-flight jobs finish and
         * replace the failure only if they have an earlier index. */
        size_t i = map->next++;
        pthread_mutex_unlock(&map->gate);
        Machine m = {0};
        int trap = invoke(&m, map->job, map->input[i], &map->staged[i]);
        if (trap) {
            pthread_mutex_lock(&map->gate);
            if (i < map->failed) {
                map->failed = i;
                map->trap = trap;
                map->start = m.start;
                map->end = m.end;
            }
            pthread_mutex_unlock(&map->gate);
        }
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

void rt_parallel(Machine *m, MapJob job, const uint64_t *args,
                 uint64_t start, uint64_t end) {
    if (!args || !job || args[1] != args[3] || args[1] > C100_MAP_MAX_JOBS ||
        !args[4] || args[4] > C100_MAP_MAX_WORKERS)
        rt_fail(m, BOUNDS, start, end);
    if (!args[1]) return;
    size_t count = args[1], width = args[4] < count ? args[4] : count;
    size_t bytes = count * sizeof(uint64_t);
    uint64_t in = args[0], out = args[2];
    if (!in || !out || in % sizeof(uint64_t) || out % sizeof(uint64_t) ||
        in > UINTPTR_MAX - bytes || out > UINTPTR_MAX - bytes ||
        (in < out + bytes && out < in + bytes))
        rt_fail(m, BOUNDS, start, end);

    /* Do not let cancellation at a condition wait or join unwind storage
     * while another thread can still reference it. */
    int prior;
    if (pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &prior))
        rt_fail(m, ALLOCATION, start, end);
    Map map = {
        .job = job, .input = (const uint64_t *)(uintptr_t)in,
        .count = count, .failed = count,
        .gate = PTHREAD_MUTEX_INITIALIZER, .done = PTHREAD_COND_INITIALIZER
    };
    map.staged = calloc(count, sizeof(uint64_t));
    int error = !map.staged || launch(&map, width);
    pthread_cond_destroy(&map.done);
    pthread_mutex_destroy(&map.gate);
    if (!error && !map.trap) memcpy((void *)(uintptr_t)out, map.staged, bytes);
    free(map.staged);
    pthread_setcancelstate(prior, NULL);
    if (error) rt_fail(m, ALLOCATION, start, end);
    if (map.trap) rt_fail(m, map.trap, map.start, map.end);
}
