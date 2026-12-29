#include "proof.h"
#include "numerical.h"
#include "semantic_cache.h"
#include "linear.h"
#include "../runtime/runtime.h"
#include <inttypes.h>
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
    Node *origin;
    bool positive;
    struct Reason *next;
} Reason;

typedef struct {
    Binding *vars;
    Fact *facts;
    Reason *path;
    Term *clock; /* observed virtual time within one uninterrupted poll */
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

/* Optional, report-local identities. A source site may yield zero goals
 * (a pruned branch), or many (returns, backedges, inlined expressions).
 * Only JSON reporting retains temporary symbolic arenas. */
typedef enum { INTEGER, MEMORY, CONTRACT, RESOURCE, FLOAT_DOMAIN, LIBRARY, DOMAIN_COUNT } Domain;
static const char *const domains[] = {
    "integer-boolean", "memory", "functions-loops", "tasks-resources",
    "floating-point", "domain-libraries"
};
typedef struct {
    unsigned proved, refuted, unknown, unsupported, timeout;
} Coverage;
typedef struct Site {
    Node *node;
    const char *kind;
    unsigned id, owner, generated;
    struct Site *next, *collision;
} Site;
/* Capture references during verification and inspect them only after
 * the last decision. A retained function arena owns its roots, atoms
 * and facts. Sources and types belong to the enclosing checked program. */
enum { SNAPSHOT_BYTES=32*1024*1024, FORMULA_NODES=65536, LABEL_BYTES=4*1024*1024 };
typedef enum {
    FORM_PREDICATE, FORM_UNSUPPORTED, FORM_REFUTED, FORM_INFEASIBLE, FORM_SUMMARY,
    FORM_PRODUCT, FORM_FUSED, FORM_SEPARATE, FORM_PRODUCT_ADD, FORM_FIELD_DISPATCH
} FormKind;
static const char *const form_names[]={
    "predicate", "unsupported", "entry-refuted", "entry-infeasible", "termination-summary",
    "ieee-product-v1", "ieee-fma-v1", "ieee-mul-add-v1", "ieee-product-add-v1", "thin-field-dispatch-v1"
};
typedef struct Origin {
    const void *object;
    const char *role;
    Node *source, *basis;
    Term *container;
    struct Origin *next;
} Origin;
typedef struct Root {
    FormKind kind;
    Term *predicate;
    Fact *facts;
    struct Root *next;
} Root;
typedef struct Definition {
    Node *fn;
    unsigned id, count, returns, propagated;
    bool infeasible, fallthrough;
    Context snapshot;
    Root *first, *last;
    Origin *annotations;
    struct Definition *next;
} Definition;
typedef struct {
    Site *buckets[2048], *first, *last;
    Definition *functions, *current;
    unsigned sites, blocked, guarded;
    size_t retained;
    Coverage overall, domain[DOMAIN_COUNT];
} Inventory;

/* Per-candidate memo. A visiting entry stays false, so a recursive edge
 * conservatively sends the whole path through fresh proof checking. */
typedef struct ProofReuse {
    const Node *fn;
    bool stable;
    struct ProofReuse *next;
} ProofReuse;

typedef struct {
    Context *ctx, store;
    const Context *previous;
    ProofReuse *reuse[257];
    Inventory *inventory;
    Node *premise, *exit;
    Pending *pending[256];
    Tagged *tags[256];
    Node *fn;
    Binding *entry;
    FILE *out;
    char *json;
    size_t used, capacity;
    unsigned count, unknown, refuted, depth, ordinal, inline_work;
    unsigned functions, total, asynchronous, suspensions;
    bool strict, required, timeout, terminating, noted_instance, private_scalars;
    clock_t start;
    long limit;
} Proof;

static void annotate(Proof *p, const void *object, const char *role, Node *at,
                     Node *basis, Term *container) {
    if (!p->inventory) return;
    Definition *d=p->inventory->current;
    Origin *o=arena_alloc(&p->store,sizeof *o);
    *o=(Origin){object,role,at,basis,container,d->annotations};
    d->annotations=o;
}

static Term *atom(Proof *p, Type *type, const char *role, Node *at, Term *container) {
    Term *v=fresh(&p->store,type);
    annotate(p,v,role,at,NULL,container);
    return v;
}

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

static Domain domain(const char *kind) {
    if (!strcmp(kind,"floating conversion") || !strcmp(kind,"accuracy")) return FLOAT_DOMAIN;
    if (!strcmp(kind,"overflow") || !strcmp(kind,"cast") ||
        !strcmp(kind,"division overflow") || !strcmp(kind,"nonzero divisor")) return INTEGER;
    if (!strcmp(kind,"index bounds") || !strcmp(kind,"view bounds")) return MEMORY;
    if (!strcmp(kind,"allocation") || !strcmp(kind,"parallel batch") || !strcmp(kind,"task allocation") ||
        !strcmp(kind,"await target") || !strcmp(kind,"timer deadline")) return RESOURCE;
    return CONTRACT;
}

static Site *site(Proof *p, Node *n, const char *kind) {
    Inventory *inv=p->inventory;
    Site **bucket=&inv->buckets[((uintptr_t)n>>4)%2048];
    for (Site *s=*bucket; s; s=s->collision)
        if (s->node==n && !strcmp(s->kind,kind)) return s;
    Site *s=arena_alloc(p->ctx,sizeof *s);
    *s=(Site){.node=n,.kind=kind,.id=++inv->sites,.collision=*bucket};
    *bucket=s;
    if (inv->last) inv->last->next=s;
    else inv->first=s;
    inv->last=s;
    return s;
}

static void tally(Coverage *c, Verdict v, bool supported, bool timeout) {
    if (v==PROVED) ++c->proved;
    else if (v==REFUTED) ++c->refuted;
    else {
        ++c->unknown;
        if (!supported) ++c->unsupported;
        else if (timeout) ++c->timeout;
    }
}

static void source(Proof *p, Node *n) {
    append(p,"{\"module\":\"%s\",\"start\":%zu,\"end\":%zu}",
           node_module(n)->name,n->span.start,n->span.end);
}

static void classify(Proof *p, Node *at, const char *kind, Verdict v, bool blocked, bool supported) {
    Inventory *inv=p->inventory;
    Domain d=domain(kind);
    Site *s=site(p,at,kind);
    ++s->generated;
    if (at==p->fn || at->kind==N_REQUIRES) s->owner=inv->current->id;
    ++inv->current->count;
    if (!strcmp(kind,"infeasible precondition")) inv->current->infeasible=true;
    if (blocked) ++inv->blocked;
    else if (v!=PROVED) ++inv->guarded;
    tally(&inv->overall,v,supported,p->timeout);
    tally(&inv->domain[d],v,supported,p->timeout);
    const char *reason=v!=UNKNOWN ? "decided" : !supported ? "unsupported" :
                       p->timeout ? "timeout" : "inconclusive";
    append(p,",\"id\":%u,\"functionId\":%u,\"siteId\":%u,\"domain\":\"%s\","
           "\"analysis\":\"%s\",\"certificate\":\"missing\",\"scope\":\"typed-ast\"",
           p->count+1,inv->current->id,s->id,domains[d],reason);
    if (p->premise) {
        append(p,",\"clause\":");
        source(p,p->premise);
    }
    if (p->exit) {
        const char *how=p->exit->kind==N_TRY ? "propagation" :
                        p->exit->kind==N_RETURN ? "return" : "fallthrough";
        append(p,",\"exit\":{\"kind\":\"%s\",\"site\":",how);
        source(p,p->exit);
        append(p,"}");
    }
}

/* Reconcile the generated goals with potential sites independently of
 * path pruning. Conditional checks can be absent for other reasons too,
 * e.g. an inlined return needs no separate call termination obligation. */
static void candidates(Proof *p, Definition *def, Node *nodes) {
    for (Node *n=nodes; n; n=n->next) {
        bool total=(def->fn->flags&F_TERMINATES)!=0;
#define SITE(k) (site(p,n,k)->owner=def->id)
        switch (n->kind) {
        case N_LAMBDA: continue; /* inventoried in its own definition */
        case N_BINARY:
            if (n->left->type->kind==TY_FLOAT) break;
            if (strchr("+-*",n->name[0])) SITE("overflow");
            else if (strchr("/%",n->name[0])) {
                SITE("nonzero divisor");
                if (n->type->is_signed) SITE("division overflow");
            }
            break;
        case N_UNARY:
            if (n->name[0]=='-' && n->type->kind!=TY_FLOAT) SITE("overflow");
            break;
        case N_CAST:
            if (n->type->kind==TY_INT)
                SITE(n->left->type->kind==TY_FLOAT ? "floating conversion" : "cast");
            break;
        case N_INDEX: SITE("index bounds"); break;
        case N_PAUSE: if (n->left) SITE("timer deadline"); break;
        case N_AWAIT: SITE("await target"); break;
        case N_CALL: {
            Node *callee=n->left;
            if (callee->kind==N_ID && !callee->binding) {
                if (!strcmp(callee->name,"alloc")) SITE("allocation");
                if (!strcmp(callee->name,"view") || !strcmp(callee->name,"view_mut"))
                    SITE("view bounds");
                break;
            }
            Node *target=callee->binding;
            bool direct=target && target->kind==N_FUNC;
            Node *signature=direct ? target : callee->type->decl;
            for (Node *q=node_extra(signature)->clauses; q; q=q->next)
                if (q->kind==N_REQUIRES) { SITE("requires"); break; }
            if (!direct) SITE("indirect call");
            if (n->type->kind==TY_TASK) SITE("task allocation");
            else if (total && (!direct || !(target->flags&F_TERMINATES))) SITE("call termination");
            break;
        }
        case N_WHILE: {
            Node *q=node_extra(n)->clauses;
            while (q && q->kind!=N_DECREASES) q=q->next;
            if (total && !q) SITE("loop termination");
            break;
        }
        case N_PROVE: SITE("prove"); break;
        case N_CHECK: SITE("check"); break;
        case N_ENSURES: SITE("ensures"); break;
        case N_PARALLEL: SITE("parallel batch"); break;
        case N_ACCURACY: SITE("accuracy"); break;
        case N_DECREASES: SITE("decreases"); break;
        case N_INVARIANT: SITE("invariant entry"); SITE("invariant preservation"); break;
        default: break;
        }
#undef SITE
        candidates(p,def,n->left);
        candidates(p,def,n->right);
        candidates(p,def,n->args);
        candidates(p,def,n->body);
        candidates(p,def,node_extra(n)->other);
        candidates(p,def,node_extra(n)->clauses);
    }
}

static void coverage(Proof *p, Coverage *c) {
    append(p,"{\"total\":%u,\"proved\":%u,\"refuted\":%u,\"unknown\":%u,"
           "\"unsupported\":%u,\"timeout\":%u,\"inconclusive\":%u}",
           c->proved+c->refuted+c->unknown,c->proved,c->refuted,c->unknown,
           c->unsupported,c->timeout,c->unknown-c->unsupported-c->timeout);
}

/* Shallow descriptors keep recursive nominal types and shared aggregate
 * layouts bounded. They locate concrete inputs, not a replayable signature. */
static void describe(Proof *p, Type *type) {
    if (!type) { append(p,"null"); return; }
    append(p,"{\"name\":\"%s\"",type->name);
    if (type->kind==TY_INT)
        append(p,",\"bits\":%u,\"signed\":%s",type->bits,type->is_signed ? "true" : "false");
    append(p,"}");
}

/* Reporting is a post-pass. Never use the inspection budget to bound
 * decide(), prune a path, or change enforcement. IDs follow first use
 * in obligation order, children before parents. Addresses never escape
 * the snapshot and do not determine iteration order. */
enum { GRAPH_BUCKETS=8192 };
typedef struct Ref {
    const void *key;
    const Origin *origin;
    unsigned id, function, a, b;
    bool fact;
    struct Ref *collision, *parent, *next;
} Ref;
typedef struct {
    Context *scratch;
    Origin *origins[GRAPH_BUCKETS];
    Ref *seen[GRAPH_BUCKETS], *terms, *facts;
    Ref **term_tail, **fact_tail;
    unsigned function, nodes, term_count, fact_count;
    size_t labels;
    const char *limit;
} Graph;

static size_t slot(const void *key) {
    return ((uintptr_t)key>>4)%GRAPH_BUCKETS;
}

/* Source identifiers can be much larger than the rest of a vertex.
 * Bound their repeated serialization independently of node count. */
static void label(Graph *g, const char *name) {
    if (!name || g->limit) return;
    size_t n=strlen(name);
    if (n>LABEL_BYTES-g->labels) g->limit="label-limit";
    else g->labels+=n;
}

static void location_label(Graph *g, const Node *n) {
    if (n && node_module(n)) label(g,node_module(n)->name);
}

static Ref *reference(Graph *g, const void *key, bool fact) {
    if (!key || g->limit) return NULL;
    size_t h=slot(key);
    for (Ref *r=g->seen[h]; r; r=r->collision)
        if (r->key==key) return r;
    if (g->nodes==FORMULA_NODES) { g->limit="node-limit"; return NULL; }
    ++g->nodes;
    Ref *r=arena_alloc(g->scratch,sizeof *r);
    r->key=key;
    r->fact=fact;
    r->function=g->function;
    for (Origin *o=g->origins[h]; o; o=o->next)
        if (o->object==key) { r->origin=o; break; }
    if (r->origin) {
        location_label(g,r->origin->source);
        location_label(g,r->origin->basis);
    }
    if (!fact) {
        const Type *t=inspect_term(key).type;
        if (t) {
            label(g,t->name);
            if (t->elem) label(g,t->elem->name);
            if (t->error) label(g,t->error->name);
            if (t->kind==TY_STRUCT || t->kind==TY_ENUM) location_label(g,t->decl);
        }
    }
    if (g->limit) return NULL;
    r->collision=g->seen[h];
    g->seen[h]=r;
    return r;
}

/* The terms and fact lists are persistent DAGs. A single local updated
 * in a long sequence can have much greater depth than the syntax tree.
 * Walk iteratively with back-pointers, visiting each shared node once. */
static unsigned intern(Graph *g, const void *key, bool fact) {
    Ref *root=reference(g,key,fact);
    for (Ref *r=root; r && !r->id; ) {
        const void *a, *b;
        if (r->fact) {
            FactView f=inspect_fact(r->key);
            a=f.next;
            b=f.test;
        } else {
            TermView t=inspect_term(r->key);
            a=r->origin && r->origin->container ? r->origin->container : t.left;
            b=t.right;
        }
        Ref *left=reference(g,a,r->fact);
        if (left && !left->id) { left->parent=r; r=left; continue; }
        Ref *right=reference(g,b,false);
        if (right && !right->id) { right->parent=r; r=right; continue; }
        if (g->limit) return 0;
        r->a=left ? left->id : 0;
        r->b=right ? right->id : 0;
        if (r->fact) {
            r->id=++g->fact_count;
            *g->fact_tail=r;
            g->fact_tail=&r->next;
        } else {
            r->id=++g->term_count;
            *g->term_tail=r;
            g->term_tail=&r->next;
        }
        r=r->parent;
    }
    return root ? root->id : 0;
}

static void formula_source(Proof *p, const Origin *o) {
    append(p,",\"role\":\"%s\",\"source\":",o ? o->role : "opaque");
    if (o && o->source && node_module(o->source)) source(p,o->source);
    else append(p,"null");
    if (o && o->basis && node_module(o->basis)) {
        append(p,",\"basis\":");
        source(p,o->basis);
    }
}

static void atom_type(Proof *p, const Type *t) {
    static const char *const kinds[]={
        [TY_ERROR]="error",[TY_VOID]="void",[TY_INT]="integer",[TY_BOOL]="boolean",
        [TY_ENUM]="enum",[TY_STRUCT]="struct",[TY_ARRAY]="array",[TY_PTR]="pointer",
        [TY_SLICE]="slice",[TY_FN]="function",[TY_ARENA]="arena",[TY_OPTION]="option",
        [TY_RESULT]="result",[TY_TASK]="task",[TY_JOIN]="join",[TY_FLOAT]="float"
    };
    if (!t) { append(p,"null"); return; }
    append(p,"{\"kind\":\"%s\",\"name\":\"%s\"",kinds[t->kind],t->name ? t->name : "unknown");
    if (t->bits)
        append(p,",\"bits\":%u,\"signed\":%s",t->bits,t->is_signed ? "true" : "false");
    if (t->kind==TY_SLICE)
        append(p,",\"model\":\"usize-length\",\"exclusive\":%s",
               t->flags&F_MUT ? "true" : "false");
    if (t->elem && t->elem->name) append(p,",\"element\":\"%s\"",t->elem->name);
    if (t->error && t->error->name) append(p,",\"error\":\"%s\"",t->error->name);
    if ((t->kind==TY_STRUCT || t->kind==TY_ENUM) && t->decl && node_module(t->decl)) {
        append(p,",\"declaration\":");
        source(p,t->decl);
    }
    append(p,"}");
}

static void formula_term(Proof *p, const Ref *r) {
    static const char *const ops[]={
        [S_VAR]="var",[S_NUM]="number",[S_BIG]="unrepresentable",
        [S_ADD]="add",[S_SUB]="sub",[S_MUL]="mul",[S_DIV]="div",[S_REM]="rem",
        [S_LT]="lt",[S_LE]="le",[S_EQ]="eq",[S_NOT]="not",[S_AND]="and",[S_OR]="or"
    };
    TermView t=inspect_term(r->key);
    append(p,"%s{\"id\":%u,\"functionId\":%u,\"op\":\"%s\"",r->id==1 ? "" : ",",
           r->id,r->function,ops[t.op]);
    if (t.op==S_VAR) {
        append(p,",\"type\":");
        atom_type(p,t.type);
        formula_source(p,r->origin);
        if (r->origin && !strcmp(r->origin->role,"input"))
            append(p,",\"input\":%u",r->origin->source->index);
        if (r->a) append(p,",\"container\":%u",r->a);
    } else if (t.op==S_NUM) {
        append(p,",\"value\":\"%s%" PRIu64 "\"",t.negative ? "-" : "",t.magnitude);
    } else if (t.op!=S_BIG) {
        append(p,",\"args\":[%u",r->a);
        if (r->b) append(p,",%u",r->b);
        append(p,"]");
    }
    append(p,"}");
}

static void nullable_id(Proof *p, unsigned id) {
    if (id) append(p,"%u",id);
    else append(p,"null");
}

static void formulas(Proof *p) {
    Context scratch={0};
    Graph *g=arena_alloc(&scratch,sizeof *g);
    g->scratch=&scratch;
    g->term_tail=&g->terms;
    g->fact_tail=&g->facts;
    append(p,"\"formulas\":{\"version\":1,\"nodeLimit\":%u,\"snapshotByteLimit\":%u,"
           "\"labelByteLimit\":%u,\"roots\":[",FORMULA_NODES,SNAPSHOT_BYTES,LABEL_BYTES);
    unsigned id=0,omitted=0;
    for (Definition *d=p->inventory->functions; d; d=d->next) {
        g->function=d->id;
        for (Origin *o=d->annotations; o; ) {
            Origin *next=o->next;
            size_t h=slot(o->object);
            o->next=g->origins[h];
            g->origins[h]=o;
            o=next;
        }
        Root *q=d->first;
        for (unsigned i=0;i<d->count;i++) {
            unsigned facts=0,predicate=0;
            if (q && !g->limit) {
                facts=intern(g,q->facts,true);
                predicate=intern(g,q->predicate,false);
            }
            ++id;
            append(p,"%s{\"obligationId\":%u,",id==1 ? "" : ",",id);
            if (!q || g->limit) {
                ++omitted;
                append(p,"\"complete\":false,\"kind\":\"omitted\",\"reason\":\"%s\","
                       "\"predicate\":null,\"facts\":null}",q ? g->limit : "snapshot-limit");
            } else {
                append(p,"\"complete\":true,\"kind\":\"%s\",\"predicate\":",form_names[q->kind]);
                nullable_id(p,predicate);
                append(p,",\"facts\":");
                nullable_id(p,facts);
                if (q->kind==FORM_SUMMARY)
                    append(p,",\"obligationRange\":[%u,%u]",id-i,id);
                append(p,"}");
            }
            if (q) q=q->next;
        }
    }
    append(p,"],\"terms\":[");
    for (Ref *r=g->terms; r; r=r->next) formula_term(p,r);
    append(p,"],\"facts\":[");
    for (Ref *r=g->facts; r; r=r->next) {
        FactView f=inspect_fact(r->key);
        append(p,"%s{\"id\":%u,\"functionId\":%u,\"test\":%u,\"positive\":%s,\"previous\":",
               r->id==1 ? "" : ",",r->id,r->function,r->b,f.positive ? "true" : "false");
        nullable_id(p,r->a);
        formula_source(p,r->origin);
        append(p,"}");
    }
    append(p,"],\"omitted\":%u,\"truncated\":%s}",omitted,omitted ? "true" : "false");
    context_free(&scratch);
    for (Definition *d=p->inventory->functions; d; d=d->next)
        context_free(&d->snapshot);
}

static void inventory(Proof *p) {
    Inventory *inv=p->inventory;
    append(p,",\"inventory\":{\"version\":1,\"obligationVersion\":1,"
           "\"selection\":\"concrete-functions\",\"scope\":\"typed-ast\","
           "\"profile\":{\"target\":\"%s\",\"runtimeABI\":%d,\"integers\":\"checked\"},"
           "\"symbolic\":",C100_TARGET,C100_RUNTIME_ABI);
    coverage(p,&inv->overall);
    append(p,",\"enforcement\":{\"static\":%u,\"guarded\":%u,\"blocked\":%u},"
           "\"replay\":{\"status\":\"not-run\",\"checked\":0,\"missing\":%u},"
           "\"domains\":[",inv->overall.proved,inv->guarded,inv->blocked,p->count);
    for (unsigned d=0; d<DOMAIN_COUNT; ++d) {
        append(p,"%s{\"domain\":\"%s\",\"coverage\":\"%s\",\"symbolic\":",
               d ? "," : "",domains[d],d>FLOAT_DOMAIN || (d==FLOAT_DOMAIN && !p->ctx->uses_float) ? "omitted" : "partial");
        coverage(p,&inv->domain[d]);
        append(p,"}");
    }
    append(p,"],\"omitted\":[\"%s\",\"domain-libraries\",\"ownership-and-loans\","
           "\"initialized-memory\",\"scheduler-progress\",\"peak-resources\",\"native-code\","
           "\"foreign-behavior\"],\"functions\":[",
           p->ctx->uses_float ? "floating-point-arithmetic" : "floating-point");
    for (Definition *d=inv->functions; d; d=d->next) {
        Node *fn=d->fn;
        const char *name=node_extra(fn)->generic_origin ? node_extra(fn)->generic_origin->name : fn->name;
        append(p,"%s{\"id\":%u,\"function\":\"%s\",\"source\":",d->id==1 ? "" : ",",
               d->id,name ? name : "<lambda>");
        source(p,fn);
        append(p,",\"resultType\":");
        describe(p,fn->type->elem);
        append(p,",\"inputs\":[");
        for (Node *a=node_extra(fn)->params; a; a=a->next) {
            append(p,"%s{\"name\":\"%s\",\"type\":",a==node_extra(fn)->params ? "" : ",",a->name);
            describe(p,a->type);
            append(p,"}");
        }
        append(p,"]");
        if (node_extra(fn)->generic_use) { append(p,",\"firstUse\":"); source(p,node_extra(fn)->generic_use); }
        append(p,",\"obligations\":%u,\"entry\":\"%s\",\"assumptions\":[",
               d->count,d->infeasible ? "infeasible" : "not-established");
        unsigned count=0;
        for (Node *q=node_extra(fn)->clauses; q; q=q->next) if (q->kind==N_REQUIRES) {
            if (count++) append(p,",");
            source(p,q);
        }
        append(p,"],\"exits\":{\"returns\":%u,\"propagations\":%u,\"fallthrough\":%s}}",
               d->returns,d->propagated,d->fallthrough ? "true" : "false");
        candidates(p,d,node_extra(fn)->clauses);
        candidates(p,d,fn->body);
    }
    append(p,"],\"templates\":[");
    unsigned templates=0;
    for (Module *m=p->ctx->modules; m; m=m->next)
        for (Node *t=m->templates; t; t=t->next) {
            append(p,"%s{\"function\":\"%s\",\"source\":",templates++ ? "," : "",t->name);
            source(p,t);
            append(p,",\"coverage\":\"instances-only\"}");
        }
    append(p,"],\"sites\":[");
    unsigned skipped=0;
    for (Site *s=inv->first; s; s=s->next) {
        if (!s->generated) ++skipped;
        append(p,"%s{\"id\":%u,\"owner\":",s->id==1 ? "" : ",",s->id);
        if (s->owner) append(p,"%u",s->owner);
        else append(p,"null"); /* A predicate from a callback type alias. */
        append(p,",\"kind\":\"%s\",\"domain\":\"%s\",\"source\":",s->kind,domains[domain(s->kind)]);
        source(p,s->node);
        if (s->node->type && s->node->type->kind==TY_INT) {
            append(p,",\"operationType\":");
            describe(p,s->node->type);
        }
        append(p,",\"generated\":%u,\"coverage\":\"%s\"}",s->generated,
               s->generated ? "generated" : "not-generated");
    }
    append(p,"],");
    formulas(p);
    append(p,",\"siteCounts\":{\"selected\":%u,\"generated\":%u,\"notGenerated\":%u}}",
           inv->sites,inv->sites-skipped,skipped);
}

static void record(Proof *p, State s, Node *at, const char *kind, Verdict verdict,
                   bool mandatory, FormKind form, Term *predicate) {
    bool blocked = (mandatory || p->strict) && verdict != PROVED;
    const char *mode = blocked ? "blocked" : verdict == PROVED ? "static" : "guarded";
    const char *result = verdict == PROVED ? "proved" : verdict == REFUTED ? "refuted" : "unknown";
    Node *fn = p->fn, *use = node_extra(fn)->generic_use;
    const char *name = node_extra(fn)->generic_origin ? node_extra(fn)->generic_origin->name : fn->name;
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
               p->count ? "," : "", node_module(fn)->name, name ? name : "<lambda>",
               at->span.start, at->span.end, kind, result, mode, node_module(at)->name, ++p->ordinal);
        snippet(p, at);
        append(p,",\"mandatory\":%s",mandatory ? "true" : "false");
        classify(p,at,kind,verdict,blocked,form!=FORM_UNSUPPORTED);
        Definition *d=p->inventory->current;
        Root *root=arena_alloc(&p->store,sizeof *root);
        *root=(Root){form,predicate,form==FORM_SUMMARY ? NULL : s.facts,NULL};
        if (d->last) d->last->next=root;
        else d->first=root;
        d->last=root;
        if (use) append(p,",\"firstUse\":{\"module\":\"%s\",\"start\":%zu,\"end\":%zu}",
                        node_module(use)->name,use->span.start,use->span.end);
        append(p, ",\"path\":[");
        unsigned depth = 0;
        Reason *r=s.path;
        for (; r && depth<64; r=r->next, ++depth)
            append(p,"%s[%zu,%zu,%s]",depth ? "," : "",r->origin->span.start,r->origin->span.end,
                   r->positive ? "true" : "false");
        append(p,"],\"pathTruncated\":%s,\"pathOrigins\":[",r ? "true" : "false");
        r=s.path;
        for (unsigned i=0; i<depth; ++i,r=r->next)
            append(p,"%s\"%s\"",i ? "," : "",node_module(r->origin)->name);
        append(p,"]}");
    } else if (p->out)
        fprintf(p->out, "%s:%zu-%zu: %s %s (%s)\n", at->span.source->path, (size_t)at->span.start,
                (size_t)at->span.end, kind, result, mode);
    ++p->count;
}

