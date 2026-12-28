# Cooperative tasks

Stage zero 0.3 runs a single-threaded executor on Linux x86-64. The
interpreter and LLVM backend use the same [scheduler](../runtime/task.c).
Every run owns its queue, virtual clock and scripted byte source. Ordinary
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
no arguments returning `i32` or `u32`. The shell receives the low byte.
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
followed by a successful one. No real clock, socket or file service is
consulted. Provide up to 32,768 bytes of hexadecimal input. Native builds
embed this public test data in the generated executable.

```sh
build/c100 run examples/cancel.c100 --async race --input-hex 2a --trace
build/c100 run examples/stream.c100 --async packet --input-hex 0443313030 --trace
```

The first trace ends with value 42 and one cancellation request. The
second parses a four-byte payload using the same [library function](../std/text.c100)
as the [freestanding program](../examples/packet.c100).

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

The default and maximum dispatch budget is 10,000. Set `--steps N` to
lower it. The instruction allowance is ten million per exploration run.
`--shrink` tries shorter input suffixes and simpler seeds while preserving
a failure's kind and source span. The result need not be globally minimal.
A successful exploration or matching replay exits 0. A witness, exhausted
budget or replay mismatch exits 1. An invalid invocation or file error
exits 2. The lower-level `run --trace` command prints one outcome and exits
0 when the report was produced, including a reported trap.

## Storage and current limits

The managed heap holds each task's state, resume instruction, result area
and a zero-initialized frame containing parameters, locals and temporaries.
The compiler retains the whole fixed frame through suspension. The
ownership checker computes loan liveness, and the executor resumes only
at explicit IR continuations. The LLVM backend emits a constructor and
a poll function with a switch over valid resume points. Child storage is
reclaimed once, after delivery. A trap ends the entire invocation and
releases outstanding storage. See [runtime limits](../runtime/README.md).

There is no parallel execution, OS event backend, external pending input
or arbitrary task dependency graph. The structured tree and finite input
source exclude cyclic joins and indefinite waits for external bytes.
Progress is unknown. A non-yielding loop can starve siblings. Use bounded
exploration or [live polling](live.md) to inspect potentially nonterminating
programs. The [pending edit benchmark](../bench/pending-results.md) times
the busy response, drain and retried publication.
