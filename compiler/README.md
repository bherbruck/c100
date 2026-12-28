# Self-hosting C100 seed

Run from the repository root on Linux x86-64 with a C99 compiler, Python 3 and Clang on PATH. Set C100_CLANG to choose a specific Clang executable.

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

The run fixes the locale, timezone, source epoch, working directory and flags, disables linker build IDs, feeds the generated translation unit on stdin, and checks the chosen Clang version at each stage. The version and target appear in the log. Exact binary equality across different toolchains, library versions or machines is outside this test. Intermediate C and LLVM files remain in build/ for investigation.

## Frozen profile

[seed.c100](seed.c100) is the complete self-hosted compiler source. The profile covers every feature used by that source.

- One unqualified module and a required zero-argument i32 main.
- Top-level const i32 declarations initialized by decimal literals, optionally negative.
- Functions returning i32 or void, with named i32 parameters. Forward calls and mutual recursion are supported.
- Initialized i32 locals, assignments, lexical blocks, if/else, while, return, void calls and #check.
- M1 integer and boolean expressions, all M1 operators, direct calls and references to local variables, parameters and constants. Boolean values are temporary expressions only.
- The compiler rejects extensions beyond this profile. Use stage 0 for the wider development language, including modules, records, storage, contracts, live edits and proofs.

The scanner validates UTF-8 and records byte spans in indexed buffers. The first parser pass collects top-level signatures. The second resolves names, checks types, tracks fallthrough and emits a sequence of typed temporaries and branches in C. Calls consume already-evaluated argument values. Only the selected arm of a short-circuit expression evaluates its right operand. [seed_rt.h](seed_rt.h) checks each arithmetic domain and limits generated call depth to 512. No generated source reaches Clang until the compiler accepts the whole file.

The profile limits input to 2 MiB, tokens to 262,141, combined block and expression recursion to 128, parameters to 64 and expression temporaries to 1,024 per function. It reports the first error using byte offsets. Integer overloads, inferred declarations, rich diagnostics and library-only builds are outside this profile.

## Host boundary

The [host bridge](../bootstrap/host.c) supplies checked buffer indices, source bytes, output, process arguments and Clang invocation through the [host ABI](../docs/ffi.md). Its nine i32 functions replace matching stubs only for an explicit host build. Stages 1–3 require the exact path bootstrap/host.c and literal-return stubs. Ordinary builds never substitute host implementations. Avoid enabling host mode for untrusted inputs.

The generated C references the runtime header in this directory. Build from the repository root. Finished ordinary executables use the system C runtime and can run independently of the source tree.
