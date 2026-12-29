# Clean distribution builds

On Linux x86-64, run the following from a trusted source checkout.

```sh
sh bootstrap/stage0.sh
build/c100 dist
build/c100 dist --check
```

The first command supplies the driver. An extracted installation already
has one. The second writes `build/c100-0.131-linux-x86_64.tar.gz`. The last
repeats the entire build in a new directory and compares the bytes with
the saved archive. It never replaces that archive. A successful command
prints the archive path on standard output. Progress and diagnostics go
to standard error.

## What the driver tests

1. Check the [manifest](manifest.md) before running any compiler. Copy
   only regular source files into a private directory under `build/`.
   No existing stage, object, test result or compiler cache goes into the
   source copy.
2. Build stage zero from the copy using the [shell bootstrap](../bootstrap/stage0.sh)
   with `--release`. This disables debug information that embeds the
   absolute working directory. The normal development build retains it.
   Bootstrap stages 1 through 3. Require identical stage 2 and 3 bytes.
3. Have the fresh toolchain write a tar and gzip archive. Verify the
   compressed bytes with the freestanding C100 decoder against a new tar.
4. Read the tar into a second private tree. The [C100 coordinator](../tools/dist.c100)
   checks regular-file headers, names in manifest order, checksums,
   permissions and bounded sizes. The [host adapter](../bootstrap/dist.c)
   uses only manifest names for output, creates regular files exclusively,
   and checks zero padding and exact end of stream. It exposes no command
   for installing arbitrary user archives.
5. From that extracted tree, check the manifest, check the coordinator
   with stage 3, run the frozen acceptance suite with each of the four
   compilers, then use stages 0, 2 and 3 to check every installed
   standard module and each top-level C100 source in `compiler/`,
   `tools/` and `examples/`. Require at least one source in each group.
   Use the repository root for tool imports. Run strict symbolic verification
   on every standard module. Require [example coverage and successful
   execution](acceptance.md#testing-published-library-examples) from the
   extracted toolchain. Issue and require the clamp certificate.
6. Regenerate the tar and gzip archives from the extraction. Both must
   equal the originals byte for byte. Only then rename the compressed file
   into place, or compare it with the previous release for `--check`.

Exit 1 reports a manifest mismatch or different archive bytes. Exit 2
reports a missing archive, a tool or filesystem failure, a malformed tar
or a failed release gate. Each invocation has its own scratch tree.
Concurrent successful publishers use atomic rename. An interrupted run
can leave an unused `build/.dist-*` directory. A power failure during
publication has no durability guarantee.

## Source coverage

The [C100 release program](../tools/dist.c100) reads the extracted
manifest in order. For each selected source it runs the three checkers
in stage order and stops on the first failure. A missing stage, invalid
source or rejected import prevents publication. The check compares
acceptance only. A separate pass runs the published host examples.
Neither pass compares diagnostic text.
Nested example projects have separate roots and test commands.
The compiler still has to build the full self-hosted stages before
the extraction check starts.

[Regression tests](../tools/test_dist.py) record the paths and arguments
seen by test compilers. They include a nested standard module, a space
and dollar sign in an example name, exclusions for nested projects and
negative fixtures, and an independent failure at each stage. Each failure
must leave the old archive and its inode intact.

## Prerequisites and scope

Use the same trusted host C compiler, Clang, linker, system headers and
runtime to reproduce an archive. `CC` and `C100_CLANG` each name one
executable. Use an absolute path or a name on an absolute PATH because
the build changes working directory. The driver sets the C locale.
A POSIX shell, `mkdir`, `mv`, `rm` and `rmdir` are needed for stage zero.
The release path uses no Make, Python, external tar or gzip. The source
bootstrap CI job limits PATH and runs both commands.

Keep source files stable for the duration of the copy. The manifest and
file checks do not authenticate source, lock out concurrent writers or
sandbox trusted compiler builds. The private tree is limited to 16,384
manifest entries and 256 MiB of source. Tar and gzip limits are the same
as for [package verification](gzip.md). Use `package` to archive a specific
local build, including debug information. It shares the output path with
`dist`, so preserve a clean release separately if using both workflows.

The [negative tests](../tools/test_dist.py) simulate short, malformed,
oversized and truncated members and failures in the extracted tree.
They check concurrent failure cleanup and preservation of an older
release. Full differential, cross-target and sanitizer testing still
runs separately.

To inspect a trusted clean archive independently without replacing it, run
`python3 tools/package.py --check-dist`. This checks member names, modes,
source bytes, ELF signatures, stage equality, extracted CLI behavior,
byte-identical repacking and an incremental rebuild. It runs the binaries
in the archive. It cannot establish provenance or make an untrusted
download safe.
