#define _GNU_SOURCE
#include "tool.h"
#include "proof.h"
#include "engine.h"
#include "sema.h"
#include "../runtime/runtime.h"
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <time.h>

/* Fuzzing and replay execute checked IR, with no native or foreign calls.
 * Keep the work and storage independently bounded for each invocation. */
enum { MAX_ARGS = 32, MAX_CASES = 1000000, MAX_FUEL = 100000000,
       MAX_BYTES = 65536, CORPUS = 64 };
typedef struct { uint64_t v[MAX_ARGS]; } Input;
typedef struct {
    Context *c;
    Node *fn;
    Type *types[MAX_ARGS];
    unsigned count;
    uint64_t seed, fuel;
    Input input;
    Outcome out;
} Witness;

static int error(const char *msg) {
    fprintf(stderr, "c100: %s\n", msg);
    return 2;
}
static uint64_t mask(Type *t) { return UINT64_MAX >> (64 - t->bits); }
static bool fuzz_scalar(Type *t) { return t->kind == TY_BOOL || t->kind == TY_INT; }

static bool target(Witness *w, Node *fn) {
    if (!fn || fn->kind != N_FUNC || node_extra(fn)->type_params || node_extra(fn)->generic_origin || !node_extra(fn)->codegen ||
        !(fn->flags & F_PURE) || (fn->flags & F_ASYNC) || fn->effects ||
        (!fuzz_scalar(fn->type->elem) && fn->type->elem->kind != TY_VOID))
        return false;
    w->fn = fn;
    for (Node *p = node_extra(fn)->params; p; p = p->next) {
        if (!fuzz_scalar(p->type) || w->count == MAX_ARGS) return false;
        w->types[w->count++] = p->type;
    }
    return true;
}
static uint64_t random_word(uint64_t *state) {
    /* SplitMix64, including its specified unsigned wraparound. */
    uint64_t x = (*state += UINT64_C(0x9e3779b97f4a7c15));
    x = (x ^ (x >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)) * UINT64_C(0x94d049bb133111eb);
    return x ^ (x >> 31);
}
static Outcome run(Witness *w, Input in) {
    return evaluate(w->c, w->fn, in.v, w->fuel);
}
static bool rejected(Witness *w, Outcome out) {
    /* A failed requirement inside the target is a bug in the caller.
     * Only a rejection at the target's own entry filters a sample. */
    if (out.trap != REQUIRE || out.depth != 1) return false;
    for (Node *q = node_extra(w->fn)->clauses; q; q = q->next)
        if (q->kind == N_REQUIRES && q->span.source == out.span.source &&
            q->span.start == out.span.start && q->span.end == out.span.end)
            return true;
    return false;
}
static bool matches(Outcome a, Outcome b) {
    return a.trap == b.trap && a.span.start == b.span.start && a.span.end == b.span.end &&
           a.span.source == b.span.source;
}
/* Only the installed coordinator can access these services. Every target
 * invocation uses a fresh evaluate() without the coordinator's ToolIO. */
enum { CONFIG=1, WIDTH, EDGE, BATCH, REDUCE };
static const ToolService api[] = {
    {NULL,0}, {"io_config",1}, {"io_width",1}, {"io_edge",5},
    {"io_batch",3}, {"io_reduce",2}, {NULL,0}
};
typedef struct {
    Witness *w;
    Input pool[CORPUS], edges, prior;
    uint64_t state, coverage;
    unsigned runs, used, accepted, rejected, reductions, ready, probes;
    bool seeded, failed;
} Campaign;

static uint32_t attempt(Campaign *c, uint64_t mode) {
    Witness *w=c->w;
    unsigned trial=c->accepted+c->rejected;
    if (trial>=c->runs || w->out.trap) return UINT32_MAX;
    if (mode==0 && !trial && c->seeded) w->input=c->prior;
    else if (mode==1 && c->ready==w->count) w->input=c->edges;
    else if (mode==2 && c->used && w->count) {
        w->input=c->pool[random_word(&c->state)%c->used];
        unsigned i=(unsigned)(random_word(&c->state)%w->count);
        w->input.v[i] ^= UINT64_C(1) << (random_word(&c->state)%w->types[i]->bits);
    } else if (mode==3) {
        for (unsigned i=0; i<w->count; ++i)
            w->input.v[i]=random_word(&c->state)&mask(w->types[i]);
    } else return UINT32_MAX;
    c->ready=0;
    w->out=run(w,w->input);
    if (w->out.trap<0) return UINT32_MAX;
    if (rejected(w,w->out)) {
        ++c->rejected;
        w->out.trap=0;
        return 1;
    }
    ++c->accepted;
    if (w->out.trap) return 2;
    if ((w->out.coverage & ~c->coverage) && c->used<CORPUS)
        c->pool[c->used++]=w->input;
    c->coverage |= w->out.coverage;
    return 0;
}

