#define _XOPEN_SOURCE 700
#include "tool.h"
#include "watch.h"
#include "session.h"
#include "patch.h"
#include "semantic_cache.h"
#include <inttypes.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* A session is the cache namespace. Entries use the private C100
   calling convention. Switching target, ABI or execution
   mode would invalidate both the stored entries and their dependencies. */
typedef struct {
    const char *target, *opt;
    unsigned runtime_abi, effect_version;
    bool native, host, llvm;
} Configuration;

static bool same_config(Configuration a, Configuration b) {
    return a.runtime_abi == b.runtime_abi && a.effect_version == b.effect_version &&
           a.native == b.native && a.llvm == b.llvm && a.host == b.host && !strcmp(a.target,b.target) &&
           !strcmp(a.opt,b.opt);
}

typedef struct Site {
    Function *owner;
    const char *anchor;
    bool ambiguous;
    struct Site *next;
} Site;

/* The active generation owns its code, table, layout and visible slots.
   A host handle contains only a slot number, never an image address. */
typedef struct {
    Context ctx;
    FILE *out;
    Configuration config;
    Program *p;
    Site *sites;
    bool *visible;
    NativePatch *image;
    const RequiredProofs *checked; /* immutable session policy, replayed for this generation */
    unsigned rev;
    /* A root pins this generation, including every frame and poll entry.
       Do not unload the image or replace the program until it drains. */
    AsyncRun *run;
    Function *root;
    uint64_t task, clock;
    unsigned slot;
} Snapshot;

static bool interface(Type *a, Type *b) {
    return a && b && a->kind == TY_FN && b->kind == TY_FN &&
           a->representation == b->representation &&
           a->effects.published == b->effects.published && a->flags == b->flags;
}

/* Check source modes, qualified type names, result and ordered contracts.
   Changed bodies receive fresh checks. Neither the unoptimized caller IR nor
   the call-free proof cache consumes a callee's narrower inferred effects. */
static bool field_type(Type *a, Type *b);

static bool shape(Node *a, Node *b, bool top) {
    for (; a && b; a=a->next, b=b->next) {
        if (a->kind != b->kind || a->flags != b->flags ||
            !!a->name != !!b->name || (a->name && strcmp(a->name,b->name))) return false;
        if ((a->kind == N_FUNC || a->kind == N_FN_TYPE) && (a->type || b->type) &&
            !interface(a->type,b->type)) return false;
        if (!!a->generic_origin != !!b->generic_origin) return false;
        if (a->generic_origin) {
            Node *x=a->type_args, *y=b->type_args;
            for (; x && y; x=x->next, y=y->next)
                if (!field_type(x->type,y->type)) return false;
            if (x || y) return false;
        } else if (!shape(a->type_args,b->type_args,false)) return false;
        if (!shape(a->type_params,b->type_params,false) ||
            !shape(a->effect_names,b->effect_names,false) ||
            !shape(a->params,b->params,false) || !shape(a->type_ref,b->type_ref,false) ||
            !shape(a->clauses,b->clauses,false) || !shape(a->left,b->left,false) ||
            !shape(a->right,b->right,false) || !shape(a->args,b->args,false) ||
            !shape(a->captures,b->captures,false)) return false;
        if (!top && (!shape(a->body,b->body,false) || !shape(a->other,b->other,false))) return false;
    }
    return a == b;
}

bool compatible(Context *a, Context *b) {
    Module *x=a->modules, *y=b->modules;
    for (; x && y; x=x->next, y=y->next)
        if (strcmp(x->name,y->name) || !shape(x->imports,y->imports,true) ||
            !shape(x->templates,y->templates,true) || !shape(x->decls,y->decls,true)) return false;
    return x == y;
}

/* Only new private root functions may be interleaved with the old
 * declarations. Existing interfaces, including their order, must match.
 * Generic instances and anonymous entries need richer identity rules. */
