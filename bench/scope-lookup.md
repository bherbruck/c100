# Looking up names in the compiler source

A standalone check of the compiler used to walk most of the module's
declarations for each name. An instrumented run on a nearby build
counted 78.7 million identifier comparisons. Under load a separate
unoptimized compiler hit the editor's 20-second alarm indexing this
source. The alarm remains in place.

## Reproduce the comparison

Use the standalone compiler built from `ee32e2e`, LLVM 19.1.7, GNU ld
and the two revisions below. The benchmark uses Python as an independent
observer and runs each child with an empty PATH. Run from a checkout
containing both commits.

```sh
set -eu
mkdir -p build/scope
for side in before after; do
    case $side in before) rev=f21fe23 ;; after) rev=8186d4e ;; esac
    git show "$rev:compiler/seed.c100" > "build/scope/$side.c100"
    c100-ir --compiler < "build/scope/$side.c100" > "build/scope/$side.ll"
    llc -O=2 -filetype=obj -o "build/scope/$side.o" - < "build/scope/$side.ll"
    ld -static -e _start --build-id=none --fatal-warnings \
        -o "build/scope/$side-ir" "build/scope/$side.o"
done
size build/scope/before-ir build/scope/after-ir
python3 bench/scope_lookup.py build/scope/before-ir build/scope/after-ir \
    build/scope/before.c100 --rounds 2
```

Both executables process the identical earlier compiler source.
Each row uses four samples per binary, ordered before, after, after,
before twice. The harness compares every output byte, requires success
and rejects unexpected diagnostics. CPU time includes child user and
system time. Wall time includes process startup, input and output.
The [raw samples and digests](scope-lookup.json) come from a shared
Linux x86-64 builder with four CPUs and concurrent release checks.

| Request | Median CPU before | CPU after | Median elapsed before | Elapsed after |
| --- | ---: | ---: | ---: | ---: |
| Function index | 4524 ms | 823 ms | 7741 ms | 1371 ms |
| Check | 4451 ms | 773 ms | 9397 ms | 1785 ms |
| Emit compiler IR | 4668 ms | 1049 ms | 10717 ms | 2823 ms |

Compiler IR matched over 10,412,191 bytes. The executable's text grew
from 1,298,996 to 1,300,720 bytes. Static data and BSS sizes were
unchanged. This measures a cold compiler query. LLVM optimization,
machine code generation and linking are outside the timed interval.

## Scope and safety

Once declarations are complete, the checker can index the root scope
in unused array-typedef scratch space. It checks spelling byte for byte.
Local bindings and earlier scopes follow the original links up to the
exact indexed head. Dependency scopes retain their own links. The
live checker keeps its existing snapshot index, and C emission keeps
the scratch space for typedefs. Small graphs skip setup.

The table holds up to 65,535 names and probes at most 64 cells per
name. A failure to fit leaves the table unpublished. The original search
then handles every lookup, including names inserted before the failure.
The [stream tests](../tools/test_seed_stream.py) exercise wraparound,
the last successful probe, fallback, name conflicts, missing declarations
and wrong arity. No source limit, proof obligation or runtime check changes.