static uint32_t reduce_bit(Campaign *c, unsigned i, unsigned bit) {
    Witness *w=c->w;
    uint64_t value=w->input.v[i], m=mask(w->types[i]);
    bool negative=w->types[i]->is_signed && value>m/2;
    uint64_t mag=negative ? (-value & m) : value;
    uint64_t smaller=mag & ~(UINT64_C(1)<<bit);
    if (smaller==mag) return 0;
    Input in=w->input;
    in.v[i]=negative ? (-smaller & m) : smaller;
    Outcome out=run(w,in);
    if (out.trap<0) return UINT32_MAX;
    if (!rejected(w,out) && matches(out,w->out)) {
        ++c->reductions;
        w->input=in;
        w->out=out;
    }
    return 0;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Campaign *c=data;
    Witness *w=c->w;
    uint64_t i=args[0];
    if (c->failed) return UINT32_MAX;
    if (id==CONFIG && i<5) {
        unsigned values[]={c->runs,w->count,c->seeded,c->used,w->out.trap>0};
        return values[i];
    }
    if (id==WIDTH && i<w->count) {
        Type *t=w->types[i];
        return t->is_signed ? 0u-t->bits : t->bits;
    }
    if (id==EDGE && i<w->count && i==c->ready && !w->out.trap) {
        uint64_t word=0;
        for (unsigned j=1; j<=4; ++j) {
            if (args[j]>UINT16_MAX) { c->failed=true; return UINT32_MAX; }
            word |= args[j] << (16*(j-1));
        }
        if (word<=mask(w->types[i])) {
            c->edges.v[c->ready++]=word;
            return 0;
        }
    }
    uint32_t status=UINT32_MAX;
    if (id==BATCH && args[2] && args[2]<=256) {
        unsigned used=c->used;
        for (unsigned j=0; j<args[2]; ++j) {
            uint32_t result=attempt(c,args[j%2]);
            if (result==UINT32_MAX) { c->failed=true; return UINT32_MAX; }
            if (result==2 || c->used!=used) return j+1;
        }
        return (uint32_t)args[2];
    }
    if (id==REDUCE && i<w->count && args[1]<w->types[i]->bits && w->out.trap>0 &&
        c->probes++<MAX_ARGS*64)
        status=reduce_bit(c,(unsigned)i,(unsigned)args[1]);
    if (status==UINT32_MAX) c->failed=true;
    return status;
}

/* The operation stream affects the fuel, coverage and path recorded below.
 * Refuse to replay a witness using a different VM layout or host target. */
#define WITNESS_PROFILE "\"target\":\"" C100_TARGET "\",\"vm\":\"c100-ir64-v%d\","

static void write_witness(FILE *f, const Witness *w) {
    fprintf(f, "{\"schema\":1,\"revision\":\"r%016" PRIx64 "\"," WITNESS_PROFILE
            "\"module\":\"%s\",\"function\":\"%s\",\"seed\":%" PRIu64 ",\"fuel\":%" PRIu64
            ",\"memory\":134217728,\"args\":[",
            w->c->revision, C100_RUNTIME_ABI, node_module(w->fn)->name, w->fn->name, w->seed, w->fuel);
    for (unsigned i = 0; i < w->count; i++) {
        Type *t = w->types[i];
        uint64_t x = w->input.v[i];
        if (i) fputc(',', f);
        if (t->kind == TY_BOOL) fputs(x ? "true" : "false", f);
        else if (t->is_signed && x > mask(t) / 2) fprintf(f, "-%" PRIu64, -x & mask(t));
        else fprintf(f, "%" PRIu64, x);
    }
    Module *where = w->c->modules;
    while (where && where->source != w->out.span.source) where = where->next;
    fprintf(f, "],\"trap\":\"T%04d\",\"origin\":\"%s\",\"start\":%zu,\"end\":%zu,"
            "\"coverage\":%" PRIu64 ",\"path\":%" PRIu64 "}", w->out.trap, where ? where->name : "",
            (size_t)w->out.span.start, (size_t)w->out.span.end, w->out.coverage, w->out.path);
}

