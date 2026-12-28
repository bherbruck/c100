/* Observe real timerfd waits and inject failures at the host boundaries. */
#define _GNU_SOURCE
#include "../runtime/network.h"
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>

#define OK(call) assert((call)==0)
enum { RIGHTS=C100_NET_IPV4|C100_NET_CLIENT|C100_NET_SERVER|C100_NET_UDP|C100_NET_DEADLINE };
static int fail_create, fail_arm, fired, interrupt, stall_write, timer_fd;

int __real_timerfd_create(int, int);
int __real_timerfd_settime(int, int, const struct itimerspec *, struct itimerspec *);
int __real_poll(struct pollfd *, nfds_t, int);
#ifdef __GLIBC__
int __real___poll_chk(struct pollfd *, nfds_t, int, size_t);
#endif
int __wrap_timerfd_create(int clock, int flags) {
    assert(clock==CLOCK_MONOTONIC && flags==(TFD_NONBLOCK|TFD_CLOEXEC));
    if (fail_create) { errno=EMFILE; return -1; }
    timer_fd=__real_timerfd_create(clock,flags);
    return timer_fd;
}
int __wrap_timerfd_settime(int fd, int flags, const struct itimerspec *t, struct itimerspec *prev) {
    assert(fd==timer_fd && !flags && !t->it_interval.tv_sec && !t->it_interval.tv_nsec);
    if (fail_arm) { errno=EIO; return -1; }
    return __real_timerfd_settime(fd,flags,t,prev);
}
/* Optimized glibc builds may lower poll to __poll_chk. Observe both
 * symbols and pass the original object size to the checked entry point. */
static int observe_poll(struct pollfd *p, nfds_t n, int ms, int checked, size_t bytes) {
    int watching=n==3 && p[2].fd>=0;
    if (watching && interrupt && ms>0) {
        --interrupt;
        errno=EINTR;
        return -1;
    }
    int saved=-1;
    if (watching && stall_write && p[1].events==POLLOUT) {
        saved=p[1].fd;
        p[1].fd=-1;
    }
    int rc;
#ifdef __GLIBC__
    rc=checked ? __real___poll_chk(p,n,ms,bytes) : __real_poll(p,n,ms);
#else
    (void)checked;
    (void)bytes;
    rc=__real_poll(p,n,ms);
#endif
    if (saved>=0) p[1].fd=saved;
    if (rc>0 && watching && (p[2].revents&POLLIN)) ++fired;
    return rc;
}

int __wrap_poll(struct pollfd *p, nfds_t n, int ms) {
    return observe_poll(p,n,ms,0,0);
}
#ifdef __GLIBC__
int __wrap___poll_chk(struct pollfd *p, nfds_t n, int ms, size_t bytes) {
    assert(n<=bytes/sizeof *p);
    return observe_poll(p,n,ms,1,bytes);
}
#endif

static unsigned descriptors(void) {
    DIR *d=opendir("/proc/self/fd");
    assert(d);
    unsigned count=0;
    while (readdir(d)) ++count;
    OK(closedir(d));
    return count;
}

static C100Endpoint loop(void) {
    C100Endpoint ep;
    OK(c100_net_address("127.0.0.1",0,&ep));
    return ep;
}

static void expire(void) {
    struct timespec wait={0,10000000};
    while (nanosleep(&wait,&wait)) assert(errno==EINTR);
}

static void lifetime(void) {
    C100Net *net, *other;
    C100Socket a, b, old;
    C100Deadline token={0}, stale;
    OK(c100_net_create(RIGHTS,&net));
    OK(c100_net_create(RIGHTS,&other));
    OK(c100_net_udp(net,loop(),&a));
    OK(c100_net_udp(net,loop(),&b));
    unsigned base=descriptors();
    assert(c100_net_cancel_after(net,a,1,NULL)==EINVAL);
    assert(c100_net_cancel_after(net,a,UINT32_MAX,&token)==EINVAL);
    assert(c100_net_cancel_after(other,a,1,&token)==EBADF);
    fail_create=1;
    assert(c100_net_cancel_after(net,a,1,&token)==EMFILE);
    fail_create=0;
    fail_arm=1;
    assert(c100_net_cancel_after(net,a,1,&token)==EIO);
    fail_arm=0;
    assert(!token.owner && !token.key && descriptors()==base);

    /* File descriptor zero is valid. Failure to clear it must not be
     * hidden by a truth-value test on the descriptor number. */
    int saved=dup(0);
    assert(saved>=0);
    OK(close(0));
    OK(c100_net_cancel_after(net,a,60000,&token));
    assert(!timer_fd);
    assert(c100_net_clear(other,token)==EBADF);
    OK(c100_net_reset(net));
    assert(fcntl(0,F_GETFD)==-1 && errno==EBADF);
    assert(dup2(saved,0)==0);
    OK(close(saved));
    assert(c100_net_clear(net,token)==EBADF);

    uint8_t byte=44;
    size_t count=55;
    C100Endpoint peer=loop(), addr;
    OK(c100_net_local(net,a,&addr));
    OK(c100_net_cancel_after(net,a,10,&token));
    assert(descriptors()==base+1);
    assert(c100_net_cancel_after(net,b,100,&stale)==EBUSY);
    interrupt=3;
    assert(c100_net_receive(net,a,&byte,1,2000,&count,&peer)==ECANCELED);
    assert(!interrupt && fired==1 && byte==44 && count==55 && peer.port==0);
    OK(c100_net_send(net,b,addr,"x",1,1000));
    assert(c100_net_receive(net,a,&byte,1,0,&count,&peer)==ECANCELED);
    assert(byte==44 && count==55 && !peer.port);
    OK(c100_net_clear(net,token));
    OK(c100_net_receive(net,a,&byte,1,1000,&count,&peer));
    assert(byte=='x' && count==1 && peer.port);

    /* Both kernel notifications are ready before the first poll. */
    OK(c100_net_send(net,b,addr,"y",1,1000));
    OK(c100_net_cancel_after(net,a,1,&token));
    expire();
    assert(c100_net_receive(net,a,&byte,1,0,&count,&peer)==ECANCELED && byte=='x');
    OK(c100_net_clear(net,token));
    OK(c100_net_receive(net,a,&byte,1,0,&count,&peer));
    assert(byte=='y');

    /* Reuse both the slot and the numeric file descriptor. An earlier
     * deadline cannot cancel this socket, even after the old expiry. */
    old=a;
    OK(c100_net_cancel_after(net,old,5,&stale));
    OK(c100_net_close(net,old));
    OK(c100_net_udp(net,loop(),&a));
    assert(old.key!=a.key && old.key%C100_NET_SLOTS==a.key%C100_NET_SLOTS);
    OK(c100_net_cancel_after(net,a,60000,&token));
    assert(c100_net_clear(net,stale)==EBADF);
    assert(c100_net_receive(net,a,&byte,1,20,&count,&peer)==ETIMEDOUT);
    OK(c100_net_clear(net,token));

    for (unsigned i=0; i<512; ++i) {
        stale=token;
        OK(c100_net_cancel_after(net,a,1,&token));
        assert(c100_net_clear(net,stale)==EBADF);
        if (i%2) OK(c100_net_clear(net,token));
        else OK(c100_net_reset(net));
    }
    assert(descriptors()==base);
    OK(c100_net_cancel_after(net,a,5,&token));
    c100_net_destroy(net);
    OK(c100_net_udp(other,loop(),&a));
    assert(c100_net_receive(other,a,&byte,1,20,&count,&peer)==ETIMEDOUT);
    c100_net_destroy(other);
}

