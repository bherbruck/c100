# Compiler and live development design

## Ownership of the pipeline

Keep one implementation of language semantics. CLI, daemon, LSP, MCP, tests and verification request the same versioned queries. A fresh process must be able to reproduce every daemon result. Start with in-process calls. Introduce IPC only when there is measurable state worth keeping.

| Layer | Produces | May depend on |
|---|---|---|
| base | Buffers, interned names, spans, checked sizes, diagnostics | Host adapter |
| syntax | Tokens, per-declaration trees, error nodes | base |
| resolve | Symbol IDs and import graph | syntax |
| sema | Typed bodies, signatures, effects | resolve |
| ir | Control flow, places, loans and assertions | sema |
| analysis | Ownership verdicts, ranges, obligations | ir |
| lower | Checked scalar SSA, explicit guards and trap edges | ir, analysis |
| interp, llvm | Executable behavior or textual IR | lower |
| query | Immutable snapshots, dependency recording, reuse | base |
| driver | Scheduling, caching, command policy | All via interfaces |

Represent IDs as typed indices into arenas owned by a snapshot. Persistent keys use module, declaration kind and name. Separate body identity from signature, contract, effect, layout and dependency fingerprints. Never serialize addresses or source-order indices as persistent identities. Use source byte spans with a separate line map. Retain origin spans through lowering. Dump deterministic text at each boundary. No frontend data structures in backend interfaces.

## Checking before emission

Lower structured statements to blocks with typed block parameters, explicit branches, calls and terminators. Keep addressable places for borrow analysis. Validate block arguments, types, dominance, initialization and terminators. At a branch merge intersect established facts. Run forward resource flow and backward loan liveness to a fixed point. Reject resource conflicts before code generation. Promote eligible locals to SSA after those checks. A guard dominates the dangerous operation on every path.

For midpoint(a,b) under a <= b, infer 0 <= b-a <= MAX-a in mathematical integers. The half is bounded by the difference. The final addition fits and the result lies in [a,b]. A simple interval pass can miss this correlation. Retain guards until a relational proof succeeds. A proof engine must reason about each machine operation's domain, including intermediates.

Use a checked IR interpreter as the reference execution engine. Backend differential tests compare return values, trap kinds and observable effects. For native output emit a .ll file, invoke a configured Clang executable with an argument vector and capture diagnostics. Keep per-build temporary paths private and publish finished binaries atomically. Record target triple, data layout, toolchain version and options. No LLVM library linkage in the core. Initially use one module and compare -O0 with -O2. Add object caching by dependency group after profiling.

Arithmetic lowering must preserve checked behavior. Use overflow-producing operations and branch on their flags. Guard division before executing it. Never speculate invalid memory accesses. Avoid unsupported assumptions about pointer aliasing, overflow, in-bounds offsets and unreachable paths. Verify emitted IR with the selected toolchain. A passing IR verifier alone cannot establish semantic equivalence.

## Incremental work

A query records the exact keys it reads and the corresponding output fingerprints. On edit, relex from a known lexical boundary until tokens and lexer state converge. Fall back to a full file parse on unbalanced edits. Reuse matching declarations. Recompute dirty inputs lazily and stop propagating when observed outputs are unchanged. Include compiler semantics version, configuration, target and runtime ABI in persistent cache namespaces. Handle collisions by checking canonical inputs. Never accept untrusted cached proofs without validation.

| Edit | Expected invalidation |
|---|---|
| Whitespace only | Spans and presentation, preserve semantics |
| Private body, identical interface | Body, its proofs, tests, inliners and specializations using its body |
| Contract or effect change | Callers consuming that summary and dependent proof entries |
| Field layout change | Layout users, ABI records, live-state compatibility |
| Removed import or new binding | Positive and negative resolution lookups |
| Changed proof premises | All results depending on those premises |

Snapshot isolation matters for agents. Edits carry a base revision. Reject stale writes with the current revision. Coalesce repeated edits, cancel superseded work and discard late results from older revisions. Publish only a complete checked generation. Keep previous diagnostics labeled with their revision. For every incremental test compare against an empty-cache build of the same source.

## Live sessions

First run a persistent interpreter. Stable function slots point to generation-specific bodies. For the first version patch at a quiescent point between top-level invocations. Validate a candidate in isolation. Compare signatures, contracts, effects, captured environments, reachable data layouts and runtime ABI. If any are incompatible, refuse the patch and explain the required restart. Atomically publish the full slot table or none of it. Existing function values resolve by slot. Never recycle a removed slot while a handle survives.

Preserve a typed host-owned state root between invocations. Connection failures, timeouts or failed mandatory proofs leave the prior generation callable. Rolling back code cannot reverse external I/O or prior mutations. Exercise candidate behavior against isolated copied inputs. Do not copy owners bytewise. Later add native shared objects with generation pinning and stable thunks. Retire old images only after all frames, closures and foreign callbacks are gone. Defer schema migration until state ownership and rollback are specified.

## Verification and fuzzing

Assign each obligation a stable origin, path condition, predicate and dependency set. First handle constants, integer ranges and dominating checks. Extend to relational facts. Track proved, refuted, unknown and pending independently of enforcement mode (static, guarded, blocked). Reject escaping loans and unresolved mandatory proofs synchronously before publication. Optional expensive proofs may remove guards in a later generation. Keep timeouts explicit. No solver on the bootstrap path. Future solver or Lean integrations must document the translation and trusted assumptions.

Generate inputs from parameter types, starting with extrema, zero, one, near-boundary pairs and prior failures. Enforce input preconditions before exercising the target. Record rejected samples and report vacuous runs. Separately test that invalid external inputs trap at entry. Fuzz pure functions first in a fuel- and memory-limited interpreter. Never run arbitrary foreign effects in the daemon. Supply explicit fixtures for I/O. Mutate coverage-increasing inputs, shrink witnesses while preserving preconditions and failure kind, then persist source revision, target, function ID, seed, arguments, limits and path. Replay deterministically. Keep tool failures distinct from program failures. Fuzz the compiler itself with malformed source and randomized incremental edits too.

## Interfaces

Target commands are check, build, run, test, live, prove, fuzz, replay, status, fmt, doc, lsp and mcp. Only expose implemented capabilities. Use a versioned JSON envelope on stdout with logs on stderr. CLI exits 0 on success, 1 on source rejection, 2 on invocation or tool failure. Run propagates the child status. Standalone traps emit a code to stderr. Distinguish a normal return of 101 from a trap using that record.

```json
{"schema":1,"revision":"r17","ok":false,"diagnostics":[{"code":"E0301","severity":"error","file":"demo.c100","start":19,"end":20,"message":"Unknown name x"}]}
```

Spans are zero-based half-open UTF-8 byte offsets relative to each original input. Sort by file, start, end and code. Use related spans for borrow origins and consuming operations. Add optional fields for symbols, predicates, witnesses and suggested edits with expected revisions. LSP translates to negotiated editor coordinates. Agent operations should expose references, effects, ownership paths, dependent obligations and replay, with identical IDs across interfaces. Start MCP read-only. Keep writes explicit and revision-checked.
