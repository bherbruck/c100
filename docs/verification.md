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
  Multiplication by small constants and bounds on nonnegative quotients
  and remainders are supported. General nonlinear reasoning is incomplete.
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
format, the recorded target, VM profile and a matching revision. ABI 4
adds input queues and read spans to the cooperative task runtime. Regenerate witnesses
from earlier builds because coverage, path and fuel counts can change. A revision or
path fingerprint is a diagnostic aid, never a trust boundary.

Run `python3 tools/test_proof.py build/c100` for the integration suite.
It also compares invariant failures in native builds at both optimization
levels, so this final command requires Clang.
