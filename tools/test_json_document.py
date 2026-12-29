"""Check complete document structure independently of token boundaries."""
from itertools import product
import json
from pathlib import Path
import random
import struct
import tempfile

from test_json import CC, CLANG, HOST, ROOT, prove, run

PROBE = """module document;
import std.json;
#pure #terminates
i32 bytes_main(slice<u8> bytes) {
    match (json.validate(bytes)) {
        Ok(kind) => {
            if (kind == json.Kind.ArrayStart) { return 1; }
            if (kind == json.Kind.ObjectStart) { return 2; }
            if (kind == json.Kind.String) { return 3; }
            if (kind == json.Kind.Number) { return 4; }
            if (kind == json.Kind.True) { return 5; }
            if (kind == json.Kind.False) { return 6; }
            if (kind == json.Kind.Null) { return 7; }
            return 99;
        }
        Err(e) => {
            if (e == json.JsonError.DepthLimit) { return -1; }
            return 0;
        }
    }
}
"""


def oracle(raw):
    try:
        value = json.loads(raw.decode("utf-8"))
        # Python accepts lone surrogate escapes. C100 requires scalar strings.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except ValueError:
        return 0
    if value is True:
        return 5
    if value is False:
        return 6
    return {list: 1, dict: 2, str: 3, int: 4, float: 4, type(None): 7}[type(value)]


def samples():
    for n in range(5):
        for pieces in product([b"0", b'"x"', b"true", b",", b":", b"[", b"]", b"{", b"}"], repeat=n):
            # Exercise both adjacent punctuation and the whitespace path.
            for sep in (b"", b" "):
                raw = sep.join(pieces)
                yield raw, oracle(raw)
    for value in [None, False, True, 412, -0.21, "a😀b", {"a": [0, {}, None, False]},
                  [1, 2, {"x": ["", -1.73e25], "y": []}], {"a": {"b": [{"c": True}]}}]:
        for ascii_only in (True, False):
            raw = json.dumps(value, ensure_ascii=ascii_only, indent=1).encode()
            yield raw, oracle(raw)
            for i in range(len(raw)):
                for change in (raw[:i], raw[:i] + raw[i+1:], raw[:i] + b"," + raw[i:]):
                    yield change, oracle(change)
    rng = random.Random(927)
    for _ in range(512):
        raw = b"null"
        for _ in range(rng.randrange(1, 24)):
            raw = rng.choice([b'[1,%s,true]', b'{"a":%s}', b'[%s]', b'{"a":{}, "b":%s}']) % raw
        yield raw, oracle(raw)
        i = rng.randrange(len(raw))
        edited = raw[:i] + b"]" + raw[i+1:]
        yield edited, oracle(edited)
    yield b"["*64 + b"]"*64, 1
    yield b"["*65 + b"]"*65, -1
    yield b'{"a":0,"a":1}', 2
    yield b'{"bad":"\\uD800"}', 0
    yield b'{"x":NaN}', 0
    yield b'["\xff"]', 0


def main(folder):
    src = folder / "document.c100"
    src.write_text(PROBE)
    prove(src)
    host = folder / "host.c"
    host.write_text(HOST)
    corpus = folder / "documents"
    with corpus.open("wb") as f:
        for count, (raw, expected) in enumerate(samples(), 1):
            f.write(struct.pack("=iH", expected, len(raw)))
            f.write(raw)
    for level in ("0", "2"):
        obj, exe = folder / "document.o", folder / "document"
        run(CC, "build", src, "--freestanding", "--opt", level, "-o", obj)
        assert not run("nm", "-u", obj).strip()
        run(CLANG, "-std=c99", "-Wall", "-Werror", "-I", ROOT, host, obj, "-o", exe)
        with corpus.open("rb") as data:
            run(exe, str(count), stdin=data)
    print(f"Complete JSON syntax, root kinds and depth limits passed {count} cases per optimization level")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 document ") as folder:
        main(Path(folder))
