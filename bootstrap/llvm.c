#include "patch.h"
#include <inttypes.h>
#include <string.h>
#include "packed.h"

/* Reuse the largest function's analysis storage across the module.
 * The slot and instruction counts are bounded by FRAME_LIMIT. */
typedef struct {
    unsigned *home, *map, *address, *used, *end, *upper;
    bool *leader, *byte_index, *local;
    struct Range *ranges;
    bool classified;
} Promotion;

/* Value names are local to one function. All accesses use explicit offsets
   without inbounds, aliasing or signed overflow assumptions. */
typedef struct {
    FILE *out;
    unsigned id;
    bool core, async, patch, packed, shared;
    bool fp_local, fp_checked;
    const unsigned *map; /* one-based private offsets, zero stays in scratch */
    Promotion *work;
} Emitter;
#define line(...) fprintf(e->out, __VA_ARGS__)

static unsigned ptr(Emitter *e, unsigned offset) {
    unsigned id = ++e->id;
    unsigned private=e->map ? e->map[offset] : 0;
    line("  %%v%u = getelementptr i64, ptr %s, i64 %u\n",id,
         private ? "%hot" : "%frame",private ? private-1 : offset);
    return id;
}
static unsigned load(Emitter *e, unsigned slot) {
    unsigned p = ptr(e, slot), id = ++e->id;
    line("  %%v%u = load i64, ptr %%v%u\n", id, p);
    return id;
}
static unsigned resolve_entry(Emitter *e, unsigned index, unsigned address) {
    if (e->patch) {
        unsigned slots=++e->id;
        line("  %%v%u = load ptr, ptr @c100_live_slots\n",slots);
        line("  %%v%u = getelementptr ptr, ptr %%v%u, i64 %%v%u\n",address,slots,index);
    } else line("  %%v%u = getelementptr ptr, ptr @slots, i64 %%v%u\n",address,index);
    unsigned result=++e->id;
    line("  %%v%u = load ptr, ptr %%v%u\n",result,address);
    return result;
}

static void store(Emitter *e, unsigned d, unsigned id) {
    unsigned p = ptr(e, d);
    line("  store i64 %%v%u, ptr %%v%u\n", id, p);
}
typedef struct { char name[24]; } Pointer;

static Pointer reg_ptr(unsigned id) {
    Pointer p;
    snprintf(p.name,sizeof p.name,"%%v%u",id);
    return p;
}

static Pointer cell(Emitter *e, Pointer base, unsigned i) {
    if (!i) return base;
    unsigned id = ++e->id;
    line("  %%v%u = getelementptr i64, ptr %s, i64 %u\n",id,base.name,i);
    return reg_ptr(id);
}

static const char *move_helper(Emitter *e) {
    return e->core ? "c100_move" : "llvm.memmove.p0.p0.i64";
}

/* Packed captures use bytes, the other IR paths use whole cells. Five
 * cells cover the environment and both slices of transform_main. Snapshot
 * every source word before the first store, even for byte-shifted overlap.
 * Never promise alignment or disjointness, or read beyond a short capture. */
static void move_bytes(Emitter *e, Pointer dst, Pointer src, uint64_t bytes) {
    enum { MAX_CELLS=5 };
    if (!bytes) return;
    bool small = bytes==1 || bytes==2 || bytes==4;
    if (!e->core || (!small && (bytes%8 || bytes>8*MAX_CELLS))) {
        line("  call void @%s(ptr %s, ptr %s, i64 %" PRIu64 ", i1 false)\n",
             move_helper(e),dst.name,src.name,bytes);
        return;
    }
    unsigned count = small ? 1 : (unsigned)(bytes/8);
    unsigned bits = small ? (unsigned)bytes*8 : 64;
    unsigned values[MAX_CELLS];
    for (unsigned i=0; i<count; ++i) {
        Pointer at = cell(e,src,i);
        values[i] = ++e->id;
        line("  %%v%u = load i%u, ptr %s, align 1\n",values[i],bits,at.name);
    }
    for (unsigned i=0; i<count; ++i) {
        Pointer at = cell(e,dst,i);
        line("  store i%u %%v%u, ptr %s, align 1\n",bits,values[i],at.name);
    }
}

static void fail_if(Emitter *e, unsigned bad, unsigned code, InsRange sp) {
    line("  br i1 %%v%u, label %%fail%u, label %%ok%u\nfail%u:\n", bad, bad, bad, bad);
    line("  call void @rt_fail(ptr %%m, i32 %u, i64 %zu, i64 %zu)\n  unreachable\nok%u:\n",
         code, (size_t)sp.start, (size_t)sp.end, bad);
}
/* Mirror runtime/cast.h on the full source cell, even if its high bits
 * are noncanonical. Only negative magnitudes wrap at the source width.
 * No signed LLVM negation flags, including for the minimum i64. */
static void core_cast(Emitter *e, Ins x, unsigned a) {
    uint64_t to = UINT64_MAX >> (64 - (x.imm & 255));
    uint64_t positive = (x.imm & SIGNED) ? to/2 : to;
    unsigned bad = ++e->id;
    if (!(x.b & SIGNED)) {
        /* A passing unsigned source is already in the target encoding. */
        line("  %%v%u = icmp ugt i64 %%v%u, %" PRIu64 "\n", bad, a, positive);
        fail_if(e, bad, CAST, x.span);
        store(e, x.dst, a);
        return;
    }

    uint64_t from = UINT64_MAX >> (64 - (x.b & 255));
    uint64_t negative = (x.imm & SIGNED) ? positive+1 : 0;
    unsigned neg = ++e->id, inv = ++e->id, low = ++e->id;
    unsigned mag = ++e->id, limit = ++e->id;
    line("  %%v%u = icmp ugt i64 %%v%u, %" PRIu64 "\n", neg, a, from/2);
    line("  %%v%u = sub i64 0, %%v%u\n", inv, a);
    line("  %%v%u = and i64 %%v%u, %" PRIu64 "\n", low, inv, from);
    line("  %%v%u = select i1 %%v%u, i64 %%v%u, i64 %%v%u\n", mag, neg, low, a);
    line("  %%v%u = select i1 %%v%u, i64 %" PRIu64 ", i64 %" PRIu64 "\n",
         limit, neg, negative, positive);
    line("  %%v%u = icmp ugt i64 %%v%u, %%v%u\n", bad, mag, limit);
    fail_if(e, bad, CAST, x.span);
    unsigned minus = ++e->id, value = ++e->id, result = ++e->id;
    line("  %%v%u = sub i64 0, %%v%u\n", minus, mag);
    line("  %%v%u = select i1 %%v%u, i64 %%v%u, i64 %%v%u\n", value, neg, minus, mag);
    line("  %%v%u = and i64 %%v%u, %" PRIu64 "\n", result, value, to);
    store(e, x.dst, result);
}

static unsigned compare(Emitter *e, const char *op, unsigned bits, unsigned a, unsigned b) {
    unsigned z = ++e->id;
    line("  %%v%u = icmp %s i%u %%v%u, %%v%u\n", z, op, bits, a, b);
    return z;
}
static unsigned narrow(Emitter *e, unsigned slot, unsigned bits) {
    unsigned a = load(e, slot);
    if (bits == 64) return a;
    unsigned z = ++e->id;
    line("  %%v%u = trunc i64 %%v%u to i%u\n", z, a, bits);
    return z;
}

