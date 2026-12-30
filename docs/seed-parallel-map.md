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
For [whole arrays](parallel-map.md#whole-arrays-and-slices) the equivalent
call is `parallel_map(input, output, add_five, 3)`. Both map operations
also accept three arguments, which request one worker. This changes
neither the selected execution backend nor the host capability policy.
The argument and return types of the worker must match the shared input
and exclusive output elements respectively. They may differ from each other.
Both must be integer, Boolean or floating scalars. Each argument is evaluated
once in order. The compiler keeps both loans active during evaluation of the
optional fourth `usize` argument and through the join. Both forms reject a named
output view declared `const`.

For a [returning fixed array](parallel-map.md#returning-a-fixed-array)
use `auto output = parallel_map(input, add_five);` in place of the
destination declaration and the call. The compiler charges the result
once against the 1,024 temporary slots per function. A function taking
only an array parameter and initializing this one local can fit 1,018
`i32` results or 8,144 packed `u8` results. One more element exceeds
the budget and yields E0200. Other temporaries can lower these limits.
Use explicit storage when the array would exceed the frame budget.

The same checks apply when the width is one. Both compilers check the
argument count before resolving names, then check the views, worker and
width in order. Invalid view shapes point to the call. Invalid workers
point to the worker expression, including a local copy of a function
pointer or a capturing callback.

For [disjoint views of one fixed array](parallel-map.md#disjoint-views-of-one-fixed-array)
the checker compares the input's parsed literal bounds with the output's
literal tokens before reserving the destination. It checks the parsed
bounds again when acquiring the exclusive argument loan. In both passes
the exception applies only to that call's shared input. The width
expression and any enclosing call retain the normal checks. The
staging and publication protocol is unchanged, including for neighboring
packed bytes in a single word.

### Returning raw floating-point bits

The single-return termination check treats `f32_bits(x)` and
`f64_bits(x)` as values spanning the entire unsigned result type.
It accepts a literal zero offset or multiplication by zero or one
when `x` is the bare parameter, including a result wrapped in `Some`.
Both operands still execute. A zero factor cannot mask an earlier trap.

For example, `f64_bits(x) + 1` can overflow on a NaN payload, and
`0 - f64_bits(x)` can underflow for negative zero. The standalone
checker reports the arithmetic site after the termination diagnostic
in these cases. A direct floating-to-integer cast also has its own
conversion obligation. These checks leave general expressions and
multi-statement proofs subject to the existing limits.

### Failed termination proofs

A worker needs `#terminates`. Putting the same promise on the caller of
a batch can fail with E0700. For example, add `#terminates` to `main` in
either [batch](../examples/parallel/batch.c100) or
[try_map](../examples/parallel/try_map.c100) and run `c100 check FILE --json`.
The file checker reports the failed termination obligation and the
individual batch and check sites in source order. The 100-diagnostic
limit applies before sorting, so 100 failed sites leave no room for the
function summary.

Additional reporting covers straight-line batches and simple integer
equalities against literals, including conjunctions, fixed array cells
and matched batch counts or cancellation indices. The checker can retain
a rejected literal write to a fixed array while it checks the remainder
of the body for more sites. A later error preserves the original refusal.
This recovery only runs for file JSON checks and cannot make a proof
succeed. More complex branches, refuted checks and out-of-bounds reads
can still yield fewer secondary sites than the bootstrap compiler.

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
call depth. This applies to serial, forked and threaded workers. With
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
eight-byte alignment. Both widths allow up to 65,536 logical cells per
backing array. Workers stage one private word per result at either
width. The successful commit to a `u8` view stores only the low byte
of each staged word and leaves neighboring bytes untouched.

### Opt-in CPU limits

Add `import std.workers;` to a module to choose a worker count from
a caller-supplied snapshot. The [policy](../std/workers.c100) is part
of the standard library. Its eight CPU planning helpers are pure and
terminating. The same module provides a [checked job protocol](parallel-map.md#dispatching-different-jobs)
with an explicit result copy after the worker join.
No C frontend or host calls are needed by the policy. For example,
on a host with eight CPUs online, a six-CPU mask and 3.5 CPUs of quota,
one synchronous caller can use three lanes.

```c100
auto limits = workers.Limits{online:8, affinity:6, quota:350000,
    period:100000, unlimited:false, user:5, callers:1, serial:false};
auto choice = workers.plan(5, 4, limits);
#check(choice.active == 3 && choice.reason == workers.Reason.Quota);
parallel_map(view(input,0,5),view_mut(output,0,5),add_five,choice.width);
```

Supply the actual input length and the original worker request.
The plan takes the smallest of the online CPU count, affinity count,
whole CPUs of quota and the user's total CPU cap. A fractional quota
below one CPU permits only caller execution. Set `unlimited:true`
and `quota:0` for a `max` quota and retain its positive period. Missing,
zero or inconsistent observations select serial execution. The
budget is divided among the declared concurrent callers, rounding
down with a minimum of one lane per caller. The final width cannot
exceed the request or the number of elements.

For cheap workers, call `workers.plan_grain(count, requested, limits, minimum)`
with a measured minimum number of elements per lane. A minimum of zero or
one keeps the original plan. Otherwise the cap is
`max(1, count / minimum)` with integer division. For 192 elements and
three available lanes, a minimum of 96 permits two lanes and 128 selects
the caller alone. Only a reduction changes the reason to `Grain`.
Invalid, empty and already serial plans keep their width and reason.
This controls dispatch width. Queue claims and logical indices stay the
same. See the [measurements](../bench/worker-grain.md) before picking a
minimum for a particular worker.

- `width` goes into `parallel_map` or `parallel_try_map`. Empty work
  passes one and launches nothing. Invalid requests pass through even
  on empty input or in replay mode, retaining the original T0006.
- `active` is the planned number of lanes, including the caller for
  serial execution. Empty and rejected inputs report zero. A successful
  parallel dispatch can reuse idle workers. The plan cannot confirm
  that a launch succeeded or that every worker claimed an index.
- `reason` reports the limiting observation. The request wins ties
  against the budget. A lower input length wins last. Set `serial:true`
  to replay on the caller. Selection never substitutes another backend
  for isolation or changes the map's join and commit rules.

Take another snapshot when limits change. Callers must agree on
`callers` and the shared budget. This function does not discover other
callers, reserve capacity, prevent a caller from running, resize idle
teams or coordinate unrelated processes. There is no job-cost cutoff.
The default map API continues to honor the explicit request.

#### Linux snapshots

Call `workers.linux_limits(group, cpu_max, mask, online, user, callers, serial)`
to build a `Limits` from three shared byte slices and the caller's CPU
and replay settings. Pass the result to `workers.plan`. Both operations
are pure. Supply complete observations and use an empty slice on a
failed or truncated read.

- `group` must contain exactly `0::/\n` from `/proc/self/cgroup`.
  A nested path cannot establish a root quota.
- `cpu_max` comes from `/sys/fs/cgroup/cpu.max`. Use a positive decimal
  quota or `max`, one space and a positive decimal period, optionally
  followed by LF. The parser checks each digit before multiplication.
  Leading zeros, extra fields and values exceeding 64 bits are invalid.
- `mask` contains Linux affinity bits. C100 counts set bits across at
  most 8,192 bytes (65,536 CPU IDs). An empty, oversized or zero mask
  provides no usable affinity.

A missing observation selects one lane for valid nonempty jobs. The
[measurement adapter](../bench/worker_limits.py) collects bytes at
build time and compares the decoded fields against an independent
Python oracle. The timed program builds the worker plan from the C100
result. The default map runtime never queries these paths.

Tighter hidden ancestor quotas and changes between samples can escape
observation. The adapter rejects observed changes immediately before
or after a timed process. Each process reports its C100 decision after
checking results. Timing covers the map, excluding selection.

```sh
python3 tools/test_worker_limits.py --stream build/c100-ir
taskset -c 0-2 python3 bench/worker_limits.py --stream build/c100-ir \
  --backend threads --case geometry --limit 4 --request 8 --callers 2 --minimum 96
```

#### Standalone CPU observation probe

Build [worker_sample.c100](../bench/worker_sample.c100) explicitly with
its [Linux x86-64 syscall adapter](../bench/worker_sample.ll). The
command below uses the installed compiler, LLVM and GNU ld. It produces
a static executable without libc. Run from the source root and set
`STREAM` to the installed `bin/c100-ir`.

```sh
set -eu
mkdir -p build
"$STREAM" --c-imports-project <bench/worker_sample.c100 3<bench 4<. >build/sample.ll
llc -O=2 -filetype=obj -o build/sample.o build/sample.ll
llc -O=2 -filetype=obj -o build/sample-linux.o bench/worker_sample.ll
ld -static -e _start --build-id=none --fatal-warnings -o build/sample \
  build/sample.o build/sample-linux.o
build/sample
python3 tools/test_worker_sample.py --stream "$STREAM"
```

The probe prints five decimal fields in order. The first is the number
of CPUs in the calling thread's effective mask. Next come quota, period
and an unlimited flag. A zero period indicates a missing quota. The
last field is the checked suggested width for 65,536 inputs, a request
and user cap of 16, and one caller. For example, `3 400000 100000 0 3`
indicates three available CPUs and a quota of four. Setting the third
argument of `observe` to `true` forces serial replay without reading
affinity or opening any files.

The single-threaded probe owns at most one read-only descriptor. It
uses `sched_getaffinity(0)` with room for 1,024 CPU IDs. The effective
mask excludes offline CPUs, so its capacity is only an upper bound in
the plan. A larger kernel mask, a failed query or an invalid length
selects one lane. C100 reads the complete `/proc/self/cgroup` record
before opening `/sys/fs/cgroup/cpu.max` and checks membership again
afterward. Only the exact v2 namespace root qualifies. The two file
types must match procfs and cgroup2 respectively. The probe refuses
final symlinks, requires EOF within six and 43 bytes respectively,
and allows at most eight interrupted open or read retries per file.
Each successful open gets one close attempt. A failed read, filesystem
check or close invalidates the observation.

This explicit sampler assumes trusted procfs and cgroup mounts. It
cannot detect tighter hidden ancestors, a move away and back between
reads or changes after sampling. It issues no map calls. The foreign
import profile and map backend remain separate. Ordinary programs
keep their original worker requests and make no CPU discovery calls.

### Shared queue and worker lifetime

The active width is the smaller of the requested count and input length.
Width one runs in order on the caller's stack. It creates no pool, even
for a nonempty map. If earlier calls already created workers they stay
idle. Empty batches and cooperative tasks alone never start workers.

The first wider map creates a pool of Linux processes. The owner grows
it on demand to the largest width requested so far, up to 16. This is a
single synchronous queue for the whole program. A task running a map
cannot yield until all its jobs have finished. The worker must be a
checked pure, terminating function. A nested map violates that effect
contract. Each batch takes the following steps.

1. The owner reserves one anonymous shared mapping of 1,048,928 bytes.
   It holds the queue, per-worker outcomes, current job metadata, transfer
   flags and two arrays of up to 65,536 words. Pages are touched on
   demand. The owner creates each missing worker with a private Unix
   socket pair and `fork`. The child closes all inherited owner endpoints
   before announcing readiness. No job starts if any launch fails.
2. The owner copies the current input bytes or words into the mapping.
   A worker's private copy of the caller's stack and heap can be stale.
   Workers receive a typed code address in the same static executable,
   the current logical depth and a length. They read the shared snapshot
   and write staged cells. They never dereference the caller's live views.
3. A release store transfers ownership of a worker's job metadata and
   failure record. A one-byte notification wakes it. The worker checks
   the corresponding acquire load. A Linux `sendto` with `MSG_NOSIGNAL`
   avoids a fatal broken-pipe signal. Interrupted sends and reads retry.
4. An atomic fetch-add claims consecutive indices. A trap or `None` sets
   the stop bit in that counter. All lower indices have already been
   claimed. Each worker runs its range through its first failure or
   the end, then publishes a release acknowledgment. The owner waits for every selected worker and checks
   the completion flags with acquire loads before reading results.
5. The owner selects the lowest failed index. A trap retains its original
   code and span. Cancellation returns `Err(index)` relative to the input
   view. Either leaves the destination untouched. A successful batch
   copies every word into private scratch and commits the whole output.
   A successful `parallel_try_map` returns `Ok(count)`, including `Ok(0)`.
   Both `match` and `?` work with this ordinary `Result`.

Each process has private stack, scratch, trap and floating-point state.
A child starts on its own copy of the entry stack, even if the first
batch ran deep in a call or on a cooperative fiber. After a job trap,
the worker records the failure and transfers control back to the same
clean stack to acknowledge it. Checked workers cannot own resources
requiring cleanup during this transfer. A later trap can lose to an
earlier cancellation, so the next batch must still be able to use
that worker. Each call supplies a fresh depth and resets every selected
outcome. The existing strict floating-point controls apply to each job.

An allocation, handshake, send, receive or worker failure during a batch
takes precedence over job outcomes and traps with `T0007` at the map
expression before publication. Unexpected worker death closes the peer
connection. Shutdown disables both directions, closes every owner
endpoint, waits for all recorded PIDs with `wait4`, retrying interruptions,
and unmaps shared storage. The owner performs this cleanup after a partial
launch, on checked traps and before returning the program result.
A final shutdown failure reports `T0007` at the last pooled map.
A batch that was already acknowledged and committed stays committed.

### Force single-worker execution

Use [`--serial`](direct-dist.md#reproduce-a-native-map-on-one-worker)
to replay a native file or project on one worker with unchanged input
bytes. The standalone stream forms are `--serial` and `--serial-result`.
The emitter retains the checked width and length policy, address checks,
staging buffer, ordered job loop and final commit. It omits launcher,
join and pool code. Width expressions still run in source order and
an invalid request traps with `T0006` at the original span. A serial
worker inherits the same logical depth and arithmetic checks. As with
a source width of one, worker traps use the caller’s ordinary guard.

### Joined shared-memory threads

For installed [file and project builds](direct-dist.md#run-a-scalar-map-on-shared-memory-threads)
use `c100 run` or `c100 build` with `--threads`. For a single standalone
Linux x86-64 module, use `c100-ir --threads`
for an ordinary program exit status or `--threads-result` to print the
return value. Both select the same backend for every `parallel_map` and
`parallel_try_map` in the program. For example,

```sh
bin/c100-ir --threads-result <examples/parallel/try_map.c100 >build/threaded.ll
llc -O=2 -filetype=obj build/threaded.ll -o build/threaded.o
ld -static --build-id=none -e _start build/threaded.o -o build/threaded
build/threaded
```

For an [async entry](seed-async.md#shared-memory-pair-continuations)
the [file and project commands](direct-dist.md#run-a-suspending-cpu-pair)
and raw single-module compiler accept `--threads --async NAME` with optional
`--stdin`.
Ordinary batches wait synchronously. An explicit `await parallel` block
lets the dispatcher run other tasks until both jobs have drained.
For single-module virtual-time tests, the [CPU trace profiles](seed-async.md#replay-a-suspended-pair-offline)
use `//+tlog` for `cpuEvent` (`@trace206`) and `cpuRows` (`@trace207`).

At active widths 2 through 16 the first synchronous map starts a team,
and later maps reuse it. If a wider batch needs more workers, checked
C100 starts only the additional slots. A narrower batch dispatches to a
prefix while the other threads sleep. Width one runs on the caller.
An empty map creates no workers. `--serial` keeps every call on the
caller even if its source requests a larger team.

The checked scheduler uses the same `growTeam`, `dispatchTeam`,
`serveWorker`, `pooledBatch` and `retirePool` policies as the process
pool. The Linux adapter never forks in this mode. It reserves one
256 MiB virtual range lazily. Each new slot makes the upper 8 MiB of
its 16 MiB stack range writable, leaving the lower half inaccessible.
The top 32 bytes reserve space for the kernel TID, exit acknowledgment,
context pointer and atomic command word. `clone` sets the parent TID before it returns
and clears the TID on worker exit. The owner records each successful
clone before waiting for readiness. No job starts on a partially
created team.

Each slot has one producer and one consumer per phase. The worker
publishes readiness with a release store. The owner acquires every
required slot, copies inputs into the bounded pool mapping, sets the
job, logical caller depth, x87 controls and MXCSR, then changes the
selected slots from ready to running. The worker acquires its command
and restores the submitted controls, including after a previous trap.
Each job receives a scalar by value. Checked pure, terminating workers
cannot allocate an owner, start a nested map, spawn, or retain a
reference. No worker needs the caller's stack or a pointer to its
destination. Private futex waits sleep at most 20 ms per attempt so a
lost wake or unexpected worker exit cannot strand an owner asleep
on the command word. Wakeups convey no data. Only the atomic phase
and TID authorize progress. An interrupted wait rechecks both.
An interrupted wake drops that hint, so a sequence of interruptions
cannot trap either side in a wake retry loop during shutdown.

A shared atomic counter assigns each index once. Cancellation or a
checked trap stops new claims. Already claimed jobs finish. The
worker finds its private failure record from its stack range. A
trapped worker publishes its original span, resets its stack and
re-enters the service loop to acknowledge the batch. It may serve
another batch if an earlier cancellation wins. The owner acquires
all selected completions before inspecting outcomes. The lowest
failed index determines the trap or `Err(index)`. On success, the
owner stages results in private scratch before the only destination
copy. All jobs have joined when the map returns, even though the
operating system threads can remain idle between calls.

A failed reservation, growth or exchange triggers teardown and
`T0007` without committing the batch. Shutdown drains even a partial
dispatch and signals every recorded slot. A clean stop needs both an
exit acknowledgment and a kernel-cleared TID. Unexpected join errors
still drain every thread before releasing stack and shared mappings.
A final shutdown error reports `T0007` at the last pooled call.
Already committed batches stay committed.

The `//+ftex` group in [the checked runtime](../tools/pack-ir.c100)
implements both waits. `joinTicket` reloads the TID after a wake,
`EINTR` or `EAGAIN`. The join has no timeout. Any other error, including
an unexpected `ETIMEDOUT`, irrevocably fails the join. The owner still
pauses and polls until the kernel clears the TID before it can free
the stack. A normal join also requires the acknowledgment to equal one.

`waitTicket` checks a reusable slot's phase before the TID, so a
published completion remains observable even if the worker exits.
A private wait timeout rechecks the phase and TID. Other permanent
errors fail the exchange. The LLVM adapters for these policies supply
acquire loads, the two Linux futex operations and the processor pause.
The C100 code makes the retry, completion and failure decisions.

Both thread modes use `locateTicket` in `//+seek` to identify a
worker from the address of a local stack byte. The caller's stack
falls outside the reserved range and yields no ticket. For a reusable
team the owner passes a slot number to the same function. Both
lookups check the arena alignment, size and upper bound before
computing the ticket at the end of the slot. A lookup identifies
storage only. The owner still tracks which slots have live workers.

The `//+lane` policy `ticketRecord` derives a worker's report from
its ticket address. It requires the exact ticket position inside a
stack slot and a separate, page-aligned claim mapping. Reports start
at byte eight of that mapping and occupy sixteen bytes each. No
mutable slot index is read from the stack. A null ticket identifies
the caller. A worker with a malformed nonzero ticket exits without
acknowledging the job, so its owner must drain the team and reject
the batch. A missing report during owner-side clearing traps before
the first store.

The `//+post` group handles the reusable ticket protocol.
`wakeAccepted` accepts zero or one waiter and `EINTR`. A worker
uses `signalTicket` to publish idle with release ordering, even if
the wake subsequently fails. It dispatches only on a run command
and acknowledges only a stop command. The owner's `sendTicket`
clears the old record, attempts the idle-to-run transition and
issues the wake even on a failed transition. Both operations must
succeed. `receiveTicket` requires an observed idle phase. LLVM
supplies the atomic operations and Linux calls.

The `//+crew` group manages reusable teams. `addTicket` reserves the
256 MiB stack range once, releases a mapping at address zero and
records each successful clone before waiting for readiness. This
keeps a worker reachable for cleanup if the handshake fails.
`stopTicket` checks the TID before polling readiness. It yields while
a submission is still active, publishes the stop request and joins
even if the wake fails. After every recorded slot has drained,
`releaseTickets` detaches the arena and claim pointers before
unmapping. Failure of an earlier join still permits cleanup and
prevents a successful shutdown result.

Use stream options `--threads-once` or `--threads-once-result` to
compare fresh teams on the same single module. These workers read
input directly under the caller's loan and exit before the map
commits. Each successful dispatch pays for stack mapping, launch,
kernel joins and unmapping. This also permits testing teardown
failures before publication.

Both forms use `spawnTicket` in `//+born`. It validates the arena's
page alignment and extent, checks that the requested slot fits and
computes the positive ticket address before any system call. Only
a successful `mprotect` on the upper half permits the adapter to
write the frame pointer and invoke `clone`. The owner gets a handle
only for a positive thread ID. No fallible address calculation follows
a successful launch.

For a fresh team, `freshTickets` in `//+once` validates a width of
2 through 16 before reserving one slot per worker. A failed reservation
has no cleanup. A mapping at zero is unusable and must be released
without installing it. For a positive mapping, the owner installs the
range and closes the gate. `isolatedTeam` joins every recorded worker
before `freshTickets` detaches the range and requests its release.
Both the team and the release must succeed before publication.

Fresh workers use `enterTicket` in `//+poll`. A zero gate makes the
worker yield and retry the acquire load. Only the value `1` permits
reading the batch frame. Any other nonzero value sends the worker
straight to the exit acknowledgment without running a job.

Both forms need Linux `mmap`, `mprotect`, `munmap`, `clone`,
`sched_yield`, `futex` and `exit`. No C compiler, libc or pthread
runtime is required. A fatal signal, including a stack fault, can
terminate the entire thread group. Neither backend guarantees progress
if the operating system suspends a worker indefinitely. Choose process
isolation for separate address spaces. Native live calls support
[fresh threads](seed-live-native.md#fresh-live-threads) and an
[invocation-local process pool](seed-live-native.md#pool-lifetime-and-replay).
Reusable thread teams are limited to static programs.

### Fresh processes and runtime limits

The stream compiler also supports the original per-batch isolation
policy for a single module. Use `--isolated-result` for a printed
return value, or `--isolated` for an ordinary process exit status.

```sh
bin/c100-ir --isolated-result <examples/parallel/batch.c100 >build/isolated.ll
llc -O=2 -filetype=obj build/isolated.ll -o build/isolated.o
ld -static --build-id=none -e _start build/isolated.o -o build/isolated
build/isolated
```

The isolated backend uses the same ordered claims and failure selection.
At widths above one it creates a fresh mapping and children every time.
A pipe gate opens only on complete startup. Every child is reaped and
the mapping released before the destination can change. An isolation
request never falls back to the persistent pool.

Both process backends need a single-threaded standalone program and
ordinary child reaping. All direct backends link without a C frontend,
pthreads or a C worker object. They reject maps in compiler hosts, external adapters, network
profiles and exported libraries. This avoids forking a process with
unknown threads or outstanding platform resources. The worker pool
inherits process and descriptor limits. It requires Linux support for
`mmap`, `munmap`, `fork`, `socketpair`, `read`, `sendto`, `shutdown`,
`close`, `wait4` and `exit`. There is no timeout for a stopped worker.

The live interpreter runs both map operations serially. The
[native live engine](seed-live-native.md#ordered-map-calls) defaults to
serial execution and supports explicit `--pool` or `--threads` calls.
Named servers require the matching launch grant. A map completes
before its caller returns or suspends. The active task pins its generation
until completion, and a failed reload leaves the old worker and caller
available. Tests cover cancellation before a later trap, an invalid edit
to a worker proof, heap-backed views and a call while a task is suspended.
Native edits can reuse an unchanged caller or worker. A static native
program uses one immutable generation for all workers until shutdown.

### Checked scheduling policy

The direct compiler embeds checked functions from
[the C100 packer](../tools/pack-ir.c100) in map programs. The scheduler
uses a separate call depth in the owner and in each worker. The typed
job adapter passes the original caller depth unchanged.

| C100 function | Generated name | Responsibility |
| --- | --- | --- |
| `teamWidth` | `@queue0` | Validate lengths and the worker cap, then choose empty, serial or parallel execution. |
| `growTeam` | `@queue1` | Start missing workers and require each readiness handshake. |
| `dispatchTeam` | `@queue2` | Activate the selected workers, then collect every acknowledgment. |
| `firstFailure` | `@queue3` | Select the record for the earliest unsuccessful input, including a cancellation racing a trap. |
| `stopTeam` | `@queue4` | Visit every recorded worker, even after an earlier cleanup error. |
| `reapChild` | `@reaps17` | Wait for one owned PID and require a matching clean exit. |
| `isolatedTeam` | `@gates18` | Launch an isolated batch, publish the start decision and join the started children in order. |
| `stopChild` | `@stops19` | Shut down one pool endpoint, close it and join its worker even on error. |
| `runClaims` | `@works20` | Claim a shared ticket and visit its range in order until failure or exhaustion. |
| `runSerial` | `@solos70` | Invoke each job in order and stop immediately on cancellation. |
| `routeBatchTrap` | `@traps79` | Stop claims and publish a worker failure, or drain the owner's pool and choose the public trap number. |
| `validBatchRanges` | `@works21` | Check nonempty addresses, alignment, exclusive end overflow and overlap. |
| `awaitStart` | `@doors22` | In an isolated child, close the writer, await EOF and check the start decision. |
| `isolatedBatch` | `@teams45` | Reserve shared storage, launch and join workers, stage successful words and release the mapping. |
| `resolveBatch` | `@apply46` | Publish successful batches, return the cancelled index or propagate a worker trap. |
| `exchangeWorker` | `@wires55` | Publish or verify the handshake flag and retry interrupted one-byte transfers on either endpoint. |
| `serveWorker` | `@loops56` | Acknowledge startup, normal returns and checked traps, then dispatch only authorized jobs. |
| `pooledBatch` | `@batch57` | Acquire or reuse shared storage, grow the team, prepare and dispatch work, and stage successful results. |
| `retirePool` | `@drain58` | Detach the pool, stop and join all recorded workers, then release the mapping. |
| `launchWorker` | `@forks59` | Manage the socket pair, register every launched PID and drop inherited owner endpoints before worker readiness. |
| `auditOutcomes` | `@audit60` | Validate every worker report and the final claim counter before ranking failures or staging output. |
| `checkClaims` | `@audit67` | Reconcile the stop bit, terminal claims and highest reported index. |
| `inspectBatch` | `@audit178` | Check unique range ownership, physical tickets and selected status before publication. |
| `finishBatch` | `@apply179` | Check the owner's private descriptor and copy ranges, resolve the batch and route errors to the correct span. |

Before dispatch, C100 computes the input and output sizes independently.
A byte view uses one byte per element. Other views need eight aligned
bytes per element. Both exclusive ends must fit before either addition.
Failure still traps at the map's source span before any output changes.

Each worker has a private stack-local description of its job and buffers.
At effective width one, `runSerial` starts at index zero and advances
only after a successful invocation. It never calls the claim callback.
The same invocation and cancellation operations record the current
index and publish a stop on failure. The serial stop word is private
to the caller, even while a pool is idle. Both loops check the 65,536
element bound and pass the original caller depth through the same
descriptor. The owner resolves the result before publishing any output.

Threads and processes use atomic fetch-add on their shared counter.
The result is a zero-extended 32-bit ticket. Exhaustion and a set stop
bit both prevent new work. A worker visits its own indices in ascending
order, stopping at its first cancellation or trap. Even after another
worker signals a stop, each earlier range can still report a lower
failure. Within a range every index skipped after a failure is greater
than that failure. The owner joins all workers before selecting a result.

Both process modes share width validation, failure selection and the
same C100 wait policy. Each wait starts with an invalid status word.
An interrupt retries the same PID. Another wait error or an unexpected
PID makes the join fail and allows one final attempt to reap the child,
also retrying interruptions. A successful retry preserves that failure.
A matching PID with a nonzero or missing status also fails the join.
Cleanup continues for later workers after any failed join.

For a persistent team, the owner publishes work with a release store
of 1. A worker publishes readiness or completion with a release store
of 2. Each sender then writes one byte. An interrupted operation retries
the transfer without repeating the store. Both sides require a single
byte and an acquire load matching the expected phase before proceeding.
A failed owner exchange prevents publication. A worker exits with status
2 on send failure or a mismatched activation. It stops with status 0
when the channel no longer supplies work. If the owner was awaiting a
reply, the resulting EOF still fails the batch. After a checked trap the
worker restarts the same loop on its clean stack, acknowledges the recorded
failure and waits for another activation.

The pool owns one 1,048,928-byte mapping. A negative mapping result
acquires nothing. A mapping at address zero cannot serve as the live
handle, so the owner unmaps its full length and reports `T0007`.
The owner installs a new mapping before starting any workers. If even
the first launch fails, the trap path can still retire that mapping.
A later batch reuses it, including when fewer workers are requested.
The owner inspects outcomes after the last acknowledgment and stages
results in private scratch only if every job succeeded.

A new socket pair belongs to the next unused slot. If `fork` fails,
the owner closes both endpoints. After a successful fork the owner
closes its copy of the child endpoint and records the PID and owner
endpoint before acting on a close or handshake failure. Cleanup can
therefore join even a child that never announced readiness.

The child closes the new owner endpoint, then the owner endpoints of
all previously launched workers in slot order. The table contains only
live owner endpoints. A descriptor number previously used by a child
may already identify one of the new endpoints. Descriptor zero is
valid. No close is retried. A failed close in the child causes exit 2
before binding a job record or announcing readiness. On success the
native adapter enters the worker on the clean process stack.

Retirement clears the handle and worker count before stopping the
recorded workers. A repeated shutdown sees an empty pool and succeeds.
The owner attempts to unmap once after all waits, including when a
worker could not be joined cleanly. A failed unmap also fails shutdown.

For isolation the parent records only successful launches in a private
array of 16 PID slots. The checked launch loop allows work only if the
whole team started and the parent closed its reader. The owner publishes
that decision before closing the pipe writer. If that close fails, the
single-threaded owner retries once with no intervening descriptor
allocation. The batch still fails before output publication.

For an isolated batch the parent reserves 264 bytes plus eight bytes per
input. A negative mapping result means failure. A mapping at address zero
must be released before reporting failure. The parent copies successful
words into private scratch before releasing the mapping. A failed launch,
join or release raises T0007 at the map call and prevents publication.

Fresh and pooled teams of threads or processes audit every quiescent
slot, including those that cannot win. Job indices must be below the input count.
A successful non-idle worker must have finished its last range. The worker that ran the highest
job retains its index in its slot. Each worker that neither trapped
nor cancelled makes one final claim after the queue empties or stops,
even if it ran no job.
The low 31 counter bits must equal the highest job index divided by
the range size (rounded down), plus one, plus the number of workers
reporting success. After validating this physical count the owner
checks the logical index count independently. It keeps the stop bit. This rejects a
full counter with no record of the final job before staging output.

The stop bit must agree with the presence of failed jobs. Two failures
cannot claim the same index, even when one cancelled and the other
trapped. Idle workers may share index zero with a real job. Each reported
range has one owner, including a failure at job zero.
For example, a five-job batch with three workers can finish with
counter eight and indices `[4,0,0]`. The same counter and `[4,4,0]`
would require two workers to have claimed job four. The owner checks
positive indices against a private array of 16 words, at most 120
comparisons. A second or later failure also requires a scan of earlier
failure records, including job zero.

Only `parallel_try_map` can report cancellation. Success and cancellation
carry zero span words. The checked owner accepts status zero only with
a clear stop bit. A stopped batch must return cancellation or a trap
number from 1 through 14. The adapter narrows the result to 32 bits
only after the checked owner has replaced any invalid status with
the reserved value 2,147,483,648.

On a failed guard the checked `routeBatchTrap` policy uses the presence
of a private record to identify a worker. It requests an atomic stop
before publishing the span and full tagged code with release ordering.
It returns 256 to the adapter, which exits an isolated worker or resets
the pooled worker's stack. The owner, including a serial caller with an
idle pool, drains the pool before reporting the low byte of the code.
The isolated owner has already joined its children. If cleanup fails,
`T0007` replaces the original trap while retaining its source span.

A trap's private status word stores the public number (1 through 14)
in the low byte. The upper 24 bits hold the defining file's start
offset in the compiler's 4 MiB source graph. The entry starts at zero.
The compiler attaches this offset at the guard, including when the
worker calls a helper in a different import. The record still occupies
16 bytes. The shared mappings and caller's depth budget are unchanged.

The owner looks up the exact offset among resolved modules and checks
a nonempty file-relative span against that file's byte length. Unknown
offsets fail. Graph separators and lock bytes never count toward a file's
length. Public diagnostics retain the original trap number and offsets.
This checks that the fields agree with the indicated file. It cannot
detect a forged but internally consistent record from corrupted code.

Only validated successes get the private rank 65,536. This prevents
a malformed failure index from matching the success sentinel. The
owner rejects an inconsistent report with T0007 at the map call
without staging any words. The worker queue assigns each index and
only runtime adapters record cancellation or a trap. Checked source
has no interface to supply a report.

Every nonempty batch ready for publication goes through `finishBatch`,
including serial execution. It validates the owner's private record
before calling `resolveBatch`.
The index must be strictly below the count even on success. For example,
an index of five in a five-job batch fails with `T0007` at the map call.
Success and cancellation require zero span words. Only `parallel_try_map`
may cancel. A selected worker trap must already carry a public number from
1 through 14 and a nonempty span inside the 4 MiB source ceiling. The
earlier shared-record audit checks the exact defining module.

The final copy reads aligned eight-byte scratch words. The destination
can use bytes or words. The owner reuses `validBatchRanges` to check
alignment, exclusive ends and disjointness for this second pair of
ranges. Only success reaches the copy adapter. Cancellation returns
its index and a worker trap keeps its code and span. Internal statuses
65537 and 65538 distinguish traps from invalid descriptors. They cannot
collide with a valid count. The native guard adapter receives the code
and span chosen in C100 and uses the existing teardown path.

Each isolated child drops its copy of the writer before reading. It
retries interrupted reads and closes its reader after any other result.
Only EOF followed by a successful close allows an acquire load of the
decision. A clean abort exits without work. A failed close, an unexpected
byte or another read error fails the child.

C100 functions call private typed operations supplied by the runtime.
The two parallel execution modes share a private stack-local job
description and adapters for mapping, inspection and staging. Isolated
children use their fork snapshots. Persistent workers read only their
current job fields and input from the shared mapping.
Direct LLVM still handles atomic operations, memory layout and transfers,
stack reset, individual system calls and typed job invocation.
### Range claims

For batches of at least 2,048 items, a direct module whose map workers
are all simple integer expressions can claim eight consecutive indices
with one atomic operation. This leaves at least 16 ranges per worker
at maximum width. The last range can be short. The compiler recognizes
a single return expression of at most 15 tokens using identifiers,
integer literals and the operators `+`, `-` and `*`. Other bodies,
contracts, optional results and mixed modules keep one job per claim.
Live maps always use one job per claim. The serial loop needs no shared
counter. No width, worker backend, loan or job guard changes.

The scheduler does not poll CPU limits. The
[opt-in policy](#opt-in-cpu-limits) can bound its request.

#### Regenerate the checked functions

Use the unoptimized LLVM text emitted by the trusted stream compiler.
After [building the packer](direct-dist.md#edit-llvm-templates), keep
its `build/pack.ll` and `build/pack` together. From the project root run

```sh
set -eu
{ printf 'PKE1'; cat compiler/seed.c100; printf '\000'; cat build/pack.ll; printf '\000END1'; } |
    build/pack --archive >build/refreshed.c100
{ printf 'PKC1'; cat build/refreshed.c100; printf '\000'; cat build/pack.ll; printf '\000END1'; } |
    build/pack --archive
build/pack --check <build/refreshed.c100
```

Review the diff before replacing `compiler/seed.c100`. The packer's
`--archive` mode accepts up to 8 MiB for the complete frame. The seed
retains its 4 MiB limit and ends with a newline. The LLVM module must end
with the compiler entry terminator. The prefix selects regeneration
(`PKE1`) or silent verification (`PKC1`). Verification exits 1 for stale
text. Invalid framing exits 2. Packaging requires a successful silent
verification. The compiler rejects `--archive` and `--bundle`. For smaller pairs
`--modules` and `--check-modules` still accept an unframed seed, NUL and
module within 4 MiB.

The packer records validated function boundaries within a single
request. Out-of-order markers still trigger a fresh render of the
requested group with its cumulative output limit. The [packer
benchmark](../bench/pack.md) compares both input formats.

The two-input mode requires exactly one marker per runtime component. It replaces
`//+pool` with the first five scalar functions from the packer's module,
`//+task` with the next two [mapping functions](seed-async.md#stack-allocation-and-rollback),
`//+view` with the eighth function for [scratch accounting](seed-imports.md)
and `//+fifo` with four [task scheduler functions](seed-async.md#checked-fifo-scheduler).
Task programs also include `//+fibr` for frame setup and retirement
and `//+jump` for virtual clock advancement and poll results.
The `//+read`, `//+file` and `//+sock` blocks contain the two reader
functions and one acquisition function per [input type](seed-async.md#checked-descriptor-input).
The `//+rarg` block checks file arguments for both async readers and
plaintext loopback programs. The packer checks three scalars and five
callbacks. Only plaintext loopback programs include `//+rkey` to consume
the grant, with one descriptor and two callbacks.
Descriptor tasks also include `//+emit` for checked result publication.
The `//+name` block validates the TCP descriptor argument. The `//+pins`
and `//+addr` blocks parse an optional [peer pin](tcp.md#pin-the-peer-of-an-inherited-stream)
and check it against the private duplicate. File and TCP tasks use
`//+drop` to retire their owned descriptor once.
The `//+heap` block contains [`mapCells`](seed-native.md#owned-values-and-loans)
for owner and imported-view storage. Only programs with heap owners
include `//+bank` for checked slot acquisition, release and fallback
mapping. Arena-only programs need neither block.
The `//+reap`, `//+gate` and `//+stop` blocks provide the shared wait
policy, isolated startup and joins, and pool endpoint teardown.
Persistent pools also include `//+wire` for both directions of each
handshake and `//+loop` for the worker dispatch loop. The packer checks
the scalar inputs and callback slots of both functions.
The `//+work` block provides the shared claim loop and range checks.
The `//+solo` block provides the serial loop. The packer checks both
scalar arguments and the invocation and cancellation callback slots. The
`//+door` block handles startup in the isolated child.
The `//+slot` and `//+wait` blocks implement the
[loopback resource table and waits](seed-platform.md#ownership-and-waiting).
The `//+live`, `//+mark` and `//+span` blocks implement the
[native live heap](seed-live-native.md#heap-ownership).
The resident `//+proj` block checks projected heap accesses before each
copy. The packer checks three scalar inputs and one extent callback.
The `//+word` block compares NUL-terminated launcher arguments against
compiler service names and plaintext or TLS grant flags. The packer
checks two string handles and a byte reader. The match ends at the
first differing byte or shared terminator, subject to Linux x86-64's
131,072-byte argument limit including the terminator.
The compiler-only `//+hexs` and `//+opts` blocks decode scripted bytes
and select [async compiler options](seed-async.md#direct-llvm-tasks).
The packer checks the decoder's text handle and two callbacks, then
the option parser's count, argument vector and three callbacks.
The compiler-only `//+save` block stages argument vectors for
[scalar evaluation](direct-dist.md#evaluate-a-function), editor requests
and other services. Its four callbacks retrieve one argument, read
one byte, stage one byte and publish the final size. The C100 policy
counts each terminating NUL against the shared 32,768-byte budget.
The compiler-only `//+sess` block manages the
[private live task channel](direct-dist.md#resume-a-task-from-another-client).
Its three scalar parameters are the action, endpoint and message address.
Seven callbacks launch the worker, fetch the new endpoint, probe, send,
receive, read the word and reap. The adapter test exercises a real
socket pair and child, including interrupted receives and waits, failed
setup and invalid packet lengths.
The compiler-only `//+life` block starts and collects the same worker.
Each policy takes two scalars. Launch takes eight callbacks for the
socket pair, process identity, fork, death signal, parent identity,
close, registration and abort. Collection takes three callbacks for
registration, close and wait. The adapter tests trace both sides of
the fork and inject a failed death signal setup or changed parent.
The compiler-only `//+chan` block handles public client packets. Both
policies take three scalars. The server uses six callbacks to poll,
accept, check the user, receive, publish and close. The client uses
four to send, poll, receive and publish. The tests distinguish a full
32,768-byte packet from an oversized packet in both directions.
The compiler-only `//+cred` block opens named session endpoints and
checks peer credentials. Both policies take two scalars. The peer check
uses one callback for the kernel request. Opening uses ten callbacks
to build the address, create and attach the socket, check the peer,
close on failure and publish on success. Tests cover missing credentials,
malformed lengths, different user IDs and descriptor cleanup.
The compiler-only `//+swap` block controls [live candidate
publication](direct-dist.md#running-the-raw-file-session). It takes
a mode, the previous image and ten callbacks to create, resize, fork,
map, prepare, abort, wait, publish, unmap and close. Tests exercise real
shared and private mappings, rejected edits, interrupted waits and
cleanup after failed replacements.
The compiler-only `//+load` block selects source, lock and proof
snapshots for that private candidate. It takes five scalars for mapping
readiness, interface, role and the two proof flags. Nine callbacks
open, duplicate and close an entry, read its descriptor or a path,
probe the pin, publish the length, stage the selector and read evidence.
The compiler-only `//+serv` block selects [named server
options](direct-dist.md#share-a-running-session). Its four scalar inputs
are the stack address, argument count, watch flag and file flag. Ten
callbacks validate a supplied proof request, capture a derivation
selector, match an option, read a word or byte, pin the compiler and
linker, stage the session name, allocate the project watch table and
publish the selected role and task.
The compiler-only `//+leaf` and `//+wopt` blocks check [file and project
watch arguments](direct-dist.md#watch-a-file-in-the-interpreter).
The basename policy takes a text address and a byte reader. The action
policy takes four scalars and seven callbacks to match a proof flag,
validate supplied evidence arguments, stage the action, allocate watch
storage, fetch words and bytes, and capture a derivation selector. The option
policy takes five scalars for the stack, argument count and three mode
flags. Its twelve callbacks include both policies, word and byte reads,
option matching, two tool pins, proof, action and storage callbacks,
capture of the derivation selector and publication of the selected
names. A foreground watcher snapshots its metadata selector using
the checked argument copier and a separate 32 KiB buffer. Only a
completed copy is readable. Reporting a failed proof leaves the
original action bytes intact across polls.
The compiler-only `//+prob` block controls watch table queries.
Five scalars identify the table, row, field, source directory and
editor mode. Eleven callbacks read and clear the count, wait, read
the saved status, open, inspect and close a descriptor, read saved
and current fields, abort on invalid queries and allocate the table.
Operation `-5` lets a manual graph worker initialize a missing table
only for a standard project or file grant. It cannot overwrite an
inherited table. Tests inject
interrupted and failed waits, failed opens and failed stat calls.
The compiler-only `//+rows` block stages the matching watch records.
Four scalars provide the table, directory, name and open result. Six
callbacks read the count, stage metadata, read and store path bytes,
publish the count and abort. A missing terminator or full table cannot
advance the visible count.
The compiler-only `//+entr` block checks [editor project
entries](seed-editor.md#editing-a-project-entry). Its first function takes
a directory, a file name and five callbacks to open, record, inspect,
read the mode and close. The second takes the pin flag, two names and
four callbacks to initialize tracking, open validated files, close a
rejected set and publish the complete descriptor set.
The compiler-only `//+perm` block selects editor and MCP project
grants from a stack address, argument count and service flag. Five
callbacks match an option, stage arguments, read a path, pin the
optional directory and publish the selected mode and paths.
The compiler-only `//+dirs` block compares the device and inode of a
pinned directory and a fresh descriptor for its path. It takes the
path, original descriptor and callbacks to reopen, inspect and close.
The `//+info` block takes twelve scalars describing the requested
operation and server state. Four callbacks revalidate a directory,
open a checked file, close a pin and read the entry. Only an editor
or MCP parent with a selected entry may revalidate or load it.
The compiler-only `//+edit` block launches editor and MCP checks.
Five scalars describe the action, byte offset, request length, evidence
length and entry kind. Ten callbacks create and write anonymous files,
fork, redirect standard descriptors, mark other descriptors close-on-exec,
invoke the selected checker, stop a child, collect a result, publish a
length and close a file. The `//+resp` block takes the action, entry kind,
child PID and output descriptor. Its three callbacks wait, read and
publish. It retries interrupted waits, requires the requested PID and
rejects responses that fill the selected buffer. A snapshot uses
separate scratch storage and preserves the previous evidence length.
The compiler-only `//+efds` block takes eight scalars for the service,
checker, action, evidence length, entry kind and three directory grants.
Five callbacks set an alarm, duplicate the executable above descriptor
6, remap a descriptor, create a private file and stage proof bytes.
A project child arms a 20-second alarm before remapping the root,
optional installation and lock directories onto descriptors 3, 4 and 5.
Replay accepts 1 through 8,192 bytes and duplicates the staged file
onto descriptor 6 only after a complete write. Any failure stops the
child before exec. Plain stdio checks keep the original checker.
The compiler-only `//+mcpq` block validates each MCP child request.
Four scalars describe the argument stack, argument count, file scope
and lock flag. Eight callbacks match an option, read a word and byte,
prepare an entry, redirect its descriptor, stage a proof name, read
replay evidence and publish the selection. File scope allows inventory,
coverage and bindings. Entry scope also supports checking, symbols,
certificate issuance and replay. Only entry bindings accept an optional
`--async` task name. Replay requires 1 through 8,192 bytes from descriptor
6 before the child accepts the request.
The compiler-only `//+argv` block selects the checker command from the
service, entry kind, executable descriptor, action and evidence length.
Two callbacks prepare descriptors and invoke the checker. C100 chooses
up to three arguments from a fixed table. Slot zero ends the arguments.
Only certification and replay can select the bounded proof name, which
the child terminates after at most 127 bytes. Requests cannot provide
a program path, environment or arbitrary command-line flags.
The compiler-only `//+msrc` block accepts the project directory and
relative path. Four callbacks open a confined file, inspect its mode
and size, read bytes and close the descriptor. C100 checks for a
regular file of at most 4 MiB. The read has one extra byte of capacity
to detect growth. Its result must equal the observed size and the close
must succeed before the snapshot length becomes available.
The compiler-only `//+eopn` block takes the checker path and callbacks
to open, inspect and close its descriptor. Only a regular executable
file qualifies. The `//+estr` block takes the argument stack, count,
editor flag and library flag. Seven callbacks read an installation
frame, fetch an argument, pin the checker, pin a directory, grant
an entry, close a descriptor and publish the service. Startup consumes
and closes the library frame on descriptor 9 before pinning any paths.
A failed selection releases staged descriptors in reverse order.
The compiler-only `//+esel` block selects project editor child modes.
It takes the argument stack and count, with callbacks to match an option,
prepare entry descriptors, start an independent graph observation and
publish a complete selection. An unrecognized operation continues to the
next handler. A malformed editor request stops before reading input.
The compiler-only `//+prfs` block stages proof requests. Three scalars
describe the argument stack, count and editor scope. Four callbacks
match an option, read a bounded artifact, stage the function name and
publish the interface, reader and artifact length. Stream replay uses
the evidence after the source separator. Editor and project replay read
descriptor 6. An invalid artifact still reaches the proof checker and
receives the usual proof diagnostic.
The compiler-only `//+edir` block takes the interface, action, offset
and value with no callbacks. It checks editor and MCP operation
permissions and byte access to the 64 MiB product buffer before the
adapter dispatches a request. Rejected requests exit with status 2.
For single-file and project live workers the same policy selects
[range copies](direct-dist.md) for actions 43 through 47. The compiler-only
`//+cols` block takes the operation, encoded first row, last row and
prior-image presence bit. It checks the full source and destination
ranges before any copy. The low 19 bits give the 1-based first row and
the high 13 bits give the signed shift. Only restores can shift, only
an initial save can run without a prior image, and instruction rows
occupy half a column. The adapter protects the active image, checks
the saved lexical upper bound and performs the bulk transfer.
Other compiler and live actions continue through their own handlers.
In particular, proof replay still reads evidence through action 21,
which is a byte store only for the editor and MCP servers.

The compiler-only `//+eofs` block distinguishes raw input from module
and directory boundaries. It receives the reader mode, published length,
32-bit offset, byte and directory marker. Raw and framed inputs keep
NUL bytes. Concatenated modules use NUL to end a file. Directory
imports end only at a recorded boundary, so the lexer still diagnoses
an embedded NUL. Only project readers answer the reserved `-2` length
query. The adapter checks the physical input cap and current length
before loading a byte. Unmarked nonzero bytes pass through directly.

The compiler-only `//+pgrt` block runs `poolPrefix` (`@pgrnt180`)
before normal startup. It accepts `--allow-pool` or `--allow-threads` only for
named file and project servers, including watched and locked modes,
with an optional intervening `--extend`. A granted server must select
a native backend before binding its socket. Each client still has to
request the matching `--pool` or `--threads` for the individual call or step.

For plaintext applications the optional `//+dest` block runs `grantPeer`
(`@peert181`) to validate one launcher-supplied numeric endpoint.
[`linux_peer`](seed-platform.md#one-outbound-tcp-peer) and
[`linux_udp_peer`](seed-platform.md#one-connected-udp-peer) use
`connectPeer` (`@peert182`) to dial it. The worker checks connection
status, peer identity and the caller’s budget before publishing a key.
The UDP mode adds `//+udpp` for `udpKind` (`@udpio193`) and
`udpTransfer` (`@udpio194`). These select a datagram socket, reject
mixed keys and check the returned sender address and length.

[`linux_incoming`](seed-platform.md#one-inbound-tcp-connection) instead
uses the `//+recv` policies. `incomingAddress` (`@incom185`) checks the
bound and accepted local addresses. `incomingWindow` (`@incom186`)
checks time and cancellation. `incomingStream` (`@incom187`) closes
the listener before publishing the single accepted stream.
The [bounded listener](seed-platform.md#bounded-plaintext-tcp-listener)
reuses these checks with a private socket. Its `//+srve` block adds
`serverGrant` (`@quota197`) for the grant and count, `serverSocket`
(`@quota198`) to bind once and release the listener, and `serverNext`
(`@quota199`) to consume an admission under the original deadline and
timer. A failed admission revokes the remaining grant.

[`linux_query`](seed-platform.md#one-explicit-dns-query) adds `//+dnsq`
to `//+dest`. The `@dnsup188` through `@dnsup192` policies construct a
private question, enforce the deadline and cancellation, verify the
source and reply, exchange a single datagram pair and close the socket
before publishing any bytes.

The [outbound TLS client](seed-tls.md#outbound-tls-client) also uses
`//+dest` and adds `//+vnam` for `tlsPeerName` (`@clien183`) and
`tlsPeerTrust` (`@clien184`). They check the identity and require
TLS 1.3 and explicit trust before the application runs.
The [offline CRL client](seed-tls.md#offline-revocation-checks) adds
`//+crls` for `tlsPeerRevocation` (`@revok208`). Before dialing it
requires peer verification, CRL checks at every chain depth and
provider time checks.
The [mutual TLS client](seed-tls.md#mutual-tls-client) adds `//+mtld`
for `tlsDialCredentials` (`@creds202`). It checks explicit paths and
requires client verification mode before loading and matching a client
chain and key.

The [inbound TLS server](seed-tls.md#inbound-tls-listener) reuses
`//+dest` and `//+recv` with server session installation. It adds
`//+stls` for `tlsListenerGrant` (`@servr195`) and `tlsListenerContext`
(`@servr196`). Before bind, they check the grant, require TLS 1.3
and a matching server identity, and disable caching and tickets.
The [mutual TLS listener](seed-tls.md#mutual-tls-listener) adds
`//+mtls` for `tlsClientAuth` (`@authz201`). It requires explicit client
roots and mandatory certificate verification on the server context.
The [named client grant](seed-tls.md#named-client-authorization) reuses
`//+vnam` for DNS syntax and adds `//+cnam` for `tlsClientName`
(`@allow205`). It configures exact SAN verification before bind.
The provider checks the certificate during the handshake.
The [bounded TLS listener](seed-tls.md#bounded-tls-listener) also
uses `//+srve` to check the count and retain one private socket between
sessions. Each admitted stream enters the TLS installer before publication.
The [bounded mutual TLS listener](seed-tls.md#bounded-mutual-tls-listener)
uses the same `//+srve` block with `//+mtls`, `//+vnam` and `//+cnam`
to require the authorized DNS SAN on every admission.

The compiler-only `//+pref` block validates `--extend` and
`--test-case` against the startup argument count and a fixed flag
table. It selects the live extension, test fixture, or native test
output path before the adapter mutates argv or arms any test limits.
Each selected path removes exactly one argument. The remaining
command and its arguments still pass their normal checks.

The compiler-only `//+duet` block checks live native requests, guarded
VM project sessions and edit benchmarks. It selects the reader, service
profile, certificate arguments and native tool indices. A project pair
uses a locked graph. A rooted pair instead supplies a validated leaf for
the entry grant on descriptor 6 and retains the graph lock. Live
sessions accept proof derivation on both backends. Benchmark pairs
accept it only for non-rooted projects. Both native tool pins
must succeed before publishing a leaf grant or benchmark state.

The compiler-only `//+sopt` block recognizes 74 single options. It
maps 72 to a reader, service, compiler privilege and printing mode.
The other two start direct project sessions with or without a lock.
Unknown keys leave every field untouched and exit with status 2.
Only `--compiler` grants host stubs. `--test-interpret` arms fixture
limits before reading input. `--version` returns without an input read.

The compiler-only `//+mopt` block recognizes watch and manual file
requests, eval, reports and C API filters before passing unrelated
commands to the remaining services. It bounds startup argc at 76 for
watch commands, 69 for eval and 67 otherwise. The project task form
stages its exact five-word suffix, then restores the project reader.
Other reports and calls keep the checked argument copier’s 32 KiB
limit including terminating NULs.

The compiler-only `//+srvc` block selects LSP, MCP and checker sessions
before ordinary compiler requests. A denied checker or proof request
cannot fall through to another command. Its second function distinguishes
manual file reload, named file sessions and project servers, including
watch and lock selection. The manual file path checks a terminal
derivation selector for a nonempty name before capturing the argument.
Rooted named files pass their entry and
optional pin through the manual file-watch basename checks before
staging a session name, tools or certificate. Only project servers can
select an async task at startup. Client arguments must be staged before
the client role becomes visible.

The compiler-only `//+sget` block reads up to 4 MiB, or 8 MiB for the
archive, documentation, graph formatter, proof scan and entry proof
channels. Only the distribution tools use the 12 MiB `--bundle` channel.
A final one-byte read distinguishes exact EOF from overflow.
Short reads continue. Syscall errors, including EINTR, still terminate
the request with status 2. No partial length is published.

After `//+pgrt`, `//+main` applies at most one validated prefix, then calls
the selector with the committed argument count and stack address. A
ready service skips stdin entirely. An input service publishes its
length only after the reader accepts a complete frame.

After prefix handling, `//+boot` owns standalone service selection.
A single flag can arm the fixture or select a reader directly. Longer
requests try multi-option, editor, paired file, session, proof and task
selectors in order. Only an unmatched request advances to the next
selector. C100 selects the path slot (skipping a named file session's
name), file or project reader, and service number. It requests an
8,192-byte shared anonymous mailbox for live operation and publishes
these fields only after successful allocation. The host binds callbacks,
shifts the stack by one word when requested and stores the fields.

The compiler-only `//+targ` block implements `io_async` task and printing
queries. It preserves the negative input-source tags, bounds byte
indices to the 32 KiB script buffer and compares a nonempty source
span with the entire NUL-terminated task name. An early terminator
stops the scan. The adapter supplies the current pointers and counts
and retains the platform floating-point environment probe.

The compiler-only `//+imgs` block owns native live generation changes.
It reserves a trial executable and object as a pair, rejecting a second
reservation or any alias with the active pair. On commit it replaces
both descriptors. On failure or an unchanged image it keeps both prior
descriptors and closes the trial pair. Close errors never trigger a
retry. The adapter supplies the four slots, temporary file creation and
close primitives, and one callback to publish the complete state.

The compiler-only `//+pbuf` block reads project lock bytes and appends
imported source. It validates each cursor and each 4 KiB refill before
publishing the next lock position. The 4 MiB graph budget includes a
separator for every append. Only exact EOF publishes the separator,
graph length and any live snapshot header. Interrupted reads still
fail with `-301`. The adapter provides the read and byte callbacks
and writes the approved cursor or graph metadata. The compiler selects
lock generation or directory comparison once per source span. It still
checks each byte in order and stops on the first mismatch.

The compiler-only `//+path` block selects the private lock descriptor
for live checks, restricts metadata to identity words outside the
checker and chooses the editor or ordinary directory flags. It stages
at most 4,095 filename bytes and one terminator. Embedded zero and
out-of-byte cells fail before the open. Both successful and failed
opens are reported to the watcher. The platform adapter retains the
directory-mode gate, raw word and byte access, and the syscalls.

The compiler-only `//+exec` block launches the pinned native compiler,
linker and live images. The child redirects input and output, marks all
descriptors above 2 close-on-exec and grants the prior object on 3 only
for a relocatable merge. Setup errors and a returned `execveat` both
exit the child with status 99. The parent retries an interrupted wait
for its own child and accepts only a matching PID and a clean exit.
The host supplies the fixed argument vectors, pinned descriptors and
the syscall adapters.

The compiler-only `//+tool` block pins the absolute tool arguments
and selects native build operations. Tools use the same checked
executable-mode and rejected-descriptor cleanup policy as the editor.
The native opener retains `O_PATH | O_CLOEXEC` and follows symlinks.
The editor retains its separate `O_NOFOLLOW` flag. Only successful
pins are published. The checked build policy accepts exact writes of
1 byte through 64 MiB, disjoint compiler and linker descriptors above
2, successful seals and a successful probe exchange. Only probe word
indices 0 through 3 reach the raw load. The host provides argument
vectors, file operations and the staged descriptor slots.

The compiler-only `//+tick` block owns benchmark and finite enumeration
timing. Each worker has its own start stamp. A benchmark swaps its input
paths before sampling the monotonic clock. Only the benchmark role can
report elapsed microseconds, read peak RSS or restore the proof selector.
Roles 1, 3 and 4 can query the entry scope. Failed clock or RSS calls
stop the benchmark before publication. Enumeration samples process CPU
time in milliseconds plus one. A failed read returns zero and a backward
or out-of-range delta returns −1, so none can complete a finite proof.
The host reads `clock_gettime` and `getrusage`, swaps the two paths,
stores a timestamp and provides the existing selector callback.

The compiler-only `//+rept` block selects a watched source or evidence
path for a no-follow metadata probe and bounds reads to the 36 signed
words in that result. A separate operation replays the last watch
report, saves the current report or saves it and clears the outgoing
buffer. A report of 32,768 bytes or more stops the session. The host
provides the syscall, raw word and byte operations and a single callback
to publish the lengths after the complete copy.

The compiler-only `//+pull` block refills command input for live
workers and editors. The host consumes buffered bytes directly after
checking the cursor and buffer capacity. At the exact end, C100
requests up to 4,088 bytes, retries `EINTR` and resets both words on
EOF or a read failure. Each live scheduler shares its window with
its parent. Editor input uses a private window. The second policy
checks the byte value and destination index before staging the byte
and publishing the new command length.

The compiler-only `//+cert` block controls proof selector access.
Roles 0, 1 and 3 may stage a configured selector over the command
packet. Foreground watches save a separate copy so later polls keep
their original action. Snapshot reads are bounded by both the
published length and the 32 KiB slot. Evidence reads report the
signed length or read error and expose at most the first 8,192 bytes.
The extra byte can detect oversize evidence. A failed read exposes
no bytes from a previous buffer.

The compiler-only `//+memo` block restricts project snapshots to a
private candidate. C100 checks the project mode, excludes the initial
and active tables, and bounds the 2,048 metadata words, 1,534 saved
pages and 11,776 working pages. A restore marks its destination as
dirty. A text comparison requires the same source length and a cursor
within both sources. The host provides word access, a dirty-page scan,
single-page comparison and transfer, and a bounded first-difference
scan. All offsets are checked before use.

Before executing the selected service, `//+caps` computes the scratch
bank count once. VM, live graph, navigation, inventory and certain
report services get 23 banks. Other interfaces, including unrecognized
numbers, keep 13. The storage adapter still checks both the selected
bank limit and the 524,288-cell limit on every read and write.

The live compiler routes native requests through `//+nctl`. A pinned
compiler descriptor enables capability queries, reserve and commit or
discard, invocation and the eight build operations. Unknown operations
return zero without callbacks. Invocation checks the active descriptor
and an 8,192-byte mailbox address before passing the request at word
808 to the checked packet exchange. The host binds the descriptor slots
and raw pointers.

Standalone compiler errors use `//+derr` for usage, runtime trap and
source reporting. JSON and named proof queries suppress a duplicate
source line, while usage and traps still report. `//+dmsg` accepts
details only for the supported source codes. It copies up to 128 bytes
from bank zero into a checked private slice, preserving the low byte of
each word. The packer validates the eight guard branches before turning
those failures into zero-length notes. A failed detail handler cannot
recursively trigger reporting or hide the original diagnostic.

Test fixtures share `//+test` across native and interpreted execution.
It resets and unblocks SIGALRM and SIGXFSZ, caps both file size limits
at the lesser of the inherited soft limit and 1 MiB, and arms a
15-second wall-clock alarm. Any failed setup step stops the process
before the fixture can run. The host implements signal, limit and
alarm operations and provides the private limit buffer.

Compiler product integers use `//+nums` to format signed 32-bit
values. The host supplies a mutable slice over the 64 MiB product
and publishes the returned end offset. A number requires 11 bytes
of remaining space even for zero. Decimal digits fill only the
appended field. Scalar result printing is independent.

The live `//+prev` policy computes word offsets for the 23 previous
generation banks and byte offsets for the 4 MiB source. It requires
a previous generation for both. Mailbox reads and writes retain the
separate 1,024-word bound and require only the current mailbox. The
host still checks mailbox presence before dispatch, rejects a negative
offset and preserves volatile access to the shared words.

Policy function names use a five-byte prefix and an unpadded decimal
ordinal. The formatter handles 0 through 999. Each group and function
signature still requires an explicit entry in the packer. The output
bank reserves room for the prefix, three digits and the opening
parenthesis before writing a name.

The compiler-only `//+snap` block implements [bounded snapshot
reads](direct-dist.md#reading-compiler-snapshots). The packer validates
four scalar arguments and the kind, read and close callbacks.
The compiler-only `//+xchg` block handles [native live packets](seed-live-native.md#tool-and-process-boundary).
Its signature requires three scalar arguments and five callbacks for file
creation, writing, execution, reading and cleanup.
The `//+auth` block authorizes the launch and configures TLS contexts.
The packer checks for two scalar arguments and three callbacks in the
grant function, then five scalars and six callbacks in the configuration
function. The `//+init`, `//+prep` and `//+done` blocks implement
[TLS setup, request and completion checks](seed-tls.md#checked-operation-state).
The setup signature requires a descriptor, a role and six callbacks.
The `//+step` block checks stream access and sequences one request.
Its signature requires four scalar arguments, four slot accessors,
a request check, a length store, an error queue reset and a dispatcher.
The `//+pump` block dispatches one TLS step. The packer checks the four
scalar arguments, four operation callbacks, error and verification
callbacks, and the completion and publication callbacks.
The `//+wipe` block governs session teardown and provider retirement.
The packer checks two scalar arguments and three callbacks for a
session, then three scalar arguments and four callbacks for the provider.
The `//+join` and `//+take` blocks handle [task joins and result
consumption](seed-async.md#checked-fifo-scheduler).
The `//+args` and `//+copy` blocks check [borrowed ranges in C exports](seed-exports.md#checked-export-ranges)
and control staging, publication and cleanup.
The `//+turn` block handles [task activation and completion](seed-async.md#checked-fifo-scheduler).
The `//+root` block checks task reservations and owns the async root
through dispatch, final queue checks and result consumption.
The `//+park` block checks suspension and resumption for waits and pauses.
Only scripted input uses `//+byte`. The packer checks the parameter
types and callback counts of all seven functions in those four blocks.
The `//+port` block controls [TCP and UDP endpoint setup](seed-platform.md#ownership-and-waiting).
The packer checks its three scalar arguments and five callbacks.
Both loopback profiles use `//+open` to select the socket type and
enforce IPv6 isolation. Only plaintext uses `//+shut` to authorize
a TCP half-close. Their checked signatures require two scalar
arguments and three callbacks for creation, and one scalar argument
and two callbacks for shutdown.
The `//+prnt` block formats [printed entry results](seed-native.md).
It takes the raw value, a signedness selector and a line writer.
The `//+time` block controls [cancellation timer setup](seed-platform.md#ownership-and-waiting)
with a signed delay and four callbacks.
The `//+msec` block validates and converts the monotonic network clock.
The packer checks its single clock callback.
Both network profiles include `//+bind` to select exact loopback addresses.
The packer checks two scalar inputs and one socket setup callback.
Both network profiles include `//+peer` for
[TCP acceptance](seed-platform.md#ownership-and-waiting), with two
scalar inputs and five callbacks. The shared `//+dial` block controls
[TCP connection setup and completion](seed-platform.md#ownership-and-waiting).
Those two functions each take two scalar inputs and four callbacks. A
third function checks the endpoint identity for TCP and UDP. It takes
two scalar inputs and one callback for reading address fields.
Both profiles include `//+pair` to [match TCP peers](seed-platform.md#matching-the-accepted-stream).
The packer verifies three scalar inputs plus callbacks to resolve a key,
read local and remote addresses and validate endpoint identity.
Plaintext programs also include
`//+data` for [stream and file transfers](seed-platform.md#operation-results),
with four scalar inputs and three callbacks.
The plaintext loopback profile adds `//+pack` for
[UDP transfers](seed-platform.md#datagram-boundaries). The packer checks
its seven scalar arguments and five callbacks.
The `//+core` block provides `transformBudget` for both ABI 2 entries on
x86-64 and AArch64. It validates all four integer ranges and charges
staged input and output against the caller's scratch capacity. The
packer requires seven scalar inputs and checks all fourteen guard
branches using the same rules as for exports. Each failure returns zero
budget so the entry rejects with status 7 before accessing caller memory.
The native wrapper still copies the validated bytes and publishes the
output and result only after a successful call.
The `//+isol` block supplies isolated batch setup. All modes share
the [publication policy](#checked-scheduling-policy) in `//+seal`
and `//+send`. The packer checks eleven scalar arguments and four
callbacks for `//+seal`. Persistent pools use
`//+team` to acquire or reuse shared storage, `//+fork` for worker
launch and `//+halt` for teardown. In all four parallel modes, the
`//+owns` block takes seven scalar arguments and seven callbacks.
It calls `//+jobs` to reconcile the claim counter with the slots,
checks for duplicate positive indices, then calls `//+scan` to
validate individual reports and select the winner. The `//+fail`
block routes failures. The packer checks its four scalar arguments,
three callbacks and exact depth and remainder guard sequences.
It translates the two failure exits to `ret i64 7` so the handler cannot call `@guard`
recursively. Thread ticket and report lookup also run inside this
handler. The packer checks each four-scalar signature and the exact
sequence of depth, division and overflow guards. It checks eleven
guards for `//+seek` and fifteen for `//+lane`. Each failure exit
returns zero, the same result as a lookup outside the arena. The
condition checks and branch targets remain intact.
Only programs using the corresponding runtime receive each block.
The packer renames definitions to avoid collisions with application symbols.
Ordinary program policies retain byte-identical bodies, including contracts,
overflow checks and stack restoration.

A C library must return failure to its caller. For `//+args` and `//+copy`
the packer adds the 8,192-byte stack warning and adapts guard failure
blocks to return a status. It requires the scalar signatures, the expected
trap numbers in order, the conditional branches and matching block labels,
bounded source spans and the exact `unreachable` terminators. For `//+copy`
it also checks the sequence of callback forms and requires both guards
before the first callback. Unexpected forms fail regeneration. All condition computations and branch targets
remain unchanged. This transformation assumes the trusted compiler's
unoptimized output. It cannot verify arbitrary LLVM.

The ordinary one-input `--check` verifies each template's packed bytes.
The two-input verification additionally checks all embedded runtime
functions against a fresh compilation. Run the native tests after
editing those functions or changing scalar code generation. They
recompile the source, compare the generated bodies directly, and run
the same C100 functions with test callbacks under stage zero, the
standalone VM and the native backend. The failure cases check the
record-length precondition and that cleanup continues after an error.

The [direct tests](../tools/test_seed_parallel_native.py) compare the
serial oracle, three self-hosted stages and the stream compiler. They
exercise process and thread policies at O0 and O2, force the later failure first,
watch the destination before a trap, repeat 3,072 calls at changing
widths and check descriptor and PID counts. Host-side `strace` injection
checks the wait order and retry count for interrupted waits, unexpected
return values and wait errors. It also covers resource failures, partial
launches, child read failures and teardown. Test-only instrumentation
overwrites quiescent worker records in both modes, verifies that no
staging or destination writes occurred, and checks the three PID joins
and single unmap on each rejection. An imported guard beyond the end
of the entry file must retain its exact trap span with or without pins.
A depth-511 worker calls a second imported module whose entry exhausts
the stack budget. Changing its report to name a shorter file or an
unknown offset must produce T0007 at the map call with no output.
Thread tests observe three different kernel TIDs in the caller's process
and hold them at a common barrier. They force partial launches, interrupted
and failed futex waits, missing acknowledgments and failed unmaps, checking
the output before each infrastructure trap.
Pool tests force stale flags on each side and interrupt the first send
and read in both the owner and every worker. They also force a mapping
at address zero,
repeat shutdown during cleanup and check the address, length and order
of every unmap after a failed launch or join. Per-process traces verify
which endpoints close before the first readiness signal, including
descriptor reuse during growth and a failed inherited close. See the
[pool measurements](../bench/pool.md) for dispatch, copy and geometry
workloads.

### Buffered output

The `//+flow` block supplies `flushOutput` for Linux x86-64 text
executables and compiler tools. The caller supplies a live, readable
buffer for the duration of the call. The C100 policy checks the channel,
the 64 MiB limit and address wrap before handing each remaining range
to the Linux write primitive. It advances only after a positive count
within the requested range and retries an interrupted call at the same
offset. A zero count, oversized result or other error stops the loop.
Failure on standard output ends the tool with status 2. Bytes already
written to a pipe cannot be withdrawn. Diagnostic output is best effort
so a closed error descriptor cannot change a reported source error or
trap to a tool failure. Signal delivery, including SIGPIPE, follows the
calling process's signal disposition. This policy applies to blocking
output. It does not wait for a nonblocking descriptor to become writable.

The [stream tests](../tools/test_seed_stream.py) interrupt delivery
after four bytes, then check the exact remaining offset, length and
payload. Other cases force failure after that prefix at both optimization
settings. The [policy tests](../tools/test_seed_parallel_native.py) compare
the VM and native behavior with the cold implementation.
