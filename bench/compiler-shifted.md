# Reusing shifted compiler bodies

On a real edit to the 0.137 compiler, adding two parentheses previously
invalidated all 2,034 functions. The [paired measurements](compiler-paired.json)
now show **46 checks and 1,988 reused bodies** on every edit and undo.
All four [edit shapes](compiler-edits.md) change the result of `digit(48)`
from one to zero. The caller verifies that reversing the edit restores one.

## Paired live sessions

The baseline is the standalone 0.137 compiler at `0c3317f`. The candidate
is the development compiler at `dfdae4f` before the later storage and
planner changes. Both read the same 3,002,723 bytes. Each pair runs both
compilers on the same saved file, with randomized order. Elapsed time
runs from sending the reload through the first interpreted result.

| Edit | Baseline p50 / p95 ms | Candidate p50 / p95 ms | Faster pairs | Session CPU seconds before / after |
| --- | ---: | ---: | ---: | ---: |
| Literal | 224.1 / 366.6 | 191.0 / 267.9 | 13 of 21 | 4.89 / 4.31 |
| Longer | 316.8 / 664.3 | 247.5 / 686.8 | 17 of 21 | 6.27 / 5.20 |
| Parentheses | 683.8 / 1,056.0 | 198.7 / 339.1 | 21 of 21 | 14.93 / 5.00 |
| Signature | 633.9 / 944.9 | 159.8 / 229.2 | 21 of 21 | 13.65 / 3.99 |

Each session includes cold startup, two warmups, 21 measured edits and
a final unresolved name. Both versions reported E0301 and kept the prior
revision callable. Session CPU covers that entire process tree. Times
come from a shared Linux x86-64 machine running other release checks.

The medians improved by 3.44× for parentheses and 3.97× for signature
spacing. The other two edits already reused 1,988 bodies. The longer
edit's p95 increased and the literal result varied across runs.

## Separate phase samples

The [baseline](compiler-edits.json) and [candidate](compiler-shifted.json)
benchmark processes alternated edits and undos for two passes of ten
measurements each. They shared the source and both compiler hashes with
the paired study. The two passes reverse benchmark order. These runs
were separate in time and show more scheduling variation.

| Edit | Baseline p50 ms | Candidate p50 ms | Candidate mean lex / declarations / bodies ms |
| --- | ---: | ---: | ---: |
| Literal | 237.4 | 284.6 | 56.6 / 88.4 / 125.8 |
| Longer | 332.7 | 319.0 | 88.9 / 74.8 / 147.2 |
| Parentheses | 1,047.7 | 290.0 | 70.6 / 74.1 / 152.9 |
| Signature | 885.3 | 244.5 | 40.2 / 71.5 / 107.7 |

For parentheses, the mean body phase fell from 757.2 to 152.9 ms.
The new phase includes 74.8 ms relocating instructions and 73.9 ms
checking bodies. Stage zero still checked just one function on this
edit, with a median of 49.6 ms in the candidate run. The standalone
path reads private snapshots and rechecks complex bodies. These tests
measure compiler responsiveness. The [runtime comparison with C](kernel-results.md)
measures a different workload.

## Reproduce

Set `base` to the extracted standalone 0.137 directory and `zero` to
the release-mode 0.137 C99 executable. Use LLVM 19 and GNU ld on Linux
x86-64. Run from a checkout containing both commits.

```sh
set -eu
mkdir -p build/edit-study
git show 0c3317f:compiler/seed.c100 >build/edit-study/source.c100
git show dfdae4f:compiler/seed.c100 >build/edit-study/candidate.c100
cp -R "$base" build/edit-study/new
after=build/edit-study/new/bin/c100-ir
"$base/bin/c100-ir" --compiler <build/edit-study/candidate.c100 >build/edit-study/new.ll
llc -filetype=obj -O=2 -o build/edit-study/new.o - <build/edit-study/new.ll
ld -static -e _start --build-id=none --fatal-warnings -o "$after" build/edit-study/new.o
"$after" --compiler <build/edit-study/candidate.c100 | cmp - build/edit-study/new.ll
for edit in literal parentheses signature longer
do
    mode=--reuse
    case "$edit" in literal|longer) mode=--reuse-both;; esac
    python3 bench/live-compiler.py "$base/bin/c100-ir" "$after" build/edit-study/source.c100 \
        --edit "$edit" "$mode" --rounds 21 >"build/edit-study/$edit.json"
done
python3 bench/compiler_edits.py "$zero" build/edit-study/new/bin/c100 \
    --source build/edit-study/source.c100 --samples 10 >build/edit-study/phases.json
```

