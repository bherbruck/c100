#include "sema.h"
#include <string.h>

/* Each source evaluation step is a graph vertex. Owners and handles flow forward and
 * must agree exactly at a join. Loans flow backward by union, ending at last
 * use. A path through a child loan may use an otherwise suspended parent.
 * Projections of one root overlap except for a proved sibling map pair. */
typedef enum { NONE, READ, WRITE, SHARED, EXCLUSIVE, TAKE, EMPTY, DEFINE, USE, END, EXIT, SUSPEND } Action;
typedef struct Resource Resource;
typedef struct Event Event;
struct Resource {
    Node *key, *root;
    Resource *parent, *next;
    bool owner, exclusive, reservation;
    unsigned word;
    uint64_t mask;
};
struct Event {
    Action action;
    Node *at, *root, *map_input;
    Resource *path;
    Event *next, *alt, *previous;
    uint64_t *live, *owned;
    bool reached;
};
typedef struct {
    Context *ctx;
    Resource *resources;
    bool async;
    unsigned count, events;
    Event *first, *tail, *last, *head, *done;
} Flow;

static bool owner(Type *t) {
    return task_handle(t) || (t->kind == TY_PTR && (t->flags & F_OWN));
}

static bool borrow(Type *t) {
    return t->kind == TY_SLICE || (t->kind == TY_PTR && !owner(t));
}

static Resource *find(Flow *f, Node *key) {
    for (Resource *r=f->resources; r; r=r->next) if (r->key == key) return r;
    return NULL;
}

static Resource *track(Flow *f, Node *key, Node *origin, bool exclusive) {
    Resource *r = arena_alloc(f->ctx,sizeof *r);
    r->key = key;
    r->parent = find(f,origin);
    r->root = r->parent ? r->parent->root : origin;
    r->exclusive = exclusive;
    r->owner = key == origin && owner(key->type);
    r->word = f->count / 64;
    r->mask = UINT64_C(1) << (f->count++ % 64);
    r->next = f->resources;
    f->resources = r;
    return r;
}

static Event *vertex(Flow *f, Node *at) {
    Event *e = arena_alloc(f->ctx,sizeof *e);
    e->at = at;
    e->previous = f->last;
    f->last = e;
    f->events++;
    return e;
}

static void link(Flow *f, Event *e) {
    if (f->tail) f->tail->next = e;
    f->tail = e;
}

static Event *step(Flow *f, Node *at, Action action, Node *path) {
    Event *e = vertex(f,at);
    e->action = action;
    e->path = find(f,path);
    e->root = e->path ? e->path->root : path;
    link(f,e);
    return e;
}

/* Region allocations have distinct origins. Other borrow constructors
 * preserve their source root, including projections and reborrows. */
static Node *base(Node *n) {
    while (n) {
        switch (n->kind) {
        case N_ID: return n->binding;
        case N_DOT: if (!n->binding || n->binding->kind != N_FIELD) return NULL;
            /* fall through */
        case N_UNARY: case N_INDEX: n = n->left; break;
        case N_CALL:
            if (n->type->kind != TY_SLICE) return n;
            n = n->args;
            break;
        default: return NULL;
        }
    }
    return NULL;
}

static void expression(Flow *f, Node *n);

/* Lowering saves an address before evaluating an index or the RHS of an
 * assignment, even if the destination is an empty owner slot. Track these
 * temporary pointers without strengthening existing alias checks. */
static void reserved_operand(Flow *f, Node *n) {
    if (!f->async) {
        expression(f,n->right);
        return;
    }
    track(f,n,NULL,false);
    step(f,n,DEFINE,n);
    expression(f,n->right);
    step(f,n,USE,n);
}

static void access(Flow *f, Node *n, Action action) {
    Node *origin = base(n);
    if (n->kind == N_CALL) expression(f,n);
    else if (n->kind == N_DOT || n->kind == N_INDEX) {
        access(f,n->left,READ);
        if (n->kind == N_INDEX) reserved_operand(f,n);
    } else if (n->kind == N_UNARY) expression(f,n->left);
    else if (n->kind != N_ID) expression(f,n);
    if (origin) step(f,n,action,origin);
}

