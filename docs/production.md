# Production readiness

C100 is in development. Passing a bootstrap or an individual milestone
does not establish production readiness. The [maintainer decisions](https://github.com/bherbruck/c100/issues/5#issuecomment-8148362300)
define the first production target as Linux x86-64. Retain the freestanding
AArch64 checks. Track hosted AArch64, macOS and Windows separately.
Licensing remains undecided.
The [draft language](../spec/language.md) and the three addenda remain
the source of detailed requirements.

## Numerical semantics and verification

Track each acceptance test in the [proof checklist](certificates.md)
and [rule matrix](certificate-coverage.md).

- [x] P0. Report versioned obligation coverage, unsupported sites, unknown
  outcomes and omissions. Keep existing guard and verifier outcomes intact.
- [x] P1. Independently replay integer midpoint arithmetic and range claims.
  Reject changes to the premise, conclusion, coefficients or dependencies.
- [x] P2 entry gate. The maintainer approved [§2](../spec/C100-Addendum-003.md#2-numerical-profile)
  as written. Round decimal literals directly to the selected format,
  use binary64 by default and require explicit conversions between formats.
- [x] [P2 implementation](float-testing.md). Check binary32 and binary64,
  decimal conversions, explicit fused operations, subnormal results,
  signed zeros, infinities and NaNs against the independent evaluator,
  interpreter and native code at both optimization levels.
- [x] [P3 product and increment rules](float-proofs.md). Bind exact rounding and rational bounds to typed source operations.
  Certify the product example and replay both the tight-bound failure
  and increment counterexample. Reject nonfinite conversion to real values.
  The [integer encoding exercises](rounding.md) are preliminary evidence.
- [x] Check [fused and separate multiply-add bounds](multiply-add-proofs.md) and replay exact tie cases.
- [x] P4. Replay [imported product lemmas](numerical-dependencies.md), invalidate dependents on edits and reject stale live updates. Measure construction, cache handling and replay separately. General proof composition remains open.
- [x] P5. Audit [all admitted rule families](certificate-coverage.md), their claims, positive replays and adversarial inputs. The [executable matrix](../tools/test_certificate_matrix.py) also checks explicit omissions. Broader coverage still requires new rules.

## Full self-hosting and C100 tools

[Issue #6](https://github.com/bherbruck/c100/issues/6) defines the cutover.
The [component inventory](implementation.md) assigns migration work.
The C99 source bootstrap and independent oracles keep separate jobs.

### Which compiler can rebuild itself?

The standalone installation can rebuild its compiler, planner, formatter
and language server directly from C100 source. The compiler emits the
runtime into LLVM modules. The installation includes library sources
and uses shell adapters for file and process operations. The
[offline test](../.github/installed-package-ir.sh) audits executions
and linker inputs, then compares the archive built from a clean source
tree with the cold bootstrap's archive. It also [rebuilds an edited
compiler and planner](self-rebuild.md#offline-upgrade-with-edited-sources)
and substitutes one old executable at a time. The [first installation](../README.md#first-installation-from-source)
and later source upgrades both install only the standalone tree.
The separate development distribution still includes the C99 driver.

### Cutover checks

- [x] [Build midpoint](seed-native.md) and arithmetic and contract failures using the installed C100 compiler, LLVM and a linker. Audit subprocesses and inputs offline with no C frontend, headers, stage zero, Make or Python. Reject unsupported features without fallback.
- [x] [Rebuild the direct compiler](self-rebuild.md) from the complete seed source. Compare three generations of LLVM IR, objects and executables and run the acceptance manifest. Compare stage 2 and 3 checked instructions, interpreter results, diagnostics and LLVM translations on all 26 cases. Validate interpreter values and diagnostic codes against the manifest.
- [x] [Upgrade a source checkout](direct-dist.md#build-a-clean-source-checkout-with-an-installed-compiler) with the previous standalone release. Compare the resulting archive with the independent bootstrap.
- [x] Publish a [compressed standalone release](direct-dist.md#publish-a-compressed-standalone-release) with the installed planner and C100 archive tools. Verify the decoded bytes and reject stale or competing output.
- [x] Have stages 2 and 3 independently check the [locked standard library](direct-dist.md#rebuild-an-installed-compiler-and-tools). Compare strict proof reports, LLVM IR and object bytes before publication. The catalog covers all 26 bundled modules. Host adapters and additional runtime ports remain separate requirements.
- [x] Regenerate the [checked runtime policies](seed-parallel-map.md#regenerate-the-checked-functions) with the stage 2 and 3 tools. Use the regenerated source to build stage 3. Reject changes from either generator before publication.
- [ ] Rebuild the full hosted runtime, library and tools from C100 on that path. Compare stages 2 and 3 and repeat the entire parity corpus.
- [ ] Move runtime policy and compiler services to C100. Use narrow OS interfaces, keep foreign code opt-in and inventory every component and tool dependency.
- [ ] Make the self-hosted toolchain the installed default after parity, publish the evidence and remove the old development engine from the distribution.

- [x] Run [the source validation plan](ci.md) through C100 in an isolated Linux environment without Make or Python.
- [x] Check [fused, separate and imported multiply-add contracts](seed-float.md) at every stage.

- [ ] Compare the development compiler and self-hosted stages on the
  same full positive and negative corpus, including diagnostics and spans,
  ownership, effects, tasks, numerical semantics, generics, callable layouts,
  verification and native behavior. The [seed](../compiler/README.md)
  currently implements a subset.
- [ ] Move the remaining frontend, checked IR, backend, live compiler and
  [tooling](tooling.md) paths into C100, with audited platform interfaces.
  Test from committed source and the distribution without Make or Python.
  Retain independent validation, compare stage 2 and 3 binaries and require
  token, generated C and optimized IR agreement.
- [x] Reuse unmodified scalar bodies across imported live programs and
  [measure entry edits](../bench/project-reuse.md) through the first
  result in both engines. Resolve the complete graph, remap calls and
  constants, recheck changed bodies and reject stale locks.
- [x] Run [named and foreground live sessions](direct-dist.md#share-a-running-session)
  on files and projects with pinned native tools. Reject a failed
  certificate before replacing a working generation. Keep existing
  handles stable on opt-in private helper insertion.
- [ ] Preserve project locks, artifact identity and atomic replacement
  under failure and concurrency. Compare clean checks with incremental
  edits and shared sessions. Track real compiler edits through diagnostics
  and first execution, with memory, cold cost, median, P95 and reuse counts.

## Application performance and concurrency

Work follows the [self-hosting cutover](#full-self-hosting-and-c100-tools).
Use the same checks, traps, source spans and transactional guarantees at
both optimization settings. Keep timing separate from CI correctness.

- [x] [#7](https://github.com/bherbruck/c100/issues/7) Make full O2 the
  standalone release default, test both pipelines and compare the six
  kernels and combined versus split fixtures. See the
  [paired release measurements](../bench/pipeline-results.md).
- [ ] [#8](https://github.com/bherbruck/c100/issues/8) Compare geometric,
  text, allocation, service and parallel workloads against C, C++ and Rust.
  Validate complete outputs and record unsupported runs. The
  [3D transforms and bounding boxes](../bench/geometry.md) have results.
  The [serial mesh fixture](../bench/mesh.md) validates indexed inputs,
  normals, areas, bounds and invalid indices. It includes a public file
  adapter and [edit timings](../bench/mesh.md#an-edit-through-the-first-validated-result).
  [Public borrowed views](../bench/mesh-views.md) now cover complete
  8,192-face meshes and serial call timings across six builds. Parallel
  meshes and a comparison with strict square root remain open in the
  [consumer follow-up](https://github.com/bherbruck/c100/issues/8).
  [Arena and collection growth](../bench/alloc.md) and
  [UTF-8 and JSON](../bench/text.md) compare six builds with full output
  checks. The [bounded owner pool](../bench/alloc.md#bounded-owner-storage) brought
  full O2 growth and arena churn to 1.09× and 1.62× the C CPU time on
  the measured host. Fast code generation, UTF-8 and JSON still have
  gaps. The [map comparison](../bench/map-scaling.md) measures first
  and warm dispatches for uniform and skewed batches with one CPU.
  Service workloads and multicore comparisons with the same controls
  remain open.
- [ ] [#9](https://github.com/bherbruck/c100/issues/9) Reuse bounded
  workers. Preserve deterministic serial execution, isolation, ordered
  failures, cancellation, joins, generation lifetime and atomic output.
  The [process pool](seed-parallel-map.md#direct-llvm-workers) has
  [measurements](../bench/pool.md) and failure tests. Checked C100 handles team width, growth,
  dispatch, buffer validation, isolated startup, persistent worker
  handshakes, shared mapping lifetime, the worker claim loop,
  failure ordering and teardown. LLVM still handles individual atomics,
  typed job calls, data movement and system calls.
  [Explicit shared-memory threads](seed-parallel-map.md#joined-shared-memory-threads)
  join each batch and reuse the same bounded team across calls.
  Compare [fresh and reused Linux threads](../bench/pool.md#scoped-shared-memory-comparison)
  against serial and isolated or pooled processes on identical input.
  Measure staging, startup and the crossover
  by workload. Test cancellation, trap rollback and an in-flight edit
  across backends. Keep explicit process isolation available.
- [ ] [#10](https://github.com/bherbruck/c100/issues/10) The
  [opt-in C100 policy](seed-parallel-map.md#opt-in-cpu-limits) caps
  workers from caller-supplied limits, including affinity and quota.
  [Measured per-lane minimums](../bench/worker-grain.md) can keep
  cheap maps on the caller. The best width depends on worker cost.
  [Range claims](../bench/map-ranges.md) reduce queue traffic on large
  uniform integer maps. Variable-cost jobs retain per-item scheduling.
  Measure the serial crossover with uncontended CPUs, coordinate
  simultaneous callers and compare chunking and bounded stealing with
  the simple queue before making automatic choices.
- [ ] [#11](https://github.com/bherbruck/c100/issues/11) Prove disjoint
  writes and safe captures across parallel constructs in both compilers.
  Reject uncertain access even with one worker.
- [ ] [#12](https://github.com/bherbruck/c100/issues/12) Extend
  [indexed parallel loops](parallel-map.md#indexed-parallel-loops) beyond
  one assignment over fixed arrays. General ranges, automatic host
  sizing under #10 and controlled throughput
  measurements under #8 remain open. The [paired runner](../bench/worker-grain.md#indexed-loops-and-whole-array-maps)
  checks map and loop code equivalence with opt-in C100 worker plans.
- [ ] [#13](https://github.com/bherbruck/c100/issues/13) Add structured
  CPU work with linear handles, bounded admission and replay. Keep the
  cooperative executor responsive while joining. A compiler-generated
  dispatcher covers two named scalar workers. Broader scopes still
  need capture checking and heterogeneous result types. Extend
  the [installed thread join](seed-async.md#shared-memory-pair-continuations)
  to general admission, multiple waiters, replay of external completions,
  live generation ownership and equivalent execution in all backends.
- [ ] [#14](https://github.com/bherbruck/c100/issues/14) Support [whole-array and slice calls](parallel-map.md#whole-arrays-and-slices)
  to both map variants with an optional count. A named fixed array can
  also initialize a new result with `auto output = parallel_map(input, worker);`.
  The current default is one
  worker. Host-aware selection under #10 remains open. Dynamic results
  require explicit storage.
- [ ] [#15](https://github.com/bherbruck/c100/issues/15) Combine monotonic
  deadlines, nonblocking I/O and CPU completions with bounded queues and
  cancellation. Preserve virtual time and deterministic offline replay.

## C interoperability

- [x] Export pure scalar functions to [C99 callers](c-api.md) with a generated header and recoverable trap status.
- [x] Generate Linux x86-64 headers for [imports](c-imports.md) and [exports](c-api.md) including scalar views and flat records. Compare the [seed import header](seed-imports.md) with stage zero.
- [x] Compare [all four stages](seed-exports.md) on generated declarations, C object imports, native export calls, layouts, traps and transactional outputs.
- [x] Bind [typed callback registrations](c-api.md#typed-callbacks) to a generation, drain earlier calls and reject stale replacement and unregister.
- [x] Admit [generation-specific calls](c-api.md#calling-a-specific-generation)
  atomically on retained Linux x86-64 export handles. Reject stale and
  closed calls before entering the image or touching caller outputs.
- [x] Validate [ABI 2 borrowed ranges](seed-exports.md#checked-export-ranges)
  in C100 before staging caller data. Check overlap, alignment, size
  and budget failures with unchanged output at both optimization levels.
- [x] Pin a [reviewed C header](direct-dist.md#pin-a-reviewed-c-header)
  for installed Linux x86-64 import and export builds. Use
  `check --c-imports` or `check --c-api` on files and project entries to
  compare the reviewed declarations without native tools. Reject mismatched
  signatures, layouts, export selections and edits during linking before
  publishing the executable or library.
- [ ] Check imports and exports against explicit C declarations and
  generated headers. Test signed and unsigned widths, views, record
  layout, calling conventions and incompatible signatures on each target.
  The [standalone import planner](direct-dist.md#installed-builds-with-imports)
  rejects non-function definitions of C100 imports and checks executable
  ranges. Prebuilt objects cannot establish C signature compatibility.
  The [bootstrap adapters](ffi.md) cover specific trusted services.
- [ ] Bound callback lifetimes, model effects and ownership transfer,
  and handle stale callbacks, traps and errors without unwinding through C.
  Default to synchronous borrowing. The retained export adapter covers
  in-flight calls during unregister and replacement. This does not allow
  imported C code to retain C100 callbacks or borrowed arguments.
  Keep ordinary builds free of implicit host calls.

## Parallel execution and production networking

- [x] Run [bounded batches](parallel.md) of independent freestanding jobs on Linux worker threads.
- [x] [#14](https://github.com/bherbruck/c100/issues/14) Infer a [fixed array result](parallel-map.md#returning-a-fixed-array) for `auto output = parallel_map(input, worker);` and charge its frame storage once. Check worker traps, loans, effects and mixed scalar widths.
- [x] [#11](https://github.com/bherbruck/c100/issues/11) Prove [disjoint input and output views](parallel-map.md#disjoint-views-of-one-fixed-array) with literal bounds on one named fixed array for both map operations. Preserve the loans through later arguments and the join.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Join [two scalar assignments](parallel-map.md#parallel-blocks) in one synchronous block, including two distinct workers with matching signatures. Check active loans, stale proofs, reverse-order traps, both destinations on failure, partial thread startup, serial replay and live reload.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Exercise [private hosted continuations](seed-async.md#hosted-pair-continuations) with checked cold LLVM and staged C worker objects. Verify timer and input progress, ordered failures, cancellation, ownership and mandatory drain.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Lower [`await parallel`](seed-async.md#shared-memory-pair-continuations) in the installed single-module thread profile. Verify checked suspension, two real workers, timer cancellation, ordered traps, atomic publication and pool reuse.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Run [threaded async file and project builds](direct-dist.md#run-a-suspending-cpu-pair) with imported joins. Check pin creation, verification, post-link edits, rejected cache use and unchanged output on failure.
- [x] [#15](https://github.com/bherbruck/c100/issues/15) Run a [single-module async entry on the installed thread backend](seed-async.md#shared-memory-pair-continuations). In the gated suspending fixture, verify six ordered ticket wakes, a competing stdin reader, cancellation drain, pool reuse, lost workers and offline replay.
- [x] [#15](https://github.com/bherbruck/c100/issues/15) [Replay compiler-lowered CPU pairs offline](seed-async.md#replay-a-suspended-pair-offline) for a single module with virtual timers, checked cancellation and no external input. Verify stale trace rejection and silent rollback on failed recording.
- [x] [#15](https://github.com/bherbruck/c100/issues/15) Build a [file recorder and replayer](seed-async.md#replay-a-suspended-pair-offline) with an imported async pair. Exercise pinned and private snapshots, stale graph refusal, cross-optimization replay without workers, and post-link input and output races.
- [x] [#15](https://github.com/bherbruck/c100/issues/15) Record and replay [private pair readiness](seed-async.md#private-pair-replay) across hosted backends. Reject invalid events before using them, recompute checked results and verify the successful fixture's input, wake order and virtual time on the standalone scheduler.
- [x] [#15](https://github.com/bherbruck/c100/issues/15) Multiplex [process job acknowledgments and task input](seed-async.md#multiplexing-pooled-process-jobs-and-input) in the private installed scheduler. Test a virtual timer, cancellation before publication, pool reuse, competing submissions and cleanup on a failed poll.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Exercise [shared-memory completion](seed-async.md#waiting-for-shared-memory-work) in the private FIFO prototype with two real Linux threads. Cancel the coordinator, reject early retirement and drain after worker loss or partial clone.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Test a [private async join prototype](seed-async.md#async-worker-join-prototype) on two real pooled processes. Require timer progress during pending jobs, ordered cancellation drain, exact trap selection and complete reaping on partial launch.
- [x] [#13](https://github.com/bherbruck/c100/issues/13) Dispatch [different scalar jobs](parallel-map.md#dispatching-different-jobs) within a bounded synchronous map. Check ordered replies before publication and test cancellation, traps, worker creation, serial replay and live rollback.
- [x] [#12](https://github.com/bherbruck/c100/issues/12) Check [in-place indexed updates](parallel-map.md#in-place-indexed-updates) on one named array. Charge a private snapshot and preserve whole-array map disjointness, complete rollback and live worker reload.
- [x] [#12](https://github.com/bherbruck/c100/issues/12) Lower one checked indexed assignment to a fixed-array map. Check the scoped index and matching input, join before publication, preserve lowest-index traps and exercise live rollback.
- [x] Check [parallel_map](parallel-map.md) loans, effects and scalar worker types. Join workers before publishing ordered output. Exercise serial replay and live rollback.
- [x] Support [cooperative batch cancellation](parallel-map.md#cooperative-cancellation)
  in the hosted interpreter, live backends and all four hosted compiler
  stages. Test competing cancellations and traps, first-index ordering,
  mandatory joins and unchanged output on failure.
- [x] Implement both batch operations on the [direct LLVM path](seed-parallel-map.md).
  The standalone pool and isolated processes use checked C100 scheduling
  and Linux primitives. Verify loan checks, per-job traps, cancellation
  order, cleanup and synchronous joins without the C worker runtime.
- [x] Run both maps on real Linux threads in the standalone stream compiler
  and [installed native file and project commands](direct-dist.md#run-a-scalar-map-on-shared-memory-threads)
  with explicit worker selection, including pinned imports.
  Reproduce the same file, pin or test on [one worker](seed-parallel-map.md#force-single-worker-execution)
  without modifying the source. Check concurrent TIDs, launch gating, cancellation, failure order,
  acknowledgments, joins and rollback on partial startup or dispatch errors.
  Final shutdown failures are reported independently of prior commits.
- [x] Run both maps in the standalone live interpreter. Retain the active
  task's generation, stage outputs and reject a worker with a failed proof.
- [x] Check serial [native live maps](seed-live-native.md#ordered-map-calls)
  against the live interpreter, including caller and worker replacement.
- [x] Pin [native live worker processes](seed-live-native.md#pool-lifetime-and-replay)
  to one sealed invocation. Check growth, joins before reply, ordered
  replay, failed edits, source spans and rollback on shutdown failure.
- [x] Require a server grant and client opt-in for named native pools.
  Check a pinned project edit and queue a reload during a pooled step.
  Trace 1,000 maps on each side of the edit and verify worker joins.
- [x] Extend live dispatch to [fresh shared-memory threads](seed-live-native.md#fresh-live-threads)
  with private guest stacks and fuel. Trace replacement during a call,
  thread creation failure, fatal guest signals and rollback.
  Reusing threads across live maps remains unmeasured. The fresh
  profile pays launch and join costs on every parallel batch.
- [x] Read from [one inherited TCP connection](tcp.md) and expose [virtual ticks](tasks.md#observing-virtual-time) for deadline checks.
- [ ] Extend checked transfer and sharing beyond scalar batches to parallel
  task scopes. Test ordered results, mandatory joins, cancellation,
  failure cleanup, deterministic replay and live-generation lifetime.
  The [cooperative executor](tasks.md) is single-threaded.
- [x] Provide [bounded socket and DNS operations](network.md) to C hosts of checked transforms.
- [x] Exercise [C100 clients and servers](network-programs.md) through explicit grants, deterministic scripts, loopback TCP and UDP, DNS and verified TLS with every compiler stage.
- [x] Ship checked [transport and DNS modules](seed-platform.md#library-operations).
  Exercise IPv4 and IPv6-only loopback TCP, UDP and verified TLS without
  a C frontend.
- [x] Gate [one outbound plaintext TCP stream](seed-platform.md#one-outbound-tcp-peer)
  on an explicit numeric IPv4 or IPv6 address and port. Test the one-use
  grant, cancellation and peer mismatch on local fixtures only.
- [x] Run [separate C100 TCP client and server processes](seed-platform.md#separate-c100-client-and-server-processes)
  on IPv4 and IPv6 loopback. Verify client cancellation after a short
  read, unchanged buffers beyond the prefix, a fresh client on the same
  listener, interrupted transfers and descriptor cleanup.
- [x] Verify an [outbound TLS 1.3 client](seed-tls.md#outbound-tls-client)
  against an exact numeric endpoint, DNS SAN and explicit trust file.
  Exercise both address families offline through the installed `run`
  command and directly built executables.
- [x] Require [offline revocation checks](seed-tls.md#offline-revocation-checks)
  on a dedicated pinned outbound TLS grant. Verify the leaf and
  intermediate certificates against signed CRLs and test missing,
  stale and invalid lists. Online status, automatic refresh and
  revocation on mutual TLS grants remain open.
- [x] Accept [one inbound TLS 1.3 connection](seed-tls.md#inbound-tls-listener)
  on a numeric IPv4 or IPv6 endpoint with an explicit server chain and
  matching key. Test split transfers, handshake failure, cancellation
  and clean shutdown.
- [x] Require [a verified client certificate](seed-tls.md#mutual-tls-listener)
  on a separately granted single TLS 1.3 listener. Check both address
  families, explicit trust roots, missing and invalid certificates,
  provider errors, cancellation and release order.
- [x] Authorize [one client DNS SAN](seed-tls.md#named-client-authorization)
  on a dedicated mutual TLS listener. Test independent C100 peers,
  wrong names under the same trusted issuer, wildcard and Common Name
  rejection, grant isolation and provider configuration failures.
- [x] Grant [a client chain and key](seed-tls.md#mutual-tls-client)
  to one pinned TLS dial. Verify the DNS SAN, server trust and local
  client signature. Exercise independent C100 peers, denial of a
  server-only handshake, mismatched credentials and cancellation.
- [x] Accept [one inbound TCP connection](seed-platform.md#one-inbound-tcp-connection)
  on a pinned IPv4 or IPv6 endpoint. Refuse wildcards and close the
  listener before exposing the accepted stream.
- [x] Serve [up to 64 sequential plaintext clients](seed-platform.md#bounded-plaintext-tcp-listener)
  on one exact numeric endpoint. Check the original deadline, timer and
  remaining admissions before each accept. Test cancellation, descriptor
  exhaustion, backpressure and cleanup.
- [x] Serve [up to 64 sequential TLS 1.3 sessions](seed-tls.md#bounded-tls-listener)
  under a separate grant with one server identity. Check credential
  failures, failed handshakes, fresh session setup, the shared deadline
  and cancellation, and ordered cleanup.
- [x] Require [one verified client DNS SAN on every admission](seed-tls.md#bounded-mutual-tls-listener).
  Exercise independent C100 clients with distinct keys, a rejected
  second client, cancellation and admission exhaustion on one listener.
  Concurrent admission remains open.
- [x] Provide [bounded service loops](seed-platform.md#service-lifetime)
  in `std.net` for both listener grants. Check handshake and shutdown
  ordering, shared budgets, partial completion and first-error cleanup
  through scripted drivers and real loopback clients.
- [x] Support [full-duplex plaintext transfers](seed-platform.md#full-duplex-transfers)
  with separate prefix counts, bounded chunks and a shared deadline
  and timer. Exercise two independent C100 processes, real send-queue
  saturation, cancellation and cleanup on both loopback families.
- [x] Grant [one connected UDP socket](seed-platform.md#one-connected-udp-peer)
  to an exact numeric peer. Check cancellation, mixed keys, sender
  identity, empty and truncated packets, and cleanup on local fixtures.
- [x] Authorize [one A or AAAA lookup](seed-platform.md#one-explicit-dns-query)
  at an exact numeric UDP endpoint. Test sender and transaction checks,
  deadline expiry, cancellation and unchanged buffers on failure using
  local fixtures. Multi-record answers, CNAME traversal, TCP fallback
  and authenticated DNS remain open.
- [ ] Require explicit network capabilities for Linux TCP clients and
  servers, UDP, DNS, IPv4 and IPv6. Test nonblocking connections,
  partial reads and writes, timeouts, backpressure, cancellation, orderly
  and abrupt disconnects and resource exhaustion. Cover both loopback
  and deterministic scripted execution. Keep ordinary tests offline.
- [x] Record [supported protocols](network.md), targets and provider versions, including
  optional system OpenSSL 3 with default hostname and certificate checks. The current
  [protocol codecs](../std/README.md) operate on supplied bytes.

## Release evidence

- [ ] Keep [#3](https://github.com/bherbruck/c100/issues/3) and
  [#4](https://github.com/bherbruck/c100/issues/4) in the regression suite.
  Compare optimized C, combined and split kernels, threshold cases and
  tiny calls. Report compile cost, text size, undefined symbols and
  remaining gaps against 2×. Preserve traps, spans, rollback, scratch,
  depth, aliasing and ABI. See [measurements](../bench/combined-results.md)
  and [short-call costs](../bench/buffer-validation.md). See the
  [placement experiment](../bench/placement.md) and
  [short transfers and reduction alignment](../bench/short.md). See also [recursive and tiny calls](../bench/entry-cost.md).
  The [guarded shifts](../bench/shifts.md) and [strided fills](../bench/fills.md)
  brought all six large kernels in each layout within twice C by median
  CPU time on the measured machine for both LLVM pipelines. These runs
  exclude tiny matrices. Their costs and tail latencies remain separate
  from the six-kernel result. The [0.164 rerun](../bench/pipeline-0.164.md)
  includes the 1,024-slot sweep and both remaining elapsed-time misses
  on Fibonacci with llc alone.
- [ ] For each supported target, publish reproducible build instructions,
  negative and differential results, sanitizer coverage, extracted-package
  tests and limitations. Resolve outstanding production blockers and
  retain the current licensing decision until explicitly changed.
