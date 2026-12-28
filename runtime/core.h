#ifndef C100_CORE_H
#define C100_CORE_H
#include <stddef.h>
#include <stdint.h>

/* Each object exports one entry. ABI 2 adds c100_transform. Objects
 * exporting c100_run retain the original calling convention. */
#define C100_CORE_ABI 2

/* Supply valid, disjoint buffers. Scratch is counted in uint64_t cells.
 * Return zero on normal completion, or a positive runtime trap number.
 * Input is copied into scratch. Only write to result on success. */
int c100_run(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count, int32_t *result);

/* For transform_main, output is initialized by the caller and copied
 * both ways. No trap changes output or result. A normal return publishes
 * the full output slice, even when the signed application result is negative.
 * Either byte pointer may be null when its corresponding length is zero. */
int c100_transform(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count,
                   uint8_t *output, size_t capacity, int32_t *result);
#endif
