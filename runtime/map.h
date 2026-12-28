#ifndef C100_MAP_H
#define C100_MAP_H
#include "runtime.h"

/* Native Linux parallel_map. The checker supplies a synchronous, pure,
 * terminating scalar job with no environment. Views are disjoint arrays
 * of C100 cells, borrowed until all workers have joined. */
#define C100_MAP_MAX_WORKERS 16u
#define C100_MAP_MAX_JOBS 65536u

typedef void (*MapJob)(Machine *, uint64_t *result, uint64_t *args);

/* args = { input, input length, output, output length, worker count }.
 * Publish output only after success. Propagate the trap and span of the
 * lowest failed index on the calling machine, never across threads. */
void rt_parallel(Machine *m, MapJob job, const uint64_t *args,
                 uint64_t start, uint64_t end);
#endif
