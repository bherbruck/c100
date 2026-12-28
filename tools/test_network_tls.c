#define _POSIX_C_SOURCE 200809L
#include "../runtime/network.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

#define OK(call) assert((call)==0)
enum { GRANTS=C100_NET_CLIENT|C100_NET_SERVER|C100_NET_IPV4|C100_NET_TLS, WAIT=5000 };
typedef struct { C100Net *net; C100Socket client, server; } Pair;
static const char *ca, *untrusted, *chain, *key, *bad_key, *version;

static Pair pair(unsigned grants) {
    Pair p;
    C100Endpoint addr;
    C100Socket listener;
    OK(c100_net_create(grants,&p.net));
    OK(c100_net_address("127.0.0.1",0,&addr));
    OK(c100_net_listen(p.net,addr,&listener));
    OK(c100_net_local(p.net,listener,&addr));
    OK(c100_net_connect(p.net,addr,&p.client));
    OK(c100_net_connected(p.net,p.client,WAIT));
    OK(c100_net_accept(p.net,listener,WAIT,&p.server,&addr));
    OK(c100_net_close(p.net,listener));
    return p;
}

static void blocked(Pair p, C100Socket socket) {
    uint8_t b=39;
    size_t n=17;
    assert(!c100_net_tls_protocol(p.net,socket));
    assert(c100_net_write(p.net,socket,&b,1,0,&n)==ENOTCONN);
    assert(c100_net_read(p.net,socket,&b,1,0,&n)==ENOTCONN);
    assert(c100_net_shutdown_write(p.net,socket)==ENOTCONN);
    assert(b==39 && n==17);
}

static int handshake(Pair p) {
    int client=EAGAIN, server=EAGAIN;
    for (int i=0; i<WAIT; ++i) {
        if (client) client=c100_net_tls_handshake(p.net,p.client,0);
        if (client && client!=EAGAIN) return client;
        if (server) server=c100_net_tls_handshake(p.net,p.server,0);
        if (server && server!=EAGAIN) return server;
        if (!client && !server) return 0;
        struct timespec delay={0,1000000};
        nanosleep(&delay,NULL);
    }
    return ETIMEDOUT;
}

static void credentials(void) {
    Pair p=pair(GRANTS & ~C100_NET_TLS);
    assert(c100_net_tls_client(p.net,p.client,"localhost",ca)==EACCES);
    blocked(p,p.client);
    c100_net_destroy(p.net);

    p=pair(GRANTS);
    assert(c100_net_tls_client(p.net,p.client,"",ca)==EINVAL);
    assert(c100_net_tls_server(p.net,p.server,chain,bad_key)==EINVAL);
    blocked(p,p.client);
    blocked(p,p.server);
    c100_net_destroy(p.net);

    p=pair(GRANTS);
    size_t n;
    OK(c100_net_write(p.net,p.client,"!",1,WAIT,&n));
    assert(c100_net_tls_client(p.net,p.client,"localhost",ca)==EINVAL);
    blocked(p,p.client);
    c100_net_destroy(p.net);

    p=pair(GRANTS);
    OK(c100_net_tls_client(p.net,p.client,"localhost",ca));
    OK(c100_net_write(p.net,p.server,"Not a TLS peer",14,WAIT,&n));
    assert(c100_net_tls_handshake(p.net,p.client,WAIT)==EPROTO);
    blocked(p,p.client);
    c100_net_destroy(p.net);
}

static void reject_peer(const char *identity, const char *authority) {
    Pair p=pair(GRANTS);
    OK(c100_net_tls_client(p.net,p.client,identity,authority));
    OK(c100_net_tls_server(p.net,p.server,chain,key));
    assert(handshake(p)==EACCES);
    blocked(p,p.client);
    assert(c100_net_tls_client(p.net,p.client,"localhost",ca)==ENOTCONN);
    c100_net_destroy(p.net);
}

static Pair secure(const char *identity, const char *authority) {
    Pair p=pair(GRANTS);
    OK(c100_net_tls_client(p.net,p.client,identity,authority));
    assert(c100_net_tls_handshake(p.net,p.client,10)==ETIMEDOUT);
    blocked(p,p.client);
    OK(c100_net_cancel(p.net));
    assert(c100_net_tls_handshake(p.net,p.client,WAIT)==ECANCELED);
    OK(c100_net_reset(p.net));
    OK(c100_net_tls_server(p.net,p.server,chain,key));
    OK(handshake(p));
    assert(!strcmp(c100_net_tls_protocol(p.net,p.client),version));
    assert(!strcmp(c100_net_tls_protocol(p.net,p.server),version));
    return p;
}

