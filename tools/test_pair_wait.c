/* Link the checked workers from tests/parallel/cpu_pair.c100 via either
 * compiler. The harness owns the two private continuation sites. */
#define _GNU_SOURCE
#include "task.h"
#include "map.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <string.h>

extern void checked_first(Machine *, uint64_t *, uint64_t *);
extern void checked_second(Machine *, uint64_t *, uint64_t *);
extern void checked_event(Machine *, uint64_t *, uint64_t *);

#ifdef STAGED_PAIR
extern unsigned swap_depth(unsigned);
#endif

static TaskLog logbook;
static TaskTrace trace = { .log=&logbook, .validate=checked_event };
static int tracing, stale;

enum {
    SUCCESS, CANCEL, TRAPS, CANCEL_TRAPS, LOST, DOUBLE, WRONG_OWNER, OVERLAP,
    ORDINARY, SERIAL, SIBLING_TRAP, PARTIAL, FAILED_JOIN, POLL_ERROR, INTERRUPT,
    REUSE, PREMATURE, INVALID, STALE, CLOSED_INPUT, READ_RETRY, READ_END, EXHAUST, END
};
static int scenario, starts, joins, probes, gates[2], claims[2], released;
static uint64_t reply[2];
static int last_fd;

ssize_t __real_read(int,void *,size_t);
ssize_t __wrap_read(int fd,void *data,size_t length) {
    assert(!trace.replay);
    if (fd==0 && (scenario==EXHAUST || (scenario==READ_RETRY && !stale++))) {
        errno = EAGAIN;
        return -1;
    }
    return __real_read(fd,data,length);
}

int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *attrs,
                          void *(*worker)(void *), void *arg) {
    assert(!trace.replay);
    if (scenario==PARTIAL && starts==1) return EAGAIN;
    int rc = __real_pthread_create(t,attrs,worker,arg);
    if (!rc) starts++;
    return rc;
}
int __real_pthread_join(pthread_t, void **);
int __wrap_pthread_join(pthread_t t, void **value) {
    /* The last release must precede every join attempt. */
    if (scenario==FAILED_JOIN && !joins) { joins++; return EINVAL; }
    int rc = __real_pthread_join(t,value);
    assert(!rc);
    joins++;
    return rc;
}
int __real_poll(struct pollfd *, nfds_t, int);
int __wrap_poll(struct pollfd *fds, nfds_t n, int timeout) {
    assert(!trace.replay);
    if (n==2) {
        assert(fds[1].fd>=3 && (fcntl(fds[1].fd,F_GETFD)&FD_CLOEXEC));
        last_fd=fds[1].fd;
        if (!probes++) {
            assert(fds[0].fd==0 && timeout==-1);
            if (scenario==STALE) {
                fds[1].revents=POLLIN;
                return 1;
            }
            if (scenario==POLL_ERROR || scenario==INTERRUPT) {
                errno = scenario==POLL_ERROR ? EIO : EINTR;
                return -1;
            }
        }
    }
    return __real_poll(fds,n,timeout);
}

static void barrier(Machine *m) {
    char ch;
    assert(!m->root && !m->current && m->depth==3 && m->fuel==10000000);
    assert(scenario!=PARTIAL);
    if (trace.replay) return;
    assert(write(claims[1],"A",1)==1);
    assert(read(gates[0],&ch,1)==1);
}
static void first(Machine *m, uint64_t *out, uint64_t *args) {
    barrier(m);
    checked_first(m,out,args);
}
static void second(Machine *m, uint64_t *out, uint64_t *args) {
    barrier(m);
    checked_second(m,out,args);
}
static void release(void) {
    assert(!released);
    released = 1;
    if (!trace.replay) assert(write(gates[1],"ok",2)==2);
}

static void owner(Machine *m, uint64_t *out, uint64_t *cells) {
    (void)cells;
    switch (rt_pc(m)) {
    case 0: rt_cold(m,1); return;
    case 1: rt_pause(m,7,0); return;
    case 7: {
        if (scenario==CLOSED_INPUT) assert(!close(0));
        int fail = scenario==TRAPS || scenario==CANCEL_TRAPS;
        rt_submit_pair(m,2,rt_pair_threads,3,first,scenario==INVALID?NULL:second,
                       fail?100:21,fail?99:10,416,464);
        if (scenario==PREMATURE) rt_take_pair(m,reply);
        return;
    }
    case 2:
        assert(released && m->now==7);
        if (scenario==LOST) return;
        *out = rt_take_pair(m,reply) ? reply[0]+reply[1] : 17;
        if (scenario==DOUBLE) rt_take_pair(m,reply);
        return;
    default: abort();
    }
}

