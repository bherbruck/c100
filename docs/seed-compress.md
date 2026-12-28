# Checking and running the gzip decoder

Stages 1–3 accept [std.compress](../std/compress.c100) with its contracts,
invariants and termination requests intact. After building stage zero, run

```sh
build/c100 bootstrap
build/stage3 check std/compress.c100 --json
build/stage3 build examples/compress.c100 --opt 2 -o build/compress
build/compress
```

The example decodes a member containing the digits 1 through 9. It checks
the bytes and CRC-32 before returning zero. See [gzip](gzip.md) for the
supported member format and size limits.

The two 256-entry tables used by CRC-32 fit the seed's unchanged
1,024-unit temporary budget. A fixed array of plain nonnegative integer
literals uses a single aggregate temporary. The emitter range-checks each
literal against the resolved element type and writes its canonical decimal
spelling with the appropriate C integer suffix. Mixed arrays retain
left-to-right evaluation through individual temporaries.

The loop-free verifier can establish nonzero unsigned divisors from strict
lower bounds or positive literal floors. It checks unsigned table reads
against known extents. In a loop, a validated prefix view from zero to
a literal endpoint can satisfy an equal-length precondition. A cast of a
byte to `usize` fits a 256-element table. A later reassignment requires a
new bound.

For the stored block copy, a checked comparison `size <= bytes.len - 15`
bounds both the endpoint `15 + size` and each index `i + 15` when
`i < size`. A strict invariant still requires a strict bound. During
an overlapping back-reference, proving `distance <= n` makes
`n - distance` safe and bounds it by `n`. The indexed read still requires
`n < out.len`. These rules extend the bounded proof search. They leave
runtime arithmetic, index checks and invariant guards in place.

Run `python3 tools/test_seed_compress.py` after bootstrap to compare the
interpreter and all four compiler stages at both native optimization levels.
The suite checks stored and fixed-Huffman streams, overlapping copies,
checksums, malformed members and rejection of unsafe source mutations.
