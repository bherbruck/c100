# Keeping the compiler editable

The editor retains at most one successful snapshot plus a pool of cleared
blocks within [64 MiB](../docs/editor.md). Crossing that limit on the
first open can force a full check on every edit, even for a one-byte
change inside a single function.

The C100 compiler emits LLVM text from packed 7-bit words. Consecutive
literal calls previously needed separate syntax trees and call
instructions. Grouping up to six words per call in the compiler source
keeps the spelling comments, order and emitted bytes intact. Each helper
takes scalar constants and delegates to the existing checked byte writer.
No change to stage zero, the editor budget or the cache policy was needed.

## Results

On Linux x86-64 with GCC 14.2.0 and the 0.66 bootstrap, the initial
snapshot used **9,373,728 fewer bytes**. This left 16,000,608 bytes below
the limit, up from 6,626,880. The source shrank from 936,473 to 866,077
bytes. The updated direct compiler reproduced its LLVM through three
generations at both optimization levels.

| Compiler source | Functions | Open arena bytes | First edit arena bytes | Functions checked on edit | IR bodies reused |
| --- | ---: | ---: | ---: | ---: | ---: |
| Original | 825 | 60,481,984 | 50,745,216 | 1 | 824 |
| Batched literals | 830 | 51,108,256 | 42,223,872 | 1 | 829 |
| Original plus 1,200 lines | 865 | 69,068,992 | 69,068,992 | 865 | 0 |
| Batched plus 1,200 lines | 870 | 59,760,848 | 50,220,784 | 1 | 869 |

The [probe](retention.py) opens each compiler in a fresh LSP server,
changes the lower bound in `digit` from 48 to 49 and restores it. Both
range edits produced the same counts. For the growth trial it adds 40
helpers of 30 lines each, sampled evenly from complete packed LLVM
literal lines of the original compiler. The added code is identical in
both inputs. These helpers simulate source growth and are never run.
The batched source retained its first snapshot with 2,200 extra lines
and lost reuse with 2,400. Results depend on the mix of statements and
host type sizes.

The arena columns count the compiler's allocation blocks including
headers for each completed check. The LSP server can discard oversized
snapshots after checking. The values exclude the separate idle pool,
previous snapshot, temporary token links, editor text and other process
memory. They do not measure peak RSS.

## Reproduce

Use a full checkout and the stage-zero server. The measurements above
compare the seed at `95b64f7` with the same seed after batching.
Later source changes affect the current-source rows.

```sh
sh bootstrap/stage0.sh
git show 95b64f7:compiler/seed.c100 > build/original.c100
python3 bench/retention.py --sample build/original.c100 build/original.c100 compiler/seed.c100
```

The ordinary server reports the reuse counts and an empty arena array.
For the allocation columns, link a separate measurement binary with
GNU ld's wrap option. The wrapper records successful overlay checks after
lowering. Clean diagnostic updates need no position map, so this captures
the arena size used for the retention decision. The probe uses the same
LSP protocol with either binary.

```sh
cat > build/probe.c <<'C'
#include "driver.h"
Program *__real_compile(Context *, Options *, FILE *);
Program *__wrap_compile(Context *ctx, Options *o, FILE *report) {
    Program *program = __real_compile(ctx, o, report);
    if (o->overlay && program) fprintf(stderr, "arena %zu\n", ctx->arena_bytes);
    return program;
}
C
set --
for file in bootstrap/*.c
do
    case "$file" in
        bootstrap/host.c) continue ;;
    esac
    set -- "$@" "$file"
done
cc -std=c99 -O2 -Ibootstrap -DC100_INTERPRETER -Wl,--wrap=compile \
    build/probe.c "$@" runtime/trap.c runtime/task.c -ldl -lm -o build/c100-probe
python3 bench/retention.py --compiler build/c100-probe --sample build/original.c100 \
    build/original.c100 compiler/seed.c100
```

## Snapshot lifetime after adding the editor and native live service

The larger compiler at `ae47342` crossed the same 64 MiB threshold.
With exactly those 1,266,542 source bytes and 1,092 functions, the
probe above measured the following arena capacities on Linux x86-64.

| Stage-zero snapshot | Open bytes | First edit bytes | Functions checked on edit | Functions checked on repair |
| --- | ---: | ---: | ---: | ---: |
| Original allocator | 69,167,664 | 69,167,664 | 1,092 | 1,092 |
| Temporary ownership graph and packed token strings | 58,939,056 | 56,349,200 | 1 | 1 |

The updated allocator releases each ownership graph when its function
check returns. All diagnostics and syntax still belong to the snapshot.
Lexer spellings and cloned names use byte-aligned chunks within the
snapshot's arena. No string storage is borrowed from the previous
revision. This reduced the initial capacity by 10,228,608 bytes without
changing the retention budget. Use the same probe on both revisions
with the source from `git show ae47342:compiler/seed.c100` and `--lines 0`.
