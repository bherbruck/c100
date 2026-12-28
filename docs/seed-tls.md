# Direct loopback TLS 1.3

The Linux x86-64 stream compiler accepts `--linux-loopback-tls` as a
separate explicit provider grant. The [example](../examples/network/secure.c100)
schedules both endpoints in C100 on one thread. It authenticates the
server, sends a framed request in three writes, receives the response
and exchanges authenticated shutdown alerts. It needs a local OpenSSL 3
installation. No C compiler, generated C or foreign adapter is involved.

The ordinary [loopback profile](seed-platform.md) has no provider
dependency. It rejects TLS operations. Conversely, the TLS profile
rejects plaintext read, write and shutdown, file grants, datagrams and
arbitrary imports. Both use process-local checked handles with a 16-slot
limit, a kernel-chosen loopback port, timers and explicit close. Async
tasks and parallel workers are outside both profiles.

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

## Raw compiler interface

The project flags are `--linux-loopback-tls-project`,
`--linux-loopback-tls-project-locked` and `--linux-loopback-tls-lock`.
They use the [project descriptors](direct-dist.md#project-input).
For a NUL-separated bundle, set `C100_IR` to the path of `bin/c100-ir`.

```sh
mkdir -p build
{
    cat examples/network/secure.c100
    printf '\000'
    cat examples/network/transport.c100
    printf '\000'
    cat examples/network/frames.c100
} > build/secure.bundle
"$C100_IR" --linux-loopback-tls < build/secure.bundle > build/secure.ll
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
The [transport helpers](../examples/network/transport.c100) recompute the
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

## Verify offline

From the source checkout set `C100_BIN` to the direct installation's
`bin` directory and run

```sh
python3 tools/test_seed_tls.py --stream "$C100_BIN/c100-ir" --cli "$C100_BIN/c100" --trace
```

The suite uses the local OpenSSL 3 command to create two temporary roots
and signed leaves. It runs at LLC levels 0 and 2, exercises cancelled
handshakes, retries and truncated connections, rejects an untrusted CA,
a wrong DNS name, a Common Name without a SAN, encrypted or mismatched
keys, and checks the separation of TLS and plaintext imports. The
`--cli` option checks locked builds, launch grants and failed publication.
The optional `--trace` requires strace and audits process arguments and
descriptor cleanup. Add `--zero build/c100` to cross-check the C100 source.
