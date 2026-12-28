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

FIELDS = """module fields;
enum Color { White, Black };
struct Sheet { bool valid; Row[2] rows; u64 tail; };
struct Row { Color[2] ink; i32[3] x; bool[2] flags; i8 id; };
Row replace(Row a, Row b) {
    a.x[2]=a.x[2]+1;
    #check(b.x[2]==41);
    return a;
}
i32[3] edit(i32[3] col) {
    col[1]=col[1]+1;
    return col;
}
Row[2] pair(Row r) { return [r,r]; }
Sheet make(Row r) { return Sheet{valid:true,rows:pair(r),tail:18446744073709551615}; }
i32 main() {
    Row r=Row{ink:[Color.White,Color.Black],x:[20,40,41],flags:[true,false],id:-1};
    Sheet a=make(r);
    auto matrix=a.rows;
    matrix[0].x[1]=0;
    #check(a.rows[0].x[1]==40 && matrix[1].x[1]==40);
    auto cp=a.rows[1];
    cp.x[1]=3;
    auto data=a.rows[0].x;
    data[0]=11;
    #check(a.rows[0].x[0]==20 && a.rows[1].x[1]==40);
    a.rows[1]=replace(a.rows[0],a.rows[0]);
    a.rows[1].x=edit(a.rows[0].x);
    #check(a.rows[1].x[1]==41 && a.rows[0].x[1]==40 && a.rows[0].x[2]==41);
    auto v=view_mut(a.rows[1].x,1,3);
    v[1]=v[0]+1;
    #check(view(a.rows[1].x,2,3)[0]==42);
    #check(view(a.rows[0].x,3,3).len==0);
    a.rows[1].flags=[false,true];
    a.rows[1].ink[1]=Color.White;
    #check(a.valid && a.tail==18446744073709551615 && a.rows[1].id==-1);
    #check(a.rows[1].ink[1]==Color.White && a.rows[0].ink[1]==Color.Black);
    #check(a.rows[1].flags[1] && !a.rows[0].flags[1] && a.rows[0].flags[0]);
    #check(make(r).rows[1].x.len==3 && pair(r)[0].x[2]==41);
    return a.rows[1].x[2];
}
"""

FIELD_GUARDS = """module trap;
struct Box { i32[2] cells; };
struct Rows { Box[2] table; };
Rows sample(bool pass) #requires(pass) {
    Box b=Box{cells:[0,1]};
    return Rows{table:[b,b]};
}
usize i(){ return 2; }
usize boom(){ return 1/0; }
i32 main(){
    Rows r=sample(true);
    BODY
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


def packet():
    data = ",".join(map(str, range(255)))
    return f"""module packet;
struct Packet {{ u8[255] data; i8 tail; }};
i32 main() {{
    Packet block=Packet{{data:[{data}],tail:-1}};
    #check(block.data[254]==254 && block.tail==-1);
    block.data[254]=42;
    #check(block.tail==-1);
    return cast<i32>(block.data[254]);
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
    yield "fields", FIELDS, 42
    for i, (body, code, span) in enumerate([
        ("r.table[i()].cells[boom()]=1/0;return 0;", "T0006", "r.table[i()]"),
        ("r.table[1].cells[i()]=1/0;return 0;", "T0006", "r.table[1].cells[i()]"),
        ("return view(r.table[i()].cells,boom(),1)[0];", "T0006", "r.table[i()]"),
        ("return view(r.table[0].cells,0,3)[0];", "T0006", "view(r.table[0].cells,0,3)"),
        ("return cast<i32>(sample(false).table[0].cells.len);", "T0004", "#requires(pass)"),
    ]):
        yield f"field_guard{i}", FIELD_GUARDS.replace("BODY", body), (code, span)
    yield "widths", widths(), 42
    yield "wide", wide(), 42
    yield "packet", packet(), 42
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
        ("E0700", "module unused;type Op=fn(i32)->i32;struct Unused{Op[2] ops;};i32 main(){return 0;}"),
        ("E0200", "module big;struct TooBig{u8[256] data;bool b;};i32 main(){return 0;}"),
        ("E0400", FIELDS.replace("x:[20,40,41]", "x:[20,40]")),
        ("E0400", FIELDS.replace("Sheet a=make(r)", "const Sheet a=make(r)")),
        ("E0500", FIELDS.replace("v[1]=v[0]+1;", "a.tail=0;v[1]=v[0]+1;")),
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
    print("Seed LLVM record copies, nested array fields, bounded layouts, traps and unsupported fields passed")


if __name__ == "__main__":
    main()
