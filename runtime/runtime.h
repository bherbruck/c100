#ifndef C100_RUNTIME_H
#define C100_RUNTIME_H
#define C100_TARGET "x86_64-pc-linux-gnu"
#define C100_RUNTIME_ABI 4
#include <stdint.h>
#include <stddef.h>
#include <setjmp.h>

#include "codes.h"

typedef struct Block Block;
typedef struct Task Task;
typedef struct {
    jmp_buf unwind;
    Block *heap, *region, *frames;
    uint64_t bytes, fuel;
    unsigned depth;
    Task *root, *current, *head, *tail, *timers;
    Task *readers, *read_tail, *notified;
    /* Zero selects scripts, one borrows stdin. A negative value owns file
     * descriptor -1-input. A value >=3 owns that TCP descriptor. */
    int input, eof;
    uint64_t created, steps, now, last_task;
    unsigned last_fn;
    const uint8_t *script;
    uint64_t length, cursor, rng, ready, choice, cancellations;
    const char *transition;
    int trap;
    uint64_t start, end;
} Machine;

void rt_tick(Machine *, uint64_t, uint64_t);
void rt_clear(Machine *);
#if defined(__GNUC__) || defined(__clang__)
__attribute__((noreturn))
#endif
void rt_fail(Machine *, int, uint64_t start, uint64_t end);
uint64_t *rt_enter(Machine *, unsigned slots, uint64_t start, uint64_t end);
void rt_leave(Machine *);
uint64_t rt_alloc(Machine *, uint64_t *src, unsigned n, int arena, uint64_t start, uint64_t end);
void rt_free(Machine *, uint64_t ptr, uint64_t start, uint64_t end);
uint64_t rt_mark(Machine *);
void rt_release(Machine *, uint64_t);
uint64_t rt_number(Machine *, unsigned op, unsigned type, uint64_t a, uint64_t b,
                   uint64_t start, uint64_t end);
void rt_float_env(Machine *, uint64_t start, uint64_t end);
uint64_t rt_float_cast(Machine *, unsigned from, unsigned to, uint64_t a,
                       uint64_t start, uint64_t end);
#ifdef C100_INTERPRETER
int rt_float_supported(void);
uint64_t rt_float(Machine *, unsigned op, unsigned width, uint64_t a, uint64_t b,
                  uint64_t c, uint64_t start, uint64_t end);
#endif
uint64_t rt_cast(Machine *, unsigned from, unsigned to, uint64_t a, uint64_t start, uint64_t end);
#endif
