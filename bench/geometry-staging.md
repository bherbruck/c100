# Public geometry calls and private staging

Keeping the canonical NaN selection in the floating type cut the
median CPU cost of a public 512-point transform by 5.0% and 5.9% in
two runs. **The call still costs 4.54× and 4.40× C17.** A one-point
call showed no improvement. Separating the costs shows why changing
only the checked loop cannot reach 2× here.

## Cost per call

The [driver](geometry_staging.py) calls the standalone compiler's
public `c100abi2_geometry_9_transform_vSdMd` export directly through
ctypes. The table gives median thread CPU microseconds per call,
including the ctypes boundary. The [C17 kernel](geometry.c) checks
lengths and uses disjoint caller arrays directly. The public C100
paths include range validation, mapping, private copies, execution,
publication and release.

| Points | Run | C17 | Public before | Public after | Mapping | Transfers | Serial before | Serial after |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 0.801 | 7.891 | 8.007 | 2.790 | 8.097 | 0.864 | 0.863 |
| 1 | 2 | 0.820 | 8.053 | 8.059 | 3.041 | 7.952 | 0.888 | 0.893 |
| 512 | 1 | 4.231 | 20.212 | 19.194 | 12.816 | 13.188 | 8.128 | 6.856 |
| 512 | 2 | 4.469 | 20.920 | 19.676 | 12.811 | 13.966 | 8.826 | 7.431 |

The last four columns come from separate temporary benchmark libraries.
The compiler never emits these variants for applications. Their times
overlap and cannot be added as phases.

* **Mapping** keeps the original validation, private allocation and
  release. It omits both the body invocation and the three transfers.
  One point charges 192 bytes on a demand-paged mapping, with no first
  write in this control. At 512 points, 1,548 source words and 1,542
  destination words charge 24,720 bytes. The wrapper requests
  `MAP_POPULATE` for these seven 4 KiB pages.
* **Transfers** also copies both arguments in and the unchanged mutable
  argument back out. The small call now incurs the first write to a
  fresh page. Both controls check status, untouched arrays and guards.
* **Serial** runs the entire computation with the same private copies
  and commit rule. It substitutes one preallocated 8 MiB array per
  module for the two mapping syscalls. This gives the optimizer more
  information about the storage. It also assumes a single caller, has
  no allocation failure and gives up per-call isolation. It estimates
  a cost under different assumptions and is unsafe for general use.

Validation with mapping alone exceeded twice the C17 time for both
sizes in both runs. The [current contract](../docs/seed-exports.md)
requires a fresh mapping even for empty views, returns −2 on denial
before any caller load, and releases storage on success or trap.
Reusing static storage or silently switching to the stack would break
those guarantees. An opt-in workspace interface would need exclusive
storage per active call, a lifetime covering publication and cleanup,
checks against every caller range including the result, and specified
capacity and error ordering before any input load. For example, a
second simultaneous transform would need a separate workspace. No
such interface is enabled here.

## Numerical and build effects

The only IR change for [geometry](geometry.c100) moves the bitcast
after the final floating selection in the inner loop. The unordered
test, branch weights, canonical quiet bits and arithmetic order stay
fixed. LLVM 19 removes transfers through integer registers and unrolls
the three-axis loop. At 512 points the new public call was faster in
27 and 30 of 41 paired rounds. At one point it won 21 and 15 rounds.

Linked text as reported by `size` grew from 1,297 to 1,596 bytes.
C17 used 1,649 bytes. The full O2 PIC object for [indexed mesh](mesh.c100)
was byte-identical across both compilers with 3,356 bytes of text.
The table gives median milliseconds across nine shuffled builds per
version after a warmup. CPU includes emission, optimization, code
generation and linking. Elapsed time varied sharply with other jobs
on this shared Xeon Platinum 8573C host.

| Run | CPU before | CPU after | Elapsed before | Elapsed after |
|---:|---:|---:|---:|---:|
| 1 | 132.779 | 129.886 | 1,169.340 | 1,250.334 |
| 2 | 119.233 | 125.064 | 217.773 | 212.761 |

The tables use `warm_pair` in the [raw samples](geometry-staging.json).
Both compiler executables were built with llc O0. Two earlier runs
in `installed_baseline` used the installed compiler for the original
and a warm O0 build for the change. They produced identical geometry
IR to the corresponding warm pair and measured 21.237 → 19.928 and
21.223 → 19.632 µs for 512 points. Their build times have the extra
variable of the compiler executable itself.

Each full kernel passed all 11 [oracle fixtures](geometry_oracle.py),
including cancellation, signed zeros, subnormals and NaN payloads.
The public and serial variants also passed two rollback cases with
malformed lengths. The [native ABI suite](../tools/test_seed_import_native.py)
checks both float widths on a last-element trap followed by successful
publication, together with control probes, aliasing and mapping failure.

## Reproduction

Use a compatible installed stream compiler as `seed`, LLVM 19.1.7,
GNU ld 2.44 and GCC 14.2 on Linux x86-64. The compiler source before
the change is identical at 3d6b627f and 5a40749e. The driver uses
`--c-api`, full LLVM O2, PIC code generation and `ld -shared -z defs`.
C17 uses O3 with fast math and contraction off. Select an available CPU.
Each round shuffles the variants and uses fresh guarded buffers per
batch of 120 singleton calls or 32 cloud calls. Three warmups precede
41 measured rounds. The samples include
per-call CPU and elapsed nanoseconds in that order, build samples in
microseconds, tool versions and SHA-256 digests.

~~~sh
set -e
seed=/absolute/path/to/bin/c100-ir
base="$PWD/build/geometry-staging"
mkdir -p "$base"
for rev in 3d6b627f ffc0d647
do
    git show "$rev:compiler/seed.c100" >"$base/seed.c100"
    "$seed" --compiler <"$base/seed.c100" >"$base/module.ll"
    llc -O=0 -filetype=obj -o "$base/module.o" - <"$base/module.ll"
    ld -static --build-id=none -e _start -o "$base/$rev" "$base/module.o"
    "$base/$rev" --c-api <bench/mesh.c100 >"$base/mesh.ll"
    opt '-passes=default<O2>' -S -o "$base/mesh.opt.ll" - <"$base/mesh.ll"
    llc -O=2 -relocation-model=pic -filetype=obj -o "$base/$rev.o" - <"$base/mesh.opt.ll"
done
cmp "$base/3d6b627f.o" "$base/ffc0d647.o"
for run in 1 2
do
    PYTHONPATH=tools python3 bench/geometry_staging.py \
        "$base/3d6b627f" "$base/ffc0d647" --cpu 2 \
        --rounds 41 --builds 9 --json "$base/run-$run.json"
done
~~~
