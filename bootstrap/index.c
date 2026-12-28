#include "tool.h"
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

static const char *source_name(Node *n) {
    return n->generic_origin ? n->generic_origin->name : n->name;
}

/* Emit checked specialization types, including qualified nominal names.
 * Keep a bound on expanding aliases that share large type subgraphs.
 * All emitted names use the identifier alphabet, never raw source bytes. */
static void type_name(FILE *out, Type *t, unsigned *budget) {
    if (!*budget) { fputs("...",out); return; }
    --*budget;
    switch (t->kind) {
    case TY_ENUM: case TY_STRUCT:
        fprintf(out,"%s.%s",t->decl->module->name,t->decl->name);
        break;
    case TY_PTR:
        if (t->flags & F_OWN) fputs("own ",out);
        else if (t->flags & F_MUT) fputs("mut ",out);
        type_name(out,t->elem,budget);
        fputc('*',out);
        break;
    case TY_SLICE:
        fputs(t->flags & F_MUT ? "slice_mut<" : "slice<",out);
        type_name(out,t->elem,budget);
        fputc('>',out);
        break;
    case TY_ARRAY:
        type_name(out,t->elem,budget);
        fprintf(out,"[%" PRIu64 "]",t->length);
        break;
    case TY_OPTION: case TY_RESULT:
        fputs(t->error ? "Result<" : "Option<",out);
        type_name(out,t->elem,budget);
        if (t->error) { fputc(',',out); type_name(out,t->error,budget); }
        fputc('>',out);
        break;
    case TY_TASK: case TY_JOIN:
        fputs(t->kind == TY_TASK ? "Task<" : "Join<",out);
        type_name(out,t->elem,budget);
        fputc('>',out);
        break;
    case TY_FN:
        if (t->flags & F_ASYNC) fputs("async ",out);
        fputs(t->representation == CALL_BORROWED ? "fn_ref(" : "fn(",out);
        for (Node *a=t->decl->params; a; a=a->next) {
            if (a != t->decl->params) fputc(',',out);
            type_name(out,a->type,budget);
            if (!*budget && a->next) { fputs(",...",out); break; }
        }
        fputs(")->",out);
        type_name(out,t->elem,budget);
        if (t->effects.declared != EFFECT_UNKNOWN) {
            fputs(" #effects(",out);
            bool first = true;
            for (unsigned i=0; effect_names[i]; ++i) if (t->effects.declared & (1u << i)) {
                if (!first) fputc(',',out);
                fputs(effect_names[i],out);
                first = false;
            }
            fputc(')',out);
        }
        if (t->flags & F_TERMINATES) fputs(" #terminates",out);
        break;
    default: fputs(t->name,out); break;
    }
}

static void resolved(Type *t) {
    unsigned budget = 4096;
    putchar('"');
    type_name(stdout,t,&budget);
    putchar('"');
}

static void arguments(Node *fn) {
    putchar('[');
    for (Node *a=fn->type_args; a; a=a->next) {
        if (a != fn->type_args) putchar(',');
        resolved(a->type);
    }
    putchar(']');
}

static void errors(Type *t) {
    if (t->kind == TY_RESULT || t->kind == TY_OPTION) {
        printf(",\"family\":\"%s\",\"successType\":",t->name);
        resolved(t->elem);
        if (t->error) {
            fputs(",\"errorType\":",stdout);
            resolved(t->error);
        }
    }
    fputs(",\"errors\":[",stdout);
    error_names(stdout,t,true);
    putchar(']');
}

void error_names(FILE *out, Type *t, bool json) {
    if (t->kind == TY_OPTION) fputs(json ? "\"None\"" : "None",out);
    if (t->kind != TY_RESULT) return;
    if (t->error->kind == TY_ENUM) {
        Node *d = t->error->decl;
        for (Node *m=d->params; m; m=m->next) {
            if (m!=d->params) fputs(json ? "," : ", ",out);
            if (json) fputc('"',out);
            fprintf(out,"%s.%s.%s",d->module->name,d->name,m->name);
            if (json) fputc('"',out);
        }
    } else {
        unsigned budget = 4096;
        if (json) fputc('"',out);
        type_name(out,t->error,&budget);
        if (json) fputc('"',out);
    }
}

