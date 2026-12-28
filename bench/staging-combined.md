# Paired dispatch measurements

INTEL(R) XEON(R) PLATINUM 8573C, logical CPU 3, Linux-6.18.64-x86_64-with-glibc2.41.
Debian clang version 19.1.7 (3+b1), gcc (Debian 14.2.0-19) 14.2.0.

21 randomized rounds per workload with three warmups per process.
Times are medians in µs per call. The p95 column uses nearest rank on process means.
Ratios use medians. Every return and complete output buffer matched the independent oracle.
See [method and commands](combined.md).

## before

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1378.273 | 1740.559 | 1739.663 | 5494.076 | 1.00× | 1.26× | 317811 |
| sieve | 316.450 | 317.646 | 336.193 | 2203.399 | 0.94× | 1.00× | 9592 |
| insertion | 917.345 | 631.288 | 632.138 | 4282.041 | 1.00× | 0.69× | 131 |
| sum | 14.140 | 9.898 | 10.459 | 12.401 | 0.95× | 0.70× | 12781826 |
| gcds | 5331.924 | 5166.465 | 5253.857 | 11549.266 | 0.98× | 0.97× | 1750000 |
| square | 551.890 | 579.262 | 579.810 | 640.030 | 1.00× | 1.05× | 145699913 |

## after

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1378.273 | 1740.647 | 1755.868 | 4740.303 | 0.99× | 1.26× | 317811 |
| sieve | 316.450 | 311.213 | 320.708 | 350.286 | 0.97× | 0.98× | 9592 |
| insertion | 917.345 | 628.771 | 653.503 | 3572.866 | 0.96× | 0.69× | 131 |
| sum | 14.140 | 9.916 | 10.236 | 12.037 | 0.97× | 0.70× | 12781826 |
| gcds | 5331.924 | 5171.976 | 5376.429 | 11405.964 | 0.96× | 0.97× | 1750000 |
| square | 551.890 | 581.309 | 598.880 | 635.047 | 0.97× | 1.05× | 145699913 |

## Speedup from before to after

| Workload | Combined | Split |
| --- | ---: | ---: |
| fib28 | 1.00× | 0.99× |
| sieve | 1.02× | 1.05× |
| insertion | 1.00× | 0.97× |
| sum | 1.00× | 1.02× |
| gcds | 1.00× | 0.98× |
| square | 1.00× | 0.97× |

## Build measurements

7 timed builds per object after one warmup. All objects had empty nm -u output.
The last five columns count static text relocations.

| Object | Median ms | Object bytes | Text bytes | rt_enter | c100_reserve | rt_cast | rt_fail | c100_move |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C | 106.187 | 2720 | 1188 | 0 | 0 | 0 | 0 | 0 |
| before/combined | 383.658 | 7344 | 5119 | 0 | 2 | 0 | 10 | 0 |
| before/split | 402.828 | 9328 | 6287 | 0 | 7 | 0 | 14 | 0 |
| after/combined | 393.153 | 6976 | 4751 | 0 | 2 | 0 | 10 | 0 |
| after/split | 410.026 | 8960 | 5919 | 0 | 7 | 0 | 14 | 0 |
