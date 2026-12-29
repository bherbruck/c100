# Serial indexed triangle meshes

This is a correctness fixture for [issue 8](https://github.com/bherbruck/c100/issues/8).
Run from a checkout with Python 3.10+, an installed Linux x86-64 C100 CLI,
GNU ld and matching LLVM llc and opt. Substitute your installation for
`bin/c100`. These commands require no C frontend or compiler sources.

```sh
python3 bench/mesh.py --standalone bin/c100 --standalone-only --fixtures packets
bin/c100 build bench/mesh_run.c100 --linux-loopback --opt 2 -o mesh
./mesh --input-file packets/grid64.mesh
```

The runner checks O0, code generation at O2 and full LLVM O2. Omit
`--standalone-only` to also build the separate [C17 and C++20](mesh.c)
and [Rust](mesh.rs) controls. Override the latter tools with `CC`, `CXX`
and `RUSTC`. They run the same serial algorithm on the identical files.
Missing controls are reported. A failed build or check fails the command.
Use `--output FILE` for JSON and optionally identify the installation
with `--compiler-revision REV`. The [recorded run](mesh-results.json)
includes input and source hashes, flags, statuses and worst errors.
[Serial measurements over borrowed views](mesh-views.md) cover larger
meshes. The [edit trial](#an-edit-through-the-first-validated-result)
uses this file adapter. Parallel execution remains open.

## Public buffer path

The [driver](mesh_run.c100) uses only the [read-only file grant](../docs/seed-platform.md).
It opens no sockets. It reads ordinary little-endian bytes in blocks of
up to 128, handles short reads and decodes into local arrays.
The [C100 kernel](mesh.c100) accepts typed views directly.
This works without embedding data in the source, appending LLVM IR,
using a foreign adapter or generating one assertion per output.

A packet begins with two u32 counts V and F. Next come V xyz triples
of binary64 coordinates and F triples of zero-based u32 vertex indices.
The success trailer contains F binary64 quadruples (unit normal xyz,
area), then total area, xyz minima and xyz maxima. Expected words are
read only after the kernel finishes. Inputs are shared. Each face gets
an exclusive four-word output view. Area is summed in triangle order.
Bounds visit every vertex, even unused ones, in file order. The first
value wins ties. An output starts as a NaN sentinel. Rejections from
the kernel must leave all outputs unchanged. Unused slots must also
remain unchanged on success.

The driver exits 0 only after verifying every output bit and EOF.
Exit 1 indicates input failure or trailing data, 3 insufficient capacity,
4 invalid index, 5 empty vertex table or malformed shape, 6 nonfinite
or out-of-domain coordinates, 7 a missing or wrong face word and 8
a missing or wrong summary word. Both an out-of-range final index
and a first index of UINT32_MAX are rejected before writes.
The runner also corrupts individual words of the final normal, area,
total and bounds, truncates packets and appends an extra byte.

## Expected results and limits

The [oracle](mesh.py) generates the expectation before each build.
The strict binary64 calculation divides the oriented cross product
by its largest absolute component. It uses seven Newton steps from 1
for the square root on [1, 3]. A zero cross product produces four
positive zeros. This scaling protects the norm calculation, while
the cross product itself can still lose precision or underflow.
Coordinates above 1e100 in magnitude are outside the fixture domain.

Independently, the oracle converts each stored input exactly to Decimal,
computes the unscaled cross product and square root at 80 digits, and
rounds each answer to binary64 for comparison. The allowed relative
error is 1e-13, with exact zero required for zero references. Every
implementation must then match the strict output bits, including signed
zero. This is a fixture tolerance, with no claim for arbitrary meshes.

The five supported cases have 2, 4, 8, 32 and 64 faces. They exercise
reversed winding, repeated and collinear vertices, cancellation, scales
from 1e-80 to 1e80, and two nonplanar grids. The 475 output checks per
build cover 110 faces and five summaries. The largest relative error
was 2.095e-16 in normal y on face 20 of grid32, tied on face 36 of
grid64. Face IDs start at zero.

The measured contiguous driver uses arrays of up to 256 cells. It fits
85 xyz vertices, 64 output quadruples and a separate summary. The
[current compiler limit](../compiler/README.md) is 1,024 cells per array.
The driver and these measurements still use the original sizes.
The complete flat grid8192 packet contains 4,225 vertices and 8,192
triangles. This C100 file adapter returns status 3. The three controls
use dynamic buffers and check its additional 32,775 words. The
[public ABI 2 comparison](mesh-views.md) supplies contiguous borrowed
buffers to the same C100 kernel and verifies the full grid8192 packet.

## An edit through the first validated result

Run the standalone compiler on the 64-face fixture with LLVM 19.1.7.
The [driver](mesh_edit.py) reverses all three components of the normal
in the imported kernel, then restores them. Each edit atomically replaces
the source, builds the application and runs it against the corresponding
263-word reference. After timing, it requires the opposite reference to
fail. Before timing, a rejected edit must leave a working, byte-identical
executable. Input generation, high-precision evaluation and this extra
validation are outside the interval.

```sh
taskset -c 3 python3 bench/mesh_edit.py --standalone bin/c100 --pairs 12 --output edits.json
```

[Raw observations](mesh-edit.json) on Linux x86-64 at `594ff92` include one
untimed warmup pair followed by 24 measured edits per setting. Each row
is in milliseconds. P95 uses nearest rank. The phases have independent
medians. Run includes process startup, input, computation and checking.

| Mode | Edit to result median | P95 | Build median | Build child CPU median | Run median |
| --- | ---: | ---: | ---: | ---: | ---: |
| O0 | 258.68 | 360.13 | 254.96 | 125.44 | 1.95 |
| Full O2 | 717.42 | 1271.73 | 716.49 | 678.89 | 1.86 |

The standalone live profile does not yet cover floating-point loopback
applications. Every edit here requires a full build. Compilation and
linking account for nearly the entire wait. Other builds shared the
machine, especially during O0. The child CPU measurements help show
how much wall time can vary with scheduling. These observations do not
establish a compute speedup or steady-state kernel throughput.
