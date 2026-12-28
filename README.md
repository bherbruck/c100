# C100  /  Design draft 0.1

C100 is a small systems language for short edit cycles. A function has an interface a caller can depend on, an implementation that can change, and a set of obligations the compiler can report independently.

```c
module demo;

#pure
u32 midpoint(u32 a, u32 b)
    #requires(a <= b)
    #ensures(a <= result && result <= b)
{
    return a + (b - a) / 2;
}

i32 main() {
    #check(midpoint(40, 44) == 42);
    return 0;
}
```

This repository contains a proposed language, an implementation plan and runnable acceptance harness. No compiler has been implemented yet. The example above targets M2. The full draft is a design target, with narrower milestone profiles defined in the roadmap.

## Start here

1. Read [the language](spec/language.md) and [grammar](spec/grammar.md).
2. Read [the compiler design](docs/compiler.md) and [milestones](docs/roadmap.md).
3. Give [the kickoff prompt](START.md) to Codex from the root of this directory.
4. Run `python3 tools/test.py --lint` today. After M1 run `python3 tools/test.py --compiler build/c100`.

Python is test tooling only. The seed implementation uses ISO C99 with a small host adapter. Native builds use external Clang/LLVM. No vendored compiler or third-party libraries in the core. First reference host is Linux x86-64. No project license has been selected.

## Repository map

| Path | Responsibility |
|---|---|
| bootstrap/ | Finite seed compiler and build instructions |
| compiler/ | Self-hosted implementation, eventually the only feature-development tree |
| runtime/ | Trap, allocation, OS and live-session support |
| std/ | Library written in C100 |
| spec/ | Normative draft, syntax and safety semantics |
| docs/ | Implementation decisions, interfaces, validation and milestones |
| tests/cases/ | One source per independently executable expectation |
| examples/ | Programs for readers and future integration tests |
| bench/ | Incremental edit and runtime measurements |
| tools/ | Developer scripts independent of compiler internals |

Commit decisions with their examples and tests. Keep generated IR, caches and stage binaries out of source control.
