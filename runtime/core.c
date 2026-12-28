/* Freestanding LP64 runtime. No process startup, heap, filesystem or
 * global mutable state. All invocations have a private stack of frames. */
#include "core.h"
#include "codes.h"

typedef struct {
    uint64_t *data;
    size_t capacity, used;
    unsigned depth;
#if defined(__aarch64__)
    void *saved_stack;
#else
    void *continuation[5];
    volatile int *failure;
#endif
} Machine;

extern void c100_core_entry(Machine *, uint64_t *, const uint64_t *);

#if defined(__aarch64__)
/* Clang's setjmp builtins do not support AArch64. Keep a single AAPCS64
 * entry frame around the generated synchronous call. A trap returns via
 * the same epilogue, discarding intervening frames. No libc, process-wide
 * jump buffer, unwinder or knowledge of Machine field offsets is needed.
 * The compiler calls these only on ordinary Linux LP64 (no signed LR). */
extern int c100_invoke(Machine *, uint64_t *, const uint64_t *, void **);
extern void c100_escape(void *, int) __attribute__((noreturn));
__asm__(
    ".text\n"
    ".p2align 2\n"
    ".hidden c100_invoke\n"
    ".type c100_invoke,%function\n"
    "c100_invoke:\n"
    "  stp x29,x30,[sp,#-160]!\n"
    "  stp x19,x20,[sp,#16]\n"
    "  stp x21,x22,[sp,#32]\n"
    "  stp x23,x24,[sp,#48]\n"
    "  stp x25,x26,[sp,#64]\n"
    "  stp x27,x28,[sp,#80]\n"
    "  stp d8,d9,[sp,#96]\n"
    "  stp d10,d11,[sp,#112]\n"
    "  stp d12,d13,[sp,#128]\n"
    "  stp d14,d15,[sp,#144]\n"
    "  mov x29,sp\n"
    "  str x29,[x3]\n"
    "  bl c100_core_entry\n"
    "  mov w0,wzr\n"
    ".Lc100_restore:\n"
    "  ldp d14,d15,[sp,#144]\n"
    "  ldp d12,d13,[sp,#128]\n"
    "  ldp d10,d11,[sp,#112]\n"
    "  ldp d8,d9,[sp,#96]\n"
    "  ldp x27,x28,[sp,#80]\n"
    "  ldp x25,x26,[sp,#64]\n"
    "  ldp x23,x24,[sp,#48]\n"
    "  ldp x21,x22,[sp,#32]\n"
    "  ldp x19,x20,[sp,#16]\n"
    "  ldp x29,x30,[sp],#160\n"
    "  ret\n"
    ".size c100_invoke,.-c100_invoke\n"
    ".hidden c100_escape\n"
    ".type c100_escape,%function\n"
    "c100_escape:\n"
    "  mov sp,x0\n"
    "  mov w0,w1\n"
    "  b .Lc100_restore\n"
    ".size c100_escape,.-c100_escape\n");
#endif

__attribute__((noreturn))
void rt_fail(Machine *m, int trap, uint64_t start, uint64_t end) {
    (void)start;
    (void)end;
#if defined(__aarch64__)
    c100_escape(m->saved_stack,trap);
#else
    *m->failure = trap;
    __builtin_longjmp(m->continuation,1);
#endif
}

enum { MAX_DEPTH = 512 };

/* The caller may omit the zero fill only for an independently initialized
 * frame. Charge the identical depth, logical cells and link in both paths. */
static inline uint64_t *reserve_frame(Machine *m, unsigned n, uint64_t start, uint64_t end) {
    if (++m->depth > MAX_DEPTH) rt_fail(m,STACK,start,end);
    if (n > FRAME_LIMIT || n >= m->capacity - m->used) rt_fail(m,ALLOCATION,start,end);
    uint64_t *frame = m->data + m->used;
    frame[n] = m->used;
    m->used += (size_t)n+1;
    return frame;
}

uint64_t *rt_enter(Machine *m, unsigned n, uint64_t start, uint64_t end) {
    uint64_t *frame=reserve_frame(m,n,start,end);
    for (unsigned i=0; i<n; ++i) frame[i]=0;
    return frame;
}

#ifdef C100_CORE_PACKED
__attribute__((visibility("hidden")))
uint64_t *c100_reserve(Machine *m, unsigned n, uint64_t start, uint64_t end) {
    return reserve_frame(m,n,start,end);
}
#endif

/* A private self-recursive kernel has already entered its first frame.
 * Each further call needs the same number of cells, including the link.
 * Depth fails first on a tie, exactly as in rt_enter. */
