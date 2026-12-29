# Checking buffer ranges at entry

The [runtime](../runtime/core.c) now compares the scratch and result
ranges first. Both must be present and aligned. The byte slices can be
empty. A nonempty slice is checked against both fixed ranges, and the
output is also checked against the input. Unsigned end overflow rejects
a range before use. The scratch budget must still leave at least one
cell after both slices. The call ABI and staging copies are unchanged.

The [range test](../tools/test_buffer_ranges.py) sorts intervals using
unbounded integers. It checks 51,416 cases per optimization level,
including adjacent addresses, zero lengths and LP64 limits. The
[standalone test](../tools/test_seed_transform_native.py) also runs
those cases against the packed integer policy and checks the exact
remaining scratch budget. Synthetic addresses never reach a load or
store.
[Transform tests](../tools/test_transform.py) exercise real storage and
trap rollback. A host still needs to provide accessible storage.

## Measurement

Both trees used the same 0.39 driver from c2bcbeb. Only the runtime
beside the driver changed. Clang 19 built the freestanding object and
GCC 14 linked the driver on Linux x86-64. The randomized comparison
used 31 rounds on CPU 3. Other jobs were running. Thread CPU time
excludes time spent waiting to be scheduled.

| Input / output bytes | Before CPU ns | After CPU ns |
| --- | ---: | ---: |
| 0 / 0 | 20.31 | 18.83 |
| 1 / 0 | 25.7 | 24.37 |
| 2 / 0 | 26.12 | 25.01 |
| 3 / 0 | 27.61 | 25.37 |
| 7 / 7 | 42.67 | 39.64 |
| 15 / 15 | 44.8 | 42.64 |
| 16 / 16 | 37.83 | 35.13 |
| 31 / 31 | 49.54 | 46.45 |
| 33 / 32 | 39.12 | 36.26 |
| 64 / 64 | 39.91 | 37.69 |
| 128 / 128 | 43.36 | 42.44 |
| 254 / 250 | 61.0 | 60.07 |
| 512 / 512 | 72.54 | 76.23 |
| 1000 / 0 | 50.47 | 55.62 |
| 2048 / 2048 | 205.79 | 237.07 |
| 65536 / 65536 | 8081.81 | 8019.4 |
| 100000 / 0 | 4180.67 | 4216.43 |

In the [boundary sample](validation-staging.json) text shrank from
2,879 to 2,717 bytes with zero undefined symbols. The median of seven
builds after warmup was 406.6 ms before and 352.9 ms after. CPU medians
improved through 128 bytes. Several larger calls regressed, including
1,000 input bytes from 50.5 to 55.6 ns. At 2,048 bytes in each direction
the increase was 15%. Staging work grows with byte count while the
number of range checks stays fixed. These measurements do not isolate
the effects of code placement or machine load on the larger copies.

The [matrix sweep](validation-frame.json) measures whole-call wall time.
For dimension zero the combined median moved from 24.96 to 23.17 ns
against 3.53 ns in C. For dimension one it moved from 37.66 to 38.72 ns
against 10.23 ns. Both remain outside the 2× target. Validation, the
trap continuation and transactional staging still have fixed costs.
Dimensions 4 through 128 were within 2× C and every measured dimension
was within 2× split. Absolute wall times varied under load.

## Reproduce

Build c2bcbeb in a separate worktree and set OLD to its absolute
directory. Use a permitted CPU number in both commands. To isolate the
runtime change, copy the old driver into the new tree as shown.

```sh
mkdir -p build
cp "$OLD/build/c100" build/range-driver
python3 bench/staging.py --compiler build/range-driver --cpu 3 --before "$OLD/build/c100" --json build/staging.json
python3 bench/frame_cost.py --compiler build/range-driver --cpu 3 --before "$OLD/build/c100" --json build/frame.json
python3 tools/test_buffer_ranges.py
```
