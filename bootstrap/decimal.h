#ifndef C100_DECIMAL_H
#define C100_DECIMAL_H
#include "syntax.h"

enum { DECIMAL_MAX_BYTES = 1200, DECIMAL_MAX_EXPONENT = 4096 };

/* Unsigned decimal token, including a plain sequence of digits.
 * Apply unary minus separately, even to zero. Invalid spelling, width
 * or resource limits return false without diagnostics or output. */
bool decimal_bits(Context *ctx, Span literal, unsigned width, uint64_t *bits);
#endif
