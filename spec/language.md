# C100 language reference · draft 0.1

## 1. Scope and conformance

A conforming implementation of a milestone accepts its specified subset and diagnoses unsupported constructs. This reference defines intended behavior even where implementation is deferred. The grammar governs spelling. This document governs meaning. Resolve conflicts by recording a decision and a regression case before widening the language.

Ordinary code has defined behavior. An operation either produces its specified value, is rejected during checking or reaches a defined trap. Unsafe foreign boundaries have explicit obligations. A compiler defect, a dishonest foreign implementation or host failure can invalidate guarantees. No claim of verified machine code is made.

## 2. Source, modules and names

A file ends in .c100 and starts with one dotted module name. In a multi-file build, a root directory maps a.b to a/b.c100. A single explicitly supplied root file may have any basename. Each module owns one file. Import brings only the final module component into scope. Imported public names require qualification. Reject cycles, colliding imports and ambiguous paths. No headers, textual inclusion, overloading or implicit module search outside declared roots.

Collect all top-level signatures before checking bodies. Mutually recursive functions within a module are legal. Functions, constants, types and module qualifiers share a namespace. Local bindings become visible after their initializer. Reject shadowing of visible names. Blocks are lexical. Top-level bindings are immutable constants evaluated with checked scalar operations. No mutable globals. Pass program state explicitly. A native executable exports exactly one root i32 main() with no parameters. Libraries omit it.

## 3. Values and expressions

| Type | Semantics |
|---|---|
| i8, i16, i32, i64 | Two’s complement signed integers |
| u8, u16, u32, u64 | Unsigned integers |
| usize, isize | Distinct address-width integer types, initially 64 bits |
| bool | true or false, no numeric truthiness |
| void | No value, allowed only as function result |
| T[N] | Inline array of positive constant length N |
| slice<T>, slice_mut<T> | Shared or exclusive borrowed contiguous view, length in elements |
| T*, mut T*, own T* | Shared borrow, exclusive borrow, unique allocation owner |
| fn(A, B) -> R | Non-null function value with optional contract |
| struct, enum | Nominal record or closed enumeration |
| type | Transparent alias |

Floats, variadics, raw address manipulation, nullable references, unions, threads and user-defined operators are outside 0.1. Proposed follow-up work includes IEEE floating-point with an explicit NaN and rounding model, tagged payloads and recoverable allocation failure. No implicit heap boxes, GC, exceptions or destructor calls.

Evaluate operands, arguments, fields and array elements once, left to right. Evaluate an assignment destination before its right side. Hold exclusive access to the destination for the write, allowing ordinary scalar reads from it during RHS evaluation but no conflicting mutation or invalidation. Boolean && and || short-circuit. Conditions require bool. Equality works on identical integers, bool or same enum. Ordering requires identical integer types. Function values and pointers have no equality operator.

Decimal literals coerce only when representable. Use an expected integer type from assignment, parameter, return or typed arithmetic peer, otherwise default to i32. In a comparison infer operand types independently of the bool result. Reject ambiguous or mismatched widths. A leading minus on a literal is applied before range checking. No widening or narrowing conversions by default. cast<T>(x) checks integer range and traps on loss. Arithmetic retains operand type. Division truncates toward zero. Remainder has the dividend’s sign or is zero. Zero divisor and signed minimum divided or remaindered by -1 trap. Addition, subtraction, multiplication and negation trap on overflow, including unsigned underflow. No implicit wrap in optimized builds. Negative unsigned literals are ill-typed.

An unconditionally invalid literal, constant expression in a const declaration or malformed array size is a compile error. Ordinary expression failures such as 1 / 0 in a function retain runtime semantics even if folded. A skipped branch never traps. A trap stops execution before the invalid operation, with a stable code and source span. No unwinding or user recovery. The reference executable exits 101 on a language trap and writes the code to stderr. Infrastructure failures are distinct.

## 4. Statements and data

Every local has an initializer. auto infers its complete type. const forbids rebinding and mutation through the binding. A writable local can be assigned a value of the same type. A non-void function must return on all reachable fallthrough paths. Reject unreachable statements after an unconditional return in the same block. if and while require blocks. break and continue refer to the nearest loop. No fallthrough switch or goto.

Struct literals must supply each field once in declaration order. Arrays infer their length from the initializer and require a homogeneous nonempty sequence. Array and slice .len returns usize. Indexing requires usize and traps unless index < length. view(a, lo, hi) borrows [lo,hi) with 0 <= lo <= hi <= a.len. view_mut additionally takes an exclusive loan. Zero-length views cannot be dereferenced. No pointer arithmetic. Enum members use Type.Member. Access a borrowed record by p.field with automatic dereference. Dereference other borrows with *p.

## 5. Ownership

An owner is a linear resource. alloc(value) initializes a fresh allocation and returns own T*. Allocation failure traps. A type containing an owner is linear. Copyable values include scalars, shared borrows, plain functions and aggregates of copyable fields. An exclusive borrow is noncopyable and expires at last use. No implicit transfer out of a named linear place. A temporary owner must flow directly into a binding, parameter, return or free. Owner parameters consume an explicit move from a named binding. free(p) consumes a live owner directly and releases exactly its allocation. In 0.1 allocated payloads cannot contain owners or borrows. Linear records and arrays containing owners are reserved until fieldwise consumption is specified. Reject nested owners, partial moves and abandoning a live owner on a normal exit.

