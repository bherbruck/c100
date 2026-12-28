# Replay coverage for typed C100 functions

A certificate names a single function and the goals reported in its
`checked` array. The [symbolic inventory](proof-inventory.md) and
`prove --strict` remain separate. None of these rules certifies an entire
program or generated machine code.

## Check a module

```sh
PATH='' build/c100 prove std/io.c100 --certificate-coverage --json
```

The report covers all named root source functions, including private
declarations. An uninstantiated generic template contributes one
unsupported row, even when a caller specializes it. Imported functions,
generated instances and anonymous bodies do not contribute separate
rows. A checked dependency can still appear in its caller's evidence.
Each row identifies a source byte range and the same profile, rule,
assumptions and claims as individual certificate issuance. For
`slice-bisect-v2`, read `conditional.checked` only with its stated
input assumption. Top-level `checked` on that row contains only the
unconditional claims.

The driver checks the source graph once. It constructs and replays
each supported proof in memory with the installed C100 tools, sharing
their code and giving each root a fresh derivation graph. A failed
derivation cannot supply a premise for the next function. The scan
never writes evidence or consults the proof cache. It accepts
`--root DIR`, `--locked FILE` and `--strict`. A source or mandatory proof
failure produces the ordinary diagnostics before the scan begins.

The schema 1 report uses scope `root-source-functions`. Read
`summary.checked`, `unsupported`, `rejected` and `failed` alongside
`total`. Top-level `ok` means the scan returned no rejected derivations
or tool failures. A module containing only unsupported functions or
zero functions also exits 0. Rejected evidence sets exit 1. A failure
of the shared checker or constructor sets exit 2 and blocks later rows
from using that tool. Those rows also report tool failure.

Exceeding the 8 KiB artifact cap affects only the selected root. The row
records `failure: "artifact-size-limit"` and `limitBytes: 8192`, counts
toward `failed` and sets exit 2. The scan still checks later independent
roots, including those that use the same checker. Only a row with
`certificate` equal to `checked` carries claims. For a build requiring
specific proofs use [the publication gate](build-certificates.md).

The [independent regression](../tools/test_certificate_coverage.py)
compares the scan with the source index and individual issuance and
replay operations. Of 144 named functions across 22 standard modules,
41 have replayable claims and 103 remain unsupported. All eight
functions in [std.io](../std/io.c100) have replayable claims.

## Coverage matrix

