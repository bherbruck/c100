#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { CONFIG=1, RUN, FIELD, KEEP, SCAN, KEY, VALUE, REPORT };
enum { MAX_BYTES=2000000, MAX_STEPS=10000, MAX_RUNS=1000 };
enum { FUNCTION=1, INPUT, BUDGET, SEED, SCHEDULE };
static const char *const names[] = {
    NULL,"function","input","budget","seed","schedule","schema","executor",
    "revision","target","abi","fuel","status","steps","clock","trap",
    "start","end","value","task","slot","choice","nextReady","read","cancel","event"
};
enum { KEYS=sizeof names/sizeof *names };

typedef struct {
    char *data;
    size_t size;
    uint64_t seed;
    unsigned steps, state, trap, start, end;
} Trace;
typedef struct { unsigned start, end; } Range;
typedef struct {
    Context *ctx;
    ToolIO *io;
    Options options;
    const char *function, *save, *replay, *hex;
    Program input;
    Context target;
    Program *program;
    uint64_t seed;
    unsigned steps, runs, attempts, reported, reductions;
    bool shrink, actual, scanning, mismatch;
    Trace kept, trial, witness;
    Range (*entries)[KEYS];
    unsigned records, pending;
} Explore;

/* Preserve the original command's decimal signs, padding and digit separators.
 * For replay, std.json has already enforced the narrower JSON grammar. */
static bool decimal(const char *s, uint64_t *out) {
    while (isspace((unsigned char)*s)) ++s;
    bool negative = *s=='-';
    if (negative || *s=='+') ++s;
    if (*s<'0' || *s>'9') return false;
    uint64_t n = 0;
    while ('0'<=*s && *s<='9') {
        unsigned d = (unsigned)(*s++-'0');
        if (n>(UINT64_MAX-d)/10) return false;
        n = n*10+d;
        if (*s=='_' && '0'<=s[1] && s[1]<='9') ++s;
    }
    while (isspace((unsigned char)*s)) ++s;
    if (*s || (negative && n)) return false;
    *out = n;
    return true;
}

static bool arguments(Explore *e, int argc, char **argv) {
    e->steps = MAX_STEPS;
    e->runs = 1;
    e->options.timeout = -1;
    bool configured = false, positional = false;
    for (int i=2; i<argc; ++i) {
        char *arg = argv[i];
        if (!positional && !strcmp(arg,"--")) { positional=true; continue; }
        if (positional || *arg!='-') {
            if (!e->options.file) e->options.file=arg;
            else if (!e->function) e->function=arg;
            else return false;
            continue;
        }
        if (!strcmp(arg,"--shrink")) { e->shrink=true; continue; }
        size_t n = strcspn(arg,"=");
        char *value = arg[n] ? arg+n+1 : ++i<argc ? argv[i] : NULL;
        if (!value || (!arg[n] && !strncmp(value,"--",2))) return false;
#define ARG(name) (n==sizeof(name)-1 && !memcmp(arg,name,n))
        if (ARG("--root")) e->options.root=value;
        else if (ARG("--locked") && !e->options.locked && *value) e->options.locked=value;
        else if (ARG("--save")) e->save=value;
        else if (ARG("--replay")) e->replay=value;
        else {
            configured = true;
            if (ARG("--input-hex")) e->hex=value;
            else {
                uint64_t x;
                if (!decimal(value,&x)) return false;
                if (ARG("--seed")) e->seed=x;
                else if (ARG("--runs") && x && x<=MAX_RUNS) e->runs=(unsigned)x;
                else if (ARG("--steps") && x && x<=MAX_STEPS) e->steps=(unsigned)x;
                else return false;
            }
        }
#undef ARG
    }
    if (e->save && e->options.locked && same_file(e->save,e->options.locked)) return false;
    return e->options.file && e->function &&
           (!e->replay || (!e->save && !e->shrink && !configured));
}

static bool read_witness(Explore *e) {
    int fd = open(e->replay,O_RDONLY|O_CLOEXEC|O_NONBLOCK);
    if (fd<0) return false;
    struct stat st;
    bool ok = !fstat(fd,&st) && S_ISREG(st.st_mode) && st.st_size>0 && st.st_size<=MAX_BYTES;
    if (ok) {
        Trace *w = &e->witness;
        w->size = (size_t)st.st_size;
        w->data = arena_alloc(e->ctx,w->size+1);
        size_t used = 0;
        while (used<=w->size) {
            ssize_t n = read(fd,w->data+used,w->size+1-used);
            if (!n) break;
            if (n<0) {
                if (errno==EINTR) continue;
                ok = false;
                break;
            }
            used += (size_t)n;
        }
        ok = ok && used==w->size;
        if (ok && used>=3 && !memcmp(w->data,"\xef\xbb\xbf",3)) {
            w->data += 3;
            w->size -= 3;
        }
    }
    if (close(fd)) ok = false;
    if (ok) e->entries = arena_alloc(e->ctx,(MAX_STEPS+1)*sizeof *e->entries);
    return ok;
}

