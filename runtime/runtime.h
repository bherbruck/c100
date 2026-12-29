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

/* A private nonblocking join has no pointer into the caller's frame.
 * The worker adapter returns two copied cells or one ordered trap. */
typedef void (*MapJob)(Machine *, uint64_t *result, uint64_t *args);
typedef struct {
    uint64_t cells[2], start, end;
    int trap;
} PairOutcome;
typedef struct PairWait {
    Task *owner;
    int fd, ready;
    uint64_t start, end, ticket;
    PairOutcome (*retire)(struct PairWait *);
} PairWait;
typedef PairWait *(*PairFactory)(unsigned, MapJob, MapJob, uint64_t, uint64_t, int replay);

typedef void (*Poll)(Machine *, uint64_t *out, uint64_t *cells);
/* The root can never have a parent. Its otherwise unused destination
 * owns at most one pending pair. Keep the task and Machine layouts and
 * charges unchanged. The trap runtime must be able to drain the pair
 * before discarding frames, including in builds without a task object. */
struct Task {
    Task *next;
    union { Task *parent; struct TaskTrace *trace; } link;
    Poll poll;
    unsigned state;
    unsigned fn, pc, resultsize;
    uint64_t number, wake, read_start, read_end;
    union { uint64_t *destination; PairWait *pair; } sink;
    uint64_t *read;
    int cancelled;
    uint64_t cells[]; /* result followed by persistent local slots */
};

static inline PairWait *rt_pending_pair(Machine *m) {
    return m->root ? m->root->sink.pair : NULL;
}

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
