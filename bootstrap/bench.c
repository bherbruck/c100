#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include "patch.h"
#include <inttypes.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>

/* The installed C100 tool chooses the sequence of edits and computes
 * quantiles. Only the benchmark adapter sees clocks or compiler contexts.
 * The measured program always runs with an ordinary, empty service table. */
enum { COUNT=1, STEP, TIME, REPORT };
enum { LIMIT=256, PHASES=6 };
static const char *const phase_names[PHASES]={"parse","check","verify","lower","prepare","execute"};
typedef struct {
    Context ctx;
    Program *program;
    NativePatch *image;
} Snapshot;
typedef struct {
    Options options;
    const char *coordinator;
    struct stat tool_file;
    Source *source[2];
    Snapshot active;
    ArenaPool pool;
    char **call;
    int argc, status;
    unsigned warmup, samples, used, steps;
    unsigned cold[2], times[LIMIT], p50, p95;
    uint64_t phases[PHASES][LIMIT], cpu[LIMIT];
    uint64_t expected[2], checked, reused, ir, proofs;
    uint64_t emitted, compacted;
    unsigned full, images;
    bool reported;
} Bench;

static void discard(Snapshot *snapshot) {
    patch_discard(snapshot->image);
    context_free(&snapshot->ctx);
}

static int fail(Bench *b, const char *msg) {
    fprintf(stderr,"c100 bench: %s\n",msg);
    b->status=2;
    return 2;
}

static bool same_imports(Module *a, Module *b) {
    for (a=a->next,b=b->next; a && b; a=a->next,b=b->next) {
        Source *x=a->source, *y=b->source;
        if (strcmp(x->path,y->path) || x->length!=y->length ||
            memcmp(x->data,y->data,x->length)) return false;
    }
    return !a && !b;
}

/* Each timed async run owns a fresh scheduler. All suspended frames must
 * drain or unwind before the next trial may rebind retained native slots. */
static Outcome execute(Context *c, Node *fn, uint64_t *args, NativePatch *image) {
    const uint64_t fuel=UINT64_C(10000000);
    Function *f=node_extra(fn)->codegen;
    if (!(fn->flags & F_ASYNC))
        return image ? patch_call(image,f->id,args) : evaluate(c,fn,args+1,fuel);
    NativeEntry entry=patch_entry(image,f->id);
    if (image && !entry) return (Outcome){.trap=-1};
    AsyncRun *run=async_open(fn,fuel,entry);
    if (!run) return (Outcome){.trap=-1};
    Outcome out;
    uint64_t task,clock;
    unsigned slot;
    int done;
    do {
        done=async_step(run,&out,&task,&clock,&slot);
    } while (!done);
    async_close(run);
    if (done<0 && !out.trap) return (Outcome){.trap=-1};
    return patch_resolve(image,out);
}

static bool current(Bench *b, Context *c, const Options *o) {
    return project_file_current(b->coordinator,&b->tool_file) && project_entry_current(c,o);
}

static int64_t elapsed_ns(struct timespec start, struct timespec end) {
    return (end.tv_sec-start.tv_sec)*INT64_C(1000000000)+end.tv_nsec-start.tv_nsec;
}

