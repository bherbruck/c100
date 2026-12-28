/* Standalone hosted profile. Build with runtime/trap.c -DC100_INTERPRETER -lm.
 * For the incompatible build-mode test, add -ffast-math -DC100_EXPECT_FP_DENIAL. */
#include "../runtime/runtime.h"
#include "../runtime/strict.h"
#include <assert.h>
#include <fenv.h>
#include <stdio.h>
#include <xmmintrin.h>

static Machine machine;
enum { F32=FLOATING|32, F64=FLOATING|64, I8=SIGNED|8, I64=SIGNED|64 };

static void failure(int trap) {
    assert(machine.trap==trap && machine.start==123 && machine.end==456);
}

static void denied(void) {
    assert(strict_env()==FP_ENV);
    if (!setjmp(machine.unwind)) {
        rt_float_env(&machine,123,456);
        assert(0);
    }
    failure(FP_ENV);
    if (!setjmp(machine.unwind)) {
        (void)rt_float_cast(&machine,F64,I64,0,123,456);
        assert(0);
    }
    failure(FP_ENV);
    if (!setjmp(machine.unwind)) {
        /* The guard must run before an operation that can raise invalid. */
        (void)rt_float(&machine,DIV,64,0,0,0,123,456);
        assert(0);
    }
    failure(FP_ENV);
    uint64_t out=17;
    assert(strict_float(DIV,64,0,0,0,&out)==FP_ENV && out==17);
}

#ifndef C100_EXPECT_FP_DENIAL
static void modes(void) {
    assert(!strict_env());
    unsigned initial=_mm_getcsr();
    unsigned short control;
    __asm__ __volatile__("fnstcw %0" : "=m"(control));
    int modes[]={FE_UPWARD,FE_DOWNWARD,FE_TOWARDZERO};
    for (unsigned i=0; i<3; ++i) {
        assert(!fesetround(modes[i]));
        denied();
        assert(fegetround()==modes[i]);
    }
    assert(!fesetround(FE_TONEAREST));
    /* Mutate individual SSE controls independently of x87. Accrued
     * flags alone are allowed, even after an inexact operation. */
    _mm_setcsr(initial|0x3f);
    assert(!strict_env());
    for (unsigned i=6; i<=15; ++i) {
        unsigned changed=(initial & ~0x3fu) ^ (1u<<i);
        _mm_setcsr(changed);
        denied();
        assert(_mm_getcsr()==changed);
    }
    _mm_setcsr(initial);
    unsigned short down=control ^ 0x0400;
    __asm__ __volatile__("fldcw %0" : : "m"(down));
    denied();
    __asm__ __volatile__("fldcw %0" : : "m"(control));
    assert(!strict_env());
}

static uint64_t op(unsigned code, unsigned w, uint64_t a, uint64_t b, uint64_t c) {
    if (setjmp(machine.unwind)) assert(0);
    return rt_float(&machine,code,w,a,b,c,123,456);
}

static void arithmetic(unsigned w, uint64_t one, uint64_t a, uint64_t b, uint64_t fused) {
    uint64_t sign=UINT64_C(1)<<(w-1);
    uint64_t inf=w==32 ? 0x7f800000 : UINT64_C(0x7ff0000000000000);
    uint64_t nan=w==32 ? 0x7fc00000 : UINT64_C(0x7ff8000000000000);
    uint64_t payload=inf+13;
    assert(op(FP_NEG,w,payload,0,0)==(payload|sign));
    assert(op(FP_FINITE,w,inf,0,0)==0 && op(FP_FINITE,w,inf-1,0,0)==1);
    assert(op(FP_FINITE,w,payload,0,0)==0 && op(FP_FINITE,w,1,0,0)==1);
    assert(op(EQ,w,sign,0,0)==1 && op(LT,w,sign,0,0)==0);
    for (unsigned code=EQ; code<=GE; ++code) {
        assert(op(code,w,payload,payload,0)==(code==NE));
        assert(op(code,w,0,nan,0)==(code==NE));
    }
    assert(op(ADD,w,sign,sign,0)==sign);
    assert(op(MUL,w,sign,one,0)==sign);
    assert(op(DIV,w,one,sign,0)==(sign|inf));
    assert(op(DIV,w,0,0,0)==nan);
    assert(op(MUL,w,inf,0,0)==nan);
    assert(op(SUB,w,inf,inf,0)==nan);
    assert(op(ADD,w,payload|sign,one,0)==nan);
    assert(op(FP_FUSED,w,0,inf,one)==nan);
    assert(op(ADD,w,inf-1,inf-1,0)==inf);
    assert(op(MUL,w,1,one,0)==1);
    uint64_t two=op(ADD,w,one,one,0);
    assert(op(DIV,w,sign|1,two,0)==sign && op(DIV,w,3,two,0)==2);
    assert(op(SUB,w,op(MUL,w,a,b,0),one,0)==0);
    assert(op(FP_FUSED,w,a,b,sign|one)==fused);
}

