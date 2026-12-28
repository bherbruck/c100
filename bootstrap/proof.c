#include "proof.h"
#include "linear.h"
#include <stdarg.h>
#include <string.h>
#include <time.h>

/* A binding denotes one immutable version of a local. Branches share old
 * terms. Losing track of a write drops the binding, never reuses its facts. */
typedef struct Binding {
    Node *decl;
    Term *value;
    struct Binding *next;
} Binding;

typedef struct Reason {
    Span span;
    bool positive;
    struct Reason *next;
} Reason;

typedef struct {
    Binding *vars;
    Fact *facts;
    Reason *path;
    bool dead;
} State;

typedef struct Loop {
    Node *node, *variant;
    Term *before;
    bool breaks, repeats;
} Loop;

/* Track the tag and payload by immutable term identity. Copies share a
 * description, while assignments and potential alias writes get fresh
 * descriptions. Payloads are never analyzed as part of the tag. */
typedef struct Tagged {
    Term *value, *success, *payload[2];
    struct Tagged *next;
} Tagged;

/* A cold task or its join handle identifies one invocation. The captured
 * parameter values predate suspension and remain immutable even when the
 * argument expressions used mutable local bindings. */
typedef struct Pending {
    Term *handle;
    Node *signature;
    Binding *parameters;
    struct Pending *next;
} Pending;

typedef struct {
    Context *ctx, store;
    Pending *pending[256];
    Tagged *tags[256];
    Node *fn;
    Binding *entry;
    FILE *out;
    char *json;
    size_t used, capacity;
    unsigned count, unknown, refuted, depth, ordinal;
    unsigned functions, total, asynchronous, suspensions;
    bool strict, required, timeout, terminating, noted_instance;
    clock_t start;
    long limit;
} Proof;

static bool expired(Proof *p) {
    if (p->timeout || p->limit < 0) return p->timeout;
    clock_t now = clock();
    if (p->limit == 0 || now == (clock_t)-1 || now < p->start ||
        (double)(now - p->start) * 1000.0 / CLOCKS_PER_SEC >= (double)p->limit)
        p->timeout = true;
    return p->timeout;
}

/* All strings interpolated into the report are static or ASCII identifiers. */
static void append(Proof *p, const char *format, ...) {
    va_list args;
    va_start(args, format);
    int len = vsnprintf(NULL, 0, format, args);
    va_end(args);
    if (len < 0 || (size_t)len >= (SIZE_MAX / 2) - p->used) {
        p->ctx->failed = true;
        return;
    }
    if (p->used + (size_t)len >= p->capacity) {
        p->capacity = 2 * (p->used + (size_t)len + 1);
        char *newbuf = arena_alloc(p->ctx, p->capacity);
        if (p->used) memcpy(newbuf, p->json, p->used);
        p->json = newbuf;
    }
    va_start(args, format);
    vsnprintf(p->json + p->used, p->capacity - p->used, format, args);
    va_end(args);
    p->used += (size_t)len;
}

/* Retain a bounded snippet for tools. Byte spans always point to the
 * unmodified source, including expressions too large to quote here. */
static void snippet(Proof *p, Node *n) {
    Span span = n->span;
    size_t size = span.end - span.start;
    if (size > 512) { append(p, "null"); return; }
    const char *data = span.source->data + span.start;
    char buf[6 * 512 + 1];
    size_t j = 0;
    for (size_t i = 0; i < size; ++i) {
        unsigned char ch = (unsigned char)data[i];
        if (ch < 32) { snprintf(buf+j, 7, "\\u%04x", (unsigned)ch); j += 6; }
        else {
            if (ch == '"' || ch == '\\') buf[j++] = '\\';
            buf[j++] = (char)ch;
        }
    }
    buf[j] = 0;
    append(p, "\"%s\"", buf);
}