static int trial(Bench *b, unsigned side, unsigned mode, Snapshot *next) {
    struct timespec begin,end,phase[PHASES+1],cpu_begin,cpu_end;
    if (mode==2 && clock_gettime(CLOCK_THREAD_CPUTIME_ID,&cpu_begin)) return fail(b,"CPU clock unavailable");
    if (clock_gettime(CLOCK_MONOTONIC,&begin)) return fail(b,"clock unavailable");
    Context *c=&next->ctx;
    Options o=b->options;
    if (mode==2) o.phase=&phase[1];
    Source *s=b->source[side];
    o.overlay=source_text(c,o.file,s->data,s->length);
    if (mode) {
        o.previous=&b->active.ctx;
        o.cache=b->active.program;
        c->baseline=o.previous->modules;
    }
    bool same_interface=false;
    if (o.overlay) next->program=o.entry ? compile_verified_update(c,&o,&same_interface)
                                         : compile_update(c,&o,&same_interface);
    c->baseline=NULL;
    if (!next->program) {
        fprintf(stderr,"c100 bench: %s input failed\n",side?"edited":"original");
        print_diagnostics(c,false);
        b->status=c->failed ? 2 : 1;
        return 2;
    }
    if (mode==2 && clock_gettime(CLOCK_MONOTONIC,&phase[4])) return fail(b,"clock unavailable");
    Node *fn=find_function(c,b->call[0]);
    if (!fn || node_extra(fn)->type_params || !node_extra(fn)->codegen ||
        (fn->type->elem->kind!=TY_BOOL && fn->type->elem->kind!=TY_INT))
        return fail(b,"expected integer or boolean function");
    if ((fn->flags & F_ASYNC) &&
        (node_extra(fn)->params || fn->type->elem->kind!=TY_INT || fn->type->elem->bits!=32))
        return fail(b,"expected async i32() or u32()");
    uint64_t args[257]={0};
    int n=0;
    for (Node *arg=node_extra(fn)->params; arg; arg=arg->next) {
        if (n==b->argc || !scalar(arg->type,b->call[n+1],&args[n+1]))
            return fail(b,"expected matching scalar arguments");
        n++;
    }
    if (n!=b->argc) return fail(b,"unexpected arguments");
    if (b->active.program) {
        Context *prior=&b->active.ctx;
        /* Native code uses the live ABI. Only editor benchmarks can
         * alternate helper insertion/removal and constant changes. */
        if (!same_imports(c->modules,prior->modules) ||
            !((mode ? same_interface : compatible(prior,c)) || (!o.shared && !o.entry &&
              (structural_edit(prior,c,EDIT_HELPERS) || structural_edit(c,prior,EDIT_HELPERS) ||
               structural_edit(prior,c,EDIT_CONSTANTS)))))
            return fail(b,"interface or imports changed");
    }
    if (o.entry && !current(b,c,&o)) return fail(b,"stale project inputs");
    if (o.shared) {
        /* The private patch owns its temporary output. Revalidate the
         * actual project before switching any active dispatch slots. */
        Options patch=o;
        patch.entry=NULL;
        next->image=patch_prepare(c,next->program,patch,mode ? b->active.image : NULL);
        if (!next->image) return fail(b,"native build failed");
        if (o.entry && !current(b,c,&o)) return fail(b,"stale project inputs");
        /* The benchmark owns both generations exclusively. A failed
         * comparison terminates the run and releases both generations. */
        patch_activate(next->image);
    }
    if (mode==2 && clock_gettime(CLOCK_MONOTONIC,&phase[5])) return fail(b,"clock unavailable");
    Outcome out=execute(c,fn,args,next->image);
    if (out.trap<0) return fail(b,"evaluation failed");
    if (out.trap) {
        fprintf(stderr,"T%04d at [%zu,%zu)\n",out.trap,(size_t)out.span.start,(size_t)out.span.end);
        b->status=101;
        return 2;
    }
    if (clock_gettime(CLOCK_MONOTONIC,&end)) return fail(b,"clock unavailable");
    if (mode==2 && clock_gettime(CLOCK_THREAD_CPUTIME_ID,&cpu_end)) return fail(b,"CPU clock unavailable");
    int64_t elapsed=elapsed_ns(begin,end);
    if (elapsed<0 || elapsed/1000>INT_MAX) return fail(b,"duration out of range");
    unsigned us=(unsigned)(elapsed/1000);
    if (!mode && o.shared) {
        /* Outside the timed interval, compare each independently built
         * cold program to the interpreter before trusting its answer. */
        Outcome reference=execute(c,fn,args,NULL);
        if (reference.trap || out.value!=reference.value)
            return fail(b,"native result differs from clean interpretation");
    }
    if (!mode) {
        b->expected[side]=out.value;
        b->cold[side]=us;
    } else if (out.value!=b->expected[side]) {
        return fail(b,"incremental result differs from clean evaluation");
    } else if (mode==2) {
        phase[0]=begin;
        phase[PHASES]=end;
        for (unsigned i=0;i<PHASES;i++) {
            int64_t duration=elapsed_ns(phase[i],phase[i+1]);
            if (duration<0) return fail(b,"non-monotonic phase clock");
            b->phases[i][b->used]=duration;
        }
        int64_t cpu=elapsed_ns(cpu_begin,cpu_end);
        if (cpu<0) return fail(b,"non-monotonic CPU clock");
        b->cpu[b->used]=cpu;
        b->times[b->used++]=us;
        b->checked+=c->semantic_checked;
        b->reused+=c->semantic_reused;
        b->ir+=next->program->reused;
        b->proofs+=c->proof_reused;
        if (next->image) {
            unsigned emitted=patch_emitted(next->image);
            b->emitted+=emitted;
            b->compacted+=patch_compacted(next->image);
            if (emitted && emitted==next->program->count) ++b->full;
            if (patch_images(next->image)>b->images) b->images=patch_images(next->image);
        }
    }
    return 0;
}

