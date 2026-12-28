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
and run it with the hosted C backend. The [direct LLVM backend](seed-native.md)
rejects both batch forms with `E0700` and preserves any existing executable.
It has no worker runtime or automatic fallback to C.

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
Each thread has its own depth counter and trap destination. After joining,
the caller propagates the trap and source span of the lowest failing index.
It copies the staged results to the output only when the entire batch succeeds.

Native builds use the installed seed runtime header, `build/shared.o`,
`runtime/map.c`, runtime headers and pthreads. Async entry points use
the hosted task runtime and block the caller while the batch is in progress.
The compiler host bridge and the C import adapter cannot be combined
with this profile.
