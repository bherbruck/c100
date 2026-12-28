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
int drive_entry(Context *c, Program *p, bool trace, uint64_t seed, unsigned budget) {
    Node *entry = p->entry->decl;
    AsyncRun *run = async_open(entry,trace ? 10000000 : UINT64_MAX,NULL);
    if (!run) return 2;
    Machine *m = async_machine(run);
    if (p->use_stdin) rt_stdin(m);
    else rt_script(m,p->script,p->script_length);
    m->rng = seed;
    Outcome out = {0};
    uint64_t task, tick;
    unsigned slot;
    if (trace) {
        printf("{\"schema\":1,\"executor\":1,\"revision\":\"r%016" PRIx64
               "\",\"target\":\"%s\",\"abi\":%u,\"function\":\"%s\",\"seed\":%" PRIu64
               ",\"budget\":%u,\"fuel\":10000000,\"input\":\"",c->revision,C100_TARGET,
               C100_RUNTIME_ABI,entry->name,seed,budget);
        for (size_t i=0; i<p->script_length; ++i) printf("%02x",p->script[i]);
        fputs("\",\"schedule\":[",stdout);
    }
    int status;
    do {
        status = async_step(run,&out,&task,&tick,&slot);
        if (trace && m->steps) {
            printf("%s{\"task\":%" PRIu64 ",\"slot\":%u,\"clock\":%" PRIu64
                   ",\"choice\":%" PRIu64 ",\"nextReady\":%" PRIu64
                   ",\"read\":%" PRIu64 ",\"cancel\":%" PRIu64 ",\"event\":\"%s\"}",
                   m->steps==1?"":",",task,slot,tick,m->choice,m->ready,m->cursor,
                   m->cancellations,status<0?"trap":m->transition);
        }
    } while (!status && (!trace || m->steps<budget));
    int result = 0;
    if (trace) {
        const char *reason = status==1 ? "complete" : !status || out.trap==FUEL ? "limit" :
                             out.trap == CHECK ? "property" : "trap";
        printf("],\"status\":\"%s\",\"steps\":%" PRIu64 ",\"clock\":%" PRIu64,reason,m->steps,m->now);
        if (out.trap) printf(",\"trap\":\"T%04d\",\"start\":%zu,\"end\":%zu",
                             out.trap,out.span.start,out.span.end);
        if (status==1) {
            if (entry->type->elem->is_signed) printf(",\"value\":%" PRId32,(int32_t)out.value);
            else printf(",\"value\":%" PRIu32,(uint32_t)out.value);
        }
        puts("}");
        if (ferror(stdout)) result = 2;
    } else if (status < 0) {
        fprintf(stderr,"T%04d at [%zu,%zu)\n",out.trap,out.span.start,out.span.end);
        result = 101;
    } else result = out.value & 255;
    async_close(run);
    return result;
}
