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
replay operations in stage zero. Of 216 named functions across 26 standard modules,
48 have replayable claims and 168 remain unsupported. These include
`std.real.sqrt`, the TLS control, transfer and budget helpers,
`std.net.duplex`, `duplex_wait`, `with_connection`, `with_peer`, `with_datagrams`, `serve_peers`,
`serve_tls` and the three private service helpers. The [status rule](#status-selection) covers only
`after_close` in this module. The additional
byte predicate covers `std.dns.host_byte`. It makes no claim about a
whole DNS message, network driver or peer. The UTF-8 byte-result
certificate checks the reference continuation map on every input.
The fast decoder checks continuation bytes directly. Its safety and
the ASCII scan and JSON punctuation helpers are tested separately. All eight
functions in [std.io](../std/io.c100) have replayable claims.

The [standalone checker](seed-certificates.md) matches the stage-zero
classification on all 216 declarations, including the eight typed reads
and writes in `std.io`. These counts are separate from the symbolic
safety inventory.

## Coverage matrix

Run the [matrix checker](../tools/test_certificate_matrix.py) after building
the compiler on hosted Linux x86-64.

```sh
python3 tools/test_certificate_matrix.py build/c100
```

The checker reads these rows and the [driver registry](../bootstrap/certificate.c).
For each of the 33 current issuance rules it compares individual issuance,
module coverage and independent replay. The remaining rule, `slice-scan-v1`,
only replays [frozen evidence](../tests/replay/scan-v1.json). For all 34
it compares the bound goals with the reported claims and checks the
profile, evidence format and rule pin. It rejects a wrong pin, an
extra goal and a modified proof row in separate trials. The linked suites
exercise additional source mutations and boundary cases separately.

| Rule | Inputs and checked claim | Positive and adversarial cases | Runnable function |
| --- | --- | --- | --- |
| `checked-affine-v1` | [Affine arithmetic](affine-certificate.md) on one or two signed or unsigned 8-, 16- or 32-bit inputs. Check an entry witness, both bounds for every addition and subtraction, and result comparisons. | [Generated arithmetic](../tools/test_affine_certificate.py). Reject infeasible assumptions, unsafe intermediate operations, altered coefficients, stale premises and forged bounds. | [sum](../tests/replay/scalars.c100) |
| `ordered-quotient-v1` | Ordered `u8`, `u16`, or `u32` inputs, positive representable divisor up to 2³¹−1. Subtraction and addition fit, division is defined, and the result lies between the inputs. | [Midpoint and alternative divisors](../tools/test_certificate.py). Reject a changed coefficient, forward reference, zero divisor or weakened premise. | [midpoint](../examples/midpoint.c100) |
| `branch-selection-v1` | Three integers of one fixed-width type with ordered lower and upper bounds. Check both branches, the final exit and the result range. | [Clamp and generated functions](../tools/test_order_certificate.py). Reject a changed exit, missing rank class or false bound. | [clamp](../std/math.c100) |
| `integer-minimum-v1` | Two integers of one fixed-width type. The result equals an input and is no greater than either input. | [Minimum tests](../tools/test_selection_certificate.py). Reject swapped returns and an incorrect binder on equal inputs. | [least](../tests/replay/scalars.c100) |
| `integer-maximum-v1` | Two integers of one fixed-width type. The result equals an input and is no less than either input. | [Maximum tests](../tools/test_selection_certificate.py). Reject reversed comparisons and omitted, duplicate or reordered cases. | [greatest](../tests/replay/scalars.c100) |
| `boolean-selection-v1` | A Boolean and two integers of one fixed-width type. The true case returns the first integer and the false case returns the second. | [Standard selector](../std/core.c100) and [selector tests](../tools/test_selection_certificate.py). Reject a changed condition, exit, binder or claim. | [select_u32](../std/core.c100) |
| `unsigned-sum-v1` | [Optional sums](certificate-coverage.md#optional-sums) for two unsigned inputs. Check the exact overflow decision, arithmetic safety and the successful payload. | [All 96 guard and binder combinations](../tools/test_seed_certificates.py) and [replay and cache tests](../tools/test_selection_certificate.py) reject a false cutoff, stale operands and forged coefficients. | [checked_sum](../std/workers.c100) |
| `unsigned-pack-v1` | [Packing three fields](certificate-coverage.md#packing-three-fields) into a wider unsigned word. Check both multipliers, all four arithmetic operations, each result bit and zero padding. | [All 4,452 legal layouts](../tools/test_seed_certificates.py) and [cache and pin attacks](../tools/test_selection_certificate.py) cover gaps, high bits, stale shifts, overlapping fields and tampered evidence. | [make_job](../std/workers.c100) |
| `unsigned-field-v1` | [Packed fields](certificate-coverage.md#packed-fields) of a wider unsigned integer. Check the exact source of every result bit, cast safety and full range. | [All 190 placements](../tools/test_seed_certificates.py) and [stale cache and forged constants](../tools/test_selection_certificate.py). | [job_kind](../std/workers.c100) |
| `guarded-share-v1` | [Guarded division](certificate-coverage.md#guarded-division) over two `usize` inputs. Prove division safety, exact quotient selection and both result bounds. | [Guard combinations](../tools/test_seed_certificates.py) and [replay and cache tests](../tools/test_selection_certificate.py) reject swapped operands, a missing zero exit and forged ranks. | [share](../std/workers.c100) |
| `status-selection-v1` | [Status selection](certificate-coverage.md#status-selection) for two signed 64-bit inputs. Preserve the primary failure, fall back to close status on success and map positive codes to −5. | [Sign and exit combinations](../tools/test_seed_certificates.py) and [stale and forged evidence](../tools/test_selection_certificate.py). | [after_close](../std/net.c100) |
| `slice-scan-v2` | [Shared slice scan](scan-certificate.md) over a stable integer slice. Check the cursor invariant, read, arithmetic, termination and both result bounds. Prove the first index satisfying the actual comparison or length on absence. | [find_byte and generated scans](../tools/test_scan_certificate.py). Reject changed predicates, skipped indices, forged rank cases, false exhaustion or stale evidence. | [find_byte](../std/mem.c100) |
| `slice-scan-v1` | [Legacy replay](scan-certificate.md#existing-artifacts) retains the original safety, termination and result bounds. | [Compatibility tests](../tools/test_scan_certificate.py) reject attempts to relabel old evidence as a first-match proof. | [seek](../tests/replay/scan.c100) |
| `slice-bisect-v2` | [Lower bound](bisect-certificate.md) checks safety, termination and result bounds for every valid input. The separate `conditional` object proves the first position at least the key or absence on nondecreasing inputs. | [Sorted and unsorted examples](../tools/test_bisect_certificate.py). Reject omitted ordering assumptions, misclassified duplicate keys, forged intervals and stale evidence. | [lower_bound](../std/search.c100) |
| `slice-bisect-v1` | [Bisection safety](bisect-certificate.md#unconditional-integer-induction) for other comparisons and legacy files. No first-position claim. | [Generated loops](../tools/test_bisect_certificate.py). Reject unsafe guards, invalid divisors or strides, a forged integer cut or mixed rule versions. | [split](../tests/replay/scalars.c100) |
| `slice-fill-v1` | [Exclusive slice fill](fill-certificate.md) with one direct store. Check entry, bounds, arithmetic, strict progress, termination, the stored value and exactly one write per index. | [fill and generated loops](../tools/test_fill_certificate.py). Reject a skipped or duplicate index, wrong payload, incomplete prefix, forged exit or stale artifact. | [fill](../std/mem.c100) |
| `slice-compare-v1` | [Two shared slices](compare-certificate.md) with fixed-width integers. Check both indices, arithmetic, termination, agreement up to the first difference, exhaustion, lexicographic order and both postconditions. | [compare and generated orderings](../tools/test_compare_certificate.py). Reject unsafe reads, exchanged slice facts, skipped elements, wrong signs and incorrect exhaustion. | [compare](../std/mem.c100) |
| `slice-equal-v1` | [Slice equality](equal-certificate.md) replays the direct comparison dependency and checks termination, the length guard, argument binding and exact equality of lengths and contents. | [equal and generated wrappers](../tools/test_equal_certificate.py). Reject a repeated argument, wrong comparison, changed contract, forged dependency or stale live proof. | [equal](../std/mem.c100) |
| `byte-read-v1` | [Typed byte reads](read-certificate.md) return the exact offset error or decoded unsigned 16-bit or 32-bit value. Check both guards, index arithmetic, byte weighting and all intermediate bounds. | [Four std.io readers and variants](../tools/test_read_certificate.py). Reject changed error tags, unsafe displacements, stale order, forged positions or repeated digits. | [read_u32_be](../std/io.c100) |
| `byte-write-v1` | [Typed byte writes](write-certificate.md) preserve all bytes on both errors. Check each successful store, byte order, unchanged prefix and suffix and the returned offset. | [Four std.io writers and variants](../tools/test_write_certificate.py). Reject premature writes, wrong divisors, repeated indices, incorrect returns and forged frames. | [write_u32_le](../std/io.c100) |
| `byte-predicate-v1` | [Byte predicates](predicate-certificate.md) and their direct dependencies. Check the exact accepted set and termination over all 256 inputs. | [JSON and HTTP predicates](../tools/test_predicate_certificate.py). Reject forged membership, unsupported arguments, circular dependencies and changed sets under a pin. | [token_byte](../std/http.c100) |
| `byte-prefix-v1` | [Predicate-controlled prefix scans](prefix-certificate.md) replay the accepted byte set and prove where the first rejected byte occurs, or exhaustion. | [JSON digits and HTTP whitespace](../tools/test_prefix_certificate.py). Reject unsafe steps, stale predicate proofs, wrong starts and altered acceptance masks. | [digits](../std/json.c100) |
| `byte-fold-v1` | [Positional sums](fold-certificate.md) prove the exact argument permutation, radix, weights, arithmetic safety and tight bounds of a checked byte fold. | [Compression, UTF-8 and JSON examples](../tools/test_fold_certificate.py). Reject repeated inputs, mixed multipliers, false coefficients and forged extrema. | [little](../std/compress.c100) |
| `mapped-byte-fold-v1` | [Mapped windows](fold-certificate.md#mapped-fold) replay the map and fold dependencies and check the offset, reads, exact composition and tight bounds. | [JSON unit values](../tools/test_fold_certificate.py). Reject wrong displacements, stale children, invalid witnesses and changed output policies. | [unit_value](../std/json.c100) |
| `byte-literal-v1` | [Literal windows](window-certificate.md#literal-matching) prove exact sequence equality, guarded subtraction and reads, and false on invalid ranges. | [OPTIONS and CONNECT](../tools/test_window_certificate.py). Reject a repeated index, changed comparison, forged byte or wrong literal pin. | [options_method](../std/http.c100) |
| `byte-range-v1` | [Universal byte membership](window-certificate.md#universal-membership) proves the exact allowed set, valid empty cases and false on invalid ranges. | [HTTP text and generated predicates](../tools/test_window_certificate.py). Reject stale helper evidence, skipped elements, changed guards and forged accepted sets. | [text_bytes](../std/http.c100) |
| `byte-map-v1` | [Byte conversions](map-certificate.md) prove the first return, arithmetic safety and exact output on every input. | [JSON and Base64 conversions](../tools/test_map_certificate.py). Reject zero modulus, selected overflow, forged results and padding. | [symbol](../std/base64.c100) |
| `byte-result-map-v1` | [Tagged byte conversions](map-certificate.md) prove each `Ok` byte or exact `Err` member. | [UTF-8 and Base64 helpers](../tools/test_map_certificate.py). Reject tag collisions, stale enum order and mismatched output pins. | [sextet](../std/base64.c100) |
| `byte-partition-v1` | [Byte classifier](byte-certificate.md) with ordered literal cuts. Check complete coverage, first exit and the result bound on all 256 inputs. | [width and generated classifiers](../tools/test_byte_certificate.py). Reject a gap, wrong boundary, unreachable arm, changed operator or forged out-of-range value. | [width](../std/position.c100) |
| `ordered-calls-v1` | [Direct calls](call-certificate.md) over ordered unsigned inputs. Replay each reachable range theorem and prove the preconditions at each use. | [Quarter, shared dependencies and substitution tests](../tools/test_call_certificate.py). Reject stale imports, cycles and reversed operands. | [lower_quarter](../examples/quarter.c100) |
| `ieee-product-v1` | [Bounded product](float-proofs.md) checks finiteness, the exact range and an absolute error bound after one rounding. | [Product proofs and counterexamples](../tools/test_float_proofs.py). Reject altered exponents and replay a witness against a too-tight bound. | [product](../examples/numerical/accuracy.c100) |
| `ieee-fma-v1` | [Fused multiply-add](multiply-add-proofs.md) checks finiteness and absolute error for the exact product plus addend rounded once. | [One-rounding tests](../tools/test_float_madd.py). Check [attained bounds](multiply-add-proofs.md#constructing-counterexamples-inside-the-input-box) and reject evidence for two operations or a changed domain. | [fused](../examples/numerical/multiply_add.c100) |
| `ieee-mul-add-v1` | [Separate multiplication and addition](multiply-add-proofs.md) bounds both rounding errors, including the rounded intermediate. | [Two-rounding tests](../tools/test_float_madd.py). Check two ties and an inconclusive binary32 case. Reject fused evidence, a changed enclosure or an invalid bound. | [separate](../examples/numerical/multiply_add.c100) |
| `ieee-product-add-v1` | [Product helper followed by addition](numerical-dependencies.md) checks argument binding and callee preconditions, replays the product dependency and bounds the sum and both rounding errors. | [Dependency tests](../tools/test_float_dependencies.py). Reject altered helper evidence, stale contracts and changed call bindings. See the [reuse benchmark](../bench/numerical_proofs.py). | [blend](../examples/numerical/product_add.c100) |

For the selection rules, fixed-width types are `i8`, `u8`, `i16`, `u16`,
`i32`, `u32`, `i64` and `u64`. Payload parameters and result use the same
type. The extractor rejects `usize`, asynchronous functions and generic
instances. The [quotient](certificates.md) and [clamp](order-certificate.md)
pages describe their existing evidence formats.

## Uncovered obligations

The [six domains](../spec/C100-Addendum-003.md) are independent. The
checker verifies that each linked function type-checks and receives
`unsupported`, no checked claims and no artifact. This describes the
replay boundary. The ordinary checker and executable guards still apply.

| Domain | Outside current replay | Unsupported functions |
| --- | --- | --- |
| Integer and Boolean | General nonlinear arithmetic, arbitrary conversions and propositional formulas | [square](../tests/replay/unsupported.c100) |
| Memory | General initialization, ownership consumption, loan validity and allocation | [release](../tests/replay/unsupported.c100) |
| Functions and loops | Arbitrary calls, general induction, `Option` and `Result` propagation beyond the listed rules | [countdown](../tests/replay/unsupported.c100) and [maybe](../tests/replay/unsupported.c100) |
| Floating point | General division, relative errors, ULP bounds and arbitrary interval arithmetic | [quotient](../tests/replay/unsupported.c100) |
| Tasks and resources | Frame ownership, scheduler progress, cancellation and peak storage | [later](../tests/replay/unsupported.c100) |
| Domain libraries | Geometry, linear algebra and general approximation lemmas | [distance_squared](../tests/replay/unsupported.c100) |

## Replayable counterexample

[increment_delta](../examples/numerical/increment_delta.c100) produces
a refutation. The checker replays the witness, rejects
a changed result word and checks that no artifact was published. The
[numerical tests](../tools/test_float_proofs.py) also exercise nonfinite
inputs and a failed product bound. For executable floating-point behavior,
see the [bit-pattern tests](../tools/test_float.py).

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

## Optional sums

The `unsigned-sum-v1` rule checks a `#pure #terminates` function
taking two values of one unsigned type T and returning `Option<T>`.
There are no additional contracts. The accepted types are `u8`, `u16`,
`u32`, `u64` and `usize`. The header distinguishes
`usize64` from `u64` even though both use the same word width.
The [worker helper](../std/workers.c100) checks for overflow before
evaluating its addition.

```c100
#pure #terminates
Option<usize> checked_sum(usize a, usize b) {
    if (a > 18446744073709551615 - b) { return None; }
    return Some(a + b);
}
```

Let U be the maximum unsigned value of the checked width. The two
inputs are x and y. For the actual comparison `P > U - Q`, replay
requires P and Q to use both binders exactly once. The addition
must also use both exactly once, in either order. The header binds
both orders, the comparison, both tags and the exact integer literal.
The theorem uses the mathematical sum S = x + y.

Since 0 ≤ Q ≤ U, the subtraction defining D = U − Q is safe.
If P ≤ D, the identity D − P = U − S proves the addition fits.
The successful payload is exactly S, including when S = U.
If P > D, P − D − 1 = S − U − 1 proves S exceeds U. Only this
exit returns `None`, without evaluating the addition. All three
order classes are reachable, for example at (P,Q) equal to (0,0),
(U,0) and (U,1). The body has no loops or calls.

Replay checks seven `sum` rows under `integer-total-order-v1` and
`nonnegative-linear-v1`. The first four rows describe the exact
maximum and linear identities. Each coefficient of x, y, U and 1
is stored with one added, allowing −1 to be encoded as zero.

| Row | Four fields |
| --- | --- |
| 0 | Source cutoff as four 16-bit limbs, least significant first. Check each against U. |
| 1 | Coefficients of D |
| 2 | Coefficients of D − P, checked against U − S |
| 3 | Coefficients of P − D − 1, checked against S − U − 1 |
| 4–6 | Order rank of P relative to D (0 below, 1 equal, 2 above), early exit bit, applicable residual row and number of operands evaluated in the returned addition |

These claims cover only the helper. They do not prove the sequence
of additions in `append_digit` or the complete decimal parser.

```sh
build/c100 prove std/workers.c100 --certify checked_sum -o build/sum.cert --json
build/c100 replay-proof std/workers.c100 checked_sum build/sum.cert --json
```

## Packing three fields

The `unsigned-pack-v1` rule proves that [`std.workers.make_job`](../std/workers.c100)
stores the ordinal in bits 48–63, leaves bits 40–47 clear, places the
operation in bits 32–39 and preserves the payload in bits 0–31.
The separate [extraction proofs](#packed-fields) select the same bits
for the operation and payload. These are individual function claims.
They do not certify reply construction, joining or scheduling.

A candidate is a `#pure #terminates` function without additional
contracts. Its three unsigned inputs x, y and z have widths X, Y
and Z from 8, 16 and 32. The result width N is 32 or 64. Each
input is narrower than the result. The only statement is equivalent
up to grouping and binder names to the following expression with
the indicated left association. A and B are positive literals in
the result type.

```text
return (cast<uN>(x)*A + cast<uN>(y)*B) + cast<uN>(z)
```

Replay reconstructs A = 2^S and B = 2^T limb by limb. It requires
Z ≤ T, T + Y ≤ S and S + X ≤ N. Widening preserves the original
values. Multiplication places each input in its own range of binary
digits. The ranges are disjoint, so neither addition generates a carry.
The all-ones inputs attain the maximum result. Checking the complete
mapping also accounts for gaps and any unused high bits.

There are 3 + N/4 rows tagged `pck`. Fields use unsigned decimal
integers. Bit zero is the least significant bit.

| Row | Four fields |
| --- | --- |
| 0 | X, S, Y, T |
| 1 | Z, N, gap S − T − Y, gap T − Z |
| 2 through 1 + N/4 | Four consecutive result bits per row, starting at bit 0. Code 0 means a zero bit. Bit I of x, y or z has code 1 + I, 33 + I or 65 + I, respectively. |
| 2 + N/4 | Maximum result, as four least-significant-first 16-bit limbs |

Only a checked artifact reports `inputWidths` and `bitOffsets`.
A caller can pin all six values `N:X:S:Y:T:Z`. A different valid
layout then fails publication. Both live engines keep the last
accepted revision on a failed supplied or rederived proof.

```sh
build/c100 prove std/workers.c100 --certify make_job -o build/job.cert --json
build/c100 check std/workers.c100 --require-cert make_job@unsigned-pack-v1=64:16:48:8:32:32 build/job.cert --json
```

## Packed fields

The `unsigned-field-v1` rule covers a single `#pure #terminates` return
with no contract clauses. An unsigned input X has width N of 16, 32 or
64 bits. The expression is `cast<uM>((X / D) % R)`, optionally omitting
division. M is 8, 16 or 32 and strictly smaller than N. D and R are
positive integer literals in the input type. Only the original input
binder may supply X. The extractor records both literals in full and
distinguishes absent division from explicit division by one.

Replay requires D = 2^S (or S = 0 when division is absent), R = 2^M
and 0 ≤ S ≤ N − M. Under `natural-division-v1` and `radix-expansion-v1`,
floor division removes the lowest S binary digits. Remainder retains
the next M digits, so the cast is exact. Numbering from the least
significant bit at zero, output bit I equals input bit S + I. Every
M-bit value V is reachable by choosing X = V × 2^S, which fits because
S + M ≤ N. The all-zero input yields zero.

The `checked-unsigned-v1` artifact has 2 + M/2 rows, each tagged
`bit`. The checker verifies every 16-bit limb of both source constants
against the proposed offset and the result type.

| Rows in order | Four fields |
| --- | --- |
| Widths | Offset S, result width M, quotient width N − S, unused high bits N − S − M |
| Mapping | For each even I from 0 to M − 2, the entries I, S + I, I + 1 and S + I + 1 |
| Maximum witness | Four least-significant-first 16-bit limbs of the input with exactly bits S through S + M − 1 set |

Successful reports include `inputWidth`, `bitOffset` and `width`.
For [the worker helpers](../std/workers.c100), `job_kind` selects
bits 32 through 39 and `job_data` selects bits 0 through 31. These
are payload field claims. [Packing](#packing-three-fields) has its own
rule for the complete request layout.

```sh
build/c100 prove std/workers.c100 --certify job_data -o build/data.cert --json
build/c100 replay-proof std/workers.c100 job_data build/data.cert --json
```

## Guarded division

The `guarded-share-v1` rule checks [`std.workers.share`](../std/workers.c100)
for every unsigned 64-bit `usize` total N and part count P. Return 1
without dividing when P is zero. Otherwise compute Q = floor(N / P)
and return 1 exactly on the zero-quotient branch, returning Q directly
on the positive branch. Thus the result lies between 1 and max(1, N).
No claim covers host limits, worker scheduling or a caller's choice of N
and P.

The synchronous helper must be `#pure #terminates` with no contract
clauses. The checked body has a guard on P, a quotient local, a guard
on Q and a final return. Each guard compares its binder to 0 or 1
and returns one of those literals. The header binds both operators,
thresholds, fallbacks, operands and the final binder. The kernel
requires N / P and the actual quotient binder on the positive exit.
For example, returning 1 on Q = 1 gives the same value but fails this
stronger branch requirement.

Seven `shr P Q EXIT VALUE` rows cover the entire domain. Ranks 0, 1
and 2 denote 0, 1 and at least 2. Only the row with P = 0 uses rank
3 for Q, meaning no division. On each positive divisor rank, check all
three quotient ranks in increasing order. The pairs are feasible with
P equal to 1 or 2 and N equal to P times the quotient rank. Under
`integer-total-order-v1`, each comparison against 0 or 1 is constant
within its rank. Under `natural-division-v1`, positive P gives
N = Q × P + R with 0 ≤ R < P, hence 0 ≤ Q ≤ N. This argument uses
mathematical integers and never computes a potentially overflowing
product at runtime.

Exits 0, 1 and 2 are the first guard, second guard and fallthrough.
Value 1 is the literal and 2 is the quotient binder. Replay requires
the first guard exactly on P = 0, then the second guard exactly on
Q = 0. No evidence can make an unchecked divisor safe. Issuance and
replay also require the ordinary termination checks to succeed.

```sh
build/c100 prove std/workers.c100 --certify share -o build/share.cert --json
build/c100 replay-proof std/workers.c100 share build/share.cert --json
```

## Status selection

The `status-selection-v1` rule checks the status policy of
[`std.net.after_close`](../std/net.c100) for all pairs of signed
64-bit inputs, including both extremes. Take X when X is nonzero and Y
otherwise. If this value is positive, return −5 (EIO). Otherwise return
the selected value unchanged. The result is always nonpositive.
The rule proves termination of this helper. The caller supplies both
statuses. No claim covers the close operation, descriptor lifetime,
callbacks, retries or successful network delivery.

The `checked-order-v1` profile requires two `i64` parameters and an
`i64` result. The synchronous function has no clauses or additional
statements. Three ordered single-return guards compare X, X and Y
respectively to zero with `<` or `>`. Each guarded return and the final
fallthrough select X, Y or the literal −5. The certificate binds these
comparisons and returns in source order.

Nine `sts SX SY EXIT SELECTOR` rows enumerate sign pairs in lexicographic
order. Signs 0, 1 and 2 denote negative, zero and positive. Under
`integer-total-order-v1` each input has exactly one sign and every sign
pair is feasible. Each guard is constant within a pair. The checker
reconstructs the first matching exit (0 through 2, or 3 for fallthrough)
and checks the actual selector against the policy above. Under
`binder-substitution-v1` selectors 0 and 1 preserve the exact values of
X and Y. Selector 2 means the literal −5. This distinction catches
swapped binders even when both values are negative.

```sh
build/c100 prove std/net.c100 --certify after_close -o build/close.cert --json
build/c100 replay-proof std/net.c100 after_close build/close.cert --json
```

The differential suite enumerates all 648 combinations of the guards
and exits and checks both implementations against concrete inputs.
Only the two orderings of the primary sign tests with the required
returns pass. The sign partition and binder checks establish the
universal result independently of this test sample.

## Trust and regression tests

For the integer rules the [constructor](../tools/derive.c100) proposes rows. The separately
invocable [kernel](../tools/cert.c100) recomputes each required case. The
[numerical rules](numerical-dependencies.md) also invoke the
[rounding checker](../tools/rounding.c100).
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
