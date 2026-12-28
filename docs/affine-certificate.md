# Replaying checked additions and subtractions

`checked-affine-v1` proves that an input satisfying the declared preconditions
exists, that **every** addition and subtraction fits its declared integer
type on all such inputs, and that the returned value satisfies every
postcondition. These are the `entry-witness`, `checked-intermediates` and
`result-bounds` claims. For example, this sum is safe even if the inputs
are negative.

```sh
cat > build/sum.c100 <<'C100'
module demo;
i32 sum(i32 a, i32 b)
    #requires(-30 <= a && a <= 20)
    #requires(a < b && b <= 100)
    #ensures(-59 <= result && result <= 120)
{
    auto t = a + b;
    return (t - a) + a;
}
C100
build/c100 prove build/sum.c100 --certify sum -o build/sum.cert --json
build/c100 replay-proof build/sum.c100 sum build/sum.cert --json
build/c100 check build/sum.c100 --require-cert sum@checked-affine-v1 build/sum.cert
```

The [typed goal extractor](../bootstrap/certificate.c) tries the existing
specialized rules first. The affine rule uses the `checked-integer-v1`
profile. The checked AST and its bindings determine the type, inputs,
assumptions, arithmetic, result and required claims. Neither symbolic
verdicts nor evidence rows can supply another premise.

## Accepted source

* Use one or two parameters and the same return type. Choose one of
  `i8`, `u8`, `i16`, `u16`, `i32` or `u32` for the whole computation.
* Use up to eight `<`, `<=`, `>` or `>=` comparisons of parameters with
  parameters or typed literals as preconditions. Join them with `&&`
  or use separate `#requires` clauses. Put preconditions first.
* Use at least one postcondition comparing `result` with a parameter
  or typed literal. The four order comparisons consume one inequality
  each. Equality consumes two. Up to four inequalities are supported
  across `&&` and separate `#ensures` clauses.
* Each local declaration must initialize a fresh value with a binary
  addition or subtraction. Operands can be typed literals, inputs,
  prior locals or nested sums and differences. End with a single return
  of a local or arithmetic expression. Use one to twelve operations,
  counting every initializer even when its value is unused.

A signed literal may include a minus. General negation, multiplication,
arithmetic in contracts, casts, assignment, branching, calls, recursion,
type parameters and asynchronous functions fall outside this rule.
Unsupported source has no replay claim. A supported goal can still be
rejected when evidence is unavailable or invalid.

## Constructing a candidate

Let `X` and `Y` denote the inputs and `[L,U]` the common type interval.
The [constructor](../tools/derive.c100) starts each coordinate at its
upper endpoint and tightens it using the input inequalities. In two
dimensions each premise bounds a coordinate or a difference, so two
passes suffice to propagate upper limits in a feasible domain. It
checks all premises at the resulting point. A unary function uses
`Y = 0` for this witness.

Each bound on a straight-line value is a linear inequality in `X` and
`Y`. The constructor tries pairs of input half-planes. The independent
pairs have determinant +1 or −1, so solving for the multipliers uses
exact integers. It submits only nonnegative combinations with enough
constant slack. Construction failure grants no claim.

## Independent replay

The [C100 checker](../tools/cert.c100) computes a separate form
`aX + bY + c >= 0` from each source premise. Facts 1 through 4 are
`X - L`, `U - X`, `Y - L` and `U - Y`. The remaining facts are the ordered
preconditions, starting at 5. Strict order consumes one unit of integer
slack. Intermediate and postcondition targets can never be premise IDs.

The header names parameters `v1` and, if present, `v2`. `v3` denotes the
returned value in postconditions. Operations start at `v4` in evaluation
order. Header lines retain the local/temporary distinction, actual
operand order, every comparison and the selected return. Each clause's
`conjunctions` entry starts with a leading 1 bit followed by the prefix
tree, with 1 for `&&` and 0 for a comparison. Binder spelling and
whitespace can change without changing this typed proposition.

The first `aff` row encodes the two witness offsets from `L`, each in
high then low 16-bit limbs. The checker tests both input intervals and
every premise at this point. A forged point cannot make an empty entry
domain pass. Subsequent `aff i m j n` rows supply nonnegative multipliers
for one or two premises in increasing ID order. Unused pairs are `0 0`.
The two premise normals must be independent when both are used. For a
target `T` the checker requires exact agreement of the variable
coefficients of `m F_i + n F_j` with `T`, and a constant term no greater
than the target's. The remaining difference is a nonnegative constant.

For instance, `aff 5 2 7 1` uses twice `X + 30` and once `Y - X - 1`.
Their sum is `X + Y + 59`, proving the lower postcondition above.
Using a more generous constant proves the corresponding lower machine
bound. A different valid witness or derivation is permissible. Every
row must prove its target.

Replay rebuilds each mathematical expression from the typed operations
and checks the lower and upper bound **before** making the value available
to later operations. It checks both directions of each equality. Even
when the final expression normalizes to its input, an unbounded unsigned
`(X + 1) - 1` fails at the first addition. Successful replay retains the
ordinary runtime checks and all mandatory proof requirements for builds.

## Resource limits and trust

The maximum is 29 rows, consisting of one witness, two rows per operation
and up to four postcondition rows. Twelve doublings bound coefficient
magnitudes by 4,096 and expression constants below 2⁴⁴ in magnitude.
Each premise constant has magnitude at most 2³². Replay checks each
multiplier against 8,192 before multiplication. Products and their sums
fit checked `i64`. Typed literal bits use two 16-bit limbs in the tool
interface, preserving all signed and unsigned endpoints. Malformed
limbs, weights, references, row counts and extra bytes fail closed. The
ordinary artifact size and tool fuel limits still apply.

The frontend, goal reconstruction, checker, interpreter and mathematical
rules for integer differences and nonnegative linear combinations remain
trusted. A proof covers one typed function under its entry conditions.
Caller preconditions, native code, and arbitrary precision arithmetic
remain outside the claim. See the [regressions](../tools/test_affine_certificate.py)
for generated exhaustive checks, forged rows and headers, deliberate
constructor faults, cache repair, exact rule pins and live rollback.
