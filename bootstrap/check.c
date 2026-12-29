#include "sema.h"
#include "decimal.h"
#include "numerical.h"
#include "semantic_cache.h"
#include <errno.h>
#include <setjmp.h>
#include <stdlib.h>
#include <string.h>

#define EACH(n, list) for (Node *n = (list); n; n = n->next)
#define IS(s, t) (strcmp((s), (t)) == 0)
#define FAIL(n, code, ...) do { diagnose(c->ctx, (n)->span, code, __VA_ARGS__); longjmp(c->stop, 1); } while (0)
#define BAD(n, ...) FAIL(n, "E0400", __VA_ARGS__)
#define RESOURCE(n, ...) FAIL(n, "E0500", __VA_ARGS__)

/* Index positions match the bit values in sema.h and metadata emission. */
const char *const effect_names[] = {
    "alloc", "external", "block", "suspend", "spawn", "io", "clock",
    "random", "foreign", NULL
};

static Type primitives[] = {
    { .kind=TY_VOID, .name="void" },
    { .kind=TY_BOOL, .name="bool", .bits=1 },
#define INT_TYPE(prefix,b,sign) { .kind=TY_INT, .name=#prefix #b, .bits=b, .is_signed=sign }
    INT_TYPE(i,32,true), INT_TYPE(u,32,false),
    { .kind=TY_INT, .name="usize", .bits=64 },
    { .kind=TY_INT, .name="isize", .bits=64, .is_signed=true },
    INT_TYPE(i,8,true), INT_TYPE(i,16,true), INT_TYPE(i,64,true),
    INT_TYPE(u,8,false), INT_TYPE(u,16,false), INT_TYPE(u,64,false),
    { .kind=TY_FLOAT, .name="f32", .bits=32 },
    { .kind=TY_FLOAT, .name="f64", .bits=64 },
};
#define VOID (&primitives[0])
#define BOOL (&primitives[1])
#define I32 (&primitives[2])
#define U32 (&primitives[3])
#define USIZE (&primitives[4])
#define U8 (&primitives[9])
#define U64 (&primitives[11])
#define F32 (&primitives[12])
#define F64 (&primitives[13])

static bool numeric(Type *t) {
    return t && (t->kind == TY_INT || t->kind == TY_FLOAT);
}

typedef struct Symbol {
    Node *decl;
    struct Symbol *next;
} Symbol;

typedef struct Symbols {
    Symbol *buckets[1021];
    struct Symbols *by_template;
    Node *last_instance;
} Symbols;

typedef struct Edge {
    EffectSummary *caller;
    const EffectSummary *callee;
    struct Edge *next;
} Edge;

typedef struct Conversion {
    Node *at;
    const EffectSummary *source;
    unsigned required;
    struct Conversion *next;
} Conversion;

typedef struct {
    Context *ctx;
    /* Only global and specialization indexes survive in Module.symbols.
     * Local scopes, work lists and effect edges die with the checker. */
    Context temporary;
    jmp_buf stop;
    Symbol *locals, *functions, *contracts;
    Symbols *added; /* new global names in the current module only */
    Edge *edges;
    Conversion *conversions;
    Node *fn, *region, *auto_initializer;
    Symbol *queue, *queue_tail;
    Node *instance;
    unsigned specializations, expanded;
    NodeKind clause;
    unsigned loops, scopes, depth, eval_depth;
} Checker;

static Type *resolve(Checker *c, Node *n);
static Type *expr(Checker *c, Node *n, Type *expected);
static void function(Checker *c, Node *n);
static void checked_body(Checker *c, Node *d, const Node *old, const SemanticChanges *changes);
static uint64_t constant(Checker *c, Node *n);
static bool block(Checker *c, Node *n);
static void contract(Checker *c, Node *fn);

static Type *type(Checker *c, TypeKind kind, const char *name) {
    Type *t = arena_alloc(c->ctx, sizeof *t);
    t->kind = kind;
    t->name = name;
    return t;
}

/* A long chain of preceding aliases can have shallow parser and resolver
 * stacks but deep layout/comparison walks. Count the resolved edges too. */
static void include_type(Checker *c, Node *at, Type *parent, Type *child) {
    if (child->depth >= 256) BAD(at,"Resolved type nesting limit exceeded");
    if (parent->depth <= child->depth) parent->depth = child->depth + 1;
}

static bool callback_ref(const Type *t) {
    return t->kind == TY_FN && t->representation == CALL_BORROWED;
}

static bool borrowed(Type *t) {
    return (t->kind == TY_PTR && !(t->flags & F_OWN)) || t->kind == TY_SLICE || callback_ref(t);
}

static bool owner(Type *t) {
    return t->kind == TY_PTR && (t->flags & F_OWN);
}

static bool is_tagged(const Type *t) {
    return t && (t->kind == TY_OPTION || t->kind == TY_RESULT);
}

static bool closure(const Type *t) {
    return t->kind == TY_FN && t->representation == CALL_CLOSURE;
}

static void storable(Checker *c, Node *n, Type *t) {
    if (t == VOID || t->kind == TY_ARENA) BAD(n, "Expected a value");
    if (task_handle(t)) RESOURCE(n,"Task and join handles cannot escape a local binding");
    if (owner(t) || borrowed(t) || closure(t))
        RESOURCE(n, "Owners, borrows and capturing closures cannot be stored here");
}

static bool intrinsic(const char *s) {
    return IS(s,"alloc") || IS(s,"free") || IS(s,"view") || IS(s,"view_mut");
}

static const char *short_name(Node *n) {
    const char *p = n->kind == N_IMPORT ? strrchr(n->name, '.') : NULL;
    return p ? p+1 : n->name;
}

static Symbol **slot(Symbols *table, const char *name) {
    unsigned h = 0;
    while (*name) h = h * 31 + (unsigned char)*name++;
    return &table->buckets[h % 1021];
}

static Symbol **bucket(const Module *m, const char *name) {
    return slot(m->symbols,name);
}

static Node *find(Symbol *s, const char *name) {
    for (; s; s = s->next)
        if (IS(short_name(s->decl), name)) return s->decl;
    return NULL;
}

const Node *semantic_global(const Module *m, const char *name) {
    return find(*bucket(m,name),name);
}

static void push(Context *ctx, Symbol **head, Node *n) {
    Symbol *s = arena_alloc(ctx, sizeof *s);
    s->decl = n;
    s->next = *head;
    *head = s;
}

static Node *lookup(Checker *c, Module *m, const char *name) {
    Node *local = find(c->locals, name);
    return local ? local : find(*bucket(m, name), name);
}

static void bind(Checker *c, Node *n, bool global) {
    if (n->flags & F_C_IMPORT) c->ctx->has_c_imports=true;
    if (!n->name) return;
    const char *s = short_name(n);
    if (c->instance) {
        EACH(t,node_extra(node_extra(c->instance)->generic_origin)->type_params)
            if (IS(s,t->name)) FAIL(n,"E0302","Name '%s' shadows a type parameter",s);
    }
    /* f32 and f64 are contextual so existing generated value names
     * remain valid. Never let a type declaration silently hide one. */
    bool type_name = n->kind==N_ALIAS || n->kind==N_STRUCT || n->kind==N_ENUM;
    if ((type_name && (IS(s,"f32") || IS(s,"f64"))) ||
        intrinsic(s) || IS(s,"result") || lookup(c,node_module(n),s))
        FAIL(n,"E0302","Name '%s' is reserved or already visible",s);
    if (global) push(c->ctx,bucket(node_module(n),s),n);
    else push(&c->temporary,&c->locals,n);
}

static Node *qualified(Checker *c, Node *n, Node *qual, const char *name) {
    if (!qual || qual->kind != N_IMPORT || !node_extra(qual)->detail.imported)
        FAIL(n,"E0301","Expected an imported module");
    Node *d = find(*bucket(node_extra(qual)->detail.imported,name), name);
    if (!d || !(d->flags & F_PUB)) FAIL(n,"E0301","Unknown public name '%s'",name);
    return d;
}

static Node *named(Checker *c, Node *n) {
    char *s = n->name, *dot = strchr(s,'.');
    Node *d;
    if (dot) {
        char *part = arena_str(&c->temporary, s);
        part[dot-s] = '\0';
        d = qualified(c, n, lookup(c,node_module(n),part), dot+1);
    } else d = lookup(c,node_module(n),s);
    if (!d) FAIL(n,"E0301","Unknown name '%s'",s);
    return d;
}

static Node *member(Checker *c, Node *n, Type *t) {
    EACH(f, node_extra(t->decl)->params) if (IS(f->name,n->name)) return f;
    FAIL(n,"E0301","Unknown member '%s' of %s",n->name,t->name);
}

/* Alias expansion can form a DAG. Remember successful comparisons during
 * one conversion, so repeated fn(A,A) or Result<A,A> nodes stay tractable. */
typedef struct { const Type *a, *b; } Match;
typedef struct {
    Match matches[256];
    unsigned used, calls;
} Comparison;

static bool compare_types(Comparison *m, const Type *a, const Type *b);

/* Contracts are positional. Constants and enum members have declaration identity. */
static bool equal_expr(Comparison *m, Node *a, Node *b) {
    if (!a || !b) return a == b;
    if (a->kind != b->kind || !compare_types(m,a->type,b->type)) return false;
    if (a->binding != b->binding) {
        if (!a->binding || !b->binding || a->binding->kind != N_PARAM ||
            b->binding->kind != N_PARAM || a->binding->index != b->binding->index)
            return false;
    }
    if (a->kind == N_INT || a->kind == N_FLOAT || a->kind == N_BOOL) return a->value == b->value;
    if (a->kind != N_ID && a->name && (!b->name || !IS(a->name,b->name))) return false;
    if (a->kind == N_FLOAT_BUILTIN) {
        Node *x=a->args, *y=b->args;
        for (; x && y; x=x->next, y=y->next)
            if (!equal_expr(m,x,y)) return false;
        return !x && !y;
    }
    return equal_expr(m,a->left,b->left) && equal_expr(m,a->right,b->right);
}

