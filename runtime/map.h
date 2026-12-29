#ifndef C100_MAP_H
#define C100_MAP_H
#include "runtime.h"

/* Native Linux parallel batches. The checker supplies a synchronous, pure,
 * terminating scalar or optional-scalar job with no environment. Views
 * are disjoint arrays of C100 cells, borrowed until all workers join. */
#define C100_MAP_MAX_WORKERS 16u
#define C100_MAP_MAX_JOBS 65536u

/* Factory passed to rt_submit_pair by the private hosted adapter.
 * Keep task-only programs independent of pthreads and worker code. */
PairWait *rt_pair_threads(unsigned depth, MapJob, MapJob, uint64_t, uint64_t, int replay);

/* args = { input, input length, output, output length, worker count }.
 * Publish output only after success. Propagate the trap and span of the
 * lowest failed index on the calling machine, never across threads. */
void rt_parallel(Machine *m, MapJob job, const uint64_t *args,
                 uint64_t start, uint64_t end);

/* Two checked scalar jobs, selected by claim index. Their function
 * pointers remain valid until the complete batch has joined. */
void rt_parallel_pair(Machine *, MapJob, MapJob, const uint64_t *, uint64_t, uint64_t);

/* A None result requests cancellation. The lowest cancelled index (or
 * count on success) becomes the Result payload in checked IR. An earlier
 * trap takes precedence, exactly as in a serial scan. */
uint64_t rt_parallel_try(Machine *m, MapJob job, const uint64_t *args,
                         uint64_t start, uint64_t end);

#ifdef C100_SHARED
void rt_parallel_pair_serial(Machine *, MapJob, MapJob, const uint64_t *, uint64_t, uint64_t);
void rt_parallel_serial(Machine *, MapJob, const uint64_t *, uint64_t, uint64_t);
uint64_t rt_parallel_try_serial(Machine *, MapJob, const uint64_t *, uint64_t, uint64_t);
#endif

/* All engines use the same admission checks before any user work. */
static inline int map_arguments(const uint64_t *args) {
    if (!args || args[1] != args[3] || args[1] > C100_MAP_MAX_JOBS ||
        !args[4] || args[4] > C100_MAP_MAX_WORKERS) return 0;
    if (!args[1]) return 1;
    uint64_t bytes=args[1]*sizeof(uint64_t), in=args[0], out=args[2];
    return in && out && !(in % sizeof(uint64_t)) && !(out % sizeof(uint64_t)) &&
           in <= UINTPTR_MAX - bytes && out <= UINTPTR_MAX - bytes &&
           (in >= out+bytes || out >= in+bytes);
}
#endif