static void record(Proof *p, State s, Node *at, const char *kind, Verdict verdict,
                   bool mandatory) {
    bool blocked = (mandatory || p->strict) && verdict != PROVED;
    const char *mode = blocked ? "blocked" : verdict == PROVED ? "static" : "guarded";
    const char *result = verdict == PROVED ? "proved" : verdict == REFUTED ? "refuted" : "unknown";
    Node *fn = p->fn, *use = fn->generic_use;
    const char *name = fn->generic_origin ? fn->generic_origin->name : fn->name;
    if (blocked) {
        const char *code = verdict == REFUTED ? "E0701" : "E0700";
        diagnose(p->ctx, at->span, code, "%s %s%s", kind, result, p->timeout ? " (timeout)" : "");
        if (use && !p->noted_instance) {
            diagnose(p->ctx,use->span,code,"While verifying specialization of '%s'",name);
            p->noted_instance = true;
        }
    }
    if (verdict == REFUTED) ++p->refuted;
    if (verdict == UNKNOWN) ++p->unknown;
    if (p->json) {
        append(p, "%s{\"module\":\"%s\",\"function\":\"%s\",\"start\":%zu,\"end\":%zu,"
               "\"kind\":\"%s\",\"status\":\"%s\",\"enforcement\":\"%s\","
               "\"origin\":\"%s\",\"ordinal\":%u,\"expression\":",
               p->count ? "," : "", fn->module->name, name ? name : "<lambda>",
               at->span.start, at->span.end, kind, result, mode, at->module->name, ++p->ordinal);
        snippet(p, at);
        if (use) append(p,",\"firstUse\":{\"module\":\"%s\",\"start\":%zu,\"end\":%zu}",
                        use->module->name,use->span.start,use->span.end);
        append(p, ",\"path\":[");
        unsigned depth = 0;
        for (Reason *r = s.path; r && depth < 64; r = r->next, ++depth)
            append(p, "%s[%zu,%zu,%s]", depth ? "," : "", r->span.start, r->span.end,
                   r->positive ? "true" : "false");
        append(p, "]}");
    } else if (p->out)
        fprintf(p->out, "%s:%zu-%zu: %s %s (%s)\n", at->span.source->path, at->span.start,
                at->span.end, kind, result, mode);
    ++p->count;
}

static Verdict obligation(Proof *p, State *s, Node *at, const char *kind, Term *predicate) {
    if (s->dead) return PROVED;
    Verdict v = UNKNOWN;
    if (!expired(p) && predicate) {
        v = decide(s->facts, predicate);
        if (expired(p)) v = UNKNOWN;
    }
    record(p, *s, at, kind, v, p->required || p->terminating);
    return v;
}

static void learn(Proof *p, State *s, Node *origin, Term *test, bool positive) {
    s->facts = assume(&p->store, s->facts, test, positive);
    if (origin) {
        Reason *r = arena_alloc(&p->store, sizeof *r);
        *r = (Reason){origin->span, positive, s->path};
        s->path = r;
    }
}
static void bind(Proof *p, State *s, Node *decl, Term *value) {
    Binding *v = arena_alloc(&p->store, sizeof *v);
    *v = (Binding){decl, value, s->vars};
    s->vars = v;
}
static Term *lookup(Proof *p, State *s, Node *ref) {
    Node *d = ref->binding;
    if (d && (d->kind == N_CONST || d->kind == N_MEMBER))
        return literal(&p->store, ref->type, d->value);
    for (Binding *b = s->vars; b; b = b->next)
        if (b->decl == d) return b->value;
    Term *v = fresh(&p->store, ref->type);
    bind(p, s, d, v);
    return v;
}
/* Function values, including borrowed callbacks, promise only their
 * declared upper bound. An opaque effect set includes external writes. */
static bool may_write(Node *callee) {
    if (!callee->type) return true;
    EffectSummary effects = callee->type->effects;
    return (is_direct_callee(callee) ? effects.inferred : effects.declared) & EFFECT_EXTERNAL;
}

/* Terms refer to immutable snapshots. On a resume, drop the bindings
 * through which external state could be read again. Earlier facts about a
 * private copy stay valid. Alias writes within this task are handled by
 * the ordinary write analysis. Never modify a binding shared by a branch. */
static bool preserved(Node *decl, bool write) {
    if (!decl || (decl->kind != N_LOCAL && decl->kind != N_PARAM)) return false;
    Type *t = decl->type;
    /* Linear handles cannot be reassigned or reached by a pointer. */
    if (write) return t->kind == TY_TASK || t->kind == TY_JOIN;
    return t->kind != TY_PTR && t->kind != TY_SLICE && t->kind != TY_ARENA &&
           (t->kind != TY_FN || t->representation == CALL_THIN);
}

static void invalidate(Proof *p, State *s, bool write) {
    Binding *last = NULL;
    for (Binding *b=s->vars; b; b=b->next)
        if (!preserved(b->decl,write)) last = b;
    if (!last) return;
    Binding *head, **tail = &head;
    for (Binding *b=s->vars; b != last; b=b->next) {
        if (!preserved(b->decl,write)) continue;
        *tail = arena_alloc(&p->store,sizeof **tail);
        **tail = *b;
        tail = &(*tail)->next;
    }
    *tail = last->next;
    s->vars = head;
}

/* Direct stores to integer arrays and slices change elements only.
 * Views cannot be made from scalar addresses. A slice term models its
 * length and N_INDEX returns a fresh value on every read, so no binding
 * describes the overwritten memory. Keep evaluating the base, index and
 * RHS normally, including any calls with external effects. */
