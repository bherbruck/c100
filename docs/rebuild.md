# Rebuilding the development compiler

Run these commands at the root of a trusted C100 source checkout on Linux x86-64.

```sh
sh bootstrap/stage0.sh
build/c100 rebuild
build/c100 rebuild
```

The shell bootstrap creates the first driver. The first rebuild populates a separate incremental cache. Use the last command for subsequent edits. The driver interprets [the C100 scheduler](../tools/rebuild.c100) directly. It needs a working system C toolchain, including its assembler and linker. Make, Python, a shell, the C100 native backend and the self-hosted stages are unnecessary for the rebuild command.

`CC` names one executable and defaults to `cc`. Spaces in paths are allowed. For example, run `CC='/opt/my tools/cc' build/c100 rebuild`. Compiler options are fixed. The command ignores Make flags such as `CFLAGS`, `CPPFLAGS` and `LDFLAGS`. To recover from an unusable driver, run the shell bootstrap again.

A successful invocation prints one JSON record. A warm build of a tree with 30 translation units can print

```json
{"schema":1,"compiled":0,"reused":30,"linked":false,"published":0}
```

For an ordinary rebuild the counters include four standalone runtime objects. `linked` reports a new driver link. `published` counts replacements among `build/c100`, `runtime.o`, `host.o`, `shared.o` and `task.o` in the build directory. A tool failure returns 2 and writes diagnostics to standard error.

## Instrumenting the driver

Run the same commands in a bootstrapped checkout or an extracted
distribution. The first command brings the ordinary compiler and native
runtime up to date. The second builds the instrumented stage-zero driver.
The third checks it against the [frozen corpus](acceptance.md).

```sh
build/c100 rebuild
build/c100 rebuild --sanitize
ASAN_OPTIONS=detect_leaks=1 build/c100-sanitize test
```

Use a host C compiler with AddressSanitizer and UndefinedBehaviorSanitizer
support and matching runtime libraries. Both rebuilds can run with only
`cc`, `as` and `ld` on PATH. For the native conformance cases, supply Clang
separately by absolute path in `C100_CLANG`. These commands need no Make or
Python. A source-only checkout still needs the initial shell bootstrap.

The C100 scheduler selects the sanitized variant for every driver source,
including the interpreter's copies of `runtime/trap.c` and `runtime/task.c`.
The host adapter passes `-O1 -g -fno-omit-frame-pointer -fno-pie
-fsanitize=address,undefined -fno-sanitize-recover=all` through preprocessing,
compilation and linking. Linking also uses `-no-pie`. The compiler and
interpreter run with instrumentation. The standalone programs produced by
the acceptance runner use the ordinary native runtime and Clang flags.
Self-hosted stages and their host bridge require separate sanitizer checks.

The sanitizer build publishes only `build/c100-sanitize`. Its JSON includes
`"profile":"sanitize"`. The compiled and reused counts exclude all four
standalone PIC objects. A second invocation with unchanged inputs reports
zero compiled, no link and zero published. A rejected update leaves the
previous instrumented driver usable. Rebuilds serialize on the same lock,
with independent caches, ownership markers and output names. A change to
either profile's flags invalidates its cached objects.

Use `python3 tools/test_rebuild_sanitize.py build/c100` for an independent
test with a small source tree. It checks sanitizer instrumentation,
profile separation, cold and warm builds, header edits, cache damage,
concurrent writers and failures during preprocessing, compilation and
linking. The full independent `make sanitize` suite covers additional
compiler behavior.

## How an ordinary rebuild works

1. [The host adapter](../bootstrap/rebuild.c) locks the build directory and enumerates regular, nonempty `bootstrap/*.c` files in byte order, excluding `bootstrap/host.c`. It records the checkout path, compiler name, resolved executable identity, version, target and fixed flags.
2. The scheduler selects the interpreter profile for the driver sources and both runtime units. For native programs it separately requests the default, host and shared PIC variants of `runtime/trap.c` and a PIC copy of `runtime/task.c`.
3. Every invocation preprocesses each variant with its actual definitions and PIC setting. The adapter compares the resulting `.i` bytes, including line markers, to the last successful build. Reuse requires a matching configuration and an intact cached object. A changed unit compiles from those exact preprocessed bytes at `-O2 -g`. Editing a header and restoring its timestamp cannot hide a change. Even a warm command pays for preprocessing.
4. The scheduler requests a link when a driver object was rebuilt, the ordered link inputs changed or the cached executable is missing. An edit confined to one standalone runtime variant can update that object alone.
5. The adapter compares the five public artifacts with their independent private copies. It prepares replacements before publishing any, then renames changed files into place with the driver last. A competing rebuild waits for the same lock. The cache is committed as a directory only after successful publication. Failed preprocessing, compilation and linking leave the previous generation intact.

## Operating limits

Use a local filesystem supporting hard links, directory locks and Linux rename exchange. Reserve `build/.rebuild` and `build/.rebuild.sanitize` for the tool. An existing directory without the expected ownership marker is rejected and preserved. A marked directory holds only disposable local build products. Each object and the driver must pass basic x86-64 ELF header and section-table checks. Reuse compares the complete artifact against an independent private byte copy. This adds disk usage and detects accidental corruption, including changes that preserve the file size. It assumes trusted local files and does not authenticate the toolchain, metadata or paired copies.

The cache checks compiler identity and preprocessed inputs. Changes inside an external toolchain, such as a replaced system library or linker, can require a fresh build directory. A change to the adapter itself takes effect on the next invocation of the newly built driver.

A successful publication invalidates Make's corresponding command stamp, `build/.compile` or `build/.sancompile`. The rebuild command leaves Make's `build/obj` and `build/san` trees alone. A subsequent Make build can replace the public files, and the next rebuild checks and restores its own versions even on cache hits. Avoid running Make or the shell bootstrap concurrently with a rebuild. Keep sources and the host toolchain stable for each invocation.

Each public rename is atomic. Ordinary publication failures trigger rollback. A power loss or forced kill can interrupt the sequence of five renames. Rerun the command to reconcile the outputs. Catchable interruptions during a compiler subprocess discard staging files.

Run `python3 tools/test_rebuild.py` for an independent regression suite in a temporary source checkout. After the initial bootstrap, the test restricts the search path to C toolchain programs.
