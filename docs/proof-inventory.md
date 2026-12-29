# Reading the symbolic proof inventory

```sh
build/c100 prove examples/midpoint.c100 --strict --json
build/c100 prove examples/midpoint.c100 --timeout 0 --json
```

The first command reports six source sites and nine symbolic obligations. The verifier checks four goals in `midpoint`. In `main` it checks the call's precondition, specializes the three arithmetic checks at the call and checks the assertion. The same three arithmetic sites therefore appear in two proof contexts. With a zero time budget the checks remain unknown and the ordinary command retains the runtime guards.

**A symbolic result supplies no certificate.** This report describes the compiler's [symbolic analysis](verification.md) on the checked syntax tree before lowering. It depends on source loading, elaboration, type checking, path selection, obligation generation and the symbolic engine. It makes no assertion about emitted machine code or external implementations. The replay fields describe only evidence checked during this invocation. They are independent of the command's exit status.

## Standalone inventory

Use the installed Linux x86-64 compiler from a checkout with the examples.

```sh
c100 prove examples/midpoint.c100 --json
c100 prove examples/midpoint.c100 --strict --json
c100 prove examples/count.c100 --timeout 0 --json
```

The final command deliberately exits 1. With a zero analysis budget,
mandatory checks remain unknown. Ordinary mode keeps runtime guards for
optional unknown or refuted checks. Strict mode blocks any obligation
without a positive decision. Read the `blocked` count and each obligation's
`enforcement` field. An exit status of zero can still include guarded
checks in ordinary mode. Standalone file and project entry proofs accept `--strict`,
`--timeout MS` or both. A positive budget measures process CPU time during
symbolic analysis. A missed deadline or clock failure leaves remaining
supported decisions unknown. Omit `--json` for a text
report with one line per obligation and a summary. Text reports use the
same [two-pass comparison](direct-dist.md#prove-a-project-entry-or-scan-a-test-suite)
as project entries. Positive budgets replay the cutoff in the second pass
and compare both reports and source graphs. Text reports escape control
bytes in filenames.

Use `--root DIR` to select an import root and `--locked PIN` to require
an exact graph. For ordinary JSON file proofs the adapter snapshots the
entry and supplied pin, or
creates a private pin when none is supplied. Normal loading, checking,
mandatory proofs and resource limits precede the report. A failure in an
earlier pass can produce only diagnostics. A refuted local theorem
can include `"partial":true` and a count of that single refutation, without
a complete inventory. Never treat a missing report as zero obligations. The raw modes `--inventory-locked`,
`--inventory-strict-locked` and `--inventory-expired-locked` take the
entry on standard input, project and installation directories on
descriptors 3 and 4 and the required lock on descriptor 5.

For installed file, library and project entry proofs, the diagnostics list
contains up to 100 blocked obligations and generic application notes.
Refutations use `E0701`, unknowns use `E0700`. They are sorted by
filename bytes, source span and code. This limit does not truncate the
inventory or its blocked count.
The raw inventory commands accept an optional `0 FILE ROOT INSTALL`
suffix. For the private two-pass entry protocol, append `FILE ROOT INSTALL`
after the lock and proof selectors. These arguments supply display paths
only. The UTF-8 validator and 32,768-byte argument limit match
`check --json`. The compiler uses the original descriptors to read the
inputs and never opens the display paths. Omitting the suffix preserves
the original raw inventory with its empty diagnostics list and
module-relative spans.

### What the standalone pass covers

The pass walks checked expressions after ordinary verification. It
records concrete declarations, generic instances with first-use locations,
lambdas, input types, assumptions, normal exits and propagation. Sites and
obligations have separate IDs. Pruned branches and short-circuit operands
can have a selected site with no generated obligation. Direct
return expressions can add specialized checks in another function's
context. A separate pass joins those checks to their lexical owner.
Active terms and facts refer to earlier IDs in the same analysis context.

An ordinary caller specializes one direct, pure scalar return expression
or the field initializers of a directly returned record literal. A field
such as `a:x+1` gets an overflow check for each call and one in the
helper's own context. The inventory does not infer field values from
the record or specialize an effectful helper. Async calls and early
propagation remain separate.

Each integer field read from a named record has a fresh variable of
the field's declared type. When `p.x - q.x` is checked in a specialized
call, these variables belong to the caller's formula graph. Their
source spans still refer to the helper's module. Repeating the call
creates new variables, even for the same arguments. A type range alone
cannot establish that an arbitrary signed subtraction fits.

After an ordinary call specializes a pure return with no contract
clauses, the standalone checker can retain a chain of up to 32 integer
arithmetic guards from that helper. The whole chain must belong to the
same helper and caller context when retained at return. Within that
caller context a specialized helper can also use a dominating guard
from its caller or a previously returned helper. A later guard can use
the original predicate only with matching endpoint types and the same arithmetic
on the same operand snapshots. Structural comparison follows up to
four levels of sums, products and differences in operand order. Adding
zero to a previously checked value preserves its range. For example,
two calls to `certField(row, lane)` can share the range of `4 * row`
even if `lane` changes. The final addition still depends on the lane.
The first call keeps its guard. A conditional call supplies no fact
to a path that skipped it.

A `#terminates` caller can also follow nested unannotated scalar helpers after
the [termination pass](../compiler/README.md) checks the complete acyclic
graph. The inventory follows at most 32 return expressions along a chain.
Each call binds its own arguments. A check in a nested helper retains
the helper's source span and site owner, while its obligation belongs to
the analyzed caller. Calling the same helper twice can therefore contribute
two obligations for one site.

The inventory checks arithmetic inside the helper's exit clauses as well
as its body. The total caller also has to establish the unannotated
helper's postconditions. These call-specific checks have no lexical
`exit` field. The helper's own report still checks its actual returns
independently. For example, `i32 inc(i32 x){return x+1;}` can produce a
proved overflow obligation through a call with `41`, an unknown in its
own body and a refutation through a call with `2147483647` in one report.
Runtime guards remain active in all three contexts.

The inventory evaluates invariant expressions at entry and again at the
loop header. Each reachable `continue` and normal end of the body generates
its own preservation checks in source order, then the variant checks when
a `#decreases` clause is present. Nested loops have distinct sets of clauses.
A `break` or `return` skips those checks. The sites remain visible even
when no path reaches them. A scoped arena allocation has an allocation
obligation just like an ordinary allocation. Releasing the arena on all
exits does not guarantee that an allocation will succeed.

For [async proofs](seed-async.md#proofs-after-suspension), a task call can
establish a creation precondition. Named cold handles and spawned joins
retain the identity of that call. A successful scalar await can introduce
a `callee-ensures` fact. Its source is the await, its basis is the worker
clause and its arguments refer to the terms at creation. Arithmetic in
a supported postcondition adds checks in the caller at completion.
This projection covers known entry guards and distinct direct workers
with scalar comparison, addition and subtraction expressions. Other
contracts retain their lexical checks and runtime guards. The inventory
tracks private scalar writes in a straight-line proof body and
can specialize immutable worker inputs fixed by distinct literal
equalities. The ordinary task allocation guard remains. A zero-tick
sleep fits the unsigned virtual clock at any current time. In the
uninterrupted prefix of a task, a guard such as
`now_ticks() <= 18446744073709551615 - cast<u64>(ticks)` can justify
`await sleep_ticks(ticks)`. The compiler reuses the observed clock only
until a loop or a possible suspension, including a conditional yield,
timer, byte read or task await. Later observations have distinct IDs.
A bound for another delay does not justify the requested deadline.

The decision procedure folds nonnegative constants through `4294967295`.
It checks arithmetic and cast bounds in the source type. A product above
this folding limit stays symbolic. The pass also handles guarded unsigned
additions and directly opposed integer premises. It represents exact
type endpoints separately, including the minimum of `i64` and maximum
of `u64`. On a path excluding the maximum of an immutable input's own
type, the decision procedure can establish that adding one fits. The
dual rule covers subtracting one after excluding the minimum. The
premise may come from a runtime guard, which remains enforced.

For signed `x / y` and `x % y`, the standalone checker records separate
obligations for `y != 0` and `!(x == MIN && y == -1)`. It uses the minimum
of the operation's type. When the operands have symbolic terms, a branch
or precondition can exclude a forbidden value by comparing that same
term to a known integer. The checker substitutes the forbidden value
into the comparison and tests for a contradiction. It can take either
fact from a true conjunction or a false disjunction. A guard `y < 0`
therefore proves the nonzero check alone, while `y < -1` proves both.
The pass can leave disjunctive arguments unresolved if neither operand
has an independent exclusion. Runtime checks remain in place.

For integer-element slice inputs the direct report represents the length
as an immutable `usize-length` atom. It also tracks fixed array lengths
and exact constant subview lengths. A projection checks both endpoint
order and the upper endpoint against its immediate base. This matters
when a subview is shorter than the original array. A true conjunction
or false disjunction can establish that a particular slice has enough
elements. The decision uses the identity of the length term. A bound on
a different slice cannot justify the access. For a length `L` known to
be at least `k`, the offset `(L - k) + m` fits in `usize` when `m <= k`.
Using it as an index into the same slice additionally needs `m < k`.

The standalone pass can also compare unsigned terms plus or minus small
constant offsets. For example, if `i < a.len` and `a.len <= b.len` are
both known, `b[i]` and the increment `i + 1` fit. The proof follows at
most three inequalities. A strict integer comparison contributes one to
the separation. The offset calculation uses checked `i64` arithmetic and
limits each normalized expression to eight `u32` offsets. A two-edge
search visits at most 96 comparison and logical nodes. A three-edge
retry visits at most 192 more. Comparisons can use an established true
conjunction or false disjunction. An unsupported operand receives a
fresh, unconstrained Boolean `condition` atom. A proof never depends on
a particular value for an otherwise unknown condition.

A test such as `i < a.len` can introduce a fresh unsigned `counter`
for an arbitrary iteration. The initial value cannot justify a read
on every trip around a loop. An exclusive loan prevents tracking the
borrowed local. In the single-counter analysis a write, nested loop
header or exit discards that counter. An immediately preceding write
may still supply a value on the corresponding invariant edge.

For a synchronous integer parameter assigned in straight-line code,
the standalone inventory evaluates each right-hand side with the current
bindings before replacing the target. A copied value keeps its original
snapshot. Function postconditions still refer to parameters on entry.
For example, after `x=0;` a call to a helper requiring `x>0` has a
refuted precondition even if the caller originally required `x>0`.
Ordinary mode retains the guard. This rule skips exclusive loans,
branches, loops, short-circuit expressions and propagation. An unsupported
assignment discards the old value, so it cannot justify a later call.

In a function with a branch, match or loop, the standalone pass can
follow up to 64 mutable integer bindings. Locals take priority. In synchronous functions, any
remaining slots track assigned integer parameters passed by value.
Unsigned indices get slots first, followed by signed parameters.
Exclusive loans are excluded. Contracts still read entry values at exit.
A write replaces the current value. The pass
saves incoming values before an `if` or two-arm `match`, checks each arm
independently, and forgets disagreements between arms that reach the
join. A terminating arm contributes no fallthrough value. For example,
if the first arm of a two-arm match assigns zero and the other returns,
the checker can refute a positive precondition after the match. If
both arms reach the call and only one assigns zero, the precondition
stays guarded. The [branch tests](../tools/test_seed_inventory.py)
check both arm orders and compare trap locations with stage zero.

This analysis also applies to private integer locals in tasks, independently of clock
and scheduler state. At each header the analysis forgets every binding
the body may write, including nested assignments and writes before
`continue`. An inner loop can keep an outer counter's bounds if it
never writes that counter. If the matching loop end lies beyond 1,024
events the analysis forgets all tracked bindings. The runtime invariant
guard precedes the condition on every visit, including the final false
test. A passing check supplies a fact for that visit. Initial entry
and every backedge, including `continue`, have separate obligations.
A `break` can skip the final test, so the pass forgets tracked values
at the exit of such a loop. It falls back to the single-counter
analysis for multiple invariant clauses, a recorded variant, more than
64 mutable integer locals or a product of local count and maximum
control nesting depth above 384. The same product bounds the addition
of parameters.

For a signed loop counter on the left of an ordered comparison, the
standalone checker can retain a one-sided bound at the loop header.
The initial value must be an exact small constant. Every direct write
to the tracked local must add a nonnegative integer literal to that
same local, or every write must subtract one. The scan checks nested
branches and loops, declines bodies beyond 1,024 events and excludes
exclusive loans. A completed update preserves the bound. Overflow
traps before a new iteration. This rule proves neither progress nor a
particular trip count. If the header comparison contradicts the bound,
the checker retains the original interval from source conditions.

A successful overflow check for a sum, signed difference or product can
justify a later check with the same endpoints on the same path.
The pass searches up to 32 prior facts and compares at most three
layers of ordered sums, differences and products. Variable leaves must refer to the same
immutable term. Independent reads and different integer widths do
not share checks. An unsigned widening of an opaque integer operand
such as a byte from a pattern match preserves the operand's type bounds
for that evaluation. A later read gets a fresh term.

A floating-point slice contributes only its unsigned length to this
analysis. For example, `i < points.len` justifies reading `points[i]`
even though the proof makes no claim about the value of the coordinate.
A separate floating-point slice must supply its own bound.

For byte windows, `4 <= data.len - i` establishes `i + 3 < data.len`
once the subtraction succeeds. A guarded `count <= data.len - base`
bounds `end = base + count` for that same slice. The solver can check
`data[end - 1]` and the inner accesses guarded by `i < end`. Subtracting
one still requires a positive end. The bounds cannot be transferred
to an unrelated slice or a rewritten value.

Every modeled integer element read has a fresh `element` term. A saved
immutable local can reuse the value from that read. Repeating a subscript
does not imply equal contents. The solver checks widening casts by type
and can propagate nonnegative upper bounds through addition, multiplication,
division and remainder by positive constants. For example, shifting a
byte into the high half of a two-byte word by multiplying by 256, then
adding another byte, gives at most 65535. Bounds above `u32` and arithmetic
chains beyond eight levels fall outside this small-range procedure.
A separate bounded calculation propagates unsigned upper endpoints up
to `UINT64_MAX`. It takes type bounds and comparisons on the current
snapshot, including equality to a known nonnegative integer, and follows
up to eight levels of addition, multiplication, quotient and remainder.
Division and remainder require exact positive divisors. For example,
`x % 4503599627370496` is at most `2^52 - 1`. Multiplication by 4096
then leaves room for 4095, but adding 4096 can overflow. The solver
checks each sum and product before forming its endpoint. It never
saturates a too-large result to the maximum of the destination.
For casts and narrower sums and products, the computed endpoint must
fit the operation's own destination type. For example, the 64-bit
`payload_length` of [std.ws.Header](../std/ws.c100) can be split into
32-bit halves by division and remainder by 4294967296. Dividing by
4294967295 instead can yield 4294967297, which does not fit in `u32`.
All intermediate operations still have their own obligations. The direct
reporting pass leaves runtime guards and mandatory checking unchanged.

The 32 integer safety checks in [std.real.sqrt](../std/real.c100) use
these bounds. Reinterpreting a float as bits gives a fresh unsigned
`bits` term. The integer proof does not establish correct rounding,
special-value behavior or numerical error. The four output assertions
in [radical](../examples/radical.c100) remain guarded. A separate
[exact comparison test](../tools/test_real_sqrt.py) exercises the native
implementation at both optimization levels.

A mutable unsigned local initialized by one element read can keep that
snapshot up to a write or loop boundary. An exclusive loan disqualifies
it. The pass models lengths of slices of records and can give an
integer-element view a fresh length after its bounds guard. A subsequent
check on the view constrains that length independently of the parent.

Each integer field read on a named record gets a fresh `field`
term. Signed integer returns from indirect calls get fresh terms on the
normal continuation. Dispatch keeps its own obligation. A guard can establish
that a particular value is nonnegative before a cast to `usize` or that
a divisor is positive. For example, `0 <= now` and `now < until` imply
that both operands of `until - now` are nonnegative. A later narrowing
can use two guards on the very same difference. For signed nonnegative
operands, subtraction fits. For a signed sum, a successful guard
`x <= MAX - y` bounds the result from above. If either addend is
nonnegative, the sum cannot underflow. In [packets](../examples/packets.c100),
the checked conversion of the unsigned message size to `i32` retains
its runtime guard. If execution continues, the converted length is
nonnegative and the two subsequent arithmetic operations are safe.
A new field read or a write to the accumulator invalidates reuse of
the earlier comparison for that changed value. Wide unsigned
literals and positive signed limits can participate in exact comparisons
without entering the small-range arithmetic procedure.

For immutable signed integer inputs, the standalone checker starts
with the input type's full range and narrows it using comparisons to
known integers on the current path. A branch can contribute both sides
of a true conjunction or a false disjunction. The search examines up to
96 path entries and comparison nodes per obligation. It uses the exact
input term, so a bound on one parameter cannot justify a cast of another.

The checker can also invert up to eight checked additions or subtractions
in equalities such as `x + k == c` and `x - k == c` for the same input
snapshot. Every operation must use the input's signed type. Each
constant's magnitude must fit in an unsigned 32-bit integer, so even
nine constants fit in a signed 64-bit calculation. For example, after
`if (0 != t + 15) { return 0; }` the continuation has `t == -15`.
The first addition still needs its overflow guard. In
`if (0 != t + 2 || t + 3 == 0)`, the left addition is safe and the
right operand cannot run. Both remain selected sites. The checker
evaluates the left operand before it uses a singleton or excluded
value to skip a path. An expired budget or an empty input range cannot
justify skipping the path.

For a signed input compared with a small constant, the checker intersects
the current range with each polarity of the comparison. If exactly one
intersection is empty it can select the other. In `x <= 0 || x >= 0`,
the right comparison is always true when evaluated. Comparing a different
input, or writing through a loan between comparisons, cannot use this
reasoning. A zero budget retains the visits to both sides even for a
literal condition.

The checker can also compare a previously captured signed call result
with a constant. A second invocation has a fresh identity. Testing
whether a selected fact excludes zero is limited to paths that fit
the bounded comparison search. The capacity test includes 8,280 checks
of unrelated call results against zero.

An inner condition may force a return inside one arm of an outer `if`.
If only one arm can continue, the standalone checker retains that arm's
local snapshots and path facts. Two continuing arms keep their shared
facts and discard conflicting values. A loop header is separate. The
bootstrap may skip the suffix after a loop when it proves the first
visit, the body exits and no break or backedge is reachable. A possible
break, a changed loop condition or an expired budget forbids that step.

Before discarding loop writes, both checkers can recognize a false
first test of the form `i < n` or `i <= n`. This rule requires signed
names of the same width, exact nonnegative values through the unsigned
32-bit maximum and no loop clauses. A fresh or unavailable snapshot
disables it. The bootstrap examines at most 128 bindings per operand.
The standalone checker requires a tracked value for a mutable local.
The body retains its source sites, and a zero budget restores the
arbitrary iteration check.

For two terms of the same signed type, a comparison can also prove
a minimum distance. If `end - start >= 10` on the current path,
`start` is at most the type maximum minus ten, and `end` is at least
the type minimum plus ten. The subtraction still has its own overflow
check. The checker follows both orientations of a difference and
accounts for strict comparisons. It can use the retained value of a
loop variable until assignment or an incompatible control-flow merge.
A comparison of different widths supplies no distance bound here.

For a retained disjunction, one alternative proved on the current path
suffices. No particular alternative can be inferred from a true disjunction.
For example, the standalone inventory now proves both exits of `least`
and `greatest` in `tests/replay/scalars.c100`. A selected comparison orders
the two input snapshots, and the returned snapshot matches one side of
the equality disjunction. All four postconditions remain separate
obligations. A true right operand cannot erase an overflow check on the
left, and an expired proof budget still blocks strict verification.

The other endpoint can be the result of a checked signed addition,
subtraction or multiplication. For example, on the true branch of
`i < start + 3`, the sum fit in its signed type, so `i + 1` fits
when both original types agree. The comparison cannot discharge the
overflow check for `start + 3` itself. A comparison after widening
`i` to a larger type does not justify an increment in the smaller type.
The [inventory tests](../tools/test_seed_inventory.py) enumerate every
pair of signed 8-bit inputs for both directions and both polarities.
They also check the first trap against the independent interpreter.

The checker propagates intervals through up to six levels of addition,
subtraction and multiplication. For a product it checks all four pairs
of endpoints, including the product of two negative minima. For example,
multiplying an `i16` widened to `i32` by 65536 fits exactly at the lower
limit. Multiplying it by -65536 can produce 2147483648 and remains
guarded. If any endpoint calculation would overflow `i64`, this rule
declines the proof. Each intermediate operation and narrowing has a
separate obligation. Runtime checks remain in place.

The standalone checker evaluates exact signed addition, subtraction,
multiplication, quotient and remainder when the magnitudes fit in
32 unsigned bits. Division truncates toward zero. A nonzero remainder
has the dividend's sign. Each original arithmetic check remains visible.
For larger literal products, compare one magnitude against the type
limit divided by the other. Zero is handled separately. This decides
overflow even when the mathematical product exceeds 64 bits. The
[arithmetic tests](../tools/test_seed_inventory.py) include 270 signed
byte expressions and 233 signed and unsigned 64-bit products.

A scalar integer call that completes normally supplies a value of
its declared type. When the analysis cannot substitute a body or a
verified result, it can retain a fresh `call-result` term in the
current function. The term supplies no callee postcondition. An
indirect call retains its own dispatch check. Signed intervals also
track captured integer fields and indexed reads. For example, after
checking that a captured `i8` is at most 125, adding two to that value
fits. A new read or call cannot inherit this fact. Any checked interval
postcondition can narrow the same result further.

For a direct call to a pure, terminating unsigned selector, the checker
recognizes the single checked postcondition
`(c && result == x) || (!c && result == y)`. It binds the stable formal
parameters to that call's argument snapshots and retains the complete
disjunction for the fresh result. Both integer arguments must be known
nonnegative constants. The checker examines up to 64 preceding facts
to find the matching result. In [seed_library](../examples/seed_library.c100),
`core.select_u32(pixels[i] > cut, 255, 0)` fits in `u8` for either pixel
comparison outcome. A 256 in either arm prevents this conclusion.
The checker requires established premises and does not infer the bound
from an implementation without the postcondition.

A direct pure, terminating signed helper with the single postcondition
`lo <= result && result <= hi` can supply a fresh bounded result. This
requires established call premises and a checked helper. The endpoints
must resolve to integer constants of magnitude at most `UINT32_MAX` via
literals or stable arguments. The same interval rules apply to these
bounds and check the destination type at each operation. For example,
adding 127 to a value clamped to `[-127, 128]` yields a value that fits
in `u8`. Raising the high endpoint to 129 leaves the narrowing obligation
open.

A pure ordered quotient helper must match the checked shape
`a + (b - a) / K` on `u8`, `u16` or `u32`, with literal `1 <= K <= 2147483647`,
the premise `a <= b` and the postcondition `a <= result && result <= b`.
After establishing the premise, the solver can use the exact endpoint
terms in these bounds to prove the next call's ordering or the enclosing
range. For nested calls on concrete inputs, it divides separately at
each call. For example, with `K = 3`, `q(q(0,2),2)` is zero. Combining the
divisions and rounding only once would incorrectly yield one. The
interval alone establishes no particular rounded value.

For a pure, total integer helper with a single immutable input `n` of
the result type and a single identity clause `#ensures(result == n)`
(or the reverse equality), an opaque return can have a fresh
`call-result` term. Its `callee-ensures` fact refers to the actual argument.
This uses a successful mandatory proof of the helper. A weaker clause
or a partial helper supplies no such identity.

The pass also records existing mandatory decisions, including forward
loop checks and numerical accuracy checks.
When the mandatory pass discarded its internal state, the report marks
the corresponding formula as omitted with `reason: "snapshot-limit"` and
`verifier: "mandatory"`. The result then has no inspectable formula for
that obligation. A formula unsupported by the analyzer is reported as
`unknown` with `analysis: "unsupported"`. A retained but undecided query
is `inconclusive`.

For example, these are the ordinary reports on the checked-in fixtures.

| Entry | Selected sites | Generated obligations | Standalone proved | Stage-zero proved |
| --- | ---: | ---: | ---: | ---: |
| `midpoint` | 6 | 9 | 9 | 9 |
| `count` | 9 | 10 | 10 | 10 |
| `async` | 7 | 5 | 0 | 0 |
| `quarter` | 22 | 37 | 37 | 35 |

The standalone pass lacks stage zero's general symbolic arithmetic,
path merging, aggregate and memory reasoning, and full call summaries.
It can report additional unknowns and select different contexts for
complex control flow. Scheduler progress remains unknown. The direct
report uses the [checked graph revision](direct-dist.md#check-a-file-or-project-entry-as-json)
and shallow aggregate type names. Its formula IDs
are valid only within that report. The direct checker parses unused
templates without emitting symbolic facts for them. A rejected mandatory proof
prevents publication of the inventory.

The direct tables support 20,000 definitions, 87,000 body events,
32,000 sites, 21,000 obligations, 256,000 terms and 52,000 facts.
Each three-cell event stores a signed token and signed ten-bit tag
together, followed by two unmodified payloads. The sign identifies
the match arm. The absolute token index is below
524,288, so the packed cell fits in 30 bits. The final event occupies
cells 261,000 through 261,002. One further event fails with E0200
before the bank is written or any report is published.
The four extra term columns share the unused upper halves of the
event, obligation, site and fact banks. Their indices start at 262,145
and end at 518,144. Formula nodes count terms and facts together
with a combined limit of 308,000. Each five-cell fact row encodes
polarity and role in the four low bits of the predecessor link.
The owner and context share one cell in base 20,001.
The highest fact cell is 260,004, below the first shared term cell.
The expression traversal limit is 128 levels with a two-million-step
analysis budget. The ordinary stream size limits apply. Exhausting an
accounting table rejects the request before emitting the inventory.

This mode never consults a proof cache, publishes a certificate or
establishes native correctness. For checked evidence use the
[standalone certificate commands](seed-certificates.md). The
[differential test](../tools/test_seed_inventory.py) invokes both
drivers and checks graph joins, exact midpoint obligations, domain counts,
unsupported cases, stale locks and strict refusals.

```sh
python3 tools/test_seed_inventory.py --cli bin/c100 --zero build/c100
```

### Folded constants

The direct inventory reads an integer or Boolean constant only when
its global declaration links back to the same symbol and the initializer
has completed type checking and evaluation. A name or the first literal
of an expression alone gives no evidence. A negative constant is a
mathematical subtraction from zero. Comparisons use unsigned magnitudes,
including for the minimum signed 64-bit integer. The bounded arithmetic
rules still accept magnitudes only through the unsigned 32-bit maximum.
Failure of an arithmetic check retains the runtime guard.

For a checked signed quotient by a positive constant no larger than
the unsigned 32-bit maximum, divide the two type endpoints by the
divisor with truncation toward zero. For remainder the magnitude
is strictly less than the divisor, with either sign possible.
The direct checker intersects those bounds with guards on the
same value. A mutable reassignment loses the old range. Both the
zero-divisor and signed division overflow obligations remain in
the graph. This preserves the proof for `254 + length` in
`tools/gzip.c100` when the window size becomes a known constant.

### Compiler tools

The `--tools` test also runs `c100 prove compiler/seed.c100 --json` on
the compiler as ordinary source. It checks every formula and site
reference, reconciles counts and requires zero omitted roots. Both
checkers must select the same source sites. A proof in one and a
refutation for the same occurrence in the other fail the test. A
pair of generated inputs must fail at term 256,001 and fact 52,001
respectively, each with E0200 and no partial graph.

This is a capacity and consistency test. The source uses placeholder
host functions, including an `io_get` that always returns zero.
For example, this model reports a zero divisor in `transferLocals`
after `reject`. The real host exits on `io_error`. The inventory alone
cannot establish path feasibility, host behavior or safety of the
installed compiler. The placeholder `io_read` also returns -1 for every
byte. Both checkers consequently refute unsigned conversions of
`io_read(i) - 48` in four digit readers. In the actual compiler the
lexer selects decimal tokens from an input buffer. A refuted cast
provides no converted value to later arithmetic. In this model two
subtractions using those results therefore lose their former proofs.
The constant remainder `-1 % 16` also rules out the branch for hex digits
above nine in `ivSnippet`, eliminating three generated checks. The
runtime still checks actual input bytes.

When checked as ordinary source, the certificate tools also substitute
-1 for every call of `io_goal`. Refuting the unsigned conversions in
`cert.operand`, `derive.take` and `derive.affine` leaves four dependent
array accesses without a usable index. Their bounds checks remain
guarded. The placeholder input also removes six obligations on unreachable
paths in `direct.descriptor` and `dist.octal`.

The analyzer visits the left operand before simplifying a short-circuit
condition. In `y+1==0 && false` the addition can still trap. The true
branch cannot run. This also explains why the stubbed zero argument
count in `sampleWorker` no longer generates a division obligation
inside the branch requiring a positive count. All checked sites stay
in the inventory, including those with zero generated occurrences.

On `compiler/seed.c100` from `7fea5244`, both checkers selected 8,891
sites. Evaluating directly returned record fields and tracking shifted
equalities changed the standalone count from 10,313 to 10,233 generated
obligations. Stage zero generated 10,142. By source occurrence, the
stage-zero-only count fell from 137 to 71 and the standalone-only count
from 308 to 162. The 66 restored field obligations remain unproved
in the standalone report. Of the remaining differences, 48 in `ivCall`
appear only in stage zero and 37 in `vmRun` only in the standalone report.
The standalone checker gained 14 proofs and lost 47. All 47 losses
occurred where the generated count decreased by at least that amount.
Both reports had five refutations and no proof contradicted a refutation
in the other report. These measurements describe that source revision
and do not establish full path or proof parity.

In the ordinary source model, `ivCall` sets `child` to the result of
`io_get`, which is always zero. A conditional call to `ivGuard` has an
inferred external write effect. The bootstrap used to discard `child`
on that account, then explore the false side of
`!direct || child == 0`. The bootstrap now keeps private integer and
Boolean snapshots across external writes in functions that have only
integer or Boolean parameters, take no addresses and contain no nested
functions. This rule excludes specialized callees. Assignments, joins
and loop backedges still invalidate changed values. Taking a mutable
loan anywhere in the body disables the rule for the entire function.

On the same `compiler/seed.c100` input from `7e8f1b53`, stage zero went
from 10,148 to 10,074 generated obligations. It gained 170 proofs and
lost 25 at occurrences with fewer visits. All 48 excess visits in
`ivCall` disappeared. The new sixth stage-zero refutation is
`cast<u32>(i)` in `sampleWorker`. The arbitrary loop header assumes
`i < count` where the placeholder `count` is zero. This is an artifact of
the ordinary source model and does not show a reachable runtime fault.

The standalone checker kept the same 10,239 occurrences and verdicts.
Fresh field variables reduced unsupported checks from 329 to 223.
The 66 restored record checks above now have inconclusive predicates
and remain guarded. Only six occurrences appear exclusively in stage
zero, four in `visitModules` and two in `jsonEarlier`. The standalone-only
count rose from 162 to 171, including 37 in `vmRun`. No common occurrence
was proved by one checker and refuted by the other.

On the fixed `1a6b7dc5` input the bootstrap also accepts by-value enum
parameters in its private scalar rule. This preserves the private
`diagnosticOrder` flag across unrelated writes in `visitModules`. In
`jsonEarlier` the placeholder reads make the first loop test true and
force a return inside that iteration. Together the two rules remove all
six unmatched stage-zero occurrences. Three of these had been proved.

For this same input, the standalone checker now generates 10,082
obligations against 10,068 in stage zero. The 157 fewer visits include
37 in `vmRun`, where a skipped assignment used to erase the opcode,
and 56 in `irReduction` and `irByteFill`, where nested conditions rule
out a continuation. The standalone checker gained 19 proofs and lost
62, all at occurrences whose visit counts fell by at least that much.
Neither checker changed its refutations. Of the 14 remaining standalone
visits, five occur in `magnitude` and `ratioDigits` after a refuted
unsigned cast of the placeholder input byte. The standalone checker
does not treat that refutation as authority to discard the suffix.
The other nine occur in `curStmt`, `unresolvedIdentifier`, `liveLine`,
`nativeRecord`, `sampleWorker`, `certPart` and `ivPollBudget`. Proof
parity remains open even for matching visits.

On `0df70d4d` the two inventories now agree on all five refutations.
In `sampleWorker` the placeholder argument count and the initial counter
are both zero. The first test fails, so the arbitrary negative counter
that previously refuted `cast<u32>(i)` cannot enter the loop. Tests with
an intervening assignment, an exclusive loan and an outer backedge
still exercise the failing cast and its exact runtime span.

On that fixed input stage zero generates 9,947 obligations and the
standalone checker generates 9,956. The latter gained 332 proofs and
lost 71 where visits decreased. Comparing proofs by caller and source
occurrence, 369 appear only in stage zero and 131 only in standalone.
The nine standalone-only visits include the five after refuted digit
conversions and one each in `liveInsertHelpers`, `liveLine`,
`sampleWorker` and `certPart`. For example, `liveInsertHelpers` still
checks `oldRoots + added` on a path whose preceding comparisons depend
on both old and current module counts.

### Failed conversions and repeated branches

A failed literal cast cannot justify an unrelated assertion. For example,
both compilers reject `u8 d=cast<u8>(-1); #prove(t==0);` for arbitrary
`i32 t` with E0700. Previously stage zero used the impossible guard
as a premise and accepted the theorem. The inventory now records the
failed conversion and continues without that premise. At that revision
stage zero used a fresh value of the destination type. Standalone
initially left the value opaque. See the later section on destination
domains after refuted casts. A conditional cast still supplies its
guard after successful evaluation. Runtime conversion failures retain
T0009 and their source span.

For a fixed input, save `git show 5585acfd:compiler/seed.c100` to a
regular file and run `prove FILE --json` on each build. All four runs
select 8,899 sites. Counts below include separate caller occurrences.

| Checker | Generated sites | Obligations | Proved | Refuted | Unknown |
| --- | ---: | ---: | ---: | ---: | ---: |
| Stage zero before | 7,234 | 9,952 | 4,826 | 5 | 5,121 |
| Standalone before | 7,243 | 9,961 | 4,588 | 5 | 5,368 |
| Stage zero after | 7,239 | 9,957 | 4,822 | 5 | 5,130 |
| Standalone after | 7,239 | 9,957 | 4,586 | 5 | 5,366 |

Stage zero restored five visits after impossible digit casts in
`magnitude` and `ratioDigits`. It gained three proofs and withdrew
seven. Standalone skipped four unreachable visits, including two
previously proved. It tracks assignments to unborrowed Boolean locals
in spare snapshot slots and checks up to eight preceding path facts
for repeated Boolean inputs, repeated equalities and equal signed
differences. On the false path of `p<=q || a-p!=b-q` both subtractions
completed successfully. Their equality and `p>q` imply `a!=b` without
evaluating another subtraction. Timeouts disable this pruning.

The two checkers agree on every visit and all five refutations for
this input. Proof differences remain. Stage-zero-only proofs fell from
369 to 362 and standalone-only proofs from 131 to 126. Unproved
checks remain guarded in ordinary mode and block strict verification.

### Signed offsets after a checked product

If the signed product `4*row` and then `80+4*row` both succeed, the
second result is a multiple of four in the destination range. For
`i32` it can be at most 2,147,483,644. Adding 3 always fits. Adding
4 can trap at `row=536870891`. Both earlier checks retain their own
obligations.

The standalone checker uses the result type recorded after an
arithmetic guard. It can follow up to four signed constant additions
or subtractions back to a product of the same type. Each constant
magnitude is at most `UINT32_MAX`. It computes the distance from the
appropriate type endpoint to the nearest possible value using
remainders, so it never has to negate `INT64_MIN`. It also recognizes
a result between two previously checked signed values. The independent
bootstrap uses its integer linearizer with a 16-visit budget and
coefficient limit of 16,000. It rounds a bound on the exact earlier term
inward using signed-magnitude arithmetic. This extra bound applies
only to compiler-generated range checks. The checkers can therefore
differ on large factors and expressions with several variables.

To reproduce the comparison, save `git show 8ba14685:compiler/seed.c100`
as a regular file and run `prove FILE --json` before and after the
change with each compiler. All four runs select 8,952 sites and
generate 7,274 of them. The same 10,017 symbolic visits include the
same five refutations. The counts include each caller occurrence.

| Checker | Proved | Unknown | Proved only by this checker |
| --- | ---: | ---: | ---: |
| Stage zero before | 4,852 | 5,160 | 362 |
| Standalone before | 4,616 | 5,396 | 126 |
| Stage zero after | 5,068 | 4,944 | 271 |
| Standalone after | 4,912 | 5,100 | 115 |

Neither checker lost a proof. All gains concern overflow. Among
stage-zero-only proofs, 223 concern overflow, 21 concern division,
13 concern casts, 12 concern preconditions and two concern indexing.
Standalone-only proofs cover 108 overflow checks and seven casts.
The inventory tests exhaust all 256 inputs for each of 375 signed
`i8` expressions. They also check stale reads and skipped calls,
signed `i32` and `i64` boundaries, strict failures and trap spans.
These ordinary decisions preserve runtime checks and supply no replay
certificate.

### Reusing a larger checked signed offset

A separate expression can share a checked endpoint. For example, if
`7+x` has passed its guard, `x+3` lies between the captured `x` and
`7+x`. The standalone checker searches its existing 32-fact window for
a guard with the same destination type, exact base term and a constant
shift in the same direction at least as large. A skipped branch, fresh
read, different argument, reassignment or wider guard cannot supply
that evidence. Reversing the sign is unsafe at the opposite endpoint.

On the same `8ba14685` input this rule adds another 73 standalone
overflow proofs, all matching stage zero. That gives 4,985 proved,
5 refuted and 5,027 unknown with the same 10,017 visits. Of the 198
remaining stage-zero-only proofs, 150 concern overflow. The 115
standalone-only proofs are unchanged. The inventory suite enumerates
all 256 inputs for 64 pairs of signed `i8` shifts, including the
asymmetric minimum. It also checks strict diagnostics and the trap span
of the earlier guard when that guard fails.

### Cast ranges on nested calls

An opaque integer result from a nested direct call now gets a fresh
typed term. The term belongs to the analyzed caller. Its source names
the file and span of the actual call expression, even inside an imported
helper. No additional helper body or postcondition is assumed. Selected
comparisons can also supply lower bounds on an exact sum or product,
so a caller can still reason about a helper result that exposes a sum.

For example, after a successful conversion from `i32` to `u64` the
value lies in [0, 2147483647]. Packing two such values as
`high*4294967296+low` fits in `u64`. Each conversion can still fail.
The standalone checker searches up to 24 preceding facts for the same
operand and a successful cast to the opposite signedness. For an
unsigned source converted to a signed type, both zero and the signed
upper bound apply. Independently, stage zero can establish the zero
lower bound of a product from the earlier nonnegative operand guards.
Its upper bound remains a separate obligation.

On the same `8ba14685` file, merging the larger-offset rule into
`5891a448` reproduced the preceding counts. With the cast rules,
standalone proofs rise from 4,985 to 5,053 and unsupported results drop
from 223 to 25. Stage zero rises from 5,068 to 5,092 proofs. Neither
loses a proof, visit or refutation. Of 10,017 checks, 154 are now proved
only by stage zero and 115 only by the standalone checker. The
`nested_casts` tests exercise both cast directions, distinct calls,
guarded overflow of the product and final sum, and byte spans across
modules in both interpreters and optimized and unoptimized native code.

### Linked counters, shifted products and repeated divisors

A checked loop bound can constrain a counter even when that bound
came from an opaque call. For example, `i < end` and `end <= 4` give
`i <= 3`. The comparison uses the current versions of both variables,
one link and the existing 96-step budget. A reassignment to `end`
breaks the link.

The offset rule also compares up to four nested shifts over identical
arithmetic on the same snapshots. After `640+(3+3*n)` succeeds,
`3*n` and `643+3*n` are both representable, so `4+3*n` fits.
The `paired_guards` tests check all 256 signed byte inputs for each of
225 such expressions, including offsets beyond both endpoints.

For division and remainder a successful nonzero check applies to the
same divisor. The signed overflow check additionally requires the same
dividend and destination minimum. The search covers up to 32 prior
facts. An unsigned remainder by a known positive divisor up to
`UINT32_MAX` is in [0, divisor − 1] on the continuing path. For
`n/d%10`, this bounds the final digit independently of the numerator.
The original check on `d` still traps if it is zero.

On the frozen `8ba14685` input these rules add 84 standalone proofs
and lose none. The standalone report has 5,137 proved, five refuted
and 4,875 unknown out of 10,017 visits. Stage zero has the same
5,092 proofs as above. Of the 93 stage-zero-only proofs, 64 concern
overflow, 12 preconditions, eight casts, seven division checks and
two index bounds. Standalone-only proofs rise from 115 to 138.
The additional cases include loop counters bounded by earlier checks
in `certCheckCalls` and `affCheck`.

### Entry guards, signed distances and negation

A normal return from a direct pure call can preserve one checked entry
predicate. It must be the only new fact at entry, and must require that
one or two signed integer snapshots are nonnegative. The first call
retains its precondition obligation. If a later call requires
`x+3 >= 0`, the prior bound on `x` suffices after the addition checks
for overflow. Taking a path that skipped the first call, replacing the
argument, or changing the conjunction to a disjunction removes that
justification.

A selected `a <= b` proves the sign of `b-a` after successful
subtraction. Only strict ordering excludes zero when using the
difference as a divisor. Similarly, `-(-x)` recovers the original
operand only if the inner negation succeeds. The checker requires a
known destination range for the recovered operand. A narrower cast
can introduce a new minimum, so `-cast<i8>(-x)` can still trap at
`x=128` for an `i16` input.

These rules discharge another 24 obligations on the same `8ba14685`
input. All 24 match stage zero. The standalone checker now proves
5,161 of 10,017 visits, with five refuted and 4,851 unknown. Of 69
stage-zero-only proofs, 55 concern overflow, four preconditions, six
division checks, two casts and two index bounds. The standalone-only
count remains 138. The `entry_guards` cases check skipped calls,
disjunctions, equal operands, changed widths and the source spans
of the original preconditions and traps.

### Independent checks on the standalone arithmetic decisions

On the same frozen `8ba14685` input, stage zero previously left
138 standalone proofs open. For example, `row>=512 && row<8704`
bounds `2*(row-512)`, even when combining linear rows would require
scaling a coefficient. Stage zero now retries an unresolved generated
range check using the declared integer ranges intersected with selected
comparisons on the exact variable snapshots. It may follow one link
such as `i<end` with `end<=8`. It uses at most 256 term and fact visits
for the retry. It takes no bound from an empty intersection.

For an earlier guarded sum `v = b + sum(k[i]*x[i])`, the greatest
common divisor of the nonzero coefficients divides `v-b`. This bounds
`704+4*(3*x+y)+3` after the preceding checks. The final `+4` instead of
`+3` can overflow at `x=0`, `y=536870735`. A separate rule bounds the
magnitude of a defined remainder by `abs(divisor)-1` even when the
dividend has no usable bound. Neither rule removes runtime guards or
changes branch reachability, user assertions or the division checks.

| Checker | Proved | Refuted | Unknown | Proved only by this checker |
| --- | ---: | ---: | ---: | ---: |
| Stage zero before | 5,092 | 5 | 4,920 | 69 |
| Standalone before | 5,161 | 5 | 4,851 | 138 |
| Stage zero after | 5,199 | 5 | 4,813 | 80 |
| Standalone after | 5,161 | 5 | 4,851 | 42 |

All 10,017 visits remain. Stage zero gains 107 proofs with no losses.
It now agrees with 96 of the 138 standalone-only decisions. Of the
remaining 42, 40 concern overflow and two concern casts. The 80
stage-zero-only proofs include 63 overflow checks, five casts, four
preconditions, six division checks and two index bounds.

An independent Z3 4.13.3 experiment checked all 138 initially disputed
standalone formulas and all 107 newly proved stage-zero formulas.
For the latter, a diagnostic build increased only the printed graph
limits in `bootstrap/proof.c` to 512 MiB of snapshots, 1,048,576 nodes
and 64 MiB of labels. The per-visit statuses matched the ordinary build.
To repeat the queries, pair occurrences as in `tools/test_seed_inventory.py`,
retaining their order within each key. For each newly proved root,
translate the exported formula DAG to mathematical integers. Apply
the declared type bounds to variables, encode Booleans as zero and one,
truncate quotients toward zero and express remainder as `x-y*(x/y)`.
Give undefined division an unconstrained result. Assert each fact in
the root's chain with its recorded polarity. The premises alone were
satisfiable in every case. Adding the negated predicate made each
query unsatisfiable.

This checks the exported implications. It does not verify the extraction
of premises from source or supply replay evidence. After the change,
pairing by visit order exposes 43 unmatched standalone decisions,
one more than the multiset count because different visits to the same
expression can succeed. Omitting induction facts admits counterexamples
to 26 of those 43 implications. For example, `j<2` alone permits an
`i32` value as low as −2147483648 for which `3*j` overflows. The standalone
checker also knows the loop starts at zero and checks every write for
a nondecreasing update. Stage zero still lacks that induction rule.
The `guarded_intervals` tests check stale and skipped guards, strict
diagnostics, original trap spans, and all 65,536 input pairs for each
of 20 two-variable signed byte expressions.

### Products bounded through another signed snapshot

The standalone checker now retries a signed product with the same
one-link rule used for sums and differences. For example, given
`x>=-1073741824`, `x<y` and `y<=1073741824`, the product `2*x` fits
in `i32`. Allowing equality in the second comparison admits
`x=y=1073741824`, which traps. The product uses the existing rectangle
of possible operand values and checks all four corners. Its proof
does not use the offset rule.

On `8ba14685` the retry adds nine standalone proofs and loses none.
The report has 5,170 proved, five refuted and 4,842 unknown out of
10,017 visits. All nine additional formulas pass the same independent
satisfiability and implication checks. These are loop products in
`certCheckCuts`, `certCheckWindow`, `certCheckFold` and `certCheckCalls`.
Stage zero still cannot establish those bounds. The comparison now
has 80 stage-zero-only and 51 standalone-only proofs.

### Signed quotient and remainder bounds

For an exact positive divisor the standalone checker divides the
known lower and upper bounds of the signed dividend by that constant.
Truncation toward zero preserves their order. A dividend in
[−1289, 1279] therefore fits an `i8` cast after division by ten.
Either −1290 or 1280 can make the cast trap. A negative quotient
divisor cannot use the same ordering.

For a signed remainder, the bound uses the magnitude of an exact
nonzero divisor up to `UINT32_MAX`. For instance, `x % -128` is in
[−127, 127] whenever the remainder succeeds. `MIN % -1` retains its
signed division trap, and the result of `-1 % -128` cannot be cast
to `u8`. The tests also exercise an unknown divisor, an overwritten
dividend and divisors outside the small constant range.

On the same input this adds six standalone proofs, five matching
stage zero. All six pass the independent graph checks above. Of
10,017 visits, 5,176 are proved, five refuted and 4,836 unknown.
The remaining differences are 75 stage-zero-only proofs and 52
standalone-only proofs.

### Unsigned dimensions in the matrix benchmark

If `i<dim` and `dim` is a checked widening of an unsigned byte,
the original type bounds `dim` by 255 and `i` by 254. The standalone
checker now uses that type bound on an exact snapshot. It still
requires the comparison on the selected path. The tests change either
operand, skip the comparison, allow equality or widen the source type
and check that the first unsafe operation remains guarded.

On `bench/combined.c100` at `fffcabb6`, this raises standalone proofs
from 29 to 35 of 56. The six additional formulas for the two index
expressions pass the same independent satisfiability and implication
checks. Across the six benchmark inputs with ordinary reports,
standalone proves 617 of 771 visits and stage zero proves 597.
Every stage-zero proof has a standalone match. The two inputs that
require explicit foreign adapters still produce the expected refusal.
The frozen compiler input retains the preceding counts.

### Matched unsigned subtraction and product bounds

The paired `624dc6c1` compilers on the same `8ba14685` input reproduce
the preceding 75 stage-zero-only decisions. Checking the corresponding
**standalone** formulas against Z3 gives 65 satisfiable paths that
imply the predicate. Five paths admit a counterexample, three have
inconsistent premises and two have no predicate. The two compilers
can retain different facts about the same visit. Matching stage zero
requires evidence in the standalone path itself.

On the continuing path of `if (v<=lo || hi<=v) { return 0; }`, both
`v-lo` and `hi-v` fit their unsigned type. The checker follows selected
conjunctions, negated disjunctions and negations for up to 96 visits
and 12 levels of nesting. It matches the exact snapshots or equal
unsigned literals. A successful cast into an unsigned type also bounds
its result by that type's maximum. A successful `n-a` followed by
`b<=n-a` bounds the sum `a+b` by `n`.

For an unsigned product `k*x` already checked in the destination
type and a positive constant `k`, the largest possible product is
`MAX - MAX%k`. In `u8`, adding three after multiplying by twelve is
safe. Adding four traps for `x=21`. The `unsigned_paths` cases exhaust
all byte inputs at both offsets around each of 18 multiplier boundaries.
They also test changed operands, skipped comparisons, wide literals,
strict diagnostics and the trap span of the original multiplication.

This adds ten independently checked standalone proofs with no losses.
All match stage zero. The inventory now has 5,186 proved, five refuted
and 4,826 unknown over the same 10,017 visits. The remaining differences
are 65 stage-zero-only and 52 standalone-only proofs.

### Selected signed shifts and signed midpoints

A true comparison `x+3 < end` on signed operands of the same type
shows that `x+3` passed its own check and leaves room for `x+4`.
Equality removes that last unit. Comparing against a wider `end` also
loses the guarantee. If the comparison uses `x < end/8`, the quotient
is at most `MAX/8`. When `end` is an `i32`, the largest safe positive
offset after that comparison is 1,879,048,193. The checker follows
only selected comparisons in its prior 32-fact window with at most
64 comparison nodes and 12 levels of nesting.

The signed operation `-1-x` exchanges the two endpoints. This also
applies after a successful cast to that signed type. For a positive
literal divisor, `x + (y-x)/d` lies between `x` and `y` whichever is
larger. Its subtraction must succeed first. Another unit fits if
`x<y` and `d>=2`. The tests enumerate all 65,536 pairs of signed byte
endpoints for each of four divisors and check the first failing
operation separately. This ordinary decision leaves the original
obligations and runtime guards intact. It supplies no certificate.

The same frozen compiler gains 38 more standalone proofs with no
losses or changes to generated visits. All 38 pass both independent
graph queries. Twenty-two match stage zero. The others include signed
offsets in `codecHeader` and `codecDerive`. Of the 10,017 visits, the
standalone checker proves 5,224, refutes five and leaves 4,788 open.
The remaining differences are 43 stage-zero-only and 68
standalone-only proofs.

### Bounds after a checked operation

The standalone checker can intersect the range of an earlier checked
signed operation with its result type and selected comparisons.
Suppose `offset=x-262144` succeeds in `i32` and `offset<32768`.
Then `327680+offset` fits. This follows from the earlier guard on the
subtraction. The checker never clips the result of the pending operation
to the type it is trying to prove. A failed endpoint calculation or
empty intersection gives no new result.

The extra search has its own bounded walk. In particular, consider
a counter starting at zero, increased by one after each iteration,
with a loop test `i<limit()` and a placeholder returning zero.
The entered body's source-only upper bound would be −1. Combining
that with a successful product guard could make `2+i*2` look safe
on a path that cannot execute. The retry rejects contradictory
induction bounds. The `checked_children` tests keep both this sum
and its product unresolved.

A nonempty signed range can also exclude zero or a signed division
endpoint, or give a strict array bound after a checked index cast.
The cast still has its own obligation. When a signed divisor is
converted to unsigned, a defined unsigned remainder is smaller than
the original signed maximum. A nonnegative signed dividend yields
a nonnegative remainder. These results leave both division guards
and the original trap locations intact.

The following measurements compare the three groups of changes with
the standalone checker at `624dc6c1`. Each row uses identical input
bytes for the two runs. The compiler input is ordinary source in both
cases. For the second row, use `compiler/seed.c100` from the commit
introducing `ivAfterShift`.

| Input | Visits | Proved before | Proved after | Stage-zero-only after | Standalone-only after |
| --- | ---: | ---: | ---: | ---: | ---: |
| Frozen compiler at `8ba14685` | 10,017 | 5,176 | 5,242 | 28 | 71 |
| Compiler with these rules | 10,124 | 5,202 | 5,270 | 31 | 73 |
| 25 tools and coordinator inputs | 7,264 | 3,721 | 3,749 | 123 | 158 |
| Six ordinary benchmark reports | 771 | 617 | 617 | 0 | 20 |

All 66, 68 and 28 new results in the first three rows respectively
passed both independent Z3 queries. No earlier standalone proof or
visit was lost. All 69 ordinary example reports and all six ordinary
benchmark reports including `bench/combined.c100` kept their previous
proof counts. Eight example and two benchmark inputs still require
explicit foreign adapters and retained their expected refusals.

Of the original 75 stage-zero-only decisions, 47 now agree.
The remainder still includes the five counterexamples to standalone
implications, three inconsistent paths and two missing predicates.
The other 18 need additional reasoning, for example to relate the
relocated suffix length to the earlier range test in `liveRestoreSuffix`.
The standalone checker also proves 19 additional checks beyond stage
zero. These ordinary decisions provide no replay certificates.

### Retaining checked premises across a call

Repeating the frozen `8ba14685` comparison with the paired drivers
at `32e3d91c` reproduced all 28 stage-zero-only decisions. The
diagnostic stage-zero build with the larger print limits above had
the same 10,017 verdicts in visit order. All 28 of its disputed
formulas had satisfiable premises and an unsatisfiable negated goal
under those premises in Z3 4.13.3. The five earlier counterexamples
apply to the **standalone** graphs with missing premises.

Four cases arise in `batchName` and `platformSignature`. Each call
to `triple(i+k,end)` checks `i+k>=0 && end>=0`. Stage zero retained
this entry guard from the preceding call. For example, with `i=-17`
and `end=-1`, the standalone path for `batchName` previously admitted
`end-i==16` with `i+12<0`. The earlier call to `triple(i+9,end)`
already rejects that input. The standalone checker now retains the
checked lower bounds on these exact snapshots. It can discharge
a later entry guard with a greater or equal nonnegative literal
offset. The earlier entry check and both additions keep their own
obligations. The rule cannot import a skipped call's precondition.

The fifth case is `ivSignedMin(ty)+step` after checking `step>0`.
The specialized helper returns `-1-cast<i64>(u)` for unsigned `u`.
A value of 18446744073709551615 with step one gave a counterexample
in the old exported graph. The conversion traps on that value.
On normal return the conversion and subtraction have both succeeded,
so the result lies between the signed minimum and −1 inclusive.
The existing rule for a single pure, clause-free return now keeps
an unsigned-to-signed cast guard alongside its arithmetic guards.
The original cast remains independently checked.

This closes exactly five of the 28 differences. The frozen standalone
inventory increases from 5,242 to 5,247 proofs without losing a proof
or visit. All five updated standalone graphs pass both Z3 queries.
The `returned_guards` tests check the linked premises, smaller offsets,
reassignment, skipped calls, disjunctions, conversion failures and
original trap spans under the interpreter and both native optimization
levels. These checks give no general guarantee about proof extraction
or about the soundness of other decisions.

### Arithmetic after a successful comparison or conversion

A selected bound on a completed sum, difference or product can
justify a subsequent signed shift of the *same mathematical value*.
For example, suppose `x+d` succeeds and a branch returns when
`x+d>500`. The expression `x+d+1` fits in an `i32` on continuation.
Repeated evaluations of a call or a field do not share this bound.
Similarly, a successful negative shift excludes the signed minimum
for later negation. A positive shift cannot equal the signed minimum
in the overflow test for division. Both rules require matching signed
widths. For integer comparisons after widening, the original operand's
type still bounds its value.

Unsigned arithmetic can use both the nonnegative bound from an
earlier conversion and the signed upper bound from a separate
guard on the same expression. An unsigned difference strictly
below another value of that width has room for one more unit.
An unsigned divisor can inherit positivity from a smaller nonzero
value. An unsigned quotient plus one is positive if both the
division and addition finish successfully. The zero divisor and
overflow obligations on these earlier operations stay independent.
For sums of two snapshots only, a final walk bounded at 256 visits
can recover a comparison beyond the first 96 visits. It rejects
inconsistent induction bounds.

The `extra_bounds` cases test these rules with shifted endpoints,
width changes, stale operands, strict and weak comparisons,
division failures and exact trap spans. On the same frozen source,
standalone proofs rise from 5,247 to 5,260. The 13 additions all
pass both Z3 queries with no earlier proof or visit lost. The two
drivers now differ by 11 stage-zero-only and 72 standalone-only
proofs. The standalone inventory still reports five refutations
and 4,752 unknown results.

### Paths between signed endpoints

A bounded walk follows up to three signed comparisons. Each edge
uses exact snapshots and a selected comparison. Only a strict edge
contributes a unit of separation. For example, `i<=n` and a successful
`n+2` justify `i+2`, while `i<=n` and `n+1` leave it unresolved.
If `0<=x<=b` and `c-b` has already succeeded, then `x+(c-b)` lies
between `c-b` and `c`. Similarly, `0<=b<=x-c` places `x-b` between
`c` and `x`. The endpoints must have the same signed type.

For positive literal `k` and nonnegative offsets `a` and `h`,
`k*(x+a)` lies between `k*x` and `k*x+h` when `a<=h/k`. Both
endpoints have to pass their own guards. The checker compares the
quotient to avoid multiplying two constants. The `signed_steps`
tests exhaust the signed byte range for 54 scaled expressions,
checking the first failing operation in evaluation order. They
also cover a changed snapshot, reversed comparisons and the
earlier guards' exact trap locations.

This closes six more of the original 28 differences. On the fixed
`8ba14685` input, standalone proves 5,266 of 10,017 visits. There are
five refutations and 4,746 unknown decisions. It gains 24 proofs in
total over `32e3d91c`, with no proof or visit lost. All 24 have
satisfiable standalone premises and unsatisfiable negated goals
under those premises in the independent Z3 check. There are 72
standalone-only decisions. Five stage-zero-only decisions remain.
Two have no predicate after a refuted conversion in ordinary source
analysis of the placeholder input operation. Three have inconsistent
standalone premises, in `signatureType`, `certPredicateValue` and
`navArguments`. None of those differences justify treating a false
premise as evidence for another check.

Using the `compiler/seed.c100` revision introducing
`ivEarlierProduct` as ordinary source, both checkers visit 10,192
obligations. Standalone gains 25 proofs from 5,296 to 5,321 on
identical input, all confirmed by both independent queries. Stage
zero proves 5,254. Seven stage-zero-only and 74 standalone-only
decisions remain on that input.

### Destination domains after refuted casts

A statically refuted integer conversion keeps its refutation. Its
false predicate cannot become a premise. When analyzing a conversion
in the current function, standalone now uses a fresh, arbitrary
value of the destination type for each such result. Stage zero
uses the same abstraction. The source span on this expression
identifies the failed conversion. The analysis assumes no equality
to the source operand or to a separate evaluation.

For example, after `u8 d=cast<u8>(-1);` the expression `255-d` fits
for **every** possible `u8`. In contrast, `254-d` would underflow at
255. No continuation assumption about the failed conversion is
necessary. The original cast traps with T0009 in both interpreters
and in optimized and unoptimized native runs. Strict mode blocks
the cast. The `failed_cast_results` tests also require E0700 for a
mandatory equality between two separately failed conversions.

On ordinary source `8ba14685`, the input byte placeholder returns
−1, so conversion of the computed digit into `u64` is refuted.
The full destination range suffices to prove `MAX_DECIMAL-digitValue`
in `resolveTypeIn` and `ratioDigits`. The fixed inventory now has
5,268 proved, 5 refuted and 4,744 unknown of 10,017 visits.
All 26 gains over `32e3d91c` and all 72 standalone-only decisions
have satisfiable premises with unsatisfiable negated goals under
those premises in the independent Z3 experiment.

The remaining three stage-zero-only checks have inconsistent
standalone premises. In `signatureType`, the induction bound
keeps the counter at most zero while the loop test requires it
to be positive. In `certPredicateValue`, the lower bound is one
and the upper bound is zero. In `navArguments`, the counter starts
nonnegative while the test requires it to be negative. Stage zero
did not retain these same induction bounds. Standalone keeps the
three checks unresolved. These source comparisons do not certify
the behavior of actual platform inputs.

On the revision introducing `failed_cast_results`, both checkers
visit 10,192 obligations in the compiler analyzed as ordinary source.
Stage zero proves 5,254. Standalone proves 5,323, up from 5,296 with
the baseline checker on identical input. All 27 gains pass both
queries. Five stage-zero-only and 74 standalone-only decisions
remain in this comparison.

### Running the inventory comparisons

Pass `--tools` to the inventory test to compare every C100 tool and
`compiler/build.c100` with the independent bootstrap. The check requires
identical selected sites and reports differences in how often the two
compilers generate and discharge obligations. Pass `--baseline` with
the path to an earlier installed driver to measure gains and losses.
A smaller number of generated checks can also reduce the proof count.
For each source occurrence, `lostBeyondPruning` subtracts any decrease
in generated checks from the proof loss, with a floor of zero. The sum
is a lower bound. Visits to the same clause and exit can traverse
different paths.

On the 0.151 sources the signed distance rule increased the number of
standalone proofs from 2,536 to 2,771 of 5,832 across 25 inputs. It
retained every previous proof. The two checkers selected the same 6,682
sites. Stage zero generated 5,272 obligations and proved 3,031. Counting
occurrences by function and span, 469 proofs appeared only in stage zero
and 209 only in the standalone report. The tools still have wider gaps
than the examples and standard library. The separate compiler engine
source is outside these counts.

On the 25 tool and coordinator inputs at `58874e01`, the checked
arithmetic endpoint rule raised the standalone proof count from 3,295
to 3,313 of 6,900. The comparison with the 0.173 standalone driver
found 18 gains and no losses. Both implementations selected 8,951
sites. Stage zero proved 3,517 of 6,875 generated obligations. Differences
in path traversal mean these totals alone cannot show proof parity.

Tracking signed parameters in loops on the same inputs increased
the count to 3,425 of 6,896. The comparison found 113 gains, including
58 in the command planner and 24 in the editor. The one lost proof
was for the subtraction after the loop in `tools/manifest.c100`'s
`compare`. Its placeholder `io_read` always returns −1, so the loop
condition cannot be false in this model. The site remains selected
but generates no obligation on that path. This analysis cannot
justify removing a guard when the adapter supplies a real reader.

On the 0.174 tools and coordinator at `f268e57d`, extending branch
tracking to functions without loops gained 39 proofs and lost none.
The standalone count changed from 3,439 of 6,929 to 3,478 of 6,928.
Stage zero proved 3,533 of 6,907. Both selected 9,011 sites. By source
occurrence, 235 proofs appeared only in stage zero and 180 only in the
standalone report. These totals still exclude the compiler engine.

### Signed sums and inventory comparison

For a signed sum the standalone checker can follow one order comparison
between input snapshots of the same signed type. If `a < b`, the lower
bound on `a` gives a lower bound on `b`, and the upper bound on `b` gives
an upper bound on `a`. Each strict endpoint adjustment must fit, as
must the resulting sum. The checker first tries the direct interval
proof, then permits the extra comparison under a bounded search. It
declines an empty range.

In `tests/replay/scalars.c100`, the preconditions give `-30 <= a <= 20`
and `a < b <= 100`. The smallest sum is `-59` and the largest is `120`.
On the successful continuation of `t = a + b`, subtracting the same
snapshot of `a` recovers `b`. The inventory keeps the original addition,
subtraction and final addition as three separate overflow obligations,
plus the return bound. Reassigning the subtrahend breaks that identity.
A possible overflow at the first addition still needs its own guard.

```sh
build/c100 prove tests/replay/scalars.c100 --strict --json
bin/c100 prove tests/replay/scalars.c100 --strict --json
```

Against the source tree at `87865aaa`, the standalone result changed from
15 of 23 proved to all 23 proved, matching stage zero. Four gains were
the extrema postconditions and four were the sum checks. Strict mode
now accepts this file. This is a symbolic result, independent of any
certificate or numerical proof.

The same comparison used every `.c100` file in the following trees,
in ordinary and strict modes. For `examples/project` the module root
was that directory. Each standard module was checked directly in its
own installation, without adding an importer. Obligations were matched
with multiplicity by module, function, kind, origin, source span,
mandatory flag, clause and return site. The status comparison used
`proved`, `unknown` and `refuted`, independently of IDs and output order.

| Tree | Files | Inventories from both | Obligations per mode | Stage zero alone proved | Standalone alone proved |
| --- | ---: | ---: | ---: | ---: | ---: |
| Examples | 75 | 68 | 5,593 | 0 | 17 |
| Tests | 29 | 22 | 69 | 1 | 0 |
| Standard library | 25 | 25 | 2,155 | 0 | 0 |

All 7,817 obligation identities matched in each mode. The 14 files
rejected before inventory generation by both compilers contributed no
proofs. No proved result conflicted with a refutation. The sole
stage-zero-only proof was the outer addition in `tests/cases/order.c100`,
where the standalone checker retains a guard after the refuted divisor
check. Both compilers reject that file in strict mode. The standalone
compiler accepted four additional examples in strict mode, namely
`finite.c100`, `network/frames.c100`, `network/reply.c100` and
`quarter.c100`. Another 45 example obligations were unknown to both
compilers with different analysis reasons.

### Standard library coverage

Stage zero and the standalone compiler both prove all 2,059 obligations
for an entry importing all 26 standard modules. The test compares each
source occurrence. The worker module contributes 114 obligations, 57 for
CPU planning and 57 for checked job dispatch and publication.
Eight obligations come from `std.net.with_connection`
and six from `std.net.with_datagrams`. The new `std.net.with_peer` adds
three indirect calls for dialing, handling the connection and closing it. The bounded server loop adds
two thin callback checks and one counter overflow check. Its shared
accept helper retains the existing callback check. The TLS control and transfer
helpers add 21 obligations. The shared `std.net.poll` function has five
obligations for two clock calls, a subtraction, a conversion and a wait.
The TLS preflight now uses this same function. This replaces the former
four polling sites and three separate sites in `tls_budget`.
The transport module contributes 99 obligations in total. The
[full-duplex operation](seed-platform.md#full-duplex-transfers) contributes
16 sites for driver calls, bounded windows and progress counters. Its
helper adds one wait callback when both directions stall. The bounded
service adds seven. The shared loop checks clock, admission, close and
stop callbacks, remaining time and the completion count. The session
helper checks the handler callback. These checks establish call and
arithmetic safety. They do not prove application protocol behavior,
termination or provider correctness.

Checking each module in its own importer also passes all 26 strict
runs. That counts 2,297 obligations because imported dependencies recur
in different reports. To check a single module, import it in a fresh
local entry file.

```sh
printf '%s\n' 'module sample; import std.real;' > sample.c100
bin/c100 prove sample.c100 --strict --json
```

These numbers count symbolic safety checks. They do not give a
termination proof, certificate, or native correctness guarantee.

### Example coverage

Use `--examples` to compare the current standalone installation with stage
zero. Use `--baseline` to include an earlier standalone installation in
the totals. The test compares the two current compilers by source site,
generated count, obligation kind, module, function, mandatory flag,
callee clause and exit. A check inside a postcondition carries the
same exit as the postcondition. A passing result at one return cannot
replace a missing proof at another. The example check fails if the
standalone compiler misses a stage-zero proof, even when the optional
baseline lacks that example.

```sh
python3 tools/test_seed_inventory.py --cli bin/c100 --zero build/c100 --examples
python3 tools/test_seed_inventory.py --cli bin/c100 --zero build/c100 \
    --baseline /path/to/f0834c7/bin/c100
```

The 0.150 comparison covered 4,832 selected sites and 5,397 obligations
in 68 examples. The standalone build retained all 5,164 stage-zero
proofs and proved 16 others. It reported one refutation and 216 unknown
obligations. The seven examples requiring a foreign implementation
remained outside the ordinary inventory. The earlier counts below
refer to their own source snapshots.

The standalone build at `3161a49` matches every stage-zero proof on
the 68 common reports. Both sides count 4,698 selected sites and
5,227 obligations. The harness passes `--root examples/project` to
the project entries. This resolves two more graphs than the earlier
default-root comparison. The other seven entries declare C imports.
Both ordinary proof commands must refuse them with E0600 at the same
`#extern_c` declaration. A missing report for any other reason fails
the comparison. Foreign implementations remain outside the proof.

| Compiler | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: |
| Stage zero | 5,008 | 36 | 183 |
| Standalone `f0834c7` | 5,009 | 130 | 88 |
| Standalone `3161a49` | 5,022 | 109 | 96 |

The standalone compiler gained 13 proofs without losing any. Two
conversions use the range of a fresh typed operand, and three enum
postconditions rely on branch tests against the same nominal input.
Two product preconditions come from the exact call checked by the
mandatory numerical verifier. The standalone inventory marks their
IEEE formulas as omitted. The other six gains cover signed packet
length arithmetic, ordered unsigned midpoints and zero-length
arguments to functions whose postconditions bound the return value.

The 14 additional standalone proofs cover five index bounds, five
overflow checks, two assertions, one view and one invariant entry.
The remaining 205 unknown results still need guards or strict refusal.
This comparison measures proof coverage only. It does not establish
matching diagnostics, independent replay or general feature parity.

#### Earlier comparisons

Each `examples/**/*.c100` entry was run individually with
`prove FILE --json` and default import resolution. Imported definitions count
once per report in which they occur. At `110df28`, all three builds
issued inventories on the same 66 of 75 entries, including `radical`.
Nine entries without reports were excluded.

| Compiler | Selected sites | Generated obligations | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone `110df28` | 4,694 | 5,221 | 4,982 | 152 | 87 |
| Standalone with wide integer bounds and task checks | 4,694 | 5,221 | 5,005 | 128 | 88 |
| Stage zero `110df28` | 4,694 | 5,221 | 5,004 | 36 | 181 |

The 23 additional proofs cover 18 overflows, three deadlines and two
invariant backedges. No previously proved occurrence was lost. The sets
still differ by 13 stage-zero-only and 14 standalone-only proofs. No
run reported refutations or timeouts.

The previous 74-entry corpus yielded 65 inventories.

On the `9ff1bc0` snapshot the updated standard library and existing
thin dispatch rules give a new baseline. The three runs below used the
same 65 inputs and standard modules.

| Compiler | Selected sites | Generated obligations | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone `9ff1bc0` | 4,658 | 5,185 | 4,913 | 179 | 93 |
| Standalone with paired counters and guarded ranges | 4,658 | 5,185 | 4,968 | 131 | 86 |
| Stage zero `9ff1bc0` | 4,658 | 5,185 | 4,972 | 36 | 177 |

The 55 additional proofs cover 28 overflows, 16 indices, three casts,
three loop backedges, two invariant entries, two call preconditions
and one view. No previously proved occurrence was lost. Stage zero
alone proved 18 occurrences, and the standalone compiler alone proved
14. Neither run reported refutations or timeouts.

Both compilers now accept strict checking of all 229 DNS and 75
transport obligations through ordinary imports. The installed CLI
can check these modules without a network connection or native build.

```sh
printf '%s\n' 'module services; import std.dns; import std.net;' > services.c100
bin/c100 prove services.c100 --strict --json
```

### Benchmark proof comparison

Run the same source-site and obligation comparison on the application
benchmarks with

```sh
python3 tools/test_seed_inventory.py --cli bin/c100 --zero build/c100 --benchmarks
```

Both proof commands must reject the same external declaration in each
of the two foreign adapters, the file-based mesh runner and the Linux
CPU sampler. For every other benchmark they must agree on sites and
generated occurrences. Every stage-zero proof must have a corresponding
standalone proof.

In 0.187 the CPU planning policy moved into the locked standard
library as `std.workers`. Its 56 obligations are now checked under
strict mode. The six remaining ordinary benchmarks select 707 sites
and generate 771 obligations. The standalone compiler proves all
584 stage-zero proofs plus 23 overflow checks and four index bounds.
Of the remaining 160 obligations, 22 are unsupported and 138 inconclusive.

In 0.186 the seven ordinary reports included the CPU planning policy.
Both compilers selected 751 sites and generated 817 obligations. The
standalone compiler proved all 627 obligations proved by stage zero
plus 24 overflow checks and four index bounds. The other 162 remain
unknown, including 22 unsupported and 140 inconclusive.

The earlier six-report baseline covered 707 sites and 771 obligations,
including the [combined](../bench/combined.c100) and
[split](../bench/kernels.c100) kernels.

| Compiler | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: |
| Stage zero | 584 | 7 | 180 |
| Standalone before the loop and arithmetic changes | 563 | 115 | 93 |
| Standalone with those changes | 611 | 24 | 136 |

The earlier standalone build missed 33 checks proved by stage zero.
The update added 38 overflow proofs, nine index bounds and one
nonzero divisor proof without losing an earlier standalone proof.
The new comparison matches all 584 stage-zero proofs and adds 23
overflow checks and four index bounds. The 160 undecided obligations
still require runtime enforcement or strict refusal. Neither these
counts nor a successful comparison constitute independent proof replay.

### Earlier inventory snapshots

| Compiler | Selected sites | Generated obligations | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone `2d71233` | 4,531 | 4,891 | 4,337 | 513 | 41 |
| Standalone `2c9c807` | 4,531 | 4,891 | 4,356 | 496 | 39 |
| Standalone with explicit loop edges and arena allocation | 4,532 | 5,053 | 4,517 | 497 | 39 |
| Standalone with exact integer endpoints | 4,532 | 5,053 | 4,518 | 488 | 47 |
| Standalone `0c4092e` | 4,532 | 5,053 | 4,518 | 481 | 54 |
| Standalone with slice bounds and typed reads | 4,532 | 5,053 | 4,626 | 301 | 126 |
| Stage zero 0.77, 0.83 and 0.86 | 4,532 | 5,053 | 4,789 | 43 | 221 |

On the `5a04199` and `dde8b75` corpus the same 65 entries produced inventories.
These comparisons use identical files, imports and selected sites. The earlier table used an older example and library snapshot.

| Compiler | Selected sites | Generated obligations | Proved | Unsupported | Inconclusive |
| --- | ---: | ---: | ---: | ---: | ---: |
| Standalone `5a04199` | 4,632 | 5,153 | 4,677 | 342 | 134 |
| Standalone `dde8b75` with guarded unsigned offsets | 4,632 | 5,153 | 4,793 | 226 | 134 |
| Standalone with guarded signed calls | 4,632 | 5,153 | 4,838 | 184 | 131 |
| Stage zero `5a04199` and `dde8b75` | 4,632 | 5,153 | 4,851 | 45 | 257 |

The 116 additional proofs at `dde8b75` cover 53 index bounds, 51 overflow checks,
five invariant entries, three backedges, three views and one cast.
No previously proved source occurrences were lost. The comparison counts
repeated occurrences of the same source site with multiplicity.
Stage zero proved 74 checks left open at `dde8b75`,
including 26 overflows, 14 index bounds and 13 casts. The standalone
pass proved 16 checks left open by stage zero. The remaining 360
standalone unknowns include 111 assertions and 97 overflow checks.

The next 45 proofs cover 15 overflow checks, 11 index bounds, 11 casts,
four call preconditions, three assertions and one nonzero divisor.
No previously proved occurrences were lost. Of the 315 remaining
standalone unknowns, stage zero proved 30, including 12 overflow checks
and three each for bounds, postconditions, loop preservation and timer
deadlines. The standalone pass proved 17 checks left open by stage zero.
The differential tests also exercise 96 variants of signed addition
guards against all pairs of `i8` operands and check concrete failures in
both execution modes with the native optimizer disabled and enabled.

### Earlier example results

No run reported refutations or timeouts. Nested quotients and identities
added 19 proofs in `quarter` (14), `modules` (4) and `count` (1). One
`clock` query changed from unsupported to inconclusive. Explicit loop
edges account for 161 previously unreported mandatory checks. The
remaining new obligation is a guarded allocation in `regions`.

Keeping exact integer endpoints made nine more predicates available.
One overflow obligation was proved and eight remained inconclusive.

Starting at `0c4092e`, slice lengths and typed element reads added 108
proofs across the same selected sites and generated occurrences. Those
cover 42 view bounds, 29 index bounds, 23 casts and 14 overflow checks.
Stage zero also proves 99 of these. Six checks in the frame handlers
follow from excluding empty inputs on the continuing path. Three in
`seed_mutable` follow from the exact length of the mutable subview even
after a call can change its contents. Stage zero leaves those nine
checks unknown.

Of 427 standalone unknowns, the largest groups are overflow (143),
index bounds (103), assertions (80) and casts (21). Stage zero proves
174 checks still open in the standalone pass. The standalone pass proves
11 checks left open by stage zero, including the two concrete `quarter`
assertions. Other programs can have different occurrence counts when
a solver prunes additional paths.

## Version and scope

The outer JSON envelope remains schema 1. Its `revision`, `dependencies`, diagnostics, `obligations`, symbolic counts, termination summary and optional async progress summary keep their meanings. The additional `inventory` object carries `version: 1` and `obligationVersion: 1`. Readers should check both versions before interpreting identifiers or counts.

The selection is `concrete-functions` across the loaded graph. It includes lambdas and checked generic instances. The `templates` list identifies generic definitions whose coverage is limited to instances. Uninstantiated templates have no symbolic result. The inventory is produced only when ordinary symbolic verification runs. A source rejected before verification, an exhaustive enumeration or another proof mode may have a different report. A missing inventory cannot establish an empty set of obligations.

The profile identifies the target, runtime ABI and checked integer semantics. The scope is `typed-ast`. Numeric IDs are local to one report. Compare them within the same revision and invocation only. These IDs and the bounded expression snippets cannot serve as cache keys for proof evidence.

## Joining source sites and obligations

| Record | Interpretation |
| --- | --- |
| `inventory.functions[]` | Each concrete definition has an `id`, source, input and result type summaries, assumptions, exit counts and number of generated obligations. `firstUse` locates a generic specialization. |
| `inventory.sites[]` | A site identifies a checked syntax node and obligation kind. Its `owner` identifies the lexical definition when available. A predicate in a callback type declaration may have no function owner. `operationType` identifies an integer operation's width and signedness. |
| `obligations[]` | Each generated check has a unique `id`. Its `functionId` identifies the analysis context and its `siteId` identifies the source operation. The per-function `ordinal` starts at one. |
| `inventory.siteCounts` | `selected` equals `generated` plus `notGenerated`. Summing each site's numeric `generated` count gives the number of obligation rows. |

Potential sites include checked arithmetic and casts, array and view bounds, allocation, call preconditions, indirect calls, assertions, postconditions, invariants, loop variants, task creation and timer checks. A separate syntax walk retains candidates skipped by path pruning or short-circuiting. Some checks are conditional. For example, awaiting a task generates a target check only if the verifier lost the task's identity. A `not-generated` site has no verdict. It contributes no proof and does not independently change enforcement.

The verifier also emits conditional goals for a failed entry-feasibility check or an unresolved acyclicity check, plus a summary goal for each termination promise. Entries marked `infeasible` have a detected contradiction. `not-established` means there is no positive feasibility evidence in this report. Entry assumptions list the declared preconditions. Multiple preconditions at the same call site produce separate rows with distinct `clause` spans.

Source locations use a module and half-open byte offsets. `path` contains up to 64 recent source premises in reverse order. The parallel `pathOrigins` array locates each premise's module. `pathTruncated` signals earlier source premises beyond this window. The symbolic fact chain can be longer and include internal facts with no corresponding source premise.

Function exit counts refer to paths where the verifier reached an explicit return, a possible error propagated by `?`, or fallthrough. Postcondition checks identify the corresponding `exit` and source. Safety checks such as `nonzero divisor` are separate obligations. A proved postcondition alone cannot exclude traps or prove termination. A symbolic refutation can depend on infeasible premises and supplies no concrete execution witness.

## Reconstructing a symbolic check

`inventory.formulas` has its own `version: 1`. Earlier reports may lack this object. Check the version and find the `roots` row whose `obligationId` matches the obligation. Check `complete` on that row before following any references. The two arrays `terms` and `facts` each use one-based IDs in array order, scoped to this report. All references stay in the same `functionId`. Children precede parents, so a reader can process the arrays in order and preserve sharing. Expanding a shared expression into a tree can take exponential space.

For a `predicate` root, `predicate` points to the term to establish under the assumptions at `facts`. A null head means no assumptions. Starting at the head, follow `previous` to null. Each fact assumes its `test` term when `positive` is true and the negation otherwise. Preserve repeated assumptions and their order, newest first. The verifier also uses intrinsic ranges on typed variables. A complete root records the generated query even when a timeout kept the engine from deciding it. Read the actual outcome from the obligation.

For example, the addition in `midpoint` checks that `a + (b - a) / 2` lies between zero and `4294967295` inclusive. Its fact chain includes the input ordering, the successful subtraction and nonzero-divisor guards, and two inequalities bounding the quotient. The postcondition shares this chain and adds the successful addition guard. In `main` the verifier folds the same addition check to the constant `1` after substituting `40` and `44`. The common `siteId` alone cannot tell these queries apart.

### Term encoding

* `var` names an immutable atom. Its identity is its ID. Different IDs can take the same value, but a reader must never merge them based on spelling or source. `type` gives a shallow type summary including width and signedness where present. A slice atom models only the unsigned `usize` length in elements. Its `exclusive` field describes the declared slice type. An enum or struct atom can include its nominal `declaration` span.
* `role` and `source` locate an atom's introduction. `input` uses a zero-based `input` index into the function's declared inputs. `binding` and `freshened` cover fresh local versions. `element` is an abstract read, including separate atoms for separate reads of the same element. `tag`, `payload` and `error` reference a `container` term. The internal success tag has null type and is tested as a predicate. Other origins include `variant`, `task`, `await-result`, `clock`, `intrinsic`, `bits`, `call-result` and `expression`. `opaque` marks missing origin metadata.
* `number` stores an exact signed decimal string in `value`, including `0` and `1` for folded Booleans. `unrepresentable` records that the symbolic engine lost an exact value outside its signed-magnitude range. No numeric value can be recovered from this marker.
* `add`, `sub`, `mul`, `div`, `rem`, `lt`, `le`, `eq`, `and` and `or` take two ordered term IDs in `args`. `not` takes one. The verifier works in mathematical integers, with division toward zero and remainder signed like the dividend. Separate guards cover invalid divisor and overflow cases. Casts retain the mathematical value and generate range checks. Comparisons can swap operands or use negation. The terms retain the generated form after substitution and constant folding. Use the source site to recover the original syntax and operation type.

### Fact origins and special roots

The standalone report uses `induction` for the derived counter bound.
Its `source` is null and its `basis` points to the `while` keyword.
The original condition remains a separate source fact.

A `source` fact points to a branch, contract, assertion or other source premise. `guard` and `division-bound` have null `source` and a `basis` span for the operation that generated the assumption. The first records normal continuation through a runtime guard. The second records an internally derived quotient or remainder bound. `callee-requires` and `callee-ensures` locate the call or completion in `source` and the clause in `basis`, even across modules. A later conclusion relying on a guard supplies no justification for removing that guard.

| Root kind | Meaning |
| --- | --- |
| `entry-refuted` | A precondition was directly refuted. The query excludes the precondition itself, even though the source `path` includes it. |
| `entry-infeasible` | Checking the combined assumptions, including the last precondition, detected inconsistency. There is no separate predicate. |
| `termination-summary` | The verifier checked for no timeout and no failed or unknown goals in `obligationRange`, a half-open range of obligation IDs in this function. This summary has no symbolic predicate or facts. |
| `unsupported` | The verifier generated a check with no decision predicate. The root preserves its fact context. |
| `omitted` | An inspection limit prevented capture. Both references are null and `complete` is false. |

### Inspection limits

`formulas.truncated` is true whenever `omitted` counts one or more incomplete roots. A `snapshot-limit` omits a function whose retained symbolic arena would exceed the cumulative `snapshotByteLimit` of 32 MiB. Later smaller functions may fit. A `node-limit` at 65,536 combined terms and facts or a `label-limit` at 4 MiB of repeated identifier bytes prevents finishing that root and later roots. `nodeLimit` and `labelByteLimit` publish these caps. Ignore any unreachable nodes left by an incomplete traversal.

The verifier captures immutable references during JSON reporting. It traverses and serializes the graph after symbolic decisions finish. Inspection limits affect only the graph. They cannot drop obligations, bypass mandatory errors or change runtime checks. As with any timed run, a positive time budget can yield different results under different execution costs.

`complete` means the root faithfully records the generated inputs or the indicated absence of a predicate. It conveys no solver derivation, proof of feasibility, executable witness or certificate. It covers neither temporary solver subqueries nor every possible execution path.

## Reading coverage

`inventory.symbolic.total` equals `proved + refuted + unknown`. Each obligation preserves its symbolic `status`. The `analysis` field records how to count it.

| Analysis | Meaning |
| --- | --- |
| `decided` | A symbolic proof or refutation was obtained. |
| `unsupported` | The verifier generated the check without a decision predicate, for example dynamic allocation or an indirect call. |
| `timeout` | The time budget expired for a supported check or its enclosing termination summary. |
| `inconclusive` | The engine reached no decision, including incomplete reasoning, internal limits and dependencies left unresolved. |

The last three counts partition `unknown`. An absent decision predicate takes precedence over timeout. The outer `timeout` flag still reports whether the analysis exhausted its time budget.

`inventory.enforcement` independently counts `static`, `guarded` and `blocked` outcomes. Each row's `mandatory` flag describes the verifier's source-level obligation before applying `--strict`. Runtime safety guards remain in the checked IR. Ordinary symbolic reports set `certificate` to `missing` and `inventory.replay` to `status: "not-run"`, with zero checked and one missing per generated obligation.

`inventory.domains` groups obligations by primary kind. Integer and Boolean reasoning, memory bounds, functions and loops, and tasks and resources each have partial coverage. A check in a library uses the same classification as one in user code. Programs with floating operations report partial coverage for checked conversions and the exact product and multiply-add rules. Formula kinds `ieee-product-v1`, `ieee-fma-v1` and `ieee-mul-add-v1` distinguish the three rounding traces. General floating arithmetic and domain-specific library proofs remain omitted. The `omitted` list also names ownership and loan evidence, initialized-memory evidence, scheduler progress, peak resource bounds, native code and foreign behavior. Zero generated goals do not establish coverage of a domain. Front-end checks for excluded domains, such as ownership checking, still run where required.

## Driver dispatch

Both inventories give eligible calls through fields of by-value record
parameters the formula kind `thin-field-dispatch-v1`. The root has no
arithmetic predicate. To check this decision, resolve the receiver in the
current function's formal parameter list and inspect the selected field
in its checked record declaration. It must be a plain synchronous thin
function with no contract clauses. Its result must be an integer and each
argument an integer or a shared or mutable byte slice. Mandatory proof
and termination contexts remain outside this rule.

Record construction checks every field. Callable assignment checks
representation, parameter modes, result, effect compatibility and ordered
contracts. A thin callable has no borrowed environment. Under those
language invariants, dispatch needs no additional entry premise. A timeout
still blocks a strict decision. Indirect calls keep their own sites and
obligations. This rule issues no certificate.

Argument checks, mutable effects and runtime traps remain in force.
No two results are assumed equal. No callback body, native provider or
termination claim follows from a valid dispatch. Every checked body in
the graph still has its own obligations, including a callback that traps.
The [differential cases](../tools/test_inventory.py) include unsafe bodies,
invalid arguments, unavailable postconditions, expiration and ineligible
callable types. Recheck the full graph after changing a driver declaration.
