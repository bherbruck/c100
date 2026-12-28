# Editing a caller in a module with generic functions

This run compares [0.33](https://github.com/bherbruck/c100/commit/358a430)
and the [generic index and replay change](https://github.com/bherbruck/c100/commit/7fb9152).
Each synthetic module contains one edited caller, N wrappers and N
templates. Each wrapper instantiates a different template for an
`i32` argument. The caller changes the input to the first wrapper,
so the expected result alternates between 41 and 42. At N = 1,000,
the new driver rechecked one body and reused the checks of 2,000.
The original rechecked all 2,001. Both reused the 2,000 unchanged IR
bodies. Both built fresh specializations and applied the expansion limits.

Each cell shows the median and nearest-rank p95 in microseconds for
100 interpreter edits after ten warmups. The [driver](instance_replay.py)
runs the columns from left to right, twice per compiler. Each process
first checks the two results against clean builds. The timed interval
covers the in-memory source edit through the new answer, excluding disk
writes. See [all samples, peak memory, cold timings and file hashes](instance-results.json).

| Input | 0.33 first | Indexed first | Indexed second | 0.33 second |
| --- | ---: | ---: | ---: | ---: |
| 1 instance | 4 / 5 | 4 / 4 | 4 / 5 | 4 / 4 |
| 64 instances | 129 / 216 | 114 / 140 | 114 / 147 | 130 / 167 |
| 512 instances | 2,574 / 3,182 | 1,816 / 2,295 | 1,846 / 2,502 | 2,592 / 4,765 |
| 1,000 instances | 7,069 / 25,950 | 4,040 / 7,822 | 4,044 / 7,188 | 7,019 / 23,900 |
| Compiler digit predicate | 7,050 / 25,763 | 6,301 / 21,258 | 6,278 / 25,047 | 6,289 / 22,520 |
| Language server escapes | 1,990 / 6,820 | 1,942 / 2,197 | 1,943 / 5,997 | 1,959 / 2,179 |

The original driver scanned all previously discovered instances on
each instantiation. An initial attempt to reuse checks also searched
the old list linearly and regressed on larger inputs. The final change
indexes both lists by template and preserves insertion order separately.
The 1,000-instance median dropped about 43% in each pair. This experiment
does not isolate the effects of indexing and body replay. Many instances
of one template still share a search bucket. Large bodies still need
syntax cloning, substitution, resolution and fresh contract checks.

The two real edits use identical 0.33 sources with both drivers. Both
rechecked one body and reused 380 in the compiler and 80 in the language
server. Variation in the control runs and shared host activity limit what
we can infer from these timings, particularly p95.

## Reproduce

Build both commits in separate trees with `make CFLAGS='-O2 -g -Werror' all`.
This run used GCC 14.2 on Linux x86-64, an Intel Xeon Platinum 8573C and
logical CPU 0. Choose an available CPU and set `OLD` to the 0.33 tree.
Run from a checkout containing the benchmark script.

```sh
python3 bench/instance_replay.py --before "$OLD/build/c100" --source-root "$OLD" --cpu 0 --json build/instances.json
```
