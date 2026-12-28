# C100 library

The compiler ships these ordinary C100 sources with the toolchain. They use no foreign calls, heap allocation or executor. Programs import them by their dotted module names regardless of project root. The only linked runtime profile currently supported is hosted Linux x86-64.

Run from the repository root.

```sh
build/c100 run examples/modules.c100
build/c100 build examples/modules.c100 -o build/modules --opt 2
build/modules
build/c100 search "empty slice" --json
for file in std/*.c100; do build/c100 prove "$file" --strict; done
```

[std.core](core.c100) selects one of two unsigned values. [std.slice](slice.c100) tests a borrowed byte slice for emptiness. [std.math](math.c100) provides an overflow-safe unsigned midpoint and a signed clamp. [std.search](search.c100) provides lower-bound search on an ascending slice of signed integers. The slice may be empty. With duplicate keys, search returns the first matching index. A key larger than every element returns the slice length.

The verifier checks arithmetic, index safety, the stated result bounds and termination. In the search loop, the invariant establishes that the interval lies within the slice. A nonempty interval has a midpoint strictly below its upper bound. Each branch reduces its length. The result contract covers bounds only. Ordering of the input and the first-match property are outside the current contract language.
