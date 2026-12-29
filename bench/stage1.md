# The cost of a temporary compiler

In an installed `self-rebuild --opt 2`, the [C100 planner](../tools/direct.c100)
requests three compiler generations. Only the second and third enter
the fixed-point comparison. The [package adapter](../tools/package-ir.sh)
uses stage 1 once, to translate the seed. Its code generation previously
ran at llc O2. This experiment measures the cost of building that
temporary compiler **and** using it after switching its code generation
to O0. A faster build can make the translation slower.

## Measurements

CPU seconds, including child processes. The first round ran O2 then
O0 and the second reversed the order. Each variant assembled and linked
a fresh compiler from the same input module. The input module came
from one invocation of the installed compiler, timed separately.

| Round | Stage 1 llc | Code generation | Link | Translate seed | Total CPU | Wall seconds |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | O2 | 13.587 | 0.017 | 1.174 | 14.777 | 116.294 |
| 1 | O0 | 3.498 | 0.021 | 2.279 | 5.798 | 27.990 |
| 2 | O0 | 3.508 | 0.012 | 2.182 | 5.702 | 32.251 |
| 2 | O2 | 13.062 | 0.013 | 1.061 | 14.136 | 61.486 |

The measured part fell from a mean of 14.46 to 5.75 CPU seconds,
a **60% reduction**. Code generation saved 9.82 seconds on average.
The temporary compiler spent an extra 1.11 seconds translating
the 3,151,530-byte seed and grew from 1,932,968 to 3,018,408 bytes.
Its input module took 1.23 CPU seconds to emit, common to both levels
and excluded from the totals. Two rounds on a shared host support a
CPU-cost comparison. They provide little information about tail latency.

The [benchmark](stage1.py) checks the entire stage 2 IR byte for byte.
It also requires repeatable objects and executables for each level.
The same temporary compiler is used for ordinary three-stage rebuilds
and distribution upgrades. A two-generation repack compares its first
compiler, so both generations keep llc O2. The installed full O2
command retains independent translation, optimization, code generation
and linking of stages 2 and 3. It compares their original and optimized
IR, objects and executable bytes, recreates the embedded runtime and
checks tool artifacts and program behavior. The benchmark stops before
these unchanged operations. It cannot establish a speedup for the
whole command.

## Reproduce

Use an unmodified Linux x86-64 C100 0.146 distribution at `333dc998`
with LLVM 19.1.7 and GNU ld 2.44. Point `stream` at the extracted
`bin/c100-ir`. The committed [observations](stage1.json) identify
the source, runner, compiler and generated artifact hashes. Adjust
the CPU number and supply `C100_LLC` and `C100_LD` if necessary.

```sh
stream=/path/to/c100-ir-linux-x86_64/bin/c100-ir
mkdir -p build
git show d94ebae9:compiler/seed.c100 >build/stage1-source.c100
taskset -c 3 nice -n 3 python3 bench/stage1.py --stream "$stream" \
    --seed build/stage1-source.c100 --rounds 2 --output build/stage1.json
```

Measurements used one logical CPU of a shared Xeon Platinum 8573C
under a four-CPU quota. Other release jobs were active. CPU time uses
the child user and system times from `getrusage`. Wall time includes
waiting for the scheduler and varied with contention. The harness
passes IR through pipes and keeps it in memory for comparison.
The installed command stages private files. Neither path uses a
compiler cache for these generations.

## Release identity check

A separate replay used the staged files and planner from the original
0.146 distribution. Only the executing package adapter came from
`25c2bf1d`. Keeping the original script inside the archive isolates
the stage flag change from edits to shipped text files.

The adapter ran the complete three-generation distribution plan.
One of the 19 llc invocations used O0, for `stage1.o`. The remaining
18 used O2. Stage 2 and stage 3 IR, objects and executables agreed.
All five installed programs matched the prior release. Both new
archives also matched the old bytes.

| Archive | Bytes | SHA-256 |
| --- | ---: | --- |
| tar | 6,765,056 | `ef2890461159cdf35efe79f27b0972b4e967a5d43ab8f2e41d0a39086a0babcc` |
| gzip | 2,976,350 | `ec89175dbc20147cbda175de30ce6b98b4457a15020418123487c7e9fbd01cb3` |

To repeat this internal adapter check, use the same trusted installation
as above with its original `.tar.gz` file alongside the extracted directory.
This bypasses the final publication step and keeps the output private.

```sh
(
    set -eu
    install=${stream%/bin/c100-ir}
    work=$(mktemp -d)
    trap 'rm -rf "$work"' EXIT
    git show 25c2bf1d:tools/package-ir.sh >"$work/adapter.sh"
    request=$(printf '%s\000' dist -o new.tar.gz '' | "$install/bin/c100-plan")
    test "$request" = '3 0 0 3 86 80 81 81 81 82 83 85 '
    actions=${request#'3 0 0 3 86 '}
    (cd "$install" && exec 9<"$work" && /bin/sh "$work/adapter.sh" --dist '' "${actions% }")
    cmp "$install.tar.gz" "$work/rebuild/output.gz"
    gzip -dc "$install.tar.gz" | cmp - "$work/rebuild/output"
)
```
