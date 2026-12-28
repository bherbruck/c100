#include "semantic_cache.h"
#include <string.h>

static bool equal_bytes(Span a, Span b) {
    size_t length = a.end - a.start;
    return length == b.end - b.start &&
           !memcmp(a.source->data + a.start, b.source->data + b.start, length);
}

/* Store prior declaration identities so a call resolved in the accepted
 * tree can invalidate its own body before any candidate state is copied.
 * Only the buckets live in the candidate arena. Never mutate a snapshot. */
typedef struct Changed {
    const Node *prior;
    struct Changed *next;
} Changed;
enum { BUCKETS = 257 };
struct SemanticChanges { Changed *bucket[BUCKETS]; };

static unsigned bucket(const Node *fn) {
    return ((uintptr_t)fn >> 4) % BUCKETS;
}

static bool changed(const SemanticChanges *map, const Node *fn) {
    if (!map || !fn) return false;
    for (Changed *e=map->bucket[bucket(fn)]; e; e=e->next)
        if (e->prior==fn) return true;
    return false;
}

/* Changes to the module graph, type declarations or generic headers still
 * require a full check. Generated instances are never source declarations. */
static const Node *next_fixed(const Node *n, const Node *end) {
    while (n && n!=end && (n->kind==N_CONST || (n->kind==N_FUNC && !n->type_params)))
        n=n->next;
    return n==end ? NULL : n;
}

static bool same_input(const Node *now, const Node *prior) {
    if (!now || now->kind!=prior->kind) return false;
    Span left=now->span, right=prior->span;
    if (prior->kind==N_FUNC) {
        if (!!now->type_params!=!!prior->type_params) return false;
        left.end=now->body->span.start;
        right.end=prior->body->span.start;
    } else if (prior->kind==N_CONST && now->value!=prior->value) {
        /* Even identical initializers can depend on edited constants. */
        return false;
    }
    return equal_bytes(left,right);
}

static bool fixed_headers(const Node *a, const Node *b, const Node *end) {
    a=next_fixed(a,NULL);
    b=next_fixed(b,end);
    while (a && b) {
        if (!same_input(a,b)) return false;
        a=next_fixed(a->next,NULL);
        b=next_fixed(b->next,end);
    }
    return !a && !b;
}

/* Mark prior bindings affected by a removal, replacement or changed input.
 * New declarations have no prior consumers. Replay repeats the negative
 * lookup for every parameter and local they could now shadow. */
static void value_changes(Context *ctx, SemanticChanges **changes,
                          const Module *current, const Module *prior) {
    for (const Node *b=prior->decls; b && b!=prior->instances; b=b->next) {
        if (b->kind!=N_FUNC && b->kind!=N_CONST) continue;
        if (same_input(semantic_global(current,b->name),b)) continue;
        if (!*changes) *changes = arena_alloc(ctx,sizeof **changes);
        Changed **head = &(*changes)->bucket[bucket(b)];
        Changed *entry = arena_alloc(ctx,sizeof *entry);
        *entry = (Changed){b,*head};
        *head = entry;
    }
}

const Module *semantic_baseline(Context *ctx, SemanticChanges **changes) {
    *changes = NULL;
    if (!ctx->baseline || ctx->host) return NULL;
    const Module *a = ctx->modules, *b = ctx->baseline;
    for (; a && b; a=a->next,b=b->next) {
        if (strcmp(a->name,b->name) || strcmp(a->source->path,b->source->path) ||
            !fixed_headers(a->imports,b->imports,NULL) ||
            !fixed_headers(a->templates,b->templates,NULL) ||
            !fixed_headers(a->decls,b->decls,b->instances))
            return NULL;
        value_changes(ctx,changes,a,b);
    }
    return a || b ? NULL : ctx->baseline;
}

/* Only integer, bool and void types are interned. Nominal types come from
 * declarations in this generation and must be reconstructed on replay. */
static bool primitive(const Type *t) {
    return t->kind == TY_INT || t->kind == TY_BOOL || t->kind == TY_VOID;
}

static bool scalar(const Type *t) {
    return primitive(t) || t->kind == TY_ENUM;
}

/* Record values have no ownership or invocation edges when every
 * field is scalar. Keep nested, borrowed and callback fields on the
 * ordinary checking path. */
