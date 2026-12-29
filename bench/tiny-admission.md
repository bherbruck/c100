# Experiment with admission checks for tiny matrix calls

**Keep the current compiler.** The [experimental policy](#experimental-patch)
saved about one nanosecond on the smallest matrix calls. It also slowed
two 100,000-byte sums by several microseconds in both runs. The empty
matrix still took over 3.5× the time of optimized C. The patch is for
reproduction only.

## Whole calls

Median thread CPU nanoseconds for the [matrix driver](frame_driver.c).
Each cell compares the standalone compiler at `ed2ee4c` with the
experiment, both using LLVM's default O2 passes and llc at O2.
The C reference uses Clang O2. Ratios use unrounded medians.

| Dimension | C | Combined before → trial | Split before → trial | Trial / C combined, split |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 3.58 | 14.50 → 13.89 | 13.89 → 12.66 | 3.87, 3.53 |
| 1 | 10.02 | 21.82 → 20.60 | 21.09 → 19.93 | 2.06, 1.99 |
| 4 | 88.97 | 115.66 → 109.06 | 112.73 → 110.53 | 1.23, 1.24 |
| 8 | 477.08 | 576.76 → 557.85 | 568.57 → 556.97 | 1.17, 1.17 |
| 32 | 22,926 | 25,977 → 25,997 | 25,310 → 25,910 | 1.13, 1.13 |
| 64 | 169,644 | 196,264 → 191,663 | 195,723 → 190,982 | 1.13, 1.13 |
| 96 | 540,618 | 641,006 → 642,705 | 640,385 → 637,940 | 1.19, 1.18 |

The [measurements](tiny-admission.json) contain all 31 randomized rounds
of the matrix comparison. Dimensions zero and one take two and three
input bytes respectively, with no output slice. Each process warms up
three times and then times 100,000 calls at those sizes. The trial won
18 of 31 combined rounds at zero and 26 of 31 at one. The combined
zero-dimension CPU P95 rose from 16.34 to 18.16 ns. Split at one is
too close to 2× to conclude that the target was met reliably.

Even a zero-dimension matrix goes through C100's scratch and pointer
checks, input staging, dispatch and result publication. The C driver
calls the dispatcher directly. These timings include that difference.
They do not isolate the cost of any single check.

## What changed

The trial defers the output charge until a nonempty destination needs
it. Checking `n < cells` already guarantees a positive remaining budget
for an empty destination. For scratch and nonempty input and output,
it checks `p <= maximum - width` before computing the exclusive end as
`maximum - (maximum - width - p)`. This equals `p + width` without any
subtraction underflow. In the combined x86-64 object LLVM 19 used
one addition and its carry flag for each range where the old code
separately checked the limit and the addition.

The packer checks the ordered sequence of twenty arithmetic guards
in the trial. The shipping policy has fourteen. Both reject invalid
ranges before accessing caller memory. The [integer interval oracle](../tools/test_buffer_ranges.py)
matched the exact returned scratch budget in 51,416 cases on x86-64
at llc O0, llc O2 and full O2. The [physical buffer tests](../tools/test_seed_transform_native.py)
also passed on x86-64 and emulated AArch64 at all three levels for
staging, read-only bytes, trap recovery, output publication and the
three benchmark layouts.

## Workload and build controls

The [six-workload comparison](transform.py) ran twice. Each run tested
all 18 workload and layout pairs under both LLVM pipelines. All trial
thread CPU medians were within 2× their C control. The first run peaked
at 1.62× with llc alone and 1.22× with full O2. Both runs used identical
object hashes. Full O2 byte sum medians in microseconds show why the
tiny improvements do not justify a change.

| Layout | 11 rounds before → trial | 17 rounds before → trial |
| --- | ---: | ---: |
| Original | 10.50 → 14.72 | 11.64 → 13.70 |
| Combined | 8.84 → 8.67 | 8.67 → 8.45 |
| Split | 10.28 → 13.16 | 9.92 → 12.19 |

Combined byte sum with llc alone improved from 11.58 to 8.77 µs and
from 11.56 to 8.23 µs. The entry change also moved the reduction
loops and changed register allocation. The [placement study](placement.md)
shows why the entry arithmetic alone cannot explain the whole effect.

Other jobs shared this host. Combined gcds elapsed medians reached
2.07× C for llc and 2.17× for full O2, then 1.05× and 1.02× on repeat.
The second run instead reached 3.39× and 3.42× C for combined and split
llc Fibonacci. Combined versus split medians stayed within 2× on both
clocks in both runs.

Three timed builds followed one warmup in the first run. Values below
are object text bytes and median child CPU milliseconds. Every C100
object had zero undefined symbols. The second run used a single timed
build to repeat runtime checks. The JSON includes first-run object and
build summaries, control medians from both runs and individual full O2
byte sum CPU samples.

| Layout | Pipeline | Text before → trial | CPU ms before → trial |
| --- | --- | ---: | ---: |
| Original | llc | 5,008 → 5,104 | 85.58 → 88.60 |
| Original | Full O2 | 2,536 → 2,440 | 156.29 → 150.19 |
| Combined | llc | 4,000 → 4,096 | 73.57 → 78.74 |
| Combined | Full O2 | 2,776 → 2,552 | 156.80 → 145.19 |
| Split | llc | 4,496 → 4,592 | 84.33 → 82.38 |
| Split | Full O2 | 2,680 → 2,568 | 161.66 → 162.27 |

## Reproduce

Run from the repository root with the optimized `4b12241` compiler from
the [fill study](fills.md#reproduce) as `seed` and the same stage-zero
control as `zero`. This study used CPU 3 on a shared Xeon Platinum 8573C,
LLVM and Clang 19.1.7, GNU ld 2.44 and GCC 14.2. The following commands
keep the experiment under `build/`. Each compiler is built from source
twice to incorporate the embedded policies, then checks for identical IR.

```sh
set -eu
study=build/tiny-admission
mkdir -p "$study/tools"
git show ed2ee4c:compiler/seed.c100 >"$study/before.c100"
git show ed2ee4c:tools/pack-ir.c100 >"$study/tools/pack-ir.c100"
awk '/^~~~diff$/{copy=1;next} /^~~~$/{copy=0} copy' bench/tiny-admission.md >"$study/admission.patch"
git apply --directory="$study" "$study/admission.patch"
compile_study_tool() {
    "$1" --compiler <"$2" >"$study/seed.ll"
    llc -filetype=obj -O="$3" -o "$study/seed.o" - <"$study/seed.ll"
    ld -static -e _start --build-id=none --fatal-warnings -o "$4" "$study/seed.o"
}
build_study_compiler() {
    compile_study_tool "$1" "$2.c100" 2 "$study/intermediate"
    compile_study_tool "$study/intermediate" "$2.c100" 2 "$2"
    "$2" --compiler <"$2.c100" | cmp - "$study/seed.ll"
}
build_study_compiler "$seed" "$study/before"
compile_study_tool "$study/before" "$study/tools/pack-ir.c100" 0 "$study/pack"
pack_study_policy() {
    (printf '%s' "$1"; cat "$2"; printf '\000'; cat "$study/seed.ll"; printf '\000END1') |
        "$study/pack" --archive
}
pack_study_policy PKE1 "$study/before.c100" >"$study/trial.c100"
pack_study_policy PKC1 "$study/trial.c100"
build_study_compiler "$study/before" "$study/trial"
nice -n 3 python3 bench/admission.py --before "$study/before" "$study/trial" \
    --rounds 31 --cpu 3 --json "$study/matrix.json"
for rounds in 11 17
do
    builds=3
    if [ "$rounds" = 17 ]; then builds=1; fi
    nice -n 3 python3 bench/transform.py --zero "$zero" --before "$study/before" \
        --after "$study/trial" --cpu 3 --rounds "$rounds" --build-rounds "$builds" \
        --json "$study/controls-$rounds.json"
done
```

## Experimental patch

~~~diff
diff --git a/tools/pack-ir.c100 b/tools/pack-ir.c100
index 8eba2d4..2225309 100644
--- a/tools/pack-ir.c100
+++ b/tools/pack-ir.c100
@@ -889,3 +889,2 @@ isize startEndpoint(usize kind,usize address,usize width,OpenEndpoint create,
     usize room=cells-n;
-    if (m>=room) { return 0; }
     usize bytes=cells*8;
@@ -893,4 +892,8 @@ isize startEndpoint(usize kind,usize address,usize width,OpenEndpoint create,
     if (scratch==0 || scratch%8!=0 || scratch>maximum-bytes) { return 0; }
+    // Reuse each checked upper limit in the endpoint calculation.
+    // Under p <= maximum-width, maximum-(maximum-width-p) equals
+    // p+width. Both subtractions fit. LLVM can combine the explicit
+    // check and checked arithmetic without assuming a valid pointer.
+    usize areaEnd=maximum-(maximum-bytes-scratch);
     if (resultPtr==0 || resultPtr%4!=0 || resultPtr>maximum-4) { return 0; }
-    usize areaEnd=scratch+bytes;
     usize resultEnd=resultPtr+4;
@@ -901,3 +904,3 @@ isize startEndpoint(usize kind,usize address,usize width,OpenEndpoint create,
         if (src==0 || src>maximum-n) { return 0; }
-        srcEnd=src+n;
+        srcEnd=maximum-(maximum-n-src);
         if (src<areaEnd && scratch<srcEnd) { return 0; }
@@ -905,5 +908,8 @@ isize startEndpoint(usize kind,usize address,usize width,OpenEndpoint create,
     }
+    // The destination needs no address check or scratch when empty.
     if (m!=0) {
+        if (m>=room) { return 0; }
+        room=room-m;
         if (dst==0 || dst>maximum-m) { return 0; }
-        usize dstEnd=dst+m;
+        usize dstEnd=maximum-(maximum-m-dst);
         if (dst<areaEnd && scratch<dstEnd) { return 0; }
@@ -912,3 +918,3 @@ isize startEndpoint(usize kind,usize address,usize width,OpenEndpoint create,
     }
-    return room-m;
+    return room;
 }
@@ -1851,3 +1857,3 @@ i32 exportGuard(i32 branch,i32 label,i32 call,i32 index,i32 policyIndex) {
     const i32[10] codes=[11,1,1,1,2,1,1,1,1,9];
-    const i32[14] admission=[11,1,1,2,1,2,1,1,1,1,1,1,1,1];
+    const i32[20] admission=[11,1,1,2,1,1,1,1,2,1,1,1,1,1,1,1,1,1,1,1];
     const i32[27] diagnostic=[11,6,6,1,6,2,1,9,2,1,1,6,1,6,1,6,1,6,1,6,1,6,1,1,6,6,1];
@@ -1857,3 +1863,3 @@ i32 exportGuard(i32 branch,i32 label,i32 call,i32 index,i32 policyIndex) {
         if (policyIndex==44) {
-            if (index>=14 || policyNumber(p)!=admission[cast<usize>(index)]) { return 0; }
+            if (index>=20 || policyNumber(p)!=admission[cast<usize>(index)]) { return 0; }
         } else {
@@ -2053,3 +2059,3 @@ i32 policyBytes(i32 p,i32 policy) {
         if (index==37 && (guards!=2 || calls!=6)) { return -1; }
-        if (index==44 && guards!=14) { return -1; }
+        if (index==44 && guards!=20) { return -1; }
         if (index==47 && guards!=27) { return -1; }
~~~
