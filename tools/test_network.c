/* Offline socket integration and resolver fixtures. Never contact other hosts. */
#define _GNU_SOURCE
#include "../runtime/network.h"
#include <arpa/inet.h>
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define OK(call) assert((call)==0)
enum { WAIT=5000, RIGHTS=C100_NET_IPV4|C100_NET_IPV6|C100_NET_CLIENT|
                         C100_NET_SERVER|C100_NET_UDP|C100_NET_DNS };
static const uint8_t request[]={5,'a','B',0,'z',255};
static const uint8_t expected[]={5,'A','B',0,'Z',255};

/* Force real short writes independent of per-machine TCP buffer sizes. */
static int fragment;
ssize_t __real_send(int, const void *, size_t, int);
ssize_t __wrap_send(int fd, const void *data, size_t n, int flags) {
    return __real_send(fd,data,fragment && n>2 ? 2 : n,flags);
}

static int fd_count(void) {
    DIR *dir=opendir("/proc/self/fd");
    assert(dir);
    int n=0;
    while (readdir(dir)) ++n;
    OK(closedir(dir));
    return n;
}

static void *cancel_later(void *context) {
    struct timespec delay={0,25000000};
    nanosleep(&delay,NULL);
    OK(c100_net_cancel(context));
    return NULL;
}

static C100Endpoint loop(unsigned family) {
    C100Endpoint e;
    OK(c100_net_address(family==4 ? "127.0.0.1" : "::1",0,&e));
    return e;
}

static void denied(void) {
    C100Net *n;
    C100Endpoint local=loop(4), out=local, remote;
    C100Socket handle={0};
    local.port=12345;
    OK(c100_net_address("192.0.2.1",12345,&remote));
    assert(c100_net_address("localhost",80,&out)==EINVAL);
    assert(c100_net_address("::1",65536,&out)==EINVAL);
    assert(c100_net_create(1u<<31,&n)==EINVAL);
    OK(c100_net_create(C100_NET_IPV4,&n));
    assert(c100_net_listen(n,local,&handle)==EACCES);
    assert(c100_net_connect(n,local,&handle)==EACCES);
    assert(c100_net_udp(n,local,&handle)==EACCES);
    size_t count=91;
    assert(c100_net_resolve(n,"/missing","localhost",4,80,1,&out,1,&count)==EACCES);
    assert(count==91 && !handle.owner);
    c100_net_destroy(n);
    OK(c100_net_create(C100_NET_SERVER,&n));
    assert(c100_net_listen(n,local,&handle)==EACCES);
    c100_net_destroy(n);
    OK(c100_net_create(RIGHTS,&n));
    /* Test external denial at bind only. No outgoing call uses a non-loopback IP. */
    assert(c100_net_udp(n,remote,&handle)==EACCES);
    assert(c100_net_listen(n,remote,&handle)==EACCES);
    assert(c100_net_resolve(n,"/missing","outside.test",4,80,1,&out,1,&count)==EACCES);
    c100_net_destroy(n);
}

static void limits(void) {
    C100Net *net, *other;
    OK(c100_net_create(RIGHTS,&net));
    OK(c100_net_create(RIGHTS,&other));
    C100Socket slots[C100_NET_SLOTS], extra={0};
    for (unsigned i=0; i<C100_NET_SLOTS; ++i) OK(c100_net_udp(net,loop(4),&slots[i]));
    assert(c100_net_udp(net,loop(4),&extra)==EMFILE && !extra.owner);
    assert(c100_net_close(other,slots[0])==EBADF);
    OK(c100_net_close(net,slots[0]));
    OK(c100_net_udp(net,loop(4),&extra));
    assert(c100_net_close(net,slots[0])==EBADF);
    OK(c100_net_cancel(net));
    OK(c100_net_close(net,extra));
    c100_net_destroy(net); /* includes every other live slot */
    c100_net_destroy(other);
}

static void filter(const uint8_t *data, size_t size, uint8_t *reply) {
    size_t n=0;
    int trap=-1;
    OK(c100_net_filter(data,size,reply,sizeof expected,&n,&trap));
    assert(n==sizeof expected && !trap && !memcmp(reply,expected,n));
}

static void scripts(void) {
    uint8_t out[sizeof expected];
    filter(request,sizeof request,out);
    size_t n=42;
    int trap=-1;
    assert(c100_net_filter(request,2,out,sizeof out,&n,&trap)==EBADMSG);
    assert(!trap && n==42 && !memcmp(out,expected,sizeof out));
    assert(c100_net_filter(request,C100_NET_BYTES+1,out,sizeof out,&n,&trap)==E2BIG);
}