bool structural_edit(Context *prior, Context *next, EditKind kind) {
    Module *x=prior->modules, *y=next->modules;
    bool changed=false;
    for (; x && y; x=x->next, y=y->next) {
        if (strcmp(x->name,y->name) || strcmp(x->source->path,y->source->path) ||
            x->templates || y->templates || x->instances || y->instances ||
            !shape(x->imports,y->imports,true)) return false;
        Node *a=x->decls;
        for (Node *b=y->decls; b; b=b->next) {
            if (kind==EDIT_HELPERS && x==prior->modules && b->kind==N_FUNC && !(b->flags & (F_PUB|F_ASYNC)) &&
                strcmp(b->name,"main") && !semantic_global(x,b->name)) {
                changed=true;
                continue;
            }
            if (!a) return false;
            Node old=*a, now=*b;
            old.next=now.next=NULL;
            /* Constant initializers participate in semantic invalidation.
             * The editor can reuse unaffected, clause-free IR bodies. */
            if (kind==EDIT_CONSTANTS && old.kind==N_CONST && now.kind==N_CONST) {
                old.left=now.left=NULL;
                changed=true;
            }
            if (!shape(&old,&now,true)) return false;
            a=a->next;
        }
        if (a) return false;
    }
    return !x && !y && changed;
}

/* Types in different snapshots cannot be compared by pointer. All module
   definitions have already matched, so a nominal type needs its module
   and declaration name. Inferred arrays and borrows need their elements. */
typedef struct {
    Type *a[256], *b[256];
    unsigned count, visits;
} Compared;

static bool compare_field(Compared *seen, Type *a, Type *b) {
    if (++seen->visits > 100000) return false;
    if (a == b) return true;
    if (a->kind != b->kind || a->flags != b->flags || a->length != b->length ||
        strcmp(a->name,b->name)) return false;
    switch (a->kind) {
    case TY_RESULT: {
        /* Shared alias graphs can describe exponentially many paths. */
        for (unsigned i=0; i<seen->count && i<256; ++i)
            if (seen->a[i] == a && seen->b[i] == b) return true;
        if (!compare_field(seen,a->error,b->error) || !compare_field(seen,a->elem,b->elem))
            return false;
        unsigned i = seen->count++ % 256;
        seen->a[i] = a;
        seen->b[i] = b;
        return true;
    }
    case TY_OPTION: case TY_ARRAY: case TY_PTR: case TY_SLICE:
        return compare_field(seen,a->elem,b->elem);
    case TY_STRUCT: case TY_ENUM:
        return !strcmp(a->decl->module->name,b->decl->module->name);
    case TY_FN:
        return interface(a,b) && !strcmp(a->decl->module->name,b->decl->module->name) &&
               shape(a->decl->params,b->decl->params,false) &&
               shape(a->decl->type_ref,b->decl->type_ref,false) &&
               shape(a->decl->clauses,b->decl->clauses,false);
    default: return true;
    }
}

static bool field_type(Type *a, Type *b) {
    Compared seen = {0};
    return compare_field(&seen,a,b);
}

/* Anchor a lambda to a unique local initializer or direct return in its
   enclosing function. No byte offset or ordinal alone establishes identity.
   Repeated names in sibling blocks and multiple direct returns are ambiguous. */
static void sites(Snapshot *s, Site **buckets, Function *owner, Node *parent, Node *list) {
    for (Node *n=list; n; n=n->next) {
        if (n->kind == N_LAMBDA) {
            Function *fn = n->codegen;
            if (!fn) continue;
            Site *site = &s->sites[fn->id];
            site->owner = owner;
            if (parent->kind == N_LOCAL) site->anchor = parent->name;
            else if (parent->kind == N_RETURN) site->anchor = "$return";
            else site->ambiguous = true;
            if (site->anchor) {
                unsigned hash = owner->id;
                for (const char *p=site->anchor; *p; ++p) hash = hash*31 + (unsigned char)*p;
                Site **head = &buckets[hash % s->p->count];
                for (Site *p=*head; p; p=p->next) {
                    if (owner == p->owner && !strcmp(site->anchor,p->anchor)) {
                        p->ambiguous = site->ambiguous = true;
                        break;
                    }
                }
                site->next = *head;
                *head = site;
            }
            sites(s,buckets,fn,n,n->body);
            continue;
        }
        sites(s,buckets,owner,n,n->body);
        sites(s,buckets,owner,n,n->other);
        sites(s,buckets,owner,n,n->left);
        sites(s,buckets,owner,n,n->right);
        sites(s,buckets,owner,n,n->args);
    }
}