## Follow-up study of checked token and instruction copies

This comparison starts at `d1435d0` with shifted-body reuse already
enabled. Both versions checked 46 functions and reused 1,988 bodies per
edit on the same 0.137 source. In `930ba5f`, the compiler copies the
overlapping part of each checked body, moves it in the direction that
preserves unread tokens and restores the remaining edge from the old
image. When instruction positions stay fixed it rebases source sites
and token operands in place. It still remaps declarations, record
types, fields and call edges.

### Reload through first interpreted answer

| Edit | d1435d0 p50 / p95 ms | 930ba5f p50 / p95 ms | Faster pairs | Session CPU seconds before / after |
| --- | ---: | ---: | ---: | ---: |
| Parentheses | 362.2 / 620.8 | 305.5 / 673.4 | 14 of 21 | 7.59 / 6.80 |
| Longer | 309.1 / 524.8 | 314.0 / 464.2 | 11 of 21 | 6.50 / 5.96 |
| Literal | 220.2 / 281.7 | 209.9 / 311.2 | 13 of 21 | 4.86 / 4.98 |

The parentheses edit used 10.4% less session CPU and its median fell
15.7%. Its p95 increased. Longer edits used 8.2% less CPU with a slightly
higher median. Literal edits used 2.4% more CPU. Both builds checked
every answer and retained the last callable revision after rejecting
an unknown name. CPU includes cold startup, two warmups, all 21 measured
edits, the rejected edit and reaped workers.

### Where the time went

These are elapsed means in ms per edit from separate benchmark processes.
The first two columns measure relocation inside the body phase. The
remaining columns show other work in `930ba5f`. The checking column
includes body setup and excludes reference resolution and relocation.

| Edit | Relocate before | Relocate after | Lex after | Declarations after | Check after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Parentheses | 81.5 | 44.5 | 43.6 | 50.6 | 54.9 |
| Longer | 58.4 | 37.1 | 46.1 | 51.4 | 57.1 |
| Literal | 30.3 | 25.8 | 35.7 | 64.7 | 61.2 |

For parentheses the relocation mean fell 45%. The remaining body checks,
declaration passes and lexing together averaged another 149.1 ms.
Concurrent release jobs shared the four-CPU Linux x86-64 host. Wall
times varied even in unchanged phases. Compare versions within this
run. The earlier study used different builds and ran under different
load. These results cover the interpreter only.

### Reproduce the copy study

Use the standalone installation at `d1435d0` as `base`, LLVM 19.1.7
and GNU ld 2.44. The candidate compiler must regenerate the same LLVM
before benchmarking. The source and both compiler hashes appear in each
paired JSON result. Use the repository checkout containing `930ba5f`.

```sh
set -eu
study=build/copy-study
mkdir -p "$study"
git show 0c3317f:compiler/seed.c100 >"$study/source.c100"
git show 930ba5f:compiler/seed.c100 >"$study/candidate.c100"
cp -R "$base" "$study/new"
before="$base/bin/c100-ir"
after="$study/new/bin/c100-ir"
"$before" --compiler <"$study/candidate.c100" >"$study/new.ll"
llc -filetype=obj -O=2 -o "$study/new.o" - <"$study/new.ll"
ld -static -e _start --build-id=none --fatal-warnings -o "$after" "$study/new.o"
"$after" --compiler <"$study/candidate.c100" | cmp - "$study/new.ll"
for edit in parentheses longer literal
do
    python3 bench/live-compiler.py "$before" "$after" "$study/source.c100" \
        --edit "$edit" --reuse-both --rounds 21 >"$study/$edit.json"
done
PYTHONPATH=bench python3 - "$base" "$study" >"$study/phases.json" <<'PY'
import json, subprocess, sys
from pathlib import Path
from compiler_edits import EDITS, ORIGINAL, validate
base, study = map(Path, sys.argv[1:])
pairs = [(edit, root) for edit in ("parentheses", "longer", "literal")
         for root in (base, study/"new")]
rows = []
for edit, root in pairs + pairs[::-1]:
    raw = subprocess.check_output([root/"bin/c100", "bench", study/"source.c100",
        "--replace", ORIGINAL, EDITS[edit], "--samples", "8", "--warmup", "2",
        "--call", "digit", "48"])
    row = json.loads(raw)
    assert validate(row, "standalone-vm", 8) == 2034
    assert row["reused"] == [1988]*8
    rows.append(dict(edit=edit, build=str(root), **row))
print(json.dumps(rows, indent=2))
PY
```