static bool publish(Explore *e) {
    Trace *t = &e->kept;
    if (e->save) {
        FILE *f = fopen(e->save,"wbx");
        if (!f) { perror("c100 schedule: save"); return false; }
        bool ok = fwrite(t->data,1,t->size,f)==t->size;
        if (fclose(f) || !ok) {
            unlink(e->save);
            return false;
        }
    }
    if (e->replay) printf("{\"reproduced\": %s, \"trace\": ",e->mismatch ? "false" : "true");
    else printf("{\"runs\": %u, \"reductions\": %u, \"trace\": ",e->reported,e->reductions);
    /* Saved traces stay compact. Match the original CLI's outer JSON spacing. */
    bool string = false;
    for (size_t i=0; i+1<t->size; ++i) {
        char c = t->data[i];
        putchar(c);
        if (c=='"') string = !string;
        if (!string && (c==',' || c==':')) putchar(' ');
    }
    puts("}");
    return !fflush(stdout) && !ferror(stdout);
}

/* Pin one checked snapshot for the whole command, including shrinking.
 * trace_entry opens an independent executor without tool services each time. */
static int prepare(Explore *e) {
    Context *target = &e->target;
    Program *p = compile(target,&e->options,NULL);
    if (!p) {
        print_diagnostics(target,false);
        return target->failed ? 2 : 1;
    }
    Node *entry = find_function(target,e->function);
    if (!entry || !(entry->flags & F_ASYNC) || node_extra(entry)->params ||
        (strcmp(entry->type->elem->name,"i32") && strcmp(entry->type->elem->name,"u32"))) {
        diagnose(target,(Span){target->modules->source,0,0},"E0400",
                 "Expected async i32 or u32 entry with no parameters");
        print_diagnostics(target,false);
        return 1;
    }
    p->entry = node_extra(entry)->codegen;
    p->script = e->input.script;
    e->program = p;
    return 0;
}

static int attempt(Explore *e, uint64_t index, uint64_t length, uint64_t selector) {
    if (index>=e->runs || length>e->input.script_length || selector>66 ||
        (selector && !e->kept.data) || ++e->attempts>MAX_RUNS+81) return 2;
    uint64_t seed = e->kept.seed;
    if (!selector) seed = e->seed + index; /* modulo 2^64 */
    else if (selector==2) seed = 0;
    else if (selector>=3) seed &= ~(UINT64_C(1) << (selector-3));
    if (!e->program) {
        int status = prepare(e);
        if (status) return status;
    }
    Program *p = e->program;
    p->script_length = length;
    Trace *t = &e->trial;
    free(t->data);
    *t = (Trace){.seed=seed};
    FILE *out = open_memstream(&t->data,&t->size);
    if (!out) return 2;
    Outcome result = {0};
    int state = trace_entry(&e->target,p,out,seed,e->steps,&result,&t->steps);
    if (fclose(out) || state<0 || !t->data || !t->size || t->size>MAX_BYTES) return 2;
    t->state = (unsigned)state;
    t->trap = (unsigned)result.trap;
    t->start = (unsigned)result.span.start;
    t->end = (unsigned)result.span.end;
    return 0;
}

/* std.json has validated the witness. Trace names and payload strings are
 * ASCII identifiers, hex, target triples or fixed labels. Decode equivalent
 * Unicode escapes in place in the private copy. Retain the surrounding quotes
 * to distinguish numbers from numeric strings. */
static Range normalize(Trace *t, unsigned begin, unsigned end) {
    char *p = t->data;
    if (end-begin==2 && p[begin]=='-' && p[begin+1]=='0') ++begin;
    if (p[begin]=='"') {
        unsigned j = begin;
        for (unsigned i=begin; i<end; ++i) {
            if (p[i]=='\\' && i+5<end && p[i+1]=='u') {
                char digits[5] = {0};
                memcpy(digits,p+i+2,4);
                unsigned code = (unsigned)strtoul(digits,NULL,16);
                if (code>=32 && code<127) {
                    p[j++] = (char)code;
                    i += 5;
                    continue;
                }
            }
            p[j++] = p[i];
        }
        end = j;
    }
    return (Range){begin,end};
}

static int key(Trace *t, Range r) {
    for (int i=1; i<KEYS; ++i) {
        size_t n = strlen(names[i]);
        if (r.end-r.start==n+2 && !memcmp(t->data+r.start+1,names[i],n)) return i;
    }
    return -1;
}

static int value(Explore *e, uint64_t record, uint64_t k, Range r) {
    if (record>MAX_STEPS || k>=KEYS) return 1;
    if (!k) {
        if (!e->actual) e->records = (unsigned)record;
        return e->records!=record;
    }
    Range *old = &e->entries[record][k];
    if (!e->actual) {
        if (!old->end) ++e->pending;
        *old = r;
        return 0;
    }
    unsigned length = r.end-r.start;
    if (old->end-old->start!=length ||
        memcmp(e->witness.data+old->start,e->kept.data+r.start,length)) return 1;
    *old = (Range){0};
    --e->pending;
    return 0;
}