static void convert(unsigned from, unsigned to, uint64_t a, uint64_t expected, int trap) {
    if (setjmp(machine.unwind)) {
        assert(trap);
        failure(trap);
    } else {
        uint64_t bits=rt_float_cast(&machine,from,to,a,123,456);
        assert(!trap && bits==expected);
    }
}

static void casts(void) {
    convert(F32,F32,0xff80000d,0xff80000d,0);
    convert(F32,F64,0xff80000d,0x7ff8000000000000,0);
    convert(F64,F32,0xfff000000000000d,0x7fc00000,0);
    convert(F32,F64,0x80000000,0x8000000000000000,0);
    convert(F32,F64,1,0x36a0000000000000,0);
    convert(F64,F32,0x3690000000000000,0,0);
    convert(F64,F32,0x36a8000000000000,2,0);
    convert(F64,F32,0x380fffffe0000000,0x00800000,0);
    convert(F64,F32,0x47effffff0000000,0x7f800000,0);
    convert(F64,F32,0x3ff0000010000000,0x3f800000,0);
    convert(F64,F32,0x3ff0000030000000,0x3f800002,0);
    convert(F64,I8,0xc0601c0000000000,128,0); /* -128.875 */
    convert(F32,I8,0x42ffc000,127,0);
    convert(F32,8,0xbf600000,0,0); /* -0.875 */
    convert(F32,8,0x437fe000,255,0);
    convert(F32,8,0xbf800000,0,CAST);
    convert(F64,64,0x43efffffffffffff,0xfffffffffffff800,0);
    convert(F64,64,0x43f0000000000000,0,CAST);
    convert(F64,I64,0x43e0000000000000,0,CAST);
    convert(F64,I64,0xc3e0000000000000,0x8000000000000000,0);
    convert(F64,I64,0xc3e0000000000001,0,CAST);
    convert(F64,I64,0x7ff0000000000000,0,CAST);
    convert(F32,64,0xff800001,0,CAST);
    convert(I64,F32,0x8000000000000000,0xdf000000,0);
    convert(64,F64,UINT64_MAX,0x43f0000000000000,0);
    /* Direct conversion avoids a binary64 double rounding at this tie. */
    convert(64,F32,0x8000008000000000,0x5f000000,0);
    convert(64,F32,0x8000008000000001,0x5f000001,0);
    convert(F64,FLOATING|16,1,0,FP_ENV);
    convert(SIGNED|65,F32,1,0,FP_ENV);
}
#endif

int main(void) {
#ifdef C100_EXPECT_FP_DENIAL
    denied();
    puts("Rejected incompatible floating-point build");
#else
    modes();
    arithmetic(32,0x3f800000,0x3f800400,0x3f7ff800,0xb2800000);
    arithmetic(64,0x3ff0000000000000,0x3ff0000002000000,0x3feffffffc000000,0xbc90000000000000);
    casts();
    puts("Strict hosted floating-point modes, arithmetic and casts passed");
#endif
    return 0;
}