```c
i32 read(i32* p) { return *p; }

i32 answer() {
    own i32* p = alloc(42);
    i32 n = read(p);
    free(p);
    return n;
}
```

| Operation | Required condition | Result |
|---|---|---|
| &x or implicit owner-to-shared argument | Live, no exclusive loan | Shared loan |
| &mut x | Live writable place, no loans | Exclusive loan |
| move p | Live, unborrowed owner | Source consumed |
| free(p) | Live, unborrowed allocation owner | Source consumed |
| Reassign consumed writable binding | Same type, no outstanding loans | Live again |

While exclusively borrowed, only the borrowing path may access the referent. Shared loans freeze mutation. Reborrow within the parent loan only. In the initial checker treat all projections of a root as overlapping. Track loans across copies, calls, branches and loop backedges. At a join require agreement on linear liveness along all reaching paths. Use backward liveness to bound loans, including paths through closures. An ordinary parameter borrow cannot escape the call. For 0.1 reject borrowed returns, borrowed aggregate fields and storage of borrows in longer-lived locations. Rejection is preferable to guessing a lifetime.

arena name { ... } creates a lexical region. alloc(name, value) returns an exclusive region borrow. It cannot be freed individually or escape. Region contents must be copyable and borrow-free. Release all storage on every normal scope exit including return, break and continue. Region handles cannot be passed as values. Check size and alignment arithmetic before allocation. Arena release is a specified scope operation.

## 6. Functions and effects

Functions can be assigned, passed, stored in records and returned. Types include parameter modes, results, effects and contracts. Parameter names in a type alias are available in its contracts. Treat names positionally when comparing contracts. An uncontracted function type promises no postcondition and permits no precondition stronger than true. A replacement must accept every input permitted by the destination, guarantee its postconditions and require no extra effects. Initially accept identical normalized contracts and effect subsets only. Reject other conversions until implication is checked. No silent loss of a precondition.

```c
type Op = fn(i32, i32) -> i32;
i32 add(i32 x, i32 y) { return x + y; }
i32 apply(Op f, i32 x) { return f(x, 1); }
```

A captureless lambda coerces to a plain function. Capturing lambdas have distinct inferred inline environment types. fn[x] copies a copyable value, fn[&x] takes a shared loan. Captures are read-only. A captured borrow lives through the last closure use. Initial closures stay local, cannot be returned, boxed or coerced to a plain function. Reserve move captures until consuming closures have a specified destruction path. Example: auto scale = fn[k](i32 n) -> i32 { return n * k; };

Infer transitive effects by fixed point over calls. #noalloc excludes heap and arena allocation, including indirect calls without this promise. #pure implies #noalloc and excludes I/O, foreign calls, resource consumption, mutable external reads and writes through arguments. Local scalar mutation is allowed. A pure function can still trap or diverge. Calls through an unconstrained function type conservatively allow all effects.

## 7. Contracts and verification

Directives are syntax checked by the compiler. No textual macro expansion. Contract expressions are bool, side-effect free and finite. Initially allow scalar values, comparisons, boolean operators, checked arithmetic and .len only. No calls, allocation or dereferencing in contracts. Parameters in clauses denote entry values, result denotes the returned value. Multiple clauses of the same kind form an ordered short-circuit conjunction. Undefined contract arithmetic is itself a failure. Reject result outside non-void postconditions.

| Construct | Meaning | Unknown outcome |
|---|---|---|
| #requires(P) | Caller must establish P at entry | Guard before body |
| #ensures(Q) | Callee must establish Q at each normal return | Guard before publishing result |
| #check(P); | Local executable assertion | Guard here |
| #prove(P); | Local theorem on every reaching path | Reject executable |
| #invariant(P) | Holds before first loop test and every later test | Guard each visit |
| #decreases(E) | Unsigned variant strictly decreases per backedge | Must prove |
| #terminates | Every permitted execution returns normally | Must prove |

Reject a refuted mandatory theorem. A timeout is unknown. Ordinary guards remain executable even if a failing example is known. Report a witness separately. Runtime contracts always apply at unchecked entry boundaries. Never use a clause as a premise before checking it or discharging its obligation. A loop invariant can be assumed only after establishment and preservation or at a guarded point. For recursion initially reject #terminates on recursive cycles. A normal-return guarantee alone permits traps and divergence.

Strict verification requires proof of all safety and contract obligations in the selected reachable scope, including arithmetic inside specifications. Report termination separately. Distinguish infeasible preconditions from useful proof. A checked executable can enforce a contract by trapping. That does not prove success for all legal inputs. Fuzz coverage never constitutes proof.

## 8. Boundaries and extensions

0.1 is single-threaded with no source-level unsafe escape hatch. Initial native interface is main and fixed private runtime calls. The next FFI profile should require explicit unsafe adapters, representation declarations, target layout tests, callback lifetime rules and effect summaries. Never equate a live function handle to a C function pointer. Supply stable thunks or disallow export. No C source compatibility promise.

Generic functions, typed hygienic macros, #comptime, external proof certificates, #persistent and #migrate are reserved design work. Introduce each with grammar, expansion or evaluation limits, dependency tracking and negative tests. The first implementation should reject all reserved constructs.
