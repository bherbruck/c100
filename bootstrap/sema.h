#ifndef C100_SEMA_H
#define C100_SEMA_H
#include "syntax.h"

typedef enum {
    TY_ERROR, TY_VOID, TY_INT, TY_BOOL, TY_ENUM,
    TY_STRUCT, TY_ARRAY, TY_PTR, TY_SLICE, TY_FN, TY_ARENA, TY_OPTION, TY_RESULT, TY_TASK, TY_JOIN, TY_FLOAT
} TypeKind;

/* Unknown is a distinct top element. It includes all known operations, so
 * existing bit tests and joins remain conservative even for an opaque call. */
enum {
    EFFECT_ALLOC = 1, EFFECT_EXTERNAL = 2, EFFECT_BLOCK = 4,
    EFFECT_SUSPEND = 8, EFFECT_SPAWN = 16, EFFECT_IO = 32,
    EFFECT_CLOCK = 64, EFFECT_RANDOM = 128, EFFECT_FOREIGN = 256,
    EFFECT_ALL = 511,
    EFFECT_UNKNOWN = 512 | EFFECT_ALL,
    EFFECT_SUMMARY_VERSION = 2
};
extern const char *const effect_names[]; /* NULL-terminated, bit i names entry i */
typedef struct {
    unsigned declared;  /* upper bound, UNKNOWN when unconstrained */
    unsigned inferred;  /* fixed point over the body, UNKNOWN without a body */
    unsigned published; /* declared bound, otherwise the inferred summary */
} EffectSummary;

/* The F_ASYNC flag distinguishes cold calls. All calls use the private C100 ABI. */
typedef enum { CALL_THIN, CALL_CLOSURE, CALL_BORROWED } CallableRepresentation;

struct Type {
    TypeKind kind;
    const char *name;  /* primitive name (usize distinct from u64), or descriptive name */
    unsigned depth;    /* resolved nesting, including cached children */
    unsigned bits;     /* integers, enums, bool */
    bool is_signed;
    unsigned flags;    /* F_MUT / F_OWN, or function promises */
    Type *elem;        /* array, slice or pointer payload, function or task/join result */
    Type *error;       /* TY_RESULT failure payload, NULL for TY_OPTION */
    uint64_t size_bytes; /* checked tagged width, including one tag cell */
    uint64_t length;   /* array length */
    Node *decl;        /* struct/enum or N_FUNC/N_FN_TYPE/N_LAMBDA, params in node_extra(decl)->params, or originating task call */
    CallableRepresentation representation; /* TY_FN only */
    EffectSummary effects;                 /* TY_FN only */
};

static inline bool task_handle(const Type *t) {
    return t->kind == TY_TASK || t->kind == TY_JOIN;
}

/*
 * Async functions and async fn types carry F_ASYNC. Their effects describe
 * polling. Creation allocates a frame separately. TY_TASK and TY_JOIN are
 * lexical handles. Their decl is the original cold N_CALL and elem is the
 * result exposed by await. N_PAUSE has optional u32 ticks in left.
 * N_READ_BYTE is a suspension returning Option<u8>. N_CANCEL observes a
 * local join in args without consuming it. N_CANCELLED has no arguments.
 * Node.effects on these operations, including task creation, spawn and
 * await, records the operation cost excluding arguments and poll effects.
 *
 * N_FUNC, N_LAMBDA, N_FN_TYPE have type TY_FN. After checking, Node.effects
 * mirrors the inferred body effects on N_FUNC/N_LAMBDA for existing consumers.
 * N_ID and qualified N_DOT bind to the declaration (including N_CAPTURE
 * for captured uses, N_MEMBER for enum values). 'result' in postconditions
 * has a NULL binding. Builtins are N_CALL with unbound N_ID callee named
 * alloc, free, view or view_mut. .len has NULL binding. N_INIT and N_DOT
 * field accesses bind to N_FIELD. N_CAPTURE binds to the captured variable.
 * N_PARAM/N_FIELD/N_CAPTURE have zero-based index. N_INT/N_BOOL/N_CONST
 * and N_MEMBER have value (low bits, two's complement where signed).
 */
bool check_program(Context *ctx, Module *root, bool require_main);
/* For N_CALL pass its left operand. Direct calls read inferred effects.
 * Indirect calls read the declared bound. Untyped intrinsic names are separate. */
bool is_direct_callee(const Node *callee);
bool same_type(const Type *a, const Type *b);
void check_ownership(Context *ctx, Node *function);

#endif
