#ifndef C100_STRICT_H
#define C100_STRICT_H

/* Shared by the hosted runtime and generated C. No process-wide state.
 * Each entry returns zero or a trap code, leaving source spans to its caller. */
#include "codes.h"
#include <float.h>
#include <math.h>
#include <stdint.h>
#include <string.h>

#if defined(__linux__) && defined(__x86_64__) && defined(__SSE2_MATH__) && \
    !defined(__FAST_MATH__) && !__FINITE_MATH_ONLY__ && !defined(__NO_SIGNED_ZEROS__) && \
    !defined(__ASSOCIATIVE_MATH__) && !defined(__RECIPROCAL_MATH__) && \
    FLT_EVAL_METHOD==0 && FLT_RADIX==2 && FLT_MANT_DIG==24 && DBL_MANT_DIG==53 && \
    FLT_MAX_EXP==128 && DBL_MAX_EXP==1024 && FLT_MIN_EXP==-125 && DBL_MIN_EXP==-1021 && \
    __FLT_HAS_DENORM__==1 && __DBL_HAS_DENORM__==1 && __SIZEOF_FLOAT__==4 && __SIZEOF_DOUBLE__==8
#define C100_STRICT_SSE2 1
#else
#define C100_STRICT_SSE2 0
#endif

static inline int strict_env(void) {
#if C100_STRICT_SSE2
    unsigned mxcsr;
    unsigned short control;
    __asm__ __volatile__("stmxcsr %0\n\tfnstcw %1" : "=m"(mxcsr), "=m"(control));
    /* Ignore accrued status. Require masked exceptions and nearest/even
     * on both units, with DAZ and FTZ disabled on the SSE path. */
    if ((mxcsr & 0xffc0)==0x1f80 && (control & 0x0c3f)==0x003f) return 0;
#endif
    return FP_ENV;
}

static inline uint64_t strict_nan(unsigned width) {
    return width==32 ? UINT32_C(0x7fc00000) : UINT64_C(0x7ff8000000000000);
}

static inline uint64_t strict_infinity(unsigned width) {
    return width==32 ? UINT32_C(0x7f800000) : UINT64_C(0x7ff0000000000000);
}

static inline int strict_type(unsigned t) {
    if (t & FLOATING) return t==(FLOATING|32) || t==(FLOATING|64);
    t &= ~SIGNED;
    return t==8 || t==16 || t==32 || t==64;
}

/* Round a nonnegative significand exactly once. The only left shifts
 * normalize fewer than 53 significant bits into a wider destination. */
static inline uint64_t strict_round(uint64_t x, int shift) {
    if (shift<=0) return x << -shift;
    if (shift>64) return 0;
    uint64_t half=UINT64_C(1) << (shift-1);
    if (shift==64) return x>half;
    uint64_t high=x >> shift, tail=x & (half*2-1);
    return high + (tail>half || (tail==half && (high&1)));
}

/* Encode x * 2^scale including the transition from the largest subnormal
 * to the smallest normal. A significand carry can advance the exponent
 * once, even from the highest finite binade to infinity. */
static inline uint64_t strict_pack(unsigned width, uint64_t x, int scale) {
    if (!x) return 0;
    int fraction=width==32 ? 23 : 52, bias=width==32 ? 127 : 1023;
    int top=63-__builtin_clzll(x), exponent=top+scale;
    if (exponent>bias) return strict_infinity(width);
    if (exponent<1-bias) return strict_round(x,1-bias-fraction-scale);
    return ((uint64_t)(exponent+bias-1) << fraction) + strict_round(x,top-fraction);
}