static bool save(const char *file, const Witness *w) {
    /* Refuse to overwrite source files or previously saved evidence. */
    int fd = open(file, O_CREAT | O_WRONLY | O_EXCL, 0600);
    if (fd < 0) return false;
    FILE *f = fdopen(fd, "w");
    if (!f) { close(fd); unlink(file); return false; }
    write_witness(f, w);
    fputc('\n', f);
    long length = ftell(f);
    bool ok = !ferror(f) && length > 0 && length < MAX_BYTES;
    if (fclose(f) != 0 || !ok) { unlink(file); return false; }
    return true;
}

static bool decimal(const char **cursor, uint64_t *value) {
    if (**cursor < '0' || **cursor > '9') return false;
    char *end;
    errno = 0;
    uintmax_t n = strtoumax(*cursor, &end, 10);
    if (errno || n > UINT64_MAX) return false;
    *cursor = end;
    *value = (uint64_t)n;
    return true;
}

struct FuzzPlan {
    const char *function, *input, *output;
    struct stat prior;
    uint64_t seed, fuel, runs;
    RequiredProofs required;
};

/* Parse once, before the entry planner captures the destination and the
 * compiler applies proof gates. Project arguments cannot select another
 * root or override a preceding run, replay or evidence option. */
FuzzPlan *fuzz_plan(Context *ctx, Options *o, bool replay, int argc, char **argv) {
    FuzzPlan *p=arena_alloc(ctx,sizeof *p);
    bool project=o->live_project!=NULL;
    if (argc<1 || (project && (!*argv[0] || !strncmp(argv[0],"--",2)))) goto invalid;
    if (replay) p->input=argv[0];
    else p->function=argv[0];
    p->seed=1;
    p->fuel=100000;
    p->runs=1000;
    bool json=false, seed=false, fuel=false, runs=false;
    for (int i=1; i<argc; ++i) {
        const char *arg=argv[i];
        if (!strcmp(arg,"--json") && (!json || (!project && !replay))) { json=true; continue; }
        if (++i==argc) goto invalid;
        const char *s=argv[i];
        if (project && (!*s || !strncmp(s,"--",2))) goto invalid;
        if (project && !strcmp(arg,"--locked") && !o->locked) o->locked=s;
        else if (project && !strcmp(arg,"--require-cert")) {
            if (++i==argc || !add_requirement(ctx,&p->required,s,argv[i])) goto invalid;
            o->required=&p->required;
        } else if (replay) goto invalid;
        else if (!strcmp(arg,"--save") && (!project || !p->output)) p->output=s;
        else if (!strcmp(arg,"--from") && (!project || !p->input)) p->input=s;
        else {
            uint64_t value;
            if (!decimal(&s,&value) || *s) goto invalid;
            if (!strcmp(arg,"--seed") && (!project || !seed)) { p->seed=value; seed=true; }
            else if (!strcmp(arg,"--fuel") && (!project || !fuel)) { p->fuel=value; fuel=true; }
            else if (!strcmp(arg,"--runs") && (!project || !runs)) { p->runs=value; runs=true; }
            else goto invalid;
        }
    }
    if (!p->runs || p->runs>MAX_CASES || !p->fuel || p->fuel>MAX_FUEL) {
        error("runs or fuel outside supported range");
        return NULL;
    }
    if (project && p->input && (lstat(p->input,&p->prior) || !S_ISREG(p->prior.st_mode) ||
                               p->prior.st_size<=0 || p->prior.st_size>=MAX_BYTES)) {
        error("expected a bounded regular input witness");
        return NULL;
    }
    if (project && p->output) {
        struct stat st;
        if (!lstat(p->output,&st) || errno!=ENOENT) {
            error("expected a new witness file");
            return NULL;
        }
        o->output=p->output;
    }
    return p;
invalid:
    error("invalid fuzz or replay arguments");
    return NULL;
}

