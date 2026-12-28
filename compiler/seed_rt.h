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
#elif defined(C100_TEST_RESULT)
#define ENTRY(fn) int main(void) { return printf("%d\n", (int)fn()) < 0 || fflush(stdout) ? 2 : 0; }
#else
#define ENTRY(fn) int main(void) { return fn(); }
#endif

static inline void trap(int code, int start, int end) {
    fprintf(stderr, "T%04d at [%d,%d)\n", code, start, end);
    exit(101);
}

/* The seed owns only individual i32 objects. A region slot instead
 * lives in the declaring C block. The compiler checks both lifetimes. */
typedef int *op;
typedef const int *sp;

static inline op box(int value, int start, int end) {
    op ptr = malloc(sizeof *ptr);
    if (!ptr) trap(7, start, end);
    *ptr = value;
    return ptr;
}

/* Generated functions push once and pop before every normal return. */
static unsigned depth;
static inline void p(int start, int end) {
    if (++depth > 512) trap(11, start, end);
}

static inline void q(void) {
    --depth;
}

/* A negative width denotes signed storage. Count value bits without a
 * shift by 64, even at the two full-width limits. */
static inline uint64_t upper(int width) {
    int bits = width < 0 ? -(width + 1) : width;
    if (bits < 1 || bits > 64) abort();
    return UINT64_MAX >> (64 - bits);
}

/* Cast helpers preserve the source sign until the destination range is
 * known to fit. The generated assignment performs the final conversion. */
static inline int64_t c(int width, int64_t x, int start, int end) {
    uint64_t high = upper(width);
    if (x < 0) {
        if (width > 0 || x < -(int64_t)high - 1) trap(9, start, end);
    } else if ((uint64_t)x > high) trap(9, start, end);
    return x;
}

static inline uint64_t d(int width, uint64_t x, int start, int end) {
    if (x > upper(width)) trap(9, start, end);
    return x;
}

static inline uint64_t magnitude(int64_t x) {
    return x < 0 ? (uint64_t)(-(x + 1)) + 1 : (uint64_t)x;
}

/* Operands have already been evaluated, left to right. Check each signed
 * operation before computing it. The multiplication limit has one extra
 * unit of magnitude when its result is negative. */
static inline int64_t b(int width, int op, int64_t x, int64_t y, int start, int end) {
    int64_t high = (int64_t)upper(width);
    int64_t low = -high - 1;
    switch (op) {
    case '+':
        if (y > 0 ? x > high - y : x < low - y) trap(1, start, end);
        return x + y;
    case '-':
        if (y > 0 ? x < low + y : x > high + y) trap(1, start, end);
        return x - y;
    case '*': {
        uint64_t limit = (uint64_t)high + ((x < 0) != (y < 0));
        uint64_t factor = magnitude(y);
        if (factor && magnitude(x) > limit / factor) trap(1, start, end);
        return x * y;
    }
    case '/': case '%':
        if (!y) trap(2, start, end);
        if (x == low && y == -1) trap(1, start, end);
        return op == '/' ? x / y : x % y;
    case '<': return x < y;
    case '>': return x > y;
    case '<'*1000+'=': return x <= y;
    case '>'*1000+'=': return x >= y;
    case '='*1000+'=': return x == y;
    case '!'*1000+'=': return x != y;
    default: abort();
    }
}

/* Check before every unsigned operation as well. A wrapped intermediate
 * would lose information even if the eventual result were in range. */
static inline uint64_t u(int width, int op, uint64_t x, uint64_t y, int start, int end) {
    uint64_t high = upper(width);
    switch (op) {
    case '+':
        if (x > high - y) trap(1, start, end);
        return x + y;
    case '-':
        if (x < y) trap(1, start, end);
        return x - y;
    case '*':
        if (y && x > high / y) trap(1, start, end);
        return x * y;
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
}
#endif