static void captures(Flow *f, Node *lambda, bool create) {
    for (Node *p=node_extra(lambda)->captures; p; p=p->next) {
        bool loan = (p->flags & F_REF) || borrow(p->type);
        if (create) {
            step(f,p,loan ? SHARED : READ,p->binding);
            if (loan) {
                track(f,p,p->binding,false);
                step(f,p,DEFINE,p);
            }
        } else if (loan) step(f,p,USE,p);
    }
}

static void call(Flow *f, Node *n) {
    Node *callee = n->left;
    Node *a = n->args;
    if (!callee->type) {
        if (strcmp(callee->name,"free") == 0) {
            if (a->kind == N_ID) step(f,a,TAKE,a->binding);
            else expression(f,a);
        } else if (strcmp(callee->name,"alloc") == 0) {
            expression(f,a->next ? a->next : a);
        } else {
            access(f,a,n->type->flags & F_MUT ? EXCLUSIVE : SHARED);
            /* Evaluation of bounds may read the source length. Reserve the
             * destination through both bounds, with exclusivity at creation. */
            Resource *bounds = track(f,n,base(a),false);
            bounds->reservation = (n->type->flags & F_MUT) != 0;
            step(f,n,DEFINE,n);
            expression(f,a->next);
            expression(f,a->next->next);
            step(f,n,USE,n);
        }
        return;
    }
    expression(f,callee);
    Node *fn = callee->type->decl;
    Node *p = node_extra(fn)->params;
    /* The context pointer for a concrete closure is materialized before
     * evaluating any arguments, including for a copy-only environment. */
    bool environment = f->async && callee->type->representation == CALL_CLOSURE;
    if (environment) {
        track(f,callee,NULL,false);
        step(f,callee,DEFINE,callee);
    }
    /* Keep earlier borrowed arguments live through all later arguments. */
    for (; a; a=a->next,p=p->next) {
        expression(f,a);
        if (a->kind == N_BORROW_FN) {
            /* Keep both the binding and any loans captured by the lambda
             * live through evaluation of all subsequent arguments. */
            Node *origin = a->args->binding;
            step(f,a,SHARED,origin);
            track(f,a,origin,false);
            step(f,a,DEFINE,a);
        } else if (owner(p->type)) {
            /* The callee does not own this argument until the entire
             * argument list has evaluated. A later ? can still exit. */
            track(f,a,a,false);
            step(f,a,DEFINE,a);
        } else if (borrow(p->type)) {
            bool mut = (p->type->flags & F_MUT) != 0;
            Node *origin = base(a);
            step(f,a,mut ? EXCLUSIVE : SHARED,origin);
            track(f,a,origin,mut);
            step(f,a,DEFINE,a);
        }
    }
    p = node_extra(fn)->params;
    for (a=n->args; a; a=a->next,p=p->next) {
        if (a->kind == N_BORROW_FN) {
            step(f,a,USE,a);
            captures(f,a->args->type->decl,false);
        } else if (owner(p->type)) step(f,a,TAKE,a);
        else if (borrow(p->type)) step(f,a,USE,a);
    }
    if (environment) step(f,callee,USE,callee);
    captures(f,fn,false);
}

