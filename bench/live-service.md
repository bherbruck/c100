# Direct interpreter reloads

This exercise edits one function in a running single-module session, sends
`reload`, and invokes the new code through an unchanged caller. Timings
include both command round trips, file reads, checking, publication and
the first execution. They exclude writing the edit. Each edit changes the
answer. The runner checks the result and revision, and requires the new
compiler to report one checked body and N−1 reused bodies.

| Functions | Before median | Before p95 | After median | After p95 | Median speedup |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 5.566 ms | 10.509 ms | 3.973 ms | 7.842 ms | 1.40× |
| 1,000 | 100.488 ms | 325.109 ms | 29.486 ms | 211.273 ms | 3.41× |
| 3,000 | 653.592 ms | 1,424.230 ms | 75.960 ms | 161.697 ms | 8.60× |

[Raw wall times and executable hashes](live-service.json) cover 31
randomly interleaved pairs per size, after three warmups. The shared
Linux x86-64 Xeon Platinum 8573C host also ran other builds during
measurement. Scheduling noise affects the tails substantially. These
samples measure the direct compiler's own service. The hosted driver
has a separate engine and different workloads.

## Reproduce

Use the [runner](live-service.py) with the direct compiler built from
`d4539c4` (before) and `9262fe7` (after). For each revision, from its
source checkout with a verified stage 3 and LLVM 19.1.7, run the following
with a different output path.

```sh
build/stage3 emit-llvm compiler/seed.c100 --compiler > build/stream.ll
llc -O=2 -filetype=obj -o build/stream.o build/stream.ll
ld -static -e _start --build-id=none -o build/stream build/stream.o
```

Then run

```sh
python3 bench/live-service.py --before /path/to/before --after /path/to/after
```

## What changed

The previous service rechecked every changed file in full. It searched
a linked list for each module-level name. This becomes expensive when
many functions are in scope. The new service indexes that exact scope
and still compares full names in each bucket. A local declaration or a
different scope retains normal lexical lookup.

The direct service compares the entire interface before copying checked
integer and boolean bodies. It relocates their branch targets, call
targets and expression spans. The retained code has to match byte for
byte between the function braces. The new module still passes the
publication checks. Changes involving unsupported cache features, such
as proofs, contracts, aggregate types or floating-point values, trigger
a full check.

Lexing, declaration collection, interface comparison and copying still
scale with the file. Each call and each reload forks a worker. These
costs remain even for small edits. There is no native compilation in
this benchmark.

For edits to the full compiler, see [the compiler measurements](live-compiler.md).
