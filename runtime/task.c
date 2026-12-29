#define _DEFAULT_SOURCE
#define _POSIX_C_SOURCE 200809L
#include "task.h"
#include "tcp.h"
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <string.h>
#include <errno.h>
#include <poll.h>
#include <unistd.h>

enum { INITIAL, COLD, READY, RUNNING, WAITING, SLEEPING, READING, COMPLETE, JOINING };

static void require(Machine *m, int ok) {
    if (!ok) rt_fail(m,EXECUTOR,0,0);
}

unsigned rt_pc(Machine *m) { return m->current->pc; }
unsigned rt_task_id(Machine *m) { return m->current->fn; }

static void enqueue(Machine *m, Task *t) {
    ++m->ready;
    t->state = READY;
    t->next = NULL;
    if (m->tail) m->tail->next = t;
    else m->head = t;
    m->tail = t;
}

static void poll_task(Machine *m, Task *t) {
    Task *outer = m->current;
    m->current = t;
    t->poll(m,t->cells,t->cells + t->resultsize);
    m->current = outer;
}

uint64_t rt_create(Machine *m, Poll entry, unsigned id, const uint64_t *input,
                   unsigned argcells, unsigned framesize, unsigned resultsize,
                   uint64_t start, uint64_t end) {
    size_t words = sizeof(Task)/8 + (size_t)framesize + resultsize;
    if (words > FRAME_LIMIT || argcells > framesize) rt_fail(m,ALLOCATION,start,end);
    /* Managed storage also covers cold and completed but unjoined tasks,
     * including when a trap unwinds all active code. */
    uint64_t handle = rt_alloc(m,NULL,(unsigned)words,0,start,end);
    Task *t = (Task *)(uintptr_t)handle;
    t->poll = entry;
    t->fn = id;
    t->number = ++m->created;
    t->resultsize = resultsize;
    memcpy(t->cells + resultsize,input,argcells*8);
    poll_task(m,t); /* snapshot parameters and check requires exactly once */
    require(m,t->state == COLD);
    return handle;
}

void rt_cold(Machine *m, unsigned resume) {
    Task *t = m->current;
    require(m,t->state == INITIAL);
    t->state = COLD;
    t->pc = resume;
}

uint64_t rt_spawn(Machine *m, uint64_t handle) {
    Task *child = (Task *)(uintptr_t)handle;
    require(m,child && child->state == COLD);
    enqueue(m,child);
    return handle;
}

void rt_pause(Machine *m, unsigned resume, uint64_t ticks) {
    Task *t = m->current;
    require(m,t->state == RUNNING && ticks <= UINT64_MAX - m->now);
    t->pc = resume;
    m->transition = ticks ? "sleep" : "yield";
    if (!ticks || t->cancelled) { enqueue(m,t); return; }
    t->state = SLEEPING;
    t->wake = m->now + ticks;
    Task **at = &m->timers;
    while (*at && (*at)->wake <= t->wake) at = &(*at)->next;
    t->next = *at;
    *at = t;
}

static void consume(Machine *m, Task *child, uint64_t *out) {
    require(m,child->state == COMPLETE);
    memcpy(out,child->cells,child->resultsize*8);
    rt_free(m,(uintptr_t)child,0,0);
}

/* A completed join continues immediately. Otherwise the child retains the
 * single continuation and writes directly into the suspended parent frame. */
int rt_await(Machine *m, uint64_t handle, unsigned resume, uint64_t *out) {
    Task *child = (Task *)(uintptr_t)handle;
    Task *parent = m->current;
    require(m,child && child != m->root && !child->link.parent && parent->state == RUNNING && child != parent);
    if (child->state == COMPLETE) {
        consume(m,child,out);
        return 1;
    }
    if (child->state == COLD) enqueue(m,child);
    m->transition = "await";
    parent->state = WAITING;
    parent->pc = resume;
    child->link.parent = parent;
    child->sink.destination = out;
    return 0;
}

/* Pending input retains a frame until cancellation or notification.
 * Only the notified reader can attempt a read, and only at dispatch. */
static void unqueue_reader(Machine *m, Task *t) {
    Task **at = &m->readers, *prev = NULL;
    while (*at && *at!=t) { prev = *at; at = &prev->next; }
    require(m,*at!=NULL);
    *at = t->next;
    if (!*at) m->read_tail = prev;
    enqueue(m,t);
}

