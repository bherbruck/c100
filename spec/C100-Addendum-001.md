# C100 · Addendum 001
## First-class functions, async, effects, error handling and a portable standard library

**Against** C100 draft 0.1 · **Suggested path** `spec/C100-Addendum-001.md` · **Status** Architecture guidance for active work, proposed extension semantics for later implementation

**Revision 2** · §4.1 specifies callable layouts and live compatibility. M2 implements only thin fn values. Borrowed callbacks are gated on closure and loan support.

### Paste into active Codex sessions

> Read spec/C100-Addendum-001.md alongside AGENTS.md and your current milestone. Continue the work in progress. Preserve current syntax, diagnostics, fixtures and acceptance gates. Apply only the “Now” rows relevant to code you own. Identify any conflicting implementation with a file path and propose the smallest compatible change. Do not restart the compiler, implement the roadmap in one pass, or make an async runtime mandatory. Add a regression test for any behavior you change. Report what you applied, what you deferred and the exact tests run.

### 1. Integration contract

The base specification governs all existing programs. This document advances the design of features previously reserved in §8. It does not enable those features in the seed profile. Existing working code takes precedence over assumed directory names. Reconcile differences in a small reviewable patch. Keep one source of truth for each rule.

| When | Owner | Decision |
|---|---|---|
| Now · M1 | Parser and bootstrap | Preserve the existing i32 main() subset. No new reserved identifiers, runtime linkage, async syntax or mandatory tools. No change required for a working M1. |
| Now · M2 | Types and calls | Read §4.1. Keep parameter modes, result, call kind, representation, effect summary and contract identity distinguishable. A sync-only implementation may encode sync implicitly. Avoid generalizing the parser prematurely. |
| Now · M2 | Analysis | Separate declared guarantees from inferred body effects. Represent unknown effects explicitly. Reuse this summary for direct and indirect calls. |
| Now · M3 | Incremental and live | Track what a caller actually reads. Include callable compatibility and target configuration in relevant cache keys. Keep live code reachable by a generation handle. |
| Now · M4 | Ownership and IR | Preserve places, loan origins and liveness through control-flow edges. Centralize normal-exit cleanup so a future propagation edge can use it. |
| Now · std and tooling | Module owners | Keep portable code independent of host calls. Produce metadata from resolved signatures when those exist. Avoid a hand-maintained duplicate API registry. |
| Later · gated extensions | Feature owners | Implement the ordered slices in §9 after their prerequisites. Keep extension fixtures separate from the baseline manifest. |

Do not add placeholder files, empty passes or speculative public APIs to satisfy a future row. The C99 seed stays finite. The self-hosted compiler can remain synchronous indefinitely.

### 2. Surface language

The language owns typed suspension, lexical task lifetimes and error propagation. Libraries own scheduling, event polling, timers, channels, cancellation requests and platform I/O. Ordinary functions stay ordinary. There is no implicit scheduler, allocation or background work in a synchronous call.

These are future extension examples. Each assumes the preceding slices are available.

```c
module example;

#pure
Result<u32, u32> nonzero(u32 x) {
    if (x == 0) { return Err(1); }
    return Ok(x);
}

#pure
Result<u32, u32> half(u32 x) {
    u32 n = nonzero(x)?;
    return Ok(n / 2);
}

async u32 identity(u32 x) {
    return x;
}

async u32 answer() {
    scope {
        auto left = spawn identity(20);
        auto right = spawn identity(22);
        u32 a = await left;
        u32 b = await right;
        return a + b;
    }
}
```

An executor can drive answer from a hosted adapter. The initial native entry point remains synchronous i32 main(). An async main adapter, if introduced, belongs to a hosted profile with an explicit executor choice.

**Grammar delta.** Extend the base productions only in a selected extension profile. Use contextual keywords. Replace the corresponding base alternatives, retaining all unrelated forms.

```ebnf
function    = flags [ "async" ] type ID [ typeParams ] "(" [ params ] ")" clauses block ;
typeParams  = "<" ID { "," ID } ">" ;
typeArgs    = "<" type { "," type } ">" ;
namedType   = ID [ "." ID ] [ typeArgs ] ;
fnType      = [ "async" ] "fn" "(" [ slot { "," slot } ] ")" "->" base flags clauses ;
extraFlag   = "#noblock" | "#effects" "(" [ ID { "," ID } ] ")" ;
extraStmt   = "scope" block ;
extraPrefix = ( "await" | "spawn" ) prefix ;
extraSuffix = "?" | "::" typeArgs "(" [ args ] ")" ;
```