static bool element_store(Node *place) {
    return place->kind == N_INDEX && place->left->kind == N_ID &&
           (place->left->type->kind == TY_SLICE || place->left->type->kind == TY_ARRAY) &&
           place->type->kind == TY_INT;
}

/* Freshen only bindings that can change. The syntax walk also sees
 * writes hidden in nested loops or a short-circuit RHS. Pointer writes
 * and calls with external effects conservatively invalidate ordinary locals. */
static void forget_writes(Proof *p, State *s, Node *nodes) {
    for (Node *n = nodes; n; n = n->next) {
        if (n->kind == N_LAMBDA) continue;
        if (n->kind == N_ASSIGN) {
            if (n->left->kind == N_ID)
                bind(p, s, n->left->binding, fresh(&p->store, n->left->type));
            else if (!element_store(n->left)) invalidate(p,s,true);
        }
        if (n->kind == N_CALL && n->type->kind != TY_TASK && may_write(n->left)) invalidate(p,s,true);
        if (n->kind == N_AWAIT || n->kind == N_PAUSE || n->kind == N_READ_BYTE)
            invalidate(p,s,false);
        forget_writes(p, s, n->left);
        forget_writes(p, s, n->right);
        forget_writes(p, s, n->args);
        forget_writes(p, s, n->body);
        forget_writes(p, s, n->other);
    }
}
static Term *expression(Proof *p, State *s, Node *n);
static void postconditions(Proof *p, State s, Term *result);

static Tagged *tagged(Proof *p, Term *value, Type *type) {
    Tagged **bucket = &p->tags[((uintptr_t)value >> 4) & 255];
    for (Tagged *t=*bucket; t; t=t->next)
        if (t->value == value) return t;
    Tagged *t = arena_alloc(&p->store, sizeof *t);
    t->value = value;
    t->success = fresh(&p->store, NULL);
    t->payload[1] = fresh(&p->store, type->elem);
    if (type->error) t->payload[0] = fresh(&p->store, type->error);
    t->next = *bucket;
    *bucket = t;
    return t;
}

static Term *variant(Proof *p, Type *type, bool ok, Term *payload) {
    Term *v = fresh(&p->store, type);
    Tagged *t = tagged(p,v,type);
    t->success = number(&p->store, ok);
    t->payload[ok] = payload;
    return v;
}

static Term *propagate(Proof *p, State *s, Node *n) {
    Term *operand = expression(p,s,n->left);
    Tagged *t = tagged(p,operand,n->left->type);
    Verdict v = expired(p) ? UNKNOWN : decide(s->facts,t->success);
    if (!s->dead && v != PROVED) {
        State failure = *s;
        learn(p,&failure,n,t->success,false);
        Term *result = variant(p,p->fn->type->elem,false,t->payload[0]);
        postconditions(p,failure,result);
    }
    if (v == REFUTED) s->dead = true;
    learn(p,s,n,t->success,true);
    return t->payload[1];
}

static Term *checked(Proof *p, State *s, Node *n, Term *value) {
    Term *test = fits(&p->store, n->type, value);
    obligation(p, s, n, n->kind == N_CAST ? "cast" : "overflow", test);
    /* Normal continuation is guarded even when this was not proved. */
    learn(p, s, NULL, test, true);
    return value;
}

