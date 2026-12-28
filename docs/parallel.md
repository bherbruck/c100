# Experimental parallel batches

For hosted C100 jobs, see [`parallel_map`](parallel-map.md) and
[`parallel_try_map`](parallel-map.md#cooperative-cancellation). This page
covers the separate C adapter for freestanding objects.

A Linux x86-64 C host can evaluate independent inputs to one checked
C100 program on multiple POSIX threads. Link the optional adapter in
[runtime/parallel.c](../runtime/parallel.c) with a [freestanding
object](freestanding.md) exporting `c100_run`. Each call to the adapter
creates a bounded pool for one batch and joins the threads before
returning. The generated object keeps its existing ABI and has no
threading dependencies.

This experiment covers synchronous `i32 bytes_main(slice<u8> input)`
and `i32 main()`. It excludes `transform_main`, cooperative tasks, host
bridges, live replacement and interpreter state. The C100 compiler and
scheduler do not participate once the executable starts.

## Example

Save this host as `build/batch.c`. It parses two prefixes of the same
immutable packet. The complete packet returns 3 and the shorter input
returns the application's truncation code, −1.

```c
#include "runtime/parallel.h"

int main(void) {
    const uint8_t packet[] = {3, 65, 66, 67};
    const C100Job jobs[] = {{packet, sizeof packet}, {packet, 2}};
    C100Outcome results[2];
    int error = c100_parallel_run(jobs, 2, 2, 4096, results);
    if (error) return 2;
    if (results[0].trap || results[1].trap) return 1;
    return results[0].value == 3 && results[1].value == -1 ? 0 : 1;
}
```

Run these commands from a built checkout with Clang available.

```sh
build/c100 build examples/packet.c100 --freestanding --opt 2 -o build/packet.o
cc -std=c99 -I. -pthread build/batch.c runtime/parallel.c build/packet.o -o build/batch
build/batch
```

## Results and limits

The [adapter header](../runtime/parallel.h) declares
`c100_parallel_run(jobs, count, workers, cells, results)`. A batch with
valid limits and zero jobs succeeds without dereferencing either array.

| Parameter | Bound per batch |
| --- | --- |
| Jobs | 0 through 65,536 |
| Requested workers | 1 through 16 |
| Actual threads | Smaller of the job count and requested workers |
| Scratch per worker | At least one 64-bit cell, at most 16,777,216 cells across all workers |
| Native stack | 8 MiB requested per thread, separate from scratch |

Thread `k` handles input indices `k`, `k + width`, and so on, with
`width` equal to the number of threads. All threads wait until setup
succeeds. Each owns its scratch buffer and reuses it between invocations.
Every invocation starts with a fresh machine, its own 512-frame depth
limit and the full `cells` budget. Each input byte consumes one cell.
The job must also have room for its active frames and their links.

A zero batch status publishes all records in input order. A normal job
has `trap == 0` and a signed 32-bit `value`. A trapped job has a positive
[runtime code](../runtime/README.md) in `trap` and zero in `value`.
The core ABI reports only the trap number. For example, insufficient
scratch produces trap 7 for that job. Other jobs still run.

A nonzero batch status is a POSIX error number returned directly.
Invalid arguments or overlapping result storage produce `EINVAL`,
excessive limits produce `E2BIG`, and failed allocations produce
`ENOMEM`. Thread setup and join errors propagate their POSIX codes.
The result array remains unchanged on these errors. The adapter joins
all successfully started threads on a partial launch. A pending host
thread cancellation is deferred during setup, execution and cleanup.

The caller must supply valid, aligned, live storage through the entire
call. Input ranges may overlap each other. An empty input may use a null
pointer. Keep descriptors and inputs immutable and provide exclusive
result storage separate from both. Numeric range checks cannot establish
that memory is mapped or accessible. Concurrent batches need independent
output storage. The caller controls how many batches run at once.

Use a trusted, terminating program. The adapter has no time budget,
process isolation or per-job cancellation. A single nonterminating job
blocks the batch. Worker scheduling and speedup depend on the host and
the cost of the individual inputs. Only result ordering is specified.

## Checks

```sh
python3 tools/test_parallel.py build/c100
C100_PARALLEL_SANITIZE=1 CC=cc python3 tools/test_parallel.py build/c100
C100_PARALLEL_SANITIZE=thread CC=cc python3 tools/test_parallel.py build/c100
```

The tests compare both optimization levels with serial calls to the same
object. A barrier inside the entry wrapper verifies simultaneous work,
including two concurrent callers. Other cases cover depth and scratch
exhaustion, arithmetic and contract traps, a full batch, cancellation
of a waiting caller and injected allocation, launch and join failures.
The optional sanitizer runs require matching host compiler support.
Mode `1` uses AddressSanitizer and UndefinedBehaviorSanitizer. Mode
`thread` uses ThreadSanitizer separately. These instrument the adapter
and test host. The C100 object uses its ordinary freestanding checks.
