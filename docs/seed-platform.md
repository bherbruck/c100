# Direct C100 networking and read-only input

The Linux x86-64 stream compiler has an explicit `--linux-loopback` mode.
The [example](../examples/network/loopback.c100) makes a TCP connection to
its own listener, sends a framed request and returns an uppercase response.
[Transport policy](../std/net.c100), [framing](../examples/network/frames.c100)
and both endpoints are C100. The compiler emits internal LLVM routines
for the Linux system calls. The executable needs neither a C frontend nor
a C runtime, external adapter or daemon. For a separately authorized
dynamic provider, see [direct TLS](seed-tls.md).

## Use the direct installation

From the extracted package, run

```sh
mkdir -p build
src=examples/network/loopback.c100
bin/c100 lock "$src" --linux-loopback -o build/loop.lock
bin/c100 build "$src" --linux-loopback --locked build/loop.lock --opt 2 -o build/ping
build/ping
printf '\004ping' > build/request.bin
bin/c100 run "$src" --linux-loopback --locked build/loop.lock --input-file build/request.bin
```

The planner rejects combinations with async tasks, exports or result
printing. Only the application receives the path. Use `--root DIR` to
override the import directory. The raw project flags are
`--linux-loopback-project`, `--linux-loopback-project-locked` and
`--linux-loopback-lock`. They use the [project descriptors](direct-dist.md#project-input).

## Use a project entry

Select the loopback profile on every lock, verification, build and run.
The project root supplies `main.c100` and its local imports. From a writable
standalone installation, try the same example as a project.

```sh
mkdir -p build/echo
cp examples/network/loopback.c100 build/echo/main.c100
cp examples/network/frames.c100 build/echo/
bin/c100 lock --project build/echo --entry --linux-loopback -o build/echo-pins
PATH='' bin/c100 lock --project build/echo --entry --linux-loopback --verify build/echo-pins
bin/c100 build --project build/echo --linux-loopback --locked build/echo-pins --opt 2 -o build/echo-app
build/echo-app
printf '\004ping' > build/request.bin
bin/c100 run --project build/echo --linux-loopback --locked build/echo-pins --input-file build/request.bin
```

The dependency lock has the same bytes as the corresponding file lock.
The compiler requires the explicit flag to bind the platform operations.
The project lock writer checks the platform declarations and verifies
the entry and dependency inventory before publishing the directory.
Build and run snapshot the entry and lock, creating a private lock if
none was supplied. Both recheck the source bytes and imports after
linking, before replacing an executable or launching it. Keep directories
and tools stable throughout. Changes after the final check can go undetected.

On `run` this profile accepts a runtime file path,
[one TCP peer](#one-outbound-tcp-peer), [one UDP peer](#one-connected-udp-peer),
[one incoming connection](#one-inbound-tcp-connection),
[a bounded listener](#bounded-plaintext-tcp-listener) or
[one DNS question](#one-explicit-dns-query). It rejects async tasks, result printing, executable caches,
C API exports, certificate requirements and TLS. Use the separate [TLS commands](seed-tls.md#use-a-project-entry)
for an OpenSSL-backed example.

## Run from the checkout

Use the stream binary from the [direct distribution](direct-dist.md).
Set `C100_IR` to its path. The example imports `std.net`, so provide
the local source directory on descriptor 3 and the trusted checkout
containing `std/` on descriptor 4. Raw NUL-separated bundles cannot
provide standard modules.

```sh
mkdir -p build
"$C100_IR" --linux-loopback-project < examples/network/loopback.c100 3< examples/network 4< . > build/loopback.ll
llc -O=2 -filetype=obj -o build/loopback.o build/loopback.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/loopback build/loopback.o
build/loopback
printf '\004ping' > build/request.bin
build/loopback --input-file build/request.bin
```

The example sends the same five-byte request by default. A supplied file
must hold exactly one frame that maps to `PING`. Exit status 0 means the
exchange and cleanup succeeded, 1 means the exchange failed, and 2 means
the launch arguments or file were rejected before the application ran.
Checked traps still exit 101.

To run the [UDP example](../examples/network/datagrams.c100), substitute
`examples/network/datagrams.c100` for the entry in the command,
keeping the same directory grants and mode. Run it without a file argument.
The client sends a request and an empty datagram. The server receives
two messages and replies with one uppercase frame.

## Authority and checks

This is a synchronous stream mode. Use the exact private `#extern_c`
prototypes in the example for the operations needed. At least one is
required. The compiler resolves them to internal definitions. It rejects
other imports, wrong types, async tasks and parallel workers. Ordinary
module mode does not grant these operations. The explicit
[adapter mode](network-programs.md) remains separate.

The regular import checker enforces types, conservative effects, borrowing
and view lifetimes. Byte views use the import staging and writeback path.
No OS descriptor, native pointer, path, port number or arbitrary syscall
is exposed to the application.

The table holds 16 live resources per process. Positive i64 keys increase
monotonically and are never reused. Each operation checks the key and
resource kind. Keys are predictable and shared within the program.
They do not isolate mutually untrusted modules. Close invalidates the key
before invoking Linux close, even if the syscall reports an error.
Failed installation closes the descriptor. The OS reclaims any remaining
descriptors on process exit.

### One outbound TCP peer

The [client example](../examples/network/peer.c100) imports the private
`#extern_c i64 linux_peer(i64 until,i64 timer);` operation. Only a
plaintext executable with this declaration accepts `--tcp-peer PIN`.
Pass the option directly to the executable or to `c100 run` with
`--linux-loopback`. A file grant, environment variable, inherited socket,
DNS result or application byte string cannot select a destination. There
is no peer grant by default.

Build the example in an extracted installation. For a controlled local
test, have a listener on 127.0.0.2 at the port in `PORT` read `ping` up
to the write half-close, send `PING` and close.

```sh
mkdir -p build
src=examples/network/peer.c100
bin/c100 lock "$src" --linux-loopback -o build/peer.lock
bin/c100 build "$src" --linux-loopback --locked build/peer.lock --opt 2 -o build/peer
build/peer --tcp-peer "4:7f000002:${PORT:?set the test listener port}"
```

To repeat the exchange through the installed CLI, start the listener
for each run. Both forms allow a locked or unlocked graph.

```sh
peer="4:7f000002:${PORT:?set the test listener port}"
bin/c100 run "$src" --linux-loopback --locked build/peer.lock --tcp-peer "$peer"
mkdir -p build/client
cp "$src" build/client/main.c100
bin/c100 run --project build/client --linux-loopback --tcp-peer "$peer"
```

The C100 planner checks the pin before scheduling work and records its
argument position. The launcher creates a private source and dependency
snapshot for either form, checks it after linking, then passes exactly
`--tcp-peer PIN` as the program arguments. The pin stays out of compiler
and linker arguments, locks and build outputs. It may be visible to users
who can inspect process arguments. A missing or malformed pin, a duplicate
option or an incompatible mode fails with status 2. The option cannot accompany
`lock`, `build`, file input, async tasks, TLS, worker selection or caching.

A pin has family `4` or `6`, exactly 8 or 32 lowercase hex digits in
network byte order and a decimal port from 1 through 65535 without
leading zeros, separated by colons. For example, the IPv6 loopback
address at port 9000 is `6:00000000000000000000000000000001:9000`.
The parser rejects IPv4 first octets 0 and 224 through 255. It also
rejects IPv6 multicast, link-local and the low /80 except for `::1`,
including unspecified, IPv4-mapped and compatible addresses.
Invalid launch arguments exit 2 before entry. The example returns 3 for
missing authority or a mismatched peer and 1 for other exchange errors.

The first call consumes the grant even if setup fails. Absent or spent
grants give `-13`. The absolute monotonic deadline must be in the next
60,000 ms. An expired deadline gives `-110`, excessive delay `-22`, an
invalid timer key `-9` and a ready timer `-125`. Zero disables the timer.
The dialer checks time and cancellation before socket creation, again
before connecting, during writable polling and before key installation.
An interrupted connection wait retries against the same deadline. Timer
readiness wins over socket readiness. Cancellation can race with a system
call and cannot retract a connection attempt already made.

The socket remains private until `SO_ERROR` is clear and `getpeername`
matches the exact address length, family, port, address and zero IPv6
scope. A mismatch gives `-13`. Every failure after creation closes the
descriptor once. A successful call transfers a connected stream key.
Do not call the loopback-only `linux_connected` check on this key.
`net.with_peer(client,budget)` borrows the timer and owns this stream.
It rechecks the budget before invoking the handler, passes the same
deadline and timer through, closes the key on ordinary return and
preserves the first error. The handler must leave the stream open.

Treat a grant as authority for the **whole program** to exchange
plaintext with the selected endpoint. The kernel and network route the
connection. Numeric pinning provides no server authentication or
confidentiality. Only authorize a known endpoint appropriate for the
protocol. No listener, arbitrary destination selection, DNS, UDP or
TLS privilege follows from this grant.

### Separate C100 client and server processes

The [platform suite](../tools/test_seed_platform.py) runs a C100 server
using `net.serve_peers` and two C100 clients using `net.with_peer` on
IPv4 and IPv6 loopback. Each client receives a separate `--tcp-peer`
grant for the server's exact `--tcp-serve` endpoint. The harness chooses
an available local port and launches the programs. The C100 processes
own both sides of every exchange.

Both client drivers transfer at most one byte per call. The first
client sends `hold`. After sending `PI` the server waits for EOF. The
client's timer cancels the pending read. The client checks the
two-byte prefix, the untouched suffix and `-125`. Its stream closes
before the borrowed timer. The same listener then accepts a fresh
client, which sends `ping`, half-closes its write side and receives
`PING` followed by EOF.

Run `python3 tools/test_seed_platform.py --stream "$C100_IR" --trace`
to exercise both optimization levels. On the second client the trace
injects `EAGAIN` on the second send and `EINTR` on the second read.
It checks the exact successful bytes, a single bind, two accepts
and one close per acquired descriptor. The [installed command test](../tools/test_direct_commands.py)
also builds the programs through the standalone CLI. See the
[transfer tests](#transfer-tests) for real TCP send-queue saturation.

### One inbound TCP connection

An installed plaintext program can import
`#extern_c i64 linux_incoming(i64 until,i64 timer);`. This authorizes
**no bind by itself**. The launcher must supply `--tcp-listen PIN` using
the [exact numeric format](#one-outbound-tcp-peer) above. Here the pin
identifies a **local** address and nonzero port. Wildcards, mapped IPv6,
multicast and scoped addresses are excluded. Only an executable declaring
this operation accepts the flag. It cannot also declare `linux_peer`.
TLS, DNS, inherited descriptors and outbound peer flags confer no
listener authority. File input and listener grants cannot be combined.

The grant admits **any reachable client** to that endpoint. Use a trusted
network and firewall rules appropriate for the protocol. There is no
remote identity check, authentication, encryption or protection against
a client taking the sole connection. The listener can queue connections
briefly. It closes after the first accept and drops the rest.

Save the following as `main.c100`. The example expects four bytes
`ping`, replies with `PING` and half-closes the write side. Start a new
instance for each connection.

```c100
module incoming;
import std.net;

#extern_c i64 linux_clock();
#extern_c i64 linux_incoming(i64 until,i64 timer);
#extern_c i64 linux_wait(i64 key,i64 timer,i32 direction,i32 ms);
#extern_c i64 linux_read(i64 key,slice_mut<u8> bytes);
#extern_c i64 linux_write(i64 key,slice<u8> bytes);
#extern_c i64 linux_shutdown(i64 key);
#extern_c i64 linux_close(i64 key);

i64 respond(i64 stream,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
    u8[4] request=[0,0,0,0];
    auto got=net.read_exact(io,stream,view_mut(request,0,4),budget);
    if (got.error!=0) { return got.error; }
    if (got.count!=4 || request[0]!=112 || request[1]!=105 || request[2]!=110 || request[3]!=103) { return -5; }
    u8[4] reply=[80,73,78,71];
    auto sent=net.write_all(io,stream,view(reply,0,4),2,budget);
    if (sent.error!=0) { return sent.error; }
    return linux_shutdown(stream);
}

i32 main() {
    auto server=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_incoming,
                           close:linux_close,handle:respond};
    auto budget=net.deadline_with(linux_clock,5000,0);
    i64 outcome=net.with_peer(server,budget);
    if (outcome==0) { return 0; }
    if (outcome==-13) { return 3; }
    return 1;
}
```

Use either file or project mode. These examples grant only the IPv4
loopback address 127.0.0.2 at port 9000. A client must connect within
five seconds and complete the exchange under that same deadline.

```sh
bin/c100 run main.c100 --linux-loopback --tcp-listen 4:7f000002:9000
bin/c100 run --project . --linux-loopback --tcp-listen 4:7f000002:9000
```

Both forms use the same source snapshot, lock checks and final launch
review as `--tcp-peer`. The command planner forwards only the argument
position until launch. A separately built executable accepts the same
flag. Never store a grant in a dependency lock. Invalid arguments exit 2.
The example exits 3 for absent authority or an address mismatch and 1
for other failures.

The first call spends the grant, including on bind failure. A missing
or spent grant returns `-13`. The deadline and cancellation errors match
the outbound operation. Socket setup uses nonblocking close-on-exec TCP
with IPv6-only mode for IPv6. The C100 worker checks the address,
length, port and scope from `getsockname` before listening, then waits
under one absolute deadline of at most 60 seconds. It retries interrupted
waits, transient accepts and aborted connections. Timer readiness takes
priority. After `accept4` the worker closes the listener, checks the
accepted socket's local endpoint and rechecks cancellation and time
before returning the stream key. A failure retires every acquired
descriptor once. Cancellation is cooperative and cannot undo a bind or
accept that has already happened.

The key is an ordinary plaintext stream. The caller owns it and must
close it. The example passes `linux_incoming` as the acquisition callback
of `net.with_peer` so the library handles stream cleanup on normal returns
and errors. The listener deadline does not revoke a returned stream.
The handler uses the same deadline and timer for its own I/O.
`net.serve` works with a borrowed listener and multiple accepts. Its Linux
listener keys remain loopback-only. Use a [bounded grant](#bounded-plaintext-tcp-listener)
for sequential clients on one external endpoint. For an encrypted
session, see [inbound TLS](seed-tls.md#inbound-tls-listener).

### Bounded plaintext TCP listener

For more than one independent client, grant `--tcp-serve PIN COUNT`
instead of `--tcp-listen PIN`. The existing single-connection grant
still accepts exactly one stream and the two modes cannot be combined.
Use the same exact unicast [address and port](#one-inbound-tcp-connection).
COUNT is a canonical decimal integer from 1 through 64. It bounds
successful accepts, including streams the application later rejects.
Other clients may complete TCP connection setup in the kernel queue.
They receive no application service after the limit. There is no
client authentication or transport encryption.

Use `net.serve_peers` to process a sequence of clients. Pass the admission
and cleanup functions through `net.Service`. The handler borrows one key
and the original deadline and timer. This example handles at most two
clients in order. Save it as `main.c100`.

```c100
module service;
import std.net;

#extern_c i64 linux_clock();
#extern_c i64 linux_stop();
#extern_c i64 linux_next(i64 until,i64 timer);
#extern_c i64 linux_wait(i64 key,i64 timer,i32 direction,i32 ms);
#extern_c i64 linux_read(i64 key,slice_mut<u8> bytes);
#extern_c i64 linux_write(i64 key,slice<u8> bytes);
#extern_c i64 linux_shutdown(i64 key);
#extern_c i64 linux_close(i64 key);

i64 respond(i64 stream,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
    u8[4] request=[0,0,0,0];
    auto got=net.read_exact(io,stream,view_mut(request,0,4),budget);
    if (got.error!=0) { return got.error; }
    if (got.count!=4 || request[0]!=112 || request[1]!=105 || request[2]!=110 || request[3]!=103) { return -5; }
    u8[4] reply=[80,73,78,71];
    auto sent=net.write_all(io,stream,view(reply,0,4),2,budget);
    if (sent.error!=0) { return sent.error; }
    return linux_shutdown(stream);
}

i32 main() {
    auto server=net.Service{clock:linux_clock,wait:linux_wait,next:linux_next,
                            close:linux_close,stop:linux_stop,handle:respond};
    auto budget=net.deadline_with(linux_clock,5000,0);
    auto served=net.serve_peers(server,2,budget);
    if (served.error==0 && served.count==2) { return 0; }
    if (served.error==-13) { return 3; }
    return 1;
}
```

With two independent local clients each sending `ping` and expecting
`PING`, run either command.

```sh
bin/c100 run main.c100 --linux-loopback --tcp-serve 4:7f000002:9000 2
bin/c100 run --project . --linux-loopback --tcp-serve 4:7f000002:9000 2
```

A built executable accepts the same grant at launch. Absent or exhausted
authority returns `-13`. The first admission creates one private listener,
separate from the 16 application resource slots. No application key
provides a way to accept from or connect through this listener. Each call
checks the exact bound address before accepting and on the new stream.
Only the stream receives an application key. The last admission closes
the listener before publishing that key.

Use one absolute deadline at most 60000 ms away and one borrowed timer
or zero. Changing either argument after the first stream returns `-22`.
Expiry returns `-110` and cancellation `-125`. A stale timer returns `-9`.
Calling again with the previous stream still open returns `-16`.
An acquisition error retires the listener and revokes all remaining
attempts. A full stream table returns `-24` and closes the rejected socket.
When calling the primitives directly, close the stream after the handler
returns. Call `linux_stop` on early return to stop accepting, even if the
grant still has capacity. It is idempotent and leaves already published
streams caller-owned. Process exit and traps also retire the listener.

This is synchronous admission. Deadline and timer checks run during each
admission and the handler's explicit budgeted operations. They do not
interrupt unrelated computation or close an idle listener in the
background. For encrypted sessions, choose the separate TLS grant
for [one connection](seed-tls.md#inbound-tls-listener),
[a bounded batch](seed-tls.md#bounded-tls-listener) or
[a bounded batch with client authentication](seed-tls.md#bounded-mutual-tls-listener).

### Service lifetime

`net.serve_peers(service, limit, budget)` and
[`net.serve_tls(service, stages, limit, budget)`](seed-tls.md#bounded-tls-listener)
own the service until ordinary return. Both return `net.Served`. The
application limit and launcher quota are independent. A limit above 64
returns `-22`. A zero limit performs no admissions. Reaching the
application limit retires any unused grant. Asking for another client
after the launcher quota is spent returns `-13`.

The library checks the clock before each admission. The `next` callback
must check cancellation and the absolute deadline while acquiring a
fresh peer. It returns a positive key or a negative error. A zero key or
the borrowed timer key returns `-5` without closing the timer. The
library checks time and cancellation before calling the handler and
after a successful exchange. A handler must respect the supplied budget
and leave closure to the library. The loop calls `close` once for each
acquired key and then `stop` once on all ordinary exits, including a
zero limit, invalid arguments or a failed close.

`count` includes only exchanges that completed before the deadline and
whose close succeeded. A final stop failure keeps that completed count.
`error` is zero on success or the first failure from admission, budget
checks, protocol operations, handler, close or stop. Unexpected positive
completion statuses return `-5`. The helpers run synchronously and grant
no network access on their own. For an application-owned loopback key
use [`net.serve`](#serving-a-bounded-batch), which borrows its listener.

### Ownership and waiting

Both plaintext and TLS programs include the shared checked resource functions from
[the C100 runtime source](../tools/pack-ir.c100). The
[rebuild check](seed-parallel-map.md#checked-scheduling-policy)
compares these functions with the embedded LLVM on each release.
TLS builds add [session policies](seed-tls.md#checked-operation-state)
for provider startup, stream setup, synchronous steps and cleanup.

| Function | Generated symbol | Decision |
| --- | --- | --- |
| `findResource` | `@slots23` | Scan the 16 key cells. Only installation searches for an empty slot. |
| `accessResource` | `@slots24` | Check identity and allowed kinds, then borrow the descriptor or retire it once. |
| `installResource` | `@slots25` | Issue one fresh positive key or discard the descriptor. |
| `waitResource` | `@waits26` | Validate the request and give a ready timer priority over data. |
| `drainResources` | `@waits27` | Close every live entry before TLS provider teardown, continuing after a failed close. |
| `launchFile` | `@rgate153` | Check the optional plaintext file argument and publish only a validated descriptor. |
| `claimFile` | `@rkeys154` | Revoke a plaintext launch grant before handing its descriptor to the table. |
| `grantPeer` | `@peert181` | Parse one canonical numeric endpoint into a private address slot. |
| `connectPeer` | `@peert182` | Enforce the deadline and cancellation, verify the peer and transfer or close the socket. |
| `serverGrant` | `@quota197` | Validate a numeric listener and bounded admission count. |
| `serverSocket` | `@quota198` | Reuse one private listener and retire it exactly once. |
| `serverNext` | `@quota199` | Check the original budget, prior stream and remaining authority. |
| `udpKind` | `@udpio193` | Select a datagram socket for the granted address family. |
| `udpTransfer` | `@udpio194` | Isolate connected sockets, constrain sends and verify the sender before publication. |
| `bindLoopback` | `@binds151` | Select TCP or UDP, the exact loopback address and port zero. |
| `startEndpoint` | `@ports43` | Control bind, listen and connect, transfer ownership or close on error. |
| `transportClock` | `@stamp152` | Validate monotonic time and convert to whole milliseconds. |
| `startTimer` | `@times48` | Validate the delay, arm a one-shot timer and transfer ownership or close on error. |
| `incomingAddress` | `@incom185` | Match the local socket address to the grant. |
| `incomingWindow` | `@incom186` | Check elapsed time and cancellation before proceeding. |
| `incomingStream` | `@incom187` | Bind once, accept under a deadline, then close the listener before publishing the stream. |
| `dnsGrant` | `@dnsup188` | Check the pinned query and build a private wire request. |
| `dnsWindow` | `@dnsup189` | Bound each operation by the deadline and cancellation timer. |
| `dnsReply` | `@dnsup190` | Verify sender, question, transaction and record. |
| `dnsExchange` | `@dnsup191` | Send one request and receive one bounded datagram. |
| `dnsRequest` | `@dnsup192` | Check input, manage socket lifetime and restore ID zero. |
| `acceptStream` | `@peers50` | Borrow a listener and transfer a verified peer to the plaintext or TLS installer. |
| `dialStream` | `@dials64` | Resolve the listener and validate its address before starting a connection. |
| `confirmStream` | `@dials65` | Check the pending error and the connected peer before reporting success. |
| `pairedStreams` | `@pairs94` | Require two distinct stream descriptors with reciprocal loopback endpoints. |
| `endpointIdentity` | `@dials66` | Validate a returned TCP or UDP address before using its family and port. |
| `createSocket` | `@opens68` | Select nonblocking close-on-exec TCP or UDP and require IPv6-only operation on IPv6 sockets. |
| `shutdownStream` | `@shuts69` | Require a plaintext stream key before closing its write side. |

`createSocket` accepts the TCP listener and stream kinds with either
address width. Datagram kinds must match the width. Invalid requests
return `-22` before opening a descriptor. A failed IPv6-only option
closes the new descriptor once and preserves the option error even
when cleanup fails. No descriptor is published until this step succeeds.
The Linux primitives execute `socket`, `setsockopt` and `close`.

The plaintext half-close borrows the live stream key. A stale key,
a listener or a datagram returns `-9` without calling `shutdown`.
The operation returns the kernel result and leaves the key available
for reads and explicit close. TLS uses its own shutdown protocol.

`endpointIdentity` checks the private address slot and the returned length
before reading any fields. It accepts only 16-byte IPv4 addresses at
`127.0.0.1` and 28-byte IPv6 addresses at `::1` with scope ID zero. Both
require a matching family and a nonzero port. IPv6 flow information does
not participate in identity. The Linux adapter exposes the family and
port together, the IPv4 address, the two halves of the IPv6 address and
the scope ID. On Linux x86-64 the returned identity has the family in
the low 16 bits and the port bytes in network order in the next 16 bits.
Zero indicates rejection.

For a bind, `bindLoopback` selects the stream or datagram role,
family, address bytes and length before socket creation. It permits
only `127.0.0.1` and `::1` at port zero so the kernel assigns the port.
The adapter fills a zeroed private slot, keeping IPv6 flow information
and scope zero. The TLS profile omits both datagram entry points.

For a local connection, `dialStream` borrows a live listener and calls
`getsockname` through the adapter. It checks the identity before requesting
a 16-byte IPv4 or 28-byte IPv6 connection. A missing or invalid address
returns `-13` without creating a socket.

After write readiness, `confirmStream` borrows the stream. It propagates
a failed `getsockopt`, returns the negative of a pending `SO_ERROR` in
the range 1 through 4,095 and returns `-5` for a malformed reply. Reading
the pending error clears it, so a zero requires a fresh `getpeername`
and a valid loopback peer with a nonzero port. A failed syscall keeps its
error and a malformed address returns `-13`. Neither probe closes its
borrowed descriptor.

The adapter passes a private address slot to each operation.
The C100 policy rejects a missing address, an unknown
kind or a mismatched UDP address length before creation. It calls listen
only after a successful TCP bind. Only a nonblocking connect can treat
`-EINPROGRESS` as a pending success. Other setup errors release the private
descriptor once and preserve the original error, even if close fails.
Installation takes ownership on entry. A full table or a TLS setup failure
cannot cause the caller to close the same descriptor twice.

Accepting a connection borrows the listener for one `accept4` call.
If `endpointIdentity` rejects the returned address, `acceptStream` closes the
peer once and returns `-13`, even if close fails. A valid peer transfers
to the installer. Failure to install the peer leaves the listener usable.

Aside from the explicit [peer](#one-outbound-tcp-peer) and
[listener](#one-inbound-tcp-connection) grants, a plaintext
program may start with no arguments or with exactly
`--input-file PATH`. Other argument lists exit silently with status 2
before opening a path. An invalid file reports the regular-file error
and exits with status 2. A valid descriptor, including descriptor zero,
stays private until `linux_file()` transfers it to the table. The grant
is spent even if the table is full or rollback fails. A later call
returns `-13`. TLS programs omit both file policies.

The clock policy requests `CLOCK_MONOTONIC` through a two-word slice.
It preserves negative Linux errors and treats unexpected positive
status as `-5`. A missing field, seconds outside 0 through
9,223,372,036,854,774 or nanoseconds outside 0 through 999,999,999
returns `-75`. The seconds limit leaves room for the largest fraction.
The policy discards submillisecond precision before adding the fraction.

The timer policy converts a delay of 1 through 60,000 milliseconds
to seconds and nanoseconds before creating a descriptor. The Linux
adapter requests a nonblocking, close-on-exec `CLOCK_MONOTONIC` timer.
An arming error closes the private descriptor once and preserves the
original error. Successful arming transfers ownership to the resource
table, which closes the descriptor if installation fails. Polling
leaves an expired timer readable until close.

The LLVM adapter owns slot field access, address layouts, Linux syscalls and OpenSSL
calls. Publication writes the descriptor and kind before the key.
Revocation clears the key before releasing TLS state. A close error
never makes the key live again. A successful poll returns one plus
the timer's event bits to the checked function. Zero means timeout
and negative values are syscall errors. The one-owner restriction
keeps the table stable between lookup and use.

A full table takes precedence over sequence exhaustion. The final
usable key is 9,223,372,036,854,775,806. Further attempts with a free slot
return `-75` without wrapping. The [platform test](../tools/test_seed_platform.py)
starts an instrumented executable at this key. Under a 32-descriptor
limit it creates and closes the final timer, then verifies 48 denied
installations and counts all 49 closes. The [policy test](../tools/test_seed_parallel_native.py)
also uses test callbacks to check error ordering without a socket.

### Operation results

Each operation returns i64. Negative results are Linux error numbers
with their sign reversed. These include `-9` for a bad key or kind,
`-22` for invalid arguments and `-24` for a full table.

| Operation | Behavior |
| --- | --- |
| `linux_listen()` | Bind nonblocking TCP to 127.0.0.1 on a kernel-selected port, listen with backlog 16 and return a listener key. |
| `linux_listen6()` | Bind nonblocking TCP to `::1` on a kernel-selected port and return a listener key. |
| `linux_connect(listener)` | Start a nonblocking connection to this live listener and return a stream key. |
| `linux_incoming(until, timer)` | Consume one [listener grant](#one-inbound-tcp-connection) and return an accepted stream after closing the listener. |
| `linux_next(until, timer)` | Accept the next stream under [one bounded listener grant](#bounded-plaintext-tcp-listener). |
| `linux_stop()` | Revoke the remaining attempts and retire the private listener. |
| `linux_query(until, timer, wire)` | Consume [one DNS grant](#one-explicit-dns-query) and replace the request with a verified reply on success. |
| `linux_peer(until, timer)` | Consume one [outbound grant](#one-outbound-tcp-peer) and return a confirmed TCP stream. |
| `linux_connected(stream)` | After loopback write readiness, check SO_ERROR and getpeername. Success is 0. |
| `linux_accept(listener)` | Return a stream key for a loopback peer in the listener’s address family or `-11` when the queue is empty. |
| `linux_paired(client, server)` | Borrow two live TCP keys and compare both directions. Return 0 for the two ends of the same loopback connection. |
| `linux_datagram()` | Bind a nonblocking IPv4 UDP socket to 127.0.0.1 on a kernel-selected port and return a datagram key. |
| `linux_datagram6()` | Bind a nonblocking IPv6 UDP socket to `::1` on a kernel-selected port and return a datagram key. |
| `linux_udp_peer(until, timer)` | Consume [one UDP grant](#one-connected-udp-peer) and return a connected datagram key. |
| `linux_send(local, peer, buffer)` | Send to a live loopback peer or use zero for the connected peer. Return bytes sent. |
| `linux_recv(local, peer, buffer)` | Receive one datagram from the expected UDP endpoint into a mutable byte view. Return bytes received. |
| `linux_file()` | Consume the sole read-only launch grant. Absent or already consumed returns `-13`. |
| `linux_clock()` | Return monotonic time in milliseconds. |
| `linux_timer(ms)` | Arm a one-shot monotonic cancellation timer for 1 through 60,000 ms and return its key. |
| `linux_wait(key, timer, direction, ms)` | Poll listeners and files for reading (0), or TCP and UDP sockets for reading (0) or writing (1). Pass timer 0 to disable cancellation. |
| `linux_read(key, buffer)` | Read a stream or granted file into a mutable byte view. Return bytes read or 0 at EOF. |
| `linux_write(stream, buffer)` | Send a byte view with MSG_NOSIGNAL and return the actual byte count. |
| `linux_shutdown(stream)` | Half-close the write direction. Success is 0. |
| `linux_close(key)` | Retire any live resource. Success is 0. |

In plaintext programs, `streamTransfer` (`@flows51`) checks that
`linux_read` and `linux_write` receive 1 through 65,536 bytes before
looking up a key. It allows TCP streams in either direction and regular
files for reading only. A single system call returns its actual count,
including a short transfer or EOF. A reported count larger than the
offered buffer returns `-5` and discards any staged read. The caller
controls retries under the original deadline.

A wait accepts 0 through 60,000 ms and returns 0 on readiness, including hangup or error.
Check the next operation for the outcome. An empty zero-time poll returns
`-11` and a positive wait that times out returns `-110`.
An expired timer returns `-125` even when data is ready in the same poll.
Cancellation stays active until the timer is closed. It acts at wait
boundaries and cannot interrupt an in-progress file read.

## Library operations

Import `std.net` for transport operations and `std.dns` for the bounded
wire codec. Imports alone grant no access to files, sockets or time. The
caller supplies checked function pointers. In the network examples the
private Linux declarations provide those pointers. An application can
also use scripted functions in the interpreter without a Linux grant.

Use `net.read_file(source, bytes, budget)` for a bounded read of the
single file grant. A `net.FileSource` supplies `clock`, `wait`, `open`,
`read` and `close`. It grants no write or path selection operation.
The [TCP example](../examples/network/loopback.c100) passes `linux_file`
as the opener. An invalid budget or expired deadline fails before
acquisition. The library waits and retries interrupted or temporarily
unavailable reads under the original deadline, including a one-byte
probe in separate storage when the destination fills. Successful reads
and EOF follow the same rules for a zero-length destination.

`FileRead.opened` distinguishes a missing grant from a read error
after acquisition. Each positive key is closed exactly once on normal
return paths, including cancellation and failure. The first failure
takes precedence over a close error. Check `transfer.error` before
using the data. A complete file has error zero and `eof` true. An
oversized file yields `-27` and a full prefix with `eof` false.
`transfer.count` is the number of bytes accepted into the destination,
excluding any probe byte. Scripted drivers must honor the buffer and
count contract. The library rejects excessive counts but cannot undo
writes by a faulty callback. A language trap terminates the process.

`net.accept_connected` waits for a client, checks its connection status
and accepts a peer from the supplied listener. It retries interrupted
or temporarily unavailable accepts under one deadline. On success the
caller owns the positive peer key. It keeps responsibility for closing
the listener and client on every path. The peer may be a different local
process. Authenticate it before relying on its identity.

Use `net.with_connection(tcp, endpoints, budget)` when the library
should own the lifetime of a single listener, client and accepted peer.
The [TCP example](../examples/network/loopback.c100) supplies a
`net.Tcp` and a `net.Endpoints` record. The latter supplies four functions.

| Field | Contract |
| --- | --- |
| `listen()` | Return a fresh positive listener key or a negative error. |
| `connect(listener)` | Begin a nonblocking connection and return a distinct positive client key or a negative error. |
| `exchange(client, peer)` | Use the two borrowed keys synchronously. Return zero or a negative error. |
| `close(key)` | Consume a key once, even on failure. Return zero or a negative error. |

The setup budget covers the connection and accept waits. The exchange
chooses its own transfer budgets. It must leave both keys open and
cannot rely on them after returning. Keys are integers, so this is a
driver contract. A saved key no longer authorizes access after close.
Zero or duplicate keys from opening callbacks and positive completion
statuses give `-5`. On each ordinary return the helper closes all acquired
keys in reverse order. It preserves the first failure, including a
cleanup failure when the exchange succeeded. A trap terminates the
program without resuming C100 callbacks. Linux reclaims open descriptors.

### Full-duplex transfers

Use `net.duplex(io,key,outbound,inbound,chunk,budget)` when both ends
of a connected plaintext TCP stream may send before reading. For
example, a protocol can send a fixed two-byte greeting while reading
a four-byte request. Inside a `net.Client` or `net.Service` handler
with the corresponding `linux_*` imports, use the borrowed key and
original budget.

```c100
auto io=net.Driver{clock:linux_clock,wait:linux_wait,read:linux_read,write:linux_write};
auto budget=net.Budget{until:until,timer:timer};
u8[4] request=[0,0,0,0];
u8[2] greeting=[80,73];
auto both=net.duplex(io,key,view(greeting,0,2),view_mut(request,0,4),1,budget);
if (both.error!=0) { return both.error; }
if (both.sent!=2 || both.received!=4 || both.eof) { return -5; }
```

Use disjoint views for the immutable outgoing bytes and mutable
destination. An overlapping loan fails at compile time with `E0500`.
The driver needs nonblocking reads and writes. Each round offers one
read and one write, each at most `chunk` bytes (1 through 65,536).
A stalled write still allows reads. A stalled read still allows writes.
If neither advances, the helper waits for input for up to one millisecond
before trying both again. This bounds the polling interval when output
becomes writable first. With one direction left it waits for that
direction under the remaining budget. Every attempt checks the same
absolute deadline and optional cancellation timer. A timer can expire
during a successful system call. That prefix still counts.

`net.Duplex.sent` and `received` record committed prefixes independently,
including on failure. A read returning zero sets `eof` and retires only
the read side. The helper keeps sending until all output is accepted or
an error occurs. An empty view skips that direction. The caller owns
half-close and framing. Waiting for a reply that requires a prior
half-close can exhaust the budget. Use separate operations for that
protocol. On retry, pass only the two uncommitted suffixes and honor
EOF. Use the [TLS helpers](seed-tls.md#transfer-a-complete-buffer)
for secure streams because a pending provider operation constrains
the next call.

A zero-length write result or excessive positive count gives `-5`.
A custom read callback must leave the unreported suffix untouched.
The helper cannot reverse mutations made by a faulty callback.
The operation borrows the driver, stream and storage. It grants no
socket access and leaves cleanup to the enclosing owner.

### Serving a bounded batch

Use `net.serve(server, listener, limit, budget)` to accept clients
independently of the connector. The application retains the listener.
The library accepts at most `limit` peers, one at a time. The caller
can resume with another batch after handling a timeout or cancellation.

```c100
auto server=net.Server{clock:linux_clock,wait:linux_wait,accept:linux_accept,
                       close:linux_close,handle:respond};
auto batch=net.serve(server,listener,2,net.deadline_with(linux_clock,2000,timer));
```

The handler has signature `i64 respond(i64 peer, i64 until, i64 timer)`.
It borrows the peer until return. For transfers, reconstruct
`net.Budget{until:until,timer:timer}` using these arguments. The library
cannot preempt a synchronous handler. The deadline covers the whole
batch, including retries after interrupted or temporarily unavailable
accepts. A zero limit performs no I/O. A nonpositive listener returns
`-9` and a negative deadline propagates the original error.

`net.Served.count` counts handlers and closes that both succeeded.
`error` is zero on completion. The first failed wait, accept, handler
or close stops the loop. Each acquired peer receives one close on
ordinary return, even after a handler error. A handler error takes
precedence over a close error. Zero keys, a repeated listener key or
positive completion statuses give `-5`. Drivers must supply fresh
keys and handlers must leave closure to the loop. The listener grants
no peer authentication. The listener keys used with this helper bind only to loopback.

The [platform test](../tools/test_seed_platform.py) queues two clients,
cancels an empty wait, reuses the listener and checks a partial batch
when a client sends EOF before its first byte. It injects `EINTR` and
`EAGAIN` on the second accept and checks descriptor lifetimes on both
address families. The [scripted tests](../examples/partial.c100)
cover descriptor exhaustion, invalid keys, timeout and cleanup errors.

### Matching the accepted stream

In the plaintext and TLS profiles, declare the following operation.

```c100
#extern_c i64 linux_paired(i64 client,i64 server);
```

The examples call it before the first transfer or TLS handshake. A
second local client could have reached the same listener first. Its
accepted stream shares the listening address and port. The checked
policy therefore compares each local endpoint with the opposite peer
using `getsockname` and `getpeername`. Each address must pass the usual
IPv4 or IPv6 loopback checks, including a nonzero port. The syscall
adapter exposes no addresses to application code. The operation does
not consume pending errors or close either key.

A stale key or wrong resource kind returns `-9`. A duplicate descriptor,
invalid address or mismatch returns `-13`. A syscall error propagates
and an unexpected positive completion returns `-5`. The examples close
all acquired resources on failure. This check associates two sockets.
It does not authenticate a process or replace TLS certificate checks.
The platform suite queues two connections to a single listener, crosses
the pairs in both directions and verifies the original keys still work.
It also interrupts each of the four address queries separately and
checks descriptor cleanup.

### Transfer tests

The TCP example first cancels an empty read. It then sends just the
one-byte frame header and checks that the expired timer still takes
priority over queued data. After retiring that timer, the receiver
calls `net.read_exact` for the entire frame. Its `cancel_idle` callback
polls first and arms a five-millisecond timer only when the queue
empties. The sender withholds the body until this second cancellation.
The receiver checks the reported one-byte prefix and the untouched
four-byte suffix. It resumes at `prefix.count` with the normal wait
operation and the original absolute deadline.

The [scripted example](../examples/partial.c100) exercises cancellation,
duplicate keys and competing errors. The [platform tests](../tools/test_seed_platform.py)
inject connection refusal, failed accept and a broken pipe, then check
every acquired descriptor against the close trace on both address families.
They also fail timer setup and body transfers after the header, and
verify that interrupted or temporarily unavailable reads still complete
the frame.

The independent client and server tests repeat the exchange using
`net.duplex` at both ends. They inject interruptions and backpressure,
cancel a client after a two-byte prefix, check its untouched suffix and
finish another client with orderly half-closes. The trace accounts for
every socket and timer close. Scripted drivers cover malformed counts,
a reset after progress, EOF with output pending and cancellation
between the read and write of one round.

A second loopback test keeps the receiver open without reading. It fills
the real TCP send queue through a nonblocking write that returns
`-11`, observes a write timeout and sends a token in the reverse
direction. `net.duplex` must read that token before cancellation
despite the full send queue. A separate timer cancels a waiting
one-byte send.
A delayed acknowledgment can permit a successful send before the timer
expires. Retries use the original deadline. Closing the peer with
unread data then resets the connection. The checked client distinguishes
the reset (`-104`) from EOF, verifies that the destination byte is
unchanged and checks the broken pipe (`-32`) on the next write.
The test runs on IPv4 and IPv6 at O0 and O2.

The stream driver takes four thin functions. It uses one
absolute deadline across interrupted waits, would-block retries and
partial transfers. Reads report EOF separately. Both transfer helpers
return the completed prefix count even on failure. The example limits
writes to two bytes per call, checks that a timed cancellation leaves
queued data intact and verifies EOF with an untouched sentinel byte.

A successful wait can return control after the deadline. The library
reads the monotonic clock again before acting on readiness. At or past
the deadline it returns `-110`, leaving pending input queued and the
completed prefix intact. A clock error propagates. A clock that moves
backward across the wait returns `-22`. A failed wait, including timer
cancellation, retains its own error. Interrupted waits retry with the
remaining budget. These are checks at operation boundaries. They cannot
interrupt a synchronous callback already in progress.

The platform test supplies a deterministic clock backed by fresh timer
keys. On IPv4 and IPv6 it expires the budget after a listener becomes
ready, between two bytes of a stream and before sending or receiving a
datagram. It then reads the pending input on the same sockets to
verify the failed operation left it intact. The trace checks the exact
transfer counts and closure of each file, timer and socket.

Clock callbacks return monotonic milliseconds or a negative error.
Wait callbacks must return zero or a negative error. Transfer callbacks
must respect the granted view and return a count or negative error.
`-4` and `-11` denote interrupted and temporarily unavailable operations.
Unexpected positive waits, oversized counts and incomplete datagram sends
produce `-5`. No library can undo writes made by an incorrect callback.
The Linux adapter stages receive data and commits only a valid prefix.

Run [scripted transfers](../examples/partial.c100) and
[wire checks](../examples/wire.c100) directly from a checkout
with `bin/c100 interpret FILE` or `bin/c100 run FILE --opt 2`. Neither
program requires networking.

## Selecting IPv6

For TCP replace both the declaration and invocation of `linux_listen()`
with `linux_listen6()`. The connector uses the live listener's family.
For UDP change the declaration and both `DatagramPair` callbacks
from `linux_datagram` to `linux_datagram6`. The same clock, timer,
wait and close operations work on either family. The profile requires
Linux IPv6 loopback support for these calls. It never retries over IPv4.

Every IPv6 socket requires a successful `IPV6_V6ONLY` before bind or
connect. An option failure closes the socket and returns the error.
Only `::1` with scope ID zero is accepted. Both families check the
kernel address length and exact loopback address before use.

## Datagram boundaries

Use `net.with_datagrams(pair)` to let the library own two local UDP
endpoints for a single exchange. The [datagram](../examples/network/datagrams.c100)
and [DNS](../examples/network/resolver.c100) examples supply a
`net.DatagramPair` with four callbacks.

| Callback | Contract |
| --- | --- |
| `bind_server()` | Bind the server and return a fresh positive key or a negative error. |
| `bind_client()` | Bind a client in the same address family and return a distinct positive key or a negative error. |
| `exchange(client, server)` | Borrow both keys until return. Own any timers and choose the transfer budgets. Return zero or a negative error. |
| `close(key)` | Retire one key and report success or a negative error. |

Both binders may use the same function. The helper rejects zero or a
duplicate key with `-5` and skips the exchange on any acquisition
failure. It closes each acquired key once on ordinary return, client
first, and preserves the first failure even if a later close fails.
Positive exchange and close results become `-5`. The callbacks remain
responsible for choosing compatible families. The helper grants no
additional network access.

The [platform tests](../tools/test_seed_platform.py) check scripted
bind, cancellation and cleanup failures without sockets. The Linux
tests reserve 15 of the 16 resource slots, repeatedly fail the second
bind, and verify that a fresh endpoint still fits. They inject failures
during acquisition, exchange and close and check descriptor retirement
order on both address families.

The plaintext loopback profile adds a checked C100 function,
`transferPacket` (`@dgram49`). The Linux adapter owns the socket
address storage and issues the system calls. The policy resolves both
keys and uses `endpointIdentity` to check the peer’s bound address before
permitting one send or receive. It uses the same check on the sender
address returned by a receive.

Loopback pair operations require two live datagram keys, even for a zero-length
view. Invalid keys return `-9` before touching the queue. The kernel supplies
the peer address from its bound socket. The receiver checks the source
family, loopback address and port against that endpoint. Mixing IPv4 and
IPv6 keys returns `-97` before sending or consuming a message. This compares addresses
only. A port may be reused after its original socket closes.

One send transmits one message. An empty message returns 0 and is distinct
from an empty queue (`-11`). Each family rejects views over 65,507 bytes
with `-90`. Language limits on array and view sizes still apply. A wrong
sender (`-13`) or message too large for the receive view (`-90`) consumes
one datagram and leaves the entire destination unchanged. The policy
checks the sender first, so a message with both faults returns `-13`.
A missing or invalid peer address from the initial lookup fails before
reading from the socket. The compiler discards the staged bytes on failure. On success only the received prefix
changes. The example uses the same absolute deadlines and timer checks
as the stream helpers. Cancellation at the wait leaves queued data intact.

## One connected UDP peer

A plaintext Linux x86-64 application may import
`#extern_c i64 linux_udp_peer(i64 until,i64 timer);`.
The launcher grants one connected UDP socket with `--udp-peer PIN`.
Use the [numeric endpoint syntax](#one-outbound-tcp-peer) for one IPv4
or IPv6 address and port. The first acquisition attempt consumes the
grant, including on error. Missing and consumed grants return `-13`.
This option excludes TCP grants, DNS, file input and TLS. No lock,
environment variable or application data can choose the endpoint.

For a local test save the following example as `main.c100` and have a
UDP service at 127.0.0.2 port 9000 respond to `ping` with `PING`.

```c100
module packets;
import std.net;

#extern_c i64 linux_clock();
#extern_c i64 linux_udp_peer(i64 until,i64 timer);
#extern_c i64 linux_wait(i64 key,i64 timer,i32 direction,i32 ms);
#extern_c i64 linux_send(i64 local,i64 peer,slice<u8> bytes);
#extern_c i64 linux_recv(i64 local,i64 peer,slice_mut<u8> bytes);
#extern_c i64 linux_close(i64 key);

i64 exchange(i64 key,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto io=net.Datagrams{clock:linux_clock,wait:linux_wait,send:linux_send,receive:linux_recv};
    u8[4] request=[112,105,110,103];
    u8[4] reply=[0,0,0,0];
    i64 sent=net.send_packet(io,key,0,view(request,0,4),budget);
    if (sent<0) { return sent; }
    i64 got=net.receive_packet(io,key,0,view_mut(reply,0,4),budget);
    if (got<0) { return got; }
    if (got!=4 || reply[0]!=80 || reply[1]!=73 || reply[2]!=78 || reply[3]!=71) { return -5; }
    return 0;
}

i32 main() {
    auto client=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_udp_peer,
                           close:linux_close,handle:exchange};
    auto budget=net.deadline_with(linux_clock,2000,0);
    i64 outcome=net.with_peer(client,budget);
    if (outcome==0) { return 0; }
    if (outcome==-13) { return 3; }
    return 1;
}
```

```sh
bin/c100 run main.c100 --linux-loopback --udp-peer 4:7f000002:9000
bin/c100 run --project . --linux-loopback --udp-peer 4:7f000002:9000
```

An executable built with `--linux-loopback` also accepts the grant at
launch. Socket creation uses a nonblocking close-on-exec descriptor
and IPv6-only mode for IPv6. Acquisition checks the absolute deadline
(up to 60000 ms), borrowed timer, `SO_ERROR` and the exact kernel peer
address before publishing the key. UDP connect selects the peer locally.
It does not confirm remote availability, authenticate packets or provide
confidentiality. The grant permits arbitrary application datagrams to
that endpoint for the lifetime of the key.

Pass the positive key as `local` and **zero** as `peer` for both operations
of `net.Datagrams`. A zero peer never selects an ordinary loopback key.
Mixing the connected key with another key in either direction fails with
`-9` before I/O. The key also cannot be used for stream operations.
Only `linux_close` retires the key. `net.with_peer` closes it on ordinary
handler return, including timeout and cancellation. A failure during
installation closes the unpublished socket. After close, the key is stale.

The caller may exchange multiple messages under one budget. Each send
uses the socket's connected destination with no address argument.
The kernel filters by source. The runtime checks every received address,
port and IPv6 scope against the original pin before publishing the prefix.
A source mismatch returns `-13`, truncation `-90`. Negative returns preserve
the receive buffer. A zero byte count is an empty message. As for local
datagrams, `net.send_packet` and `net.receive_packet` retry interrupted or
temporarily unavailable transfers under the original budget. A ready
timer cancels a wait with `-125` without consuming a queued packet.
Expiry returns `-110`. Neither can undo an already completed transfer.

## Local DNS resolution

The [resolver](../examples/network/resolver.c100) uses the same UDP
authority to exchange DNS packets with a deterministic server on
127.0.0.1. Build it with the loopback flag and no file argument.
Its dependencies are `std.net` and `std.dns`. Run from a checkout with a direct
installation using

```sh
bin/c100 run examples/network/resolver.c100 --linux-loopback
```

The application first checks a cancelled wait. It then sends four
transactions with separate IDs. The server answers `node.test` with
127.0.0.1 or ::1 and a TTL of 60 seconds, and returns NXDOMAIN for
`mode.test` with either question type. Both record types run on each
transport family in the loopback test.
Both sides use the same C100 datagram helpers and share one deadline per
transaction. They exchange no public DNS traffic and open no files.
The returned address grants no authority to connect to it.

The [wire codec](../std/dns.c100) accepts one A/IN question through
`query`, `respond` and `answer`, or one AAAA/IN question through
`query6`, `respond6` and `answer6`. The former uses a u32 with the first
octet in the high byte. The latter uses `Address6`, a fixed array of
16 bytes in network order. A lowercase ASCII hostname may contain up
to 253 bytes with no final dot. Labels contain 1 to 63 letters, digits
or internal hyphens. Request and response builders return the encoded
length, or zero with the destination unchanged on failure.

The decoder checks the echoed question, ID, flags and counts. A successful
reply must be authoritative with one matching record, a pointer back to
the question, a 31-bit TTL and exactly four or sixteen address bytes.
A malformed reply yields `-74` and a negative reply yields `-2`. Both
return zero address bytes and TTL. The largest question occupies 271 bytes
and the largest AAAA response occupies 299. The example limits queries to
32 bytes and replies to 56. It does not implement a recursive resolver,
search domains, DNSSEC, retries over TCP, caching or arbitrary name servers.

## One explicit DNS query

A plaintext Linux program importing `linux_query` may ask one question
of one numeric IPv4 or IPv6 UDP resolver. The launcher must supply
`--dns-query PIN HOST TYPE`. Use the [TCP pin syntax](#one-outbound-tcp-peer)
for the exact resolver address and port. HOST uses the lowercase ASCII
label rules above and must include a letter in the final label. TYPE is
exactly `A` or `AAAA`, independent of the transport family. The first
attempt spends the grant, including on error. A missing grant or a second
attempt returns `-13`. The grant excludes TCP peer and listener imports,
TLS and input-file arguments. No resolver settings come from the system,
the project lock or environment variables.

For a controlled example save this file as `main.c100`.

```c100
module lookup;
import std.dns;

#extern_c i64 linux_clock();
#extern_c i64 linux_query(i64 until, i64 timer, slice_mut<u8> wire);

i32 main() {
    u8[9] host=[110,111,100,101,46,116,101,115,116];
    u8[55] wire=[
        0,0,0,0,0,0,0,0,0,0, 0,0,0,0,0,0,0,0,0,0,
        0,0,0,0,0,0,0,0,0,0, 0,0,0,0,0,0,0,0,0,0,
        0,0,0,0,0,0,0,0,0,0, 0,0,0,0,0
    ];
    usize n=dns.query(view(host,0,9),0,view_mut(wire,0,55));
    if (n!=27) { return 1; }
    auto request=wire;
    i64 now=linux_clock();
    if (now<0) { return 1; }
    i64 got=linux_query(now+2000,0,view_mut(wire,0,55));
    if (got==-13) { return 3; }
    if (got==-2) { return 4; }
    if (got<0 || got>55) { return 1; }
    auto answer=dns.resolver_answer(view(request,0,n),view(wire,0,cast<usize>(got)));
    if (answer.error==0 && answer.address==2130706433 && answer.ttl==60) { return 0; }
    return 1;
}
```

With a test resolver on 127.0.0.2 port 5300 replying to `node.test` with
127.0.0.1 and TTL 60, run either command. A program built with
`build --linux-loopback` also accepts the grant at launch.

```sh
bin/c100 run main.c100 --linux-loopback --dns-query 4:7f000002:5300 node.test A
bin/c100 run --project . --linux-loopback --dns-query 4:7f000002:5300 node.test A
```

Pass a zero-ID `dns.query` or `dns.query6` request in a buffer of at least
the request length plus 28 bytes and at most 299 bytes. The adapter compares
the request against the exact grant, gets a fresh transaction ID from
Linux `getrandom` and sends only the privately constructed question from
a new nonblocking UDP socket. It checks the first response's source
address and port, transaction ID, echoed question, flags, section counts
and record bounds. No second query, search suffix, CNAME, additional
record, TCP fallback, cache or connection permission follows. UDP and
a random 16-bit ID do not authenticate the data. This interface does
not validate DNSSEC.

On success the result is the byte count. The adapter restores ID zero
and publishes only the validated reply, preserving the remaining buffer.
`dns.resolver_answer` and `dns.resolver_answer6` accept the same direct
answer format as `answer` and `answer6` plus replies with recursion
available (flags 0x8180 or 0x8580). A bare NXDOMAIN with only the echoed
question returns `-2`. Other malformed replies return `-74`, an unexpected
sender or wrong question supplied by the program returns `-13`, and an
invalid capacity or oversized datagram returns `-90`.

Use an absolute monotonic deadline up to 60000 ms away and a borrowed
cancellation timer or zero. Expiry returns `-110`, cancellation `-125`, a
stale timer `-9` and an excessive budget `-22`. Socket and entropy failures
return negative errors. Every failure leaves the caller's buffer unchanged.
Cancellation after transmission cannot retract a question. The adapter
closes its socket before checking the final budget and publishing a reply.

## Limits and verification

Loopback confines addresses but does not authenticate peers. Other local
processes can connect to the listener. Plaintext programs need an explicit
[peer grant](#one-outbound-tcp-peer) for an outbound remote connection.
A separate [listener grant](#one-inbound-tcp-connection) permits one
inbound connection. A [bounded listener grant](#bounded-plaintext-tcp-listener)
permits up to 64 sequential accepts under one deadline. A [UDP grant](#one-connected-udp-peer) permits
messages on one connected socket. A [DNS grant](#one-explicit-dns-query) permits one
UDP question to a fixed endpoint. Plaintext programs have no system resolver, TLS or filesystem writes. The
[separate TLS grant](seed-tls.md) supports a loopback pair, a
[verified outbound client](seed-tls.md#outbound-tls-client) or an
[inbound server](seed-tls.md#inbound-tls-listener) with a single or
[bounded](seed-tls.md#bounded-tls-listener) listener. Use a trusted launch path.
The final path component must be a regular file and cannot be a symlink.
Parent directory traversal uses normal Linux path resolution. Even a
nonblocking regular file read may block on storage. The deadline does
not impose a hard real-time bound.

Run the [regression suite](../tools/test_seed_platform.py) with
`python3 tools/test_seed_platform.py --stream "$C100_IR"`.
Add `--trace` for a syscall audit with strace and `--zero build/c100`
to cross-check the source with stage zero. It tests both LLC optimization
levels 0 and 2, invalid signatures and grants, borrow and bounds checks,
a low descriptor limit, scripted short writes, partial failures, empty
datagrams, truncation and unexpected senders. Outbound tests use only
controlled local servers on 127.0.0.2 and ::1. Resolver tests check
wrong ports, truncated and altered replies, transaction mismatches,
timeouts, cancellation, interrupted receives, short entropy reads
and failed closes. Connected UDP tests check mixed keys, empty messages,
table exhaustion and cancellation. They also alter the returned port and
IPv6 scope after a real receive and verify that no bytes reach the caller.
Bounded listener tests serve 64 clients under a 32-descriptor ceiling,
inject backpressure and release failures, cancel a second wait, exhaust
the public handle table and trace private listener cleanup on exit or
trap. Outbound TCP tests check grant reuse, cancellation, failure to connect, late completion and injected peer
identity mismatches before any application write. Nonlocal address
fixtures only exercise argument parsing. The [CLI tests](../tools/test_direct_commands.py)
also check file and project runs, stale graph refusal and process
arguments. The platform trace checks that each outbound socket closes
once, that rejected peers receive no application bytes and that successful
writes follow both peer checks.
The connection tests suppress
the first replies from `getsockname`, `getsockopt` and `getpeername`
for IPv4 and IPv6. They verify the error, syscall order, subsequent reuse
of both handles and exactly one close per descriptor. A separate test
clears the returned port after two real `accept4` calls on each family.
The trace must show each accepted descriptor closing immediately and the
listener remaining usable after the first rejection. The UDP test
clears the peer port on the first receive attempt. The trace must show
only one `recvfrom` across that rejection and the successful retry,
which reads the original datagram.
