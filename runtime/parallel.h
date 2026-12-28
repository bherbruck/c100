#ifndef C100_PARALLEL_H
#define C100_PARALLEL_H

/* Experimental hosted adapter. Link one freestanding c100_run object,
 * runtime/parallel.c and POSIX threads. See docs/parallel.md. */
#include <stddef.h>
#include <stdint.h>

#define C100_BATCH_MAX_WORKERS 16u
#define C100_BATCH_MAX_JOBS 65536u
#define C100_BATCH_MAX_CELLS 16777216u /* total for the batch */

typedef struct {
    const uint8_t *input;
    size_t count;
} C100Job;

typedef struct {
    int trap;        /* zero for a normal return, positive runtime code otherwise */
    int32_t value;   /* zero on trap */
} C100Outcome;

/* Input ranges may overlap each other. Keep descriptors and input
 * immutable until return. Provide count writable, disjoint outcome
 * slots outside all input and descriptor ranges. Each invocation gets
 * cells scratch words. Up to workers jobs run at once. On success, return
 * zero and fill all outcomes in input order, even for trapped jobs.
 * A nonzero POSIX error number leaves the outcome array unchanged. */
int c100_parallel_run(const C100Job *jobs, size_t count, size_t workers,
                      size_t cells, C100Outcome *outcomes);
#endif
