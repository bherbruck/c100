"""WebSocket oracle, tagged record layouts and endpoint proofs on all stages."""
import json
from pathlib import Path
import subprocess
import tempfile

from test_ws import OPCODES, edges, oracle, random_cases

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*args, status=0):
    p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=45)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(path, code=None, stages=STAGES):
    answers = set()
    for cc in stages:
        data = json.loads(run(cc, "check", path, "--json", status=int(bool(code)))[0])
        assert data["ok"] == (not code), (cc, path, data)
        if code:
            d = data["diagnostics"][0]
            assert d["code"] == code, (cc, path.read_text(), d)
            answers.add((data["revision"], d["file"], d["start"], d["end"]))
        else:
            answers.add(data["revision"])
    assert len(answers) == 1, (path.read_text(), answers)


def compare(path, status=0, trap=None):
    check(path)
    expected = run(STAGES[0], "run", path, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    assert len({run(cc, "emit-c", path) for cc in STAGES[1:]}) == 1
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", path, "--opt", opt, "-o", out)
            assert run(out, status=status) == expected, (cc, path, opt)


def frames():
    # Give each frame a separate fixed array to stay within the seed's
    # storage budget even for a large corpus. Check every returned field.
    cases = [*edges(), *random_cases(32)]
    yield "module frames; import std.ws;"
    for i, (data, start) in enumerate(cases):
        expected = oracle(data, start)
        values = list(data) or [0]
        yield f"bool frame{i}() {{ u8[{len(values)}] bytes = {values};"
        yield f"match (ws.parse_header(view(bytes, 0, {len(data)}), {start})) {{"
        if isinstance(expected, str):
            yield f"Err(e) => {{ return e == ws.FrameError.{expected}; }}"
            yield "Ok(h) => { return false; }"
        else:
            fin, opcode, mask, offset, length = expected
            yield "Err(e) => { return false; } Ok(h) => {"
            yield f"if (h.fin != {str(bool(fin)).lower()} || h.opcode != ws.Opcode.{OPCODES[opcode]})"
            yield "{ return false; }"
            yield f"if (h.payload_length != {length} || h.payload_offset != {offset})"
            yield "{ return false; } match (h.mask_offset) {"
            yield f"Some(n) => {{ return n == {mask} && n != 0; }}"
            yield f"None => {{ return {str(not mask).lower()}; }} }} }}"
        yield "} }"
    yield "i32 main() {"
    for i in range(len(cases)):
        yield f"#check(frame{i}());"
    yield "return 0; }"


VALUES = """module values;
struct Envelope { Reply data; };
type Reply = Result<Option<Row[2]>, Detail>;
struct Detail { Option<Row> rejected; };
struct Row { u8 n; };
i32 main() {
    auto row = Row{n:42};
    auto a = Envelope{data:Ok(Some([row,row]))};
    auto copy = a;
    a.data = Err(Detail{rejected:Some(row)});
    row.n = 0;
    match (a.data) {
        Err(detail) => {
            match (detail.rejected) { Some(x) => { #check(x.n == 42); } None => { return 1; } }
        }
        Ok(items) => { return 2; }
    }
    match (copy.data) {
        Err(detail) => { return 3; }
        Ok(items) => {
            match (items) {
                Some(xs) => { return cast<i32>(xs[1].n); }
                None => { return 4; }
            }
        }
    }
}
"""

ENDPOINT = """module bounds;
#terminates void accept(usize size, usize end) #requires(end <= size) {}
#terminates void probe(slice<u8> data, slice<u8> other, usize i) {
    if (i > data.len) { return; }
    usize room = data.len - i;
    if (room < 2) { return; }
    accept(data.len, i + 2);
}
"""

BAD_BASE = """module projection;
struct X { Option<usize> value; };
#terminates bool test() {
    match (X{value:Some(1/0)}.value) {
        Some(n) => { return true; }
        None => { return false; }
    }
}
i32 main() { auto ignored=test(); return 0; }
"""

with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed ws ") as tmp:
    path, out = Path(tmp) / "case.c100", Path(tmp) / "app"
    check(ROOT / "std/ws.c100")
    compare(ROOT / "examples/ws.c100")
    path.write_text("\n".join(frames()))
    compare(path)
    path.write_text(VALUES)
    compare(path, 42)
    path.write_text(BAD_BASE)
    check(path, "E0700")
    path.write_text(BAD_BASE.replace("#terminates", ""))
    compare(path, 101, b"T0002")

    path.write_text(ENDPOINT)
    check(path)
    for old, new in (
        ("i + 2", "i + 3"),
        ("end <=", "end <"),
        ("accept(data.len", "accept(other.len"),
        ("    accept(", "    i=data.len; accept("),
        ("    if (room", "    room=2; if (room"),
    ):
        path.write_text(ENDPOINT.replace(old, new))
        check(path, "E0700")

    for code, body in (
        ("E0400", "struct S{Option<S> v;};"),
        ("E0400", "struct S{Result<u8,S> v;};"),
        ("E0400", "struct S{T v;};type T=Result<u8[1],S[1]>;"),
        ("E0400", "struct S{Result<u8,T> v;};struct T{Option<S> w;};"),
        ("E0500", "struct S{Option<slice<u8>> v;};"),
        ("E0400", "struct S{Option<void> v;};"),
        ("E0400", "struct S{Option<u8> v;};void f(){auto s=S{v:Ok(1)};}"),
        ("E0401", "struct S{Option<u8> v;};void f(){auto s=S{v:Some(256)};}"),
        ("E0400", "struct S{Option<u8> v;};void f(){auto s=S{v:None};s.v=Some(false);}"),
    ):
        path.write_text("module test;" + body)
        check(path, code)

    # A shared alternative costs only its maximum size. Memoized heights
    # must still be checked when a new outer layout reuses a prior child.
    dag = "module dag;type T0=u8;" + "".join(
        f"type T{i+1}=Result<T{i},T{i}>;" for i in range(31))
    path.write_text(dag + "struct Box{T31 item;};i32 main(){return 0;}")
    check(path, stages=STAGES[1:])
    unit = run(STAGES[3], "emit-c", path)[0]
    assert unit.count(b"typedef struct{") == 32
    for reverse in (False, True):
        chain = [f"struct R{i}{{Option<R{i+1}> item;}};" for i in range(15)]
        chain.append("struct R15{Option<u8> item;};")
        if reverse:
            chain.reverse()
        path.write_text("module chain;" + "".join(chain))
        check(path)
        path.write_text(path.read_text() + "struct TooDeep{R0 root;};")
        check(path, "E0200", STAGES[1:])

    # The last three fields use 96 words. The tag still needs its
    # discriminant and one word per logical byte in the alternative.
    for n in (255, 256, 926, 927):
        path.write_text("module layout;struct S{Result<u8,Row> value;u8[256] a;u8[256] b;u8[255] c;};"
                        f"struct Row{{u8[{n}] bytes;}};i32 main(){{return 0;}}")
        check(path)
        path.write_text(path.read_text() + "void take(S x){}")
        if n <= 926:
            check(path)
        else:
            check(path, stages=STAGES[:1])
            check(path, "E0200", STAGES[1:])
            out.write_bytes(b"previous")
            run(STAGES[3], "build", path, "-o", out, status=1)
            assert out.read_bytes() == b"previous"

print("Seed WebSocket frames, tagged record layouts, payload guards and endpoint proofs passed")
