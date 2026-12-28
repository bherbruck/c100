"""Offline imports, declaration privacy, source identity and host confinement."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:400], p.stderr[:400])
    return p


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode() if isinstance(text, str) else text)


def query(cc, path, flags, code):
    p = run(cc, "check", path, "--json", *flags, status=1 if code else 0)
    data = json.loads(p.stdout)
    assert data["ok"] == (not code), data
    if not code:
        return data["revision"], None
    d = data["diagnostics"][0]
    assert d["code"] == code, (cc, data)
    return data["revision"], (d["file"], d["start"], d["end"])


def verify(path, flags=(), code=None):
    results = [query(cc, path, flags, code) for cc in STAGES]
    assert len(set(results)) == 1, (path.read_bytes(), results)
    return results[0][0]


def compare(path, out, flags=(), status=42):
    revision = verify(path, flags)
    vm = run(STAGES[0], "run", path, *flags, status=status)
    translations = {run(cc, "emit-c", path, *flags).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, path
    for cc, opt in zip(STAGES[2:], ("0", "2")):
        run(cc, "build", path, *flags, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (native, vm)
    return revision


# The diamond imports base exactly once. Each consumer owns its own
# private helper, local alias and qualifier scope.
BASE = """module arithmetic.base;
pub const i32 UNIT=1;
const i32 HIDDEN=3;
pub #pure i32 inc(i32 x) #requires(x>0) #ensures(result>x) {return x+UNIT;}
pub i32 main(){return 11;}
"""
LEFT = """module users.left;
import arithmetic.base;
type Step=fn(i32 x)->i32 #pure #requires(x>0) #ensures(result>x);
i32 helper(i32 x){return x+base.UNIT;}
pub #pure i32 apply(Step f,i32 x){return helper(f(x));}
"""
RIGHT = """module users.right;
import arithmetic.base;
i32 helper(){return base.UNIT;}
pub #pure i32 count(){return helper();}
"""
APP = """module app.example;
import users /* group */ . left;
import users.right;
import arithmetic.base;
type Step=fn(bool)->bool;
#pure i32 main() #ensures(result>base.UNIT) {
    return left.apply(base.inc,39) + right.count();
}
"""
SIMPLE = "module app; import common; i32 main(){return common.value();}"
OK = "module common; pub i32 value(){return 42;}"


with tempfile.TemporaryDirectory(dir=BUILD, prefix='seed "module" ') as folder:
    work = Path(folder)
    root = work / "project with spaces"
    src = work / "app with arbitrary basename.c100"
    out = work / "my program"
    flags = ("--root", root)
    base = root / "arithmetic/base.c100"
    write(src, APP)
    write(base, BASE)
    write(root / "users/left.c100", LEFT)
    write(root / "users/right.c100", RIGHT)
    revision = compare(src, out, flags)
    write(base, BASE.replace("UNIT=1", "UNIT=2"))
    assert compare(src, out, flags, 45) != revision
    write(base, BASE)
    assert verify(src, flags) == revision
    # A trap in the imported declaration must retain the file-local span.
    write(src, APP.replace("base.inc,39", "base.inc,0"))
    compare(src, out, flags, 101)
    write(src, APP.replace("base.inc,39", "base.inc,2147483647"))
    compare(src, out, flags, 101)
    write(src, APP.replace("return left.apply(base.inc,39) + right.count();", "return left.helper(41);"))
    verify(src, flags, "E0301")
    write(src, APP.replace("base.UNIT", "base.HIDDEN"))
    verify(src, flags, "E0301")
    # Imported callback aliases are resolved in the defining module.
    # Qualified and unqualified predicates must not silently match.
    write(base, BASE.replace("x>0", "x>UNIT"))
    write(src, """module app; import arithmetic.base;
        type F=fn(i32 x)->i32 #pure #requires(x>base.UNIT) #ensures(result>x);
        i32 main(){F f=base.inc;return f(41);}""")
    verify(src, flags, "E0400")

    # Default resolution uses the supplied file's directory. Explicit
    # --root never falls back to that directory or the process cwd.
    common = work / "common.c100"
    write(src, SIMPLE)
    write(common, OK)
    compare(src, out)
    verify(src, flags, "E0301")
    for cc in STAGES[1:]:
        run(cc, "build", src, "-o", common, status=2)
        assert common.read_text() == OK
    write(work / "other/common.c100", "module other.common;")
    for text, code in [
        (SIMPLE.replace("common.value", "value"), "E0301"),
        (SIMPLE.replace("common.value", "missing.value"), "E0301"),
        (SIMPLE.replace("common.value", "common.missing"), "E0301"),
        (SIMPLE.replace("import common;", "import common; import common;"), "E0302"),
        (SIMPLE.replace("import common;", "import common; import other.common;"), "E0302"),
        (SIMPLE.replace("i32 main()", "const i32 common=0; i32 main()"), "E0302"),
        (SIMPLE.replace("return common.value();", "i32 common=1;return common;"), "E0302"),
    ]:
        write(src, text)
        verify(src, code=code)

    write(src, SIMPLE)
    write(work / "two.c100", "module two; import common;")
    for text, code in [
        ("module wrong;", "E0303"),
        ("module common; import app;", "E0303"),
        ("module common; import two;", "E0303"),
        ("module common; import missing;", "E0301"),
        (OK.replace("pub ", ""), "E0301"),
        (OK + " i32 value(){return 2;}", "E0302"),
        (OK.replace("42", "missing"), "E0301"),
        (OK.replace("42", "2147483648"), "E0401"),
        (OK.replace("42;", "42"), "E0100"),
        ("module common; /* bad", "E0001"),
        (b"module common; // \xff", "E0001"),
        (OK.encode() + b"\0", "E0001"),
    ]:
        write(common, text)
        verify(src, code=code)

    # Calling an unconstrained slot across a module boundary is effectful.
    write(common, """module common;
        i32 harmless(){return 42;}
        pub i32 value(){auto f=harmless;return f();}""")
    write(src, SIMPLE.replace("i32 main()", "#pure i32 main()"))
    verify(src, code="E0600")

    # No path through a directory symlink or file symlink may escape.
    write(common, OK)
    write(src, SIMPLE)
    (root / "common.c100").symlink_to(common)
    verify(src, flags, "E0301")
    (root / "other").symlink_to(work / "other", target_is_directory=True)
    write(src, "module app; import other.common; i32 main(){return 0;}")
    verify(src, flags, "E0301")
    # Source errors must not overwrite an existing binary.
    previous = out.read_bytes()
    for cc in STAGES[1:]:
        run(cc, "build", src, *flags, "-o", out, status=1)
        assert out.read_bytes() == previous

    write(src, SIMPLE)
    write(common, OK + " i32 io_mode(){return 0;}")
    for cc in STAGES:
        bad = run(cc, "build", src, "--host", "bootstrap/host.c", "-o", out, status=1)
        assert b"E0700" in bad.stderr and out.read_bytes() == previous
    write(src, "module app; import std.math; i32 main(){return 0;}")
    for cc in STAGES[1:]:
        query(cc, src, (), "E0200")

    # Empty files and excessive dependency depth still have local spans.
    write(src, SIMPLE)
    write(common, "")
    verify(src, code="E0100")
    write(src, "module app;import m1;i32 main(){return 0;}")
    for i in range(1, 130):
        write(work / f"m{i}.c100", f"module m{i};" + (f"import m{i+1};" if i < 129 else ""))
    verify(src, code="E0303")
print("Seed module lookup, visibility, roots, source revisions, trap spans and cycles passed")
