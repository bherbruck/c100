# Local theorems in the seed compiler

`#prove(P);` requires a Boolean expression that is safe and true on every
path reaching the statement. Stages 1–3 check the expression at compile
time and emit no executable code for it. An unresolved theorem blocks
`check`, `emit-c` and `build`. Ordinary `#check` statements and function
contracts keep their runtime guards.

Try the unchanged [count example](../examples/count.c100) from the repository root.

```sh
sh bootstrap/stage0.sh
build/c100 bootstrap
build/stage3 check examples/count.c100 --json
build/stage3 build examples/count.c100 --opt 2 -o build/count
build/count
python3 tools/test_seed_assert.py
```

## How the checker reasons

In `count_to`, the invariant establishes `i <= n` at every loop test.
A false test gives `n <= i`. These two bounds prove `#prove(i == n);`.
A `break` could bypass the false test, so the checker discards the
corresponding exit facts if the loop has a break.

The forward checker tracks integer values, Booleans, copies, literal
bounds and the lengths of named slices and arrays. Assignments create new snapshots.
After two branches rejoin, any possibly changed binding loses its old
bounds. In a function with no `#terminates` or `#decreases` obligation, an
executable check can supply facts to a later assertion on its success path.

```c
u32 advance(u32 i, u32 end) {
    #check(i < end);
    #prove(i + 1 <= end);
    return i + 1;
}
```

The strict upper bound also establishes that the increment fits in
`u32`. Replacing the check with `i <= end` loses that guarantee. The
proof of a Boolean combination follows short-circuit evaluation. Both
operands are type-checked and assumptions about the right operand's
execution path expire at the end of the expression.

## Integer endpoints

The forward checker intersects signed literal bounds on the same
snapshot. For example, `x > 1` implies both `x > 0` and `x >= 2`.
For `i8`, `x != -128` implies `x > -128`. Excluding -127 leaves values
on both sides, so it cannot justify a strict bound. Internally, the
checker numbers the values of each signed type from its minimum in
increasing order. This represents both endpoints of `i64` exactly,
without assuming that signed inputs are nonnegative.

The same comparisons accept immutable signed module constants.
For example, after `const i32 Start=41;` and `const i32 End=Start+1;`,
`#prove(End==42);` succeeds. Changing `Start` to 42 refutes that
claim. The checker reads the completed constant value, including
its sign, after resolving the declaration and checking the expression.
Signed comparisons never use the unsigned lower bound of zero.

A copy keeps the original value even when the source changes. An
assignment replaces only the destination's snapshot. A possible write
across a branch join gives the destination an unknown value. The
checker also forgets values that a loop body may change before proving
the body for an arbitrary iteration. Relations between independent
signed parameters and general arithmetic can remain unproved.

In a function using only local theorems for mandatory proof, a literal
`if (false)` leaves its first arm unreachable. A literal `if (true)`
leaves the else arm unreachable. The checker still binds and type checks
a theorem inside that arm. The inventory selects its site and generates
no obligation for that unreachable occurrence.

## Boolean guards and copies

A true branch learns its condition. A false branch learns the negation.
If one branch returns, facts from the other branch still hold on its
continuation. In the following example, reaching the assignment means
that both flags were true.

```c
void reset(bool ready, bool enabled) {
    if (!ready || !enabled) { return; }
    bool saved = ready;
    ready = false;
    #prove(saved && enabled && !ready);
}
```

Boolean equality links two snapshots. Inequality links one snapshot to
the negation of the other. These links can be followed in either direction
and composed. For example, `a == b && b != c` implies `a != c`.
Assigning a new value to `b` changes which snapshot its name denotes.
Copies still refer to the values they observed.

When a loop may write a flag, the checker forgets its initial value
before reasoning about any iteration. A Boolean invariant must hold on
entry and on every backedge. A `break` can bypass the invariant check,
so the checker discards that assumption at the exit. The tests include
writes inside nested loops, `match` arms and conditional branches.

## Limits and diagnostics

