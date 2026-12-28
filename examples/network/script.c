/* Deterministic fixture for program.c100, with the same typed bridge.
 * No network.c, descriptors, resolver, clock, sleeping or host threads.
 * One stream pair and two datagrams per exchange, loopback endpoints only. */
#ifdef C100_SCRIPT_DEADLINES
#include "deadline_host.c"
#else
#include "loopback.c"
#endif

enum { LISTENER, CLIENT, SERVER, FIRST, SECOND, SLOTS };
typedef struct {
    C100Endpoint local, from;
    uint64_t key;
    uint8_t bytes[8];
    size_t used;
    int open, eof, packet;
} ScriptSlot;

struct C100Net {
    uint64_t next, timer_id, target;
    unsigned grants, remaining;
    int cancelled, armed;
    ScriptSlot slots[SLOTS];
};

int c100_net_create(unsigned grants, C100Net **out) {
    if (!grants || (grants & ~(unsigned)C100_PROGRAM_GRANTS)) return EACCES;
    *out = calloc(1, sizeof **out);
    if (!*out) return ENOMEM;
    (*out)->grants = grants;
    return 0;
}

void c100_net_destroy(C100Net *net) { free(net); }
int c100_net_cancel(C100Net *net) { net->cancelled = 1; return 0; }
int c100_net_reset(C100Net *net) { net->armed = net->cancelled = 0; return 0; }

static int stopped(C100Net *n, C100Socket s) {
    return n->cancelled || (n->armed && n->target == s.key && !n->remaining);
}

/* A wait without progress consumes virtual milliseconds. A timer runs
 * during waits on other sockets, but only cancels its own target. */
static int wait_error(C100Net *n, C100Socket s, unsigned ms) {
    if (ms > C100_NET_MAX_MS) return EINVAL;
    if (n->armed) n->remaining = ms >= n->remaining ? 0 : n->remaining - ms;
    if (stopped(n,s)) return ECANCELED;
    return ms ? ETIMEDOUT : EAGAIN;
}

static ScriptSlot *slot(C100Net *net, C100Socket s) {
    if (!net || net != s.owner) return NULL;
    ScriptSlot *p = &net->slots[s.key % SLOTS];
    return p->open && p->key == s.key ? p : NULL;
}

int c100_net_cancel_after(C100Net *n, C100Socket s, unsigned ms, C100Deadline *out) {
    if (!slot(n,s)) return EBADF;
    if (!(n->grants & C100_NET_DEADLINE)) return EACCES;
    if (!out || !ms || ms > C100_NET_MAX_MS) return EINVAL;
    if (n->armed) return EBUSY;
    if (n->timer_id == UINT64_MAX) return EOVERFLOW;
    n->armed = 1;
    n->remaining = ms;
    n->target = s.key;
    *out = (C100Deadline){n,++n->timer_id};
    return 0;
}

int c100_net_clear(C100Net *n, C100Deadline token) {
    if (!n || n != token.owner || !n->armed || token.key != n->timer_id) return EBADF;
    n->armed = 0;
    return 0;
}

static int same(C100Endpoint a, C100Endpoint b) {
    return a.family == b.family && a.port == b.port && !memcmp(a.ip,b.ip,sizeof a.ip);
}

static int install(C100Net *n, int index, C100Endpoint local, C100Socket *out) {
    if (n->cancelled) return ECANCELED;
    unsigned need = index == CLIENT ? C100_NET_CLIENT :
                    index >= FIRST ? C100_NET_UDP : C100_NET_SERVER;
    need |= local.family == 4 ? C100_NET_IPV4 : C100_NET_IPV6;
    if ((n->grants & need) != need) return EACCES;
    if (n->slots[index].open) return EMFILE;
    if (n->next > UINT64_MAX - SLOTS) return EOVERFLOW;
    Endpoint addr = unpack_address(local);
    if (addr.field_high || (addr.field_family == 4 ? addr.field_low != 2130706433 :
        addr.field_family != 6 || addr.field_low != 1)) return EACCES;
    if (!local.port) local.port = (uint16_t)(31000 + index);
    n->slots[index] = (ScriptSlot){.open=1, .key=n->next+index, .local=local};
    n->next += SLOTS;
    *out = (C100Socket){n,n->slots[index].key};
    return 0;
}

int c100_net_listen(C100Net *n, C100Endpoint local, C100Socket *out) {
    return install(n,LISTENER,local,out);
}

int c100_net_local(C100Net *n, C100Socket s, C100Endpoint *out) {
    ScriptSlot *p = slot(n,s);
    if (!p) return EBADF;
    *out = p->local;
    return 0;
}

int c100_net_connect(C100Net *n, C100Endpoint peer, C100Socket *out) {
    if (!n->slots[LISTENER].open || !same(peer,n->slots[LISTENER].local)) return ECONNREFUSED;
    peer.port = 0;
    return install(n,CLIENT,peer,out);
}

int c100_net_connected(C100Net *n, C100Socket s, unsigned ms) {
    if (!slot(n,s) || s.key % SLOTS != CLIENT) return EBADF;
    return ms > C100_NET_MAX_MS ? EINVAL : stopped(n,s) ? ECANCELED : 0;
}

