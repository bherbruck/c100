#define _GNU_SOURCE
#include "network.h"
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdlib.h>
#include <string.h>
#include <sys/eventfd.h>
#include <sys/timerfd.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum State { VACANT, LISTENER, CONNECTING, STREAM, DATAGRAM, FAILED,
             NEGOTIATING, SECURE, CLOSING, CLOSED };
typedef struct {
    uint64_t key;
    enum State state;
    int fd;
    unsigned family;
#ifdef C100_NET_OPENSSL
    int used;
    struct Secure *tls;
#endif
} Slot;

#ifdef C100_NET_OPENSSL
static void tls_free(Slot *slot);
#endif

struct C100Net {
    unsigned grants;
    int cancel, timer;
    uint64_t next, timer_id, target;
    Slot slots[C100_NET_SLOTS];
    uint8_t packet[C100_NET_DATAGRAM];
};

int c100_net_create(unsigned grants, C100Net **out) {
    unsigned known=C100_NET_IPV4|C100_NET_IPV6|C100_NET_CLIENT|C100_NET_SERVER|
                   C100_NET_UDP|C100_NET_DNS|C100_NET_EXTERNAL|C100_NET_DEADLINE;
#ifdef C100_NET_OPENSSL
    known|=C100_NET_TLS;
#endif
    if (!out || (grants & ~known)) return EINVAL;
    C100Net *net=calloc(1,sizeof *net);
    if (!net) return ENOMEM;
    net->timer=-1;
    net->cancel=eventfd(0,EFD_CLOEXEC|EFD_NONBLOCK);
    if (net->cancel<0) {
        int err=errno;
        free(net);
        return err;
    }
    net->grants=grants;
    *out=net;
    return 0;
}

/* Waiting and lifetime changes run on the same owner. Closing the one-shot
 * timer removes the event source itself. No deferred callback or worker can
 * fire later against a recycled socket or context. */
static int drop_timer(C100Net *net) {
    int fd=net->timer;
    net->timer=-1;
    return fd>=0 && close(fd) ? errno : 0;
}

void c100_net_destroy(C100Net *net) {
    if (!net) return;
    drop_timer(net);
    for (unsigned i=0; i<C100_NET_SLOTS; ++i) {
        Slot *slot=&net->slots[i];
        if (slot->state!=VACANT) c100_net_close(net,(C100Socket){net,slot->key});
    }
    close(net->cancel);
    free(net);
}

int c100_net_cancel(C100Net *net) {
    if (!net) return EINVAL;
    int rc;
    do { rc=eventfd_write(net->cancel,1); } while (rc<0 && errno==EINTR);
    return rc<0 && errno!=EAGAIN ? errno : 0;
}

int c100_net_reset(C100Net *net) {
    if (!net) return EINVAL;
    eventfd_t ignored;
    int rc;
    do { rc=eventfd_read(net->cancel,&ignored); } while (rc<0 && errno==EINTR);
    return rc<0 && errno!=EAGAIN ? errno : drop_timer(net);
}

/* A timer is attached to a socket generation. Network-wide operations
 * (including DNS and slot acquisition) see only manual cancellation. */
static int socket_timer(const C100Net *net, int fd) {
    if (net->timer<0 || fd<0) return -1;
    const Slot *slot=&net->slots[net->target % C100_NET_SLOTS];
    return slot->state!=VACANT && slot->key==net->target && slot->fd==fd ? net->timer : -1;
}

static int cancelled(const C100Net *net, int fd) {
    struct pollfd p[2]={{net->cancel,POLLIN,0},{socket_timer(net,fd),POLLIN,0}};
    int rc;
    do { rc=poll(p,2,0); } while (rc<0 && errno==EINTR);
    return rc<0 ? errno : rc ? ECANCELED : 0;
}

