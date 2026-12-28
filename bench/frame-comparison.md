# Paired dispatch measurements

INTEL(R) XEON(R) PLATINUM 8573C, logical CPU 2, Linux-6.18.64-x86_64-with-glibc2.41.
Debian clang version 19.1.7 (3+b1), gcc (Debian 14.2.0-19) 14.2.0.

21 randomized rounds per workload with three warmups per process.
Times are medians in µs per call. The p95 column uses nearest rank on process means.
Ratios use medians. Every return and complete output buffer matched the independent oracle.
See [method and commands](combined.md).

## before

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1087.006 | 1087.108 | 1081.253 | 1200.020 | 1.01× | 1.00× | 317811 |
| sieve | 229.618 | 233.454 | 237.775 | 241.889 | 0.98× | 1.02× | 9592 |
| insertion | 546.386 | 474.164 | 468.814 | 531.870 | 1.01× | 0.87× | 131 |
| sum | 7.921 | 5.831 | 5.807 | 6.648 | 1.00× | 0.74× | 12781826 |
| gcds | 4734.059 | 4647.685 | 4639.917 | 4774.698 | 1.00× | 0.98× | 1750000 |
| square | 269.825 | 415.326 | 408.418 | 452.130 | 1.02× | 1.54× | 145699913 |

## after

| Workload | C | Combined | Split | Combined p95 | Combined / split | Combined / C | Result |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| fib28 | 1087.006 | 1078.492 | 1083.984 | 1102.122 | 0.99× | 0.99× | 317811 |
| sieve | 229.618 | 224.664 | 241.000 | 251.990 | 0.93× | 0.98× | 9592 |
| insertion | 546.386 | 461.016 | 460.989 | 490.625 | 1.00× | 0.84× | 131 |
| sum | 7.921 | 5.808 | 5.804 | 6.205 | 1.00× | 0.73× | 12781826 |
| gcds | 4734.059 | 4623.695 | 4630.415 | 4813.487 | 1.00× | 0.98× | 1750000 |
| square | 269.825 | 383.068 | 400.582 | 453.623 | 0.96× | 1.42× | 145699913 |

## Speedup from before to after

| Workload | Combined | Split |
| --- | ---: | ---: |
| fib28 | 1.01× | 1.00× |
| sieve | 1.04× | 0.99× |
| insertion | 1.03× | 1.02× |
| sum | 1.00× | 1.00× |
| gcds | 1.01× | 1.00× |
| square | 1.08× | 1.02× |

## Build measurements

7 timed builds per object after one warmup. All objects had empty nm -u output.
The last five columns count static text relocations.

| Object | Median ms | Object bytes | Text bytes | rt_enter | c100_reserve | rt_cast | rt_fail | c100_move |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| C | 50.568 | 2720 | 1188 | 0 | 0 | 0 | 0 | 0 |
| before/combined | 174.628 | 7176 | 4991 | 2 | 0 | 0 | 10 | 0 |
| before/split | 183.478 | 9096 | 6095 | 7 | 0 | 0 | 14 | 0 |
| after/combined | 175.692 | 7344 | 5119 | 0 | 2 | 0 | 10 | 0 |
| after/split | 181.192 | 9328 | 6287 | 0 | 7 | 0 | 14 | 0 |
