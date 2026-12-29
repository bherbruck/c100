# Integer and numerical certificates with the standalone compiler

The Linux x86-64 stream compiler can issue and replay twelve integer
rules, nine byte rules, five slice loop rules, three rules that use
other checked declarations and four numerical rules using only its own
executable. It accepts the same `C100-CERT 1`
artifact bytes as stage zero. Run from the direct package directory.

```sh
set -eu
mkdir -p build
bin/c100-ir --certify midpoint <examples/midpoint.c100 >build/midpoint.cert
{
    cat examples/midpoint.c100
    printf '\000'
    cat build/midpoint.cert
} | bin/c100-ir --replay-proof midpoint
```

The first command reads a single source file and writes a certificate to
standard output. The second reads source bytes, one NUL separator and
the exact artifact through EOF, including its final newline. Extra bytes
invalidate the artifact. Use a file or pipe that preserves the final newline.
Both single-file commands take exactly one function name. Their total
input limit is 4 MiB, including the separator and evidence. The artifact
limit is 8 KiB.

Replay also accepts a root rule pin, for example
`--replay-proof midpoint@ordered-quotient-v1`. Both the single-file and
project modes verify the entire reconstructed rule name and version.
A different root rule fails with E0700 even when a dependency uses
the requested rule. Successful pinned reports include `requiredRule`.

A successful replay writes JSON naming the checked function, its
half-open source byte span, operand width, trust assumptions and checked
claims. Selection reports include signedness. For `midpoint`, the
reported divisor is two. The proof
establishes safe subtraction, a nonzero divisor, safe addition and the
declared range at the typed syntax tree. Neither the whole program nor
the generated machine code is certified. No runtime guards are removed.

### Pin the exact checked values

Append `=PARAMETERS` to a supported rule name in a replay or
`--require-cert` selector. For example, require a 64-bit product with
the source bound 1/1,000,000,000 by using
`product@ieee-product-v1=64:1:1000000000`. The checker compares every
parameter to the values from the successfully replayed proof. A fresh
certificate for a different bound fails, including one that rewrites
the same rational with a different numerator and denominator.

| Rule | Parameters |
| --- | --- |
| `unsigned-pack-v1` | `OUTPUT_WIDTH:X_WIDTH:X_OFFSET:Y_WIDTH:Y_OFFSET:Z_WIDTH` with Z at offset zero |
| `unsigned-field-v1` | `INPUT_WIDTH:BIT_OFFSET:WIDTH` |
| `byte-predicate-v1`, `byte-range-v1` | `MASK` |
| `byte-prefix-v1` | `bounded:MASK` or `clamped:MASK` for the effective accepted set |
| `byte-literal-v1` | 1 through 16 bytes in order, two hex digits per byte |
| `byte-map-v1` | `TABLE` |
| `byte-result-map-v1` | `module.Enum:First,Second,...:CODES` with all members in declaration order |
| `byte-fold-v1` | `RADIX:ORDER` |
| `mapped-byte-fold-v1` | `RADIX:ORDER:TABLE` |
| `ieee-product-v1` | `WIDTH:NUM:DEN` |
| `ieee-fma-v1`, `ieee-mul-add-v1` | `WIDTH:X:Y:Z:NUM:DEN` |
| `ieee-product-add-v1` | `WIDTH:X:Y:Z:NUM:DEN:CHILD_NUM:CHILD_DEN` including the called product's bound |

Field positions count from zero at the least significant bit. Packing
and extraction use canonical decimal parameters. For example,
`make_job@unsigned-pack-v1=64:16:48:8:32:32` requires a 64-bit
result and fields of 16, 8 and 32 bits at offsets 48, 32 and 0.
The selector
`job_kind@unsigned-field-v1=64:32:8` requires bits 32 through 39 of
a 64-bit input. With `--derive-cert`, changing the offset to 16 fails
this pin even when a valid proof exists for the new offset. The live
session retains its previous revision.

Hexadecimal uses lowercase. `MASK` has 64 digits with bit zero at
the right. `TABLE` and `CODES` contain results for inputs 0 through
255. Each table result takes two hex digits. Tagged results take
three digits, a tag of 0 for success or 1 for error followed by the
byte value or zero-based enum ordinal. The complete tagged parameter
string must fit in 8192 bytes. The radix ranges from 2 through 256.
The order is a permutation of the zero-based indices of two to four
arguments, such as `3210`.

Write unsigned decimal fields without leading zeroes. Width is 32 or
64, the three input radii range from 1 through 1000, and denominators
must be positive. Rational components fit unsigned 64-bit integers.
The command planner rejects malformed policies with status 2. A valid
policy that fails replay gives E0700 and status 1. Successful replay
returns the full policy in `requiredRule`. Pinning a rule alone
leaves its parameters free to change when the proof changes.

## Supported rules

