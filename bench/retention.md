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

## Compact syntax nodes

At `a321bb3` opening the 1,339,083-byte compiler left 1,956,688 bytes
of the 64 MiB snapshot budget free. Reordering scalar fields and sharing
storage between mutually exclusive node kinds reduced each stage-zero
syntax node from 280 to 240 bytes on Linux x86-64. The arena rounds both
sizes to a multiple of 16. Clause offsets retain their own field because
an accuracy clause also needs its original call when the editor clones
the syntax. Field widths, source limits and the retention policy are
unchanged.

On the same compiler source, GCC 14.2.0 measured **7,999,296 fewer bytes**
for the initial snapshot, leaving 9,955,984 bytes free. Each edit and
repair in the growth trial now checks one function and reuses the rest.

| Added lines | Node layout | Functions | Open bytes | First edit bytes | Functions checked per edit |
| ---: | --- | ---: | ---: | ---: | ---: |
| 0 | Original | 1,340 | 65,152,176 | 62,103,344 | 1 |
| 0 | Compact | 1,340 | 57,152,880 | 54,431,888 | 1 |
| 2,400 | Original | 1,420 | 68,918,960 | 68,918,960 | 1,420 |
| 2,400 | Compact | 1,420 | 60,460,688 | 57,739,696 | 1 |
| 4,800 | Original | 1,500 | 72,751,344 | 72,751,344 | 1,500 |
| 4,800 | Compact | 1,500 | 63,768,528 | 60,981,968 | 1 |

Build the probe above with each bootstrap revision. Use the same seed
for both the document and line samples in this comparison. Its remaining
single-word literal lines differ from the earlier 0.66 growth trial.

```sh
git show a321bb3:compiler/seed.c100 > build/seed-a321bb3.c100
python3 bench/retention.py --compiler build/c100-probe --sample build/seed-a321bb3.c100 \
    --lines 0 2400 4800 -- build/seed-a321bb3.c100
```

The regression in [test_lsp.py](../tools/test_lsp.py) uses a separate
fixed workload of 48,000 calls. Editing a single literal in another
function must preserve the other 161 semantic results and IR bodies.

## Sparse syntax metadata

The 0.99 compiler (`e91c595`) exceeded the same budget at 1,526
functions. Even one edit in `digit` rechecked the entire module.
Generic arguments, specialization provenance, effects, captures,
clause offsets and else blocks now use an optional record owned by the
current syntax arena. Common nodes shrink from 240 to 176 bytes on
Linux x86-64. A syntax clone copies the optional syntax into its own
arena and resolves specialization provenance again.

| Layout | Functions | Open bytes | First edit bytes | Checked on edit | Checked on repair |
| --- | ---: | ---: | ---: | ---: | ---: |
| Inline | 1,526 | 68,544,720 | 68,544,720 | 1,526 | 1,526 |
| Sparse | 1,526 | 55,758,960 | 53,300,240 | 1 | 1 |
| Sparse plus 2,400 lines | 1,606 | 58,410,384 | 55,951,664 | 1 | 1 |
| Sparse plus 4,800 lines | 1,686 | 61,061,840 | 58,603,120 | 1 | 1 |

Use the same linker probe with GCC 14.2.0 at `-O0` on each bootstrap,
using `git show e91c595:compiler/seed.c100` for both the source and the
sample. The initial reduction of 12,785,760 bytes keeps both edits
within the unchanged 64 MiB retention policy. Larger snapshots still
fall back to full checking.

## Keeping the 0.113 compiler in the hosted editor

At `b8a84bd`, opening the 1,833-function compiler took 69,602,368
arena bytes. That exceeded the 64 MiB retention limit, so changing
one byte in `digit` rechecked all 1,833 bodies. Both the Linux and
sanitizer LSP tests detected this loss of reuse.

The hosted compiler now stores import, variant, suspension and
closure details on the nodes that use them. Flags, parse height,
effect masks and semantic state each fit in 16 bits. This reduces
a common node from 176 to 160 bytes on Linux x86-64. Lowering frees
the temporary instruction buffer after copying completed bodies.
The first snapshot saves 4,556,896 bytes. Both edits reuse 1,832
semantic results and IR bodies without changing the budget.

| Extra lines | Functions | Open bytes before | Open bytes after | First edit bytes after | Bodies checked before / after |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 1,833 | 69,602,368 | 65,045,472 | 62,750,592 | 1,833 / 1 |
| 900 | 1,863 | 70,555,856 | 65,933,392 | 63,638,512 | 1,863 / 1 |
| 1,800 | 1,893 | 71,574,960 | 66,886,928 | 64,592,048 | 1,893 / 1 |