Sum each matching pair of phase totals in microseconds and divide by
16,000 to obtain ms per edit. Use `body_totals_us` for relocation
and checking and `phase_totals_us` for lexing and declarations.

## Validating the edited bytes

A separate [paired study](compiler-validation.json) compares `e145ad1`
and `c551f87` on the 3,053,354-byte compiler at `e145ad1`. Every edit
checked 46 functions and reused 2,009 in both builds. The lexer compares
unchanged ranges byte for byte with the last accepted source. It now
uses that comparison to retain input validation outside the change.
It rechecks the preceding character, including CR before a possible LF,
and consumes any UTF-8 continuation bytes at the far edge of the edit.

### Live sessions

Each compiler handled two warmups and 11 measured edits. In each pair
the driver randomized compiler order and verified the first interpreted
answer. A final unknown name produced E0301 and left the previous answer
callable. Session CPU includes startup, warmup, edits, that rejection
and reaped child processes.

| Edit | Median ms before → after | P95 ms before → after | Faster pairs | Session CPU ms before → after |
| --- | ---: | ---: | ---: | ---: |
| Literal | 500.36 → 468.49 | 899.78 → 606.19 | 7 of 11 | 3,248.77 → 3,195.33 |
| Parentheses | 561.76 → 414.18 | 1,039.85 → 898.42 | 8 of 11 | 3,644.60 → 2,868.01 |

P95 is the maximum with 11 samples. The single rejected literal edit
took 448 → 840 ms. Peak process RSS grew by 112 KiB for the literal
and 188 KiB for parentheses. Concurrent builds shared the four-CPU
Linux x86-64 host. The small samples cannot establish a stable tail
latency or the size of the CPU improvement.

### Separate phase runs

Two commands per case and build each measured six edits after two
warmups. The rows pool both passes. Lexing includes byte comparison and
token restoration. Command CPU includes the two cold calls and validation.

| Edit | Mean lex ms | Mean body ms | P95 ms | Mean CPU ms per command |
| --- | ---: | ---: | ---: | ---: |
| Literal | 81.82 → 44.74 | 338.60 → 361.36 | 892.18 → 868.34 | 3,331.45 → 3,084.78 |
| Parentheses | 145.22 → 86.09 | 326.71 → 314.45 | 876.05 → 891.01 | 3,489.77 → 3,409.39 |

The largest remaining cost was body checking and relocation.
The literal body phase and parentheses p95 increased in this series.
Absolute times vary substantially across runs on this machine.

### Reproduce the input validation study

Use the same 0.138 installation and LLVM 19.1.7 toolchain as in the
copy study. Set `base` to the installation directory. Build the second
compiler with the first and check that each regenerates its LLVM.

```sh
set -eu
study=build/input-validation
mkdir -p "$study"
bootstrap="$base/bin/c100-ir"
for rev in e145ad1 c551f87
do
    dir="$study/$rev"
    mkdir -p "$dir"
    cp -R "$base/." "$dir/"
    git show "$rev:compiler/seed.c100" >"$dir/source.c100"
    "$bootstrap" --compiler <"$dir/source.c100" >"$dir/seed.ll"
    llc -filetype=obj -O=2 -o "$dir/seed.o" - <"$dir/seed.ll"
    ld -static -e _start --build-id=none --fatal-warnings \
        -o "$dir/bin/c100-ir" "$dir/seed.o"
    bootstrap="$dir/bin/c100-ir"
    "$bootstrap" --compiler <"$dir/source.c100" | cmp - "$dir/seed.ll"
done
PYTHONPATH=bench python3 - "$study" >"$study/phases.json" <<'PY'
import json, resource, subprocess, sys
from pathlib import Path
from compiler_edits import ORIGINAL, EDITS, validate
def cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime
study = Path(sys.argv[1])
pairs = [(e, rev) for e in ("literal", "parentheses") for rev in ("e145ad1", "c551f87")]
rows = []
for edit, rev in pairs + pairs[::-1]:
    start = cpu()
    raw = subprocess.check_output([study/rev/"bin/c100", "bench", study/"e145ad1/source.c100",
        "--replace", ORIGINAL, EDITS[edit], "--samples", "6", "--warmup", "2",
        "--call", "digit", "48"])
    elapsed = (cpu() - start)*1000
    row = json.loads(raw)
    assert validate(row, "standalone-vm", 6) == 2055 and row["reused"] == [2009]*6
    build = "before" if rev == "e145ad1" else "after"
    rows.append(dict(edit=edit, build=build, command_cpu_ms=elapsed, **row))
print(json.dumps(rows, indent=2))
PY
for edit in literal parentheses
do
    python3 bench/live-compiler.py "$study/e145ad1/bin/c100-ir" \
        "$study/c551f87/bin/c100-ir" "$study/e145ad1/source.c100" \
        --rounds 11 --reuse-both --edit "$edit" >"$study/live-$edit.json"
done
```

