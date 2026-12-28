"""Check the unchanged gunzip entry and guarded count conversions at every stage."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from test_compress import changed, encoded
from test_transform import CHECK_GUNZIP, build, decode

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
EXAMPLE = ROOT / "examples/gunzip.c100"
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/no/such/compiler")
TARGETS = (("i8", 7), ("i16", 15), ("i32", 31), ("i64", 63), ("isize", 63))


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=60, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:500], p.stderr[:500])
    return p.stdout, p.stderr


def check(src, reject=False, stages=STAGES):
    results = set()
    for cc in stages:
        data, _ = run(cc, "check", src, "--json", status=int(reject), env=NO_TOOLS)
        answer = json.loads(data)
        assert answer["ok"] != reject, (cc, src, answer)
        if reject:
            d = answer["diagnostics"][0]
            assert d["code"] == "E0700", (cc, src.read_text(), d)
            results.add((answer["revision"], d["file"], d["start"], d["end"]))
        else:
            results.add(answer["revision"])
    assert len(results) == 1, (src.read_text(), results)


def compare(src, out, trap=None):
    check(src)
    status = 101 if trap else 0
    expected = run(STAGES[0], "run", src, status=status)
    if trap:
        assert expected[1].startswith(trap), expected
    units = {run(cc, "emit-c", src, env=NO_TOOLS)[0] for cc in STAGES[1:]}
    assert len(units) == 1, src
    for cc in STAGES:
        for opt in ("0", "2"):
            run(cc, "build", src, "--opt", opt, "-o", out)
            assert run(out, status=status) == expected, (src, cc, opt)
    return units.pop()


def samples():
    for raw in (b"", b"123456789", bytes(range(64)), b"abc" * 50):
        for level in (0, 6):
            wire = encoded(raw, level)
            yield wire, raw, len(raw), len(raw)
            yield wire, raw, len(raw) + 1, len(raw)
    good = encoded(b"message")
    yield good, None, 6, -2
    yield good, None, 0, -2
    yield good[:-1], None, 7, -1
    yield bytes(changed(good, -8)), None, 7, -1
    yield good + b"x", None, 7, -1


def hosted():
    # Preserve the example as the byte-for-byte prefix. The seed requires
    # a hosted main for executable builds. Keep the output's exterior
    # sentinels even on failure, when the interior is unspecified.
    yield EXAMPLE.read_text()
    calls = []
    for i, (wire, raw, capacity, count) in enumerate(samples()):
        calls.append(f"sample{i}();")
        yield f"void sample{i}() {{"
        yield f"u8[{len(wire)}] data={list(wire)};"
        yield f"u8[{capacity+2}] dest={[165] * (capacity+2)};"
        yield f"i32 n=transform_main(view(data,0,data.len),view_mut(dest,1,{capacity+1}));"
        yield f"#check(n=={count} && dest[0]==165 && dest[{capacity+1}]==165);"
        if raw:
            yield f"u8[{len(raw)}] expected={list(raw)};"
            yield "usize j=0;while(j<expected.len){#check(dest[j+1]==expected[j]);j=j+1;}"
        if count >= 0 and count < capacity:
            yield f"#check(dest[{count+1}]==165);"
        yield "}"
    yield "i32 main(){" + "".join(calls) + "return 0;}"


def counts():
    yield "module counts;"
    calls = []
    for dest, bits in TARGETS:
        high = (1 << bits) - 1
        for suffix, guard in (("gt", f"n>{high}"), ("le", f"{high+1}<=n")):
            name = f"to_{dest}_{suffix}"
            yield f"#terminates {dest} {name}(u64 n){{"
            yield f"if({guard}){{return -1;}} return cast<{dest}>(n);}}"
            for n in (0, high, high+1, 2**64-1):
                calls.append(f"#check({name}({n})=={n if n <= high else -1});")
    for dest, bits in TARGETS[:3]:
        lo, hi = -(1 << bits), (1 << bits)-1
        for suffix, guard in [
                ("outside", f"n>{hi} || n<{lo}"),
                ("reverse", f"{hi+1}<=n || {lo-1}>=n"),
                ("inside", f"!(n>={lo} && n<={hi})")]:
            name = f"narrow_{dest}_{suffix}"
            yield f"#terminates {dest} {name}(i64 n){{"
            yield f"if({guard}){{return -1;}} return cast<{dest}>(n);}}"
            for n in (-(1 << 63), lo-1, lo, 0, hi, hi+1, (1 << 63)-1):
                calls.append(f"#check({name}({n})=={n if lo <= n <= hi else -1});")
    yield """
        #terminates i8 literal() {return cast<i8>(127);}
        #terminates i16 lift(u8 n) {return cast<i16>(n);}
        #terminates i32 count(usize n) #requires(n<=2147483647) {return cast<i32>(n);}
        #terminates i32 drop(usize n) {
            while(n>2147483647) #decreases(n) {n=n-1;}
            return cast<i32>(n);
        }
        #terminates i8 scan(u32 n) {
            while(n>0) #decreases(n) {if(n<128){return cast<i8>(n);}n=n-1;}
            return 0;
        }
        i32 main(){
            #check(literal()==127 && lift(255)==255 && count(2147483647)==2147483647);
            #check(drop(2147483650)==2147483647 && scan(129)==127);
    """
    yield "".join(calls) + "return 0;}"


with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed transform ") as tmp:
    folder = Path(tmp)
    path, exe = folder / "driver.c100", folder / "app"
    check(EXAMPLE)
    proof = json.loads(run(STAGES[0], "prove", EXAMPLE, "--strict", "--json")[0])
    assert proof["ok"] and not proof["unknown"] and not proof["refuted"], proof
    for level in ("0", "2"):
        transform = build(folder, EXAMPLE, level, CHECK_GUNZIP)
        for case in samples():
            decode(transform, *case)

    path.write_text("\n".join(hosted()))
    unit = compare(path, exe)
    # Proof never erases the source-level checked cast.
    start = EXAMPLE.read_bytes().index(b"cast<i32>(n)")
    end = start + len("cast<i32>(n)")
    assert re.search(rf"d\(-32,t[0-9]+,{start},{end}\)".encode(), unit)
    path.write_text("\n".join(counts()))
    compare(path, exe)

    # The source really needs both the guard and the same, unchanged binder.
    for old, new in (
        ("n > 2147483647", "n > 2147483648"),
        ("n > 2147483647", "output.len > 2147483647"),
        ("n > 2147483647", "n > 2147483647 && output.len > 0"),
        ("return cast", "n=2147483648; return cast"),
        ("cast<i32>(n)", "cast<i32>(n+1)"),
    ):
        assert old in EXAMPLE.read_text()
        path.write_text(EXAMPLE.read_text().replace(old, new) + "i32 main(){return 0;}")
        check(path, True)
        exe.write_bytes(b"previous")
        for cc in STAGES:
            run(cc, "build", path, "-o", exe, status=1, env=NO_TOOLS)
            assert exe.read_bytes() == b"previous"

    for dest, bits in TARGETS:
        path.write_text(f"module bad;#terminates {dest} f(u64 n){{"
                        f"if(n>{1 << bits}){{return -1;}}return cast<{dest}>(n);}}")
        check(path, True)
    for function in (
        "i32 f(usize n){return cast<i32>(n);}",
        "i8 f(){return cast<i8>(128);}",
        "i8 f(){return cast<i8>(-129);}",
        "i8 f(usize n){while(n>127)#decreases(n){n=n-1;}n=128;return cast<i8>(n);}",
        "i8 f(i32 n){if(n>127){return -1;}return cast<i8>(n);}",
        "i32 f(usize n)#requires(n<=2147483647){if(n==0){n=2147483648;}return cast<i32>(n);}",
        "i32 f(usize n){if(n>2147483647){return -1;}return cast<i32>(n)+1;}",
        "i32 f(usize n){while(n>2147483648)#decreases(n){n=n-1;}return cast<i32>(n);}",
        "i32 f(usize n){while(n>2147483647)#decreases(n){break;}return cast<i32>(n);}",
        "i32 f(usize n){while(n>2147483647)#decreases(n){n=n;}return cast<i32>(n);}",
        "i8 f(u32 n){while(n>0)#decreases(n){if(n<=128){return cast<i8>(n);}n=n-1;}return 0;}",
    ):
        path.write_text("module bad;#terminates " + function)
        check(path, True)

    # Both bounds must apply to the same unchanged formal. The checked
    # conversion is still emitted even with a complete interval proof.
    path.write_text("module signed;#terminates i8 f(i32 n){"
                    "if(n>127 || n < -128){return -1;}return cast<i8>(n);}")
    check(path)
    path.write_text(path.read_text() + "i32 main(){return 0;}")
    start = path.read_bytes().index(b"cast<i8>(n)")
    end = start + len("cast<i8>(n)")
    for cc in STAGES[1:]:
        unit = run(cc, "emit-c", path, env=NO_TOOLS)[0]
        assert re.search(rf"c\(-8,t[0-9]+,{start},{end}\)".encode(), unit)
    for guard, write in [
            ("n>127 && n< -128", ""), ("n>128 || n< -128", ""),
            ("n>127 || n< -129", ""), ("n>127 || y< -128", ""),
            ("y>127 || n< -128", ""), ("n>127 || n< -128", "n=128;"),
            ("n>127 || n< -128", "auto p=&mut n;*p=128;")]:
        path.write_text("module signed;#terminates i8 f(i32 n,i32 y){if(" + guard +
                        "){return -1;}" + write + "return cast<i8>(n);}")
        check(path, True)

    # Omit the proof request deliberately. A lossy cast must still trap
    # at the same source span in the interpreter and every native build.
    path.write_text("module loss;i32 main(){usize n=2147483648;return cast<i32>(n);}")
    compare(path, exe, b"T0009")
    path.write_text("module loss;i32 main(){i32 n= -129;auto x=cast<i8>(n);return 0;}")
    compare(path, exe, b"T0009")

print("Seed gunzip transform, signed count boundaries, guard failures and checked casts passed")