/* Reject a broken installed coordinator before presenting a distribution.
 * Checking a proposed rank only needs a count, including tied observations. */
static bool ranked(const Bench *b, unsigned value, unsigned rank) {
    unsigned below=0, equal=0;
    for (unsigned i=0; i<b->used; ++i) {
        if (b->times[i]<value) ++below;
        if (b->times[i]==value) ++equal;
    }
    return below<rank && rank<=below+equal;
}

static uint32_t service(void *data, unsigned op, const uint64_t *args) {
    Bench *b=data;
    unsigned i=(unsigned)args[0];
    if (b->status) return UINT32_MAX;
    if (b->reported) return fail(b,"unexpected request after report");
    if (op==COUNT && i<=1) return i ? b->warmup : b->samples;
    if (op==TIME && i<b->used) return b->times[i];
    unsigned mode=b->steps<2 ? 0 : b->steps<b->warmup+2 ? 1 : 2;
    if (op==STEP && i==1-b->steps%2 && args[1]==mode && b->used<b->samples) {
        Snapshot next={.ctx={.pool=&b->pool}};
        if (trial(b,i,(unsigned)args[1],&next)) {
            discard(&next);
            return 2;
        }
        discard(&b->active);
        b->active=next;
        ++b->steps;
        return 0;
    }
    if (op==REPORT && b->used==b->samples && i<=args[1] && args[1]<=INT_MAX &&
        ranked(b,i,(b->samples+1)/2) && ranked(b,(unsigned)args[1],(95*b->samples+99)/100)) {
        b->p50=i;
        b->p95=(unsigned)args[1];
        b->reported=true;
        return 0;
    }
    return fail(b,"invalid tool request");
}