static void expression(Flow *f, Node *n) {
    if (!n) return;
    switch (n->kind) {
    case N_ID:
        step(f,n,READ,n->binding);
        if (n->type->kind == TY_FN) captures(f,n->type->decl,false);
        break;
    case N_LAMBDA: captures(f,n,true); break;
    case N_CALL: call(f,n); break;
    case N_AWAIT: case N_SPAWN:
        if (n->left->kind == N_ID) step(f,n,TAKE,n->left->binding);
        else expression(f,n->left);
        if (n->kind == N_AWAIT) step(f,n,SUSPEND,NULL);
        break;
    case N_PARALLEL: {
        Node *in=n->args, *out=n->type->kind==TY_ARRAY ? NULL : in->next;
        if (n->flags & F_PARALLEL_BLOCK) {
            /* Only bare scalar bindings, no intervening user expressions. */
            for (Node *a=in->args;a;a=a->next) expression(f,a);
            for (Node *a=out->args;a;a=a->next) access(f,a,WRITE);
            break;
        }
        /* In-place indexed updates snapshot the read before taking the
         * exclusive loan. No second descriptor aliases the destination. */
        bool snapshot=indexed_update(n);
        for (Node *arg=in;arg;arg=arg->next) {
            Event *before=f->tail;
            expression(f,arg);
            if (arg==in && snapshot) continue;
            if (arg==in || arg==out) {
                Node *origin=base(arg);
                Event *access=step(f,arg,arg==in ? SHARED : EXCLUSIVE,origin);
                if (arg==out && !snapshot) {
                    // A direct view_mut reserves its base before checking
                    // the bounds. Label that access, never a bound's reads.
                    if (out->kind==N_ID) access->map_input=in;
                    else if (out->kind==N_CALL && before && before->next &&
                             before->next->action==EXCLUSIVE && before->next->at==out->args)
                        access->map_input=before->next->map_input=in;
                }
                track(f,arg,origin,arg==out);
                step(f,arg,DEFINE,arg);
            }
        }
        if (!snapshot) step(f,in,USE,in);
        if (out) step(f,out,USE,out);
        break;
    }
    case N_FLOAT_BUILTIN:
        for (Node *a=n->args; a; a=a->next) expression(f,a);
        break;
    case N_CANCEL: expression(f,n->args); break;
    case N_CANCELLED: case N_NOW_TICKS: break;
    case N_PAUSE: case N_READ_BYTE:
        expression(f,n->left);
        step(f,n,SUSPEND,NULL);
        break;
    case N_VARIANT: case N_BORROW_FN: expression(f,n->args); break;
    case N_TRY: {
        /* The failure alternative returns normally. Check all live
         * resources here, including pending owner arguments. */
        expression(f,n->left);
        Event *branch = step(f,n,NONE,NULL);
        branch->alt = vertex(f,n);
        branch->alt->action = EXIT;
        break;
    }
    case N_UNARY:
        if (!strcmp(n->name,"move")) step(f,n,TAKE,n->left->binding);
        else if (n->name[0] == '&') access(f,n->left,n->type->flags & F_MUT ? EXCLUSIVE : SHARED);
        else expression(f,n->left);
        break;
    case N_DOT:
        if (!n->binding || n->binding->kind == N_FIELD) expression(f,n->left);
        break;
    case N_BINARY:
        expression(f,n->left);
        if (n->name[0] == '&' || n->name[0] == '|') {
            Event *branch = step(f,n,NONE,NULL);
            expression(f,n->right);
            branch->alt = step(f,n,NONE,NULL);
        } else expression(f,n->right);
        break;
    case N_INDEX: {
        expression(f,n->left);
        Node *origin = base(n->left);
        if (origin) step(f,n,READ,origin);
        reserved_operand(f,n);
        if (origin) step(f,n,READ,origin);
        break;
    }
    case N_ARRAY: case N_RECORD:
        for (Node *a=n->args; a; a=a->next) expression(f,a);
        break;
    default: expression(f,n->left); break;
    }
}

static void statement(Flow *f, Node *n) {
    switch (n->kind) {
    case N_BLOCK:
        for (Node *s=n->body; s; s=s->next) statement(f,s);
        for (Node *s=n->body; s; s=s->next)
            if (s->kind == N_LOCAL && owner(s->type)) step(f,s,END,s);
        break;
    case N_LOCAL:
        expression(f,n->left);
        if (owner(n->type) || borrow(n->type)) {
            track(f,n,owner(n->type) ? n : base(n->left),n->type->flags & F_MUT);
            step(f,n,DEFINE,n);
        }
        break;
    case N_ASSIGN:
        if (owner(n->left->type)) {
            step(f,n,EMPTY,n->left->binding);
            reserved_operand(f,n);
            step(f,n,DEFINE,n->left->binding);
        } else {
            access(f,n->left,WRITE);
            Resource *r = track(f,n,base(n->left),false);
            r->reservation = true;
            step(f,n,DEFINE,n);
            expression(f,n->right);
            step(f,n,USE,n);
        }
        break;
    case N_IF: case N_MATCH: {
        /* Both tagged alternatives have copyable, borrow-free payloads.
         * The same owner agreement and backward loan union apply as in if. */
        Node *first = n->kind == N_MATCH ? n->args->body : n->body;
        Node *second = n->kind == N_MATCH ? n->args->next->body : node_extra(n)->other;
        expression(f,n->left);
        Event *branch = step(f,n,NONE,NULL);
        statement(f,first);
        Event *yes = f->tail;
        f->tail = NULL;
        branch->alt = step(f,n,NONE,NULL);
        if (second) statement(f,second);
        Event *join = step(f,n,NONE,NULL);
        if (yes) yes->next = join;
        break;
    }
    case N_WHILE: {
        Event *head = f->head, *done = f->done;
        f->head = step(f,n,NONE,NULL);
        for (Node *p=node_extra(n)->clauses; p; p=p->next) expression(f,p->left);
        expression(f,n->left);
        Event *branch = step(f,n,NONE,NULL);
        branch->alt = f->done = vertex(f,n);
        statement(f,n->body);
        if (f->tail) f->tail->next = f->head;
        f->tail = f->done;
        f->head = head;
        f->done = done;
        break;
    }
    case N_BREAK: case N_CONTINUE:
        step(f,n,NONE,NULL)->next = n->kind == N_BREAK ? f->done : f->head;
        f->tail = NULL;
        break;
    case N_RETURN:
        expression(f,n->left);
        step(f,n,EXIT,NULL);
        f->tail = NULL;
        break;
    case N_ARENA: case N_SCOPE: statement(f,n->body); break;
    default: expression(f,n->left); break;
    }
}

