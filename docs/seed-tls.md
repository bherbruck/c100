# Direct loopback TLS 1.3

The Linux x86-64 stream compiler accepts `--linux-loopback-tls` as a
separate explicit provider grant. The [example](../examples/network/secure.c100)
schedules both endpoints in C100 on one thread. It authenticates the
server, sends a framed request in three writes, receives the response
and exchanges authenticated shutdown alerts. It needs a local OpenSSL 3
installation. No C compiler, generated C or foreign adapter is involved.

Before the handshake the example [matches both endpoints](seed-platform.md#matching-the-accepted-stream)
of the accepted stream to its client. The check also works with IPv6.
It releases both keys on failure and keeps all TLS identity checks.

The ordinary [loopback profile](seed-platform.md) has no provider
dependency. It rejects TLS operations. Conversely, the TLS profile
rejects plaintext read, write and shutdown, file grants, datagrams and
arbitrary imports. Both use process-local checked handles with a 16-slot
limit, a kernel-chosen loopback port, timers and explicit close. Async
tasks and parallel workers are outside both profiles.

The example uses `net.with_connection` to own the listener, client and
accepted peer. The exchange only borrows the stream keys. A connection
setup failure, identity mismatch, failed handshake or rejected request
still releases the acquired keys in reverse order.

The example uses IPv4. To use IPv6, replace the declaration and call
of `linux_listen()` with `linux_listen6()`. The connection then uses
[IPv6-only loopback](seed-platform.md#selecting-ipv6). The TLS identity
remains `localhost`, with the same CA and SAN checks. Neither family
permits plaintext fallback.

## Build and run

Use a trusted [direct installation](direct-dist.md). Set `CA` to a PEM
trust file, `CHAIN` to the server certificate and its intermediate chain
in PEM format, and `KEY` to the corresponding unencrypted PEM private
key. The certificate must have a matching DNS subject alternative name
for `localhost`. To test without supplying a key, use the regression suite
below. It creates its own disposable certificates.

From the extracted installation run

```sh
mkdir -p build
src=examples/network/secure.c100
bin/c100 lock "$src" --linux-loopback-tls -o build/secure.lock
bin/c100 build "$src" --linux-loopback-tls --locked build/secure.lock --opt 2 -o build/secure
build/secure --tls "$CA" "$CHAIN" "$KEY"
bin/c100 run "$src" --linux-loopback-tls --locked build/secure.lock --tls "$CA" "$CHAIN" "$KEY"
```

Select `--linux-loopback-tls` explicitly for each command. Only `run`
accepts the three launch paths, and it requires all three. It checks they
name readable regular files. Pass `--root DIR` to override the import
directory. The lock covers the source graph. Credentials and provider
libraries remain separate host responsibilities. Neither a lock file nor
the presence of a TLS declaration authorizes the dynamic link by itself.

The C100 planner records argument positions and a dedicated link action.
The launcher passes credential paths only to the resulting application
after planning. Plain builds keep their static linker path. The planner
rejects other input grants, `--linux-loopback`, `--c-api`, `--async`
and `--print-result` in combination with the TLS profile.

## Use a project entry

Create a project with the example as its entry. Use the same CA, chain
and key as above. Only the running application receives those files.

```sh
mkdir -p build/secure-app
cp examples/network/secure.c100 build/secure-app/main.c100
cp examples/network/frames.c100 build/secure-app/
bin/c100 lock --project build/secure-app --entry --linux-loopback-tls -o build/tls-pins
PATH='' bin/c100 lock --project build/secure-app --entry --linux-loopback-tls --verify build/tls-pins
bin/c100 build --project build/secure-app --linux-loopback-tls --locked build/tls-pins --opt 2 -o build/tls-app
build/tls-app --tls "$CA" "$CHAIN" "$KEY"
bin/c100 run --project build/secure-app --linux-loopback-tls --locked build/tls-pins --tls "$CA" "$CHAIN" "$KEY"
```

The [project snapshot rules](seed-platform.md#use-a-project-entry) apply.
Use the TLS flag on every command, even when supplying a reviewed lock.
Lock verification checks the TLS declarations and the source graph.
A mismatched lock stops compilation. A changed entry, dependency or
lock detected after linking stops launch or publication. Executable
caches and certificate proof requests are unavailable in this profile.

## Raw compiler interface

The project flags are `--linux-loopback-tls-project`,
`--linux-loopback-tls-project-locked` and `--linux-loopback-tls-lock`.
They use the [project descriptors](direct-dist.md#project-input).
Set `C100_IR` to the path of `bin/c100-ir`. The project command
uses the checkout as the trusted standard library for `std.net`.

```sh
mkdir -p build
"$C100_IR" --linux-loopback-tls-project < examples/network/secure.c100 3< examples/network 4< . > build/secure.ll
llc -O=2 -filetype=obj -o build/secure.o build/secure.ll
ld -e _start --dynamic-linker /lib64/ld-linux-x86-64.so.2 --fatal-warnings \
    -o build/secure build/secure.o -l:libssl.so.3 -l:libcrypto.so.3 -lc
build/secure --tls "$CA" "$CHAIN" "$KEY"
```

The Linux dynamic loader, glibc and the two named provider libraries are
part of the trusted runtime. Use stable trusted paths, a controlled launch
environment and appropriate permissions. OpenSSL opens these files itself
and can follow symlinks. Certificate loading and verification can block.
The network wait budget does not bound startup or provider CPU time.

The executable requires exactly the three paths after `--tls`. It disables
provider configuration loading and passphrase prompts. Missing files,
bad arguments and a mismatched key fail before application entry with
exit status 2. The example exits 0 on success, 1 on a network, verification
or protocol failure and 101 on a checked trap.

## Operation contract

Use the exact private prototypes in the example. The compiler binds
`linux_connect` to a client session and `linux_accept` to a server session.
The program never receives the provider pointer, descriptor, paths or key
material. The client sends SNI and verifies the chain against the supplied
CA file and the fixed hostname. Wildcards and Common Name fallback are
disabled. The server does not require a client certificate. This profile
does not offer arbitrary hosts, client authentication, certificate
revocation services, ALPN, session tickets or earlier protocol versions.

After write readiness and `linux_connected`, drive the following operations
on each side. Try buffered operations before waiting on a socket.

| Operation | Completion |
| --- | --- |
| `linux_handshake(key)` | Returns 0 after a successful handshake. Plaintext is unavailable before completion. |
| `linux_push(key, bytes)` | Writes a nonempty immutable byte view and returns the accepted prefix length. |
| `linux_pull(key, bytes)` | Reads into a nonempty mutable view and returns the received count. Only a peer shutdown alert permits EOF (0). |
| `linux_finish(key)` | Exchanges shutdown alerts. Returns 0 on completion. |
| `linux_close(key)` | Releases provider state and the socket. Also usable for cancellation or a failed session. |

A pending operation returns `-11` for read readiness or `-115` for write
readiness. Either operation can require either direction. Use
`linux_wait` with the indicated direction and the remaining time from one
absolute deadline. A timer cancellation returns `-125` from the wait.
The [transport helpers](../std/net.c100) recompute the
remaining wait after an interrupt.

Retry only the pending operation with the same size and write bytes.
Each slot keeps a private stable buffer across retries. The provider
binding permits 1 through 16,384 bytes per call, subject to the language's
own view limits. An invalid size returns `-22`, an invalid key returns
`-9`, and a protocol, authentication or operation-order failure returns
`-71` and makes the session unusable. Failed reads do not modify the
destination. A bare TCP close is an error. Closing clears the private
buffer. Program exit, including a checked trap, releases remaining live
handles and provider contexts. The single-threaded process blocks SIGPIPE
so a failed socket write can be handled as a provider error.

## Drive a handshake or shutdown

`net.TlsControl` carries the clock, wait and step callbacks without
granting application reads or writes. Use `linux_handshake` as the step
before exchanging data and `linux_finish` after it. Both helpers return
zero on completion or a negative error. They borrow the keys. Keep the
same operation through a pending retry, and close both keys on failure.

```c100
auto start=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_handshake};
if (net.tls_pair(start,client,server,budget)!=0) { return false; }
```

Use `tls_pair` when both endpoints run on this thread. Each round
advances only unfinished peers. A blocked peer can require either
read or write readiness. When both are blocked, both readiness results
are checked before retrying. A ready client cannot hide a cancelled or
invalid server. If neither is ready, the wait is at most one millisecond
before another round. After one peer finishes, only the unfinished peer
can consume the remaining budget.

Use `net.tls_complete(start,key,budget)` when the other peer makes
progress independently. It waits only in the direction requested by the
provider. Both helpers check the same absolute deadline on retries and
honor timer cancellation before a new step. Neither grants network
access, extends the loopback address policy or changes how the provider
authenticates a peer.

## Transfer a complete buffer

The [example](../examples/network/secure.c100) constructs a
`net.Tls` value with `linux_clock`, `linux_wait`, `linux_pull` and
`linux_push`. A plaintext `net.Driver` cannot be passed in its place.
The type separates the two retry protocols. The explicit provider grant,
credential validation and successful handshake establish the security of
the actual connection. A caller supplying test callbacks still controls
their behavior.

After the handshake, use the same absolute `net.Budget` for the whole
exchange. Both operations borrow the stream. The caller retains the key
and must close it on failure.

```c100
auto io=net.Tls{clock:linux_clock,wait:linux_wait,pull:linux_pull,push:linux_push};
auto sent=net.tls_write_all(io,client,view(request,0,5),2,budget);
if (sent.error!=0) { return false; }
auto got=net.tls_read_exact(io,server,view_mut(input,0,5),budget);
if (got.error!=0 || got.eof) { return false; }
```

The returned `net.Transfer.count` includes every byte already committed,
even on a later timeout or cancellation. A clean alert before the read
finishes sets `eof`. A truncated TLS connection sets `error` to `-71`.
Neither response is a complete message. A write chunk must be 1 through
16,384 bytes. A zero write or an impossible positive count gives `-5`.
Empty valid transfers make no provider calls.

Each iteration checks the clock. With a timer, a zero-time poll also
checks cancellation before a buffered transfer, including when decrypted
data is already available. After readiness or a would-block result on
this poll, the helper samples the clock again. If the deadline has
expired it returns `-110` without calling the provider. A timer firing
after that poll is observed at the next wait boundary. The helper tries
the provider before any blocking wait. A pending read may need write
readiness and a pending write may need read readiness. The retry keeps
the same view and deadline. On a failed wait the provider may still
require exactly that operation and buffer. The example abandons the
exchange and closes both streams.

The [offline suite](../tools/test_seed_tls.py) uses a scripted driver to
force short transfers, opposite-direction waits, invalid counts and
partial failures through the interpreter and both native optimization
levels. With OpenSSL it cancels a write and a buffered read, then uses
a fresh budget to finish consuming the original data.

## Checked operation state

Nine functions in [the C100 runtime source](../tools/pack-ir.c100)
control startup, session setup, each synchronous TLS step and cleanup.
The [template verifier](seed-parallel-map.md#checked-scheduling-policy)
compares the nine embedded functions with a fresh compilation. Plaintext
programs omit them.

| Function | Generated symbol | Responsibility |
| --- | --- | --- |
| `authorizeTls` | `@grant72` | Require the launch flag and three paths, block SIGPIPE and initialize the provider without automatic configuration. |
| `configureTls` | `@grant73` | Require TLS 1.3 for both roles, peer verification for the client, a matching PEM identity for the server and disabled session tickets. |
| `installSession` | `@setup71` | Reserve a stream slot, attach the session, check the role and revoke on failure. |
| `advanceTls` | `@txfer150` | Validate the stream key, authorize staging, save the retry size and dispatch one step. |
| `tlsRequest` | `@steps31` | Check the operation and size, then stage new writes or require identical retry bytes. |
| `dispatchTls` | `@pumps74` | Select a single provider operation and distinguish verification results, errors and the first shutdown alert. |
| `tlsOutcome` | `@steps32` | Check the provider result, choose the next state and authorize any read prefix. |
| `releaseSession` | `@purge148` | Detach and free the session, then wipe the entire record buffer. |
| `retireProvider` | `@purge149` | Disarm the provider, drain keys, release contexts and finish cleanup once. |

The startup policy checks the argument count before the adapter reads
the flag. Only a successful grant lets the adapter read path pointers
or create contexts. The policy passes the TLS 1.3 version for both
protocol bounds and disables the session cache on each context.
It requires success on both contexts before reading the trust file.
A startup failure exits through provider cleanup before application
entry. The adapter owns the raw argument pointers, signal mask and
OpenSSL calls. Contexts and paths remain opaque in C100.

The slot table consumes the descriptor on reservation, including a
failed reservation. After a successful reservation the new key owns
the descriptor and any OpenSSL object. C100 passes the opaque session
handle to callbacks for setup and teardown. A client requires both an
exact DNS SAN match during verification and successful SNI configuration.
A server selects the accept state. Setup returns the key only on success.
If allocation, attachment or identity configuration fails, the policy
revokes the key once and reports -71 even if closing the descriptor fails. OpenSSL
owns the protocol, trust store, certificate validation and session memory.

Revocation clears the key before releasing a session. The policy detaches
the handle before calling `SSL_free` and wipes all 16,384 bytes of the
staging buffer before closing the descriptor. A slot without a session
skips both provider calls. On exit, including a trap or partial startup,
the policy clears the provider grant and both context pointers before
draining live keys. It never retries a failed close or skips later
closes. It keeps the first close error, releases each distinct
non-null context and calls `OPENSSL_cleanup` once. Process exit preserves
the original exit status. A second cleanup does nothing.

C100 resolves the key in one table scan per step. It checks the key
range before lookup, the returned index before reading the other fields
and the stream kind and descriptor before borrowing the slot. A detached
session fails with -9. No bytes are staged on those failures. Switching
operations while one is pending is a fatal protocol error, even for an
empty view. An invalid size on the same operation leaves the pending
state intact. A cancelled wait also leaves it intact. The caller can retry with the original
arguments or close the key.

The request policy can stage bytes through the private adapter. Only
after acceptance does C100 save the retry size and clear the thread's
provider error queue. C100 selects the OpenSSL operation via
a typed callback and requests the error immediately on the same thread
after a failed operation. A zero from shutdown means the first alert
has been sent, so C100 waits for the peer without querying the error
queue. Successful handshakes require a zero verification result.
The numeric verification code cannot request a retry. Only a successful
read within the original view permits copying any bytes back. An
authenticated EOF permits shutdown. After a fatal error the caller
can only close the key.

The C100 policy takes opaque slot and staging handles valid for one
step. Only the adapter can access the corresponding storage. No
additional thread, timer, buffer allocation or provider call is required
to run the policy. Wait budgets and cancellation remain with the caller.

## Verify offline

From the source checkout set `C100_BIN` to the direct installation's
`bin` directory and run

```sh
python3 tools/test_seed_tls.py --stream "$C100_BIN/c100-ir" --cli "$C100_BIN/c100" --trace
```

The suite uses the local OpenSSL 3 command to create two temporary roots
and signed leaves. At LLC levels 0 and 2, it exercises cancelled
handshakes, retries, short reads, authenticated EOF and truncated
connections. It rejects an untrusted CA, a wrong DNS name, a Common
Name without a SAN and encrypted or mismatched keys. It also checks
the separation of TLS and plaintext imports. Seven startup probes
replace individual provider calls with a failed initialization, a null
client or server context, a rejected minimum or maximum version, a
failed key check or a rejected ticket setting. Each requires status 2.
The trace checks that no socket opens and that the first five failures
precede any reads of the supplied files. Four session probes force
allocation, descriptor attachment, DNS name setup and SNI setup to fail
individually in the provider adapter. Each requires -71. The trace checks
for one close per socket, client first, without accepting a peer.
A teardown probe installs a session and a second descriptor in the real
slot table. It checks revocation before session release, both ends of
the cleansed record, further cleanup after an interrupted first close,
and the order and count of context releases and provider shutdown.
A separate read probe counts table scans and records the retry size
at the provider error reset. Invalid keys, a detached session, a timer,
an invalid size and a changed retry size must all leave the provider
untouched. The valid request reaches a simulated provider once.
The [scripted policy tests](../tools/test_seed_parallel_native.py) also
compare stage zero, the standalone interpreter and native execution for
retry decisions, verifier errors and exact prefix lengths. The
`--cli` option checks locked builds, launch grants and failed publication.
The optional `--trace` requires strace and audits process arguments and
descriptor cleanup. Add `--zero build/c100` to cross-check the C100 source.
