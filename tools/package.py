"""Package the checked local stages with their runtime and matching sources."""
from pathlib import Path
import gzip
import os
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "c100-0.3-linux-x86_64"
BUILD = ROOT / "build"
BINS = ("c100", "stage1", "stage2", "stage3", "runtime.o", "host.o", "shared.o", "task.o")


def main():
    files = [ROOT / "README.md", ROOT / "Makefile"]
    for directory in ("bootstrap", "compiler", "runtime", "tools", "spec", "std",
                      "docs", "bench", "examples", "tests"):
        files.extend(f for f in (ROOT/directory).rglob("*")
                     if f.is_file() and f.suffix in {".c", ".h", ".sh", ".c100", ".py", ".md", ".json"})
    files.extend(BUILD / name for name in BINS)
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        tmp = Path(folder)
        archive = tmp / (NAME + ".tar.gz")
        # Metadata is independent of checkout time, uid and temporary names.
        with archive.open("wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                                                     mtime=0) as stream, \
                tarfile.open(fileobj=stream, mode="w") as output:
            for file in sorted(files):
                if file.is_symlink():
                    raise ValueError(f"unexpected symlink: {file}")
                member = output.gettarinfo(file, str(Path(NAME) / file.relative_to(ROOT)))
                member.mtime = member.uid = member.gid = 0
                member.uname = member.gname = ""
                member.mode = 0o755 if os.access(file, os.X_OK) else 0o644
                with file.open("rb") as handle:
                    output.addfile(member, handle)
        with tarfile.open(archive, "r:gz") as package:
            package.extractall(tmp, filter="data")
        install = tmp / NAME
        for command in [
            ["build/c100", "check", "examples/callback.c100", "--json"],
            ["build/c100", "build", "examples/midpoint.c100", "-o", "build/smoke", "--opt", "2"],
            ["build/smoke"],
            ["build/c100", "run", "examples/modules.c100"],
            ["build/c100", "run", "examples/callables.c100"],
            ["build/c100", "describe", "std.text.parse_message", "--json"],
            ["build/c100", "run", "examples/generics.c100"],
            ["build/c100", "run", "examples/message.c100"],
            ["build/c100", "run", "examples/memory.c100"],
            ["build/c100", "build", "examples/packet.c100", "--freestanding",
             "--opt", "2", "-o", "build/packet.o"],
            ["build/c100", "doc", "examples/ownership.c100"],
            ["build/c100", "fmt", "tools/format.c100"],
            ["build/c100", "test", "examples/midpoint.c100"],
            ["build/c100", "test", "--lint"],
            ["build/c100", "test", "--stage", "3"],
            ["build/c100", "schedule", "examples/async.c100", "answer"],
            ["build/c100", "build", "examples/stream.c100", "--async", "packet",
             "--input-hex", "00", "-o", "build/stream"],
            ["build/stream"],
            ["build/stage3", "check", "tests/cases/min.c100", "--json"],
            ["build/stage3", "build", "examples/midpoint.c100", "--opt", "2", "-o", "build/seed-midpoint"],
            ["build/seed-midpoint"],
        ]:
            subprocess.run(command, cwd=install, check=True, timeout=30, stdout=subprocess.DEVNULL)
        destination = BUILD / archive.name
        archive.replace(destination)
        print(f"Verified {destination}")


if __name__ == "__main__":
    main()
