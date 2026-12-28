# Comparing positive-denominator fractions

Use [std.proof.compare](../std/proof.c100) to order two nonnegative
rational bounds. All four arguments are unsigned 64-bit integers.
The denominators must be positive. The result is −1, 0 or 1 according
to the ordering. A zero denominator triggers precondition trap T0004.

```sh
build/c100 eval std/proof.c100 compare 1 17179869184 1 1000000000
build/c100 eval std/proof.c100 compare 1 3 6148914691236517205 18446744073709551615
build/c100 eval std/proof.c100 compare 18446744073709551614 18446744073709551615 18446744073709551613 18446744073709551614
```

These print −1, 0 and 1. In the third example the cross products
differ by one and both exceed the range of a single 64-bit word.

For positive denominators, unequal integer parts determine the order.
For equal integer parts compare the two remaining proper fractions.
A zero remainder on both sides establishes equality. A single zero
remainder identifies the smaller fraction. Otherwise, invert both
fractions and reverse the comparison. Each new denominator is a
positive remainder smaller than the preceding denominator. This gives
strict progress even for neighboring Fibonacci numbers.

The [experimental rounding evaluator](rounding.md) compares proposed
error bounds using both this function and an independent wide-integer
calculation. These are ordinary integer operations. See the [accepted
profile](../spec/C100-Addendum-003.md#2-numerical-profile).

## Comparing test results

[std.test.first_mismatch](../std/test.c100) returns `None` for identical
byte slices. Otherwise it returns `Some(i)` for the first different
position. If one slice is a proper prefix, the first difference is the
shorter length. The function can stop at the first difference. Use it
on public test data.

The [worked example](../examples/ratios.c100) encodes the three ordering
results as a byte fixture and uses the first mismatch as an exit status.
Both modules work in freestanding code. Neither needs an allocator,
a task executor or a host adapter.

```sh
build/c100 run examples/ratios.c100
build/c100 prove std/proof.c100 --strict
build/c100 prove std/test.c100 --strict
python3 tools/test_developer.py build/c100
```

Strict checks cover arithmetic safety, termination, indexing and the
stated result range. They do not prove the complete ordering theorem
or the first differing position. The [differential suite](../tools/test_developer.py)
compares 32,801 rational pairs with Python fractions and checks 1,500
byte fixtures at each optimization level. It also tests precondition
traps, unchanged results on failure and the absence of undefined symbols.