void rt_cancel(Machine *m, uint64_t handle) {
    Task *child = (Task *)(uintptr_t)handle;
    require(m,child && child != m->root && child != m->current && !child->link.parent);
    if (child->state == COMPLETE || child->cancelled) return;
    child->cancelled = 1;
    ++m->cancellations;
    /* Cancellation is a request. Unlink the old timer before making the
     * child ready, never drop the frame or bypass a normal return. */
    if (child->state == READING) unqueue_reader(m,child);
    else if (child->state == SLEEPING) {
        Task **at = &m->timers;
        while (*at && *at != child) at = &(*at)->next;
        require(m,*at != NULL);
        *at = child->next;
        enqueue(m,child);
    }
}

uint64_t rt_cancelled(Machine *m) { return m->current->cancelled; }
uint64_t rt_now_ticks(Machine *m) { return m->now; }

void rt_script(Machine *m, const uint8_t *bytes, uint64_t length) {
    require(m,!m->root && !m->input);
    m->script = bytes;
    m->length = length;
    m->cursor = 0;
}

void rt_stdin(Machine *m) {
    require(m,!m->root && !m->script && !m->input);
    m->input = 1;
}

/* The caller selects exactly one regular file. Never wait for a FIFO
 * writer while validating a path or borrow a terminal as a file. */
int rt_input_file(Machine *m, const char *path) {
    require(m,!m->root && !m->script && !m->input);
    if (!path || !*path) {
        fputs("c100: expected one input file path\n",stderr);
        return 2;
    }
    int fd;
    do { fd = open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK|O_NOCTTY); }
    while (fd<0 && errno==EINTR);
    if (fd<0) { perror("c100: cannot open input file"); return 2; }
    struct stat st;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode)) {
        close(fd);
        fputs("c100: expected a regular input file\n",stderr);
        return 2;
    }
    m->input = -1-fd;
    return 0;
}

int rt_input_tcp(Machine *m, const char *source) {
    require(m,!m->root && !m->script && !m->input);
    int fd=tcp_input_fd(source);
    if (fd<0) {
        fputs("c100: expected a connected TCP stream descriptor >= 3 with receive low-water mark 1\n",stderr);
        return 2;
    }
    m->input=fd;
    return 0;
}

static int input_fd(Machine *m) {
    if (m->input>=3) return m->input;
    return m->input<0 ? -1-m->input : STDIN_FILENO;
}

static TaskTrace *tracing(Machine *m) {
    return m->root ? m->root->link.trace : NULL;
}

void rt_read_byte(Machine *m, unsigned resume, uint64_t *out, uint64_t start, uint64_t end) {
    Task *t = m->current;
    require(m,t->state == RUNNING && !t->read);
    t->read = out;
    t->pc = resume;
    m->transition = "read";
    if ((!m->input && !tracing(m)) || t->cancelled) { enqueue(m,t); return; }
    t->read_start = start;
    t->read_end = end;
    t->state = READING;
    t->next = NULL;
    if (m->read_tail) m->read_tail->next = t;
    else m->readers = t;
    m->read_tail = t;
}

/* Only a probe and a read accept supplied values. Compare the exact
 * context before interpreting either. No task, address or destination
 * can be selected by an event. Non-external values are observations,
 * compared against actual execution before publication. */
static uint64_t event(Machine *m, unsigned kind, Task *reader, PairWait *job,
                      uint64_t flags, uint64_t value, uint64_t a, uint64_t b,
                      uint64_t start, uint64_t end) {
    TaskTrace *trace = tracing(m);
    if (!trace) return value;
    TaskLog *log = trace->log;
    uint64_t index = trace->cursor;
    require(m,index<TRACE_EVENTS);
    TaskEvent expected = {{kind,index,m->steps,m->now,m->last_task,m->ready,
        m->head ? m->head->number : 0, m->timers ? m->timers->number : 0,
        m->cursor,m->cancellations,reader ? reader->number : 0,
        job ? job->owner->number : 0,job ? job->ticket : 0,flags,a,b,start,end},value};
    if (trace->replay) {
        require(m,index<log->count);
        const TaskEvent *record = &log->records[index];
        require(m,!memcmp(record->shape,expected.shape,sizeof expected.shape));
        if (kind==TRACE_POLL || kind==TRACE_READ) value = record->value;
        else require(m,record->value==value);
    }
    if (kind==TRACE_POLL || kind==TRACE_READ) {
        require(m,value<512);
        uint64_t args[2] = {0,flags*512+value};
        uint64_t accepted = 0;
        trace->validate(m,&accepted,args);
        require(m,accepted==1);
    }
    if (!trace->replay) {
        log->records[index] = expected;
        log->count++;
    }
    trace->cursor++;
    return value;
}

static void seal(Machine *m) {
    TaskTrace *trace = tracing(m);
    if (trace) {
        require(m,trace->cursor==trace->log->count);
        if (!trace->replay) trace->log->sealed = 1;
    }
}

