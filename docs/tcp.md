# Reading an inherited TCP connection

A launcher can grant an async C100 entry read access to **one connected
TCP stream** on Linux. The launcher chooses and authenticates the peer,
opens or accepts the connection and passes an inheritable descriptor.
The C100 program sees only `await read_byte()`. The [stream
reader](stream.md) can consume framed messages without handling sockets.

Suppose the launcher has already passed the connection as descriptor 3.
Choose one of these invocations for each connection.

```sh
build/c100 run examples/packets.c100 --async example --input-tcp 3

build/c100 build examples/packets.c100 --async example --input-tcp --opt 2 -o build/sum
build/sum 3
```

Stages 1–3 also support the second form. Build without passing a socket
to the compiler. The executable requires exactly one descriptor argument
at launch. The build records the choice of input mode only. The example
sums length-prefixed payload sizes through EOF and returns the low byte
of the result. See [message errors](stream.md#contract) for invalid input.

## Pin the peer of an inherited stream

The [standalone LLVM toolchain](direct-dist.md#build-or-run-an-async-entry)
can check that a trusted launcher passed the intended stream. Build once
and pass the descriptor followed by an optional peer pin at launch.
For example, these alternatives expect the remote endpoint to be
`127.0.0.1` or `::1` on port 443.

```sh
bin/c100 build examples/packets.c100 --async example --input-tcp -o build/reader
build/reader 3 4:7f000001:443
build/reader 3 6:00000000000000000000000000000001:443
```

Use `4:ADDRESS:PORT` or `6:ADDRESS:PORT`. Write the network-order address
as exactly 8 or 32 lowercase hexadecimal digits and the port as decimal
1 through 65535 without leading zeros. The peer of an accepted stream
is the connecting client, including its source port. The family must
match exactly. IPv4-mapped IPv6 addresses require the IPv6 form. Pins
cannot represent an IPv6 scope ID, so a peer with a nonzero scope fails.

Only direct LLVM executables built for TCP input accept this extra
argument. The `run` command and C-backed builds retain their descriptor-only
interface. Omitting the pin keeps the original behavior. A malformed
pin fails before duplication. A mismatch closes the private duplicate
before any task starts or any bytes are read. Both failures exit 2.
The launcher still authenticates the peer and protects the arguments.
The check compares the connected endpoint at startup. It opens no
connection and grants no additional socket operations.

## Grant and cleanup

Use a canonical unsigned decimal number of at least 3. The descriptor must
refer to a connected IPv4 or IPv6 TCP stream with the default receive
low-water mark of one byte. A larger threshold could delay notification
when a single byte is available. Listeners, unconnected endpoints,
datagrams, Unix sockets, files, pipes and standard descriptors fail with
exit 2. The runtime duplicates the descriptor with close-on-exec, validates
that duplicate, and closes it on normal return or a trap. It never changes
the original descriptor's flags or calls `shutdown`. The launcher remains
responsible for other copies. Use one consumer and leave socket options
unchanged for the entire run.

The [Linux adapter](../runtime/tcp.h) supports receiving only. There is
no language operation to inspect the descriptor number, open sockets,
connect, listen, accept or send. There is no DNS, TLS or HTTP client.
Ordinary builds and scripts ignore descriptor arguments. This input mode
requires a hosted `--async` entry and excludes `--stdin`, `--input-file`,
`--input-hex`, tracing, replay, live sessions, shared libraries, host
bridges and freestanding builds. Existing I/O and suspension effects apply.

## Execution

* The [scheduler](tasks.md) queues individual byte reads in FIFO order.
  It polls for input while other tasks run and sleeps in `poll` when
  only input can make progress. There is no wall-clock deadline. Use an
  external supervisor for real timeouts. Virtual ticks measure task time.
* A ready task receives at most one byte with `MSG_DONTWAIT`. Stale
  readiness returns the task to the front of the wait queue. No payload
  is prefetched. A canceled pending read returns `None` without consuming
  a byte, including after a readiness notification.
* An orderly peer shutdown produces `None` after buffered bytes are
  exhausted. Further reads keep returning `None`. A failed receive,
  including a connection reset during a read, traps with `T0013` at the
  suspended operation. The process reports the trap on stderr and exits
  101. No retry or reconnection is implicit.

Run `python3 tools/test_tcp.py build/c100` after bootstrap. The tests use
private IPv4 and IPv6 loopback pairs, no remote service. They exercise the
interpreter and all four native compilers at both optimization levels.
They include descriptor rejection, fragmented reads, FIFO ordering,
cancellation, EOF, resets, cleanup and isolation from scripted runs.
`python3 tools/test_seed_task_native.py` also exercises direct LLVM peer
pins on both loopback families and checks descriptor rollback with strace.
