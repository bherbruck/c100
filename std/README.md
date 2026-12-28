# C100 library

The first library modules are ordinary C100 files. Run from the repository root and set it as the import root for the multi-file example.

```sh
build/c100 run examples/modules.c100 --root .
build/c100 build examples/modules.c100 --root . -o build/modules --opt 2
build/modules
build/c100 prove std/math.c100 --strict
build/c100 prove std/search.c100 --strict
```

[std.math](math.c100) provides an overflow-safe unsigned midpoint and a signed clamp. [std.search](search.c100) provides lower-bound search on an ascending slice of signed integers. The slice may be empty. With duplicate keys, search returns the first matching index. A key larger than every element returns the slice length.

The verifier checks arithmetic, index safety, the stated result bounds and termination. In the search loop, the invariant establishes that the interval lies within the slice. A nonempty interval has a midpoint strictly below its upper bound. Each branch reduces its length. The result contract covers bounds only. Ordering of the input and the first-match property are outside the current contract language.