static bool invocation(Comparison *m, const Type *a, const Type *b) {
    if ((a->flags ^ b->flags) & F_ASYNC) return false;
    if (!compare_types(m,a->elem,b->elem)) return false;
    Node *x = node_extra(a->decl)->params, *y = node_extra(b->decl)->params;
    for (; x && y; x=x->next,y=y->next)
        if (!compare_types(m,x->type,y->type)) return false;
    if (x || y) return false;
    x = node_extra(a->decl)->clauses;
    y = node_extra(b->decl)->clauses;
    for (; x && y; x=x->next,y=y->next)
        if (x->kind==N_ACCURACY || y->kind==N_ACCURACY ||
            x->kind != y->kind || !equal_expr(m,x->left,y->left)) return false;
    return !x && !y;
}

static bool signature(Comparison *m, const Type *a, const Type *b) {
    if (a->representation != b->representation) return false;
    if (closure(a)) return a->decl == b->decl;
    return invocation(m,a,b);
}

static bool compare_types(Comparison *m, const Type *a, const Type *b) {
    if (++m->calls > 1000000) return false;
    if (a == b) return true;
    if (!a || !b || a->kind != b->kind || a->flags != b->flags) return false;
    switch (a->kind) {
    case TY_OPTION: case TY_RESULT: case TY_FN:
        for (unsigned i=0; i<m->used && i<256; i++)
            if (m->matches[i].a == a && m->matches[i].b == b) return true;
        if (a->kind == TY_FN) {
            if (a->effects.declared != b->effects.declared || !signature(m,a,b)) return false;
        } else if (!compare_types(m,a->elem,b->elem) || !compare_types(m,a->error,b->error))
            return false;
        m->matches[m->used++ % 256] = (Match){a,b};
        return true;
    case TY_ARRAY: case TY_PTR: case TY_SLICE:
        return a->length == b->length && compare_types(m,a->elem,b->elem);
    default: return false; /* primitive types are interned, records and enums nominal */
    }
}

bool same_type(const Type *a, const Type *b) {
    if (a == b) return true;
    Comparison m;
    m.used = m.calls = 0;
    return compare_types(&m,a,b);
}

/* Check aggregate size independently of host integer wrap. Scalar slots are
 * at most eight bytes. The native target cannot address more than PTRDIFF_MAX. */
static uint64_t storage(Checker *c, Node *at, Type *t) {
    if (is_tagged(t)) return t->size_bytes;
    if (t->kind == TY_ARRAY) {
        uint64_t size = storage(c,at,t->elem);
        if (t->length > INT64_MAX / size) BAD(at,"Array size overflows target address space");
        return size * t->length;
    }
    if (t->kind == TY_STRUCT) {
        if (t->decl->value) return t->decl->value;
        uint64_t size = 0;
        EACH(f,node_extra(t->decl)->params) {
            uint64_t field = storage(c,at,f->type);
            if (field > INT64_MAX - size) BAD(at,"Record size overflows target address space");
            size += field;
        }
        return t->decl->value = size ? size : 8;
    }
    /* Only thin, one-cell callable values may occur in aggregate storage. */
    return 8;
}

static uint64_t decimal(Checker *c, Node *n, const char *digits) {
    errno = 0;
    unsigned long long v = strtoull(digits,NULL,10);
    if (errno == ERANGE || v > UINT64_MAX) FAIL(n,"E0401","Integer is out of range");
    return (uint64_t)v;
}

static void unique_fields(Checker *c, Node *n) {
    unsigned i=0;
    EACH(p,node_extra(n)->params) {
        p->index = i++;
        if (!p->name) continue;
        for (Node *q=node_extra(n)->params; q != p; q=q->next)
            if (q->name && IS(p->name,q->name)) FAIL(p,"E0302","Duplicate name '%s'",p->name);
    }
}

static Type *tagged(Checker *c, Node *at, Type *success, Type *error) {
    Type *t = type(c,error ? TY_RESULT : TY_OPTION,error ? "Result" : "Option");
    t->elem = success;
    t->error = error;
    storable(c,at,success);
    include_type(c,at,t,success);
    uint64_t payload = storage(c,at,success);
    if (error) {
        storable(c,at,error);
        include_type(c,at,t,error);
        uint64_t other = storage(c,at,error);
        if (other > payload) payload = other;
    }
    if (payload > INT64_MAX - 8) BAD(at,"Tagged value overflows target address space");
    t->size_bytes = payload + 8;
    return t;
}

static unsigned declared_effects(Checker *c, Node *n) {
    if (n->flags & F_C_IMPORT)
        return EFFECT_ALL & ~(EFFECT_SUSPEND | EFFECT_SPAWN);
    unsigned bound = EFFECT_UNKNOWN;
    if (n->flags & F_EFFECTS) {
        bound = 0;
        EACH(a,node_extra(n)->effect_names) {
            unsigned mask = 0;
            for (unsigned i=0; effect_names[i]; ++i)
                if (IS(a->name,effect_names[i])) mask = 1u << i;
            if (IS(a->name,"external_write")) mask = EFFECT_EXTERNAL;
            if (!mask) FAIL(a,"E0600","Unknown effect '%s'",a->name);
            if (bound & mask) FAIL(a,"E0600","Duplicate effect '%s'",a->name);
            bound |= mask;
        }
    }
    if (n->flags & F_NOALLOC) bound &= EFFECT_ALL & ~EFFECT_ALLOC;
    if (n->flags & F_NOBLOCK) bound &= EFFECT_ALL & ~EFFECT_BLOCK;
    if (n->flags & F_PURE) bound = 0;
    return bound;
}

static Type *resolve(Checker *c, Node *n) {
    if (n->type) return n->type;
    if (n->state || ++c->depth > 256) BAD(n,"Recursive or excessively nested type");
    n->state = 1;
    Type *t = NULL;
    switch (n->kind) {
    case N_TYPE: {
        if (node_extra(n)->type_args) {
            Node *a = node_extra(n)->type_args;
            if (IS(n->name,"Option") && !a->next) {
                t = tagged(c,n,resolve(c,a),NULL);
            } else if (IS(n->name,"Result") && a->next && !a->next->next) {
                Type *ok = resolve(c,a);
                t = tagged(c,n,ok,resolve(c,a->next));
            } else BAD(n,"Expected Option<T> or Result<T,E>");
            break;
        }
        for (size_t i=0; i<sizeof primitives / sizeof *primitives; i++)
            if (IS(n->name,primitives[i].name)) t = &primitives[i];
        if (!t) {
            Node *d = n->binding = named(c,n);
            if (d->kind != N_ALIAS && d->kind != N_ENUM && d->kind != N_STRUCT)
                BAD(n,"'%s' is not a type",n->name);
            t = resolve(c,d);
        }
        break;
    }
    case N_ALIAS: case N_CONST:
        t = resolve(c,node_extra(n)->type_ref);
        if (n->kind == N_CONST && !numeric(t) && t != BOOL && t->kind != TY_ENUM)
            BAD(n,"Expected a scalar constant");
        break;
    case N_ENUM: case N_STRUCT:
        t = type(c,n->kind == N_ENUM ? TY_ENUM : TY_STRUCT,n->name);
        t->decl = n;
        unique_fields(c,n);
        if (n->kind == N_ENUM) {
            t->bits = 32;
            EACH(p,node_extra(n)->params) { p->type=t; p->value=p->index; }
        } else {
            EACH(p,node_extra(n)->params) {
                p->type = resolve(c,node_extra(p)->type_ref);
                storable(c,p,p->type);
                include_type(c,p,t,p->type);
            }
            storage(c,n,t);
        }
        break;
    case N_PTR: case N_SLICE: case N_ARRAY_TYPE:
        if (n->kind == N_PTR) t = type(c,TY_PTR,"pointer");
        else if (n->kind == N_SLICE) t = type(c,TY_SLICE,"slice");
        else t = type(c,TY_ARRAY,"array");
        t->elem = resolve(c,node_extra(n)->type_ref);
        include_type(c,n,t,t->elem);
        t->flags = n->flags & (F_MUT | F_OWN);
        storable(c,n,t->elem);
        if (n->kind == N_ARRAY_TYPE) {
            t->length = decimal(c,n,n->name);
            if (!t->length) BAD(n,"Array length must be positive");
            storage(c,n,t);
        }
        break;
    case N_LAMBDA: case N_FUNC: case N_FN_TYPE:
        t = type(c,TY_FN,"function");
        t->decl = n;
        t->flags = n->flags & (F_PURE | F_NOALLOC | F_TERMINATES | F_EFFECTS | F_NOBLOCK | F_ASYNC);
        if (t->flags & F_ASYNC) {
            if (n->flags & F_TERMINATES) BAD(n,"#terminates is unavailable on async functions");
            if (n->flags & F_FN_REF) BAD(n,"An async function cannot use fn_ref");
            if (n->kind == N_FUNC && IS(n->name,"main")) BAD(n,"Expected synchronous i32 main()");
        }
        if (t->flags & F_PURE) t->flags |= F_NOALLOC;
        t->representation = n->flags & F_FN_REF ? CALL_BORROWED :
                            node_extra(n)->captures ? CALL_CLOSURE : CALL_THIN;
        t->effects.declared = declared_effects(c,n);
        if (n->kind == N_FN_TYPE) t->effects.inferred = EFFECT_UNKNOWN;
        t->effects.published = t->effects.declared;
        t->elem = resolve(c,node_extra(n)->type_ref);
        include_type(c,n,t,t->elem);
        if (borrowed(t->elem)) RESOURCE(n,"Cannot return a borrow");
        if ((t->flags & F_ASYNC) && owner(t->elem))
            RESOURCE(n,"Async results must be copyable");
        unique_fields(c,n);
        EACH(p,node_extra(n)->params) {
            p->type = resolve(c,node_extra(p)->type_ref);
            include_type(c,p,t,p->type);
            if (p->type == VOID) BAD(p,"Parameter cannot be void");
            if (t->flags & F_ASYNC) storable(c,p,p->type);
        }
        if (n->kind != N_FN_TYPE) push(&c->temporary,&c->functions,n);
        if (node_extra(n)->clauses) {
            if (!c->fn) push(&c->temporary,&c->contracts,n);
            else {
                n->type = t;
                contract(c,n);
            }
        }
        break;
    default: BAD(n,"Expected a type declaration");
    }
    c->depth--;
    n->state = 0;
    if (t->kind == TY_FLOAT) c->ctx->uses_float = true;
    return n->type = t;
}