static void init_slots(Snapshot *s) {
    size_t count = (size_t)s->p->count+1;
    s->visible = arena_alloc(&s->ctx,count*sizeof(*s->visible));
    bool lambdas = false;
    for (Function *f=s->p->first; f; f=f->next) {
        if (f->decl->kind == N_LAMBDA) lambdas = true;
        else s->visible[f->id] = f->decl->kind == N_FUNC &&
            !f->decl->generic_origin && f->decl->module == s->ctx.modules;
    }
    if (!lambdas) return;
    s->sites = arena_alloc(&s->ctx,count*sizeof(*s->sites));
    Site **buckets = arena_alloc(&s->ctx,count*sizeof(*buckets));
    for (Function *f=s->p->first; f && f->decl->kind == N_FUNC; f=f->next)
        sites(s,buckets,f,f->decl,f->decl->body);
}

static bool same_site(Site *x, Site *y) {
    if (!x->owner || !y->owner || x->owner->id != y->owner->id) return false;
    if (!x->ambiguous && !y->ambiguous) return !strcmp(x->anchor,y->anchor);
    /* A byte-identical enclosing declaration didn't change any of its
       sites. Refuse all edits to it when we cannot match sites uniquely. */
    Span a=x->owner->origin, b=y->owner->origin;
    return a.end-a.start == b.end-b.start &&
           !memcmp(a.source->data+a.start,b.source->data+b.start,a.end-a.start);
}

static bool environments(Snapshot *a, Snapshot *b) {
    Function *x=a->p->first,*y=b->p->first;
    for (; x && y; x=x->next,y=y->next) {
        Node *p=x->decl, *q=y->decl;
        if (x->id != y->id || p->kind != q->kind) return false;
        if (p->kind != N_LAMBDA) continue;
        if (!same_site(&a->sites[x->id],&b->sites[y->id]) ||
            !interface(p->type,q->type) || !shape(p->captures,q->captures,false) ||
            !shape(p->params,q->params,false) || !shape(p->type_ref,q->type_ref,false) ||
            !shape(p->clauses,q->clauses,false)) return false;
        if (!p->captures) continue;
        if (closure_size(p->type) != closure_size(q->type) ||
            closure_alignment(p->type) != closure_alignment(q->type)) return false;
        for (Node *i=p->captures,*j=q->captures; i; i=i->next,j=j->next)
            if (!field_type(i->type,j->type) || capture_offset(i) != capture_offset(j) ||
                capture_size(i) != capture_size(j) || capture_alignment(i) != capture_alignment(j))
                return false;
    }
    return x == y;
}

static bool publishable(Snapshot *active, Snapshot *next, bool extend) {
    /* Once a helper has been interleaved, falling back to declaration
     * order could silently redirect existing numeric handles. */
    if (active->p->pinned && !next->p->pinned) return false;
    if (compatible(&active->ctx,&next->ctx)) return environments(active,next);
    if (!extend || !next->p->pinned || next->p->count<=active->p->count ||
        next->p->tasks || active->p->tasks || !structural_edit(&active->ctx,&next->ctx,EDIT_HELPERS)) return false;
    /* Anonymous slots (including borrowed callback adapters) are assigned
     * during lowering. Reject them even if their source text looks stable. */
    for (Function *f=next->p->first; f; f=f->next)
        if (f->decl->kind!=N_FUNC) return false;
    return true;
}

static void discard(Snapshot *s) {
    if (s->run) async_close(s->run);
    patch_discard(s->image);
    context_free(&s->ctx);
}

static void progress(Snapshot *s, bool pending) {
    fprintf(s->out,",\"pending\":%s,\"generation\":%u,\"function_id\":%u,"
           "\"slot\":%u,\"task\":%" PRIu64 ",\"clock\":%" PRIu64,
           pending?"true":"false",s->rev,s->root->id,s->slot,s->task,s->clock);
}

