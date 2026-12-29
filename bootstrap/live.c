#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <sys/eventfd.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include "tool.h"
#include "numerical.h"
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

/* A subscription belongs to the server, not to any candidate. Keep one
 * bounded rejection reply until the next attempt. */
typedef struct {
    Watch *files;
    char *reply;
    unsigned attempt;
    bool dirty, rejected;
} Automatic;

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
    unsigned rev, ticket;
    struct ProofJob *job;
    Automatic *automatic;
    /* A root pins this generation, including every frame and poll entry.
       Do not unload the image or replace the program until it drains. */
    AsyncRun *run;
    Function *root;
    uint64_t task, clock;
    unsigned slot;
} Snapshot;

/* A single candidate, owned by the session until commit or discard.
 * The worker sees a fork snapshot. It never touches the active table. */
typedef struct ProofJob {
    Snapshot next;
    Options options; /* candidate-owned paths, never the server's directory arguments */
    Context inputs;
    ProofInputs *frozen;
    pid_t worker;
    unsigned base, failed;
    int result;
} ProofJob;

static bool interface(Type *a, Type *b) {
    return a && b && a->kind == TY_FN && b->kind == TY_FN &&
           a->representation == b->representation &&
           a->effects.published == b->effects.published && a->flags == b->flags;
}

/* Check source modes, qualified type names, result and ordered contracts.
   Changed bodies receive fresh checks. A caller proof that may depend
   on narrower inferred effects checks them separately in proof.c. */
static bool field_type(Type *a, Type *b);

static bool shape(Node *a, Node *b, bool top);

/* Most child lists are empty. Avoid entering the recursive comparator
 * in this case, still rejecting absence on only one side. */
static inline bool child_shape(Node *a, Node *b) {
    return a && b ? shape(a,b,false) : a==b;
}

