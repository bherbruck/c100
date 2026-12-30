# Bit-level floating-point conformance

[Addendum 003 §2](../spec/C100-Addendum-003.md#2-numerical-profile)
specifies binary32 and binary64 arithmetic. From a built checkout on the
hosted Linux x86-64 profile, run the following test with Python 3 and Clang.

```sh
python3 tools/test_float.py build/c100
```

The [driver](../tools/test_float.py) constructs the same inputs and expected
answers for the interpreter and both native optimization levels. Native tests
compile, link and execute actual programs at `--opt 0` and `--opt 2`.
A missing compiler or failed build fails the test. Nothing depends on
the CLI spelling of a floating-point number.

## Independent checks

* Python's [exact oracle](../tools/test_numerical_profile.py) uses integers
  and rational numbers. It computes expected encodings before the C100
  program is generated. No Python host float or C math function supplies
  a reference answer.
* The generated C100 probe imports the
  [integer evaluator](../tools/ieee.c100). For each triple, it checks
  addition, subtraction, multiplication, division, fused multiply-add,
  separate multiply and add, two additions, equality and both directions
  of less-than against the oracle.
* The same probe constructs typed operands from unsigned words. It compares
  each arithmetic result by encoding, including the sign of zero and the
  exact canonical NaN. It checks all six comparison operators individually,
  including unordered operands. Separate checks cover finiteness, sign-bit
  negation and payload-preserving copies via arguments, arrays and returns.

A failure returns a row number and operation number. Python reports the
execution path, operand words and expected fields. A negative control per
width changes one bit of an expected product and requires the diagnostic
for that exact operation. A second negative control asserts that the
ordinary multiply-add has the fused result on the Addendum's binary64
counterexample. The retained guard must trap on all three paths.

## Cases and scope

The corpus includes both signed zeros, minimum and maximum subnormals,
the transition to normal numbers, largest finite magnitudes, infinities,
signaling and quiet NaNs with payloads, halfway values and neighboring
values. Seeded arbitrary inputs and cancellation cases complement the
fixed examples. The contraction and reassociation counterexamples have
fixed expected encodings independent of the reference implementations.

The suite separately checks decimal literal conversion against exact
fractions. It uses midpoint decimals, values just past a tie, signed
underflow, the smallest subnormal interval, overflow and contextual types.
Cast checks cover every integer width, signedness, truncation toward zero,
the upper and lower representable boundaries, narrowing and widening.
Nonfinite and out-of-range conversions to integers must trap with T0009
and matching source spans. Malformed literals and incompatible operands
must be rejected without replacing an existing executable.

The integer evaluator has no decimal lexer or cast operations. Those
tests compare the interpreter and both native builds with the exact oracle
directly. This suite samples behavior. It does not certify general rounding
error bounds or establish conformance on another target.

## Extended runtime differential

Run `python3 tools/test_float_runtime.py` for the larger runtime corpus.
Set `CC=clang` to repeat with Clang. This test compiles a small C harness
against the interpreter runtime, then passes integer words through the
actual floating-point and cast entry points. A separate machine reset for
each case catches traps without unwinding into Python.

The [runtime test](../tools/test_float_runtime.py) reuses the full
[reference corpus](../tools/test_ieee.py) across every normal binade,
near-cancellation products, subnormal ties, nonfinite combinations and
seeded random words. It checks 13 operations and 18 conversions per
triple, including the precise trap code on failed casts. This direct
test isolates runtime behavior. The language-level suite above also
exercises parsing, type checking, lowering and native code generation.

## Changes to the floating-point environment

After unpacking the standalone archive beside the stage-zero compiler, run

```sh
python3 tools/test_float_boundaries.py build/c100 build/c100-ir-linux-x86_64/bin/c100
```

This [native differential](../tools/test_float_boundaries.py) uses the
public `build --c-imports` and `build --c-api` commands on Linux x86-64.
It needs a C compiler for the trusted test adapter and caller. CI runs it
in the foreign-code tests after the isolated package audit.

The adapter selects 21 control-flow paths in each binary. Six modes
cover unchanged controls, x87 rounding, MXCSR rounding, sticky MXCSR
flags, flush-to-zero and denormals-are-zero. Either rounding change or
subnormal mode must trap at the first affected floating-point operation.
The test derives the exact T0014 byte span from the source for branches,
loop backedges, indirect callbacks, a call in the right operand and a
shared postcondition. An earlier failed check must keep its T0003 span. Exits that skip every
subsequent operation must succeed. Sticky flags alone must also succeed.

A separate adapter checks the exact bits of binary32 and binary64
loop results at the C boundary. Cases include signaling and quiet NaNs,
negative zero, the smallest subnormal, a later payload written across a
backedge, a second ordinary read, a borrow and a closure capture. The
standalone checks also compare the deferral decisions for a file, a
project and the same project with a verified lock.

A C caller changes flush-to-zero between invocations of one exported
function. An empty loop and a skipped branch still commit their writes.
An earlier check or a floating-point trap leaves the result and mutable
view unchanged, including after a previous failed call. Restoring the
controls permits the same nested operation to commit again.

On the 0.175 development builds with LLVM 19.1.7 and GCC 14.2, the
original and revised environment guards each passed all 192 executable
runs and 28 library calls across the two compilers and optimization
levels 0 and 2. The test changes controls synchronously on the calling
thread. It does not simulate asynchronous changes during an instruction.