static void number(Emitter *e, Ins x) {
    unsigned op = x.imm >> 16, bits = x.imm & 255;
    char sign = (x.imm & SIGNED) ? 's' : 'u';
    unsigned a = narrow(e, x.a, bits), b = narrow(e, x.b, bits);
    unsigned z = ++e->id;
    if (op <= MUL) {
        const char *verb[] = {"add", "sub", "mul"};
        unsigned pair = ++e->id, bad = ++e->id;
        line("  %%v%u = call {i%u,i1} @llvm.%c%s.with.overflow.i%u(i%u %%v%u, i%u %%v%u)\n",
             pair, bits, sign, verb[op], bits, bits, a, bits, b);
        line("  %%v%u = extractvalue {i%u,i1} %%v%u, 1\n", bad, bits, pair);
        fail_if(e, bad, OVERFLOW, x.span);
        line("  %%v%u = extractvalue {i%u,i1} %%v%u, 0\n", z, bits, pair);
    } else if (op == DIV || op == REM) {
        unsigned zero = ++e->id;
        line("  %%v%u = icmp eq i%u %%v%u, 0\n", zero, bits, b);
        fail_if(e, zero, ZERO, x.span);
        if (sign == 's') {
            unsigned min = ++e->id, neg = ++e->id, bad = ++e->id;
            line("  %%v%u = icmp eq i%u %%v%u, %" PRIu64 "\n", min, bits, a, UINT64_C(1)<<(bits-1));
            line("  %%v%u = icmp eq i%u %%v%u, -1\n", neg, bits, b);
            line("  %%v%u = and i1 %%v%u, %%v%u\n", bad, min, neg);
            fail_if(e, bad, OVERFLOW, x.span);
        }
        line("  %%v%u = %c%s i%u %%v%u, %%v%u\n", z, sign, op==DIV?"div":"rem", bits, a, b);
    } else {
        static const char *const s[] = {"eq","ne","slt","sle","sgt","sge"};
        static const char *const u[] = {"eq","ne","ult","ule","ugt","uge"};
        if (op == NOT) line("  %%v%u = xor i1 %%v%u, true\n", z, a);
        else z = compare(e, (sign=='s' ? s : u)[op-EQ], bits, a, b);
        bits = 1;
    }
    if (bits != 64) {
        unsigned wide = ++e->id;
        line("  %%v%u = zext i%u %%v%u to i64\n", wide, bits, z);
        z = wide;
    }
    store(e, x.dst, z);
}

static unsigned floating_operand(Emitter *e, unsigned at, unsigned bits, const char *type) {
    unsigned a=narrow(e,at,bits), z=++e->id;
    line("  %%v%u = bitcast i%u %%v%u to %s\n",z,bits,a,type);
    return z;
}

/* Reuse only on paths dominated by an actual check in this invocation.
 * Joins consult a private bit, initialized false and invalidated by calls.
 * No speculative guard at entry: an empty loop or an earlier failure must
 * never observe the FP environment. Coroutine dispatch retains every check. */
static void floating_environment(Emitter *e, Ins x) {
    if (e->fp_checked) return;
    unsigned n=0;
    if (e->fp_local) {
        n=++e->id;
        line("  %%v%u = load i1, ptr %%fpReady\n"
             "  br i1 %%v%u, label %%fpPass%u, label %%fpProbe%u\nfpProbe%u:\n",n,n,n,n,n);
    }
    line("  call void @rt_float_env(ptr %%m, i64 %zu, i64 %zu)\n",(size_t)x.span.start,(size_t)x.span.end);
    if (e->fp_local) {
        line("  store i1 true, ptr %%fpReady\n  br label %%fpPass%u\nfpPass%u:\n",n,n);
        e->fp_checked=true;
    }
}

/* The largest unsigned input is smaller than 2^64, within the finite
 * range of both formats. Round once in the destination precision after
 * validating controls. No NaN packing or lossy intermediate is needed. */
static void integer_to_float(Emitter *e, Ins x) {
    unsigned src=x.b&255, dst=x.imm&255;
    const char *type=dst==32 ? "float" : "double";
    floating_environment(e,x);
    unsigned a=narrow(e,x.a,src), value=++e->id, raw=++e->id;
    line("  %%v%u = %citofp i%u %%v%u to %s\n",value,(x.b&SIGNED) ? 's' : 'u',src,a,type);
    line("  %%v%u = bitcast %s %%v%u to i%u\n",raw,type,value,dst);
    if (dst==32) {
        unsigned word=++e->id;
        line("  %%v%u = zext i32 %%v%u to i64\n",word,raw);
        raw=word;
    }
    store(e,x.dst,raw);
}

/* Keep source operands as words at frame boundaries, including NaN payloads.
 * No fast-math flags or implicit multiply/add contraction. */
static void floating(Emitter *e, Ins x) {
    unsigned op=(x.imm>>16)&65535, bits=x.imm&65535;
    const char *type=bits==32 ? "float" : "double";
    floating_environment(e,x);
    if (op==FP_NEG || op==FP_ABS || op==FP_FINITE) {
        uint64_t sign=UINT64_C(1)<<(bits-1);
        unsigned a=load(e,x.a), z=++e->id;
        line("  %%v%u = %s i64 %%v%u, %" PRIu64 "\n",z,op==FP_NEG ? "xor" : "and",
             a,op==FP_NEG ? sign : sign-1);
        if (op==FP_FINITE) {
            uint64_t infinity=bits==32 ? UINT32_C(0x7f800000) : UINT64_C(0x7ff0000000000000);
            unsigned cmp=++e->id;
            line("  %%v%u = icmp ult i64 %%v%u, %" PRIu64 "\n",cmp,z,infinity);
            z=++e->id;
            line("  %%v%u = zext i1 %%v%u to i64\n",z,cmp);
        }
        store(e,x.dst,z);
        return;
    }
    unsigned a=floating_operand(e,x.a,bits,type), b=floating_operand(e,x.b,bits,type);
    unsigned z=++e->id;
    if (op>=EQ && op<=GE) {
        static const char *const pred[]={"oeq","une","olt","ole","ogt","oge"};
        line("  %%v%u = fcmp %s %s %%v%u, %%v%u\n",z,pred[op-EQ],type,a,b);
        unsigned word=++e->id;
        line("  %%v%u = zext i1 %%v%u to i64\n",word,z);
        store(e,x.dst,word);
        return;
    }
    if (op==FP_FUSED) {
        unsigned c=floating_operand(e,x.imm>>32,bits,type);
        line("  %%v%u = call %s @llvm.fma.f%u(%s %%v%u, %s %%v%u, %s %%v%u)\n",
             z,type,bits,type,a,type,b,type,c);
    } else {
        static const char *const arithmetic[]={"fadd","fsub","fmul","fdiv"};
        line("  %%v%u = %s %s %%v%u, %%v%u\n",z,arithmetic[op],type,a,b);
    }
    unsigned nan=++e->id, raw=++e->id, normalized=++e->id;
    uint64_t canonical=bits==32 ? UINT32_C(0x7fc00000) : UINT64_C(0x7ff8000000000000);
    line("  %%v%u = fcmp uno %s %%v%u, %%v%u\n",nan,type,z,z);
    if (e->map && !e->packed) {
        /* Keep promoted recurrences in floating registers. The constant
         * bitcast is the same quiet encoding. Ordered values keep all
         * their bits and the branch weight never rules out NaNs. */
        line("  %%v%u = select i1 %%v%u, %s bitcast (i%u %" PRIu64 " to %s), %s %%v%u, "
             "!prof !{!\"branch_weights\", i32 1, i32 2000}\n",
             raw,nan,type,bits,canonical,type,type,z);
        line("  %%v%u = bitcast %s %%v%u to i%u\n",normalized,type,raw,bits);
    } else {
        line("  %%v%u = bitcast %s %%v%u to i%u\n",raw,type,z,bits);
        line("  %%v%u = select i1 %%v%u, i%u %" PRIu64 ", i%u %%v%u\n",
             normalized,nan,bits,canonical,bits,raw);
    }
    if (bits==32) {
        unsigned word=++e->id;
        line("  %%v%u = zext i32 %%v%u to i64\n",word,normalized);
        normalized=word;
    }
    store(e,x.dst,normalized);
}

