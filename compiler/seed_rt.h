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

#ifdef C100_ASYNC
#include <string.h>
#include "task.h"
/* One single-threaded executor per native program. A cold constructor can
 * be called before a poll, so it also needs access to the active machine. */
static Machine *c100_machine;
#endif

#ifdef C100_MAP
#include <string.h>
#include "map.h"
static _Thread_local Machine *c100_worker;
/* A private serial replay runs a worker on the dispatcher's thread.
 * Preserve its enclosing call depth on normal and trapping exits. */
static _Thread_local unsigned depth, c100_prior_depth;
#endif

#ifdef C100_EXPORTS
#include <setjmp.h>
static _Thread_local jmp_buf c100_return;
static _Thread_local int c100_status;
static _Thread_local unsigned c100_fuel;
#endif

static inline void trap(int code, int start, int end) {
#ifdef C100_EXPORTS
    c100_status = code;
    longjmp(c100_return, 1);
#endif
#ifdef C100_MAP
    if (c100_worker) {
        Machine *m = c100_worker;
        c100_worker = NULL;
        depth = c100_prior_depth;
        rt_fail(m, code, start, end);
    }
#endif
#ifdef C100_ASYNC
    if (c100_machine) rt_fail(c100_machine, code, start, end);
#endif
    fprintf(stderr, "T%04d at [%d,%d)\n", code, start, end);
    exit(101);
}

#ifdef C100_IMPORTS
#include <string.h>
/* Caller-local view storage for one synchronous adapter call. The
 * checked C100 wrapper only passes a cell width and a real ABI type. */
typedef struct {
    size_t cells, used;
    void *buffers[32];
    int start, end;
} c100_views;

static inline void c100_release_views(c100_views *views) {
    while (views->used) free(views->buffers[--views->used]);
}

static inline void *c100_stage_view(c100_views *views, size_t n, size_t width, size_t size) {
    if (views->used < 32 && width && n <= (1048576 - views->cells) / width) {
        void *copy = calloc(n ? n : 1, size);
        if (copy) {
            views->buffers[views->used++] = copy;
            views->cells += n * width;
            return copy;
        }
    }
    c100_release_views(views);
    trap(7, views->start, views->end);
    return NULL;
}

#endif

#if defined(C100_IMPORTS) || defined(C100_EXPORTS)
#include <string.h>
/* Source and target may represent floating words by different C types.
 * The seed always emits one transfer per field, excluding padding. */
#define C100_COPY(a,b) do { \
    _Static_assert(sizeof(a) == sizeof(b), "C ABI value width"); \
    memcpy(&(a), &(b), sizeof(a)); \
} while (0)
#endif

#ifdef C100_ASYNC
typedef uint64_t task;

/* Task handles and result and frame words have the same representation
 * as the shared interpreter/LLVM scheduler. Store both lengths just
 * before the frame so every spill and continuation checks its actual
 * allocation. The constructor reserves one extra cell in its argument
 * array. Even a zero-argument task has one cell for the lengths. */
static inline task c100_create(Poll poll, unsigned frame, unsigned result,
                               int start, int end, uint64_t *args, unsigned count) {
    if (!c100_machine || count > frame || frame > 8192 || result > 8192)
        trap(EXECUTOR, start, end);
    if (count) memmove(args + 1, args, (size_t)count * sizeof *args);
    args[0] = ((uint64_t)result << 32) | frame;
    return rt_create(c100_machine, poll, 0, args, count + 1, frame + 1, result, start, end);
}

static inline uint64_t *c100_slot(uint64_t *cells, size_t words, size_t off, size_t n) {
    if (off > words || n > words - off) trap(EXECUTOR, 0, 0);
    return cells + off;
}

#define C100_FITS(x,n) \
    ((void)sizeof(char[(n) > 0 && sizeof(x) <= (size_t)(n) * sizeof(uint64_t) ? 1 : -1]))
#define C100_ARGS(args,n) \
    ((void)sizeof(char[(n) <= 8192 && sizeof(args) == ((size_t)(n)+1)*sizeof(uint64_t) ? 1 : -1]))
#define CREATE(fn,w,r,s,e,args,n) \
    (C100_ARGS(args,n), \
     c100_create(fn, w, r, s, e, args, n))
#define POLL(fn) static void fn(Machine *c100_env, uint64_t *out, uint64_t *c100_raw)
#define FRAME(words,result) \
    const size_t c100_words = (words); C100_ARGS(cells,words); (void)c100_words
#define PFRAME(limit,result) \
    uint64_t *cells = c100_raw + 1; const size_t c100_words = (uint32_t)c100_raw[0]; \
    enum { c100_result = (result) }; \
    if (c100_words > (limit) || (c100_raw[0] >> 32) != c100_result) trap(EXECUTOR, 0, 0)

