# Self-hosting C100 seed

Run from a trusted source root on Linux x86-64 with a C99 compiler and Clang. Set `C100_CLANG` to choose the Clang executable.

    sh bootstrap/stage0.sh
    build/c100 bootstrap

The first command builds the C99 driver. The second compiles and runs the [build coordinator](build.c100) with a [small host adapter](build_host.c). The coordinator builds three stages in a private directory, compares the last two executables byte for byte and requests one rename per stage. A compiler error or failed comparison preserves the previous stages. The individual renames are atomic. An interruption during final installation can leave a mixed set, so rerun the command after an interrupted installation.

For independent checks with Python 3 and Make, run the following command.

    make bootstrap

The target builds four stages from source. It needs no downloaded C100 binary or solver.

| Stage | Compiler used | Output |
| --- | --- | --- |
| 0 | Host C99 compiler | build/c100 |
| 1 | Stage 0, LLVM IR and Clang | build/stage1 |
| 2 | Stage 1, checked C and Clang | build/stage2 |
| 3 | Stage 2, checked C and Clang | build/stage3 |

## Reproducing one step

    build/c100 build compiler/seed.c100 --host bootstrap/host.c --opt 2 -o build/stage1
    build/stage1 build compiler/seed.c100 --host bootstrap/host.c --opt 2 -o build/stage2
    build/stage2 tokens compiler/seed.c100
    build/stage2 check tests/cases/min.c100 --json
    build/stage2 emit-c tests/cases/min.c100
    build/stage2 build tests/cases/min.c100 -o build/sample --opt 0
    build/sample

[The bootstrap script](../tools/bootstrap.py) compares lexical token boundaries against stage 0 on the seed and two examples. It compares generated C and Clang LLVM IR from stages 1–3 byte for byte and checks that stage 2 and stage 3 executables match. It runs the acceptance manifest with stages 2 and 3 at both optimization levels, plus positive, negative, host and tool-failure tests. A fixed point shows reproducibility for a specific toolchain. It provides no proof that the translation is correct.

The run fixes the locale, timezone, source epoch, working directory and flags, disables linker build IDs, feeds the generated translation unit on stdin, and checks the chosen Clang version before and after the build. The version and target appear in the log. Exact binary equality across different toolchains, library versions or machines is outside this test. Intermediate C and LLVM files remain in build/ for investigation.

## Frozen profile

[seed.c100](seed.c100) is the complete self-hosted compiler source. The profile covers every feature used by that source.

- One unqualified module and a required zero-argument i32 main.
- Three scalar types, `i32`, `u32` and `bool`, for constants, locals, parameters and return values. Top-level constants accept decimal or boolean literals. Only signed literals may have a leading minus.
- Named parameters, forward calls, mutual recursion and `void` functions.
- Initialized locals with explicit scalar types or `auto`, optional local `const`, assignment, lexical blocks, `if`/`else`, `while`, `break`, `continue`, `return`, void calls and `#check`. The initializer is checked before the name enters scope. Each block rejects statements after an unconditional jump.
- Checked `cast<i32>(x)` and `cast<u32>(x)` on integers. The operand is typed independently of the target and evaluated once. An out-of-range conversion traps with `T0009`.
- Checked `#pure`, `#noalloc` and `#noblock` promises on functions, including mutually recursive functions.
- Executable `#requires` and `#ensures` clauses on scalar and void functions. The seed checks predicates at runtime. Use stage 0 for static verification.
- Arithmetic and ordering on matching integers, equality on matching scalars, and boolean logic with short-circuit evaluation. A typed arithmetic peer or the enclosing declaration, argument or return type selects literal width. Unconstrained integers default to `i32`.
- The compiler rejects extensions beyond this profile. Use stage 0 for the wider development language, including imports, records, ownership, live edits and proofs.

For example, both sides of this comparison use `u32`. The leading decimal literal receives its width from the parameter.

```c
module bounds;
bool below_max(u32 x) { return 4294967295 > x; }
i32 main() {
    bool ok = below_max(4294967294);
    #check(ok);
    return 0;
}
```

A loop jump targets the innermost enclosing loop. A `continue` reevaluates its condition. The checker treats a loop as potentially falling through, even with a literal `true` condition. For example, this function infers `n` as `u32` and checks the conversion to `i32` on return.

```c
module jumps;
i32 main() {
    auto n = cast<u32>(0);
    while (true) {
        n = n + 1;
        if (n < 42) { continue; }
        break;
    }
    return cast<i32>(n);
}
```

Each invocation checks preconditions in source order before running the body.
Postconditions see the original parameter values and, for a non-void
function, the value of `result`. A shared exit checks them in source order
after evaluating the return expression once. A void function reaches the
same exit on either an explicit return or ordinary fallthrough.

```c
module guarded;
i32 next(i32 x)
    #requires(x < 2147483647)
    #ensures(result == x + 1)
{
    x = x + 1;
    return x;
}
i32 main() { return next(41); }
```

Predicates may contain scalar parameters, constants, comparisons, checked
arithmetic and boolean logic. Calls and casts in a predicate are rejected.
A false precondition traps with `T0004`, a false postcondition with `T0005`
and a failed body `#check` with `T0003`. Arithmetic traps retain their own
code and expression span. Replaced host stubs cannot carry contracts.

In this scalar profile, only substituted host stubs introduce effects. The
checker treats those effects as unknown and follows reverse call edges to
every caller, including calls inside an unreachable branch. Any of the
three promises on a function that can reach a host stub gives `E0600`.
Each function enters the worklist at most once. A pure function may still
trap or diverge. The seed rejects `#terminates` and explicit `#effects` lists.

After bootstrap, try the [midpoint example](../examples/midpoint.c100)
to exercise `#pure` with both contracts.

    build/stage2 build examples/midpoint.c100 --opt 2 -o build/seed-midpoint
    build/seed-midpoint

Run `python3 tools/test_seed_types.py`, `python3 tools/test_seed_flow.py`, `python3 tools/test_seed_contracts.py` and `python3 tools/test_seed_effects.py` to compare the seed stages with the stage-zero interpreter. These suites check wide literals, nested loops, block scope, inferred locals, recursive contracts, invalid declarations and trap spans at both optimization levels.

The scanner validates UTF-8 and records byte spans in indexed buffers. The first parser pass collects top-level signatures. The second resolves names, tracks fallthrough and builds each expression in token-indexed buffers. It propagates operand types before emitting typed temporaries and branches in C. Unsigned decimal literals are range-checked and emitted directly from their digits, avoiding any narrowing through the signed host interface. Calls consume already-evaluated argument values. Only the selected arm of a short-circuit expression evaluates its right operand. [seed_rt.h](seed_rt.h) checks each arithmetic domain and limits generated call depth to 512. No generated source reaches Clang until the compiler accepts the whole file.

The profile limits input to 2 MiB, tokens to 262,141, combined block and expression recursion to 128, parameters to 64 and expression temporaries to 1,024 per function. It reports the first error using byte offsets. Integer overloads, inferred function signatures, rich diagnostics and library-only builds are outside this profile.

## Host boundary

The [host bridge](../bootstrap/host.c) supplies checked buffer indices, source bytes, output, process arguments and Clang invocation through the [host ABI](../docs/ffi.md). Its nine i32 functions replace matching stubs only for an explicit host build. Stages 1–3 require the exact path bootstrap/host.c and literal-return stubs. Ordinary builds never substitute host implementations. Avoid enabling host mode for untrusted inputs.

The generated C references the runtime header in this directory. Build from the repository root. Finished ordinary executables use the system C runtime and can run independently of the source tree.
