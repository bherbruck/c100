/* Exact decimal input for stage zero. Use only integers so conversion
 * does not depend on host FP, locale, or loading another C100 program. */
#include "decimal.h"

/* Little-endian base 2^32. After the decimal order cutoffs the largest
 * numerator has 1200 digits and the denominator is at most 10^1523.
 * Normalization and division stay below four times the larger operand,
 * so 5120 bits suffice. Still check capacity on every append. */
enum { LIMBS = 160 };
typedef struct {
    uint32_t word[LIMBS];
    unsigned used;
} Big;

static bool multiply(Big *a, uint32_t factor, uint32_t add) {
    uint64_t carry = add;
    for (unsigned i = 0; i < a->used; ++i) {
        uint64_t v = (uint64_t)a->word[i] * factor + carry;
        a->word[i] = (uint32_t)v;
        carry = v >> 32;
    }
    if (carry) {
        if (a->used == LIMBS) return false;
        a->word[a->used++] = (uint32_t)carry;
    }
    return true;
}

static bool shift(Big *a, int n) {
    while (n >= 31) {
        if (!multiply(a, UINT32_C(1) << 31, 0)) return false;
        n -= 31;
    }
    return !n || multiply(a, UINT32_C(1) << n, 0);
}

static int length(const Big *a) {
    if (!a->used) return 0;
    int bits = ((int)a->used - 1) * 32;
    for (uint32_t w = a->word[a->used - 1]; w; w >>= 1) ++bits;
    return bits;
}

static int compare(const Big *a, const Big *b) {
    if (a->used != b->used) return a->used < b->used ? -1 : 1;
    for (unsigned i = a->used; i > 0; --i) {
        uint32_t x = a->word[i - 1], y = b->word[i - 1];
        if (x != y) return x < y ? -1 : 1;
    }
    return 0;
}

/* Called only when a >= b. */
static void subtract(Big *a, const Big *b) {
    uint64_t borrow = 0;
    for (unsigned i = 0; i < a->used; ++i) {
        uint64_t sub = borrow + (i < b->used ? b->word[i] : 0);
        borrow = a->word[i] < sub;
        a->word[i] = (uint32_t)(a->word[i] - sub);
    }
    while (a->used && !a->word[a->used - 1]) --a->used;
}

/* [0-9]+(\.[0-9]+)?([eE][+-]?[0-9]+)? on the entire source span.
 * Require digits on both sides of a point, even when called directly. */
static bool scan(const char *s, size_t n, size_t *end, int *digits, int *scale) {
    size_t i = 0;
    int fraction = 0, significant = 0, exponent = 0;
    bool point = false;
    for (; i < n; ++i) {
        char c = s[i];
        if (c == 'e' || c == 'E') break;
        if (c == '.' && !point && i) { point = true; continue; }
        if (c < '0' || c > '9') return false;
        if (point) ++fraction;
        if (c != '0' || significant) ++significant;
    }
    if (!i || (point && !fraction)) return false;
    *end = i;
    if (i < n) {
        ++i;
        bool negative = i < n && s[i] == '-';
        if (negative || (i < n && s[i] == '+')) ++i;
        if (i == n) return false;
        for (; i < n; ++i) {
            if (s[i] < '0' || s[i] > '9') return false;
            exponent = exponent * 10 + (s[i] - '0');
            if (exponent > DECIMAL_MAX_EXPONENT) return false;
        }
        if (negative) exponent = -exponent;
    }
    *digits = significant;
    *scale = exponent - fraction;
    return true;
}

static bool ratio(const char *s, size_t end, int scale, Big *a, Big *b) {
    uint32_t part = 0, factor = 1;
    for (size_t i = 0; i < end; ++i) {
        if (s[i] == '.') continue;
        part = 10 * part + (s[i] - '0');
        factor *= 10;
        if (factor == 1000000000) {
            if (!multiply(a, factor, part)) return false;
            part = 0;
            factor = 1;
        }
    }
    if (!multiply(a, factor, part)) return false;
    Big *scaled = scale > 0 ? a : b;
    if (scale < 0) scale = -scale;
    while (scale >= 9) {
        if (!multiply(scaled, 1000000000, 0)) return false;
        scale -= 9;
    }
    while (scale-- > 0)
        if (!multiply(scaled, 10, 0)) return false;
    return true;
}

bool decimal_bits(Context *ctx, Span literal, unsigned width, uint64_t *bits) {
    (void)ctx;
    if ((width != 32 && width != 64) || !bits || !literal.source ||
        !literal.source->data || literal.start >= literal.end ||
        literal.end > literal.source->length ||
        literal.end - literal.start > DECIMAL_MAX_BYTES) return false;
    const char *s = literal.source->data + literal.start;
    size_t end;
    int digits, scale;
    if (!scan(s, literal.end - literal.start, &end, &digits, &scale)) return false;
    int fraction = width == 32 ? 23 : 52;
    int bias = width == 32 ? 127 : 1023;
    int minimum = 1 - bias;
    uint64_t infinity = (uint64_t)(2 * bias + 1) << fraction;
    int order = digits + scale - 1;
    if (!digits || order < (width == 32 ? -46 : -324)) { *bits = 0; return true; }
    if (order > (width == 32 ? 38 : 308)) { *bits = infinity; return true; }

    Big a = {{0}, 0}, b = {{1}, 1};
    if (!ratio(s, end, scale, &a, &b)) return false;
    /* Keep the exact value as (a/b) * 2^e with 1 <= a/b < 2. */
    int e = length(&a) - length(&b);
    if (!shift(e < 0 ? &a : &b, e < 0 ? -e : e)) return false;
    if (compare(&a, &b) < 0) {
        if (!multiply(&a, 2, 0)) return false;
        --e;
    }
    if (e > bias) { *bits = infinity; return true; }
    int stored = e < minimum ? minimum : e;
    int precision = 1 + fraction - (stored - e);
    if (precision < 0) { *bits = 0; return true; }

    /* Long division stops at the destination spacing. At zero precision
     * even the first bit is a rounding bit, for the half-minimum tie.
     * The final a is twice the remainder. Round once, allowing the
     * significand to carry into the next binade or infinity. */
    uint64_t q = 0;
    for (int i = 0; i < precision; ++i) {
        q <<= 1;
        if (compare(&a, &b) >= 0) {
            subtract(&a, &b);
            ++q;
        }
        if (!a.used) { q <<= precision - i - 1; break; }
        if (!multiply(&a, 2, 0)) return false;
    }
    int half = compare(&a, &b);
    if (half > 0 || (half == 0 && (q & 1))) ++q;
    *bits = ((uint64_t)(stored - minimum) << fraction) + q;
    return true;
}
