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
struct SemanticChanges {
    Changed *bucket[BUCKETS];
    /* A contextual constructor or task intrinsic depends on a negative lookup. */
    unsigned contextual;
};

static const char *const contextual_names[]={
    "Some","None","Ok","Err","yield_now","sleep_ticks","read_byte",
    "cancelled","request_cancel","now_ticks"
};
enum { CONTEXTUAL_COUNT=sizeof contextual_names/sizeof *contextual_names };

static unsigned contextual_bit(const char *name) {
    for (unsigned i=0;i<CONTEXTUAL_COUNT;i++)
        if (!strcmp(name,contextual_names[i])) return 1u<<i;
    return 0;
}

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
    while (n && n!=end && (n->kind==N_CONST || (n->kind==N_FUNC && !node_extra(n)->type_params)))
        n=n->next;
    return n==end ? NULL : n;
}

static bool same_input(const Node *now, const Node *prior) {
    if (!now || now->kind!=prior->kind) return false;
    Span left=now->span, right=prior->span;
    if (prior->kind==N_FUNC) {
        if (!!node_extra(now)->type_params!=!!node_extra(prior)->type_params) return false;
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
    for (unsigned i=0;i<CONTEXTUAL_COUNT;i++) {
        const char *name=contextual_names[i];
        if (!semantic_global(current,name) || semantic_global(prior,name)) continue;
        if (!*changes) *changes=arena_alloc(ctx,sizeof **changes);
        (*changes)->contextual |= 1u<<i;
    }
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

/* The usual edit changes one body without disturbing declaration order.
 * Prove this directly in one pass, excluding the prior generated tail. A
 * miss takes the full dependency path, including all negative lookups. */
static bool ordered_headers(const Module *current, const Module *prior) {
    const Node *a=current->decls, *b=prior->decls;
    for (; a && b && b!=prior->instances; a=a->next,b=b->next)
        if (!same_input(a,b) || strcmp(a->name,b->name)) return false;
    return !a && b==prior->instances;
}

const Module *semantic_baseline(Context *ctx, SemanticChanges **changes, bool *ordered) {
    *ordered = false;
    *changes = NULL;
    if (!ctx->baseline || ctx->host) return NULL;
    bool all_ordered=true;
    const Module *a = ctx->modules, *b = ctx->baseline;
    for (; a && b; a=a->next,b=b->next) {
        if (strcmp(a->name,b->name) || strcmp(a->source->path,b->source->path) ||
            !fixed_headers(a->imports,b->imports,NULL) ||
            !fixed_headers(a->templates,b->templates,NULL))
            return NULL;
        if (ordered_headers(a,b)) continue;
        all_ordered=false;
        if (!fixed_headers(a->decls,b->decls,b->instances)) return NULL;
        value_changes(ctx,changes,a,b);
    }
    if (a || b) return NULL;
    *ordered=all_ordered;
    return ctx->baseline;
}

/* Only integer, bool and void types are interned. Nominal types come from
 * declarations in this generation and must be reconstructed on replay. */
static bool primitive(const Type *t) {
    return t->kind == TY_INT || t->kind == TY_BOOL || t->kind == TY_VOID;
}

static bool scalar(const Type *t) {
    return primitive(t) || t->kind == TY_ENUM;
}

/* Count edges, not storage cells. A shared alias DAG such as
 * Result<T,T> at every level can be exponentially larger when expanded.
 * Bound the walk and the corresponding replay_payload reconstruction.
 * Callable fields still need conversion edges, so fall back on any. */
static bool payload(const Type *t, unsigned *budget) {
    if (!*budget) return false;
    --*budget;
    if (scalar(t)) return true;
    switch (t->kind) {
    case TY_ARRAY: case TY_OPTION:
        return payload(t->elem,budget);
    case TY_RESULT:
        return payload(t->elem,budget) && payload(t->error,budget);
    case TY_STRUCT:
        for (const Node *p=node_extra(t->decl)->params; p; p=p->next)
            if (!payload(p->type,budget)) return false;
        return true;
    default: return false;
    }
}

static bool replay_type(const Type *t) {
    unsigned budget=128;
    return payload(t->kind==TY_SLICE ? t->elem : t,&budget);
}

static bool sequence(const Type *t) {
    return t->kind==TY_ARRAY || t->kind==TY_SLICE;
}

/* Recheck every conversion involving a thin slot against the candidate
 * signature. Lambda, field, generic and result slots still fall back. */
static bool thin_callback(const Type *t) {
    if (t->kind!=TY_FN || t->representation!=CALL_THIN ||
        !replay_type(t->elem)) return false;
    for (const Node *p=node_extra(t->decl)->params; p; p=p->next)
        if (!replay_type(p->type)) return false;
    return true;
}

static bool callback_source(const Node *n, const SemanticChanges *changes) {
    if ((n->kind!=N_ID && n->kind!=N_DOT) || !n->binding || node_extra(n)->type_args ||
        !thin_callback(n->type)) return false;
    const Node *d=n->binding;
    if (d->kind==N_FUNC) return !node_extra(d)->generic_origin && !changed(changes,d);
    return n->kind==N_ID && (d->kind==N_LOCAL || d->kind==N_PARAM);
}

static bool simple_signature(const Node *fn) {
    if (!fn) return false;
    if (fn->kind==N_PARAM || fn->kind==N_LOCAL) return thin_callback(fn->type);
    if (fn->kind!=N_FUNC || !replay_type(fn->type->elem))
        return false;
    for (const Node *p=node_extra(fn)->params; p; p=p->next)
        if (!replay_type(p->type) && !thin_callback(p->type)) return false;
    return true;
}

/* Replay runs fresh ownership analysis for slices and tasks. Reject other resources,
 * unsupported type layouts and untracked conversions. New
 * syntax defaults to a full check. Visit all edges used by replay_body. */
static bool simple(const Node *n, const SemanticChanges *changes, bool arguments) {
    for (; n; n=n->next) {
        if (n->binding && n->binding->kind==N_CONST && changed(changes,n->binding))
            return false;
        if (n->kind==N_ASSIGN && n->left->type->kind==TY_FN) {
            if (!callback_source(n->left,changes) || !callback_source(n->right,changes))
                return false;
            continue;
        }
        if (n->type && n->type->kind==TY_FN) {
            if (n->kind==N_LOCAL) {
                if (!thin_callback(n->type) || !callback_source(n->left,changes)) return false;
            } else if (!arguments || !callback_source(n,changes)) return false;
            continue;
        }
        if (n->type && task_handle(n->type)) {
            if ((n->kind!=N_ID && n->kind!=N_LOCAL && n->kind!=N_CALL && n->kind!=N_SPAWN) ||
                !replay_type(n->type->elem)) return false;
        } else if (n->type && !primitive(n->type)) {
            if (!replay_type(n->type) || (n->kind != N_ID && n->kind != N_DOT &&
                n->kind != N_LOCAL && n->kind != N_CALL && n->kind != N_RECORD &&
                n->kind != N_ARRAY && n->kind != N_INDEX && n->kind != N_TRY &&
                n->kind != N_MATCH && n->kind != N_VARIANT &&
                n->kind != N_AWAIT && n->kind != N_READ_BYTE)) return false;
        }
        switch (n->kind) {
        case N_VARIANT:
            if ((changes && (changes->contextual & contextual_bit(n->name))) ||
                !simple(n->args,changes,false)) return false;
            continue;
        case N_MATCH:
            if (!simple(n->left,changes,false)) return false;
            for (const Node *a=n->args; a; a=a->next)
                if (!simple(a->body,changes,false)) return false;
            continue;
        case N_CANCEL: case N_CANCELLED: case N_NOW_TICKS:
            if (changes && (changes->contextual & contextual_bit(n->left->name)))
                return false;
            /* The only possible argument is the local join handle.
             * Replay checks the intrinsic and rebinds the handle afresh. */
            continue;
        case N_PAUSE: case N_READ_BYTE:
            /* Parsed as await again. A new ordinary callable of the
             * same name could change the type of the whole expression. */
            if (changes && (changes->contextual & contextual_bit(n->extra->detail.pause_call->left->name)))
                return false;
            break;
        case N_SCOPE: case N_AWAIT: case N_SPAWN: case N_TRY: break;
        case N_CALL:
            /* Only view and view_mut can return a slice. Recheck each
             * intrinsic, including its place and argument conversions. */
            if (n->type->kind==TY_SLICE) {
                if (!simple(n->args,changes,false)) return false;
                continue;
            }
            /* Template headers are fixed by semantic_baseline. Replay
             * resolves primitive arguments and enqueues the instance
             * anew, with its current body and use location. */
            for (const Node *arg=node_extra(n)->type_args; arg; arg=arg->next)
                if (!primitive(arg->type)) return false;
            if ((n->left->kind!=N_ID && n->left->kind!=N_DOT) ||
                !simple_signature(n->left->binding) ||
                changed(changes,n->left->binding) || !simple(n->args,changes,true))
                return false;
            continue;
        case N_ARRAY:
            if (!simple(n->args,changes,false)) return false;
            continue;
        case N_INDEX:
            if (!sequence(n->left->type)) return false;
            break;
        case N_RECORD:
            for (const Node *a=n->args; a; a=a->next)
                if (!simple(a->left,changes,false)) return false;
            continue;
        case N_DOT:
            if (!n->binding) {
                if (!sequence(n->left->type) || !simple(n->left,changes,false)) return false;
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
            (n->body && !simple(n->body,changes,false)) || (node_extra(n)->other && !simple(node_extra(n)->other,changes,false)) ||
            (node_extra(n)->clauses && !simple(node_extra(n)->clauses,changes,false))) return false;
    }
    return true;
}

bool reusable_body(const Node *current, const Node *prior, const SemanticChanges *changes) {
    if (!prior || prior->kind!=N_FUNC || node_extra(prior)->type_params || changed(changes,prior) ||
        !equal_bytes(current->body->span,prior->body->span))
        return false;
    if (!changes && (prior->body->state & BODY_REUSED)) return true;
    return simple_signature(prior) && simple(prior->body,changes,false);
}
