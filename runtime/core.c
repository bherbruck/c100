/* Freestanding x86-64 runtime. No process startup, heap, filesystem or
 * global mutable state. All invocations have a private stack of frames. */
#include "core.h"
#include "codes.h"

typedef struct {
    uint64_t *data;
    size_t capacity, used;
    unsigned depth;
    void *continuation[5];
    volatile int *failure;
} Machine;

extern void c100_core_entry(Machine *, uint64_t *, const uint64_t *);

__attribute__((noreturn))
void rt_fail(Machine *m, int trap, uint64_t start, uint64_t end) {
    (void)start;
    (void)end;
    *m->failure = trap;
    __builtin_longjmp(m->continuation,1);
}

uint64_t *rt_enter(Machine *m, unsigned n, uint64_t start, uint64_t end) {
    if (++m->depth > 512) rt_fail(m,STACK,start,end);
    if (n > FRAME_LIMIT || n >= m->capacity - m->used) rt_fail(m,ALLOCATION,start,end);
    uint64_t *frame = m->data + m->used;
    for (unsigned i=0; i<n; ++i) frame[i]=0;
    frame[n] = m->used;
    m->used += (size_t)n+1;
    return frame;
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

int c100_run(uint64_t *scratch, size_t cells, const uint8_t *input, size_t count, int32_t *result) {
    if (!scratch || !result || (!input && count) || count > cells ||
        cells > SIZE_MAX/sizeof(*scratch)) return ALLOCATION;
    volatile int failure = 0;
    Machine m;
    m.data=scratch;
    m.capacity=cells;
    m.used=count;
    m.depth=0;
    m.failure=&failure;
    if (__builtin_setjmp(m.continuation)) return failure;
    for (size_t i=0; i<count; ++i) scratch[i]=input[i];
    uint64_t args[] = {0,(uintptr_t)scratch,count};
    uint64_t out=0;
    c100_core_entry(&m,&out,args);
    *result = (int32_t)out;
    return 0;
}