static uint64_t mask(Type *t) {
    return UINT64_MAX >> (64 - t->bits);
}

static void literal(Checker *c, Node *n, Type *t) {
    bool negative = n->name[0] == '-';
    if (t->kind == TY_FLOAT) {
        char *spelling = n->name + negative;
        Source src = {.data=spelling,.length=strlen(spelling)};
        if (!decimal_bits(c->ctx,(Span){&src,0,src.length},t->bits,&n->value))
            FAIL(n,"E0401","Invalid or excessive %s literal",t->name);
        if (negative) n->value ^= UINT64_C(1) << (t->bits-1);
        return;
    }
    uint64_t v = decimal(c,n,n->name + negative);
    if (negative && !t->is_signed) BAD(n,"Unsigned literal cannot be negative");
    uint64_t max = t->is_signed ? (mask(t) >> 1) + negative : mask(t);
    if (v > max) FAIL(n,"E0401","Literal is outside %s range",t->name);
    n->value = negative ? (-v & mask(t)) : v;
}

bool is_direct_callee(const Node *n) {
    if (!n || !n->type || n->type->kind != TY_FN) return false;
    return n->kind == N_LAMBDA || (n->binding && n->binding->kind == N_FUNC)
        || closure(n->type);
}

/* A materialized slot can be reassigned. Keep its invocation signature,
 * but never publish the initializer's implementation as a slot guarantee. */
static Type *slot_type(Checker *c, Type *t) {
    if (t->kind != TY_FN || closure(t) || t->decl->kind == N_FN_TYPE) return t;
    Type *slot = arena_alloc(c->ctx,sizeof *slot);
    *slot = *t;
    slot->effects.inferred = EFFECT_UNKNOWN;
    slot->effects.published = slot->effects.declared;
    return slot;
}

static bool convert_function(Checker *c, Node *n, Type *target, Type *src, bool erase) {
    Comparison m;
    m.used = m.calls = 0;
    if (erase ? !invocation(&m,target,src) : !signature(&m,target,src)) return false;
    if ((target->flags & F_TERMINATES) && !(src->flags & F_TERMINATES)) return false;
    unsigned required = target->effects.declared;
    if (!(src->effects.declared & ~required)) return true;
    if (!is_direct_callee(n)) return false;
    Conversion *p = arena_alloc(&c->temporary,sizeof *p);
    *p = (Conversion){n,&src->effects,required,c->conversions};
    c->conversions = p;
    return true;
}

static bool assignable(Checker *c, Node *n, Type *target, Type *src) {
    if (same_type(target,src)) return true;
    return target->kind == TY_FN && src->kind == TY_FN &&
           convert_function(c,n,target,src,false);
}

static void effect(Checker *c, unsigned effects) {
    if (c->fn) c->fn->type->effects.inferred |= effects;
}

static bool place(Node *n, bool writable) {
    if (n->kind == N_ID && n->binding) {
        Node *d = n->binding;
        return (d->kind == N_LOCAL || d->kind == N_PARAM || d->kind == N_CAPTURE)
            && (!writable || (!(d->flags & F_CONST) && d->kind != N_CAPTURE));
    }
    if ((n->kind == N_DOT && n->binding && n->binding->kind == N_FIELD) ||
        n->kind == N_INDEX || (n->kind == N_UNARY && IS(n->name,"*"))) {
        Type *t = n->left->type;
        if (writable && borrowed(t) && !(t->flags & F_MUT)) return false;
        if (n->left->kind == N_CALL && borrowed(t))
            return !writable || (t->flags & F_MUT);
        return place(n->left,writable);
    }
    return false;
}

static bool temporary(Node *n) {
    return n->kind == N_CALL || (n->kind == N_UNARY && IS(n->name,"move"));
}

static Type *initializer(Checker *c, Node *n, Type *expected, bool local) {
    Node *saved = c->auto_initializer;
    if (local && !expected) c->auto_initializer = n;
    Type *t = expr(c,n,expected);
    c->auto_initializer = saved;
    if (task_handle(t) && !(local && !expected && (n->kind == N_CALL || n->kind == N_SPAWN)))
        RESOURCE(n,"A handle must be consumed by await or spawn");
    if (t == VOID || t->kind == TY_ARENA) BAD(n,"Expected a value");
    if (callback_ref(t)) RESOURCE(n,"Borrowed callbacks cannot escape a parameter");
    if (owner(t) && !temporary(n)) RESOURCE(n,"Named owner requires an explicit move");
    if (borrowed(t) && (t->flags & F_MUT) && n->kind == N_ID)
        RESOURCE(n,"Exclusive borrow cannot be copied");
    return t;
}

static Type *value(Checker *c, Node *n, Type *expected) {
    return initializer(c,n,expected,false);
}

static Type *builtin(Checker *c, Node *n, Type *expected) {
    const char *name = n->left->name;
    Node *a = n->args;
    if (!a) BAD(n,"Missing argument to %s",name);
    if (IS(name,"alloc")) {
        bool region = a->next != NULL;
        if (region) {
            if (a->kind != N_ID || expr(c,a,NULL)->kind != TY_ARENA || a->next->next)
                BAD(n,"Expected alloc(arena, value)");
            if (a->binding != c->region)
                RESOURCE(a,"Allocation must target the innermost arena");
            a = a->next;
        }
        Type *t = type(c,TY_PTR,"pointer");
        t->flags = region ? F_MUT : F_OWN;
        Type *hint = expected && expected->kind == TY_PTR ? expected->elem : NULL;
        Type *payload = value(c,a,hint);
        t->elem = hint ? hint : slot_type(c,payload);
        storable(c,a,t->elem);
        include_type(c,n,t,t->elem);
        effect(c,EFFECT_ALLOC);
        return t;
    }
    if (IS(name,"free")) {
        if (a->next || !owner(expr(c,a,NULL))) RESOURCE(n,"free requires one live owner");
        effect(c,EFFECT_EXTERNAL);
        return VOID;
    }
    bool mut = IS(name,"view_mut");
    if (!a->next || !a->next->next || a->next->next->next)
        BAD(n,"View requires a source, lower and upper bounds");
    Type *base = expr(c,a,NULL);
    if (base->kind != TY_ARRAY && base->kind != TY_SLICE) BAD(a,"Expected an array or slice");
    if (!place(a,mut) || (mut && borrowed(base) && !(base->flags & F_MUT)))
        RESOURCE(a,"View requires a compatible, live place");
    expr(c,a->next,USIZE);
    expr(c,a->next->next,USIZE);
    Type *t = type(c,TY_SLICE,"slice");
    t->flags = mut ? F_MUT : 0;
    t->elem = base->elem;
    include_type(c,n,t,t->elem);
    return t;
}

static bool erasure(Checker *c, Node *n) {
    return n->kind == N_CALL && !node_extra(n)->type_args && n->left->kind == N_ID &&
           IS(n->left->name,"borrow_fn") && !lookup(c,node_module(n),n->left->name);
}

/* Only an immediate argument can construct the pair. A plain slot may be
 * rebound, so its declared effects must suffice. A concrete closure has a
 * unique implementation whose inferred effects are checked at fixed point. */
static void callback_argument(Checker *c, Node *n, Type *target) {
    if (!erasure(c,n)) {
        expr(c,n,target);
        if (n->kind != N_ID || !n->binding || n->binding->kind != N_PARAM)
            BAD(n,"Expected a forwarded callback parameter or borrow_fn(binding)");
        return;
    }
    Node *a = n->args;
    if (!a || a->next || a->kind != N_ID) BAD(n,"borrow_fn requires one local function binding");
    Type *src = expr(c,a,NULL);
    if (src->kind != TY_FN || callback_ref(src) || !a->binding ||
        (a->binding->kind != N_LOCAL && a->binding->kind != N_PARAM))
        BAD(a,"Expected an addressable local plain function or concrete closure");
    if (!convert_function(c,a,target,src,true))
        BAD(a,"Incompatible borrowed callback signature, contracts or effects");
    n->kind = N_BORROW_FN;
    n->type = target;
}

#include "generic.h"

static void require_async(Checker *c, Node *n) {
    if (c->clause || !c->fn || !(c->fn->flags & F_ASYNC))
        BAD(n,"This operation requires an async function body");
}

static void execution(Checker *c, Node *callee) {
    Type *f = callee->type;
    /* Indirect slots promise only their declaration. Direct calls can use
     * the narrower fixed point because their target is statically known. */
    if (!is_direct_callee(callee)) effect(c,f->effects.declared);
    else {
        Edge *e = arena_alloc(&c->temporary,sizeof *e);
        *e = (Edge){&c->fn->type->effects,&f->effects,c->edges};
        c->edges = e;
    }
}

/* A cold call contributes only argument evaluation and frame storage. The
 * consuming operation adds the execution edge even for a named task. A join
 * has already incurred that cost at the spawn site. */
