"""Cross-check C100's deterministic gzip output against standard decoders."""
import argparse
import gzip
import io
import os
from pathlib import Path
import random
import resource
import struct
import subprocess
import tarfile
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("compiler", nargs="?", type=Path, default=ROOT / "build/c100")
parser.add_argument("--standalone", type=Path, help="also test the installed stream compiler")
parser.add_argument("--full-limit", action="store_true", help="also compress a 256 MiB input")
args = parser.parse_args()
CC = args.compiler.resolve()
SOURCE = "tools/gzip.c100"
HOST = "tools/gzip_host.c"
HEADER = bytes.fromhex("1f 8b 08 00 00 00 00 00 00 ff")
LIMIT = 256 * 1024 * 1024


def run(*args, status=0, **kwargs):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=60, **kwargs)
    assert p.returncode == status, (args, p.returncode, p.stdout[:300], p.stderr[:500])
    return p


def corpus():
    yield b""
    yield b"123456789"  # CRC-32 check value 0xcbf43926.
    yield bytes(range(256))
    yield bytes(range(255, -1, -1))
    rng = random.Random(1951)
    for size in (1, 2, 3, 4, 7, 8, 9, 257, 258, 259, 32767, 32768, 32769, 262144):
        yield rng.randbytes(size)
    # One literal followed by a distance-one match at each code boundary.
    for length in (3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 18, 19, 34, 35,
                   66, 67, 130, 131, 226, 227, 257, 258):
        yield b"x" * (length + 1)
    for distance in (1, 2, 3, 4, 5, 6, 7, 8, 9, 16, 17, 32, 33, 64, 65, 128,
                     129, 256, 257, 512, 513, 1024, 2048, 4096, 8192, 16384,
                     16385, 24576, 24577, 32767, 32768, 32769):
        block = b"ABC"[:distance].ljust(distance, b"z")
        yield block + (block * (1 + 258 // len(block)))[:258]
    for _ in range(16):
        base = rng.randbytes(rng.randrange(3, 1000))
        yield b"".join(base + rng.randbytes(rng.randrange(40)) for _ in range(15))


def archive():
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in (SOURCE, HOST, "bootstrap/native.c", "compiler/seed.c100"):
            data = (ROOT / name).read_bytes()
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
    return stream.getvalue()


def roundtrip(tools, work, data, direct=()):
    source = work / 'unusual name "$()\n.tar'
    source.write_bytes(data)
    previous = None
    for number, tool in enumerate(tools):
        out = work / f"result {number}.gz"
        p = run(tool, source, out, env=dict(os.environ, PATH="", TZ=f"UTC+{number}",
                                            SOURCE_DATE_EPOCH=str(number + 10)))
        assert not p.stdout and not p.stderr
        result = out.read_bytes()
        out.unlink()
        assert result[:10] == HEADER and result[10] & 7 == 3
        assert result[-8:] == struct.pack("<II", zlib.crc32(data), len(data))
        assert len(result) <= len(data) + len(data) // 8 + 32
        assert gzip.decompress(result) == data
        raw = zlib.decompressobj(-15)
        assert raw.decompress(result[10:]) == data and raw.eof and raw.unused_data == result[-8:]
        if not data:
            assert result[10:-8] == b"\x03\x00"
        if previous is not None:
            assert result == previous
        previous = result
    for exe in direct:
        assert run(exe, "--archive", input=b"E" + data).stdout == previous
        assert run(exe, "--archive", input=b"D" + previous).stdout == data
    return len(previous)


def limit_write():
    resource.setrlimit(resource.RLIMIT_FSIZE, (4, 4))


def boundaries(tool, work):
    source, out = work / "input", work / "output"
    source.write_bytes(b"example")
    run(tool, status=2)
    run(tool, source, status=2)
    run(tool, source, out, "extra", status=2)
    run(tool, source, source, status=2)
    assert source.read_bytes() == b"example"
    run(tool, source, out, preexec_fn=limit_write, status=2)
    assert not out.exists()
    fifo = work / "fifo"
    os.mkfifo(fifo)
    alias = work / "link"
    alias.symlink_to(source)
    for invalid in (alias, fifo, work, work / "missing"):
        run(tool, invalid, out, status=2)
        assert not out.exists()
    run(tool, source, alias, status=2)
    assert alias.is_symlink() and source.read_bytes() == b"example"
    out.write_bytes(b"prior output")
    run(tool, source, out, status=2)
    assert out.read_bytes() == b"prior output"
    out.unlink()
    with source.open("wb") as f:
        f.truncate(LIMIT + 1)
    run(tool, source, out, status=2)
    assert not out.exists() and not list(work.glob(".c100-gzip-*"))
    if args.full_limit:
        with source.open("wb") as f:
            f.truncate(LIMIT)
        run(tool, source, out)
        block = bytes(1024 * 1024)
        with gzip.open(out, "rb") as stream:
            for _ in range(LIMIT // len(block)):
                assert stream.read(len(block)) == block
            assert not stream.read(1)
        out.unlink()
    # Race publication and interrupt during compression, after private staging.
    with source.open("wb") as f:
        f.truncate(16 * 1024 * 1024)
    for interrupt in (False, True):
        with subprocess.Popen([tool, source, out], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as p:
            deadline = time.monotonic() + 10
            while not list(work.glob(".c100-gzip-*")):
                assert p.poll() is None and time.monotonic() < deadline
                time.sleep(0.001)
            if interrupt:
                p.terminate()
            else:
                with out.open("xb") as f:
                    f.write(b"another writer")
            p.communicate(timeout=30)
            assert p.returncode == 2
        if not interrupt:
            assert out.read_bytes() == b"another writer"
            out.unlink()
        assert not out.exists() and not list(work.glob(".c100-gzip-*"))


def services(work):
    invalid = work / "invalid.c100"
    exe = work / "invalid"
    for stub in ("i32 io_read(){return 0;}", "bool io_mode(){return false;}",
                 "i32 io_build_stage(i32 x,i32 y){return 2;}", "i32 io_load(i32 a,i32 b){return 0;}"):
        invalid.write_text("module invalid; " + stub + " i32 main(){return 0;}")
        p = run(CC, "build", invalid, "--host", HOST, "-o", exe, status=1)
        assert b"E0700" in p.stderr and not exe.exists()
    # Even a malformed trusted client cannot read outside the supplied
    # buffer, address arbitrary words or write unbounded output.
    source, out = work / "zero", work / "bad"
    source.write_bytes(b"")
    stubs = (ROOT / SOURCE).read_text().split("const i32 HEAD")[0]
    for statement in ("return io_get(1,0);", "return io_set(1,0,0);",
                      "return io_read(0);", "return io_get(0,166000);",
                      "return io_set(0,-1,0);", "return io_write(256);",
                      "i32 n=0; while(n<33){i32 ok=io_write(0); n=n+1;} return 0;"):
        invalid.write_text(stubs + "i32 main(){" + statement + "}")
        run(CC, "build", invalid, "--host", HOST, "-o", exe)
        run(exe, source, out, status=2)
        assert not out.exists() and not list(work.glob(".c100-gzip-*"))


def stream_tool(work, name, source, level):
    ir = run(args.standalone.absolute(), "--compiler", input=(ROOT / source).read_bytes()).stdout
    obj = work / "stream.o"
    exe = work / (name + "-" + level)
    run(os.environ.get("C100_LLC", "llc"), "-O=" + level, "-filetype=obj", "-o", obj, "-",
        input=ir)
    run(os.environ.get("C100_LD", "ld"), "-static", "-e", "_start", "--build-id=none",
        "--fatal-warnings", "-o", exe, obj)
    return exe


def distribution_frame(work, codec):
    # An optimized compiler can push the total past 8 MiB even when
    # every individual member fits. Keep both per-file checks in force.
    writer = stream_tool(work, "package", "tools/package.c100", "2")
    contents = [bytes(4 << 20), b"x" * (4 << 20)]
    frame = b"+ bin/a\n- src/b\n\0" + b"".join(
        str(len(data)).encode() + b"\n" + data for data in contents)
    assert not run(writer, "--archive", input=frame, status=2).stdout
    tar = run(writer, "--bundle", input=frame).stdout
    wire = run(codec, "--bundle", input=b"E" + tar).stdout
    assert gzip.decompress(wire) == tar
    assert run(codec, "--bundle", input=b"D" + wire).stdout == tar
    assert not run(codec, "--archive", input=b"D" + wire, status=2).stdout
    with tarfile.open(fileobj=io.BytesIO(tar), mode="r:") as reader:
        assert reader.getnames() == ["bin/a", "src/b"]
        for item, mode, data in zip(reader, (0o755, 0o644), contents):
            assert item.mode == mode and reader.extractfile(item).read() == data
    too_large = b"- src/b\n\0004194305\n" + bytes((4 << 20) + 1)
    for invalid in (too_large, frame[:-1], frame + b"\0"):
        assert not run(writer, "--bundle", input=invalid, status=2).stdout


def standalone(work):
    if not args.standalone:
        return []
    results = []
    for level in ("0", "2"):
        exe = stream_tool(work, "stream", SOURCE, level)
        results.append(exe)
        assert not run(exe, status=2).stdout
        # A corrupt trailer or nonzero padding must discard even a fully
        # reconstructed payload. Exercise every bit in the empty member.
        empty = run(exe, "--archive", input=b"E").stdout
        for i in range(len(empty) * 8):
            wire = bytearray(empty)
            wire[i // 8] ^= 1 << (i % 8)
            assert not run(exe, "--archive", input=b"D" + wire, status=2).stdout
        wire = run(exe, "--archive", input=b"E" + b"abc" * 65536).stdout
        for bad in [b"", b"?", b"D", b"D" + wire + wire, b"D" + wire + b"x",
                    b"D" + wire[:10] + b"\x03\x02" + wire[-8:]]:
            assert not run(exe, "--archive", input=bad, status=2).stdout
        for i in (0, 1, 9, 11, 14, len(wire)//2, len(wire)-1):
            assert not run(exe, "--archive", input=b"D" + wire[:i], status=2).stdout
        for i in range(1, 9):
            damaged = bytearray(wire)
            damaged[-i] ^= 1
            assert not run(exe, "--archive", input=b"D" + damaged, status=2).stdout
    # Check the last byte at the input boundary and the decoded size
    # independently. Write one zero then enough distance-one copies to
    # overflow the limit in a single block. zlib can split large streams.
    for flag, capacity in (("--archive", 8 << 20), ("--bundle", 12 << 20)):
        full = bytes(capacity - 1)
        wire = run(results[-1], flag, input=b"E" + full).stdout
        assert gzip.decompress(wire) == full
        assert run(results[-1], flag, input=b"D" + wire).stdout == full
        assert not run(results[-1], flag, input=b"E" + full + b"x", status=2).stdout
        repeats = len(full) // 258 + 1
        excess = bytes(1 + repeats * 258)
        bits = "110" + "00110000" + "1100010100000" * repeats + "0000000"
        data = int(bits[::-1], 2).to_bytes((len(bits)+7)//8, "little")
        wire = HEADER + data + struct.pack("<II", zlib.crc32(excess), len(excess))
        assert gzip.decompress(wire) == excess and data[0] & 7 == 3
        assert not run(results[-1], flag, input=b"D" + wire, status=2).stdout
    distribution_frame(work, results[-1])
    return results


def main():
    run(CC, "check", SOURCE)
    run(CC, "run", SOURCE, status=2)
    with tempfile.TemporaryDirectory(prefix="c100 gzip ") as folder:
        work = Path(folder)
        tools = [work / "gzip 0", work / "gzip 2"]
        for opt, tool in zip(("0", "2"), tools):
            run(CC, "build", SOURCE, "--host", HOST, "--opt", opt, "-o", tool)
        direct = standalone(work)
        for data in corpus():
            roundtrip(tools, work, data, direct)
        assert roundtrip(tools, work, b"abc" * 100000) < 4000
        tar = archive()
        assert roundtrip(tools, work, tar, direct) < len(tar) // 2
        boundaries(tools[1], work)
        services(work)
    print("C100 gzip reproducibility, DEFLATE roundtrips, limits and publication checks passed")


if __name__ == "__main__":
    main()