static void exchange(void) {
    Pair p=secure("localhost",NULL); /* explicit test process trust store */
    const uint8_t data[]={3,'a',0,'z'};
    uint8_t frame[4], reply[4];
    size_t n=77;
    int trap;
    assert(c100_net_read(p.net,p.server,frame,1,10,&n)==ETIMEDOUT && n==77);
    OK(c100_net_write(p.net,p.client,data,sizeof data,WAIT,&n));
    assert(n==4);
    OK(c100_net_read(p.net,p.server,frame,1,WAIT,&n));
    assert(n==1);
    assert(c100_net_tls_shutdown(p.net,p.server,0)==EALREADY);
    OK(c100_net_cancel(p.net));
    assert(c100_net_read(p.net,p.server,frame+1,3,WAIT,&n)==ECANCELED);
    OK(c100_net_reset(p.net));
    OK(c100_net_read(p.net,p.server,frame+1,3,0,&n));
    assert(n==3 && !memcmp(frame,data,4));
    OK(c100_net_filter(frame,4,reply,4,&n,&trap));
    assert(!trap && n==4);
    OK(c100_net_write(p.net,p.server,reply,4,WAIT,&n));
    OK(c100_net_read(p.net,p.client,frame,4,WAIT,&n));
    assert(n==4 && !memcmp(frame,"\003A\0Z",4));

    assert(c100_net_tls_shutdown(p.net,p.client,0)==EAGAIN);
    blocked(p,p.client);
    OK(c100_net_read(p.net,p.server,frame,1,WAIT,&n));
    assert(!n);
    OK(c100_net_tls_shutdown(p.net,p.server,WAIT));
    OK(c100_net_tls_shutdown(p.net,p.client,WAIT));
    blocked(p,p.server);
    blocked(p,p.client);
    c100_net_destroy(p.net);
}

static void flow(void) {
    Pair p=secure("127.0.0.1",ca);
    static uint8_t data[C100_NET_BYTES], readback[16384];
    size_t n=0, count=0;
    int status=0;
    memset(data,0x31,sizeof data);
    while (count<2048) {
        status=c100_net_write(p.net,p.client,data,sizeof data,0,&n);
        if (status) break;
        assert(n==sizeof readback);
        ++count;
    }
    assert(status==EAGAIN && count);
    /* A stalled write cannot be replaced, repeated with changed data,
     * or bypassed with a read or close_notify. */
    data[0]=0;
    assert(c100_net_write(p.net,p.client,data,sizeof data,0,&n)==EALREADY);
    assert(c100_net_tls_shutdown(p.net,p.client,0)==EALREADY);
    assert(c100_net_read(p.net,p.client,data,sizeof data,0,&n)==EALREADY);
    data[0]=0x31;
    for (; count; --count) {
        OK(c100_net_read(p.net,p.server,readback,sizeof readback,WAIT,&n));
        assert(n==sizeof readback && !memcmp(readback,data,n));
    }
    OK(c100_net_write(p.net,p.client,data,sizeof data,WAIT,&n));
    assert(n==sizeof readback);
    OK(c100_net_read(p.net,p.server,readback,sizeof readback,WAIT,&n));
    assert(n==sizeof readback && !memcmp(readback,data,n));
    OK(c100_net_close(p.net,p.client)); /* missing close_notify */
    status=c100_net_read(p.net,p.server,readback,1,WAIT,&n);
    assert(status==EPROTO || status==ECONNRESET);
    blocked(p,p.server);
    c100_net_destroy(p.net);
}

int main(int argc, char **argv) {
    assert(argc==7);
    ca=argv[1]; untrusted=argv[2]; chain=argv[3]; key=argv[4]; bad_key=argv[5]; version=argv[6];
    printf("Testing %s with %s\n",c100_net_tls_provider(),version);
    credentials();
    reject_peer("other.test",ca);
    reject_peer("127.0.0.2",ca);
    reject_peer("localhost",untrusted);
    exchange();
    flow();
    puts("TLS loopback, trust, identity, cancellation and plaintext isolation passed");
    return 0;
}