static void reply(Snapshot *s, const char *err, Context *candidate, const char *failed) {
    fprintf(s->out,"{\"schema\":1,\"revision\":%u,\"ok\":%s,\"reused\":%u,\"proof_reused\":%u,\"syntax_reused\":%u,\"diagnostics\":",
           s->rev,err?"false":"true",s->p?s->p->reused:0,s->ctx.proof_reused,s->ctx.parsed_reused);
    if (candidate) write_diagnostics(candidate,s->out); else fputs("[]",s->out);
    if (err) { fputs(",\"error\":",s->out); json_string(s->out,err); }
    if (s->run) progress(s,true);
    if (failed) {
        fputs(",\"failedCertificate\":",s->out);
        json_string(s->out,failed);
    }
    if (s->checked) {
        bool many=s->checked->count>1;
        fputs(many ? ",\"activeCertificates\":[" : ",\"activeCertificate\":",s->out);
        for (unsigned i=0; i<s->checked->count; ++i) {
            if (i) fputc(',',s->out);
            fputs("{\"function\":",s->out);
            json_string(s->out,s->checked->function[i]);
            fprintf(s->out,",\"revision\":%u,\"scope\":\"typed-ast\",\"status\":\"checked\"}",s->rev);
        }
        if (many) fputc(']',s->out);
    }
    fprintf(s->out,",\"semantic_reused\":%u,\"semantic_checked\":%u",
            s->ctx.semantic_reused,s->ctx.semantic_checked);
    if (s->image) {
        unsigned emitted = patch_emitted(s->image);
        fprintf(s->out,",\"native_emitted\":%u,\"native_images\":%u,\"native_backend\":\"%s\","
                "\"native_compacted\":%u,\"native_full\":%s",
                emitted,patch_images(s->image),s->config.llvm ? "llvm" : "clang",
                patch_compacted(s->image),emitted && emitted==s->p->count ? "true" : "false");
    }
    fputs("}\n",s->out);
}

static void respond(Snapshot *s, const char *err, Context *candidate) {
    reply(s,err,candidate,NULL);
}

static int publish(Snapshot *current, Options o, Watch *files) {
    if (current->run) {
        respond(current,"busy",NULL);
        return 1;
    }
    Configuration config = {C100_TARGET, o.opt, C100_RUNTIME_ABI,
                            EFFECT_SUMMARY_VERSION, o.shared, o.host != NULL, o.llvm_lib != NULL};
    if (current->p && (!same_config(current->config,config) || current->rev == UINT_MAX)) {
        respond(current,"incompatible configuration, restart required",NULL);
        return 1;
    }
    Snapshot next = {.out=current->out,.rev=current->rev+1, .config=config};
    o.previous = current->p ? &current->ctx : NULL;
    o.cache = current->p;
    next.ctx.watch = files;
    next.ctx.baseline = current->ctx.modules;
    next.p = compile(&next.ctx,&o,NULL);
    next.ctx.baseline = NULL;
    next.ctx.watch = NULL;
    if (next.p) init_slots(&next);
    const char *err = NULL;
    if (!next.p) err = next.ctx.failed ? "tool failure" : "rejected";
    else if (current->p && !publishable(current,&next,o.extend))
        err = "incompatible interface, restart required";
    /* Reconstruct the claim from this checked candidate on every attempt,
     * even for fully reused code. A failed replay cannot install a slot or
     * start compilation of a native patch. No evidence is ever issued here. */
    int failure=1;
    const char *failed=NULL;
    if (!err && o.required) {
        unsigned checked;
        int rc=replay_required(&next.ctx,o.required,&checked);
        if (rc) {
            failed=o.required->function[checked];
            failure=rc;
            err=rc==1 ? "certificate rejected" : "certificate tool failure";
        } else next.checked=o.required;
    }
    if (!err && o.shared) {
        next.image = patch_prepare(&next.ctx,next.p,o,current->image);
        if (!next.image) err = "native build failed";
    }
    if (err) {
        reply(current,err,&next.ctx,failed);
        discard(&next);
        return failure;
    }
    if (current->p) {
        for (unsigned i=1; i<=current->p->count; ++i)
            next.visible[i] |= current->visible[i];
    }
    /* The new table and image become reachable before retiring old code.
       No live request can span this publication boundary. */
    Snapshot retired = *current;
    patch_activate(next.image);
    *current = next;
    discard(&retired);
    respond(current,NULL,NULL);
    return 0;
}