static bool shape(Node *a, Node *b, bool top) {
    for (; a && b; a=a->next, b=b->next) {
        if (a->kind != b->kind || a->flags != b->flags ||
            !!a->name != !!b->name || (a->name && strcmp(a->name,b->name))) return false;
        if ((a->kind == N_FUNC || a->kind == N_FN_TYPE) && (a->type || b->type) &&
            !interface(a->type,b->type)) return false;
        if (!!node_extra(a)->generic_origin != !!node_extra(b)->generic_origin) return false;
        if (node_extra(a)->generic_origin) {
            Node *x=node_extra(a)->type_args, *y=node_extra(b)->type_args;
            for (; x && y; x=x->next, y=y->next)
                if (!field_type(x->type,y->type)) return false;
            if (x || y) return false;
        } else if (!child_shape(node_extra(a)->type_args,node_extra(b)->type_args)) return false;
        if (!child_shape(node_extra(a)->type_params,node_extra(b)->type_params) ||
            !child_shape(node_extra(a)->effect_names,node_extra(b)->effect_names) ||
            !child_shape(node_extra(a)->params,node_extra(b)->params) || !child_shape(node_extra(a)->type_ref,node_extra(b)->type_ref) ||
            !child_shape(node_extra(a)->clauses,node_extra(b)->clauses) || !child_shape(a->left,b->left) ||
            !child_shape(a->right,b->right) || !child_shape(a->args,b->args) ||
            !child_shape(node_extra(a)->captures,node_extra(b)->captures)) return false;
        if (!top && (!child_shape(a->body,b->body) || !child_shape(node_extra(a)->other,node_extra(b)->other))) return false;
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
 * Template headers and the generated tail must also match. No generated
 * name can qualify as a newly inserted source-level helper. */
bool structural_edit(Context *prior, Context *next, EditKind kind) {
    Module *x=prior->modules, *y=next->modules;
    bool changed=false;
    for (; x && y; x=x->next, y=y->next) {
        if (strcmp(x->name,y->name) || strcmp(x->source->path,y->source->path) ||
            (kind!=EDIT_HELPERS && (x->templates || y->templates || x->instances || y->instances)) ||
            !shape(x->templates,y->templates,true) ||
            !shape(x->imports,y->imports,true)) return false;
        Node *a=x->decls;
        for (Node *b=y->decls; b; b=b->next) {
            if (kind==EDIT_HELPERS && x==prior->modules && b->kind==N_FUNC && !node_extra(b)->generic_origin &&
                !(b->flags & F_PUB) &&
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
        return !strcmp(node_module(a->decl)->name,node_module(b->decl)->name);
    case TY_FN:
        return interface(a,b) && !strcmp(node_module(a->decl)->name,node_module(b->decl)->name) &&
               shape(node_extra(a->decl)->params,node_extra(b->decl)->params,false) &&
               shape(node_extra(a->decl)->type_ref,node_extra(b->decl)->type_ref,false) &&
               shape(node_extra(a->decl)->clauses,node_extra(b->decl)->clauses,false);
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
            Function *fn = node_extra(n)->codegen;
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
        sites(s,buckets,owner,n,node_extra(n)->other);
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
            !node_extra(f->decl)->generic_origin && node_module(f->decl) == s->ctx.modules;
    }
    if (!lambdas) return;
    s->sites = arena_alloc(&s->ctx,count*sizeof(*s->sites));
    Site **buckets = arena_alloc(&s->ctx,count*sizeof(*buckets));
    for (Function *f=s->p->first; f; f=f->next)
        if (f->decl->kind==N_FUNC) sites(s,buckets,f,f->decl,f->decl->body);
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

static bool environments(Snapshot *a, Snapshot *b, bool growing) {
    Function *x=a->p->first,*y=b->p->first;
    for (; x && y; x=x->next,y=y->next) {
        Node *p=x->decl, *q=y->decl;
        if (x->id != y->id || p->kind != q->kind) return false;
        if (growing && p->kind!=N_FUNC && p->kind!=N_LAMBDA) return false;
        if (p->kind != N_LAMBDA) continue;
        if (!same_site(&a->sites[x->id],&b->sites[y->id]) ||
            !interface(p->type,q->type) || !shape(node_extra(p)->captures,node_extra(q)->captures,false) ||
            !shape(node_extra(p)->params,node_extra(q)->params,false) || !shape(node_extra(p)->type_ref,node_extra(q)->type_ref,false) ||
            !shape(node_extra(p)->clauses,node_extra(q)->clauses,false)) return false;
        if (!node_extra(p)->captures) continue;
        if (closure_size(p->type) != closure_size(q->type) ||
            closure_alignment(p->type) != closure_alignment(q->type)) return false;
        for (Node *i=node_extra(p)->captures,*j=node_extra(q)->captures; i; i=i->next,j=j->next)
            if (!field_type(i->type,j->type) || capture_offset(i) != capture_offset(j) ||
                capture_size(i) != capture_size(j) || capture_alignment(i) != capture_alignment(j))
                return false;
    }
    if (growing)
        for (; y; y=y->next) if (y->decl->kind!=N_FUNC) return false;
    return x == y;
}

static bool publishable(Snapshot *active, Snapshot *next, bool extend, bool same_interface) {
    /* Once a helper has been interleaved, falling back to declaration
     * order could silently redirect existing numeric handles. */
    if (active->p->pinned && !next->p->pinned) return false;
    if (same_interface) return environments(active,next,false);
    if (!extend || !next->p->pinned || next->p->count<=active->p->count ||
        next->p->tasks != active->p->tasks || !structural_edit(&active->ctx,&next->ctx,EDIT_HELPERS)) return false;
    return environments(active,next,true);
}

static void discard(Snapshot *s) {
    if (s->run) async_close(s->run);
    patch_discard(s->image);
    context_free(&s->ctx);
}

/* A worker can only report success by explicitly exiting with VERIFIED.
 * A signal, an allocator exit, a failed wait or any other status fails shut. */
enum { VERIFIED=64, INVALID, UNAVAILABLE=INVALID+REQUIRED_LIMIT };

/* live and serve are single-threaded and have at most one proof worker.
 * Collect its status even when the next client might be hours away.
 * Never reap a compiler or linker child belonging to another operation. */
static volatile sig_atomic_t watched, completion, wake_fd=-1;

static void collect_worker(int signal_number) {
    (void)signal_number;
    int saved=errno, status;
    pid_t pid=watched;
    if (pid>0) {
        pid_t done;
        do done=waitpid(pid,&status,WNOHANG); while (done<0 && errno==EINTR);
        if (done==pid) {
            watched=0;
            completion=WIFEXITED(status) ? WEXITSTATUS(status) : 2;
            /* Wake a watched session even if no client sends a request.
             * A full nonblocking counter already has a pending wakeup. */
            if (wake_fd>=0) {
                uint64_t one=1;
                while (write(wake_fd,&one,sizeof one)<0 && errno==EINTR) {}
            }
        }
    }
    errno=saved;
}

static bool enable_collection(void) {
    struct sigaction action={.sa_handler=collect_worker,.sa_flags=SA_RESTART|SA_NOCLDSTOP};
    sigset_t set;
    return !sigemptyset(&action.sa_mask) && !sigaction(SIGCHLD,&action,NULL) &&
           !sigemptyset(&set) && !sigaddset(&set,SIGCHLD) && !sigprocmask(SIG_UNBLOCK,&set,NULL);
}

static void refresh(ProofJob *job) {
    if (!job || !job->worker || completion<0) return;
    job->worker=0;
    job->result=2;
    unsigned code=(unsigned)completion;
    if (code==VERIFIED) job->result=0;
    else if (code>=INVALID && code<UNAVAILABLE+REQUIRED_LIMIT) {
        job->result=code<UNAVAILABLE ? 1 : 2;
        job->failed=code<UNAVAILABLE ? code-INVALID : code-UNAVAILABLE;
    }
}

static void drop_job(Snapshot *s) {
    ProofJob *job=s->job;
    if (!job) return;
    /* Disarm before inspecting completion. A child that exits after this
     * point remains waitable and its PID cannot be recycled under kill. */
    watched=0;
    refresh(job);
    if (job->worker) {
        kill(job->worker,SIGKILL);
        while (waitpid(job->worker,NULL,0)<0 && errno==EINTR) {}
    }
    discard(&job->next);
    context_free(&job->inputs);
    free(job);
    s->job=NULL;
}

/* The pool belongs to the session, never to a movable generation.
 * On exit release any staged candidate before draining the idle slabs. */
static void close_session(Snapshot *s) {
    ArenaPool *pool = s->ctx.pool;
    drop_job(s);
    s->ctx.pool = NULL;
    discard(s);
    arena_pool_trim(pool, 0);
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
    if (s->automatic) {
        Automatic *a=s->automatic;
        const char *state=a->dirty ? "queued" : s->job ? "checking" :
                          a->rejected ? "rejected" : "active";
        fprintf(s->out,",\"watch\":{\"attempt\":%u,\"state\":\"%s\"}",a->attempt,state);
    }
    if (failed) {
        fputs(",\"failedCertificate\":",s->out);
        json_string(s->out,failed);
    }
    if (s->job) {
        ProofJob *job=s->job;
        const char *state=job->worker ? "running" : job->result==1 ? "rejected" :
                          job->result ? "failed" : "checked";
        fprintf(s->out,",\"proofJob\":{\"ticket\":%u,\"base\":%u,\"state\":\"%s\"}",
                s->ticket,job->base,state);
    }
    if (s->checked) {
        bool many=s->checked->count>1;
        fputs(many ? ",\"activeCertificates\":[" : ",\"activeCertificate\":",s->out);
        for (unsigned i=0; i<s->checked->count; ++i) {
            if (i) fputc(',',s->out);
            fputs("{\"function\":",s->out);
            json_string(s->out,s->checked->function[i]);
            if (s->checked->rule[i]) {
                fputs(",\"requiredRule\":",s->out);
                json_string(s->out,s->checked->rule[i]);
            }
            if (!s->checked->artifact[i]) fputs(",\"evidence\":\"derived\"",s->out);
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

static bool candidate(Snapshot *current, Options *request, Watch *files, Snapshot *result,
                      Context *inputs) {
    Options o=*request;
    if (current->run) {
        respond(current,"busy",NULL);
        return false;
    }
    Configuration config = {C100_TARGET, o.opt, C100_RUNTIME_ABI,
                            EFFECT_SUMMARY_VERSION, o.shared, o.host != NULL, o.llvm_lib != NULL};
    if (current->p && (!same_config(current->config,config) || current->rev == UINT_MAX)) {
        respond(current,"incompatible configuration, restart required",NULL);
        return false;
    }
    Snapshot next = {.rev=current->rev+1, .config=config, .ctx={.pool=current->ctx.pool}};
    next.ctx.watch=files;
    if (o.live_project) {
        /* Never keep a pointer into a prior attempt. The source, paths and
         * metadata have exactly the same lifetime as the candidate tree. */
        int status=project_entry(&next.ctx,inputs,&o,o.live_project,o.locked);
        if (status) {
            respond(current,status==1 ? "rejected" : "tool failure",&next.ctx);
            discard(&next);
            return false;
        }
        *request=o;
    }
    o.previous = current->p ? &current->ctx : NULL;
    o.cache = current->p;
    next.automatic=current->automatic;
    if ((current->automatic || o.entry) && o.required) {
        const char *checker=sibling(&next.ctx,"../tools/cert.c100");
        if (checker) watch_file(files,checker);
        for (unsigned i=0; i<o.required->count; ++i) {
            if (o.required->artifact[i]) continue;
            const char *maker=sibling(&next.ctx,"../tools/derive.c100");
            if (maker) watch_file(files,maker);
            break;
        }
    }
    next.ctx.baseline = current->ctx.modules;
    bool same_interface;
    next.p = compile_update(&next.ctx,&o,&same_interface);
    next.ctx.baseline = NULL;
    next.ctx.watch = NULL;
    if (next.p) init_slots(&next);
    const char *err = NULL;
    if (!next.p) err = next.ctx.failed ? "tool failure" : "rejected";
    else if (current->p && !publishable(current,&next,o.extend,same_interface))
        err = "incompatible interface, restart required";
    if (err) {
        respond(current,err,&next.ctx);
        discard(&next);
        return false;
    }
    *result=next;
    return true;
}

static const char *proof_error(int rc) {
    return rc==1 ? "certificate rejected" : "certificate tool failure";
}

static bool fresh(Snapshot *next, Options *o, const ProofInputs *inputs) {
    if (o->entry) return project_entry_current(&next->ctx,o);
    if (inputs && !proofs_current(inputs,o->required)) return false;
    return !inputs && !next->automatic ? numerical_current(&next->ctx) : sources_current(&next->ctx,o);
}

/* Both paths pass the proof gate before invoking any native tool. During
 * delayed commits, check inputs again after a potentially slow link. */
static int install(Snapshot *current,Snapshot next,Options o,const ProofInputs *inputs) {
    const char *err=NULL;
    next.checked=o.required;
    next.out=current->out;
    next.ticket=current->ticket;
    if (!fresh(&next,&o,inputs))
        err="stale inputs";
    if (!err && o.shared) {
        /* The patch image is private. The entry gate surrounds this whole
         * operation, including the link, before any slots become visible. */
        Options patch=o;
        patch.entry=NULL;
        patch.previous=current->p ? &current->ctx : NULL;
        next.image=patch_prepare(&next.ctx,next.p,patch,current->image);
        if (!next.image) err="native build failed";
        else if (!fresh(&next,&o,inputs))
            err="stale inputs";
    }
    if (err) {
        respond(current,err,&next.ctx);
        discard(&next);
        return 1;
    }
    drop_job(current);
    if (current->p) {
        for (unsigned i=1; i<=current->p->count; ++i)
            next.visible[i] |= current->visible[i];
    }
    /* The new table and image become reachable before retiring old code.
       No live request can span this publication boundary. */
    Snapshot retired = *current;
    patch_activate(next.image);
    *current = next;
    if (current->automatic) current->automatic->rejected=false;
    discard(&retired);
    respond(current,NULL,NULL);
    return 0;
}

static int publish(Snapshot *current,Options o,Watch *files) {
    Snapshot next;
    Context inputs={0};
    if (!candidate(current,&o,files,&next,&inputs)) return 1;
    ProofInputs *frozen=NULL;
    int rc=0;
    if (o.required) {
        unsigned checked;
        /* Even a synchronous file-backed replay can become stale while
         * native code is linked. Keep its inputs through install(), just
         * as for a prepared job or in-memory derivation. */
        if (o.entry) rc=project_freeze(&o,&frozen,&checked);
        else rc=freeze_proofs(&inputs,o.required,&frozen,&checked);
        if (!rc) rc=replay_frozen(&next.ctx,o.required,frozen,&checked);
        if (rc) {
            reply(current,proof_error(rc),&next.ctx,o.required->function[checked]);
            discard(&next);
        }
    }
    if (!rc) rc=install(current,next,o,frozen);
    context_free(&inputs);
    return rc;
}

static void worker(ProofJob *job,const RequiredProofs *set,pid_t parent) {
    /* Do not keep the listener or client connections alive. The worker
     * owns no output stream and cannot send a publication reply. */
#ifdef SYS_close_range
    if (syscall(SYS_close_range,3U,~0U,0U)) _exit(2);
#else
    _exit(2);
#endif
    if (prctl(PR_SET_PDEATHSIG,SIGKILL) || getppid()!=parent) _exit(2);
    close(STDIN_FILENO);
    close(STDOUT_FILENO);
    alarm(30);
    unsigned checked;
    int rc=replay_frozen(&job->next.ctx,set,job->frozen,&checked);
    if (!rc && checked==set->count) _exit(VERIFIED);
    if ((rc!=1 && rc!=2) || checked>=set->count) _exit(2);
    _exit((rc==1 ? INVALID : UNAVAILABLE)+checked);
}

static void prepare(Snapshot *s,Options *o) {
    if (!o->required) { respond(s,"no certificate requirements",NULL); return; }
    if (s->job) { respond(s,"proof job exists",NULL); return; }
    if (s->ticket==UINT_MAX) { respond(s,"ticket limit, restart required",NULL); return; }
    ProofJob *job=calloc(1,sizeof *job);
    if (!job) { respond(s,"proof worker unavailable",NULL); return; }
    /* Resolution changes --locked from a directory to a file and attaches
     * the candidate's source snapshot. Never retain either after discard. */
    job->options=*o;
    Watch *files=s->automatic ? s->automatic->files : NULL;
    if (!candidate(s,&job->options,files,&job->next,&job->inputs)) { free(job); return; }
    unsigned failed;
    int rc=job->options.entry ? project_freeze(&job->options,&job->frozen,&failed)
                              : freeze_proofs(&job->inputs,o->required,&job->frozen,&failed);
    if (!rc) {
        job->base=s->rev;
        job->failed=o->required->count;
        pid_t parent=getpid();
        job->worker=enable_collection() ? fork() : -1;
        if (!job->worker) worker(job,o->required,parent);
        if (job->worker>0) {
            completion=-1;
            watched=job->worker;
            collect_worker(0); /* also catch exit before registration */
            ++s->ticket;
            s->job=job;
            respond(s,NULL,NULL);
            return;
        }
        respond(s,"proof worker unavailable",NULL);
    } else reply(s,proof_error(rc),NULL,o->required->function[failed]);
    discard(&job->next);
    context_free(&job->inputs);
    free(job);
}

static void finish_job(Snapshot *s,Options *o,const char *arg,bool cancel) {
    char key[32];
    snprintf(key,sizeof key,"%u",s->ticket);
    ProofJob *job=s->job;
    if (!job || !arg || strcmp(key,arg)) { respond(s,"stale ticket",NULL); return; }
    if (cancel || s->rev!=job->base) {
        drop_job(s);
        respond(s,cancel ? NULL : "stale revision",NULL);
        return;
    }
    if (job->worker) { respond(s,"proof pending",NULL); return; }
    if (s->run) { respond(s,"busy",NULL); return; }
    if (job->result) {
        const char *err=proof_error(job->result);
        const char *name=job->failed<o->required->count ? o->required->function[job->failed] : NULL;
        drop_job(s);
        reply(s,err,NULL,name);
        return;
    }
    /* Transfer ownership of next to install. Tickets are never reused,
     * even after a failed installation or an explicit discard. */
    s->job=NULL;
    install(s,job->next,job->options,job->frozen);
    context_free(&job->inputs);
    free(job);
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
    return fn ? node_extra(fn)->codegen : NULL;
}

static void result(Snapshot *s, Type *t, Outcome out) {
    if (out.trap < 0) fputs(",\"error\":\"execution failed\"",s->out);
    else if (out.trap) fprintf(s->out,",\"trap\":\"T%04d\",\"start\":%zu,\"end\":%zu",
                              out.trap,(size_t)out.span.start,(size_t)out.span.end);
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
    if (!(f->decl->flags & F_ASYNC) || node_extra(f->decl)->params || t->kind != TY_INT || t->bits != 32) {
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
        result(s,s->root->decl->type->elem,patch_resolve(s->image,out));
        async_close(s->run);
        s->run = NULL;
        s->root = NULL;
    }
    fputs("}\n",s->out);
}

static void request(Snapshot *s, Options *o, char *line, uint64_t *state) {
    refresh(s->job);
    const char *ws = " \r\n\t";
    char *cmd = strtok(line,ws), *arg = strtok(NULL,ws);
    if (!cmd) { respond(s,"empty command",NULL); return; }
    bool stage=!strcmp(cmd,"prepare"), commit=!strcmp(cmd,"commit"), cancel=!strcmp(cmd,"discard");
    if ((!strcmp(cmd,"status") && arg) ||
        ((stage || commit || cancel || !strcmp(cmd,"reload") || !strcmp(cmd,"handle")) && strtok(NULL,ws))) {
        respond(s,"extra arguments",NULL);
        return;
    }
    if (!strcmp(cmd,"status")) { respond(s,NULL,NULL); return; }
    if (s->automatic && (stage || commit || cancel || !strcmp(cmd,"reload"))) {
        respond(s,"automatic publication enabled",NULL);
        return;
    }
    if (commit || cancel) { finish_job(s,o,arg,cancel); return; }
    if (stage || !strcmp(cmd,"reload")) {
        char rev[32];
        snprintf(rev,sizeof(rev),"%u",s->rev);
        if (!arg || strcmp(arg,rev)) respond(s,"stale revision",NULL);
        else if (stage) prepare(s,o);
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
    Node *param = node_extra(f->decl)->params;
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
    ArenaPool pool = {0};
    Snapshot current = {.out=stdout, .ctx={.pool=&pool}};
    uint64_t state = 0;
    int rc=publish(&current,*o,NULL);
    if (rc) {
        close_session(&current);
        return rc;
    }
    char *line = NULL;
    size_t cap = 0;
    while (!fflush(stdout) && getline(&line,&cap,stdin) >= 0) {
        if (!strcmp(line,"quit\n")) break;
        request(&current,o,line,&state);
    }
    free(line);
    close_session(&current);
    return ferror(stdin) || ferror(stdout) ? 2 : 0;
}

/* Recreate subscriptions with every candidate. A failed check retains the
 * previous generation while the failed source graph remains watchable.
 * Register before reads so an edit during compilation queues another pass. */
int watch(Options *o, const char *action) {
    ArenaPool pool = {0};
    Snapshot current = {.out=stdout, .ctx={.pool=&pool}};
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
    close_session(&current);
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
    if (s->automatic && !strcmp(line,"update")) {
        Automatic *a=s->automatic;
        if (a->rejected && !a->dirty && !s->job) fputs(a->reply,out);
        else respond(s,NULL,NULL);
    }
    else if (stop) respond(s,NULL,NULL);
    else request(s,session->options,line,&session->state);
    s->out = NULL;
    return !stop;
}

/* A file change supersedes staged work, even if the job just finished.
 * While an async root pins the table, defer reading the latest source until
 * it drains. Watch registration precedes reads, so a racing save queues
 * another attempt. Both source and proof bytes are checked again at commit. */
static bool advance(void *data, bool files, bool done) {
    Session *session=data;
    Snapshot *s=&session->active;
    Automatic *a=s->automatic;
    Options *o=session->options;
    if (done) {
        uint64_t count;
        ssize_t n;
        do n=read(wake_fd,&count,sizeof count); while (n<0 && errno==EINTR);
        if (n!=sizeof count) return false;
    }
    if (files) {
        int changed=watch_receive(a->files);
        if (changed<0) return false;
        if (changed) {
            drop_job(s);
            a->dirty=true;
        }
    }
    if (s->run) return true;
    refresh(s->job);
    if (!a->dirty && (!s->job || s->job->worker)) return true;
    FILE *out=fmemopen(a->reply,SESSION_REPLY+1,"w");
    if (!out) return false;
    s->out=out;
    bool ok=true;
    if (a->dirty) {
        a->dirty=false;
        a->rejected=true;
        if (a->attempt==UINT_MAX) ok=false;
        else {
            ++a->attempt;
            if (o->required) prepare(s,o);
            else publish(s,*o,a->files);
            if (watch_arm(a->files)<0) ok=false;
        }
    } else {
        char ticket[32];
        snprintf(ticket,sizeof ticket,"%u",s->ticket);
        finish_job(s,o,ticket,false);
    }
    s->out=NULL;
    long size=fflush(out) || ferror(out) ? -1 : ftell(out);
    if (fclose(out) || size<=0 || size>SESSION_REPLY || a->reply[size-1]!='\n') {
        /* A large diagnostic must not kill the session or hide rejection. */
        snprintf(a->reply,SESSION_REPLY+1,
                 "{\"schema\":1,\"revision\":%u,\"ok\":false,\"error\":\"update reply unavailable\","
                 "\"watch\":{\"attempt\":%u,\"state\":\"rejected\"}}\n",s->rev,a->attempt);
    }
    return ok;
}

int serve(Options *o, const char *name, bool automatic) {
    int fd = session_listen(name);
    if (fd<0) return 2;
    ArenaPool pool = {0};
    Session session = {.active={.out=stdout, .ctx={.pool=&pool}},.options=o};
    Automatic a={.attempt=1};
    SessionEvents events={.advance=advance,.completion=-1};
    int rc=2;
    if (automatic) {
        a.files=watch_open();
        a.reply=malloc(SESSION_REPLY+1);
        events.completion=eventfd(0,EFD_NONBLOCK|EFD_CLOEXEC);
        if (!a.files || !a.reply || events.completion<0) goto done;
        session.active.automatic=&a;
        wake_fd=events.completion;
    }
    rc=publish(&session.active,*o,a.files);
    if (!rc && automatic && (events.files=watch_arm(a.files))<0) rc=2;
    if (!rc) rc=fflush(stdout) ? 2 :
        session_loop(fd,remote_request,&session,automatic ? &events : NULL);
done:
    wake_fd=-1;
    close(fd);
    close_session(&session.active);
    if (events.completion>=0) close(events.completion);
    if (a.files) watch_close(a.files);
    free(a.reply);
    return rc;
}