__attribute__((visibility("hidden")))
uint64_t c100_recursive_budget(Machine *m, unsigned slots) {
    size_t cells = (m->capacity - m->used) / ((size_t)slots + 1);
    unsigned depth = MAX_DEPTH - m->depth;
    if (cells < depth) return ((uint64_t)ALLOCATION << 32) | cells;
    return ((uint64_t)STACK << 32) | depth;
}

void rt_leave(Machine *m) {
    m->used = m->data[m->used-1];
    --m->depth;
}

void c100_move(void *dst, const void *src, uint64_t n, _Bool unused) {
    (void)unused;
    unsigned char *to = dst;
    const unsigned char *from = src;
    if ((uintptr_t)to < (uintptr_t)from)
        for (uint64_t i=0; i<n; ++i) to[i] = from[i];
    else while (n) { --n; to[n] = from[n]; }
}

#include "cast.h"

#if defined(C100_CORE_TRANSFORM)
#ifdef C100_CORE_PACKED
/* valid_buffers has established disjointness before these byte transfers.
 * Scope the promise to each staging copy. C100 moves can still overlap.
 * The loop also permits a null byte pointer for an empty slice. */
static inline void transfer(uint8_t *restrict to, const uint8_t *restrict from, size_t n) {
    for (size_t i=0; i<n; ++i) to[i]=from[i];
}
#endif

/* Validate the four caller ranges without forming out-of-bounds pointers.
 * The embedder is responsible for the backing storage and permissions. */
static int valid_buffers(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count,
                         uint8_t *output, size_t capacity, int32_t *result) {
    if (!scratch || !result || (uintptr_t)scratch % sizeof(*scratch) ||
        (uintptr_t)result % sizeof(*result) || cells > PTRDIFF_MAX/sizeof(*scratch) ||
        count >= cells || capacity >= cells-count) return 0;
    // The scratch and result ranges are always nonempty. Check their
    // unsigned endpoints before comparing ranges. Empty byte slices
    // require no address, alignment, overlap or end check.
    uintptr_t s=(uintptr_t)scratch, r=(uintptr_t)result;
    uintptr_t s_end=s+cells*sizeof(*scratch), r_end=r+sizeof(*result);
    if (s_end<s || r_end<r || (s<r_end && r<s_end)) return 0;
    uintptr_t i=(uintptr_t)input, o=(uintptr_t)output;
    uintptr_t i_end=i+count, o_end=o+capacity;
    if (count && (!i || i_end<i || (i<s_end && s<i_end) || (i<r_end && r<i_end))) return 0;
    if (capacity && (!o || o_end<o || (o<s_end && s<o_end) || (o<r_end && r<o_end) ||
                     (count && o<i_end && i<o_end))) return 0;
    return 1;
}

int c100_transform(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count,
                   uint8_t *output, size_t capacity, int32_t *result) {
    if (!valid_buffers(scratch,cells,input,count,output,capacity,result)) return ALLOCATION;
#else
int c100_run(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count, int32_t *result) {
    if (!scratch || !result || (!input && count) || count > cells ||
        cells > SIZE_MAX/sizeof(*scratch)) return ALLOCATION;
#endif
    Machine m;
    m.data=scratch;
    m.capacity=cells;
    m.used=count;
    m.depth=0;
#if !defined(__aarch64__)
    volatile int failure = 0;
    m.failure=&failure;
    if (__builtin_setjmp(m.continuation)) return failure;
#endif
    /* Compact staging changes the element stride only. Keep the same
     * scratch reservation, rollback boundary and output initialization. */
#if defined(C100_CORE_PACKED) && defined(C100_CORE_TRANSFORM)
    uint8_t *staged=(uint8_t *)scratch;
    uint8_t *dest=staged+count;
    transfer(staged,input,count);
    transfer(dest,output,capacity);
#else
    for (size_t i=0; i<count; ++i) scratch[i]=input[i];
#if defined(C100_CORE_TRANSFORM)
    uint64_t *dest=scratch+count;
    for (size_t i=0; i<capacity; ++i) dest[i]=output[i];
#endif
#endif
#if defined(C100_CORE_TRANSFORM)
    m.used += capacity;
    uint64_t args[] = {0,(uintptr_t)scratch,count,(uintptr_t)dest,capacity};
#else
    uint64_t args[] = {0,(uintptr_t)scratch,count};
#endif
    uint64_t out=0;
#if defined(__aarch64__)
    int trap = c100_invoke(&m,&out,args,&m.saved_stack);
    if (trap) return trap;
#else
    c100_core_entry(&m,&out,args);
#endif
#if defined(C100_CORE_TRANSFORM)
#ifdef C100_CORE_PACKED
    transfer(output,dest,capacity);
#else
    for (size_t i=0; i<capacity; ++i) output[i]=(uint8_t)dest[i];
#endif
#endif
    *result = (int32_t)out;
    return 0;
}