static void instruction(Emitter *e, Ins x, unsigned pc) {
    unsigned a, b, d, z = ++e->id;
    size_t s = x.span.start, end = x.span.end;
    switch (x.op) {
    case K_CONST:
        d = ptr(e, x.dst);
        line("  store i64 %" PRIu64 ", ptr %%v%u\n", x.imm, d);
        break;
    case K_ADDR:
        a = ptr(e, x.a);
        line("  %%v%u = ptrtoint ptr %%v%u to i64\n", z, a);
        store(e, x.dst, z);
        break;
    case K_OFFSET:
        a = load(e, x.a);
        line("  %%v%u = add i64 %%v%u, %" PRIu64 "\n", z, a, x.imm*8);
        store(e, x.dst, z);
        break;
    case K_PACK: case K_UNPACK: {
        unsigned addr = load(e,x.a), local = ptr(e,x.dst);
        unsigned remote = ++e->id;
        line("  %%v%u = inttoptr i64 %%v%u to ptr\n",remote,addr);
        bool pack = x.op == K_PACK;
        line("  %%v%u = getelementptr i8, ptr %%v%u, i64 %u\n",z,pack?local:remote,x.b);
        move_bytes(e,reg_ptr(pack?z:local),reg_ptr(pack?remote:z),x.imm);
        break;
    }
    case K_COPY: case K_LOAD: case K_STORE:
        if (e->map && x.op==K_COPY && x.imm==2) {
            /* Packed descriptors may straddle the private/spilled boundary. */
            a=load(e,x.a);
            b=load(e,x.a+1);
            store(e,x.dst,a);
            store(e,x.dst+1,b);
            break;
        }
        if (x.op == K_LOAD) {
            b = load(e, x.a);
            a = ++e->id;
            line("  %%v%u = inttoptr i64 %%v%u to ptr\n", a, b);
        } else a = ptr(e, x.a);
        if (x.op == K_STORE) {
            b = load(e, x.dst);
            d = ++e->id;
            line("  %%v%u = inttoptr i64 %%v%u to ptr\n", d, b);
        } else d = ptr(e, x.dst);
        if (e->packed && x.op==K_LOAD && e->work->byte_index[x.a]) {
            unsigned byte=++e->id;
            line("  %%v%u = load i8, ptr %%v%u, align 1\n",byte,a);
            line("  %%v%u = zext i8 %%v%u to i64\n",z,byte);
            line("  store i64 %%v%u, ptr %%v%u\n",z,d);
        } else if (e->packed && x.op==K_STORE && e->work->byte_index[x.dst]) {
            unsigned value=++e->id;
            line("  %%v%u = load i64, ptr %%v%u\n",value,a);
            line("  %%v%u = trunc i64 %%v%u to i8\n",z,value);
            line("  store i8 %%v%u, ptr %%v%u, align 1\n",z,d);
        } else move_bytes(e,reg_ptr(d),reg_ptr(a),x.imm*8);
        break;
    case K_INDEX: case K_VIEW: {
        unsigned base = load(e, x.a), len = load(e, x.a+1), lo = load(e, x.b);
        if (x.op == K_VIEW) {
            unsigned hi = load(e, x.b+1);
            fail_if(e, compare(e, "ugt", 64, lo, hi), BOUNDS, x.span);
            fail_if(e, compare(e, "ugt", 64, hi, len), BOUNDS, x.span);
            unsigned size = ++e->id;
            line("  %%v%u = sub i64 %%v%u, %%v%u\n", size, hi, lo);
            store(e, x.dst+1, size);
        } else fail_if(e, compare(e, "uge", 64, lo, len), BOUNDS, x.span);
        unsigned off = ++e->id;
        line("  %%v%u = mul i64 %%v%u, %" PRIu64 "\n", off, lo, x.imm*(e->packed ? 1 : 8));
        line("  %%v%u = add i64 %%v%u, %%v%u\n", z, base, off);
        store(e, x.dst, z);
        break;
    }
    case K_OP: number(e, x); break;
    case K_FLOAT: floating(e,x); break;
    case K_FLOAT_CAST:
        if (!(x.b&FLOATING)) { integer_to_float(e,x); break; }
        a=load(e,x.a);
        line("  %%v%u = call i64 @rt_float_cast(ptr %%m, i32 %u, i32 %" PRIu64 ", i64 %%v%u, i64 %zu, i64 %zu)\n",
             z,x.b,x.imm,a,s,end);
        store(e,x.dst,z);
        break;
    case K_CAST:
        a = load(e, x.a);
        if (e->core) {
            core_cast(e, x, a);
            break;
        }
        line("  %%v%u = call i64 @rt_cast(ptr %%m, i32 %u, i32 %" PRIu64 ", i64 %%v%u, i64 %zu, i64 %zu)\n",
             z, x.b, x.imm, a, s, end);
        store(e, x.dst, z);
        break;
    case K_GUARD: case K_BRANCH:
        a = load(e, x.a);
        line("  %%v%u = icmp eq i64 %%v%u, %u\n", z, a, x.b);
        if (x.op == K_GUARD) fail_if(e, z, x.imm, x.span);
        else {
            line("  br i1 %%v%u, label %%i%" PRIu64 ", label %%i%u\n", z, x.imm, pc+1);
            return;
        }
        break;
    case K_JUMP:
        line("  br label %%i%" PRIu64 "\n", x.imm);
        return;
    case K_COLD:
        line("  call void @rt_cold(ptr %%m, i32 %u)\n  ret void\n",pc+1);
        return;
    case K_CANCEL:
        a = load(e,x.a);
        line("  call void @rt_cancel(ptr %%m, i64 %%v%u)\n",a);
        break;
    case K_CANCELLED: case K_NOW_TICKS:
        line("  %%v%u = call i64 @%s(ptr %%m)\n",z,
             x.op == K_CANCELLED ? "rt_cancelled" : "rt_now_ticks");
        store(e,x.dst,z);
        break;
    case K_READ_BYTE:
        d = ptr(e,x.dst);
        line("  call void @rt_read_byte(ptr %%m, i32 %u, ptr %%v%u, i64 %zu, i64 %zu)\n  ret void\n",
             pc+1,d,(size_t)x.span.start,(size_t)x.span.end);
        return;
    case K_PAUSE:
        a = load(e,x.a);
        line("  call void @rt_pause(ptr %%m, i32 %u, i64 %%v%u)\n  ret void\n",pc+1,a);
        return;
    case K_SPAWN:
        a = load(e,x.a);
        line("  %%v%u = call i64 @rt_spawn(ptr %%m, i64 %%v%u)\n",z,a);
        store(e,x.dst,z);
        break;
    case K_AWAIT:
        a = load(e,x.a);
        d = ptr(e,x.dst);
        line("  %%v%u = call i32 @rt_await(ptr %%m, i64 %%v%u, i32 %u, ptr %%v%u)\n",
             z,a,pc+1,d);
        line("  %%ready%u = icmp ne i32 %%v%u, 0\n"
             "  br i1 %%ready%u, label %%i%u, label %%pending%u\npending%u:\n  ret void\n",
             pc,z,pc,pc+1,pc,pc);
        return;
    case K_PARALLEL:
    case K_CALL:
        a = load(e, x.a);
        b = ptr(e, x.b);
        d = ptr(e, x.dst);
        a = resolve_entry(e,a,z);
        if (x.op==K_PARALLEL && x.imm==BATCH_PAIR) {
            unsigned slot=++e->id;
            line("  %%v%u = load i64, ptr %%v%u\n",slot,d);
            unsigned second=resolve_entry(e,slot,++e->id);
            line("  call void @%s(ptr %%m, ptr %%v%u, ptr %%v%u, ptr %%v%u, i64 %zu, i64 %zu)\n",
                 e->shared ? "rt_parallel_pair_serial" : "rt_parallel_pair",a,second,b,s,end);
        } else if (x.op==K_PARALLEL && x.imm==BATCH_TRY) {
            unsigned index=++e->id;
            line("  %%v%u = call i64 @%s(ptr %%m, ptr %%v%u, ptr %%v%u, i64 %zu, i64 %zu)\n"
                 "  store i64 %%v%u, ptr %%v%u\n",index,
                 e->shared ? "rt_parallel_try_serial" : "rt_parallel_try",a,b,s,end,index,d);
        } else if (x.op==K_PARALLEL)
            line("  call void @%s(ptr %%m, ptr %%v%u, ptr %%v%u, i64 %zu, i64 %zu)\n",
                 e->shared ? "rt_parallel_serial" : "rt_parallel",a,b,s,end);
        else line("  call void %%v%u(ptr %%m, ptr %%v%u, ptr %%v%u)\n", a, d, b);
        break;
    case K_RET:
        if (!x.imm) { line("  unreachable\n"); return; }
        a = ptr(e, x.a);
        move_bytes(e,(Pointer){"%out"},reg_ptr(a),x.imm*8);
        if (!e->async) line("  call void @rt_leave(ptr %%m)\n");
        line("  ret void\n");
        return;
    case K_ALLOC:
        a = ptr(e, x.a);
        line("  %%v%u = call i64 @rt_alloc(ptr %%m, ptr %%v%u, i32 %" PRIu64 ", i32 %u, i64 %zu, i64 %zu)\n",
             z, a, x.imm, x.b, s, end);
        store(e, x.dst, z);
        break;
    case K_FREE:
        a = load(e, x.a);
        line("  call void @rt_free(ptr %%m, i64 %%v%u, i64 %zu, i64 %zu)\n", a, s, end);
        break;
    case K_MARK:
        line("  %%v%u = call i64 @rt_mark(ptr %%m)\n", z);
        store(e, x.dst, z);
        break;
    case K_RELEASE:
        a = load(e, x.a);
        line("  call void @rt_release(ptr %%m, i64 %%v%u)\n", a);
        break;
    }
    if (e->fp_local && (x.op==K_CALL || x.op==K_PARALLEL || x.op==K_ALLOC ||
                        x.op==K_FREE || x.op==K_RELEASE)) {
        line("  store i1 false, ptr %%fpReady\n");
        e->fp_checked=false;
    }
    line("  br label %%i%u\n", pc+1);
}

