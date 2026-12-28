# Runtime ABI 4

Thin functions use one nonzero 64-bit entry slot. Capturing closures store their fields inline, padded to the largest field alignment. The enclosing frame reserves whole cells even when the payload is smaller. Calls pass a private temporary environment address for concrete closures. Rebuild compiled images and restart live sessions when updating from earlier versions.

Erased `fn_ref` callback parameters occupy two cells for an entry and shared context. Tagged values use a private tag and enough cells for the largest alternative. The [freestanding object profile](../docs/freestanding.md) has a separate entry and frame allocator.

The stage-zero interpreter and generated programs share [runtime.h](runtime.h) and [trap.c](trap.c). Each top-level invocation owns a machine with a frame list, a heap and a region stack. A frame holds up to 1,048,576 64-bit cells. An invocation allows 512 frames and 128 MiB of managed storage including block headers. Individual allocations are limited to one frame's cell count. There is no garbage collector.

A trap stops the current invocation before the invalid operation. The host releases remaining private storage without invoking user code. A standalone trap writes its code and half-open byte offsets to stderr and exits 101. A normal return of 101 produces no trap record.

| Code | Reason |
| --- | --- |
| T0001 | Integer overflow, including signed minimum divided or remaindered by −1 |
| T0002 | Zero divisor |
| T0003 | Failed check |
| T0004 | Failed precondition |
| T0005 | Failed postcondition |
| T0006 | Index or view outside its bounds |
| T0007 | Allocation failed or exceeded the managed storage limit |
| T0008 | Failed loop invariant |
| T0009 | Cast would lose information |
| T0010 | Execution exhausted its instruction allowance |
| T0011 | Call depth exceeded |
| T0012 | Invalid executor transition or virtual clock overflow |
| T0013 | A hosted byte read failed at the reported `await read_byte()` |

The [task runtime](task.c) is linked when a program defines async functions.
Each outstanding task owns a managed block. Synchronous calls within a poll
use ordinary call frames. A suspended task keeps its locals, resume point
and any unconsumed child handles until it resumes. See [execution and
cancellation](../docs/tasks.md). The input selector is zero for scripts,
one for borrowed standard input, `-1-fd` for a runtime-owned file and
a descriptor of at least 3 for an owned [TCP stream duplicate](../docs/tcp.md).
File and TCP readers receive their launch argument through the third entry
parameter. `rt_clear` closes any owned descriptor even on a trap.
See [file access](../docs/stream.md#file-access).

The private `rt_enter` and `rt_leave` pair pushes and pops frames. `rt_alloc` copies initialized cells into a fresh block. Only the owner can pass the block to `rt_free`. `rt_mark` returns a borrowed region checkpoint and `rt_release` releases all newer region allocations. `rt_clear` releases everything still owned by a machine. `rt_fail` transfers control to that machine's execution boundary. Shared objects use `rt_tick` to bound execution. `rt_number` and `rt_cast` operate on value bits without retaining references. The compiler generates `c100_entry` for ordinary root programs. Arguments and result cells belong to the caller.

Hosted builds can opt into the [trusted bootstrap adapter](../docs/ffi.md). The self-hosted scalar profile uses [its own compact runtime](../compiler/seed_rt.h).
