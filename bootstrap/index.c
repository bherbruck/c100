#include "driver.h"
#include <inttypes.h>
#include <string.h>

/* The symbol stream preserves every reference in the requested module.
 * Callable metadata is emitted once per definition, from checked types. */
static const char *kind(Node *n) {
    switch (n->kind) {
    case N_FUNC: return "function";
    case N_ENUM: return "enum";
    case N_MEMBER: return "member";
    case N_STRUCT: return "struct";
    case N_ALIAS: return "alias";
    case N_FIELD: return "field";
    case N_CONST: return "constant";
    case N_PARAM: return "parameter";
    case N_LOCAL: return "local";
    case N_CAPTURE: return "capture";
    default: return NULL;
    }
}

/* Identifiers are ASCII by grammar. Source spellings can contain comments
 * and must be escaped. Each source has one trailing NUL byte. */
static void spelling(Span span) {
    char *text = span.source->data;
    char end = text[span.end];
    text[span.end] = 0;
    json_string(stdout,text + span.start);
    text[span.end] = end;
}

static void signature(Node *fn) {
    Span span = fn->span;
    if (fn->body) span.end = fn->body->span.start;
    spelling(span);
}

static const char *mode(Type *t) {
    if (t->kind != TY_PTR && t->kind != TY_SLICE) return "value";
    if (t->flags & F_OWN) return "own";
    return (t->flags & F_MUT) ? "exclusive" : "shared";
}

static void effects(unsigned mask) {
    if (mask == EFFECT_UNKNOWN) {
        fputs("\"unknown\"",stdout);
        return;
    }
    putchar('[');
    if (mask & EFFECT_ALLOC) fputs("\"alloc\"",stdout);
    if (mask & EFFECT_EXTERNAL) {
        if (mask & EFFECT_ALLOC) putchar(',');
        fputs("\"external\"",stdout);
    }
    putchar(']');
}

static void clauses(Node *fn, NodeKind which) {
    bool first = true;
    putchar('[');
    for (Node *q = fn->clauses; q; q=q->next) if (q->kind == which) {
        if (!first) putchar(',');
        Span expression = q->span;
        expression.start += q->clause_offset;
        --expression.end; /* exclude the outer closing parenthesis */
        spelling(expression);
        first = false;
    }
    putchar(']');
}

typedef enum { INTERFACE, DIRECT, INDIRECT } Use;

/* Direct call analysis reads the inferred summary. A function value's
 * type only promises its declared upper bound. Publish both distinctly. */
static void callable(Type *type, Use use) {
    Node *fn = type->decl;
    EffectSummary s = type->effects;
    unsigned effective = use == INTERFACE ? s.published : use == DIRECT ? s.inferred : s.declared;
    printf("\"kind\":\"sync\",\"representation\":\"%s\",\"callingConvention\":\"c100\","
           "\"effectSummary\":{\"version\":%d,\"declared\":",
           type->representation == CALL_CLOSURE ? "closure" : "thin", EFFECT_SUMMARY_VERSION);
    effects(s.declared);
    fputs(",\"inferred\":",stdout);
    effects(s.inferred);
    fputs(",\"published\":",stdout);
    effects(s.published);
    fputs("},\"effects\":",stdout);
    effects(effective);
    printf(",\"allocation\":\"%s\",\"modes\":[",
           effective == EFFECT_UNKNOWN ? "unknown" : effective & EFFECT_ALLOC ? "possible" : "none");
    for (Node *a = fn->params; a; a=a->next)
        printf("%s\"%s\"",a == fn->params ? "" : ",",mode(a->type));
    fputs("],\"result\":",stdout);
    spelling(fn->type_ref->span);
    printf(",\"resultMode\":\"%s\",\"requires\":",mode(type->elem));
    clauses(fn,N_REQUIRES);
    fputs(",\"ensures\":",stdout);
    clauses(fn,N_ENSURES);
    printf(",\"size\":%u,\"alignment\":%u,\"captures\":[",closure_size(type),closure_alignment(type));
    for (Node *a=fn->captures; a; a=a->next)
        printf("%s{\"name\":\"%s\",\"mode\":\"%s\",\"offset\":%u,\"size\":%u,\"alignment\":%u}",
               a==fn->captures ? "" : ",",a->name,a->flags & F_REF ? "shared" : "copy",
               capture_offset(a),capture_size(a),capture_alignment(a));
    putchar(']');
}