static int deadline(unsigned ms, uint64_t *end) {
    if (ms>C100_NET_MAX_MS) return EINVAL;
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC,&now)) return errno;
    *end=(uint64_t)now.tv_sec*1000000000u+now.tv_nsec+(uint64_t)ms*1000000u;
    return 0;
}

/* Use a single deadline across signals, competing readiness and retries.
 * Cancellation wins over a simultaneously ready descriptor. */
static int wait_for(const C100Net *net, int fd, short events, uint64_t end) {
    struct pollfd p[3]={{net->cancel,POLLIN,0},{fd,events,0},{socket_timer(net,fd),POLLIN,0}};
    for (;;) {
        int timeout=0;
        if (end) {
            uint64_t now=0;
            int err=deadline(0,&now);
            if (err) return err;
            if (now>=end) return ETIMEDOUT;
            timeout=(int)((end-now+999999u)/1000000u);
        }
        int rc=poll(p,3,timeout);
        if (rc<0 && errno==EINTR && end) continue;
        if (rc<0) return errno;
        if (p[0].revents || p[2].revents) return ECANCELED;
        if (!rc) return end ? ETIMEDOUT : EAGAIN;
        return p[1].revents&POLLNVAL ? EBADF : 0;
    }
}

static int ready(const C100Net *net, int fd, short events, unsigned ms) {
    if (!ms) return wait_for(net,fd,events,0);
    uint64_t end=0;
    int err=deadline(ms,&end);
    return err ? err : wait_for(net,fd,events,end);
}

static int grant(const C100Net *net, unsigned family, unsigned right) {
    if (!net || (family!=4 && family!=6)) return EINVAL;
    unsigned need=right | (family==4 ? C100_NET_IPV4 : C100_NET_IPV6);
    return (net->grants & need)==need ? 0 : EACCES;
}

static int allowed(C100Net *net, C100Endpoint endpoint, unsigned right) {
    int err=grant(net,endpoint.family,right);
    if (err) return err;
    if (net->grants & C100_NET_EXTERNAL) return 0;
    static const uint8_t loop6[16]={ [15]=1 };
    int local=endpoint.family==4 ? endpoint.ip[0]==127 : !memcmp(endpoint.ip,loop6,16);
    return local ? 0 : EACCES;
}

static int vacant(C100Net *net, Slot **out) {
    int err=cancelled(net,-1);
    if (err) return err;
    if (net->next>UINT64_MAX-C100_NET_SLOTS) return EOVERFLOW;
    for (unsigned i=0; i<C100_NET_SLOTS; ++i) {
        if (net->slots[i].state==VACANT) {
            *out=&net->slots[i];
            return 0;
        }
    }
    return EMFILE;
}

static void install(C100Net *net, Slot *slot, int fd, unsigned family,
                    enum State state, C100Socket *out) {
    uint64_t key=net->next+(unsigned)(slot-net->slots);
    net->next+=C100_NET_SLOTS;
    *slot=(Slot){.key=key,.state=state,.fd=fd,.family=family};
    *out=(C100Socket){net,key};
}

static Slot *lookup(C100Net *net, C100Socket s) {
    if (!net || net!=s.owner) return NULL;
    Slot *slot=&net->slots[s.key % C100_NET_SLOTS];
    return slot->state!=VACANT && slot->key==s.key ? slot : NULL;
}

int c100_net_cancel_after(C100Net *net, C100Socket s, unsigned ms, C100Deadline *out) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (!(net->grants&C100_NET_DEADLINE)) return EACCES;
    if (!out || !ms || ms>C100_NET_MAX_MS) return EINVAL;
    if (slot->state==FAILED || slot->state==CLOSED) return ENOTCONN;
    if (net->timer>=0) return EBUSY;
    if (net->timer_id==UINT64_MAX) return EOVERFLOW;
    int fd=timerfd_create(CLOCK_MONOTONIC,TFD_NONBLOCK|TFD_CLOEXEC);
    if (fd<0) return errno;
    struct itimerspec when={.it_value={ms/1000,(long)(ms%1000)*1000000}};
    if (timerfd_settime(fd,0,&when,NULL)) {
        int error=errno;
        close(fd);
        return error;
    }
    net->target=s.key;
    net->timer=fd;
    *out=(C100Deadline){net,++net->timer_id};
    return 0;
}

