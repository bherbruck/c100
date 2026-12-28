# Incremental analysis in a module with a generic call

Median / nearest-rank p95 wall time in milliseconds over 50 saves after five warm-ups per row. Counts show maximum rechecks and minimum reuses. Each save atomically replaces a source file. The timer starts before writing it and ends at the decoded reload reply or the first verified interpreter result.

| Functions | Edit | Save to reload | Save to value | Checked | Reused |
| --- | --- | --- | --- | --- | --- |
| 100 | body | 0.543 / 0.944 | 0.595 / 1.015 | 3 | 97 |
| 100 | header | 0.660 / 0.996 | 0.716 / 1.054 | 4 | 96 |
| 100 | template | 0.606 / 0.878 | 0.674 / 1.010 | 2 | 98 |
| 1000 | body | 2.332 / 4.018 | 2.401 / 4.444 | 3 | 997 |
| 1000 | header | 2.337 / 3.759 | 2.470 / 5.384 | 4 | 996 |
| 1000 | template | 2.459 / 3.196 | 2.491 / 3.219 | 2 | 998 |
| 10000 | body | 14.262 / 15.861 | 14.319 / 15.885 | 3 | 9997 |
| 10000 | header | 17.299 / 20.593 | 17.431 / 20.953 | 4 | 9996 |
| 10000 | template | 14.099 / 16.870 | 14.121 / 16.965 | 2 | 9998 |

The body edit changes a leaf result. The header edit adds or removes an inline parameter comment. The template edit changes the return expression in a generic identity function with one concrete instance. The test calls a function that consumes both paths after every edit and checks the result and revision. Counts include the instance and exclude the uninstantiated template.

INTEL(R) XEON(R) PLATINUM 8573C, Linux x86_64, Python 3.12.14.
Host compiler cc (Debian 14.2.0-19) 14.2.0 with `-O2 -g`.

    make -B CFLAGS='-O2 -g' all
    python3 bench/mixed.py --samples 50