static void stream(const char *cert, const char *key) {
    C100Net *net;
    unsigned grants=RIGHTS;
#ifdef C100_NET_OPENSSL
    if (cert) grants|=C100_NET_TLS;
#else
    (void)key;
#endif
    OK(c100_net_create(grants,&net));
    C100Socket listener, client, server;
    C100Deadline timer;
    C100Endpoint local, peer;
    OK(c100_net_listen(net,loop(),&listener));
    OK(c100_net_local(net,listener,&local));
    OK(c100_net_connect(net,local,&client));
    OK(c100_net_connected(net,client,2000));
    OK(c100_net_accept(net,listener,2000,&server,&peer));
    OK(c100_net_close(net,listener));

    uint8_t byte=45;
    size_t count=23;
    if (!cert) {
        stall_write=1;
        OK(c100_net_cancel_after(net,client,3,&timer));
        assert(c100_net_write(net,client,&byte,1,1000,&count)==ECANCELED && count==23);
        assert(c100_net_connected(net,client,0)==ECANCELED);
        OK(c100_net_clear(net,timer));
        stall_write=0;
        assert(c100_net_read(net,server,&byte,1,0,&count)==EAGAIN && count==23);
    }
#ifdef C100_NET_OPENSSL
    if (cert) {
        OK(c100_net_tls_client(net,client,"localhost",cert));
        OK(c100_net_tls_server(net,server,cert,key));
        OK(c100_net_cancel_after(net,client,5,&timer));
        assert(c100_net_tls_handshake(net,client,2000)==ECANCELED);
        OK(c100_net_clear(net,timer));
        int a=EAGAIN, b=EAGAIN;
        for (unsigned i=0; (a || b) && i<500; ++i) {
            if (a) a=c100_net_tls_handshake(net,client,1);
            if (b) b=c100_net_tls_handshake(net,server,1);
            assert((!a || a==ETIMEDOUT || a==EAGAIN) && (!b || b==ETIMEDOUT || b==EAGAIN));
        }
        assert(!a && !b);
    }
#endif
    OK(c100_net_write(net,server,"abc",3,2000,&count));
    assert(count==3);
    OK(c100_net_read(net,client,&byte,1,2000,&count));
    assert(count==1 && byte=='a');
    OK(c100_net_cancel_after(net,client,2,&timer));
    expire();
    /* Also gate decrypted bytes buffered inside the TLS adapter. */
    assert(c100_net_read(net,client,&byte,1,0,&count)==ECANCELED && byte=='a');
    OK(c100_net_clear(net,timer));
    uint8_t rest[2];
    OK(c100_net_read(net,client,rest,2,2000,&count));
    assert(count==2 && !memcmp(rest,"bc",2));
#ifdef C100_NET_OPENSSL
    if (cert) {
        OK(c100_net_cancel_after(net,client,2,&timer));
        assert(c100_net_tls_shutdown(net,client,2000)==ECANCELED);
        OK(c100_net_clear(net,timer));
        OK(c100_net_tls_shutdown(net,server,2000));
        OK(c100_net_tls_shutdown(net,client,2000));
        assert(c100_net_cancel_after(net,client,1,&timer)==ENOTCONN);
    }
#endif
    c100_net_destroy(net);
}

int main(int argc, char **argv) {
    alarm(30);
    unsigned before=descriptors();
    lifetime();
    stream(NULL,NULL);
    if (argc==3) stream(argv[1],argv[2]);
    assert(before==descriptors());
    puts("Network deadline cancellation, signal retries, cleanup and reuse passed");
    return 0;
}
