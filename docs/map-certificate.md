# Exact results for byte conversions

`byte-map-v1` checks `u8 f(u8 x)`. `byte-result-map-v1` checks
`Result<u8,E> f(u8 x)` for an enum `E`. Replay establishes termination,
checked arithmetic and the exact first return for **each** of the 256
possible inputs. For a tagged result this includes whether the function
returns `Ok` or `Err` and the payload in either case.

For example, [std.base64](../std/base64.c100) maps input 65 to `Ok(0)`,
61 to `Err(Base64Error.InvalidPadding)` and 0 to
`Err(Base64Error.InvalidByte)` in `sextet`.

```sh
build/c100 prove std/base64.c100 --certify sextet -o build/sextet.cert --json
build/c100 replay-proof std/base64.c100 sextet build/sextet.cert --json
```

## Reading a result or enforcing a policy

Only successful reports include `outputMap`. Read fixed-width lowercase
hex values from the left in input order 0 through 255.

| Rule | Digits per input | Meaning |
| --- | --- | --- |
| `byte-map-v1` | 2 | `00` through `ff` give the returned byte. |
| `byte-result-map-v1` | 3 | `000` through `0ff` give an `Ok` payload. Subtract 256 from `100` through `1ff` to obtain the zero-based `Err` member index. |

Tagged reports also give the qualified enum name `errorType` and the
ordered list `errorMembers`. In `sextet`, the first three digits `102`
encode the error at index 2, `InvalidByte`.

`FUNCTION@RULE` pins only the rule. To require a particular behavior,
derive an expected table independently and use one of these forms.

```text
FUNCTION@byte-map-v1=HEX512
FUNCTION@byte-result-map-v1=module.Enum:First,Second,...:HEX768
```

The tagged form requires all names in declaration order, even members
the function never returns. The following example requires the exact
continuation-byte operation in [std.utf8](../std/utf8.c100). Valid
continuation bytes carry their six low bits. Every other input returns
`InvalidContinuation` at index 3.

```sh
build/c100 prove std/utf8.c100 --certify continuation -o build/cont.cert
table=$(python3 -c 'print("".join(f"{x-128:03x}" if 128<=x<=191 else "103" for x in range(256)))')
names=InvalidOffset,Truncated,InvalidLead,InvalidContinuation,Overlong,Surrogate,OutOfRange
pin="continuation@byte-result-map-v1=std.utf8.Utf8Error:$names:$table"
build/c100 check std/utf8.c100 --require-cert "$pin" build/cont.cert --json
```

An [explicit requirement](build-certificates.md) and a
[live derivation](live-certificates.md) check the pin after replay.
Supplying new evidence for changed results cannot satisfy an old
expected table. An equivalent rewrite needs fresh evidence for its new
typed body and can still satisfy the same policy.

## Scope of the proof

The [extractor](../bootstrap/certificate.c) takes the entire typed body
of a synchronous, effect-free, nongeneric function with one byte parameter
and no contract clauses. It accepts an optional initial binding
`u8 v = x % K;` with a positive byte literal divisor. Without that
binding, `v` denotes the input. All tests and expressions use the same
resolved binder.

One to seven independent `if` statements each have a single return and
no `else`. One unconditional return follows. A guard compares `v` with a
byte literal using `<`, `<=`, `>`, `>=`, `==` or `!=`. Two such tests can
be joined by `&&` or `||`. A byte expression is `v`, a literal or one
checked addition or subtraction of `v` and a literal in either order.
A tagged return wraps this in `Ok` or returns `Err` of a member of the
declared nominal enum. The enum must have 1 to 256 members.

Guards may overlap. The claim checks the first applicable exit for
each input. It requires safe arithmetic only where evaluated and makes
no reachability claim for individual arms. Calls, other local bindings,
mutations, casts, loops, nested arithmetic and general error propagation
are outside these rules. A checked table for `sextet` alone establishes
no property of the Base64 decoder or its callers.

## Evidence and replay

The canonical header binds every operator, literal, branch position,
return tag and operand order, along with the signature and any enum's
identity, visibility and ordered members. The
[constructor](../tools/derive.c100) works backwards from the default,
overriding its choice for each earlier matching guard. It emits 22
`map` or `tag` rows of four decimal fields. Each field holds the next
three codes as `a + 512*b + 262144*c`. All eight unused digits after
input 255 must be zero. The existing 8 KiB artifact limit applies.

The [kernel](../tools/cert.c100) validates the typed goal fields,
checks the divisor, then walks guards forwards for each input. It checks
that every expected byte equals the selected mathematical result in
`-255..510`, computed in `i32`. Only digits below 256 can validate a
byte expression. In particular, an overflowing `Ok(255 + 1)` cannot
match the encoding of `Err` at index 0. Each error must have the exact
ordinal. Discarded high bits, extra rows or nonzero padding fail replay.
The usual [trust boundary](certificates.md) applies. Runtime guards
remain in place.

The [regression suite](../tools/test_map_certificate.py) compares the
tables with independent oracles and runs the original declarations from
`std.json`, `std.base64` and `std.utf8` over all bytes in the interpreter
and both native optimization levels. It also exercises forged evidence,
stale imports, oversized goals, cache corruption and failed live updates.
