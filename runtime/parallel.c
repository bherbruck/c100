/* Experimental Linux host adapter. No thread dependency in core.c. */
#define _POSIX_C_SOURCE 200809L
#include "parallel.h"
#include "core.h"
#include <errno.h>
#include <pthread.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    const C100Job *jobs;
    C100Outcome *staged;
    size_t count, width, cells;
    pthread_mutex_t gate;
    pthread_cond_t done;
    size_t running;
    int ready;
} Batch;

typedef struct {
    Batch *batch;
    uint64_t *scratch;
    size_t index;
    pthread_t thread;
} Worker;

static void *run_stripe(void *arg) {
    Worker *w = arg;
    Batch *b = w->batch;
    /* Launch holds the gate until every thread has been created.
     * A partial launch never enters the C100 program. */
    pthread_mutex_lock(&b->gate);
    int ready = b->ready;
    pthread_mutex_unlock(&b->gate);
    if (ready) {
        for (size_t i = w->index; i < b->count; i += b->width) {
            C100Job job = b->jobs[i];
            int32_t value = 0;
            int trap = c100_run(w->scratch, b->cells, job.input, job.count, &value);
            b->staged[i] = (C100Outcome){trap, trap ? 0 : value};
        }
    }
    pthread_mutex_lock(&b->gate);
    if (--b->running == 0) pthread_cond_signal(&b->done);
    pthread_mutex_unlock(&b->gate);
    return NULL;
}

/* Validate numeric LP64 ranges, never probe storage. As with core.h,
 * the caller is responsible for backing these ranges with real buffers. */
static int disjoint(const void *p, size_t n, uintptr_t out, uintptr_t end) {
    uintptr_t start = (uintptr_t)p;
    return !n || (p && n <= PTRDIFF_MAX && n <= UINTPTR_MAX - start &&
                  (start >= end || start + n <= out));
}

static int launch(Batch *b) {
    Worker workers[C100_BATCH_MAX_WORKERS];
    pthread_attr_t attr;
    int err = pthread_attr_init(&attr);
    if (err) return err;
    err = pthread_attr_setstacksize(&attr, 8u * 1024u * 1024u);
    size_t started = 0;
    pthread_mutex_lock(&b->gate);
    while (!err && started < b->width) {
        Worker *w = &workers[started];
        w->batch = b;
        w->index = started;
        w->scratch = malloc(b->cells * sizeof(*w->scratch));
        if (!w->scratch) { err = ENOMEM; break; }
        err = pthread_create(&w->thread, &attr, run_stripe, w);
        if (err) { free(w->scratch); break; }
        ++started;
    }
    pthread_attr_destroy(&attr);
    b->running = started;
    b->ready = !err;
    /* Establish that even on an unexpected join error, no worker can
     * still reference a caller buffer or stack record when we return. */
    while (b->running) pthread_cond_wait(&b->done, &b->gate);
    pthread_mutex_unlock(&b->gate);
    for (size_t i = 0; i < started; ++i) {
        int rc = pthread_join(workers[i].thread, NULL);
        if (rc) {
            pthread_detach(workers[i].thread);
            if (!err) err = rc;
        }
        free(workers[i].scratch);
    }
    return err;
}

int c100_parallel_run(const C100Job *jobs, size_t count, size_t workers,
                      size_t cells, C100Outcome *outcomes) {
    if (!workers || !cells) return EINVAL;
    if (workers > C100_BATCH_MAX_WORKERS || count > C100_BATCH_MAX_JOBS ||
        cells > C100_BATCH_MAX_CELLS) return E2BIG;
    if (!count) return 0;
    size_t width = workers < count ? workers : count;
    if (cells > C100_BATCH_MAX_CELLS / width) return E2BIG;
    uintptr_t out = (uintptr_t)outcomes;
    size_t bytes = count * sizeof(*outcomes);
    if (!out || out % sizeof(int32_t) || bytes > UINTPTR_MAX - out ||
        (uintptr_t)jobs % sizeof(void *) ||
        !disjoint(jobs, count * sizeof(*jobs), out, out + bytes)) return EINVAL;
    for (size_t i = 0; i < count; ++i)
        if (!disjoint(jobs[i].input, jobs[i].count, out, out + bytes)) return EINVAL;

    /* A cancelled waiter must not unwind stack storage used by workers. */
    int prior;
    int err = pthread_setcancelstate(PTHREAD_CANCEL_DISABLE, &prior);
    if (err) return err;
    Batch batch = {
        .jobs = jobs, .count = count, .width = width, .cells = cells,
        .gate = PTHREAD_MUTEX_INITIALIZER, .done = PTHREAD_COND_INITIALIZER
    };
    batch.staged = malloc(bytes);
    err = batch.staged ? launch(&batch) : ENOMEM;
    pthread_cond_destroy(&batch.done);
    pthread_mutex_destroy(&batch.gate);
    if (!err) memcpy(outcomes, batch.staged, bytes);
    free(batch.staged);
    pthread_setcancelstate(prior, NULL);
    return err;
}