## Local loans in a large module

Checking an array access used to walk all declarations visible at that
point. In a large module that meant examining thousands of unrelated
functions and constants on every access. Live checking now stops the
search for local pointer and slice loans at the exact indexed module
head. The language requires module constants to be scalar. The checker
still visits parameters, captures, local constants and loans beyond the
64 tracked slots. The [regressions](../tools/test_seed_live.py) check
the failure spans against a fresh interpreter and call the previous
revision after each rejection.

The [paired and phase results](compiler-loans.json) compare `b7ba6cb` →
`1646b18` using the 3,054,245-byte compiler source at `b7ba6cb`. Every
measured edit checked 46 bodies and reused 2,012 in both builds. Both
rejected the final unknown name with E0301 and preserved the prior result.

| Edit | Median ms | P95 ms | Faster pairs | Session CPU ms |
| --- | ---: | ---: | ---: | ---: |
| Literal | 400.71 → 321.96 | 871.82 → 687.56 | 11 of 15 | 3,923.08 → 3,125.32 |
| Parentheses | 472.85 → 414.40 | 751.13 → 723.89 | 9 of 15 | 4,466.39 → 4,122.64 |

The single rejected parentheses edit took 613 → 949 ms. P95 is the
maximum of 15 samples and includes scheduling delays on the shared
four-CPU Linux host. Phase runs were separate and used the same two
commands of six measured edits per build as the input validation study.

| Edit | Mean check ms | Mean relocation ms | Mean declarations ms | Mean command CPU ms |
| --- | ---: | ---: | ---: | ---: |
| Literal | 111.58 → 63.60 | 67.41 → 41.47 | 72.59 → 73.84 | 2,882.02 → 2,556.28 |
| Parentheses | 137.38 → 70.78 | 114.72 → 109.52 | 77.69 → 84.41 | 3,355.40 → 2,833.37 |

Relocation code did not change. Its timing variation illustrates the
effect of concurrent work. With parentheses, relocation remained the
largest measured component after the change.

### Control with a fixed body

A one-function program updates an array 64 times. Only the number of
unrelated scalar constants changes across rows. Every edit checks the
whole body. The mean check phase includes setup and excludes resolution
and relocation. With zero constants, measured checking time increased.
The larger rows show how this cost previously grew with the module.

| Constants | Median ms | Mean check ms | Mean command CPU ms |
| ---: | ---: | ---: | ---: |
| 0 | 5.86 → 5.26 | 1.06 → 1.98 | 36.24 → 35.00 |
| 128 | 8.37 → 6.37 | 5.10 → 0.98 | 47.66 → 44.72 |
| 2,048 | 57.22 → 37.45 | 32.96 → 2.57 | 262.32 → 147.34 |

### Reproduce the loan search study

Run the preceding input validation commands with the following changes.

* Set `study=build/loan-search`. Replace `e145ad1` with `b7ba6cb`
  and `c551f87` with `1646b18` throughout.
* In the phase assertions, expect 2,058 functions and 2,012 reused.
  Use `--rounds 15` in the paired driver.

Then measure the control with the same tools. Pool the 12 elapsed
samples per build and size, taking the sixth smallest for the median.
Divide summed `body_totals_us.check` by 12,000 to obtain milliseconds
per edit. CPU is the mean per complete command.

```sh
python3 - "$study" >"$study/scaling.json" <<'PY'
import json, resource, subprocess, sys
from pathlib import Path
def cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime
study = Path(sys.argv[1])
path = study/"access.c100"
rows = []
for n in (0, 128, 2048):
    path.write_text("module access;\n" + "".join(f"const i32 k{i}={i};\n" for i in range(n)) +
                    "i32 main(){i32[1] a=[40];" + "a[0]=a[0]+0;"*64 + "return a[0]+2;}")
    for rev in ("b7ba6cb", "1646b18", "1646b18", "b7ba6cb"):
        start = cpu()
        raw = subprocess.check_output([study/rev/"bin/c100", "bench", path, "--replace",
            "a[0]+2;", "a[0]+3;", "--samples", "6", "--warmup", "2", "--call", "main"])
        elapsed = (cpu() - start)*1000
        row = json.loads(raw)
        assert row["results"] == [42,43] and row["totals"]["semantic_checked"] == 6
        build = "before" if rev == "b7ba6cb" else "after"
        rows.append(dict(constants=n, build=build, command_cpu_ms=elapsed, **row))
print(json.dumps(rows, indent=2))
PY
```

