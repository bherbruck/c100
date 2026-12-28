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
        i32 a = await left;
        i32 b = await right;
        return a + b;
    }
}
```

A direct call to a named async function creates a cold task. The call
evaluates arguments by value and checks preconditions before returning
a handle. Body statements wait for a poll. Postconditions run before
result delivery and refer to the entry values of parameters. Use data
parameters and results, including arrays, records, enums, `Option` and
`Result`. An async function can also return `void`.

- Use `auto` for local handles. Await a cold task once or transfer it to
  `spawn` inside `scope`. Await every resulting join exactly once on every
  normal path. A cancellation request leaves this obligation in force.
  Handles cannot be copied, stored in arrays or records, captured or
  returned. Both sides of a reachable branch join must agree on which
  handles remain live. Loop backedges preserve the incoming set.
- A suspension can be the initializer of a new local, the expression of a
  `return`, the scrutinee of a `match`, or a statement for a void operation.
  Split arithmetic and calls into steps as in the example. Write
  `(await read_byte())?` to propagate a missing result. The seed rejects
  `return await left + await right;` and `return await f(await g());`.
  Assigning an awaited result directly to an existing place also leaves
  a reserved destination across suspension and fails the lifetime check.
- Other cold or spawned handles may survive suspension. A live owner,
  borrowed slice, shared or mutable pointer, borrowed callback or active
  arena cannot. Async function types, indirect async calls and lambdas
  inside async bodies are outside this profile. Prefer named direct calls, including imported functions.
- Use `await yield_now()` to requeue the current task, `await sleep_ticks(n)`
  for a virtual `u32` delay and `await read_byte()` for an `Option<u8>`.
  `request_cancel(join)` is idempotent. A sleeping child wakes and can
  observe `cancelled()`. A cancelled read returns `None` without consuming
  a byte. Cancellation does not force a particular return value.

The executor runs ready tasks in FIFO order. Timers use virtual time and
wake in registration order for equal deadlines. Awaiting a completed child
continues immediately. A task that never yields can starve other tasks.
No progress or termination proof is inferred for an async function.

## Native boundary

The seed emits a cold constructor and a poll function for each async
function. The constructor initializes frame storage. Each suspension
saves state for the next poll. A pending await stores the child's result
in the waiting parent's frame. Up to 30 task handle declarations can share a lexical scope, including
enclosing bindings. Consumption does not free a declaration slot until
block exit. The frame limit is 8,192 words including the original
arguments, saved locals and a pending result. The seed can reject a
large frame even when only a few locals are used after resumption.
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
checks the four async examples, imported stream decoding, guarded cold
calls, cancellation, timer order, loop and branch exits, rejected escapes,
entry selection and preservation of prior outputs on failure. It compares
generated C across seed stages and compares execution at both optimization
levels against stage zero. These comparisons exercise the independently
generated task code. A scheduler bug shared by all four compilers could
still produce matching executions.

Run `python3 tools/test_task_fifo.py` to compare against a separate
Python queue model. It varies parent and child delays, cancellation and
join order across 512 cases. For full, partial and empty input, the test
compares every interpreter dispatch, virtual clock, cancellation count
and input cursor. It checks the weighted sums of both children's results
in the interpreter and each native build.