static Type *consume(Checker *c, Node *n) {
    require_async(c,n);
    bool spawn = n->kind == N_SPAWN;
    if (spawn && !c->scopes) BAD(n,"spawn requires an enclosing scope");
    if (!spawn && c->region) RESOURCE(n,"Cannot suspend inside an active arena");
    Node *a = n->left;
    if (a->kind == N_TRY && !spawn) BAD(a,"To propagate after suspension, write (await task)?");
    if (a->kind != N_ID && a->kind != N_CALL)
        BAD(a,"Expected a named handle or a cold call");
    n->effects = spawn ? EFFECT_SPAWN : EFFECT_SUSPEND;
    if (!spawn && a->kind == N_CALL && !node_extra(a)->type_args && a->left->kind == N_ID &&
        !lookup(c,node_module(a),a->left->name)) {
        const char *name = a->left->name;
        bool timer = IS(name,"sleep_ticks");
        bool input = IS(name,"read_byte");
        if (timer || input || IS(name,"yield_now")) {
            if (timer) {
                if (!a->args || a->args->next) BAD(a,"sleep_ticks requires one u32 argument");
                expr(c,a->args,U32);
                n->effects |= EFFECT_CLOCK;
            } else if (a->args) BAD(a,"%s takes no arguments",name);
            extend_node(c->ctx,n)->detail.pause_call = a;
            n->kind = input ? N_READ_BYTE : N_PAUSE;
            n->left = a->args;
            if (input) n->effects |= EFFECT_IO;
            effect(c,n->effects);
            return input ? tagged(c,n,U8,NULL) : VOID;
        }
    }
    effect(c,n->effects);
    Type *handle = expr(c,a,NULL);
    if (!task_handle(handle)) BAD(a,"Expected a task or join handle");
    if (handle->kind == TY_TASK) execution(c,handle->decl->left);
    if (!spawn) return handle->elem;
    if (handle->kind != TY_TASK) BAD(a,"spawn requires a cold task");
    Type *join = type(c,TY_JOIN,"join handle");
    join->elem = handle->elem;
    join->decl = handle->decl;
    return join;
}

static bool untyped(Node *n);

static Type *float_builtin(Checker *c, Node *n, Type *expected) {
    char *name = n->left->name;
    bool fused = IS(name,"fma"), finite = IS(name,"finite"), absolute = IS(name,"abs");
    bool bits = IS(name,"f32_bits") || IS(name,"f64_bits");
    if (!(fused || finite || absolute || bits || IS(name,"f32_from_bits") || IS(name,"f64_from_bits"))
        || lookup(c,node_module(n),name)) return NULL;
    Node *a = n->args;
    if (!a || (fused ? !a->next || !a->next->next || a->next->next->next : a->next != NULL))
        BAD(n,"Wrong number of arguments to %s",name);
    if (c->clause == N_CONST) BAD(n,"Floating intrinsic in constant");
    n->kind = N_FLOAT_BUILTIN;
    n->name = name;
    if (finite || fused || absolute) {
        Type *t = !finite && expected && expected->kind == TY_FLOAT ? expected : NULL;
        Node *first = a;
        if (!t) {
            EACH(x,a) if (!untyped(x)) { first=x; break; }
            if (untyped(first)) t=F64;
        }
        t = expr(c,first,t);
        if (t->kind != TY_FLOAT) BAD(n,"%s requires floating operands",name);
        EACH(x,a) if (x != first) expr(c,x,t);
        return finite ? BOOL : t;
    }
    Type *u = name[1]=='3' ? U32 : U64;
    Type *f = name[1]=='3' ? F32 : F64;
    expr(c,a,bits ? f : u);
    return bits ? u : f;
}

/* A parallel worker receives one scalar by value. The only shared
 * access belongs to the checked batch, never to a worker callback. */
static Type *parallel_result(Checker *c, Node *worker, Type *input) {
    Type *job=expr(c,worker,NULL);
    Node *fn=worker->binding;
    unsigned promises=F_PURE|F_TERMINATES;
    if (job->kind!=TY_FN || !fn || fn->kind!=N_FUNC || (fn->flags&promises)!=promises ||
        (fn->flags & F_ASYNC) || !node_extra(fn)->params || node_extra(fn)->params->next ||
        !same_type(node_extra(fn)->params->type,input))
        BAD(worker,"Expected a named #pure #terminates scalar worker matching the input");
    return job->elem;
}

static Type *parallel_map(Checker *c, Node *n, bool cancellable) {
    const char *name=n->left->name;
    Node *input=n->args;
    bool fresh=!cancellable && n==c->auto_initializer && input && input->next && !input->next->next;
    if (!fresh && (!input || !input->next || !input->next->next ||
        (input->next->next->next && input->next->next->next->next)))
        BAD(n,"Expected %s(input, output, worker[, workers])",name);
    Node *output=fresh ? NULL : input->next, *worker=fresh ? input->next : output->next;
    Type *a=expr(c,input,NULL), *b=fresh ? NULL : expr(c,output,NULL);
    if (n->flags & F_PARALLEL_FOR) {
        Node *index=node_extra(n)->detail.loop_names;
        Node *write=index->next, *read=write->next, *use=read->next;
        if (a->kind!=TY_ARRAY || b->kind!=TY_ARRAY || a->length!=b->length)
            BAD(n,"Expected fixed arrays of equal length in parallel for");
        Symbol *saved=c->locals;
        index->type=USIZE;
        bind(c,index,false);
        c->locals=saved;
        if (!IS(write->name,index->name)) BAD(write,"Expected the parallel for index");
        if (!IS(read->name,input->name)) BAD(read,"Expected the parallel for input");
        if (!IS(use->name,index->name)) BAD(use,"Expected the parallel for index");
        write->binding=use->binding=index;
        write->type=use->type=USIZE;
        read->binding=input->binding;
        read->type=a;
    }
    if (fresh && (a->kind!=TY_ARRAY || input->kind!=N_ID || !place(input,false)))
        BAD(n,"Returning parallel_map requires a named fixed array");
    /* Keep the original places visible to ownership analysis. A temporary
     * array has no name to lend, and projections still need explicit views. */
    bool reads=a->kind==TY_ARRAY ? input->kind==N_ID && place(input,false) :
               a->kind==TY_SLICE && !(a->flags&F_MUT);
    bool writes=fresh || (b->kind==TY_ARRAY ? output->kind==N_ID && place(output,false) :
                          b->kind==TY_SLICE && (b->flags&F_MUT));
    if (n->flags & F_PARALLEL_BLOCK) {
        EACH(src,input->args)
            if (!place(src,false) || src->binding->kind==N_CAPTURE)
                BAD(src,"Expected a local parallel input");
        EACH(dst,output->args) {
            if (!place(dst,true)) BAD(dst,"Expected a writable place");
            if ((dst!=output->args && dst->binding==output->args->binding) ||
                dst->binding==input->args->binding || dst->binding==input->args->next->binding)
                BAD(dst,"Expected independent parallel outputs");
        }
        reads=writes=true;
    }
    if (!reads || !writes)
        RESOURCE(n,"%s requires a shared input and exclusive output view",name);
    if (output && output->kind==N_ID && !place(output,true))
        RESOURCE(output,"Cannot pass a const binding for mutation");
    if (!(numeric(a->elem) || a->elem==BOOL) || (!fresh && !(numeric(b->elem) || b->elem==BOOL)))
        BAD(n,"%s requires scalar elements",name);
    Type *result=parallel_result(c,worker,a->elem);
    if (cancellable) {
        if (result->kind!=TY_OPTION) BAD(worker,"Expected worker returning Option of the output element");
        result=result->elem;
    }
    if (fresh && !numeric(result) && result!=BOOL)
        BAD(worker,"Returning parallel_map requires a scalar worker result");
    if (a->length>65536 && (fresh || ((n->flags & F_PARALLEL_FOR) &&
                                     input->binding==output->binding))) {
        /* Both a returned array and an in-place read snapshot require
         * full storage. Preserve the declared element type's span. */
        Node *ref=input->binding ? node_extra(input->binding)->type_ref : NULL;
        Node *site=ref && ref->kind==N_ARRAY_TYPE && node_extra(ref)->type_ref ? node_extra(ref)->type_ref : n;
        Diagnostic *d=diagnose(c->ctx,site->span,"E0200",
            "Exceeded cells per array (limit 65536, requested %llu)",(unsigned long long)a->length);
        if (d) d->array_cells=a->length;
        longjmp(c->stop,1);
    }
    if (fresh) {
        b=type(c,TY_ARRAY,"array");
        b->elem=result;
        b->length=a->length;
        include_type(c,n,b,result);
        storage(c,n,b);
    } else if (!same_type(result,b->elem)) BAD(worker,"Worker result does not match the output view");
    if (n->flags & F_PARALLEL_BLOCK) {
        Node *second=node_extra(n)->detail.loop_names;
        if (!same_type(parallel_result(c,second,a->elem),b->elem))
            BAD(second,"Worker result does not match the output view");
    }
    if (worker->next) expr(c,worker->next,USIZE);
    n->kind=N_PARALLEL;
    n->effects=EFFECT_SPAWN|EFFECT_ALLOC|EFFECT_EXTERNAL|EFFECT_BLOCK;
    c->ctx->uses_parallel=true;
    effect(c,n->effects);
    if (fresh) return b;
    return cancellable ? tagged(c,n,USIZE,USIZE) : VOID;
}

