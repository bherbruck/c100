"""Package the checked local stages with their runtime and matching sources."""
from pathlib import Path
import gzip
import sys
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "c100-0.200-linux-x86_64"
BUILD = ROOT / "build"
BINS = ("c100", "stage1", "stage2", "stage3", "runtime.o", "host.o", "shared.o", "task.o")


def main(clean=False):
    files = [ROOT / "README.md", ROOT / "Makefile", ROOT / "tools/distribution.txt"]
    for directory in ("bootstrap", "compiler", "runtime", "tools", "spec", "std",
                      "docs", "bench", "examples", "tests"):
        files.extend(f for f in (ROOT/directory).rglob("*")
                     if {"build", ".git", ".c100-cache", ".pytest_cache", "__pycache__"}.isdisjoint(
                         f.relative_to(ROOT).parts[:-1]) and f.is_file() and f.suffix in {".c", ".h", ".sh", ".c100", ".py", ".md", ".json", ".rs", ".cpp", ".ll"})
    files.extend(BUILD / name for name in BINS)
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        tmp = Path(folder)
        archive = BUILD / (NAME + ".tar.gz")
        if clean:
            # Inspect a trusted dist build. Its stage zero has no development
            # debug information and no dependency on the checkout's binaries.
            plain = tmp / (NAME + ".tar")
            with gzip.open(archive, "rb") as packed, plain.open("wb") as unpacked:
                while chunk := packed.read(65536):
                    assert unpacked.tell() + len(chunk) <= 256 * 1024 * 1024
                    unpacked.write(chunk)
        else:
            subprocess.run([BUILD / "c100", "package"], cwd=ROOT, check=True, timeout=30)
            plain = BUILD / (NAME + ".tar")
        # Independently check the release set, contents and metadata.
        with tarfile.open(plain, "r:") as package:
            members = package.getmembers()
            expected = sorted(files, key=str)
            assert len(members) == len(expected), "Update tools/distribution.txt"
            for member, file in zip(members, expected):
                assert member.name == NAME + "/" + file.relative_to(ROOT).as_posix(), member.name
                assert member.isreg() and not file.is_symlink(), member.name
                assert member.uid == member.gid == member.mtime == 0
                executable = file == ROOT / "bootstrap/stage0.sh" or (
                    file.parent == BUILD and file.suffix != ".o")
                assert member.mode == (0o755 if executable else 0o644)
                if clean and file.parent == BUILD:
                    assert package.extractfile(member).read(4) == b"\x7fELF", member.name
                else:
                    assert package.extractfile(member).read() == file.read_bytes(), member.name
        # Only C100 writes the compressed archive. Independently verify its
        # decompressed bytes and require repeatable output from an extraction.
        if not clean:
            subprocess.run([BUILD / "c100", "package", "--gzip"], cwd=ROOT, check=True, timeout=90)
        with gzip.open(archive, "rb") as packed, plain.open("rb") as source:
            while block := source.read(65536):
                assert packed.read(len(block)) == block
            assert packed.read(1) == b""
        with tarfile.open(archive, "r:gz") as package:
            package.extractall(tmp, filter="data")
        install = tmp / NAME
        assert (install / "build/stage2").read_bytes() == (install / "build/stage3").read_bytes()
        for command in [
            ["build/c100", "package", "--check-manifest"],
            ["build/stage3", "check", "tools/manifest.c100", "--json"],
            ["build/stage3", "check", "tools/dist.c100", "--json"],
            ["build/stage3", "check", "tools/rounding.c100", "--root", ".", "--json"],
            ["build/c100", "check", "examples/callback.c100", "--json"],
            ["build/c100", "build", "examples/midpoint.c100", "-o", "build/smoke", "--opt", "2"],
            ["build/smoke"],
            ["build/c100", "build", "examples/modules.c100", "--cache", "build/cache", "-o", "build/cold"],
            ["build/c100", "build", "examples/modules.c100", "--cache", "build/cache", "-o", "build/warm"],
            ["build/warm"],
            ["build/c100", "search", "empty slice", "--json"],
            ["build/c100", "status"],
            ["build/c100", "run", "examples/modules.c100"],
            ["build/c100", "lock", "examples/project/main.c100", "-o", "build/project.lock"],
            ["build/c100", "run", "examples/project/main.c100", "--locked", "build/project.lock"],
            ["build/c100", "run", "examples/callables.c100"],
            ["build/c100", "describe", "std.text.parse_message", "--json"],
            ["build/c100", "run", "examples/generics.c100"],
            ["build/c100", "run", "examples/message.c100"],
            ["build/c100", "run", "examples/memory.c100"],
            ["build/c100", "run", "examples/binary.c100"],
            ["build/c100", "run", "examples/unicode.c100"],
            ["build/c100", "run", "examples/json_tokens.c100"],
            ["build/c100", "run", "examples/csv_fields.c100"],
            ["build/stage3", "check", "examples/callback.c100"],
            ["build/c100", "build", "examples/packet.c100", "--freestanding",
             "--opt", "2", "-o", "build/packet.o"],
            ["build/c100", "check", "examples/packet.c100", "--freestanding", "--target", "aarch64-linux-gnu"],
            ["build/c100", "doc", "examples/ownership.c100"],
            ["build/c100", "fmt", "tools/format.c100"],
            ["build/c100", "test", "examples/midpoint.c100"],
            ["build/c100", "test", "--lint"],
            ["build/c100", "package"],
            ["build/c100", "package", "--gzip"],
            ["build/c100", "run", "examples/json_members.c100"],
            ["build/c100", "run", "examples/seed_enums.c100"],
            ["build/stage3", "check", "examples/seed_enums.c100", "--json"],
            ["build/c100", "test", "--stage", "3"],
            ["build/c100", "schedule", "examples/async.c100", "answer"],
            ["build/c100", "build", "examples/stream.c100", "--async", "packet",
             "--input-hex", "00", "-o", "build/stream"],
            ["build/stream"],
            ["build/stage3", "check", "tests/cases/min.c100", "--json"],
            ["build/stage3", "build", "examples/midpoint.c100", "--opt", "2", "-o", "build/seed-midpoint"],
            ["build/seed-midpoint"],
            ["build/stage3", "build", "examples/project/main.c100", "-o", "build/seed-project"],
            ["build/seed-project"],
            ["build/stage3", "build", "examples/seed_structs.c100", "-o", "build/seed-structs"],
            ["build/seed-structs"],
            ["build/stage3", "build", "examples/seed_arrays.c100", "-o", "build/seed-arrays"],
            ["build/seed-arrays"],
            ["build/stage3", "build", "examples/seed_slices.c100", "-o", "build/seed-slices"],
            ["build/seed-slices"],
            ["build/stage3", "build", "examples/seed_mutable.c100", "-o", "build/seed-mutable"],
            ["build/seed-mutable"],
            ["build/stage3", "check", "std/math.c100", "--json"],
            ["build/stage3", "build", "examples/seed_library.c100", "-o", "build/seed-library"],
            ["build/seed-library"],
            ["build/stage3", "build", "examples/seed_tags.c100", "-o", "build/seed-tags"],
            ["build/seed-tags"],
            ["build/stage3", "check", "std/io.c100", "--json"],
            ["build/stage3", "build", "examples/message.c100", "--opt", "2", "-o", "build/seed-message"],
            ["build/seed-message"],
            ["build/stage3", "build", "examples/seed_nested.c100", "-o", "build/seed-nested"],
            ["build/seed-nested"],
            ["build/stage3", "build", "examples/generics.c100", "-o", "build/seed-generics"],
            ["build/seed-generics"],
            ["build/stage3", "build", "examples/positions.c100", "--opt", "2", "-o", "build/seed-positions"],
            ["build/seed-positions"],
            ["build/stage3", "build", "examples/binary.c100", "--opt", "2", "-o", "build/seed-binary"],
            ["build/seed-binary"],
            ["build/stage3", "build", "examples/csv_fields.c100", "-o", "build/seed-csv"],
            ["build/seed-csv"],
            ["build/stage3", "build", "examples/base64.c100", "-o", "build/seed-base64"],
            ["build/seed-base64"],
            ["build/stage3", "build", "examples/url.c100", "--opt", "2", "-o", "build/seed-url"],
            ["build/seed-url"],
            ["build/stage3", "build", "examples/http.c100", "--opt", "2", "-o", "build/seed-http"],
            ["build/seed-http"],
            ["build/stage3", "build", "examples/chunked.c100", "--opt", "2", "-o", "build/seed-chunked"],
            ["build/seed-chunked"],
            ["build/stage3", "check", "tools/derive.c100", "--json"],
            ["build/stage3", "check", "tools/ieee.c100", "--json"],
            ["build/c100", "prove", "std/math.c100", "--certify", "midpoint", "-o", "build/math.cert",
             "--proof-cache", "build/lemmas", "--json"],
            ["build/c100", "replay-proof", "std/math.c100", "midpoint", "build/math.cert", "--json"],
            ["build/stage3", "check", "tools/cert.c100", "--json"],
            ["build/stage3", "check", "tools/decimal.c100", "--json"],
            ["build/c100", "prove", "std/math.c100", "--certify", "clamp", "-o", "build/clamp.cert", "--json"],
            ["build/c100", "replay-proof", "std/math.c100", "clamp", "build/clamp.cert", "--json"],
            ["build/c100", "check", "std/math.c100", "--require-cert", "clamp", "build/clamp.cert", "--json"],
            ["build/stage3", "check", "tools/bench.c100", "--json"],
            ["build/c100", "bench", "compiler/seed.c100", "--replace", "48 <= c", "49 <= c",
             "--samples", "4", "--call", "digit", "48"],
            ["build/c100", "prove", "examples/midpoint.c100", "--certify", "midpoint",
             "-o", "build/midpoint.cert", "--strict", "--json"],
            ["build/c100", "replay-proof", "examples/midpoint.c100", "midpoint", "build/midpoint.cert", "--json"],
            ["build/c100", "run", "examples/midpoint.c100", "--require-cert", "midpoint", "build/midpoint.cert"],
            ["build/c100", "build", "examples/midpoint.c100", "--require-cert", "midpoint", "build/midpoint.cert", "--cache", "build/checked-cache", "-o", "build/checked-mid"],
            ["build/checked-mid"],
            ["build/stage3", "build", "examples/memory.c100", "-o", "build/seed-memory"],
            ["build/seed-memory"],
            ["build/c100", "run", "examples/compress.c100"],
            ["build/c100", "run", "examples/chunked.c100"],
            ["build/c100", "run", "examples/json_pointer.c100"],
            ["build/c100", "run", "examples/positions.c100"],
            ["build/c100", "run", "examples/json_encode.c100"],
            ["build/c100", "run", "examples/base64.c100"],
            ["build/c100", "run", "examples/url.c100"],
            ["build/c100", "run", "examples/http.c100"],
            ["build/c100", "run", "examples/ws.c100"],
            ["build/c100", "build", "examples/packets.c100", "--async", "example",
             "--input-file", "-o", "build/packets"],
        ]:
            subprocess.run(command, cwd=install, check=True, timeout=30, stdout=subprocess.DEVNULL)
        subprocess.run(["build/c100", "run", "examples/stream.c100", "--async", "packet", "--stdin"],
                       input=b"\x00", cwd=install, check=True, timeout=10)
        (install / "build/input").write_bytes(b"\0\0")
        subprocess.run(["build/packets", "build/input"], cwd=install, check=True, timeout=10)
        reply = subprocess.check_output(["build/c100", "mcp"], cwd=install,
                                        input=b'{"jsonrpc":"2.0","method":"ping","id":1}\n', timeout=15)
        assert reply.strip()==b'{"jsonrpc":"2.0","id":1,"result":{}}'
        subprocess.run(["python3", "tools/test_lsp.py", "build/c100"], cwd=install, check=True, timeout=30)
        assert (install / "build/cold").read_bytes() == (install / "build/warm").read_bytes()
        assert (install / "build" / archive.name).read_bytes() == archive.read_bytes()
        assert (install / "build" / plain.name).read_bytes() == plain.read_bytes()
        subprocess.run(["build/c100", "package", "--verify"], cwd=install, check=True, timeout=180)
        assert (install / "build" / archive.name).read_bytes() == archive.read_bytes()
        # Exercise both paths in the extracted toolchain after comparing
        # the exact archive. Rebuilding can change debug source paths.
        for _ in range(2):
            subprocess.run(["build/c100", "rebuild"], cwd=install, check=True, timeout=120)
        subprocess.run(["build/c100", "run", "examples/unicode.c100"], cwd=install, check=True, timeout=20)
        print(f"Verified {archive}")


if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["--check-dist"]):
        raise SystemExit("usage: python3 tools/package.py [--check-dist]")
    main(bool(sys.argv[1:]))