static const char *mode(Type *t) {
    if (t->kind == TY_FN && t->representation == CALL_BORROWED) return "shared";
    if (t->kind != TY_PTR && t->kind != TY_SLICE) return "value";
    if (t->flags & F_OWN) return "own";
    return (t->flags & F_MUT) ? "exclusive" : "shared";
}

void effect_names_list(FILE *out, unsigned mask, bool json) {
    if (mask == EFFECT_UNKNOWN) {
        fputs(json ? "\"unknown\"" : "unknown",out);
        return;
    }
    if (json) fputc('[',out);
    bool first = true;
    for (unsigned i=0; effect_names[i]; ++i) if (mask & (1u<<i)) {
        if (!first) fputs(json ? "," : ", ",out);
        if (json) json_string(out,effect_names[i]);
        else fputs(effect_names[i],out);
        first = false;
    }
    if (json) fputc(']',out);
}

static void effects(unsigned mask) { effect_names_list(stdout,mask,true); }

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
    bool async = (type->flags & F_ASYNC) != 0;
    printf("\"kind\":\"%s\",\"representation\":\"%s\",\"callingConvention\":\"c100\","
           "\"effectSummary\":{\"version\":%d,\"declared\":",
           async ? "async" : "sync",type->representation == CALL_CLOSURE ? "closure" :
           type->representation == CALL_BORROWED ? "fn_ref" : "thin", EFFECT_SUMMARY_VERSION);
    effects(s.declared);
    fputs(",\"inferred\":",stdout);
    effects(s.inferred);
    fputs(",\"published\":",stdout);
    effects(s.published);
    fputs("},\"effects\":",stdout);
    effects(effective);
    const char *allocation = effective == EFFECT_UNKNOWN ? "unknown" :
                             effective & EFFECT_ALLOC ? "possible" : "none";
    if (async) {
        fputs(",\"creationEffects\":",stdout);
        effects(EFFECT_ALLOC);
        fputs(",\"pollEffects\":",stdout);
        effects(effective);
        printf(",\"pollAllocation\":\"%s\",\"frameAllocation\":\"dynamic\","
               "\"requiresAt\":\"creation\",\"ensuresAt\":\"completion\","
               "\"progress\":\"unknown\",\"requiresExecutor\":true",allocation);
    }
    printf(",\"allocation\":\"%s\",\"modes\":[",async ? "required" : allocation);
    for (Node *a = fn->params; a; a=a->next)
        printf("%s\"%s\"",a == fn->params ? "" : ",",mode(a->type));
    fputs("],\"result\":",stdout);
    if (fn->generic_origin) resolved(type->elem);
    else spelling(fn->type_ref->span);
    fputs(",\"typeArguments\":",stdout);
    arguments(fn);
    errors(type->elem);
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

/* The external effect also covers freeing an owner and invoking an
 * opaque writer. Only classify leaf operations on caller-owned slices
 * when there are no calls (including intrinsics) or pointer operations. */
static bool memory_only(Node *nodes) {
    for (Node *n=nodes; n; n=n->next) {
        if (n->kind == N_CALL || n->kind == N_ARENA || n->kind == N_LAMBDA ||
            (n->type && n->type->kind == TY_PTR)) return false;
        if (!memory_only(n->left) || !memory_only(n->right) || !memory_only(n->args) ||
            !memory_only(n->body) || !memory_only(n->other)) return false;
    }
    return true;
}

static bool slice_writer(Node *fn) {
    if (fn->type->effects.inferred != EFFECT_EXTERNAL || !fn->body) return false;
    for (Node *a=fn->params; a; a=a->next)
        if (a->type->kind == TY_SLICE && (a->type->flags & F_MUT))
            return memory_only(fn->body);
    return false;
}

