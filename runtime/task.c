#include "task.h"
#include <string.h>

typedef enum { INITIAL, COLD, READY, RUNNING, WAITING, SLEEPING, COMPLETE } State;
struct Task {
    Task *next, *parent;
    Poll poll;
    State state;
    unsigned fn, pc, resultsize;
    uint64_t number, wake;
    uint64_t *destination, *read;
    int cancelled;
    uint64_t cells[]; /* result followed by persistent local slots */
};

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

static void poll(Machine *m, Task *t) {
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
    poll(m,t); /* snapshot parameters and check requires exactly once */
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
    require(m,child && !child->parent && parent->state == RUNNING && child != parent);
    if (child->state == COMPLETE) {
        consume(m,child,out);
        return 1;
    }
    if (child->state == COLD) enqueue(m,child);
    m->transition = "await";
    parent->state = WAITING;
    parent->pc = resume;
    child->parent = parent;
    child->destination = out;
    return 0;
}

void rt_cancel(Machine *m, uint64_t handle) {
    Task *child = (Task *)(uintptr_t)handle;
    require(m,child && child != m->current && !child->parent);
    if (child->state == COMPLETE || child->cancelled) return;
    child->cancelled = 1;
    ++m->cancellations;
    /* Cancellation is a request. Unlink the old timer before making the
     * child ready, never drop the frame or bypass a normal return. */
    if (child->state == SLEEPING) {
        Task **at = &m->timers;
        while (*at && *at != child) at = &(*at)->next;
        require(m,*at != NULL);
        *at = child->next;
        enqueue(m,child);
    }
}

uint64_t rt_cancelled(Machine *m) { return m->current->cancelled; }

void rt_script(Machine *m, const uint8_t *bytes, uint64_t length) {
    m->script = bytes;
    m->length = length;
    m->cursor = 0;
}

void rt_read_byte(Machine *m, unsigned resume, uint64_t *out) {
    Task *t = m->current;
    require(m,t->state == RUNNING && !t->read);
    t->read = out;
    t->pc = resume;
    m->transition = "read";
    enqueue(m,t);
}

void rt_start(Machine *m, uint64_t handle) {
    require(m,!m->root);
    m->root = (Task *)(uintptr_t)rt_spawn(m,handle);
}

/* One deterministic FIFO dispatch. Virtual time advances only when the
 * ready queue drains. Tied timers preserve registration order. */
int rt_step(Machine *m, uint64_t *out) {
    require(m,m->root != NULL);
    if (!m->head && m->timers) {
        m->now = m->timers->wake;
        while (m->timers && m->timers->wake == m->now) {
            Task *t = m->timers;
            m->timers = t->next;
            enqueue(m,t);
        }
    }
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
    for (uint64_t i=0; i<m->choice; ++i) { previous=t; t=t->next; }
    require(m,t->state == READY);
    --m->ready;
    if (previous) previous->next=t->next;
    else m->head = t->next;
    if (!t->next) m->tail = previous;
    if (t->read) {
        int has_byte = !t->cancelled && m->cursor < m->length;
        t->read[0] = has_byte;
        t->read[1] = has_byte ? m->script[m->cursor++] : 0;
        t->read = NULL;
    }
    m->transition = "complete";
    t->next = NULL;
    t->state = RUNNING;
    ++m->steps;
    m->last_fn = t->fn;
    m->last_task = t->number;
    poll(m,t);
    if (t->state != RUNNING) return 0;
    t->state = COMPLETE;
    if (t == m->root) {
        require(m,!m->head && !m->timers);
        consume(m,t,out);
        m->root = NULL;
        return 1;
    }
    if (t->parent) {
        Task *parent = t->parent;
        require(m,parent->state == WAITING);
        consume(m,t,t->destination);
        enqueue(m,parent);
    }
    return 0;
}

void rt_drive(Machine *m, uint64_t handle, uint64_t *out) {
    rt_start(m,handle);
    while (!rt_step(m,out)) {}
}