int c100_net_clear(C100Net *net, C100Deadline token) {
    if (!net || net!=token.owner || net->timer<0 || token.key!=net->timer_id) return EBADF;
    return drop_timer(net);
}

int c100_net_close(C100Net *net, C100Socket s) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
#ifdef C100_NET_OPENSSL
    tls_free(slot);
#endif
    int error=net->timer>=0 && net->target==s.key ? drop_timer(net) : 0;
    slot->state=VACANT;
    return close(slot->fd) ? errno : error;
}

int c100_net_address(const char *ip, unsigned port, C100Endpoint *out) {
    if (!ip || port>65535 || !out || strnlen(ip,INET6_ADDRSTRLEN)>=INET6_ADDRSTRLEN)
        return EINVAL;
    C100Endpoint address={.port=(uint16_t)port};
    if (inet_pton(AF_INET,ip,address.ip)==1) address.family=4;
    else if (inet_pton(AF_INET6,ip,address.ip)==1) address.family=6;
    else return EINVAL;
    *out=address;
    return 0;
}

typedef union {
    struct sockaddr address;
    struct sockaddr_in v4;
    struct sockaddr_in6 v6;
} Address;

static socklen_t encode(C100Endpoint src, Address *dst) {
    memset(dst,0,sizeof *dst);
    if (src.family==4) {
        dst->v4.sin_family=AF_INET;
        dst->v4.sin_port=htons(src.port);
        memcpy(&dst->v4.sin_addr,src.ip,4);
        return sizeof dst->v4;
    }
    dst->v6.sin6_family=AF_INET6;
    dst->v6.sin6_port=htons(src.port);
    memcpy(&dst->v6.sin6_addr,src.ip,16);
    return sizeof dst->v6;
}

static C100Endpoint decode(const Address *src) {
    C100Endpoint dst={0};
    if (src->address.sa_family==AF_INET) {
        dst.family=4;
        dst.port=ntohs(src->v4.sin_port);
        memcpy(dst.ip,&src->v4.sin_addr,4);
    } else if (src->address.sa_family==AF_INET6) {
        dst.family=6;
        dst.port=ntohs(src->v6.sin6_port);
        memcpy(dst.ip,&src->v6.sin6_addr,16);
    }
    return dst;
}

int c100_net_local(C100Net *net, C100Socket s, C100Endpoint *out) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (!out) return EINVAL;
    Address address;
    socklen_t length=sizeof address;
    if (getsockname(slot->fd,&address.address,&length)) return errno;
    *out=decode(&address);
    return 0;
}