Use namedType in place of the named alternative of base. Replace the function-type alternative with fnType. Fold the extra forms into flags, stmt, prefix and postfix suffixes respectively. Generic type application uses angle brackets in type position. Explicit generic calls use f::<T>(x) to distinguish them from comparisons. Postfix binds tighter than prefix. Write `(await read())?` to propagate the result after awaiting. Diagnose `await read()?` when ? would apply to a suspended computation. Require braces on scope. Initially reject nested spawn expressions and spawn outside an async scope.

### 3. Values, generics and recoverable errors

1. Introduce compiler-known closed tagged values Option<T> with Some(T) and None, and Result<T,E> with Ok(T) and Err(E). Exactly one alternative is active. Do not expose tag layout through the native ABI. Constructors infer missing arguments from the expected type. Reject ambiguous construction.
2. Start with copyable, borrow-free payloads. Provide exhaustive elimination before public API use. Initial statement syntax is `match (r) { Ok(x) => { return x; } Err(e) => { return 0; } }`. For Option use Some(x) and None. Each arm appears exactly once, with one block-local binding per payload. No default, guards or fallthrough. Add general tagged unions later using the same machinery.
3. Evaluate x? once. On Ok or Some extract the payload. On Err return Err with the identical error type. On None return None. Require a compatible enclosing return type. No implicit error conversion. The early return follows every normal return rule including postconditions, arena release, scope joins and linear-resource obligations. An error value is a normal return. A trap is never converted to Err.
4. Begin generic functions with explicit type arguments and monomorphization. Check each concrete instantiation, retain declaration and use spans, reuse completed instances and detect expanding recursion with a bounded diagnostic. Allow direct recursion on an already declared identical specialization. Do not infer traits, overloads or dynamic dispatch. Example: `T id<T>(T x) { return x; }` instantiated as `id::<u32>(42)`.
5. For owner-carrying results, define consuming match, propagation and cleanup on each arm before enabling them. Until then reject such instantiations. Fallible allocation requires this work. Base alloc still traps on failure. A future try_alloc can return Result<own T*,AllocError> under the extended ownership rules.

### 4. Effects and capabilities

Use a finite internal effect set initially. Suggested atoms are alloc, block, suspend, spawn, io, clock, random, foreign and external_write. Split io into fs and network when adapters support that distinction. Atom names describe possible operations. Capabilities are actual values granting access to a resource. A declaration of a network effect never grants a socket.

| Declaration | Enforced meaning |
|---|---|
| #effects(io, alloc) | Upper bound on transitive effects. Reject anything outside the set. |
| #effects() | Empty effect bound. Check separate ownership and purity rules too. |
| #noalloc | No dynamic allocation, including hidden task frames, queues and callees. |
| #noblock | No blocking of the executing thread. Cooperative suspension is permitted. No latency guarantee. |
| #pure | Preserve §6 restrictions. For the initial extension also exclude observable nondeterminism, suspension and spawning. |
| #threadsafe | Deferred. Do not accept an unchecked assertion of thread safety. |

Multiple annotations intersect. Infer effects across recursive call groups to a fixed point. Unknown is the conservative top, never the empty set. A callable assigned to a constrained slot must have compatible parameter and result modes, the same call kind, allowed effects and compatible contracts. Async call creation and subsequent execution have separate costs. Charge argument evaluation and frame storage at creation, body effects at await or spawn, and executor operations where invoked. Do not allow an effectful task to hide behind an unannotated handle.

For exported functions publish the declared upper bound, or a versioned inferred summary if none is declared. A narrowed body within an unchanged declared bound can reuse callers relying only on that bound. A caller specialized using a narrower inferred fact depends on that fact. In initial live mode require exact published interface equality.

### 4.1. First-class functions and closure layout

**M2 decision.** Keep ordinary fn values thin. Distinguish the invocation signature from the representation of the callee. M2 needs only plain functions. The remaining forms below enter with closure, borrowing and FFI support. This section refines base §6 and introduces one gated conversion for local closures. Existing fn aliases and calls retain their meaning.

| Form | Materialized representation on the reference x86-64 target | Lifetime |
|---|---|---|
| Named function or captureless lambda coerced to fn | One 8-byte entry reference | Copyable, non-null |
| Concrete capturing lambda inferred by auto | Inline capture fields with target padding, code determined by the type | Local, bounded by every captured loan |
| Borrowed erased callback, proposed fn_ref | Two words, 16 bytes total, entry followed by context | Shared loan of an existing environment |
| Foreign C callback in the future FFI profile | Target C function pointer under the declared C calling convention | Requires a foreign lifetime agreement |

