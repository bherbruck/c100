#include "runtime.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <inttypes.h>
#include <unistd.h>

struct Block {
    Block *next, *prev;
    size_t bytes;
    uint64_t data[];
};

void rt_fail(Machine *m, int trap, uint64_t start, uint64_t end) {
    m->trap = trap;
    m->start = start;
    m->end = end;
    longjmp(m->unwind, 1);
}

#ifdef C100_SHARED
void rt_tick(Machine *m, uint64_t s, uint64_t e) {
    if (!m->fuel--) rt_fail(m, FUEL, s, e);
}
#endif

static uint64_t *reserve(Machine *m, Block **list, unsigned n, uint64_t s, uint64_t e) {
    if (n > FRAME_LIMIT) rt_fail(m, ALLOCATION, s, e);
    size_t bytes = sizeof(Block) + sizeof(uint64_t) * n;
    if (m->bytes + bytes > 128u * 1024 * 1024) rt_fail(m, ALLOCATION, s, e);
    Block *p = calloc(1, bytes);
    if (!p) rt_fail(m, ALLOCATION, s, e);
    m->bytes += bytes;
    p->bytes = bytes;
    p->next = *list;
    if (*list) (*list)->prev = p;
    *list = p;
    return p->data;
}

static void release(Machine *m, Block **list, Block *p) {
    m->bytes -= p->bytes;
    if (p->prev) p->prev->next = p->next;
    else *list = p->next;
    if (p->next) p->next->prev = p->prev;
    free(p);
}

void rt_clear(Machine *m) {
    PairWait *pending = rt_pending_pair(m);
    m->root = NULL;
    if (pending) pending->retire(pending);
    if (m->input<0 || m->input>=3) {
        close(m->input<0 ? -1-m->input : m->input);
        m->input = 0;
    }
    while (m->heap) release(m, &m->heap, m->heap);
    while (m->region) release(m, &m->region, m->region);
    while (m->frames) release(m, &m->frames, m->frames);
}

uint64_t *rt_enter(Machine *m, unsigned n, uint64_t s, uint64_t e) {
    if (++m->depth > 512) rt_fail(m, STACK, s, e);
    return reserve(m, &m->frames, n, s, e);
}
void rt_leave(Machine *m) {
    release(m, &m->frames, m->frames);
    m->depth--;
}

uint64_t rt_alloc(Machine *m, uint64_t *src, unsigned n, int arena, uint64_t s, uint64_t e) {
    uint64_t *p = reserve(m, arena ? &m->region : &m->heap, n, s, e);
    if (src) memcpy(p, src, sizeof(*p) * n);
    return (uintptr_t)p;
}
void rt_free(Machine *m, uint64_t ptr, uint64_t s, uint64_t e) {
    if (!ptr) rt_fail(m, ALLOCATION, s, e);
    Block *p = (Block *)(uintptr_t)(ptr - offsetof(Block, data));
    release(m, &m->heap, p);
}
uint64_t rt_mark(Machine *m) { return (uintptr_t)m->region; }
void rt_release(Machine *m, uint64_t mark) {
    while ((uintptr_t)m->region != mark) release(m, &m->region, m->region);
}

#ifdef C100_SHARED
#include "map.h"
/* A live generation uses the same synchronous execution budget, source
 * spans and slot table as its caller. No worker survives a reload. */
static uint64_t serial_batch(Machine *m, MapJob job, MapJob second, const uint64_t *args,
                             uint64_t s, uint64_t e, int cancellable) {
    if (!job || !map_arguments(args)) rt_fail(m,BOUNDS,s,e);
    if (rt_pending_pair(m)) rt_fail(m,ALLOCATION,s,e);
    uint64_t count=args[1];
    if (!count) return 0;
    const uint64_t *src=(const uint64_t *)(uintptr_t)args[0];
    uint64_t *dest=(uint64_t *)(uintptr_t)args[2];
    uint64_t *temp=(uint64_t *)(uintptr_t)rt_alloc(m,NULL,(unsigned)count,0,s,e);
    uint64_t i=0;
    for (;i<count;++i) {
        uint64_t in[]={0,src[i]}, option[2]={0};
        (i==1 && second ? second : job)(m,cancellable ? option : temp+i,in);
        if (cancellable) {
            if (!option[0]) break;
            temp[i]=option[1];
        }
    }
    if (i==count) memcpy(dest,temp,count*sizeof *temp);
    rt_free(m,(uintptr_t)temp,s,e);
    return i;
}

