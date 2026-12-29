# Who builds and runs C100

The Linux x86-64 [standalone installation](direct-dist.md) uses
`bin/c100`. The first installation with `sh bootstrap/stage0.sh --install`
uses the C99 driver `build/c100` for a verified cold bootstrap and the stage
3 compiler to generate the standalone toolchain. Later installations
use `c100 self-rebuild --from` without the C99 driver. The
[cutover checklist](production.md#cutover-checks) tracks
[issue #6](https://github.com/bherbruck/c100/issues/6).

The following commands use the cold bootstrap's stage 3 executable.

```sh
build/stage3 emit-llvm examples/midpoint.c100
build/stage3 build examples/midpoint.c100 --native --opt 2 --print-result -o build/mid
build/mid
```

The second command sends C100-generated LLVM IR on standard input to
`llc`. GNU `ld` links **only** the resulting `module.o` into a static ELF.
The module defines Linux process entry, integer printing, trap reporting
and exit via system calls. There is no startup object, installed runtime
object, libc, generated C, C header or stage-zero invocation in this path.
Unsupported checked constructs fail before code generation can publish a
program. [The offline test](https://github.com/bherbruck/c100/blob/main/.github/installed-native.sh)
uses Docker and strace to observe both optimization settings. Rebuilding
the installed stage 3 driver still takes the bootstrap path below.
The [direct compiler](self-rebuild.md) uses the same seed frontend.
In compiler mode the emitter includes a Linux stream adapter for checked
memory cells and bounded byte I/O. For each generation, the only link
input is the object produced from that generation's LLVM text. The
static compiler starts no subprocess during compilation. The separate
[live session](direct-dist.md#keep-a-checked-program-running) forks workers for
transactional checks and execution. In [project modes](direct-dist.md#project-input)
the same emitter also supplies a Linux x86-64 adapter for fstat, openat2,
read and close. It resolves beneath the supplied directories with
RESOLVE_BENEATH and RESOLVE_NO_SYMLINKS. The C100 resolver selects
the directory, validates identities and compares locks. The checked
[snapshot reader](direct-dist.md#reading-compiler-snapshots) owns regular
file checks, read progress, byte limits and descriptor cleanup for live
files, explicit proofs and the editor catalogue. The caller invokes llc
and ld.
The [isolated rebuild](../.github/installed-self.sh) traces these jobs.
The [standalone CLI](direct-dist.md) can also execute checked
programs inside the static compiler. Only that interpreter uses the
instruction and frame banks. [Named sessions](direct-dist.md#share-a-running-session) use Linux Unix sockets,
peer credentials, poll and file metadata. For a pending interpreted task,
a private socket pair connects the server to the scheduler worker.
The Linux adapter uses a parent-death signal and reaps the child with
`wait4`. C100 decides when the generation can accept an edit. [Native live sessions](seed-live-native.md) pin LLVM and GNU ld
and build an isolated executable. Both named servers and foreground
watches can use this backend for a single file or a project. The C100
planner selects the tools and optional proof inputs. The Linux adapter
pins executables and tracks file metadata. C100 checks each candidate,
assigns stable handles to private additions with `--extend`, and
controls the order of native compilation, patch linking, sealing and
verification. Checked C100 also enforces native request and reply sizes
and retires both packet files before accepting a reply.
Linux supplies the descriptor operations and the fixed
tool invocations. Only the parent can commit the result after the worker
exits and the checked snapshot is mapped.
The direct interpreter also supports explicit project live sessions
and a lock directory. It rechecks all reachable dependencies before publication.

`C100_LLC` and `C100_LD` select the direct tools. `CC` selects the cold
bootstrap compiler and `C100_CLANG` the legacy application driver.

The optional [direct package](direct-dist.md) carries four static
executables. The compiler comes from `compiler/seed.c100`. The command
planner comes from `tools/direct.c100`, compiled by that compiler.
The [standalone benchmark](direct-dist.md#time-edits-to-the-compiler)
uses the planner to validate arguments, select the engine and module
scope, prepare sampling and lock controls and generate the edited snapshot.
The compiler checks both cold results and computes nearest ranks
over a private interpreted or native session. In the
[native benchmark](../bench/native-compiler.md) the compiler pins
llc and ld and reports checked body reuse and native emission separately. Its Linux adapter alternates the input paths and
reads the monotonic clock and process resource usage. For
[project measurements](direct-dist.md#time-edits-to-a-project-entry)
the compiler checks the private entry against a frozen import lock
and revalidates the on-disk inputs before reporting.
For the [acceptance suites](direct-dist.md#acceptance-cases), the
planner checks manifest syntax, case inventory, results and spans.
It also validates the staged distribution catalogue and manifest bytes,
editor scope selection and saved fuzz reports.
It also validates interpreter output and counts outcomes for file and
project tests. For [library examples](direct-dist.md#test-the-published-library-examples)
the planner checks signed results, traps and completion. For a
[schedule replay](direct-dist.md) it validates the trace and compares
the normalized witness. The shell opens files and starts children. The Linux
entry code arms time and file limits in each test interpreter and
generated test program.
For discovery the planner receives checked catalogue records from the
compiler, matches resolved references to examples and filters by target.
The [editor service](seed-editor.md) comes from `tools/editor.c100`.
It pins the installed compiler and requests a check on changed documents.
Project mode pins directory handles for local modules, the standard
library and optional locks. The checker reads the unsaved entry and
revalidates the graph before navigation. The [MCP mode](seed-mcp.md) of the same editor
binary adds a pinned root directory and fixed query arguments for
checking, declaration spans and certificate issue and replay.
At startup the installed adapter scans the installed standard library
and examples using the direct compiler. The planner emits one checked
catalogue on descriptor 9. Both LSP and MCP close that descriptor and
answer discovery requests from the snapshot. The
formatter comes from `tools/format.c100` and consumes a brace map from
the compiler. Each executable links only its own LLVM object. The shell adapter `tools/direct.sh` is installed as `bin/c100` and
invokes the planner, compiler, LLVM, GNU ld, generated application and
the file utilities listed in the package guide. For
[cached builds](build-cache.md#standalone-builds) the planner checks
directory ownership and permissions, link counts and size limits. It
selects slots, validates exact keys, checks both copies of a static
executable and emits records. The shell adapter supplies raw filesystem
metadata, obtains tool identities, locks the private directory and
handles file publication. With `--opt 2`, the
adapter runs a matching LLVM `opt` on checked IR before llc unless
`C100_OPT=off` selects code generation alone. The planner selects the
[optimization profile](direct-dist.md#llvm-optimization), checks whether
a sibling optimizer is allowed, compares release words from successful
version queries and emits the profile shared by reporting and the cache.
The adapter resolves filesystem paths and pipes the raw tool output and
exit status to C100. Saving a VM failure also requires
GNU `ln -T` for exclusive hard-link publication. For standalone C libraries using ABI 1
or ABI 2, the planner emits a GNU ld export list and checks the resulting ELF function symbols.
For imported adapters the planner checks ELF symbol types and executable
ranges. Only an explicit C source build checks declarations against
the generated C header. For exports the adapter runs both compiler
modes on one private copy, then uses
LLVM PIC lowering and GNU ld to create the library. The package includes
`tools/package.c100`, compiled at packaging time with the same stream
services. The [installed self-rebuild](direct-dist.md#rebuild-an-installed-compiler-and-tools)
compiles `tools/pack-ir.c100` at stages 2 and 3 to regenerate the
runtime policies from the compiled C100 functions and check the emitter
templates. Stage 3 consumes the byte-verified source regenerated by
the stage 2 tool. These two executions reuse the same two generator
builds already compared during tool verification. Team size, growth, dispatch, failure
selection, worker launch gates, wait retries, ordered joins and shutdown
decisions come from this module. Its
[pool policies](seed-parallel-map.md#direct-llvm-workers) also coordinate
worker handshakes, shared mapping size and lifetime, publication and
release. The adapter owns the atomic operations and system calls.
The checked C100 policies control root task completion, quiescence,
task stack reservations, rollback and release, activation, FIFO dispatch,
timer wakeups, scripted input consumption, suspension, resumption and completion,
cancellation, single-waiter joins, result consumption,
[TCP task launch, read publication and descriptor retirement](seed-async.md),
[range and alias checks for borrowed exports](seed-exports.md#checked-export-ranges),
the [staging and publication decision](seed-exports.md#checked-export-ranges)
for those exports, the cumulative scratch budget for foreign views and
the mapping sizes and release checks for owners and foreign buffers. For loopback
programs the [resource policy](seed-platform.md#ownership-and-waiting)
checks keys, kinds, bind and connection setup, pending TCP errors,
IPv4 and IPv6 endpoint identity, publication, cancellation priority and
cleanup. The Linux adapter exposes fixed socket address fields and issues
the queries.
[The C100 TLS policy](seed-tls.md) controls the launch grant, provider
configuration, version and identity requirements, session ownership, revocation
on failed setup, client verification flags, operation selection, provider
error classification, retry, read publication and shutdown. The OS adapter invokes OpenSSL and owns its context bindings.
The templates still implement task field access, stack switching, descriptor
polling, atomic claims, worker entry, data transfer and Linux system calls. The rebuild compares
the final two stages and duplicate tool builds. The package also includes
the standard library sources and examples. The rebuilt planner checks
the complete library inventory, generates a temporary C100 module
importing each standard module in order and checks its bytes again
before the compiler verifies declarations. Only the pin
for `examples/modules.c100` is shipped alongside that example. The
`tools/package-ir.sh` adapter invokes the installed
compiler, generated applications and writer, LLVM, GNU ld and the
file utilities listed in the package guide. The [isolated repack check](../.github/installed-package-ir.sh)
audits those executions for an extracted archive and a source checkout.
The source upgrade takes only the compiler and planner from the trusted
installation. It rebuilds and compares the new compiler and tools in a
private directory before publishing the tar file. The installed
`dist` command also compiles `tools/gzip.c100` with each compiler,
compares the two compressed outputs and decodes the complete tar before
publishing via GNU `ln -T`. It takes a trusted checkout only when the
caller supplies `--from`. The C file adapter remains exclusive to
hosted packaging.

## How the other paths differ

* **Cold build.** [stage0.sh](../bootstrap/stage0.sh) uses sh, mkdir, mv,
  rm, rmdir and a C99 compiler. It links all `bootstrap/*.c` except `host.c`
  with `runtime/trap.c` and `runtime/task.c` in interpreter mode, libdl and
  libm. Four PIC objects are built separately. The optional Make path keeps
  per-file objects and dependency files. The C100 rebuild scheduler compares
  preprocessed `.i` files and caches the resulting objects and executable.
* **Bootstrap.** Stage zero builds the coordinator and stage 1 from C100
  using LLVM IR, Clang, `host.o` and the appropriate host source. Stages 1
  and 2 each translate the seed to C on stdin with `seed_rt.h` and
  `bootstrap/host.c`. Clang produces stages 2 and 3. The
  [verification pass](../compiler/README.md) also compares generated C
  and optimized LLVM text. This fixed point still depends on a C frontend.
* **Default application build.** Stage zero gives `unit.ll` and the selected
  runtime to Clang. Stages 1–3 instead pass a C translation unit and the
  seed header. Tasks add `task.o` and a hosted or shared entry object.
  Both [hosted batch operations](parallel-map.md) add `runtime/map.c`
  and pthreads. The interpreter and hosted live generations execute serially.
  [Standalone native live calls](seed-live-native.md#ordered-map-calls)
  can use an invocation-local process pool or fresh Linux threads for checked scalar maps.
  [Direct parallel maps](seed-parallel-map.md#direct-llvm-workers)
  use a bounded Linux process pool, shared mappings and socket pairs.
  The raw isolated modes retain fresh workers per batch. Both preserve
  ordered traps and typed cancellation.
  [Direct owners](seed-native.md#owned-values-and-loans) use checked C100
  slot and fallback policy. LLVM implements atomic slot transitions,
  clearing and Linux mapping calls.
  Hosted strict floats use libm. The [direct scalar float backend](seed-float.md#direct-llvm)
  emits its own integer helper for fused multiply-add.
  Hosted links rely on the platform driver for startup files and libc.
  Freestanding stage-zero builds combine LLVM with `runtime/core.c` into
  a relocatable object using `-nostdlib -r`, with LLD on AArch64.
* **Explicit foreign code.** Import adapters receive generated declarations.
  The [stream import modes](seed-imports.md#direct-llvm-imports) emit the
  declarations and the application module with a hosted main. The caller
  supplies the trusted foreign adapter, startup objects and platform
  libraries to the linker. The [installed CLI](direct-dist.md#installed-builds-with-imports)
  invokes llc and GNU ld with glibc startup files and the selected object.
  Only an explicit foreign source request invokes C100_CC or cc, with a
  generated C11 header for that adapter. For exported libraries the direct emitter
  supplies the scalar wrapper, ABI checks and header.
  The hosted seed separately builds `adapter.o`. Either driver may add a requested
  foreign ELF object or library. Exports produce `c100.h` and `libc100.so`
  with a generated linker map. Stage zero compiles generated `adapter.c`,
  LLVM and `shared.o`. The seed emits the wrapper in its generated C.
  Network programs explicitly link the selected adapter, with libssl
  and libcrypto for optional OpenSSL 3. DNS can use a separate helper.
* **Packaging.** The writer builds a C100 compressor with its C file adapter.
  Verification separately links `decoder.o` from `examples/gunzip.c100`
  and the freestanding core with `verify_package.c`. The clean distribution
  job repeats the cold build. Removing Clang from the scalar path leaves
  both packaging dependencies in place.

## Component assignments

Each row names files relative to its directory. **Port** means move the
stated behavior into C100. **Host** identifies an OS or foreign interface
and its allowed scope. **Test** is independent validation or example code.
C100 sources may still need the stage-zero interpreter. **Output** labels
the installed products from [the package manifest](../tools/distribution.txt).

| Directory | Files | Role | Responsibility or next step |
| --- | --- | --- | --- |
| build | `c100` | Output | Development compiler. Replace after parity and a clean installed self-rebuild. |
| build | `stage1 stage2 stage3` | Output | Successive seed executables. Compare stage 2 with stage 3 byte for byte. |
| build | `runtime.o host.o shared.o` | Output | Hosted, host-service and shared variants of trap.c. |
| build | `task.o` | Output | Hosted task runtime from task.c. |
| . | `Makefile` | Test | Optional C build, independent Python suites, benchmarks and sanitizer runs. |
| bootstrap | `stage0.sh` | Host | Retain the offline cold build for machines without C100. |
| compiler | `build.c100 seed.c100` | C100 | Stage ordering, seed frontend, checked C translation and opt-in native LLVM translation and stream compiler. |
| compiler | `build_host.c` | Port | Move comparison and publication policy into build.c100. Keep process and file primitives. |
| compiler | `seed_rt.h` | Port | Replace generated C helpers with native checked operations, storage and trap handling. |
| bootstrap | `host.c` | Port | Move CLI, dependency selection, diagnostics and link recipes to the seed. Keep byte I/O and process calls. |
| bootstrap | `main.c driver.h engine.h source.c syntax.h parse.c` | Port | Unify command dispatch, source snapshots, parsing and span diagnostics with the seed. |
| bootstrap | `check.c generic.h sema.h ownership.c` | Port | Match generic specialization, effects, ownership flow and loan diagnostics in the seed. |
| bootstrap | `ir.c ir.h interp.c tool.c tool.h` | Port | Implement checked lowering, interpretation and named tool service dispatch in C100. |
| bootstrap | `proof.c proof.h certificate.c numerical.c numerical.h linear.c linear.h decimal.c decimal.h` | Port | Reconstruct typed claims, replay premises, integer ranges and decimal conversions in the self-hosted frontend. |
| bootstrap | `llvm.c packed.h reduction.h` | Port | Extend seed LLVM lowering through hosted and freestanding ABIs and guarded optimizations. |
| bootstrap | `native.c build_cache.c build_cache.h llvm_object.c` | Port | Move target and object selection, cache validation and LLVM worker policy to C100. |
| bootstrap | `imports.c imports.h interop.c interop.h export_elf.h` | Port | Share C declaration checking, ABI generation and ELF export validation across stages. |
| bootstrap | `semantic_cache.c semantic_cache.h live.c patch.c patch.h` | Port | Reuse checked bodies, pin dispatch generations and commit or roll back patches in C100. |
| bootstrap | `session.c session.h watch.c watch.h` | Port | Own session protocol and refresh policy in C100. Keep socket and filesystem notifications as host calls. |
| bootstrap | `accept.c lock.c lock_stream.h project_lock.c` | Port | Move project traversal, test invocation, snapshot and lock publication rules into the self-hosted tools. |
| bootstrap | `bench.c fuzz.c explore.c schedule.c` | Port | Port the remaining persistent witnesses, revision validation, benchmark orchestration and schedule exploration. Direct execution and shrinking use the C100 VM. |
| bootstrap | `discovery.c document.c format.c index.c lsp.c mcp.c` | Port | Serve tokens, checked declarations, editor updates and agent requests from the same self-hosted queries. |
| bootstrap | `ci.c rebuild.c dist.c manifest.c package.c` | Port | Migrate command recipes and artifact validation to C100. Leave file and process operations at the boundary. |
| runtime | `trap.c runtime.h cast.h codes.h core.c core.h` | Port | Preserve traps, scratch limits, depth, ownership bookkeeping, alias checks and staged writes in a C100 runtime. |
| runtime | `strict.h` | Port | Extend direct scalar IEEE operations and environment checks to aggregates, tasks and the hosted ABI. |
| runtime | `host.h` | Host | Fixed scalar service signatures for explicitly hosted compiler and tool builds. |
| runtime | `task.c task.h` | Port | Move cooperative task scheduling, cancellation and cleanup to C100. |
| runtime | `map.c map.h` | Port | Extend direct worker launch, ordered joins and typed cancellation to the hosted ABI. |
| runtime | `parallel.c parallel.h` | Port | Port the C host adapter for independent freestanding jobs, retaining isolated scratch and trap state. |
| runtime | `callback.c callback.h` | Host | Optional C embedding ABI for loading, replacing and draining typed callback registrations. |
| runtime | `network.c network.h network_adapter.c network_filter.c network_tls.h network_resolver.c tcp.h` | Port | Move grants, deadlines, buffer policy and connection lifecycle into the library. Keep socket calls, system DNS and OpenSSL bindings. |
| tools | `accept.c100 bench.c100 ci.c100 direct.c100 dist.c100 lock.c100 manifest.c100 pack-ir.c100 package.c100 rebuild.c100` | C100 | Project, measurement, build, validation and archive policies. |
| tools | `cert.c100 derive.c100 decimal.c100 ieee.c100 rounding.c100` | C100 | Certificate kernel and constructor, decimal reference, arithmetic and rounding evidence. |
| tools | `discover.c100 doc.c100 editor.c100 format.c100 fuzz.c100 lsp.c100 mcp.c100 schedule.c100` | C100 | Discovery, rendering, campaigns, protocol handling and schedule exploration. |
| tools | `gzip.c100` | C100 | Compress tar streams and verify standalone gzip output. |
| examples | `gunzip.c100` | C100 | Decode the gzip stream with std.compress for package verification. |
| tools | `gzip_host.c verify_package.c` | Port | Replace hosted file streaming and tar comparison with C100 file APIs. |
| std | `async.c100 channels.c100 core.c100 io.c100 mem.c100 net.c100 slice.c100 stream.c100` | C100 | Library types, memory, tasks and stream operations. |
| std | `workers.c100` | C100 | Compute bounded worker counts from explicit host limits, requested parallelism and batch size. Encode scalar jobs and validate ordered replies. The library makes no platform calls. |
| std | `base64.c100 compress.c100 csv.c100 dns.c100 http.c100 json.c100 position.c100 text.c100 url.c100 utf8.c100 ws.c100` | C100 | Codecs, source positions and protocol parsing. |
| std | `fuzz.c100 math.c100 proof.c100 real.c100 search.c100 test.c100` | C100 | Algorithms, proofs and independent test utilities. |
| tests/parallel | `async_jobs.ll async_process.ll async_threads.ll` | Test | Private bindings between the async join prototype and the installed LLVM process and thread pools. |
| tests/parallel | `cpu_barrier.ll cpu_capture.ll cpu_replay.ll` | Test | Hold both scalar workers, record ticket and reader events and replay with the checked serial batch. |
| tools | `test_pair_wait.c` | Test | Drive cold LLVM and staged C workers through the private scheduler and check cancellation, replay and mandatory drain. |
| examples/c-api | `caller.c` | Test | External C consumer of the generated header. |
| examples/c-imports | `adapter.c` | Test | Explicit foreign import implementation. |
| examples/network | `deadline_host.c deadline_script.c loopback.c script.c` | Test | Trusted loopback grants and deterministic socket fixtures. |
| bench | `combined.c kernels.c combined_driver.c frame_driver.c staging_driver.c` | Test | Optimized C references and timing drivers for issues 3 and 4. |
| bench | `alloc.c alloc.rs text.c text.rs text-host.c` | Test | Allocation and text reference implementations and the loader used to validate and time text kernels. |
| bench | `worker_sample.ll` | Test | Linux x86-64 startup and fixed-path syscalls for the standalone C100 CPU observation probe. |
| bench | `map_scaling.c map_scaling.rs` | Test | Serial and reusable thread controls for the checked scalar map comparison. |
| bench | `geometry.c geometry.rs mesh.c mesh.rs pipeline.cpp pipeline.rs pipeline_start.c` | Test | Application comparisons and startup measurements. These programs are excluded from the standalone toolchain. |
| tools | `test_arena.c test_callbacks.c test_map_threads.c test_parallel.c test_strict.c test_watch_events.c` | Test | Independent C checks of storage, foreign calls, scheduling, arithmetic and watch events. |
| tools | `test_network.c test_network_deadlines.c test_network_tls.c` | Test | Socket, deadline and TLS integration tests. |

## Process and loader sites

These are direct C call sites, including callers of the shared launcher.
The compiler drivers can start an assembler and a linker. Separate Python
oracles also build temporary C and LLVM fixtures, launch compilers and
programs, and run QEMU for AArch64. The [offline transform test](../.github/installed-transform.sh)
embeds an independent LLVM caller. It uses llc and the static linker
to check the installed ABI on Linux x86-64. These callers are outside
application builds.

| C source | Executed or dynamically loaded dependencies |
| --- | --- |
| `bench/text-host.c` | Loads one explicitly supplied benchmark library to check output words and measure text processing. |
| `bootstrap/native.c` | Clang, current driver and generated bootstrap coordinator. |
| `compiler/build_host.c` | Development and seed stages, plus Clang for verification. |
| `bootstrap/host.c` | Clang by default, or llc and GNU ld for the direct path. |
| `bootstrap/interop.c` | Clang for C library exports. |
| `bootstrap/llvm_object.c` | Explicit LLVM shared library, forked object worker and ld for live images. |
| `bootstrap/patch.c` | Live shared images containing selected functions and the shared runtime. |
| `bootstrap/live.c` | Forked proof worker using a frozen generation. |
| `bootstrap/mcp.c` | Current compiler via /proc/self/exe for selected requests. |
| `bootstrap/accept.c` | Selected stage and generated test executable. |
| `bootstrap/ci.c` | Development, instrumented and seed executables in the validation plan. |
| `bootstrap/rebuild.c` | Host C compiler for preprocessing, compilation and linking. |
| `bootstrap/package.c` | Current compiler, Clang, compressor and package verifier. |
| `bootstrap/dist.c` | Shell cold build, development compiler and extracted stages. |
| `runtime/callback.c` | Explicitly registered C100 shared libraries. |
| `runtime/network.c` | Configured resolver helper for bounded DNS lookups. |

Run `python3 tools/test_implementation.py` from a checkout or extracted
release. It checks source coverage, shipped artifacts and direct process
and library calls. This is a source scan. Use the isolated job
for observed dependencies and the
[production checklist](production.md) for the cutover criteria.