static char *parameter(Explore *e, int k, bool string) {
    Range r = e->entries[0][k];
    if (!r.end) return NULL;
    const char *src = e->witness.data+r.start;
    unsigned n = r.end-r.start;
    if (string) {
        if (n<2 || *src!='"' || src[n-1]!='"') return NULL;
        ++src;
        n -= 2;
    }
    char *s = arena_alloc(e->ctx,(size_t)n+1);
    memcpy(s,src,n);
    return s;
}

static int scan(Explore *e, bool actual) {
    if (!e->replay || e->scanning) return 2;
    e->scanning = true;
    e->actual = actual;
    Trace *t = actual ? &e->kept : &e->witness;
    Node *fn = find_function(e->ctx,"inspect");
    Outcome out = evaluate_tool_bytes(fn,(const unsigned char *)t->data,t->size,
                                      UINT64_C(4000000000),e->io);
    e->scanning = false;
    if (out.trap || out.value>1) return 2;
    if (actual) return e->pending || out.value;
    char *name = parameter(e,FUNCTION,true), *data = parameter(e,INPUT,true);
    char *seed = parameter(e,SEED,false), *budget = parameter(e,BUDGET,false);
    uint64_t steps;
    if (!name || strcmp(name,e->function) || !data || !seed || !budget ||
        !decimal(seed,&e->seed) || !decimal(budget,&steps) || !steps || steps>MAX_STEPS ||
        !set_script(e->ctx,&e->input,data)) return 2;
    e->steps = (unsigned)steps;
    return (int)out.value;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Explore *e = data;
    if (id==CONFIG) {
        const unsigned values[] = {e->runs,(unsigned)e->input.script_length,
                                   e->replay!=NULL,e->shrink,e->actual};
        return args[0]<5 ? values[args[0]] : UINT32_MAX;
    }
    if (e->scanning) {
        Trace *t = e->actual ? &e->kept : &e->witness;
        if (id==KEY && args[0]<args[1] && args[1]<=t->size)
            return key(t,normalize(t,(unsigned)args[0],(unsigned)args[1]));
        if (id==VALUE && !args[1]) return value(e,args[0],0,(Range){0});
        if (id==VALUE && args[2]<args[3] && args[3]<=t->size)
            return value(e,args[0],args[1],normalize(t,(unsigned)args[2],(unsigned)args[3]));
        return 2;
    }
    if (id==RUN) return attempt(e,args[0],args[1],args[2]);
    if (id==FIELD) {
        Trace *t = args[0] ? &e->trial : &e->kept;
        unsigned values[] = {t->state,t->steps,t->trap,t->start,t->end,t->seed!=0};
        if (args[1]<6) return values[args[1]];
        if (args[1]<70) return (t->seed>>(args[1]-6))&1;
    }
    if (id==KEEP && e->trial.data) {
        free(e->kept.data);
        e->kept = e->trial;
        e->trial = (Trace){0};
        return 0;
    }
    if (id==SCAN) return scan(e,args[0]!=0);
    if (id==REPORT && e->kept.data && args[0] && args[0]<=MAX_RUNS && args[2]<=1) {
        e->reported = (unsigned)args[0];
        e->reductions = (unsigned)args[1];
        e->mismatch = args[2]!=0;
        return args[2];
    }
    return 2;
}

int explore_tool(Context *ctx, int argc, char **argv) {
    static const ToolService api[] = {
        [CONFIG]={"io_config",1}, [RUN]={"io_run",3}, [FIELD]={"io_field",2},
        [KEEP]={"io_keep",0}, [SCAN]={"io_scan",1}, [KEY]={"io_key",2},
        [VALUE]={"io_value",4}, [REPORT]={"io_report",3}, {0}
    };
    const char *usage = "usage: c100 schedule FILE FUNCTION [--root DIR] [--locked PATH] [--seed N] "
                        "[--steps N] [--runs N] [--input-hex HEX] [--shrink] "
                        "[--save PATH | --replay PATH]\n";
    for (int i=2; i<argc && strcmp(argv[i],"--"); ++i)
        if (!strcmp(argv[i],"--help") || !strcmp(argv[i],"-h")) { fputs(usage,stdout); return 0; }
    Explore e = {.ctx=ctx};
    if (!arguments(&e,argc,argv)) { fputs(usage,stderr); return 2; }
    if (e.replay ? !read_witness(&e) : !set_script(ctx,&e.input,e.hex)) {
        fputs("c100 schedule: invalid witness or hexadecimal input\n",stderr);
        return 2;
    }
    ToolIO io = {.data=&e,.invoke=service};
    e.io = &io;
    int status = run_tool(ctx,"../tools/schedule.c100",api,&io);
    if (status<=1 && e.reported && !publish(&e)) status = 2;
    if (!status && !e.reported) status = 2;
    if (status==2) fputs("c100 schedule: invalid schedule or tool failure\n",stderr);
    context_free(&e.target);
    free(e.kept.data);
    free(e.trial.data);
    return status;
}