static int report(Bench *b) {
    struct rusage usage;
    if (getrusage(RUSAGE_SELF,&usage)) return fail(b,"memory statistics unavailable");
    printf("{\"schema\":1,\"version\":\"" C100_VERSION "\",\"target\":\"" C100_TARGET
           "\",\"engine\":\"%s\",\"function\":",
           b->options.shared ? (b->options.llvm_lib ? "llvm" : "clang") : "interpreter");
    json_string(stdout,b->call[0]);
    if (b->options.entry) {
        printf(",\"project\":{\"entry\":\"main.c100\",\"locked\":%s,"
               "\"result_bits\":[\"%016" PRIx64 "\",\"%016" PRIx64 "\"],\"requirements\":[",
               b->options.locked ? "true" : "false",b->expected[0],b->expected[1]);
        const RequiredProofs *set=b->options.required;
        for (unsigned i=0; set && i<set->count; ++i) {
            printf("%s{\"function\":",i ? "," : "");
            json_string(stdout,set->function[i]);
            printf(",\"evidence\":\"%s\"",set->artifact[i] ? "supplied" : "derived");
            if (set->rule[i]) {
                fputs(",\"requiredRule\":",stdout);
                json_string(stdout,set->rule[i]);
            }
            putchar('}');
        }
        fputs("]}",stdout);
    }
    printf(",\"samples\":%u,\"warmup\":%u,\"cold_us\":[%u,%u],\"p50_us\":%u,\"p95_us\":%u,"
           "\"peak_rss_kib\":%ld,\"totals\":{\"semantic_checked\":%llu,\"semantic_reused\":%llu,"
           "\"ir_reused\":%llu,\"proof_reused\":%llu",
           b->used,b->warmup,b->cold[0],b->cold[1],b->p50,b->p95,usage.ru_maxrss,
           (unsigned long long)b->checked,(unsigned long long)b->reused,
           (unsigned long long)b->ir,(unsigned long long)b->proofs);
    if (b->options.required)
        printf(",\"certificate_replays\":%u",b->used*b->options.required->count);
    if (b->options.shared)
        printf(",\"native_emitted\":%llu,\"native_compacted\":%llu,\"native_full\":%u,\"peak_images\":%u",
               (unsigned long long)b->emitted,(unsigned long long)b->compacted,b->full,b->images);
    fputs("},\"times_us\":[",stdout);
    for (unsigned i=0; i<b->used; i++) printf("%s%u",i?",":"",b->times[i]);
    fputs("],\"thread_cpu_ns\":[",stdout);
    for (unsigned i=0;i<b->used;i++) printf("%s%" PRIu64,i?",":"",b->cpu[i]);
    fputs("],\"phases_ns\":{",stdout);
    for (unsigned j=0;j<PHASES;j++) {
        printf("%s\"%s\":[",j?",":"",phase_names[j]);
        for (unsigned i=0;i<b->used;i++) printf("%s%" PRIu64,i?",":"",b->phases[j][i]);
        putchar(']');
    }
    puts("}}");
    return (fflush(stdout) || ferror(stdout)) ? 2 : 0;
}

static bool number(const char *str,unsigned max,unsigned *out) {
    if (!*str) return false;
    unsigned n=0;
    for (; *str; str++) {
        if (*str<'0' || *str>'9') return false;
        n=n*10+(unsigned)(*str-'0');
        if (n>max) return false;
    }
    *out=n;
    return true;
}

