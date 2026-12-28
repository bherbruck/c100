# Explicit Linux network adapter

See [C100 network programs](network-programs.md) for a checked client and server using explicit C imports. This page describes the underlying host API.

A trusted C99 host can link [network.c](../runtime/network.c) and pass
complete messages to a checked C100 `transform_main`. The
[public header](../runtime/network.h) is the contract for the host.
The C100 program sees byte slices. It cannot open a socket, select a
peer or access a descriptor. Checking, fuzzing, replay and ordinary
builds perform no networking. For the separate hosted async reader
using a connection supplied at launch, see [inherited TCP input](tcp.md).

## One checked handler for scripts and sockets

[reply.c100](../examples/network/reply.c100) checks a one-byte length
prefix and converts ASCII letters to uppercase. Build it and the optional
adapter from the checkout root on Linux x86-64. The test host is a complete
example using only local peers. The helper must be a trusted executable
specified by absolute path.

```sh
build/c100 build examples/network/reply.c100 --freestanding --opt 2 -o build/reply.o
cc -std=c99 -O2 runtime/network_resolver.c -o build/resolver
cc -std=c99 -O2 -pthread -Wl,--wrap=send tools/test_network.c \
    runtime/network.c runtime/network_filter.c build/reply.o -o build/network-test
"$PWD/build/network-test" "$PWD/build/resolver"
```

The test uses threads to cancel blocked operations and a linker wrapper
to limit individual TCP writes to two bytes. A normal host needs neither.
The adapter requires Linux 5.3 or later for process descriptors and glibc
2.34 or later for closing inherited descriptors during resolver startup.
There are no changes to the freestanding object ABI.

The host calls `c100_net_filter` on either a scripted buffer or a complete
frame assembled from the transport. The [bridge](../runtime/network_filter.c)
reserves one scratch cell per input and output byte and 65,536 additional
cells. Its private output starts at zero. On success the application
returns a byte count and only that many bytes are copied to the reply.
A negative result gives `EBADMSG`, an oversized result gives `EOVERFLOW`
and a trap gives `EFAULT` with the runtime code in `*trap`. A failed
operation preserves reply bytes and length. Use valid, disjoint storage
and a terminating handler. There is no instruction deadline for C100
processing. No failed computation can undo a send already performed.

## Capabilities and lifetime

Create a `C100Net` with a bitwise combination of the following grants.
The context owns a cancellation event and at most 32 nonblocking
close-on-exec sockets. It holds one datagram buffer. One owner performs
one operation at a time. Only `c100_net_cancel` can run concurrently.
Join all cancellers before destroying the context. Close each socket
with its owner. A slot generation prevents stale-handle reuse within a
context. Destroying the context closes remaining sockets and ends the
lifetime of all handles.

| Grant | Authority |
| --- | --- |
| `C100_NET_IPV4`, `C100_NET_IPV6` | Required for the chosen address family. IPv6 sockets are IPv6-only |
| `C100_NET_CLIENT` | Start TCP connections |
| `C100_NET_SERVER` | Bind, listen and accept TCP connections |
| `C100_NET_UDP` | Bind UDP sockets and send or receive datagrams |
| `C100_NET_DNS` | Request a lookup through a trusted system resolver helper |
| `C100_NET_EXTERNAL` | Permit non-loopback addresses and general names, subject to the other grants |

Without the external grant, only IPv4 127.0.0.0/8, IPv6 ::1 and the
resolver spelling `localhost` are accepted. The adapter enforces this policy.
The trusted C host retains its own operating-system permissions.
The host chooses endpoints explicitly. `c100_net_address` accepts numeric
addresses only. Addresses carry a host-order port and network-order bytes.
Use port zero to bind an ephemeral listener or UDP endpoint and query
`c100_net_local` to learn its address. IPv6 scope identifiers and multicast
membership are outside this profile.

## Progress and failure

Each call returns zero or a positive errno value. Output locations must
be valid and separate. Waits accept 0–60,000 milliseconds. Zero polls
once and returns `EAGAIN` when progress is unavailable. A positive wait
uses a monotonic deadline and returns `ETIMEDOUT` on expiry. These are
per-call bounds. Keep a separate overall deadline when assembling a frame.
A readiness change or a signal can still cause `EAGAIN` or `EINTR` at
the actual system call. Cancellation wakes waits with `ECANCELED` and
stays set until the owner calls `c100_net_reset`. It takes priority over
simultaneous readiness. It cannot retract an operation already dispatched.

* `c100_net_connect` starts a nonblocking TCP connection. Always call
  `c100_net_connected` to wait for completion and check the socket error.
  Retain a pending handle across a timeout or cancellation, or close it.
  Close failed connections. A listener's backlog is 32 and a full table
  reports `EMFILE` before accepting another stream.
* TCP reads and writes transfer up to 65,536 bytes in one call. Consume
  the exact returned count, keep any unsent suffix and wait before retrying.
  There is no unbounded send queue. A successful zero-byte read is EOF.
  Use `c100_net_shutdown_write` for an orderly half-close. Resets and broken
  pipes surface as errors. Writes suppress SIGPIPE.