static Term *binary(Proof *p, State *s, Node *n) {
    Context *c = &p->store;
    const char *op = n->name;
    Term *a = expression(p, s, n->left);
    if (!strcmp(op, "&&") || !strcmp(op, "||")) {
        bool and_op = *op == '&';
        State right = *s;
        if (!expired(p) && decide(s->facts, a) == (and_op ? REFUTED : PROVED))
            return number(c, !and_op);
        learn(p, &right, n->left, a, and_op);
        Term *b = expression(p, &right, n->right);
        if (right.dead) {
            if (!expired(p) && decide(s->facts,a) == (and_op ? PROVED : REFUTED))
                s->dead = true;
            learn(p,s,n->left,a,!and_op);
            return number(c,!and_op);
        }
        /* The right side may have mutated a borrowed variable. */
        if (right.vars != s->vars) forget_writes(p, s, n->right);
        return combine(c, and_op ? S_AND : S_OR, a, b);
    }
    Term *b = expression(p, s, n->right);
    if (!strcmp(op, "==")) return combine(c, S_EQ, a, b);
    if (!strcmp(op, "!=")) return combine(c, S_NOT, combine(c, S_EQ, a, b), NULL);
    if (!strcmp(op, "<=")) return combine(c, S_LE, a, b);
    if (!strcmp(op, ">=")) return combine(c, S_LE, b, a);
    if (*op == '<') return combine(c, S_LT, a, b);
    if (*op == '>') return combine(c, S_LT, b, a);
    if (*op == '/' || *op == '%') {
        Term *z = number(c, 0);
        Term *nonzero = combine(c, S_NOT, combine(c, S_EQ, b, z), NULL);
        obligation(p, s, n, "nonzero divisor", nonzero);
        learn(p, s, NULL, nonzero, true);
        if (n->type->is_signed) {
            Term *lowest = combine(c, S_EQ, a, minimum(c, n->type));
            Term *minus_one = combine(c, S_EQ, b, literal(c, n->type, UINT64_MAX));
            Term *safe = combine(c, S_NOT, combine(c, S_AND, lowest, minus_one), NULL);
            obligation(p, s, n, "division overflow", safe);
            learn(p, s, NULL, safe, true);
        }
        Term *q = combine(c, *op == '/' ? S_DIV : S_REM, a, b);
        /* Truncated division by a positive integer cannot increase a
         * nonnegative dividend. Keeping q <= a is crucial when a = hi-lo. */
        if (!expired(p) && decide(s->facts, combine(c, S_LE, z, a)) == PROVED &&
            decide(s->facts, combine(c, S_LT, z, b)) == PROVED) {
            learn(p, s, NULL, combine(c, S_LE, z, q), true);
            learn(p, s, NULL, combine(c, S_LE, q, a), true);
            if (*op == '%') learn(p, s, NULL, combine(c, S_LT, q, b), true);
            /* With a nonempty interval, halving its length selects an
               element strictly before the exclusive upper bound. */
            else if (decide(s->facts, combine(c, S_LT, z, a)) == PROVED &&
                     decide(s->facts, combine(c, S_LT, number(c, 1), b)) == PROVED)
                learn(p, s, NULL, combine(c, S_LT, q, a), true);
        }
        return q;
    }
    /* Both evaluated operands already fit their unsigned machine type.
       Subtracting a nonnegative operand can only cross its lower bound. */
    if (*op == '-' && !n->type->is_signed) {
        Term *safe = combine(c, S_LE, b, a);
        obligation(p, s, n, "overflow", safe);
        learn(p, s, NULL, safe, true);
        return combine(c, S_SUB, a, b);
    }
    SymbolOp k = *op == '+' ? S_ADD : *op == '-' ? S_SUB : S_MUL;
    return checked(p, s, n, combine(c, k, a, b));
}

static Term *length(Proof *p, Type *t, Term *base) {
    if (t->kind == TY_ARRAY) return number(&p->store, t->length);
    /* A slice term denotes its length. */
    return base;
}

/* Propagation may return from the callee. Keep it in its own proof
 * context even in a body containing just a single return expression. */
static bool propagates(Node *list) {
    for (Node *n=list; n; n=n->next) {
        if (n->kind == N_LAMBDA) continue;
        if (n->kind == N_TRY || propagates(n->left) || propagates(n->right) ||
            propagates(n->args)) return true;
    }
    return false;
}

/* A normal synchronous return or a successful await has already passed
 * the callee's postcondition guards. The caller can learn their predicates. */
static void completed(Proof *p, State *s, Node *signature, Binding *parameters,
                      Term *result, Node *at) {
    State args = *s;
    args.vars = parameters;
    bind(p,&args,NULL,result);
    for (Node *q=signature->clauses; q; q=q->next) if (q->kind == N_ENSURES) {
        Term *test = expression(p,&args,q->left);
        learn(p,&args,at,test,true);
    }
    s->facts = args.facts;
}

static Term *create_task(Proof *p, Node *at, Node *signature, Binding *parameters) {
    Term *handle = fresh(&p->store,at->type);
    Pending **bucket = &p->pending[((uintptr_t)handle >> 4) & 255];
    Pending *task = arena_alloc(&p->store,sizeof *task);
    *task = (Pending){handle,signature,parameters,*bucket};
    *bucket = task;
    return handle;
}

static Term *await_task(Proof *p, State *s, Node *n) {
    Term *handle = expression(p,s,n->left);
    Term *value = fresh(&p->store,n->type);
    if (s->dead) return value;
    invalidate(p,s,false);
    for (Pending *t=p->pending[((uintptr_t)handle >> 4) & 255]; t; t=t->next) {
        if (t->handle != handle) continue;
        completed(p,s,t->signature,t->parameters,value,n);
        return value;
    }
    /* Invalidation or a control-flow join lost the task's identity. */
    obligation(p,s,n,"await target",NULL);
    return value;
}

