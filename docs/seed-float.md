# Floating point in the self-hosted compiler

Stages 1–3 use the hosted Linux x86-64 floating-point profile. The
compiler written in C100 scans and rounds decimal tokens, checks types
and emits C99. The generated program uses the same [strict arithmetic
helpers](../runtime/strict.h) as the stage-zero interpreter.

## Example

Save this as `build/round.c100` after bootstrapping.

```c100
module round;

f64 product(f64 a, f64 b)
    #requires(finite(a) && abs(a) <= 1000.0)
    #requires(finite(b) && abs(b) <= 1000.0)
    #ensures(finite(result))
{
    return a * b;
}

i32 main() {
    f32 direct = 1.0000000596046448;
    f64 wide = 1.0000000596046448;
    #check(f32_bits(direct) == 1065353217);
    #check(f32_bits(cast<f32>(wide)) == 1065353216);
    #check(product(6, 7.0) == 42);
    return 0;
}
```

```sh
build/stage3 check build/round.c100 --json
build/stage3 build build/round.c100 --opt 2 -o build/round
build/round
```

The result is zero. The decimal lies just above a binary32 midpoint.
Storing the value in binary64 first lands on that midpoint. Narrowing
then rounds to the even neighbor.

## Input and storage

Use digits on both sides of a decimal point. An exponent may follow
either integer or fractional digits, as in `2e3` and `1.25E-2`. The
exponent sign is optional. A literal minus is a separate token. A
decimal defaults to `f64` when no type is expected. A destination or
typed peer can select `f32`, including for an integer literal. Casts of
direct literals also select the floating destination. Converting a
typed number between formats requires an explicit cast.

The converter accepts at most 1,200 bytes of unsigned spelling and an
explicit exponent magnitude up to 4,096. It extracts bits from an exact
integer ratio and rounds once to nearest, ties to even. Overflow can
produce infinity. Underflow can produce a subnormal or signed zero.
Generated C contains the rounded unsigned payload, so C literal parsing
has no effect on the result. Float constants support literals, references
to other constants and sign changes.

The type names `f32` and `f64` remain available as value names. A function
or variable in scope takes precedence over the corresponding intrinsic
name. Use direct calls to `f32_bits`, `f64_bits`, `f32_from_bits` and
`f64_from_bits` to move between payloads and unsigned integers. Copies
preserve NaN payloads. Unary minus toggles the sign bit, and `abs` clears
it. Arithmetic NaNs have the canonical quiet encoding. Comparisons with
a NaN are unordered. `finite` excludes NaNs and infinities.

## Execution boundary

The existing integer, pointer and aggregate representations carry
unsigned 32-bit and 64-bit payloads. Each operation consumes the
already-evaluated operands. `x*y+z` has two rounding steps and
`fma(x,y,z)` has one. Floating division by zero follows IEEE arithmetic.
A cast to an integer truncates toward zero, then traps with T0009 on
a non-finite or out-of-range result. Unsupported floating environments
trap with T0014 at a checked operation. The seed keeps executable
contracts and rejects unsupported symbolic floating claims. No new
proof rule or floating entry point is provided.

Ordinary seed builds select the required installed headers and libm.
To compile emitted synchronous C manually from the checkout, use the
matching seed header, strict helpers and compiler options.

```sh
build/stage3 emit-c build/round.c100 > build/round.c
clang -std=c99 -D_XOPEN_SOURCE=700 -DC100_STRICT -iquote runtime \
  -include compiler/seed_rt.h -O2 build/round.c -lm -o build/round
build/round
python3 tools/test_seed_float.py
```

The self-hosting compiler bridge excludes floating arithmetic. The
compiler's own decimal conversion uses only C100 integers. Programs
using cooperative tasks also need the ordinary [async runtime
inputs](seed-async.md#native-boundary).

The regression script compares stages 0–3 at both optimization levels.
It includes exact-rational arithmetic expectations, 1,200-byte tie
cases, deferred execution, traps with source offsets, and a build
using an incompatible fast-math configuration that must trap.
Set `C100_SEED_FLOAT_SANITIZE=1 CC=cc` to also instrument generated
synchronous C examples with AddressSanitizer and UndefinedBehaviorSanitizer.
