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
    K_ALLOC, K_FREE, K_MARK, K_RELEASE, K_PACK, K_UNPACK
} Op;

typedef struct {
    Op op;
    unsigned dst, a, b;
    uint64_t imm;
    Span span;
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

typedef struct {
    Function *first, *last, *entry;
    unsigned count, reused;
} Program;

/* Native values use eight-byte frame cells. Environment fields themselves
   use natural alignment. Offsets and sizes below are in bytes. */
unsigned storage_cells(Type *);
unsigned capture_offset(Node *);
unsigned capture_size(Node *);
unsigned capture_alignment(Node *);
unsigned closure_size(Type *);
unsigned closure_alignment(Type *);
Program *lower(Context *ctx, Program *previous);
void dump_ir(Program *p, FILE *out);
void emit_llvm(Program *p, FILE *out, bool host, bool shared, bool core);
#endif
