# Direct TLS 1.3

The Linux x86-64 stream compiler accepts `--linux-loopback-tls` as a
separate explicit provider grant. Choose a loopback pair, an
[outbound client](#outbound-tls-client) with optional
[offline revocation checks](#offline-revocation-checks),
a [mutual TLS client](#mutual-tls-client),
a [single listener](#inbound-tls-listener),
a [mutual TLS listener](#mutual-tls-listener) with an optional
[client name](#named-client-authorization), a [bounded listener](#bounded-tls-listener)
or a [bounded mutual TLS listener](#bounded-mutual-tls-listener).
The [loopback example](../examples/network/secure.c100)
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
limit, timers and explicit close. Async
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

Select `--linux-loopback-tls` explicitly for each command. For a loopback
pair, only `run` accepts the three launch paths and it requires all three. It checks they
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

The loopback executable requires exactly the three paths after `--tls`. It disables
provider configuration loading and passphrase prompts. Missing files,
bad arguments and a mismatched key fail before application entry with
exit status 2. The example exits 0 on success, 1 on a network, verification
or protocol failure and 101 on a checked trap.

## Outbound TLS client

A client-only program uses the same OpenSSL 3 link profile and a
separate executable grant. The private `linux_dial` declaration selects
this profile. It excludes `linux_listen`, `linux_listen6`, `linux_connect`,
`linux_connected`, `linux_accept`, `linux_paired` and all plaintext I/O.
It also excludes the local server's `--tls CA CHAIN KEY` argument list.

Choose `--linux-loopback-tls` for this client. Give `--tls-peer CA HOST PIN`
to the installed `run` command or directly to a built executable.
`CA` names the only trusted PEM file. The launcher requires a readable
regular file. Prefix paths beginning with a dash with `./`. The client
needs no server certificate or private key.

The planner validates the hostname and numeric endpoint and keeps the
argument position of this three-word grant. For file and project runs,
the launcher snapshots the source and lock, generating a private lock
when needed. After linking it checks the source and locked graph before
passing the original arguments to the product. Keep tools, files and
directories stable throughout. The trust file is opened at runtime and
is outside the graph lock. The grant stays out of compiler and linker
arguments. Users who can inspect process arguments may see the CA path,
hostname and endpoint.

A missing grant, mixed grant types or repeated `--tls-peer` flags fail
with exit status 2. The grant cannot accompany `build`, `lock`, file or
descriptor input, plaintext networking, async tasks, worker selection
or executable caching. Environment variables never grant a peer.

The [numeric TCP pin](seed-platform.md#one-outbound-tcp-peer) selects
one IPv4 or IPv6 address and port. `HOST` supplies the **expected server
identity** for both SNI and certificate verification. There is no
resolver, proxy, redirect or automatic retry. The trusted launcher must
authorize both the destination and the identity. Use a lowercase ASCII
DNS name, 1 through 253 bytes, with labels of 1 through 63 letters,
digits or hyphens separated by dots. Each label must start and end with
a letter or digit. The final label must contain a letter. Wildcards,
IP literals and trailing dots are rejected. The server certificate needs
a matching DNS SAN. Common Name fallback is disabled.

`linux_dial(until,timer)` consumes the grant on its first attempt. It
uses the same absolute deadline, cancellation and exact connected-peer
check as the plaintext dialer. A later call returns `-13`. The returned
key starts in the **handshake** state. Only a completed, verified TLS
handshake authorizes application bytes. Calling `linux_push` or
`linux_pull` earlier gives `-71` and permanently fails the session.
Keep one budget through setup, handshake, transfers and shutdown.
`net.with_peer` closes the stream on ordinary return, including timeout,
cancellation and authentication failure. There is no plaintext fallback.

Save the following as `build/client.c100`. The test service accepts
`ping`, replies `PING` and exchanges authenticated shutdown alerts.

```c100
module client;
import std.net;
#extern_c i64 linux_clock();
#extern_c i64 linux_wait(i64 key,i64 timer,i32 direction,i32 ms);
#extern_c i64 linux_dial(i64 until,i64 timer);
#extern_c i64 linux_close(i64 key);
#extern_c i64 linux_handshake(i64 key);
#extern_c i64 linux_pull(i64 key,slice_mut<u8> data);
#extern_c i64 linux_push(i64 key,slice<u8> data);
#extern_c i64 linux_finish(i64 key);

i64 exchange(i64 key,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto start=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_handshake};
    i64 status=net.tls_complete(start,key,budget);
    if (status!=0) { return status; }
    auto io=net.Tls{clock:linux_clock,wait:linux_wait,pull:linux_pull,push:linux_push};
    u8[4] request=[112,105,110,103];
    auto sent=net.tls_write_all(io,key,view(request,0,4),2,budget);
    if (sent.error!=0) { return sent.error; }
    u8[4] reply=[0,0,0,0];
    auto got=net.tls_read_exact(io,key,view_mut(reply,0,4),budget);
    if (got.error!=0) { return got.error; }
    if (got.count!=4 || reply[0]!=80 || reply[1]!=73 || reply[2]!=78 || reply[3]!=71) { return -5; }
    auto finish=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_finish};
    return net.tls_complete(finish,key,budget);
}

i32 main() {
    auto io=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_dial,
                       close:linux_close,handle:exchange};
    auto budget=net.deadline_with(linux_clock,3000,0);
    if (net.with_peer(io,budget)==0) { return 0; }
    return 1;
}
```

From the installed directory, set `CA` to the test root and `PORT` to
your controlled listener's port on 127.0.0.2. This example requires a
test certificate with the DNS SAN `other.test`.

```sh
bin/c100 lock build/client.c100 --linux-loopback-tls -o build/client.lock
bin/c100 build build/client.c100 --linux-loopback-tls --locked build/client.lock --opt 2 -o build/client
build/client --tls-peer "${CA:?set test CA}" other.test "4:7f000002:${PORT:?set test port}"
```

To use `run`, have the listener ready for each invocation. Both locked
and unlocked graphs are supported.

```sh
peer="4:7f000002:${PORT:?set test port}"
bin/c100 run build/client.c100 --linux-loopback-tls --locked build/client.lock --tls-peer "$CA" other.test "$peer"
mkdir -p build/client-project
cp build/client.c100 build/client-project/main.c100
bin/c100 run --project build/client-project --linux-loopback-tls --tls-peer "$CA" other.test "$peer"
```

## Offline revocation checks

To require certificate revocation lists (CRLs), replace both uses of
`linux_dial` in the [client example](#outbound-tls-client) with
`linux_dial_crl`. Declare `#extern_c i64 linux_dial_crl(i64 until,i64 timer);`.
The executable requires a separate `--tls-peer-crl BUNDLE HOST PIN`
grant. It rejects `--tls-peer` even if its trust file contains CRLs.
The original client grant does not enable revocation checks.

Supply a local PEM file containing only the intended trusted CA
certificates and current signed CRLs for all issuers in the chain.
For a server signed by an intermediate, include the trusted root,
the root's CRL and the intermediate's CRL. The server supplies its
intermediate certificate. Example commands for the modified client
and a controlled server on loopback follow.

```sh
cat root.pem root.crl.pem intermediate.crl.pem > build/trust.pem
bin/c100 run build/client.c100 --linux-loopback-tls --tls-peer-crl build/trust.pem other.test "4:7f000002:${PORT:?set test port}"
bin/c100 run --project build/client-project --linux-loopback-tls --tls-peer-crl build/trust.pem other.test "4:7f000002:${PORT:?set test port}"
```

Use the modified source in both locations and rebuild any locks.
The same hostname, SNI, DNS SAN, numeric address and port checks
apply. The first dial consumes the grant. Keep the existing absolute
deadline, cancellation timer and `net.with_peer` cleanup.

OpenSSL 3 reads the explicit trust bundle during setup. A load or
configuration failure exits with status 2 before dialing. A readable
trust file can lack a CRL for the server's chain. The provider decides
coverage during the handshake, after receiving that chain. Missing,
expired, future-dated or incorrectly signed required CRLs and revoked
certificates fail the handshake with `-71`. The handle cannot transfer
application data after failure. There is no unverified retry.

Give the launcher a small, trusted, current bundle and a reliable system
clock. Keep the files stable at startup. Refresh the bundle out of band
and restart the program to use it. The graph lock covers program source
only. The provider may accept an older signed list that is still valid.
C100 keeps no history of CRL numbers. File parsing and cryptographic
verification are synchronous provider calls outside the cooperative
wait mechanism. This profile performs no network retrieval or OCSP.
The separate mutual TLS and listener grants do not enable CRL checks.

## Mutual TLS client

To dial with a client identity, replace both occurrences of `linux_dial`
in the [client example](#outbound-tls-client) with `linux_mtls_dial`.
Use the declaration `#extern_c i64 linux_mtls_dial(i64 until,i64 timer);`.
Keep the same `net.with_peer` ownership, budget and handshake callbacks.
A fresh grant authorizes one attempt to the pinned address and port.

For example, run the [mutual TLS listener](#mutual-tls-listener) on
`127.0.0.2:9000` in one terminal. Use a server certificate with a DNS SAN
of `localhost`. Set `SERVER_CA` to its issuing trust file. Set
`CLIENT_CHAIN` to the client's PEM chain, leaf first, and `CLIENT_KEY` to
the matching unencrypted PEM private key. The listener must trust the
client issuer. Save the modified client in a separate directory as
`client/main.c100`. In another terminal run one of these commands per
fresh listener.

```sh
bin/c100 run client/main.c100 --linux-loopback-tls --mtls-peer "$SERVER_CA" localhost 4:7f000002:9000 "$CLIENT_CHAIN" "$CLIENT_KEY"
bin/c100 run --project client --linux-loopback-tls --mtls-peer "$SERVER_CA" localhost 4:7f000002:9000 "$CLIENT_CHAIN" "$CLIENT_KEY"
```

A built executable takes `--mtls-peer CA HOST PIN CHAIN KEY`. Keep all
three files private as appropriate and stable through startup. Their
contents are outside source locks. The planner validates the fields and
keeps the argument position. The launcher checks readable regular files
and passes the paths to the product after reviewing the source graph.
Anyone able to inspect process arguments can see these paths. Neither
`--tls-peer` nor the listener grants can activate this binding.

The server must pass the same TLS 1.3 trust, SNI and DNS SAN checks as
for `--tls-peer`. The DNS name never selects the network endpoint.
C100 also requires the provider to report a local handshake signature.
If the server omits its client certificate request, the session fails
with `-71` before application data can be sent. There is no retry without
credentials. A local signature does not prove that the server accepted
the client chain. TLS 1.3 can deliver a rejection alert on the next I/O.
Check application replies and complete shutdown before reporting success.

## Inbound TLS listener

A server imports `linux_admit(i64 until,i64 timer)` in
`--linux-loopback-tls` mode. The launcher grants one local endpoint
with `--tls-listen CHAIN KEY PIN`. Use the same PEM chain and matching
unencrypted private key as for the local pair. The installed launcher
requires readable regular files. Prefix names starting with a dash
with `./`. Use the [numeric endpoint syntax](seed-platform.md#one-inbound-tcp-connection)
for the local address and nonzero port. Neither a wildcard address nor
a hostname is accepted. Missing credentials, mixed grants, a bad key
or provider setup failure stop execution before bind. File and project
locks cover source bytes. They do not pin certificates, authorize a port
or provide key material. Protect the key and keep both paths stable.

The server accepts **any client that can reach the endpoint**. TLS
protects the connection and supplies the configured server identity.
The client must verify that identity. There is no client certificate
requirement, authenticated client identity or application authorization.
The server uses only a server context with TLS 1.3, no session cache
and no tickets. It cannot use the local pair or outbound client grants,
and the plaintext profile rejects `linux_admit`.

Save this example as `main.c100`.

```c100
module service;
import std.net;
#extern_c i64 linux_clock();
#extern_c i64 linux_wait(i64 key,i64 timer,i32 direction,i32 ms);
#extern_c i64 linux_admit(i64 until,i64 timer);
#extern_c i64 linux_close(i64 key);
#extern_c i64 linux_handshake(i64 key);
#extern_c i64 linux_pull(i64 key,slice_mut<u8> data);
#extern_c i64 linux_push(i64 key,slice<u8> data);
#extern_c i64 linux_finish(i64 key);

i64 respond(i64 key,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto io=net.Tls{clock:linux_clock,wait:linux_wait,pull:linux_pull,push:linux_push};
    u8[4] request=[0,0,0,0];
    auto got=net.tls_read_exact(io,key,view_mut(request,0,4),budget);
    if (got.error!=0) { return got.error; }
    if (got.count!=4 || request[0]!=112 || request[1]!=105 ||
        request[2]!=110 || request[3]!=103) { return -5; }
    u8[4] reply=[80,73,78,71];
    auto sent=net.tls_write_all(io,key,view(reply,0,4),2,budget);
    if (sent.error!=0) { return sent.error; }
    return 0;
}

i64 handle(i64 key,i64 until,i64 timer) {
    auto budget=net.Budget{until:until,timer:timer};
    auto start=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_handshake};
    i64 status=net.tls_complete(start,key,budget);
    if (status!=0) { return status; }
    status=respond(key,until,timer);
    if (status!=0) { return status; }
    auto finish=net.TlsControl{clock:linux_clock,wait:linux_wait,step:linux_finish};
    return net.tls_complete(finish,key,budget);
}

i32 main() {
    auto server=net.Client{clock:linux_clock,wait:linux_wait,dial:linux_admit,
                           close:linux_close,handle:handle};
    auto budget=net.deadline_with(linux_clock,3000,0);
    if (net.with_peer(server,budget)==0) { return 0; }
    return 1;
}
```

From the directory containing the example run either command. The
controlled client must trust the issuing CA, verify the certificate's
DNS SAN, send `ping`, read `PING` and exchange TLS shutdown alerts.

```sh
bin/c100 run main.c100 --linux-loopback-tls --tls-listen "$CHAIN" "$KEY" 4:7f000002:9000
bin/c100 run --project . --linux-loopback-tls --tls-listen "$CHAIN" "$KEY" 4:7f000002:9000
```

A built server takes the same `--tls-listen CHAIN KEY PIN` at launch.
`linux_admit` spends the grant on the first attempt and returns `-13`
on reuse. It performs the [single-accept checks](seed-platform.md#one-inbound-tcp-connection)
and closes the listener before publishing a server session key.
The key is pending until `linux_handshake` succeeds. `net.with_peer`
borrows the cancellation timer and closes the accepted key when
the handler returns, including on error. Carry the original absolute
deadline and timer through admission, handshake, application I/O and
shutdown. Expiry returns `-110` and cancellation `-125`. An interrupted
transfer can have a committed prefix. A failed or incomplete shutdown
does not establish a clean TLS close.

## Mutual TLS listener

To require a client certificate on one inbound TLS 1.3 connection,
replace both occurrences of `linux_admit` in the [server example](#inbound-tls-listener)
with `linux_mtls`. Its declaration is
`#extern_c i64 linux_mtls(i64 until,i64 timer);`. Keep the same
`net.with_peer` callback, deadline, timer and explicit handshake.
Use a dedicated PEM file of trusted **client** CAs for this service.
The server certificate and matching key identify the server as before.

```sh
bin/c100 run main.c100 --linux-loopback-tls --mtls-listen "$CHAIN" "$KEY" "$CLIENT_CA" 4:7f000002:9000
bin/c100 run --project . --linux-loopback-tls --mtls-listen "$CHAIN" "$KEY" "$CLIENT_CA" 4:7f000002:9000
```

A built executable takes `--mtls-listen CHAIN KEY CA PIN`. All three
files must remain trusted and stable through startup. This mode rejects
other grants and incompatible imports. It consumes the grant on the
first attempt even if the handshake fails. The client must verify the
server and present its own certificate chain and proof of key possession.

OpenSSL checks the client chain, validity and TLS client purpose against
only the supplied trust file. Every client passing those checks can use
the service. Choose roots accordingly. The application receives no
client name, SAN, fingerprint or principal. To restrict the client to
one DNS identity, use the separate grant below.

Before binding, C100 requires the provider to load the CA file and
report both `SSL_VERIFY_PEER` and `SSL_VERIFY_FAIL_IF_NO_PEER_CERT`.
A completed handshake also requires a peer certificate and a successful
verification result. Missing or invalid client credentials fail with
`-71` before application I/O. A failed session must be closed.
The connecting client can finish its local TLS 1.3 handshake before
receiving the rejection alert. Wait for the application reply before
assuming the server accepted the request.

## Named client authorization

To authorize a client by its certificate's DNS subject alternative name
(SAN), replace both uses of `linux_admit` in the
[server example](#inbound-tls-listener) with `linux_mtls_name`. Declare
`#extern_c i64 linux_mtls_name(i64 until,i64 timer);`. Use the same
`net.with_peer` handler and absolute deadline. For a client with the
DNS SAN `agent.service.test`, run one of these commands.

```sh
bin/c100 run main.c100 --linux-loopback-tls --mtls-name "$CHAIN" "$KEY" "$CLIENT_CA" agent.service.test 4:7f000002:9000
bin/c100 run --project . --linux-loopback-tls --mtls-name "$CHAIN" "$KEY" "$CLIENT_CA" agent.service.test 4:7f000002:9000
```

The built executable takes `--mtls-name CHAIN KEY CA NAME PIN`. This
grant authorizes one attempt. It cannot be replaced by `--mtls-listen`.
`PIN` fixes the listener's numeric endpoint. `NAME` selects a client
identity and never causes a DNS lookup. Use the same canonical lowercase
DNS syntax as the [outbound client](#outbound-tls-client). The
[mutual TLS client](#mutual-tls-client) still verifies the **server**
name using its own independent grant.

The provider must verify the client chain and TLS client purpose against
`CA` and match at least one exact DNS SAN using DNS case rules.
A matching Common Name alone, wildcard certificate or different DNS
identity fails with `-71` before application I/O. A failed handshake
consumes the attempt. C100 still closes the accepted stream on return
from the handler. The client may see the rejection alert only after
its own handshake completes.

Any valid certificate meeting those requirements can authenticate.
Choose a dedicated issuer and protect control of the authorized name.
There is no key or certificate fingerprint pin, application-visible
principal, URI identity or revocation service. Source locks exclude the
credential files, name and pin. Keep the files stable at startup and
protect the private key.

## Bounded TLS listener

Use `--tls-serve CHAIN KEY PIN COUNT` for sequential TLS 1.3 sessions on
one pinned endpoint. The grant has the same server credentials, address
restrictions and client authentication limits as the
[single listener](#inbound-tls-listener). COUNT is a canonical decimal
integer from 1 through 64. Every accepted socket consumes an admission,
even if its handshake fails. The application cannot increase the count,
switch credentials or extend the deadline. The single-use grant remains
separate. Neither server accepts a plaintext grant.

To serve two clients, remove the `linux_admit` declaration from the
single-listener example. Keep its other imports and `respond` function.
Replace `handle` and `main` with the following declarations and entry point.
The library drives handshake and shutdown under the same budget.

```c100
#extern_c i64 linux_tls_next(i64 until,i64 timer);
#extern_c i64 linux_tls_stop();

i32 main() {
    auto server=net.Service{clock:linux_clock,wait:linux_wait,next:linux_tls_next,
                            close:linux_close,stop:linux_tls_stop,handle:respond};
    auto budget=net.deadline_with(linux_clock,5000,0);
    auto tls=net.TlsStages{handshake:linux_handshake,finish:linux_finish};
    auto served=net.serve_tls(server,tls,2,budget);
    if (served.error==0 && served.count==2) { return 0; }
    return 1;
}
```

Run either command. Both clients must verify the server, complete
the ping exchange and shut down within the shared five seconds.

```sh
bin/c100 run main.c100 --linux-loopback-tls --tls-serve "$CHAIN" "$KEY" 4:7f000002:9000 2
bin/c100 run --project . --linux-loopback-tls --tls-serve "$CHAIN" "$KEY" 4:7f000002:9000 2
```

A built application takes the same grant at launch. Each `linux_tls_next`
call applies the [bounded admission checks](seed-platform.md#bounded-plaintext-tcp-listener)
with one absolute deadline and timer. Close the previous key first.
An admission error revokes the remaining grant. Each successful admission
returns a fresh pending TLS session. Only a completed handshake permits
application I/O. Closing the key releases the session and clears its
staged bytes. Later sessions share the server context and credentials
with tickets and session caching disabled.

`net.serve_tls` follows the shared [service lifetime](seed-platform.md#service-lifetime)
and calls `net.tls_complete` for both stages. It checks the budget again
after the handshake before giving the key to `respond`. The handler
performs application I/O only. On success the library drives TLS shutdown
and counts the exchange after closing the key. On a failed transfer it
abandons the session without switching a pending operation to shutdown.
The first failure stops the loop and retires the listener.

With the lower-level primitives an application may choose to continue
after a handler error. Close that session before requesting another one
under the remaining grant. Call `linux_tls_stop` to retire the listener
early. It is idempotent and leaves any current session with its owner. The last admission closes the
listener before returning the session key. The listener, live sessions
and provider are also retired on exit or trap. Cancellation and time
limits are cooperative. They do not interrupt unrelated computation.

## Bounded mutual TLS listener

Use `--mtls-serve CHAIN KEY CA NAME PIN COUNT` to require the
[same client identity](#named-client-authorization) on every connection.
Each client must complete a fresh TLS 1.3 handshake with a trusted chain,
TLS client purpose and the exact authorized DNS SAN. A client can renew
its key and certificate under the trusted roots. An earlier successful
handshake grants no access to later sessions.

Take the [bounded server example](#bounded-tls-listener) and replace
both declarations with these imports.

```c100
#extern_c i64 linux_mtls_next(i64 until,i64 timer);
#extern_c i64 linux_mtls_stop();
```

Set `next:linux_mtls_next` and `stop:linux_mtls_stop` in `net.Service`.
Keep `net.serve_tls`, `respond` and the five-second budget unchanged.
For two clients presenting the name `agent.service.test`, run either command.

```sh
bin/c100 run main.c100 --linux-loopback-tls --mtls-serve "$CHAIN" "$KEY" "$CLIENT_CA" agent.service.test 4:7f000002:9000 2
bin/c100 run --project . --linux-loopback-tls --mtls-serve "$CHAIN" "$KEY" "$CLIENT_CA" agent.service.test 4:7f000002:9000 2
```

The built application takes the same grant at launch. It rejects the
single-use and server-only grants. One exact numeric endpoint, client
name, absolute deadline and cancellation timer apply to all admissions.
`COUNT` is a canonical decimal integer from 1 through 64. Each accepted
socket consumes one admission, including a failed handshake. Sessions
are sequential. There is no resume or plaintext fallback.

`net.serve_tls` can stop before the grant runs out. On the first failure
it closes the current key, retires the remaining grant and reports only
completed exchanges. A caller using the lower-level imports may close
a failed session and request another one within the remaining admission
and time limits. Call `linux_mtls_stop` to retire any unused admissions.
The [bounded listener cleanup rules](#bounded-tls-listener) apply on
cancellation, exit and trap.

## Operation contract

Use the exact private prototypes in the examples. For a loopback pair, the compiler binds
`linux_connect` to a client session and `linux_accept` to a server session.
The program never receives the provider pointer, descriptor, paths or key
material. The client sends SNI and verifies the chain against the supplied
CA file and the authorized hostname (`localhost` for the loopback pair). Wildcards and Common Name fallback are
disabled. `linux_mtls`, `linux_mtls_name` and `linux_mtls_next` require
client certificates. Only `linux_dial_crl` requires offline revocation
checks. Application-selected hosts, online revocation services, ALPN,
session tickets and earlier protocol versions are unavailable.

After `linux_dial`, `linux_dial_crl`, `linux_mtls_dial`, `linux_admit`, `linux_mtls`,
`linux_mtls_name`, `linux_tls_next` or `linux_mtls_next`, or after
loopback write readiness and `linux_connected`,
drive the following operations on each stream. Try buffered operations before waiting on a socket.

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
a fresh budget to finish consuming the original data. The bounded
listener tests run 64 independent sessions through one socket, follow
a failed handshake with a verified exchange and check cancellation,
descriptor exhaustion, trap cleanup and explicit early stop. Traces
check one bind, exact listener and session close counts and the order of
provider teardown.

## Checked operation state

TLS functions in [the C100 runtime source](../tools/pack-ir.c100)
control startup, session setup, each synchronous TLS step and cleanup.
The [template verifier](seed-parallel-map.md#checked-scheduling-policy)
compares the embedded functions with a fresh compilation. Plaintext
programs omit them.

| Function | Generated symbol | Responsibility |
| --- | --- | --- |
| `authorizeTls` | `@grant72` | Validate the projected argument count and grant, block SIGPIPE and initialize the provider without automatic configuration. |
| `configureTls` | `@grant73` | Require TLS 1.3 for both roles, peer verification for the client, a matching PEM identity for the server and disabled session tickets. |
| `tlsPeerName` | `@clien183` | Check the numeric grant result, DNS identity and explicit CA argument. |
| `tlsPeerTrust` | `@clien184` | Require a single client context with TLS 1.3 and explicit trust. |
| `tlsPeerRevocation` | `@revok208` | Require peer verification and enable and read back both CRL flags on the fresh client context. |
| `tlsDialCredentials` | `@creds202` | Require explicit paths, a verifying client context and a matching client chain and key. |
| `tlsListenerGrant` | `@servr195` | Require the numeric listener grant and two explicit credential paths. |
| `tlsListenerContext` | `@servr196` | Require one TLS 1.3 server context with matching chain and private key. Disable tickets and caching. |
| `tlsClientAuth` | `@authz201` | Validate the explicit client trust file argument and require loading that file and enforcing mandatory client verification before bind. |
| `tlsClientName` | `@allow205` | Install the required client DNS SAN on the server's verification parameters and check the provider flags before bind. |
| `installSession` | `@setup71` | Reserve a stream slot, attach the session, check the role and revoke on failure. |
| `advanceTls` | `@txfer150` | Validate the stream key, authorize staging, save the retry size and dispatch one step. |
| `tlsRequest` | `@steps31` | Check the operation and size, then stage new writes or require identical retry bytes. |
| `dispatchTls` | `@pumps74` | Select a single provider operation and distinguish verification results, errors and the first shutdown alert. |
| `tlsOutcome` | `@steps32` | Check the provider result, choose the next state and authorize any read prefix. |
| `releaseSession` | `@purge148` | Detach and free the session, then wipe the entire record buffer. |
| `retireProvider` | `@purge149` | Disarm the provider, drain keys, release contexts and finish cleanup once. |

The startup policy checks the argument count before the adapter reads
the flag. For `--mtls-peer` the adapter accounts for two additional
credential paths. The policy requires `SSL_VERIFY_PEER` on the initialized
client context before installing a chain and private key. After handshake,
`SSL_get_signature_type_nid` must succeed with a positive local signature
identifier. For `--mtls-listen` the adapter projects away one extra CA
argument for the arity check. The grant callback checks that argument
and the pin separately. `SSL_CTX_get_verify_mode` reports the configured
mode. A null borrowed pointer from `SSL_get0_peer_certificate` overrides
even a successful `SSL_get_verify_result` before application I/O.

For `--tls-peer-crl`, C100 requires `SSL_VERIFY_PEER` before enabling
`X509_V_FLAG_CRL_CHECK` and `X509_V_FLAG_CRL_CHECK_ALL` on the borrowed
verification parameters. It rejects missing flags and either
`X509_V_FLAG_NO_CHECK_TIME` or `X509_V_FLAG_USE_CHECK_TIME`.
OpenSSL performs signature, time and revocation checks.

For `--mtls-name`, `tlsPeerName` also checks the name syntax. The adapter
borrows the existing verification parameters with `SSL_CTX_get0_param`.
C100 requires `X509_VERIFY_PARAM_set1_host` to succeed and the reported
flags to match `X509_CHECK_FLAG_NO_WILDCARDS` and
`X509_CHECK_FLAG_NEVER_CHECK_SUBJECT`. Any failure stops startup.
The provider checks the name during certificate verification.

For `--tls-serve` the adapter subtracts the extra count word
from the arity checked by `authorizeTls`. The grant callback passes the
flag, numeric pin and count to `serverGrant` and checks the credentials
with `tlsListenerGrant`. The [same C100 policies](seed-platform.md#ownership-and-waiting)
as plaintext enforce the admission quota, exact endpoint and deadline.
For `--mtls-serve` the adapter subtracts three words for CA, name and
count. The same `serverGrant` checks the flag, pin and count. The
listener also runs `tlsClientAuth` and `tlsClientName` before bind.
Both bounded grants install a fresh pending TLS session on admission.
Only a successful grant lets the adapter create contexts.
The policy passes the TLS 1.3 version for both
protocol bounds and disables the session cache on each context.
It requires success on all requested contexts before reading the trust file.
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

The listener tests compile the server example and connect from IPv4
and IPv6 clients with and without client certificates. The mutual TLS
cases reject missing credentials, a wrong client issuer, a server-only
certificate and simulated provider errors. They check failed reads keep
the caller's buffer intact and each failed session is freed once.
Named-client probes hold issuer, subject and key constant while varying
the DNS SAN. They also simulate failure to install the name or flags.
The bounded mutual TLS tests use independent C100 clients with distinct
keys for the same identity. They also deny a second client with a wrong
issuer, wrong SAN or matching Common Name alone and check admission
accounting after a failed handshake. The tests also check file and
project launches, credential isolation, stale source or lock rejection,
plaintext and TLS 1.2 refusal, partial input and cancellation during
handshake, receipt and shutdown. The trace checks listener retirement
before session publication and one close per socket.

The suite compiles the outbound example above and connects only to
controlled listeners on 127.0.0.2 and ::1. It checks SNI, authentication,
shutdown, cancellation and timeout. It rejects a wildcard SAN, TLS 1.2,
invalid grants and attempts to exchange bytes before verification.
The CRL cases accept direct and intermediate chains with current lists.
They reject revoked leaves and intermediates, missing issuer coverage,
invalid dates, a damaged signature and a list from the wrong CA.
A trace checks that failure to enable the required verification
settings opens no socket.
Independent C100 clients and listeners exchange data over both loopback
families with separate trust roots. Negative cases change the trusted
issuer, server name and client certificate purpose. A controlled server
checks the exact client leaf and a separate case omits its certificate
request to test downgrade refusal.
Instrumentation checks the order of session, context and provider
release on both success and failure.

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
For outbound clients it also checks file and project runs, failed SAN
verification and suppressed launch after changes during linking.
The optional `--trace` requires strace and audits process arguments and
descriptor cleanup. Add `--zero build/c100` to cross-check the C100 source.