## Copying shifted token ranges

The [paired study](compiler-relocation.json) compares `14896f4` and
`5d21662` on the 3,054,681-byte compiler at `14896f4`. Both versions
checked 46 bodies and reused 2,012 on every edit and undo. Both rejected
an unknown name with E0301 and kept the last successful result callable.

The parentheses edit moves later tokens by two rows without changing
the byte count. The new [range adapter](../docs/direct-dist.md#reusing-tokens-after-an-edit)
copies raw and checked token columns directly to their final rows.
Longer and literal edits leave row numbers unchanged.

| Edit | Median ms | P95 ms | Faster pairs | Session CPU ms |
| --- | ---: | ---: | ---: | ---: |
| Parentheses | 382.18 → 232.08 | 747.99 → 588.68 | 11 of 15 | 3,836.77 → 3,264.10 |
| Longer | 375.93 → 390.71 | 755.95 → 530.95 | 10 of 15 | 3,669.19 → 3,382.22 |
| Literal | 285.06 → 244.40 | 704.80 → 384.09 | 9 of 15 | 3,483.11 → 2,827.91 |

Each session includes startup, two warmups, 15 measured reloads through
the first interpreted result and one rejection. Compiler order was
randomized within pairs. Session CPU includes reaped workers. Longer
edits had a higher median and the rejected parentheses edit took
325 → 544 ms. Peak process RSS increased by 556–760 KiB. With concurrent
work on the shared four-CPU Linux host, P95 is the slowest of only 15
edits. The literal control also varied substantially.

### Separate phase runs

| Edit | Mean lex ms | Mean relocation ms | Mean check ms | Mean declarations ms | Mean command CPU ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Parentheses | 68.25 → 42.47 | 99.96 → 59.63 | 73.39 → 63.97 | 75.68 → 66.46 | 2,802.38 → 2,670.17 |
| Longer | 56.65 → 37.44 | 61.67 → 55.23 | 56.55 → 48.46 | 82.70 → 61.31 | 2,568.18 → 2,473.47 |
| Literal | 37.65 → 20.60 | 66.92 → 51.74 | 71.93 → 59.66 | 73.25 → 70.85 | 2,505.76 → 2,280.02 |

Each row pools two commands per build, each with six measured edits
after two warmups. CPU includes cold calls. After the parentheses edit,
declaration processing and checking cost about as much as relocation.
The separate phase P95 for parentheses increased from 526 to 656 ms.

### Isolating the copy

The control inserts empty blocks into an unchanged function. Token count
grows while executable work stays fixed. A third build runs the new C100
code with the old adapter, forcing the fallback on shifted inputs.
Columns show the original compiler, fallback and new adapter in that order.

| Empty blocks | Median ms | Mean relocation ms | Mean command CPU ms |
| ---: | ---: | ---: | ---: |
| 0 | 1.128 / 0.663 / 1.765 | 0.025 / 0.013 / 0.009 | 29.13 / 26.86 / 24.94 |
| 32,768 | 23.323 / 18.166 / 8.732 | 8.118 / 7.159 / 0.113 | 158.60 / 143.99 / 99.05 |
| 131,072 | 73.155 / 89.052 / 26.742 | 25.007 / 34.179 / 1.093 | 539.98 / 537.39 / 333.93 |

The smallest case had a higher elapsed median. At 131,072 blocks the
new adapter reduced the measured relocation phase and total command CPU
relative to both other builds. Empty blocks isolate token copying. Real
functions still require instruction, operand and binding relocation.

### Reproduce the relocation study

Use the same `base`, LLVM and linker as the copy study. Start from a
checkout containing both commits. Generate the new compiler twice to
include the updated adapter and verify that it regenerates its own LLVM.

```sh
set -eu
study=build/relocation
mkdir -p "$study"
git show 14896f4:compiler/seed.c100 >"$study/source.c100"
git show 5d21662:compiler/seed.c100 >"$study/new.c100"
bootstrap="$base/bin/c100-ir"
for build in base legacy shift
do
    dir="$study/$build"
    mkdir -p "$dir"
    cp -R "$base/." "$dir/"
    source="$study/new.c100"
    if [ "$build" = base ]; then source="$study/source.c100"; fi
    "$bootstrap" --compiler <"$source" >"$dir/seed.ll"
    llc -filetype=obj -O=2 -o "$dir/seed.o" - <"$dir/seed.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$dir/bin/c100-ir" "$dir/seed.o"
    bootstrap="$dir/bin/c100-ir"
    if [ "$build" != legacy ]; then
        "$bootstrap" --compiler <"$source" | cmp - "$dir/seed.ll"
    fi
done
```

Repeat the input validation study's phase and paired commands with
`e145ad1` replaced by `base`, `c551f87` by `shift`, and the input set to
`$study/source.c100`. Use parentheses, longer and literal edits in
that order. Expect 2,058 functions and 2,012 reused, and use 15 paired
rounds. For each phase sum both totals in microseconds and divide by
12,000 to get mean milliseconds per edit.

Run this control next. Pool the 12 elapsed samples per build and size,
taking the sixth smallest for the median. Use the same phase calculation
and average CPU over both commands.

```sh
python3 - "$study" >"$study/scaling.json" <<'PY'
import json, resource, subprocess, sys
from pathlib import Path
def cpu():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_utime + r.ru_stime
study = Path(sys.argv[1])
path = study/"blocks.c100"
rows = []
for n in (0, 32768, 131072):
    path.write_text("module blocks; i32 digit(i32 c){if (48 <= c){return 1;}return 0;}"
                    " i32 pad(){" + "{}"*n + "return 42;} i32 main(){return pad();}")
    for build in ("base", "legacy", "shift", "shift", "legacy", "base"):
        start = cpu()
        raw = subprocess.check_output([study/build/"bin/c100", "bench", path,
            "--replace", "48 <= c", "(49)<=c", "--samples", "6", "--warmup", "2",
            "--call", "digit", "48"])
        elapsed = (cpu() - start)*1000
        row = json.loads(raw)
        assert row["results"] == [1,0] and row["reused"] == [2]*6
        label = {"base":"before", "legacy":"legacy", "shift":"after"}[build]
        rows.append(dict(blocks=n, build=label, command_cpu_ms=elapsed, **row))
print(json.dumps(rows, indent=2))
PY
```

## Checking generation and mailbox coordinates

The `//+prev` policy checks previous-generation bank and byte offsets
and the separate shared mailbox range. The existing range copier and
pair comparison paths are unchanged. We compared raw O0 compilers
with and without the policy on one saved copy of the compiler source
from `4ba7d8cc` (3,919,057 bytes). The replacement changed
`48 <= c` to `(49)<=c` inside `digit`. This preserves the source size
while adding tokens. Every measured edit reused 2,270 functions, and
both hosts reported `[1, 0]` from the alternating calls.

| Edits per run | Order | CPU ms per command, before / after | Median edit wall ms, before / after |
|---:|---|---:|---:|
| 3 | ABBA | 3,856.75 / 3,863.29 | 1,406.09 / 1,697.98 |
| 8 | BAAB | 4,963.11 / 4,951.26 | 1,687.18 / 1,820.27 |

Each letter represents a fresh process. A is the control and B the
checked implementation. CPU numbers average two complete commands
per host, including startup, two initial calls and one warm-up, using user plus system CPU
from `getrusage(RUSAGE_CHILDREN)`. Wall medians pool the reported
`times_us` for that host and row. The runs shared CPU 2 on Linux
x86-64 with concurrent builds. Wall time varied substantially.

For each revision, use its standalone compiler built at the fixed
point with LLVM 19.1.7 `llc -filetype=obj -O=0` and GNU ld 2.44
`-static -e _start --build-id=none --fatal-warnings`. Run the raw
compiler on the same two files in the orders above, setting `n` to
3 or 8 as appropriate.

```sh
printf 'call %s 1\ncall digit 48\n' "$n" |
    taskset -c 2 "$host" --bench before.c100 edited.c100
```

Whole-command mean CPU moved by less than 0.3% in either order.
Wall medians were higher with checked coordinates in both rows,
by 20.8% and 7.9%. In the longer comparison the first checked run
had all eight edits under 1.7 seconds, while the last checked run
had all eight over 1.9 seconds. The CPU figures include setup, so
they cannot rule out a per-edit regression. Repeat on a quiet CPU
before attributing the wall difference to the new checks.
