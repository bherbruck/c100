# Byte classifier range certificates

The `byte-partition-v1` rule proves an inclusive return bound for all
256 inputs of a one-byte classifier. In
[`std.position.width`](../std/position.c100), every byte gives a result
from one through four. This includes continuation bytes and invalid UTF-8
leaders. That range guarantee says nothing about the validity of a text
buffer or the correct number of bytes in a particular character.

```sh
build/c100 prove std/position.c100 --strict --certify width -o build/width.cert --json
build/c100 replay-proof std/position.c100 width build/width.cert --json
python3 tools/test_byte_certificate.py build/c100
```

## Typed goal

The [extractor](../bootstrap/certificate.c) admits a synchronous,
non-generic `#pure #terminates` function with one `u8` parameter. The
result is `u8`, `u16`, `u32`, `u64` or `usize`. The only clause is
`#ensures(L <= result && result <= H)`. Its body has one through seven
ordered statements of the form `if (b < K) { return V; }`, then a final
literal return. A test may also use `<=`. The input binder must be the
actual parameter. Each threshold is a byte literal. Bounds and returns
must be nonnegative literals fitting both the declared result type and
a signed 32-bit value.

There are no preconditions, calls, arithmetic expressions or writes in
this rule. All arms must have at least one input. An unreachable arm
blocks certification even when the claimed range happens to hold.

## Independent replay

The [constructor](../tools/derive.c100) converts each cut to a half-open
interval. The artifact for `width` ends with these four rows.

```text
cut 0 128 0 1
cut 128 224 1 2
cut 224 240 2 3
cut 240 256 3 4
```

Each row gives a start, exclusive end, zero-based exit number and value.
The [kernel](../tools/cert.c100) checks one nonempty interval per exit,
starting at zero with no overlaps or gaps and ending at 256. For every
byte in each interval it evaluates the original comparisons in source
order. The first matching exit or default must equal the submitted exit
number. Its actual return value must match the row and lie within the
stated bounds.

The `checked-byte-v1` profile trusts the frontend, typed goal extractor,
artifact adapter, installed C100 kernel and interpreter, the `u8` value
domain and finite case analysis. The dependency names are
`unsigned-byte-v1` and `finite-partition-v1`. The header binds every
threshold, operator, value, type, bound and target. Even an equivalent
change from `< 128` to `<= 127` requires rebinding and fresh replay.

The [tests](../tools/test_byte_certificate.py) compare the output rows
with a Python oracle on every byte, then alter boundaries, duplicate or
omit rows, forge headers and values, corrupt the cache and substitute a
faulty constructor. The [usual limits](certificates.md) on scope,
artifact size and publication still apply.