* UDP preserves datagram boundaries, including empty payloads. The limit
  is 65,507 bytes. A datagram larger than the receiving buffer is discarded
  as a whole with `EMSGSIZE`. The adapter publishes no truncated payload.

## Name resolution

`c100_net_resolve` accepts a family, a port, an ASCII hostname, and
storage for up to 16 answers. It never connects. Numeric parsing and
socket operations never invoke the helper. Nonzero lookup deadlines
cover waiting for the [one-shot helper](../runtime/network_resolver.c).
A zero timeout returns `EAGAIN` without starting it. Use a local executable
on trusted storage. Process startup and final reaping are system operations
outside hard real-time control. The host must leave the child's exit status
available to the adapter.

The helper runs with a fixed locale, standard input and stderr attached to
`/dev/null`, stdout on a private pipe and all other descriptors closed.
It uses system `getaddrinfo` and the host's configured name services.
`localhost` uses a numeric loopback lookup. Other names may perform real
DNS requests. The adapter validates the bounded reply and checks address
permissions before publishing it. On timeout or cancellation it stops
and reaps the resolver. This API does not authenticate DNS results.

## Offline tests

```sh
python3 tools/test_network.py build/c100
C100_NETWORK_SANITIZE=1 python3 tools/test_network.py build/c100
```

The tests require IPv4 and IPv6 loopback, process descriptors and
`/proc/self/fd`. They compare scripted, TCP and UDP handling at both
optimization levels. They cover cancellation with queued input and during
waits, partial transfers, real send-queue pressure, orderly shutdown, reset,
connection refusal, resource limits, stale handles, malformed answers,
descriptor isolation and trap rollback. General resolver cases use a
controlled local executable. No external service or DNS lookup is needed.

## Optional TLS with system OpenSSL 3

Define `C100_NET_OPENSSL` for the host and [network.c](../runtime/network.c)
and link with `-lssl -lcrypto` at the end of the command. Other builds
have no OpenSSL dependency. The [provider adapter](../runtime/network_tls.h)
uses the system OpenSSL 3 API. Check `c100_net_tls_provider()` for its
runtime version. The tests exercise TLS 1.2 and 1.3 with OpenSSL 3.5.7 on
Linux x86-64. The system's policies and trust configuration are part of
the host's trusted deployment.

1. Include `C100_NET_TLS` in the grants in addition to the necessary TCP
   and address-family permissions. Establish a TCP stream. A client must
   finish `c100_net_connected` before starting TLS.
2. Before any application I/O, call
   `c100_net_tls_client(net, socket, identity, ca_file)` or
   `c100_net_tls_server(net, socket, chain, key)`. The identity is the
   expected DNS hostname or numeric IP address, independent of the endpoint.
   The client checks the certificate chain and subject alternative name.
   It sends SNI for DNS names. A null CA path uses the default trust
   store. A non-null path selects a PEM trust file. The server takes a
   PEM certificate chain and matching unencrypted private key. Loading
   these trusted local files is synchronous. There is no password prompt.
3. Call `c100_net_tls_handshake(net, socket, ms)` on each side until
   successful. A zero timeout permits a single nonblocking step. Retry
   after `EAGAIN`, `ETIMEDOUT` or a reset cancellation. Check the negotiated
   version with `c100_net_tls_protocol(net, socket)`. It returns null outside
   the active secure state. The client never disables peer verification.
4. Use `c100_net_read` and `c100_net_write` as for ordinary streams. The
   adapter stages up to one 16 KiB fragment per direction, in addition
   to OpenSSL's internal state. A write may accept only the first 16 KiB.
   On a stalled send, retry with the same unsent bytes. Changing an
   outstanding write, reading around it or initiating shutdown returns
   `EALREADY`. Prior transport progress cannot be rolled back. Closing
   the handle abandons the operation.
5. Drain application data and call `c100_net_tls_shutdown(net, socket, ms)`
   for an authenticated bidirectional shutdown. Retry transient waits
   as for the handshake. A peer's `close_notify` yields a successful
   zero-length read. A missing notification reports a protocol or socket
   error. Always call `c100_net_close` to release local resources, including
   on failures. Closing alone does not exchange shutdown alerts.

Granting TLS does not upgrade sockets automatically. The host must request
it before using the connection. Once requested, **there is no plaintext
fallback**. Setup, identity, trust, handshake and fatal transport failures
disable application I/O for that handle. A new TCP connection is required
to try again. The adapter accepts no TLS downgrade option, blocks
renegotiation, and suppresses SIGPIPE on individual writes without changing
process signal handlers. Server-side client certificate authentication,
application protocol negotiation, revocation services and DTLS are outside
this profile.

```sh
python3 tools/test_network_tls.py build/c100
C100_NETWORK_SANITIZE=1 python3 tools/test_network_tls.py build/c100
```

The TLS tests require the OpenSSL 3 command and development files. They
generate temporary local roots, a server key and a signed certificate.
They select each protocol version independently, check both DNS and IP
identities and exercise real C100 request handling, stalled writes,
cancellation and orderly and abrupt shutdown. Wrong identities, an
untrusted root, mismatched keys and a plaintext peer all fail closed.
No fixture key or certificate is installed.
