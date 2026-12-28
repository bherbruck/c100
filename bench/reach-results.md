# Paired dispatch measurements

INTEL(R) XEON(R) PLATINUM 8573C, logical CPU 2, Linux-6.18.64-x86_64-with-glibc2.41.
Debian clang version 19.1.7 (3+b1), gcc (Debian 14.2.0-19) 14.2.0.

21 randomized rounds per workload with three warmups per process.
Times are medians in µs per call. The p95 column uses nearest rank on process means.
Ratios use medians. Every return and complete output buffer matched the independent oracle.
See [method and commands](combined.md).

Both C100 sources append the unused helper `u8 spare(){u8[2] pair=[4,5];return pair[1];}`.

## before

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1424.227 | 1744.781 | 1785.501 | 2034.666 | 0.98× | 1.23× | 317811 |
| sieve | 312.667 | 2425.539 | 428.874 | 2786.162 | 5.66× | 7.76× | 9592 |
| insertion | 840.371 | 10708.927 | 595.677 | 11241.142 | 17.98× | 12.74× | 131 |
| sum | 8.303 | 641.177 | 71.512 | 950.153 | 8.97× | 77.22× | 12781826 |
| gcds | 4883.462 | 4979.495 | 4839.190 | 6450.978 | 1.03× | 1.02× | 1750000 |
| square | 301.796 | 10888.489 | 1601.467 | 16274.769 | 6.80× | 36.08× | 145699913 |

## after

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1424.227 | 1772.918 | 1767.094 | 1884.374 | 1.00× | 1.24× | 317811 |
| sieve | 312.667 | 305.309 | 317.587 | 329.954 | 0.96× | 0.98× | 9592 |
| insertion | 840.371 | 605.638 | 596.317 | 667.437 | 1.02× | 0.72× | 131 |
| sum | 8.303 | 6.263 | 5.963 | 10.450 | 1.05× | 0.75× | 12781826 |
| gcds | 4883.462 | 4747.009 | 4792.676 | 5523.348 | 0.99× | 0.97× | 1750000 |
| square | 301.796 | 494.028 | 504.791 | 914.791 | 0.98× | 1.64× | 145699913 |

## Speedup from before to after

| Workload | Combined | Split |
| --- | ---: | ---: |
| fib28 | 0.98× | 1.01× |
| sieve | 7.94× | 1.35× |
| insertion | 17.68× | 1.00× |
| sum | 102.38× | 11.99× |
| gcds | 1.05× | 1.01× |
| square | 22.04× | 3.17× |

## Build measurements

7 timed builds per object after one warmup. All objects had empty nm -u output.
The last five columns count static text relocations.

| Object | Median ms | Object bytes | Text bytes | rt_enter | c100_reserve | rt_cast | rt_fail | c100_move |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C | 92.938 | 2720 | 1188 | 0 | 0 | 0 | 0 | 0 |
| before/combined | 385.787 | 10832 | 8494 | 2 | 0 | 0 | 13 | 0 |
| before/split | 305.958 | 8320 | 5198 | 7 | 0 | 0 | 19 | 0 |
| after/combined | 278.234 | 7344 | 5119 | 0 | 2 | 0 | 10 | 0 |
| after/split | 291.392 | 9328 | 6287 | 0 | 7 | 0 | 14 | 0 |
