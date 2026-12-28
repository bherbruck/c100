#ifndef C100_ENGINE_H
#define C100_ENGINE_H
#include "syntax.h"
#include "../runtime/runtime.h"

typedef struct { uint64_t value, coverage, path; int trap; Span span; unsigned depth; } Outcome;
Outcome evaluate(Context *, Node *function, const uint64_t *args, uint64_t fuel);
typedef struct AsyncRun AsyncRun;
AsyncRun *async_open(Node *fn, uint64_t fuel, void (*entry)(Machine *,uint64_t *,uint64_t *));
int async_step(AsyncRun *, Outcome *, uint64_t *task, uint64_t *clock, unsigned *slot);
Machine *async_machine(AsyncRun *);
void async_close(AsyncRun *);
#endif
