# Verifying a C100 program

[Addendum 003](../spec/C100-Addendum-003.md) defines the [certificate roadmap](certificates.md). See the [symbolic inventory](proof-inventory.md) and [midpoint replay](certificates.md#issue-and-replay-a-certificate) for current coverage. Floating-point verification remains proposed.

Run these commands from the repository root after `make`. The stage-zero
compiler performs verification in-process. These commands need no Clang,
external solver or network access.

## Start with a counterexample

```sh
build/c100 prove examples/faulty_midpoint.c100 --strict --json
build/c100 fuzz examples/faulty_midpoint.c100 midpoint --seed 84 --save build/failure.json
build/c100 replay examples/faulty_midpoint.c100 build/failure.json
build/c100 prove examples/midpoint.c100 --strict --json
```

The first two commands intentionally exit 1. In the faulty definition the
addition can overflow before division. The fuzzer starts with boundary
values and shrinks the overflow to `[1, 4294967295]`. Its mathematical sum
is 2³². Both inputs satisfy `a <= b`. Replay checks the same trap, source
span, coverage bitmap and branch-order fingerprint on the same source
revision. Choose a fresh output path for another run.

In the corrected definition, put `d = b - a`. The entry guard implies
`0 <= d <= UINT32_MAX - a`. For `q = d / 2`, truncation gives
`0 <= q <= d`. Adding `a` proves both that the result fits and that
`a <= a + q <= b`. The verifier establishes these relations for arbitrary
admitted inputs before checking the concrete call in `main`.

## Interpreting a report

`prove FILE` analyzes all functions in the loaded module graph, including
lambdas. Use `--json` for the schema-1 envelope. Each obligation carries
its enclosing module and function, ordinal, originating module, half-open
byte span, source snippet up to 512 bytes, kind, status and enforcement.
The path lists up to 64 recent branch or guard premises as
`[start, end, polarity]`, newest first. The dependency list conservatively
includes the whole module graph. The termination summary counts separately
proved totality claims. Results are synchronous.

| Status | Interpretation |
| --- | --- |
| `proved` | The obligation follows from the current premises. |
| `refuted` | The verifier derived failure under those premises. That path might itself be infeasible. |
| `unknown` | The analysis could not decide the obligation or reached its time budget. |

A successful ordinary command means the program can run with guards.
Inspect `unknown` and `refuted` separately. Runtime guards remain in the
checked IR even when a safety check is marked `static`. Source-level
`#prove` and `#decreases` require static discharge. An unresolved mandatory
obligation blocks checking, building, execution and live publication with
`E0700`. A refuted mandatory obligation gives `E0701`. `--strict` also
blocks on unresolved or refuted safety checks, including arithmetic inside
contracts. Detected infeasible entry conditions appear separately and fail
strict mode.

```sh
build/c100 prove examples/midpoint.c100 --timeout 0 --json
build/c100 prove examples/count.c100 --strict
build/c100 prove examples/count.c100 --timeout 0 --json
```

The first command keeps the guards. The last command exits 1 because a
zero millisecond budget prevents discharging the loop variant and local
theorem. Timeouts measure process CPU time and are checked between proof
steps. Ordinary symbolic verification has no default deadline.

## What the symbolic verifier checks

- Evaluate expressions in source order with distinct terms for successive
  assignments. Split short-circuit expressions and branches. Learn guards
  only on normal continuation. User postconditions refer to entry values.
- Analyze each checked generic instance separately. Templates without a
  concrete instance have no proof result. Reports retain the template
  name and the instance's `firstUse` module and byte span. Follow the active tag and
  payload of a known constructor, or check both possible `match` arms
  for an unknown tag. Each `?` evaluates its operand once. A possible
  failure checks all postconditions against entry parameters, with a
  negative path premise on the propagation expression. The continuing
  path learns the success tag. Calls with propagation stay in their own
  verification context.
- Track owner obligations on both `match` arms and every possible early
  exit from `?`. An owner argument remains pending until all arguments
  finish evaluating. For example, a call like `consume(move p, input?)`
  can abandon the owner on failure and is rejected with `E0500`.
  Propagate before acquiring the owner, or match explicitly and consume
  the owner on both paths. Resource analysis conservatively checks both
  syntactic alternatives even if a proof could rule one out.
- Use signed magnitudes, integer type bounds, dominating comparisons and
  bounded linear elimination. Derivations that exceed the mathematical
  representation, row count, term count or expression budget are discarded.
  [Endpoint checks](../tools/test_interval.py) bound products by all four
  endpoint pairs. Division by a nonzero constant uses truncation toward
  zero and reverses the endpoints for negative divisors. A remainder
  has the dividend's sign or is zero and its magnitude is smaller than
  the divisor's. Division by zero and signed minimum divided by −1 have
  separate obligations. General nonlinear reasoning remains incomplete.
- A direct integer array or slice store preserves the slice length and local scalar
  facts. Each element read gets a fresh value. Writes through pointers and
  calls with external writes still discard potentially aliased bindings.
- Forget potential writes at control-flow joins and loop headers. Check
  loop invariants on entry and on each normal backedge, including
  `continue`. A runtime guard checks the invariant before each loop test.
  `#decreases` requires a safe unsigned expression and strict decrease on
  every reaching backedge.
- For `#terminates`, require proved safety and return contracts, a decreasing
  variant for repeating loops and an acyclic direct call graph. The verifier
  handles annotated callees and can specialize a single side-effect-free
  return expression one level deep. Recursive cycles, unresolved calls,
  allocation and exhausted analysis budgets can block totality. Strict
  safety by itself makes no termination promise.
- Index, view and cast safety are obligations. Imprecise pointer facts,
  indirect calls, dynamic allocation and complex control flow can produce
  unknown results. A borrowed callback uses the declared effect bound
  for potential writes, and its indirect invocation remains an unresolved
  safety obligation. Replaced `io_*` host functions cannot carry verified
  contracts. Native host implementations are trusted outside this model.

## Incremental mandatory checks

`proof_reused` counts functions whose mandatory symbolic checks can use
the previous accepted result. The live compiler first compares the full
interfaces, declarations, constants and contracts across the two programs.
A byte-identical call-free function without a nested lambda keeps its
result. A caller can also reuse its result if the complete graph of calls
meets these conditions.

- All calls resolve directly to synchronous, non-generic functions.
- The caller and every dependency reused its type check. Each declaration
  has the same bytes and inferred effects as its counterpart in the last
  accepted snapshot. The checker compares inferred effects even when the
  declared upper bound stays the same.
- The dependency walk finishes without a cycle or an unsupported edge.
  The walk includes arguments, match arms and dead branches. A depth
  limit on the combined syntax and call walk forces a fresh check.

The verifier uses a per-candidate table to check shared dependencies once.
Changing a leaf invalidates all its callers. A caller can depend on the
leaf's return expression, effects or termination graph. No premises or
arena pointers are carried over to the next generation. The
[regressions](../tools/test_semantic_cache.py) include a diamond, an
imported leaf, a new recursion cycle and a previously true assertion
invalidated by a changed result.

A fresh report, strict run or time-limited check always runs the verifier.
[Required certificates](live-certificates.md) still require independent
replay for every publication. A failed check leaves the previous
generation callable. See the [language server edit](../bench/tool-sessions.md)
for an application with imported proofs.

## Async safety and progress

Run `build/c100 prove examples/async.c100 --json` to inspect suspension
points. The `progress` field counts async functions and syntactic
suspension points. Its status is `unknown`. A safety proof makes no
claim about scheduler fairness, completion or the availability of input.
The compiler rejects `#terminates` on async functions.

Argument evaluation and preconditions happen once at task creation.
A dynamic frame allocation needs a runtime guard. A cold call supplies
no return facts. On normal completion the callee checks postconditions
against its original parameters, including on typed errors returned
via `?`. The caller learns those predicates after awaiting the task or
joining its child. A cancellation request preserves the join obligation.
Each cancellation observation and each input read produces a fresh value
for verification.

After a suspension, the verifier retains facts about private copies and
discards bindings to external state. It checks timer argument arithmetic
and whether the deadline fits the unsigned virtual clock. A positive
delay can leave that obligation unknown because the previous clock value
is unconstrained. Strict mode rejects unresolved checks, including dynamic
frame allocation. Ordinary builds retain their runtime guards. The
[async metadata tests](../tools/test_async_metadata.py) compare proof
reports with interpreter and optimized and unoptimized native execution.

## Optional exhaustive backend

```sh
build/c100 prove examples/finite.c100 --exhaustive product --strict --json
```

`--exhaustive NAME` selects a single `#pure` function with integer or
boolean arguments totaling at most 16 bits. A zero-argument function has
one possible input. This mode first enforces the same mandatory source
proofs as every build. It then enumerates **every bit pattern** and executes
the checked IR, including callees. It can decide small nonlinear examples
outside the symbolic fragment. Only rejection by a target's own entry
requirement excludes an input. An empty admitted domain is `infeasible`.
An ordinary program trap refutes total correctness with its concrete
arguments. Completion of every admitted input proves safety and termination
for this function in the interpreter model, subject to the correctness of
semantic checking, lowering and interpretation. It gives no assurance
about other entry points or native machine code.

Each input gets 100,000 instructions, 128 MiB of VM storage and 512 call
frames. A resource limit or an incomplete enumeration gives `unknown`.
The default CPU deadline is five seconds. Set `--timeout MS` to change it.
Strict mode requires a completed, nonvacuous proof.

The [installed command](direct-dist.md#prove-one-finite-input-domain)
supports the same function selection, verdicts and CPU deadline in
the standalone interpreter. Its resource limits and witness format
belong to that VM. The 128 MiB figure above applies to stage zero.

## Fuzzing and replay

```sh
build/c100 fuzz examples/midpoint.c100 midpoint --runs 500 --seed 84 --fuel 100000
build/c100 fuzz examples/faulty_midpoint.c100 midpoint --from build/failure.json
```

The fuzzer accepts a named `#pure` function with up to 32 integer or boolean
parameters and an integer, boolean or void result. It exercises boundary
pairs, seeded pseudo-random inputs and single-bit mutations of samples
that added branch coverage. The 64-bit coverage map may collide. A finite
fuzz run provides test evidence only.

The [C100 coordinator](../tools/fuzz.c100) chooses the boundary,
mutation and random trials and the order of shrink probes.
[std.fuzz.boundary](../std/fuzz.c100) returns raw bits for a zero-based
trial and parameter index. Pass width 1 for a Boolean or 8, 16, 32 or
64 for an integer. The final flag selects a signed integer. Every pair
of adjacent parameters visits all 49 combinations of seven edge slots
in the first 49 trials. Some slots have equal values. See the
[overflow example](../examples/fuzz.c100).

The C99 adapter runs checked IR, stores coverage and witnesses, and
performs SplitMix64 and bit operations. [Batch measurements](../bench/fuzz.md)
include loading both C100 files. The driver compares both sources again
before reporting or publishing a witness. Replay executes the recorded
arguments directly and does not load the campaign.

The default seed is 1. The default sample count is 1,000 with a limit of
1,000,000. The default instruction allowance is 100,000 per execution and
the maximum is 100,000,000. VM storage and frame limits match the exhaustive
backend. `--from PATH` tries a prior case first. A candidate must retain the
same failure kind and origin through shrinking. The reducer clears bits
from high to low in each argument's magnitude. It can find a smaller
witness without guaranteeing global minimality.

Fuzz and replay print JSON. Exit 0 means a nonvacuous run without failure,
or successful reproduction. Exit 1 means a witness, a vacuous run or a
replay mismatch. Check `status` for `limit` versus `trap`. Exit 2 indicates
an invocation, interpreter or file error. `--save PATH` exclusively creates
a new canonical witness file when a failure occurs. Replay requires that
format, the recorded target, VM profile and a matching revision. Use
canonical decimal integers without extra leading zeros or negative zero.
Trap names include four digits, as in `T0001`. ABI 4
adds input queues and read spans to the cooperative task runtime. Regenerate witnesses
from earlier builds because coverage, path and fuel counts can change. A revision or
path fingerprint is a diagnostic aid, never a trust boundary.

Run `python3 tools/test_proof.py build/c100` for the integration suite.
It also compares invariant failures in native builds at both optimization
levels, so this final command requires Clang.

## Fuzzing a project entry

Use `fuzz --project DIR FUNCTION` to exercise a pure function defined in
`DIR/main.c100`. Use `replay --project DIR WITNESS` to reproduce a saved
trap. The installed [C100 planner](../tools/accept.c100) selects the same
entry and imports as [project checking](acceptance.md#checking-building-and-running-a-project-entry).
The ordinary synchronous `i32 main()` signature must check. The driver
invokes only the selected function in checked IR. It does not run the entry
as a startup step, discover tests, load hooks or launch Clang.

Try a deliberately faulty midpoint in a new directory. The first fuzz
command exits 1 and saves the overflow in `lib`. Both replay commands
exit 0. The last command tries the saved arguments first and exits 1.

```sh
mkdir build/fuzz-demo
cat > build/fuzz-demo/main.c100 <<'EOF'
module demo;
import lib;
#pure u32 midpoint(u32 a,u32 b) #requires(a<=b){return lib.sum(a,b)/2;}
i32 main(){return 0;}
EOF
cat > build/fuzz-demo/lib.c100 <<'EOF'
module lib;
pub #pure u32 sum(u32 a,u32 b){return a+b;}
EOF
PATH='' build/c100 lock --project build/fuzz-demo --entry -o build/fuzz-pins
PATH='' build/c100 fuzz --project build/fuzz-demo midpoint --seed 84 --locked build/fuzz-pins --save build/fuzz-failure.json
PATH='' build/c100 replay --project build/fuzz-demo build/fuzz-failure.json --locked build/fuzz-pins
PATH='' build/c100 replay build/fuzz-demo/main.c100 build/fuzz-failure.json
PATH='' build/c100 fuzz --project build/fuzz-demo midpoint --runs 1 --from build/fuzz-failure.json
```

Pass options after the function or witness. Both commands accept
`--locked LOCKDIR` and repeated [certificate requirements](acceptance.md#entry-certificate-requirements)
of the form `--require-cert FUNCTION[@RULE] ARTIFACT`. The lock is
`LOCKDIR/main.c100.lock`. The lock pins imports and allows entry body
edits. A witness binds the whole source revision, including entry bytes.
Supply the lock and certificate policy on each invocation. The witness
contains neither policy. An ordinary single-file replay checks the same
witness without enforcing project policy.

The existing sample, fuel, shrinking and JSON result rules apply. A
reproduced trap is evidence about that execution. A passing run cannot
establish a universal property. The driver rejects invalid signatures,
failed mandatory proofs, stale dependencies and rejected certificates
before testing. Source or proof diagnostics exit 1. Invocation, I/O and
tool failures exit 2. In either case there is no fuzz result.

Project `--from` and replay inputs must be regular files smaller than
64 KiB with no final symlink. Choose a new `--save` name outside the
supplied lock directory. The driver checks the destination even for a
clean run. It saves only a failing case. It rechecks the project, locks,
proofs, planner and prior witness after evaluation. An observed change
suppresses the result and exits 2. Keep directories trusted and stable
through publication, since independent files can change after their last
check. Saving requires Linux anonymous temporary files (`O_TMPFILE`),
`/proc/self/fd` and hard links. The driver links the finished witness
without replacing any existing file. If the filesystem lacks this support
the save fails with exit 2.

Run `python3 tools/test_project_fuzz.py build/c100` for the offline suite.
