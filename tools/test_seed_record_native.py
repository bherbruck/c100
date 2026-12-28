"""Checked record layout and by-value semantics in the seed LLVM backend."""
import json
from pathlib import Path
import subprocess
import tempfile

from test_seed_array_native import small_stack
from test_seed_native import BUILD, SEEDS, oracle, run, tool_env


COPY = """module records;
struct Outer { Marker tag; Pair left; Marker gap; Pair right; bool flag; i32 tail; };
struct Marker {};
struct Pair { i16 first; i32 last; };
Marker pass(Marker tag) { return tag; }
Pair bump(Pair x, Pair y) {
    x.last = x.last + 1;
    #check(y.last == 41);
    return x;
}
Outer update(Outer box) {
    auto copy = box.left;
    copy.last = 1;
    box.right = bump(box.left,box.left);
    #check(box.left.last == 41 && copy.last == 1);
    box.left.first = -1;
    return box;
}
Pair take(Outer box) { return box.right; }
i32 main() {
    Pair seed = Pair{first:3,last:41};
    Outer one = Outer{tag:Marker{},left:seed,gap:pass(Marker{}),right:seed,flag:true,tail:7};
    auto two = update(one);
    #check(two.right.first == 3 && one.left.first == 3 && two.left.first == -1);
    #check(two.flag && two.tail == 7 && one.right.last == 41);
    auto three = two;
    three.left = three.right;
    three.right.last = 9;
    three.left = three.left;
    three.gap = three.tag;
    #check(three.left.last == 42 && two.right.last == 42);
    one = three;
    one.right.first = 5;
    #check(three.right.first == 3 && take(update(Outer{tag:Marker{},left:seed,
        gap:Marker{},right:seed,flag:false,tail:8})).last == 42);
    return take(two).last;
}
"""

LOOPS = """module loops;
struct State { bool skip; i32 count; };
State next(State current) {
    current.count = current.count + 1;
    current.skip = !current.skip;
    return current;
}
i32 main() {
    State state = State{skip:false,count:0};
    while(state.count < 50001) {
        State before = state;
        state = next(state);
        #check(state.count == before.count + 1);
        if(state.skip){continue;}
        if(state.count == 50000){break;}
    }
    return state.count;
}
"""

GUARDS = """module order;
struct Pair { i32 first; i32 last; };
Pair make(i32 x) #requires(x > 0) { return Pair{first:x,last:x}; }
i32 main() {
    // λ counts as two bytes in the source span.
    BODY
}
"""


def widths():
    names = ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize")
    fields, values, checks = [], [], []
    for name in names:
        width = 64 if name.endswith("size") else int(name[1:])
        low = -(1 << (width - 1)) if name.startswith("i") else 0
        high = low + (1 << width) - 1
        key = "v" + name
        fields.append(f"{name} {key};")
        values.append(f"{key}:{low}")
        checks.append(f"b.{key}={high}; #check(a.{key}=={low} && b.{key}=={high});")
    return ("module widths; struct Row{" + "".join(fields) + "}; i32 main(){"
            "const Row a=Row{" + ",".join(values) + "}; auto b=a;" + "".join(checks) + "return 42;}")


def wide(extra=""):
    fields = "".join(f"u8 x{i};" for i in range(64))
    values = ",".join(f"x{i}:{i}" for i in range(64))
    return f"""module wide;
struct Row {{ {fields} }};
struct Four {{ Row a; Row b; Row c; Row d; }};
i32 main(){{
    Row r=Row{{{values}}};
    Four block=Four{{a:r,b:r,c:r,d:r}};
    auto copy=block;
    copy.d.x63=42;
    {extra}
    #check(block.d.x63==63 && copy.c.x63==63 && copy.a.x0==0);
    return cast<i32>(copy.d.x63);
}}
"""


def deep(n):
    decl, init, field = "", "42", "value"
    for i in range(n):
        ty = "i32" if not i else f"V{i-1}"
        decl += f"struct V{i}{{{ty} item;}};"
        init = f"V{i}{{item:{init}}}"
        field += ".item"
    return f"module deep;{decl}i32 main(){{auto value={init};return {field};}}"


def fixtures():
    yield "copy", COPY, 42
    yield "widths", widths(), 42
    yield "wide", wide(), 42
    yield "deep", deep(32), 42
    yield "loops", LOOPS, 50000
    for i, (body, code, span) in enumerate([
        ("return Pair{first:1/0,last:2147483647+1}.last;", "T0002", "1/0"),
        ("return Pair{first:42,last:2147483647+1}.first;", "T0001", "2147483647+1"),
        ("return make(0).last;", "T0004", "#requires(x > 0)"),
        ("auto p=make(1);p.first=1/0;return p.last;", "T0002", "1/0"),
    ]):
        yield f"guard{i}", GUARDS.replace("BODY", body), (code, span)


def compare(folder, env):
    out = folder / "program"
    for i, (name, text, expected) in enumerate(fixtures()):
        src = folder / (name + ".c100")
        src.write_text(text)
        status, streams = oracle(src, text, expected)
        modules = {run(cc, "emit-llvm", src, "--print-result", env=env) for cc in SEEDS}
        assert len(modules) == 1, name
        ir, errors = modules.pop()
        assert not errors and b"#include" not in ir and b"_start" in ir, name
        for level in ("0", "2"):
            cc = SEEDS[(i + int(level)) % len(SEEDS)]
            args = (cc, "build", src, "--opt", level, "--print-result", "-o", out)
            run(*args)
            assert run(out, status=status) == streams, (cc, level, name, "legacy")
            out.unlink()
            run(*args, "--native", env=env)
            result = subprocess.run([out], capture_output=True, timeout=30, env=env,
                                    preexec_fn=small_stack if name == "loops" else None)
            assert (result.returncode, result.stdout, result.stderr) == (status, *streams), (
                cc, level, name, result, streams)
            out.unlink()


def reject(folder, env):
    src, out = folder / "bad.c100", folder / "installed"
    out.write_bytes(b"saved")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for code, text in [
        ("E0700", "module unused;struct Unused{f32 x;};i32 main(){return 0;}"),
        ("E0700", "module unused;struct Unused{i32[2] pair;};i32 main(){return 0;}"),
        ("E0700", "module unused;type Op=fn(i32)->i32;struct Unused{Op x;};i32 main(){return 0;}"),
        ("E0200", wide("auto another=block;")),
        ("E0200", wide().replace("Row d;", "Row d;bool tail;")),
        ("E0200", deep(33)),
        ("E0400", COPY.replace("copy.last = 1", "copy.last = false")),
        ("E0400", COPY.replace("auto copy", "const auto copy")),
        ("E0301", COPY.replace("copy.last = 1", "copy.absent = 1")),
    ]:
        src.write_text(text)
        for cc in SEEDS:
            run(cc, "check", src, env=blocked, status=int(code != "E0700"))
            for args in [("emit-llvm", src), ("build", src, "--native", "-o", out)]:
                raw, errors = run(cc, *args, "--json", status=1, env=blocked)
                report = json.loads(raw)
                assert not errors and not report["ok"] and report["diagnostics"][0]["code"] == code, (
                    cc, text[:150], report)
                assert out.read_bytes() == b"saved"


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="record values ") as tmp:
        compare(Path(tmp), env)
        reject(Path(tmp), env)
    print("Seed LLVM record copies, nested fields, bounded layouts, traps and unsupported fields passed")


if __name__ == "__main__":
    main()