static void root(Machine *m, uint64_t *out, uint64_t *cells) {
    uint64_t empty = 0;
    switch (rt_pc(m)) {
    case 0: rt_cold(m,1); return;
    case 1:
        cells[0] = rt_spawn(m,rt_create(m,owner,2,&empty,0,0,1,0,0));
        rt_read_byte(m,2,cells+1,100,110);
        return;
    case 2:
        assert(cells[1] && cells[2]=='A');
        rt_read_byte(m,3,cells+1,100,110);
        return;
    case 3:
        assert(cells[1] && cells[2]=='A');
        if (scenario==READ_END) {
            if (!trace.replay) {
                assert(!close(claims[1]));
                claims[1] = -1;
            }
            rt_read_byte(m,8,cells+1,100,110);
            return;
        }
        rt_pause(m,4,7);
        return;
    case 8:
        assert(!cells[1] && !cells[2] && m->eof);
        rt_pause(m,4,7);
        return;
    case 4:
        assert(m->now==7 && rt_pending_pair(m) && !rt_pending_pair(m)->ready);
        if (scenario==OVERLAP) rt_submit_pair(m,5,rt_pair_threads,3,first,second,1,2,11,12);
        if (scenario==ORDINARY || scenario==SERIAL) {
            uint64_t input[]={1,2};
            uint64_t args[]={(uintptr_t)input,2,(uintptr_t)reply,2,2};
            if (scenario==SERIAL) rt_parallel_serial(m,first,args,11,12);
            else rt_parallel(m,first,args,11,12);
        }
        if (scenario==WRONG_OWNER) rt_take_pair(m,reply);
        if (scenario==SIBLING_TRAP) rt_fail(m,CHECK,44,45);
        if (scenario==CANCEL || scenario==CANCEL_TRAPS) {
            rt_cancel(m,cells[0]);
            rt_cancel(m,cells[0]);
            assert(!m->ready && m->cancellations==1);
        }
        release();
        assert(!rt_await(m,cells[0],5,cells+3));
        return;
    case 5:
        assert(!rt_pending_pair(m));
        if (!trace.replay) assert(fcntl(last_fd,F_GETFD)==-1 && errno==EBADF);
        if (scenario==REUSE) {
            /* Now the root itself owns a second join. A descriptor
             * number from the retired pair may already be reused. */
            rt_submit_pair(m,6,rt_pair_threads,3,checked_first,checked_second,7,8,416,464);
            return;
        }
        *out = cells[3];
        return;
    case 6:
        assert(rt_take_pair(m,cells+1) && cells[1]==8 && cells[2]==18);
        *out = 42;
        return;
    default: abort();
    }
}

static void run(Machine *m, uint64_t *out) {
    if (setjmp(m->unwind)) return;
    uint64_t empty = 0;
    if (!trace.replay) rt_stdin(m);
    uint64_t handle = rt_create(m,root,1,&empty,0,4,1,0,0);
    if (!tracing) rt_drive(m,handle,out);
    else {
        rt_start_trace(m,handle,&trace,REVISION);
        while (!rt_step(m,out)) {}
    }
}

static void exercise(int trap, uint64_t start, uint64_t end) {
    assert(!pipe(gates) && !pipe(claims));
    assert(dup2(claims[0],0)==0);
    reply[0]=96;
    reply[1]=97;
    starts=joins=probes=released=stale=0;
    last_fd = -1;
    Machine m = {0};
    uint64_t out = 99;
    run(&m,&out);
    assert(m.trap==trap && m.start==start && m.end==end);
    if (!released) release();
    rt_clear(&m);
    if (scenario==CLOSED_INPUT) {
        assert(fcntl(0,F_GETFD)==-1 && errno==EBADF);
        assert(dup2(claims[0],0)==0);
    }
    int expected = (scenario==INVALID || scenario==CLOSED_INPUT) ? 0 :
                   scenario==PARTIAL ? 1 : scenario==REUSE ? 4 : 2;
    assert(!m.root && !m.bytes && starts==expected && joins==starts);
    if (last_fd>=0) assert(fcntl(last_fd,F_GETFD)==-1 && errno==EBADF);
    int prior;
    assert(!pthread_setcancelstate(PTHREAD_CANCEL_ENABLE,&prior) && prior==PTHREAD_CANCEL_ENABLE);
    if (scenario==SUCCESS || scenario==INTERRUPT || scenario==DOUBLE || scenario==REUSE ||
        scenario==READ_RETRY || scenario==READ_END)
        assert(reply[0]==22 && reply[1]==20);
    else assert(reply[0]==96 && reply[1]==97);
    if (!trap) assert(out==(scenario==CANCEL ? 17 : 42) && m.now==7);
    else assert(out==99);
    for (int i=0;i<2;i++) {
        close(gates[i]);
        if (claims[i]>=0) close(claims[i]);
    }
}

