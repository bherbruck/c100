# Socket cancellation deadlines

A synchronous C100 program can ask its trusted Linux host to cancel a
socket operation **while it waits**. A deadline follows a single socket
across calls. This lets a client bound a sequence of partial transfers
without starting a thread, exporting a descriptor or changing the
cooperative task scheduler.

The [C100 example](../examples/network/deadlines.c100) uses the
[network program interface](network-programs.md) with one additional
record and two private imports.

```c100
pub struct NetDeadline { u64 owner; u64 key; i32 error; };
#extern_c NetDeadline net_cancel_after(NetSocket s, u32 ms);
#extern_c i32 net_clear(NetDeadline token);
```

Add `C100_NET_DEADLINE` (256) to the **host policy** and request it in
`net_open`. The [example host](../examples/network/deadline_host.c)
permits IPv4 and IPv6 loopback TCP and UDP plus deadlines, a combined
mask of 287. An ordinary loopback build retains its existing policy.
Giving a program the deadline bit grants no additional peer, transport,
DNS or TLS access. A context opened without the bit cannot arm a timer.

## Try the same program in two environments

The deterministic [script](../examples/network/deadline_script.c)
advances virtual time only when an operation would block. A wait on a
different socket also advances time but cannot return the first socket's
cancellation. Polls and immediate transfers consume no virtual time.
The script uses the same C100 code, without a socket, clock or timer
dependency.

```sh
src=examples/network/deadlines.c100
build/c100 check "$src"
build/c100 c-header "$src" > build/deadlines.h
build/c100 build "$src" --c-imports examples/network/deadline_script.c \
  --opt 2 -o build/scripted-deadlines
build/scripted-deadlines
```

Run with real Linux sockets and one explicit timer source.

```sh
cc -std=c99 -O2 -c runtime/network.c -o build/network.o
build/c100 build "$src" --c-imports examples/network/deadline_host.c \
  --c-object build/network.o --opt 2 -o build/deadlines
build/deadlines
```

Both executables exit silently with zero on success. The same checks and
native builds work with stages 1–3. Checking, header generation and the
interpreter never arm timers. The interpreter rejects the imports.

## Lifecycle

1. Arm a live socket with `net_cancel_after(socket, ms)`. Check
   `token.error == 0` before using the token. The delay is 1–60,000 ms.
   The host allocates a nonblocking, close-on-exec, one-shot Linux
   `timerfd` against `CLOCK_MONOTONIC`. Delay starts at successful arming.
   Allocation and arming failures leave the context without a new timer.
2. Use the normal socket operations. Every wait on this socket observes
   the same timer. Expiry takes priority over simultaneous readiness and
   returns `ECANCELED` (125). The timer stays readable, so later attempts
   on this socket also see cancellation. An earlier per-call timeout
   returns `ETIMEDOUT` (110) and leaves the timer armed. A zero per-call
   timeout is still a poll and can return `EAGAIN` (11).
3. Call `net_clear(token)` on every normal exit from the scope, including
   after a timeout or cancellation. This releases the timer without
   resetting a separate manual `net_cancel`. To cancel a whole context
   manually, use `net_cancel(n)`. A successful `net_reset(n)` clears that
   manual signal **and** releases the current timer, even if it has not
   fired.
4. Closing the target socket releases its timer automatically. Closing
   another socket leaves the timer alone. Destroying the context or
   reaching the adapter's process-exit cleanup closes any remaining timer.
   Nothing is scheduled to run after release. A fresh socket can reuse
   the file descriptor and slot without inheriting an old cancellation.

A single context supports one outstanding token, whether pending or fired.
A second arm returns `EBUSY` (16). Invalid delays return `EINVAL` (22).
A missing grant returns `EACCES` (13). Reusing a cleared token, an earlier
context's token or a closed socket returns `EBADF` (9). The C100 owner
generation and nonwrapping token sequence prevent accidental reuse. Copies
of a token share one lifetime. As with the socket handles, these scalar
records do not isolate mutually untrusted code in the same process.
The adapter checks its field widths and field counts at C compile time
so a modified declaration cannot narrow an owner or key during transfer.

## Scope and limitations

* Deadlines apply to a listener's accept wait, TCP connect completion,
  stream and datagram transfers, and optional OpenSSL 3 handshake,
  application I/O and shutdown. Pending encrypted writes still require
  the [same unsent bytes](network.md#optional-tls-with-system-openssl-3)
  on retry. Clear the token before resuming. Expiry also gates a read
  from the provider's already-decrypted buffer.
* Cancellation stops waits. It cannot retract bytes already sent,
  interrupt synchronous file loading, preempt C100 computation or promise
  real-time scheduling. Errors while setting up TLS retain the existing
  no-downgrade rule. Use the separate per-call deadline on DNS resolution.
* One synchronous owner controls the socket and token. C hosts can call
  `c100_net_cancel_after` and `c100_net_clear` directly, using
  `C100Deadline` from [network.h](../runtime/network.h). All such handles
  expire with their C context. Only `c100_net_cancel` can be issued from
  a separate host thread. Join that thread before destroying the context.

## Offline acceptance

```sh
C100_NETWORK_SANITIZE=1 python3 tools/test_network_deadlines.py --tls \
  build/c100 build/stage1 build/stage2 build/stage3
```

The optional sanitizer setting instruments the native C test harness and
provider with ASan and UBSan. Omit `--tls` on hosts without OpenSSL 3.
The suite exercises real and virtual waits, cancellation with queued data,
interrupt retries, forced timer creation and arming failures, descriptor
zero, stale tokens, repeated clear/reset cycles, socket reuse, trap cleanup
and optional TLS recovery. It needs Linux loopback, `/proc/self/fd` and no
external peers.