static bool replay_type(const Type *t) {
    if (scalar(t)) return true;
    if (t->kind==TY_ARRAY) return scalar(t->elem);
    if (t->kind != TY_STRUCT) return false;
    for (const Node *p=t->decl->params; p; p=p->next)
        if (!scalar(p->type)) return false;
    return true;
}

/* The only admitted callable values are named functions passed to
 * thin callback parameters, and the parameters when invoked. The
 * checker revisits the whole call when conversions may be required. */
static bool thin_callback(const Type *t) {
    if (t->kind!=TY_FN || t->representation!=CALL_THIN || (t->flags & F_ASYNC) ||
        !replay_type(t->elem)) return false;
    for (const Node *p=t->decl->params; p; p=p->next)
        if (!replay_type(p->type)) return false;
    return true;
}

static bool simple_signature(const Node *fn) {
    if (!fn) return false;
    if (fn->kind==N_PARAM) return thin_callback(fn->type);
    if (fn->kind!=N_FUNC || (fn->flags & F_ASYNC) || !replay_type(fn->type->elem))
        return false;
    for (const Node *p=fn->params; p; p=p->next)
        if (!replay_type(p->type) && !thin_callback(p->type)) return false;
    return true;
}

/* Allow only bodies without resources or untracked conversions. New
 * syntax defaults to a full check. Visit all edges used by replay_body. */
static bool simple(const Node *n, const SemanticChanges *changes, bool arguments) {
    for (; n; n=n->next) {
        if (n->binding && n->binding->kind==N_CONST && changed(changes,n->binding))
            return false;
        if (n->type && n->type->kind==TY_FN) {
            if (!arguments || (n->kind!=N_ID && n->kind!=N_DOT) || !n->binding ||
                n->binding->kind!=N_FUNC || n->type_args || changed(changes,n->binding) ||
                !thin_callback(n->type)) return false;
            continue;
        }
        if (n->type && !primitive(n->type)) {
            if (!replay_type(n->type) || (n->kind != N_ID && n->kind != N_DOT &&
                n->kind != N_LOCAL && n->kind != N_CALL && n->kind != N_RECORD &&
                n->kind != N_ARRAY && n->kind != N_INDEX)) return false;
        }
        switch (n->kind) {
        case N_CALL:
            if (n->type_args || (n->left->kind!=N_ID && n->left->kind!=N_DOT) ||
                !simple_signature(n->left->binding) ||
                changed(changes,n->left->binding) || !simple(n->args,changes,true))
                return false;
            continue;
        case N_ARRAY:
            if (!simple(n->args,changes,false)) return false;
            continue;
        case N_INDEX:
            if (n->left->type->kind!=TY_ARRAY) return false;
            break;
        case N_RECORD:
            for (const Node *a=n->args; a; a=a->next)
                if (!simple(a->left,changes,false)) return false;
            continue;
        case N_DOT:
            if (!n->binding) {
                if (n->left->type->kind!=TY_ARRAY || !simple(n->left,changes,false)) return false;
            } else if (n->binding->kind == N_FIELD) {
                if (n->left->type->kind != TY_STRUCT || !simple(n->left,changes,false)) return false;
            } else if (n->binding->kind != N_CONST && n->binding->kind != N_MEMBER)
                return false;
            continue;
        case N_ID: case N_INT: case N_BOOL: case N_BINARY: case N_UNARY: case N_CAST:
        case N_LOCAL: case N_ASSIGN: case N_EXPR: case N_RETURN: case N_BLOCK:
        case N_IF: case N_WHILE: case N_BREAK: case N_CONTINUE:
        case N_CHECK: case N_PROVE: case N_INVARIANT: case N_DECREASES:
            break;
        default: return false;
        }
        if ((n->left && !simple(n->left,changes,false)) || (n->right && !simple(n->right,changes,false)) ||
            (n->body && !simple(n->body,changes,false)) || (n->other && !simple(n->other,changes,false)) ||
            (n->clauses && !simple(n->clauses,changes,false))) return false;
    }
    return true;
}

bool reusable_body(const Node *current, const Node *prior, const SemanticChanges *changes) {
    if (!prior || prior->kind!=N_FUNC || prior->type_params || changed(changes,prior) ||
        !equal_bytes(current->body->span,prior->body->span))
        return false;
    if (!changes && prior->body->state == BODY_REUSED) return true;
    return simple_signature(prior) && simple(prior->body,changes,false);
}