static bool current(Context *ctx, const Options *o, const FuzzPlan *p, Module *tools) {
    for (Module *m=tools; m; m=m->next) {
        if (!source_current(m->source)) {
            error("fuzz coordinator or library changed");
            return false;
        }
    }
    if (!o->entry) return true;
    if (!project_entry_current(ctx,o)) return false;
    if (!p->input || project_file_current(p->input,&p->prior)) return true;
    error("input witness changed");
    return false;
}

/* Keep the complete JSON invisible until the last freshness check. An
 * anonymous inode cannot be swapped under the writer. linkat never
 * replaces another process's result, even in a publication race. */
static bool publish(const Options *o, const FuzzPlan *p, const Witness *w, Module *tools) {
    const char *leaf;
    int dir=project_new_parent(o,&leaf);
    if (dir<0) return false;
    int fd=openat(dir,".",O_TMPFILE|O_WRONLY|O_CLOEXEC,0600);
    FILE *f=fd<0 ? NULL : fdopen(fd,"w");
    bool ok=false;
    if (f) {
        write_witness(f,w);
        fputc('\n',f);
        long length=ftell(f);
        char path[64];
        snprintf(path,sizeof path,"/proc/self/fd/%d",fd);
        ok=length>0 && length<MAX_BYTES && !fflush(f) && !ferror(f) && !fsync(fd) &&
           current(w->c,o,p,tools) && !linkat(AT_FDCWD,path,dir,leaf,AT_SYMLINK_FOLLOW);
        if (fclose(f)) ok=false;
    } else if (fd>=0) close(fd);
    return !close(dir) && ok;
}

/* The witness is a canonical JSON record. Accept only this version and
 * exact layout. Validate every number against the checked signature. */
static bool take(const char **cursor, const char *token) {
    size_t n = strlen(token);
    if (strncmp(*cursor, token, n)) return false;
    *cursor += n;
    return true;
}
static bool json_integer(const char **cursor, uint64_t *value) {
    const char *start = *cursor;
    return decimal(cursor, value) && (*start != '0' || *cursor == start+1);
}
static bool read_witness(const Options *o, const FuzzPlan *p, Witness *w) {
    int fd=open(p->input,O_RDONLY|O_CLOEXEC|(o->entry ? O_NONBLOCK|O_NOFOLLOW : 0));
    if (fd<0) return false;
    if (o->entry) {
        struct stat st;
        if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_dev!=p->prior.st_dev ||
            st.st_ino!=p->prior.st_ino || !project_file_current(p->input,&p->prior)) {
            close(fd);
            return false;
        }
    }
    FILE *f=fdopen(fd,"rb");
    if (!f) { close(fd); return false; }
    char *buf = arena_alloc(w->c, MAX_BYTES + 1);
    size_t length = fread(buf, 1, MAX_BYTES, f);
    bool io = !ferror(f);
    if (fclose(f) || !io || length == MAX_BYTES || memchr(buf, 0, length)) return false;
    if (o->entry && ((off_t)length!=p->prior.st_size || !project_file_current(p->input,&p->prior))) return false;
    buf[length] = 0;
    char prefix[160];
    snprintf(prefix, sizeof prefix, "{\"schema\":1,\"revision\":\"r%016" PRIx64
             "\"," WITNESS_PROFILE "\"module\":\"", w->c->revision, C100_RUNTIME_ABI);
    const char *s = buf;
    if (!take(&s, prefix) || !take(&s, w->c->modules->name) ||
        !take(&s, "\",\"function\":\"")) return false;
    for (Node *fn = w->c->modules->decls; fn; fn = fn->next) {
        const char *next = s;
        if (take(&next, fn->name) && take(&next, "\",\"seed\":")) {
            if (!target(w, fn)) return false;
            s = next;
            break;
        }
    }
    if (!w->fn || !json_integer(&s, &w->seed) || !take(&s, ",\"fuel\":") ||
        !json_integer(&s, &w->fuel) || !w->fuel || w->fuel > MAX_FUEL ||
        !take(&s, ",\"memory\":134217728,\"args\":[")) return false;
    for (unsigned i = 0; i < w->count; i++) {
        Type *t = w->types[i];
        uint64_t n;
        if (i && !take(&s, ",")) return false;
        if (t->kind == TY_BOOL) {
            if (take(&s, "true")) n = 1;
            else if (take(&s, "false")) n = 0;
            else return false;
        } else {
            bool negative = take(&s, "-");
            if ((negative && !t->is_signed) || !json_integer(&s, &n) ||
                n > (t->is_signed ? mask(t) / 2 + negative : mask(t))) return false;
            if (negative && !n) return false;
            if (negative) n = -n & mask(t);
        }
        w->input.v[i] = n;
    }
    uint64_t trap, start, end;
    if (!take(&s, "],\"trap\":\"T")) return false;
    const char *digits = s;
    if (!decimal(&s, &trap) || s-digits != 4 || !trap || trap > STACK ||
        !take(&s, "\",\"origin\":\"")) return false;
    for (Module *m = w->c->modules; m; m = m->next) {
        const char *next = s;
        if (take(&next, m->name) && take(&next, "\",\"start\":")) {
            w->out.span.source = m->source;
            s = next;
            break;
        }
    }
    if (!w->out.span.source || !json_integer(&s, &start) || !take(&s, ",\"end\":") ||
        !json_integer(&s, &end) || start > end || end > w->out.span.source->length ||
        !take(&s, ",\"coverage\":") || !json_integer(&s, &w->out.coverage) ||
        !take(&s, ",\"path\":") || !json_integer(&s, &w->out.path) || !take(&s, "}")) return false;
    w->out.trap = (int)trap;
    w->out.span.start = (size_t)start;
    w->out.span.end = (size_t)end;
    return !*s || !strcmp(s, "\n");
}
static void envelope(Witness *w, bool ok) {
    printf("{\"schema\":1,\"revision\":\"r%016" PRIx64 "\",\"ok\":%s,\"diagnostics\":[],",
           w->c->revision, ok ? "true" : "false");
}