static void liveness(Flow *f, unsigned words) {
    bool changed;
    do {
        changed = false;
        for (Event *e=f->last; e; e=e->previous) {
            for (unsigned w=0; w<words; ++w) {
                uint64_t bits = e->next ? e->next->live[w] : 0;
                if (e->alt) bits |= e->alt->live[w];
                Resource *r=e->path;
                if (r && !r->owner && r->word == w) {
                    if (e->action == DEFINE) bits &= ~r->mask;
                    else bits |= r->mask;
                }
                if (bits != e->live[w]) {
                    e->live[w] = bits;
                    changed = true;
                }
            }
        }
    } while (changed);
}

static bool via(Resource *path, Resource *ancestor) {
    for (; path; path=path->parent)
        if (path == ancestor) return true;
    return false;
}

/* Endpoints are checked usize literals, never computed addresses.
 * Return no range for dynamic, reversed, empty or out-of-bounds views. */
static Node *array_range(Node *arg, uint64_t *lo, uint64_t *hi) {
    Node *base=arg;
    if (arg->kind==N_CALL && !arg->left->type && arg->type->kind==TY_SLICE) base=arg->args;
    if (base->kind!=N_ID || base->type->kind!=TY_ARRAY) return NULL;
    *lo=0;
    *hi=base->type->length;
    if (base!=arg) {
        Node *a=base->next, *b=a->next;
        if (a->kind!=N_INT || b->kind!=N_INT || a->value>=b->value || b->value>*hi) return NULL;
        *lo=a->value;
        *hi=b->value;
    }
    return base;
}

/* Only the two exclusive accesses constructing this output may
 * coexist with the first argument's own shared loan. No third access
 * inherits the exception, even if it names the same array. */
static bool sibling_views(Node *input) {
    Node *output=input->next;
    if (input->kind!=N_CALL || output->kind!=N_CALL) return false;
    uint64_t a,b,c,d;
    Node *x=array_range(input,&a,&b), *y=array_range(output,&c,&d);
    return x && y && x->binding==y->binding && (b<=c || d<=a);
}