The expression follows the [contract rules](../spec/language.md#7-contracts-and-verification).
Calls, subscripts, casts and `result` are forbidden in local theorems.
The bounded checker handles a subset of arithmetic and order relations.
The Boolean rules cover names, literals, negation and equality. The
checker can track a stored comparison as a Boolean value without inferring
bounds on the comparison's operands. General signed arithmetic and
reasoning from arbitrary helper results can remain unknown. The same
[seed proof limits](../compiler/README.md#restricted-termination-proofs)
apply, including the finite precondition witness search and the requirement
for explicit variants in loops using this forward proof. Stage zero and
the seed may discharge different sets of valid theorems. The tests
independently enumerate all eight input triples for selected Boolean
implications, including cases where stage zero returns unknown.

In an unmarked function, a refuted assertion gives `E0701` and an
unresolved one gives `E0700`. Unsafe arithmetic can point directly to
the offending operation. A failed `#terminates` obligation gives
`E0700` at the enclosing function. The
[differential tests](../tools/test_seed_assert.py) compare byte spans,
generated C, interpreter results, native results and runtime trap locations.

### Unsigned progress

For a loop with a decreasing unsigned counter, the checker must show
that the next subtraction is safe and that the new value is smaller.
For example, either `n >= 4` or `n > 3` justifies the subtraction below.
The comparison uses integer ordering at the operand width. Even at
the maximum value it need not form a successor that might overflow.

```c100
#terminates u32 remainder(u32 n) {
    while (n > 3) #decreases(n) {
        n = n - 4;
    }
    return n;
}
```

For `x - y`, safety requires `y <= x`. A strict decrease also requires
`y > 0`. For a literal stride larger than one, the checker can record
the same-width equality `(x - y) + y == x` after proving safety. This
justifies a smaller increment such as `(x - 4) + 1`. A tag on the
equality prevents using a wider addition as evidence for a narrower
operation. Facts refer to the operand values at that program point.

Adding or subtracting zero and multiplying by one preserve the current
unsigned value. They can precede a genuine decrement. Multiplication by
zero resets the value, so a subsequent decrement needs a new lower
bound. The checker still verifies both operands of the multiplication.
For example, `(n - 2) * 0` can trap when `n == 1`.

A strict comparison of an unsigned identifier against the endpoints
can rule out all iterations. Examples are `n > 255` for a byte and
`n < 0` for any unsigned width. The checker still checks the header,
types, names and ownership, and emits ordinary runtime guards. It
can omit progress obligations and proofs for unsigned assignments
and returns on this unreachable path. The exclusion expires on loop
exit. A non-strict comparison at the same bound can reach the body.

Unsigned division by a constant greater than one gives strict progress
only when the dividend is positive. Modulo by a positive divisor
produces a result below the divisor, which proves progress if the
divisor is at most the old counter. A guard that admits zero cannot
justify a strict decrease by halving. The runtime retains arithmetic
guards. A failed proof can still give an unknown result where the
independent checker has a concrete counterexample.

### Termination diagnostics and concrete overflow

The installed JSON checker can include a second error after the termination
summary. A failed addition, subtraction, multiplication, executable check
or call precondition can give an `E0700` at its own source span. A
recursive function can have two diagnostics on the same span, one for
the call graph and one for termination.

The checker reserves `E0701` for a refutation. In a zero-argument
function it can evaluate an immediate integer return against a literal
postcondition or trace an eager arithmetic trap through a constructor
and a single-field projection. In a loop it can try the maximum value
of each unsigned parameter and replay the first test and a short-circuit
exit guard. Only a path that reaches a failing unsigned sum or product
justifies reporting the arithmetic site. This replay supports literal
local initializers, a simple decreasing variable, and an optional
skipped branch before the return. It rejects intervening writes, entry
contracts and unsupported conditions. Failure to find a witness leaves
the summary unchanged.

A direct unsigned division or remainder by zero in a return or
assignment can produce `nonzero divisor refuted`. The trial uses
the same parameter values throughout the guard, any skipped branch
and both operands. A path that needs different inputs to pass the
guard and reach the operation cannot supply this diagnostic.

A direct equality between an unsigned parameter and a literal supplies
that parameter’s concrete value in either operand order. The trial keeps
other bindings independent. For example, under `n == 42`, assigning
`n = n - 43` gives a concrete underflow. An inclusive upper bound below
the type maximum can independently prove that `n + 1` or `1 + n` is
safe. A guard proving an unsigned addend is at most zero makes that
addend exactly zero. The checker can also recognize `n + (m - n)` and
`(m - n) + n` as `m` after checking the subtraction and matching the
offset to the same snapshot of `n`. All these proofs use current values
after intervening assignments. The emitted operations retain their
ordinary checks and evaluation order.

For a simple unsigned loop measure, the checker can also report
`decreases refuted` at the variant clause. It tries the first guard with
unsigned parameters set to zero, their type maxima or the equality
value above. It must reach
the first backedge with no body operations except an optional identity
assignment to the counter. An empty body, a self-assignment, adding or
subtracting zero, and multiplying by one preserve the measure. A
`continue` immediately after the assignment also reaches the backedge.
Entry contracts, invariants, earlier control flow and additional writes
exclude this replay. An unsuccessful trial cannot establish termination.

An unsigned subtraction, division or remainder may follow one assignment
of a literal or a multiplication of the counter by zero. The trial uses
the original values at the guard and the updated value at both operands
that read the assigned binding. For example, `n = 0; return 1 / n;`
gives a concrete division by zero if the guard admits a trial. A write
to another binding leaves `n` unchanged. The trial stops on additional
writes or an unverified path.

Inside loops the forward checker can exclude a return, an unsigned
scalar assignment or a backedge when a Boolean literal or an unsigned
comparison proves that the path cannot execute. In a loop with
`while (n > m)`, an immediate `if (n > m) { break; }` excludes the
remaining statements in that iteration. The proof uses only facts
available before the branch. Framing discards values the loop can
change. Reassignment invalidates the previous binding and a two-way
join discards exclusions specific to either arm. The checker still
checks types, ownership and names and emits ordinary runtime guards.
More complex unreachable paths can still be rejected.

Proof of safety uses a separate rule. In a terminating function the
forward checker can use current literal values for unsigned addition
and multiplication. It compares against the result type's maximum
without computing a potentially overflowing result. For example,
`254 + 2` fits in `u16` but exceeds the `u8` limit. An assignment,
branch join or loop backedge can invalidate a literal value. The checker
uses the current binding and keeps all runtime guards.

### Exact local integer values

A local assertion can use an integer literal returned by a direct call
to a parameterless `#terminates` function. The entire body must be a
single nonnegative literal return, with no contracts. Declaration order
does not matter. The compiler still verifies the function and emits
the ordinary call. The snapshot records the literal value, including
zero. Assigning another value to the local replaces that snapshot.

An assertion after a call through an effect-free scalar `fn_ref` parameter
can still use an independent local value. The result of the call is unknown.
This rule only applies on a normal continuation. The call still executes,
its runtime guards stay in place and the rule provides no termination proof.

## Following a tagged value

In an unmarked synchronous function without contracts, the checker can
follow a straight-line prefix of local declarations and assignments to a
`match` on an `Option` or `Result`. A direct `?` on a parameter or a
tracked local establishes the success alternative when execution continues.
Writing a literal constructor replaces that fact, including after an earlier
successful propagation.

```c
Option<i32> reset(Option<i32> r) {
    i32 saved = r?;
    r = None;
    match (r) {
        Some(n) => { #prove(false); return Some(n); }
        None => { return None; }
    }
}
```

The assignment makes the `Some` arm unreachable. The checker still checks
its types and lists the assertion site without a generated obligation.
Moving the assertion to the `None` arm produces `E0701`. An input of
`Some(0)` reaches that assertion.

A direct call with a literal constructor also preserves the tag if the
already checked callee takes and returns the same tagged type and its
entire contract-free body is `return Some(x?);` or `return Ok(x?);`.
Parentheses may surround the constructor name or the entire call.
The checker verifies that the name denotes the constructor and that
the payload is exactly the propagation of the bound parameter. A
user function named `Some` or `Ok` does not qualify.
Failure of `x?` returns from the callee. The caller continues with
`None` or `Err`. An intervening branch, guard, borrow, unsupported call
or write can leave the assertion unresolved. This rule supplies no
function-wide termination guarantee. All runtime guards remain active.
