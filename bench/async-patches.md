# Native patches for suspended tasks

The [live loader](../docs/live.md#polling-an-async-root) now selects
async functions individually. A live task still pins its generation.
These measurements time the request while two children are suspended,
the busy response, draining the original run, retrying the edit, and the
first correct result from a new run. The clock starts after the edit is
written to disk. Every old and new result and virtual clock is checked.
An invalid edit must preserve the same revision and diagnostic.

The baseline is the 0.30 distribution at `49f1f72`. The patched driver
was built from that source with these loader and benchmark changes before
the version bump. Both binaries report 0.30. Both use the C99 release
bootstrap. Each row uses 31 measured edits after three warmups, pinned
to logical CPU 1 on a shared Xeon Platinum 8573C, Linux x86-64, GCC 14.2
and Clang or LLVM 19.1.7. The baseline ran first within each backend.
Concurrent validation used other CPU time. The columns show median and
nearest-rank p95 milliseconds. See the [raw data](async-patches.json)
for separate replies, interpreter controls, invalid edits and peak driver
memory.

| Functions | Native backend | 0.30 first result | Patched first result | Median speedup | Functions emitted |
| ---: | --- | ---: | ---: | ---: | ---: |
| 100 | clang | 90.832 / 149.961 | 49.830 / 69.102 | 1.82× | 100 → 1 |
| 100 | llvm | 36.847 / 54.822 | 7.302 / 8.118 | 5.05× | 100 → 1 |
| 1,000 | clang | 342.171 / 404.974 | 72.712 / 88.232 | 4.71× | 1,000 → 1 |
| 1,000 | llvm | 241.563 / 297.019 | 8.195 / 9.491 | 29.48× | 1,000 → 1 |

Each patched generation retained two images. The changed child occupies
one slot containing a constructor and its poll function. The parent
survives in the other image. A location-only change can reuse both
images and rebuild the source locations without invoking a backend.
The [tests](../tools/test_patch.py) cover load failure, location changes
inside constructors, resumed polls and synchronous callees, plus image
retirement with forty asynchronous children.

Compilation and linking still occur when a function changes. The initial
program must compile in full. The [compaction policy](compaction.md)
may select more functions at the image limit. This workload updates one
child repeatedly and stays below that limit. The synthetic functions
come from [the edit generator](edits.py). For an in-memory edit of the
two-function example, use the [C100 benchmark command](../docs/bench.md).

## Reproduce

Set `OLD` to the baseline driver, keeping its adjacent runtime objects.
Run in the new checkout with a free CPU number and local LLVM path.

```sh
sh bootstrap/stage0.sh --release
for backend in clang llvm; do
    set --
    if [ "$backend" = llvm ]; then set -- --llvm-lib /lib/x86_64-linux-gnu/libLLVM-19.so; fi
    taskset -c 1 python3 bench/pending.py "$@" --compiler "$OLD" --whole-image --sizes 100 1000 --warmup 3 --samples 31 --json build/before-$backend.json
    taskset -c 1 python3 bench/pending.py "$@" --sizes 100 1000 --warmup 3 --samples 31 --json build/after-$backend.json
done
```