static Verdict obligation(Proof *p, State *s, Node *at, const char *kind, Term *predicate) {
    if (s->dead) return PROVED;
    Verdict v = UNKNOWN;
    if (!expired(p) && predicate) {
        v = decide(s->facts, predicate);
        if (expired(p)) v = UNKNOWN;
    }
    record(p, *s, at, kind, v, p->required || p->terminating,
           predicate ? FORM_PREDICATE : FORM_UNSUPPORTED, predicate);
    return v;
}

static void learn_from(Proof *p, State *s, Node *origin, Term *test, bool positive,
                       const char *role, Node *basis) {
    s->facts = assume(&p->store, s->facts, test, positive);
    annotate(p,s->facts,role,origin,basis,NULL);
    if (origin) {
        Reason *r = arena_alloc(&p->store, sizeof *r);
        *r = (Reason){origin, positive, s->path};
        s->path = r;
    }
}
static void learn(Proof *p, State *s, Node *origin, Term *test, bool positive) {
    learn_from(p,s,origin,test,positive,"source",NULL);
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
    Term *v = atom(p,ref->type,"binding",ref,NULL);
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
static bool preserved(const Proof *p, Node *decl, bool write) {
    if (!decl || (decl->kind != N_LOCAL && decl->kind != N_PARAM)) return false;
    Type *t = decl->type;
    /* A by-value integer or Boolean in a function that never takes an
     * address and has no captures cannot be reached by external writes.
     * Direct assignments still replace the binding in block and
     * forget_writes. Never carry this rule into a specialized callee. */
    if (write && p->private_scalars && !p->depth && (t->kind == TY_INT || t->kind == TY_BOOL))
        return true;
    /* Linear handles cannot be reassigned or reached by a pointer. */
    if (write) return t->kind == TY_TASK || t->kind == TY_JOIN;
    return t->kind != TY_PTR && t->kind != TY_SLICE && t->kind != TY_ARENA &&
           (t->kind != TY_FN || t->representation == CALL_THIN);
}

static void invalidate(Proof *p, State *s, bool write) {
    if (!write) s->clock = NULL;
    Binding *last = NULL;
    for (Binding *b=s->vars; b; b=b->next)
        if (!preserved(p,b->decl,write)) last = b;
    if (!last) return;
    Binding *head, **tail = &head;
    for (Binding *b=s->vars; b != last; b=b->next) {
        if (!preserved(p,b->decl,write)) continue;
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

static void forget_parallel_outputs(Proof *p, State *s, Node *n) {
    if (n->flags & F_PARALLEL_BLOCK)
        for (Node *dst=n->args->next->args;dst;dst=dst->next)
            bind(p,s,dst->binding,atom(p,dst->type,"freshened",dst,NULL));
}

/* Freshen only bindings that can change. The syntax walk also sees
 * writes hidden in nested loops or a short-circuit RHS. Pointer writes
 * and calls with external effects conservatively invalidate ordinary locals. */
static void forget_writes(Proof *p, State *s, Node *nodes) {
    for (Node *n = nodes; n; n = n->next) {
        if (n->kind == N_LAMBDA) continue;
        if (n->kind == N_ASSIGN) {
            if (n->left->kind == N_ID)
                bind(p, s, n->left->binding, atom(p,n->left->type,"freshened",n->left,NULL));
            else if (!element_store(n->left)) invalidate(p,s,true);
        }
        if (n->kind == N_PARALLEL) forget_parallel_outputs(p,s,n);
        if (n->kind == N_PARALLEL ||
            (n->kind == N_CALL && n->type->kind != TY_TASK && may_write(n->left))) invalidate(p,s,true);
        if (n->kind == N_AWAIT || n->kind == N_PAUSE || n->kind == N_READ_BYTE)
            invalidate(p,s,false);
        forget_writes(p, s, n->left);
        forget_writes(p, s, n->right);
        forget_writes(p, s, n->args);
        forget_writes(p, s, n->body);
        forget_writes(p, s, node_extra(n)->other);
    }
}
static Term *expression(Proof *p, State *s, Node *n);
static void postconditions(Proof *p, State s, Term *result, Node *exit);

static Tagged *tagged(Proof *p, Term *value, Type *type, Node *at) {
    Tagged **bucket = &p->tags[((uintptr_t)value >> 4) & 255];
    for (Tagged *t=*bucket; t; t=t->next)
        if (t->value == value) return t;
    Tagged *t = arena_alloc(&p->store, sizeof *t);
    t->value = value;
    t->success = atom(p,NULL,"tag",at,value);
    t->payload[1] = atom(p,type->elem,"payload",at,value);
    if (type->error) t->payload[0] = atom(p,type->error,"error",at,value);
    t->next = *bucket;
    *bucket = t;
    return t;
}

static Term *variant(Proof *p, Type *type, bool ok, Term *payload, Node *at) {
    Term *v = atom(p,type,"variant",at,NULL);
    Tagged *t = tagged(p,v,type,at);
    t->success = number(&p->store, ok);
    t->payload[ok] = payload;
    return v;
}

static Term *propagate(Proof *p, State *s, Node *n) {
    Term *operand = expression(p,s,n->left);
    Tagged *t = tagged(p,operand,n->left->type,n->left);
    Verdict v = expired(p) ? UNKNOWN : decide(s->facts,t->success);
    if (!s->dead && v != PROVED) {
        State failure = *s;
        learn(p,&failure,n,t->success,false);
        Term *result = variant(p,p->fn->type->elem,false,t->payload[0],n);
        postconditions(p,failure,result,n);
    }
    if (v == REFUTED) s->dead = true;
    learn(p,s,n,t->success,true);
    return t->payload[1];
}

static Term *checked(Proof *p, State *s, Node *n, Term *value) {
    Term *test = fits(&p->store, n->type, value);
    obligation(p, s, n, n->kind == N_CAST ? "cast" : "overflow", test);
    /* The runtime traps on an impossible literal conversion. Keep
     * the failed obligation, but never feed a false guard into later
     * arithmetic as a premise. Continue the inventory conservatively
     * with a fresh result of the destination type. */
    if (n->kind == N_CAST) {
        TermView v = inspect_term(test);
        if (v.op == S_NUM && !v.magnitude) return atom(p,n->type,"expression",n,NULL);
    }
    /* Normal continuation is guarded even when this was not proved. */
    learn_from(p,s,NULL,test,true,"guard",n);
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
        if (right.vars != s->vars || right.clock != s->clock) forget_writes(p, s, n->right);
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
        learn_from(p,s,NULL,nonzero,true,"guard",n);
        if (n->type->is_signed) {
            Term *lowest = combine(c, S_EQ, a, minimum(c, n->type));
            Term *minus_one = combine(c, S_EQ, b, literal(c, n->type, UINT64_MAX));
            Term *safe = combine(c, S_NOT, combine(c, S_AND, lowest, minus_one), NULL);
            obligation(p, s, n, "division overflow", safe);
            learn_from(p,s,NULL,safe,true,"guard",n);
        }
        Term *q = combine(c, *op == '/' ? S_DIV : S_REM, a, b);
        /* Truncated division by a positive integer cannot increase a
         * nonnegative dividend. Keeping q <= a is crucial when a = hi-lo. */
        if (!expired(p) && decide(s->facts, combine(c, S_LE, z, a)) == PROVED &&
            decide(s->facts, combine(c, S_LT, z, b)) == PROVED) {
            learn_from(p,s,NULL,combine(c, S_LE, z, q),true,"division-bound",n);
            learn_from(p,s,NULL,combine(c, S_LE, q, a),true,"division-bound",n);
            if (*op == '%') learn_from(p,s,NULL,combine(c, S_LT, q, b),true,"division-bound",n);
            /* With a nonempty interval, halving its length selects an
               element strictly before the exclusive upper bound. */
            else if (decide(s->facts, combine(c, S_LT, z, a)) == PROVED &&
                     decide(s->facts, combine(c, S_LT, number(c, 1), b)) == PROVED)
                learn_from(p,s,NULL,combine(c, S_LT, q, a),true,"division-bound",n);
        }
        return q;
    }
    /* Both evaluated operands already fit their unsigned machine type.
       Subtracting a nonnegative operand can only cross its lower bound. */
    if (*op == '-' && !n->type->is_signed) {
        Term *safe = combine(c, S_LE, b, a);
        obligation(p, s, n, "overflow", safe);
        learn_from(p,s,NULL,safe,true,"guard",n);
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

/* Do not inline '?' into the caller. For a checked return Some(x?)
 * or Ok(x?), an explicit constructor argument fixes the outer tag
 * even when evaluation exits the helper early. Preserve only that bit.
 * The payload, actual evaluation and termination checks stay separate. */
static bool preserves_tag(const Node *fn, const Node *stmt, const Node *arg) {
    if (!arg || arg->next || arg->kind!=N_VARIANT || fn->effects || node_extra(fn)->clauses ||
        !node_extra(fn)->params || node_extra(fn)->params->next || !same_type(node_extra(fn)->params->type,fn->type->elem) ||
        !stmt || stmt->next || stmt->kind!=N_RETURN) return false;
    const Node *value=stmt->left;
    if (!value || value->kind!=N_VARIANT || !value->value) return false;
    const Node *operand=value->args;
    return operand && !operand->next && operand->kind==N_TRY &&
           operand->left->kind==N_ID && operand->left->binding==node_extra(fn)->params;
}

static FormKind accuracy_form(Node *q);

/* A normal synchronous return or a successful await has already passed
 * the callee's postcondition guards. The caller can learn their predicates. */
static void completed(Proof *p, State *s, Node *signature, Binding *parameters,
                      Term *result, Node *at, bool prove_guards) {
    State args = *s;
    args.vars = parameters;
    bind(p,&args,NULL,result);
    for (Node *q=node_extra(signature)->clauses; q; q=q->next) if (q->kind == N_ENSURES) {
        Term *test = expression(p,&args,q->left);
        /* Returning from an unmarked helper must itself be safe before a
         * total caller can rely on a postcondition. An exact numerical
         * rule separately checks its paired finite-result predicate. */
        if (prove_guards && !(q->next && q->next->kind==N_ACCURACY &&
                              accuracy_form(q->next)!=FORM_UNSUPPORTED))
            obligation(p,&args,q,"ensures",test);
        learn_from(p,&args,at,test,true,"callee-ensures",q);
    }
    s->facts = args.facts;
}

static Term *create_task(Proof *p, Node *at, Node *signature, Binding *parameters) {
    Term *handle = atom(p,at->type,"task",at,NULL);
    Pending **bucket = &p->pending[((uintptr_t)handle >> 4) & 255];
    Pending *task = arena_alloc(&p->store,sizeof *task);
    *task = (Pending){handle,signature,parameters,*bucket};
    *bucket = task;
    return handle;
}

static Term *await_task(Proof *p, State *s, Node *n) {
    Term *handle = expression(p,s,n->left);
    Term *value = atom(p,n->type,"await-result",n,NULL);
    if (s->dead) return value;
    invalidate(p,s,false);
    for (Pending *t=p->pending[((uintptr_t)handle >> 4) & 255]; t; t=t->next) {
        if (t->handle != handle) continue;
        completed(p,s,t->signature,t->parameters,value,n,false);
        return value;
    }
    /* Invalidation or a control-flow join lost the task's identity. */
    obligation(p,s,n,"await target",NULL);
    return value;
}

/* Only a prechecked, acyclic call graph can enable nested specialization.
 * Charge syntax at each use, even for repeated calls to the same helper.
 * The ordinary solver imposes independent bounds on symbolic terms. */
static bool inline_cost(Proof *p, Node *nodes) {
    for (Node *n=nodes; n; n=n->next) {
        if (!p->inline_work) return false;
        --p->inline_work;
        if (n->kind==N_LAMBDA || n->kind==N_TRY ||
            !inline_cost(p,n->left) || !inline_cost(p,n->right) ||
            !inline_cost(p,n->args)) return false;
    }
    return true;
}

/* Only the invocation is justified here. Checked records supply every
 * field, thin values carry no borrowed environment and invocation
 * compatibility requires identical contracts. No additional entry
 * conditions can be hidden behind this contract-free type.
 * Callee bodies have their own obligations. We import no return facts,
 * progress guarantees, purity or trusted native code. */
static bool field_dispatch(const Node *owner, const Node *callee) {
    if (callee->kind!=N_DOT || !callee->binding || callee->binding->kind!=N_FIELD)
        return false;
    const Node *base=callee->left;
    if (base->kind!=N_ID || !base->binding || base->binding->kind!=N_PARAM ||
        base->type->kind!=TY_STRUCT) return false;
    const Node *param=node_extra(owner)->params;
    while (param && param!=base->binding) param=param->next;
    if (!param) return false;
    const Type *fn=callee->type;
    if (fn->kind!=TY_FN || fn->representation!=CALL_THIN || (fn->flags&F_ASYNC) ||
        node_extra(fn->decl)->clauses || fn->elem->kind!=TY_INT) return false;
    for (const Node *a=node_extra(fn->decl)->params; a; a=a->next) {
        const Type *t=a->type;
        if (t->kind==TY_INT) continue;
        if (t->kind!=TY_SLICE || t->elem->kind!=TY_INT ||
            t->elem->is_signed || t->elem->bits!=8) return false;
    }
    return true;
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
        return atom(p,n->type,"intrinsic",n,NULL);
    }
    expression(p, s, callee);
    Node *target = callee->binding;
    bool direct = target && target->kind == N_FUNC;
    Node *signature = direct ? target : callee->type->decl;
    Node *param = node_extra(signature)->params;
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
    /* Bound repeated specialization of contracts as well as bodies.
     * Running out of work blocks this proof before any summary is used. */
    if (p->terminating && p->depth && !inline_cost(p,node_extra(signature)->clauses)) {
        obligation(p,s,n,"call termination",NULL);
        return fresh(c,n->type);
    }
    /* Only the exact call whose two guards were checked by the linked
     * numerical rule gets that proof. Calls elsewhere keep ordinary VCs. */
    ProductGoal goal;
    bool product=direct && n->type->kind==TY_FLOAT && numerical_product(p->fn,&goal) &&
                 goal.call==n && goal.clause->value==NUM_PRODUCT_ADD;
    for (Node *q = node_extra(signature)->clauses; q; q = q->next) if (q->kind == N_REQUIRES) {
        Term *test = expression(p, &args, q->left);
        p->premise=q;
        if (product) record(p,args,n,"requires",PROVED,false,FORM_PRODUCT_ADD,test);
        else obligation(p, &args, n, "requires", test);
        p->premise=NULL;
        learn_from(p,&args,n,test,true,"callee-requires",q);
    }
    if (!direct) {
        if (!p->terminating && !p->required && field_dispatch(p->fn,callee)) {
            Verdict v=expired(p) ? UNKNOWN : PROVED;
            record(p,*s,n,"indirect call",v,false,FORM_FIELD_DISPATCH,NULL);
        } else obligation(p,s,n,"indirect call",NULL);
    }
    if (n->type->kind == TY_TASK) {
        /* Only argument evaluation, preconditions and frame storage occur
         * at creation. Never inline a cold body's return or import ensures. */
        s->facts = args.facts;
        return create_task(p,n,signature,args.vars);
    }
    if (may_write(callee)) invalidate(p,s,true);
    Term *result = atom(p,n->type,"call-result",n,NULL);
    /* Keep the usual one-level specialization for ordinary verification.
     * A total caller can also follow unmarked pure scalar return chains.
     * Every precondition, arithmetic guard and postcondition still applies. */
    Node *stmt = direct && target->body ? target->body->body : NULL;
    bool unmarked = direct && !(target->flags & F_TERMINATES);
    bool scalar = n->type->kind==TY_INT || n->type->kind==TY_BOOL || n->type->kind==TY_FLOAT;
    bool nested = p->depth && p->depth<32 && unmarked && scalar && p->inline_work;
    bool prove_guards = false;
    if (stmt && stmt->kind == N_RETURN && stmt->left && !target->effects &&
        target != p->fn && (!p->depth ? !propagates(stmt->left) :
        (nested && inline_cost(p,stmt->left)))) {
        prove_guards = p->terminating && unmarked;
        ++p->depth;
        result = expression(p, &args, stmt->left);
        --p->depth;
    } else if (p->terminating && (!direct || !(target->flags & F_TERMINATES)))
        obligation(p, s, n, "call termination", NULL);
    if (!p->depth && direct && target!=p->fn && preserves_tag(target,stmt,n->args))
        tagged(p,result,n->type,n)->success = number(c,n->args->value!=0);
    s->facts = args.facts;
    completed(p,s,signature,args.vars,result,n,prove_guards);
    return result;
}

static Term *expression(Proof *p, State *s, Node *n) {
    Context *c = &p->store;
    if (!n || s->dead) return fresh(c, NULL);
    switch (n->kind) {
    case N_VARIANT: {
        Term *v = n->args ? expression(p,s,n->args) : NULL;
        return variant(p,n->type,n->value != 0,v,n);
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
    case N_NOW_TICKS:
        if (!s->clock) s->clock = atom(p,n->type,"clock",n,NULL);
        return s->clock;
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
            static Type clock_type = {.kind=TY_INT,.bits=64,.name="u64"};
            Term *ticks = expression(p,s,n->left);
            Term *now = s->clock ? s->clock : atom(p,&clock_type,"clock",n,NULL);
            Term *limit = combine(c,S_SUB,number(c,UINT64_MAX),ticks);
            obligation(p,s,n,"timer deadline",combine(c,S_LE,now,limit));
        }
        invalidate(p,s,false);
        break;
    case N_BORROW_FN:
        /* Constructing a shared callback reference does not invoke it. */
        expression(p,s,n->args);
        break;
    /* An IEEE comparison is opaque, even if both terms are identical.
     * Evaluate operands first to preserve obligations and effects. */
    case N_PARALLEL:
        for (Node *a=n->args; a; a=a->next) expression(p,s,a);
        obligation(p,s,n,"parallel batch",NULL);
        forget_parallel_outputs(p,s,n);
        invalidate(p,s,true);
        break;
    case N_FLOAT_BUILTIN:
        for (Node *a=n->args; a; a=a->next) expression(p,s,a);
        return atom(p,n->type,"floating",n,NULL);
    case N_FLOAT: return atom(p,n->type,"floating",n,NULL);
    case N_INT: case N_BOOL:
        if (n->type->kind == TY_FLOAT) return atom(p,n->type,"floating",n,NULL);
        return literal(c,n->type,n->value);
    case N_ID: return lookup(p, s, n);
    case N_BINARY:
        if (n->left->type->kind != TY_FLOAT) return binary(p,s,n);
        expression(p,s,n->left);
        expression(p,s,n->right);
        return atom(p,n->type,"floating",n,NULL);
    case N_CALL: return call(p, s, n);
    case N_CAST:
        if (n->left->type->kind != TY_FLOAT && n->type->kind != TY_FLOAT)
            return checked(p,s,n,expression(p,s,n->left));
        expression(p,s,n->left);
        if (n->type->kind == TY_INT) obligation(p,s,n,"floating conversion",NULL);
        return atom(p,n->type,"floating",n,NULL);
    case N_UNARY: {
        Term *a = expression(p, s, n->left);
        if (n->type->kind == TY_FLOAT) return atom(p,n->type,"floating",n,NULL);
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
    return atom(p,n->type,n->kind==N_INDEX ? "element" : "expression",n,NULL);
}

static void assertion(Proof *p, State *s, Node *n, const char *kind) {
    Term *test = expression(p, s, n->left);
    obligation(p, s, n, kind, test);
    learn(p, s, n, test, true);
}

static FormKind accuracy_form(Node *q) {
    if (q->value==NUM_PRODUCT) return FORM_PRODUCT;
    if (q->value==NUM_FUSED) return FORM_FUSED;
    if (q->value==NUM_SEPARATE) return FORM_SEPARATE;
    if (q->value==NUM_PRODUCT_ADD) return FORM_PRODUCT_ADD;
    return FORM_UNSUPPORTED;
}

static void postconditions(Proof *p, State s, Term *result, Node *exit) {
    if (s.dead) return;
    if (p->inventory) {
        p->exit=exit;
        Definition *d=p->inventory->current;
        if (exit->kind==N_RETURN) ++d->returns;
        else if (exit->kind==N_TRY) ++d->propagated;
        else d->fallthrough=true;
    }
    s.vars = p->entry;
    bind(p,&s,NULL,result);
    for (Node *q=node_extra(p->fn)->clauses; q; q=q->next) {
        /* Only the checked interval rules set these markers. Their proofs
         * cover both finite(result) and the exact rational bound. */
        if (q->kind==N_ACCURACY) {
            FormKind form=accuracy_form(q);
            record(p,s,q,"accuracy",form==FORM_UNSUPPORTED ? UNKNOWN : PROVED,true,form,NULL);
        } else if (q->kind==N_ENSURES) {
            if (q->next && q->next->kind==N_ACCURACY && accuracy_form(q->next)!=FORM_UNSUPPORTED)
                record(p,s,q,"ensures",PROVED,false,accuracy_form(q->next),NULL);
            else assertion(p,&s,q,"ensures");
        }
    }
    p->exit=NULL;
}

static void block(Proof *p, State *s, Node *block_node, Loop *loop);

static void backedge(Proof *p, State s, Loop *loop) {
    loop->repeats = true;
    for (Node *q = node_extra(loop->node)->clauses; q; q = q->next)
        if (q->kind == N_INVARIANT) assertion(p, &s, q, "invariant preservation");
    if (!loop->variant) return;
    p->required = true;
    Term *after = expression(p, &s, loop->variant->left);
    obligation(p, &s, loop->variant, "decreases", combine(&p->store, S_LT, after, loop->before));
    p->required = false;
}

/* Before discarding loop writes, recognize an exact false entry
 * on two by-value signed snapshots. Read the newest binding or give
 * up. Never search past a freshened or unsupported binding. */
static bool entry_number(const State *s, const Node *id, uint64_t *value) {
    if (id->kind != N_ID || id->type->kind != TY_INT || !id->type->is_signed)
        return false;
    unsigned left = 128;
    for (Binding *b = s->vars; b && left; b = b->next, --left) {
        if (b->decl != id->binding) continue;
        if (!b->value) return false;
        TermView v = inspect_term(b->value);
        if (v.op != S_NUM || v.negative || v.magnitude > UINT32_MAX) return false;
        *value = v.magnitude;
        return true;
    }
    return false;
}

static bool empty_entry(Proof *p, const State *s, Node *n) {
    Node *test = n->left;
    if (node_extra(n)->clauses || test->kind != N_BINARY ||
        (strcmp(test->name,"<") && strcmp(test->name,"<="))) return false;
    uint64_t a, b;
    if (!entry_number(s,test->left,&a) || !entry_number(s,test->right,&b) ||
        test->left->type->bits != test->right->type->bits || expired(p)) return false;
    return test->name[1] ? a > b : a >= b;
}

static void iteration(Proof *p, State *s, Node *n) {
    if (empty_entry(p,s,n)) return;
    Loop loop = {.node = n};
    State initial = *s, header = *s;
    forget_writes(p, &header, n->left);
    forget_writes(p, &header, n->body);
    for (Node *q = node_extra(n)->clauses; q; q = q->next) {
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
    Verdict enters = expired(p) ? UNKNOWN : decide(header.facts, test);
    if (enters != REFUTED) {
        block(p, &body, n->body, &loop);
        if (!body.dead) backedge(p, body, &loop);
    }
    if (p->terminating && !loop.variant && loop.repeats)
        obligation(p, s, n, "loop termination", NULL);
    *s = loop.breaks ? (State){0} : header;
    /* Only a guaranteed first visit whose every path exits the
     * function makes the suffix unreachable. A break can reach it,
     * and a backedge must still allow for a later false condition. */
    if (!loop.breaks && !loop.repeats && body.dead && enters == PROVED && !expired(p))
        s->dead = true;
    else if (!loop.breaks) learn(p, s, n->left, test, false);
}

/* Compare both paths to the incoming state. A break or an alias
 * write can invalidate the same bindings on both paths, leaving
 * identical tails (even NULL) which no longer justify the old facts. */
static bool bindings_changed(const State *entry, const State *path) {
    return entry->vars!=path->vars || entry->clock!=path->clock;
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
    else if (node_extra(n)->other) block(p, &no, node_extra(n)->other, loop);
    if (yes.dead) *s = no;
    else if (no.dead) *s = yes;
    else if (bindings_changed(s,&yes) || bindings_changed(s,&no)) {
        forget_writes(p, s, n->body);
        forget_writes(p, s, node_extra(n)->other);
    }
}

static void match(Proof *p, State *s, Node *n, Loop *loop) {
    Term *value = expression(p,s,n->left);
    if (s->dead) return;
    Tagged *t = tagged(p,value,n->left->type,n->left);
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
        if (node_extra(a)->params) bind(p,arm,node_extra(a)->params,t->payload[ok]);
        block(p,arm,a->body,loop);
    }
    if (arms[0].dead) *s = arms[1];
    else if (arms[1].dead) *s = arms[0];
    else if (bindings_changed(s,&arms[0]) || bindings_changed(s,&arms[1]))
        forget_writes(p,s,n->args);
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
            postconditions(p,*s,v,n);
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
static bool scan(Proof *p, Node *nodes, bool *leaf, bool *nested, bool *addressed) {
    bool mandatory = false;
    for (Node *n = nodes; n; n = n->next) {
        if (n->kind == N_UNARY && n->name[0] == '&') *addressed = true;
        if (n->kind == N_LAMBDA) { *nested = true; *leaf = false; function(p, n, NULL); continue; }
        if (n->kind == N_PARALLEL || n->kind == N_CALL || n->kind == N_AWAIT || n->kind == N_PAUSE ||
            n->kind == N_SPAWN || n->kind == N_CANCEL || n->kind == N_CANCELLED ||
            n->kind == N_READ_BYTE || n->kind == N_NOW_TICKS) *leaf = false;
        if (n->kind == N_AWAIT || n->kind == N_PAUSE || n->kind == N_READ_BYTE)
            ++p->suspensions;
        if (n->kind == N_PROVE || n->kind == N_DECREASES) mandatory = true;
        mandatory |= scan(p, n->left, leaf, nested, addressed);
        mandatory |= scan(p, n->right, leaf, nested, addressed);
        mandatory |= scan(p, n->args, leaf, nested, addressed);
        mandatory |= scan(p, n->body, leaf, nested, addressed);
        mandatory |= scan(p, node_extra(n)->other, leaf, nested, addressed);
        mandatory |= scan(p, node_extra(n)->clauses, leaf, nested, addressed);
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
            !acyclic(node_extra(n)->other, path, depth+1, budget) ||
            !acyclic(n->args, path, depth+1, budget)) return false;
    }
    return true;
}
static bool same_declaration(const Node *fn,const Node *old) {
    Span a=fn->span,b=old->span;
    return a.end-a.start==b.end-b.start &&
        !memcmp(a.source->data+a.start,b.source->data+b.start,a.end-a.start);
}

static bool stable_function(Proof *p,const Node *fn,unsigned depth);

/* A caller may use a callee's return expression, narrower inferred effects
 * and the transitive termination graph. Check all direct edges, including
 * calls in arguments and arms. Unsupported forms never bypass verification. */
static bool stable_calls(Proof *p,const Node *n,unsigned depth) {
    if (!n) return true;
    if (depth>512) return false;
    for (;n;n=n->next) {
        if (n->kind==N_CALL) {
            const Node *target=n->left->binding;
            if (!target || target->kind!=N_FUNC || !stable_function(p,target,depth+1))
                return false;
        }
        if (!stable_calls(p,n->left,depth+1) || !stable_calls(p,n->right,depth+1) ||
            !stable_calls(p,n->args,depth+1) || !stable_calls(p,n->body,depth+1) ||
            !stable_calls(p,node_extra(n)->other,depth+1) || !stable_calls(p,node_extra(n)->clauses,depth+1))
            return false;
    }
    return true;
}

static bool stable_function(Proof *p,const Node *fn,unsigned depth) {
    if (depth>512 || node_extra(fn)->generic_origin || !fn->body || !(fn->body->state & BODY_REUSED))
        return false;
    ProofReuse **slot=&p->reuse[((uintptr_t)fn>>4)%257];
    for (ProofReuse *r=*slot;r;r=r->next) if (r->fn==fn) return r->stable;
    ProofReuse *r=arena_alloc(p->ctx,sizeof *r);
    *r=(ProofReuse){fn,false,*slot};
    *slot=r;
    const Module *prior=p->previous->modules;
    for (const Module *m=p->ctx->modules;m && prior;m=m->next,prior=prior->next) {
        if (m!=node_module(fn)) continue;
        const Node *old=semantic_global(prior,fn->name);
        if (old && old->kind==N_FUNC && !node_extra(old)->generic_origin && old->effects==fn->effects &&
            same_declaration(fn,old))
            r->stable=stable_calls(p,fn->body,depth+1);
        break;
    }
    return r->stable;
}

static void function(Proof *p, Node *fn, Node *old) {
    /* A reused block is byte-identical to the checked prior body.
     * The cached fact concerns syntax alone. Recheck function promises,
     * contracts and numerical requirements independently of that fact.
     * Never bypass scanning for a report, a bounded proof or host code. */
    unsigned facts=BODY_REUSED|BODY_NO_DIRECTIVES;
    if (!p->strict && !p->out && p->limit<0 && !p->ctx->host &&
        !(fn->flags & (F_ASYNC|F_TERMINATES)) && !node_extra(fn)->generic_origin &&
        (fn->body->state & facts)==facts) return;
    bool leaf = true, nested = false, addressed = false;
    bool mandatory = scan(p, fn->body, &leaf, &nested, &addressed);
    if (!mandatory && !nested && fn->kind==N_FUNC)
        fn->body->state |= BODY_NO_DIRECTIVES;
    p->terminating = (fn->flags & F_TERMINATES) != 0;
    if (fn->flags & F_ASYNC) {
        ++p->asynchronous;
        if (p->terminating) {
            diagnose(p->ctx,fn->span,"E0700","Async termination requires scheduler progress");
            return;
        }
    }
    if (p->ctx->host && fn->name && !strncmp(fn->name, "io_", 3) &&
        (node_extra(fn)->clauses || p->terminating || mandatory)) {
        diagnose(p->ctx, fn->span, "E0700", "Cannot verify contracts for a replaced host function");
        return;
    }
    if (!mandatory && !p->terminating && !p->strict && !p->out) return;
    /* The driver compared complete interfaces and accepted the baseline.
     * Fresh reports and bounded runs always execute the verifier. */
    if (old && !node_extra(fn)->generic_origin && !node_extra(old)->generic_origin && !p->strict && !p->out &&
        p->limit < 0 && (leaf ? same_declaration(fn,old) : stable_function(p,fn,0))) {
        ++p->ctx->proof_reused;
        return;
    }
    p->fn = fn;
    p->private_scalars = fn->kind == N_FUNC && !nested && !addressed;
    p->noted_instance = false;
    p->ordinal = 0;
    ++p->functions;
    if (p->inventory) {
        Inventory *inv=p->inventory;
        Definition *d=arena_alloc(p->ctx,sizeof *d);
        *d=(Definition){.fn=fn,.id=p->functions};
        if (inv->current) inv->current->next=d;
        else inv->functions=d;
        inv->current=d;
    }
    unsigned failed = p->unknown + p->refuted;
    State s = {0};
    p->inline_work=0;
    if (p->terminating && !leaf) {
        Path root = {fn, NULL};
        int budget = 50000;
        if (!acyclic(fn->body, &root, 0, &budget))
            obligation(p, &s, fn, "acyclic call graph", NULL);
        else p->inline_work=8192;
    }
    for (Node *a = node_extra(fn)->params; a; a = a->next) {
        /* Restrict this proof rule to functions with scalar inputs.
         * In particular, retain conservative invalidation whenever
         * the caller supplies a pointer, view or callback. */
        if (a->type->kind != TY_INT && a->type->kind != TY_BOOL && a->type->kind != TY_ENUM)
            p->private_scalars = false;
        bind(p, &s, a, atom(p,a->type,"input",a,NULL));
    }
    p->entry = s.vars;
    for (Node *q = node_extra(fn)->clauses; q; q = q->next) if (q->kind == N_REQUIRES) {
        Term *test = expression(p, &s, q->left);
        bool impossible = !expired(p) && decide(s.facts, test) == REFUTED;
        Fact *prior=s.facts;
        learn(p, &s, q, test, true);
        if (impossible || (!expired(p) && infeasible(s.facts))) {
            /* A direct refutation uses the facts before the clause.
             * The separate consistency check includes the new clause. */
            State query=s;
            if (impossible) query.facts=prior;
            record(p,query,q,"infeasible precondition",REFUTED,false,
                   impossible ? FORM_REFUTED : FORM_INFEASIBLE,impossible ? test : NULL);
            break;
        }
    }
    block(p, &s, fn->body, NULL);
    if (!s.dead) postconditions(p,s,NULL,fn);
    if (p->terminating) {
        bool ok = !expired(p) && failed == p->unknown + p->refuted;
        if (ok) ++p->total;
        record(p,s,fn,"termination",ok ? PROVED : UNKNOWN,true,FORM_SUMMARY,NULL);
    }
    memset(p->tags,0,sizeof p->tags);
    memset(p->pending,0,sizeof p->pending);
    if (p->inventory) {
        Inventory *inv=p->inventory;
        Definition *d=inv->current;
        if (d->count && p->store.arena_bytes<=SNAPSHOT_BYTES-inv->retained) {
            d->snapshot=p->store;
            inv->retained+=p->store.arena_bytes;
            p->store=(Context){0};
        } else {
            d->annotations=NULL;
            d->first=d->last=NULL;
        }
    }
    context_free(&p->store);
}
void verify(Context *ctx, Context *previous, bool strict, long timeout_ms, FILE *report, bool json) {
    Proof p = {.ctx = ctx, .previous = previous, .out = report, .strict = strict, .start = clock(), .limit = timeout_ms};
    if (json && report) {
        p.inventory=arena_alloc(ctx,sizeof *p.inventory);
        append(&p, ",\"obligations\":[");
    }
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
        inventory(&p);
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
