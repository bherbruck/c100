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

The counters include four standalone runtime objects. `linked` reports a new driver link. `published` counts replacements among `build/c100`, `runtime.o`, `host.o`, `shared.o` and `task.o` in the build directory. A tool failure returns 2 and writes diagnostics to standard error.

## How reuse works

1. [The host adapter](../bootstrap/rebuild.c) locks the build directory and enumerates regular, nonempty `bootstrap/*.c` files in byte order, excluding `bootstrap/host.c`. It records the checkout path, compiler name, resolved executable identity, version, target and fixed flags.
2. The scheduler selects the interpreter profile for the driver sources and both runtime units. For native programs it separately requests the default, host and shared PIC variants of `runtime/trap.c` and a PIC copy of `runtime/task.c`.
3. Every invocation preprocesses each variant with its actual definitions and PIC setting. The adapter compares the resulting `.i` bytes, including line markers, to the last successful build. Reuse requires a matching configuration and an intact cached object. A changed unit compiles from those exact preprocessed bytes at `-O2 -g`. Editing a header and restoring its timestamp cannot hide a change. Even a warm command pays for preprocessing.
4. The scheduler requests a link when a driver object was rebuilt, the ordered link inputs changed or the cached executable is missing. An edit confined to one standalone runtime variant can update that object alone.
5. The adapter compares the five public artifacts with their independent private copies. It prepares replacements before publishing any, then renames changed files into place with the driver last. A competing rebuild waits for the same lock. The cache is committed as a directory only after successful publication. Failed preprocessing, compilation and linking leave the previous generation intact.

## Operating limits

Use a local filesystem supporting hard links, directory locks and Linux rename exchange. Reserve `build/.rebuild` for the tool. An existing directory without the expected ownership marker is rejected and preserved. A marked directory holds only disposable local build products. Each object and the driver must pass basic x86-64 ELF header and section-table checks. Reuse compares the complete artifact against an independent private byte copy. This adds disk usage and detects accidental corruption, including changes that preserve the file size. It assumes trusted local files and does not authenticate the toolchain, metadata or paired copies.

The cache checks compiler identity and preprocessed inputs. Changes inside an external toolchain, such as a replaced system library or linker, can require a fresh build directory. A change to the adapter itself takes effect on the next invocation of the newly built driver.

A successful publication invalidates Make's `build/.compile` command stamp. The rebuild command never reads or writes Make's `build/obj` tree. A subsequent Make build can replace the public files, and the next rebuild checks and restores its own versions even on cache hits. Avoid running Make or the shell bootstrap concurrently with a rebuild. Keep sources and the host toolchain stable for each invocation.

Each public rename is atomic. Ordinary publication failures trigger rollback. A power loss or forced kill can interrupt the sequence of five renames. Rerun the command to reconcile the outputs. Catchable interruptions during a compiler subprocess discard staging files.

Run `python3 tools/test_rebuild.py` for an independent regression suite in a temporary source checkout. After the initial bootstrap, the test restricts the search path to C toolchain programs.