static void entry(Context *ctx, Node *fn) {
    printf("{\"schema\":1,\"id\":\"%s.%s\",\"revision\":\"r%016" PRIx64 "\","
           "\"public\":%s,\"start\":%zu,\"end\":%zu,\"signature\":",
           fn->module->name,fn->name,ctx->revision,fn->flags & F_PUB ? "true" : "false",
           fn->span.start,fn->span.end);
    signature(fn);
    putchar(',');
    callable(fn->type,INTERFACE);
    fputs(",\"parameters\":[",stdout);
    for (Node *a = fn->params; a; a=a->next) {
        printf("%s{\"name\":\"%s\",\"type\":",a == fn->params ? "" : ",",a->name);
        spelling(a->type_ref->span);
        printf(",\"mode\":\"%s\"",mode(a->type));
        if (a->type->kind == TY_FN) {
            fputs(",\"callable\":{",stdout);
            callable(a->type,INDIRECT);
            putchar('}');
        }
        putchar('}');
    }
    /* A checked #terminates body has discharged every safety and return
     * obligation. Merely having a checked signature gives no such proof. */
    printf("],\"typeArguments\":[],\"errors\":[],\"targets\":[\"%s\"],"
           "\"availability\":\"available\",\"verification\":\"%s\","
           "\"stability\":\"experimental\",\"capabilities\":",
           C100_TARGET,fn->flags & F_TERMINATES ? "verified" : "unknown");
    unsigned mask = fn->type->effects.published;
    if (mask & EFFECT_EXTERNAL) fputs("null",stdout);
    else if (mask & EFFECT_ALLOC) fputs("[\"core\",\"alloc\"]",stdout);
    else fputs("[\"core\"]",stdout);
    putchar('}');
}

static void call_site(Node *n, Node *caller) {
    Node *callee = n->left;
    bool direct = is_direct_callee(callee);
    Node *decl = callee->type->decl;
    printf("{\"caller\":\"%s.%s\",\"start\":%zu,\"end\":%zu,\"target\":",
           caller->module->name,caller->name,n->span.start,n->span.end);
    if (direct && decl->kind == N_FUNC) printf("\"%s.%s\"",decl->module->name,decl->name);
    else fputs("null",stdout);
    printf(",\"dispatch\":\"%s\",\"consumed\":\"%s\",\"callee\":",
           direct ? "direct" : "indirect",direct ? "inferred" : "declared");
    spelling(callee->span);
    putchar(',');
    callable(callee->type,direct ? DIRECT : INDIRECT);
    putchar('}');
}

static void visit(Node *n, Node *caller, bool calls, bool *first) {
    for (; n; n=n->next) {
        if (n->kind == N_FUNC) caller = n;
        if (calls && n->kind == N_CALL && n->left->type && caller) {
            if (!*first) putchar(',');
            *first = false;
            call_site(n,caller);
        }
        Node *d = kind(n) ? n : n->binding;
        if (!calls && d && d->name && kind(d)) {
            if (!*first) putchar(',');
            *first = false;
            fputs("{\"name\":",stdout);
            json_string(stdout,d->name);
            printf(",\"kind\":\"%s\",\"start\":%zu,\"end\":%zu,\"declaration\":%s,"
                   "\"definition\":%zu,\"definitionEnd\":%zu,\"file\":",
                   kind(d),n->span.start,n->span.end,n==d?"true":"false",d->span.start,d->span.end);
            json_string(stdout,d->span.source->path);
            printf(",\"effects\":%u,\"type\":",d->effects);
            json_string(stdout,d->type && d->type->name ? d->type->name : "");
            if (d->kind == N_FUNC || d->kind == N_ALIAS || d->kind == N_CONST ||
                d->kind == N_ENUM || d->kind == N_STRUCT)
                printf(",\"id\":\"%s.%s\"",d->module->name,d->name);
            if (d->kind == N_FUNC) {
                fputs(",\"signature\":",stdout);
                signature(d);
            } else if (n == d && d->type && d->type->kind == TY_FN) {
                fputs(",\"callable\":{",stdout);
                callable(d->type,INDIRECT);
                putchar('}');
            }
            putchar('}');
        }
        visit(n->type_ref,caller,calls,first);
        visit(n->params,caller,calls,first);
        visit(n->captures,caller,calls,first);
        visit(n->clauses,caller,calls,first);
        visit(n->body,caller,calls,first);
        visit(n->other,caller,calls,first);
        visit(n->left,caller,calls,first);
        visit(n->right,caller,calls,first);
        visit(n->args,caller,calls,first);
    }
}

void index_module(Context *ctx) {
    bool first = true;
    printf("{\"schema\":1,\"ok\":true,\"revision\":\"r%016" PRIx64 "\","
           "\"target\":\"%s\",\"runtimeABI\":%d,\"module\":",
           ctx->revision,C100_TARGET,C100_RUNTIME_ABI);
    json_string(stdout,ctx->modules->name);
    fputs(",\"symbols\":[",stdout);
    visit(ctx->modules->decls,NULL,false,&first);
    fputs("],\"calls\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,true,&first);
    fputs("],\"api\":[",stdout);
    first = true;
    for (Node *fn=ctx->modules->decls; fn; fn=fn->next) if (fn->kind == N_FUNC) {
        if (!first) putchar(',');
        entry(ctx,fn);
        first = false;
    }
    puts("],\"diagnostics\":[]}");
}
