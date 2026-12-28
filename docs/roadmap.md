# Delivery order and exit criteria

## M1 · Smallest honest compiler

Build a C99 seed in bootstrap/ with a root Makefile. Support make, make test and make clean. No package downloads. Expose build/c100 check FILE --json and build/c100 build FILE -o PATH --opt 0|2. Test on Linux x86-64. Discover Clang via C100_CLANG or PATH. Checking never requires Clang. Missing or failing tools return 2 and leave no new executable. Compile via textual LLVM IR. Provide a minimal runtime trap helper in C. No hand-written output per test. The code must work on unseen inputs.

M1 accepts exactly one unqualified module declaration and one i32 main() with zero or more #check statements then return expr;. Support decimal i32 literals, bool literals, parentheses, unary ! and -, all binary operators in the grammar, and no other values. A bare identifier in expression position produces E0301. Check both sides of short-circuit operators even if unreachable. Preserve evaluation order in emitted code. Source rejections must never invoke the backend. Use E0001 for malformed lexical input, E0100 for syntax, E0200 for well-formed unsupported features, E0301 for unknown names, E0400 for type mismatches and E0401 for out-of-range literals. T0001 is overflow, T0002 is division or remainder by zero, T0003 is a failed #check. Match the JSON envelope in compiler.md. Build output must run without the compiler daemon.

Exit when all manifest cases pass, including both optimization levels. Add tests for invalid UTF-8, multiple concurrent builds, a failing backend and unusual path names. Verify check with Clang unavailable. Document the toolchain and known omissions. No time spent on a daemon yet.

## M2 · Functions as units of work

Add i32/u32/bool functions, parameters, forward references, locals, assignment, if, while, function aliases and indirect calls. Add #requires, #ensures, #pure and #noalloc with runtime enforcement and effect checking. Add the checked IR interpreter. Run examples/midpoint.c100 and examples/callback.c100 through interpreter and native builds. Include calls with violated contracts and an impure indirect target. Differential-test generated scalar programs including traps.

## M3 · Incremental and live

Introduce per-declaration queries, checked snapshot publication and interpreter slots. Test that an edit changes behavior through an existing function handle. Stale work must lose a revision race. Reject incompatible patches atomically. Compare 1,000 deterministic edits with clean rebuilds, including malformed comments and signature changes. Benchmark before adding a native hot loader.

## M4 · Storage and lifetimes

Add remaining integer types, modules, structs, arrays, views, owners, loans and regions. Require negative cases for double free, free with a later loan use, use after move, invalid reborrow, alias mutation, branch leaks, loop-carried loans, escaped region views and overflowing allocation sizes. Include positive last-use and region-exit cases. Add explicit-copy and shared-borrow closures after loan analysis. Test persistent state across compatible edits.

## M5 · Proof and continuous testing

Add #prove, #invariant, proof reports, strict verification and reproducible fuzz/replay. Later add #decreases and #terminates. Run a deliberately faulty midpoint using (a+b)/2, shrink its overflow input, then prove the corrected variant. Force a timeout and verify guard retention or mandatory rejection. Ensure an unsafe patch never replaces a working version. Compare proof reuse against fresh verification after contract edits.

## M6 · Freeze the seed and self-host

Select and document a finite seed profile. Include every feature used by the self-hosted source. Start with the lexer written in C100 and compare token dumps. Then port parsing, resolution, IR, checking, diagnostics and emission in dependency order. Add a small audited host bridge for byte I/O, buffers and process invocation. Keep stage 0 in C99 buildable from source with no downloaded compiler binary. Freeze it once it can build the new compiler.

1. Host C compiler builds stage 0 from bootstrap/.
2. Stage 0 builds compiler/ into stage 1.
3. Stage 1 compiles the same sources into stage 2.
4. Stage 2 repeats to produce stage 3. Compare deterministic IR and executable bytes under pinned tools, flags, paths, locale and build IDs. Investigate differences.
5. Run the full supported corpus with stages 2 and 3. Fixed-point equality tests reproducibility only.

## M7 · Distribution and scale

Add LSP and agent adapters, native live loading, FFI profile, cross-target layout tests and optional proof backends. Prioritize measured bottlenecks. Propose generics and macros separately. A custom native backend needs benchmark evidence. No dependency on a particular AI provider.
