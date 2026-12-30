# C100 library

The compiler ships these ordinary C100 sources with the toolchain. The portable codecs and algorithms need no foreign calls, heap allocation or executor. The `std.async` and `std.stream` modules use the hosted task runtime. Programs import them by their dotted module names regardless of project root. The x86-64 toolchain provides hosted execution and a [freestanding object profile](../docs/freestanding.md).

[std.async](async.c100) yields ready-queue turns and supports [checked virtual delays](../docs/tasks.md#observing-virtual-time) with cooperative cancellation. [std.math.backoff](math.c100) computes bounded retry delays without advancing the clock. See the [retry example](../docs/tasks.md#yielding-and-planning-retries).

[std.channels](../docs/channels.md) provides a bounded byte queue for a single coordinator. Its operations run in the portable core. The [task example](../examples/channels.c100) joins producers and drains the buffer after close.

[std.workers](workers.c100) plans a parallel batch from explicit
limits without opening files or creating threads. Pass
`workers.plan(count, request, limits).width` as the map's fourth
argument. For a measured minimum number of items per lane, pass
`workers.plan_grain(count, request, limits, minimum).width` instead.
The [offline example](../examples/lanes.c100) also dispatches two
different jobs and checks the ordered replies. See
[dispatching different jobs](../docs/parallel-map.md#dispatching-different-jobs)
for the hosted parallel variant and [CPU limits](../docs/seed-parallel-map.md#opt-in-cpu-limits)
for valid quotas, serial replay and the standalone Linux sampler.

Run from the repository root.

```sh
build/c100 run examples/modules.c100
build/c100 run examples/message.c100
build/c100 describe std.text.parse_message --json
build/c100 build examples/modules.c100 -o build/modules --opt 2
build/modules
build/c100 search "empty slice" --json
for file in std/*.c100; do build/c100 prove "$file" --strict; done
```

[std.core](core.c100) selects one of two unsigned values. [std.slice](slice.c100) tests a borrowed byte slice for emptiness. [std.math](math.c100) provides an overflow-safe unsigned midpoint and a signed clamp. [std.search](search.c100) provides lower-bound search on an ascending slice of signed integers. The slice may be empty. With duplicate keys, search returns the first matching index. A key larger than every element returns the slice length.

The release verifier checks the network modules in strict mode. For
[thin driver fields](../docs/proof-inventory.md#driver-dispatch), it checks
whether the field may be invoked. The caller supplies checked implementations
or trusted platform adapters. Standalone packaging verifies the locked
graph of all standard modules before publication. The [coverage report](../docs/certificate-coverage.md)
lists independently replayable claims separately.

The verifier checks arithmetic, index safety, the stated result bounds and termination. In the search loop, the invariant establishes that the interval lies within the slice. A nonempty interval has a midpoint strictly below its upper bound. Each branch reduces its length. The result contract covers bounds only. For a nondecreasing input, the [independent bisection proof](../docs/bisect-certificate.md)
also checks that the result is the first position with a value at least
as large as the key, or the slice length. The caller must establish the
ordering premise.

[Stages 1–3](../compiler/README.md) can check and import `std.base64`, `std.channels`, `std.compress`, `std.core`, `std.csv`, `std.dns`, `std.fuzz`,
`std.http`, `std.io`, `std.json`, `std.math`, `std.mem`, `std.net`, `std.position`, `std.proof`, `std.real`, `std.search`, `std.slice`, `std.test`, `std.text`, `std.url`, `std.utf8` and `std.ws` from the installed library. The self-hosted [task profile](../docs/seed-async.md)
also supports the asynchronous `std.async` and `std.stream` modules. See the [scanline
example](../examples/seed_library.c100) for synchronous library calls.

## Protocols and streams

[std.net](net.c100) handles TCP completion and acceptance, partial
stream transfers, bounded file reads and datagram boundaries under an
absolute deadline. Its [`duplex` helper](../docs/seed-platform.md#full-duplex-transfers)
alternates bounded nonblocking reads and writes on a borrowed plaintext
stream and reports both committed byte counts. Its `read_file` helper acquires a read-only key, checks
for EOF and releases it after success or failure.
Its [`serve` loop](../docs/seed-platform.md#serving-a-bounded-batch)
borrows a listener, processes one accepted peer at a time and reports
how many completed before an error. Its `with_connection` helper owns a listener and both ends of a
local exchange until the handler returns. `with_datagrams` owns a pair
of bound UDP endpoints and releases them even on a failed exchange.
[`with_peer`](../docs/seed-platform.md#one-outbound-tcp-peer) supplies a
`Client` handler with a confirmed outbound stream,
[one accepted stream](../docs/seed-platform.md#one-inbound-tcp-connection)
or [one connected UDP socket](../docs/seed-platform.md#one-connected-udp-peer)
under the original deadline and timer. The launcher chooses the exact
endpoint. The dial callback acquires the socket. To serve a
[bounded sequence of clients](../docs/seed-platform.md#bounded-plaintext-tcp-listener)
on one pinned endpoint, use `serve_peers` with a `Service` containing
`linux_next` and `linux_stop`. The library owns peer cleanup and
listener retirement for the duration of the loop.
For [offline server revocation checks](../docs/seed-tls.md#offline-revocation-checks),
use `linux_dial_crl` in `net.with_peer` with `--tls-peer-crl` and
a local PEM bundle of trusted CA certificates and signed CRLs.
To connect with a [client certificate](../docs/seed-tls.md#mutual-tls-client),
use `linux_mtls_dial` in `net.with_peer` and grant a client chain and key
for one verified numeric peer with `--mtls-peer`.
For [one inbound TLS session](../docs/seed-tls.md#inbound-tls-listener),
use `linux_admit` as the dial callback and complete the handshake before I/O.
To require a [client certificate](../docs/seed-tls.md#mutual-tls-listener),
use `linux_mtls` as the dial callback and supply the trusted client roots
in the single-use `--mtls-listen` grant. For a
[named client](../docs/seed-tls.md#named-client-authorization), pair
`linux_mtls_name` with `--mtls-name` to additionally require one
specific DNS SAN on the verified client certificate.
For [sequential TLS sessions](../docs/seed-tls.md#bounded-tls-listener),
use `serve_tls` with `linux_tls_next`, `linux_tls_stop` and a `TlsStages`
record containing the handshake and shutdown callbacks. For
[repeated mutual TLS](../docs/seed-tls.md#bounded-mutual-tls-listener),
use the same service with `linux_mtls_next`, `linux_mtls_stop` and
`--mtls-serve` to require a verified DNS SAN on every client. The handler
borrows the established session. Both loops use one absolute budget
and [report completed peers and the first failure](../docs/seed-platform.md#service-lifetime).
Applications supply clock, readiness and I/O callbacks.
[Handshake and shutdown](../docs/seed-tls.md#drive-a-handshake-or-shutdown)
use `net.TlsControl` for a single connection or a pair on one thread.
The [TLS transfer helpers](../docs/seed-tls.md#transfer-a-complete-buffer)
use a separate `net.Tls` record and retain the committed byte count
when the operation times out or is cancelled.
[std.dns](dns.c100)
encodes and checks bounded DNS A and AAAA queries and authoritative replies.
For [one explicitly granted resolver query](../docs/seed-platform.md#one-explicit-dns-query)
use `resolver_answer` or `resolver_answer6` to check a single direct reply
from a recursive or authoritative server.
See [driver contracts and examples](../docs/seed-platform.md#library-operations)
for scripted tests and explicit Linux loopback capabilities.

[std.compress](../docs/compress.md) checks CRC-32 and decodes a bounded
gzip subset into caller-owned storage. It supports the fixed Huffman
streams produced by the [C100 compressor](../tools/gzip.c100).

[std.http](../docs/http.md) reads HTTP/1.1 request lines, response status
lines, individual fields and header sections. It validates and decodes
[chunked bodies](../examples/chunked.c100) with explicit limits. [std.ws](../docs/ws.md)
reads a WebSocket frame header, including the payload length and optional
mask location. Both operate on borrowed slices. Transport, handshake and
choosing the correct message framing remain caller responsibilities.

[std.stream](../docs/stream.md) reads length-prefixed messages asynchronously
and returns typed errors for EOF, truncation, oversize and cancellation.
It requires a hosted executor. Strict verification covers local safety.
Suspension and completion depend on the input source.

[std.url](../docs/url.md) percent-encodes or decodes individual URI
components. Split a request target into components before decoding them.
[std.base64](../docs/base64.md) converts to and from canonical padded
Base64. Both libraries leave caller buffers unchanged on errors.

[std.fuzz](fuzz.c100) generates deterministic edge inputs for [scalar fuzzing](../docs/verification.md#fuzzing-and-replay). [Example](../examples/fuzz.c100).

[std.proof](proof.c100) compares nonnegative fractions with 64-bit terms.
[std.test](test.c100) locates the first mismatch between two byte fixtures.
The [worked example](../docs/rational-order.md) combines them.

## Working with bytes

[std.mem](mem.c100) searches and compares borrowed slices without allocation.
`find_byte` returns the first matching position or the slice length.
`compare` returns −1, 0 or 1 in unsigned lexicographic order. A proper
prefix comes first. Both `equal` and `compare` can return early.
`fill` writes one byte value across an exclusive mutable view, leaving
the rest of the buffer unchanged. See the [worked example](../examples/memory.c100).

## Reading and writing binary fields

[std.io](io.c100) operates on buffers supplied by the caller. For example,
`io.read_u32_be(bytes, offset)` reads four big-endian bytes and returns
`Result<u32, ByteError>`. The matching `io.write_u32_be(bytes, offset, value)`
requires a mutable slice and returns the next offset on success. Substitute
`u16` for a two-byte field or `le` for little-endian order.

An offset past the end returns `InvalidOffset`. An offset within the buffer
or exactly at the end returns `Truncated` if the full field will not fit.
Writers check the full range before the first store. The [binary example](../examples/binary.c100)
shows both byte orders. Strict proofs cover arithmetic, access bounds and
termination. The [differential suite](../tools/test_io.py) checks byte order
and verifies that rejected writes leave the buffer intact.

## Working with structured data

[std.csv](../docs/csv.md) reads a field from a complete buffer or an
incrementally received prefix. It returns offsets and a separator. The
[example](../examples/csv_fields.c100) handles a split CRLF.

[std.json](../docs/json.md) checks whole JSON documents and scans individual
tokens. It validates UTF-8, escapes, number spelling and document structure.
The [example](../examples/json_tokens.c100) validates an object and extracts
the byte span of a number. The [member example](../examples/json_members.c100)
iterates a document and decodes strings into caller-owned storage. The
[encoder example](../examples/json_encode.c100) measures a string,
escapes it and round-trips the result through the decoder.

[JSON Pointer](../examples/json_pointer.c100) selects a nested value by
its RFC 6901 path. A successful lookup returns a span in the input.

## Decoding UTF-8

[std.position](../docs/position.md) converts between UTF-8 byte offsets
and UTF-16 line and column positions, including CRLF and surrogate pairs.

[std.utf8](utf8.c100) accepts borrowed bytes. `decode(bytes, offset)`
returns one Unicode scalar value and the byte offset immediately after it.
`validate(bytes)` checks the full input and returns a scalar count.
Combining marks count individually. Neither operation performs normalization.
The [Unicode example](../examples/unicode.c100) shows a mixture of widths.

An offset beyond the buffer gives `InvalidOffset`. Reaching the end before
a valid prefix is complete gives `Truncated`. The decoder distinguishes
invalid leads, invalid continuations, overlong encodings, UTF-16 surrogate
values and values beyond U+10FFFF. It reports the first malformed prefix
even when later bytes are missing. The [tests](../tools/test_utf8.py) cover
every Unicode scalar and compare malformed byte strings with Python.

## Parsing a borrowed byte slice

[std.text](text.c100) reads one message from `slice<u8>`. Its first byte
gives the payload length. The maximum payload is 64 bytes. The parser
returns `Err(MessageError.Oversize)` for a larger prefix, even when there
are fewer bytes available. A missing prefix or incomplete payload returns
`Err(MessageError.Truncated)`. A zero-length message is valid. Additional
bytes can belong to the next message.

On `Ok(size)`, the caller can borrow the payload with
`view(bytes, 1, 1 + size)`. The parser returns a length so the caller
keeps control of the borrow. The compiler proves the parser's bounds,
arithmetic safety and termination. The meaning of the returned length
and the error cases are tested by [the in-memory example](../examples/message.c100).
The [freestanding entry](../examples/packet.c100) calls the same parser
with a host-supplied buffer.

[std.real.sqrt](../docs/sqrt.md) rounds a binary64 square root to nearest.
The C100 implementation uses integer operations on the encoding, handles
subnormals and preserves the sign of zero.