/* No application pointers cross this wait. Even after cancellation
 * the owner remains parked through the last worker's completion. */
void rt_submit_pair(Machine *m, unsigned resume, PairFactory start_pair, unsigned depth,
                    MapJob first, MapJob second, uint64_t a, uint64_t b,
                    uint64_t start, uint64_t end) {
    Task *t = m->current;
    require(m,m->root && t && t->state==RUNNING && resume && start_pair);
    if (!first || !second) rt_fail(m,BOUNDS,start,end);
    if (depth>512) rt_fail(m,STACK,start,end);
    if (rt_pending_pair(m)) rt_fail(m,ALLOCATION,start,end);
    TaskTrace *trace = tracing(m);
    if (trace) event(m,TRACE_ADMIT,NULL,NULL,depth,resume,a,b,start,end);
    PairWait *job = start_pair(depth,first,second,a,b,trace && trace->replay);
    if (!job) rt_fail(m,ALLOCATION,start,end);
    job->owner = t;
    job->ticket = m->steps;
    job->start = start;
    job->end = end;
    m->root->sink.pair = job;
    t->state = JOINING;
    t->pc = resume;
    m->transition = "cpu";
}

int rt_take_pair(Machine *m, uint64_t *out) {
    PairWait *job = rt_pending_pair(m);
    Task *t = m->current;
    require(m,job && job->owner==t && job->ready && t->state==RUNNING && out);
    m->root->sink.pair = NULL;
    uint64_t ticket = job->ticket;
    PairOutcome result = job->retire(job);
    if (tracing(m)) {
        int ok = !result.trap && !t->cancelled;
        event(m,TRACE_TAKE,NULL,NULL,ticket,result.trap,
              ok ? result.cells[0] : 0,ok ? result.cells[1] : 0,
              result.trap ? result.start : 0,result.trap ? result.end : 0);
    }
    if (result.trap) {
        /* Host resource and join failures cannot be replayed by
         * deterministic workers. Leave such recordings incomplete. */
        if (result.trap!=ALLOCATION) seal(m);
        rt_fail(m,result.trap,result.start,result.end);
    }
    if (t->cancelled) return 0;
    memcpy(out,result.cells,sizeof result.cells);
    return 1;
}

/* Hosted input has one consumer. Preserve its descriptor flags. An
 * idle machine sleeps in poll. Runnable tasks and timers never wait for
 * input. A scripted machine without CPU jobs performs no system I/O. */
static void notify_waiters(Machine *m) {
    Task *t = m->notified ? NULL : m->readers;
    PairWait *job = rt_pending_pair(m);
    if (job && job->ready) job = NULL;
    if (!t && !job) return;
    int input = t && !m->eof;
    unsigned events = 0;
    if (job || input) {
        int idle = !m->head && !m->timers && !(t && m->eof);
        TaskTrace *trace = tracing(m);
        if (!trace || !trace->replay) {
            struct pollfd fds[2] = {{input ? input_fd(m) : -1, POLLIN, 0},
                                    {job ? job->fd : -1, 0, 0}};
            int status;
            do { status = poll(fds,job ? 2 : 1,idle ? -1 : 0); }
            while (status<0 && errno==EINTR);
            if (status<0) {
                if (job) rt_fail(m,ALLOCATION,job->start,job->end);
                rt_fail(m,INPUT_ERROR,t->read_start,t->read_end);
            }
            if (job && fds[1].revents) {
                if (fds[1].revents!=POLLHUP) rt_fail(m,ALLOCATION,job->start,job->end);
                events |= 1;
            }
            if (input && fds[0].revents) events |= 2;
        }
        if (trace) {
            unsigned flags = (job ? 1 : 0) | (input ? 2 : 0) | (idle ? 4 : 0);
            events = (unsigned)event(m,TRACE_POLL,t,job,flags,events,0,0,0,0);
        }
    }
    /* Existing runnable tasks and tied timers precede one reader, then
     * the pair owner. Only that owner may consume its private results. */
    if (t && (m->eof || (events&2))) {
        m->notified = t;
        unqueue_reader(m,t);
    }
    if (job && (events&1)) {
        require(m,job->owner->state==JOINING);
        job->ready = 1;
        enqueue(m,job->owner);
    }
}