static const char *validate(Flow *f, Event *e, uint64_t *out) {
    Resource *p=e->path;
    if (e->action == EXIT || e->action == SUSPEND) {
        /* Outstanding siblings may cross suspension. All other linear
         * resources, and every loan live on a successor, must have ended. */
        for (Resource *r=f->resources; r; r=r->next) {
            if (r->owner && (out[r->word] & r->mask)) {
                bool handle = task_handle(r->key->type);
                if (e->action == EXIT)
                    return handle ? "Unconsumed task or join at function exit" : "Live owner at function exit";
                if (!handle) return "Live owner across suspension";
            }
            if (e->action == SUSPEND && (e->live[r->word] & r->mask))
                return "Live loan or reserved address across suspension";
        }
        return NULL;
    }
    if (e->action == NONE || e->action == USE) return NULL;
    if (p && p->owner) {
        bool live = (out[p->word] & p->mask) != 0;
        if (e->action == EMPTY) return live ? "Cannot overwrite a live owner" : NULL;
        if (e->action == END) {
            if (!live) return NULL;
            return task_handle(p->key->type) ? "Unconsumed task or join at scope exit" : "Live owner at scope exit";
        }
        if (e->action == DEFINE) {
            if (live) return "Cannot overwrite a live owner";
            out[p->word] |= p->mask;
        } else if (!live) {
            if (task_handle(p->key->type)) return "Task or join handle has already been consumed";
            return "Owner has already been consumed";
        } else if (e->action == TAKE) out[p->word] &= ~p->mask;
    }
    if (e->action == DEFINE) return NULL;
    bool mut = e->action == WRITE || e->action == EXCLUSIVE || e->action == TAKE;
    for (Resource *r=f->resources; r; r=r->next) {
        if (r->owner || r->root != e->root || !(e->live[r->word] & r->mask) || via(p,r)) continue;
        if (e->action==EXCLUSIVE && e->map_input && e->map_input==r->key && !r->exclusive &&
            !r->reservation && sibling_views(e->map_input)) continue;
        if (mut || r->exclusive || (r->reservation && e->action == SHARED))
            return "Access conflicts with a live loan";
    }
    return NULL;
}

static void map_conflict(Diagnostic *d, Node *in, Node *site) {
    uint64_t a,b,c,e;
    Node *x=array_range(in,&a,&b), *y=array_range(in->next,&c,&e);
    if (!x || !y || y!=site || x->binding!=y->binding || b<=c || e<=a) return;
    d->map_input=x->span;
    d->map_start=a>c ? a : c;
    d->map_end=b<e ? b : e;
}

static void analyze_flow(Context *ctx, Node *function, Context *scratch) {
    Flow f = {.ctx=scratch,.async=(function->flags & F_ASYNC) != 0};
    f.first = step(&f,function,NONE,NULL);
    for (Node *p=node_extra(function)->params; p; p=p->next) {
        if (owner(p->type) || borrow(p->type)) {
            track(&f,p,p,p->type->flags & F_MUT);
            step(&f,p,DEFINE,p);
        }
    }
    statement(&f,function->body);
    step(&f,function,EXIT,NULL);
    if (!f.count) return;
    unsigned words = (f.count + 63) / 64;
    if ((uint64_t)f.events * words > 4000000) {
        diagnose(ctx,function->span,"E0500","Resource analysis limit exceeded");
        return;
    }
    size_t bytes = words * sizeof(uint64_t);
    for (Event *e=f.last; e; e=e->previous) {
        e->live = arena_alloc(scratch,bytes);
        e->owned = arena_alloc(scratch,bytes);
    }
    liveness(&f,words);
    Event **queue = arena_alloc(scratch,f.events * sizeof *queue);
    f.first->reached = true;
    queue[0] = f.first;
    uint64_t *out = arena_alloc(scratch,bytes);
    for (unsigned i=0,end=1; i<end; i++) {
        Event *e = queue[i];
        memcpy(out,e->owned,bytes);
        const char *error = validate(&f,e,out);
        if (error) {
            Diagnostic *d=diagnose(ctx,e->at->span,"E0500","%s",error);
            if (d && e->map_input) map_conflict(d,e->map_input,e->at);
            return;
        }
        Event *succ[] = {e->next,e->alt};
        for (unsigned j=0; j<2; ++j) {
            Event *s = succ[j];
            if (!s) continue;
            if (!s->reached) {
                s->reached = true;
                queue[end++] = s;
                memcpy(s->owned,out,bytes);
            } else if (memcmp(s->owned,out,bytes)) {
                diagnose(ctx,s->at->span,"E0500","Owner or task liveness differs across paths");
                return;
            }
        }
    }
}

/* The event graph points into the checked tree, never the reverse.
 * Diagnostics belong to the caller. Retire all per-function dataflow
 * storage on every exit, including a resource limit or a failed join. */
void check_ownership(Context *ctx, Node *function) {
    Context scratch = {.pool=ctx->pool};
    analyze_flow(ctx, function, &scratch);
    context_free(&scratch);
}
