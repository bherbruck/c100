# Parallel jobs with the self-hosted compiler

Stages 1–3 can check and build a synchronous batch with a named,
single-argument `#pure #terminates` function. The [example](../examples/parallel/batch.c100)
adds five to each of five unsigned integers using up to three threads.

```sh
build/stage3 check examples/parallel/batch.c100 --json
build/stage3 build examples/parallel/batch.c100 --opt 2 -o build/batch
build/batch
python3 tools/test_seed_parallel_map.py
```

The example calls
`parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3)`.
The argument and return types of the worker must match the shared input
and exclusive output elements respectively. They may differ from each other.
Both must be integer, Boolean or floating scalars. Each argument is evaluated
once in order. The compiler keeps both loans active during evaluation of the
final `usize` argument and through the join. Both forms reject a named
output view declared `const`.

## Cooperative cancellation

Stages 1–3 also support [`parallel_try_map`](parallel-map.md#cooperative-cancellation)
with the same effects, loans and limits. The [example](../examples/parallel/try_map.c100)
uses a worker returning `Option<i32>` to cancel on negative input. Compile
and run it with the hosted C backend or use the
[direct LLVM workers](#direct-llvm-workers).

```sh
build/stage3 build examples/parallel/try_map.c100 --opt 2 -o build/try-batch
build/try-batch
```

The worker returns `Some(value)` to stage one element or `None` to stop new
claims. Each claimed job finishes and the caller waits for all workers. The
first unsuccessful input in index order determines the outcome. A trap
keeps its source span. Cancellation returns `Err(index)` relative to the input
view. Neither case writes the destination. Success commits the whole view
and returns `Ok(count)`, including `Ok(0)` for an empty batch. Handle this
`Result<usize,usize>` with an ordinary `match` or propagate it with `?`.
There is no external cancellation token or mid-job interrupt.

The generated C adapter copies the tag and, for `Some`, only its initialized
scalar payload. This avoids depending on C union padding or alignment for
the two runtime cells. One worker uses the same scheduling and join code
as larger batches. `tools/test_seed_parallel_map.py` compares each stage at
O0 and O2 with the serial interpreter, including cancellation racing a trap.

## Checks and execution

The checker requires proof of the worker's termination and safe operations.
The worker's preconditions still run for each input. The seed proof subset
includes single-return floating expressions using comparisons, arithmetic,
`finite`, `abs`, `fma` and bit conversions. It permits a finite-argument
precondition for these expressions. A single-return floating worker may
wrap its total expression in `Some` or return `None`. Branching float bodies
remain outside this proof subset. It rejects potentially trapping
float-to-integer casts in this subset. An indirect function value, lambda,
recursive worker or nested batch cannot serve as the named job.
Mapping has allocation, external write, blocking and spawning effects.

The shared Linux runtime permits 1–16 workers and at most 65,536 elements.
Lengths must match. A bounds violation raises T0006, including an invalid
worker count for an empty batch. Allocation or thread startup failure
raises T0007. The compiler-generated C11 adapter copies values through
64-bit cells without changing signed bits, floating zeros or NaN payloads.
Each job starts with the caller's depth and an independent trap destination.
Worker entry at depth 511 is allowed and at depth 512 traps with T0011.
An empty batch never enters the worker. After joining,
the caller propagates the trap and source span of the lowest failing index.
It copies the staged results to the output only when the entire batch succeeds.

Native builds use the installed seed runtime header, `build/shared.o`,
`runtime/map.c`, runtime headers and pthreads. Async entry points use
the hosted task runtime and block the caller while the batch is in progress.
The compiler host bridge and the C import adapter cannot be combined
with this profile.

## Standalone interpreter

```sh
bin/c100-ir --interpret <examples/parallel/batch.c100
bin/c100-ir --interpret <examples/parallel/try_map.c100
```

Both print `0`. The VM executes one job at a time against the
caller's remaining instruction and call-depth budgets, like stage
zero. It stores the intermediate values on the operand stack until
the last successful job. A cancellation returns the first failing
index without publishing any staged values. Worker entry at caller
depth 511 succeeds. At depth 512 it traps with `T0011`.

## Direct LLVM workers

On Linux x86-64 the direct compiler supports synchronous `parallel_map`
and `parallel_try_map` over scalar views. Both examples work with the
installed seed driver and the standalone stream compiler.

```sh
build/stage3 build examples/parallel/batch.c100 --native --opt 2 -o build/batch
build/batch
build/stage3 build examples/parallel/try_map.c100 --native --opt 2 -o build/try-batch
build/try-batch
python3 tools/test_seed_parallel_native.py
```

The generated static executable includes a typed thunk for each map.
Each job gets one scalar by value and inherits the caller's logical
call depth. This applies to both serial and forked workers. With
511 active caller frames, the worker may enter as frame 512. With
512 active caller frames, a nonempty map traps with `T0011` at the
worker's declaration before running the body. An empty batch does
not enter a worker or spend a call frame. For a
cancellable job the thunk checks the `Option` tag first. Only `Some`
has a payload to stage. Worker purity and termination, operand
types and both loans are checked before emission. The view expressions
and worker count are evaluated once in source order. Run-time checks
include equal lengths, the 65,536-job ceiling, the 1–16 worker bound,
alignment, address arithmetic and disjoint storage. Invalid batches
trap with T0006. A valid empty batch starts no worker.

Each range uses its own element width for alignment, wrap and overlap
checks. A `u8` range can begin at any byte. Other scalar views require
eight-byte alignment. Both widths keep the 256 logical cell limit per
backing array. Workers stage one private word per result at either
width. The successful commit to a `u8` view stores only the low byte
of each staged word and leaves neighboring bytes untouched.

The pool width is the smaller of the requested count and input length.
At width one the caller executes jobs in order on the calling thread.
The generated loop stages the complete result on the stack. At larger
widths the generated program uses these Linux primitives.

* `mmap` creates shared anonymous storage for a claim counter, a release
  gate, 16 private failure records and one 64-bit cell per result.
* `fork` gives each worker a private address space and stack. All children
  close their copy of the write end of a common pipe and wait for EOF
  with `read`. The parent sets the release gate only after every launch
  succeeds, then closes the last writer. A partial launch releases the
  children with the gate closed. No job runs on a partial launch.
* Atomic fetch-add assigns consecutive indices. A trap or `None` sets
  the same stop bit in the counter. Each worker records its failing
  index and either a cancellation marker or the original trap code and
  span. New claims observe the stop bit and perform no more jobs.
  Already claimed jobs finish in isolation. The parent retries interrupted
  `wait4` calls, joins every launched PID and selects the failure with
  the lowest index. Only the parent reports a trap.
* A successful join copies staged words into private scratch before
  `munmap`. The only write to the destination follows successful cleanup
  and a final failure check. Resource failures, abnormal worker exits
  or failed joins trap with T0007 at the map expression. The direct
  backend keeps the destination unchanged on all of these paths.

For either pool width, a successful `parallel_try_map` returns
`Ok(count)` after committing every result. A valid empty input returns
`Ok(0)`. If the earliest unsuccessful job cancelled, the caller gets
`Err(index)` relative to its view and the destination stays unchanged.
If it trapped, the original trap and span take precedence over any later
cancellation. A resource failure takes precedence over job outcomes.
The ordinary `Result` representation supports both `match` and `?`.

Process workers require a single-threaded standalone executable, ordinary
child reaping and access to the above system calls plus `pipe`, `close`
and `exit`. The compiler, linker and executable need no C worker object
or pthread library. Available process and descriptor limits can restrict
pool creation. Process startup can dominate short batches. Use width one
to request ordered local execution.

The [direct test](../tools/test_seed_parallel_native.py) compares the
interpreter, three self-hosted stages and the stream compiler. It checks
race ordering and exact spans at both optimization levels. Separate
instrumented runs force the later job to signal its failure before
the earlier job runs and inspect the destination before a trap exits.
The test uses host-side `strace` syscall injection to exercise resource
failures, partial launch, interrupted waits, cleanup and reaping.
