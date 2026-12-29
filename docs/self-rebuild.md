# Rebuild the C100 compiler directly with LLVM

An installed Linux x86-64 release can compile the entire
[compiler source](../compiler/seed.c100) to a static executable.
That compiler can then reproduce itself from the same source. Each
generation emits plain LLVM IR, reads its input on standard input and
writes the translation to standard output. It needs no C runtime.

For a redistributable installation with the compiler, its source and a
self-hosted archive writer, use [the direct package](direct-dist.md).
In that package, [`bin/c100 self-rebuild --verify`](direct-dist.md#rebuild-an-installed-compiler-and-tools)
checks stages 2 and 3 and rebuilds the bundled tools. It compares
checked instruction listings, interpreter results and LLVM on the
26 acceptance cases. The rebuilt planner checks the compared values
and diagnostic codes against the private manifest. Each stage also
checks the same locked library, emits a library module and passes it
to llc. The planner also checks the full library inventory against a
separate strict summary and locked graph revision, including all
module names and the obligation counts by function and site.
The two extra object files are compared and discarded. They
add no linker inputs. Use
`bin/c100 self-rebuild -o NEW_DIR` to create a fresh installation.
To [install a trusted checkout](direct-dist.md#build-a-clean-source-checkout-with-an-installed-compiler)
without extracting a tarball, use `bin/c100 self-rebuild --from CHECKOUT -o NEW_DIR`.
The offline CI job compares all file contents and private executable modes
with the independently bootstrapped archive. Its process audit requires
one directory publication and traces every backend and linker input.

The installed three-stage commands use [quick code generation for the
temporary first stage](../bench/stage1.md). The manual reproduction
below compares all three compilers and keeps their flags identical.

Start in a clean, writable directory. Set `release` to the absolute path
of the extracted distribution. Only the first compilation needs the
installed `build/stage3`. The rest use the new executable, the C100
source, `llc` with the x86 backend and GNU `ld`. The shell handles
redirection and `cmp` checks the results.

```sh
set -eu
src="$release/compiler/seed.c100"
"$release/build/stage3" emit-llvm "$src" --compiler > gen1.ll

link_module() {
    llc -filetype=obj -O=2 -o "$1.o" - < "$1.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$1" "$1.o"
}

link_module gen1
./gen1 --compiler < "$src" > gen2.ll
link_module gen2
./gen2 --compiler < "$src" > gen3.ll
link_module gen3
for ext in .ll .o ''; do
    cmp "gen1$ext" "gen2$ext"
    cmp "gen2$ext" "gen3$ext"
done

./gen3 --print-result < "$release/examples/midpoint.c100" > midpoint.ll
link_module midpoint
./midpoint
```

Expect silent comparisons followed by `0`. The application checks the
midpoint of 40 and 44. Use the same target, LLVM binary, linker, flags
and input naming convention in every generation. Passing different IR
filenames to the backend may embed different source names in the objects.

## Build from a checkout

The [source upgrade](direct-dist.md#build-a-clean-source-checkout-with-an-installed-compiler)
uses the planner and compiler from a trusted standalone release.
From 0.91 onward the checkout includes the adapter for this command.

```sh
sh tools/package-ir.sh --from-installed "$C100_HOME"
```

The separate cold bootstrap remains available for a first installation.

### Offline upgrade with edited sources

The [offline audit](../.github/installed-package-ir.sh) first upgrades
an unchanged source tree and compares the entire archive to the cold
bootstrap. A second run mounts two edited sources read-only and starts
with another empty output directory. Both runs trace the same compiler,
tool, library and publication steps. The image has no stage zero,
prebuilt checkout stages, compiler cache or C toolchain.

The temporary compiler edit prefixes the version with `+`. The planner
edit adds a test-only `--rebuilt` alias for `--version`. The archive
must contain both edits and two changed binaries. It must preserve the
member list, order and file modes. Every other member must match the
original installation byte for byte. The extracted
command must report the new version through both spellings. Substituting
the old compiler must restore the old version. Substituting only the
old planner must keep the new version but reject the alias. These
controls distinguish stale executable reuse from an actual source
upgrade. The alias is absent from normal releases.

The [cache upgrade test](../.github/installed-upgrade-cache.sh) builds a
locked two-module project, then swaps the compiler and planner one at
a time using private links to both read-only installations. Their
paths stay fixed. The [native cache key](build-cache.md#standalone-builds)
includes each executable’s identity, so each swap must cause a miss
even though the LLVM and final program are byte-identical. The next
build must hit, reread the imported module and check the lock without
running LLVM or the linker. Adding one newline to the import preserves
the unlocked LLVM but must invalidate the lock before cache lookup.
The output, lock and cache records must remain unchanged.

### Offline compiler and linker inputs

The [host trace checker](../.github/backend-inputs.awk) inspects each
invocation of `llc`, `opt` and GNU `ld` in the repack, self-rebuild,
upgrades, CLI and transform runs. LLVM reads IR through standard input.
Each `llc` compilation must create its requested object. Each link must
open its own objects and any version script exactly once for reading
and create its own output. The checker rejects extra opens, attempted
executions and new tasks in these backends. It accepts shared library
reads only from the tool’s own host-resolved dependency list. Failed
opens are allowed only for missing glibc hardware variants of those
same libraries.

The two-sample compiler edit benchmark also traces its forked workers.
Only the reader for each generation may open the corresponding edited
or original input. [Negative controls](../.github/test-backend-inputs.sh)
exercise both checks. These Linux x86-64 checks cover traced operations
in the specified processes. They trust the host tools and do not verify
the contents of inherited file descriptors.

### Installed freestanding parity

The [offline transform test](../.github/installed-transform.sh) uses
the same isolated installation. The host prepares read-only C100
fixtures from [issue 4’s dispatcher](../bench/combined.c100) and
verifies the hashes of both the original and split layouts. Three
variants place the combined entry at 1,023, 1,024 and 1,025 logical
slots. A sixth adds a failing check after an insertion-sort write.

The installed CLI builds all six objects at O2. LLVM compiles an
independent x86-64 caller embedded in the test script without a C
frontend. Each static link must read exactly the caller and one
transform object. Each executable checks a 17-byte sum at the exact
scratch limit and one cell short, rejected overlap, insertion sort
or rollback, and canaries beyond both writable ranges. CI repeats the
run with LLVM’s optional O2 passes. Neither lane imposes a timing gate.

### 0.90 to 0.91 results

On Linux x86-64 with LLVM 19.1.7 and GNU ld 2.44, the
[0.90 compiler and planner](https://github.com/bherbruck/c100/commit/9bc8d25)
rebuilt the 0.91 checkout. All 26 installed cases passed at O2.
The separate C99 bootstrap through hosted stage 3 produced an identical
3,399,168-byte standalone tar. Its SHA-256 was
`dad07b583109759b12cf168919821b501882e50c962d6021ca9f67648d52c721`.

The [offline audit](../.github/installed-package-ir.sh) also rebuilt
a clean copy of the same sources from the 0.91 installation. Both
the self-rebuild and clean checkout used 15 single-object links each.
The archive-only repack used nine. The audit checks the executable
paths, argument lists and object inputs for each run. These checks
cover the standalone package. The [production checklist](production.md)
tracks the remaining differences from the full distribution.

## Upgrade the standalone compiler from 0.89 to 0.90

For this pair of versions, only `compiler/seed.c100` and the generated
example lock change inside the standalone distribution's source inputs.
Use a fresh extraction of a trusted [0.89](https://github.com/bherbruck/c100/commit/48669d5)
standalone archive. Set `next_source` to the absolute path of the 0.90
`compiler/seed.c100` file. Run these commands in an empty directory with
`archive` set to the absolute path of the 0.89 tar file and LLVM tools and
GNU ld on PATH. Leave the original installation untouched.

```sh
set -eu
tar xf "$archive"
cd c100-ir-linux-x86_64
cp "$next_source" compiler/seed.c100
bin/c100-ir --compiler <compiler/seed.c100 >../stage1.ll
llc -O=0 -filetype=obj -o ../stage1.o - <../stage1.ll
ld -static -e _start --build-id=none --fatal-warnings -o ../stage1 ../stage1.o
../stage1 --lock-project <examples/modules.c100 3<examples 4<. >examples/modules.lock
bin/c100 self-rebuild -o ../new
cd ../new
bin/c100 test --opt 2
sh tools/package-ir.sh
```

The temporary executable creates the 0.90 lock from the example sources.
The 0.89 installation still performs the three-generation rebuild and
checks that lock before publishing the new directory. More extensive
upgrades can require other sources, adapters or a different compiler.
Check the whole input inventory before using this procedure for another
pair of revisions.

The Linux x86-64 run used LLVM 19.1.7 and GNU ld 2.44. Tracing
`bin/c100 self-rebuild -o ../new` showed 15 llc and 15 ld invocations,
the direct compiler and its rebuilt tools, the example programs, shell
and file utilities. No C frontend, Make, Python or stage-zero executable
ran. The resulting installation passed all 26 cases with `--opt 2`.
The resulting tar matched the archive produced independently from the
C99 bootstrap through stage 3, byte for byte. Its SHA-256 was
`5cb04f6b67741346034f4b3697f4bb325a4c143f29c5a34685718daa8bd3e610`
for [these source inputs](https://github.com/bherbruck/c100/commit/e877941).
The digest checks reproducibility under those tool versions. Authenticate
the starting compiler and source separately.

This upgrade was run on the test host. The independent offline check
below covers same-version rebuilds.

## Interface and boundaries

* **No arguments** translates one ordinary [native module](seed-native.md)
  with a process exit status. **--print-result** selects decimal output
  instead. **--compiler** builds the trusted seed compiler with its
  thirteen host service declarations. The flags are mutually exclusive.
  Reserve that flag for the trusted compiler and tools written for its
  stream adapter, including [the package writer](../tools/package.c100).
* The emitted compiler uses Linux x86-64 system calls for standard input,
  standard output, diagnostics and process exit. The generated adapter
  provides 23 banks of 524,288 signed 32-bit cells. This includes the
  thirteen compiler banks in the [host ABI](ffi.md) and ten additional
  banks for the interpreter and other standalone services. Each live
  image maps 57 MiB of virtual memory. The first 51 MiB hold a 4 KiB
  header, 46 MiB of banks and the source snapshot, including a one-byte
  oversize probe. The last 6 MiB hold the [original token columns](direct-dist.md#reusing-tokens-after-an-edit)
  on eligible files. The cache never changes the token limit.
  Compiler input is limited to 4 MiB
  and translation output to 64 MiB. There is no dynamic loader,
  startup object, bundled backend, stage-zero library or implicit import.
* The compiler buffers the translation until checking succeeds. It
  reports a rejected program as `Edddd at [begin,end)` on standard error,
  with a half-open byte range, and exits with status 1. An invalid
  invocation or stream limit returns 2. Check exit status before using
  redirected output. An I/O error may interrupt a write.
* The compiler can also translate [local imports](seed-native.md#local-imports)
  supplied together on standard input. [Project modes](direct-dist.md#project-input)
  can read imports using explicitly supplied directories. The compiler
  cannot run the linker. The full hosted seed, interpreter, development tools and
  package builder still use the [existing bootstrap](implementation.md).
  A fixed point demonstrates reproducibility for this compiler, target
  and input. It does not establish full language or runtime parity.

## Compiler services

The same static executable can check source without requesting a native
translation. It accepts libraries without a main function. The ordinary
seed checks for ownership, termination, numerical expressions and task
and parallel operations apply even when the direct backend cannot build
an executable for that program. Successful checks produce no output.

```sh
./c100-ir --check < examples/ownership.c100
./c100-ir --tokens < examples/midpoint.c100
./c100-ir --check-modules < graph
```

Token output contains one pair of decimal byte offsets per token,
start inclusive and end exclusive. A lexical error discards the list.
The graph commands use the [local module format](seed-native.md#local-imports).
Diagnostics use byte positions in that stream.

Create a dependency lock from a checked graph, then supply that graph,
two NUL bytes and the entire lock in one input stream.

```sh
set -e
./c100-ir --lock < graph > pin.new
mv pin.new pin
{ cat graph && printf '\0\0' && cat pin; } > pinned
./c100-ir --check-locked < pinned
./c100-ir --locked-print-result < pinned > program.ll
```

Use `--locked` for process exit status instead of decimal output.
The 4 MiB bound includes the lock. The compiler compares the canonical
Linux x86-64 file-driver lock byte for byte. It never loads paths from
the lock. A missing, stale, truncated or extended lock gives E0304.
Dependency source bytes, names, import order and configuration must match.
The root body stays editable. Keep the pin separate from untrusted source
and check status before publishing redirected output. Neither mode grants
access to installed standard library files.

## Evidence

The [isolated job](../.github/installed-self.sh) starts with one installed
compiler, the seed and midpoint sources. Each offline invocation can
see only its own executable, the test observer and the explicitly mounted
inputs and dynamic dependencies. The job checks process executions,
open files, stream byte counts, static ELF headers and byte equality of
all three translations, objects and executables. It exercises LLVM code
generation at level zero. The separate [differential test](../tools/test_seed_stream.py)
does the same generation comparisons at levels zero and two, then
runs the full [acceptance manifest](../tests/manifest.json) through the
last compiler, including diagnostic and trap intervals.

```sh
sh .github/installed-self.sh
python3 tools/test_seed_stream.py
```

Use the test host dependencies described in [direct builds](seed-native.md).
The independent Python test and C-based comparison tools run outside
the isolated job.

## Run full LLVM O2 on the compiler

The package recipe uses `llc -O=2` alone for the compiler. To test a
separate optimized compiler, take the same-version `gen3.ll` above and
use a matching pair of LLVM tools. Keep `gen3.ll` as the comparison
input. LLVM can rename and eliminate internal functions in the optimized
copy.

```sh
opt -passes='default<O2>' -S -o optimized.ll - < gen3.ll
link_module optimized
./optimized --compiler < "$src" > rebuilt.ll
cmp gen3.ll rebuilt.ll
```

An older compiler may supply its own platform code to the first generation.
Rebuild through the unoptimized path first when upgrading from 0.105.
The older compiler IR contains two copy loops in `session_open` and
`session_update` that LLVM 19 converts to calls to libc `memcpy`. The
new platform code uses volatile byte stores in those two loops. This
keeps the standalone link independent of libc. No application access
or compiler checking rule changes.

The [0.127 paired comparison](../bench/compiler-o2.md) records edit times,
compiler build costs and remaining phase costs on a larger source.

To compare edit times, copy a matching standalone installation twice
and replace only `bin/c100-ir` in each copy with `gen3` and `optimized`,
respectively. Use the same source in all runs.

```sh
for dir in codegen full full codegen; do
    "$dir/bin/c100" bench "$src" --replace '48 <= c' '49 <= c' \\
        --samples 11 --warmup 2 --call digit 48
done
```

On a shared x86-64 Linux builder using LLVM 19.1.7, the 22 measured
reloads per compiler gave the following nearest-rank times. Other builds
were active and the two codegen-only batch medians varied from 410 to
597 ms. Use these measurements for investigation. Repeat on an idle
host before making a release policy decision.

| Compiler pipeline | Median | P95 | Peak RSS | ELF text |
| --- | ---: | ---: | ---: | ---: |
| Codegen O2 | 442.488 ms | 792.212 ms | 39,348 KiB | 1,277,832 bytes |
| Full O2 | 138.934 ms | 143.547 ms | 39,576 KiB | 1,780,838 bytes |

Both versions alternated between 1 and 0, reusing 1,526 of 1,719
semantic and IR bodies per edit. With full O2 the largest mean phases
were checking or relocating bodies (62.3 ms), lexing (33.1 ms) and
checking declarations (18.4 ms). The first interpreted call itself
averaged 0.42 ms. The benchmark excludes building the compiler.

## Checking the depth limit before incrementing

On Linux x86-64, LLVM 19.1.7 produced two different optimized modules
in four runs on identical input from development commit `9200dcf`.
The first difference was the depth check in the allocation diagnostic
helper. One output compared the incoming depth with 512 and moved
the increment to the success branch. The other compared the incremented
depth with 513. Later inlining choices differed as well. Both C100
stages had emitted identical input to the optimizer.

The direct emitter now checks the incoming unsigned depth against 512.
A call from depth 511 can consume the final frame. A call from 512
or a malformed all-ones depth traps at the function span. This also
applies to the thin callback adapter and the C100 policies embedded
by the packer. [Boundary tests](../tools/test_seed_stream.py) inject
all three depths into the same program at O0 and O2.

To isolate the optimizer on the affected input, build the compiler at
`9200dcf`, then run the following with its unmodified source and LLVM
19.1.7. The second input changes only the guard. The comparison is a
reproduction experiment. The package gate still requires byte equality
of the actual emitted IR, optimized IR, object files and executables.

```sh
c100-ir --compiler <compiler/seed.c100 >original.ll
sed 's/icmp ule i32 %next, 512/icmp ult i32 %depth, 512/g' original.ll >guard.ll
for source in original guard; do
    for run in 1 2 3 4 5; do
        opt '-passes=default<O2>' -S -o - - <"$source.ll" | sha256sum
    done
done
```

The original input had SHA-256
`377deea5c7c0b5ba320011d7c6dfa4d66db1fc50b4cb5578c6067e5b86b9ba7f`.
Five runs on the changed input produced the same optimized IR digest
`e3d94276b0da45ffba44a74b7760bed3c22c164b0156798eb12ac0f70a77d69e`.
The original variability is intermittent. Repeated runs can agree.
