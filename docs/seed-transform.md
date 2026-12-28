# Building and checking the gunzip transform

The [gunzip entry](../examples/gunzip.c100) decodes into caller-provided
storage. It returns a byte count on success, `-2` for insufficient output
space and `-1` for other errors. Discard the destination on any negative
result, including a late checksum error.

## Standalone objects

Run the [installed compiler](freestanding.md#direct-stream-transforms)
from the installation root. The compiler reads the shipped `std.compress`
module and builds the complete entry without stage zero or a C frontend.

```sh
mkdir -p build
bin/c100 lock examples/gunzip.c100 --freestanding -o build/gunzip.lock
bin/c100 build examples/gunzip.c100 --freestanding --locked build/gunzip.lock \
    --opt 2 -o build/gunzip.o
bin/c100 build examples/gunzip.c100 --freestanding --target aarch64-linux-gnu \
    --opt 2 -o build/gunzip-arm.o
```

Both objects export only [`c100_transform`](freestanding.md#returning-bytes-to-the-host).
The parser passes `Field` and `Item` records through checked `Result`
values. An error propagated by `?` reaches the entry's `Err` arm, which
returns a negative count with ABI status zero. A runtime trap returns a
positive status and leaves both the host destination and result untouched.

The [direct tests](../tools/test_seed_transform_native.py) compare the
object with stage zero on x86-64 and with AArch64 execution under QEMU.
They check the scratch charge for all 16 functions. The late-failure
case runs the final checksum one cell short, then repeats it with
exactly enough storage and with a damaged trailer. The same caller
checks malformed blocks, stored data, overlapping copies and short
output buffers. The optimized x86-64 object also exercises all 30
legal distance codes through a full 32 KiB history window.

## Bootstrap checks

All four stages check the unchanged source, including `#terminates` on
the entry and the imported [decoder](seed-compress.md). After building
stage zero, run these commands from the repository root.

```sh
build/c100 bootstrap
build/stage3 check examples/gunzip.c100 --json
build/c100 prove examples/gunzip.c100 --strict
build/c100 build examples/gunzip.c100 --freestanding --opt 2 -o build/gunzip.o
```

Stages 1–3 accept this file in library check mode. Their executable
builds still require a hosted `i32 main()`. Stage zero builds the
[freestanding object](freestanding.md#returning-bytes-to-the-host)
that exports `c100_transform`.

## Why the count fits

The successful match arm receives an unsigned `usize`. The guard
`if (n > 2147483647) { return -1; }` leaves only values from zero through
the largest `i32` at `cast<i32>(n)`. The proof depends on the value
observed at the guard. Reassigning `n` can invalidate the bound. Testing
the output capacity alone gives no such bound on the returned count.

For integer casts, the seed verifier accepts an unsigned source or a
nonnegative decimal literal when its upper bound fits the destination.
It uses the positive maximum for signed destinations, including `isize`.
Loop-free checks can use a source type bound or a comparison on the
current path. Loops use the existing range and progress checks.

For a narrowing conversion between signed types in loop-free code, both
endpoints must hold for the same unchanged formal. For example, after
`if (n > 127 || n < -128) { return -1; }` the cast `cast<i8>(n)` fits.
A true conjunction also supplies both facts. A false conjunction supplies
neither. The checker handles strict bounds such as `n < 128` using the
wider source value. A bound on a different parameter cannot justify the
cast. Unproved casts in marked functions give `E0700`.
The generated code retains the checked conversion and its `T0009` trap.

Run `python3 tools/test_seed_transform.py` after bootstrap. The test
compares the freestanding entry with the same source followed by a
temporary hosted driver. It checks stored and fixed-Huffman members,
error statuses and destination boundaries across the interpreter and
both native optimization levels. Separate scalar cases exercise signed
destination limits without allocating multi-gigabyte buffers.