void rt_parallel_serial(Machine *m, MapJob job, const uint64_t *args, uint64_t s, uint64_t e) {
    serial_batch(m,job,NULL,args,s,e,0);
}

void rt_parallel_pair_serial(Machine *m, MapJob first, MapJob second,
                             const uint64_t *args, uint64_t s, uint64_t e) {
    if (!second || args[1]!=2 || args[4]!=2) rt_fail(m,BOUNDS,s,e);
    serial_batch(m,first,second,args,s,e,0);
}

uint64_t rt_parallel_try_serial(Machine *m, MapJob job, const uint64_t *args, uint64_t s, uint64_t e) {
    return serial_batch(m,job,NULL,args,s,e,1);
}
#endif

#include "strict.h"

void rt_float_env(Machine *m, uint64_t s, uint64_t e) {
    int error=strict_env();
    if (error) rt_fail(m,error,s,e);
}

uint64_t rt_float_cast(Machine *m, unsigned from, unsigned to, uint64_t a,
                       uint64_t s, uint64_t e) {
    uint64_t bits;
    int error=strict_cast(from,to,a,&bits);
    if (error) rt_fail(m,error,s,e);
    return bits;
}

#ifdef C100_INTERPRETER
int rt_float_supported(void) {
    return strict_env()==0;
}

uint64_t rt_float(Machine *m, unsigned op, unsigned width, uint64_t a, uint64_t b,
                  uint64_t c, uint64_t s, uint64_t e) {
    uint64_t bits;
    int error=strict_float(op,width,a,b,c,&bits);
    if (error) rt_fail(m,error,s,e);
    return bits;
}
#endif

#include "cast.h"

uint64_t rt_number(Machine *m, unsigned op, unsigned t, uint64_t a, uint64_t b,
                   uint64_t s, uint64_t e) {
    uint64_t bits = mask(t);
    int na = negative(t, a), nb = negative(t, b);
    int lt = na != nb ? na : a < b;
    uint64_t x = na ? -a & bits : a, y = nb ? -b & bits : b;
    switch (op) {
    case EQ: return a == b;
    case NE: return a != b;
    case LT: return lt;
    case LE: return lt || a == b;
    case GT: return !lt && a != b;
    case GE: return !lt;
    case NOT: return !a;
    case ADD: case SUB: {
        uint64_t z = (op == ADD ? a + b : a - b) & bits;
        int bad = t & SIGNED
            ? (na == (nb ^ (op == SUB))) && negative(t, z) != na
            : (op == ADD ? b > bits - a : a < b);
        if (bad) rt_fail(m, OVERFLOW, s, e);
        return z;
    }
    case MUL:
        if (x && y > limit(t, na != nb) / x) rt_fail(m, OVERFLOW, s, e);
        return (a * b) & bits;
    case DIV: case REM:
        if (!b) rt_fail(m, ZERO, s, e);
        if (na && x == bits/2 + 1 && b == bits) rt_fail(m, OVERFLOW, s, e);
        if (op == REM) return (na ? -(x % y) : x % y) & bits;
        return (na != nb ? -(x / y) : x / y) & bits;
    default: abort();
    }
}

#ifndef C100_INTERPRETER
extern void c100_entry(Machine *, uint64_t *, uint64_t *);
#ifdef C100_HOST
extern void c100_host_init(int, char **);
#endif
#ifndef C100_SHARED
int main(int argc, char **argv) {
#ifdef C100_HOST
    c100_host_init(argc, argv);
#else
    (void)argc; (void)argv;
#endif
    Machine *m = calloc(1, sizeof(*m));
    if (!m) return 2;
    uint64_t value = 0;
    if (setjmp(m->unwind)) {
        fprintf(stderr, "T%04d at [%" PRIu64 ",%" PRIu64 ")\n", m->trap, m->start, m->end);
        value = 101;
    } else {
        /* Only an explicit file or TCP reader consumes this launch argument. */
        uint64_t argument = argc==2 ? (uintptr_t)argv[1] : 0;
        c100_entry(m, &value, &argument);
    }
    rt_clear(m);
    free(m);
    return (int)(value & 255);
}
#endif
#endif