These sizes apply to stored native values on the reference target. Use target data layout elsewhere. Interpreters can use handles. Direct calls may eliminate the representation entirely. No language-level pointer arithmetic, comparison or conversion to data pointers follows from this layout. A thin entry may resolve through a stable slot. Its bit pattern is private to the execution mode.

**Concrete closures.** Each capturing expression has a distinct type, even for identical signatures. Store copied values and shared references inline in capture-list order with natural alignment. Keep capture fields read-only. The compiler knows the implementation from the expression identity and generic arguments. No per-instance code pointer or heap box is needed. A concrete closure cannot convert to fn by discarding captures. A captureless lambda needs no context to become fn.

**Borrowed erasure.** Introduce fn_ref only behind the borrowed-callback extension. It hides the environment type while preserving the statically checked signature. Initially permit it only as a synchronous parameter or an alias used for such a parameter. Extend the fnType production with this alternative and admit borrow_fn as a compiler intrinsic parsed like a call.

```ebnf
borrowedFnType = "fn_ref" "(" [ slot { "," slot } ] ")" "->" base flags clauses ;
```

```c
type Transform = fn_ref(i32) -> i32;

i32 apply(Transform f, i32 x) {
    return f(x);
}

i32 example() {
    i32 factor = 6;
    auto scale = fn[factor](i32 x) -> i32 { return x * factor; };
    return apply(borrow_fn(scale), 7);
}
```

The result is 42. The context borrows scale's environment. The factor was copied when scale was created. Changing the original factor afterward cannot change that copy. With fn[&factor] the shared loan instead forbids mutation through the last use of the capture.

- Accept borrow_fn only on an addressable local concrete closure or a local binding of plain fn type. Do not borrow a temporary. For a plain fn binding the context points to the binding and an adapter loads its entry. No allocation or nullable sentinel is required.
- Lower a borrowed invocation to a typed adapter taking a shared environment reference first, followed by the declared arguments. Evaluate the callee once. Keep the adapter and context paired. Only the compiler can construct the pair. The entry uses the target function calling convention for that adapter. Never cast a code pointer to void*.
- Require the underlying callable to satisfy the destination's parameter modes, result, contracts and effects under base §6 and §4 above. The adapter must preserve checks and report the underlying effects. Erasure alone adds no allocation. A #noalloc caller still needs an adequate bound on the callback.
- Permit repeated invocations and forwarding to another synchronous fn_ref parameter during the same call. Keep the binding, its address and all transitive loans valid through return. Reject return, storage, capture, conversion back to fn, transfer into tasks, crossing suspension and retention by foreign code. No ownership transfer or cleanup callback. Defer owning, mutable and consuming erased closures.
- A named async fn entry is separate from the computation it creates. The frame lives with the computation. The initial borrowed callback profile excludes async callables.

**Live execution and foreign boundaries.** Resolve stored fn entries through stable slots or equivalent thunks in live mode. A saved callback must see a compatible replacement on its next call after publication. Preserve slot identity across body edits. Include representation kind, calling convention and signature in compatibility checks. For a closure also compare expression identity, capture names and order, capture modes, field types, offsets, size and alignment. If identity is ambiguous or a live environment would become incompatible, refuse publication and keep the prior generation active. Never infer compatibility solely from equal byte sizes. Follow §6 for active calls and suspended frames.

A C100 fn is not automatically a C ABI pointer. An FFI adapter must validate the signature, calling convention and lifetime. A C function accepting a callback and a separate user-data pointer needs a matching trampoline and explicit retention policy. Reject a capturing callback for a bare C pointer. Keep any exported trampoline alive until foreign use has ended.

**Acceptance gates.** Run each group once its prerequisite is supported. Keep future fixtures outside the M1 manifest.

| Gate | Required observations |
|---|---|
| M2 plain fn | Pass and return a named function through an alias. Stored native fn uses one word. Indirect call returns the same result as direct call. |
| M3 live | Save a function value, patch its body, then call the saved value. A rejected signature change leaves the prior behavior intact. |
| Concrete captures | Two instances with different copied factors produce independent results. Reject conversion to plain fn. A captureless lambda can become fn. |
| Borrowed callbacks | Run example above. Invoke two different environment types through apply. Verify two-word reference layout and zero allocations for erasure, including an unoptimized build. |
| Negative cases | Reject borrowing a temporary, returning the borrowed pair, escaping through a task, weakening a contract, violating an effect bound and mutating a live shared capture. |
| Live closure layout | Swap two same-sized captures in a live environment. Reject the patch without changing existing results. |