static Term *call(Proof *p, State *s, Node *n) {
    Context *c = &p->store;
    Node *callee = n->left;
    if (callee->kind == N_ID && !callee->binding) {
        Term *args[3] = {NULL};
        unsigned count = 0;
        for (Node *a = n->args; a; a = a->next) {
            Term *v = expression(p, s, a);
            if (count < 3) args[count++] = v;
        }
        if (!strcmp(callee->name, "alloc")) obligation(p, s, n, "allocation", NULL);
        if (count == 3) {
            Term *len = length(p, n->args->type, args[0]);
            Term *test = combine(c, S_AND, combine(c, S_LE, args[1], args[2]),
                                combine(c, S_LE, args[2], len));
            obligation(p, s, n, "view bounds", test);
            return combine(c, S_SUB, args[2], args[1]);
        }
        return fresh(c, n->type);
    }
    expression(p, s, callee);
    Node *target = callee->binding;
    bool direct = target && target->kind == N_FUNC;
    Node *signature = direct ? target : callee->type->decl;
    Node *param = signature->params;
    State args = {0};
    for (Node *a = n->args; a; a = a->next) {
        Term *value = expression(p, s, a);
        bind(p, &args, param, value);
        param = param->next;
    }
    if (s->dead) return fresh(c,n->type);
    if (n->type->kind == TY_TASK) obligation(p,s,n,"task allocation",NULL);
    args.facts = s->facts;
    args.path = s->path;
    for (Node *q = signature->clauses; q; q = q->next) if (q->kind == N_REQUIRES) {
        Term *test = expression(p, &args, q->left);
        obligation(p, &args, n, "requires", test);
        learn(p, &args, n, test, true);
    }
    if (!direct) obligation(p, s, n, "indirect call", NULL);
    if (n->type->kind == TY_TASK) {
        /* Only argument evaluation, preconditions and frame storage occur
         * at creation. Never inline a cold body's return or import ensures. */
        s->facts = args.facts;
        return create_task(p,n,signature,args.vars);
    }
    if (may_write(callee)) invalidate(p,s,true);
    Term *result = fresh(c, n->type);
    /* Specialize a leaf return expression. No unfolding of recursion. */
    Node *stmt = direct && target->body ? target->body->body : NULL;
    if (stmt && stmt->kind == N_RETURN && stmt->left && !target->effects &&
        !p->depth && target != p->fn && !propagates(stmt->left)) {
        ++p->depth;
        result = expression(p, &args, stmt->left);
        --p->depth;
    } else if (p->terminating && (!direct || !(target->flags & F_TERMINATES)))
        obligation(p, s, n, "call termination", NULL);
    s->facts = args.facts;
    completed(p,s,signature,args.vars,result,n);
    return result;
}

static Term *expression(Proof *p, State *s, Node *n) {
    Context *c = &p->store;
    if (!n || s->dead) return fresh(c, NULL);
    switch (n->kind) {
    case N_VARIANT: {
        Term *v = n->args ? expression(p,s,n->args) : NULL;
        return variant(p,n->type,n->value != 0,v);
    }
    case N_TRY: return propagate(p,s,n);
    case N_AWAIT: return await_task(p,s,n);
    case N_SPAWN:
        /* Spawn transfers the cold handle. Only a join exposes the result. */
        return expression(p,s,n->left);
    case N_CANCEL:
        /* Requesting cancellation leaves the join handle live. */
        expression(p,s,n->args);
        break;
    case N_CANCELLED:
        /* Each observation sees the current request, even across resumes. */
        break;
    case N_READ_BYTE:
        invalidate(p,s,false);
        break;
    case N_PAUSE:
        if (n->left) {
            /* A task can resume at any virtual time. The runtime checks
             * that a timer deadline still fits in the unsigned clock. */
            static Type clock_type = {.kind=TY_INT,.bits=64};
            Term *ticks = expression(p,s,n->left);
            Term *now = fresh(c,&clock_type);
            Term *limit = combine(c,S_SUB,number(c,UINT64_MAX),ticks);
            obligation(p,s,n,"timer deadline",combine(c,S_LE,now,limit));
        }
        invalidate(p,s,false);
        break;
    case N_BORROW_FN:
        /* Constructing a shared callback reference does not invoke it. */
        expression(p,s,n->args);
        break;
    case N_INT: case N_BOOL: return literal(c, n->type, n->value);
    case N_ID: return lookup(p, s, n);
    case N_BINARY: return binary(p, s, n);
    case N_CALL: return call(p, s, n);
    case N_CAST: return checked(p, s, n, expression(p, s, n->left));
    case N_UNARY: {
        Term *a = expression(p, s, n->left);
        if (n->type->kind == TY_TASK || n->type->kind == TY_JOIN) return a;
        if (*n->name == '!') return combine(c, S_NOT, a, NULL);
        if (*n->name == '-') return checked(p, s, n, combine(c, S_SUB, number(c, 0), a));
        break;
    }
    case N_DOT:
        if (n->binding && (n->binding->kind == N_CONST || n->binding->kind == N_MEMBER))
            return lookup(p, s, n);
        if (!n->binding && !strcmp(n->name, "len"))
            return length(p, n->left->type, expression(p, s, n->left));
        expression(p, s, n->left);
        break;
    case N_INDEX: {
        Term *a = expression(p, s, n->left);
        Term *index = expression(p, s, n->right);
        obligation(p, s, n, "index bounds", combine(c, S_LT, index, length(p, n->left->type, a)));
        break;
    }
    case N_RECORD: case N_ARRAY:
        for (Node *a = n->args; a; a = a->next)
            expression(p, s, a->kind == N_INIT ? a->left : a);
        break;
    default: break;
    }
    return fresh(c, n->type);
}

