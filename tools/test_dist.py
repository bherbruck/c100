"""Exercise release error paths with a small simulated bootstrap and real dist reader."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

from package import NAME

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
# The fake compiler only feeds the reader. The test stops inside the
# extracted copy. Its marker distinguishes rejection from late tool failure.
FAKE = b'''#!/bin/sh
set -eu
case "$1" in
  --release) mkdir build; cp bootstrap/stage0.sh build/c100; chmod +x build/c100 ;;
  bootstrap) ;;
  package)
    case "${2-}" in
      '') cp "$FIXTURE" "build/$NAME.tar" ;;
      --check-manifest)
        echo installed >> "$MARKER"
        test -n "${SWEEP-}" || exit 1 ;;
    esac ;;
  test)
    if test "$2" = --examples; then
        echo ran-examples >> "$MARKER"
        test "${FAIL_AT-}" != examples || exit 1
    fi ;;
  check)
    printf '%s|%s|%s|%s|%s\\n' "$0" "$#" "$2" "${3-}" "${4-}" >> "$MARKER"
    test "$0:$2" != "${FAIL_AT-}" || exit 1 ;;
  prove)
    if test "${3-}" = --strict; then
        echo "prove|$2" >> "$MARKER"
    else
        echo reached-issue >> "$MARKER"
        exit 1
    fi ;;
  *) exit 2 ;;
esac
'''


def invoke(*args, status=2, **settings):
    env = dict(os.environ, NAME=NAME, FIXTURE=str(fixture), MARKER=str(marker))
    env.update(settings)
    p = subprocess.run(["build/c100", *args], cwd=root, env=env,
                       capture_output=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:200], p.stderr[:500])
    assert archive.read_bytes() == b"previous" and archive.stat().st_ino == original
    return p


def tar():
    out = bytearray()
    for line in manifest.read_text().splitlines():
        item = tarfile.TarInfo(NAME + "/" + line[2:])
        item.mode = 0o755 if line.startswith("+") else 0o644
        body = FAKE if line[2:] in ("build/c100", "build/stage2", "build/stage3") else b"x"
        item.size = len(body)
        out += item.tobuf(format=tarfile.USTAR_FORMAT)
        out += body + bytes(-len(body) % 512)
    return out + bytes(1024)


def corrupt(pos, value, checksum=True):
    data = raw.copy()
    data[pos:pos+len(value)] = value
    if checksum:
        data[148:156] = b" " * 8
        data[148:156] = b"%06o\0 " % sum(data[:512])
    return data


with tempfile.TemporaryDirectory(prefix="c100 dist ") as d:
    root = Path(d) / "root with $spaces"
    fixture = Path(d) / "input.tar"
    marker = Path(d) / "marker"
    for directory in ("build", "bootstrap", "tools", "spec"):
        (root / directory).mkdir(parents=True)
    for file in ("README.md", "Makefile", "tools/dist.c100", "tools/manifest.c100"):
        shutil.copyfile(ROOT / file, root / file)
    shutil.copy2(CC, root / "build/c100")
    archive = root / "build" / (NAME + ".tar.gz")
    archive.write_bytes(b"previous")
    original = archive.stat().st_ino
    script = root / "bootstrap/stage0.sh"
    script.write_bytes(FAKE)
    manifest = root / "tools/distribution.txt"
    manifest.write_bytes(invoke("package", "--manifest", status=0).stdout)

    invoke("dist", "--check", "extra")
    invoke("dist", "--other")
    invoke("dist", PATH="")
    added = root / "spec/C100-Addendum-003.md"
    added.touch()
    assert b"missing in tools/distribution.txt: - spec/C100-Addendum-003.md" in invoke(
        "dist", status=1).stderr
    added.unlink()
    added.symlink_to(root / "README.md")
    invoke("dist")
    added.unlink()

    raw = tar()
    for broken in (raw[:-1], raw + b"x", raw[:800], corrupt(0, b"/"),
                   corrupt(156, b"2"), corrupt(100, b"0000777"),
                   corrupt(124, b"77777777777"), corrupt(124, b"8"),
                   corrupt(148, b"0"*6, False), corrupt(157, b"x"),
                   corrupt(257, b"x"), corrupt(136, b"1"), corrupt(345, b"x"), corrupt(513, b"x", False)):
        fixture.write_bytes(broken)
        invoke("dist")
        assert not marker.exists()
    fixture.write_bytes(raw)
    invoke("dist", "--check")
    assert marker.read_bytes() == b"installed\n"
    marker.unlink()
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _: invoke("dist"), range(3)))
    assert marker.read_bytes() == b"installed\n"*3
    assert not list((root / "build").glob(".dist-*"))

    # Only regular top-level programs and installed library sources are
    # checked. Record every actual executable and argument in the extraction.
    selected = ["compiler/seed.c100", "examples/app $name.c100", "std/a.c100",
                "std/sub/module.c100", "tools/dist.c100", "tools/manifest.c100"]
    skipped = ["examples/sub/test.c100", "tools/sub/t.c100", "bench/data.c100",
               "compiler/sub/other.c100", "tests/rejected.c100", "std/not_c100.md"]
    for name in selected + skipped:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    manifest.write_bytes(invoke("package", "--manifest", status=0).stdout)
    fixture.write_bytes(tar())
    marker.unlink()
    invoke("dist", SWEEP="1")
    expected = ["installed", "build/stage3|2|tools/dist.c100||"]
    for name in selected:
        for driver in ("build/c100", "build/stage2", "build/stage3"):
            if name.startswith("tools/"):
                expected.append(f"{driver}|4|{name}|--root|.")
            else:
                expected.append(f"{driver}|2|{name}||")
        if name.startswith("std/"):
            expected.append(f"prove|{name}")
    assert marker.read_text().splitlines() == expected + ["ran-examples", "reached-issue"], marker.read_text()
    marker.unlink()
    invoke("dist", SWEEP="1", FAIL_AT="examples")
    assert marker.read_text().splitlines() == expected + ["ran-examples"]
    for driver in ("build/c100", "build/stage2", "build/stage3"):
        marker.unlink()
        name = "examples/app $name.c100"
        failure = invoke("dist", SWEEP="1", FAIL_AT=f"{driver}:{name}")
        assert f"{driver} rejected {name} or failed to run" in failure.stderr.decode()
        assert marker.read_text().splitlines() == expected[:1+expected.index(f"{driver}|2|{name}||")]
    assert not list((root / "build").glob(".dist-*"))

print("Extracted compiler, standard library, tooling and example checks passed with rollback")
print("Release preflight, tar bounds, private extraction, late failure and concurrent rollback passed")