static Type *call(Checker *c, Node *n, Type *expected) {
    /* The raw Linux thread scheduler is the only implementation with
     * a pair continuation. Never lower a wait as a synchronous join. */
    if (n->flags & F_PAIR_WAIT) {
        require_async(c,n);
        FAIL(n,"E0600","Effect restriction violated");
    }
    if (n->flags & (F_PARALLEL_FOR|F_PARALLEL_BLOCK)) return parallel_map(c,n,false);
    if (!node_extra(n)->type_args && n->left->kind == N_ID) {
        Type *t = float_builtin(c,n,expected);
        if (t) return t;
    }
    if (c->clause) BAD(n,"Calls are forbidden in specifications and constants");
    if (erasure(c,n)) RESOURCE(n,"borrow_fn is only valid as a callback argument");
    if (!node_extra(n)->type_args && n->left->kind == N_ID) {
        const char *name = n->left->name;
        if (intrinsic(name)) return builtin(c,n,expected);
        if ((IS(name,"parallel_map") || IS(name,"parallel_try_map")) && !lookup(c,node_module(n),name))
            return parallel_map(c,n,IS(name,"parallel_try_map"));
        if ((IS(name,"cancelled") || IS(name,"request_cancel") || IS(name,"now_ticks")) &&
            !lookup(c,node_module(n),name)) {
            require_async(c,n);
            if (IS(name,"now_ticks")) {
                if (n->args) BAD(n,"now_ticks takes no arguments");
                n->effects = EFFECT_CLOCK;
                effect(c,n->effects);
                n->kind = N_NOW_TICKS;
                return U64;
            }
            n->effects = EFFECT_EXTERNAL;
            effect(c,n->effects);
            if (IS(name,"cancelled")) {
                if (n->args) BAD(n,"cancelled takes no arguments");
                n->kind = N_CANCELLED;
                return BOOL;
            }
            Node *a = n->args;
            if (!a || a->next || a->kind != N_ID || expr(c,a,NULL)->kind != TY_JOIN ||
                !a->binding || a->binding->kind != N_LOCAL)
                BAD(n,"request_cancel requires one local join handle");
            n->kind = N_CANCEL;
            return VOID;
        }
    }
    Type *f = node_extra(n)->type_args ? instantiate(c,n) : expr(c,n->left,NULL);
    if (f->kind != TY_FN) BAD(n,"Expected a callable value");
    Node *p = node_extra(f->decl)->params;
    EACH(a,n->args) {
        if (!p) BAD(a,"Too many arguments");
        if (callback_ref(p->type)) callback_argument(c,a,p->type);
        else if (borrowed(p->type)) {
            Type *actual = expr(c,a,NULL);
            bool implicit = owner(actual) && a->kind == N_ID && p->type->kind == TY_PTR &&
                !(p->type->flags & F_MUT) && same_type(p->type->elem,actual->elem);
            if (!implicit && !same_type(p->type,actual)) BAD(a,"Incompatible borrow argument");
            if ((actual->flags & F_MUT) && a->kind == N_ID && !place(a,true))
                RESOURCE(a,"Cannot pass a const binding for mutation");
        } else value(c,a,p->type);
        p = p->next;
    }
    if (p) BAD(n,"Too few arguments");
    if (f->flags & F_ASYNC) {
        require_async(c,n);
        n->effects = EFFECT_ALLOC;
        effect(c,n->effects);
        Type *task = type(c,TY_TASK,"cold task");
        task->decl = n;
        task->elem = f->elem;
        return task;
    }
    execution(c,n->left);
    return f->elem;
}

static Type *unary(Checker *c, Node *n, Type *expected) {
    const char *op = n->name;
    Node *a = n->left;
    if (IS(op,"!")) return expr(c,a,BOOL);
    if (IS(op,"-")) {
        Type *t = expr(c,a,numeric(expected) ? expected : NULL);
        if (!numeric(t)) BAD(n,"Negation requires a number");
        return t;
    }
    if (c->clause) BAD(n,"Forbidden operation in a specification or constant");
    Type *t = expr(c,a,NULL);
    if (IS(op,"*")) {
        if (t->kind != TY_PTR) BAD(a,"Expected a pointer");
        if (owner(t) && a->kind != N_ID) RESOURCE(a,"Cannot abandon a temporary owner");
        if (t->flags & (F_OWN | F_MUT)) effect(c,EFFECT_EXTERNAL);
        return t->elem;
    }
    if (IS(op,"move")) {
        if (a->kind != N_ID || !owner(t)) RESOURCE(a,"move requires a named owner");
        effect(c,EFFECT_EXTERNAL);
        return t;
    }
    bool mut = IS(op,"&mut");
    if (!place(a,mut)) RESOURCE(a,"Borrow requires a compatible place");
    storable(c,a,t);
    Type *p = type(c,TY_PTR,"pointer");
    p->flags = mut ? F_MUT : 0;
    p->elem = t;
    include_type(c,n,p,t);
    return p;
}

static bool untyped(Node *n) {
    if (n->kind == N_INT || n->kind == N_FLOAT) return true;
    if (n->kind == N_UNARY && IS(n->name,"-")) return untyped(n->left);
    return n->kind == N_BINARY && strchr("+-*/%",n->name[0]) &&
        untyped(n->left) && untyped(n->right);
}

/* Called only on untyped arithmetic subtrees. */
static bool has_decimal(Node *n) {
    if (n->kind == N_FLOAT) return true;
    return (n->left && has_decimal(n->left)) || (n->right && has_decimal(n->right));
}

static Type *binary(Checker *c, Node *n, Type *expected) {
    const char *op = n->name;
    if (IS(op,"&&") || IS(op,"||")) {
        expr(c,n->left,BOOL);
        expr(c,n->right,BOOL);
        return BOOL;
    }
    bool arithmetic = strchr("+-*/%",op[0]) != NULL;
    bool equality = IS(op,"==") || IS(op,"!=");
    Type *hint = arithmetic && numeric(expected) ? expected : NULL;
    Node *a = n->left, *b = n->right;
    if (!hint && untyped(a) && untyped(b) && (has_decimal(a) || has_decimal(b))) hint = F64;
    if (!hint && untyped(a) && !untyped(b)) { a=n->right; b=n->left; }
    Type *t = expr(c,a,hint);
    expr(c,b,t);
    if (t->kind == TY_FLOAT && IS(op,"%")) BAD(n,"Remainder requires integers");
    if (!numeric(t) && !(equality && (t == BOOL || t->kind == TY_ENUM)))
        BAD(n,"Incompatible operands for '%s'",op);
    return arithmetic ? t : BOOL;
}

static Node *qualified_expr(Checker *c, Node *n) {
    Node *a=n->left;
    if (a->kind != N_ID) return NULL;
    Node *d=lookup(c,node_module(a),a->name);
    if (!d || d->kind != N_IMPORT) return NULL;
    a->binding=d;
    return qualified(c,n,d,n->name);
}

static Type *reference(Checker *c, Node *n, Node *d) {
    if (node_extra(d)->type_params) BAD(n,"Generic function '%s' requires explicit type arguments",d->name);
    if (d->kind != N_CONST && d->kind != N_FUNC && d->kind != N_PARAM &&
        d->kind != N_CAPTURE && d->kind != N_LOCAL && d->kind != N_ARENA)
        BAD(n,"Expected a value for '%s'",n->name);
    if (c->clause == N_CONST && d->kind != N_CONST) BAD(n,"Expected a constant");
    n->binding = d;
    return d->type;
}

static Type *dot(Checker *c, Node *n) {
    Node *a = n->left;
    Node *d = qualified_expr(c,n);
    if (d) return reference(c,n,d);
    if (a->kind == N_ID && !IS(a->name,"result")) d = named(c,a);
    else if (a->kind == N_DOT) d = qualified_expr(c,a);
    if (d && (d->kind == N_ENUM || d->kind == N_ALIAS) && d->type->kind == TY_ENUM) {
        a->binding = d;
        a->type = d->type;
        n->binding = member(c,n,d->type);
        return d->type;
    }
    Type *t = expr(c,a,NULL);
    if ((t->kind == TY_ARRAY || t->kind == TY_SLICE) && IS(n->name,"len")) return USIZE;
    if (c->clause) BAD(n,"Only .len or enum members are permitted in specifications");
    if (t->kind == TY_PTR) {
        if (owner(t) && a->kind != N_ID) RESOURCE(a,"Cannot abandon a temporary owner");
        if (t->flags & (F_MUT | F_OWN)) effect(c,EFFECT_EXTERNAL);
        t = t->elem;
    }
    if (t->kind != TY_STRUCT) BAD(n,"Expected a record");
    n->binding = member(c,n,t);
    return n->binding->type;
}

static Type *aggregate(Checker *c, Node *n, Type *expected) {
    if (n->kind == N_ARRAY) {
        Type *t = type(c,TY_ARRAY,"array");
        if (expected && expected->kind == TY_ARRAY) t->elem = expected->elem;
        if (!t->elem) EACH(a,n->args) if (!untyped(a)) {
            t->elem = slot_type(c,value(c,a,NULL));
            break;
        }
        EACH(a,n->args) {
            if (!a->type) value(c,a,t->elem);
            if (!t->elem) t->elem = a->type;
            storable(c,a,t->elem);
            t->length++;
        }
        if (!t->length) BAD(n,"Expected at least one element");
        include_type(c,n,t,t->elem);
        storage(c,n,t);
        return t;
    }
    Node *d = n->binding ? n->binding : (n->binding = named(c,n));
    if ((d->kind != N_STRUCT && d->kind != N_ALIAS) || d->type->kind != TY_STRUCT)
        BAD(n,"Expected a record name");
    Node *p = node_extra(d->type->decl)->params;
    EACH(a,n->args) {
        if (!p || !IS(a->name,p->name)) BAD(a,"Expected fields in declaration order");
        a->binding = p;
        a->type = value(c,a->left,p->type);
        p = p->next;
    }
    if (p) BAD(n,"Missing field '%s'",p->name);
    return d->type;
}

/* These are contextual names. A visible declaration always wins, including
 * after a live edit adds a declaration to a previously checked module. */
