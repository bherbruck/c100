# C100 programs with explicit network access

For C100-only loopback TCP and a read-only launch file on Linux x86-64, see the [direct platform binding](seed-platform.md).

See [socket deadlines](network-deadlines.md) for cancellation during a blocked operation using an explicit host grant.

A synchronous Linux x86-64 C100 executable can use a trusted
[`#extern_c` adapter](c-imports.md) to operate TCP, UDP, DNS and optional
TLS. The [program](../examples/network/program.c100) contains the typed
declarations and owns connection setup, the request and response protocol,
partial transfers and shutdown. The trusted [adapter](../runtime/network_adapter.c)
holds the native resources. No C100 function receives a descriptor, C
pointer, executable path, private key or provider context.

## Run the same protocol offline and on loopback

From the checkout root with stage zero built, run the [checked frame
handler](../examples/network/frames.c100) directly on scripted inputs.

```sh
build/c100 run examples/network/scripted.c100
```

Next run the complete client and server program without network access.
The deterministic [script](../examples/network/script.c) supplies two-byte
TCP transfers, virtual loopback addresses, an eight-byte queue, one queued
datagram per endpoint, cancellation, EOF and immediate timeout outcomes.
It has no socket, clock, resolver or TLS dependency. This fixture supports
the example's one stream pair and two datagram endpoints at a time.

```sh
src=examples/network/program.c100
build/c100 check "$src"
build/c100 c-header "$src" > build/network-imports.h
build/c100 build "$src" --c-imports examples/network/script.c --opt 2 -o build/script
build/script
```

For real IPv4 and IPv6 loopback, compile [network.c](../runtime/network.c)
separately so it can select the GNU system declarations before any
compiler-generated includes. Link that trusted object explicitly with
the [loopback policy](../examples/network/loopback.c).

```sh
cc -std=c99 -O2 -c runtime/network.c -o build/network.o
cc -std=c11 -include build/network-imports.h -fsyntax-only examples/network/loopback.c
build/c100 build "$src" --c-imports examples/network/loopback.c \
  --c-object build/network.o --opt 2 -o build/loopback
build/loopback
```

The same native build commands work with `build/stage1`, `build/stage2`
or `build/stage3`. All three examples exit silently with zero on success.
The native program exchanges the same length-prefixed `ping` and `PING`
frames over both TCP and UDP. It checks empty polls, timeouts, cancellation
with queued data, resumption and EOF. The checks are executable assertions.
A production service should map failures into its own retry, shutdown and
reporting policy.

## Authority and lifetime

* Checking and generating a C header inspect declarations only. The
  interpreter and fuzz runner reject native imports. The driver never
  selects an adapter or object from the C100 source. Both C files and
  their dependencies must be trusted. They run with the process's rights.
