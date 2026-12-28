# Checking the gunzip transform with the seed

The [gunzip entry](../examples/gunzip.c100) decodes into caller-provided
storage. It returns a byte count on success, `-2` for insufficient output
space and `-1` for other errors. Discard the destination on any negative
result, including a late checksum error.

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
that exports `c100_transform`. The [direct stream transform](freestanding.md#direct-stream-transforms)
supports module graphs and [scalar arrays](freestanding.md#fixed-arrays-and-the-crc-32-workload).
It now compiles the decoder's CRC-32 helpers, including both fixed tables,
on x86-64 and AArch64. The full project still reports `E0700` at
`match_length` in `std.compress`. Its `Result<Field, GzipError>` contains
a record, and the parser also uses `?` propagation. Use the stage-zero
command above for the complete decoder.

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
