# Cooperative tasks

Stage zero 0.48 runs a single-threaded executor on Linux x86-64. The
interpreter, LLVM backend and [self-hosted C99 backend](seed-async.md) use the same [scheduler](../runtime/task.c).
The [direct LLVM backend](seed-async.md#direct-llvm-tasks) implements
the same FIFO semantics in a separate C100-emitted executor.
Every run owns its queue and virtual clock. The default byte source is a script. Ordinary
synchronous programs still use `i32 main()` and do not link the task object.

## Running a task

```sh
make
build/c100 run examples/async.c100 --async answer
echo $?
build/c100 build examples/async.c100 --async answer --opt 2 -o build/answer
build/answer
echo $?
```

Both programs return 42. An explicit entry must be an async function with
no arguments returning `i32` or `u32`. By default the shell receives the low byte. [Scripted tests](acceptance.md#scripted-async-project-tests) can request the full result with `--print-result`.
Checking, indexing and IR dumps need no entry. The bootstrap bridge and
freestanding profile reject programs requiring the task runtime.

```c
module sample;

async u32 identity(u32 x) {
    await yield_now();
    return x;
}

async u32 answer() {
    scope {
        auto a = spawn identity(20);
        auto b = spawn identity(22);
        u32 left = await a;
        u32 right = await b;
        return left + right;
    }
}
```

Calling an async function evaluates the arguments left to right, creates a
cold frame, snapshots entry values and runs preconditions. No body statement
runs until a poll. `await` consumes a cold task or a join handle. `spawn`
consumes a cold task and schedules it in a lexical scope. Every normal path
must join each child once. The checker tracks consumption through branches,
loop exits, propagation and returns. Handles are local and cannot escape
through storage, captures or other calls. A child may return a typed error.
Use `(await child)?` when propagating it through a compatible enclosing
return type. Postconditions execute once before delivery of the result.

Synchronous and async function types are distinct. A type such as
`async fn(u32) -> u32` describes a cold constructor. Creation incurs
`alloc`. The caller incurs body effects when awaiting or spawning, plus
`suspend` or `spawn` respectively. Unknown effects cannot be erased through
a handle. Async parameters and results must be copyable and borrow-free.
Live loans, owners, pending address reservations and active regions cannot
cross suspension. In particular, evaluate an awaited value into a fresh
local before assigning it to an existing place.

## Scheduling, time and cancellation

The default queue is FIFO. A poll runs until a suspension or normal return.
Awaiting a completed child delivers its value immediately. Otherwise the
child retains its single parent's continuation. The parent resumes when
the child completes. An explicit `await yield_now()` places the current task
at the tail. `await sleep_ticks(n)` takes a `u32` delay. When the queue
drains, virtual time advances to the first deadline. Equal deadlines wake
in registration order. A zero delay yields.

`request_cancel(child)` is idempotent and leaves the join obligation in
force. The executor removes a sleeping child from the timer queue before
waking it. The child can observe `cancelled()` and return its own typed
error such as `Err(Failure.Cancelled)`. The executor never forces an
error return or drops a running frame. A child that ignores a request can
still finish normally. The request addresses the specified child only.

`await read_byte()` suspends once and returns `Option<u8>`. Each read takes
the next byte when its task resumes. An exhausted script or cancelled read
returns `None`. A cancelled operation leaves the next byte available. The
[example race](../examples/cancel.c100) demonstrates a cancelled read
followed by a successful one. Scripted runs use no real clock, socket or
file service. Provide up to 32,768 bytes of hexadecimal input. Native builds
embed this public test data in the generated executable.

```sh
build/c100 run examples/cancel.c100 --async race --input-hex 2a --trace
build/c100 run examples/stream.c100 --async packet --input-hex 0443313030 --trace
```

The first trace ends with value 42 and one cancellation request. The
second parses a four-byte payload using the same [library function](../std/text.c100)
as the [freestanding program](../examples/packet.c100).

## Yielding and planning retries

[std.async](../std/async.c100) provides `yield_turns(n)`. It checks for
cancellation, yields to the ready queue up to `n` times and checks the
request again after each resume. Zero turns only checks the cancellation
flag. A normal return is `Ok(n)`. A cancellation request observed by
this task gives `Err(async.WaitError.Cancelled)`. A parent must still
join the task. Cancellation does not automatically transfer to children.

[std.math.backoff](../std/math.c100) computes the smaller of a cap and
an initial delay doubled once per retry. All arguments are `u32`. The
first retry uses zero doublings. An initial delay of zero stays zero.
For a positive delay the function either finishes or saturates after at
most 32 doublings, even with a retry count of 4,294,967,295. The caller
decides how many times to retry and whether to sleep.

```sh
build/c100 run examples/retry.c100 --async example --trace
build/c100 prove std/math.c100 --strict
build/c100 prove std/async.c100 --strict
```

The [example](../examples/retry.c100) yields once, tries an operation
that returns `None` twice, and waits two and four virtual ticks before
successive retries. It checks that the third attempt returns 42. The
trace ends at clock 6 with value 0. A ready-queue turn and a virtual
clock tick are different. Neither implies a wall-clock duration.

Strict checking verifies arithmetic and stated invariants. Executor
progress and a caller's timer deadline remain separate obligations.
The [execution tests](../tools/test_async_helpers.py) compare 200
delay calculations with an arbitrary-precision oracle and check
cancellation before the first turn and on the last resume.

## Hosted file input

For regular files, [the input-file profile](stream.md#file-access) opens one
caller-selected file at launch. Run
`build/c100 run examples/packets.c100 --async example --input-file PATH`
or build with `--input-file` and supply the path when invoking the binary.
Files share the FIFO byte reader with standard input. Open failures exit
2. A failed read traps at the suspended operation. The command cannot
combine a file with a script, standard input or a replay trace.

## Hosted standard input

Use `--stdin` for a Linux program that needs bytes from the terminal, a
regular file or a pipe. Building with this option connects the finished
program to its own standard input at run time. The compiler does not read
the stream during a build.

```sh
printf '\004C100' | build/c100 run examples/stream.c100 --async packet --stdin
echo $?
build/c100 build examples/stream.c100 --async packet --stdin --opt 2 -o build/packet
printf '\004C100' | build/packet
echo $?
```

Both commands consume five bytes and return 4. Input is raw bytes. The
caller supplies any framing. A read returns `Some(byte)` on success and
`None` at EOF or after cancellation. A failed system read traps with
`T0013` at the source span. A cancelled read leaves its byte for the
next reader, even if the descriptor was already ready.

The executor queues readers in registration order. It wakes one reader
at a time and consumes a byte only when that reader resumes. Other tasks
can run while the pipe is empty. Virtual timers advance when the runnable
queue drains. A timer can therefore cancel a pending read without waiting
for wall time. When only input can make progress the executor sleeps in
`poll`. Supply a descriptor dedicated to this program. The adapter leaves
its flags unchanged and assumes no competing readers. File or device
reads can still incur operating system latency.

Only hosted `run` and `build` accept this option with an explicit async
entry. It cannot be combined with scripted bytes, tracing, shared images,
the bootstrap host or freestanding objects. Live sessions, schedule
exploration and replay never enable the adapter.

## Exploration and replay

```sh
build/c100 schedule examples/async.c100 answer --seed 1 --runs 32
build/c100 schedule examples/cancel.c100 race --input-hex 2a --save build/race.json
build/c100 schedule examples/cancel.c100 race --replay build/race.json
```

Schedules use the checked interpreter. Seed zero preserves FIFO. A nonzero
seed chooses among currently runnable tasks. Repeated runs increment the
seed and stop on the first trap, failed check or exhausted budget. The
last run is reported. Trace data includes the source revision, target,
runtime ABI, executor version, seed, input, task IDs, selected queue
indices, function slots, clock, cancellation and consumption counters and
the outcome. Replay regenerates the schedule and compares the complete
record, including every dispatch. It does not execute commands from the
record. The `--save` option creates a new file exclusively.

The [schedule explorer](explore.md) checks one source snapshot and starts a fresh executor for each trial. The default and maximum dispatch budget is 10,000. Set `--steps N` to
lower it. The instruction allowance is ten million per exploration run.
`--shrink` tries shorter input suffixes and simpler seeds while preserving
a failure's kind and source span. The result need not be globally minimal.
A successful exploration or matching replay exits 0. A witness, exhausted
budget or replay mismatch exits 1. An invalid invocation or file error
exits 2. The lower-level `run --trace` command prints one outcome and exits
0 when the report was produced, including a reported trap.

The [standalone interpreter](direct-dist.md#trace-one-schedule) can
also [explore, shrink and replay](direct-dist.md#explore-shrink-and-replay-schedules)
schedules. From the repository with both builds,
compare the two schedulers on one trace.

```sh
build/c100-ir-linux-x86_64/bin/c100 eval examples/cancel.c100 race --trace --input-hex 2a >build/direct-race.json
build/c100 schedule examples/cancel.c100 race --replay build/direct-race.json
```

## Storage and current limits

The managed heap holds each task's state, resume instruction, result area
and a zero-initialized frame containing parameters, locals and temporaries.
The compiler retains the whole fixed frame through suspension. The
ownership checker computes loan liveness, and the executor resumes only
at explicit IR continuations. The LLVM backend emits a constructor and
a poll function with a switch over valid resume points. Child storage is
reclaimed once, after delivery. A trap ends the entire invocation and
releases outstanding storage. See [runtime limits](../runtime/README.md).

There is no parallel execution, general event loop or arbitrary task
dependency graph. Scripted input is finite. A hosted read can wait
indefinitely if its producer stays open and sends no bytes.
Progress is unknown. A non-yielding loop can starve siblings. Use bounded
exploration or [live polling](live.md) to inspect potentially nonterminating
programs. The [pending edit benchmark](../bench/pending-results.md) times
the busy response, drain and retried publication.

## Observing virtual time

Inside an async body, `now_ticks()` reads the executor's current `u64`
tick without yielding. It has the `clock` effect. It is independent of
the host clock. Recording a schedule and replaying it produces the same
tick observations. A local function of this name takes precedence.

```sh
build/c100 run examples/clock.c100 --async example --trace
build/c100 prove std/async.c100 --strict
```

The example sleeps across the 32-bit tick boundary and finishes at
4,294,967,337. [std.async.delay](../std/async.c100) accepts a relative
`u32` delay and reports the wake time. Zero ticks yields. A cancellation
request observed before or after the wait returns `Err(DelayError.Cancelled)`.
An unrepresentable deadline returns `Err(DelayError.Overflow)` before
suspending. Raw `sleep_ticks` retains its checked deadline trap.

The verifier can use the current tick to check timer arithmetic in the
same poll. It invalidates the observation whenever execution might have
suspended, including one arm of a branch or the right side of a
short-circuit condition. A saved integer still denotes its original
value. The [clock regression](../tools/test_clock.py) checks these
cases and the runtime, self-hosted stages and schedule replay.
