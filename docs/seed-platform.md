# Direct C100 loopback and read-only input

The Linux x86-64 stream compiler has an explicit `--linux-loopback` mode.
The [example](../examples/network/loopback.c100) makes a TCP connection to
its own listener, sends a framed request and returns an uppercase response.
[Transport policy](../examples/network/transport.c100), [framing](../examples/network/frames.c100)
and both endpoints are C100. The compiler emits internal LLVM routines
for the Linux system calls. The executable needs neither a C frontend nor
a C runtime, external adapter or daemon.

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

## Run from the checkout

Use the stream binary from the [direct distribution](direct-dist.md).
Set `C100_IR` to its path. The bundle starts with the root module.
Separate modules with one NUL byte and leave off the final separator.

```sh
mkdir -p build
{
    cat examples/network/loopback.c100
    printf '\000'
    cat examples/network/transport.c100
    printf '\000'
    cat examples/network/frames.c100
} > build/loopback.bundle
"$C100_IR" --linux-loopback < build/loopback.bundle > build/loopback.ll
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

Each operation returns i64. Negative results are Linux error numbers
with their sign reversed. These include `-9` for a bad key or kind,
`-22` for invalid arguments and `-24` for a full table.

| Operation | Behavior |
| --- | --- |
| `linux_listen()` | Bind nonblocking TCP to 127.0.0.1 on a kernel-selected port, listen with backlog 16 and return a listener key. |
| `linux_connect(listener)` | Start a nonblocking connection to this live listener and return a stream key. |
| `linux_connected(stream)` | After write readiness, check SO_ERROR and getpeername. Success is 0. |
| `linux_accept(listener)` | Return a stream key for a 127.0.0.1 peer or `-11` when the queue is empty. |
| `linux_file()` | Consume the sole read-only launch grant. Absent or already consumed returns `-13`. |
| `linux_clock()` | Return monotonic time in milliseconds. |
| `linux_timer(ms)` | Arm a one-shot monotonic cancellation timer for 1 through 60,000 ms and return its key. |
| `linux_wait(key, timer, direction, ms)` | Poll a listener, stream or file for reading (0), or a stream for writing (1). Pass timer 0 to disable cancellation. |
| `linux_read(key, buffer)` | Read a stream or granted file into a mutable byte view. Return bytes read or 0 at EOF. |
| `linux_write(stream, buffer)` | Send a byte view with MSG_NOSIGNAL and return the actual byte count. |
| `linux_shutdown(stream)` | Half-close the write direction. Success is 0. |
| `linux_close(key)` | Retire any live resource. Success is 0. |

A single read or write takes 1 through 65,536 bytes. A wait accepts 0
through 60,000 ms and returns 0 on readiness, including hangup or error.
Check the next operation for the outcome. An empty zero-time poll returns
`-11` and a positive wait that times out returns `-110`.
An expired timer returns `-125` even when data is ready in the same poll.
Cancellation stays active until the timer is closed. It acts at wait
boundaries and cannot interrupt an in-progress file read.

The C100 transport takes a driver of four thin functions. It uses one
absolute deadline across interrupted waits, would-block retries and
partial transfers. Reads report EOF separately. Both transfer helpers
return the completed prefix count even on failure. The example limits
writes to two bytes per call, checks that a timed cancellation leaves
queued data intact and verifies EOF with an untouched sentinel byte.

## Limits and verification

Loopback confines addresses but does not authenticate peers. Other local
processes can connect to the listener. This mode has no arbitrary remote
connections, DNS, UDP, TLS or filesystem writes. Use a trusted launch path.
The final path component must be a regular file and cannot be a symlink.
Parent directory traversal uses normal Linux path resolution. Even a
nonblocking regular file read may block on storage. The deadline does
not impose a hard real-time bound.

Run the [regression suite](../tools/test_seed_platform.py) with
`python3 tools/test_seed_platform.py --stream "$C100_IR"`.
Add `--trace` for a syscall audit with strace and `--zero build/c100`
to cross-check the source with stage zero. It tests both LLC optimization
levels 0 and 2, invalid signatures and grants, borrow and bounds checks,
a low descriptor limit, and scripted short writes and partial failures.
