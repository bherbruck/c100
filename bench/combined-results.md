# Paired dispatch measurements

INTEL(R) XEON(R) PLATINUM 8573C, logical CPU 3, Linux-6.18.64-x86_64-with-glibc2.41.
Debian clang version 19.1.7 (3+b1), gcc (Debian 14.2.0-19) 14.2.0.

31 randomized rounds per workload with three warmups per process.
Times are medians in µs per call. The p95 column uses nearest rank on process means.
Ratios use medians. Every return and complete output buffer matched the independent oracle.
See [method and commands](combined.md).

## before

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1079.075 | 1106.880 | 1109.917 | 1336.264 | 1.00× | 1.03× | 317811 |
| sieve | 233.589 | 1512.074 | 249.784 | 1695.263 | 6.05× | 6.47× | 9592 |
| insertion | 556.380 | 7969.378 | 474.170 | 9103.325 | 16.81× | 14.32× | 131 |
| sum | 8.007 | 489.779 | 5.884 | 509.186 | 83.24× | 61.17× | 12781826 |
| gcds | 4926.156 | 5147.120 | 4720.971 | 6025.365 | 1.09× | 1.04× | 1750000 |
| square | 280.342 | 8604.255 | 400.015 | 11031.936 | 21.51× | 30.69× | 145699913 |

## after

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1079.075 | 1093.381 | 1132.692 | 1247.497 | 0.97× | 1.01× | 317811 |
| sieve | 233.589 | 238.491 | 247.111 | 290.888 | 0.97× | 1.02× | 9592 |
| insertion | 556.380 | 477.885 | 474.897 | 574.516 | 1.01× | 0.86× | 131 |
| sum | 8.007 | 5.918 | 5.847 | 7.043 | 1.01× | 0.74× | 12781826 |
| gcds | 4926.156 | 4706.622 | 4694.731 | 5364.820 | 1.00× | 0.96× | 1750000 |
| square | 280.342 | 407.399 | 398.701 | 525.331 | 1.02× | 1.45× | 145699913 |

## Speedup from before to after

| Workload | Combined | Split |
| --- | ---: | ---: |
| fib28 | 1.01× | 0.98× |
| sieve | 6.34× | 1.01× |
| insertion | 16.68× | 1.00× |
| sum | 82.76× | 1.01× |
| gcds | 1.09× | 1.01× |
| square | 21.12× | 1.00× |

## Build measurements

11 timed builds per object after one warmup. All objects had empty nm -u output.
The last four columns count static text relocations.

| Object | Median ms | Object bytes | Text bytes | rt_enter | rt_cast | rt_fail | c100_move |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C | 50.859 | 2720 | 1188 | 0 | 0 | 0 | 0 |
| before/combined | 233.629 | 11008 | 8719 | 2 | 0 | 11 | 0 |
| before/split | 184.091 | 9096 | 6095 | 7 | 0 | 14 | 0 |
| after/combined | 181.799 | 7176 | 4991 | 2 | 0 | 10 | 0 |
| after/split | 184.318 | 9096 | 6095 | 7 | 0 | 14 | 0 |
