/* C100 #extern_c adapter for the typed declarations in examples/network/program.c100.
 * Compile this translation unit under the generated C header. Link network.c
 * separately. Only the trusted host sets grants, executable and key paths. */
#include "network.h"
#include <errno.h>
#include <stdlib.h>
#include <string.h>

#ifndef C100_PROGRAM_GRANTS
#define C100_PROGRAM_GRANTS 0u
#endif
#ifndef C100_PROGRAM_RESOLVER
#define C100_PROGRAM_RESOLVER NULL
#endif
#ifndef C100_PROGRAM_CA
#define C100_PROGRAM_CA NULL
#endif
#ifndef C100_PROGRAM_CHAIN
#define C100_PROGRAM_CHAIN NULL
#endif
#ifndef C100_PROGRAM_KEY
#define C100_PROGRAM_KEY NULL
#endif

typedef c100_record_Network Network;
typedef c100_record_NetSocket NetSocket;
typedef c100_record_Endpoint Endpoint;
typedef c100_record_Transfer Transfer;

/* The generated header proves consistency with the source declaration.
 * Also bind that declaration to the provider's widths. A narrower owner
 * or key could truncate a generation and make stale handles usable. */
#define NET_FIELD(type, field, scalar) \
    _Static_assert(_Generic(&((c100_record_##type *)0)->field_##field, scalar *:1, default:0), \
                   "network adapter field " #type "." #field)
#define NET_RECORD(type, count) \
    _Static_assert(C100_RECORD_##type##_FIELD_COUNT == count, "network adapter record " #type)
NET_RECORD(Network, 2);
NET_FIELD(Network, id, uint64_t);
NET_FIELD(Network, error, int32_t);
NET_RECORD(NetSocket, 3);
NET_FIELD(NetSocket, owner, uint64_t);
NET_FIELD(NetSocket, key, uint64_t);
NET_FIELD(NetSocket, error, int32_t);
#ifdef C100_RECORD_NetDeadline_DEFINED
NET_RECORD(NetDeadline, 3);
NET_FIELD(NetDeadline, owner, uint64_t);
NET_FIELD(NetDeadline, key, uint64_t);
NET_FIELD(NetDeadline, error, int32_t);
#endif
NET_RECORD(Endpoint, 5);
NET_FIELD(Endpoint, family, uint32_t);
NET_FIELD(Endpoint, port, uint16_t);
NET_FIELD(Endpoint, high, uint64_t);
NET_FIELD(Endpoint, low, uint64_t);
NET_FIELD(Endpoint, error, int32_t);
NET_RECORD(Transfer, 2);
NET_FIELD(Transfer, count, size_t);
NET_FIELD(Transfer, error, int32_t);
#undef NET_FIELD
#undef NET_RECORD

/* Import programs have one synchronous owner. A new context never reuses
 * an old epoch, even if malloc recycles the native context address. */
static C100Net *active;
static uint64_t epoch;

static void dispose(void) {
    c100_net_destroy(active);
    active = NULL;
}

Network c100_import_net_open(uint32_t requested) {
    if (!requested || (requested & ~(unsigned)(C100_PROGRAM_GRANTS)))
        return (Network){.field_error = EACCES};
    if (active) return (Network){.field_error = EBUSY};
    if (epoch == UINT64_MAX) return (Network){.field_error = EOVERFLOW};
    int error = c100_net_create(requested, &active);
    if (error) return (Network){.field_error = error};
    if (!epoch && atexit(dispose)) {
        dispose();
        return (Network){.field_error = ENOMEM};
    }
    return (Network){.field_id = ++epoch};
}

static int valid(Network n) {
    return active && !n.field_error && n.field_id == epoch;
}

int32_t c100_import_net_destroy(Network n) {
    if (!valid(n)) return EBADF;
    dispose();
    return 0;
}

int32_t c100_import_net_cancel(Network n) {
    return valid(n) ? c100_net_cancel(active) : EBADF;
}

int32_t c100_import_net_reset(Network n) {
    return valid(n) ? c100_net_reset(active) : EBADF;
}

static NetSocket handle(int error, const C100Socket *s) {
    if (error) return (NetSocket){.field_error = error};
    /* The runtime stops issuing keys before UINT64_MAX. Reserve zero. */
    return (NetSocket){.field_owner = epoch, .field_key = s->key + 1};
}

static C100Socket lookup_socket(NetSocket s) {
    if (!active || s.field_error || s.field_owner != epoch || !s.field_key)
        return (C100Socket){0};
    return (C100Socket){active, s.field_key - 1};
}

#ifdef C100_RECORD_NetDeadline_DEFINED
c100_record_NetDeadline c100_import_net_cancel_after(NetSocket s, uint32_t ms) {
    C100Deadline token;
    int error = c100_net_cancel_after(active, lookup_socket(s), ms, &token);
    if (error) return (c100_record_NetDeadline){.field_error = error};
    return (c100_record_NetDeadline){.field_owner = epoch, .field_key = token.key};
}

int32_t c100_import_net_clear(c100_record_NetDeadline token) {
    if (!active || token.field_error || token.field_owner != epoch || !token.field_key)
        return EBADF;
    return c100_net_clear(active, (C100Deadline){active, token.field_key});
}
#endif

/* Two big-endian numeric halves, IPv4 in the low 32 bits. */
static Endpoint unpack_address(C100Endpoint address) {
    Endpoint result = {.field_family = address.family, .field_port = address.port};
    for (unsigned i = 0; i < (address.family == 4 ? 4u : 16u); ++i) {
        result.field_high = (result.field_high << 8) | (result.field_low >> 56);
        result.field_low = (result.field_low << 8) | address.ip[i];
    }
    return result;
}

static C100Endpoint pack_address(Endpoint address) {
    if (address.field_error || (address.field_family != 4 && address.field_family != 6) ||
        (address.field_family == 4 && (address.field_high || address.field_low > UINT32_MAX)))
        return (C100Endpoint){0};
    C100Endpoint result = {.family = address.field_family, .port = address.field_port};
    for (unsigned i = result.family == 4 ? 4u : 16u; i; --i) {
        result.ip[i - 1] = (uint8_t)address.field_low;
        address.field_low = (address.field_low >> 8) | (address.field_high << 56);
        address.field_high >>= 8;
    }
    return result;
}

static const char *string_copy(char text[254], const uint8_t *bytes, size_t size) {
    if (!size || size > 253 || memchr(bytes, 0, size)) return NULL;
    memcpy(text, bytes, size);
    text[size] = 0;
    return text;
}

Endpoint c100_import_net_address(const uint8_t *bytes, size_t length, uint16_t port) {
    char text[254];
    C100Endpoint address;
    int error = c100_net_address(string_copy(text, bytes, length), port, &address);
    return error ? (Endpoint){.field_error = error} : unpack_address(address);
}

Transfer c100_import_net_resolve(Network n, const uint8_t *bytes, size_t length,
                                  uint32_t family, uint16_t port, uint32_t ms,
                                  Endpoint *out, size_t capacity) {
    if (!valid(n)) return (Transfer){.field_error = EBADF};
    char text[254];
    C100Endpoint answers[C100_NET_ANSWERS];
    size_t count = 0;
    int error = c100_net_resolve(active, C100_PROGRAM_RESOLVER, string_copy(text, bytes, length),
                                 family, port, ms, answers, capacity, &count);
    if (error) return (Transfer){.field_error = error};
    for (size_t i = 0; i < count; ++i) out[i] = unpack_address(answers[i]);
    return (Transfer){.field_count = count};
}

Endpoint c100_import_net_local(NetSocket s) {
    C100Endpoint address;
    int error = c100_net_local(active, lookup_socket(s), &address);
    return error ? (Endpoint){.field_error = error} : unpack_address(address);
}

NetSocket c100_import_net_listen(Network n, Endpoint local) {
    C100Socket socket;
    int error = valid(n) ? c100_net_listen(active, pack_address(local), &socket) : EBADF;
    return handle(error, &socket);
}

NetSocket c100_import_net_connect(Network n, Endpoint peer) {
    C100Socket socket;
    int error = valid(n) ? c100_net_connect(active, pack_address(peer), &socket) : EBADF;
    return handle(error, &socket);
}

int32_t c100_import_net_connected(NetSocket s, uint32_t ms) {
    return c100_net_connected(active, lookup_socket(s), ms);
}

NetSocket c100_import_net_accept(NetSocket listener, uint32_t ms, Endpoint *peer, size_t slots) {
    if (slots != 1) return (NetSocket){.field_error = EINVAL};
    C100Endpoint address;
    C100Socket accepted;
    int error = c100_net_accept(active, lookup_socket(listener), ms, &accepted, &address);
    if (!error) *peer = unpack_address(address);
    return handle(error, &accepted);
}

int32_t c100_import_net_shutdown(NetSocket s) {
    return c100_net_shutdown_write(active, lookup_socket(s));
}

int32_t c100_import_net_close(NetSocket s) {
    return c100_net_close(active, lookup_socket(s));
}

Transfer c100_import_net_read(NetSocket s, uint8_t *buffer, size_t capacity, uint32_t ms) {
    size_t count = 0;
    int error = c100_net_read(active, lookup_socket(s), buffer, capacity, ms, &count);
    return (Transfer){.field_count = error ? 0 : count, .field_error = error};
}

Transfer c100_import_net_write(NetSocket s, const uint8_t *data, size_t size, uint32_t ms) {
    size_t count = 0;
    int error = c100_net_write(active, lookup_socket(s), data, size, ms, &count);
    return (Transfer){.field_count = error ? 0 : count, .field_error = error};
}

NetSocket c100_import_net_udp(Network n, Endpoint local) {
    C100Socket socket;
    int error = valid(n) ? c100_net_udp(active, pack_address(local), &socket) : EBADF;
    return handle(error, &socket);
}

int32_t c100_import_net_send(NetSocket s, Endpoint peer, const uint8_t *data, size_t size,
                             uint32_t ms) {
    return c100_net_send(active, lookup_socket(s), pack_address(peer), data, size, ms);
}

Transfer c100_import_net_receive(NetSocket s, uint8_t *buffer, size_t capacity, uint32_t ms,
                                  Endpoint *peer, size_t slots) {
    if (slots != 1) return (Transfer){.field_error = EINVAL};
    C100Endpoint address;
    size_t count = 0;
    int error = c100_net_receive(active, lookup_socket(s), buffer, capacity, ms, &count, &address);
    if (error) return (Transfer){.field_error = error};
    *peer = unpack_address(address);
    return (Transfer){.field_count = count};
}

#ifdef C100_NET_OPENSSL
int32_t c100_import_net_tls_client(NetSocket s, const uint8_t *name, size_t length) {
    char text[254];
    /* Even a malformed identity must go through irreversible TLS setup. */
    return c100_net_tls_client(active, lookup_socket(s), string_copy(text, name, length),
                               C100_PROGRAM_CA);
}

int32_t c100_import_net_tls_server(NetSocket s) {
    return c100_net_tls_server(active, lookup_socket(s), C100_PROGRAM_CHAIN, C100_PROGRAM_KEY);
}

int32_t c100_import_net_handshake(NetSocket s, uint32_t ms) {
    return c100_net_tls_handshake(active, lookup_socket(s), ms);
}

int32_t c100_import_net_tls_shutdown(NetSocket s, uint32_t ms) {
    return c100_net_tls_shutdown(active, lookup_socket(s), ms);
}
#else
/* No provider. A failed upgrade must not leave a plaintext fallback. */
static int unsupported(NetSocket s) {
    return c100_import_net_close(s) == EBADF ? EBADF : ENOTSUP;
}
int32_t c100_import_net_tls_client(NetSocket s, const uint8_t *name, size_t length) {
    (void)name;
    (void)length;
    return unsupported(s);
}
int32_t c100_import_net_tls_server(NetSocket s) { return unsupported(s); }
int32_t c100_import_net_handshake(NetSocket s, uint32_t ms) { (void)ms; return unsupported(s); }
int32_t c100_import_net_tls_shutdown(NetSocket s, uint32_t ms) { (void)ms; return unsupported(s); }
#endif
