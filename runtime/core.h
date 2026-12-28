#ifndef C100_CORE_H
#define C100_CORE_H
#include <stddef.h>
#include <stdint.h>
/* The caller supplies distinct input, output and writable scratch buffers.
 * Scratch is counted in uint64_t cells. Return zero on success, or a runtime
 * trap number. Only write to result on success. Input is copied into scratch. */
int c100_run(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count, int32_t *result);
#endif