* `runtime/network_adapter.c` alone grants nothing. The host wrapper
  specifies `C100_PROGRAM_GRANTS` using the [network capability
  bits](network.md#capabilities-and-lifetime). The loopback wrapper allows
  IPv4 (1), IPv6 (2), TCP clients (4), TCP servers (8) and UDP (16).
  DNS (32), external peers (64) and TLS (128) need separate grants.
  There is no fallback to an implicit connection or inherited descriptor.
* `net_open(mask)` requires a nonempty subset of the host grants. A request
  outside the policy returns `EACCES`. At most one network is active in
  the synchronous program. A second open returns `EBUSY`. Check `.error`
  before using any returned value. Success is zero and errors are positive
  Linux errno numbers. A failed transfer reports count zero.
* `Network` carries a generation ID. `NetSocket` carries that owner ID
  and a slot key. Closing or replacing a slot invalidates old keys.
  `net_destroy` closes all sockets and invalidates the generation. Stale
  operations fail with `EBADF` even if the native allocator recycles an
  address. The adapter also registers process-exit cleanup on first open.
  These records are copyable references within one program. A copy shares
  the same lifetime. The host policy is the authority boundary for the
  entire process. These numbers do not isolate mutually untrusted C100
  components within it.
* One owner runs one operation at a time. `net_cancel` is sticky until
  `net_reset`. A cancelled read leaves queued bytes untouched. This C100
  interface can cancel before a synchronous operation or use a [socket deadline](network-deadlines.md) during a blocked wait. The separate
  [C API](network.md) supports waking a blocked wait from a host thread.
  Do not retain borrowed buffers or invoke the program concurrently.

## Operations

The declarations at the start of `program.c100` form a copyable root
interface. Use `c-header` to inspect the exact C signatures. Keep the four
public records and private prototypes in the root, and move protocol logic
to normal checked C100 modules.

| Operation | Contract |
| --- | --- |
| `net_address`, `net_local` | Parse numeric IP bytes or inspect the local endpoint. Family is 4 or 6. Port is host order. `high` and `low` are numeric halves of the address in network order. IPv4 occupies the low 32 bits. Bind port zero for an ephemeral port. |
| `net_listen`, `net_accept` | Bind and listen. Supply a mutable one-element endpoint view for the accepted peer. |
| `net_connect`, `net_connected` | Start a nonblocking connection, then wait for and check its completion. Close even a failed pending handle. |
| `net_read`, `net_write` | One partial transfer of at most 65,536 bytes. Advance by exactly `.count`. A successful read with count zero signals EOF. |
| `net_shutdown`, `net_close` | Half-close a plaintext stream's write side or release a socket. |
| `net_udp`, `net_send`, `net_receive` | Bind, send or receive one datagram up to 65,507 bytes. Supply one peer slot for receive. An oversized datagram is discarded with `EMSGSIZE`, without publishing a partial payload. |
| `net_resolve` | Resolve a nonempty ASCII hostname to a mutable view of 1–16 endpoints. Check `.count` before reading them. No connection is made. |

There are 32 socket slots. A timeout of zero polls once and returns
`EAGAIN` if unavailable. A positive timeout up to 60,000 ms bounds that
operation and reports `ETIMEDOUT` on expiry. Keep an overall deadline for
a multi-operation transaction. Backpressure can produce short writes.
An error cannot undo bytes already transferred to a peer.

## Host-selected DNS and TLS

For DNS, build the [one-shot resolver](../runtime/network_resolver.c)
and define `C100_PROGRAM_RESOLVER` as its trusted absolute path in the C
wrapper before including `network_adapter.c`. Add `C100_NET_DNS` to both
the permitted and requested masks. Without `C100_NET_EXTERNAL`, only
`localhost` is accepted and uses a numeric loopback lookup. The resolver
inherits no unrelated file descriptors. See [DNS deadlines and limits](network.md#name-resolution).

To enable system OpenSSL 3, compile a separate trusted shared library
and pass its absolute path as `--c-object`. Keep that library available
when running the program.

```sh
cc -std=c99 -O2 -fPIC -shared -DC100_NET_OPENSSL runtime/network.c \
  -lssl -lcrypto -o build/network-tls.so
```

Define `C100_NET_OPENSSL` in the host wrapper too. Include `C100_NET_TLS`
in both masks. The host chooses any `C100_PROGRAM_CA` override for the
system client trust store, plus `C100_PROGRAM_CHAIN` and `C100_PROGRAM_KEY`
for servers. Use trusted PEM files on absolute paths. The C100 program
chooses the peer identity as a bounded byte view. Call `net_tls_client`
or `net_tls_server` before application I/O, then `net_handshake` until
success. Only then call `net_read` and `net_write`. For a stalled TLS
write retry the same unsent data. Use `net_tls_shutdown` for authenticated
shutdown before closing. Setup and verification failures prevent a
plaintext fallback. An adapter without TLS closes the supplied socket on
a TLS request and reports `ENOTSUP`. See [provider limits](network.md#optional-tls-with-system-openssl-3).

## Offline validation

Exercise socket deadlines and cancellation with `python3 tools/test_network_deadlines.py --tls build/c100 build/stage1 build/stage2 build/stage3`.

```sh
python3 tools/test_network_programs.py --tls build/c100 build/stage1 build/stage2 build/stage3
```

Omit `--tls` for hosts without OpenSSL 3 development files and command-line
tools. The suite checks identical declarations, scripted and real loopback
programs, denied imports and grants, partial transfers, actual send queue
pressure, bounded DNS, cancellation, stale owners and socket references,
and slot exhaustion at both optimization levels. TLS tests use temporary
local credentials and cover a wrong hostname and authenticated shutdown.
No external server or public DNS lookup is needed.