| Rule or domain | Inputs and checked claim | Positive and adversarial cases |
| --- | --- | --- |
| `checked-affine-v1` | [Affine arithmetic](affine-certificate.md) on one or two signed or unsigned 8-, 16- or 32-bit inputs. Check an entry witness, both bounds for every addition and subtraction, and result comparisons. | [Generated arithmetic](../tools/test_affine_certificate.py). Reject infeasible assumptions, unsafe intermediate operations, altered coefficients, stale premises and forged bounds. |
| `ordered-quotient-v1` | Ordered `u8`, `u16`, or `u32` inputs, positive representable divisor up to 2³¹−1. Subtraction and addition fit, division is defined, and the result lies between the inputs. | [Midpoint and alternative divisors](../tools/test_certificate.py). Reject a changed coefficient, forward reference, zero divisor or weakened premise. |
| `branch-selection-v1` | Three integers of one fixed-width type with ordered lower and upper bounds. Check both branches, the final exit and the result range. | [Clamp and generated functions](../tools/test_order_certificate.py). Reject a changed exit, missing rank class or false bound. |
| `integer-minimum-v1` | Two integers of one fixed-width type. The result equals an input and is no greater than either input. | [Minimum tests](../tools/test_selection_certificate.py). Reject swapped returns and an incorrect binder on equal inputs. |
| `integer-maximum-v1` | Two integers of one fixed-width type. The result equals an input and is no less than either input. | [Maximum tests](../tools/test_selection_certificate.py). Reject reversed comparisons and omitted, duplicate or reordered cases. |
| `boolean-selection-v1` | A Boolean and two integers of one fixed-width type. The true case returns the first integer and the false case returns the second. | [Standard selector](../std/core.c100) and [selector tests](../tools/test_selection_certificate.py). Reject a changed condition, exit, binder or claim. |
| `slice-scan-v2` | [Shared slice scan](scan-certificate.md) over a stable integer slice. Check the cursor invariant, read, arithmetic, termination and both result bounds. Prove the first index satisfying the actual comparison or length on absence. | [find_byte and generated scans](../tools/test_scan_certificate.py). Reject changed predicates, skipped indices, forged rank cases, false exhaustion or stale evidence. |
| `slice-scan-v1` | [Legacy replay](scan-certificate.md#existing-artifacts) retains the original safety, termination and result bounds. | [Compatibility tests](../tools/test_scan_certificate.py) reject attempts to relabel old evidence as a first-match proof. |
| `slice-bisect-v2` | [Lower bound](bisect-certificate.md) checks safety, termination and result bounds for every valid input. The separate `conditional` object proves the first position at least the key or absence on nondecreasing inputs. | [Sorted and unsorted examples](../tools/test_bisect_certificate.py). Reject omitted ordering assumptions, misclassified duplicate keys, forged intervals and stale evidence. |
| `slice-bisect-v1` | [Bisection safety](bisect-certificate.md#unconditional-integer-induction) for other comparisons and legacy files. No first-position claim. | [Generated loops](../tools/test_bisect_certificate.py). Reject unsafe guards, invalid divisors or strides, a forged integer cut or mixed rule versions. |
| `slice-fill-v1` | [Exclusive slice fill](fill-certificate.md) with one direct store. Check entry, bounds, arithmetic, strict progress, termination, the stored value and exactly one write per index. | [fill and generated loops](../tools/test_fill_certificate.py). Reject a skipped or duplicate index, wrong payload, incomplete prefix, forged exit or stale artifact. |
| `slice-compare-v1` | [Two shared slices](compare-certificate.md) with fixed-width integers. Check both indices, arithmetic, termination, agreement up to the first difference, exhaustion, lexicographic order and both postconditions. | [compare and generated orderings](../tools/test_compare_certificate.py). Reject unsafe reads, exchanged slice facts, skipped elements, wrong signs and incorrect exhaustion. |
| `slice-equal-v1` | [Slice equality](equal-certificate.md) replays the direct comparison dependency and checks termination, the length guard, argument binding and exact equality of lengths and contents. | [equal and generated wrappers](../tools/test_equal_certificate.py). Reject a repeated argument, wrong comparison, changed contract, forged dependency or stale live proof. |
| `byte-read-v1` | [Typed byte reads](read-certificate.md) return the exact offset error or decoded unsigned 16-bit or 32-bit value. Check both guards, index arithmetic, byte weighting and all intermediate bounds. | [Four std.io readers and variants](../tools/test_read_certificate.py). Reject changed error tags, unsafe displacements, stale order, forged positions or repeated digits. |
| `byte-write-v1` | [Typed byte writes](write-certificate.md) preserve all bytes on both errors. Check each successful store, byte order, unchanged prefix and suffix and the returned offset. | [Four std.io writers and variants](../tools/test_write_certificate.py). Reject premature writes, wrong divisors, repeated indices, incorrect returns and forged frames. |
| `byte-predicate-v1` | [Byte predicates](predicate-certificate.md) and their direct dependencies. Check the exact accepted set and termination over all 256 inputs. | [JSON and HTTP predicates](../tools/test_predicate_certificate.py). Reject forged membership, unsupported arguments, circular dependencies and changed sets under a pin. |
| `byte-prefix-v1` | [Predicate-controlled prefix scans](prefix-certificate.md) replay the accepted byte set and prove where the first rejected byte occurs, or exhaustion. | [JSON digits and HTTP whitespace](../tools/test_prefix_certificate.py). Reject unsafe steps, stale predicate proofs, wrong starts and altered acceptance masks. |
| `byte-fold-v1` | [Positional sums](fold-certificate.md) prove the exact argument permutation, radix, weights, arithmetic safety and tight bounds of a checked byte fold. | [Compression, UTF-8 and JSON examples](../tools/test_fold_certificate.py). Reject repeated inputs, mixed multipliers, false coefficients and forged extrema. |
| `mapped-byte-fold-v1` | [Mapped windows](fold-certificate.md#mapped-fold) replay the map and fold dependencies and check the offset, reads, exact composition and tight bounds. | [JSON unit values](../tools/test_fold_certificate.py). Reject wrong displacements, stale children, invalid witnesses and changed output policies. |
| `byte-literal-v1` | [Literal windows](window-certificate.md#literal-matching) prove exact sequence equality, guarded subtraction and reads, and false on invalid ranges. | [OPTIONS and CONNECT](../tools/test_window_certificate.py). Reject a repeated index, changed comparison, forged byte or wrong literal pin. |
| `byte-range-v1` | [Universal byte membership](window-certificate.md#universal-membership) proves the exact allowed set, valid empty cases and false on invalid ranges. | [HTTP text and generated predicates](../tools/test_window_certificate.py). Reject stale helper evidence, skipped elements, changed guards and forged accepted sets. |
| `byte-map-v1` | [Byte conversions](map-certificate.md) prove the first return, arithmetic safety and exact output on every input. | [JSON and Base64 conversions](../tools/test_map_certificate.py). Reject zero modulus, selected overflow, forged results and padding. |
| `byte-result-map-v1` | [Tagged byte conversions](map-certificate.md) prove each `Ok` byte or exact `Err` member. | [UTF-8 and Base64 helpers](../tools/test_map_certificate.py). Reject tag collisions, stale enum order and mismatched output pins. |
| `byte-partition-v1` | [Byte classifier](byte-certificate.md) with ordered literal cuts. Check complete coverage, first exit and the result bound on all 256 inputs. | [width and generated classifiers](../tools/test_byte_certificate.py). Reject a gap, wrong boundary, unreachable arm, changed operator or forged out-of-range value. |
| General integer and Boolean expressions | Unsupported beyond the exact rules above. | No arbitrary arithmetic, conversions or propositional formulas. |
| Other memory, ownership and resources | Read proofs cover scan, prefix, guarded and mapped windows, bisection, comparison, equality and byte decoding. Write proofs cover fill and byte encoding. | No initialization, loan, move, allocation, task or scheduling evidence. |
| `ordered-calls-v1` | [Direct calls](call-certificate.md) over ordered unsigned inputs. Replay each reachable range theorem and prove the preconditions at each use. | [Quarter, shared dependencies and substitution tests](../tools/test_call_certificate.py). Reject stale imports, cycles and reversed operands. |
| Other typed errors | Limited to byte conversions and the two offset errors of a byte reader or writer. | No general `Result`, `Option`, `match` or propagation proofs. |
| Other calls and loops | Unsupported beyond byte predicates, prefix scans, byte ranges, mapped windows, ordered calls, scan, bisection, fill, comparison and equality. | No arbitrary contracts or general induction. |
| `ieee-product-v1` | [Bounded product](float-proofs.md) with one rounding. | [Exact replay and adversarial inputs](../tools/test_float_proofs.py). |
| `ieee-fma-v1` and `ieee-mul-add-v1` | [Fused or separate multiply-add](multiply-add-proofs.md) over three bounded operands. | [One and two ties, changed operations, domains, pins and evidence](../tools/test_float_madd.py). |
| Floating point and mathematical libraries | [Bounded product](float-proofs.md) and replayed counterexamples | General transcendentals and interval proofs remain open. |

For the selection rules, fixed-width types are `i8`, `u8`, `i16`, `u16`,
`i32`, `u32`, `i64` and `u64`. Payload parameters and result use the same
type. The extractor rejects `usize`, asynchronous functions and generic
instances. The [quotient](certificates.md) and [clamp](order-certificate.md)
pages describe their existing evidence formats.

## Issue and replay

From the checkout root, after building the compiler, try the standard
Boolean selector and an integer minimum.

```sh
build/c100 prove std/core.c100 --strict --certify select_u32 -o build/pick.cert --json
build/c100 replay-proof std/core.c100 select_u32 build/pick.cert --json

cat > build/min.c100 <<'C100'
module low;
i64 least(i64 x, i64 y)
    #ensures(result <= x && result <= y && (result == x || result == y))
{
    if (x < y) { return x; }
    return y;
}
C100
build/c100 prove build/min.c100 --strict --certify least -o build/least.cert --json
build/c100 replay-proof build/min.c100 least build/least.cert --json
```

## Exact claims and evidence

The extrema and Boolean selection rules accept a single `#ensures` and no entry restriction. The
all-zero inputs witness a nonempty domain. Each body has one `if` with
a single return, followed by a single return or an `else` containing
that return. Both returns select integer parameters directly. Extra
statements, local writes, calls, literals, casts and extra clauses are
outside these rules. The [extractor](../bootstrap/certificate.c) checks
the typed binders and records the actual body independently of its claim.

**Minimum and maximum.** The minimum uses the postcondition above.
The maximum replaces both `<=` comparisons in the postcondition with
`>=`. The branch may compare any pair of input binders using `<`, `<=`,
`>`, `>=`, `==` or `!=`. The `checked-order-v1` profile uses
`integer-total-order-v1` and `rank-substitution-v1`. Replacing each
distinct value with its rank preserves the branch, selected binder,
equality and bounds, including for signed extremes.

Three `ext X Y EXIT BINDER` rows cover all orders. The rank pairs in
sequence are (0, 0), (0, 1) and (1, 0). Exit 0 is the first return and
exit 1 the second. Binder 0 is X and binder 1 is Y. The checker compares
both IDs even on a tie, then verifies membership and both bounds on ranks.

**Boolean selection.** For inputs C, X and Y in declaration order the
postcondition is `(c && result == x) || (!c && result == y)`. The branch
tests C or its negation. The `checked-boolean-v1` profile uses
`boolean-cases-v1` and `binder-substitution-v1`. Each of the two
`sel C TEST EXIT BINDER` rows gives the condition bit, branch test bit,
exit and binder. The checker takes C in order 0, 1 and derives the actual
test and exit. It checks binder identity for arbitrary X and Y. Sampling
equal payload values would miss a swapped return.

## Trust and regression tests

The [constructor](../tools/derive.c100) proposes rows. The separately
invocable [kernel](../tools/cert.c100) recomputes every required case.
The header binds the module, function, target, rule, profile, signedness,
width, control flow, postcondition, goals and dependencies. Renaming local
parameters preserves that binding. Changing a comparison from `<` to
`<=` or spelling a final return as an explicit `else` requires a new
certificate. The existing 8 KiB limit, exact row counts, canonical decimal
encoding, interpreter fuel limit and [cache replay](proof-cache.md) apply.
A successfully replayed entry still trusts the frontend, goal extractor,
artifact adapter, installed checker, interpreter and stated rules. Runtime
guards stay in place.

Run `python3 tools/test_selection_certificate.py build/c100` to compare
all 192 integer branch combinations and eight Boolean combinations with
an independent oracle. The suite also changes every evidence field, alters
the checked source, corrupts a cached lemma and substitutes a faulty
constructor in a temporary installation. A failed issuance preserves the
last certificate.
