# Reading the symbolic proof inventory

```sh
build/c100 prove examples/midpoint.c100 --strict --json
build/c100 prove examples/midpoint.c100 --timeout 0 --json
```

The first command reports six source sites and nine symbolic obligations. The verifier checks four goals in `midpoint`. In `main` it checks the call's precondition, specializes the three arithmetic checks at the call and checks the assertion. The same three arithmetic sites therefore appear in two proof contexts. With a zero time budget the checks remain unknown and the ordinary command retains the runtime guards.

**A symbolic result supplies no certificate.** This report describes the compiler's [symbolic analysis](verification.md) on the checked syntax tree before lowering. It depends on source loading, elaboration, type checking, path selection, obligation generation and the symbolic engine. It makes no assertion about emitted machine code or external implementations. The replay fields describe only evidence checked during this invocation. They are independent of the command's exit status.

## Version and scope

The outer JSON envelope remains schema 1. Its `revision`, `dependencies`, diagnostics, `obligations`, symbolic counts, termination summary and optional async progress summary keep their meanings. The additional `inventory` object carries `version: 1` and `obligationVersion: 1`. Readers should check both versions before interpreting identifiers or counts.

The selection is `concrete-functions` across the loaded graph. It includes lambdas and checked generic instances. The `templates` list identifies generic definitions whose coverage is limited to instances. Uninstantiated templates have no symbolic result. The inventory is produced only when ordinary symbolic verification runs. A source rejected before verification, an exhaustive enumeration or another proof mode may have a different report. A missing inventory cannot establish an empty set of obligations.

The profile identifies the target, runtime ABI and checked integer semantics. The scope is `typed-ast`. Numeric IDs are local to one report. Compare them within the same revision and invocation only. These IDs and the bounded expression snippets cannot serve as cache keys for proof evidence.

## Joining source sites and obligations

| Record | Interpretation |
| --- | --- |
| `inventory.functions[]` | Each concrete definition has an `id`, source, input and result type summaries, assumptions, exit counts and number of generated obligations. `firstUse` locates a generic specialization. |
| `inventory.sites[]` | A site identifies a checked syntax node and obligation kind. Its `owner` identifies the lexical definition when available. A predicate in a callback type declaration may have no function owner. `operationType` identifies an integer operation's width and signedness. |
| `obligations[]` | Each generated check has a unique `id`. Its `functionId` identifies the analysis context and its `siteId` identifies the source operation. The per-function `ordinal` starts at one. |
| `inventory.siteCounts` | `selected` equals `generated` plus `notGenerated`. Summing each site's numeric `generated` count gives the number of obligation rows. |

Potential sites include checked arithmetic and casts, array and view bounds, allocation, call preconditions, indirect calls, assertions, postconditions, invariants, loop variants, task creation and timer checks. A separate syntax walk retains candidates skipped by path pruning or short-circuiting. Some checks are conditional. For example, awaiting a task generates a target check only if the verifier lost the task's identity. A `not-generated` site has no verdict. It contributes no proof and does not independently change enforcement.

The verifier also emits conditional goals for a failed entry-feasibility check or an unresolved acyclicity check, plus a summary goal for each termination promise. Entries marked `infeasible` have a detected contradiction. `not-established` means there is no positive feasibility evidence in this report. Entry assumptions list the declared preconditions. Multiple preconditions at the same call site produce separate rows with distinct `clause` spans.

Source locations use a module and half-open byte offsets. `path` contains up to 64 recent source premises in reverse order. The parallel `pathOrigins` array locates each premise's module. `pathTruncated` signals earlier source premises beyond this window. The verifier also uses internal facts with no source premise. The report does not serialize the full formulas or derivations.

Function exit counts refer to paths where the verifier reached an explicit return, a possible error propagated by `?`, or fallthrough. Postcondition checks identify the corresponding `exit` and source. Safety checks such as `nonzero divisor` are separate obligations. A proved postcondition alone cannot exclude traps or prove termination. A symbolic refutation can depend on infeasible premises and supplies no concrete execution witness.

## Reading coverage

`inventory.symbolic.total` equals `proved + refuted + unknown`. Each obligation preserves its symbolic `status`. The `analysis` field records how to count it.

| Analysis | Meaning |
| --- | --- |
| `decided` | A symbolic proof or refutation was obtained. |
| `unsupported` | The verifier generated the check without a decision predicate, for example dynamic allocation or an indirect call. |
| `timeout` | The time budget expired for a supported check or its enclosing termination summary. |
| `inconclusive` | The engine reached no decision, including incomplete reasoning, internal limits and dependencies left unresolved. |

The last three counts partition `unknown`. An absent decision predicate takes precedence over timeout. The outer `timeout` flag still reports whether the analysis exhausted its time budget.

`inventory.enforcement` independently counts `static`, `guarded` and `blocked` outcomes. Each row's `mandatory` flag describes the verifier's source-level obligation before applying `--strict`. Runtime safety guards remain in the checked IR. Ordinary symbolic reports set `certificate` to `missing` and `inventory.replay` to `status: "not-run"`, with zero checked and one missing per generated obligation.

`inventory.domains` groups obligations by primary kind. Integer and Boolean reasoning, memory bounds, functions and loops, and tasks and resources each have partial coverage. A check in a library uses the same classification as one in user code. Floating-point and domain-specific library proofs are omitted. The `omitted` list also names ownership and loan evidence, initialized-memory evidence, scheduler progress, peak resource bounds, native code and foreign behavior. Zero generated goals do not establish coverage of a domain. Front-end checks for excluded domains, such as ownership checking, still run where required.