static inline int strict_cast(unsigned from, unsigned to, uint64_t a, uint64_t *result) {
    if (strict_env() || !strict_type(from) || !strict_type(to) || !((from|to)&FLOATING))
        return FP_ENV;
    unsigned src=from&255, dst=to&255;
    uint64_t mask=UINT64_MAX >> (64-src);
    a &= mask;
    if (from==to) { *result=a; return 0; }
    int neg=(a >> (src-1)) && (from & (FLOATING|SIGNED));
    uint64_t sign=(uint64_t)neg << (dst-1);
    if (!(from&FLOATING)) {
        uint64_t magnitude=neg ? (-a & mask) : a;
        *result=sign | strict_pack(dst,magnitude,0);
        return 0;
    }

    int fraction=src==32 ? 23 : 52, bias=src==32 ? 127 : 1023;
    uint64_t hidden=UINT64_C(1)<<fraction;
    int exponent=(int)((a & (mask>>1)) >> fraction);
    uint64_t significand=a & (hidden-1);
    if (exponent==2*bias+1) {
        if (!(to&FLOATING)) return CAST;
        *result=significand ? strict_nan(dst) : sign | strict_infinity(dst);
        return 0;
    }
    if (exponent) significand |= hidden;
    int scale=(exponent ? exponent : 1)-bias-fraction;
    if (to&FLOATING) {
        *result=sign | strict_pack(dst,significand,scale);
        return 0;
    }

    /* Truncate toward zero, then range-check. No out-of-range native
     * floating-to-integer conversion, signed negation or full-width shift. */
    mask=UINT64_MAX >> (64-dst);
    uint64_t bound=(to&SIGNED) ? (mask>>1)+neg : neg ? 0 : mask;
    if (scale>=0) {
        if (scale>=64 || significand>(bound >> scale)) return CAST;
        significand <<= scale;
    } else {
        significand = scale<=-64 ? 0 : significand >> -scale;
        if (significand>bound) return CAST;
    }
    *result=(neg ? -significand : significand) & mask;
    return 0;
}

#if C100_STRICT_SSE2
/* One scalar SSE operation per source operation, including IEEE zero
 * division. Do not depend on C division semantics, implicit contraction,
 * or host evaluation precision. Only explicit FMA enters libm. */
#define C100_SCALAR(instruction) \
    __asm__ __volatile__(instruction " {%1, %0|%0, %1}" : "+x"(x) : "x"(y))
#define C100_ARITHMETIC(suffix, fused) \
    switch (op) { \
    case ADD: C100_SCALAR("add" suffix); break; \
    case SUB: C100_SCALAR("sub" suffix); break; \
    case MUL: C100_SCALAR("mul" suffix); break; \
    case DIV: C100_SCALAR("div" suffix); break; \
    case FP_FUSED: x=fused(x,y,z); break; \
    case EQ: *result=x==y; return 0; \
    case NE: *result=x!=y; return 0; \
    case LT: *result=x<y; return 0; \
    case LE: *result=x<=y; return 0; \
    case GT: *result=x>y; return 0; \
    case GE: *result=x>=y; return 0; \
    default: return FP_ENV; \
    }
#endif

static inline int strict_float(unsigned op, unsigned width, uint64_t a, uint64_t b,
                               uint64_t c, uint64_t *result) {
#if C100_STRICT_SSE2
    if (strict_env() || (width!=32 && width!=64)) return FP_ENV;
    uint64_t sign=UINT64_C(1)<<(width-1);
    uint64_t inf=strict_infinity(width);
    if (op==FP_FINITE) { *result=(a & (sign-1))<inf; return 0; }
    if (op==FP_ABS) { *result=a & (sign-1); return 0; }
    if (op==FP_NEG) { *result=(width==32 ? (uint32_t)a : a) ^ sign; return 0; }
    uint64_t bits;
    if (width==32) {
        float x,y,z;
        uint32_t raw;
        memcpy(&x,&a,4); memcpy(&y,&b,4); memcpy(&z,&c,4);
        C100_ARITHMETIC("ss",fmaf)
        memcpy(&raw,&x,4);
        bits=raw;
    } else {
        double x,y,z;
        memcpy(&x,&a,8); memcpy(&y,&b,8); memcpy(&z,&c,8);
        C100_ARITHMETIC("sd",fma)
        memcpy(&bits,&x,8);
    }
    *result=(bits & (sign-1))>inf ? strict_nan(width) : bits;
    return 0;
#else
    (void)op; (void)width; (void)a; (void)b; (void)c; (void)result;
    return FP_ENV;
#endif
}
#undef C100_SCALAR
#undef C100_ARITHMETIC
#undef C100_STRICT_SSE2
#endif
