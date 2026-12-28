# Original kickoff

This is the original M1 brief. For the built compiler and current scope, see [README.md](README.md).

Implement M1 in this repository end to end. Read AGENTS.md and docs/roadmap.md first. Begin with python3 tools/test.py --lint and inspect the manifest. Build the real C99 seed frontend, type checker, checked control flow, textual LLVM emitter, tiny trap runtime and CLI. Use the module boundaries in docs/compiler.md without creating unused framework code.

Run the acceptance harness against build/c100, add the extra M1 edge cases, and demonstrate a new program outside the fixture set. Check runtime behavior at both optimization levels. If Clang is unavailable, continue the frontend and emitter, run everything possible and report the exact missing validation. Do not weaken expectations or substitute a mock. Update README.md and bootstrap/README.md with working commands and actual support. Stop after M1 and report remaining risks and a concrete M2 plan.
