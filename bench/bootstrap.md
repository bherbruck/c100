# Rebuilding the C compiler

Use `make -j4` after editing the C99 bootstrap. Each changed translation unit
builds independently, then the linker updates `build/c100`. An already running
compiler keeps its old code. Restart it to use the new binary. For changes to
a C100 program inside a running compiler, see the [live edit measurements](results.md).

## Measurements

Median wall time in milliseconds from starting `make -j4` to successful exit.
Both copies used the same snapshot with 15 bootstrap translation units and
two interpreter runtime units, before the watch and semantic cache additions.
The four native runtime objects are separate. The earlier recipe compiled all
17 compiler inputs in one driver command after any source or header edit.

| Input | Samples | Earlier Makefile | Per-file Makefile | Objects rebuilt | Links |
| --- | ---: | ---: | ---: | ---: | ---: |
| Empty build directory | 3 | 4,177 | 1,479 | 21 | 1 |
| `bootstrap/check.c` | 5 | 4,090 | 781 | 1 | 1 |
| `bootstrap/generic.h` | 5 | 4,193 | 761 | 1 | 1 |
| `bootstrap/syntax.h` | 3 | 3,964 | 1,472 | 15 | 1 |
| No edits | 11 | 2.7 | 4.3 | 0 | 0 |

A checker edit took about one fifth of the earlier time. Shared syntax edits
still reach every bootstrap unit. The extra timestamp and command checks
added roughly 1.6 ms to an unchanged invocation.

The host was a shared Linux x86-64 Intel Xeon Platinum 8573C with a four-CPU
quota, GNU Make 4.4.1 and GCC 14.2.0 using `-O2 -g`. Python timed subprocesses
with `perf_counter` in separate working copies. Empty builds began after
`make clean`. For the edit rows, touch the named file before each timed run
without cleaning. Keep the default flags and capture the command output to
count compilations and links. No filesystem caches were flushed. Workload
on the shared host varied, so compare repeated runs on the development host.

## Checking reuse

Run these in a disposable checkout. The final `make -q` should exit zero.

```sh
make -j4 all build/c100-sanitize
touch bootstrap/generic.h
make -j4 all build/c100-sanitize
make -q all build/c100-sanitize
```

The second build recompiled `check.c` once per compiler and linked each
binary once. Changing `LDFLAGS` alone triggered a link. Switching GCC to
Clang or changing `CPPFLAGS` rebuilt the affected objects. Changes to
`CFLAGS` apply to normal and native runtime objects. Sanitized units use
their own `SANFLAGS`. Losing a generated dependency file rebuilt only its
object and any binary linked from it. Adding and removing a bootstrap source
both triggered a fresh link.

The recipes use GNU Make 4.2 or newer and GCC/Clang dependency files.
`-MMD` tracks project headers. System header changes, a compiler hidden behind
an unchanged wrapper, and source replacements preserving old modification
times can escape timestamp checks. Use `make clean` in those cases.
