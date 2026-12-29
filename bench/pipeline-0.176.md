# Integer workload regression check for 0.176

The 0.176 standalone compiler stayed within **1.30× of optimized C17**
for each of the 18 full O2 medians in these integer workloads, both
elapsed and thread CPU time. The slowest ratio was the 96×96 matrix
square in the issue 3 layout. Both [0.175](pipeline-0.175.json) and
[0.176](pipeline-0.176.json) emitted byte-identical LLVM input and
matching objects for each layout and pipeline. No full O2 object had
undefined symbols. Timing differences between those identical binaries
show run-to-run variation. The [floating-point measurements](fp-controls.md)
exercise different code and include separate public API costs.

| Layout | 0.175 / C | 0.176 / C | Worst 0.176 / C | 0.176 object text | Build CPU, ms, 0.175 → 0.176 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Issue 3 kernels | 0.991× | 1.034× | 1.297× | 2,520 B | 210.5 → 212.9 |
| Issue 4 combined | 0.974× | 0.972× | 1.129× | 2,616 B | 208.0 → 207.5 |
| Issue 4 split | 0.972× | 0.969× | 1.112× | 2,616 B | 219.9 → 221.6 |

The first two ratios are geometric means of six median thread CPU
ratios. The third is the largest individual CPU ratio in that row.
The two runs were sequential on the same busy Linux host, pinned to
CPU 3 on a Xeon Platinum 8573C, using LLVM and Clang 19.1.7. Each run
shuffled implementations across 31 timed rounds. Build times are
median child CPU across five measured builds. Input, initial output
and final output checks remain active. In particular, the 0.176 full
O2 byte sums took 8.745 µs combined and 8.656 µs split.

To repeat, use the same benchmark checkout at `83970062` for both
runs. Point `TREE` to a built checkout at `0046578e` for 0.175, then
`83970062` for 0.176. Save separate reports and choose an available CPU.

```sh
python3 bench/pipeline.py --cli "$TREE/build/c100-ir-linux-x86_64/bin/c100" \
  --zero "$TREE/build/c100" --compiler-revision "$(git -C "$TREE" rev-parse HEAD)" \
  --cpu 3 --rounds 31 --build-rounds 5 --edit-rounds 3 --json "$REPORT"
```
