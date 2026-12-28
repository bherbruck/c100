# Reading messages from a byte stream

The [standard stream reader](../std/stream.c100) takes its bytes from the
executor. The same program works with a script, a pipe, a regular file
or an inherited [TCP stream](tcp.md). The [example](../examples/packets.c100)
adds the payload lengths until EOF. The following commands each return
4 for a three-byte message followed by a one-byte message.

```sh
build/c100 run examples/packets.c100 --async example --input-hex 034331300100
printf '\003C10\001\000' | build/c100 run examples/packets.c100 --async example --stdin
printf '\003C10\001\000' > build/input
build/c100 run examples/packets.c100 --async example --input-file build/input
build/c100 build examples/packets.c100 --async example --input-file -o build/packets
build/packets build/input
```

## Contract

Import `std.stream` and call `await stream.read_message()` in an async
function. Its result is `Result<stream.Message, stream.ReadError>`.
Every successful read consumes a one-byte length prefix and exactly
that many payload bytes. The maximum payload is 64 bytes. A zero-length
message is valid. The returned value owns its storage inline.
`message.bytes[0]` is the prefix, `message.size` is the payload length,
and `view(message.bytes, 1, 1 + message.size)` covers the payload.
Unused bytes are zero.

| Error | Input consumed |
| --- | --- |
| `End` | EOF before a prefix. No bytes consumed |
| `Truncated` | Prefix and all bytes received before premature EOF |
| `Oversize` | Only the prefix. It exceeds 64 |
| `Cancelled` | Earlier reads remain consumed. A pending cancelled read takes no byte |

Use a single reader for framed input. The executor queues individual
byte reads in FIFO order. Multiple readers can interleave their bytes.
Cancellation applies to the task that received the request. See the
[cancellation rules](tasks.md) for child tasks and join handles.
The example returns the total modulo 256 to the shell, or 255 for
truncation, 254 for oversize, 253 for cancellation and 4 if the running
sum would exceed the signed 32-bit range. Use the typed result for
unambiguous error handling.

## File access

`run --input-file PATH` opens a file for this run. For a name beginning
with two hyphens, prefix the relative path with `./`. With
`build --input-file` the finished executable expects one path argument.
The build never opens, embeds or records that file. The program cannot
open a second path through this interface. Relative paths use the
launcher's current directory. Parent directories can include symlinks.
A symlink at the last component, directory, device or FIFO is rejected.
Argument and open errors exit 2. A read failure reports `T0013` at the
suspending read. The runtime closes its descriptor on return or trap.

The descriptor is read on demand. There is no snapshot of file contents
and no 32,768-byte script limit. Regular files can still incur storage
latency. Use scripts for replay. Trace, schedule, live, shared and
freestanding profiles do not opt into file reads.

## Verification

`build/c100 prove std/stream.c100 --strict` checks the local arithmetic,
index and slice obligations. The synchronous decoder calls the same
[core parser](../std/text.c100) as the [freestanding entry](../examples/packet.c100).
Completion of a pending read remains unknown. No async function receives
a termination certificate. The executor allocates task frames.

Run `python3 tools/test_stream.py build/c100` for 135 stream fixtures,
cancellation and replay. Run `python3 tools/test_input_file.py build/c100`
for the file profile, including unavailable inputs, EOF, traps and a
stream larger than the script limit.
