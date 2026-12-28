# Keeping native compiler edits responsive at the image limit

## What changed

In a [live session](../docs/live.md), an image can own the current
machine code of one or more functions. A code change can leave other
functions from its image in use. The session retains at most 32 images.
The [0.22 run](extensions.md) exposed a pause of more than a second
when the next patch would have exceeded the limit.

The [loader](../bootstrap/patch.c) now counts IR instructions for
surviving slots in each image. At capacity it selects the two images with
the lowest counts and emits their surviving functions alongside the patch.
It resolves every entry before switching the table. The old table remains
usable on failure. The [retirement test](../tools/test_patch.py) checks
that failure case, counts actual definitions sent to Clang and compares
loaded mappings against the reported image count.

## Same input before and after

Both runs used the 278-function compiler from [0.22](https://github.com/bherbruck/c100/commit/a48614a45d6b5d6aea63774d7eefc8bdf2e05c50)
on Linux x86-64, logical CPU 3, Clang and LLVM 19.1.7. The new driver
includes the [partial consolidation change](https://github.com/bherbruck/c100/commit/0566062).
Each of 65 successive file saves inserted a private helper and changed
`digit` to use it. The same saved handle returned the expected alternating
value on every call. Times include writing the file, explicit reload and
first value. No warm-ups were discarded. Other processes may affect timing.

| Backend | Policy | Cold ms | Median ms | p95 ms | Max ms | Emitted after startup | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| LLVM library | Whole program | 1124.682 | 19.378 | 26.602 | 1044.179 | 778 | 62,640 |
| LLVM library | Two images | 1127.863 | 19.581 | 21.115 | 30.099 | 164 | 62,976 |
| Clang | Whole program | 1154.675 | 63.923 | 88.208 | 1116.337 | 778 | 37,092 |
| Clang | Two images | 1192.960 | 60.930 | 71.908 | 85.644 | 164 | 37,076 |

Previously edits 32 and 64 emitted 310 and 342 functions. The new
policy consolidated more often, 17 times, emitting four functions on
each of those edits and two on the others. This accounts for all 164
emissions. The LLVM median was nearly unchanged. The reduction is most
visible in the maximum. The cost model estimates compiler work with IR
size. It cannot guarantee a latency bound if every image is large.

Repeat these commands in each checkout with its own driver and benchmark
script, using the same 0.22 seed source in both.

```sh
sh bootstrap/stage0.sh
build/c100 rebuild
taskset -c 3 python3 bench/extensions.py --samples 65 --warmup 0 --json build/clang.json
taskset -c 3 python3 bench/extensions.py --samples 65 --warmup 0 \
    --llvm-lib /lib/x86_64-linux-gnu/libLLVM-19.so --json build/llvm.json
```

The same run on the 284-function 0.23 source emitted 164 functions
through each backend. The LLVM first-value median / p95 / maximum
was 20.767 / 27.871 / 33.679 ms. Clang measured 63.267 / 73.284 /
100.529 ms.

## Body edits with the C100 coordinator

[In-memory timing](../docs/bench.md#native-edit-timing) measures a
different path. It alternates the lower digit bound between 48 and 49.
Each of 20 measured edits after three warm-ups rechecked one function
and reused 283 semantic results and IR bodies. Both native backends
emitted one function per edit and retained at most two images.
Each independently built native result agreed with the interpreter.

| Engine | Cold original ms | Cold edited ms | Median ms | p95 ms | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| Interpreter | 60.432 | 29.340 | 9.148 | 11.984 | 44,124 |
| LLVM library | 1590.578 | 1936.589 | 18.514 | 19.693 | 70,892 |
| Clang | 1017.164 | 1520.375 | 55.394 | 63.699 | 45,180 |

Run the native commands in the linked timing guide with `taskset -c 3`.
Omit `--native` and `--llvm-lib` for the interpreter. Peak memory covers
the driver process. Cold runs include full compilation and can vary with
load. Native updates still incur linking and loading. All three engines
still read source, pair declarations and rebase reused IR.
