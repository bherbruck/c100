/* Linux hosted parallel_map. Only the owner accesses scheduler state.
 * The private async pair copies both inputs before launching any job. */
#define _POSIX_C_SOURCE 200809L
#include "map.h"
#include <pthread.h>
#include <sys/socket.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    MapJob job, second;
    const uint64_t *input;
    uint64_t *staged;
    size_t count, next, failed, running, started;
    unsigned caller_depth;
    int trap, cancellable;
    uint64_t start, end;
    pthread_mutex_t gate;
    pthread_cond_t done;
    int *notify;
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
    if (!--map->running) {
        /* No signal bytes and no SIGPIPE. The owner sees POLLHUP only
         * after both workers have released their private machines. */
        if (map->notify) {
            close(*map->notify);
            *map->notify = -1;
        }
        pthread_cond_signal(&map->done);
    }
    pthread_mutex_unlock(&map->gate);
    return NULL;
}

static int start(Map *map, size_t width, pthread_t *threads) {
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
    map->started = map->running = started;
    pthread_mutex_unlock(&map->gate);
    return error;
}

static int drain(Map *map, pthread_t *threads, size_t started) {
    int error = 0;
    pthread_mutex_lock(&map->gate);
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

static int launch(Map *map, size_t width) {
    pthread_t threads[C100_MAP_MAX_WORKERS];
    int error = start(map,width,threads);
    int failure = drain(map,threads,map->started);
    return error ? error : failure;
}

typedef struct {
    PairWait wait;
    Map map;
    uint64_t input[2], stage[2];
    pthread_t threads[2];
    int writer, prior;
} Pair;

static PairOutcome retire(PairWait *wait) {
    Pair *pair = (Pair *)wait;
    Map *map = &pair->map;
    int error = drain(map,pair->threads,map->started);
    pthread_cond_destroy(&map->done);
    pthread_mutex_destroy(&map->gate);
    if (pair->writer>=0) close(pair->writer);
    close(wait->fd);
    PairOutcome result = {{0},wait->start,wait->end,0};
    if (error) result.trap = ALLOCATION;
    else if (map->trap) {
        result.trap = map->trap;
        result.start = map->start;
        result.end = map->end;
    } else memcpy(result.cells,pair->stage,sizeof pair->stage);
    int prior = pair->prior;
    free(pair);
    pthread_setcancelstate(prior,NULL);
    return result;
}

/* Offline runs recompute the checked workers on the calling thread.
 * The event log controls visibility only. Never deserialize code, handles,
 * trap outcomes or returned cells into the running program. */
typedef struct {
    PairWait wait;
    PairOutcome result;
} SerialPair;

static PairOutcome serial_done(PairWait *wait) {
    SerialPair *pair = (SerialPair *)wait;
    PairOutcome result = pair->result;
    free(pair);
    return result;
}

static PairWait *serial_pair(unsigned depth, MapJob first, MapJob second, uint64_t a, uint64_t b) {
    SerialPair *pair = calloc(1,sizeof *pair);
    if (!pair) return NULL;
    pair->wait.retire = serial_done;
    pair->wait.fd = -1;
    for (int i=0;i<2;i++) {
        Machine worker = {.depth=depth};
        int trap = invoke(&worker,i ? second : first,i ? b : a,&pair->result.cells[i]);
        rt_clear(&worker);
        if (trap) {
            pair->result.trap = trap;
            pair->result.start = worker.start;
            pair->result.end = worker.end;
            break;
        }
    }
    return &pair->wait;
}

/* Launch failure never releases a partial team into user code. Keep
 * POSIX cancellation disabled on this dispatcher until retirement, as
 * in the synchronous path. C100 task cancellation remains cooperative. */
PairWait *rt_pair_threads(unsigned depth, MapJob first, MapJob second, uint64_t a, uint64_t b, int replay) {
    if (!first || !second || depth>512) return NULL;
    if (replay) return serial_pair(depth,first,second,a,b);
    int prior;
    if (pthread_setcancelstate(PTHREAD_CANCEL_DISABLE,&prior)) return NULL;
    int channel[2];
    if (socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,channel)) goto failed;
    /* Never turn an unopened standard stream into a completion channel. */
    if (channel[0]<3 || channel[1]<3) goto discard;
    Pair *pair = calloc(1,sizeof *pair);
    if (!pair) goto discard;
    pair->wait.fd = channel[0];
    pair->wait.retire = retire;
    pair->writer = channel[1];
    pair->prior = prior;
    pair->input[0] = a;
    pair->input[1] = b;
    Map *map = &pair->map;
    map->job = first;
    map->second = second;
    map->caller_depth = depth;
    map->count = map->failed = 2;
    map->input = pair->input;
    map->staged = pair->stage;
    map->notify = &pair->writer;
    if (pthread_mutex_init(&map->gate,NULL)) goto release;
    if (pthread_cond_init(&map->done,NULL)) {
        pthread_mutex_destroy(&map->gate);
        goto release;
    }
    if (start(map,2,pair->threads)) {
        retire(&pair->wait);
        return NULL;
    }
    return &pair->wait;
release:
    free(pair);
discard:
    close(channel[0]);
    close(channel[1]);
failed:
    pthread_setcancelstate(prior,NULL);
    return NULL;
}

static uint64_t batch(Machine *m, MapJob job, MapJob second, const uint64_t *args,
                      uint64_t start, uint64_t end, int cancellable) {
    if (!job || !map_arguments(args)) rt_fail(m, BOUNDS, start, end);
    if (rt_pending_pair(m)) rt_fail(m,ALLOCATION,start,end);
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