### 5. Suspension, task ownership and cancellation

**First executable model.** Single-threaded cooperative interpreter, deterministic FIFO ready queue, virtual time and explicit yield points. A call to an async function evaluates arguments once left to right and creates a cold, move-only computation. Check executable preconditions at creation. No body executes before polling. await drives a cold computation or joins a spawned child, consumes the handle once and returns its declared value. Check postconditions once on normal completion before exposing the result. A trap terminates the execution as in the base profile.

**Storage.** Start with direct await and no escaping computations. Reject borrowed arguments and live loans across suspension in the first slice. Allow initialized copyable locals to cross suspension. Reject live owners, region handles and cleanup-sensitive resources at suspension until frame cleanup is implemented. A later checker may allow loans when the referent outlives the entire task, its address is stable and exclusive access is preserved. Scope alone does not prove address stability.

**Lowering.** Preserve an explicit suspend terminator with resume block and origin span. Compute live-across sets. Store the state tag and required values in a frame with initialized-field tracking. Resume only from pending. A completed or consumed frame cannot be polled again. Initially permit caller-provided fixed storage or explicit executor allocation. Charge dynamic storage to alloc. Reject unbounded recursive frame layouts unless explicitly allocated. Confirm equivalent results between interpreter and native lowering.

**Structured concurrency.** spawn consumes a cold computation into the innermost scope and returns a linear join handle. For the first slice require an explicit join on every normal path before leaving scope, including ?, return, break and continue. Reject leaked handles, use after join and handles captured outside scope. No detached tasks. Sibling tasks are concurrent without promising parallel execution. A scope may exit only once all children are terminal. Never silently discard a child error.

**Cancellation extension.** Start without cancellation. Later provide cooperative request tokens with explicit observation points and a typed Cancelled error in eligible return types. Cancellation requests do not free frames. An acknowledged cancellation must run the ordinary error-return cleanup path. Joining remains mandatory. A timeout or a child ignoring a token leaves a pending task. Never forcibly reclaim borrowed storage. Unregister pending I/O and invalidate stale wakeups before reuse.

**Parallelism extension.** Keep task migration off until a separate transfer and sharing model is checked. Require exclusive transfer or synchronized access. An effect annotation alone cannot establish data-race freedom.

### 6. Hot reload, proofs and fuzzing

A suspended frame counts as an active invocation. For initial live sessions defer publication of affected updates until the scope drains. Return a structured busy result with blocking function and generation IDs. An incompatible layout or callable interface requires restart. A later loader may pin a whole generation for existing tasks while routing new roots to a new generation. Never resume old frame bytes using new state numbers. Include generic arguments, layout, target features and actually consumed summaries in relevant fingerprints.

Preserve guard versus theorem behavior. If a mandatory proof is unresolved, keep the previous generation running. On resume retain facts about unchanged private values only. Reestablish facts derived from shared or external state. Prove postconditions on success and error exits. Defer #terminates on async functions until scheduler fairness and external completion assumptions are represented. Safety, termination and progress are separate reports.

Fuzz with a seed, virtual clock, scripted I/O, task IDs, ready-set choices, wake order and step budget. Replay records include source revision, target, executor version and exact schedule. Start with deterministic replay, then perturb ready-task selection and shrink inputs and schedules. Distinguish deadlock with no possible wakeup, pending external input, budget exhaustion, trap and property failure. Never perform real network or filesystem effects by default in background fuzzing.

### 7. Portable standard library

Ship a broad, versioned library with the toolchain. Avoid mandatory package downloads for supported everyday workflows. Link only reachable modules and runtime support. Maintain a small portable foundation and test availability on actual targets. Platform parity means a discoverable contract with explicit gaps.

| Layer | Initial modules | Dependency rule |
|---|---|---|
| core | std.core, std.mem, std.math, std.slice, std.text, std.io interfaces | No OS, heap, executor, implicit startup or mutable globals |
| alloc | std.collections, std.string, growable buffers | Explicit allocator capability or declared allocation effect |
| async | std.async, std.channels, virtual timers | Executor interface over core, optional allocation |
| hosted | std.fs, std.process, std.time, std.net, std.sync | Narrow target adapters, explicit capabilities |
| protocols | std.json, std.csv, std.http, std.ws, std.compress | Separate portable codecs from transport and allocation policy |
| developer | std.test, std.fuzz, std.proof | Fixtures and tooling stay out of ordinary binaries |
| later | std.sql, std.image, std.regex, std.xml, std.simd, std.linear, std.crypto, std.tls | Document provider choices, portability and conformance before stabilizing |

