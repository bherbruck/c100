# Proof certificates and numerical correctness

[Addendum 003](../spec/C100-Addendum-003.md) tracks six milestones.
Each replay selects one function. A [build](build-certificates.md#requiring-several-functions-together) or [live update](live-certificates.md#several-required-functions) can require up to 16 independent replays together. The [coverage matrix](certificate-coverage.md)
lists the supported rule families. A successful replay establishes the claims in
the selected rule's `checked` array. Whole-program
certification remains open.

## Implementation checklist

| Milestone | Evidence in this tree | Remaining work |
| --- | --- | --- |
| P0 · Versioned coverage | [Symbolic inventory](proof-inventory.md) and [consistency tests](../tools/test_inventory.py) account for generated obligations and potential sites, unsupported checks, timeouts and omitted domains. Bounded formula graphs expose predicates and path assumptions, with explicit omissions. | Extend coverage with each new domain. Report-local IDs cannot identify reusable proofs. |
| P1 · Integer replay | [C100 kernel](../tools/cert.c100), [goal reconstruction](../bootstrap/certificate.c) and [adversarial tests](../tools/test_certificate.py) cover midpoint range, subtraction, division and addition. [Affine replay](affine-certificate.md) checks every intermediate and result bound for straight-line signed and unsigned sums and differences with a concrete entry witness. | Extend arithmetic to more variables, widths and operations. |
| P2 · Strict floating point | [Word comparisons](float-testing.md) across the integer evaluator, interpreter, LLVM at O0 and O2, plus [seed checks](seed-float.md). | Hosted Linux x86-64 only. |
| P3 · Rounding and error bounds | [Typed product enclosure and exact refutations](float-proofs.md) for the product and increment examples, plus [fused and separate multiply-add](multiply-add-proofs.md). | Generalize beyond these fixed claims. |
| P4 · Reuse and publication | [Cached lemmas](proof-cache.md) require exact matching and fresh replay. [Ordinary builds](build-certificates.md) can require evidence even on cache hits. [Live publication](live-certificates.md) rejects stale and invalid candidates, including after [background replay](live-certificates.md#background-replay). [Watched sessions](live-certificates.md#schedule-proof-work-on-save) schedule replay on save. [Integer measurements](../bench/certificate-results.md) and the [imported product benchmark](../bench/numerical_proofs.py) separate construction and replay. | Extend [imported range proofs](call-certificate.md) to more contracts. Broader proof composition remains open. |
| P5 · Domain coverage | The [matrix checker](../tools/test_certificate_matrix.py) exercises every registered rule, including older evidence and [numerical dependencies](numerical-dependencies.md). [Guarded byte windows](window-certificate.md) prove exact literal recognition and universal membership over subranges. [Positional sums](fold-certificate.md) check exact byte weights, mapped windows and tight bounds. [Byte prefix scans](prefix-certificate.md) replay a predicate and prove the first rejected position or exhaustion. [Byte conversions](map-certificate.md) establish every returned byte or typed error and support exact table pins. The [byte predicate rule](predicate-certificate.md) checks the complete accepted set including direct calls and supports an exact expected set. The [integer order rule](order-certificate.md) covers all three return paths in clamp. [Selection rules](certificate-coverage.md) cover extrema and Boolean selection with generated adversarial cases. [Slice induction](scan-certificate.md) proves the first match or absence and scan termination. [Bisection](bisect-certificate.md) checks both loop updates, arithmetic, indexing, progress and the exit bound. It proves the first qualifying position on nondecreasing input. [Mutable fill](fill-certificate.md) checks write safety, the value stored and exact coverage. [Slice comparison](compare-certificate.md) proves lexicographic order from the first difference or exhaustion. [Slice equality](equal-certificate.md) composes the bound comparison theorem with a Boolean test. [Byte partitions](byte-certificate.md) check classifier ranges on every byte. [Byte readers](read-certificate.md) prove offset errors, access safety and decoded values. [Byte writers](write-certificate.md) prove exact stores, return offsets and unchanged memory on both errors. | Extend the [uncovered domains](certificate-coverage.md#uncovered-obligations) and test each new family. |

## Replay coverage

These rows describe the independent checker. Normal program checks still
run on a build with required replay. A successful row covers only the
declared function and claims. The [inventory](proof-inventory.md) records
ordinary symbolic obligations separately.

| Rule or domain | Positive evidence | Adversarial evidence or gap |
| --- | --- | --- |
| Checked sums and differences | [Bounded affine formulas](affine-certificate.md) with signed and unsigned operands | [Generated and adversarial cases](../tools/test_affine_certificate.py) include vacuous inputs and overflow hidden by cancellation. |
| Unsigned arithmetic and integer division | [Midpoint](../examples/midpoint.c100) on ordered arguments | [Mutated premises, coefficients, forward references and divisors](../tools/test_certificate.py) fail replay. |
| Integer comparisons and branch selection | [Clamp](../std/math.c100) under ordered bounds, including equal bounds | [Changed exits, conditions and rank rows](../tools/test_order_certificate.py) fail replay. |
| Integer extrema | [Minimum and maximum](certificate-coverage.md) with all three order classes | [Modified exits and rank witnesses](../tools/test_selection_certificate.py) fail replay. |
| Boolean expressions | [Standard selector](../std/core.c100) on both flag values | [Changed arguments, binders and postconditions](../tools/test_selection_certificate.py) fail replay. No general Boolean derivations. |
| Byte folds | [Positional sums and mapped windows](fold-certificate.md) over two to four bytes | [Permutation and composition tests](../tools/test_fold_certificate.py) reject forged coefficients, unsafe offsets and stale child proofs. |
| Byte windows | [Exact literals and allowed byte sets](window-certificate.md) for guarded HTTP method and text recognizers | [Window regressions](../tools/test_window_certificate.py) reject changed guard order, wrong displacements and forged membership. |
| Byte prefixes | [JSON digits and HTTP whitespace](prefix-certificate.md) stop at the first rejected byte or the end. | [Loop and dependency cases](../tools/test_prefix_certificate.py) reject forged entry and step proofs, stale masks and wrong start policies. |
| Byte predicates | [JSON and HTTP predicates](predicate-certificate.md) on all 256 inputs | [Dependency and exact-set regressions](../tools/test_predicate_certificate.py) reject forged answers, stale claims and valid replacement proofs with the wrong set. |
| Byte conversions | [Checked byte and tagged maps](map-certificate.md) on all 256 inputs | [Output and enum regressions](../tools/test_map_certificate.py) reject overflowing arithmetic, stale error declarations and wrong tables. |
| Byte classifiers | [width](byte-certificate.md) on all 256 inputs | [Changed cuts and forged out-of-range traces](../tools/test_byte_certificate.py) fail replay. |
| Typed byte readers | [16-bit and 32-bit reads](read-certificate.md) check both error paths, offsets, arithmetic and byte order. | [Changed variants, guards and digit weights](../tools/test_read_certificate.py) fail replay. |
| Typed byte writers | [16-bit and 32-bit writes](write-certificate.md) check both error frames, byte order, exact coverage and the next offset. | [Changed stores, divisors, frames and results](../tools/test_write_certificate.py) fail replay. |
| Memory and ownership | [Shared slice scan](scan-certificate.md) and [slice bisection](bisect-certificate.md) check the read index. [Mutable fill](fill-certificate.md) checks a write at each index. | [Forged store and coverage evidence](../tools/test_fill_certificate.py) fails replay. Replay does not check caller initialization, moves or loan validity. |
| Two shared slices | [Lexicographic comparison](compare-certificate.md) checks both reads, progress, the first difference and all exhaustion cases. | [Forged ordering and swapped slice proofs](../tools/test_compare_certificate.py) fail replay. |
| Slice equality | [Equality replay](equal-certificate.md) uses the comparison’s full order theorem to check length and content agreement. | [Forged calls and stale dependencies](../tools/test_equal_certificate.py) fail replay. |
| Calls and loops | [Scan induction](scan-certificate.md) checks the invariant, strict decrease and termination. | [Ordered calls](call-certificate.md) use verified callee ranges. General substitution and loop replay remain open. |
| Floating point | [IEEE product](float-proofs.md) on bounded inputs | [Product tests](../tools/test_float_proofs.py) replay a counterexample for an overly tight error bound. |
| Floating point | [Multiply-add](multiply-add-proofs.md) with one or two roundings | [Enclosure tests](../tools/test_float_madd.py) reject a change from fused to separate operations. |
| Numerical calls | [Imported product and final sum](numerical-dependencies.md) | [Dependency tests](../tools/test_float_dependencies.py) reject a swapped argument, forged helper proof and stale caller evidence. |
| Tasks and resources | None | No scheduling, cancellation or storage proofs. |
| Domain libraries | [find_byte](scan-certificate.md) first match or absence, [lower_bound](bisect-certificate.md) safety and conditional first position, [fill](fill-certificate.md) write coverage, [compare](compare-certificate.md) lexicographic order, [equal](equal-certificate.md) slice equality | Caller-side sortedness, geometry and approximation remain outside these proofs. |

## Issue and replay a certificate

Run from a trusted installation. Neither command needs an external
solver, Clang, Python or Make.

```sh
build/c100 prove examples/midpoint.c100 --strict --json
build/c100 prove examples/midpoint.c100 --certify midpoint -o build/midpoint.cert --json
build/c100 replay-proof examples/midpoint.c100 midpoint build/midpoint.cert --json
```

The first command is ordinary symbolic verification. The second enforces
mandatory checks on the project, constructs evidence for the named root
function, replays it and atomically replaces the output only on success.
Add `--strict` to require the ordinary strict checks as well. A certificate
request cannot be combined with exhaustive enumeration or a symbolic
time budget. Both evidence commands accept `--root DIR` and `--locked PATH`.

The third command runs in a fresh process. It type-checks the source,
reconstructs the selected function's proposition and checks the supplied
evidence. It skips symbolic search on the target. Replay can succeed even
if an unrelated mandatory theorem fails, so a build must still run its
normal publication gates. Neither command publishes live code or removes guards. Use
[`--require-cert`](live-certificates.md) to gate live publication or [require evidence for check, run and build](build-certificates.md). Use
[`--proof-cache`](proof-cache.md) to reuse a checked derivation.

A successful report identifies the checked goals, function span and trust
boundary. Exit 1 covers rejected source, unsupported theorems and invalid
proofs. Exit 2 covers bad options, I/O and checker failures. A missing
artifact and a malformed proof therefore have different outcomes.

The [standalone stream compiler](seed-certificates.md) can issue and
replay the same ordered quotient artifacts from one source file. Both
stream commands enforce the ordinary mandatory checks.

## Checked unsigned quotient proposition

The complete body must return `x + (y - x) / K`. The only precondition
is `x <= y` and the postcondition is `x <= result && result <= y`. Inputs
and return share one of `u8`, `u16` or `u32`. The divisor is a positive
literal fitting that type and a signed 32-bit integer. The ordered pair
(0, 0) witnesses the entry domain. The rule excludes other statements,
extra clauses, signed arithmetic, generic instances and asynchronous
functions. It uses checked parameter identities, so consistently renaming
the two binders preserves the proposition.

Put U equal to the type maximum and Q equal to the integer quotient.
Each line below denotes a nonnegative integer form. The first five
premises follow from the type bounds and the entry guard.

| ID | Form | Justification |
| --- | --- | --- |
| 1–5 | X, U−X, Y, U−Y, Y−X | Unsigned types and the ordered inputs |
| 8 | U−Y+X | 4 + 1. Together with 5 this bounds the subtraction. |
| 6–7 | Q, Y−X−KQ | Nonnegative floor division by a positive integer, after 8 |
| 9 | Y−X−Q | 7 + (K−1) × 6 |
| 10 | U−Q | 8 + 9 |
| 11 | X+Q | 1 + 6 |
| 12 | U−X−Q | 4 + 9 |

Facts 11 and 12 bound the addition. Facts 6 and 9 establish the two
postcondition inequalities. The kernel compares all four coefficients
of each linear combination. It checks references and weights before
arithmetic and rejects a future dependency even with zero weight.
Coefficients and multipliers have magnitude at most 2³¹−1. The sum of
two products fits a signed 64-bit integer.

## Artifact and trust boundary

The v1 artifact is at most 8 KiB. Its exact header binds the target, rule,
module, function, type, premise, expression, conclusion, goals and two
versioned rule dependencies. Quotient evidence has five ordered
`lin` rows for goals 8 through 12. Each contains two pairs of earlier fact
IDs and nonnegative coefficients in canonical decimal. Unknown rules,
leading zeros, missing rows, trailing bytes and altered references fail.
[Affine arithmetic](affine-certificate.md) uses an entry witness, two
rows per checked operation and one through four result inequalities.
The [clamp rule](order-certificate.md) uses eight exit rows.
[Extrema and Boolean selectors](certificate-coverage.md) require three
or two rows respectively. [Slice scans](scan-certificate.md) use fifteen rows for bounds, prefix
induction and first match or absence. The original eight-row scan
certificates replay only their original safety and termination claims,
including the result bounds.
[Bisection](bisect-certificate.md) uses thirteen unconditional safety
rows. The v2 rule adds sixteen rows for the conditional result theorem.
[Mutable fills](fill-certificate.md) use seven linear identities and five interval rows.
[Slice comparisons](compare-certificate.md) use fourteen linear identities and six order rows.
[Slice equality](equal-certificate.md) includes a comparison proof followed by a substitution row and five cases.
[Byte readers](read-certificate.md) use 13 or 19 guard, position and digit rows.
[Byte writers](write-certificate.md) use 21 or 29 guard, position, digit and frame rows.
[Byte classifiers](byte-certificate.md) use two through eight interval rows.
[Byte predicates](predicate-certificate.md) use four truth table rows per reachable predicate.
[Byte conversions](map-certificate.md) use 22 rows of packed output codes.
[Byte prefixes](prefix-certificate.md) add 20 scan rows to a predicate proof graph.
[Byte folds](fold-certificate.md) require two rows per input. Mapped folds add 20 to 22 caller rows after both dependencies.
[Guarded byte windows](window-certificate.md) use 14 to 29 literal rows or 24 membership rows plus any predicate dependencies.
Source locations are reconstructed on each invocation.

The trusted components are the installed frontend and binding checks,
the C99 goal extractor and input adapter, the installed C100 kernel and
its interpreter and the stated arithmetic, order, slice and induction rules. The evidence
supplies no axioms. This does not verify the compiler, machine code,
ownership, the caller in `main`, any unrelated function or platform behavior.
