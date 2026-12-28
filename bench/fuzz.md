# Scalar fuzz planning in C100

The [paired driver](fuzz.py) runs the same checked midpoint source
with seed 1. Both drivers run from their own installations with PATH
empty. The baseline is cbd1993. Both drivers used the same C build flags on the
two branches before the 0.41 version change. Both report 0.40.
Each pair must emit byte-identical JSON.

Median process times on Linux x86-64 CPU 2, including startup, planner
loading and report generation. Each size uses one warmup and eleven
randomized rounds. Other builds ran concurrently. Child CPU time sums
user and system time. Elapsed time includes scheduling delays.

| Cases | Before CPU ms | After CPU ms | Before elapsed ms | After elapsed ms |
| ---: | ---: | ---: | ---: | ---: |
| 49 | 1.791 | 4.497 | 4.732 | 10.690 |
| 1,000 | 1.986 | 4.785 | 6.846 | 10.250 |
| 1,000,000 | 233.401 | 230.008 | 351.630 | 320.450 |

Loading the C100 planner and executing the 49 boundary cases costs
about 2.7 ms more CPU for short campaigns. At one million samples the
CPU medians were within 2%. The adapter batches at most 256 trials and
returns control on the first corpus change or failure. The million-case
report had 499,980 accepted and 500,020 rejected samples. See the
[raw samples](fuzz-results.json).

Build cbd1993 in a separate worktree and set OLD to its absolute path.
Use a CPU from the available affinity mask.

```sh
python3 tools/test_fuzz_campaign.py build/c100 --before "$OLD/build/c100"
python3 bench/fuzz.py --cpu 2 --before "$OLD/build/c100" --json build/fuzz.json
```
