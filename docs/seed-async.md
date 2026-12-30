# Cooperative tasks in the self-hosted compiler

Stages 1–3 check and compile a subset of [cooperative tasks](tasks.md).
The C99 backend uses the
same [scheduler](../runtime/task.c) as the stage-zero interpreter and LLVM
backend. The [direct LLVM backend](#direct-llvm-tasks) emits its own executor.
The Linux x86-64 task dispatcher runs on a single thread. Checked scalar
batches can use a [worker team](#shared-memory-pair-continuations). The [standalone
interpreter](direct-dist.md#run-a-cooperative-task) can execute an
async entry directly with deterministic scripted input.

## Build and run

From a trusted checkout with Clang available, run these commands.

```sh
sh bootstrap/stage0.sh
build/c100 bootstrap
build/stage3 check examples/async.c100 --json
build/stage3 build examples/async.c100 --async answer --opt 2 -o build/answer
build/answer
echo $?
```

The exit status is 42. Select a named, zero-argument async function in
the root module returning `i32` or `u32`. The shell receives the low byte.
A file with a synchronous `i32 main()` and async declarations can still be
built without `--async` to start in `main`.

```sh
build/stage3 build examples/cancel.c100 --async race --input-hex 2a -o build/race
build/race
echo $?
build/stage3 build examples/packets.c100 --async example --stdin -o build/sum
printf '\003abc\001x' | build/sum
echo $?
```

The first program cancels a pending read, reads the unconsumed byte and
returns 42. The second reads two length-prefixed messages and returns 4.
Pick at most one input mode.

- The default is an empty script. `--input-hex HEX` embeds up to 32,768
  bytes of public test data. Supply exactly two hex digits per byte.
- `--stdin` reads raw bytes from standard input at execution time.
- `--input-file` takes no path during compilation. Supply one regular
  file path to the executable. See the [input rules](stream.md#file-access).
- `--input-tcp` takes no descriptor during compilation. Supply a connected
  [TCP stream descriptor](tcp.md) to the executable at launch.

Use stage zero for interpretation, schedule exploration and trace replay.
The seed has no `run` or `schedule` command.

## Direct LLVM tasks

Use `--native` with the same entry selection and input modes. The C100
compiler emits a second executor directly in LLVM. Only `llc` and `ld`
run after checking. No runtime object, C compiler or C library is needed.

```sh
build/stage3 build examples/cancel.c100 --native --async race --input-hex 2a --print-result -o build/race
build/race
build/stage3 build examples/packets.c100 --native --async example --stdin -o build/sum
printf '\003abc\001x' | build/sum
echo $?
```

The first command builds a program that prints 42. The second program
returns 4. The `--print-result` option accepts only scripted input and
prints a decimal result with the entry type's signedness. To inspect
the module use `emit-llvm FILE --async NAME` with the same input options.
The direct backend also accepts synchronous entry through `main` in a
program that declares tasks.

The [standalone launcher](direct-dist.md#build-or-run-an-async-entry)
supports `bin/c100 build FILE --async NAME` and `bin/c100 run FILE --async NAME`
including `--root`, `--locked` and the same byte sources. Only `run` takes
the path or descriptor immediately after `--input-file` or `--input-tcp`.
Built programs take that argument at launch. A direct LLVM TCP reader
can additionally check a [peer pin](tcp.md#pin-the-peer-of-an-inherited-stream).

For raw IR from `bin/c100-ir`, put the entry name immediately after
`--async`, then any build-time input option. With scripted input, place
an optional `--print-result` last. Use a single module or prefix
`--async` with `--modules`, `--locked`, `--project` or `--project-locked`.
The last two modes require the usual directory descriptors.

The installed [file and project commands](direct-dist.md#run-a-suspending-cpu-pair)
accept `--threads --async NAME [--stdin]` to select the reusable Linux
thread pool. The checked `threadTaskOptions` policy uses the same suffix
`--async NAME [--stdin]` after one of three raw IR selectors. Choose
`--threads` for a single module, `--threads-project` for a directory or
`--threads-project-locked` for its locked graph. The directory forms keep
the usual descriptors. Without `--stdin`, the byte source is empty.
Result printing, scripts, file and TCP inputs remain outside this
profile. An ordinary batch waits synchronously.
Use [`await parallel`](#shared-memory-pair-continuations) to let the
cooperative dispatcher run other tasks while two CPU jobs finish.

For the ordinary profiles the compiler checks arguments in two C100 functions from
[`tools/pack-ir.c100`](../tools/pack-ir.c100). `taskOptions` checks
the argument count and flag order, selects the source graph, and
reserves directory access for an explicit project prefix. A descriptor
input mode takes no path or descriptor during compilation and excludes
`--print-result`. `decodeTaskBytes` accepts upper and lowercase hex and
stages up to 32,768 bytes. It stops at the first NUL and rejects an odd
digit count, an invalid digit or excess input. The compiler publishes
the task name, graph mode, input and print flag together only after
validation. A malformed option list returns status 2 without emitting
a module.

```sh
bin/c100-ir --async race --input-hex 2a --print-result < examples/cancel.c100 > build/race.ll
llc -filetype=obj -O=2 -o build/race.o build/race.ll
ld -static --fatal-warnings --build-id=none -o build/race build/race.o
build/race
```

### Execution and limits

* Checking still applies the loan, ownership, spill, effect and frame
  limits below, including for suspended expression operands. The direct
  backend also applies its [usual input limits](seed-native.md#input-profile).
  C exports and compiler host bridges cannot include tasks.
* A constructor checks preconditions and copies the arguments into a
  private task mapping before returning a cold handle. Named async
  callbacks point at these constructors. On first dispatch the body
  starts with zero synchronous calls active. Each synchronous chain may
  enter 512 frames. The executor preserves the current instruction,
  registers and stack on suspension. Postconditions precede delivery.
  The single join copies the completed result and releases the mapping.
* Each live task, including a cold or completed unjoined task, reserves
  8 MiB of virtual stack space, a guard page and 33 pages of metadata,
  argument and result space. Linux allocates physical pages on demand.
  Mapping, protection or release errors trap with T0007. The compiler
  enables inline stack probes in task programs. The guard protects the
  mapping boundary, but exhausting the physical stack can still terminate
  the process with an OS fault. The checked depth limit alone cannot
  bound arbitrary stack consumption.
* The FIFO queue and virtual clock run on one Linux x86-64 thread. A
  small System V assembly routine switches between the scheduler and a
  task's stack. Equal deadlines wake together in registration order.
  Waiting on an already complete child does not yield. Cancellation
  removes a sleeping or blocked task from its wait queue before waking it.
* Scripted reads perform no input system calls. For descriptor input,
  `poll` blocks only when both the ready queue and timers are empty.
  One reader at a time receives notification. Cancellation before
  dispatch consumes no byte. A stale readiness event returns the task
  to the front of the reader queue. A failed read traps at the await
  span with T0013. File mode opens a regular file without following a
  final symlink. TCP mode validates a private duplicate of a connected
  IPv4 or IPv6 TCP stream with receive low-water mark 1 and uses
  nonblocking receives without changing the caller's descriptor flags.
  Invalid launch arguments for either mode exit with status 2.
* Use stage zero for tracing, replay and randomized schedule exploration.
  The direct executable implements the default deterministic order.

### Async worker join prototype

[Issue 13](https://github.com/bherbruck/c100/issues/13) needs a suspension
point between submitting CPU work and reading the results. Suspending
inside an ordinary map would leave the input and output loans live across
a task switch. Existing maps remain synchronous, including in an async
body. The [C100 test program](../tests/parallel/async_jobs.c100) instead
copies two scalar requests before either task can suspend. It uses
the [checked job protocol](parallel-map.md#dispatching-different-jobs)
to decode a number and a boolean only after the batch completes.

Run the test from a checkout with `build/c100`, an installed `c100-ir`,
LLVM `llc`, GNU `ld` and `strace` on Linux x86-64.

```sh
build/c100 run tests/parallel/async_jobs.c100 --async baseline --print-result
python3 tools/test_worker_limits.py --stream /path/to/bin/c100-ir
```

The baseline returns 42 through an ordinary one-worker `parallel_try_map`.
The [test driver](../tools/test_worker_limits.py) compiles the same project
through the installed compiler. Only the test driver binds the fixture's
private `adapter` stub to [LLVM callbacks](../tests/parallel/async_jobs.ll).
Calling that stub directly traps. Both bindings prewarm two workers before
entering the FIFO scheduler and use the generated map worker, outcome
checks, staging, trap reporting and teardown.

- The [process binding](../tests/parallel/async_process.ll) waits on pool
  sockets through the task descriptor reader. This reserves the input
  channel for worker completions.
- The [thread binding](../tests/parallel/async_threads.ll) uses the real
  `--threads-project` runtime with private guarded stacks, shared claims
  and Linux thread tickets. The test driver selects the task constructor
  identified by the same project's `--async` build and runs it on the
  emitted FIFO executor in place of the synchronous entry. This is a
  test-only binding. The [installed profile](#shared-memory-pair-continuations)
  emits its task entry and CPU joins directly.

1. The C100 coordinator admits one pair at a time and rejects an invalid
   width, a concurrent submission, an old batch number or premature
   retirement. It owns the batch until it has acquired and checked
   both workers' published states.
2. Each worker claims one job and signals a test barrier from inside
   the generated job wrapper. A sibling timer advances seven virtual
   ticks while the waiting task parks on the first outstanding completion.
   With both jobs pending, the timer releases the coordinator to open
   the barriers in reverse slot order. Another run completes one slot
   before starting the timer to exercise cancellation partway through.
3. Cancellation interrupts a wait before the first or second outstanding
   acknowledgment. A fresh child drains the unconsumed suffix exactly
   once. A separate case cancels the coordinator itself after admission.
   The coordinator forwards that request to the waiting child before
   releasing the workers. All children still join. The coordinator
   suppresses output and retires the batch before admitting another.
   Running jobs finish
   normally. A worker returning `None` still competes by job index with
   any worker trap. Two traps preserve the lower index's original span.
4. Five batches use the same two workers. The successful result must
   match the one-worker reference after exactly 35 virtual ticks. At O0
   and O2 the harness traces process launches and reaps, thread creation
   and release of both mappings. It injects partial launch, read and
   futex failures, interrupted syscalls and a thread exit without an
   acknowledgment. Both compilers must reject a lost join, a double
   join and a borrowed view crossing the wait at identical spans.

#### Multiplexing pooled process jobs and input

The installed Linux x86-64 emitter now includes a private `@cpuBatch`
entry when a selected async program uses the process pool. This process
entry remains private. The [test harness](../tools/test_worker_limits.py) binds
one checked [pair](../tests/parallel/cpu_pair.c100) with copied inputs,
a private result array and an explicit suspension check. It keeps the
generated job dispatcher, contracts, input reader, driver and worker
shutdown. Ordinary `parallel` statements still execute synchronously.

* The current fiber reserves one two-job batch before pool growth. A
  second pair or ordinary map from a sibling traps with T0007 at
  the competing request. No extra pool starts. Launch handshakes and
  completions each park the owner on one private socket, in slot order.
* [`notifyJobs`](../tools/pack-ir.c100) combines that socket and at most
  one eligible descriptor reader in one Linux `poll`. It retries EINTR,
  blocks only when idle, and probes without waiting if the executor has
  work. The FIFO receives the whole tied timer group first, then the
  selected input reader, then the owner if ready. A worker notification
  clears its registration before dispatch. Only the resumed owner can
  consume an acknowledgment and check the published worker state.
* Cancellation marks the waiting owner and leaves the mandatory join
  intact. Both workers drain. Their checked failures still compete by
  original index, preserving the winning span. On success the caller
  can publish both staged values only if the owner remains uncancelled.
  Startup, poll and protocol failures drain the recorded pool before
  releasing its mapping.

The same `test_worker_limits.py` command runs this test at O0 and O2.
[Two pipes](../tests/parallel/cpu_barrier.ll) keep both workers inside
the generated job until a sibling task has read both claims on standard
input and slept for seven virtual ticks. The first owner is cancelled
before release and sees its original values. Another owner then reuses
the pool and returns 42 at tick 14. The harness checks acknowledgment
order, overlapping admission, interrupted and failed polls, partial
launch, two failing workers and reap before unmap. It also replays the
ordinary one-worker pair using the cold interpreter.

#### Shared-memory pair continuations

The [same fixture](../tests/parallel/cpu_pair.c100) also runs on the
installed thread backend. Try its ordinary synchronous entry first.

```sh
bin/c100-ir --threads --async observed --stdin < tests/parallel/cpu_pair.c100 > build/observed.ll
llc -filetype=obj -O=2 -o build/observed.o build/observed.ll
ld -static --build-id=none -e _start build/observed.o -o build/observed
printf AA | build/observed
echo $?
```

The expected status is 42. Each job sees a copied scalar. The two
destination updates remain conditional on successful ordered completion.

In the installed Linux x86-64 thread profile the experimental statement
[`await parallel`](../spec/grammar.md#suspending-pair-extension) suspends
the calling task while its two jobs run. Build the [cancellation and
reuse example](../tests/parallel/cpu_await.c100) directly.

```sh
bin/c100-ir --threads --async run < tests/parallel/cpu_await.c100 > build/await.ll
llc -filetype=obj -O=2 -o build/await.o build/await.ll
ld -static --build-id=none -e _start build/await.o -o build/await
build/await
echo $?
```

The first call gets cancelled after seven virtual ticks and checks
that both sentinel values survived. The next call reuses both workers
and returns 42. No external scheduler or runtime object is needed.

* In an async body, prefix an ordinary [parallel block](parallel-map.md#parallel-blocks)
  with `await`. Its two named pure, terminating workers may differ.
  The same signature, loan and destination checks apply. Neither arm
  can capture a binding. Inputs are copied in order before admission.
* The compiler checks suspension at the statement boundary. A live
  loan, live owner or active arena cannot cross it. Four private cells
  for the two inputs and two results count toward the 8192-word
  logical frame limit. The continuation stays on the task's fiber.
  Add `suspend` to the batch effects `alloc, external_write, block, spawn`.
  Both `#noalloc` and `#noblock` still reject the operation.
* The join creates no user-visible task handle and cannot be skipped.
  The pool admits one pair at a time. A competing submission or map
  traps with T0007 at the competing request. For a pair this includes
  the `await` prefix. A worker trap preserves its original span, with
  the first arm winning ties even during cancellation.
* Cancellation marks the task. Even a previously marked caller still
  joins both jobs. After successful drain a marked owner skips both
  destination stores and continues with `cancelled()` true. Otherwise
  the two stores run without intervening user code or dispatch.
  In either case the compiler forgets previous facts about both values.

The compiler emits a call to `@cpuBatch` followed by the conditional
publication. The dispatcher parks on one existing
thread ticket at a time, first during team growth, then in slot order
during completion. The worker side keeps its own command wait and
cannot inspect the scheduler. The owner acknowledges a slot only
after acquiring its ready phase. Cancellation still requires the join.

The C100 [probeTicket policy](../tools/pack-ir.c100) checks the
expected phase and live thread ID. With no eligible reader an idle
dispatcher may use the ticket's timed futex wait. With both sources
pending, it polls the input for at most one millisecond before checking
the phase again. Runnable tasks and timers force a nonblocking probe.
The timeout limits the requested sleep. It does not bound scheduling
delay. On simultaneous readiness the existing `notifyJobs` policy queues
the reader first. A missing thread, impossible phase or failed probe
traps at the request after mandatory pool shutdown.

At O0 and O2 [the test](../tools/test_worker_limits.py) runs the example
unchanged. It also prefixes the synchronous fixture's block with `await`
and adds test-only worker gates and a recorder. In that run it counts
six resumptions across two admissions,
including two startup handshakes and four completions. It verifies
two thread creations, arena retirement, a cancelled pair, pool reuse,
failure during a descriptor wait, startup and completion loss, and the
lowest-index trap. A [bounded test recorder](../tests/parallel/cpu_capture.ll)
captures up to 128 fixed-size records of dispatch number, virtual time,
readiness flags and value. It covers the gated run's four claim bytes
and committed wake events. The single-worker replay rechecks the same
two admissions, cancellation and return value without reading stdin,
starting workers or waiting on kernel events. The replay harness
rejects an impossible wake mask. These fixtures use a fixed schedule
of admissions and known successful reads. They do not replay arbitrary
thread failures or expose a command-line trace format.

#### Replay a suspended pair offline

Use the installed Linux x86-64 compiler to record and replay an async
file entry with virtual timers and `await parallel`. Both builds must
use the same compiler, entry and source graph. An imported module can
contain the jobs. Use `--root DIR` for a separate import root.

```sh
mkdir -p build
src=tests/parallel/cpu_await.c100
c100 lock "$src" --threads --async run -o build/pair.lock
for mode in record replay; do
    c100 build "$src" "--threads-$mode" --async run --locked build/pair.lock -o "build/$mode"
done
build/record > build/pair.events
echo $?
build/replay < build/pair.events
echo $?
```

Both runs should exit with status 42. The recorder starts two real
threads, cancels one pair after seven virtual ticks, then reuses the
team. The replayer consumes a bounded recording from descriptor 0
through EOF before creating the root task. It recreates two initial
startup waits and two completion waits per pair on the same checked
FIFO scheduler. It runs the generated checked worker bodies serially
and takes the same conditional publication branch. No worker, futex,
descriptor poll or application input grant is needed for replay.

The build uses a [private graph snapshot](direct-dist.md#run-a-suspending-cpu-pair)
even when you omit `--locked`. A stale dependency pin fails with E0304.
After a source change, rebuilding the replay binary with a fresh pin
still rejects old recordings if the graph revision changed (T0012).
The raw `c100-ir --threads-record --async NAME` and
`--threads-replay --async NAME` forms remain available for a single
module on standard input.

The scheduler assigns monotonically increasing task IDs at construction.
In these profiles only, the upper 32 bits of the cancellation cell store
the ID. Reusing a mapping cannot reuse the ID. Each event contains
seven little-endian 64-bit words. The first four are the zero-based row,
kind, task ID (zero for header and end), and virtual tick. The remaining
three words are as follows.

| Kind | First | Second | Value |
| --- | --- | --- | --- |
| 0 | Source revision | Entry token | ASCII `C10JOBS1` |
| 1 | Task source start | Source end | 0 |
| 2 | Ready state | Cancelled bit | 0 |
| 3 | Park reason | Requested ticks | 0 |
| 4 | Cancelling task ID | Target state | 0 |
| 5 | Pair source start | Source end | 0 |
| 6 | One-based wait number | Blocking probe bit | Ticket ready bit |
| 7 | Pair source start | Source end | Cancelled bit |
| 8 | Tasks created | Waits entered | Root result bits |

Only the readiness bit of a nonblocking ticket probe can vary. A blocking
probe must complete. Each ready notification resumes the owner once.
The [checked policies](../tools/pack-ir.c100) `cpuEvent` and `cpuRows`
compare every other field against the current program. They reject
stale owners, timing changes, fabricated cancellations, extra rows and
incomplete frames with T0012. A publication mismatch traps before the
two destination stores. The revision is a diagnostic identity. Treat
recordings as test inputs, never as authorization or proof of origin.

Recordings are limited to 4096 rows (229376 bytes). A successful run
must actually drain at least one pair. The recorder buffers the whole
trace and writes to descriptor 1 only after successful root completion
and pool shutdown. Worker traps keep their original diagnostics. Failed
startup, failed drain or event overflow publishes no trace. A failed
output write can leave a partial file, which replay rejects. Keep the
producer exit status with the file.

Ordinary maps and synchronous blocks are excluded because they change
pool growth and introduce unrecorded completion paths. The application's
byte source is empty. External I/O, captured worker failures, `--project`,
live generations and real deadlines remain outside these profiles.
The high-level `c100 run --trace` still uses its existing scripted VM
protocol. [Worker tests](../tools/test_worker_limits.py) exercise the
compiler-generated profiles without modifying the emitted LLVM.

#### Hosted pair continuations

The cold LLVM and staged C backends share the [hosted scheduler](../runtime/task.c).
A [private harness](../tools/test_pair_wait.c) provides the two
continuation sites for the same fixture's generated scalar workers.
Neither compiler emits those sites in ordinary application code.

1. A running task submits a fixed pair with `rt_submit_pair` and
   returns to the driver. Only two scalar cells, the worker addresses
   and caller depth enter the [worker adapter](../runtime/map.c).
   The root task cannot be awaited, so its existing destination slot
   owns the registration. No frame grows. The adapter reserves one
   fixed pair record, two close-on-exec local socket endpoints and
   two fresh POSIX threads with 8 MiB stacks. Partial creation admits
   neither job. Existing maps cannot enter during an active pair.
2. The last worker closes its endpoint after both private machines
   have drained. A hangup persists even if the jobs finished before
   the owner parked. The driver polls this endpoint alongside input,
   preserving the same timer, reader and owner order. It rejects an
   unexpected event and removes a notified pair from subsequent polls.
3. Only the resumed owner may call `rt_take_pair`. It joins both
   threads, releases the channel and reports the earliest failed job
   before checking cancellation. On cancellation neither result cell
   changes. An unrelated trap or executor teardown also drains workers
   before releasing any task storage. POSIX cancellation stays disabled
   on the dispatcher thread throughout the wait. C100 cancellation
   remains a cooperative request.

Run `python3 tools/test_parallel_map.py build/c100` and
`python3 tools/test_seed_parallel_map.py` after building the hosted
stages. The harness tests both generated worker ABIs at O0 and O2.
It forces two pending claims, a descriptor reader and a seven-tick
timer, then checks missing, duplicate, premature and wrong-owner
takes, descriptor reuse, stale readiness, overlapping admissions,
partial launch, interrupted and failed polls, failed join, unrelated
traps, cancellation and deterministic failure spans.

#### Private pair replay

The same tests record the hosted scheduler with a borrowed stdin reader.
The driver pins the checked [readiness policy](../tests/parallel/cpu_pair.c100)
and a caller-owned log for the run. The root's unused parent slot holds the
trace context. No worker receives a task pointer or log access.

* The header contains version 1, a fixture revision, the initial scheduler
  seed, an event count and a completion flag. The fixture uses the first
  64 bits of its source SHA-256 as a drift check. Up to 512 events fit in
  the fixed log. It holds raw input bytes and scalar values. Keep the log
  private. The header provides no authentication.
* Each event binds its kind and ordinal, dispatch count, virtual tick,
  previous task, ready count, ready and timer heads, byte cursor,
  cancellation count, reader, pair owner and submission step. Admission
  checks caller depth, continuation, arguments and source span. A take
  checks the ticket again, both publishable results or the trap and its
  span. The terminal record checks the scalar root result.
* Only two inputs come from the recording. A poll can see a completed
  pair (bit 0), readable input (bit 1), both or neither. The C100 policy
  rejects impossible combinations, including an empty blocking wake.
  A read supplies one byte, EOF (256) or lost readiness (257). The
  scheduler checks eligibility, dispatch order and virtual time itself.
  A replay attaches no input descriptor, creates no workers and runs the
  generated jobs serially on independent checked machines. Pair cells
  remain private through the recorded wake and the verified take.
* A normal root return or checked worker trap seals a complete recording.
  Resource failures, channel errors and event exhaustion leave an
  incomplete log. A stale revision, missing or extra events, mismatched
  context or conflicting worker result traps with `T0012`. A mismatch at
  take leaves both destinations untouched.

The cold and staged fixtures compare records byte for byte and replay in
a new process. They cover cancellation, competing worker traps, repeated
admission, EOF, stale readiness and malformed logs. For the successful
fixture only, a [test adapter](../tests/parallel/cpu_replay.ll) projects
the recorded readiness, bytes, turn numbers and ticks onto the standalone
fiber scheduler. It checks the same eight dispatches, seven virtual ticks
and result 42 using the ordinary checked serial batch.

These are private tests. The adapter supplies no portable log format or
CLI. Extending the thread statement to other backends still needs
checked continuation lowering there, editor support,
live-generation pinning, general admission and replay of the complete
installed scheduler protocol including worker loss and failed startup. Virtual timers
provide no wall-clock bound. The thread prototype below still uses
test-only callbacks.

#### Waiting for shared-memory work

The C100 `next_turn` policy samples a shared wake counter before checking
the next gate or completion. It accepts the expected phase transition
with acquire ordering. While the phase remains pending, a zero TID
signals a dead worker. If another task is ready the waiter yields. With
a timer pending it sleeps to the first deadline, behind existing sleepers
at that tick. Cancellation is checked again on resumption.

Only an idle executor can enter a timed private futex wait on the shared
counter. The adapter checks that the ready, timer, reader and notified
queues are empty before the syscall. Either worker can advance the
counter after claiming a job or publishing completion. A wake racing
the syscall changes the comparison word. A wake, `EAGAIN`, interruption
or the existing 20 ms timeout all cause a fresh probe. The counter
is a hint. Only the acquired worker state authorizes inspection.
Before aborting, the fixture opens both test gates, including for a
late claimant. The [ordinary pool shutdown](seed-parallel-map.md#joined-shared-memory-threads)
then stops every recorded worker and waits for kernel-cleared TIDs
before releasing the stack arena and shared batch mapping.

This test exercises a fixed pair, one waiter and a single immutable
executable. Its batch numbers protect admission within that run. Live
generation pinning, general capture checking, independent descriptor
traffic, multiple waiters and interpreter parity remain open. The barrier
tests virtual timer progress with outstanding jobs. It gives no wall-clock
latency guarantee or throughput measurement.

### Stack allocation and rollback

The direct executor embeds `reserveTask`, `acquireTask` and `releaseTask` from the
[checked C100 runtime functions](../tools/pack-ir.c100). Three private
callbacks issue `mmap`, `mprotect` and `munmap`. The reservation policy
checks the 8,527,872-byte request before mapping. A negative result owns
nothing. Address zero is a valid reservation but also the empty task link,
so C100 attempts exactly one release and rejects it without protection.
The creation trap stays `T0007` even if cleanup fails. C100 treats a positive
mapping result as an opaque handle and returns it to the constructor
only once the low guard page is inaccessible. On protection failure
it tries to unmap that reservation exactly once. Even if cleanup fails,
the constructor traps at its original declaration span without publishing
a handle.

On Linux x86-64, `createFrame` and `retireFrame` in `//+fibr` own the frame
layout and handle checks. Creation requires a nonzero entry and a
protected, page-aligned mapping whose end fits a positive `isize`. It
attempts one release on a malformed positive reservation and reports
`T0007` at the declaration span without writing any frame words.
The task header follows a 4 KiB guard page and an 8 MiB downward stack.
C100 sets the initial stack pointer to 64 bytes below the header and
places the return target 16 bytes below it. A private adapter stores
the pointer in header word zero, the target at its computed location
and the entry address in header word six. The assembly switch restores
six registers and returns into the task trampoline.

A normal join validates the header alignment and address range, then
recovers and releases the mapping once. A malformed header or failed
release traps at the runtime span `[0,0)` with `T0007`. These checks
assume handles from the private task allocator. Linux reclaims any
remaining mappings when a fatal trap exits the process.

Follow the
[regeneration procedure](seed-parallel-map.md#regenerate-the-checked-functions)
after editing the checked functions. The native tests inject reservation,
protection and release failures with `strace`, including nested tasks
and failed rollback. Synthetic misaligned mappings and a corrupt retiring
handle test rejection before publication and before release. The tests
check call order, mapping addresses, lengths, trap spans and unpublished
results at both optimization levels.

Run `python3 tools/test_seed_task_native.py` for differential examples,
callbacks, nested awaits, depth boundaries, cancellation, trap spans,
descriptor behavior and 512 combinations of sleeps and joins against
an independent FIFO model for each of three scripts. Run
`python3 tools/test_seed_stream.py` for standalone option checks and
byte comparisons against the hosted LLVM emitter.

#### Cost of the allocation policy

A Linux x86-64 comparison with `5a04199` ran this program 31 times per
compiler after two warmups each. Each pair alternated which binary ran
first. Both were pinned to CPU 3 on a shared Xeon Platinum 8573C host.
The timer covers process launch through exit, divided by 10,000 children.
The median of the paired new/old ratios was **1.013**. The two separate
medians were 15.88 and 17.04 microseconds per child. The wide variation
on this host makes small differences inconclusive.

```c100
module bench;
async i32 child(){await yield_now();return 42;}
async i32 answer(){
    i32 i=0;
    i32 total=0;
    while(i<10000){i32 childValue=await child();total=total+childValue;i=i+1;}
    #check(total==420000);
    return 0;
}
```

To reproduce, save the program as `bench.c100` and set `OLD` and `NEW`
to the respective stream executables. This run used LLVM 19.1.7 and
GNU ld 2.44.

```sh
set -eu
for name in old new; do
    compiler=$OLD
    if [ "$name" = new ]; then compiler=$NEW; fi
    "$compiler" --async answer <bench.c100 >"$name.ll"
    opt '-passes=default<O2>' -S "$name.ll" -o "$name.opt.ll"
    llc -filetype=obj -relocation-model=pic -O=2 "$name.opt.ll" -o "$name.o"
    ld -static -e _start -o "$name" "$name.o"
done
taskset -c 3 python3 - <<'PYTHON'
import statistics, subprocess, time
times = [[], []]
for trial in range(-2, 31):
    for i in (trial % 2, 1 - trial % 2):
        start = time.perf_counter_ns()
        result = subprocess.run([("./old", "./new")[i]], input=b"", stdout=subprocess.PIPE, check=True)
        elapsed = time.perf_counter_ns() - start
        assert not result.stdout
        if trial >= 0:
            times[i].append(elapsed / 10000)
print([statistics.median(t) for t in times], "ns/child")
print(statistics.median(b/a for a, b in zip(*times)), "new/old")
PYTHON
```

### Checked FIFO scheduler

Fourteen scheduler functions in [tools/pack-ir.c100](../tools/pack-ir.c100) drive
the direct task executor. They use opaque task handles and private typed
callbacks. A zero link ends a queue. There is no per-turn allocation.

* `driveRoot` requires a task, a destination and an idle executor before
  spawning the root. When the scheduler returns, the ready head and tail,
  timer list, reader list and pending notification must all be empty.
  The adapter clears the active task and saved driver context before
  the policy consumes the result. If the detached task differs from the
  root, the active task remains set or a queue still holds work, `T0012`
  stops the process before the result is copied or the stack is freed.
* `spawnTask` accepts a cold task with no claimant. Awaiting a cold child
  uses the separate claim-before-enqueue path below.
* `appendReady` clears the outgoing link, appends a task behind any
  existing work and sets the head when the queue was empty.
* `delayTask` checks the virtual deadline before yielding a cancelled
  task. Positive delays enter the timer list behind every equal deadline.
  A zero delay always consumes one queue turn.
* `cancelTask` ignores completed tasks and repeated requests. It removes
  a sleeping task or blocked reader from its wait queue before appending
  it to the ready queue. A notified reader is already runnable.
* `driveTasks` advances time only when idle. It wakes a complete group
  of tied timers in order, checks input readiness, removes one task from
  the FIFO and resumes it. A completed child wakes its waiting parent.
  Root completion returns to the driver for result retrieval and release.
* `advanceTimers` checks that both ready links are empty and the first
  deadline is strictly ahead by at most the largest 32-bit delay.
  It validates each sleeper in the tie group and checks the following
  deadline, if present. A second cursor detects cycles in the group.
  Only then does the adapter store the new clock. The check reads links
  without changing registration order.
* `dispatchTask` accepts only a ready task, marks it running and checks
  the selected handle before switching stacks. On return the same task
  must have yielded, slept, waited for a join, blocked on a descriptor
  or completed. The scheduler checks this before consulting any waiter.
* `pollResult` accepts only a pending or complete dispatch and requires
  the same virtual time before and after the turn. A malformed result
  or clock change reports `T0012` before another task can run.
* `parkTask` returns control from the running task to the driver. It
  requires a matching active handle and checks the state before and
  after switching stacks. A pause accepts a 32-bit tick count. The
  existing delay policy must leave the task ready for a yield or a
  cancelled sleep, and sleeping for a positive uncancelled delay.
  Joins and descriptor reads accept no delay. They enter the waiting
  or reading state after registering the waiter. Only a later poll
  of the same task in the running state can resume user code.
* `completeTask` checks the current handle and running state when the
  user entry returns. It marks the task complete before switching back
  to the driver. The transition uses the existing state word.
* `validWaiter` authorizes waking a parent only if it is waiting.
  An unclaimed result remains in its completed frame.
* `awaitTask` requires a running caller and a distinct child without
  a previous waiter. It claims the child, enqueues a cold task and
  suspends the caller only when necessary. After resumption the same
  caller must be running.
* `consumeTask` checks completion, the claimant and the result width.
  It marks the task consumed, copies the result and releases the mapping
  in that order. A void result needs no destination or copy. The driver
  uses this same path with a zero claimant for the single-cell root.

For scripted input an additional checked policy, `readScript`, yields
once before reading the shared cursor. A cancellation or end of input
returns `None` without advancing it. Otherwise the policy checks the
next byte, advances the cursor once and publishes `Some`, including
for a zero byte. The descriptor modes use their own readiness policy.

The checker still requires a single join on every ordinary exit path.
The runtime also checks the claim while the mapping exists. Handles
are private to checked code. The runtime does not accept external task
pointers or retain a registry of retired addresses.

The constructor stores the physical result size in the upper 32 bits
of the state word. This preserves all slot offsets and the mapping size.
A join checks this size against the destination's layout before copying.
A nine-byte array uses two cells in this layout but still counts as nine
toward the 65,536-cell logical limit. Each poll has one reusable scalar
slot and loads its value before a later await can overwrite it. Aggregate
results use their usual checked temporary buffers.

The private LLVM adapters construct frames, snapshot arguments, access
task fields, swap stacks, copy cells and issue descriptor system calls.
The checked C100 policy uses opaque handles. No instruction in the
application receives a pointer into a completed child's mapping.

`tools/test_seed_task_native.py` records each return to the scheduler
in a test-only module. It checks task ID, state, virtual time, input
cursor and cancellation count against the independent FIFO model.
Each of three input scripts has 4,045 turns across 512 combinations.
The uninstrumented differential tests still run at both optimization
levels. Separate fault fixtures check that virtual clock overflow, a
missing timer during cancellation and an empty queue before completion
retain the runtime trap `T0012 at [0,0)`. A sleep can reach the last
representable tick exactly. Tests inject stale deadlines, excessive
jumps, a cyclic timer list, a nonempty ready tail, a changed clock
during dispatch and invalid poll results. A sentinel trap at clock
publication detects a late rejection. Additional tests inject
duplicate spawns, lost activation, invalid dispatch returns, bad script
positions and bytes, self-joins, duplicate claims, invalid wakeups, a
mismatched resumption, lost claims, invalid completion states and
mismatched destinations.
These fail with the same trap before any frame is unmapped. Tests for
`parkTask` also insert a second trap immediately before the stack switch
or immediately after a successful return. Corrupt state or a different
active task must trigger `T0012` before reaching that second trap.
A separate differential test combines void, packed record and scalar
results in one expression sequence.

#### Dispatch measurements

Reproduce the paired comparison with two stream compilers, LLVM
`opt` and `llc`, and GNU ld. Set `C100_OPT` to the absolute path of
`opt`. Use an available CPU in place of 3 if needed.

```sh
taskset -c 3 python3 tools/test_seed_task_native.py --benchmark "$OLD" "$NEW"
```

The benchmark builds uninstrumented programs with the default O2
optimization passes and llc O2. It times process launch through exit,
verifies the checked result and prints the raw samples. Two warmup
pairs precede 31 measured pairs with alternating launch order.
Yield and sleep each run two million suspensions. The FIFO test runs
all 512 cases with the full input and includes task creation, forced
cancellation, input, joins and stack teardown.

The table compares the 0.92 stream compiler at `dde8b75` with the
checked FIFO scheduler on a shared Xeon Platinum 8573C host. Both used
CPU 3, LLVM 19.1.7 and GNU ld 2.44. The times are separate elapsed-time
medians. The last columns show median ratios of the paired samples
(new divided by old). Child CPU includes user and system time.

| Operation | 0.92 | Checked FIFO | Wall ratio | CPU ratio |
|---|---:|---:|---:|---:|
| Yield | 31.78 ns | 31.25 ns | 0.969 | 0.977 |
| Sleep three ticks | 36.08 ns | 33.65 ns | 0.940 | 0.920 |
| FIFO case | 18.80 µs | 20.37 µs | 1.076 | 1.042 |

An initial profile found two calls to the diagnostic reporter on every
successful yield. The scheduler now branches to that reporter only on
a failed check. The full FIFO case still cost 4.2% more CPU in this
run. It includes two stack mappings per case, and elapsed timings vary
with host load. These samples do not isolate the cause of that difference.

A separate run measured the cost of `advanceTimers` and `pollResult`.
The baseline includes checked frame setup and retirement (`39ab23a8`).
Both versions used the command above on CPU 2 with the same LLVM and
linker versions, under shared load. The table shows child CPU medians
and paired ratios over 31 pairs. The extra checks added about 2.5 ns
per sleep in this run. The FIFO case also includes task mappings and
teardown, so its near-even timings cannot isolate the clock checks.

| Operation | Before CPU | With clock checks CPU | Wall ratio | CPU ratio |
|---|---:|---:|---:|---:|
| Yield | 36.57 ns | 38.01 ns | 1.026 | 1.033 |
| Sleep three ticks | 39.24 ns | 41.76 ns | 1.068 | 1.069 |
| FIFO case | 19.60 µs | 19.68 µs | 1.005 | 0.990 |

### Checked descriptor input

The direct executor selects from ten functions in
[tools/pack-ir.c100](../tools/pack-ir.c100) for Linux descriptor input.
Only the selected acquisition path is emitted. Native adapters read
argument bytes, decode Linux structures, issue individual system calls,
access task and result fields and switch stacks.

* `launchFile` checks for exactly one positional path before opening a
  file. A flag-like filename remains a path. A missing or extra argument
  reports the same regular-file error as a failed acquisition, before
  any task stack is allocated. The optional named form is available
  only in a [plaintext loopback program](seed-platform.md#ownership-and-waiting).
* `acquireFile` retries interrupted opens and accepts only a regular
  file. It also validates the optional file grant in a loopback program.
  The open flags still prohibit writes and final symlink traversal.
* `pinnedSocketInput` parses the optional address and port before
  requesting a descriptor. `matchesPeer` checks the exact family, address,
  port, socket address size and zero IPv6 scope against the same
  `getpeername` snapshot used by `acquireSocket`. A mismatch releases
  the private duplicate before the executor can start.
* `socketInput` accepts exactly one TCP descriptor argument. It checks
  the decimal bytes through the NUL before requesting a duplicate.
  Signs, leading zeros, trailing bytes and out-of-range numbers fail
  before any descriptor operation.
* `acquireSocket` accepts a descriptor number from 3 through 2147483647.
  It requires a private close-on-exec duplicate, stream type, TCP protocol,
  a receive low-water mark of one and a connected IPv4 or IPv6 peer.
  A failed check rolls back the duplicate. No read uses the caller's
  original descriptor directly.
* `notifyReader` chooses the oldest eligible reader and retries
  interrupted polls. It blocks only when the ready and timer queues
  are both empty. A pending notification prevents a second selection.
* `readDescriptor` queues readers in order and checks the selected
  task again after suspension. Cancellation consumes no byte, including
  cancellation between notification and dispatch. An interrupted
  receive retries immediately. Stale readiness returns the same reader
  to the front. EOF is remembered.
* `publishInput` publishes `Some` only for one byte in the range 0–255.
  Cancellation and EOF publish `None` with a zero payload. A missing
  notification on a noncancelled task is a scheduler failure (`T0012`).
  An input error or malformed transfer reports `T0013` at the original
  await. Neither failure writes the result.
* `retireInput` clears ownership before closing the accepted descriptor
  so repeated cleanup observes an empty slot. Only file and TCP task
  executables include this function.

An owned descriptor is published only after validation. Rejection
closes it once and preserves launch status 2. A task executable drops
its accepted file or socket duplicate on normal or trapped exit. A
regular file opened as descriptor zero is owned. Standard input in
`--stdin` mode is borrowed. The Linux cleanup path never retries
`close` after an error and preserves the original exit status. The
process still relies on the kernel for final cleanup on abnormal
termination. Scripted reads continue to use the in-memory cursor.

The [task tests](../tools/test_seed_task_native.py) inject failures
into descriptor acquisition, validation, polling, reads, stack creation
and release with `strace`. They verify descriptor identity, one close
per acquisition, untouched borrowed inputs, byte order after a lost
notification, cancellation, EOF and exact diagnostics. Checked C100
callback fixtures also run against stage zero, the VM and native code.

#### Input measurements

Use the same compiler and tool settings as the
[dispatch measurements](#dispatch-measurements).

```sh
taskset -c 3 python3 tools/test_seed_task_native.py --benchmark-input "$OLD" "$NEW"
```

The single-reader and alternating two-reader cases validate 16,384
file bytes each. The cancellation case spawns and cancels a notified
child before each of 1,024 reads. It includes stack allocation and
teardown. Each program checks its result and the harness reports
elapsed and child CPU nanoseconds per byte. Three runs on a shared
Xeon Platinum 8573C host, pinned to CPU 3, gave 93 measured pairs
per case. Each run used two warmup pairs and 31 alternating measured
pairs, LLVM 19.1.7 and GNU ld 2.44. The first two columns of results
are separate wall medians in ns/byte. The ratios are medians of the
paired samples (checked input divided by 0.93).

| Case | 0.93 | Checked input | Wall ratio | CPU ratio |
|---|---:|---:|---:|---:|
| One reader | 419.19 | 415.85 | 0.990 | 1.001 |
| Two alternating readers | 422.67 | 415.12 | 1.005 | 0.998 |
| Cancel and read | 8245.53 | 8116.21 | 0.972 | 0.992 |

The small differences varied across runs. These measurements cover
a cached file and include process launch, validation and cleanup.
They establish neither TCP latency nor throughput on physical storage.

## Supported source

```c100
module work;
async i32 delayed(i32 value) #requires(value > 0) #ensures(result == value) {
    await sleep_ticks(2);
    return value;
}
async i32 answer() {
    auto job = delayed(21);
    scope {
        auto left = spawn job;
        auto right = spawn delayed(21);
        return await left + await right;
    }
}
```

Calling an async function directly or through a callback creates a cold
task. The call evaluates arguments by value and checks preconditions
before returning a handle. Body statements wait for a poll. Postconditions run before
result delivery and refer to the entry values of parameters. Use data
parameters and results, including arrays, records, enums, `Option` and
`Result`. An async function can also return `void`.

- Use `auto` for local handles. Await a cold task once or transfer it to
  `spawn` inside `scope`. Await every resulting join exactly once on every
  normal path. A cancellation request leaves this obligation in force.
  Handles cannot be copied, stored in arrays or records, captured or
  returned. Both sides of a reachable branch join must agree on which
  handles remain live. Loop backedges preserve the incoming set.
- You can nest `await` in arithmetic, comparisons, casts, short-circuit
  conditions, calls, array and record literals, and tagged values. For
  example, `return await f(await g());` waits for `g` before creating the
  task for `f`. Write `(await read_byte())?` to propagate a missing result.
  Completed operands retain their values across each suspension. Side
  effects run once in source order. A skipped operand creates no task.
- Use these expressions in local initializers, returns, `match` scrutinees,
  `if` and `while` conditions, `#check` and expression statements.
  A reserved destination, subscript or view bound cannot span a suspension.
  Compute the result in a fresh local before assigning it or using it
  as an index.
- Other cold or spawned handles may survive suspension. A live owner,
  borrowed slice, shared or mutable pointer, borrowed callback or active
  arena cannot. This includes earlier arguments of an unfinished call.
  For example, `consume(move p, await id(1))` would hold the owner while
  waiting. A synchronous `release(move p)` that frees the owner and
  returns an integer may complete before a later `+ await id(1)`.
- An async function can create and call [synchronous lambdas](seed-lambdas.md).
  A thin function pointer or a local closure containing only owned value
  copies may survive suspension. Each local copy of a closure counts its
  full environment toward the 8192-word frame limit. A capture by reference
  or a copied shared pointer or slice must reach its last use on the
  current path before the poll. This includes uses through closure
  copies. A sibling branch can still use the loan if the suspending
  branch returns. A loop backedge can reach an earlier read again.
  For example, a loan used in the loop condition can end before
  `await yield_now(); break;`, but remains live across a `continue`.
  The generated C code omits loan bindings from frame saves.
- In `f(await work())` the callee has already been evaluated. This form is
  valid for a thin function. A capturing closure would keep its environment
  address live while waiting, even with only value captures. Bind the
  result of `await work()` first, then call the closure. Lambda bodies
  remain synchronous and cannot themselves use `await`.
- Use `await yield_now()` to requeue the current task, `await sleep_ticks(n)`
  for a virtual `u32` delay and `await read_byte()` for an `Option<u8>`.
  `request_cancel(join)` is idempotent. A sleeping child wakes and can
  observe `cancelled()`. A cancelled read returns `None` without consuming
  a byte. Cancellation does not force a particular return value.

The executor runs ready tasks in FIFO order. Timers use virtual time and
wake in registration order for equal deadlines. Awaiting a completed child
continues immediately. A task that never yields can starve other tasks.
No progress or termination proof is inferred for an async function.

## Proofs after suspension

A local `#prove` in an async function can use private scalar values in a
straight-line sequence, including nested scopes. The seed remembers the
write that each initializer observed. For instance, the following
assertions distinguish the caller's current local from the argument that
the task captured before the assignment.

```c100
module resume;
async i32 inc(i32 x) #requires(x==41) #ensures(result==x+1) {
    await yield_now();
    return x+1;
}
async i32 answer() {
    i32 x=41;
    auto cold=inc(x);
    x=0;
    scope {
        auto child=spawn cold;
        await sleep_ticks(4);
        i32 y=await child;
        #prove(x==0);
        #prove(y==42);
        return y;
    }
}
```

A direct task can pass through named handles and `spawn`. Its result
becomes available to the proof only after successful `await`. The seed
checks the captured argument values against all creation clauses and
uses one explicit equality between `result` and a scalar expression.
The worker can be declared later. Its return expression alone conveys
no result fact. A failing runtime postcondition traps before delivery,
including when the parent proved a claim about the normal continuation.

The proof evaluator supports Booleans, nonnegative integer values up to
`4294967295`, comparisons and checked addition or subtraction within
the original type. It can also reuse an exact integer comparison from
a precondition on unchanged parameters. Entry assumptions need a witness
from the existing finite feasibility check. Each async function has a
50,000-step budget with at most 48 levels of recursion.

A preceding branch, loop, match or pointer use, an indirect worker,
unknown values such as cancellation observations, or unsupported
reasoning can prevent a proof. The compiler rejects an unresolved
`#prove` with E0700 and a known false assertion with E0701. It keeps
all ordinary runtime guards. Async `#decreases` remains unsupported
and `#terminates` is invalid for async functions.

## Named async callbacks

Use an `async fn` type alias to choose a worker at runtime. The callback
is a copyable thin pointer. Calling it creates a separate single-use task.
Reassigning the callback leaves previously created tasks unchanged.

```c100
module pipeline;
type Step = async fn(i32) -> i32 #effects(suspend);
async i32 increment(i32 x) {
    await yield_now();
    return x + 1;
}
async i32 twice(i32 x) { return x * 2; }
#effects(alloc,suspend)
async i32 answer() {
    Step op = increment;
    auto pending = op(20);
    op = twice;
    i32 value = await pending;
    return await op(value);
}
```

The example returns 42. The seed also supports imported aliases, inferred
`auto` slots, record fields and fixed arrays of callbacks. Named functions
can take and return thin pointers, including across suspension. Use a
declared alias or write the signature directly on a local or function
parameter. For example, `async fn(i32) -> i32 #effects(suspend) op = increment;`
is equivalent to the `Step op` declaration above. Inline signatures use
the same rules for effects and contracts as aliases. An async callback can
take or return a thin function, including another async constructor.
Use named aliases for the nested signatures.

```c100
type Task=async fn(i32)->i32 #effects(suspend);
type Forward=async fn(Task)->Task;
async Task hold(Task f){await yield_now();return f;}
```

Calling `hold` copies the selected constructor into the new task.
Reassigning the original variable while the task is suspended cannot
change which function it returns. The nested calling convention,
effects and contracts are still checked. A thin pointer carries no
borrowed environment. Async signatures exclude borrowed parameters
and results, owners, `fn_ref` and `#terminates`.

Assignments require the same async calling convention, parameter and
result types, and matching contracts after renaming parameters by position.
The target checks its own preconditions at task creation and its
postconditions before delivering the result. A named implementation can
fill a slot if its inferred effects fit. A copied slot must satisfy the
destination using its declared bound. Indirect calls charge that declared
bound even when the last assigned function happens to do less. An
unannotated slot allows unknown effects. Task creation additionally costs
`alloc`, awaiting costs `suspend`, and spawning costs `spawn`.

## C99 boundary

The seed emits a cold constructor and a poll function for each async
function. Async callbacks point to the constructor with its exact C
parameter types and a `uint64_t` task handle result. The checker retains
the logical result type for delivery through `await`. The constructor
initializes frame storage. Each suspension saves state for the next poll.
A pending await stores the child's result in the waiting parent's frame.
Up to 30 task handle declarations can share a lexical scope, including
enclosing bindings. Consumption does not free a declaration slot until
block exit. The frame limit is 8,192 words including the original
arguments, saved locals, completed operands and a pending result.
Each suspension reuses space after the original arguments. Only operands
still needed by the enclosing expression occupy slots. The seed can reject
a large frame even when only a few locals are used after resumption.
The shared runtime owns task storage,
timers, input and unwinding. Traps end execution with status 101 and
report the code and source byte range on standard error.

To inspect and compile the generated C directly, use the matching seed
header, runtime headers and runtime objects from the same build.

```sh
build/stage3 emit-c examples/async.c100 --async answer > build/answer.c
clang -std=c99 -D_XOPEN_SOURCE=700 -DC100_ASYNC -iquote runtime \
  -include compiler/seed_rt.h build/answer.c build/task.o build/runtime.o \
  -o build/answer
```

For a synchronous entry in a module graph containing async declarations,
link `build/shared.o` in place of `build/runtime.o`. The seed's `build`
command selects these inputs automatically. Host-bridge builds cannot
use the task runtime.

## Regression coverage

After bootstrapping, run `python3 tools/test_seed_async.py`. The suite
checks the six async examples, imported stream decoding, guarded cold
calls, cancellation, timer order, loop and branch exits, rejected escapes,
entry selection and preservation of prior outputs on failure. It compares
generated C across seed stages and compares execution at both optimization
levels against stage zero. These comparisons exercise the independently
generated task code. A scheduler bug shared by all four compilers could
still produce matching executions.

Run `python3 tools/test_seed_async_callbacks.py` for cross-stage callback
execution, typed C99 emission, signature and effect rejection, and guard
trap locations. It also checks that an alias-only synchronous program can
build without the task runtime.

Run `python3 tools/test_seed_async_expressions.py` for nested awaits,
typed intermediate values, short-circuit evaluation, exact trap spans,
ownership checks and the frame size boundary. The generated polls for
representative cases also run under `python3 tools/test_seed_sanitize.py`.

Run `python3 tools/test_task_fifo.py` to compare against a separate
Python queue model. It varies parent and child delays, cancellation and
join order across 512 cases. For full, partial and empty input, the test
compares every interpreter dispatch, virtual clock, cancellation count
and input cursor. It checks the weighted sums of both children's results
in the interpreter and each native build.