static void assertion(Proof *p, State *s, Node *n, const char *kind) {
    Term *test = expression(p, s, n->left);
    obligation(p, s, n, kind, test);
    learn(p, s, n, test, true);
}

static void postconditions(Proof *p, State s, Term *result) {
    if (s.dead) return;
    s.vars = p->entry;
    bind(p,&s,NULL,result);
    for (Node *q=p->fn->clauses; q; q=q->next)
        if (q->kind == N_ENSURES) assertion(p,&s,q,"ensures");
}

static void block(Proof *p, State *s, Node *block_node, Loop *loop);

static void backedge(Proof *p, State s, Loop *loop) {
    loop->repeats = true;
    for (Node *q = loop->node->clauses; q; q = q->next)
        if (q->kind == N_INVARIANT) assertion(p, &s, q, "invariant preservation");
    if (!loop->variant) return;
    p->required = true;
    Term *after = expression(p, &s, loop->variant->left);
    obligation(p, &s, loop->variant, "decreases", combine(&p->store, S_LT, after, loop->before));
    p->required = false;
}

static void iteration(Proof *p, State *s, Node *n) {
    Loop loop = {.node = n};
    State initial = *s, header = *s;
    forget_writes(p, &header, n->left);
    forget_writes(p, &header, n->body);
    for (Node *q = n->clauses; q; q = q->next) {
        if (q->kind == N_INVARIANT) {
            assertion(p, &initial, q, "invariant entry");
            /* A runtime guard precedes the test on every visit. */
            Term *pred = expression(p, &header, q->left);
            learn(p, &header, q, pred, true);
        } else if (q->kind == N_DECREASES) loop.variant = q;
    }
    if (loop.variant) {
        p->required = true;
        loop.before = expression(p, &header, loop.variant->left);
        p->required = false;
    }
    Term *test = expression(p, &header, n->left);
    State body = header;
    learn(p, &body, n->left, test, true);
    if (expired(p) || decide(header.facts, test) != REFUTED) {
        block(p, &body, n->body, &loop);
        if (!body.dead) backedge(p, body, &loop);
    }
    if (p->terminating && !loop.variant && loop.repeats)
        obligation(p, s, n, "loop termination", NULL);
    *s = loop.breaks ? (State){0} : header;
    if (!loop.breaks) learn(p, s, n->left, test, false);
}

static void branch(Proof *p, State *s, Node *n, Loop *loop) {
    Term *test = expression(p, s, n->left);
    State yes = *s, no = *s;
    learn(p, &yes, n->left, test, true);
    learn(p, &no, n->left, test, false);
    Verdict v = expired(p) ? UNKNOWN : decide(s->facts, test);
    if (v == REFUTED) yes.dead = true;
    else block(p, &yes, n->body, loop);
    if (v == PROVED) no.dead = true;
    else if (n->other) block(p, &no, n->other, loop);
    if (yes.dead) *s = no;
    else if (no.dead) *s = yes;
    else if (yes.vars != no.vars) {
        forget_writes(p, s, n->body);
        forget_writes(p, s, n->other);
    }
}

static void match(Proof *p, State *s, Node *n, Loop *loop) {
    Term *value = expression(p,s,n->left);
    if (s->dead) return;
    Tagged *t = tagged(p,value,n->left->type);
    Verdict v = expired(p) ? UNKNOWN : decide(s->facts,t->success);
    State arms[2] = {*s,*s};
    for (Node *a=n->args; a; a=a->next) {
        bool ok = a->value != 0;
        State *arm = &arms[ok];
        if (v == (ok ? REFUTED : PROVED)) {
            arm->dead = true;
            continue;
        }
        learn(p,arm,a,t->success,ok);
        if (a->params) bind(p,arm,a->params,t->payload[ok]);
        block(p,arm,a->body,loop);
    }
    if (arms[0].dead) *s = arms[1];
    else if (arms[1].dead) *s = arms[0];
    else if (arms[0].vars != arms[1].vars) forget_writes(p,s,n->args);
}