Core is always present. alloc, async and host capabilities are orthogonal. A web target may expose timers and fetch without local processes or raw sockets. A bare-metal target may supply a static executor without a heap. Reject unavailable imports with the missing capability, target and supported alternatives. Do not silently stub operations. Treat external providers as explicit toolchain components, especially audited TLS and cryptographic implementations. Keep the compiler core independent of them.

Suggested source boundaries when needed are std/core, std/alloc, std/async, std/host, std/protocols and runtime/platform/<target>. Logical module names are stable even when implementations vary. Preserve the existing dotted module resolver by using a separate toolchain-owned std root with canonical facade files such as std/http.c100. Internal helpers follow the ordinary path rule. Reject project modules shadowing std. No arbitrary search path precedence.

**First library demonstration.** Parse a length-prefixed message from a borrowed byte slice using core only. Run identical parsing code on an in-memory fixture, then a hosted file and a simulated async stream. Test truncated input and oversize lengths as typed errors. Verify the core artifact has no allocator, filesystem or executor dependency. This exercises portability before building dozens of modules.

### 8. Agent discovery

Emit a versioned symbol index from type checking and documentation tests. Include stable qualified ID, callable representation when applicable, type arguments, parameter modes, result, async kind, effects, allocation conditions, contracts, required capabilities, supported targets, error variants, examples, stability and source revision. Distinguish unavailable, unknown and verified. Keep semantic facts compiler-derived. Documentation supplies rationale, search terms and examples.

Proposed commands share one index with LSP and MCP. Search starts with deterministic lexical matching. No model or network service required.

```sh
c100 search "read file" --json
c100 describe std.fs.read --json
c100 examples std.fs --json
c100 capabilities --target wasm32 --json
```

Illustrative record for a future core function, not a claim of implementation.

```json
{"schema":1,"id":"std.slice.is_empty","revision":"example","kind":"sync","signature":"bool is_empty(slice<u8> bytes)","modes":["shared"],"effects":[],"allocation":"none","requires":[],"ensures":["result == (bytes.len == 0)"],"capabilities":["core"],"targets":"all-core","errors":[],"examples":["empty_bytes"],"stability":"proposed","verification":"unknown"}
```

Compile every published example under its declared profile. A changed ownership mode, effect or availability condition must invalidate the index entry. Compare CLI and editor results at the same revision.

### 9. Independent delivery slices

These are extension gates, independent of M1–M7 numbering. Start each when its prerequisites exist. Do not block self-hosting on completion of the library.

| Slice | Prerequisite | Acceptance criteria |
|---|---|---|
| A · Callable summaries | M2 functions | Reject an allocating callback in a #noalloc slot. Unknown cannot satisfy #noblock. Sync and async types never coerce. Test supported parts first. |
| B · Typed errors | Branches and return checking | Both tags round-trip. Reject missing arms and incompatible ?. Verify one evaluation, normal cleanup and postconditions on early return. |
| C · Generics | Concrete type identity and B | Two widths produce distinct instances. Repeated calls reuse one instance. Expanding recursion gives a bounded diagnostic. |
| D · Core library and index | Modules, slices and B | Message parser passes positive and truncated fixtures. No host imports. Metadata matches signatures and unsupported targets fail clearly. |
| E · Direct await | A, interpreter, control-flow liveness | Force pending then resume. Retain scalar locals, enforce preconditions once, reject live loans and double consumption. |
| F · Scoped tasks | E and linear handle tracking | Two children interleave deterministically. Reject early exit with live child. Defer patch during suspension and publish after drain. |
| G · Async I/O and cancellation | B, D, F and resource cleanup | Replay a cancellation race with virtual I/O. No stale wake, leaked handle, repeated cleanup or real external effect. |
| H · Native and multi-target | Stable interpreter behavior | Differential-test native and interpreted outcomes. Check host-free and hosted linkage separately. Measure edit-to-diagnostics and edit-to-publication with pending tasks. |

Record the actual supported slices in the repository. Keep unimplemented cases as design examples outside the passing test manifest. A feature becomes available only once syntax, semantics, diagnostics, backend support for the advertised profile and positive and negative tests agree.