/* Copy object representations. No cast from a uint64_t slot to a pointer
 * to a generated C struct, narrow integer or array is needed. */
#define C100_SLOT(off,n) c100_slot(cells, c100_words, off, n)
#define SAVE(off,x,n) (C100_FITS(x,n), (void)memcpy(C100_SLOT(off,n), &(x), sizeof(x)))
#define LOAD(off,x,n) (C100_FITS(x,n), (void)memcpy(&(x), C100_SLOT(off,n), sizeof(x)))
#define RESULT(x,n) (C100_FITS(x,n), (void)sizeof(char[(n) <= c100_result ? 1 : -1]), \
                     (void)memcpy(out, &(x), sizeof(x)))
#define PC() rt_pc(c100_env)
#define COLD() rt_cold(c100_env, 1)
#define PAUSE(resume,ticks) rt_pause(c100_env, resume, ticks)
#define SPAWN(handle) rt_spawn(c100_env, handle)
#define CANCEL(handle) rt_cancel(c100_env, handle)
#define CANCELLED() rt_cancelled(c100_env)
#define NOW_TICKS() rt_now_ticks(c100_env)
#define READ(resume,off,s,e) rt_read_byte(c100_env, resume, C100_SLOT(off,2), s, e)
#define WAIT(handle,resume,off,n) rt_await(c100_env, handle, resume, C100_SLOT(off,n))

/* Only an explicit file or TCP reader consumes argv[1]. The runtime owns argv
 * validation, unwinding, frame reclamation and the program exit code. */
#define INPUT(kind,...) \
    static const unsigned char c100_script[] = { __VA_ARGS__ }; \
    enum { c100_input = (kind) }; \
    typedef char c100_script_size[(kind) < 0 || sizeof c100_script == (size_t)(kind)+1 ? 1 : -1];
#ifdef C100_TEST_RESULT
static inline void c100_task_result(uint64_t *value, int is_signed) {
    int printed = is_signed ? printf("%d\n", (int32_t)*value) : printf("%u\n", (uint32_t)*value);
    *value = printed < 0 || fflush(stdout) ? 2 : 0;
}
#else
#define c100_task_result(value,is_signed) ((void)0)
#endif
#define ASYNC_ENTRY(fn,is_signed) \
    void c100_entry(Machine *m, uint64_t *value, uint64_t *arg) { \
        c100_machine = m; \
        if (c100_input == -3) { \
            if (rt_input_tcp(m, (const char *)(uintptr_t)*arg)) { *value = 2; return; } \
        } else if (c100_input == -2) { \
            if (rt_input_file(m, (const char *)(uintptr_t)*arg)) { *value = 2; return; } \
        } else if (c100_input == -1) rt_stdin(m); \
        else rt_script(m, c100_script, sizeof c100_script - 1); \
        rt_drive(m, fn(), value); \
        c100_task_result(value, is_signed); \
    }
#endif

/* Compute the size at the typed call site. malloc supplies suitable
 * alignment for every object type used by the seed. */
static inline void *box(size_t bytes, int start, int end) {
    void *ptr = malloc(bytes);
    if (!ptr) trap(7, start, end);
    return ptr;
}

/* Use the C type of the payload at allocation, load and store. A shared
 * loan points to const storage. Qualifying the pointer typedef itself
 * makes the binding immutable without changing its referent. */
#define C100_SCALAR(key, type)                                        \
    typedef type *op##key;                                            \
    typedef const type *sp##key;                                      \
    static inline op##key box##key(type value, int start, int end) {   \
        op##key ptr = box(sizeof *ptr, start, end);                   \
        *ptr = value;                                                 \
        return ptr;                                                   \
    }

C100_SCALAR(i8, int8_t)
C100_SCALAR(u8, uint8_t)
C100_SCALAR(i16, int16_t)
C100_SCALAR(u16, uint16_t)
C100_SCALAR(i32, int)
C100_SCALAR(u32, uint32_t)
C100_SCALAR(i64, int64_t)
C100_SCALAR(u64, uint64_t)
C100_SCALAR(b, _Bool)
#undef C100_SCALAR

#ifdef C100_STRICT
#include "strict.h"

/* Floating slots carry unsigned object representations. Perform each
 * operation through the same checked primitive as the interpreter. */
static inline uint64_t fp(int width, int op, uint64_t a, uint64_t z, uint64_t extra,
                          int start, int end) {
    unsigned code;
    switch (op) {
    case 0: code = FP_NEG; break;
    case 1: code = FP_FINITE; break;
    case 2: code = FP_FUSED; break;
    case 3: code = FP_ABS; break;
    case '+': code = ADD; break;
    case '-': code = SUB; break;
    case '*': code = MUL; break;
    case '/': code = DIV; break;
    case '<': code = LT; break;
    case '>': code = GT; break;
    case '<'*1000+'=': code = LE; break;
    case '>'*1000+'=': code = GE; break;
    case '='*1000+'=': code = EQ; break;
    case '!'*1000+'=': code = NE; break;
    default: abort();
    }
    uint64_t value = 0;
    int err = strict_float(code, width, a, z, extra, &value);
    if (err) trap(err, start, end);
    return value;
}

