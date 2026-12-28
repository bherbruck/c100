# Working on C100

Read README.md, spec/language.md, spec/grammar.md, docs/compiler.md and the current milestone in docs/roadmap.md. START.md is the initial task. Run commands from this directory.

- Keep the implementation within the requested milestone. Preserve the stage-0 C99 bootstrap path and all conformance cases. Add a minimal reproducer with every fix.
- Separate source errors, tool failures, program traps and proof uncertainty. Never silently drop syntax, guards or failed proofs. Do not infer safety from passing fuzz tests.
- Keep language rules in the frontend and checked IR. Do not rely on host C overflow behavior. Validate sizes, bounds, recursion depth, allocation failures and subprocess errors. Never build shell commands out of source paths.
- Keep diagnostics stable and deterministic. Compare optimized and unoptimized runs. Test fresh versus incremental results once available.
- If the design needs a change, document the conflict, proposed rule and example. Record the smallest compatible decision with a test. Flag incompatible changes for the owner.
- Leave generated outputs in build/ or private temporary directories. Summarize commands run, actual outcomes, unsupported behavior and the next failing case. Never mark a skipped test as passing.