static void entry(Context *ctx, Node *fn) {
    printf("{\"schema\":1,\"id\":\"%s.%s\",\"revision\":\"r%016" PRIx64 "\","
           "\"public\":%s,\"start\":%zu,\"end\":%zu,\"signature\":",
           fn->module->name,source_name(fn),ctx->revision,fn->flags & F_PUB ? "true" : "false",
           fn->span.start,fn->span.end);
    signature(fn);
    if (fn->generic_use) {
        Span use = fn->generic_use->span;
        fputs(",\"firstUse\":{\"file\":",stdout);
        json_string(stdout,use.source->path);
        printf(",\"start\":%zu,\"end\":%zu}",use.start,use.end);
    }
    putchar(',');
    callable(fn->type,INTERFACE);
    fputs(",\"parameters\":[",stdout);
    for (Node *a = fn->params; a; a=a->next) {
        printf("%s{\"name\":\"%s\",\"type\":",a == fn->params ? "" : ",",a->name);
        if (fn->generic_origin) resolved(a->type);
        else spelling(a->type_ref->span);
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
    printf("],\"targets\":[\"%s\"],"
           "\"availability\":\"available\",\"verification\":\"%s\","
           "\"stability\":\"experimental\",\"capabilities\":",
           C100_TARGET,fn->flags & F_TERMINATES ? "verified" : "unknown");
    unsigned mask = fn->type->effects.published;
    if (fn->flags & F_ASYNC) {
        if (mask & ~(EFFECT_ALLOC | EFFECT_SUSPEND | EFFECT_SPAWN | EFFECT_CLOCK | EFFECT_IO))
            fputs("null",stdout);
        else if (mask & EFFECT_IO) fputs("[\"core\",\"alloc\",\"async\",\"io\"]",stdout);
        else fputs("[\"core\",\"alloc\",\"async\"]",stdout);
    }
    else if (mask == EFFECT_EXTERNAL && slice_writer(fn)) fputs("[\"core\"]",stdout);
    else if (mask & ~EFFECT_ALLOC) fputs("null",stdout);
    else if (mask & EFFECT_ALLOC) fputs("[\"core\",\"alloc\"]",stdout);
    else fputs("[\"core\"]",stdout);
    putchar('}');
}

static void call_site(Node *n, Node *caller) {
    Node *callee = n->left;
    bool direct = is_direct_callee(callee);
    Node *decl = callee->type->decl;
    printf("{\"caller\":\"%s.%s\",\"start\":%zu,\"end\":%zu,\"target\":",
           caller->module->name,source_name(caller),n->span.start,n->span.end);
    if (direct && decl->kind == N_FUNC) printf("\"%s.%s\"",decl->module->name,source_name(decl));
    else fputs("null",stdout);
    printf(",\"dispatch\":\"%s\",\"consumed\":\"%s\",\"callee\":",
           direct ? "direct" : "indirect",direct ? "inferred" : "declared");
    spelling(callee->span);
    fputs(",\"callerTypeArguments\":",stdout);
    arguments(caller);
    putchar(',');
    callable(callee->type,direct ? DIRECT : INDIRECT);
    putchar('}');
}

/* Keep the creation site and the operation which actually executes its
 * body distinct. The semantic checker carries the originating call on
 * both cold handles and join handles, including indirect calls. */
static void task_event(Node *n, Node *caller, bool *first) {
    Node *handle = NULL;
    const char *operation;
    switch (n->kind) {
    case N_PAUSE: operation = n->left ? "sleep_ticks" : "yield_now"; break;
    case N_READ_BYTE: operation = "read_byte"; break;
    case N_CANCELLED: operation = "cancelled"; break;
    case N_CANCEL: operation = "request_cancel"; handle = n->args; break;
    case N_SPAWN: operation = "spawn"; handle = n->left; break;
    case N_AWAIT:
        handle = n->left;
        operation = handle->type->kind == TY_JOIN ? "join" : "await";
        break;
    default: return;
    }
    if (!*first) putchar(',');
    *first = false;
    printf("{\"caller\":\"%s.%s\",\"start\":%zu,\"end\":%zu,\"operation\":\"%s\","
           "\"callerTypeArguments\":",caller->module->name,source_name(caller),
           n->span.start,n->span.end,operation);
    arguments(caller);
    fputs(",\"operationEffects\":",stdout);
    effects(n->effects);
    if (handle) {
        Node *creation = handle->type->decl;
        printf(",\"creation\":{\"start\":%zu,\"end\":%zu}",creation->span.start,creation->span.end);
        if (handle->type->kind == TY_TASK) {
            Node *callee = creation->left;
            EffectSummary summary = callee->type->effects;
            fputs(",\"pollEffects\":",stdout);
            effects(is_direct_callee(callee) ? summary.inferred : summary.declared);
        }
    }
    putchar('}');
}

typedef enum { SYMBOLS, CALLS, TASK_EVENTS } Stream;
static void visit(Node *n, Node *caller, Stream stream, bool *first) {
    for (; n; n=n->next) {
        if (n->kind == N_FUNC) caller = n;
        if (stream == TASK_EVENTS && caller) task_event(n,caller,first);
        if (stream == CALLS && n->kind == N_CALL && n->left->type && caller) {
            if (!*first) putchar(',');
            *first = false;
            call_site(n,caller);
        }
        Node *d = kind(n) ? n : n->binding;
        if (stream == SYMBOLS && d && d->name && kind(d)) {
            if (!*first) putchar(',');
            *first = false;
            fputs("{\"name\":",stdout);
            json_string(stdout,source_name(d));
            printf(",\"kind\":\"%s\",\"start\":%zu,\"end\":%zu,\"declaration\":%s,"
                   "\"definition\":%zu,\"definitionEnd\":%zu,\"file\":",
                   kind(d),n->span.start,n->span.end,n==d?"true":"false",d->span.start,d->span.end);
            json_string(stdout,d->span.source->path);
            printf(",\"effects\":%u,\"type\":",d->effects);
            if (d->type && (d->type->kind == TY_TASK || d->type->kind == TY_JOIN)) {
                resolved(d->type);
                fputs(",\"linear\":true",stdout);
            } else json_string(stdout,d->type && d->type->name ? d->type->name : "");
            if (d->kind == N_FUNC || d->kind == N_ALIAS || d->kind == N_CONST ||
                d->kind == N_ENUM || d->kind == N_STRUCT)
                printf(",\"id\":\"%s.%s\"",d->module->name,source_name(d));
            if (d->kind == N_FUNC) {
                fputs(",\"signature\":",stdout);
                signature(d);
                fputs(",\"typeArguments\":",stdout);
                arguments(d);
            } else if (n == d && d->type && d->type->kind == TY_FN) {
                fputs(",\"callable\":{",stdout);
                callable(d->type,INDIRECT);
                putchar('}');
            }
            putchar('}');
        }
        visit(n->type_ref,caller,stream,first);
        if (!n->generic_origin) visit(n->type_args,caller,stream,first);
        visit(n->params,caller,stream,first);
        visit(n->captures,caller,stream,first);
        visit(n->clauses,caller,stream,first);
        visit(n->body,caller,stream,first);
        visit(n->other,caller,stream,first);
        visit(n->left,caller,stream,first);
        visit(n->right,caller,stream,first);
        visit(n->args,caller,stream,first);
    }
}

void index_module(Context *ctx) {
    bool first = true;
    printf("{\"schema\":1,\"ok\":true,\"revision\":\"r%016" PRIx64 "\","
           "\"target\":\"%s\",\"runtimeABI\":%d,"
           "\"executor\":{\"kind\":\"cooperative\",\"queue\":\"fifo\",\"clock\":\"virtual\","
           "\"frameAllocation\":\"dynamic\",\"progress\":\"unknown\","
           "\"cancellation\":\"cooperative\",\"input\":\"scripted-bytes\",\"hostedInput\":[\"stdin\"]},\"module\":",
           ctx->revision,C100_TARGET,C100_RUNTIME_ABI);
    json_string(stdout,ctx->modules->name);
    fputs(",\"symbols\":[",stdout);
    visit(ctx->modules->decls,NULL,SYMBOLS,&first);
    fputs("],\"calls\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,CALLS,&first);
    fputs("],\"taskEvents\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,TASK_EVENTS,&first);
    fputs("],\"api\":[",stdout);
    first = true;
    for (Node *fn=ctx->modules->decls; fn; fn=fn->next) if (fn->kind == N_FUNC) {
        if (!first) putchar(',');
        entry(ctx,fn);
        first = false;
    }
    fputs("],\"templates\":[",stdout);
    for (Node *fn=ctx->modules->templates; fn; fn=fn->next) {
        if (fn != ctx->modules->templates) putchar(',');
        printf("{\"id\":\"%s.%s\",\"public\":%s,\"start\":%zu,\"end\":%zu,"
               "\"verification\":\"unknown\",\"revision\":\"r%016" PRIx64 "\",\"signature\":",
               fn->module->name,fn->name,fn->flags & F_PUB ? "true" : "false",
               fn->span.start,fn->span.end,ctx->revision);
        signature(fn);
        printf(",\"kind\":\"%s\",\"typeParameters\":[",fn->flags & F_ASYNC ? "async" : "sync");
        for (Node *a=fn->type_params; a; a=a->next) {
            if (a != fn->type_params) putchar(',');
            json_string(stdout,a->name);
        }
        fputs("]}",stdout);
    }
    puts("],\"diagnostics\":[]}");
}
