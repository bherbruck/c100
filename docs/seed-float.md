# Floating point in the self-hosted compiler

Stages 1–3 use the hosted Linux x86-64 floating-point profile. The
compiler written in C100 scans and rounds decimal tokens, checks types
and emits C99 or [direct LLVM IR](#direct-llvm). The generated C program uses the same [strict arithmetic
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

Nested `abs` and `fma` calls take their precision from the expected
floating type. For example, `f32 n=abs(fma(16777216,1,1));` yields
16777216. With `auto` the same expression yields 16777217 in `f64`.
Without an expected type, the first operand other than a literal
arithmetic expression determines the precision. An all-literal
intrinsic defaults to `f64`. A later operand of another precision
still needs an explicit conversion.

A direct constructor followed by `?` needs an expected payload type.
In an `Option<i32>` function, `f32 x=abs(Some(-2.0)?);` supplies `f32`
through `abs` to the payload. The same applies to `fma` and to elements
of a typed scalar array. Neither `auto` nor `finite` supplies a width
to such a first operand. Propagation checks the variant family and
error type, rejects live owners on the failure edge, and runs return
contracts before leaving the function.

The converter accepts at most 1,200 bytes of unsigned spelling and an
explicit exponent magnitude up to 4,096. It extracts bits from an exact
integer ratio and rounds once to nearest, ties to even. Overflow can
produce infinity. Underflow can produce a subnormal or signed zero.
Generated C contains the rounded unsigned payload, so C literal parsing
has no effect on the result. Float constants support literals, references
to other constants and sign changes. Both operands of a module
constant's `&&` or `||` must type-check. For example,
`const bool K=false && (1.0<2.0);` is valid because the comparison is
never evaluated. Changing `false` to `true` gives E0400. A skipped
operand may contain well-typed floating casts and arithmetic, but
invalid casts, floating remainder and unresolved names still fail.

The type names `f32` and `f64` remain available as value names. A function
or variable in scope takes precedence over the corresponding intrinsic
name. Use direct calls to `f32_bits`, `f64_bits`, `f32_from_bits` and
`f64_from_bits` to move between payloads and unsigned integers. Copies
preserve NaN payloads. Unary minus toggles the sign bit, and `abs` clears
it. Arithmetic NaNs have the canonical quiet encoding. Comparisons with
a NaN are unordered. `finite` excludes NaNs and infinities.

After bootstrap, run `python3 tools/test_seed_numeric_contexts.py` to compare
the installed checker with the independent C99 implementation. This
replays 275 nested call sites, 360 propagation cases and 620 expressions
from a fixed seed. The two interpreters must also agree on the result
or trap of every accepted program. The generator pins the mixed input
digest and the number accepted in each group.

## Exact product contracts

After bootstrapping, check the [product example](../examples/numerical/accuracy.c100)
and run the cross-stage regression tests.

```sh
build/stage3 check examples/numerical/accuracy.c100 --json
python3 tools/test_seed_float_proofs.py
```

The final postcondition has a dedicated compile-time interpretation.

```c100
f64 product(f64 x, f64 y)
    #requires(finite(x) && finite(y))
    #requires(abs(x) <= 1000.0 && abs(y) <= 1000.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - real(x) * real(y)) <= rational(1, 1000000000))
{
    return x * y;
}
```

Use either `f64` throughout or `f32` throughout. Parameters may be renamed.
The checked form requires an ordinary synchronous, nongeneric function
with these four clauses in order and a single return of the parameter
product. The first three predicates remain executable guards. The
fourth describes exact real values of the stored operands and rounded
result. Its two `rational` arguments must be unsigned decimal integer
literals in the `u64` range with a nonzero denominator. Declarations
named `real`, `abs` or `rational` block this special interpretation.

The seed carries out integer replay directly in the compiler. It checks
the endpoints 1000 and 1000000 and walks the spacing of each exponent
field from zero through the binade containing the maximum product.
The maximum half gap is 1/32 for binary32 or 1/17179869184 for binary64.
A bound at least this large passes. For binary32 change the example to
`rational(1, 32)` or a looser bound. See [the grid argument](rounding.md).

For tighter bounds the seed recomputes a witness using 768 and the
second representable value above it. It verifies the exact product,
the tie between adjacent output encodings, the even endpoint and the
strict violation before reporting E0701. An unsupported product shape,
an inconclusive replay or more than 64 exact goals in the module graph
gives E0700. Failure prevents C or executable publication.

This check covers only the stored product under the strict floating
profile. Input conversion and measurement errors are outside the bound.
The [standalone compiler](seed-certificates.md) issues and replays
certificates for supported bounds. Ordinary executable postconditions
such as the
[increment example](../examples/numerical/increment_delta.c100) can
still trap at runtime.

## Multiply-add contracts

The same mandatory proof path accepts the [fused and separate
examples](../examples/numerical/multiply_add.c100) and the [imported
product](../examples/numerical/product_add.c100). Check them with

```sh
build/stage3 check examples/numerical/multiply_add.c100 --json
build/stage3 check examples/numerical/product_add.c100 --json
python3 tools/test_seed_madd.py
```

All three forms use a single return, three parameters and a result of
one floating type. For example, a binary32 separate product and sum
with unit input radii admits this bound.

```c100
f32 separate(f32 x, f32 y, f32 z)
    #requires(finite(x) && finite(y) && finite(z))
    #requires(abs(x) <= 1.0 && abs(y) <= 1.0 && abs(z) <= 1.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - (real(x)*real(y) + real(z))) <= rational(3,33554432))
{
    return x*y + z;
}
```

The parentheses around the real sum matter. Without them the addend
would be outside the subtraction. Each radius must round to an integer
from 1 through 1000 in the declared format. The seed matches each
guard to its parameter, verifies the result guard and recognizes the
resolved fused intrinsic or the exact separate operations. The first
three clauses remain executable. A user declaration named `fma`
cannot stand in for the intrinsic.

For input radii A, B and C, let P = A × B and S = P + C. Both positive
endpoints fit exactly, as do their negatives. The seed checks their
encodings and walks both grids, including every exponent join down to
the subnormal region. Rounding an exact product inside [−P, P] cannot
take it outside that interval because either endpoint is representable
and closer than any point beyond it. Consequently S bounds the input
to the last rounding in either mode. The [half-gap argument](multiply-add-proofs.md)
bounds the fused error with a single term. The separate case adds the
product half-gap. For the example both endpoints are powers of two.
The last intervals end at 2 and 1, so their half-gaps are 1/16777216
and 1/33554432. Their sum gives the stated bound. A fused expression
with the same inputs admits 1/16777216.

The seed compares the exact aligned sum with the requested ratio using
quotient and remainder arithmetic within `u64`. At the smallest product
radius in binary64, alignment can require 1025 units of 2^−54. A direct
product of the 54-bit remainder and 1025 could overflow. Splitting off
the remainder’s low bit before multiplication keeps the partial products
in range. The comparison retains this bit when testing exact equality.

The product may instead be a direct call to a verified, effect-free,
local or imported two-parameter product of the same type. The seed
reconstructs the proposed edge by declaration identity, including forward
references. The actual operands must be the caller's first two parameters
in order.
The caller's guards entail the helper's guards. A caller marked
`#terminates` may use an unmarked product helper only after replay verifies
both the exact product rule and its use in the caller. The direct edge
still counts toward the termination graph limits. This rule does not
infer totality for arbitrary floating-point helpers or indirect calls.
The checked multiplication
body permits the same tighter product enclosure on the caller's box as
for the inline operation. A matching signature alone is insufficient.
See [numerical dependencies](numerical-dependencies.md).

The mandatory replay pass visits claims in module discovery order and
then in declaration order within a module. It verifies the shape of a
linked claim and its direct product dependency before scheduling the
claim. If the imported product has the wrong body or guards, the
importing claim fails with E0700. No numerical witness is issued.
Independent products, fused operations and separate operations replay
as they are encountered. Linked operations wait until every independent
claim has succeeded. A well-formed product with a refuted bound therefore
reports E0701 at its own declaration, even if a caller precedes it.
The two passes use the same immutable typed trees from this revision.
The 64-claim limit still applies across the entire module graph.

To compare two stream compilers built with the same LLVM settings, run
`python3 tools/test_seed_madd.py --benchmark-replay BEFORE AFTER` with
paths to the two `c100-ir` binaries. The benchmark checks 1, 32 and 63
callers followed by a shared product, reaching 64 claims in the final
case. Each sample includes process startup, parsing, typing and all
mandatory replay. After one warmup per binary it alternates the order
and reports median child CPU time and elapsed time over nine runs.

One Linux x86-64 run compared `48d7a243` with ordered replay, using
LLVM 19 `llc -O=0` for both static compilers. The executable grew from
3,258,272 to 3,262,432 bytes. The machine was shared, so elapsed times
include substantial scheduler delay. These samples establish a local
baseline only.

| Callers | Source bytes | Prior CPU ms | Ordered CPU ms | Prior elapsed ms | Ordered elapsed ms |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 580 | 1.059 | 1.145 | 40.042 | 38.696 |
| 32 | 10,243 | 14.848 | 15.411 | 236.388 | 238.364 |
| 63 | 19,915 | 27.995 | 26.391 | 445.130 | 395.111 |

A smaller proposed bound fails with E0701 only after the seed checks
a violating tie. It uses the product near 768 when the box admits both
operands. For the separate case, adding a negative half-gap to the
already rounded even product creates a second tie in the same direction.
For other boxes it constructs [one or two ties](multiply-add-proofs.md#constructing-counterexamples-inside-the-input-box)
using the input limits. It decodes the exact dyadics, checks the adjacent
encodings and verifies the error against the supplied ratio. For example,
replacing the separate operation's ratio above with `rational(1,16777216)`
now yields E0701. The two ties give error 3/33554432. A narrow binary32
box may still yield E0700 if the enclosure is insufficient and the
checked witness does not violate the proposed bound. Both outcomes
block emission and publication.

## Replaying a failed accuracy bound

Run `bin/c100 check FILE --json` or `bin/c100 prove FILE --json` in the
standalone distribution. For a checked numerical counterexample the
command exits with status 1 and reports `E0701`, `"certificate":"refuted"`
and a `witness` object. Its `args` are **decimal strings**. Keep them
as strings when passing them to the replay tool so binary64 encodings
and large rational denominators retain all their bits.

For example, tightening the binary64 product example above to
`rational(0, 1)` gives this replay command from the installation root.

```sh
bin/c100 eval tools/rounding.c100 --root . replay_product 64 0 1 \
    4649966615260037120 4649966615260037122 4693313761673478146
```

The tool prints `1` for a verified violation. Changing the last word to
`4693313761673478147` gives `-2` for invalid evidence. A replay checks
one arithmetic trace. The compiler binds it to the declaration, input
bounds and proposed error when checking the source.

For products the arguments are the format width, rational numerator
and denominator, both input words and the result word. For
`replay_multiply_add` the order is width, rounding count, three input
bounds, numerator, denominator, three input words, intermediate word
and result word. Fused evaluation uses one rounding and a zero
intermediate. Separate evaluation and checked product helpers use two
roundings and the actual stored product. See [rounding](rounding.md)
for the independent C100 checker.

An insufficient enclosure with no checked violation gives `E0700`
and `"certificate":"unknown"` with no witness. Other failed mandatory
proofs can also report `E0701` without a numerical witness.

## Execution boundary

The existing integer, pointer and aggregate representations carry
unsigned 32-bit and 64-bit payloads. Each operation consumes the
already-evaluated operands. `x*y+z` has two rounding steps and
`fma(x,y,z)` has one. Floating division by zero follows IEEE arithmetic.
A cast to an integer truncates toward zero, then traps with T0009 on
a non-finite or out-of-range result. Unsupported floating environments
trap with T0014 at a checked operation. The seed keeps executable
contracts and rejects unsupported symbolic floating claims. Ordinary
comparisons treat both zeros as equal and every NaN as unequal to
itself. Use a bit predicate to test a zero sign or NaN payload.
Callable signatures retain these distinctions in the predicate syntax.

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

## Direct LLVM

`build/stage3 build build/round.c100 --native --opt 2 -o build/round`
uses [the direct emitter](seed-native.md) for the example above.
A [standalone compiler](self-rebuild.md) can also translate it with
`./c100-ir --print-result < build/round.c100 > build/round.ll`.
This profile covers scalar values, constants, calls, contracts and
arithmetic. Records, arrays, views and typed error payloads preserve
integer encodings when copying floats. Each stored value occupies one
64-bit cell, with the high half cleared for binary32. Copying leaves
signed zero and NaN payloads unchanged.
The checker still replays mandatory exact product and multiply-add claims
before publishing any IR.

The Linux x86-64 backend carries values as integer payloads through
calls, storage and bit conversions. Before a checked numerical operation
it validates MXCSR and the x87 control word against the same masks as
the hosted profile. Unsupported modes trap with T0014. LLVM arithmetic
uses the declared format without fast-math flags. All observable arithmetic
results have canonical NaNs. The sign operations work
on the stored bits. Float-to-integer casts split the exponent and
significand, truncate the magnitude with bounded shifts in i128 and
apply the checked integer narrowing guard. Nonfinite or oversized inputs
produce an out-of-range sentinel for that guard. No out-of-range floating
conversion instruction is executed.

Explicit `fma` uses integer IR emitted by the C100 compiler. It needs
neither a hardware FMA extension nor libm. Each finite term is factored
into an unsigned significand and a power of two. An i128 product keeps
all 106 possible significant bits. The helper aligns each leading bit
at position 125 before shifting the smaller term right by the exponent
difference. A nonzero shifted-out tail sets the low bit. Since the
product has at least 20 trailing zeros after alignment, discarding any
bits requires a gap of at least 21 positions. Such a gap cannot cause
deep cancellation. Near cancellation therefore retains every bit.
The signed sum is normalized and rounded once to nearest, ties to even,
using the subnormal spacing when needed. Zeros, infinities and invalid
operations have separate bit rules.

### Floating-point control checks in native code

The direct emitter and stage-zero LLVM emitter can reuse a successful
control check within a synchronous function invocation. Normally each
function starts unchecked. A probe stays at the first operation that actually
needs it, after operand evaluation. A skipped branch, an empty loop
and a copy of stored bits require no probe. A prior bounds, contract or
depth failure therefore retains priority, and T0014 still names the
first affected expression. Status flags that accumulate during normal
arithmetic do not change the rounding mode or the exception masks.

The compiler omits a probe along a straight-line continuation already
known to be checked. At a control-flow join or loop header it uses a
private readiness bit. The bit can only become true after a successful
probe on that path. Ordinary functions clear it on return from calls, including
indirect calls, foreign code and parallel work. A recursive call or
a worker gets a fresh bit. There is no process-wide or thread-local cache.

In the single-pass direct emitter, a call before the first numerical
operation and outside all loops needs no explicit reset. The bit is
still false and no backedge can revisit the call in this activation.
For example, reading an input length before a numerical loop allows
one probe on the first nonempty iteration. If a call in a loop test
or body was already emitted before the first numerical operation,
that call can execute again. The emitter keeps only straight-line
reuse in that function.

The direct C API has one exception. Each public call, including a staged
view call, starts with a false bit beside its private status and fuel.
The export profile excludes foreign imports, parallelism and suspension
throughout the checked graph. Direct calls to helpers on this thread
share that bit, including recursion. A return invalidates the emitter's
straight-line assumption so a later use consults the current bit.
An indirect call clears the bit on entry and return, even inside a
helper. Independent public calls never share the bit. This changes no
C signature or externally visible storage.

The [boundary tests](../tools/test_float_boundaries.py) switch x87 and
MXCSR modes independently between calls to the same exported chain,
including a skipped loop and a failed check before the first iteration.
See [mesh measurements](../bench/fp-controls.md#sharing-a-check-with-private-helpers).

For integer-to-float casts the stage-zero LLVM emitter now uses the
same guarded single conversion as the direct compiler. It uses the
declared integer width and signedness and rounds directly to the target
format. Even the largest u64 rounds to at most 2^64, finite in both
formats. The runtime helper retains its own checks for conversions
from floats, including truncation and the T0009 range guard. The
stage-zero interpreter still uses the software conversion in both
directions. Coroutine dispatch retains separate checks.

The embedding contract still requires stable controls during ordinary
execution, including signal handling. A probe cannot be atomic with
the following arithmetic. These changes leave the masks, arithmetic
instructions, proof replay and acceptance rules unchanged.

The [native checks](../tools/test_seed_float_native.py) use the
independent exact-rational oracle, the interpreter, all three installed
stages and a standalone stream compiler. They exercise rounding at both
optimization levels, traps with source spans and injected incompatible
floating environments. The [offline job](../.github/installed-native.sh)
also checks separate and fused rounding in a statically linked program.

## Intermediate arithmetic NaNs

For direct scalar arithmetic, the emitter can omit the canonical NaN
selection on an internal edge of a same-format expression. The basic
rule admits a binary sum, difference, product or quotient that feeds
another such operation or a comparison directly. Each instruction keeps its
declared precision and original evaluation order. There is no
reassociation or implicit fusion.

If the intermediate result is a number, the omitted selection would
have returned exactly its bits, including signed zero. If it is a NaN,
the next arithmetic operation also produces a NaN, and a comparison
uses only the unordered result. No status flags are observable in this
profile. The emitter restores the canonical quiet encoding at the
outermost observable arithmetic result, including before unary minus,
conversion, bit inspection or a call or return that can expose bits.
Copies and sign operations still preserve arbitrary input payloads.
The live and freestanding emitters retain the individual selections.

Inside direct loops, including C exports, the compiler selects the
canonical quiet NaN in the floating type before bitcasting the result
to its stored integer representation. The unordered test is unchanged. One arm
supplies the exact canonical bits via a constant bitcast and the other
keeps the rounded operand, including negative zero and subnormals.
A branch weight favors ordered values without excluding NaNs. This lets
LLVM keep a running sum in a floating register. Live workers and the
freestanding transform retain their existing selection and storage
rules. The [public geometry measurements](../bench/geometry-staging.md)
include the cost of staging each borrowed view.

Direct C exports also allow the internal edge to cross a private
scalar local. Every write must be a numeric literal or same-format
binary arithmetic. Immediate arithmetic and comparison operands
can read the intermediate representation. At most one other read
site may exist. That site checks the unsigned magnitude against
infinity and substitutes the canonical quiet encoding for a NaN.
This bit test introduces no floating operation on a skipped path.

The emitter records the decision as a constant in the function's
dominating frame block after it has visited the whole body. An address
borrow, closure capture, other assignment or second ordinary read
forces eager packing for the entire binding, including earlier writes
and loop backedges. A copied or reconstructed input NaN therefore
keeps its own payload. No runtime tag travels with a value or crosses
the ABI. See the [initial measurements](../bench/mesh-locals.md).

Synchronous direct C-import programs can use this rule for locals
initialized from a numeric literal. All later writes must be inside
loops. A call argument counts as an observation, so imported code sees
the canonical bits for an arithmetic NaN. The integer test also works
if an intervening call changed the floating-point controls. Calls retain
their normal control barriers. The rule applies to standalone files
and to unlocked and locked projects. See the [strict reduction
measurements](../bench/fp-reductions.md).

Direct C exports can also look through `abs` on an internal edge.
Clearing the sign preserves the NaN class. If the result goes straight
to arithmetic or comparison, only that class matters for a NaN.
The absolute value still executes with its original environment guard.

For a private magnitude such as `f64 y = abs(x)` with an eligible
arithmetic source, the emitter counts this use as an observation of
`x`. A separate frame constant allows the store to skip the selection
only if **every** read of `y` is an internal edge. Any ordinary read,
borrow, capture or opaque write to `y` restores observation of `x`
before `abs` on all paths. If a later assignment disqualifies `x`,
its arithmetic stores pack eagerly and observation passes through the
stored bits. This matters on a loop backedge where `x` could now hold a
signaling input NaN. A read of `y` never packs that input as an
arithmetic result.

### Scalar loop storage in stage zero

For an ordinary synchronous executable at O2 the stage-zero LLVM
emitter can give private scalar cells distinct local storage. A
candidate must contain a backedge and a floating-point operation or
conversion, have one result cell and use at most 128 frame cells and
512 checked instructions. The compiler still reserves the full
zero-initialized runtime frame with the same depth and allocation
checks. Each private cell also starts at zero. The original inputs
and contiguous call arguments and results stay in the runtime frame.

A local address can only feed a single-cell load or store in its
defining basic block. These uses become direct copies. The compiler
checks every operand for address escapes, including a fused operation's
third input. An indirect memory access, slice operation, multi-cell
copy or unsupported instruction prevents promotion. If any function
in the program returns multiple cells, a candidate containing a call
also keeps its original storage. This bounds the result area even for
an indirect call. Shared libraries, live images, async programs and
O0 keep the previous lowering.

Eligible arithmetic uses the same floating-type NaN selection as
ordinary direct loops. The unordered test and canonical quiet bits
remain, including for fused operations. The [paired results](../bench/fp-cold.md)
cover reductions with and without an integer conversion.

### Private direct calls in C exports

Two independent checks can extend an internal edge across a helper.
Both require a private function and keep the declared argument and
result types, depth and fuel accounting, order of evaluation and
floating environment checks.

* For an argument, the emitter first finishes the callee. A scalar
  parameter is eligible only if every read consumes it as an internal
  edge. Passing it to another proven parameter is allowed. An ordinary
  read, address borrow or capture cancels the decision. Calls to public
  or contracted functions, forward references, self-calls and indirect
  calls pack as usual.
* For a return, an eligible arithmetic local can reach one direct call
  that initializes a fresh scalar local. This requires the entire
  destination to pass the same no-observation test as a private
  magnitude. A second call, taking a function pointer, an earlier
  reference, or a contract prevents this optimization. The emitter
  resolves a private constant after processing all bodies so a later
  reference disables earlier selections too. An opaque return such as
  a reconstructed NaN keeps its original bits.

The checks do not infer that arithmetic is finite. An unobserved
NaN still follows IEEE arithmetic and unordered comparison rules.
No extra arguments or mutable flags cross a function boundary.
The [native export tests](../tools/test_seed_import_native.py) include
both precisions and adversarial direct and indirect callers.

For example, a branch that assigns `x=x*1.0` and an alternative
that assigns `x=x/1.0` can merge before `read(x)`. The argument
observes canonical arithmetic bits even if LLVM later inlines the
call. If either branch assigns `x=f64_from_bits(bits)` or `x=-x`,
all arithmetic assignments to `x` pack eagerly. The first alternative
must preserve the supplied payload, and the second must toggle the
sign of the already canonical result. The same rule applies when the
assignment reaches the observer on a later loop iteration.

The [boundary suite](../tools/test_seed_import_native.py) exercises
these joins, forwarded borrows, shared captures, indirect calls and
transactional output at both precisions. The [direct export
profile](seed-exports.md#seed-limits) rejects suspension and foreign
imports throughout the graph, including in private helpers. Separate
async and C-import test programs verify the eager binary64 encoding
after a yield and at a C function argument, respectively.

The [native vector suite](../tools/test_seed_float_native.py) checks
both widths against the rational reference, including signed zeros,
subnormals, signaling and quiet NaNs, cancellation, infinity and
division by zero. See the [paired geometry runs](../bench/fp-controls.md#intermediate-nans-in-arithmetic-chains).