static Function *lookup(Snapshot *s, const char *name) {
    if (!name) return NULL;
    if (name[0]=='@') {
        char *end;
        unsigned long id = strtoul(name+1,&end,10);
        if (*end || !id || id > s->p->count || !s->visible[id]) return NULL;
        return s->p->first->table[id];
    }
    Node *fn = find_function(&s->ctx,name);
    return fn ? fn->codegen : NULL;
}

static void result(Snapshot *s, Type *t, Outcome out) {
    if (out.trap < 0) fputs(",\"error\":\"execution failed\"",s->out);
    else if (out.trap) fprintf(s->out,",\"trap\":\"T%04d\",\"start\":%zu,\"end\":%zu",
                              out.trap,out.span.start,out.span.end);
    else {
        uint64_t x = out.value;
        fputs(",\"value\":",s->out);
        if (t->kind == TY_BOOL) fputs(x?"true":"false",s->out);
        else if (t->is_signed && x>>(t->bits-1)) fprintf(s->out,"-%" PRIu64,-x & (UINT64_MAX>>(64-t->bits)));
        else fprintf(s->out,"%" PRIu64,x);
    }
}

static void begin(Snapshot *s, Function *f) {
    if (s->run) { respond(s,"busy",NULL); return; }
    Type *t = f->decl->type->elem;
    if (!(f->decl->flags & F_ASYNC) || f->decl->params || t->kind != TY_INT || t->bits != 32) {
        respond(s,"start expects async i32() or u32()",NULL);
        return;
    }
    NativeEntry entry = patch_entry(s->image,f->id);
    if ((!s->image || entry) && (s->run = async_open(f->decl,10000000,entry))) {
        s->root = f;
        s->slot = f->id;
        s->task = s->clock = 0;
        respond(s,NULL,NULL);
    } else respond(s,"execution failed",NULL);
}

static void poll_run(Snapshot *s, bool drain) {
    if (!s->run) { respond(s,"no async run",NULL); return; }
    Outcome out = {0};
    int done;
    do {
        done = async_step(s->run,&out,&s->task,&s->clock,&s->slot);
    } while (!done && drain);
    fprintf(s->out,"{\"schema\":1,\"revision\":%u,\"ok\":%s",s->rev,done<0?"false":"true");
    progress(s,!done);
    if (done) {
        result(s,s->root->decl->type->elem,out);
        async_close(s->run);
        s->run = NULL;
        s->root = NULL;
    }
    fputs("}\n",s->out);
}

