#ifndef C100_CAST_H
#define C100_CAST_H
/* Keep only low bits at rest. Split signed operands into sign and magnitude,
   including INT64_MIN, without ever computing signed -INT64_MIN. */
static uint64_t mask(unsigned t) { return UINT64_MAX >> (64 - (t & 255)); }
static int negative(unsigned t, uint64_t x) { return (t & SIGNED) && x > mask(t)/2; }
static uint64_t limit(unsigned t, int neg) {
    return (t & SIGNED) ? mask(t)/2 + neg : neg ? 0 : mask(t);
}
uint64_t rt_cast(Machine *m, unsigned from, unsigned to, uint64_t a, uint64_t s, uint64_t e) {
    int neg = negative(from, a);
    uint64_t mag = neg ? -a & mask(from) : a;
    if (mag > limit(to, neg)) rt_fail(m, CAST, s, e);
    return (neg ? -mag : mag) & mask(to);
}

#endif