static int execute(Context *ctx, const Options *o, const FuzzPlan *p, Context *tool) {
    Witness w = {.c = ctx, .seed = p->seed, .fuel = p->fuel};
    if (!p->function) {
        if (!read_witness(o,p,&w)) return error("invalid witness or source revision mismatch");
        Outcome actual = run(&w, w.input);
        if (actual.trap < 0) return error("interpreter failure");
        bool ok = matches(actual, w.out) && actual.coverage == w.out.coverage &&
                  actual.path == w.out.path && !rejected(&w, actual);
        if (!current(ctx,o,p,NULL)) return 2;
        envelope(&w, ok);
        printf("\"reproduced\":%s,\"witness\":", ok ? "true" : "false");
        write_witness(stdout, &w);
        puts("}");
        return fflush(stdout) || ferror(stdout) ? 2 : ok ? 0 : 1;
    }
    Node *fn=find_function(ctx,p->function);
    if (!target(&w, fn)) return error("expected a #pure target with up to 32 integer or bool arguments");

    Campaign c={.w=&w,.runs=(unsigned)p->runs,.state=w.seed,.seeded=p->input!=NULL};
    ToolIO io={.data=&c,.invoke=service};
    Program *program=load_tool(tool,"../tools/fuzz.c100",api,&io);
    if (!program) return 2;
    if (p->input) {
        Witness previous={.c=ctx};
        if (!read_witness(o,p,&previous) || previous.fn!=fn)
            return error("invalid prior witness for this target and revision");
        c.prior=previous.input;
    }
    Outcome result=evaluate_tool(tool,program->entry->decl,NULL,UINT64_C(4000000000),&io);
    if (result.trap || result.value || c.failed || c.ready ||
        (!w.out.trap && c.accepted+c.rejected!=c.runs))
        return error("incomplete fuzz campaign or interpreter failure");
    if (w.out.trap && p->output) {
        if (o->entry) {
            if (!publish(o,p,&w,tool->modules)) return error("cannot create new witness file");
        } else if (!current(ctx,o,p,tool->modules) || !save(p->output,&w))
            return error("cannot create new witness file");
    } else if (!current(ctx,o,p,tool->modules)) return 2;
    bool ok = c.accepted && !w.out.trap;
    envelope(&w, ok);
    const char *status = !c.accepted ? "vacuous" : ok ? "passed" :
                         (w.out.trap == FUEL || w.out.trap == STACK) ? "limit" : "trap";
    printf("\"status\":\"%s\",", status);
    printf("\"accepted\":%u,\"rejected\":%u,\"vacuous\":%s,\"coverage\":%" PRIu64
           ",\"reductions\":%u,\"witness\":",
           c.accepted, c.rejected, c.accepted ? "false" : "true", c.coverage, c.reductions);
    if (w.out.trap) write_witness(stdout, &w);
    else fputs("null", stdout);
    puts("}");
    return fflush(stdout) || ferror(stdout) ? 2 : ok ? 0 : 1;
}

