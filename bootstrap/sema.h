#ifndef C100_SEMA_H
#define C100_SEMA_H
#include "syntax.h"

typedef enum {
    TY_ERROR, TY_VOID, TY_INT, TY_BOOL, TY_ENUM,
    TY_STRUCT, TY_ARRAY, TY_PTR, TY_SLICE, TY_FN, TY_ARENA
} TypeKind;

struct Type {
    TypeKind kind;
    const char *name;  /* primitive name (usize distinct from u64), or descriptive name */
    unsigned depth;    /* resolved nesting, including cached children */
    unsigned bits;     /* integers, enums, bool */
    bool is_signed;
    unsigned flags;    /* F_MUT / F_OWN, or function promises */
    Type *elem;        /* array, slice or pointer payload, function result */
    uint64_t length;   /* array length */
    Node *decl;        /* struct/enum or N_FUNC/N_FN_TYPE/N_LAMBDA, params in decl->params */
};

enum { EFFECT_ALLOC = 1, EFFECT_EXTERNAL = 2 };

/*
 * N_FUNC, N_LAMBDA, N_FN_TYPE have type TY_FN, effects on N_FUNC/N_LAMBDA.
 * N_ID and qualified N_DOT bind to the declaration (including N_CAPTURE
 * for captured uses, N_MEMBER for enum values). 'result' in postconditions
 * has a NULL binding. Builtins are N_CALL with unbound N_ID callee named
 * alloc, free, view or view_mut. .len has NULL binding. N_INIT and N_DOT
 * field accesses bind to N_FIELD. N_CAPTURE binds to the captured variable.
 * N_PARAM/N_FIELD/N_CAPTURE have zero-based index. N_INT/N_BOOL/N_CONST
 * and N_MEMBER have value (low bits, two's complement where signed).
 */
bool check_program(Context *ctx, Module *root, bool require_main);
bool same_type(const Type *a, const Type *b);
void check_ownership(Context *ctx, Node *function);

#endif
