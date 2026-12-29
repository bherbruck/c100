# Run offline checks with C100

## Installed compiler

With the standalone installation on your path, run

```sh
c100 ci --plan
c100 ci
```

The [installed checks](direct-dist.md#validate-the-installed-toolchain)
use the C100 planner and compiler, LLVM and GNU ld. They need no C frontend,
Make or Python. If you built the compiler with full optimization, add
`--opt 2` to both commands so the rebuild uses the same profile.

## Reference compiler and source distribution

From the root of a trusted Linux x86-64 checkout, build stage zero once.
The validation command runs in that checkout and uses its own compiler.

```sh
sh bootstrap/stage0.sh
PATH='' build/c100 ci --plan
build/c100 ci
```

The reference distribution already contains stage zero. Use a writable
copy for validation. The full run rebuilds the compiler and stages and
produces an archive in `build/`. Leave source files stable during the run.
The command stops at the first unsuccessful job. A failed run can leave
the products of earlier successful jobs installed.

The [C100 planner](../tools/ci.c100) builds the job sequence in memory.
The [host adapter](../bootstrap/ci.c) exposes a single enqueue operation
with a fixed set of arguments for each job. It rejects missing, duplicate,
unknown and out-of-order jobs before any child runs. `--plan` checks the
same sequence and prints one job name per line without launching children.
The compiler invokes executables directly. There are no project hooks or
shell commands in the plan.

| Jobs | Evidence |
| --- | --- |
| manifest, rebuild, incremental | Source inventory and two runs of the C100 rebuild scheduler. Inspect the second JSON record for object reuse. |
| instrument, sanitize | Instrument the development compiler with AddressSanitizer and UndefinedBehaviorSanitizer and run its tests. |
| bootstrap | Compare seed tokens, generated C and optimized LLVM IR, and compare the stage 2 and 3 executables byte for byte. |
| rounding-c100 through rounding-stage3 | Check the installed exact arithmetic tool on every compiler, including the self-hosted temporary limits. |
| acceptance, examples | Run the four-stage positive and negative corpus and exercise the installed library examples. |
| fuzz, issue, replay | Run 1,000 midpoint inputs, certify the midpoint and independently replay the artifact. Each invocation owns a private scratch directory for this evidence. |
| distribution, reproduce | Build from a clean copy, extract and exercise the package, then check that another build produces identical bytes. |

The host sets an empty command path for the manifest check,
rounding checks, examples, fuzzing and proof operations. The instrumented tests compile native cases. Compilation
requires a C99 compiler with sanitizers, Clang, a linker, system headers
and libraries, and the bootstrap shell tools. The isolated job uses
[an offline filesystem](../.github/source-only.sh) with no Make or Python.
It additionally compares the final executables from the shell.

This command covers the source checks. The independent Python oracles,
extra sanitizer cases, native backend comparisons, TLS integration and
AArch64 execution remain separate CI jobs. See [tool ownership](tooling.md)
and the [negative planner tests](../tools/test_ci.py).
