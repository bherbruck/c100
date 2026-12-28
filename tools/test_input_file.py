"""One explicitly granted regular file, shared semantics across async hosts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT / "build/c100").resolve()
SOURCE = ROOT / "examples/stream.c100"


def run(argv, expected=0, **kwargs):
    proc = subprocess.run(argv, capture_output=True, timeout=15, **kwargs)
    assert proc.returncode == expected, (argv, expected, proc.returncode, proc.stderr, proc.stdout[:400])
    return proc


def variants(root, source, entry):
    flags = [source, "--async", entry, "--input-file"]
    result = [[CC, "run", *flags]]
    for opt in ("0", "2"):
        binary = root / (entry + opt)
        run([CC, "build", *flags, "--opt", opt, "-o", binary])
        result.append([binary])
    return result


def no_stdin():
    os.close(0)


with tempfile.TemporaryDirectory(prefix="c100 file source ") as name:
    folder = Path(name)
    path = folder / "example $ data"
    pipe = folder / "fifo"
    os.mkfifo(pipe)
    link = folder / "link"
    link.symlink_to(path)
    commands = variants(folder, SOURCE, "packet")
    for argv in commands:
        for data, result in ((b"", 255), (b"\x00", 0), (b"\x04C100", 4), (b"\x04C10", 255),
                             (b"\xff", 254), (bytes([64])+b"x"*64, 64), (b"\x03abcTAIL", 3)):
            path.write_bytes(data)
            p = run([*argv, path], result, input=b"\x00")
            assert not p.stdout and not p.stderr and path.read_bytes()==data
        run([*argv, path], 3, preexec_fn=no_stdin)
        for args in ([], [path, path], [link], [folder], [pipe], [folder/"absent"], ["/dev/null"]):
            assert run([*argv, *args], 2).stderr
    # A separate source reads to EOF without the script size cap.
    src = folder / "stream.c100"
    src.write_text("""module stream;
async i32 all() {
    i32 count = 0;
    while (true) {
        match (await read_byte()) {
            Some(byte) => { count = count + 1; }
            None => { break; }
        }
    }
    #check(count == 32769);
    match (await read_byte()) {
        None => { return 42; }
        Some(b) => { return 1; }
    }
}
""")
    for argv in variants(folder, src, "all"):
        path.write_bytes(b"x"*32769)
        run([*argv, path], 42)
        path.write_bytes(b"x")
        assert b"T0003" in run([*argv, path], 101).stderr
    for flags in (["--trace"], ["--stdin"], ["--input-hex", "00"], ["--input-file", path]):
        run([*commands[0], path, *flags], 2)
    run([CC, "run", SOURCE, "--input-file", path], 2)
    run([CC, "schedule", SOURCE, "packet", "--input-file", path], 2)
    run([CC, "build", SOURCE, "--async", "packet", "--input-file", path, "-o", folder/"bad"], 2)
    assert not (folder/"bad").exists()
    # Ordinary programs never infer file access from a path in the arguments.
    normal = folder / "scripted"
    run([CC, "build", SOURCE, "--async", "packet", "-o", normal])
    run([normal, path], 255)
    assert "file" in json.loads(run([CC, "capabilities", "--json"]).stdout)["executor"]["hostedInput"]
print("Explicit hosted file input, traps, EOF, rejection paths and replay isolation passed")
