# Cooperative tasks in the self-hosted compiler

Stages 1–3 check and compile a subset of [cooperative tasks](tasks.md).
The seed checks C100 source and emits C99. The native executable uses the
same [scheduler](../runtime/task.c) as the stage-zero interpreter and LLVM
backend. Execution is single-threaded on Linux x86-64.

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
  Lambdas inside async bodies remain outside this profile.
- Use `await yield_now()` to requeue the current task, `await sleep_ticks(n)`
  for a virtual `u32` delay and `await read_byte()` for an `Option<u8>`.
  `request_cancel(join)` is idempotent. A sleeping child wakes and can
  observe `cancelled()`. A cancelled read returns `None` without consuming
  a byte. Cancellation does not force a particular return value.

The executor runs ready tasks in FIFO order. Timers use virtual time and
wake in registration order for equal deadlines. Awaiting a completed child
continues immediately. A task that never yields can starve other tasks.
No progress or termination proof is inferred for an async function.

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
declared alias for the callback type. Inline `async fn` declarations and
callback aliases taking or returning another function directly remain
outside this profile. Async signatures exclude borrowed parameters and
results, owners, `fn_ref` and `#terminates`.

Assignments require the same async calling convention, parameter and
result types, and matching contracts after renaming parameters by position.
The target checks its own preconditions at task creation and its
postconditions before delivering the result. A named implementation can
fill a slot if its inferred effects fit. A copied slot must satisfy the
destination using its declared bound. Indirect calls charge that declared
bound even when the last assigned function happens to do less. An
unannotated slot allows unknown effects. Task creation additionally costs
`alloc`, awaiting costs `suspend`, and spawning costs `spawn`.

## Native boundary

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