/* Let LLVM promote a bounded leaf's private cells. A frame address may
 * only flow directly to a load/store in its own basic block. In particular
 * it cannot be copied, returned, indexed, live across a join or passed to
 * a callee. Scratch reservation, zero initialization and traps stay intact. */
enum { LEAF_CELLS=128, LEAF_OPS=512 };
typedef struct {
    unsigned *address; /* local cell + 1, zero for ordinary data */
    unsigned small[LEAF_CELLS], defined[LEAF_CELLS];
    bool leader[LEAF_OPS];
    bool recursive;
} Leaf;

static bool data_cells(const Leaf *leaf, unsigned at, uint64_t n, unsigned slots) {
    if (at>=slots || n>slots-at) return false;
    for (unsigned i=0; i<n; ++i) if (leaf->address[at+i]) return false;
    return true;
}

/* A named scalar self call has two argument cells, an empty environment
 * and an integer. Both the slot ID and the empty environment must be the
 * latest writes within this basic block. No other calls or stores. */
static bool direct_constant(const Function *f, unsigned after, unsigned first, uint64_t value) {
    return after>first && f->code[after-1].op==K_CONST && f->code[after-1].imm==value;
}

/* A hosted loop keeps inputs and call windows in the original runtime
 * allocation. Only scalar data cells with no escaping address can move to
 * a private home. The closed program bounds the width of every call result,
 * including indirect calls, which do not encode their result width in IR. */
typedef struct {
    unsigned map[LEAF_CELLS];
    bool scalar_calls;
} FloatFrame;

static bool classify_frame(Leaf *leaf, const Function *f, bool optimize, FloatFrame *fp) {
    if (f->slots>LEAF_CELLS || f->count>LEAF_OPS || !f->slots) return false;
    bool loop = false, numerical = false;
    if (fp) {
        if (f->result!=1 || f->input>f->slots) return false;
        for (unsigned i=0; i<f->slots; ++i) fp->map[i]=i>=f->input;
    }
    memset(leaf,0,sizeof *leaf);
    leaf->address=leaf->small;
    for (unsigned pc=0; pc<f->count; ++pc) {
        Ins x = f->code[pc];
        if (x.op==K_ADDR) {
            if (x.dst<f->input || leaf->address[x.dst]) return false;
            leaf->address[x.dst] = x.a+1;
            leaf->defined[x.dst] = pc;
            if (fp) fp->map[x.dst]=0; /* eliminated address token */
        } else if (x.op==K_BRANCH || x.op==K_JUMP) {
            if (x.imm<=pc) loop = true;
            leaf->leader[x.imm] = true;
            if (pc+1<f->count) leaf->leader[pc+1] = true;
        } else if (x.op==K_CALL) {
            if (fp) {
                if (!fp->scalar_calls || !x.imm || x.b>=f->slots || x.imm>f->slots-x.b)
                    return false;
                for (unsigned i=0; i<x.imm; ++i) fp->map[x.b+i]=0;
                fp->map[x.dst]=0;
            } else leaf->recursive = true;
        } else if (x.op==K_FLOAT || x.op==K_FLOAT_CAST) numerical=true;
    }
    if (fp && !numerical) return false;
    if (leaf->recursive) {
        Node *d = f->decl;
        if (!optimize || loop || f->slots>64 || f->count>128 || f->input!=2 || f->result!=1 ||
            !d || d->kind!=N_FUNC || (d->flags & F_ASYNC) || node_extra(d)->captures || d->effects ||
            !node_extra(d)->params || node_extra(d)->params->next || !node_extra(d)->params->type || node_extra(d)->params->type->kind!=TY_INT ||
            !d->type || !d->type->elem || d->type->elem->kind!=TY_INT) return false;
    } else if (!loop) return false;
    unsigned written[LEAF_CELLS] = {0};
    unsigned first = 0;
    for (unsigned pc=0; pc<f->count; ++pc) {
        if (leaf->leader[pc]) first = pc;
        Ins x = f->code[pc];
        uint64_t a=0, b=0, dst=0;
        switch (x.op) {
        case K_ADDR: case K_JUMP: continue;
        case K_CONST: dst=1; break;
        case K_COPY:
            if ((leaf->recursive || fp) && x.imm!=1) return false;
            dst=a=x.imm;
            break;
        case K_CALL:
            if (fp) { a=dst=1; b=x.imm; break; }
            if (x.imm!=2 || !direct_constant(f,written[x.a],first,f->id) ||
                !direct_constant(f,written[x.b],first,0)) return false;
            a=dst=1;
            b=2;
            break;
        case K_LOAD: case K_STORE: {
            unsigned at = x.op==K_LOAD ? x.a : x.dst;
            if (fp && (x.imm!=1 || !leaf->address[at])) return false;
            if (leaf->recursive && (x.op!=K_LOAD || !leaf->address[at] ||
                leaf->address[at]==1 || x.imm!=1)) return false;
            if (leaf->address[at]) {
                if (leaf->defined[at]<first || leaf->defined[at]>=pc ||
                    !data_cells(leaf,leaf->address[at]-1,x.imm,f->slots)) return false;
            }
            unsigned indirect = leaf->address[at] ? 0 : 1;
            a = x.op==K_LOAD ? indirect : x.imm;
            dst = x.op==K_LOAD ? x.imm : indirect;
            break;
        }
        case K_VIEW: case K_INDEX:
            if (leaf->recursive || fp) return false;
            a=2;
            b=dst=x.op==K_VIEW ? 2 : 1;
            break;
        case K_FLOAT:
            if (!fp || (((x.imm>>16)&65535)==FP_FUSED &&
                        !data_cells(leaf,x.imm>>32,1,f->slots))) return false;
            a=b=dst=1;
            break;
        case K_FLOAT_CAST:
            if (!fp) return false;
            a=dst=1;
            break;
        case K_OP: a=b=dst=1; break;
        case K_CAST: a=dst=1; break;
        case K_BRANCH: case K_GUARD: a=1; break;
        case K_RET: a=x.imm; break;
        default: return false;
        }
        if ((a && !data_cells(leaf,x.a,a,f->slots)) ||
            (b && !data_cells(leaf,x.b,b,f->slots)) ||
            (dst && !data_cells(leaf,x.dst,dst,f->slots))) return false;
        /* A constant must dominate each call in its own basic block.
         * No indirect writes or multi-cell destinations can intervene. */
        if (leaf->recursive) {
            if ((a && !x.a) || (b && !x.b) || (dst && !x.dst)) return false;
            if (dst) written[x.dst] = pc+1;
        }
    }
    return true;
}

