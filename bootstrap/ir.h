#ifndef C100_IR_H
#define C100_IR_H
#include "sema.h"
#include "engine.h"
#include "../runtime/runtime.h"

/* A slot is a frame offset in 64-bit cells. Multi-cell values always occupy
   contiguous slots. Branch targets are instruction indices in this function. */
typedef enum {
    K_CONST, K_COPY, K_ADDR, K_LOAD, K_STORE, K_OFFSET, K_INDEX, K_VIEW,
    K_OP, K_CAST, K_GUARD, K_BRANCH, K_JUMP, K_CALL, K_RET,
    K_ALLOC, K_FREE, K_MARK, K_RELEASE, K_PACK, K_UNPACK,
    K_COLD, K_AWAIT, K_SPAWN, K_PAUSE, K_CANCEL, K_CANCELLED, K_READ_BYTE, K_NOW_TICKS,
    K_FLOAT, K_FLOAT_CAST, K_PARALLEL
} Op;

/* K_PARALLEL always reads its worker from a and five arguments from b.
 * For a pair, dst is the second direct worker slot. Only a cancellable
 * batch needs an actual result slot. */
enum { BATCH_MAP, BATCH_TRY, BATCH_PAIR };

/* Every operation belongs to its function's source. Store the source once
 * in Function.origin and retain both full file-relative byte offsets. */
typedef struct { uint32_t start, end; } InsRange;

typedef struct {
    Op op;
    unsigned dst, a, b;
    uint64_t imm;
    InsRange span;
} Ins;

typedef struct Function {
    Node *decl;
    const char *name;
    Span origin;
    struct Function **table;
    unsigned id, slots, input, result, count, capacity;
    Ins *code;
    struct Function *next;
} Function;

static inline Span instruction_span(const Function *fn, const Ins *x) {
    return (Span){fn->origin.source,x->span.start,x->span.end};
}

typedef struct {
    Function *first, *last, *entry;
    unsigned count, reused;
    bool tasks, use_stdin, file_input, tcp_input, print_result;
    bool pinned; /* named slots preserved across a declaration edit */
    const char *input_path; /* Interpreter only. Native programs get a launch argument. */
    const uint8_t *script;
    size_t script_length;
} Program;

/* Native values use eight-byte frame cells. Environment fields themselves
   use natural alignment. Offsets and sizes below are in bytes. */
unsigned storage_cells(Type *);
unsigned capture_offset(Node *);
unsigned capture_size(Node *);
unsigned capture_alignment(Node *);
unsigned closure_size(Type *);
unsigned closure_alignment(Type *);
typedef enum { EDIT_BODY, EDIT_HELPERS, EDIT_CONSTANTS } EditKind;
Program *lower(Context *ctx, Program *previous, const Module *prior, EditKind edit);
void dump_ir(Program *p, FILE *out);
/* True if runtime/core.c must use compact byte buffers. */
bool emit_optimized(Program *p, FILE *out, bool core, const char *target);
void emit_llvm(Program *p, FILE *out, bool host, bool shared, bool core, const char *target);
#endif