/* Float widths add 100. Integer widths follow the regular cast helpers. */
static inline unsigned fp_type(int kind) {
    if (kind == 132) return FLOATING | 32;
    if (kind == 164) return FLOATING | 64;
    return kind < 0 ? SIGNED | (unsigned)-kind : (unsigned)kind;
}

static inline uint64_t fc(int from, int to, uint64_t a, int start, int end) {
    uint64_t value = 0;
    int err = strict_cast(fp_type(from), fp_type(to), a, &value);
    if (err) trap(err, start, end);
    return value;
}

/* Convert two's-complement payloads without an out-of-range signed cast. */
static inline int64_t fs(int from, int to, uint64_t a, int start, int end) {
    uint64_t raw = fc(from, to, a, start, end);
    uint64_t sign = UINT64_C(1) << (-to - 1);
    int64_t lo = (int64_t)(raw & (sign - 1));
    return (raw & sign) ? lo - (int64_t)(sign - 1) - 1 : lo;
}
#endif

/* Generated functions push once and pop before every normal return. */
#ifndef C100_MAP
#ifdef C100_EXPORTS
static _Thread_local unsigned depth;
#else
static unsigned depth;
#endif
#endif
#ifdef C100_MAP
/* map.c invokes every thunk under its own worker Machine's setjmp.
 * A worker trap never targets the parent's stack or task scheduler. */
#define C100_MAP_JOB(id,fn,A,B) \
    void c100_job_##id(Machine *m, uint64_t *result, uint64_t *args) { \
        _Static_assert(sizeof(A)<=8 && sizeof(B)<=8, "map scalar"); \
        c100_prior_depth = depth; depth = m->depth; c100_worker = m; \
        A x; memcpy(&x, &args[1], sizeof x); \
        B y = fn(x); *result = 0; memcpy(result, &y, sizeof y); \
        c100_worker = NULL; depth = c100_prior_depth; \
    }

/* The generated Option has its own native C layout. Marshal only the
 * tag and the initialized Some payload into the runtime's two cells. */
#define C100_TRY_JOB(id,fn,A,B,O) \
    void c100_job_##id(Machine *m, uint64_t *result, uint64_t *args) { \
        _Static_assert(sizeof(A)<=8 && sizeof(B)<=8, "map scalar"); \
        c100_prior_depth = depth; depth = m->depth; c100_worker = m; \
        A x; memcpy(&x, &args[1], sizeof x); \
        O y = fn(x); result[0] = y.ok; result[1] = 0; \
        _Static_assert(sizeof y.p.v == sizeof(B), "map payload"); \
        if (y.ok) memcpy(&result[1], &y.p.v, sizeof y.p.v); \
        c100_worker = NULL; depth = c100_prior_depth; \
    }

/* Keep the caller's Machine and both staging arrays outside the
 * setjmp frame. No C100 output is touched until the join succeeds. */
static inline uint64_t c100_invoke_map(Machine *m, MapJob job, MapJob second, const uint64_t *args,
                                       int start, int end, int cancellable) {
    if (setjmp(m->unwind)) return 0;
    if (cancellable) return rt_parallel_try(m, job, args, start, end);
    if (second) rt_parallel_pair(m, job, second, args, start, end);
    else rt_parallel(m, job, args, start, end);
    return args[1];
}

static inline uint64_t c100_run_map(MapJob job, MapJob second, uint64_t *cells, size_t count, size_t workers,
                                    int start, int end, int cancellable) {
    Machine m = {0};
    m.depth = depth;
    uint64_t args[5] = {(uintptr_t)cells, count, (uintptr_t)(cells + count), count, workers};
    uint64_t stop = c100_invoke_map(&m, job, second, args, start, end, cancellable);
    rt_clear(&m);
    if (m.trap) {
        free(cells);
        trap(m.trap, (int)m.start, (int)m.end);
    }
    return stop;
}

static inline uint64_t *c100_map_cells(const void *input, size_t a, size_t size_a,
                                       void *output, size_t b, size_t size_b, size_t width,
                                       int start, int end) {
    if (a != b || a > C100_MAP_MAX_JOBS || !width || width > C100_MAP_MAX_WORKERS)
        trap(BOUNDS, start, end);
#ifdef C100_ASYNC
    if (c100_machine && rt_pending_pair(c100_machine)) trap(ALLOCATION, start, end);
#endif
    if (!a) return NULL;
    uintptr_t x = (uintptr_t)input, y = (uintptr_t)output;
    if (!x || !y || x > UINTPTR_MAX - a*size_a || y > UINTPTR_MAX - b*size_b ||
        (x < y + b*size_b && y < x + a*size_a)) trap(BOUNDS, start, end);
    uint64_t *cells = calloc(2*a, sizeof *cells);
    if (!cells) trap(ALLOCATION, start, end);
    return cells;
}