static void replay(int changed) {
    Machine m = {0};
    uint64_t out = 99;
    trace.replay = 1;
    released = starts = joins = probes = 0;
    last_fd = -1;
    reply[0]=96;
    reply[1]=97;
#ifdef STAGED_PAIR
    /* Neither the validator nor the worker may consume the calling
     * function's depth, even when a checked worker traps. */
    assert(!swap_depth(27));
#endif
    run(&m,&out);
#ifdef STAGED_PAIR
    assert(swap_depth(0)==27);
#endif
    rt_clear(&m);
    assert(!m.input && !m.bytes && !starts && !joins && !probes);
    if (changed) assert(m.trap==EXECUTOR && out==99);
    else {
        assert(trace.cursor==logbook.count && m.now==7 && m.cursor==2);
        int trap = scenario==TRAPS || scenario==CANCEL_TRAPS;
        if (trap) assert(m.trap==REQUIRE && m.start==53 && m.end==71 && out==99);
        else assert(!m.trap && out==(scenario==CANCEL ? 17 : 42));
        if (trap || scenario==CANCEL) assert(reply[0]==96 && reply[1]==97);
        else assert(reply[0]==22 && reply[1]==20);
    }
    trace.replay = 0;
}

static void changed(uint64_t *word, uint64_t value) {
    uint64_t saved = *word;
    assert(saved!=value);
    *word=value;
    replay(1);
    *word=saved;
}

static void reject_changes(void) {
    changed(&logbook.revision,0);
    changed(&logbook.version,0);
    changed(&logbook.sealed,0);
    changed(&logbook.seed,1);
    changed(&logbook.count,TRACE_EVENTS+1);
    changed(&logbook.count,logbook.count+1);
    changed(&logbook.count,logbook.count-1);
    for (uint64_t i=0;i<logbook.count;i++) {
        TaskEvent *e = &logbook.records[i];
        changed(&e->shape[1],i+1);
        switch (e->shape[0]) {
        case TRACE_ADMIT: changed(&e->shape[14],100); break;
        case TRACE_POLL:
            changed(&e->shape[11],UINT64_MAX);
            changed(&e->shape[12],UINT64_MAX);
            changed(&e->value,4);
            if (e->shape[13]&4) changed(&e->value,0);
            break;
        case TRACE_READ: changed(&e->value,258); break;
        case TRACE_TAKE:
            changed(&e->shape[14],99);
            assert(reply[0]==96 && reply[1]==97);
            break;
        case TRACE_END: changed(&e->value,99); break;
        default: abort();
        }
    }
}

int main(int argc, char **argv) {
    if (argc==3) {
        /* A fresh executable with no task input replays the recorded
         * native run using its own generated functions and policy. */
        assert(!strcmp(argv[1],"replay"));
        FILE *input = fopen(argv[2],"rb");
        assert(input && fread(&logbook,offsetof(TaskLog,records),1,input)==1);
        assert(logbook.count<=TRACE_EVENTS &&
               fread(logbook.records,sizeof(TaskEvent),logbook.count,input)==logbook.count);
        assert(fgetc(input)==EOF);
        assert(!fclose(input));
        tracing = 1;
        scenario = SUCCESS;
        replay(0);
        reject_changes();
        return 0;
    }
    assert(argc==2);
    if (fcntl(0,F_GETFD)<0) assert(open("/dev/null",O_RDONLY)==0);
    for (scenario=0;scenario<END;scenario++) {
        tracing = scenario==SUCCESS || scenario==CANCEL || scenario==TRAPS ||
                  scenario==CANCEL_TRAPS || scenario==INTERRUPT || scenario==REUSE ||
                  scenario==READ_END || scenario==READ_RETRY || scenario==EXHAUST ||
                  scenario==PARTIAL || scenario==POLL_ERROR || scenario==FAILED_JOIN;
        switch (scenario) {
        case TRAPS: case CANCEL_TRAPS: exercise(REQUIRE,53,71); break;
        case EXHAUST:
            exercise(EXECUTOR,0,0);
            assert(!logbook.sealed && logbook.count==TRACE_EVENTS);
            continue;
        case INVALID: exercise(BOUNDS,416,464); break;
        case PREMATURE: case WRONG_OWNER: case LOST: case DOUBLE: exercise(EXECUTOR,0,0); break;
        case OVERLAP: case ORDINARY: case SERIAL: exercise(ALLOCATION,11,12); break;
        case SIBLING_TRAP: exercise(CHECK,44,45); break;
        case STALE: case CLOSED_INPUT:
        case PARTIAL: case POLL_ERROR: case FAILED_JOIN: exercise(ALLOCATION,416,464); break;
        default: exercise(0,0,0); break;
        }
        if (scenario==PARTIAL || scenario==POLL_ERROR || scenario==FAILED_JOIN) {
            assert(!logbook.sealed);
            continue;
        }
        if (tracing) {
            assert(logbook.sealed && logbook.count);
            replay(0);
            if (scenario==SUCCESS) {
                FILE *output = fopen(argv[1],"wb");
                size_t length = offsetof(TaskLog,records)+sizeof(TaskEvent)*logbook.count;
                assert(output && fwrite(&logbook,length,1,output)==1);
                assert(!fclose(output));
            }
        }
    }
    puts("Hosted pair admission, input, timer, cancellation and drain passed");
}
