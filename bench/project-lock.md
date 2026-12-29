# Project lock checks

On a 256 KiB dependency, median CPU time for a fresh locked project
check fell **61% at O0** and **30% at O2**. Each of the seven paired
checks used less CPU after the change at both optimization levels.

| Compiler | Dependency | Unlocked check (ms) | Generate lock (ms) | Locked check (ms) |
| --- | ---: | ---: | ---: | ---: |
| O0 | 80 B | 2.014 → 2.017 | 1.983 → 2.067 | 2.164 → 2.199 |
| O0 | 256 KiB | 8.669 → 9.148 | 20.247 → 15.865 | 50.441 → 19.862 |
| O2 | 80 B | 1.824 → 1.731 | 1.829 → 1.843 | 1.888 → 1.767 |
| O2 | 256 KiB | 3.541 → 3.649 | 5.759 → 5.420 | 7.746 → 5.404 |

Each cell compares the original compiler with the checked reader and
loop change together. The unlocked control also reads the dependency.
Its large-input median rose by 0.479 ms at O0 and 0.108 ms at O2, but
the direction varied across pairs. The small project shows no consistent
improvement. Use the locked result for workloads dominated by long
import records.

## What changed

The compiler used to select a lock mode for each emitted or compared
byte. The selection depends on the invocation mode, the editor grant
and startup options. Those stay fixed while traversing a source span.
The compiler now makes the selection once per span. It still reads
each source byte before consuming the corresponding lock byte and
stops on the first mismatch.

The same patch moves the 4 KiB lock refill and graph append decisions
to checked C100. Reads still fail on interruption. Invalid refills
cannot replace the buffered byte count with an error code. A failed
append cannot publish a new separator, graph length or snapshot size.
The 4 MiB source budget includes separators.

## Method

Each run creates a main module and a dependency returning 42. Leading
spaces pad the dependency to 80 or 262,144 bytes without changing its
token count. This isolates the cost of checking long lock records in
a small graph. It says little about graphs with many declarations.

Both compilers must generate identical locks and reject a truncated
lock, an extra byte and a changed byte with `E0304`. The long case
changes the first byte after a 4 KiB refill. Each timed command gets
fresh descriptors for the import root, standard library directory,
pin and entry file. The script rotates command order and alternates
build order, discards one warmup per command and reports seven pairs.
[Raw CPU samples and executable hashes](project-lock.json) are included.

Each value is median child user plus system time in milliseconds. It
includes process startup, descriptor setup through `/bin/sh` and
compiler I/O. It excludes CPU used by the Python driver and time spent
waiting for the scheduler. This is a single-process check of a project
with warm filesystem caches. It does not measure an installed CLI
launch, live reload, incremental reuse or native code generation.

The runs used CPU 2 on a shared Xeon Platinum 8573C host with a
four-CPU quota and concurrent builds. Both x86-64 compilers use LLVM
19.1.7 and GNU ld 2.44. The O0 builds pass the emitted IR directly
to `llc -O=0`. O2 uses `opt -passes='default<O2>'` plus `llc -O=2`.
Small differences, especially in the 80-byte case, are sensitive to
launch overhead and contention.

## Reproduction

Use a compatible installed C100 compiler for the first pass. These
are the compiler source blobs from the measured revisions, including
their packed host policies. Each emitted compiler must reproduce its
own LLVM module byte for byte. The first pass can use a different host
adapter, so it is excluded from the measurements.

```sh
set -eu
host=build/c100-ir-linux-x86_64/bin/c100-ir
work=$(mktemp -d)
git cat-file blob 6496dbc6b82857faee37383abe2f2cf8fdb1ddc2 > "$work/before.c100"
git cat-file blob 954f8462fcb7dcafd25796adbec278f156c3df4f > "$work/after.c100"

link_image() {
    llc -filetype=obj -O="$1" -o "$3.o" "$2"
    ld -static -e _start --build-id=none --fatal-warnings -o "$3" "$3.o"
}
for name in before after; do
    image=$work/$name
    "$host" --compiler < "$image.c100" > "$work/pass.ll"
    link_image 0 "$work/pass.ll" "$work/pass"
    "$work/pass" --compiler < "$image.c100" > "$image.ll"
    link_image 0 "$image.ll" "$image"
    "$image" --compiler < "$image.c100" | cmp "$image.ll" -
    opt -passes='default<O2>' -o "$image.bc" "$image.ll"
    link_image 2 "$image.bc" "$image.opt"
    "$image.opt" --compiler < "$image.c100" | cmp "$image.ll" -
done
taskset -c 2 python3 bench/project-lock.py --samples 7 \
    --o0 "$work/before" "$work/after" \
    --o2 "$work/before.opt" "$work/after.opt"
```

Use an available CPU number on other machines. The [driver](project-lock.py)
also accepts a single pair of existing raw compiler binaries.