static int open_socket(C100Net *net, C100Endpoint endpoint, enum State state, C100Socket *out) {
    if (!out || (state==CONNECTING && !endpoint.port)) return EINVAL;
    unsigned right=state==CONNECTING ? C100_NET_CLIENT :
                   state==LISTENER ? C100_NET_SERVER : C100_NET_UDP;
    int err=allowed(net,endpoint,right);
    if (err) return err;
    Slot *slot;
    if ((err=vacant(net,&slot))) return err;
    int type=state==DATAGRAM ? SOCK_DGRAM : SOCK_STREAM;
    int fd=socket(endpoint.family==4 ? AF_INET : AF_INET6,type|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    if (fd<0) return errno;
    const int on=1;
    Address address;
    socklen_t length=encode(endpoint,&address);
    if (endpoint.family==6 && setsockopt(fd,IPPROTO_IPV6,IPV6_V6ONLY,&on,sizeof on))
        err=errno;
    else if (state==CONNECTING) {
        if (!connect(fd,&address.address,length)) state=STREAM;
        else if (errno!=EINPROGRESS) err=errno;
    } else if (bind(fd,&address.address,length) ||
               (state==LISTENER && listen(fd,C100_NET_SLOTS))) err=errno;
    if (err) { close(fd); return err; }
    install(net,slot,fd,endpoint.family,state,out);
    return 0;
}

int c100_net_connect(C100Net *net, C100Endpoint peer, C100Socket *out) {
    return open_socket(net,peer,CONNECTING,out);
}

int c100_net_listen(C100Net *net, C100Endpoint local, C100Socket *out) {
    return open_socket(net,local,LISTENER,out);
}

int c100_net_udp(C100Net *net, C100Endpoint local, C100Socket *out) {
    return open_socket(net,local,DATAGRAM,out);
}

int c100_net_connected(C100Net *net, C100Socket s, unsigned ms) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (ms>C100_NET_MAX_MS) return EINVAL;
    if (slot->state==STREAM) return cancelled(net,slot->fd);
    if (slot->state!=CONNECTING) return ENOTCONN;
    int err=ready(net,slot->fd,POLLOUT,ms);
    if (err) return err;
    socklen_t n=sizeof err;
    if (getsockopt(slot->fd,SOL_SOCKET,SO_ERROR,&err,&n)) err=errno;
    slot->state=err ? FAILED : STREAM;
    return err;
}

int c100_net_accept(C100Net *net, C100Socket s, unsigned ms, C100Socket *out,
                    C100Endpoint *peer) {
    Slot *listener=lookup(net,s), *slot;
    if (!listener) return EBADF;
    if (listener->state!=LISTENER || !out || !peer) return EINVAL;
    int err=vacant(net,&slot);
    if (err || (err=ready(net,listener->fd,POLLIN,ms))) return err;
    Address address;
    socklen_t length=sizeof address;
    int fd=accept4(listener->fd,&address.address,&length,SOCK_NONBLOCK|SOCK_CLOEXEC);
    if (fd<0) return errno;
    C100Endpoint remote=decode(&address);
    if ((err=allowed(net,remote,C100_NET_SERVER))) { close(fd); return err; }
    install(net,slot,fd,remote.family,STREAM,out);
    *peer=remote;
    return 0;
}

#ifdef C100_NET_OPENSSL
static int valid_name(const char *name);
#include "network_tls.h"
#endif

int c100_net_shutdown_write(C100Net *net, C100Socket s) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state!=STREAM) return ENOTCONN;
#ifdef C100_NET_OPENSSL
    slot->used=1;
#endif
    return shutdown(slot->fd,SHUT_WR) ? errno : 0;
}

int c100_net_read(C100Net *net, C100Socket s, void *buffer,
                  size_t capacity, unsigned ms, size_t *count) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (!buffer || !capacity || !count) return EINVAL;
    if (capacity>C100_NET_BYTES) return E2BIG;
#ifdef C100_NET_OPENSSL
    if (slot->state==SECURE) return tls_read(net,slot,buffer,capacity,ms,count);
    if (slot->state==STREAM) slot->used=1;
#endif
    if (slot->state!=STREAM) return ENOTCONN;
    int err=ready(net,slot->fd,POLLIN,ms);
    if (err) return err;
    ssize_t n=recv(slot->fd,buffer,capacity,MSG_DONTWAIT);
    if (n<0) return errno;
    *count=(size_t)n;
    return 0;
}

int c100_net_write(C100Net *net, C100Socket s, const void *data,
                   size_t size, unsigned ms, size_t *count) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (!data || !size || !count) return EINVAL;
    if (size>C100_NET_BYTES) return E2BIG;
#ifdef C100_NET_OPENSSL
    if (slot->state==SECURE) return tls_write(net,slot,data,size,ms,count);
    if (slot->state==STREAM) slot->used=1;