static void request(Snapshot *s, Options *o, char *line, uint64_t *state) {
    const char *ws = " \r\n\t";
    char *cmd = strtok(line,ws), *arg = strtok(NULL,ws);
    if (!cmd) { respond(s,"empty command",NULL); return; }
    if ((!strcmp(cmd,"status") && arg) ||
        ((!strcmp(cmd,"reload") || !strcmp(cmd,"handle")) && strtok(NULL,ws))) {
        respond(s,"extra arguments",NULL);
        return;
    }
    if (!strcmp(cmd,"status")) { respond(s,NULL,NULL); return; }
    if (!strcmp(cmd,"reload")) {
        char rev[32];
        snprintf(rev,sizeof(rev),"%u",s->rev);
        if (!arg || strcmp(arg,rev)) respond(s,"stale revision",NULL);
        else publish(s,*o,NULL);
        return;
    }
    if (!strcmp(cmd,"poll") || !strcmp(cmd,"drain")) {
        if (arg) respond(s,"extra arguments",NULL);
        else poll_run(s,!strcmp(cmd,"drain"));
        return;
    }
    Function *f = lookup(s,arg);
    if (!f) { respond(s,"unknown function",NULL); return; }
    if (!strcmp(cmd,"handle")) {
        fprintf(s->out,"{\"schema\":1,\"revision\":%u,\"ok\":true,\"handle\":\"@%u\"}\n",s->rev,f->id);
        return;
    }
    if (!strcmp(cmd,"start")) {
        if (strtok(NULL,ws)) respond(s,"extra arguments",NULL);
        else begin(s,f);
        return;
    }
    bool step = !strcmp(cmd,"step");
    if (!step && strcmp(cmd,"call")) { respond(s,"unknown command",NULL); return; }
    if (f->decl->flags & F_ASYNC) { respond(s,"async function requires start",NULL); return; }
    uint64_t input[257] = {0};
    Node *param = f->decl->params;
    Type *t = f->decl->type->elem;
    bool returns_fn = t->kind == TY_FN && t->representation == CALL_THIN;
    if ((t->kind != TY_INT && t->kind != TY_BOOL && !returns_fn) || f->result != 1) {
        respond(s,"expected scalar or thin function result",NULL);
        return;
    }
    if (step && (!param || param->next || strcmp(t->name,"i32") || param->type!=t)) {
        respond(s,"step expects i32(i32)",NULL);
        return;
    }
    unsigned i = 0;
    for (; param; param=param->next) {
        if (step) input[++i] = *state;
        else if (++i>256 || !(arg=strtok(NULL,ws)) || !scalar(param->type,arg,&input[i])) {
            respond(s,"invalid scalar arguments",NULL);
            return;
        }
    }
    if (strtok(NULL,ws)) { respond(s,"extra arguments",NULL); return; }
    Outcome out = s->image ? patch_call(s->image,f->id,input) :
                  evaluate(&s->ctx,f->decl,input+1,10000000);
    if (out.trap < 0) { respond(s,"execution failed",NULL); return; }
    if (!out.trap && returns_fn) {
        /* The one-cell result is the actual entry selected by C100 code.
           Only thin entries can survive a request without an environment. */
        if (!out.value || out.value > s->p->count ||
            f->table[out.value]->decl->type->representation != CALL_THIN) {
            respond(s,"invalid function entry",NULL);
            return;
        }
        s->visible[out.value] = true;
        fprintf(s->out,"{\"schema\":1,\"revision\":%u,\"ok\":true,\"handle\":\"@%u\"}\n",
               s->rev,(unsigned)out.value);
        return;
    }
    fprintf(s->out,"{\"schema\":1,\"revision\":%u,\"ok\":%s",s->rev,out.trap?"false":"true");
    if (step && !out.trap) *state = out.value;
    result(s,t,out);
    fputs("}\n",s->out);
}

int live(Options *o) {
    Snapshot current = {.out=stdout};
    uint64_t state = 0;
    int rc=publish(&current,*o,NULL);
    if (rc) return rc;
    char *line = NULL;
    size_t cap = 0;
    while (!fflush(stdout) && getline(&line,&cap,stdin) >= 0) {
        if (!strcmp(line,"quit\n")) break;
        request(&current,o,line,&state);
    }
    free(line);
    discard(&current);
    return ferror(stdin) || ferror(stdout) ? 2 : 0;
}

/* Recreate subscriptions with every candidate. A failed check retains the
 * previous generation while the failed source graph remains watchable.
 * Register before reads so an edit during compilation queues another pass. */
int watch(Options *o, const char *action) {
    Snapshot current = {.out=stdout};
    uint64_t state = 0;
    Watch *files = watch_open();
    if (!files) return 2;
    do {
        if (publish(&current,*o,files)==0 && action) {
            char *line = strdup(action);
            if (!line) break;
            request(&current,o,line,&state);
            free(line);
        }
    } while (watch_wait(files));
    watch_close(files);
    discard(&current);
    return 2;
}

typedef struct {
    Snapshot active;
    Options *options;
    uint64_t state;
} Session;

static bool remote_request(void *data, char *line, FILE *out) {
    Session *session = data;
    Snapshot *s = &session->active;
    s->out = out;
    bool stop = !strcmp(line,"stop");
    if (stop) respond(s,NULL,NULL);
    else request(s,session->options,line,&session->state);
    s->out = NULL;
    return !stop;
}

int serve(Options *o, const char *name) {
    int fd = session_listen(name);
    if (fd<0) return 2;
    Session session = {.active={.out=stdout},.options=o};
    int rc=publish(&session.active,*o,NULL);
    if (!rc) rc=fflush(stdout) ? 2 : session_loop(fd,remote_request,&session);
    close(fd);
    discard(&session.active);
    return rc;
}
