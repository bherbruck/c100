# Which compiler edits lose semantic reuse?

All four edits change the lower bound of `digit` from 48 to 49 in the
complete 0.137 compiler. Each makes `digit(48)` return zero instead of one.
The usual [single-byte benchmark](compiler-0.136.md) leaves both the token
count and the declaration untouched. We varied those properties separately.

| Edit | Predicate replacing `48 <= c` | Additional change |
| --- | --- | --- |
| Literal | `49 <= c` | None |
| Longer | `49   <= c` | Two extra spaces after 49, same token count |
| Parentheses | `(49)<=c` | Two more tokens, same byte count |
| Signature | `49 <= c` | Move one space from before the brace to after the opening parenthesis in `digit( i32 c){` |

## Results

Parenthesizing the new literal increased median standalone edit time
by **4.4×**, even with exactly the original file size. Each edit forced
a full semantic check of all 2,034 functions. Stage zero checked one
function per edit on average for that same change.

| Edit | Standalone checks | Standalone p50 / p95 ms | Stage-zero checks | Stage-zero p50 / p95 ms |
| --- | ---: | ---: | ---: | ---: |
| Literal | 46 | 237.4 / 273.7 | 1 | 67.4 / 90.4 |
| Longer | 46 | 332.7 / 431.1 | 1 | 52.8 / 74.4 |
| Parentheses | 2,034 | 1,047.7 / 1,121.1 | 1 | 76.4 / 122.5 |
| Signature | 2,034 | 885.3 / 1,262.9 | 5 | 70.0 / 85.8 |

Checks are semantic checks per edit, averaged over both directions.
The standalone VM reused exactly 1,988 checked bodies on every literal
and longer edit, zero on the others. Stage zero reused 2,033 IR bodies
per edit on average in every case, including when it rechecked five
functions.

| Standalone mean ms | Lexing | Declarations | Bodies | Total through first answer |
| --- | ---: | ---: | ---: | ---: |
| Literal | 40.3 | 68.6 | 101.2 | 240.0 |
| Longer | 118.7 | 68.7 | 123.5 | 338.0 |
| Parentheses | 129.1 | 76.2 | 757.2 | 983.8 |
| Signature | 43.9 | 72.4 | 769.6 | 911.2 |

The body phase accounts for 656.0 ms of the 743.8 ms mean increase
from literal to parentheses. Even with reuse, byte shifts cost time.
The longer edit forces a full scan because `liveLex` first checks file
length. Parentheses preserve that length, but `liveLexEdit` can only
rejoin the previous token stream where both the token index and byte
position match. Neither change reuses the suffix here. Totals also
include snapshot reads, planning, finishing, publishing and execution.

## How the planner decides

In 0.137 the standalone [`livePlan`](../compiler/seed.c100) checks a
mixed module as a whole before reusing any bodies. Every function must
start and end at its previous token indices. Every span between bodies,
including the function signatures, must match byte for byte. An extra
pair of parentheses changes the closing brace's token index even though
its byte offset stays fixed. A space moved inside the signature changes
the header bytes even though every token retains its index. Both cases
abort the plan. Extra spaces inside the body can shift subsequent byte
offsets without failing either check.

A small first optimization to investigate is allowing whitespace changes
between signature tokens. It would need to establish lexical equivalence
before folding or rewriting tokens, preserve source locations and reject
changes in meaning. Handling token insertions also requires remapping
references to later declarations. The timings give no reason to relax
the existing checks without those safeguards.

## Reproduce

Use the C99 release build and the standalone Linux x86-64 installation of
`0c3317f`. Run from that checkout with `cli` pointing to standalone
`bin/c100`. These two C100 commands compare equal-length edits directly.

```sh
"$cli" bench compiler/seed.c100 --replace '48 <= c' '49 <= c' \
    --samples 10 --warmup 2 --call digit 48
"$cli" bench compiler/seed.c100 --replace '48 <= c' '(49)<=c' \
    --samples 10 --warmup 2 --call digit 48
```

To replay all four edits and both engines, use the [runner](compiler_edits.py).

```sh
python3 bench/compiler_edits.py build/c100 "$cli" --samples 10
```

Each process makes two independent cold calls, warms up twice, then
alternates ten edits and undos. Each measured call must match the clean
result for its source. The runner also checks the expected values via
stage-zero `eval` and the standalone cold results. A second pass reverses
process order. Rows pool the 20 measured times for each edit and engine.
Nearest ranks 10 and 19 give p50 and p95. [Raw results](compiler-edits.json)
include both passes, source and executable hashes and elapsed phases.

These interpreter measurements include the first call. The standalone
clock includes private snapshot reads. Stage zero works in memory. Neither
includes launching the command, file watching, native compilation or
linking. Concurrent release checks shared the four-CPU quota on a Xeon
Platinum 8573C. Tail timings are sensitive to scheduling.