#endif
    if (slot->state!=STREAM) return ENOTCONN;
    int err=ready(net,slot->fd,POLLOUT,ms);
    if (err) return err;
    ssize_t n=send(slot->fd,data,size,MSG_DONTWAIT|MSG_NOSIGNAL);
    if (n<0) return errno;
    if (!n) return EPIPE;
    *count=(size_t)n;
    return 0;
}

int c100_net_send(C100Net *net, C100Socket s, C100Endpoint peer,
                  const void *data, size_t size, unsigned ms) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state!=DATAGRAM || (!data && size) || !peer.port || peer.family!=slot->family)
        return EINVAL;
    if (size>C100_NET_DATAGRAM) return EMSGSIZE;
    int err=allowed(net,peer,C100_NET_UDP);
    if (err || (err=ready(net,slot->fd,POLLOUT,ms))) return err;
    Address address;
    socklen_t length=encode(peer,&address);
    ssize_t n=sendto(slot->fd,data,size,MSG_DONTWAIT|MSG_NOSIGNAL,&address.address,length);
    return n<0 ? errno : (size_t)n==size ? 0 : EIO;
}

int c100_net_receive(C100Net *net, C100Socket s, void *buffer,
                     size_t capacity, unsigned ms, size_t *count, C100Endpoint *peer) {
    Slot *slot=lookup(net,s);
    if (!slot) return EBADF;
    if (slot->state!=DATAGRAM || !buffer || !capacity || !count || !peer) return EINVAL;
    if (capacity>C100_NET_DATAGRAM) return E2BIG;
    int err=ready(net,slot->fd,POLLIN,ms);
    if (err) return err;
    Address address;
    socklen_t length=sizeof address;
    ssize_t n=recvfrom(slot->fd,net->packet,capacity,MSG_DONTWAIT|MSG_TRUNC,&address.address,&length);
    if (n<0) return errno;
    if ((size_t)n>capacity) return EMSGSIZE;
    C100Endpoint remote=decode(&address);
    if ((err=allowed(net,remote,C100_NET_UDP))) return err;
    memcpy(buffer,net->packet,(size_t)n);
    *count=(size_t)n;
    *peer=remote;
    return 0;
}

/* NSS and DNS can block inside libc. Use an explicit helper instead of
 * leaving an unbounded resolver thread alive after the caller times out.
 * The complete answer is smaller than PIPE_BUF. Wait on its pidfd, then
 * validate one complete answer before publishing anything. */
static int valid_name(const char *name) {
    if (!name || !*name || strnlen(name,254)>253) return 0;
    size_t label=0;
    for (const char *p=name; *p; ++p) {
        unsigned char c=(unsigned char)*p;
        if (c=='.') {
            if (!label || p[-1]=='-') return 0;
            label=0;
            continue;
        }
        if (!(c>='a' && c<='z') && !(c>='A' && c<='Z') &&
            !(c>='0' && c<='9') && !(c=='-' && label)) return 0;
        if (++label>63 || (c=='-' && !p[1])) return 0;
    }
    return 1;
}

static int resolver_process(const char *helper, const char *name, unsigned family,
                            int output, pid_t *child) {
    char *args[]={(char *)helper,family==4 ? "4" : "6",(char *)name,NULL};
    char *env[]={"LC_ALL=C",NULL};
    posix_spawn_file_actions_t files;
    posix_spawnattr_t attrs;
    int err=posix_spawn_file_actions_init(&files);
    if (err) return err;
    err=posix_spawnattr_init(&attrs);
    if (!err) {
        err=posix_spawn_file_actions_adddup2(&files,output,STDOUT_FILENO);
        if (!err) err=posix_spawn_file_actions_addopen(&files,0,"/dev/null",O_RDONLY,0);
        if (!err) err=posix_spawn_file_actions_addopen(&files,2,"/dev/null",O_WRONLY,0);
        if (!err) err=posix_spawn_file_actions_addclosefrom_np(&files,3);
        if (!err) err=posix_spawnattr_setpgroup(&attrs,0);
        if (!err) err=posix_spawnattr_setflags(&attrs,POSIX_SPAWN_SETPGROUP);
        if (!err) err=posix_spawn(child,helper,&files,&attrs,args,env);
        posix_spawnattr_destroy(&attrs);
    }
    posix_spawn_file_actions_destroy(&files);
    return err;
}