static bool private_frame(Leaf *leaf, const Function *f, bool optimize) {
    return classify_frame(leaf,f,optimize,NULL);
}

static unsigned float_frame(Leaf *leaf, const Function *f, FloatFrame *fp) {
    if (!classify_frame(leaf,f,false,fp)) return 0;
    unsigned count=0;
    for (unsigned i=0; i<f->slots; ++i) if (fp->map[i]) fp->map[i]=++count;
    return count;
}

static bool private_leaf(Leaf *leaf, const Function *f) {
    return private_frame(leaf,f,false);
}

/* Only for reachable, checked packed functions. A local address is
 * a single-block token for K_LOAD/K_STORE. Byte addresses point into the
 * staged slices. Neither can escape into a call, a copy or a return.
 *
 * A temporary first written and last used in one basic block may share a
 * private cell with temporaries in OTHER blocks. All other values keep a
 * distinct home, including locals accessed through address tokens. A call
 * uses the original contiguous scratch ABI. Spill excess cells individually
 * to their original offsets, never enlarge the native frame for a big loop. */
enum { PERMANENT=FRAME_LIMIT+1, SCRATCH };
static void touch(unsigned *home, unsigned at, unsigned n, unsigned block, bool write) {
    for (unsigned i=at; i<at+n; ++i) {
        if (!home[i] && write) home[i]=block;
        else if (home[i]!=SCRATCH && home[i]!=block) home[i]=PERMANENT;
    }
}

static unsigned compact_frame(Leaf *leaf, const Function *f, Promotion *w) {
    unsigned *home=w->home, *map=w->map, *used=w->used;
    bool loop=false;
    w->classified=false;
    leaf->address=w->address;
    memset(home,0,f->slots*sizeof *home);
    memset(used,0,(f->count+1)*sizeof *used);
    memset(w->address,0,f->slots*sizeof *w->address);
    memset(w->leader,0,f->count*sizeof *w->leader);
    for (unsigned pc=0; pc<f->count; ++pc) {
        Ins x=f->code[pc];
        if (x.op==K_BRANCH || x.op==K_JUMP) {
            if (x.imm<=pc) loop=true;
            w->leader[x.imm]=true;
        }
        if ((x.op==K_BRANCH || x.op==K_JUMP || x.op==K_RET) && pc+1<f->count)
            w->leader[pc+1]=true;
    }
    for (unsigned i=0; i<f->input; ++i)
        home[i]=f->input<=LEAF_CELLS ? PERMANENT : SCRATCH;
    unsigned block=1;
    for (unsigned pc=0; pc<f->count; ++pc) {
        if (w->leader[pc]) block=pc+1;
        Ins x=f->code[pc];
        unsigned a=0,b=0,d=0;
        switch (x.op) {
        case K_ADDR:
            leaf->address[x.dst]=x.a+1;
            continue;
        case K_CONST: d=1; break;
        case K_COPY: a=d=(unsigned)x.imm; break;
        case K_VIEW: a=b=d=2; break;
        case K_INDEX: a=2; b=d=1; break;
        case K_OP: a=b=d=1; break;
        case K_CAST: a=d=1; break;
        case K_GUARD: case K_BRANCH: a=1; break;
        case K_JUMP: continue;
        case K_RET: a=(unsigned)x.imm; break;
        case K_CALL:
            a=1;
            /* Calls need contiguous scratch storage. In an acyclic
             * function all cells stay in scratch, so we can still use
             * first-write information for each argument. */
            if (loop) {
                for (unsigned j=0; j<x.imm; ++j) home[x.b+j]=SCRATCH;
            } else b=(unsigned)x.imm;
            home[x.dst]=SCRATCH; /* packed_signature guarantees one result cell */
            break;
        case K_LOAD: case K_STORE: {
            unsigned at=x.op==K_LOAD ? x.a : x.dst;
            if (leaf->address[at])
                touch(home,leaf->address[at]-1,(unsigned)x.imm,PERMANENT,false);
            else touch(home,at,1,block,false);
            if (x.op==K_LOAD) d=(unsigned)x.imm;
            else a=(unsigned)x.imm;
            break;
        }
        default: return 0;
        }
        touch(home,x.a,a,block,false);
        if (b) touch(home,x.b,b,block,false);
        touch(home,x.dst,d,block,true);
    }
    w->classified=true;
    if (!loop) {
        memset(map,0,f->slots*sizeof *map);
        return 0;
    }
    unsigned fixed=0, peak=0;
    for (unsigned i=0; i<f->slots; ++i)
        map[i]=home[i]==PERMANENT && fixed<LEAF_CELLS ? ++fixed : 0;
    for (unsigned i=0; i<f->slots; ++i) {
        if (!home[i] || home[i]>=PERMANENT) continue;
        unsigned n=++used[home[i]];
        if (fixed+n>LEAF_CELLS) continue;
        map[i]=fixed+n;
        if (n>peak) peak=n;
    }
    return fixed+peak;
}

/* In the packed profile no program value refers to the frame. Private
 * cells have a separate zeroed array. A spilled block-local temporary
 * has a dominating write in that block (touch marks every other first
 * access permanent). Unused cells and eliminated K_ADDR tokens are never
 * read. Clear the remaining scratch homes, including all contiguous
 * call results and any descriptor cells without a dominating write.
 * Bound the extra IR. On overflow retain the ordinary full zero fill. */
enum { CLEAR_LIMIT=16 };
static bool scratch_clears(const Function *f, const Promotion *w, unsigned *offsets, unsigned *count) {
    if (!w->classified) return false;
    /* Inputs are copied in full before the first instruction. */
    for (unsigned i=f->input; i<f->slots; ++i) {
        if (w->map[i] || w->home[i]<PERMANENT) continue;
        if (*count==CLEAR_LIMIT) return false;
        offsets[(*count)++]=i;
    }
    return true;
}

/* Keep the first ordinary runtime frame. Nested calls never expose their
 * cells or inspect the machine. Each consumes one logical frame on entry
 * and returns to the caller's original budget on normal exit. */