int c100_net_accept(C100Net *n, C100Socket s, unsigned ms, C100Socket *out, C100Endpoint *peer) {
    if (!slot(n,s) || s.key % SLOTS != LISTENER) return EBADF;
    if (ms > C100_NET_MAX_MS) return EINVAL;
    if (stopped(n,s)) return ECANCELED;
    if (!n->slots[CLIENT].open) return wait_error(n,s,ms);
    int error = install(n,SERVER,n->slots[LISTENER].local,out);
    if (!error) *peer = n->slots[CLIENT].local;
    return error;
}

static ScriptSlot *other(C100Net *n, C100Socket s) {
    unsigned i = s.key % SLOTS;
    if (!slot(n,s) || (i != CLIENT && i != SERVER)) return NULL;
    ScriptSlot *p = &n->slots[i == CLIENT ? SERVER : CLIENT];
    return p->open ? p : NULL;
}

int c100_net_write(C100Net *n, C100Socket s, const void *data, size_t size,
                   unsigned ms, size_t *count) {
    ScriptSlot *p = other(n,s);
    if (!p) return ENOTCONN;
    if (!size || ms > C100_NET_MAX_MS) return EINVAL;
    if (size > C100_NET_BYTES) return E2BIG;
    if (stopped(n,s)) return ECANCELED;
    if (p->eof) return EPIPE;
    if (p->used == sizeof p->bytes) return wait_error(n,s,ms);
    if (size > 2) size = 2;
    if (size > sizeof p->bytes - p->used) size = sizeof p->bytes - p->used;
    memcpy(p->bytes+p->used,data,size);
    p->used += size;
    *count = size;
    return 0;
}

int c100_net_read(C100Net *n, C100Socket s, void *buffer, size_t size,
                  unsigned ms, size_t *count) {
    ScriptSlot *p = slot(n,s);
    if (!p) return EBADF;
    if (!p->eof && !other(n,s)) return ENOTCONN;
    if (!size || ms > C100_NET_MAX_MS) return EINVAL;
    if (size > C100_NET_BYTES) return E2BIG;
    if (stopped(n,s)) return ECANCELED;
    if (!p->used && !p->eof) return wait_error(n,s,ms);
    if (size > 2) size = 2;
    if (size > p->used) size = p->used;
    memcpy(buffer,p->bytes,size);
    p->used -= size;
    memmove(p->bytes,p->bytes+size,p->used);
    *count = size;
    return 0;
}

int c100_net_shutdown_write(C100Net *n, C100Socket s) {
    ScriptSlot *p = other(n,s);
    if (!p) return ENOTCONN;
    p->eof = 1;
    return 0;
}

int c100_net_close(C100Net *n, C100Socket s) {
    ScriptSlot *p = slot(n,s);
    if (!p) return EBADF;
    if (n->armed && n->target == s.key) n->armed = 0;
    ScriptSlot *peer = other(n,s);
    if (peer) peer->eof = 1; /* Deliver queued bytes before EOF. */
    p->open = 0;
    return 0;
}

int c100_net_udp(C100Net *n, C100Endpoint local, C100Socket *out) {
    return install(n,n->slots[FIRST].open ? SECOND : FIRST,local,out);
}

int c100_net_send(C100Net *n, C100Socket s, C100Endpoint peer,
                  const void *data, size_t size, unsigned ms) {
    ScriptSlot *from = slot(n,s);
    if (!from || s.key % SLOTS < FIRST) return EBADF;
    if (ms > C100_NET_MAX_MS) return EINVAL;
    if (stopped(n,s)) return ECANCELED;
    ScriptSlot *p = &n->slots[s.key % SLOTS == FIRST ? SECOND : FIRST];
    if (!p->open || !same(peer,p->local)) return ECONNREFUSED;
    if (p->packet) return wait_error(n,s,ms);
    if (size > sizeof p->bytes) return EMSGSIZE;
    memcpy(p->bytes,data,size);
    p->packet = 1;
    p->used = size;
    p->from = from->local;
    return 0;
}

int c100_net_receive(C100Net *n, C100Socket s, void *buffer, size_t size, unsigned ms,
                     size_t *count, C100Endpoint *peer) {
    ScriptSlot *p = slot(n,s);
    if (!p || s.key % SLOTS < FIRST) return EBADF;
    if (!size || ms > C100_NET_MAX_MS) return EINVAL;
    if (size > C100_NET_DATAGRAM) return E2BIG;
    if (stopped(n,s)) return ECANCELED;
    if (!p->packet) return wait_error(n,s,ms);
    p->packet = 0;
    if (size < p->used) return EMSGSIZE;
    memcpy(buffer,p->bytes,p->used);
    *peer = p->from;
    *count = p->used;
    return 0;
}

int c100_net_address(const char *ip, unsigned port, C100Endpoint *out) {
    (void)ip; (void)port; (void)out;
    return ENOTSUP;
}

int c100_net_resolve(C100Net *n, const char *helper, const char *name,
                     unsigned family, unsigned port, unsigned ms,
                     C100Endpoint *out, size_t capacity, size_t *count) {
    (void)n; (void)helper; (void)name; (void)family; (void)port;
    (void)ms; (void)out; (void)capacity; (void)count;
    return ENOTSUP;
}
