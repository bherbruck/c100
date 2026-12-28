# C100 Addendum 003 · Proof certificates and numerical correctness

**Numerical profile accepted.** The [maintainer decision](https://github.com/bherbruck/c100/issues/5#issuecomment-8148362300)
approves §2 as written. This opens P2. Implementation and conformance
are tracked in the [production checklist](../docs/production.md).
No new syntax, verifier guarantees or build requirements took effect on merge. The [language reference](language.md) still excludes floats. The [current verifier](../docs/verification.md) reports symbolic results. This proposal adds a separate way to check the evidence behind a result. It follows [Addendum 002](C100-Addendum-002.md) for build integration.

## Start with a theorem that fails on a computer

Over the reals, adding one and subtracting the original value gives one. For binary64 at 2^53, the next larger representable value is two units away. The addition lands exactly halfway. Round-to-nearest, ties-to-even selects the original value, and subtraction gives zero.

A future verifier should refute this claim with that witness. A timeout must leave it unknown.

```c
// Proposed syntax. This example must fail certification.
f64 increment_delta(f64 x)
    #requires(finite(x))
    #ensures(result == 1.0)
{
    return (x + 1.0) - x;
}
```

The design goal is to let a programmer state both what a machine computes and how far it may be from a mathematical specification. A certificate must say which claim it establishes.

## 1. One proof interface across domains

Generate typed obligations from checked control flow before backend optimizations. Each obligation binds the exact proposition, quantified inputs, premises, path, source origin, semantic profile and dependencies. Record exits separately, including traps and propagated errors. A postcondition alone describes normal returns. Proving absence of traps, termination and progress requires separate claims.

| Domain | First obligations | Evidence to check |
| --- | --- | --- |
| Integer and Boolean | Ranges, overflow, branches, division | Exact arithmetic, case splits, checked inequalities |
| Memory | Bounds, initialized reads, consumption, valid loans | Place and lifetime derivations across each control-flow edge |
| Functions and loops | Preconditions, postconditions, invariants, termination | Substitution, induction, well-founded decrease |
| Floating point | Bit results, classes, error bounds | Format-specific rounding steps and exact rational bounds |
| Tasks and resources | Frame ownership, cancellation, peak storage | Transition invariants and explicit scheduler or allocation assumptions |
| Domain libraries | Geometry, linear algebra, approximation | Definitions and lemmas checked in the same logic |

These are independent coverage targets. An integer certificate does not certify the ownership checker. Record unsupported obligations explicitly. Never label a whole program certified when a required domain is missing.

### Trust boundary

1. A solver, compiler pass, agent or handwritten proof supplies a candidate derivation. Search and tactics may fail. They have no authority to mark a claim certified.
2. An independently invocable checker reconstructs each goal from the supplied canonical program and selected profile. It checks a finite acyclic derivation against that goal. It rejects missing premises, mismatched types, cyclic references, unknown rules, malformed input and excess resource use. An artifact cannot grant itself axioms.
3. Begin with a small typed calculus for assumptions, implication, conjunction, equality, substitution and exact integer inequalities. Require scope-safe substitution and checked arbitrary-precision arithmetic or fail closed at representational limits. Add induction only for checked well-founded relations. Derive domain lemmas in the calculus where practical. Version and audit every trusted primitive.
4. Report the trust boundary. A checker that starts from typed IR still trusts source elaboration and obligation generation unless independently validated. Native code generation, foreign calls and platform behavior require separate evidence or named assumptions. A successful replay alone does not verify an executable.

A future proof-only layer may expose `#theorem`, `#lemma`, quantifiers, induction, rewriting and exact witness terms. Compile these away only after checking. Proof values cannot affect executable branches, allocate runtime storage or turn an unchecked assumption into a fact. An external Lean proof needs a checked bridge to the exact C100 proposition or a separately identified trust boundary.

## 2. Numerical profile

Start with binary32 and binary64. Specify the target profile independently of the compiler host.

- Round each basic operation and decimal literal conversion once to its declared format using nearest, ties to even. Preserve subnormals and signed zero. Disable excess precision, implicit contraction, reassociation and flush-to-zero. Reject a strict target that cannot uphold these rules.
- Define basic arithmetic as nontrapping IEEE operations with masked exceptions and no observable status flags in this first profile. NaNs compare unordered, including with themselves. Signed zeros compare equal but have different encodings. Preserve input bits on copies. Choose a canonical quiet NaN for arithmetic NaN results, binary32 0x7fc00000 and binary64 0x7ff8000000000000. Check backend conformance explicitly.
- Treat explicit fused multiply-add as a distinct operation with one rounding. Ordinary multiply followed by add has two. Never replace one with the other using an algebraic identity alone.
- Distinguish numeric equality, bit equality and equality of exact mathematical values. The proof-only conversion `real(x)` requires a finite operand and maps both zeros to mathematical zero. It embeds the stored value exactly. It cannot recover the decimal value intended before rounding.
- Require a nonzero reference for relative error. State absolute bounds near zero. For ULP claims define spacing at powers of two, zero and subnormal values. Transcendental routines need explicit implementation-specific error contracts. Do not assume correctly rounded library calls.
- A proof interval encloses all possible values. Round endpoints outward and track exceptional classes separately. Division by an interval containing zero must split cases or lose precision. An inconclusive enclosure is unknown. A runtime interval library can be specified separately.

### A positive accuracy claim

```c
// Proposed proof-only postcondition. The bound is an exact rational.
f64 product(f64 x, f64 y)
    #requires(finite(x) && finite(y))
    #requires(abs(x) <= 1000.0 && abs(y) <= 1000.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - real(x) * real(y)) <= rational(1, 1000000000))
{
    return x * y;
}
```

The exact magnitude is at most 1,000,000, below 2^20. Throughout this range the largest binary64 spacing is 2^(19−52) = 2^−33. Nearest rounding therefore introduces at most 2^−34 absolute error, including in the subnormal region. This is less than 10^−9. The argument concerns the stored inputs. It does not account for upstream measurement or parsing error.

`real` and `rational` above are proof-only. Such clauses must be discharged statically before publication. If no executable translation exists, the compiler cannot substitute a runtime guard. Reject an unresolved mandatory clause. Never silently evaluate a real-valued assertion with machine arithmetic.

### Runnable independent oracle

Run the following with Python 3 on an IEEE binary64 host using default rounding. This optional documentation test checks witnesses and the rational bound. It does not implement the proposed checker or prove the universal claim by sampling.

```python
from fractions import Fraction as Q
import math
import struct
import sys

assert sys.float_info.radix == 2 and sys.float_info.mant_dig == 53
x = float(2**53)
assert math.nextafter(x, math.inf) - x == 2
assert (x + 1.0) - x == 0.0
assert (Q(x) + 1) - Q(x) == 1
assert -0.0 == 0.0 and struct.pack(">d", -0.0) != struct.pack(">d", 0.0)
assert math.nan != math.nan
tiny = math.ulp(0.0)
assert tiny > 0 and tiny / 2 == 0.0 and tiny * 1.0 == tiny

# Exact product plus addend is negative, but separate rounding loses it.
a, b = 1.0 + 2.0**-27, 1.0 - 2.0**-27
assert a * b - 1.0 == 0.0
assert Q(a) * Q(b) - 1 == -Q(1, 2**54)

bound = Q(1, 2**34)
assert Q(math.ulp(1000000.0)) / 2 == bound < Q(1, 10**9)
for p, q in [(1000.0, 1000.0), (0.1, 0.2), (-999.9, 999.9), (tiny, 0.5)]:
    assert abs(Q(p * q) - Q(p) * Q(q)) <= bound
```

## 3. Agent loop and live publication

Preserve current `#check`, `#prove` and `prove --strict` behavior. Keep symbolic status, enforcement and certificate status separate. Example proposed report fragment:

```json
{"status":"proved","enforcement":"static","certificate":"missing","scope":"typed-ir"}
```

A future `prove --certify` requires successful replay for every selected obligation and reports all trusted assumptions. Refuse vacuous entry domains in certification unless separately justified. A path-local contradiction alone is insufficient for a concrete bug report. Validate counterexamples against entry conditions and replay the original operation sequence.

Cache certificates by canonical proposition, used premises, imported lemmas, concrete types, layout, numeric semantics and checker rule version. Include target options that affect the claim. Keep source locations as remappable metadata. A changed rounding mode invalidates dependent numerical proofs. An unrelated comment should not. Check cached evidence before trusting it. Bound artifact size, depth and replay time.

Run optional search off the edit path. Keep executable guards while evidence is pending. A required proof or certificate blocks publication of the candidate only. Continue serving the prior generation. Bind results to immutable revisions and discard stale completions. A proof that uses a runtime guard cannot justify removing that same guard.

## 4. Delivery order and tests

| Slice | Deliverable | Exit test |
| --- | --- | --- |
| P0 | Versioned obligations and coverage inventory | Account for every selected site, including unsupported and unknown cases. Preserve current verifier outcomes. |
| P1 | Independent integer replay, no solver dependency | Certify the range and overflow obligations of [midpoint](../examples/midpoint.c100). Reject a modified premise, conclusion, coefficient or dependency. |
| P2 | Strict floating-point semantics and reference evaluator | Compare binary32 and binary64 bit patterns across the evaluator, interpreter and native builds at both optimization levels. Cover ties, infinities, NaNs, signed zeros, subnormals, overflow and the contraction witness above. |
| P3 | Checked rounding lemmas and rational enclosures | Certify product above and refute increment_delta. Reject nonfinite real conversion and a deliberately too-tight product bound using a replayable witness. |
| P4 | Proof libraries and incremental replay | Reuse an unchanged lemma, invalidate its dependents on semantic edits and reject stale live publication. Measure search and replay separately. |
| P5 | Expand domain coverage | Publish a coverage matrix and a positive and adversarial case for every admitted rule family. Keep unsupported domains visible. |

Start P0 and P1 against existing integer code. P2 can proceed independently once the format profile is accepted. Neither path requires a new solver, Python dependency or proof assistant in the source bootstrap.