static int collect(C100Net *net, pid_t child, uint64_t end) {
    int pidfd=(int)syscall(SYS_pidfd_open,child,0);
    int err=pidfd<0 ? errno : wait_for(net,pidfd,POLLIN,end);
    int status;
    pid_t got=0;
    if (err) {
        /* Only signal a process group while we still own its leader. */
        do { got=waitpid(child,&status,WNOHANG); } while (got<0 && errno==EINTR);
        if (!got) {
            kill(-child,SIGKILL);
            kill(child,SIGKILL);
        }
    }
    if (pidfd>=0) close(pidfd);
    if (!got) {
        do { got=waitpid(child,&status,0); } while (got<0 && errno==EINTR);
    }
    if (got<0) return errno;
    if (err) return err;
    if (!WIFEXITED(status)) return EIO;
    switch (WEXITSTATUS(status)) {
    case 0: return 0;
    case 3: return ENOENT;
    case 4: return EAGAIN;
    case 5: return EOVERFLOW;
    default: return EIO;
    }
}

static int answers(C100Net *net, int input, unsigned family, unsigned port,
                   C100Endpoint *out, size_t capacity, size_t *count) {
    char text[1024];
    ssize_t n=read(input,text,sizeof text);
    if (n<=0 || n>=(ssize_t)sizeof text || text[n-1]!='\n' || memchr(text,0,(size_t)n))
        return EPROTO;
    char extra;
    if (read(input,&extra,1)!=0) return EPROTO;
    text[n]=0;
    const char header[]="C100-DNS-1\n";
    if (strncmp(text,header,sizeof header-1)) return EPROTO;
    C100Endpoint result[C100_NET_ANSWERS];
    size_t used=0;
    char *p=text+sizeof header-1;
    while (*p) {
        char *stop=strchr(p,'\n');
        if (!stop || used==C100_NET_ANSWERS) return EPROTO;
        *stop=0;
        if (c100_net_address(p,port,&result[used]) || result[used].family!=family) return EPROTO;
        int err=allowed(net,result[used],C100_NET_DNS);
        if (err) return err;
        ++used;
        p=stop+1;
    }
    if (!used) return EPROTO;
    if (used>capacity) return ENOSPC;
    memcpy(out,result,used*sizeof *out);
    *count=used;
    return 0;
}

int c100_net_resolve(C100Net *net, const char *helper, const char *name,
                     unsigned family, unsigned port, unsigned ms,
                     C100Endpoint *out, size_t capacity, size_t *count) {
    int err=grant(net,family,C100_NET_DNS);
    if (err) return err;
    if (!helper || *helper!='/' || strnlen(helper,PATH_MAX)>=PATH_MAX || !valid_name(name) ||
        !out || !count || !capacity || capacity>C100_NET_ANSWERS || port>65535) return EINVAL;
    if (!(net->grants & C100_NET_EXTERNAL) && strcmp(name,"localhost")) return EACCES;
    uint64_t end=0;
    if ((err=deadline(ms,&end)) || (err=cancelled(net,-1))) return err;
    if (!ms) return EAGAIN;
    int pipefd[2];
    if (pipe2(pipefd,O_CLOEXEC|O_NONBLOCK)) return errno;
    pid_t child;
    err=resolver_process(helper,name,family,pipefd[1],&child);
    close(pipefd[1]);
    if (!err) err=collect(net,child,end);
    if (!err) err=answers(net,pipefd[0],family,port,out,capacity,count);
    close(pipefd[0]);
    return err;
}