static void recursive_wrapper(Emitter *e, const Function *f) {
    line("  %%budget = call i64 @c100_recursive_budget(ptr %%m, i32 %u)\n"
         "  %%p = getelementptr i64, ptr %%args, i64 1\n"
         "  %%arg = load i64, ptr %%p\n"
         "  %%answer = call fastcc i64 @rec%u(ptr %%m, i64 %%arg, i64 %%budget)\n"
         "  store i64 %%answer, ptr %%out\n"
         "  call void @rt_leave(ptr %%m)\n  ret void\n}\n",f->slots,f->id);
}

static void recursive_call(Emitter *e, const Function *f, Ins x, unsigned pc, const char *target) {
    line("  br i1 %%empty, label %%exhausted, label %%call%u\ncall%u:\n",pc,pc);
    unsigned arg = load(e,x.b+1), result = ++e->id;
    line("  %%v%u = call fastcc i64 @%s%u(ptr %%m, i64 %%v%u, i64 %%next)\n",result,target,f->id,arg);
    store(e,x.dst,result);
    line("  br label %%i%u\n",pc+1);
}

static void local_instruction(Emitter *e, const Leaf *leaf, Ins x, unsigned pc) {
    if (x.op==K_ADDR) {
        line("  br label %%i%u\n",pc+1);
        return;
    }
    if (x.op==K_LOAD && leaf->address[x.a]) {
        x.a = leaf->address[x.a]-1;
        x.op = K_COPY;
    } else if (x.op==K_STORE && leaf->address[x.dst]) {
        x.dst = leaf->address[x.dst]-1;
        x.op = K_COPY;
    }
    instruction(e,x,pc);
}

static void zero_local(Emitter *e, const Function *f) {
    line("  %%frame = alloca [%u x i64], align 8\n",f->slots);
    line("  call void @llvm.memset.inline.p0.i64(ptr %%frame, i8 0, i64 %u, i1 false)\n",f->slots*8);
}

/* Every level executes the original instructions and tests its own
 * logical frame budget. Only the last clone calls back into @rec. */
static void recursive_body(Emitter *e, const Function *f, const Leaf *leaf,
                           unsigned level, unsigned limit) {
    static const char *const names[]={"rec","child","grandchild"};
    const char *target=names[level<limit ? level+1 : 0];
    e->id=0;
    line("define internal fastcc i64 @%s%u(ptr %%m, i64 %%arg, i64 %%budget) %s\"no-builtins\" {\n"
         "  %%left = trunc i64 %%budget to i32\n"
         "  %%empty = icmp eq i32 %%left, 0\n"
         "  %%next = sub i64 %%budget, 1\n",names[level],f->id,level?"alwaysinline ":"");
    zero_local(e,f);
    unsigned arg=ptr(e,1);
    line("  store i64 %%arg, ptr %%v%u\n  br label %%i0\n",arg);
    for (unsigned i=0; i<f->count; ++i) {
        line("i%u:\n",i);
        Ins x=f->code[i];
        if (x.op==K_CALL) recursive_call(e,f,x,i,target);
        else if (x.op==K_RET && x.imm) {
            unsigned result=load(e,x.a);
            line("  ret i64 %%v%u\n",result);
        } else local_instruction(e,leaf,x,i);
    }
    line("exhausted:\n  %%reason = lshr i64 %%budget, 32\n"
         "  %%trap = trunc i64 %%reason to i32\n"
         "  call void @rt_fail(ptr %%m, i32 %%trap, i64 %zu, i64 %zu)\n  unreachable\n}\n",
         (size_t)f->origin.start,(size_t)f->origin.end);
}

#include "reduction.h"

static void bridge(Emitter *e, Function *f) {
    unsigned count = f->input-1;
    for (unsigned i = 1; i <= count; i++) {
        line("  %%p%u = getelementptr i64, ptr %%args, i64 %u\n", i, i);
        line("  %%a%u = load i32, ptr %%p%u\n", i, i);
    }
    line("  %%value = call i32 @%s(", f->name);
    for (unsigned i = 1; i <= count; i++) line("%si32 %%a%u", i==1?"":", ", i);
    line(")\n  %%wide = zext i32 %%value to i64\n  store i64 %%wide, ptr %%out\n  ret void\n}\n");
    line("declare i32 @%s(", f->name);
    for (unsigned i = 1; i <= count; i++) line("%si32", i==1?"":", ");
    line(")\n");
}

/* An async slot always names the cold constructor. Its typed poll
 * function uses managed frame cells and resumes only at saved boundaries. */
static void coroutine(Emitter *e, Function *f) {
    line("  %%handle = call i64 @rt_create(ptr %%m, ptr @poll%u, i32 %u, ptr %%args, "
         "i32 %u, i32 %u, i32 %u, i64 %zu, i64 %zu)\n"
         "  store i64 %%handle, ptr %%out\n  ret void\n}\n",
         f->id,f->id,f->input,f->slots,f->result,
         e->patch ? f->id : (size_t)f->origin.start,e->patch ? 0 : (size_t)f->origin.end);
    line("define internal void @poll%u(ptr %%m, ptr %%out, ptr %%frame) {\n"
         "  %%resume = call i32 @rt_pc(ptr %%m)\n"
         "  switch i32 %%resume, label %%invalid [i32 0, label %%i0\n",f->id);
    for (unsigned i=0; i<f->count; ++i) {
        Op op = f->code[i].op;
        if (op == K_COLD || op == K_PAUSE || op == K_READ_BYTE || op == K_AWAIT)
            line("    i32 %u, label %%i%u\n",i+1,i+1);
    }
    line("  ]\ninvalid:\n  call void @rt_fail(ptr %%m, i32 %u, i64 0, i64 0)\n"
         "  unreachable\n",EXECUTOR);
}

static void release_promotion(Promotion *w) {
    free(w->home);
    free(w->map);
    free(w->address);
    free(w->used);
    free(w->end);
    free(w->upper);
    free(w->leader);
    free(w->byte_index);
    free(w->local);
    free(w->ranges);
}

static bool prepare_promotion(Promotion *w, const Program *p, const bool *reachable) {
    unsigned slots=0, ops=0;
    for (const Function *f=p->first; f; f=f->next) {
        if (!reachable[f->id]) continue;
        if (f->slots>slots) slots=f->slots;
        if (f->count>ops) ops=f->count;
    }
    w->home=calloc(slots,sizeof *w->home);
    w->map=calloc(slots,sizeof *w->map);
    w->address=calloc(slots,sizeof *w->address);
    w->used=calloc(ops+1,sizeof *w->used);
    w->end=calloc(ops,sizeof *w->end);
    w->upper=calloc(ops,sizeof *w->upper);
    w->leader=calloc(ops,sizeof *w->leader);
    w->byte_index=calloc(slots,sizeof *w->byte_index);
    w->local=calloc(slots,sizeof *w->local);
    w->ranges=calloc(slots,sizeof *w->ranges);
    return w->home && w->map && w->address && w->used && w->end &&
           w->upper && w->leader && w->byte_index && w->local && w->ranges;
}

/* A candidate must end at the first unconditional jump from its header.
 * The intervals are disjoint, so the total scan and reset cost is linear. */
static void promotion_blocks(Promotion *w, const Function *f) {
    memset(w->byte_index,0,f->slots*sizeof *w->byte_index);
    memset(w->end,0,f->count*sizeof *w->end);
    unsigned first=0;
    for (unsigned pc=0; pc<f->count; ++pc) {
        Ins x=f->code[pc];
        if (x.op==K_INDEX) w->byte_index[x.dst]=true;
        if (x.op==K_JUMP) {
            if (x.imm>=first && x.imm<pc) w->end[x.imm]=pc;
            first=pc+1;
        }
    }
}