static Node *constructor(Checker *c, Node *n) {
    Node *id;
    if (n->kind == N_ID && IS(n->name,"None")) id = n;
    else if (n->kind == N_CALL && !node_extra(n)->type_args && n->left->kind == N_ID) {
        id = n->left;
        if (!IS(id->name,"Ok") && !IS(id->name,"Err") && !IS(id->name,"Some"))
            return NULL;
    } else return NULL;
    return lookup(c,node_module(id),id->name) ? NULL : id;
}

/* True is always the branch yielding the payload of a successful '?'. */
static bool tag(Checker *c, Node *at, Type *t) {
    if (t->kind == TY_OPTION) {
        if (IS(at->name,"Some")) return true;
        if (IS(at->name,"None")) return false;
    } else if (t->kind == TY_RESULT) {
        if (IS(at->name,"Ok")) return true;
        if (IS(at->name,"Err")) return false;
    }
    BAD(at,"Invalid alternative '%s' for %s",at->name,t->name);
}

static Type *variant(Checker *c, Node *n, Node *id, Type *expected) {
    if (c->clause || !is_tagged(expected)) BAD(n,"Expected an Option or Result type for '%s'",id->name);
    bool success = tag(c,id,expected);
    Type *payload = success ? expected->elem : expected->error;
    if (payload) {
        if (!n->args || n->args->next) BAD(n,"'%s' requires one payload",id->name);
        value(c,n->args,payload);
    }
    n->name = id->name;
    n->kind = N_VARIANT;
    n->value = success;
    extend_node(c->ctx,n)->detail.variant_callee = n->left;
    n->left = NULL;
    return expected;
}

static Type *propagate(Checker *c, Node *n, Type *expected) {
    if (c->clause || !c->fn) BAD(n,"Propagation is forbidden in specifications and constants");
    Type *ret = c->fn->type->elem;
    if (!is_tagged(ret)) BAD(n,"Propagation requires an Option or Result return type");
    Type *hint = NULL;
    if (expected && constructor(c,n->left)) hint = tagged(c,n,expected,ret->error);
    Type *operand = expr(c,n->left,hint);
    if (operand->kind != ret->kind || !same_type(operand->error,ret->error))
        BAD(n,"Propagation requires the same variant family and error type");
    return operand->elem;
}

static Type *expr(Checker *c, Node *n, Type *expected) {
    if (++c->depth > 512) BAD(n,"Expression nesting limit exceeded");
    if (c->clause && (n->kind == N_ARRAY || n->kind == N_RECORD || n->kind == N_LAMBDA ||
                      n->kind == N_INDEX || (n->kind == N_CAST && c->clause != N_CONST)))
        BAD(n,"Forbidden expression in specification or constant");
    Node *id = constructor(c,n);
    Type *t = NULL;
    if (id) t = variant(c,n,id,expected);
    else switch (n->kind) {
    case N_AWAIT: case N_SPAWN: t = consume(c,n); break;
    case N_TRY: t = propagate(c,n,expected); break;
    case N_FLOAT: case N_INT:
        t = numeric(expected) && (n->kind == N_INT || expected->kind == TY_FLOAT)
            ? expected : n->kind == N_FLOAT ? F64 : I32;
        literal(c,n,t);
        break;
    case N_BOOL:
        t = BOOL;
        n->value = IS(n->name,"true");
        break;
    case N_ID:
        if (IS(n->name,"result")) {
            if (c->clause != N_ENSURES || c->fn->type->elem == VOID)
                BAD(n,"result requires a non-void postcondition");
            t = c->fn->type->elem;
        } else t = reference(c,n,named(c,n));
        break;
    case N_DOT: t = dot(c,n); break;
    case N_BINARY: t = binary(c,n,expected); break;
    case N_UNARY: t = unary(c,n,expected); break;
    case N_CALL: t = call(c,n,expected); break;
    case N_CAST:
        t = resolve(c,node_extra(n)->type_ref);
        if (!numeric(t) || !numeric(expr(c,n->left,t->kind == TY_FLOAT &&
                                               (n->left->kind == N_FLOAT || n->left->kind == N_INT ||
                                                (n->left->kind == N_UNARY && IS(n->left->name,"-") &&
                                                 n->left->left->kind == N_FLOAT)) ? t : NULL)))
            BAD(n,"cast requires numeric source and destination");
        break;
    case N_INDEX: {
        Type *base = expr(c,n->left,NULL);
        if (base->kind != TY_ARRAY && base->kind != TY_SLICE) BAD(n,"Expected array or slice");
        if (base->flags & F_MUT) effect(c,EFFECT_EXTERNAL);
        expr(c,n->right,USIZE);
        t = base->elem;
        break;
    }
    case N_ARRAY: case N_RECORD: t = aggregate(c,n,expected); break;
    case N_LAMBDA:
        t = resolve(c,n);
        function(c,n);
        break;
    default: BAD(n,"Expected an expression");
    }
    if (t->kind == TY_FLOAT) c->ctx->uses_float = true;
    n->type = t;
    if (expected && !assignable(c,n,expected,t)) {
        if (t->kind == TY_FN && expected->kind == TY_FN)
            BAD(n,"Incompatible callable representation, signature, contracts or effects");
        if (is_tagged(t) && t->kind == expected->kind)
            BAD(n,"Incompatible %s payload types",t->name);
        BAD(n,"Expected %s, got %s",expected->name,t->name);
    }
    c->depth--;
    return t;
}

/* Constant evaluation never performs a signed C operation on a user value.
 * Work in unsigned magnitudes and select the limit using the result sign. */
static uint64_t encode(Checker *c, Node *n, bool neg, uint64_t magnitude) {
    Type *t = n->type;
    uint64_t max = t->is_signed ? (mask(t) >> 1) + neg : mask(t);
    if ((neg && !t->is_signed && magnitude) || magnitude > max)
        FAIL(n,"E0401","Constant exceeds %s range",t->name);
    return neg ? (-magnitude & mask(t)) : magnitude;
}

static uint64_t eval_inner(Checker *c, Node *n);

static uint64_t eval(Checker *c, Node *n) {
    if (++c->eval_depth > 512) BAD(n,"Constant evaluation nesting limit exceeded");
    uint64_t v = eval_inner(c,n);
    c->eval_depth--;
    return v;
}

static uint64_t eval_inner(Checker *c, Node *n) {
    if (n->kind == N_INT || n->kind == N_FLOAT || n->kind == N_BOOL) return n->value;
    if (n->kind == N_ID || n->kind == N_DOT) {
        if (n->binding && n->binding->kind == N_MEMBER) return n->binding->value;
        if (n->binding && n->binding->kind == N_CONST) return constant(c,n->binding);
        BAD(n,"Expected scalar constant");
    }
    if (n->type->kind == TY_FLOAT || n->left->type->kind == TY_FLOAT) {
        if (n->kind == N_UNARY && IS(n->name,"-"))
            return eval(c,n->left) ^ (UINT64_C(1) << (n->type->bits-1));
        BAD(n,"Floating constants require a literal or a constant reference");
    }
    uint64_t x = eval(c,n->left);
    Type *t = n->left->type;
    uint64_t sign = t->is_signed ? UINT64_C(1) << (t->bits-1) : 0;
    bool a = (x & sign) != 0;
    uint64_t u = a ? -x & mask(t) : x;
    if (n->kind == N_CAST) return encode(c,n,a,u);
    const char *op = n->name;
    if (IS(op,"-") && !n->right) return encode(c,n,!a,u);
    if (IS(op,"!")) return !x;
    if (IS(op,"&&")) return x && eval(c,n->right);
    if (IS(op,"||")) return x || eval(c,n->right);
    uint64_t y = eval(c,n->right);
    bool b = (y & sign) != 0;
    uint64_t v = b ? -y & mask(t) : y;
    if (IS(op,"==")) return x == y;
    if (IS(op,"!=")) return x != y;
    if (IS(op,"<")) return (x ^ sign) < (y ^ sign);
    if (IS(op,">")) return (x ^ sign) > (y ^ sign);
    if (IS(op,"<=")) return (x ^ sign) <= (y ^ sign);
    if (IS(op,">=")) return (x ^ sign) >= (y ^ sign);
    if (IS(op,"+") || IS(op,"-")) {
        if (IS(op,"-")) b = !b;
        if (a != b) return u > v ? encode(c,n,a,u-v) : encode(c,n,b,v-u);
        if (u > UINT64_MAX-v) FAIL(n,"E0401","Constant addition overflow");
        return encode(c,n,a,u+v);
    }
    if (IS(op,"*")) {
        if (v && u > UINT64_MAX/v) FAIL(n,"E0401","Constant multiplication overflow");
        return encode(c,n,a!=b,u*v);
    }
    if (!v || (a && b && u == sign && v == 1))
        FAIL(n,"E0401","Invalid constant division or remainder");
    return IS(op,"/") ? encode(c,n,a!=b,u/v) : encode(c,n,a,u%v);
}

static uint64_t constant(Checker *c, Node *n) {
    if (n->state == 2) return n->value;
    if (n->state || ++c->depth > 256) BAD(n,"Cyclic or excessively nested constant");
    n->state = 1;
    n->value = eval(c,n->left);
    n->state = 2;
    c->depth--;
    return n->value;
}

static void clause(Checker *c, Node *n) {
    if (n->kind==N_ENSURES && numerical_clause(c->ctx,c->fn,n,BOOL,U64)) return;
    c->clause = n->kind;
    if (n->kind == N_DECREASES) {
        Type *t = expr(c,n->left,NULL);
        if (t->kind != TY_INT || t->is_signed) BAD(n,"Variant must be unsigned");
    } else expr(c,n->left,BOOL);
    c->clause = 0;
}