static void block(Proof *p, State *s, Node *block_node, Loop *loop) {
    for (Node *n = block_node->body; n && !s->dead; n = n->next) {
        switch (n->kind) {
        case N_LOCAL: {
            Term *v = expression(p, s, n->left);
            bind(p, s, n, v);
            break;
        }
        case N_ASSIGN: {
            expression(p, s, n->left);
            Term *v = expression(p, s, n->right);
            if (n->left->kind == N_ID) bind(p, s, n->left->binding, v);
            else if (!element_store(n->left)) invalidate(p,s,true);
            break;
        }
        case N_EXPR: expression(p, s, n->left); break;
        case N_BLOCK: block(p, s, n, loop); break;
        case N_ARENA: case N_SCOPE: block(p, s, n->body, loop); break;
        case N_IF: branch(p, s, n, loop); break;
        case N_MATCH: match(p, s, n, loop); break;
        case N_WHILE: iteration(p, s, n); break;
        case N_BREAK: case N_CONTINUE:
            /* The checker already rejects jumps outside loops. Fail closed
             * if an invalid control-flow tree ever reaches verification. */
            if (!loop) {
                p->ctx->failed = true;
                return;
            }
            if (n->kind==N_BREAK) loop->breaks = true;
            else backedge(p,*s,loop);
            s->dead = true;
            break;
        case N_CHECK: assertion(p, s, n, "check"); break;
        case N_PROVE:
            p->required = true;
            assertion(p, s, n, "prove");
            p->required = false;
            break;
        case N_RETURN: {
            Term *v = expression(p, s, n->left);
            postconditions(p,*s,v);
            s->dead = true;
            break;
        }
        default: break;
        }
    }
}

/* Traverse lambdas separately, including those nested in dead branches.
 * Ordinary builds need symbolic execution only for mandatory directives. */
static void function(Proof *p, Node *fn, Node *old);
static bool scan(Proof *p, Node *nodes, bool *leaf) {
    bool mandatory = false;
    for (Node *n = nodes; n; n = n->next) {
        if (n->kind == N_LAMBDA) { *leaf = false; function(p, n, NULL); continue; }
        if (n->kind == N_CALL || n->kind == N_AWAIT || n->kind == N_PAUSE ||
            n->kind == N_SPAWN || n->kind == N_CANCEL || n->kind == N_CANCELLED ||
            n->kind == N_READ_BYTE) *leaf = false;
        if (n->kind == N_AWAIT || n->kind == N_PAUSE || n->kind == N_READ_BYTE)
            ++p->suspensions;
        if (n->kind == N_PROVE || n->kind == N_DECREASES) mandatory = true;
        mandatory |= scan(p, n->left, leaf);
        mandatory |= scan(p, n->right, leaf);
        mandatory |= scan(p, n->args, leaf);
        mandatory |= scan(p, n->body, leaf);
        mandatory |= scan(p, n->other, leaf);
        mandatory |= scan(p, n->clauses, leaf);
    }
    return mandatory;
}
/* A totality promise may rely on other total functions, but never a
 * recursive chain of such promises. Bound both traversal and stack use. */