static int complete_read(Machine *m, Task *t) {
    int present = 0;
    uint8_t byte = 0;
    if (t==m->notified) m->notified = NULL;
    TaskTrace *trace = tracing(m);
    if (!t->cancelled && (m->input || trace) && !m->eof) {
        uint64_t value = 0;
        if (!trace || !trace->replay) {
            ssize_t n;
            do {
                n = m->input>=3 ? tcp_input_byte(m->input,&byte) : read(input_fd(m),&byte,1);
            } while (n<0 && errno==EINTR);
            if (n<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) value = 257;
            else if (n<0) rt_fail(m,INPUT_ERROR,t->read_start,t->read_end);
            else value = n ? byte : 256;
        }
        if (trace) value = event(m,TRACE_READ,t,rt_pending_pair(m),8,value,0,0,t->read_start,t->read_end);
        if (value==257) {
            /* A nonblocking descriptor can lose readiness before dispatch.
             * Retry at the front of the wait queue, without resuming twice. */
            t->state = READING;
            t->next = m->readers;
            m->readers = t;
            if (!m->read_tail) m->read_tail = t;
            return 0;
        }
        if (value==256) m->eof = 1;
        else { byte = (uint8_t)value; present = 1; ++m->cursor; }
    } else if (!t->cancelled && !m->input && m->cursor<m->length) {
        present = 1;
        byte = m->script[m->cursor++];
    }
    t->read[0] = present;
    t->read[1] = byte;
    t->read = NULL;
    return 1;
}

void rt_start(Machine *m, uint64_t handle) {
    require(m,!m->root);
    m->root = (Task *)(uintptr_t)rt_spawn(m,handle);
}

/* Private trace mode for the borrowed descriptor reader and CPU pair.
 * The caller pins one version of the source and the trusted C100 policy
 * for a full run. The public scripted scheduler never enters this path. */
void rt_start_trace(Machine *m, uint64_t handle, TaskTrace *trace, uint64_t revision) {
    require(m,trace && trace->log && trace->validate && revision && !m->steps && !m->script);
    require(m,m->input==(trace->replay ? 0 : 1));
    TaskLog *log = trace->log;
    if (trace->replay) {
        require(m,log->version==1 && log->revision==revision && log->seed==m->rng &&
                  log->sealed==1 && log->count && log->count<=TRACE_EVENTS);
    } else {
        memset(log,0,sizeof *log);
        log->version = 1;
        log->revision = revision;
        log->seed = m->rng;
    }
    trace->cursor = 0;
    rt_start(m,handle);
    m->root->link.trace = trace;
}

/* One deterministic FIFO dispatch. Virtual time advances only when the
 * ready queue drains. Tied timers preserve registration order. */
int rt_step(Machine *m, uint64_t *out) {
    require(m,m->root != NULL);
retry:
    if (!m->head && m->timers) {
        m->now = m->timers->wake;
        while (m->timers && m->timers->wake == m->now) {
            Task *t = m->timers;
            m->timers = t->next;
            enqueue(m,t);
        }
    }
    notify_waiters(m);
    require(m,m->head && m->ready);
    m->choice = 0;
    if (m->rng && m->ready > 1) {
        /* Nonzero seeds perturb only the order among ready tasks. */
        m->rng ^= m->rng << 13;
        m->rng ^= m->rng >> 7;
        m->rng ^= m->rng << 17;
        m->choice = m->rng % m->ready;
    }
    Task *previous = NULL, *t = m->head;
    for (uint64_t i=0; i<m->choice && t; ++i) { previous=t; t=t->next; }
    require(m,t && t->state == READY);
    --m->ready;
    if (previous) previous->next=t->next;
    else m->head = t->next;
    if (!t->next) m->tail = previous;
    if (t->read && !complete_read(m,t)) goto retry;
    m->transition = "complete";
    t->next = NULL;
    t->state = RUNNING;
    ++m->steps;
    m->last_fn = t->fn;
    m->last_task = t->number;
    poll_task(m,t);
    PairWait *job = rt_pending_pair(m);
    if (job && job->owner==t) require(m,t->state==JOINING && !job->ready);
    if (t->state != RUNNING) return 0;
    t->state = COMPLETE;
    if (t == m->root) {
        require(m,!m->head && !m->timers && !m->readers && !m->notified && !job);
        if (tracing(m)) {
            require(m,t->resultsize==1);
            event(m,TRACE_END,NULL,NULL,0,t->cells[0],0,0,0,0);
            seal(m);
        }
        consume(m,t,out);
        m->root = NULL;
        return 1;
    }
    if (t->link.parent) {
        Task *parent = t->link.parent;
        require(m,parent->state == WAITING);
        consume(m,t,t->sink.destination);
        enqueue(m,parent);
    }
    return 0;
}

void rt_drive(Machine *m, uint64_t handle, uint64_t *out) {
    rt_start(m,handle);
    while (!rt_step(m,out)) {}
}
