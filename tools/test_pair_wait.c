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

extern void checked_first(Machine *, uint64_t *, uint64_t *);
extern void checked_second(Machine *, uint64_t *, uint64_t *);

enum {
    SUCCESS, CANCEL, TRAPS, CANCEL_TRAPS, LOST, DOUBLE, WRONG_OWNER, OVERLAP,
    ORDINARY, SERIAL, SIBLING_TRAP, PARTIAL, FAILED_JOIN, POLL_ERROR, INTERRUPT, REUSE, PREMATURE, INVALID, STALE, CLOSED_INPUT, END
};
static int scenario, starts, joins, probes, gates[2], claims[2], released;
static uint64_t reply[2];
static int last_fd;

int __real_pthread_create(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
int __wrap_pthread_create(pthread_t *t, const pthread_attr_t *attrs,
                          void *(*worker)(void *), void *arg) {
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
    assert(write(gates[1],"ok",2)==2);
}

static void owner(Machine *m, uint64_t *out, uint64_t *cells) {
    (void)cells;
    switch (rt_pc(m)) {
    case 0: rt_cold(m,1); return;
    case 1: {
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
        *out = rt_take_pair(m,reply);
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
        assert(fcntl(last_fd,F_GETFD)==-1 && errno==EBADF);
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
        *out = 1;
        return;
    default: abort();
    }
}

static void run(Machine *m, uint64_t *out) {
    if (setjmp(m->unwind)) return;
    uint64_t empty = 0;
    rt_stdin(m);
    rt_drive(m,rt_create(m,root,1,&empty,0,4,1,0,0),out);
}

static void exercise(int trap, uint64_t start, uint64_t end) {
    assert(!pipe(gates) && !pipe(claims));
    assert(dup2(claims[0],0)==0);
    reply[0]=96;
    reply[1]=97;
    starts=joins=probes=released=0;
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
    if (scenario==SUCCESS || scenario==INTERRUPT || scenario==DOUBLE || scenario==REUSE)
        assert(reply[0]==22 && reply[1]==20);
    else assert(reply[0]==96 && reply[1]==97);
    if (!trap) assert(out==(scenario==CANCEL ? 0 : 1) && m.now==7);
    else assert(out==99);
    for (int i=0;i<2;i++) {
        close(gates[i]);
        close(claims[i]);
    }
}

int main(void) {
    if (fcntl(0,F_GETFD)<0) assert(open("/dev/null",O_RDONLY)==0);
    for (scenario=0;scenario<END;scenario++) {
        switch (scenario) {
        case TRAPS: case CANCEL_TRAPS: exercise(REQUIRE,53,71); break;
        case INVALID: exercise(BOUNDS,416,464); break;
        case PREMATURE: case WRONG_OWNER: case LOST: case DOUBLE: exercise(EXECUTOR,0,0); break;
        case OVERLAP: case ORDINARY: case SERIAL: exercise(ALLOCATION,11,12); break;
        case SIBLING_TRAP: exercise(CHECK,44,45); break;
        case STALE: case CLOSED_INPUT:
        case PARTIAL: case POLL_ERROR: case FAILED_JOIN: exercise(ALLOCATION,416,464); break;
        default: exercise(0,0,0); break;
        }
    }
    puts("Hosted pair admission, input, timer, cancellation and drain passed");
}
