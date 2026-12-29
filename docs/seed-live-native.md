# Standalone native live sessions

On Linux x86-64, start the direct compiler with a regular source file and
absolute paths to trusted LLVM llc and GNU ld or ELF LLD executables. For example,
with the compiler installed in `bin`, run

```sh
cat > hot.c100 <<'C100'
module hot;
i32 tick(i32 n){return n+1;}
i32 read(){return tick(41);}
C100
bin/c100 live hot.c100 --native "$(realpath "$(command -v llc)")" "$(realpath "$(command -v ld)")"
```

The first JSON line includes `"native":true` and revision 1. Enter

```text
handle tick
step @1
call read
call tick 2147483647
```

The handle remains valid across compatible edits. These commands return
`@1`, 1, 42 and an overflow trap with its source byte range. In another
terminal change `n+1` to `n+2` and save the file. Then enter

```text
reload 1
step @1
status
quit
```

The reload publishes revision 2. The step returns 3 because its state
was still 1. A trapped step never advances the state. The
[interpreter session](direct-dist.md#keep-a-checked-program-running)
uses the same line protocol, revision check and interface rules.

## Scope and safety

This profile accepts a synchronous file or project with integers,
Booleans, `f32`, `f64`, void results, scalar constants, casts, loops,
direct and indirect calls, [generic functions](direct-dist.md#live-generic-functions),
contracts and ordinary proof checks.
Internal calls can also pass and return records, fixed arrays and
thin functions by value. A record field may contain another record,
a scalar, a thin function, a fixed array or a tagged value. Array
elements may also be records or fixed arrays. Nested `Option` and
`Result` values can carry records, arrays and thin callbacks.
Use tagged types inline or define a direct alias such as
`type Answer = Result<i32,bool>;`. Constructors, copies, pattern bindings,
`match` and `?` all run in native code.

The command packet accepts integers, Booleans and explicit
[floating-point encodings](#floating-point-calls). Results
can also be void or a [function handle](direct-dist.md#keep-a-checked-program-running).
For a thin function result the wrapper writes its declaration number
as a 64-bit unsigned value in the private result packet. The worker
checks the complete number against root declarations and eligible
captureless returns, including signature, effects and termination.
A returned literal gets a slot keyed by its factory handle. The initial
image routes those calls through a dispatcher replaced on every patch.
The compiler checks visibility before running any wrapper. Each wrapper
calls the current private implementation and charges the usual ticks.
The client receives only the handle. For example, given this file, `call read 41` returns
42 and `call read 0` returns -1. A direct
`call find 41` fails argument validation because the result is tagged.

```c100
module hot;
Option<i32> find(i32 x){if(x==0){return None;}return Some(x);}
Option<i32> next(i32 x){return Some(find(x)?+1);}
i32 read(i32 x){match(next(x)){Some(n)=>{return n;}None=>{return -1;}}}
```

Native code can pass and return enums internally and use them in
records, arrays, slices, tagged values and thin callbacks. The checker
preserves nominal identity through aliases. Each enum value occupies
one cell with the member's zero-based ordinal. A command cannot supply
an ordinal as an enum or receive an enum result. In
[seed_enums.c100](../examples/seed_enums.c100), use `call main` to exercise
the `Light` callback and its postcondition. Editing a function body can
reuse other compiled functions. Changing the order of members changes
the interface and requires a fresh session, including in locked imports.

For a record example, save this module and try `call tick 41`. The
answer is 42. The parameter `p` is a copy, so changing its count inside
`bump` leaves the original count in `tick` unchanged.

```c100
module counters;
struct Counter { i32 count; };
struct Panel { bool active; Counter counter; };
Panel bump(Panel p){
    if(p.active){p.counter.count=p.counter.count+1;}
    return p;
}
i32 tick(i32 n){
    Panel c=Panel{active:true,counter:Counter{count:n}};
    Panel updated=bump(c);
    #check(c.counter.count==n);
    return updated.counter.count;
}
```

Editing `+1` to `+2` and sending `reload 1` republishes just `bump`.
The same call then returns 43. Changing a field name, type or position
changes the interface, even if the total size stays the same. Start
a fresh session for those changes. The live protocol rejects record
arguments and results, including records with just one field.

### Floating-point calls

For a floating-point example, save the following file. The command
`call scale 20` returns 42. The command `call adjust 20` reports invalid
scalar arguments because the helper takes and returns `f64`.

```c100
module scaling;
f64 adjust(f64 x){return fma(x,2.0,2.0);}
i32 scale(i32 n){return cast<i32>(adjust(cast<f64>(n)));}
```

Use `call adjust --bits 4034000000000000` to pass the binary64 encoding
of 20 directly. The VM and native replies both include
`"type":"f64","result_bits":"4045000000000000"`, the encoding of 42.
The [same syntax](direct-dist.md#keep-a-checked-program-running) works
with a stable handle. A missing digit, extra argument or malformed
encoding fails before the call begins.

Each floating-point value uses one cell holding its exact IEEE bits.
Copies preserve signed zeros and NaN payloads. The compiler uses the
same conversion, arithmetic and environment checks as direct native
builds. Arithmetic NaNs are canonical. A fused multiply-add rounds once.
A failed integer conversion traps with `T0009`. An incompatible floating
environment traps with `T0014`. Neither trap advances step state.

Each live native activation tests MXCSR and the x87 control word on
the first executed operation requiring strict controls, after its
operands and fuel debit. A skipped path cannot trap. The successful
check covers later operations and loop iterations in the same frame.
Direct and indirect calls, parallel maps, allocation and release clear
readiness. Each callee and each worker starts with its own unchecked
frame. No bit survives a return, a new invocation or a reload. This
relies on the closed guest instruction set and its control-preserving
runtime helpers. A future operation that may change the controls must
also invalidate readiness. See the [worker measurements](../bench/fp-controls.md#live-native-workers).

### Borrowed views

For a borrowed view, save the following module and try `call tick 41`.
The helper changes a single element of the original array. The separate
copy still contains 41. Calling `bump` directly through the command
packet fails argument validation.

```c100
module counters;
void bump(slice_mut<i32> values){values[0]=values[0]+1;}
i32 tick(i32 n){
    i32[2] values=[0,n];
    auto before=values;
    bump(view_mut(values,1,values.len));
    #check(before[1]==n);
    return values[1];
}
```

Use `view` for a shared borrow or `view_mut` for a mutable one. Both
take a half-open range. Views can borrow subranges of other views and
rows and array fields reached through a checked index. The checker enforces the
same loan rules as for interpreted code. An empty view at the end is
valid. An invalid range or index traps with `T0006`, including when
an assignment evaluates its destination before the right operand.

Each function may have up to 64 arguments. No main function is required.
Imports require project mode. Every reachable module must fit this
profile. A record can have up to 64 fields. Nested records count
toward the layout depth limit of 32. Each stored record must fit in
65,536 guest cells and 1,023 storage words. Live native execution checks
both widths and uses logical guest offsets even for packed byte fields.
Larger declarations are checked without allocating storage
and cannot be used as values. This includes record fields and tagged
alternatives with oversized scalar or thin callback arrays. Each stored
fixed array occupies at most 65,536 guest cells, counting the full width
of records and nested arrays. A tagged element reserves the full width
of its larger payload and one discriminant. This includes packed byte
arrays and record fields inside `Option` or `Result` slots. Record
layouts count at their full logical width even for an inactive payload.
If an alternative holds an array of tagged values, each inner slot
includes its own discriminant and space for its larger alternative.
A rejected recursive layout or conflicting loan on reload leaves the
previous generation callable.
An unused async template is checked for syntax and has no native slot
or public handle. Editing its body can reuse unchanged synchronous code.
Changing a locked import still requires a new pin. A concrete async
declaration, an async specialization, an async callback or foreign
code remains outside this profile. A failed reload leaves earlier
handles bound to the running generation.
There is no automatic interpreter fallback.

The compiler lowers checked instructions into native LLVM blocks
with direct branches and calls. It preserves the interpreter's evaluation
order, short circuiting, checked widths, contract sites, 512-frame
call limit, 262,144-cell value stack and 10,000,000-instruction call
budget. Scalars and empty records occupy one cell each. An array or
record copy uses the full width of its contents. A view or pending
assignment uses one descriptor cell containing a guest cell index and
element count. Descriptors never contain host pointers and remain
private to a single invocation. Index and view checks compare the full
unsigned `usize` value before converting it to a guest offset. A trap
or early return during assignment discards the pending destination.
Each tagged value occupies the width of its largest alternative
plus one tag cell. Propagation preserves the error payload even when
the success type changes size. It discards partial expressions and runs
the enclosing function's postconditions before returning. Each
invocation executes the published static image in its own
process. A fixed binary packet transports validated arguments and returns
a scalar or trap. No user command text becomes source, LLVM syntax or a
shell command.

## Ordered map calls

A synchronous `parallel { x = f(a); y = g(b); }` uses one map and
the same invocation grant as an explicit call. The named scalar
workers may differ if their parameter and result types match. The live
frame owns two private two-cell buffers. Both destinations keep their
old values until the batch joins successfully.

Each map site has a read-only two-entry dispatch table in its caller's
COMDAT group. Ordinary maps repeat one target. A pair uses its second
entry for claim one. Both entries link directly to checked function
ordinals in the sealed generation. Previously forked processes can read
the table without borrowing the caller's stack. The serial path and
pooled replay use the same entries. Native reuse checks both ordinals,
so editing one worker body can retain the caller and relink the changed
target. Replacing the caller replaces its table with it.

A native live function can call `parallel_map` and `parallel_try_map`
with checked scalar views and a named, pure, terminating worker.
Calls run serially by default. In an interactive native file or project
session, add `--pool` after the function name or handle to allow
[Linux worker processes](seed-parallel-map.md#direct-llvm-workers) for
that invocation. For example, run the following commands with
[batch.c100](../examples/parallel/batch.c100) open.

```text
call main --pool
call main
```

Both calls return zero. The first starts three workers and joins them
before replying. The second runs entirely on the caller. The same
option works with `step NAME --pool` and `call NAME --pool --bits ARG ...`.
Use `--threads` in the same position for [fresh Linux threads](#fresh-live-threads).
A [named server](direct-dist.md#share-a-running-session) must grant the
selected option at startup with `--native /path/to/llc /path/to/ld` and
one of `--allow-pool` or `--allow-threads`. The opening reply advertises
`"pool_allowed":true` or `"threads_allowed":true`. The grant permits
manual calls on watched sessions. Automatic actions, benchmarks and the
interpreter reject both options.
Empty batches and effective widths of one never start a team.

The call validates both lengths, disjoint ranges and a width of 1 to
16, including on empty inputs. A private stack interval holds one cell
per result. The worker enters at the caller's next depth. Each item
consumes the same call and staging instructions as the interpreter,
in addition to the worker body. A failing item or `None` ends the loop
without publishing any element. Only a complete batch copies the staged
range to the destination.

A checked direct call identifies the worker by its declaration ordinal.
A patch can change the worker while retaining the caller, and a changed
caller can link to a retained worker. Each invocation keeps one immutable
image until it returns or traps. Tests change each side independently,
check the trap range after relocation and verify that a rejected proof
leaves the prior pairing callable.

### Pool lifetime and replay

The session validates the command and sets bit 20 of the guest selector
for a process pool or bit 21 for fresh threads in a map-aware image.
The guest clears these private bits before dispatch. Images without maps skip the pool runtime. The first
compatible edit adding a map rebuilds the complete guest, including its
entry, trap handler and reply path. Later edits can retain the runtime
even when they remove the last map.

The pool is private to the sealed executable for one invocation. It
grows on demand to at most 16 processes. A later map in the same call
can use a different worker, width and caller depth. Each worker inherits
that image, so its function pointer always denotes code from the same
generation as the caller. The owner waits for every completion before
reading results. It closes all links, joins all workers and releases
the shared mapping before sending a value or trap to the session.
Startup or dispatch failure raises `T0007` at the map. A final shutdown
failure raises `T0007` at the last pooled map. Neither advances step
state. Reload runs between invocations. No worker crosses the boundary.

The [checked scheduler](seed-parallel-map.md#checked-scheduling-policy)
handles claims, cancellation, report validation and cleanup. Workers
receive copies of scalar inputs. For an owned input the caller first
checks the allocation extent and snapshots it in the reserved staging
interval. The caller checks any owned destination before copying even
the first result. Workers never access the caller's live heap through a
shared pointer.

Each dispatch writes the remaining guest instruction budget at byte 284
of the pool mapping. The depth word carries the stack top in bits 0–17,
the caller depth in bits 18–27 and the optional result flag in bit 28.
Each worker uses a private guest stack and budget. It replaces each
consumed input cell with that job's instruction count. After a successful
batch the owner checks the counts and subtracts their sum once. The
shared budget limits the committed computation. Speculative work by
multiple workers can consume more CPU.

A trap stops claims and publishes a private `[0,1)` marker. The owner
replays a trapped, cancelled or over-budget batch in order, starting
with the original stack and budget. Pure jobs cannot perform external
effects. This recovers the first failing index, exact instruction and
declaration-relative source span. Replay cannot turn a failed batch
into a successful commit. A malformed report fails the call.
The process pool needs the [same Linux operations](seed-parallel-map.md#fresh-processes-and-runtime-limits)
as a static process pool. It has no timeout for a suspended worker.

### Fresh live threads

`call NAME --threads [ARG ...]` and `step NAME --threads` start a
[fresh team](seed-parallel-map.md#joined-shared-memory-threads) for
each parallel batch inside the sealed guest. Only the calling guest
creates threads. The compiler and live session retain their existing
process boundaries. A reload arriving mid-call queues behind it.

The owner resets the worker reports before launch and copies checked
scalar inputs into the same staging layout as the process pool.
Workers inherit floating-point controls and use the checked ticket
for their guarded native stack to select private guest state. Each
map-aware executable reserves sixteen zero-initialized records of
2,101,264 bytes each in BSS. Each contains a 262,144-cell operand
stack, stack pointer, trap owner, instruction budget and callback
creator table. Only touched pages need physical memory. No guest
code runs on the owner while workers access these records. The
`#pure` restriction excludes allocation and nested map dispatch.

A trapping worker publishes its marker, acknowledges its ticket and
exits through the raw Linux thread syscall. The owner checks every
join and releases the guarded stack mapping before accepting any
result or replaying a trap. A partial launch or failed cleanup raises
`T0007` without switching backends. A fatal signal can kill the entire
guest thread group. The session reports `worker failed`, retains its
revision and preserves step state. The runtime installs no signal
handlers and cannot guarantee progress for a suspended thread.

## Stack loans and scoped arenas

Both live engines accept checked shared and mutable borrows of locals and
scoped allocations. A callee can borrow an array, record, tagged value
or scalar, including a field or indexed element. The same loan rules apply
to reborrows, assignments and closure captures as in ordinary
[interpreted code](seed-ownership.md). Pointers cannot enter through
the command protocol or escape in a result.

For example, `call tick 41` returns 42. The command `call bump 1` fails
argument validation.

```c100
module watch;
type Pair=i32[2];
void bump(mut Pair* p){(*p)[1]=(*p)[1]+1;}
i32 tick(i32 n){
    arena scratch{
        mut Pair* row=alloc(scratch,[n,n]);
        bump(row);
        return (*row)[1];
    }
}
```

Each `alloc(scratch, value)` site reserves its full payload in the
activation's frame, even when control skips the site. Repeated visits
reuse its slots after the preceding lifetime ends. The descriptor itself
takes one cell. Recursion reserves fresh slots and counts against the
usual stack limit. Accesses use checked guest indices. Replacing a
callback or reloading code cannot preserve a borrowed address across
commands.

An arena allocation has an allocation effect. Adding the first one to
a function may change its inferred effects and require a restart.

## Heap ownership

Both live engines support [checked heap ownership](direct-dist.md#heap-ownership-in-live-calls)
inside synchronous code. The checker enforces moves, borrowing and
release on every normal path. Functions can return or take ownership,
including across a locked import. Command arguments and results remain
scalar. A function that starts allocating or freeing may change its
inferred effects and make the edit incompatible.

Each `call` or `step` starts with a private 32,768-cell heap in the
worker image. Payload cells, the buddy tree and the bounds table occupy
1 MiB of zero-initialized virtual storage. No per-owner syscall is
required. The three checked C100 routines in `tools/pack-ir.c100` select
the lowest available block of the required power-of-two size, update
the tree and record the actual payload extent at each accessible cell.
An array of 255 integers occupies a 256-cell block. The padding stays
inaccessible. A release must name the exact live base and payload width.
Free siblings coalesce before another allocation can reuse them.

Heap and stack operands have disjoint guest index ranges. Every
projected load or store checks the whole payload range and the full
stack operand before copying. The resident worker includes the checked
`livePayload` policy even if the first generation has no allocations.
It checks the stack operand first, then checks the heap address and
width before reading a cell's extent. An extent that runs past the heap
is invalid. The adapter reports a failed check at the guest source span.
Heap exhaustion traps at the allocating
expression with `T0007`. Copying the value onto a full operand stack
still traps with `T0010`, and the usual call limit traps with `T0011`.
A normal return to the command dispatcher requires an empty heap.
A trap discards the worker, including any remaining owners, and leaves
the last successful step value intact.

## Thin functions

Call a named function or captureless lambda through a checked slot.
For example, `call read 21` returns 42. The `pick` result is a function,
so `call pick` is unavailable over the scalar command protocol.

```c100
module select;
type Op=fn(i32)->i32 #pure;
struct Table { Op method; };
Op pick(){return fn(i32 n)->i32{return n*2;};}
i32 read(i32 n){
    auto table=Table{method:pick()};
    return table.method(n);
}
```

Thin functions can occupy record fields and array slots. In a source
checkout, try `call main` with
[seed_dispatch.c100](../examples/seed_dispatch.c100).
The call selects its target before evaluating the arguments. Updating a
slot through a mutable view during argument evaluation affects the next
lookup only. Each value occupies one guest cell and holds an integer
identifier private to the checked revision.

A callback inside `Option` or either arm of `Result` can use a named or
inline thin signature. In this example `call read 41` returns 42 and
`call read 0` returns -1. The native command interface cannot accept
callback arguments or exchange tagged values.

```c100
module choices;
i32 inc(i32 n){return n+1;}
Option<fn(i32)->i32> choose(bool use){if(use){return Some(inc);}return None;}
i32 read(i32 n){
    match(choose(n>0)){
        Some(f)=>{return f(n);}
        None=>{return -1;}
    }
}
```

Matching a callback or propagating it through `?` preserves its checked
signature and contracts. A compatible reload can change the target.
The compiler compares the source tokens of declared signatures on reload.
Changing a parameter to a different record with the same layout, changing
an effect bound or changing a contract in a declaration requires a restart.
An inline signature has a private identifier within its checked snapshot.
If an edit moves these identifiers, the compiler republishes the functions
that create selectors together with the sites that dispatch them. Neither
a capturing lambda nor a borrowed `fn_ref` can occupy the payload.

An inferred local storing a captureless lambda has an unrestricted
effect bound. Use an explicit slot such as `fn(i32)->i32 #pure f`
to keep indirect calls pure. A reload that changes a caller's inferred
effects fails the interface check.

The compiler groups equivalent signatures by their parameter types,
result and positional contracts. It allows up to 524,288 structural
signature comparisons per publication. Exceeding this budget rejects
the candidate with E0700. Repeated calls through the same declared slot
type reuse its group. The native dispatcher accepts only identifiers
produced by that program. It checks the signature group, argument
width, effect bound and termination requirement, then calls the
selected body directly. Normal preconditions, postconditions and
execution limits apply. The dispatcher takes no extra guest frame and
never converts guest data to a host address.

## Local captures

A synchronous [lambda](seed-lambdas.md) with an explicit capture list
can be called directly or through immutable local copies. Each nested
literal declares its own captures. For example, `call tick 40` returns 42.
The assignment to `n` leaves the snapshot in `add` intact. Moving the
assignment to `delta` above the call would violate the shared loan.

```c100
module counter;
i32 tick(i32 n){
    i32 delta=2;
    auto add=fn[n,&delta]()->i32{return n+delta;};
    auto copy=add;
    n=0;
    i32 value=copy();
    delta=0;
    return value;
}
```

Each literal accepts up to 64 captures totaling at most 256 value cells.
The defining frame reserves the environment, including one cell per
shared capture. Invocation checks the literal identity and environment
offset on the guest stack before passing any arguments. The private
helper reads shared bindings from their checked slots in the enclosing
frame. Its own frame, captured parameters and instructions count toward
the usual stack, depth and fuel limits. No closure can escape a call,
cross a generation or receive a public handle. Only a literal without
captures can supply a thin slot.

## Borrowed callbacks

Use `borrow_fn(name)` as a complete argument to a synchronous
`fn_ref` parameter. The named local can hold a closure or a thin
function. A borrowed parameter can be called or forwarded directly.
For example, `call tick 40` returns 42. The two calls share the same
binding of `delta`. The assignment after the call is legal because the
loan has ended.

```c100
module borrowed;
type Step=fn_ref(i32)->i32 #pure;
#pure i32 apply(Step f,i32 n){return f(n);}
#pure i32 twice(Step f,i32 n){return apply(f,apply(f,n));}
i32 tick(i32 n){
    i32 delta=1;
    auto add=fn[&delta](i32 x)->i32{return x+delta;};
    i32 value=twice(borrow_fn(add),n);
    delta=0;
    return value;
}
```

The checker rejects storing, capturing, returning or borrowing a
`fn_ref` again. A borrow cannot conflict with a pending write. Ordinary
signature, contract and effect checks apply to the initial borrow and
every forwarding call. Neither a borrowed callback nor its environment
can cross the scalar command boundary.

Each borrowed value occupies one guest cell holding its selected target,
borrow site and creator depth. The image reserves 512 private entries
(4 KiB) to identify active borrowing frames by declaration and guest
stack offset. A call checks the site and verifies that its creator is
an active ancestor before dispatch. A normal return clears the entry.
A failed invocation discards the process and all loan state.

A borrowed closure enters its body directly with access to the original
lexical frame. A borrowed thin function uses one extra logical frame
for its adapter. Hitting the 512-frame limit at this adapter reports
`T0011` at the original `borrow_fn(name)` in the module that created
the borrow. Forwarding preserves that location.

## Require a certificate

A native file session can require one [certificate](seed-certificates.md).
For example, in a writable extracted package run

```sh
mkdir -p build
cp examples/midpoint.c100 build/midpoint.c100
bin/c100 prove build/midpoint.c100 --certify midpoint -o build/mid.cert
bin/c100 live build/midpoint.c100 --native /usr/bin/llc /usr/bin/ld \
    --require-cert midpoint build/mid.cert
```

Supply the absolute paths for your LLVM and linker installation.
The CLI also accepts `--require-cert NAME CERT` before `--native LLC LD`.
Raw clients use
`bin/c100-ir --live-native FILE LLC LD --require-cert NAME CERT`.

The compiler pins both tool executables at startup. Before launching
either tool it checks the source, replays the supplied evidence for the
named function and checks interface compatibility on reload. Each
candidate rereads the source and certificate, including a reload of
identical code. No semantic or proof cache can authorize publication.
Successful replay still permits reuse of unchanged native definitions.

Try `call midpoint 4 10`. Changing the divisor from two to three and
sending `reload 1` with the original certificate rejects the candidate.
The same call still returns 7. Issue a certificate for the new source
and repeat `reload 1`. Successful publication advances the revision
and the call returns 6. Missing, stale, malformed or symlinked evidence
keeps the last good revision. Editing evidence between reload requests
does not revoke that revision. A certificate covers only the named
claim. Runtime traps and resource limits remain active.

## Reload a project

Choose the directory containing `main.c100`. For example, start in a
writable extracted package with the following two modules.

```sh
mkdir hot
printf '%s\n' 'module demo; import helper; i32 main(){return helper.add(40);}' > hot/main.c100
printf '%s\n' 'module helper; pub i32 add(i32 x){return x+2;}' > hot/helper.c100
bin/c100 live --project hot --native /usr/bin/llc /usr/bin/ld
```

Use `call main` to see 42. Change `x+2` to `x+3` in the helper, then
send `reload 1` followed by `call main`. The new answer is 43. The
session recompiles the helper and relinks the original caller. Only
the root module can publish handles. Traps report
their defining module in `origin` with a local byte range.

To pin dependencies, create an entry lock set and pass its directory
before or after the native tool options.

```sh
bin/c100 lock --project hot --entry -o pins
bin/c100 live --project hot --locked pins --native /usr/bin/llc /usr/bin/ld
```

The [interpreter's project rules](direct-dist.md#reload-a-project-in-the-interpreter)
also apply here. Every candidate reloads the full graph through the
original directory grants. The checker can [reuse scalar bodies across
imports](direct-dist.md#reuse-scalar-bodies-across-imports). The native checker
can also [restore checked imports](../bench/project-reuse.md#native-projects)
for a same-width decimal return edit in a complex entry. The native
patch planner independently compares the resulting definitions. A stale dependency lock rejects an edit even
when its machine code would be unchanged.
Only a fresh `main.c100.lock` in the granted directory can authorize
changed dependencies. The interface comparison checks module names,
import order, constants, declarations and effects. Reusing a caller
also requires that each checked call still targets the same function
ordinal. Session counters include every compiled definition in the
graph.

To [require a certificate on each project reload](direct-dist.md#require-a-certificate-on-each-project-reload),
pass one `--require-cert NAME[@RULE] CERT` before or after the native tool
options. The selector names a function in `main.c100`. Replaying an
imported helper's evidence as part of that claim uses the same checked
graph as the initial image or patch. Missing, stale or malformed evidence
blocks publication before either native tool runs, even for a patch that
could reuse every object. The current revision remains callable.

For [automatic foreground updates](direct-dist.md#native-foreground-watches)
use `bin/c100 watch FILE --native /absolute/llc /absolute/ld` or substitute
`--project DIR` for FILE. Optional lock and certificate checks run for each
candidate. Add `--call NAME [ARG ...]` or `--step NAME` last to invoke an
action after successful publication.

For a [shared project server](direct-dist.md#share-a-project-entry), run
`bin/c100 serve --project hot --session demo --native /absolute/llc /absolute/ld`.
The server also accepts `--locked pins`, `--watch` and one
`--require-cert NAME[@RULE] CERT`. A watched server retries on certificate
changes, including repairs after a failed replay. A valid synchronous
`main` is required. Use `bin/c100 client demo call main` to call it.

Raw clients use `bin/c100-ir --live-project-native LLC LD 3< hot 4< .`
or `bin/c100-ir --live-project-native-locked LLC LD 3< hot 4< . 5< pins`.
Append `--require-cert NAME[@RULE] CERT` after `LLC LD` for guarded raw
sessions. Use absolute tool paths. The directory grants remain with the compiler.
The backend, linker and application receive no project directory access
through those descriptors.

## Function-level publication

The initial build lowers the runtime, entry dispatcher and all functions
to one static image. The session keeps the corresponding sealed ELF
relocatable object. Each ordinary top-level function has its own COMDAT group,
keyed by its stable declaration ordinal. Calls between these functions
use external symbols, including forward calls and recursion. No inlining crosses
that boundary.

Each changed revision must still pass the live checker, proofs and
interface comparison. An explicit [helper insertion](direct-dist.md#insert-helpers-in-a-running-program)
with `extend REV` assigns stable command handles and builds a new
relocatable object from scratch. Recompiling every caller and dispatcher
allows internal ordinals to move without retaining stale relocations.
For an ordinary reload every token outside function bodies must match,
including signatures, contracts and global constants. Changes to those
tokens or published effects reject the revision. In a single file eligible
for mixed body reuse, checking can widen a constant or contract span to
include comments and whitespace. When those spans differ, the VM and
native interface checks compare the original declaration tokens. An edit
from `1+2` to `1 + 2` can accompany a function change. Replacing it with
`2 + 1` still changes the interface.

Within that compatible interface, the compiler compares each complete
function declaration
byte for byte, including comments and whitespace. It emits LLVM definitions
for changed declarations. Other identical callers can retain their
machine code when a callee changes. The linker resolves their existing
references to the new implementation.

The callback dispatchers and borrow table share one COMDAT group.
Each declaration containing a lambda still includes its private
helpers. A changed producer, borrower or indirect caller rebuilds every
such site and the dispatcher group. Even deleting the last site emits
an empty replacement group to retire old dispatch tables.

A [mixed file edit](direct-dist.md#keep-a-checked-program-running)
can keep all those sites and dispatchers together if the declaration
positions are fixed, neither image has a lambda, inferred effects
are unchanged and **every** changed body qualified as a checked scalar
body in both images. An edit that changes inferred permissions within
[a declared bound](direct-dist.md#keep-a-checked-program-running)
rebuilds the dispatch group. This keeps the dispatcher consistent with
the declaration tokens, signature groups, effect bounds and borrow sites.
A changed scalar target still receives calls from the earlier dispatcher
through its ordinal.

The mixed cache separately marks [flat record
bodies](direct-dist.md#watch-a-file-in-the-interpreter). The markers
survive repeated edits. A change to one of these bodies disables the
dispatcher shortcut. Unchanged bodies can reuse their checked
instructions when the nominal declarations match. If an earlier edit
moves a record declaration, the compiler remaps its fields independently
of the function using them. A constructor operand moves with its body.
Its type follows the declaration. The compiler rechecks field layouts
and direct call effects and validates extraction offsets. Flat records
can also hold binary32 and binary64 values. The regression moves
constructors and field reads separately and checks signed zero,
a subnormal, a NaN payload and a trapping conversion against cold execution.
The public dispatcher still tests for a scalar signature. The [live tests](../tools/test_seed_live_native.py)
patch a target through both a thin value and a borrowed call, then
replace and remove a callback producer. Moving a declaration, changing
the token count or introducing a private helper disables this shortcut.

A generic instance has a private ordinal for trap attribution and no
command entry. The compiler emits all instances and their lambdas as
internal functions in the revision group. Every patch replaces these
functions and rebuilds ordinary functions that call an instance directly.
This allows a body edit to add, reorder or retire specializations without
binding an existing call to a different type. Trap ranges refer to the
current template source, including in an imported module. The native
session allows 65,536 ordinary and private definitions combined, subject
to the compiler's 1,024-instance limit.

The compiler invokes llc at O0 for the patch and passes that object
first to the selected linker with `-r -x`. The linker selects each replacement group
before its old copy and removes local symbols so file names do not
accumulate. The merged object is sealed and statically linked into a
new image. A startup probe checks a generation marker from the patch.
This catches even a compiler that reports success and produces an empty
patch. A successful publication replaces the single previous object
and executable. There is no chain of prior revisions to replay.

The first image includes closure, floating-point and array helpers even
for an integer-only program. A compatible edit can introduce these operations
without rebuilding callers or appending a new runtime copy.
The initial object reserves private storage for heap owners. The
allocator itself is linked once, in the first image or compatible patch
that needs it. Its presence is part of the publication snapshot. A failed
patch cannot mark the allocator as linked or expose new code.

The mixed cache also retains checked scalar binary32 and binary64
operations. Moving a literal copies all three words of the rounded
encoding, including the sign of zero. This includes integer syntax
such as `42` returned by an `f64` function. Named constants follow
their checked declarations instead. The compiler uses the same rules
for a bulk move and a move outside the packed offset range. A change
to a body with this marker disables dispatcher reuse. The
[relocation test](../tools/test_seed_live_native.py) moves constants,
checks the exact bits in both engines and rejects invalid updates while
keeping the old handles callable.

Moving a declaration that qualifies for reuse needs no machine-code
changes. The worker reports traps by function ordinal and
declaration-relative byte range.
The session resolves these against the current checked source, even
when a preceding edit changes both byte and token counts. Traps in a
private helper use the enclosing declaration's ordinal and the helper's
exact source range. If every declaration qualifies for reuse, no LLVM
tool runs.

The `native_emitted` and `native_reused` fields in a successful reload
or status response count ordinary definitions and concrete generic
instances for that publication. A function with nested literals counts once.
The `semantic_checked` and `semantic_reused` fields describe the separate
checker. For example, a contract can require a fresh check even when
its function has reusable native code. These counts exclude the runtime,
entry dispatcher and generation marker. Source comparison and both
link steps still scale with module size. See the
[paired measurements](../bench/direct-live-native.md).

## Select ELF LLD for a session

Pass an absolute linker path with exactly the basename `ld.lld`.
For example, with LLVM installed in `/usr/bin`, run

```sh
bin/c100 live hot.c100 --native /usr/bin/llc /usr/bin/ld.lld
```

Use the same convention for native watch, server and benchmark sessions.
A trusted symlink with that name works. Resolving it to a file named
`lld`, or using a versioned suffix, selects the GNU ld arguments instead.
The compiler never searches for or retries with another linker.
This selection is independent of ordinary builds and package creation.

The ELF driver receives `ld` as its invocation name, `--threads=1`
and `-o -` to write directly to the anonymous output descriptor. GNU ld
retains `-o /proc/self/fd/1`. Both use fatal warnings. Only the relocatable
merge receives the sealed prior object on descriptor 3. The final static
link reads the sealed merged object. Both paths require the same probe,
certificate checks and rollback behavior.

## Tool and process boundary

The compiler opens the tools once at startup and uses the open files
for every generation, including after renames. Choose trusted executables,
symlinks and directories. Restart the session to use newly installed
tools. The process invokes them by descriptor with fixed arguments and an
empty environment. There is no PATH search, shell, C frontend, project
build script or temporary output pathname. Use ordinary executable
binaries for both grants. Interpreter scripts cannot run through the
close-on-exec descriptors.

A candidate child checks the source, checks interface compatibility,
emits IR, invokes the tools, seals an anonymous executable file against
writes and runs a startup probe. Only a successful wait and snapshot
mapping publish the candidate. Failure keeps the old image, checked
snapshot, revision, handles and step state. Initial publication failure
reports revision 0 and exits. Tool errors may also appear on standard
error.

The checked C100 function `nativeBuild` in
[the compiler](../compiler/seed.c100) controls full builds and patches.
The Linux adapter supplies private operations on descriptors in the
candidate process. Ordinary C100 applications cannot call them.

| Operation | Linux boundary |
|---|---|
| 48 | Create a temporary file or read the pending object, trial image or previous object descriptor. |
| 49 | Write the entire IR buffer at offset zero and check the byte count. |
| 50–52 | Invoke pinned llc, the relocatable linker or the static linker with fixed arguments and wait for its status. |
| 53 | Seal one file against writes and resizing and prevent further seal changes. |
| 54–55 | Exchange a probe packet with the executable and read one of four reply words. |

C100 requires a previous object before requesting a patch, checks
each operation in sequence, seals the candidate object before linking
and seals the executable before probing it. It requires the reply
`[1973, revision, 0, 0]`. The checker exits on any failure. The kernel
closes its private IR and patch descriptors on exit. The parent keeps
the current object and image until the worker and snapshot checks
succeed. An older adapter without these operations fails the build.
Use the complete self-rebuild to upgrade both compiler and adapter.

The startup probe and subsequent calls use the same packet exchange.
The checked C100 function `exchangePacket` in [pack-ir.c100](../tools/pack-ir.c100)
borrows the executable and acquires two distinct anonymous files. It
requires a complete 772-byte request before launching the child once.
After a successful exit, it requests 17 bytes at offset zero and accepts
exactly 16. This rejects truncated replies and replies with trailing
data. It closes the output and input in reverse order, even on failure.
A failed close also rejects the exchange. The Linux adapter supplies
file creation, positional I/O, execution and close. It copies the staged
reply to the caller only after C100 accepts the exchange.

The cache requires GNU ld with ELF COMDAT support. During a patch
merge the pinned linker alone also receives the sealed previous object
on descriptor 3. The host must support the
normal live session system calls as well as
`execveat`, `close_range` with `CLOSE_RANGE_CLOEXEC`, executable memfds
with seals and `/proc/self/fd` for linker input and output. Keep file
descriptors 0, 1 and 2 open. The process boundary provides rollback.
It is not a sandbox for untrusted tools.

## Verification

After a verified bootstrap, use a host with Python and strace to run

```sh
C100_LLC=/usr/bin/llc C100_LD=/usr/bin/ld python3 tools/test_seed_live_native.py
```

This tests both O0 and O2 builds of the compiler. It compares scalar
cases against stage zero and checks VM-specific resource limits against
the direct interpreter. Floating-point cases also run with a test
compiler that emits O2 objects for the initial image and patches. They
cover ties, subnormals, NaNs, bit casts, FMA cancellation, trapped
conversions and imported helper edits. Tagged cases cover nested and
unequal payloads, both arm orders, propagation through pending operands,
contract traps, failed proof and layout edits, and reuse of callers across
replacements. Tagged callback tests also exercise field updates through
mutable views, failed steps, both arms of a result and locked imports.
Generic tests compare changed instance order, private dispatch, recursive
depth traps, contract failures and rollback to fresh VM and hosted calls.
Record cases check nested copies, field assignments across calls and
propagation, mutable borrows, empty records, 64-field stack exhaustion,
scalar dispatch and interface changes in both root and locked imported
modules.
Array tests cover the compiler's 171-limb arithmetic, reads from
temporary arrays, projected mutable views, full-width invalid indices,
stack exhaustion and traps during a step. They run with O0 and O2
guest objects and compare the trap ranges against the interpreter.
Heap tests compare owner transfers, depth, scratch and allocation failures,
locked imports, first-use patches and rollback. Modified copies of the
guest image exercise interior and wrong-width releases, double release,
overlapping padding, stale reads, corrupt extents and leaked owners.
They also verify that an exhausted operand stack takes precedence over
an invalid heap address and that both traps retain their guest spans.
Thin function tests replace and remove private dispatch targets,
check trap ranges and locked imports, and inject invalid selectors
into isolated copies of emitted code to check runtime rejection.
Borrowed callback tests include nested active frames, forwarding across
calls, shifted borrow sites in locked imports, and rejection of invalid
creator and target identities.
The map suite compares the interpreter, serial native and pooled native
results. It checks pool growth and joins before replies across caller and
worker edits, the first map added to a running session, owned views,
rejected proofs and injected launch and shutdown failures. A named client
requests a reload during a pooled step. The trace checks that each of
two successive generations uses three workers for 1,000 maps and joins
all three before replying. The thread case checks three fresh teams on
each side of a queued reload, launch refusal and a fatal guest signal.
Guest copies
with smaller instruction budgets sweep the execution of two maps at
O0 and O2 and compare every response word.
The suite exercises rollback after failed calls, failed publication,
descriptor exhaustion and a successful linker exit
with no executable. Syscall traces check the actual LLVM function
definitions, executable probes and native calls. The suite also injects
an empty patch, forces each of eight build steps to fail, and corrupts
each probe word in turn. After each failure the previous revision and
function handle must work. A valid retry must publish. The suite also
moves trap sites, edits dependencies and checks stable
artifact sizes over repeated equal-sized replacements. For guarded native
sessions, traces verify that rejected evidence launches neither compiler
backend nor linker and that a valid replacement can reuse machine code.
A delayed native launch lets the test replace either the source or
the supplied proof after checking. Both attempts must retain the
previous image, certificate, handles and step state. A separate
fault injection checks rejection on an unchanged VM reload when a
metadata read fails. A project test compares edits against a fresh interpreter, checks
rollback on a stale pin and changed import order, and traces patches
when two callers share one imported dependency. A delayed native
patch tests independent swaps of the entry, an import and the lock.
The test compares open descriptors and shared mappings across each
rejection and checks recovery on a fresh reload.