/* The compiler has evaluated each argument once into a temporary. A
 * cancelled call discards even a complete prefix of successful jobs. */
#define C100_MAP_BATCH(id,second,in,out,T,w,s,e,cancel) \
    extern void c100_job_##id(Machine *, uint64_t *, uint64_t *); \
    uint64_t c100_stop = (in).n; \
    uint64_t *cells = c100_map_cells((in).d,(in).n,sizeof *(in).d, \
                                     (out).d,(out).n,sizeof *(out).d,w,s,e); \
    if (cells) { \
        for (size_t i=0; i<(in).n; ++i) { \
            uint64_t v = 0; memcpy(&v, &(in).d[i], sizeof *(in).d); cells[i]=v; \
        } \
        c100_stop = c100_run_map(c100_job_##id, second, cells, (in).n, w, s, e, cancel); \
        if (c100_stop == (in).n) { \
            for (size_t i=0; i<(out).n; ++i) { \
                T v; memcpy(&v, &cells[(in).n+i], sizeof v); (out).d[i]=v; \
            } \
        } \
        free(cells); \
    }
#define C100_MAP_CALL(id,in,out,T,w,s,e) do { \
    C100_MAP_BATCH(id,NULL,in,out,T,w,s,e,0) \
} while (0)
#define C100_PAIR_CALL(id,alt,in,out,T,w,s,e) do { \
    extern void c100_job_##alt(Machine *, uint64_t *, uint64_t *); \
    C100_MAP_BATCH(id,c100_job_##alt,in,out,T,w,s,e,0) \
} while (0)
#define C100_TRY_CALL(id,in,out,T,w,s,end,dest) do { \
    C100_MAP_BATCH(id,NULL,in,out,T,w,s,end,1) \
    (dest).ok = c100_stop == (in).n; \
    if ((dest).ok) (dest).p.v = c100_stop; \
    else (dest).p.e = c100_stop; \
} while (0)
#endif
#ifdef C100_EXPORTS
/* Each wrapper owns a transaction and private copies of borrowed views.
 * Only successful calls publish changes. A trapped call never returns into
 * a C100 frame, including when invoked concurrently by foreign threads. */
typedef struct { uintptr_t lo, hi; int write; } c100_range;
typedef struct {
    c100_range ranges[65];
    void *buffers[64];
    size_t count, used, total;
} c100_tx;

static inline int c100_finish(c100_tx *tx, int status) {
    while (tx->used) free(tx->buffers[--tx->used]);
    return status;
}

static inline int c100_claim(c100_tx *tx, const void *p, size_t n, size_t size,
                             size_t align, size_t width, int write) {
    if (width && n > (1048576 - tx->total) / width) return -3;
    tx->total += n*width;
    if (!n) return 0;
    uintptr_t lo = (uintptr_t)p;
    if (!lo || lo%align || n > (UINTPTR_MAX-lo)/size) return width ? -3 : -1;
    uintptr_t hi = lo+n*size;
    for (size_t i = 0; i < tx->count; ++i) {
        const c100_range *r = &tx->ranges[i];
        if ((write || r->write) && lo < r->hi && r->lo < hi) return -4;
    }
    if (tx->count >= 65) return -3;
    tx->ranges[tx->count++] = (c100_range){lo,hi,write};
    return 0;
}
#define C100_CLAIM(ptr,n,type,width,write) do { \
    int status = c100_claim(&tx,ptr,n,sizeof(type),_Alignof(type),width,write); \
    if (status) return status; \
} while (0)
#define C100_STAGE(ptr,n) do { \
    if (tx.used >= 64) return c100_finish(&tx,-3); \
    (ptr) = calloc((n) ? (n) : 1, sizeof *(ptr)); \
    if (!(ptr)) return c100_finish(&tx,-2); \
    tx.buffers[tx.used++] = (ptr); \
} while (0)

/* The generated body cannot call external code. Only one boundary can
 * be active per thread. All transaction fields are fixed before setjmp,
 * only heap contents and thread-local trap state change during a call. */
#define C100_READY() do { \
    depth = 0; c100_fuel = 10000000; \
    if (setjmp(c100_return)) return c100_finish(&tx,c100_status); \
} while (0)
static inline void c100_tick(void) {
    if (!c100_fuel) trap(10,0,0);
    --c100_fuel;
}
#endif

static inline void p(int start, int end) {
    if (++depth > 512) trap(11, start, end);
#ifdef C100_EXPORTS
    c100_tick();
#endif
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