static bool match_arms(Checker *c, Node *n) {
    Type *t = n->type = expr(c,n->left,NULL);
    if (!is_tagged(t)) BAD(n->left,"match requires Option or Result");
    unsigned seen = 0;
    bool leaves = true;
    EACH(a,n->args) {
        a->value = tag(c,a,t);
        unsigned bit = 1u << a->value;
        if (seen & bit) BAD(a,"Repeated match arm '%s'",a->name);
        seen |= bit;
        Type *payload = a->value ? t->elem : t->error;
        if (!!payload != !!node_extra(a)->params)
            BAD(a,"Expected %s binding for '%s'",payload ? "one" : "no",a->name);
        Symbol *saved = c->locals;
        if (payload) {
            node_extra(a)->params->type = payload;
            bind(c,node_extra(a)->params,false);
        }
        if (!block(c,a->body)) leaves = false;
        c->locals = saved;
    }
    if (seen != 3) BAD(n,"Non-exhaustive match");
    return leaves;
}

/* Return true iff control cannot fall through to the next statement. */
static bool statement(Checker *c, Node *n) {
    switch (n->kind) {
    case N_BLOCK: return block(c,n);
    case N_SCOPE: {
        require_async(c,n);
        c->scopes++;
        bool leaves = block(c,n->body);
        c->scopes--;
        return leaves;
    }
    case N_MATCH: return match_arms(c,n);
    case N_CHECK: expr(c,n->left,BOOL); break;
    case N_PROVE: clause(c,n); break;
    case N_LOCAL: {
        Type *expected = node_extra(n)->type_ref ? resolve(c,node_extra(n)->type_ref) : NULL;
        Type *actual = initializer(c,n->left,expected,true);
        n->type = expected ? expected : slot_type(c,actual);
        bind(c,n,false);
        break;
    }
    case N_ASSIGN: {
        Type *t = expr(c,n->left,NULL);
        if (!place(n->left,true)) BAD(n->left,"Expected a writable place");
        if (task_handle(t)) RESOURCE(n,"Cannot reassign a task or join handle");
        if (borrowed(t) || closure(t))
            RESOURCE(n,"Cannot change a borrow or closure binding");
        value(c,n->right,t);
        break;
    }
    case N_EXPR:
        if ((n->left->kind != N_CALL && n->left->kind != N_AWAIT) || expr(c,n->left,NULL) != VOID)
            BAD(n,"Expression statement must be a void call or void await");
        break;
    case N_IF: {
        expr(c,n->left,BOOL);
        bool yes = block(c,n->body);
        bool no = node_extra(n)->other && block(c,node_extra(n)->other);
        return yes && no;
    }
    case N_WHILE:
        expr(c,n->left,BOOL);
        EACH(p,node_extra(n)->clauses) clause(c,p);
        c->loops++;
        block(c,n->body);
        c->loops--;
        break;
    case N_BREAK: case N_CONTINUE:
        if (!c->loops) BAD(n,"Expected an enclosing loop");
        return true;
    case N_ARENA: {
        Symbol *saved = c->locals;
        n->type = type(c,TY_ARENA,"arena");
        bind(c,n,false);
        Node *outer = c->region;
        c->region = n;
        bool leaves = block(c,n->body);
        c->region = outer;
        c->locals = saved;
        return leaves;
    }
    case N_RETURN: {
        Type *ret = c->fn->type->elem;
        if (n->left) value(c,n->left,ret);
        else if (ret != VOID) BAD(n,"Return value required");
        return true;
    }
    default: BAD(n,"Expected a statement");
    }
    return false;
}

static bool block(Checker *c, Node *n) {
    Symbol *saved = c->locals;
    bool leaves = false;
    EACH(s,n->body) {
        if (leaves) BAD(s,"Unreachable statement");
        leaves = statement(c,s);
    }
    c->locals = saved;
    return leaves;
}

static void function(Checker *c, Node *n) {
    if (n->kind == N_FUNC) c->ctx->semantic_checked++;
    Node *saved_fn = c->fn;
    Symbol *saved = c->locals;
    unsigned loops = c->loops, scopes = c->scopes;
    unsigned i = 0;
    EACH(cap,node_extra(n)->captures) {
        Node *d = cap->binding = named(c,cap);
        if (d->kind != N_LOCAL && d->kind != N_PARAM && d->kind != N_CAPTURE)
            BAD(cap,"Expected a local capture");
        if (task_handle(d->type) || owner(d->type) || (d->type->flags & F_MUT) ||
            closure(d->type) || callback_ref(d->type))
            RESOURCE(cap,"Cannot capture a linear value, local closure or borrowed callback");
        cap->index = i++;
        cap->type = d->type;
    }
    c->fn = n;
    if (c->ctx->host && n->name && !strncmp(n->name,"io_",3))
        effect(c,EFFECT_UNKNOWN);
    c->locals = NULL;
    c->loops = c->scopes = 0;
    EACH(cap,node_extra(n)->captures) bind(c,cap,false);
    EACH(p,node_extra(n)->params) {
        if (find(saved,p->name)) FAIL(p,"E0302","Parameter shadows '%s'",p->name);
        bind(c,p,false);
    }
    if (n->flags & F_C_IMPORT) {
        if (node_module(n) != c->ctx->modules || IS(n->name,"main"))
            BAD(n,"C imports must be private root declarations other than main");
        effect(c,n->type->effects.declared);
    } else if (!block(c,n->body) && n->type->elem != VOID) BAD(n,"Missing return on a reachable path");
    c->loops = loops;
    c->scopes = scopes;
    c->locals = saved;
    c->fn = saved_fn;
}

static void contract(Checker *c, Node *fn) {
    Node *saved = c->fn;
    Symbol *scope = c->locals;
    c->fn = fn;
    c->locals = NULL;
    EACH(p,node_extra(fn)->params) bind(c,p,false);
    EACH(p,node_extra(fn)->clauses) clause(c,p);
    c->locals = scope;
    c->fn = saved;
}

static void effects(Checker *c) {
    bool changed;
    do {
        changed = false;
        for (Edge *e=c->edges; e; e=e->next) {
            unsigned incoming = e->callee->inferred & ~e->caller->inferred;
            if (incoming) {
                e->caller->inferred |= incoming;
                changed = true;
            }
        }
    } while (changed);
    for (Symbol *s=c->functions; s; s=s->next) {
        Node *n = s->decl;
        EffectSummary *summary = &n->type->effects;
        if (summary->declared == EFFECT_UNKNOWN) summary->published = summary->inferred;
        n->effects = summary->inferred;
        if (summary->inferred & ~summary->declared)
            FAIL(n,"E0600","Function violates its %s promise",
                 n->flags & F_PURE ? "#pure" :
                 (n->flags & F_NOALLOC) && (summary->inferred & EFFECT_ALLOC) ? "#noalloc" :
                 (n->flags & F_NOBLOCK) && (summary->inferred & EFFECT_BLOCK) ? "#noblock" :
                 "#effects");
    }
    for (Conversion *p=c->conversions; p; p=p->next)
        if (p->source->inferred & ~p->required) FAIL(p->at,"E0600","Incompatible function effects");
}

/* Only genuinely new names in the module can invalidate previously
 * successful shadow checks. With no additions, replay needs no lookup. */
static Symbols *additions(Checker *c, Module *m, const Module *prior) {
    Symbols *added = NULL;
    EACH(d,m->decls) {
        if (semantic_global(prior,d->name)) continue;
        if (!added) added = arena_alloc(&c->temporary,sizeof *added);
        push(&c->temporary,slot(added,d->name),d);
    }
    return added;
}

static void replay_bind(Checker *c, Node *n) {
    if (!n->name) return;
    if (c->added && find(*slot(c->added,n->name),n->name)) bind(c,n,false);
    else push(&c->temporary,&c->locals,n);
}

/* A constructor can depend on a contextual result type without a type
 * annotation at the call site. Reconstruct structural wrappers around
 * current nominal declarations. The eligibility walk bounds expansion
 * including repeated references to the same alias. */
static Type *replay_payload(Checker *c,Node *at,Type *old) {
    if (!old || numeric(old) || old->kind==TY_BOOL || old->kind==TY_VOID) return old;
    if (old->kind==TY_STRUCT || old->kind==TY_ENUM) {
        for (Module *m=c->ctx->modules;m;m=m->next) if (IS(m->name,node_module(old->decl)->name)) {
            const Node *d=semantic_global(m,old->decl->name);
            if (d && d->kind==old->decl->kind) return d->type;
        }
    }
    if (old->kind==TY_ARRAY) {
        Type *array=type(c,TY_ARRAY,"array");
        array->length=old->length;
        array->elem=replay_payload(c,at,old->elem);
        include_type(c,at,array,array->elem);
        storage(c,at,array);
        return array;
    }
    if (is_tagged(old)) {
        Type *elem=replay_payload(c,at,old->elem);
        Type *error=replay_payload(c,at,old->error);
        return tagged(c,at,elem,error);
    }
    BAD(at,"Cannot resolve tagged payload");
}

/* Never copy arena-owned types from the accepted body. Rebind every
 * reference in the new scope, keep the parser's new spans and reconstruct
 * both effect edges and callback conversions. */
