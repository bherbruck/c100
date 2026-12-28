#include "semantic_cache.h"
#include <string.h>

static bool equal_bytes(Span a, Span b) {
    size_t length = a.end - a.start;
    return length == b.end - b.start &&
           !memcmp(a.source->data + a.start, b.source->data + b.start, length);
}

/* Compare every declaration on which lookup, type resolution or contracts
 * can depend. Bodies may change independently, so never assume that even
 * a byte-identical caller still has its previous inferred effects. */
static bool same_headers(const Node *a, const Node *b) {
    for (; a && b; a=a->next,b=b->next) {
        if (a->kind != b->kind) return false;
        Span left = a->span, right = b->span;
        if (a->kind == N_FUNC) {
            left.end = a->body->span.start;
            right.end = b->body->span.start;
        }
        if (!equal_bytes(left,right)) return false;
    }
    return !a && !b;
}

const Module *semantic_baseline(const Context *ctx) {
    if (!ctx->baseline || ctx->host) return NULL;
    const Module *a = ctx->modules, *b = ctx->baseline;
    for (; a && b; a=a->next,b=b->next) {
        if (a->templates || b->templates || strcmp(a->name,b->name) ||
            strcmp(a->source->path,b->source->path) ||
            !same_headers(a->imports,b->imports) || !same_headers(a->decls,b->decls))
            return NULL;
    }
    return a || b ? NULL : ctx->baseline;
}

/* These primitive types have process lifetime. Everything else, including
 * function types, belongs to an individual generation. */
static bool primitive(const Type *t) {
    return t->kind == TY_INT || t->kind == TY_BOOL || t->kind == TY_VOID;
}

static bool simple_signature(const Node *fn) {
    if (!fn || fn->kind != N_FUNC || (fn->flags & F_ASYNC) || !primitive(fn->type->elem))
        return false;
    for (const Node *p=fn->params; p; p=p->next)
        if (!primitive(p->type)) return false;
    return true;
}

/* Allow only bodies without resources, conversions, or local effects.
 * Calls must be direct and monomorphic. New syntax defaults to a full check.
 * Visit exactly the same edges as replay_body in check.c. */
static bool simple(const Node *n) {
    for (; n; n=n->next) {
        if (n->type && !primitive(n->type)) return false;
        switch (n->kind) {
        case N_CALL:
            if (n->type_args || !simple_signature(n->left->binding) || !simple(n->args))
                return false;
            continue;
        case N_DOT:
            if (!n->binding || n->binding->kind != N_CONST) return false;
            continue;
        case N_ID: case N_INT: case N_BOOL: case N_BINARY: case N_UNARY: case N_CAST:
        case N_LOCAL: case N_ASSIGN: case N_EXPR: case N_RETURN: case N_BLOCK:
        case N_IF: case N_WHILE: case N_BREAK: case N_CONTINUE:
        case N_CHECK: case N_PROVE: case N_INVARIANT: case N_DECREASES:
            break;
        default: return false;
        }
        if ((n->left && !simple(n->left)) || (n->right && !simple(n->right)) ||
            (n->body && !simple(n->body)) || (n->other && !simple(n->other)) ||
            (n->clauses && !simple(n->clauses))) return false;
    }
    return true;
}

bool reusable_body(const Node *current, const Node *prior) {
    if (!prior || !equal_bytes(current->body->span,prior->body->span)) return false;
    return prior->body->state == BODY_REUSED || (simple_signature(prior) && simple(prior->body));
}