| Rule | Claim | Rows |
| --- | --- | ---: |
| [`ordered-quotient-v1`](certificates.md#checked-unsigned-quotient-proposition) | The single expression `x + (y - x) / K` is safe and lies between the two ordered inputs. | 5 |
| [`ordered-calls-v1`](call-certificate.md) | Each call receives ordered arguments and its result remains within the original inclusive interval. | 1 per call + dependency proofs |
| [`branch-selection-v1`](order-certificate.md) | Both tests and the final fallthrough return a value in the declared interval for every ordered pair of bounds. | 8 |
| `integer-minimum-v1` | The result equals an input and is at most both inputs. | 3 |
| `integer-maximum-v1` | The result equals an input and is at least both inputs. | 3 |
| `boolean-selection-v1` | A true flag selects the first integer and a false flag selects the second. | 2 |
| [`checked-affine-v1`](affine-certificate.md) | All intermediate sums and differences fit the integer type and the result satisfies the declared bounds on a nonempty input domain. | 1 + 2 per operation + 1 per postcondition inequality |

For the four selection rules, the integer parameters and result share
an 8-, 16-, 32- or 64-bit signed or unsigned type. The profile treats
`isize` as signed 64-bit on the target and excludes `usize`. The
[extrema examples](../tests/replay/scalars.c100) use a comparison of
parameter names and one return per exit. Extrema and Boolean choice
can use an explicit `else` or a final return. The flag test can negate
the flag. The range rule takes three integer parameters, requires
ordered bounds, then tests two conditions in order before the final
return. It establishes the range alone. A proof does not imply that
an in-range input is returned unchanged.

Try a minimum certificate from the repository with a standalone compiler.

```sh
bin/c100-ir --certify least <tests/replay/scalars.c100 >build/least.cert
{
    cat tests/replay/scalars.c100
    printf '\000'
    cat build/least.cert
} | bin/c100-ir --replay-proof least
```

## Checking every addition and subtraction

A final result that fits can still require an overflowing intermediate.
For example, `(x + 1) - 1` returns `x` in mathematical integers but its
first addition fails at the unsigned maximum. The following proof binds
that step to a strict upper bound on the input.

```sh
cat >build/roundtrip.c100 <<'C100'
module example;
u32 roundtrip(u32 x)
    #requires(x < 4294967295)
    #ensures(result == x)
{
    auto y = x + 1;
    return y - 1;
}
C100
bin/c100 prove build/roundtrip.c100 --certify roundtrip -o build/roundtrip.cert --json
bin/c100 replay-proof build/roundtrip.c100 roundtrip build/roundtrip.cert --json
```

Replay checks an input satisfying every precondition. It then rebuilds
each typed addition and subtraction in evaluation order, including
unused local initializers. Every intermediate needs a lower and upper
bound. Postcondition equality requires both inequalities. Changing
`<` to `<=` above invalidates the previous evidence, and the compiler
cannot issue a new proof because the first addition can now overflow.

Use one or two inputs of the same signed or unsigned 8-, 16- or 32-bit
type as the result. The limit is eight input inequalities, twelve
operations and four output inequalities. The [affine rule](affine-certificate.md)
details the accepted expressions and the `aff` evidence rows. The
standalone constructor and replay checker derive their linear forms
separately from the typed expression tree. Ordinary runtime checks
and mandatory proofs still apply.

## Checking a range across calls

The [quarter example](../examples/quarter.c100) calls the installed
`std.math.midpoint` twice. Its certificate includes one checked proof of
the shared helper. Run from the checkout with the direct install on PATH.

```sh
mkdir -p build
src=examples/quarter.c100
c100 prove "$src" --certify lower_quarter -o build/quarter.cert
c100 replay-proof "$src" lower_quarter build/quarter.cert
c100 run "$src" --require-cert lower_quarter build/quarter.cert
```

Every function takes two ordered inputs and returns the same unsigned
type, `u8`, `u16` or `u32`. Each body returns a quotient expression
or a direct call whose arguments are input names or further direct
calls. The graph can contain at most 16 distinct declarations including
the root, with at most eight calls per body. The 8 KiB artifact limit
also applies. Recursive premises and indirect calls are excluded.

The checker reconstructs declaration identities, signatures, effect
masks, argument positions and call order. It replays shared dependencies
once before their callers. Each call must establish its precondition
from the two input bounds and earlier results. An arbitrary pair of
intermediate values may both lie in range without being ordered.
Reversing the arguments in both the source and the proof still fails
when the reverse order cannot be established. The rule proves the
inclusive range alone. The exact values in the example remain runtime
checks.

## Exact byte predicates

The [`byte-predicate-v1` rule](predicate-certificate.md) checks every
result of an effect-free function with one `u8` input and a Boolean
return. It accepts comparisons of the parameter to byte literals,
`!`, `&&`, `||` and direct calls passing the same parameter. Each body
has one return and no contracts. The checker admits up to 31 postfix
tokens and eight calls in one body, with the same 16-declaration and
8 KiB limits as ordered calls.

The issuer evaluates the checked expression tree. The replay checker
independently evaluates the postfix expression for all 256 inputs.
Every called predicate must already have a verified result table. Four
rows of four 16-bit words bind the exact set for each declaration.
`acceptedBytes` lists accepted values in order. `acceptedMask` encodes
the same set in 64 hexadecimal digits, with bit zero at the right.

For example, a scan of the installed `std/json.c100` reports an
accepted set of 48 through 57 for `digit`. The report describes the
implemented behavior. To require a particular protocol policy, compare
it with an independent specification. The standalone gate takes a
function name and artifact. The stage-zero driver also supports pinning
an explicit expected mask.

## Exact byte conversions

The [`byte-map-v1` rule](map-certificate.md) proves the exact returned
byte and checked arithmetic for all 256 possible inputs of a synchronous,
effect-free `u8 f(u8 x)`. It accepts an optional initial local
`u8 v = x % K;` with a positive literal divisor, then one to seven
ordered guards with one return each and a final default return.
Without a local, the guards and returns use the original parameter.
Each guard compares that same binding with a byte literal or combines
two such tests with `&&` or `||`. A return can be a literal, the binding,
or one addition or subtraction of the two in either order.

From the direct installation directory, verify the actual encoder.

```sh
mkdir -p build
bin/c100-ir --certify-project symbol <std/base64.c100 3<. 4<. >build/symbol.cert
bin/c100-ir --replay-proof-project symbol <std/base64.c100 3<. 4<. 6<build/symbol.cert
```

Read two lowercase hex digits per input from `outputMap`, starting at
input 0. For `symbol` the first three outputs are `414243` (ABC).
The report describes every byte, including values outside the usual
Base64 alphabet index range. An application can compare this table
with its own specification.

The issuer walks guards backwards from the default to find the first
matching exit. Replay scans forwards and checks only the selected
expression for each input. It checks addition and subtraction by
inverting the equation in a wider signed type. Each of 22 rows holds
four words with three nine-bit digits per word, low digit first.
Replay rejects results above 255, nonzero high bits, and any nonzero
padding in the last eight digit positions. A proof with the right
output bytes still fails if the current signature, modulus, tests or
return expressions differ from its reconstructed goal.

### Exact byte results and errors

[`byte-result-map-v1`](map-certificate.md) accepts the same input and
guards with return type `Result<u8,E>`. Each exit directly returns
`Ok(expression)` or `Err(E.Member)`. The expression follows the byte
rules above. The error type must be a resolved enum with 1 to 256
members. The artifact binds its defining module, name, visibility
and every member in declaration order, including unused members.

```sh
mkdir -p build
bin/c100-ir --certify-project sextet <std/base64.c100 3<. 4<. >build/sextet.cert
bin/c100-ir --replay-proof-project sextet <std/base64.c100 3<. 4<. 6<build/sextet.cert
```

For each input from 0 through 255, read **three** hex digits in
`outputMap`. Values `000` through `0ff` encode successful bytes. Values
`100` through `1ff` encode an error. Subtract `0x100` to index the
reported `errorMembers` of `errorType`. In `std.base64.sextet`, input 65
(`A`) yields `000` for `Ok(0)`. Input 61 (`=`) yields `103` for
`Err(Base64Error.InvalidPadding)`. The same rule verifies
`std.utf8.continuation` on every byte.

Replay checks the selected return constructor before its payload.
For an error it compares the member at the supplied ordinal against
the exact declaration referenced by the expression. For a success it
still requires the mathematical result to fit a byte. Even when an
addition would produce 256, an error code of `100` cannot satisfy the
proof for that addition. These checks cover individual conversions.
They make no claim about higher-level decoder behavior.

## Matching an exact byte sequence

The [`byte-literal-v1` rule](window-certificate.md#literal-matching)
covers a recognizer with one shared byte slice and two `usize` positions.
It checks the range guard, the exact length and a left-to-right sequence
of 1 to 16 byte comparisons. A reversed or out-of-bounds range returns
false. For an in-bounds range, the result is true exactly when the bytes
equal the literal in the report. `literalHex` preserves leading zeros
and `windowLength` counts bytes.

For example, in the direct installation directory, pass the directory
itself as the project and standard library roots. This lets the checker
verify that the declaration belongs to the installed `std.http`.

```sh
mkdir -p build
bin/c100-ir --certify-project options_method <std/http.c100 3<. 4<. >build/options.cert
bin/c100-ir --replay-proof-project options_method <std/http.c100 3<. 4<. 6<build/options.cert
```

The replay report gives `4f5054494f4e53` for `OPTIONS`. The same rule
checks `connect_method` against `CONNECT`. Neither recognizer proof
establishes the correctness of its HTTP caller.

Replay checks the three order classes for each guard, one successful
witness, all byte comparison outcomes and a separate row per read.
The first two guards establish `start <= end <= data.len` before the
subtraction. The third requires `end - start == n`. Each displacement
`d` must be the next position from zero, and its row must give the
exact remaining space `n - d - 1`. Thus both `start + d` and the read
fit, even at positions skipped by short-circuit evaluation.

## Reading and writing unsigned words

The [`byte-read-v1`](read-certificate.md) and
[`byte-write-v1`](write-certificate.md) rules cover all eight
[standard I/O functions](../std/io.c100) for 16- and 32-bit unsigned
words in either byte order. The reader needs a valid shared byte slice.
The writer needs exclusive access to a valid mutable byte slice.

From the direct installation directory, issue and replay both proofs.

```sh
mkdir -p build
for name in read_u32_le write_u32_le; do
    bin/c100-ir --certify-project "$name" <std/io.c100 3<. 4<. >"build/$name.cert"
    bin/c100-ir --replay-proof-project "$name" <std/io.c100 3<. 4<. 6<"build/$name.cert"
done
```

The report gives the word `width`, the reconstructed `byteOrder` and
the nominal `errorType`. Replay checks all three order classes for
each guard. An offset beyond the slice returns `InvalidOffset` before
subtracting. A valid position with too few bytes, including a position
equal to the slice length, returns `Truncated`. Neither path accesses
the buffer contents.

For success, replay checks nonnegative linear combinations that bound
every index. A reader loads consecutive bytes and combines them with
checked multiplication by 256 and addition. A writer splits the input
word into digits using division and remainder. Replay checks each
digit’s significance and the exact set of writes. The prefix and suffix
are unchanged, and the returned offset follows the last written byte.
Changing the order requires fresh evidence even if the operation
remains within bounds. The certificate leaves all runtime checks in
place.

## Loop induction over slices

The standalone checker now replays the following rules for checked
loops with one invariant and one decreasing measure. It binds each
load, store and return to the original declaration. The rows prove
index and update bounds, preservation of the invariant, and strict
decrease before establishing the result or the exact writes.

| Rule | Example | Additional claim |
| --- | --- | --- |
| [`slice-scan-v2`](scan-certificate.md) | `std.mem.find_byte` | The first index satisfying the actual comparison or the length if no element matches. |
| [`slice-fill-v1`](fill-certificate.md) | `std.mem.fill` | Every index in an exclusively borrowed slice receives the supplied value exactly once. |
| [`slice-compare-v1`](compare-certificate.md) | `std.mem.compare` | The sign of the first differing element or, after a shared prefix, the length comparison. |
| [`slice-bisect-v1`](bisect-certificate.md) | Bisection with another comparison | The returned position is within the inclusive bounds from zero to the length. |
| [`slice-bisect-v2`](bisect-certificate.md) | `std.search.lower_bound` | For a nondecreasing input, the first index whose element is at least the key or the length if absent. |
| [`byte-range-v1`](window-certificate.md) | `std.http.text_bytes` | Invalid ranges return false. A valid half-open range passes exactly when every byte belongs to the reported set. |

From the installation directory, inspect the conditional proof.

```sh
mkdir -p build
bin/c100-ir --certify-project lower_bound <std/search.c100 3<. 4<. >build/bound.cert
bin/c100-ir --replay-proof-project lower_bound <std/search.c100 3<. 4<. 6<build/bound.cert
```

Bisection proves safety, termination and the result bound on **any**
input. Only the strict less-than comparison receives the additional
`conditional` report. The caller must establish its
`nondecreasing(a)` assumption. The checker does not inspect a runtime
array for sortedness.

The byte range checker proves the two entry guards, the empty case,
each step over a byte and exhaustion. It evaluates the rejection test
on every possible byte and verifies the complement in `acceptedMask`
and `acceptedBytes`. A rejection test can combine comparisons, Boolean
operators and direct calls to [byte predicates](predicate-certificate.md).
For example, `if (!digit(x)) { return false; }` accepts the exact set
proved for `digit`. The argument must be the byte just loaded from the
slice. Up to eight call sites may appear in one rejection test.

Each distinct helper contributes four `set` rows. Replay checks these
tables in dependency order before checking the range's 24 `rng` rows.
An edited helper needs a fresh proof even when its new expression
accepts the same bytes. A stale table cannot authorize a reload.

For both byte ranges and prefixes, a loop with `#decreases` in a
function without `#terminates` can call a contract-free `bool(u8)`
predicate that explicitly declares termination and zero effects.
The compiler checks the argument and independently proves the callee's
totality. A `#terminates` caller can also use eligible helpers checked
through its termination graph.

## Checking a caller and its dependencies

| Rule | Standard library examples | Caller rows |
| --- | --- | ---: |
| [`slice-equal-v1`](equal-certificate.md) | `std.mem.equal` | 6 |
| [`byte-prefix-v1`](prefix-certificate.md) | `std.http.skip_space`, `std.json.digits` | 20 |
| [`mapped-byte-fold-v1`](fold-certificate.md#mapped-fold) | `std.json.unit_value` | 18 + window length |

The certificate binds the called declarations by module, name, signature
and typed goal. Replay checks dependencies before the caller. A helper
used more than once needs one proof. The graph has room for 16 functions
including the caller. The 8 KiB limit applies to the complete artifact.

Slice equality requires a checked lexicographic comparator of the same
element type. Replay checks both unequal-length exits, both argument
bindings and all three ordering results at equal lengths. The prefix
rule checks either a bounded start or a clamp to the slice length. It
checks the loop's accepted set against the entire predicate table or
its complement, then checks progress, first rejection and exhaustion.
The mapped fold reads two to four bytes. Replay checks each offset
against the guarded window, each positional weight against the fold
and all 256 map outputs against the proposed extrema. Repeating a
minimizing or maximizing byte attains each reported bound.

The direct compiler and stage zero now check the same 48 of 216
declarations across 26 standard modules. The remaining 168 have no
matching certificate rule. This count measures coverage of the typed
goals in these modules. It makes no claim about whole programs or
native code.

The [optional sum rule](certificate-coverage.md#optional-sums) proves
the overflow decision and exact successful value of
`std.workers.checked_sum`. It covers each unsigned width. Replay
binds the literal cutoff and both pairs of operands. A changed guard
or repeated operand cannot establish the theorem.

The [packing rule](certificate-coverage.md#packing-three-fields)
checks `std.workers.make_job`. It binds three widths and two literal
multipliers, proves both products and sums fit and verifies every
output bit, including the unused byte.

The [packed field rule](certificate-coverage.md#packed-fields) checks
the operation byte and payload word of `std.workers` messages. It
binds the exact unsigned divisor and modulus, validates every source
bit position and checks a witness reaching the maximum result.

The [guarded division rule](certificate-coverage.md#guarded-division)
checks `std.workers.share` including the zero-divisor path. Replay
requires both input binders in the right order and checks the actual
guard and return for each divisor and quotient class.

The [status selection rule](certificate-coverage.md#status-selection)
also covers `std.net.after_close`. The standalone extractor records the
three guard comparisons and four actual return selectors. Its checker
recomputes the first matching exit for all nine sign pairs and compares
the exact binder or literal with the required status policy.

From the package root, replay this proof as a required check on the
installed module.

```sh
bin/c100 prove std/net.c100 --certify after_close -o build/close.cert --json
bin/c100 check std/net.c100 --require-cert after_close@status-selection-v1 build/close.cert --json
```

Both plain and JSON checks retain the installed source descriptor and
verify its identity and contents, the dependency lock and the proof
bytes before reporting success. A project copy of `std.net` still fails
the standard module identity check even if it has identical bytes.

## Checking a classifier’s return range

The [`byte-partition-v1` rule](byte-certificate.md) requires one byte
input and a `#pure #terminates` classifier with an inclusive result bound.
The result type can be `u8`, `u16`, `u32`, `u64` or `usize`. Each of one
through seven branches compares the input with a literal using `<` or
`<=` and returns a literal. A final literal return covers the remaining
inputs. Each bound and return must fit the result type and a signed
32-bit integer.

The issuer supplies a half-open interval for each exit. Replay requires
nonempty intervals that cover all 256 inputs exactly once. For each
byte it checks the first matching branch and the claimed result bound.
The [width classifier](../std/position.c100) illustrates this distinction.
Its result is always between one and four. A caller still needs to
validate the UTF-8 input separately.

## Verifying a positional sum of bytes

A [`byte-fold-v1` proof](fold-certificate.md) checks a left-associated
sum of two, three or four `u8` arguments. The first widens to `u32`.
Each step multiplies the accumulator by a common radix from 2 through
256, then adds another widened input. The expression may store a single
prefix in a local `u32`. Every input must occur exactly once.

The issuer derives bounds with the geometric sum formula. Replay checks
the parameter permutation and each coefficient, then computes the
intermediate product and sum bounds step by step. Both 16-bit halves
of each bound must match the submitted rows. The reported maximum
is attained when all inputs are 255. For the little-endian helper in
[`std.compress`](../std/compress.c100), the weights are 16,777,216,
65,536, 256 and 1, in reverse parameter order. Its maximum is
4,294,967,295.

## Strict floating-point evidence

| Rule | Claim | Rows |
| --- | --- | ---: |
| [`ieee-product-v1`](float-proofs.md) | A product of finite operands with magnitudes at most 1,000 is finite and within the claimed absolute error. | 2 |
| [`ieee-fma-v1`](multiply-add-proofs.md) | A fused multiply-add has one rounding at the sum. | 3 |
| [`ieee-mul-add-v1`](multiply-add-proofs.md) | A separate multiplication and addition have two roundings. | 3 |
| [`ieee-product-add-v1`](numerical-dependencies.md) | The caller satisfies a product helper’s preconditions and both roundings meet the claimed bound. | 2 helper + 4 caller |

Use the exact clauses from the [product](../examples/numerical/accuracy.c100)
or [multiply-add](../examples/numerical/multiply_add.c100) examples.
All inputs and the result must share one format, `f32` or `f64`. The
three-input rules accept individual integer radii from 1 through 1,000.
The represented operands determine the claim. It excludes initial
conversion from real inputs and general floating-point programs.

```sh
src=examples/numerical/multiply_add.c100
bin/c100-ir --certify separate <"$src" >build/separate.cert
{
    cat "$src"
    printf '\000'
    cat build/separate.cert
} | bin/c100-ir --replay-proof separate
```

Both commands require the ordinary accuracy proof to succeed first.
The checker binds the submitted radii to the typed guard literals and
validates product and sum ranges, exponent intervals, rounding count
and exact error units. No proposed exponent is used in a power until
checked. Replay uses integer arithmetic to check the dyadic grid,
including subnormals, under round-to-nearest ties-to-even. For the
separate case, the two half-gaps are aligned before addition. The
[closed-interval rule](multiply-add-proofs.md#evidence) also covers
products and sums ending exactly at a power of two, including imported
calls. Existing successful v1 proofs keep their original rows.
Replay retains the exact numerator and denominator as decimal strings. A
change to either field requires matching evidence even if the ratio
is mathematically unchanged. A helper call requires separate dependency
evidence and cannot use a direct two-rounding certificate.

For the dependency rule, the [caller](../examples/numerical/product_add.c100)
can invoke an imported [product](../examples/numerical/accuracy.c100)
or use `return product(x, y) + z;` with a local helper. A local helper
can follow the caller in the file.
The certificate binds both function names, signatures, modifiers,
declared and inferred effects, and exact error fractions. Replay checks
the two product rows before the caller’s three numerical rows and one
argument-binding row. It uses the verified operation on the caller’s
possibly narrower input range. A change to the call target or the
helper’s claim invalidates the old evidence.

## Projects and locked dependencies

### Certificates for a project entry

Use the installed compiler from the source checkout. This example
selects the async task `job` as the application entry and checks a
numerical claim about `blend` and its imported helper.

```sh
mkdir checked-app
cp examples/numerical/accuracy.c100 checked-app/
cp examples/numerical/product_add.c100 checked-app/main.c100
printf '\nasync i32 job(){await yield_now(); return 0;}\n' >>checked-app/main.c100
c100 lock --project checked-app --entry --async job -o app-pins
c100 prove --project checked-app --entry --async job --locked app-pins \
    --certify blend -o blend.cert --strict --proof-cache app-cache --json
c100 replay-proof --project checked-app --entry --async job --locked app-pins \
    blend@ieee-product-add-v1 blend.cert
c100 check --project checked-app --entry --async job --locked app-pins \
    --require-cert blend@ieee-product-add-v1 blend.cert --json
```

Place `--entry` immediately after the project directory. Omit
`--async NAME` to require a synchronous `i32 main()`. The entry check
runs on each request, including cache hits. It never starts the task.
The certificate covers the selected function in `main.c100` and the
claims it uses. It makes no claim about the task, the entire program or
native code. Its bytes match file-based issuance for the same proposition.

Issuance and replay use private copies of the entry and dependency
lock. Without `--locked PINS` the driver captures a temporary lock.
Strict issuance checks all obligations before cache lookup. The driver
replays even cached evidence, then rechecks source and dependency inputs
before publishing. A rejected candidate preserves the previous artifact.
The output cannot be a source, a symlink, a multiply linked file or a
file in the selected lock directory. Replay rechecks the evidence bytes
before reporting success. Keep the project and output directories stable
during the command. Both operations use temporary files and the installed
driver’s filesystem utilities.

### Certificates for a file

With a standalone installation on PATH, run this from the checkout.

```sh
src=examples/numerical/product_add.c100
mkdir -p build
c100 lock "$src" -o build/product.lock
c100 prove "$src" --locked build/product.lock --certify blend -o build/blend.cert
c100 replay-proof "$src" blend build/blend.cert --locked build/product.lock
c100 check "$src" --locked build/product.lock --require-cert blend build/blend.cert
```

The entry directory is the default import root. Override it with
`--root DIR`. All supported rules support an entry that imports modules.
The selected function must belong to the entry. Its dependency uses
the fully qualified name of the resolved declaration, even when two
modules export the same function name. A valid lock binds the module
graph and exact imported bytes. Without a supplied lock a changed
comment may leave a proposition valid. With a supplied lock the same
edit fails with `E0304`. See [command snapshots](direct-dist.md#require-evidence-before-using-a-program)
for how issuance and guarded execution share a graph.

The low-level project modes use regular files and Linux directory
descriptors. Here `stream` names the installed `bin/c100-ir` and `dist`
names its installation root, containing `std/`.

```sh
"$stream" --certify-project-locked blend < "$src" \
    3< examples/numerical 4< "$dist" 5< build/product.lock > build/other.cert
"$stream" --replay-proof-project-locked blend < "$src" \
    3< examples/numerical 4< "$dist" 5< build/product.lock 6< build/other.cert
```

For unlocked requests use `--certify-project` or `--replay-proof-project`
and omit descriptor 5. These modes use the ordinary project limits and
resolver. Evidence is read separately from the source graph. Missing,
truncated, oversized or nonregular evidence fails replay.

## Verify the complete graph first

Use `--strict` on a file to require every selected symbolic obligation
to pass before issuing a certificate or scanning coverage.

```sh
c100 prove examples/midpoint.c100 --strict --certify midpoint -o build/midpoint.cert --json
c100 prove examples/midpoint.c100 --strict --certificate-coverage --json
```

Both commands use one entry snapshot and dependency lock. The strict
check runs before any proof cache lookup. An unknown or refuted check,
even in an unrelated function or import, exits 1. JSON reports include
the diagnostics and omit the certificate and coverage rows. Existing
evidence and cache entries stay intact. Each certificate still requires
independent replay. The strict check adds no claims to the artifact.

The installed compiler can produce a formula inventory larger than
the planner’s 4 MiB input limit. For these two commands the driver asks
`--inventory-strict-locked 1` for a compact result on success. The compiler
still analyzes every selected body. The planner checks the obligation
version, strict and timeout flags, and a revision from a fresh locked
graph check. The goal count must match both the symbolic total and the
proved count, with every other verdict, guarded count and blocked count
zero. A malformed or stale success exits 2 before any cache access, scan
or issuance. The compiler remains responsible for verifying the claims.
Mode 0 and public `prove FILE --strict --json` still return the full
inventory. A blocked check produces the same diagnostics in both modes.

Strict scans use the same temporary staging tools as issuance. A plain
scan still runs with an empty PATH. For an installed `std.*` file the
launcher holds the original file open and rechecks its identity. A copy
outside the installed library cannot claim that module name.

## Publishing a checked certificate

For `prove FILE --certify NAME -o CERT`, the standalone driver keeps the
output directory open throughout issuance. Before publishing it checks
the original entry and any supplied lock against private copies. It also
checks the graph again under the same dependency lock, including imports
that have no proof obligations. These checks apply with or without
`--strict` and on cache hits.

The C100 planner compares the file and lock identities, compiler tools,
import root, output directory and any existing destination with their
original observations. A replacement of the file or supplied lock aborts
publication even if the replacement contains identical bytes. The existing
destination must be a regular file with one link. A new destination uses
a no-clobber rename to preserve a competing file.

For both file and project entry certificates the checker replays a private
copy. The planner compares that copy with the staged product byte for byte
before any cache updates and again before the public rename. It checks both
file sizes against the 8192-byte limit. A changed graph, missing observation
or different product stops publication. The output directory, installed
tools and private staging area must remain trusted. A writer can still race
the final replacement of an existing file after its last check.

## Reusing checked lemmas

All supported rules can use the [persistent lemma cache](proof-cache.md)
during issuance. For example, run these two commands from the checkout
with the standalone installation on PATH.

```sh
mkdir -p build
c100 prove examples/midpoint.c100 --certify midpoint \
    --proof-cache build/lemmas -o build/first.cert --json
c100 prove examples/midpoint.c100 --certify midpoint \
    --proof-cache build/lemmas -o build/second.cert --json
```

On a full hit the second command reports `"cacheHit":true` and
`"derive_ns":0`. It still rechecks the source and replays every proof
row, including all transitive dependencies in dependency order. A
private snapshot and lock keep the source and imports consistent
across those passes. Pass `--locked PIN` to require a specific graph.
Neither replay, coverage nor `--require-cert` consults this cache.

Stage zero and the direct compiler share the same 64 slots and
`C100-LEMMA 1` records. The root name and module are placeholders.
The target, width, arithmetic profile, premises, rule versions,
operations, claims, called declarations and reachable helper goals
remain in the exact key. A slot collision can cost a hit. The driver
binds the checked input's module and function name into the candidate.
Only the independent locked replay can accept it as a certificate.
No execution guard changes.

Use a separate cache directory owned by the current user with mode
0700. The driver can create the final directory. Write the public
certificate outside it. The Linux adapter holds the directory open,
rejects symlinks along its path and refuses nonregular, linked,
foreign-owned or unrelated files in a selected slot. Keep the private
directory under your control. The installed adapter uses `/proc/self/fd`,
GNU coreutils, `cmp` and an exclusive `flock` on the cache directory from
lookup through publication. Each slot holds at most 8 KiB and publication
uses atomic replacement. Corrupt recognized records can be replaced only
after fresh checked issuance. A failed request leaves the previous public
certificate untouched.

The C100 planner schedules replay or fresh issuance from the worker's
exit status and whether it produced output or diagnostics. A clean lookup
that returns a candidate starts independent replay. A missing lemma
starts fresh issuance. If replay rejects the candidate with status 1,
the planner schedules one fresh derivation and replay. A replay failure
with status greater than 1 stops the command with that status and the
worker's diagnostics. A successful lookup or replay with empty output
or unexpected diagnostics fails with status 2.

The planner records each scheduled action with a monotonic timestamp.
Before accepting a hit or writing a slot, it independently requires a
complete sequence of events and a valid replay report for the requested
function. It checks each slot number against the goal manifest and
compares every staged record with its local header and the corresponding
rows of the replayed certificate. A missing or corrupt final row stops the whole
plan before the first replacement. A hit requires an exact match for
every existing row and authorizes no writes.

For each slot the planner checks the owner, directory and file identity
in [one named batch](build-cache.md#standalone-builds), then uses the
observed file size to delimit the binary record. The reader
takes at most 8,193 bytes, so an oversized recognized record is always
a miss. A short read or an incomplete observation aborts the request.
The planner validates all observations against the expected slot order
before deciding whether to derive new evidence, even if the first slot
is absent. It reuses those exact bytes in the transaction and compares
them with fresh observations before publication.

After a fresh replay the planner splits all lemmas in manifest order
in one pass. It checks the complete certificate, including the last
row and the producer's completion marker, before emitting any bytes.
A single lemma goes straight into private staging. For multiple lemmas
the adapter reads bounded byte counts and copies records with `dd`.
The last record runs to EOF, with one extra byte allowed in the read
so the transaction check can reject a suffix. No split authorizes a
write to the cache. The transaction check independently reconstructs
each expected record and compares it with staging.

In ten alternating cold-cache runs per version on a busy Linux x86-64
CPU, the four-lemma diamond in
[`certificate_cache`](../tools/test_direct_commands.py) went from 113
successful process launches to 107 compared with `5ec7ad16`. Median
end-to-end time fell from 1,292 to 1,158 ms. The single-lemma
`midpoint` example went from 77 launches to 76 and from 814 to 778 ms.
Both runs used `prove FILE --certify NAME --proof-cache cache --json -o cert`
with a previously created output. The certificate and all slot bytes
matched in every run. Host load affects timings more than launch counts.

Before the first rename, the planner compares the private certificate
and all staged lemmas against those checked bytes again. It checks the
requested directory against the open descriptor and compares each
destination's identity, metadata and bounded contents with the original
observation. It skips a slot if another writer has installed a recognized
record there or removed the old one. New slots use a no-clobber rename.
If that rename leaves the staged file in place, the adapter requires
a fresh planner observation of a recognized competing record in that
slot, regardless of the utility's exit status. The current certificate
still comes from the checked private copy.
Unrelated files, unsafe paths, a changed directory or damaged staging
abort publication.

Slot review can span several reads. After review and before any cache
write, the launcher asks the compiler to check the locked graph again
and the planner to recheck the publication inputs, destination and
product. A change detected here leaves the previous slots and public
certificate alone. This check also runs on a hit. The
[publication tests](../tools/test_direct_commands.py) change the source,
an import, the lock and the output after slot review. They cover
creation, a hit and a collision with an existing lemma.

These checks cannot freeze the filesystem. Keep the inputs stable
until the command returns. A save after the last check may race the
rename and the public certificate has a separate final check.

Each rename is atomic on its own. A writer that ignores the directory
lock can still race the final replacement of an existing slot. An I/O
failure can leave a mix of old and new records, so every future lookup
still needs replay.

`lemmas` counts the reachable declarations including
the root. `lemmaHits` counts records that match the checked local
derivations, including unchanged records on a partial miss. The direct
timings measure elapsed nanoseconds around complete subprocesses.
For each event the installed C100 planner uses its existing Linux
`clock_gettime(CLOCK_MONOTONIC)` adapter once. The checked policy validates
both fields and the range 0 through 2^63 − 1 before splitting the
sample into three base-1,000,000,000 limbs. The planner reconstructs the
decimal nanosecond value, including zero. No external date utility or
wall clock adjustment enters the measurement.
`derive_ns` covers fresh issuance, `replay_ns` covers all locked replay
attempts and `cache_ns` includes goal reconstruction, slot reads and
staging. The measurement ends before final plan validation and slot
replacement. The planner checks the order of the clock readings and
rejects missing readings or a backwards clock. These times include
process startup. File operations and checking extra passes can outweigh
construction for small goals.

The internal `--proof-goals-project-locked NAME` mode uses the same
descriptors as locked issuance. It emits a bound header and a sequence
of slot seeds, local row counts and canonical lemma headers. This binary
manifest carries no proof rows or verdict. The planner uses it to
assemble a candidate for replay and check the split and publication
plan for an already replayed artifact.

## Scanning a module

The standalone driver reports the certificate status of every named
function in a checked entry file. With the direct installation on PATH,
run these commands from the checkout.

```sh
c100 prove examples/midpoint.c100 --certificate-coverage --json
c100 prove examples/numerical/product_add.c100 --certificate-coverage --json --locked build/product.lock
```

Use `--root DIR` for a different import root. A plain scan checks the
source graph once. It visits private and public declarations, async functions
and generic templates in source order. Specializations, anonymous bodies
and imported functions do not add rows. Unused templates are syntax-checked
without certifying a generic body. Source errors and mandatory
proof failures return a diagnostic with no partial inventory.

Each root gets a fresh proof graph and candidate. The checker counts
serialized evidence bytes and replays the rows in memory without writing
artifacts or consulting a proof cache. The schema 1 report uses
`scope: "root-source-functions"` and the following outcomes.

| Row | Meaning | Effect on exit status |
| --- | --- | --- |
| `checked` | All listed claims passed replay. | 0 |
| `unsupported` | No implemented rule matches this declaration. | 0 |
| `rejected` | A recognized proposition failed verification. | 1 |
| `tool failure` | The candidate exceeded 8 KiB. The row records the limit and the next declaration still runs. | 2 |

The highest status wins. An empty module succeeds. Read
`summary.checked` and `summary.unsupported` alongside `ok`. A successful
scan can contain functions with no replayed claims. Use `--require-cert`
when specific evidence is mandatory. The separate [standalone obligation inventory](proof-inventory.md#standalone-inventory)
reports symbolic outcomes and supports strict refusal without issuing
evidence. The stage-zero driver retains the broader [rule matrix](certificate-coverage.md)
and symbolic reasoning.

The raw single-file form is `c100-ir --certificate-coverage`. For a file
with imports use `--certificate-coverage-project` or
`--certificate-coverage-project-locked` with the same source and
directory descriptors as issuance.

## Scanning a project

```sh
c100 prove --project examples/project --certificate-coverage --json
c100 lock --project examples/project -o build/suite-pins
c100 prove --project examples/project --certificate-coverage --json --locked build/suite-pins
```

Run these commands in a checkout with the examples and an existing
`build` directory. The standalone scan follows the same discovery rules
as `doc --project`. It visits direct `tests/*.c100` roots in byte order
and descends through imports in source order. Installed `std.*` modules
are checked but omitted from the census. Each physical local file appears
once, under its first relative path. Two files declaring the same module
remain separate. No application entry is required.

The schema 1 report has scope `project-source-functions`. Each item in
`modules` contains a `path` and the module's own `coverage` report.
Declaration spans are byte offsets in that file. Private declarations
and generic templates are included. The summary counts modules and adds
their row counters. The highest row status wins across all modules.
A rejected claim or oversized artifact leaves the other rows visible.
An invalid root, mandatory proof failure or stale lock suppresses the
entire report.

During both passes, the installed launcher marks each requested root.
The compiler records the checked module count and marks every function
row with its replay status. Before publishing, it verifies the module
count and all four status counts, including on repeated visits to a
shared file. These checks catch omissions even if both passes lose the
same records. A missing compiler or planner, an incomplete scan or
a change detected on the second pass exits 2 without JSON. An individual
artifact size failure instead produces a `tool failure` row in a complete
report and exits 2.

See [project proof commands](direct-dist.md#prove-a-project-entry-or-scan-a-test-suite)
for bounds, lock directories and entry-only analysis.

## Reading a refusal

For the installed `bin/c100 prove FILE --certify NAME -o CERT --json`
command, a failure leaves an existing artifact untouched. Source and
mandatory proof errors use the same first diagnostic as `check --json`,
including file-relative locations for imported modules. A named proof
failure reports `unsupported` or `rejected` with no checked claims.
An artifact over 8192 bytes reports `tool failure` with
`failure: "artifact-size-limit"` and exits 2. A cached refusal never
claims a hit. Timings and lemma counts apply to successful issuance.

When a file proof or named certificate request fails, the launcher
can ask the compiler for diagnostic detail against the private entry
and the dependency lock available for that pass. The C100 planner
matches the original error code and graph byte span against the retry,
then checks the complete JSON failure before forwarding it. A diagnostic
in an import can have a smaller file-relative offset but must preserve
the span length. Capacity failures must match the original resource
message. An issuer refusal must match the requested function or report
a missing target. Only a matching artifact-size report can raise the
exit status from 1 to 2.

A changed error, passing retry or malformed report leaves the original
rejection in effect. In that case the response has `ok: false`, a null
revision and an empty diagnostic list. This comparison cannot detect
an unlocked edit that preserves the same error code and graph span.
Use a lock to bind the dependency bytes. A completed strict inventory
with unresolved obligations retains its original report without a retry.

The named [increment example](../examples/numerical/increment_delta.c100)
also has a checked refutation for binary32 and binary64. The checker
requires the exact finite-input contract, a result equal to one and
the expression `(x + 1.0) - x`. At two raised to the precision of the
format, one is half the distance to the next representable number.
The sum rounds to the even lower word and subtraction returns zero.
The `E0701` report includes decimal bit strings that can be replayed
with `tools/rounding.c100` using `replay_increment`. Counterexamples
do not authorize compilation or remove runtime guards.

Both raw stream commands run the ordinary seed checker, including mandatory
theorems in unselected functions. Any source error stops the command.
A checked numerical counterexample reports `E0701`. An unresolved
accuracy obligation or rejected proof reports `E0700`. Both exit with
status 1. For a certificate refusal, the span on standard error helps
identify what failed.

| Span | Interpretation |
| --- | --- |
| `[0,0)` | No matching ordinary function was selected. |
| Selected declaration | The function does not match a supported proposition. |
| Function name | Evidence is missing, malformed, stale or oversized, or the checker rejected a candidate. |

No failed proof writes a certificate or success report. The shell
opens redirected files before the compiler starts. To keep an existing
certificate on failure, direct output to a fresh file and rename it
only on success. A usage error or stream I/O failure exits with 2.

## What the checker trusts

The [C100 compiler](../compiler/seed.c100) reconstructs all clauses,
operand types, binder identities, branch tests and returned expressions
from the checked declaration. A renamed parameter can preserve a proof.
Changing the module, function, width, divisor, comparison or exit
requires matching evidence. The rules exclude generic instances,
asynchronous functions, additional statements and additional contracts.
The single-file and live modes exclude imports. The installed standard
library can supply imports under the reserved `std` namespace. A copied
entry cannot claim that namespace.

Generation and replay use a shared verifier. Replay reads the candidate
rows from the supplied artifact and skips generation. The embedded
rules mirror the [C100 replay kernel](../tools/cert.c100).

The quotient rule accepts `u8`, `u16` and `u32` with a positive literal
divisor at most 2,147,483,647 that fits the selected type. Verification
checks the entry witness, permitted earlier facts, nonnegative weights,
fixed edge order and exact integer coefficients. It relies on natural
division and nonnegative linear combinations.

For order rules, replacing distinct input values with consecutive ranks
preserves every admitted comparison and exit. The checker enumerates
all rank assignments consistent with the entry condition, including
ties. It checks each row against the actual branch order and verifies
the selected result against the contract. For Boolean choice it checks
both flag values and the selected parameter identity. A forged trace
that faithfully reports a wrong return still fails replay.

See [required evidence](direct-dist.md#require-evidence-before-using-a-program)
for checked publication. Other certificate families remain in the [stage-zero driver](certificates.md).

From the repository, the [interchange test](../tools/test_seed_certificates.py)
checks both issuers against both replay paths and tests mutations of
source, header, numeric fields and row dependencies. It also compares
branch selection against an independent oracle on concrete inputs and
uses exact rational arithmetic to check both floating formats. When
testing a stream with guarded live sessions, add `--guarded-live` to
exercise rejection of stale numerical and range evidence and revision rollback.

```sh
python3 tools/test_seed_certificates.py --stream bin/c100-ir --zero build/c100
```