int fuzz_command(Context *ctx, const Options *o, const FuzzPlan *p) {
    Context tool={0};
    int status=execute(ctx,o,p,&tool);
    context_free(&tool);
    return status;
}

/* A separate finite-domain backend. Every scalar bit pattern is visited
 * exactly once. A partial run (even 65,535 of 65,536 cases) is unknown.
 * This trusts the checked IR interpreter, not the native code generator. */
int exhaustive(Context *ctx, Node *fn, bool strict, long timeout_ms, bool json) {
    Witness w = {.c = ctx, .fuel = 100000};
    if (!target(&w, fn)) return error("expected a #pure function with integer or bool arguments");
    unsigned bits = 0;
    for (unsigned i = 0; i < w.count; ++i) bits += w.types[i]->bits;
    if (bits > 16) return error("finite-domain verification supports at most 16 input bits");
    unsigned total = 1u << bits, accepted = 0, filtered = 0;
    bool timeout = false, limited = false, failed = false;
    clock_t start = clock();
    if (timeout_ms < 0) timeout_ms = 5000;
    for (unsigned index = 0; index < total; ++index) {
        clock_t now = clock();
        if (now == (clock_t)-1 || now < start ||
            (double)(now - start) * 1000.0 / CLOCKS_PER_SEC >= (double)timeout_ms) {
            timeout = true;
            break;
        }
        unsigned remaining = index;
        for (unsigned i = 0; i < w.count; ++i) {
            w.input.v[i] = remaining & mask(w.types[i]);
            remaining >>= w.types[i]->bits;
        }
        w.out = run(&w, w.input);
        if (w.out.trap < 0) return error("interpreter failure in finite-domain verification");
        if (rejected(&w, w.out)) { ++filtered; continue; }
        ++accepted;
        if (w.out.trap) {
            limited = w.out.trap == FUEL || w.out.trap == STACK || w.out.trap == ALLOCATION;
            failed = !limited;
            break;
        }
    }
    bool complete = accepted + filtered == total && !timeout && !limited && !failed;
    bool proved = complete && accepted;
    const char *status = proved ? "proved" : failed ? "refuted" : complete ? "infeasible" : "unknown";
    if (strict && !proved) {
        if (failed) diagnose(ctx, w.out.span, "E0701", "Counterexample traps with T%04d", w.out.trap);
        else diagnose(ctx, fn->span, "E0700", "Finite-domain verification %s", status);
    }
    if (json) {
        printf("{\"schema\":1,\"revision\":\"r%016" PRIx64 "\",\"ok\":%s,\"diagnostics\":",
               ctx->revision, ctx->errors ? "false" : "true");
        write_diagnostics(ctx, stdout);
        printf(",\"backend\":\"exhaustive\",\"function\":\"%s\",\"domain\":%u,\"status\":\"%s\","
               "\"accepted\":%u,\"rejected\":%u,\"timeout\":%s,\"limit\":%s,\"termination\":\"%s\","
               "\"witness\":", fn->name, total, status, accepted, filtered, timeout ? "true" : "false",
               limited ? "true" : "false", proved ? "proved" : failed ? "refuted" : "unknown");
        if (failed || limited) write_witness(stdout, &w);
        else fputs("null", stdout);
        puts("}");
    } else {
        printf("%s %s over %u inputs (%u tried, %u rejected)%s\n", fn->name, status, total,
               accepted, filtered, timeout ? " (timeout)" : "");
        if (failed || limited) { write_witness(stdout, &w); puts(""); }
        print_diagnostics(ctx, false);
    }
    return ctx->failed || ferror(stdout) ? 2 : ctx->errors ? 1 : 0;
}
