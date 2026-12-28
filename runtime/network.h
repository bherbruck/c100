#ifndef C100_NETWORK_H
#define C100_NETWORK_H
/* Explicit Linux network adapter. No implicit grants, resolver or worker.
 * All results are zero or a positive errno. See docs/network.md. */
#include <stddef.h>
#include <stdint.h>

enum {
    C100_NET_IPV4=1, C100_NET_IPV6=2, C100_NET_CLIENT=4, C100_NET_SERVER=8,
    C100_NET_UDP=16, C100_NET_DNS=32, C100_NET_EXTERNAL=64, C100_NET_DEADLINE=256
};
enum {
    C100_NET_SLOTS=32, C100_NET_BYTES=65536, C100_NET_DATAGRAM=65507,
    C100_NET_MAX_MS=60000, C100_NET_ANSWERS=16
};

typedef struct C100Net C100Net;
typedef struct { const C100Net *owner; uint64_t key; } C100Socket;
typedef struct { const C100Net *owner; uint64_t key; } C100Deadline;
typedef struct {
    unsigned family; /* 4 or 6 */
    uint16_t port;   /* host byte order, zero for ephemeral bind */
    uint8_t ip[16];  /* network byte order */
} C100Endpoint;

/* One owner, one outstanding operation. Only cancel is thread-safe.
 * Keep the owner alive until the canceller has joined. */
int c100_net_create(unsigned grants, C100Net **out);
void c100_net_destroy(C100Net *net);
int c100_net_cancel(C100Net *net);
/* Reset manual cancellation and invalidate any pending or fired timer. */
int c100_net_reset(C100Net *net);
/* One owner-managed timer per context. Only its socket is cancelled.
 * Expiry remains observable until clear, reset or socket close. */
int c100_net_cancel_after(C100Net *net, C100Socket socket, unsigned ms, C100Deadline *out);
int c100_net_clear(C100Net *net, C100Deadline token);
int c100_net_close(C100Net *net, C100Socket socket);
int c100_net_local(C100Net *net, C100Socket socket, C100Endpoint *out);

/* Numeric parsing never resolves names. DNS requires a trusted absolute
 * helper path and a separate grant. Supply capacity writable endpoints. */
int c100_net_address(const char *ip, unsigned port, C100Endpoint *out);
int c100_net_resolve(C100Net *net, const char *helper, const char *name,
                     unsigned family, unsigned port, unsigned ms,
                     C100Endpoint *out, size_t capacity, size_t *count);

/* The caller owns a pending socket after connect returns 0. Use connected
 * to finish connecting. Close every handle, even after a failed wait. */
int c100_net_connect(C100Net *net, C100Endpoint peer, C100Socket *out);
int c100_net_connected(C100Net *net, C100Socket socket, unsigned ms);
int c100_net_listen(C100Net *net, C100Endpoint local, C100Socket *out);
int c100_net_accept(C100Net *net, C100Socket listener, unsigned ms,
                    C100Socket *out, C100Endpoint *peer);
int c100_net_shutdown_write(C100Net *net, C100Socket socket);

/* TCP performs one partial transfer. A successful zero-byte read means EOF.
 * Zero timeout polls once, positive timeouts bound the wait in milliseconds. */
int c100_net_read(C100Net *net, C100Socket socket, void *buffer,
                  size_t capacity, unsigned ms, size_t *count);
int c100_net_write(C100Net *net, C100Socket socket, const void *data,
                   size_t size, unsigned ms, size_t *count);
int c100_net_udp(C100Net *net, C100Endpoint local, C100Socket *out);
int c100_net_send(C100Net *net, C100Socket socket, C100Endpoint peer,
                  const void *data, size_t size, unsigned ms);
int c100_net_receive(C100Net *net, C100Socket socket, void *buffer,
                     size_t capacity, unsigned ms, size_t *count, C100Endpoint *peer);

#ifdef C100_NET_OPENSSL
/* Explicit system OpenSSL 3 provider. Set up before first application
 * I/O, then finish the handshake. Setup/verification errors close off all
 * I/O until c100_net_close. A null CA path uses the system trust store. */
enum { C100_NET_TLS=128 };
const char *c100_net_tls_provider(void);
const char *c100_net_tls_protocol(C100Net *net, C100Socket socket);
int c100_net_tls_client(C100Net *net, C100Socket socket, const char *identity,
                        const char *ca_file);
int c100_net_tls_server(C100Net *net, C100Socket socket, const char *chain,
                        const char *key);
int c100_net_tls_handshake(C100Net *net, C100Socket socket, unsigned ms);
int c100_net_tls_shutdown(C100Net *net, C100Socket socket, unsigned ms);
#endif

/* Optional network_filter.c links one C100 transform_main. The same
 * operation handles scripted buffers without a network grant. */
int c100_net_filter(const uint8_t *input, size_t size, uint8_t *reply,
                    size_t capacity, size_t *length, int *trap);
#endif
