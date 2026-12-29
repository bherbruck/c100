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
static void spelling(FILE *out, Span span) {
    char *text = span.source->data;
    char end = text[span.end];
    text[span.end] = 0;
    json_string(out,text + span.start);
    text[span.end] = end;
}

static void signature(FILE *out, Node *fn) {
    Span span = fn->span;
    if (fn->body) span.end = fn->body->span.start;
    spelling(out,span);
}

const char *index_name(Node *n) {
    return node_extra(n)->generic_origin ? node_extra(n)->generic_origin->name : n->name;
}

/* Emit checked specialization types, including qualified nominal names.
 * Keep a bound on expanding aliases that share large type subgraphs.
 * All emitted names use the identifier alphabet, never raw source bytes. */
static void type_name(FILE *out, Type *t, unsigned *budget) {
    if (!*budget) { fputs("...",out); return; }
    --*budget;
    switch (t->kind) {
    case TY_ENUM: case TY_STRUCT:
        fprintf(out,"%s.%s",node_module(t->decl)->name,t->decl->name);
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
        for (Node *a=node_extra(t->decl)->params; a; a=a->next) {
            if (a != node_extra(t->decl)->params) fputc(',',out);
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

void index_type(FILE *out, Type *t) {
    unsigned budget = 4096;
    type_name(out,t,&budget);
}

static void resolved(FILE *out, Type *t) {
    unsigned budget = 4096;
    fputc('"',out);
    type_name(out,t,&budget);
    fputc('"',out);
}

static void arguments(FILE *out, Node *fn) {
    fputc('[',out);
    for (Node *a=node_extra(fn)->type_args; a; a=a->next) {
        if (a != node_extra(fn)->type_args) fputc(',',out);
        resolved(out,a->type);
    }
    fputc(']',out);
}

static void errors(FILE *out, Type *t) {
    if (t->kind == TY_RESULT || t->kind == TY_OPTION) {
        fprintf(out,",\"family\":\"%s\",\"successType\":",t->name);
        resolved(out,t->elem);
        if (t->error) {
            fputs(",\"errorType\":",out);
            resolved(out,t->error);
        }
    }
    fputs(",\"errors\":[",out);
    error_names(out,t,true);
    fputc(']',out);
}

void error_names(FILE *out, Type *t, bool json) {
    if (t->kind == TY_OPTION) fputs(json ? "\"None\"" : "None",out);
    if (t->kind != TY_RESULT) return;
    if (t->error->kind == TY_ENUM) {
        Node *d = t->error->decl;
        for (Node *m=node_extra(d)->params; m; m=m->next) {
            if (m!=node_extra(d)->params) fputs(json ? "," : ", ",out);
            if (json) fputc('"',out);
            fprintf(out,"%s.%s.%s",node_module(d)->name,d->name,m->name);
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

static void effects(FILE *out, unsigned mask) { effect_names_list(out,mask,true); }

static void clauses(FILE *out, Node *fn, NodeKind which) {
    bool first = true;
    fputc('[',out);
    for (Node *q = node_extra(fn)->clauses; q; q=q->next)
        if (q->kind == which || (which==N_ENSURES && q->kind==N_ACCURACY)) {
        if (!first) fputc(',',out);
        Span expression = q->span;
        expression.start += node_extra(q)->clause_offset;
        --expression.end; /* exclude the outer closing parenthesis */
        spelling(out,expression);
        first = false;
    }
    fputc(']',out);
}

typedef enum { INTERFACE, DIRECT, INDIRECT } Use;

/* Direct call analysis reads the inferred summary. A function value's
 * type only promises its declared upper bound. Publish both distinctly. */
static void callable(FILE *out, Type *type, Use use) {
    Node *fn = type->decl;
    EffectSummary s = type->effects;
    unsigned effective = use == INTERFACE ? s.published : use == DIRECT ? s.inferred : s.declared;
    bool async = (type->flags & F_ASYNC) != 0;
    fprintf(out,"\"kind\":\"%s\",\"representation\":\"%s\",\"callingConvention\":\"c100\","
           "\"effectSummary\":{\"version\":%d,\"declared\":",
           async ? "async" : "sync",type->representation == CALL_CLOSURE ? "closure" :
           type->representation == CALL_BORROWED ? "fn_ref" : "thin", EFFECT_SUMMARY_VERSION);
    effects(out,s.declared);
    fputs(",\"inferred\":",out);
    effects(out,s.inferred);
    fputs(",\"published\":",out);
    effects(out,s.published);
    fputs("},\"effects\":",out);
    effects(out,effective);
    const char *allocation = effective == EFFECT_UNKNOWN ? "unknown" :
                             effective & EFFECT_ALLOC ? "possible" : "none";
    if (async) {
        fputs(",\"creationEffects\":",out);
        effects(out,EFFECT_ALLOC);
        fputs(",\"pollEffects\":",out);
        effects(out,effective);
        fprintf(out,",\"pollAllocation\":\"%s\",\"frameAllocation\":\"dynamic\","
               "\"requiresAt\":\"creation\",\"ensuresAt\":\"completion\","
               "\"progress\":\"unknown\",\"requiresExecutor\":true",allocation);
    }
    fprintf(out,",\"allocation\":\"%s\",\"modes\":[",async ? "required" : allocation);
    for (Node *a = node_extra(fn)->params; a; a=a->next)
        fprintf(out,"%s\"%s\"",a == node_extra(fn)->params ? "" : ",",mode(a->type));
    fputs("],\"result\":",out);
    if (node_extra(fn)->generic_origin) resolved(out,type->elem);
    else spelling(out,node_extra(fn)->type_ref->span);
    fputs(",\"typeArguments\":",out);
    arguments(out,fn);
    errors(out,type->elem);
    fprintf(out,",\"resultMode\":\"%s\",\"requires\":",mode(type->elem));
    clauses(out,fn,N_REQUIRES);
    fputs(",\"ensures\":",out);
    clauses(out,fn,N_ENSURES);
    fprintf(out,",\"size\":%u,\"alignment\":%u,\"captures\":[",closure_size(type),closure_alignment(type));
    for (Node *a=node_extra(fn)->captures; a; a=a->next)
        fprintf(out,"%s{\"name\":\"%s\",\"mode\":\"%s\",\"offset\":%u,\"size\":%u,\"alignment\":%u}",
               a==node_extra(fn)->captures ? "" : ",",a->name,a->flags & F_REF ? "shared" : "copy",
               capture_offset(a),capture_size(a),capture_alignment(a));
    fputc(']',out);
}

/* The external effect also covers freeing an owner and invoking an
 * opaque writer. Permit caller-owned slice operations and direct calls
 * to checked, effect-free synchronous functions. Opaque calls, untyped
 * intrinsics and pointer operations cannot supply that guarantee. */
static bool memory_only(Node *nodes) {
    for (Node *n=nodes; n; n=n->next) {
        if (n->kind == N_CALL && (!is_direct_callee(n->left) ||
            n->left->type->decl->kind!=N_FUNC || n->left->type->effects.inferred ||
            (n->left->type->flags & F_ASYNC))) return false;
        if (n->kind == N_ARENA || n->kind == N_LAMBDA ||
            (n->type && n->type->kind == TY_PTR)) return false;
        if (!memory_only(n->left) || !memory_only(n->right) || !memory_only(n->args) ||
            !memory_only(n->body) || !memory_only(node_extra(n)->other)) return false;
    }
    return true;
}

static bool slice_writer(Node *fn) {
    if (fn->type->effects.inferred != EFFECT_EXTERNAL || !fn->body) return false;
    for (Node *a=node_extra(fn)->params; a; a=a->next)
        if (a->type->kind == TY_SLICE && (a->type->flags & F_MUT))
            return memory_only(fn->body);
    return false;
}

/* Cancellation observes mutable executor state. Retain the external
 * effect, but allow the async capability for a body whose only external
 * operations are executor primitives. Exclude task edges, pointer and
 * mutable slice operations, and every potentially external call. */
static bool executor_only(Node *nodes, bool *found) {
    for (Node *n=nodes; n; n=n->next) {
        if (n->kind==N_CANCELLED || n->kind==N_CANCEL) *found = true;
        if (n->kind==N_CALL && (!n->left->type || n->left->type->kind!=TY_FN ||
            (n->left->type->effects.published & EFFECT_EXTERNAL))) return false;
        if (n->kind==N_LAMBDA || n->kind==N_ARENA || n->kind==N_SPAWN || n->kind==N_AWAIT ||
            (n->type && (n->type->kind==TY_PTR ||
                         (n->type->kind==TY_SLICE && (n->type->flags & F_MUT))))) return false;
        if (!executor_only(n->left,found) || !executor_only(n->right,found) ||
            !executor_only(n->args,found) || !executor_only(n->body,found) ||
            !executor_only(node_extra(n)->other,found)) return false;
    }
    return true;
}

/* Capabilities form a prefix for each supported profile. */
const char *const capabilities[] = {"core","alloc","async","io",NULL};

unsigned index_capabilities(Node *fn) {
    unsigned mask = fn->type->effects.published;
    if (fn->flags & F_ASYNC) {
        bool observed = false;
        if ((mask & EFFECT_EXTERNAL) && mask==fn->type->effects.inferred &&
            executor_only(fn->body,&observed) && observed) mask &= ~EFFECT_EXTERNAL;
        if (mask & ~(EFFECT_ALLOC | EFFECT_SUSPEND | EFFECT_SPAWN | EFFECT_CLOCK | EFFECT_IO)) return 0;
        return mask & EFFECT_IO ? 4 : 3;
    }
    if (mask == EFFECT_EXTERNAL && slice_writer(fn)) return 1;
    if (mask & ~EFFECT_ALLOC) return 0;
    return mask & EFFECT_ALLOC ? 2 : 1;
}

void index_fields(FILE *out, Context *ctx, Node *fn, const char *target) {
    fprintf(out,"\"id\":\"%s.%s\",\"revision\":\"r%016" PRIx64 "\","
           "\"public\":%s,\"start\":%zu,\"end\":%zu,\"signature\":",
           node_module(fn)->name,index_name(fn),ctx->revision,fn->flags & F_PUB ? "true" : "false",
           (size_t)fn->span.start,(size_t)fn->span.end);
    signature(out,fn);
    if (node_extra(fn)->generic_use) {
        Span use = node_extra(fn)->generic_use->span;
        fputs(",\"firstUse\":{\"file\":",out);
        json_string(out,use.source->path);
        fprintf(out,",\"start\":%zu,\"end\":%zu}",(size_t)use.start,(size_t)use.end);
    }
    fputc(',',out);
    callable(out,fn->type,INTERFACE);
    fputs(",\"parameters\":[",out);
    for (Node *a = node_extra(fn)->params; a; a=a->next) {
        fprintf(out,"%s{\"name\":\"%s\",\"type\":",a == node_extra(fn)->params ? "" : ",",a->name);
        if (node_extra(fn)->generic_origin) resolved(out,a->type);
        else spelling(out,node_extra(a)->type_ref->span);
        fprintf(out,",\"mode\":\"%s\"",mode(a->type));
        if (a->type->kind == TY_FN) {
            fputs(",\"callable\":{",out);
            callable(out,a->type,INDIRECT);
            fputc('}',out);
        }
        fputc('}',out);
    }
    /* A checked #terminates body has discharged every safety and return
     * obligation. Merely having a checked signature gives no such proof. */
    fprintf(out,"],\"targets\":[\"%s\"],"
           "\"availability\":\"available\",\"verification\":\"%s\","
           "\"stability\":\"experimental\",\"capabilities\":",
           target,fn->flags & F_TERMINATES ? "verified" : "unknown");
    unsigned count = index_capabilities(fn);
    if (!count) fputs("null",out);
    else {
        fputc('[',out);
        for (unsigned i=0; i<count; ++i) {
            if (i) fputc(',',out);
            json_string(out,capabilities[i]);
        }
        fputc(']',out);
    }

}

static void call_site(Node *n, Node *caller) {
    Node *callee = n->left;
    bool direct = is_direct_callee(callee);
    Node *decl = callee->type->decl;
    printf("{\"caller\":\"%s.%s\",\"start\":%zu,\"end\":%zu,\"target\":",
           node_module(caller)->name,index_name(caller),(size_t)n->span.start,(size_t)n->span.end);
    if (direct && decl->kind == N_FUNC) printf("\"%s.%s\"",node_module(decl)->name,index_name(decl));
    else fputs("null",stdout);
    printf(",\"dispatch\":\"%s\",\"consumed\":\"%s\",\"callee\":",
           direct ? "direct" : "indirect",direct ? "inferred" : "declared");
    spelling(stdout,callee->span);
    fputs(",\"callerTypeArguments\":",stdout);
    arguments(stdout,caller);
    putchar(',');
    callable(stdout,callee->type,direct ? DIRECT : INDIRECT);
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
    case N_NOW_TICKS: operation = "now_ticks"; break;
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
           "\"callerTypeArguments\":",node_module(caller)->name,index_name(caller),
           (size_t)n->span.start,(size_t)n->span.end,operation);
    arguments(stdout,caller);
    fputs(",\"operationEffects\":",stdout);
    effects(stdout,n->effects);
    if (handle) {
        Node *creation = handle->type->decl;
        printf(",\"creation\":{\"start\":%zu,\"end\":%zu}",(size_t)creation->span.start,(size_t)creation->span.end);
        if (handle->type->kind == TY_TASK) {
            Node *callee = creation->left;
            EffectSummary summary = callee->type->effects;
            fputs(",\"pollEffects\":",stdout);
            effects(stdout,is_direct_callee(callee) ? summary.inferred : summary.declared);
        }
    }
    putchar('}');
}

/* Preserve the original array or slice types. A user function with
 * the same name remains a regular call. */
static void parallel_site(Node *n, Node *caller) {
    Node *in = n->args, *out = n->type->kind==TY_ARRAY ? n : in->next;
    Node *worker = out==n ? in->next : out->next;
    Node *fn = worker->binding;
    printf("{\"caller\":\"%s.%s\",\"start\":%zu,\"end\":%zu,\"operation\":\"%s\","
           "\"callerTypeArguments\":",node_module(caller)->name,index_name(caller),
           (size_t)n->span.start,(size_t)n->span.end,n->left->name);
    arguments(stdout,caller);
    printf(",\"worker\":\"%s.%s\",\"workerTypeArguments\":",node_module(fn)->name,index_name(fn));
    arguments(stdout,fn);
    if (n->flags & F_PARALLEL_BLOCK) {
        Node *alt=node_extra(n)->detail.loop_names->binding;
        if (alt!=fn) {
            printf(",\"secondWorker\":\"%s.%s\",\"secondWorkerTypeArguments\":",
                   node_module(alt)->name,index_name(alt));
            arguments(stdout,alt);
        }
    }
    fputs(",\"input\":",stdout);
    resolved(stdout,in->type);
    fputs(",\"output\":",stdout);
    resolved(stdout,out->type);
    fputs(",\"result\":",stdout);
    resolved(stdout,n->type);
    printf(",\"defaultWorkers\":%s,\"operationEffects\":",worker->next ? "null" : n->flags & F_PARALLEL_BLOCK ? "2" : "1");
    effects(stdout,n->effects);
    putchar('}');
}

typedef enum { SYMBOLS, CALLS, TASK_EVENTS, PARALLEL_MAPS, REFERENCES, EDITOR } Stream;
typedef struct { IndexRef add; void *data; IndexSymbol symbol; } Collector;
static void visit(Node *n, Node *caller, Stream stream, bool *first, Collector *refs) {
    for (; n; n=n->next) {
        if (n->kind == N_FUNC) caller = n;
        if (stream == PARALLEL_MAPS && n->kind == N_PARALLEL && caller) {
            if (!*first) putchar(',');
            *first = false;
            parallel_site(n,caller);
        }
        if (stream == TASK_EVENTS && caller) task_event(n,caller,first);
        if (stream == CALLS && n->kind == N_CALL && n->left->type && caller) {
            if (!*first) putchar(',');
            *first = false;
            call_site(n,caller);
        }
        Node *d = kind(n) ? n : n->binding;
        if (stream == REFERENCES && d && d!=n && d->kind == N_FUNC)
            refs->add(refs->data,d);
        if (stream == EDITOR && d && d->name && kind(d))
            refs->symbol(refs->data,n,d);
        if (stream == SYMBOLS && d && d->name && kind(d)) {
            if (!*first) putchar(',');
            *first = false;
            fputs("{\"name\":",stdout);
            json_string(stdout,index_name(d));
            printf(",\"kind\":\"%s\",\"start\":%zu,\"end\":%zu,\"declaration\":%s,"
                   "\"definition\":%zu,\"definitionEnd\":%zu,\"file\":",
                   kind(d),(size_t)n->span.start,(size_t)n->span.end,n==d?"true":"false",(size_t)d->span.start,(size_t)d->span.end);
            json_string(stdout,d->span.source->path);
            printf(",\"effects\":%u,\"type\":",d->effects);
            if (d->type && (d->type->kind == TY_TASK || d->type->kind == TY_JOIN)) {
                resolved(stdout,d->type);
                fputs(",\"linear\":true",stdout);
            } else json_string(stdout,d->type && d->type->name ? d->type->name : "");
            if (d->kind == N_FUNC || d->kind == N_ALIAS || d->kind == N_CONST ||
                d->kind == N_ENUM || d->kind == N_STRUCT)
                printf(",\"id\":\"%s.%s\"",node_module(d)->name,index_name(d));
            if (d->kind == N_FUNC) {
                fputs(",\"signature\":",stdout);
                signature(stdout,d);
                fputs(",\"typeArguments\":",stdout);
                arguments(stdout,d);
            } else if (n == d && d->type && d->type->kind == TY_FN) {
                fputs(",\"callable\":{",stdout);
                callable(stdout,d->type,INDIRECT);
                putchar('}');
            }
            putchar('}');
        }
        if (n->flags & (F_PARALLEL_FOR|F_PARALLEL_BLOCK))
            visit(node_extra(n)->detail.loop_names,caller,stream,first,refs);
        visit(node_extra(n)->type_ref,caller,stream,first,refs);
        if (!node_extra(n)->generic_origin) visit(node_extra(n)->type_args,caller,stream,first,refs);
        visit(node_extra(n)->params,caller,stream,first,refs);
        visit(node_extra(n)->captures,caller,stream,first,refs);
        visit(node_extra(n)->clauses,caller,stream,first,refs);
        visit(n->body,caller,stream,first,refs);
        visit(node_extra(n)->other,caller,stream,first,refs);
        visit(n->left,caller,stream,first,refs);
        visit(n->right,caller,stream,first,refs);
        visit(n->args,caller,stream,first,refs);
    }
}

void index_symbols(Module *module, IndexSymbol add, void *data) {
    Collector refs = {.data=data,.symbol=add};
    for (Node *t=module->templates; t; t=t->next) add(data,t,t);
    visit(module->decls,NULL,EDITOR,NULL,&refs);
}

void index_references(Module *module, IndexRef add, void *data) {
    Collector refs = {.add=add,.data=data};
    visit(module->decls,NULL,REFERENCES,NULL,&refs);
}

const char executor_json[] =
    "{\"kind\":\"cooperative\",\"queue\":\"fifo\",\"clock\":\"virtual\","
    "\"frameAllocation\":\"dynamic\",\"progress\":\"unknown\","
    "\"cancellation\":\"cooperative\",\"input\":\"scripted-bytes\",\"hostedInput\":[\"stdin\",\"file\",\"tcp\"]}";

void index_module(Context *ctx) {
    bool first = true;
    printf("{\"schema\":1,\"ok\":true,\"revision\":\"r%016" PRIx64 "\","
           "\"target\":\"%s\",\"runtimeABI\":%d,"
           "\"executor\":%s,\"module\":",
           ctx->revision,C100_TARGET,C100_RUNTIME_ABI,executor_json);
    json_string(stdout,ctx->modules->name);
    fputs(",\"symbols\":[",stdout);
    visit(ctx->modules->decls,NULL,SYMBOLS,&first,NULL);
    fputs("],\"calls\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,CALLS,&first,NULL);
    fputs("],\"taskEvents\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,TASK_EVENTS,&first,NULL);
    fputs("],\"parallelMaps\":[",stdout);
    first = true;
    visit(ctx->modules->decls,NULL,PARALLEL_MAPS,&first,NULL);
    fputs("],\"api\":[",stdout);
    first = true;
    for (Node *fn=ctx->modules->decls; fn; fn=fn->next) if (fn->kind == N_FUNC) {
        if (!first) putchar(',');
        fputs("{\"schema\":1,",stdout);
        index_fields(stdout,ctx,fn,C100_TARGET);
        putchar('}');
        first = false;
    }
    fputs("],\"templates\":[",stdout);
    for (Node *fn=ctx->modules->templates; fn; fn=fn->next) {
        if (fn != ctx->modules->templates) putchar(',');
        printf("{\"id\":\"%s.%s\",\"public\":%s,\"start\":%zu,\"end\":%zu,"
               "\"verification\":\"unknown\",\"revision\":\"r%016" PRIx64 "\",\"signature\":",
               node_module(fn)->name,fn->name,fn->flags & F_PUB ? "true" : "false",
               (size_t)fn->span.start,(size_t)fn->span.end,ctx->revision);
        signature(stdout,fn);
        printf(",\"kind\":\"%s\",\"typeParameters\":[",fn->flags & F_ASYNC ? "async" : "sync");
        for (Node *a=node_extra(fn)->type_params; a; a=a->next) {
            if (a != node_extra(fn)->type_params) putchar(',');
            json_string(stdout,a->name);
        }
        fputs("]}",stdout);
    }
    puts("],\"diagnostics\":[]}");
}