static bool module(Program *p, FILE *out, bool host, bool shared, bool core, const bool *selected, const char *target, bool optimize) {
    Promotion work={0};
    bool *reachable = core && optimize && !selected ? packed_program(p) : NULL;
    bool packed = reachable && prepare_promotion(&work,p,reachable);
    bool hosted=optimize && !core && !host && !shared && !selected && !p->tasks;
    FloatFrame fp={.scalar_calls=true};
    if (hosted)
        for (Function *f=p->first; f; f=f->next)
            if (f->result>1) fp.scalar_calls=false;
    Emitter state = {.out=out,.core=core,.shared=shared,.patch=selected!=NULL,.packed=packed,.work=&work}, *e = &state;
    line("target triple = \"%s\"\n"
         "declare void @%s(ptr,ptr,i64,i1)\n"
         "declare ptr @rt_enter(ptr,i32,i64,i64)\ndeclare void @rt_leave(ptr)\n"
         "declare void @rt_fail(ptr,i32,i64,i64) noreturn\n"
         "declare i64 @rt_cast(ptr,i32,i32,i64,i64,i64)\n"
         "declare i64 @rt_alloc(ptr,ptr,i32,i32,i64,i64)\n"
         "declare void @rt_free(ptr,i64,i64,i64)\n"
         "declare i64 @rt_mark(ptr)\ndeclare void @rt_release(ptr,i64)\n",target,move_helper(e));
    if (!core && !host)
        line("declare void @rt_parallel(ptr,ptr,ptr,i64,i64)\n"
             "declare void @rt_parallel_serial(ptr,ptr,ptr,i64,i64)\n"
             "declare void @rt_parallel_pair(ptr,ptr,ptr,ptr,i64,i64)\n"
             "declare void @rt_parallel_pair_serial(ptr,ptr,ptr,ptr,i64,i64)\n"
             "declare i64 @rt_parallel_try(ptr,ptr,ptr,i64,i64)\n"
             "declare i64 @rt_parallel_try_serial(ptr,ptr,ptr,i64,i64)\n"
             "declare void @rt_float_env(ptr,i64,i64)\n"
             "declare i64 @rt_float_cast(ptr,i32,i32,i64,i64,i64)\n"
             "declare float @llvm.fma.f32(float,float,float)\n"
             "declare double @llvm.fma.f64(double,double,double)\n");
    if (packed) line("declare i32 @llvm.vector.reduce.add.v16i32(<16 x i32>)\n"
                     "declare hidden ptr @c100_reserve(ptr,i32,i64,i64)\n");
    if (core || hosted) line("declare void @llvm.memset.inline.p0.i64(ptr, i8, i64, i1)\n");
    if (core) line("declare i64 @c100_recursive_budget(ptr, i32)\n");
    if (p->tasks)
        line("declare i64 @rt_create(ptr,ptr,i32,ptr,i32,i32,i32,i64,i64)\n"
             "declare void @rt_cancel(ptr,i64)\ndeclare i64 @rt_cancelled(ptr)\ndeclare i64 @rt_now_ticks(ptr)\n"
             "declare void @rt_script(ptr,ptr,i64)\ndeclare void @rt_stdin(ptr)\ndeclare void @rt_read_byte(ptr,i32,ptr,i64,i64)\n"
             "declare i32 @rt_pc(ptr)\ndeclare void @rt_cold(ptr,i32)\n"
             "declare void @rt_pause(ptr,i32,i64)\ndeclare i64 @rt_spawn(ptr,i64)\n"
             "declare i32 @rt_await(ptr,i64,i32,ptr)\ndeclare void @rt_drive(ptr,i64,ptr)\n");
    if (p->file_input || p->tcp_input)
        line("declare i32 @rt_input_%s(ptr,ptr)\n",p->tcp_input ? "tcp" : "file");
    if (shared) line("declare void @rt_tick(ptr,i64,i64)\n");
    const char *ops[] = {"sadd","ssub","smul","uadd","usub","umul"};
    for (unsigned i = 0; i < 6; ++i)
        for (unsigned w = 8; w <= 64; w *= 2)
            line("declare {i%u,i1} @llvm.%s.with.overflow.i%u(i%u,i%u)\n", w, ops[i], w, w, w);
    if (selected) {
        /* Each image has a distinct cell. The loader binds all retained
         * images to the new table only after it has resolved every entry. */
        line("@c100_live_slots = protected global ptr null\n");
    } else {
        line("@slots = private constant [%u x ptr] [ptr null", p->count+1);
        /* Retain the checked IDs, including holes. No code outside the
         * closed graph is emitted with the packed runtime. */
        for (Function *f = p->first; f; f = f->next) {
            if (packed && !reachable[f->id]) line(", ptr null");
            else line(", ptr @f%u", f->id);
        }
        line("]\n");
    }
    for (Function *f = p->first; f; f = f->next) {
        if (selected && !selected[f->id]) continue;
        if (packed && !reachable[f->id]) {
            line("; f%u omitted: unreachable from transform_main\n",f->id);
            continue;
        }
        e->id = 0;
        if (packed) promotion_blocks(&work,f);
        /* Clang's -ffreestanding applies to C, not prebuilt IR. Prevent
         * loop/store idioms from introducing external libc calls. */
        line("define %svoid @f%u(ptr %%m, ptr %%out, ptr %%args)%s {\n",
             shared?"":"internal ", f->id, core?" \"no-builtins\"":"");
        if (f->decl->flags & F_C_IMPORT) {
            /* The C translation unit converts private frame words into
             * real target ABI values. Trap only after C has returned. */
            line("  %%status = call i32 @c100_shim_%s(ptr %%out, ptr %%args)\n"
                 "  %%ok = icmp eq i32 %%status, 0\n"
                 "  br i1 %%ok, label %%done, label %%failed\n"
                 "failed:\n  call void @rt_fail(ptr %%m, i32 %%status, i64 %zu, i64 %zu)\n"
                 "  unreachable\ndone:\n  ret void\n}\n"
                 "declare i32 @c100_shim_%s(ptr,ptr)\n",
                 f->name,(size_t)f->origin.start,(size_t)f->origin.end,f->name);
            continue;
        }
        if (host && f->name && !strncmp(f->name, "io_", 3)) {
            bridge(e, f);
            continue;
        }
        e->async = (f->decl->flags & F_ASYNC) != 0;
        Leaf leaf;
        bool local = core && !e->async &&
            (optimize ? private_frame(&leaf,f,true) : private_leaf(&leaf,f));
        unsigned hot=packed && core && !local ? compact_frame(&leaf,f,&work) : 0;
        if (hosted) hot=float_frame(&leaf,f,&fp);
        e->map=hot ? (hosted ? fp.map : work.map) : NULL;
        if (core) {
            bool loop=false,call=false;
            for (unsigned i=0; i<f->count; ++i) {
                Ins x=f->code[i];
                loop|=(x.op==K_BRANCH || x.op==K_JUMP) && x.imm<=i;
                call|=x.op==K_CALL;
            }
            line("  ; frame=%s cells=%u ops=%u loop=%u call=%u private=%u whole=%s compact=%s\n",
                 local ? (leaf.recursive ? "recursive" : "leaf") : hot ? "compact" : "scratch",
                 f->slots,f->count,(unsigned)loop,(unsigned)call,local ? f->slots : hot,
                 local ? "accepted" : f->slots>LEAF_CELLS ? "cells" : f->count>LEAF_OPS ? "ops" :
                 loop && call ? "loop-call" : !loop && !call ? "acyclic" : "unsupported",
                 local ? "unneeded" : hot ? "accepted" : !optimize ? "disabled" :
                 !packed ? "outside-packed-profile" : !loop ? "acyclic" : "no-candidates");
        }
        bool *fp_targets=NULL;
        if (!core && !e->async) {
            for (unsigned i=0; i<f->count; ++i) {
                Ins x=f->code[i];
                if (x.op!=K_FLOAT && !(x.op==K_FLOAT_CAST && !(x.b&FLOATING))) continue;
                /* Fall back to independent guards if this optional pass
                 * cannot afford a byte per instruction. */
                fp_targets=calloc(f->count,sizeof *fp_targets);
                break;
            }
        }
        e->fp_checked=false;
        e->fp_local=fp_targets!=NULL;
        if (fp_targets) {
            for (unsigned i=0; i<f->count; ++i) {
                Ins x=f->code[i];
                if ((x.op==K_BRANCH || x.op==K_JUMP) && x.imm<f->count)
                    fp_targets[x.imm]=true;
            }
            line("  %%fpReady = alloca i1\n  store i1 false, ptr %%fpReady\n");
        }
        if (e->async) coroutine(e,f);
        else {
            unsigned offsets[CLEAR_LIMIT], clears=0;
            bool sparse=core && packed && (local || scratch_clears(f,&work,offsets,&clears));
            line("  %s = call ptr @%s(ptr %%m, i32 %u, i64 %zu, i64 %zu)\n",
                 local ? "%reserved" : "%frame", sparse ? "c100_reserve" : "rt_enter",
                 f->slots, selected ? f->id : (size_t)f->origin.start, selected ? 0 : (size_t)f->origin.end);
            if (sparse) {
                line("  ; scratch-clear=%u\n",clears);
                for (unsigned j=0; j<clears; ++j) {
                    unsigned cell=ptr(e,offsets[j]);
                    line("  store i64 0, ptr %%v%u\n",cell);
                }
            }
            if (local && leaf.recursive) {
                unsigned calls=0;
                for (unsigned i=0; i<f->count; ++i) calls+=f->code[i].op==K_CALL;
                /* The one-level policy admits at most 48*(1+3) IR
                 * instructions after expansion. Two binary levels cost
                 * 1+2+4 copies. Keep them inside the same ceiling. */
                unsigned levels=0;
                if (f->count<=48 && calls<=3) levels=1;
                if (calls==2 && f->count<=48*4/7) levels=2;
                recursive_wrapper(e,f);
                for (unsigned level=0; level<=levels; ++level)
                    recursive_body(e,f,&leaf,level,levels);
                continue;
            }
            if (local) zero_local(e,f);
            if (hot) {
                line("  %%hot = alloca [%u x i64], align 8\n",hot);
                line("  call void @llvm.memset.inline.p0.i64(ptr %%hot, i8 0, i64 %u, i1 false)\n",hot*8);
            }
            Pointer dest=hot && e->map[0] ? (Pointer){"%hot"} : (Pointer){"%frame"};
            move_bytes(e,dest,(Pointer){"%args"},(uint64_t)f->input*8);
            line("  br label %%i0\n");
        }
        unsigned backedge=0;
        for (unsigned i = 0; i < f->count; ++i) {
            line("i%u:\n", i);
            /* A live trap carries (slot, one-based instruction), with zero
             * reserved for function entry. patch_resolve maps the location to
             * the current source even if this machine code predates edits. */
            Ins x = f->code[i];
            if (fp_targets && fp_targets[i]) e->fp_checked=false;
            if (selected) x.span = (InsRange){f->id,i+1};
            if (shared)
                line("  call void @rt_tick(ptr %%m, i64 %zu, i64 %zu)\n",
                     (size_t)x.span.start, (size_t)x.span.end);
            if ((local || hot) && packed) {
                if (backedge && i==backedge) {
                    line("  br label %%slow%" PRIu64 "\n",x.imm);
                    backedge=0;
                    continue;
                }
                if (!backedge && work.end[i]) backedge=version_reduction(e,&leaf,f,i);
            }
            if (local || hot) local_instruction(e,&leaf,x,i);
            else instruction(e, x, i);
        }
        free(fp_targets);
        line("}\n");
    }
    release_promotion(&work);
    free(reachable);
    if (selected) return false;
    /* Project tests report every result bit separately from traps and tool
     * failures. Preserve unsigned output for u32 task entries. */
    if (p->print_result && p->entry)
        line("@result_fmt = private constant [4 x i8] c\"%%%c\\0A\\00\"\n"
             "declare i32 @printf(ptr, ...)\ndeclare i32 @fflush(ptr)\n",
             p->entry->decl->type->elem->is_signed ? 'd' : 'u');
    if (core) {
        line("define hidden void @c100_core_entry(ptr %%m, ptr %%out, ptr %%args) \"no-builtins\" {\n"
             "  call void @f%u(ptr %%m, ptr %%out, ptr %%args)\n  ret void\n}\n", p->entry->id);
    } else if (p->entry && (p->entry->decl->flags & F_ASYNC)) {
        if (p->script_length) {
            line("@script = private constant [%zu x i8] c\"",p->script_length);
            for (size_t i=0; i<p->script_length; ++i) line("\\%02X",p->script[i]);
            line("\"\n");
        }
        line("define void @c100_entry(ptr %%m, ptr %%out, ptr %%unused) {\n");
        if (p->use_stdin) line("  call void @rt_stdin(ptr %%m)\n");
        else if (p->file_input || p->tcp_input) {
            line("  %%path = load ptr, ptr %%unused\n"
                 "  %%status = call i32 @rt_input_%s(ptr %%m, ptr %%path)\n"
                 "  %%ok = icmp eq i32 %%status, 0\n"
                 "  br i1 %%ok, label %%start, label %%failed\n"
                 "failed:\n  store i64 2, ptr %%out\n  ret void\nstart:\n",p->tcp_input ? "tcp" : "file");
        }
        else if (p->script_length)
            line("  call void @rt_script(ptr %%m, ptr @script, i64 %zu)\n",p->script_length);
        line("  %%env = alloca i64\n  store i64 0, ptr %%env\n"
             "  %%cold = alloca i64\n  call void @f%u(ptr %%m, ptr %%cold, ptr %%env)\n"
             "  %%handle = load i64, ptr %%cold\n  call void @rt_drive(ptr %%m, i64 %%handle, ptr %%out)\n",
             p->entry->id);
    } else if (p->entry) {
        line("define void @c100_entry(ptr %%m, ptr %%out, ptr %%unused) {\n"
             "  %%env = alloca i64\n  store i64 0, ptr %%env\n"
             "  call void @f%u(ptr %%m, ptr %%out, ptr %%env)\n", p->entry->id);
    }
    if (!core && p->entry) {
        if (p->print_result)
            line("  %%full = load i64, ptr %%out\n"
                 "  %%result = trunc i64 %%full to i32\n"
                 "  %%printed = call i32 (ptr, ...) @printf(ptr @result_fmt, i32 %%result)\n"
                 "  %%flushed = call i32 @fflush(ptr null)\n"
                 "  %%bad = icmp slt i32 %%printed, 0\n"
                 "  %%err = icmp ne i32 %%flushed, 0\n"
                 "  %%failed = or i1 %%bad, %%err\n"
                 "  %%status = select i1 %%failed, i64 2, i64 0\n"
                 "  store i64 %%status, ptr %%out\n");
        line("  ret void\n}\n");
    }
    return packed;
}

static const char *triple(const char *target) {
    return target && !strcmp(target,C100_AARCH64) ? "aarch64-unknown-linux-gnu" : C100_TARGET;
}

void emit_llvm(Program *p, FILE *out, bool host, bool shared, bool core, const char *target) {
    module(p,out,host,shared,core,NULL,triple(target),false);
}

bool emit_optimized(Program *p, FILE *out, bool core, const char *target) {
    return module(p,out,false,false,core,NULL,triple(target),true);
}

void emit_selected(Program *p, FILE *out, const bool *selected) {
    module(p,out,false,true,false,selected,C100_TARGET,false);
}
