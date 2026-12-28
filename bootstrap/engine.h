#ifndef C100_ENGINE_H
#define C100_ENGINE_H
#include "syntax.h"
#include "../runtime/runtime.h"

typedef struct { uint64_t value, coverage, path; int trap; Span span; unsigned depth; } Outcome;
typedef struct {
    void *data;
    uint32_t (*invoke)(void *, unsigned, const uint64_t *);
    unsigned *services; /* indexed by function ID, zero means ordinary C100 */
} ToolIO;
Outcome evaluate_tool(Context *, Node *, const uint64_t *, uint64_t, ToolIO *);
Outcome evaluate_tool_buffer(Node *, const unsigned char *, size_t, size_t, uint64_t, ToolIO *);
/* Only the editor may exceed the ordinary protocol buffer bound. */
enum { LSP_MAX_FRAME = 5*1024*1024 };
Outcome evaluate_lsp_buffer(Node *, const unsigned char *, size_t, bool, uint64_t, ToolIO *);
Outcome evaluate_tool_bytes(Node *, const unsigned char *, size_t, uint64_t, ToolIO *);
Outcome evaluate(Context *, Node *function, const uint64_t *args, uint64_t fuel);
typedef struct AsyncRun AsyncRun;
AsyncRun *async_open(Node *fn, uint64_t fuel, void (*entry)(Machine *,uint64_t *,uint64_t *));
int async_step(AsyncRun *, Outcome *, uint64_t *task, uint64_t *clock, unsigned *slot);
Machine *async_machine(AsyncRun *);
void async_close(AsyncRun *);
#endif