int bench_tool(Context *ctx,int argc,char **argv) {
    static const ToolService api[]={
        [COUNT]={"io_count",1},[STEP]={"io_step",2},[TIME]={"io_time",1},
        [REPORT]={"io_report",2},{0}
    };
    Bench b={.samples=30,.warmup=3,.options={.opt="0",.timeout=-1}};
    const char *from=NULL,*to=NULL;
    bool samples=false,warm=false;
    if (argc<3) goto usage;
    RequiredProofs requirements={0};
    Context inputs={0};
    bool project=!strcmp(argv[2],"--project");
    if (project) {
        if (argc<4 || !*argv[3]) goto usage;
        b.options.live_project=argv[3];
        b.options.executable=true;
    } else b.options.file=argv[2];
    for (int i=project ? 4 : 3; i<argc; i++) {
        const char *key=argv[i];
        if (!strcmp(key,"--native") && !b.options.shared) {
            b.options.shared=true;
            continue;
        }
        if (++i==argc) goto usage;
        if (!strcmp(key,"--call")) {
            b.call=&argv[i];
            b.argc=argc-i-1;
            break;
        }
        if (project && (!strcmp(key,"--require-cert") || !strcmp(key,"--derive-cert"))) {
            bool derive=!strcmp(key,"--derive-cert");
            if (!derive && i+1>=argc) goto usage;
            const char *name=argv[i];
            const char *path=derive ? NULL : argv[++i];
            if (!add_requirement(ctx,&requirements,name,path)) goto usage;
            b.options.required=&requirements;
        } else if (!strcmp(key,"--replace") && !from && i+1<argc) {
            from=argv[i]; to=argv[++i];
        } else if (!strcmp(key,"--samples") && !samples) {
            if (!number(argv[i],LIMIT,&b.samples) || !b.samples) goto usage;
            samples=true;
        } else if (!strcmp(key,"--warmup") && !warm) {
            if (!number(argv[i],64,&b.warmup)) goto usage;
            warm=true;
        } else if (!strcmp(key,"--llvm-lib") && !b.options.llvm_lib && argv[i][0]=='/')
            b.options.llvm_lib=argv[i];
        else if (!project && !strcmp(key,"--root") && !b.options.root && *argv[i]) b.options.root=argv[i];
        else if (!strcmp(key,"--locked") && !b.options.locked && *argv[i]) b.options.locked=argv[i];
        else goto usage;
    }
    if (b.options.llvm_lib && !b.options.shared) goto usage;
    if (!b.call || b.argc>256 || !from || !*from || !strcmp(from,to)) goto usage;
    if (project) {
        for (int i=0; i<=b.argc; ++i) if (!strncmp(b.call[i],"--",2)) goto usage;
        b.coordinator=sibling(ctx,"../tools/bench.c100");
        if (!b.coordinator || lstat(b.coordinator,&b.tool_file) || !S_ISREG(b.tool_file.st_mode))
            return fail(&b,"missing or unsafe benchmark coordinator");
        int status=project_entry(ctx,&inputs,&b.options,argv[3],b.options.locked);
        if (status) { print_diagnostics(ctx,false); return status; }
    }
    Source *s=b.source[0]=project ? b.options.overlay : load_source(ctx,b.options.file);
    if (!s) { print_diagnostics(ctx,false); return ctx->failed ? 2 : 1; }
    const char *hit=strstr(s->data,from);
    if (!hit || strstr(hit+1,from)) return fail(&b,"expected exactly one replacement site");
    size_t prefix=(size_t)(hit-s->data),suffix=s->length-prefix-strlen(from);
    size_t len=prefix+strlen(to)+suffix;
    char *edited=arena_alloc(ctx,len+1);
    memcpy(edited,s->data,prefix);
    memcpy(edited+prefix,to,strlen(to));
    memcpy(edited+prefix+strlen(to),hit+strlen(from),suffix);
    Source alternate={.data=edited,.length=len};
    b.source[1]=&alternate;
    /* Pin the evidence, checker and optional constructor once. Reconstruct
     * and replay the claims during every cold, warm and measured update. */
    if (b.options.required) {
        ProofInputs *snapshot=NULL;
        unsigned failed=0;
        int status=project_freeze(&b.options,&snapshot,&failed);
        if (status) {
            fprintf(stderr,"c100 bench: E0700 required certificate %s for %s\n",
                    status==1 ? "rejected" : "tool failure",requirements.function[failed]);
            context_free(&inputs);
            return status;
        }
    }
    Context tool={0};
    ToolIO io={.invoke=service,.data=&b};
    int rc=run_tool(&tool,"../tools/bench.c100",api,&io);
    context_free(&tool);
    if (project && !rc && !b.status && b.reported && !current(&b,&b.active.ctx,&b.options))
        fail(&b,"stale project inputs");
    context_free(&inputs);
    b.active.ctx.pool=NULL;
    discard(&b.active);
    arena_pool_trim(&b.pool,0);
    if (b.status) return b.status;
    return rc || !b.reported ? 2 : report(&b);
usage:
    if (argc>2 && !strcmp(argv[2],"--project"))
        return fail(&b,"expected --project DIR --replace FROM TO [--locked LOCKDIR] "
                    "[--require-cert FUNCTION[@RULE] ARTIFACT | --derive-cert FUNCTION[@RULE]]... "
                    "[--native [--llvm-lib ABS_PATH]] [--samples N] [--warmup N] --call FUNCTION [ARGS...]");
    return fail(&b,"expected FILE --replace FROM TO [--native [--llvm-lib ABS_PATH]] [--samples N] [--warmup N] [--root DIR] [--locked PATH] --call FUNCTION [ARGS...]");
}
