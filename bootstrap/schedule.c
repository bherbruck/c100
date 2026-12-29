#include "driver.h"
#include "../runtime/task.h"
#include <inttypes.h>
#include <string.h>

static int digit(char c) {
    if (c >= '0' && c <= '9') return c-'0';
    if (c >= 'a' && c <= 'f') return c-'a'+10;
    if (c >= 'A' && c <= 'F') return c-'A'+10;
    return -1;
}

bool set_script(Context *c, Program *p, const char *hex) {
    if (!hex) return true;
    size_t n = strlen(hex);
    if (n%2 || n>65536) return false;
    uint8_t *data = arena_alloc(c,n/2);
    for (size_t i=0; i<n; i+=2) {
        int hi=digit(hex[i]), lo=digit(hex[i+1]);
        if (hi<0 || lo<0) return false;
        data[i/2] = (uint8_t)(hi*16+lo);
    }
    p->script = data;
    p->script_length = n/2;
    return true;
}

/* This is the same one-poll API used by the live loader. Scripted byte
 * sources have a definite end. Traces always use scripted input. */
static int drive(Context *c, Program *p, FILE *stream, uint64_t seed, unsigned budget,
                 Outcome *outcome, unsigned *steps) {
    bool trace = stream != NULL;
    Node *entry = p->entry->decl;
    AsyncRun *run = async_open(entry,trace ? 10000000 : UINT64_MAX,NULL);
    if (!run) return -1;
    Machine *m = async_machine(run);
    if (p->use_stdin) rt_stdin(m);
    else if (p->tcp_input) {
        if (rt_input_tcp(m,p->input_path)) { async_close(run); return -1; }
    } else if (p->file_input) {
        if (rt_input_file(m,p->input_path)) { async_close(run); return -1; }
    } else rt_script(m,p->script,p->script_length);
    m->rng = seed;
    Outcome out = {0};
    uint64_t task, tick;
    unsigned slot;
    if (trace) {
        fprintf(stream,"{\"schema\":1,\"executor\":1,\"revision\":\"r%016" PRIx64
               "\",\"target\":\"%s\",\"abi\":%u,\"function\":\"%s\",\"seed\":%" PRIu64
               ",\"budget\":%u,\"fuel\":10000000,\"input\":\"",c->revision,C100_TARGET,
               C100_RUNTIME_ABI,entry->name,seed,budget);
        for (size_t i=0; i<p->script_length; ++i) fprintf(stream,"%02x",p->script[i]);
        fputs("\",\"schedule\":[",stream);
    }
    int status;
    do {
        status = async_step(run,&out,&task,&tick,&slot);
        if (trace && m->steps) {
            fprintf(stream,"%s{\"task\":%" PRIu64 ",\"slot\":%u,\"clock\":%" PRIu64
                   ",\"choice\":%" PRIu64 ",\"nextReady\":%" PRIu64
                   ",\"read\":%" PRIu64 ",\"cancel\":%" PRIu64 ",\"event\":\"%s\"}",
                   m->steps==1?"":",",task,slot,tick,m->choice,m->ready,m->cursor,
                   m->cancellations,status<0?"trap":m->transition);
        }
    } while (!status && (!trace || m->steps<budget));
    int result = 0;
    if (trace) {
        static const char *names[] = {"complete","limit","property","trap"};
        int state = status==1 ? 0 : !status || out.trap==FUEL ? 1 : out.trap==CHECK ? 2 : 3;
        const char *reason = names[state];
        fprintf(stream,"],\"status\":\"%s\",\"steps\":%" PRIu64 ",\"clock\":%" PRIu64,reason,m->steps,m->now);
        if (out.trap) fprintf(stream,",\"trap\":\"T%04d\",\"start\":%zu,\"end\":%zu",
                             out.trap,(size_t)out.span.start,(size_t)out.span.end);
        if (status==1) {
            if (entry->type->elem->is_signed) fprintf(stream,",\"value\":%" PRId32,(int32_t)out.value);
            else fprintf(stream,",\"value\":%" PRIu32,(uint32_t)out.value);
        }
        fputs("}\n",stream);
        if (outcome) result = state;
        if (ferror(stream)) result = -1;
    } else if (status < 0) {
        fprintf(stderr,"T%04d at [%zu,%zu)\n",out.trap,(size_t)out.span.start,(size_t)out.span.end);
        result = 101;
    } else if (p->print_result) {
        int printed = entry->type->elem->is_signed ?
            printf("%" PRId32 "\n",(int32_t)out.value) : printf("%" PRIu32 "\n",(uint32_t)out.value);
        if (printed<0 || fflush(stdout)) result = -1;
    } else result = out.value & 255;
    if (outcome) *outcome = out;
    if (steps) *steps = (unsigned)m->steps;
    async_close(run);
    return result;
}

int drive_entry(Context *c, Program *p, bool trace, uint64_t seed, unsigned budget) {
    int result = drive(c,p,trace ? stdout : NULL,seed,budget,NULL,NULL);
    return result<0 ? 2 : result;
}

/* The installed C100 coordinator consumes the very same trace as run --trace.
 * 0 complete, 1 limit, 2 failed property, 3 trap, -1 executor failure. */
int trace_entry(Context *c, Program *p, FILE *stream, uint64_t seed, unsigned budget,
                Outcome *outcome, unsigned *steps) {
    return drive(c,p,stream,seed,budget,outcome,steps);
}