typedef struct Path {
    Node *fn;
    struct Path *parent;
} Path;
static bool acyclic(Node *list, Path *path, unsigned depth, int *budget) {
    if (depth > 512) return false;
    for (Node *n = list; n; n = n->next) {
        if (--*budget < 0) return false;
        if (n->kind == N_LAMBDA) continue;
        if (n->kind == N_CALL) {
            Node *target = n->left->binding;
            if (target && target->kind == N_FUNC) {
                for (Path *f = path; f; f = f->parent)
                    if (f->fn == target) return false;
                Path nested = {target, path};
                if (!acyclic(target->body, &nested, depth + 1, budget)) return false;
            }
        }
        if (!acyclic(n->left, path, depth+1, budget) ||
            !acyclic(n->right, path, depth+1, budget) ||
            !acyclic(n->body, path, depth+1, budget) ||
            !acyclic(n->other, path, depth+1, budget) ||
            !acyclic(n->args, path, depth+1, budget)) return false;
    }
    return true;
}
static void function(Proof *p, Node *fn, Node *old) {
    bool leaf = true;
    bool mandatory = scan(p, fn->body, &leaf);
    p->terminating = (fn->flags & F_TERMINATES) != 0;
    if (fn->flags & F_ASYNC) {
        ++p->asynchronous;
        if (p->terminating) {
            diagnose(p->ctx,fn->span,"E0700","Async termination requires scheduler progress");
            return;
        }
    }
    if (p->ctx->host && fn->name && !strncmp(fn->name, "io_", 3) &&
        (fn->clauses || p->terminating || mandatory)) {
        diagnose(p->ctx, fn->span, "E0700", "Cannot verify contracts for a replaced host function");
        return;
    }
    if (!mandatory && !p->terminating && !p->strict && !p->out) return;
    /* A call-free declaration has no dependency on other function bodies.
     * The driver has already compared imports, contracts, constants, effects,
     * type layouts and signatures for the entire generation. Reconfirm the
     * declaration bytes; fresh reports and failed candidates never reuse. */
    if (leaf && old && !fn->generic_origin && !old->generic_origin && !p->strict && !p->out && p->limit < 0) {
        Span a = fn->span, b = old->span;
        if (a.end - a.start == b.end - b.start &&
            !memcmp(a.source->data + a.start, b.source->data + b.start, a.end - a.start)) {
            ++p->ctx->proof_reused;
            return;
        }
    }
    p->fn = fn;
    p->noted_instance = false;
    p->ordinal = 0;
    ++p->functions;
    unsigned failed = p->unknown + p->refuted;
    State s = {0};
    if (p->terminating && !leaf) {
        Path root = {fn, NULL};
        int budget = 50000;
        if (!acyclic(fn->body, &root, 0, &budget))
            obligation(p, &s, fn, "acyclic call graph", NULL);
    }
    for (Node *a = fn->params; a; a = a->next)
        bind(p, &s, a, fresh(&p->store, a->type));
    p->entry = s.vars;
    for (Node *q = fn->clauses; q; q = q->next) if (q->kind == N_REQUIRES) {
        Term *test = expression(p, &s, q->left);
        bool impossible = !expired(p) && decide(s.facts, test) == REFUTED;
        learn(p, &s, q, test, true);
        if (impossible || (!expired(p) && infeasible(s.facts))) {
            record(p, s, q, "infeasible precondition", REFUTED, false);
            break;
        }
    }
    block(p, &s, fn->body, NULL);
    if (!s.dead) postconditions(p,s,NULL);
    if (p->terminating) {
        bool ok = !expired(p) && failed == p->unknown + p->refuted;
        if (ok) ++p->total;
        record(p, s, fn, "termination", ok ? PROVED : UNKNOWN, true);
    }
    memset(p->tags,0,sizeof p->tags);
    memset(p->pending,0,sizeof p->pending);
    context_free(&p->store);
}
void verify(Context *ctx, Context *previous, bool strict, long timeout_ms, FILE *report, bool json) {
    Proof p = {.ctx = ctx, .out = report, .strict = strict, .start = clock(), .limit = timeout_ms};
    if (json && report) append(&p, ",\"obligations\":[");
    Module *prev = previous ? previous->modules : NULL;
    for (Module *m = ctx->modules; m; m = m->next) {
        Node *old = prev ? prev->decls : NULL;
        for (Node *d = m->decls; d; d = d->next) {
            if (d->kind == N_FUNC && d->body) function(&p, d, old);
            if (old) old = old->next;
        }
        if (prev) prev = prev->next;
    }
    if (p.json) {
        append(&p, "],\"strict\":%s,\"timeout\":%s,\"proved\":%u,\"unknown\":%u,\"refuted\":%u",
               strict ? "true" : "false", p.timeout ? "true" : "false",
               p.count - p.unknown - p.refuted, p.unknown, p.refuted);
        if (p.asynchronous)
            append(&p,",\"progress\":{\"status\":\"unknown\",\"asyncFunctions\":%u,\"suspensionPoints\":%u}",
                   p.asynchronous,p.suspensions);
        append(&p, ",\"termination\":{\"proved\":%u,\"functions\":%u},\"dependencies\":[",
               p.total, p.functions);
        for (Module *m = ctx->modules; m; m = m->next)
            append(&p, "%s\"%s\"", m == ctx->modules ? "" : ",", m->name);
        append(&p, "]");
        ctx->json_fields = p.json;
    } else if (report) {
        if (p.asynchronous)
            fprintf(report,"Scheduler progress unknown (%u async functions, %u suspension points)\n",
                    p.asynchronous,p.suspensions);
        fprintf(report, "%u proved, %u unknown, %u refuted%s\n",
                p.count - p.unknown - p.refuted, p.unknown, p.refuted,
                p.timeout ? " (timeout)" : "");
    }
}