static void replay_body(Checker *c, Node *n, const Node *prior) {
    Symbol *saved = c->locals;
    for (; n; n=n->next,prior=prior->next) {
        if (n->kind==N_SCOPE) {
            ++c->scopes;
            replay_body(c,n->body,prior->body);
            --c->scopes;
            continue;
        }
        /* Recreate task and join types in the candidate. Every consumption
         * must refer to its own cold call and restore the execution edge.
         * Intrinsic pauses are parsed as ordinary awaits before replay. */
        if (n->kind==N_AWAIT || n->kind==N_SPAWN ||
            prior->kind==N_CANCEL || prior->kind==N_CANCELLED || prior->kind==N_NOW_TICKS ||
            (n->kind==N_CALL && prior->type && task_handle(prior->type))) {
            expr(c,n,NULL);
            continue;
        }
        /* Inferred slots must forget the initializer's implementation
         * effects. Repeat conversion and shadow checks at every write,
         * including an assignment between two existing thin slots. */
        if ((n->kind==N_LOCAL && prior->type->kind==TY_FN) ||
            (n->kind==N_ASSIGN && prior->left->type->kind==TY_FN)) {
            statement(c,n);
            continue;
        }
        if (prior->kind==N_VARIANT) {
            /* Parsing restores the original contextual name or call. A new
             * declaration of this name forced fresh checking in reusable_body. */
            Node *id=n->left ? n->left : n;
            n->name=id->name;
            n->kind=N_VARIANT;
            n->value=prior->value;
            extend_node(c->ctx,n)->detail.variant_callee=n->left;
            n->left=NULL;
            Type *ok=replay_payload(c,n,prior->type->elem);
            Type *err=replay_payload(c,n,prior->type->error);
            n->type=tagged(c,n,ok,err);
            if (n->args) replay_body(c,n->args,prior->args);
            continue;
        }
        if (n->kind==N_MATCH) {
            replay_body(c,n->left,prior->left);
            n->type=n->left->type;
            const Node *old=prior->args;
            EACH(a,n->args) {
                Symbol *outer=c->locals;
                a->value=old->value;
                if (node_extra(a)->params) {
                    node_extra(a)->params->type=a->value ? n->type->elem : n->type->error;
                    replay_bind(c,node_extra(a)->params);
                }
                replay_body(c,a->body,old->body);
                c->locals=outer;
                old=old->next;
            }
            continue;
        }
        if (n->kind==N_TRY) {
            replay_body(c,n->left,prior->left);
            n->type=n->left->type->elem;
            continue;
        }
        if (prior->type && prior->type->kind==TY_SLICE)
            c->fn->body->state |= BODY_LOANS;
        if (n->kind == N_CALL) {
            /* Rebuild signature comparisons, effect constraints and
             * diagnostics for any function-to-slot conversions. */
            Node *arg = prior->args;
            while (arg && arg->type->kind != TY_FN) arg = arg->next;
            if (arg || prior->type->kind==TY_SLICE) {
                /* A checked subtree can contain a temporary view. */
                c->fn->body->state |= BODY_LOANS;
                expr(c,n,NULL);
                continue;
            }
        }
        /* Aggregate and enum types belong to the candidate. Recover them
         * from the new bindings, fresh callees or replayed initializers. */
        bool rebind = prior->type && (prior->type->kind == TY_ENUM ||
                      prior->type->kind == TY_STRUCT || prior->type->kind == TY_ARRAY ||
                      prior->type->kind == TY_SLICE || task_handle(prior->type) || is_tagged(prior->type));
        n->type = rebind ? NULL : prior->type;
        n->value = prior->value;
        if (node_extra(n)->type_ref) resolve(c,node_extra(n)->type_ref);
        if (n->kind == N_ARRAY) {
            replay_body(c,n->args,prior->args);
            Type *array = type(c,TY_ARRAY,"array");
            array->length = prior->type->length;
            array->elem = n->args->type;
            include_type(c,n,array,array->elem);
            storage(c,n,array);
            n->type = array;
            continue;
        }
        if (n->kind == N_INDEX) {
            replay_body(c,n->left,prior->left);
            replay_body(c,n->right,prior->right);
            n->type = n->left->type->elem;
            if (n->left->type->flags & F_MUT) effect(c,EFFECT_EXTERNAL);
            continue;
        }
        if (n->kind == N_DOT && !prior->binding) {
            replay_body(c,n->left,prior->left);
            n->type = USIZE;
            continue;
        }
        if (n->kind == N_RECORD) {
            n->binding = named(c,n);
            n->type = n->binding->type;
            Node *field = node_extra(n->type->decl)->params;
            const Node *init = prior->args;
            EACH(a,n->args) {
                a->binding = field;
                replay_body(c,a->left,init->left);
                a->type = a->left->type;
                field = field->next;
                init = init->next;
            }
            continue;
        }
        if (n->kind == N_DOT && prior->binding->kind == N_FIELD) {
            replay_body(c,n->left,prior->left);
            n->binding = member(c,n,n->left->type);
            n->type = n->binding->type;
            continue;
        }
        if (n->kind == N_ID || n->kind == N_DOT) {
            if (rebind) n->type = expr(c,n,NULL);
            else n->binding = n->kind == N_ID ? named(c,n) : qualified_expr(c,n);
            continue;
        }
        if (n->kind == N_CALL) {
            /* Even a reused call site discovers the current specialization.
             * Reallocation and expansion limits apply to every snapshot. */
            Type *callee = node_extra(n)->type_args ? instantiate(c,n) : expr(c,n->left,NULL);
            if (rebind) n->type = callee->elem;
            if (n->args) replay_body(c,n->args,prior->args);
            execution(c,n->left);
            continue;
        }
        if (n->left) replay_body(c,n->left,prior->left);
        if (n->right) replay_body(c,n->right,prior->right);
        if (n->body) replay_body(c,n->body,prior->body);
        if (node_extra(n)->other) replay_body(c,node_extra(n)->other,node_extra(prior)->other);
        if (node_extra(n)->clauses) replay_body(c,node_extra(n)->clauses,node_extra(prior)->clauses);
        if (n->kind == N_LOCAL) {
            if (rebind) n->type = n->left->type;
            replay_bind(c,n);
        }
    }
    c->locals = saved;
}

static void checked_body(Checker *c, Node *d, const Node *old, const SemanticChanges *changes) {
    if (reusable_body(d,old,changes)) {
        c->fn = d;
        d->body->state = BODY_REUSED | (old->body->state & BODY_NO_DIRECTIVES);
        /* Always rebuild task consumption and suspension facts. */
        if (d->flags & F_ASYNC) d->body->state |= BODY_LOANS;
        EACH(p,node_extra(d)->params) {
            if (p->type->kind==TY_SLICE) d->body->state |= BODY_LOANS;
            replay_bind(c,p);
        }
        replay_body(c,d->body,old->body);
        c->ctx->semantic_reused++;
        c->fn = NULL;
        c->locals = NULL;
    } else function(c,d);
}

static void bodies(Checker *c) {
    SemanticChanges *changes;
    bool ordered;
    const Module *baseline = semantic_baseline(c->ctx,&changes,&ordered);
    for (Module *m=c->ctx->modules; m; m=m->next) {
        c->added = baseline && !ordered ? additions(c,m,baseline) : NULL;
        const Node *cursor = ordered ? baseline->decls : NULL;
        EACH(d,m->decls) {
            const Node *old=cursor;
            if (cursor) cursor=cursor->next;
            if (d->kind == N_FUNC) {
                if (baseline && !ordered) old=semantic_global(baseline,d->name);
                checked_body(c,d,old,changes);
            }
        }
        if (baseline) baseline = baseline->next;
    }
    c->added = NULL;
    check_instances(c,ordered ? c->ctx->baseline : NULL);
}

static void check(Checker *c, Module *root, bool require_main) {
    for (Module *m=c->ctx->modules; m; m=m->next) {
        m->symbols = arena_alloc(c->ctx,sizeof(Symbols));
        EACH(p,m->imports) bind(c,p,true);
        EACH(d,m->decls) bind(c,d,true);
        collect_templates(c,m);
    }
    for (Module *m=c->ctx->modules; m; m=m->next)
        EACH(d,m->decls) resolve(c,d);
    Node *main_fn = lookup(c,root,"main");
    if (require_main && !main_fn) {
        diagnose(c->ctx,(Span){root->source,0,0},"E0301","Missing i32 main()");
        return;
    }
    if (main_fn && (main_fn->kind != N_FUNC || node_extra(main_fn)->params || main_fn->type->elem != I32))
        BAD(main_fn,"Expected i32 main() with no arguments");
    c->clause = N_CONST;
    for (Module *m=c->ctx->modules; m; m=m->next)
        EACH(d,m->decls) if (d->kind == N_CONST) expr(c,d->left,d->type);
    c->clause = 0;
    for (Module *m=c->ctx->modules; m; m=m->next)
        EACH(d,m->decls) if (d->kind == N_CONST) constant(c,d);
    for (Symbol *s=c->contracts; s; s=s->next) contract(c,s->decl);
    bodies(c);
    effects(c);
    /* Rebuild every loan graph, including those in replayed bodies. */
    for (Symbol *s=c->functions; s; s=s->next)
        if ((s->decl->body->state & (BODY_REUSED|BODY_LOANS)) != BODY_REUSED)
            check_ownership(c->ctx,s->decl);
}

/* Keep the checker and its mutable arena outside this setjmp frame.
 * Both success and a diagnostic jump return through check_program. */
static void attempt(Checker *c, Module *root, bool require_main) {
    if (!setjmp(c->stop)) check(c,root,require_main);
    else {
        /* Use spans complement the diagnostic on the template body. Avoid
         * repeating identical locations along an expanding recursive chain. */
        unsigned notes = 0;
        Node *last = NULL;
        for (Node *fn=c->instance; fn && notes < 8; fn=node_extra(fn)->generic_parent) {
            Node *use = node_extra(fn)->generic_use;
            if (last && last->span.source == use->span.source &&
                last->span.start == use->span.start) continue;
            diagnose(c->ctx,use->span,"E0400","While specializing '%s'",node_extra(fn)->generic_origin->name);
            last = use;
            ++notes;
        }
    }
}

bool check_program(Context *ctx, Module *root, bool require_main) {
    if (ctx->errors || ctx->failed) return false;
    Checker c = {.ctx=ctx, .temporary={.pool=ctx->pool}};
    attempt(&c,root,require_main);
    context_free(&c.temporary);
    return !ctx->errors && !ctx->failed;
}
