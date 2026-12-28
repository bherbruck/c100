# Checking integer selection by order

```sh
build/c100 prove std/math.c100 --certify clamp -o build/clamp.cert --json
build/c100 replay-proof std/math.c100 clamp build/clamp.cert --json
```

The [standard clamp](../std/math.c100) returns one of its three arguments.
The ordered selection rule covers signed and unsigned 8-, 16-, 32- and
64-bit integers. All inputs and the result must have the same fixed-width
integer type. The rule recognizes exactly two independent `if` statements,
each with one return, and a final return. The conditions may compare any two
parameters using `<`, `<=`, `>`, `>=`, `==` or `!=`. Every return must
select one parameter. Calls, constants, casts, arithmetic, local writes,
extra clauses and `else` blocks fall outside this rule.

The parameters in declaration order are X, A and B. The sole premise is
A ≤ B and the sole postcondition is A ≤ result ≤ B. The entry domain
includes the all-zero triple. Renaming parameters preserves the goal.
Changing a condition, branch order or selected return changes the goal,
even if the resulting function is also correct.

## Why eight rows cover all inputs

Replace each distinct input by its zero-based rank in sorted order. Equal
values receive equal ranks. Each comparison gives the same answer on ranks,
so the function takes the same exit and selects the same binder. The result
bounds are comparisons of those same inputs. Integers admit a total order
and all supported types represent three distinct values. No assumption about
the size of a gap or the sign of an input enters this reasoning.

For example, `clamp(19, -4, 7)` reduces to (2, 0, 1). The first condition
is false, the second is true and the function returns B. The following table
covers every possible relative ordering with A ≤ B.

| X | A | B | Exit of standard clamp |
| ---: | ---: | ---: | --- |
| 0 | 0 | 0 | Final return |
| 0 | 0 | 1 | Final return |
| 0 | 1 | 1 | First branch |
| 0 | 1 | 2 | First branch |
| 1 | 0 | 0 | Second branch |
| 1 | 0 | 1 | Final return |
| 1 | 0 | 2 | Final return |
| 2 | 0 | 1 | Second branch |

## Evidence and trusted rules

The [extractor](../bootstrap/certificate.c) binds the full typed function to
the `checked-order-v1` profile and `branch-selection-v1` rule. The [candidate
constructor](../tools/derive.c100) supplies exactly eight `ord X A B EXIT`
rows in lexicographic order. Exit numbers 0, 1 and 2 correspond to the first,
second and final return. The [checker](../tools/cert.c100) independently
enumerates the 27 triples of possible ranks, excluding A > B and ranks that
do not start at zero or contain a gap. It verifies each remaining row, follows
the actual conditions in order and checks both bounds on the selected rank.
The four reported goals cover the three possible exits and the conjunction
of their result bounds. An unreachable exit has no admitted row.

This rule trusts integer total order and order-preserving substitution, plus
the [shared replay components](certificates.md#artifact-and-trust-boundary).
It does not apply to IEEE comparisons, where NaNs can be unordered. The
[regression suite](../tools/test_order_certificate.py) mutates evidence,
changes the source and compares 96 generated programs against independent
enumeration over values with negative numbers, equalities and gaps.