static void datagrams(C100Net *net, unsigned family) {
    C100Socket a,b;
    C100Endpoint local=loop(family), destination, source;
    OK(c100_net_udp(net,local,&a));
    OK(c100_net_udp(net,local,&b));
    OK(c100_net_local(net,b,&destination));
    uint8_t data[sizeof request], reply[sizeof expected];
    size_t n=512;
    assert(c100_net_receive(net,b,data,sizeof data,0,&n,&source)==EAGAIN && n==512);
    OK(c100_net_send(net,a,destination,request,sizeof request,WAIT));
    OK(c100_net_cancel(net));
    assert(c100_net_receive(net,b,data,sizeof data,WAIT,&n,&source)==ECANCELED);
    OK(c100_net_reset(net));
    OK(c100_net_receive(net,b,data,sizeof data,WAIT,&n,&source));
    assert(source.family==family && source.port && n==sizeof request);
    filter(data,n,reply);
    OK(c100_net_send(net,b,source,reply,sizeof reply,WAIT));
    OK(c100_net_receive(net,a,data,sizeof data,WAIT,&n,&source));
    assert(n==sizeof expected && !memcmp(data,expected,n) && source.port==destination.port);
    assert(c100_net_send(net,a,destination,request,C100_NET_DATAGRAM+1,WAIT)==EMSGSIZE);
    OK(c100_net_send(net,a,destination,request,sizeof request,WAIT));
    n=85;
    assert(c100_net_receive(net,b,data,2,WAIT,&n,&source)==EMSGSIZE);
    assert(n==85 && !memcmp(data,expected,sizeof data));
    OK(c100_net_send(net,a,destination,NULL,0,WAIT));
    OK(c100_net_receive(net,b,data,sizeof data,WAIT,&n,&source));
    assert(!n);
    OK(c100_net_close(net,a));
    OK(c100_net_close(net,b));
}

static void transfer(C100Net *net, C100Socket writer, C100Socket reader,
                     const uint8_t *source, uint8_t *dest, size_t size) {
    fragment=1;
    for (size_t pos=0; pos<size;) {
        size_t n;
        OK(c100_net_write(net,writer,source+pos,size-pos,WAIT,&n));
        assert(n==2);
        pos+=n;
    }
    fragment=0;
    for (size_t pos=0; pos<size;) {
        size_t n;
        OK(c100_net_read(net,reader,dest+pos,1,WAIT,&n));
        assert(n==1);
        pos+=n;
    }
    assert(!memcmp(dest,source,size));
}

static void pair(C100Net *net, C100Socket listener, C100Endpoint addr, C100Socket *a, C100Socket *b) {
    C100Endpoint from;
    OK(c100_net_connect(net,addr,a));
    int err=c100_net_connected(net,*a,0);
    assert(!err || err==EAGAIN);
    OK(c100_net_connected(net,*a,WAIT));
    OK(c100_net_accept(net,listener,WAIT,b,&from));
    assert(from.family==addr.family && from.port!=0);
}

static void backpressure(C100Net *net, C100Socket listener, C100Endpoint addr) {
    C100Socket a,b;
    pair(net,listener,addr,&a,&b);
    static uint8_t block[C100_NET_BYTES];
    size_t n;
    assert(c100_net_write(net,a,block,sizeof block+1,0,&n)==E2BIG);
    int err=0;
    /* No reader. A finite kernel send queue must eventually stall. */
    for (unsigned i=0; !err && i<4096; ++i) {
        n=0;
        err=c100_net_write(net,a,block,sizeof block,0,&n);
        if (!err) assert(n && n<=sizeof block);
    }
    assert(err==EAGAIN && !n);
    OK(c100_net_cancel(net));
    assert(c100_net_write(net,a,block,sizeof block,WAIT,&n)==ECANCELED && !n);
    OK(c100_net_reset(net));
    OK(c100_net_close(net,b));
    OK(c100_net_close(net,a));
}

static void reset(C100Net *net, C100Socket listener, C100Endpoint addr) {
    int client=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC,0);
    assert(client>=0);
    struct sockaddr_in peer={.sin_family=AF_INET,.sin_port=htons(addr.port)};
    memcpy(&peer.sin_addr,addr.ip,4);
    OK(connect(client,(struct sockaddr *)&peer,sizeof peer));
    C100Socket reader;
    C100Endpoint remote;
    OK(c100_net_accept(net,listener,WAIT,&reader,&remote));
    struct linger reset={1,0};
    OK(setsockopt(client,SOL_SOCKET,SO_LINGER,&reset,sizeof reset));
    OK(close(client));
    uint8_t byte=7;
    size_t n=99;
    assert(c100_net_read(net,reader,&byte,1,WAIT,&n)==ECONNRESET && n==99 && byte==7);
    assert(c100_net_write(net,reader,&byte,1,WAIT,&n)==EPIPE && n==99);
    OK(c100_net_close(net,reader));
}

