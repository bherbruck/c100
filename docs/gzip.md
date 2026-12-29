# Deterministic gzip writer

[tools/gzip.c100](../tools/gzip.c100) writes one gzip member for a regular
input file. The distribution builder uses it to compress a completed tar
archive. The writer treats the input as bytes, so it also works on other
files. Identical input bytes give identical output regardless of filename,
timestamps, time zone or optimization level.

[std.compress](compress.md) decodes this format into caller-owned storage
and checks the trailer. Its accepted gzip subset is narrower than that
of a general-purpose decompressor.

## Standalone distribution

Use [`bin/c100 dist`](direct-dist.md#publish-a-compressed-standalone-release)
to build and verify a compressed installation. The standalone compiler
builds the same writer from source with the bounded stream services.
The private `--bundle` protocol takes one operation byte followed by
the complete input. Its 12 MiB budget includes the operation. The
ordinary `--archive` protocol keeps its 8 MiB budget.
`E` encodes the remaining bytes. `D` accepts only the writer's exact
header and one final fixed block. It checks every length and distance,
zero padding, CRC-32, original length and end of input before releasing
any decoded bytes. Decoded bytes must fit in the same budget minus the
operation byte, so the writer can accept the result again. Publication
also requires a byte comparison against the staged tar.

The decoder uses a 32 KiB history ring and shares the writer's CRC tables.
An independent Python test compares the hosted and standalone writers
at O0 and O2, decodes with gzip and zlib, and checks corrupt and oversized
frames. Supply the installed compiler and the separate cold implementation.

```sh
python3 tools/test_gzip.py build/c100 --standalone bin/c100-ir
```

## Hosted file adapter

From the trusted checkout root, use the stage-zero compiler and Clang.

```sh
build/c100 build tools/gzip.c100 --host tools/gzip_host.c --opt 2 -o build/gzip
build/gzip README.md build/readme.gz
```

The command takes exactly two paths. The input must be a regular file of
at most 256 MiB. The output must be a **new** path in an existing directory.
A successful run is silent and exits with status 0. Usage, size, index
or I/O errors return 2. Running the C100 program without its explicit
host also returns 2.

The adapter stages output privately in the destination directory. After
flushing, syncing and closing the completed stream, it creates the requested
name with a hard link. This requires a local filesystem supporting hard
links. If another process creates that name first, its file survives and
the writer reports failure. Normal failure, SIGINT, SIGTERM and SIGHUP
remove the private temporary name. A forced kill can leave a
`.c100-gzip-*` file. The distribution builder controls the separate step
of replacing a published archive.

## Compression format

The C100 code writes the [RFC 1952 gzip](https://www.rfc-editor.org/rfc/rfc1952)
header with method 8, zero flags and timestamp, zero extra flags and OS
255. It emits one final [RFC 1951 DEFLATE](https://www.rfc-editor.org/rfc/rfc1951)
block with fixed Huffman codes.

- A three-byte hash selects a chain of previous positions. The greedy
  matcher compares up to eight candidates from the last 32,768 bytes.
  It accepts exact matches of 3 through 258 bytes and allows overlap.
  Ties keep the nearest match. Every consumed position with three bytes
  of lookahead enters the history.
- Fixed codes are reversed once for the low-bit-first accumulator. The
  length and distance ranges determine how many extra bits follow each
  symbol. An end-of-block symbol and zero padding finish the block.
- The writer computes CRC-32 with reflected polynomial `0xedb88320`.
  A byte XOR table and four byte lanes keep the arithmetic within the
  checked scalar seed language. The trailer stores the complemented CRC
  and original size in little-endian order.

Fixed codes avoid building a per-input tree. Some inputs can expand,
especially random data. A literal costs at most nine bits. A three-byte
match takes at most 25 bits and longer matches take at most 31 bits. The
adapter bounds output to `n + floor(n / 8) + 32` bytes including framing.

## Checking the current distribution

Run both commands from the trusted installation root after bootstrap.

```sh
build/c100 package --gzip
build/c100 package --verify
```

Verification builds a new private tar from the manifest and current
files, including the stage 2 and 3 equality check. It compiles the
[decoder entry](../examples/gunzip.c100) and links it with a small
[file adapter](../tools/verify_package.c). The decoder validates the
gzip member and trailer. The adapter compares every output byte with
the fresh tar. Verification leaves the published archives untouched
and never extracts files. A successful check prints the compressed
archive path. A format or content mismatch returns 1. A file, compiler
or runtime failure returns 2.

The comparison covers the decoded tar. It does not authenticate a
publisher or require a unique compressed byte sequence. Only run the
command in a trusted source or distribution tree. It executes code from
that tree. The decoder uses a bounded in-memory buffer sized from the
fresh tar. The freestanding runtime needs one 64-bit scratch cell per
compressed and uncompressed byte, plus 524,288 more cells for frames.
A near-limit archive can require several GiB of memory.

## Trust boundary and tests

The [native adapter](../tools/gzip_host.c) holds an input snapshot and
166,000 zero-initialized signed 32-bit scratch words. Its six
[host services](../runtime/host.h) expose the input size, indexed byte
reads, scratch reads and writes, byte output and completion. The compiler
selects this service list for the exact argument `--host tools/gzip_host.c`.
The writer uses no compression library, subprocess, Python or external
gzip command. Its entire input must fit in memory. It does not implement
a streaming input interface or dynamic Huffman blocks.

```sh
python3 tools/test_gzip.py build/c100
python3 tools/test_gzip.py build/c100 --full-limit
build/stage3 check tools/gzip.c100
```

The stage-three check requires a completed bootstrap. The [test suite](../tools/test_gzip.py)
compares output bytes at both optimization levels and independently
decodes the gzip member and raw DEFLATE block with Python's standard
library. It covers random inputs, code boundaries, overlapping matches,
tar contents, host bounds, write failures, interrupts and competing
publishers. The default run rejects a sparse file one byte above the
limit. The slower `--full-limit` run also compresses a 256 MiB zero-filled
file and checks every decompressed byte.
