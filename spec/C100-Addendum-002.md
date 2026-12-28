# C100 Addendum 002 · C100 builds C100

This addendum sets the direction for tooling and compiler development. It preserves the language and ABI decisions in [Addendum 001](C100-Addendum-001.md). Each change needs tests and an implementation status. Proposed commands and exit criteria below describe targets.

## Tooling ownership

C100 should be able to build, test, verify, document, debug, package and update itself and ordinary projects with a single installed toolchain. A clean checkout should have a small, auditable source bootstrap. Build logic belongs in C100 as soon as the self-hosted profile can express it. A command that delegates its work to Make or Python counts as a migration step.

* Give the driver a common project model for build, run, test, watch, benchmark, proof, fuzz, formatting, documentation and editor or agent requests. Share resolved modules, diagnostics, target configuration, build dependencies and invalidation rules. Keep single-file commands useful.
* Use an explicit, deterministic project graph with local modules and immutable, locked inputs. Ordinary builds must work offline. Separate fetching from building. Record tool versions, target, ABI, effects, flags and input identities in artifact and cache keys. Publish outputs atomically. An interrupted or rejected build must leave the last usable output intact.
* Implement the build planner, test runner, formatter, documentation and discovery tools, protocol servers, dependency management, packaging and release checks in C100. Keep the platform boundary small and reviewable. Use argument vectors for subprocesses. Do not silently execute project hooks during discovery.
* Make and Python may remain as compatibility launchers and independent test oracles during migration. Remove each from the required path once its replacement passes clean, incremental, failure and concurrency tests from a source-only checkout and from the distribution. Keep the C99 source bootstrap until another reproducible, auditable path exists. Track the host compiler, linker and target runtime separately. Replacing Clang or the system linker needs its own correctness, portability and performance evidence.
* CI must exercise the independent path on a machine without Make or Python before claiming independence. Require reproducible stages 2 and 3, conformance and negative tests, sanitizer coverage, verification and an extracted-distribution smoke test. Document which tools and external prerequisites each step actually uses.

## Immediate compiler priorities

1. **Incremental semantics.** Track declaration and dependency identity across checked snapshots. Invalidate callers when a consumed signature, contract, layout, inferred effect, specialization or ownership fact changes. Reuse only validated results and rebase all bindings and locations onto the candidate. Count actual skips and rechecks. Compare accepted and rejected edits against clean builds.
2. **Native patches.** Compile changed functions and dependent code only. Retain compatible entries, closures and trap locations through stable slots. Validate the full candidate before switching. Bound retained code and retire it after calls and tasks drain. Report how many functions were emitted and when a full rebuild occurred. Measure the existing backend before evaluating ORC JIT.
3. **Self-hosting.** Expand scalar typing and control flow, then module resolution, aggregates, ownership, effects and the remaining frontend and backend features. Run the same positive and negative corpus on the development and self-hosted compilers as each feature lands. Keep every unsupported case explicit.
4. **Dogfooding.** Measure real edits to the compiler and its tooling. Include save-to-diagnostic and save-to-first-correct-result latency, p50 and p95, reused work, cold and warm runs, peak memory and command lines. Distinguish interpreter calls, native publication and rebuilding a compiler executable. Keep synthetic scale tests alongside these results.
5. **Shared compiler sessions.** Allow successive tools and agents to use a project-scoped, authenticated local process. Serialize publication. Reject stale revisions, preserve the last valid program and isolate users and configurations. Bound resources and handle disconnects. Keep one-shot operation available. Cache persistence across process restarts needs independent format validation and invalidation tests.

## Acceptance evidence

Publish reproducible commands and measurements with the implementation. Functional parity and correct diagnostics take precedence over speed. Keep the original [roadmap](../docs/roadmap.md) acceptance cases runnable while replacing their orchestration. Track current support in the [tooling status](../docs/tooling.md).