static void streams(C100Net *net, unsigned family) {
    C100Socket listener,a,b;
    C100Endpoint addr,remote;
    OK(c100_net_listen(net,loop(family),&listener));
    OK(c100_net_local(net,listener,&addr));
    assert(c100_net_accept(net,listener,0,&b,&remote)==EAGAIN);
    assert(c100_net_accept(net,listener,5,&b,&remote)==ETIMEDOUT);
    pair(net,listener,addr,&a,&b);
    uint8_t data[sizeof request], reply[sizeof expected];
    size_t n=51;
    assert(c100_net_read(net,b,data,sizeof data,C100_NET_MAX_MS+1,&n)==EINVAL);
    assert(c100_net_read(net,b,data,sizeof data,5,&n)==ETIMEDOUT && n==51);
    pthread_t canceller;
    OK(pthread_create(&canceller,NULL,cancel_later,net));
    assert(c100_net_read(net,b,data,sizeof data,WAIT,&n)==ECANCELED && n==51);
    OK(pthread_join(canceller,NULL));
    OK(c100_net_reset(net));
    OK(c100_net_write(net,a,request,1,WAIT,&n));
    OK(c100_net_cancel(net));
    OK(c100_net_cancel(net));
    assert(c100_net_read(net,b,data,1,WAIT,&n)==ECANCELED);
    OK(c100_net_reset(net));
    OK(c100_net_read(net,b,data,1,WAIT,&n));
    assert(n==1 && data[0]==request[0]);
    transfer(net,a,b,request,data,sizeof request);
    filter(data,sizeof data,reply);
    transfer(net,b,a,reply,data,sizeof reply);
    OK(c100_net_shutdown_write(net,a));
    OK(c100_net_read(net,b,data,1,WAIT,&n));
    assert(n==0);
    OK(c100_net_close(net,b));
    OK(c100_net_close(net,a));
    backpressure(net,listener,addr);
    if (family==4) reset(net,listener,addr);
    OK(c100_net_close(net,listener));
    int err=c100_net_connect(net,addr,&a);
    if (!err) {
        assert(c100_net_connected(net,a,WAIT)==ECONNREFUSED);
        OK(c100_net_close(net,a));
    } else assert(err==ECONNREFUSED);
}

/* The resolver fixtures run only as explicitly spawned child processes. */
static int fixture(const char *name) {
    if (getenv("C100_TEST_LEAK") || fcntl(70,F_GETFD)!=-1 || errno!=EBADF) return 2;
    if (!strcmp(name,"block.test")) { for (;;) pause(); }
    if (!strcmp(name,"wrong.test")) { puts("invalid"); return 0; }
    if (!strcmp(name,"absent.test")) return 3;
    puts("C100-DNS-1");
    if (!strcmp(name,"localhost")) puts("192.0.2.1");
    else puts("127.0.0.1\n127.0.0.2");
    return 0;
}

static void resolver(C100Net *net, const char *helper, const char *fixture_path) {
    C100Endpoint out[2];
    size_t n=0;
    for (unsigned family=4; family<=6; family+=2) {
        OK(c100_net_resolve(net,helper,"localhost",family,80,WAIT,out,2,&n));
        assert(n==1 && out[0].family==family && out[0].port==80);
        assert(!memcmp(out[0].ip,loop(family).ip,16));
    }
    assert(c100_net_resolve(net,fixture_path,"localhost",4,80,WAIT,out,2,&n)==EACCES);
    assert(c100_net_resolve(net,"relative","localhost",4,80,WAIT,out,2,&n)==EINVAL);
    assert(c100_net_resolve(net,"/missing/resolver","localhost",4,80,WAIT,out,2,&n)==ENOENT);
    C100Net *dns;
    OK(c100_net_create(C100_NET_DNS|C100_NET_EXTERNAL|C100_NET_IPV4,&dns));
    assert(c100_net_resolve(dns,fixture_path,".bad",4,80,WAIT,out,2,&n)==EINVAL);
    OK(setenv("C100_TEST_LEAK","marker",1));
    int sentinel=fcntl(STDOUT_FILENO,F_DUPFD,70);
    assert(sentinel==70);
    OK(c100_net_resolve(dns,fixture_path,"records.test",4,80,WAIT,out,2,&n));
    OK(close(sentinel));
    assert(n==2 && out[1].ip[3]==2);
    n=200;
    assert(c100_net_resolve(dns,fixture_path,"records.test",4,80,WAIT,out,1,&n)==ENOSPC);
    assert(c100_net_resolve(dns,fixture_path,"wrong.test",4,80,WAIT,out,2,&n)==EPROTO);
    assert(c100_net_resolve(dns,fixture_path,"absent.test",4,80,WAIT,out,2,&n)==ENOENT);
    assert(c100_net_resolve(dns,fixture_path,"block.test",4,80,30,out,2,&n)==ETIMEDOUT);
    pthread_t thread;
    OK(pthread_create(&thread,NULL,cancel_later,dns));
    assert(c100_net_resolve(dns,fixture_path,"block.test",4,80,WAIT,out,2,&n)==ECANCELED);
    OK(pthread_join(thread,NULL));
    assert(n==200 && out[1].ip[3]==2);
    assert(waitpid(-1,NULL,WNOHANG)==-1 && errno==ECHILD);
    c100_net_destroy(dns);
}

int main(int argc, char **argv) {
    if (argc==3) return fixture(argv[2]);
    assert(argc==2);
    int before=fd_count();
    denied();
    limits();
    scripts();
    C100Net *net;
    OK(c100_net_create(RIGHTS,&net));
    resolver(net,argv[1],argv[0]);
    for (unsigned family=4; family<=6; family+=2) {
        streams(net,family);
        datagrams(net,family);
    }
    c100_net_destroy(net);
    assert(fd_count()==before);
    puts("Network adapter passed scripted and loopback checks");
    return 0;
}
