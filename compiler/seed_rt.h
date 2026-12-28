/* ABI for the finite self-host profile's generated C. */
#ifndef C100_SEED_RT_H
#define C100_SEED_RT_H
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#if INT_MAX != 2147483647 || INT_MIN != (-2147483647 - 1)
#error "The seed requires a 32-bit int"
#endif
#ifdef C100_HOST
#include "../runtime/host.h"
#define ENTRY(fn) int main(int argc, char **argv) { c100_host_init(argc, argv); return fn(); }
#else
#define ENTRY(fn) int main(void) { return fn(); }
#endif

static inline void trap(int code, int start, int end) {
    fprintf(stderr, "T%04d at [%d,%d)\n", code, start, end);
    exit(101);
}

/* Generated functions push once and pop before every normal return. */
static unsigned depth;
static inline void p(int start, int end) {
    if (++depth > 512) trap(11, start, end);
}

static inline void q(void) {
    --depth;
}

/* Arguments have already been evaluated in order. No signed C operation
 * below can overflow, even when lowering the negation of INT32_MIN. */
static inline int b(int op, int x, int y, int start, int end) {
    int64_t n = 0;
    switch (op) {
    case '+': n = (int64_t)x + y; break;
    case '-': n = (int64_t)x - y; break;
    case '*': n = (int64_t)x * y; break;
    case '/': case '%':
        if (!y) trap(2, start, end);
        if (x == INT_MIN && y == -1) trap(1, start, end);
        return op == '/' ? x / y : x % y;
    case '<': return x < y;
    case '>': return x > y;
    case '<'*1000+'=': return x <= y;
    case '>'*1000+'=': return x >= y;
    case '='*1000+'=': return x == y;
    case '!'*1000+'=': return x != y;
    default: abort();
    }
    if (n < INT_MIN || n > INT_MAX) trap(1, start, end);
    return (int)n;
}

/* Widen before the operation. Every u32 product fits in uint64_t. */
static inline uint32_t u(int op, uint32_t x, uint32_t y, int start, int end) {
    uint64_t n;
    switch (op) {
    case '+': n = (uint64_t)x + y; break;
    case '-':
        if (x < y) trap(1, start, end);
        return x - y;
    case '*': n = (uint64_t)x * y; break;
    case '/': case '%':
        if (!y) trap(2, start, end);
        return op == '/' ? x / y : x % y;
    case '<': return x < y;
    case '>': return x > y;
    case '<'*1000+'=': return x <= y;
    case '>'*1000+'=': return x >= y;
    case '='*1000+'=': return x == y;
    case '!'*1000+'=': return x != y;
    default: abort();
    }
    if (n > UINT32_MAX) trap(1, start, end);
    return (uint32_t)n;
}

/* The seed emits negative widths for signed integers and positive widths
 * for unsigned integers. Every supported value fits exactly in int64_t.
 * Check the destination before C can narrow or change the sign. */
static inline int64_t minimum(int width) {
    return width < 0 ? -(INT64_C(1) << (-width - 1)) : 0;
}

static inline int64_t c(int width, int64_t x, int code, int start, int end) {
    int64_t low = minimum(width);
    int64_t high = width < 0 ? -low - 1 : (INT64_C(1) << width) - 1;
    if (x < low || x > high) trap(code, start, end);
    return x;
}

/* Both narrow operands fit int. Use the widened arithmetic above before
 * checking the narrower result. For remainder, the result alone cannot
 * reveal an overflowing signed quotient. Check the operands first. */
static inline int n(int width, int op, int x, int y, int start, int end) {
    int64_t result;
    if (width < 0) {
        if ((op == '/' || op == '%') && x == minimum(width) && y == -1)
            trap(1, start, end);
        result = b(op, x, y, start, end);
    } else {
        result = u(op, (uint32_t)x, (uint32_t)y, start, end);
    }
    return (int)c(width, result, 1, start, end);
}
#endif