Run the [linker probe](#reproduce) with GCC 14.2.0 and `-O0` on each
bootstrap. Use the same original file for both arguments. Extra lines
sample single-word literal calls. Different statements can exhaust
the budget sooner.

```sh
git show b8a84bd:compiler/seed.c100 >build/subject.c100
python3 bench/retention.py --compiler build/c100-probe \
    --sample build/subject.c100 --lines 0 900 1800 -- build/subject.c100
```

## Reclaiming checker and parser storage in 0.115

At `cec42e7` the 2,325,131-byte compiler left just 1,113,456 bytes
below the 64 MiB limit. The hosted editor now has **5,834,352 bytes
free** on the same source. Adding 1,200 lines used to cost a full
recheck on both the edit and the repair. Each now checks one body
and reuses the other 1,885.

The following measurements apply the changes cumulatively.

| Hosted compiler change | Open arena bytes | First edit arena bytes |
| --- | ---: | ---: |
| Original | 65,995,408 | 63,766,096 |
| Release checker work lists | 64,880,752 | 62,651,440 |
| Share identical spellings in a parse | 63,766,096 | 61,930,192 |
| Fill unused space in earlier slabs | 61,274,512 | 59,504,176 |

The checker releases local symbol lists, pending conversions and effect
edges on both success and error. Global and specialization indexes stay
with the snapshot. On sources of at least 4,096 bytes the parser uses
a temporary 2,048-slot table. Reuse requires matching lengths and exact
bytes. Each new snapshot owns its strings, even when cloning unchanged
syntax. When a block fills, the allocator checks at most eight earlier
blocks in the same arena before growing it. Existing objects stay put.

| Source | Functions | Open bytes before | Open bytes after | First edit bytes before | First edit bytes after | Bodies checked before / after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Tiny | 101 | 131,136 | 131,136 | 131,136 | 131,136 | 1 / 1 |
| Editor | 133 | 3,888,304 | 3,691,600 | 3,757,168 | 3,494,896 | 1 / 1 |
| Direct CLI | 140 | 6,763,648 | 6,173,536 | 6,501,376 | 5,976,832 | 1 / 1 |
| Compiler | 1,846 | 65,995,408 | 61,274,512 | 63,766,096 | 59,504,176 | 1 / 1 |
| Compiler plus 600 lines | 1,866 | 66,543,568 | 61,822,672 | 64,379,824 | 60,052,336 | 1 / 1 |
| Compiler plus 1,200 lines | 1,886 | 67,222,912 | 62,370,880 | 67,222,912 | 60,600,544 | 1,886 / 1 |
| Compiler plus 1,800 lines | 1,906 | 67,836,672 | 62,984,640 | 67,836,672 | 61,214,304 | 1,906 / 1 |
| Compiler plus 6,000 lines | 2,046 | 72,198,560 | 67,084,256 | 72,198,560 | 65,248,352 | 2,046 / 1 |

At 6,000 extra lines the updated bootstrap retained just 24,608 bytes
of headroom. At 6,300 extra lines it allocated 67,423,904 bytes,
exceeded the same limit and rechecked all 2,056 functions on both
edits. The mix of added statements matters. These counts measure
completed snapshot arenas. They exclude the temporary checker and
parser arenas and do not measure peak process memory or edit latency.

Build the [linker probe](#reproduce) at `cec42e7` and again with these
changes. We used GCC 14.2.0 with `-O0` on Linux x86-64. Run the same
inputs in each tree. The three smaller documents include a helper
for the same one-byte edit and repair as the compiler test.

```sh
git show cec42e7:compiler/seed.c100 >build/subject.c100
for tool in direct editor
do
    git show cec42e7:tools/$tool.c100 >build/$tool.c100
    printf '\nbool boundary_probe(i32 c){return 48 <= c;}\n' >>build/$tool.c100
done
awk 'BEGIN {print "module tiny;"; for(i=0;i<100;++i) print "void f" i "(){}";
            print "bool boundary_probe(i32 c){return 48 <= c;}"}' >build/tiny.c100
python3 bench/retention.py --compiler build/c100-probe --sample build/subject.c100 \
    --lines 0 -- build/tiny.c100 build/direct.c100 build/editor.c100
python3 bench/retention.py --compiler build/c100-probe --sample build/subject.c100 \
    --lines 0 600 1200 1800 6000 6300 -- build/subject.c100
```

## 0.127 editor regression

At `ec14a02`, the 2,688,839-byte compiler source crossed the retention
limit by 126,960 bytes. The editor silently fell back to cold checking.
We now store file-local byte offsets in 32 bits (source files are limited
to 16 MiB) and allocate runs of 16 syntax nodes in the arena so that the
smaller nodes also save space between adjacent allocations. Public spans,
the retention limit and invalidation rules are unchanged.

Using the GCC 14.2.0 Linux x86-64 probe above at `-O2`, we opened
the same document, changed one byte, then restored it.

| Added lines | Open before (bytes) | Open after (bytes) | Functions checked on edit and repair before | After |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 67,235,824 | 63,104,384 | 1,980 each | 1 each |
| 1,200 | 68,942,768 | 64,614,624 | 2,020 each | 1 each |

Build the probe separately at `ec14a02` and with this change and run
the following in both builds. Larger sources can still exceed the
limit. The editor then discards the snapshot and does a full check.

```sh
git show ec14a02:compiler/seed.c100 >build/subject.c100
python3 bench/retention.py --compiler build/c100-probe --sample build/subject.c100 \
    --lines 0 1200 -- build/subject.c100
```

## Sparse contract lists

At `a97a427`, the 2,965,399-byte compiler left 906,560 bytes of the
64 MiB retention budget free. The bootstrap now keeps each contract list
the optional metadata of its function, function type or loop. An empty
list needs no allocation. On Linux x86-64 the metadata grows from 80
to 88 bytes and the common node shrinks from 152 bytes to 144, a
multiple of the arena alignment. Parsing and cloning can allocate one
node at a time without alignment waste or partially used runs. Each
clone owns its list and retains the original clause offsets.

With GCC 14.2.0 at `-O2`, opening the same compiler saved **3,671,808
bytes**, leaving 4,578,368 bytes free. The growth trials now check one
function per edit and reuse the remaining IR bodies on both the edit
and its repair. The retention limit and fallback behavior are unchanged.

| Added lines | Functions | Open before | Open after | First edit before | First edit after | Functions checked per edit before / after |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 2,023 | 66,202,304 | 62,530,496 | 64,038,560 | 60,694,592 | 1 / 1 |
| 1,200 | 2,063 | 67,778,112 | 64,040,736 | 67,778,112 | 62,204,832 | 2,063 / 1 |
| 1,800 | 2,083 | 68,533,760 | 64,730,816 | 68,533,760 | 62,894,912 | 2,083 / 1 |

All arena sizes are bytes. Build the [linker probe](#reproduce) before
and after the layout change and run these commands in each checkout.

```sh
git show a97a427:compiler/seed.c100 >build/subject.c100
python3 bench/retention.py --compiler build/c100-probe --sample build/subject.c100 \
    --lines 0 1200 1800 -- build/subject.c100
```

## The 0.203 compiler in the cold editor

On the 3,726,228-byte compiler source at `c26ee18e`, the first arena
exceeded the 64 MiB budget by 152,256 bytes. The server discarded the
baseline and rechecked 2,575 functions after every literal edit.
Sharing the module pointer through the source and storing declared type
links with other optional syntax reduced the initial arena by 3,868,512
bytes. Rebased nodes get both their bytes and lookup scope from the new
source. The retention limit is unchanged.

| Linux x86-64 | Before | After |
| --- | ---: | ---: |
| Initial arena, bytes | 67,261,120 | 63,392,608 |
| Next arena, bytes | 67,261,120 | 60,048,640 |
| Functions checked per edit | 2,575 | 1 |
| Semantic and IR hits per edit | 0 | 2,574 |
| Open to first diagnostics, ms | 1,984 | 1,627 |
| Median edit to diagnostics, ms | 756.9 | 344.2 |
| P95 edit to diagnostics, ms | 929.9 | 493.1 |
| Mean process CPU per edit, ms | 194.2 | 91.3 |
| Peak process RSS, KiB | 94,504 | 131,144 |

The [31 measured pairs](retention-0.203.json) showed lower latency
and CPU consumption. Peak resident memory increased by 36,640 KiB.
During an edit the accepted baseline and the candidate coexist.
The retention cap covers arena storage kept between requests. It
excludes the candidate under construction and other server buffers.

Build the two cold drivers at `c26ee18e` and `af098a7f` with
`sh bootstrap/stage0.sh --release`. The compiler source is identical.
For each driver use the arena probe above and run

```sh
python3 bench/retention.py --compiler build/c100-probe --sample compiler/seed.c100 \
    --lines 0 -- compiler/seed.c100
```

For timing use the ordinary release drivers and [the LSP client](../tools/test_lsp.py)
with an empty PATH. Open the same document in two persistent processes.
Alternate the range edit from `48 <= c` to `49 <= c` and back, starting
with 49. For each pair shuffle the previous order with Python's
`random.Random(653)`, initially before then after. Measure from change
notification through matching diagnostics, excluding initialization
and two warmup edits. Require the counts above on every response.
P95 is the 30th sorted sample. CPU uses the change in user and system
ticks from Linux procfs across the measured edits. Read VmHWM before
shutdown. The two servers shared CPU 4 during concurrent builds under
a four-CPU quota. This measures the C99 development server. The installed
C100 editor reports diagnostic reuse separately.
