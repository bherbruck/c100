# Checked parallel batches

The hosted Linux x86-64 compiler accepts bounded, synchronous maps. Try
[batch.c100](../examples/parallel/batch.c100) with the serial interpreter
and the POSIX worker implementation.

```sh
build/c100 run examples/parallel/batch.c100
build/c100 build examples/parallel/batch.c100 --opt 2 -o build/batch
build/batch
```

```c
parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3);
```

The [self-hosted stages](seed-parallel-map.md) can also check and build the example.

## Parallel blocks

Use a block to run two independent scalar jobs and publish their
results after a single implicit join. This is a synchronous operation.
Save the following as `pair.c100` and run `c100 run pair.c100 --threads`
on Linux x86-64, or use `c100 interpret pair.c100` for serial replay.

```c
module pair;

#pure #terminates i32 increment(i32 n) #requires(n < 100) {
    return n + 1;
}
#pure #terminates i32 advance_two(i32 n) #requires(n < 99) {
    return n + 2;
}

i32 main() {
    const i32 a = 31;
    i32 b = 9;
    i32 left = 0;
    i32 right = 0;
    parallel {
        left = increment(a);
        right = advance_two(b);
    }
    #check(left == 32 && right == 11);
    return 0;
}
```

Both compilers require exactly [two assignments](../spec/grammar.md#synchronous-parallel-block)
to existing, distinct, writable scalar locals or parameters. Both
sources must be scalar locals or parameters. A source may appear twice.
Neither destination may be a source, including the other arm's source.
Reads must respect active exclusive loans. Writes must respect all live
loans, including captures by reference. Neither arm can use a captured
binding, an expression, a field or a subscript. Both worker names must
resolve directly to synchronous unary `#pure #terminates` functions.
The arms may name different workers or reuse one. Both must accept
the same scalar input type and return the same scalar result type.
Preconditions and source spans belong to each function independently.
All ordinary batch effects and limits apply.

The caller copies the two inputs in source order into private storage.
The checked map requests two workers and stages both results privately.
Each claimed index selects its worker, even when the inputs are equal
or both jobs run on one lane. A worker trap preserves both destinations.
If both workers trap, the first arm wins with its original worker span.
Launch or join failure
uses the whole block span. Only a successful join reaches the two
scalar stores, with no intervening user code. Both stores invalidate
previous proof facts. The proof inventory reports the batch obligation
as unknown. The binding index records one `parallel_map` operation with
two-element array types and `defaultWorkers` equal to 2. If the arms
differ, the [index](seed-mcp.md) also reports `secondWorker`.

The interpreter and `--serial` run the same jobs in order. Native worker
selection follows the [ordinary map rules](seed-parallel-map.md).
Live calls hold one generation for both jobs through publication.
The ordinary block does not suspend the caller or produce handles.
The experimental [`await parallel` statement](seed-async.md#shared-memory-pair-continuations)
adds suspension and cancellation to the raw single-module thread profile.
General admission and backend parity remain open under
[#13](https://github.com/bherbruck/c100/issues/13).
For larger batches or jobs requiring explicit data marshalling, use
a [checked dispatcher](#dispatching-different-jobs).

## Indexed parallel loops

For fixed arrays of equal length, write one checked assignment per index.
Both compilers lower this statement to a whole-array `parallel_map`.
The destination can also be the [input itself](#in-place-indexed-updates).
For example, each step below adds five to a coordinate.

```c100
module positions;

#pure #terminates
u32 translate(u32 x) #requires(x <= 4294967290) {
    return x + 5;
}

i32 main() {
    u32[5] input = [5, 4, 1, 2, 3];
    u32[5] output = [0, 0, 0, 0, 0];
    parallel for (i in input, 3) {
        output[i] = translate(input[i]);
    }
    #check(output[0] == 10 && output[1] == 9 && output[2] == 6);
    #check(output[3] == 7 && output[4] == 8);
    return 0;
}
```

The optional count is a decimal literal or a `usize` name. Omit it
for one worker. The count is read once when execution reaches the
statement. An invalid count traps with T0006 over the full statement.
A skipped branch never reads the count or launches jobs. The immutable
`usize` index ranges from zero through the fixed length minus one.
The length comes from the input type, with no runtime end expression.
Fixed arrays are nonempty. A unit step to the exclusive bound cannot
overflow because the [batch limit](#worker-and-batch-limits) fits in
`usize`. For empty ranges use a map on views.

The checker accepts exactly the [indexed grammar](../spec/grammar.md#indexed-loop-extension).
The index has two uses within the assignment and cannot shadow another
binding (E0302). Each job reads only its input element and produces one
scalar for that same position. Separate positions cannot designate the
same output cell. The output must be writable. Ordinary loans stay in
force through the join. A conflicting live borrow fails with E0500.
A slice, unequal extent, wrong index, different input name or
incompatible worker fails with E0400. Adjacent indexing such as `output[i+1]`, captures, shared
counters, reductions, extra statements, `continue`, `break`, `return`
and escaping borrows are outside this grammar (E0100). Use a named
unqualified unary worker with the [ordinary guarantees](#worker-and-batch-limits).
The enclosing operation still has allocation, external, blocking and
spawn effects.

All jobs join before the statement completes. Success publishes the
staged output in order. On a worker trap the lowest failing index wins,
with the original source span and no changes to the destination. Live
execution holds the same generation for caller and worker. A rejected
edit leaves the previous generation callable. The binding index reports
the lowered operation as `parallel_map` in `parallelMaps`, with the span
from `parallel` through the closing brace. Editor navigation resolves
both index uses and the repeated array name. The formatter uses the
ordinary block indentation rules.

`tools/test_seed_parallel_native.py` aligns source spans in equivalent
loop and map programs and compares their complete LLVM output byte for
byte under default, isolated, threaded and forced-serial execution.
This checks that the loop adds no extra traversal or index storage
for that example.

To opt into [worker sizing](seed-parallel-map.md#opt-in-cpu-limits),
import `std.workers` and supply a snapshot of CPU limits. With `limits`
and the two arrays from the example, choose the width before entering
the loop. The minimum of two items per lane illustrates the interface.

```c100
auto choice = workers.plan_grain(input.len, 8, limits, 2);
usize lanes = choice.width;
parallel for (i in input, lanes) {
    output[i] = translate(input[i]);
}
```

See the [paired benchmark](../bench/worker-grain.md#indexed-loops-and-whole-array-maps)
for validation and timing commands. The width is an explicit argument.
Omitting it continues to request one worker.

### In-place indexed updates

Use the same array name in all three positions to replace each element
with a function of its original value. This example uses `translate`
from above.

```c100
u32[5] points = [5, 4, 1, 2, 3];
parallel for (i in points, 3) {
    points[i] = translate(points[i]);
}
#check(points[0] == 10 && points[4] == 8);
```

Both subscripts must be exactly the current index. The checker verifies
the same array binding and requires exclusive access to the original.
Even a shared view used again after the loop conflicts. A `const` array
cannot be updated. The compiler copies the fixed input once per reached
loop into private frame storage. Every worker sees the original value at
its index and writes only a staged scalar. This remains true at width one.
The map receives two disjoint addresses and keeps its ordinary checks.
Only success after the join replaces the caller's elements. A worker or
launch failure or invalid width leaves all original elements unchanged.

The snapshot adds a full array copy to the usual staging cost. The
self-hosted compiler charges one temporary plus the array storage,
four slots for the descriptors and one for the width. A function taking the array
as a parameter with no other temporaries fits 1,018 `i32` or 8,144
packed `u8` elements under the 1,024-slot limit. One more element gives
E0200. The interpreter uses logical cells for the snapshot and keeps its
existing frame and instruction limits. The C99 compiler charges the
snapshot against its own checked frame limit. Both reject a snapshot
over 65,536 logical cells.

The exception applies only to this indexed statement. Ordinary
`parallel_map(points, points, translate)` remains an E0500 error.
Neighboring indices, slice aliases and arbitrary write expressions
remain outside the indexed grammar or its type and loan rules.

## Whole arrays and slices

Both map operations accept named fixed-size scalar arrays directly.
The input is borrowed for reading and the output for writing. A
three-argument call requests one worker. Use a fourth argument for an
explicit worker count. The example above can also be written as

```c100
parallel_map(input, output, add_five, 3);
```

The following forms request one worker. The second call uses the
signed arrays and worker in [try_map.c100](../examples/parallel/try_map.c100).

```c100
parallel_map(input, output, add_five);
auto batch = parallel_try_map(input, output, normalize);
```

Each operand can independently be a named array or an existing view
of the correct type. Use `view` and `view_mut` for subranges. The
implicit form borrows the entire array directly. It does not copy
the array, choose a worker count from the host, allocate a destination
or accept a temporary array. A mutable slice is still invalid as the
shared input. A const binding cannot serve as the destination.
Using the whole array in both roles of a map call is an error.

### Disjoint views of one fixed array

Both operations accept adjacent or separated ranges on the same
named fixed array when each view appears directly in the call.

```c100
u32[6] a = [1, 2, 3, 0, 0, 0];
parallel_map(view(a, 0, 3), view_mut(a, 3, 6), add_five, 2);
#check(a[0] == 1 && a[3] == 6 && a[5] == 8);
```

For an array of length `N`, the read range `[a,b)` and write range
`[c,d)` must have unsigned decimal literal endpoints, with optional
parentheses. The checker requires `a < b <= N`, `c < d <= N` and
either `b <= c` or `d <= a`. Every read index is therefore outside
the write range. The comparisons use element indices directly, with
no multiplication or address arithmetic. A literal exceeding `usize`
fails before narrowing. At runtime the usual length and worker checks
still apply. In particular, unequal lengths trap with T0006.

Only the shared loan from that exact input expression can coexist with
the output during its construction. Other live aliases still conflict.
Both loans remain active through evaluation of the worker count and
the join, so even reading `a[0]` to choose the count is invalid. A
successful call publishes the destination range in order. Cancellation
and worker traps leave all elements unchanged.

Named slices, fields, reborrows, casts, arithmetic and dynamic bounds
cannot establish this exception. Use separate storage in those cases.
Ordinary function calls retain their existing whole-root borrow rules.

### Conflict diagnostics

When both arguments borrow the same named fixed array, `check --json`
can include a `conflict` object on the output's E0500 live-loan
diagnostic. Its `kind` is `parallel-map` for either operation. The
`input` and `output` ranges are half-open byte offsets of the two
array names in the diagnostic's file. Each range has `start` and `end`
fields. The primary span and text stay the same. The `suggestion`
recommends a separate destination of equal length.

For whole arrays, `elements` covers the entire array. Direct `view`
and `view_mut` arguments with valid unsigned literal bounds narrow it
to the intersection. For example, `view(a,0,2)` and `view_mut(a,1,3)`
on a three-element array both use index 1, so the reported range is
`[1,2)`. Dynamic, empty, reversed and out-of-bounds projections retain
the ordinary loan diagnostic without a claimed overlap.

## Returning a fixed array

The two-argument form initializes a new local directly. The compiler
takes the length from the named input array and the element type from
the worker's scalar result. Here `output` has type `u32[3]`.

```c100
module returning;

#pure #terminates
u32 widen(u8 x) {
    return cast<u32>(x);
}

i32 main() {
    u8[3] input = [5, 4, 1];
    auto output = parallel_map(input, widen);
    u32[3] expected = [0, 0, 0];
    parallel_map(input, expected, widen);
    #check(output[0] == expected[0] && output[2] == expected[2]);
    return 0;
}
```

Use this call as the complete initializer of an `auto` local. It requests
one worker and borrows the input through the join. The compiler reserves
the result in the caller's frame, with no extra array copy or heap
allocation for the binding. Batch staging and the operation's effects
remain in force, so `#noalloc` rejects it. A worker failure propagates
its original trap before the local becomes usable.

Use an explicit destination for slices, dynamic lengths, a chosen worker
count or `parallel_try_map`. Temporary arrays and field projections cannot
supply the named input for the returning form.

## Worker and batch limits

For `parallel_map` the worker argument names a synchronous `#pure #terminates` function
taking one scalar by value and returning one scalar. Its input and result
types must match the element types of the shared input and exclusive output.
The normal borrow checker enforces disjoint access. A named output view
must be writable. Both loans remain active during evaluation of the
worker count and the entire batch. All borrows end under
the ordinary lifetime rules. No thread receives a view or capture.
The operation may allocate, spawn, block and perform external effects.

The optional fourth argument has type `usize`. Request 1 through 16 workers for
equally sized views of 0 through 65,536 elements. Invalid counts or lengths
trap with T0006, even for an empty batch. A valid empty batch does no work.
Each worker has its own machine and cleanup state. On failure the scheduler
stops assigning new indices, waits for outstanding work and reports the
lowest failing index's original trap and span. On success, results are
copied to the output in input order after every worker joins. A launch,
allocation, join or job failure leaves the output unchanged.

Use one worker for serial scheduling. The interpreter and hosted live
backends run jobs serially against the caller's execution budget.
[Standalone native live calls](seed-live-native.md#ordered-map-calls)
also support explicit per-invocation process pools. Live
replacement takes effect between calls. A rejected edit preserves the
previous dispatch table. Resource limits can differ between serial
execution and independent worker machines. The cooperative executor is
still single-threaded. This scope provides no handle to retain or cancel
individual jobs.

## Dispatching different jobs

Use [std.workers](../std/workers.c100) to run different scalar functions
in a single synchronous batch. The [portable example](../examples/lanes.c100)
calls `halve` and `even` directly through a named dispatcher. For hosted
parallel execution, replace its `replies` declaration with these two lines.

```c100
u64[2] replies = [0, 0];
parallel_map(jobs, replies, dispatch, pair.width);
```

Construct the request array first. Its initializers run once from left
to right on the caller, before evaluating the width at the map call.
The scheduler can run the jobs in any order. A single lane gives serial
replay. The [native profiles](seed-parallel-map.md#direct-llvm-workers)
support multiple workers. The interpreter remains serial.

Each request is one `u64` from `workers.make_job(ordinal, operation, payload)`.
Use the zero-based slot within the batch as the ordinal. Bits 63–48
carry the ordinal, 47–40 the phase (0 for a request, 1 for a reply),
39–32 the operation and 31–0 a `u32` payload. A `#pure #terminates`
dispatcher selects a named worker via `workers.job_kind`, decodes the
input with `workers.job_data` and calls `workers.finish_job` with the
original request and encoded output. The example uses one operation
for a `u32` and another for a boolean encoded as 0 or 1. Direct calls
keep termination checkable. An indirect call can still fail E0700.
For an unknown operation, return the unfinished request so validation
fails. Finishing an already finished word yields zero, an invalid reply.

Only call `workers.join_jobs(requests, replies, results)` after a successful
map. The map has already joined every worker. A trap reports the first
failing slot's span and leaves the replies unchanged. With
`parallel_try_map`, skip the join helper on cancellation too. The helper
performs a checked, nonblocking copy using three disjoint views.

- Unequal lengths or more than 65,536 jobs return `Err(65536)`.
- Request slots must ascend from zero with phase 0. Reply slots and
  operations must match the corresponding requests with phase 1. The
  first mismatch returns `Err(index)`. Every error preserves both
  replies and results.
- After validating the entire batch, the helper writes the result
  payloads in order, clears every reply and returns `Ok(count)`.
  Reusing a consumed nonempty reply view gives `Err(0)`. Empty views
  return `Ok(0)`.

Keep the reply buffer private. These copyable words carry no lifetime
or generation identity. A saved reply with the same header could pass
validation in another batch. The dispatcher owns the payload encoding.
The synchronous map blocks its caller. Cooperative async tasks still
need a separate executor integration to run timers during a join.

## Cooperative cancellation

Both stage zero and the [self-hosted C backend](seed-parallel-map.md)
accept
[`parallel_try_map`](../examples/parallel/try_map.c100). Run the example
with `build/c100 run examples/parallel/try_map.c100`. It first cancels,
checks every destination element and then runs a successful batch.

```c
#pure #terminates
Option<i32> normalize(i32 x) #requires(x < 1000) {
    if (x < 0) { return None; }
    return Some(x + 1);
}
```

```c
auto batch = parallel_try_map(view(input, 0, 4), view_mut(output, 0, 4), normalize, 3);
```

The inputs, worker count, loans, limits and effects follow the same rules
as `parallel_map`. The worker returns an `Option` of the output element
type. The caller gets a `Result<usize,usize>` and can use `match` or the
ordinary `?` operator with a compatible enclosing return type.

- Each `Some(value)` stages a result privately. If every job succeeds,
  the batch joins all workers, commits the entire view and returns
  `Ok(count)`. An empty valid batch returns `Ok(0)`.
- A worker returning `None` requests cancellation. The batch returns
  `Err(index)` when the first unsuccessful input cancelled. This index
  is zero-based **within the input view**. No output elements change.
- If the first unsuccessful input trapped, the batch raises that trap at
  its original span. A later speculative trap cannot override an earlier
  cancellation. An earlier trap takes precedence over a later cancellation.
  Launch, staging and join failures remain T0007. None of these failure
  paths commits staged output.

The scheduler assigns input indices in ascending order. Once it records a
cancellation or trap, no worker claims another job. Previously
claimed jobs run to completion or trap. The caller waits for all workers
before returning the result.
Any lower index was already claimed, so a later completion can still
replace the recorded outcome. This agrees with a one-worker scan for job
results and traps, subject to the resource limits above. Cancellation is
cooperative at job boundaries. No code interrupts a running worker, polls
an external token or cancels an async task.

## Validation and limits

Freestanding, custom host, C import and cached object builds reject both
operations. The [direct LLVM path](seed-parallel-map.md#direct-llvm-workers)
executes both forms with one serial worker or a pool of Linux child
processes. Hosted builds still use the C
worker runtime and POSIX threads. Async task migration remains outside
both operations.

The proof inventory records a guarded batch obligation. Run
`python3 tools/test_parallel_map.py build/c100` to check native results,
ordered traps, rejected loans, launch failures and live replacement.
That test also forces cancellation races in the pthread runtime. Run
`python3 tools/test_parallel_try_map.py build/c100` for the typed cancellation
cases, propagation, rollback and live reloads. Set
`C100_LLVM_LIB` to include the in-process LLVM backend.
