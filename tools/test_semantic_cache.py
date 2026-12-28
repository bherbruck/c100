"""Check semantic body reuse against fresh compilation and current spans."""
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()


def counts(result, reused, checked):
    assert result["ok"], result
    assert (result["semantic_reused"], result["semantic_checked"]) == (reused, checked), result


@contextmanager
def session(src, source, functions, native=False):
    src.write_text(source)
    with subprocess.Popen([CC, "live", src] + (["--native"] if native else []),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        def query(line):
            print(line, file=proc.stdin, flush=True)
            reply = proc.stdout.readline()
            assert reply, line
            return json.loads(reply)

        def reload(rev, text):
            src.write_text(text)
            cold = subprocess.run([CC, "check", src, "--json"], text=True,
                                  capture_output=True, timeout=10)
            clean = json.loads(cold.stdout)
            assert cold.returncode == int(not clean["ok"]), cold
            result = query(f"reload {rev}")
            assert result["diagnostics"] == clean["diagnostics"], (result, clean)
            assert result["revision"] == rev + int(result["ok"]), result
            if not clean["ok"]:
                assert result["error"] == "rejected", result
            return result

        try:
            counts(json.loads(proc.stdout.readline()), 0, functions)
            yield query, reload
        finally:
            if proc.poll() is None:
                print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=15) == 0


BASE = """module example;
type Num=i32;
const Num bias=1;
#effects(alloc,external) Num leaf(Num x) #requires(x>=0) {return x+1;}
#pure Num caller(Num x) {
    Num n=0;
    while(n<2) { n=n+1; }
    if(x>0) { auto k=bias; return leaf(x+n+k); }
    else { Num k=cast<Num>(0); return leaf(k); }
}
i32 answer(){#prove(1<2); return caller(38);}
i32 trap(){return 17/0;}
"""


def scalar_edits(src, native):
    with session(src, BASE, 4, native) as (query, reload):
        assert query("call answer")["value"] == 42
        changed = BASE.replace("x+1", "x+10")
        counts(reload(1, changed), 3, 1)
        assert query("call answer")["value"] == 51
        shifted = "/* offset 🌊 */\n" + changed
        counts(reload(2, shifted), 4, 0)
        trap = query("call trap")
        assert trap["trap"] == "T0002", trap
        assert shifted.encode()[trap["start"]:trap["end"]] == b"17/0", trap
        assert query("call caller 0")["value"] == 10

        # A stronger inferred effect cannot hide behind an unchanged upper
        # bound, even when the pure caller was reused in the last generation.
        for text, error in [
            (shifted.replace("return x+10", "free(alloc(1));return x+10"), "E0600"),
            (shifted.replace("return 17/0", "auto p=alloc(1);return 17/0"), "E0500"),
            (shifted.replace("leaf(Num x)", "leaf(Num x, Num y)"), "E0400"),
            (shifted.replace("bias=1", "other=1"), "E0301"),
        ]:
            result = reload(3, text)
            assert error in [d["code"] for d in result["diagnostics"]], result
            assert query("call answer")["value"] == 51

        # A global edit can reuse checks without making the interface safe
        # to publish. New names must still respect lexical shadowing.
        for text in [shifted+"i32 helper(){return 2;}", shifted.replace("bias=1", "bias=2")]:
            result = reload(3, text)
            assert "restart" in result["error"] and query("call answer")["value"] == 51
        for text in [shifted+"i32 n(){return 0;}", shifted+"const i32 x=1;"]:
            assert reload(3, text)["diagnostics"][0]["code"] == "E0302"
            assert query("call answer")["value"] == 51

        # Only the changed header and its direct caller need a fresh body check.
        # A semantic contract edit also requires a restart.
        header = shifted.replace("leaf(Num x)", "leaf(/* count */ Num x)")
        counts(reload(3, header), 2, 2)
        result = reload(4, header.replace("x>=0", "x>=1"))
        assert "restart" in result["error"], result
        assert query("call caller 0")["value"] == 10
        counts(reload(4, header.replace("x+10", "x+1")), 3, 1)
        assert query("call answer")["value"] == 42


def imported(src):
    dependency = src.with_name("lib.c100")
    library = """module lib;
pub const i32 base=40;
pub #effects(alloc,external) i32 step(i32 x){return x+2;}
"""
    dependency.write_text(library)
    root = """module root;
import lib;
#pure i32 read(){return lib.step(lib.base);}
i32 answer(){return read();}
"""
    with session(src, root, 3) as (query, reload):
        for i in range(8):
            dependency.write_text(library.replace("x+2", f"x+{i+3}"))
            counts(reload(1+i, root), 2, 1)
            assert query("call answer")["value"] == 43+i
        dependency.write_text(library.replace("return x", "free(alloc(0));return x"))
        result = reload(9, root)
        assert result["diagnostics"][0]["code"] == "E0600", result
        assert query("call answer")["value"] == 50
        dependency.write_text(library.replace("base=40", "base=41"))
        assert "restart" in reload(9, root)["error"]
        dependency.write_text(library)
        counts(reload(9, root), 2, 1)
        assert query("call answer")["value"] == 42
        annotated = library.replace("step(i32", "step(/* in */ i32")
        dependency.write_text(annotated)
        counts(reload(10, root), 1, 2)
        # A prior replay must not bypass a later change in visibility,
        # parameter count or result type of a qualified callee.
        counts(reload(11, root), 3, 0)
        for invalid, code in [
            (annotated.replace("pub #", "#"), "E0301"),
            (annotated.replace("i32 x)", "i32 x,i32 y)"), "E0400"),
            (annotated.replace("i32 step", "bool step").replace("x+2", "true"), "E0400"),
        ]:
            dependency.write_text(invalid)
            result = reload(12, root)
            assert code in [d["code"] for d in result["diagnostics"]], result
            assert query("call answer")["value"] == 42
        dependency.write_text(library)
        counts(reload(12, root), 1, 2)


def fallback(src):
    # Force lowering from a fresh tree even for the reused scalar caller
    # by including a concrete closure in another declaration.
    source = """module demo;
i32 id(i32 x){return x;}
i32 compose(i32 n){auto x=id(n);return id(x+1);}
i32 owner(){auto p=alloc(2); auto y=*p; free(p); return y;}
i32 closure(){i32 x=1;auto f=fn[x](i32 n)->i32{return x+n;};return f(1);}
async i32 task(){await yield_now();return 1;}
"""
    with session(src, source, 5) as (query, reload):
        for i in range(4):
            counts(reload(i+1, source.replace("return x;", f"return x+{i};")), 1, 4)
            assert query("call compose 41")["value"] == 42+2*i
    generic = """module demo;
T id<T>(T x){return x;}
i32 answer(){return id::<i32>(42);}
i32 keep(){return answer()+1;}
i32 stable(){return 17;}
"""
    for native in (False, True):
        generic_edits(src, generic, native)


def generic_edits(src, generic, native):
    with session(src, generic, 4, native) as (query, reload):
        counts(reload(1, generic), 2, 2)
        changed = generic.replace("return x;", "return x+1;")
        counts(reload(2, changed), 2, 2)
        assert query("call keep")["value"] == 44
        bad = changed.replace("return x+1;", "return missing;")
        assert not reload(3, bad)["ok"]
        assert query("call keep")["value"] == 44
        counts(reload(3, generic), 2, 2)
        assert query("call keep")["value"] == 43
        # Recover from a rejected specialization with a freshly checked
        # call site, a new instance and unchanged scalar callers.
        bad = generic.replace("return x;", "return true;")
        assert not reload(4, bad)["ok"]
        counts(reload(4, generic.replace("(42)", "(10)")), 2, 2)
        assert query("call keep")["value"] == 11
        assert query("call answer")["value"] == 10


def enum_edits(src, native):
    dependency = src.with_name("palette.c100")
    colors = """module palette;
pub enum Color { Light, Dark };
pub type Tone = Color;
pub const Tone BASE=Color.Light;
pub #pure Tone select(Tone first) {return first;}
"""
    dependency.write_text(colors)
    source = """module root;
import palette;
enum Color { Light, Dark };
type Shade = palette.Tone;
#pure bool local(Color c) {return c==Color.Dark;}
#pure bool check_color(Shade c) {
    auto value = palette.select(c);
    Shade other=palette.BASE;
    other=Shade.Dark;
    return value==other && value!=palette.Color.Light;
}
i32 answer() {
    if(local(Color.Dark) && check_color(palette.Tone.Dark)){return 42;}
    return 0;
}
i32 bump(){return 0;}
"""
    with session(src, source, 5, native) as (query, reload):
        for i in range(8):
            current = "/* 🔴 */\n" * i + source.replace("bump(){return 0", f"bump(){{return {1+i}")
            counts(reload(1+i, current), 4, 1)
            assert query("call answer")["value"] == 42
        # Identical spelling and representation cannot hide a nominal change.
        result = reload(9, current.replace("local(Color.Dark)", "local(Shade.Dark)"))
        assert result["diagnostics"][0]["code"] == "E0400", result
        dependency.write_text(colors.replace("Light, Dark", "Light, Dim"))
        assert not reload(9, current)["ok"]
        assert query("call answer")["value"] == 42
        dependency.write_text(colors.replace("return first", "return Color.Light"))
        counts(reload(9, current), 4, 1)
        assert query("call answer")["value"] == 0
        dependency.write_text(colors.replace("select(Tone", "select(/* hue */ Tone"))
        counts(reload(10, current), 3, 2)
        assert query("call answer")["value"] == 42
        dependency.write_text(colors.replace("Light, Dark", "Light, /* order */ Dark"))
        counts(reload(11, current), 0, 5)
        assert query("call answer")["value"] == 42


def record_edits(src, native):
    dependency = src.with_name("records.c100")
    library = """module records;
pub enum State { Ready, Done };
pub struct Row { i32 n; State state; };
pub #pure Row finish(Row r) {r.state=State.Done; return r;}
"""
    dependency.write_text(library)
    source = """module root;
import records;
type Item=records.Row;
type Transform=fn(Item r)->Item #pure;
#pure Item invoke(Transform f, Item item){return f(item);}
#effects(alloc,external) Item inc(Item x){x.n=x.n+1;return x;}
#pure Item row() {
    auto r=Item{n:39,state:records.State.Ready};
    r.n=r.n+1;
    return invoke(records.finish,invoke(inc,r));
}
i32 answer(){
    Item item=row();
    if(item.state==records.State.Done){return row().n+1;}
    return 0;
}
"""
    with session(src, source, 5, native) as (query, reload):
        for i in range(4):
            current = ("/* offset */\n"*i) + source.replace("n+1;return x",f"n+{i+1};return x")
            counts(reload(1+i, current), 4 if i else 5, 1 if i else 0)
            assert query("call answer")["value"] == 42+i
        # Changing a body can invalidate a previously successful conversion
        # even with byte-identical headers. Check the error span on new text.
        counts(reload(5, current+"\n"), 5, 0)
        bad = current.replace("x.n=x.n+4", "free(alloc(3));x.n=x.n+4")
        err = reload(6, bad)
        assert err["diagnostics"][0]["code"] == "E0600", err
        assert query("call answer")["value"] == 45
        # Header changes invalidate the user of a passed function too.
        adjusted = current.replace("inc(Item x)", "inc(/* row */ Item x)")
        counts(reload(6, adjusted), 3, 2)
        assert not reload(7, adjusted.replace("inc(/* row */ Item x)", "inc(i32 x)"))["ok"]
        dependency.write_text(library.replace("i32 n;", "i32 other;"))
        assert not reload(7, adjusted)["ok"]
        assert query("call answer")["value"] == 45
        dependency.write_text(library.replace("i32 n;", "i32 /* field */ n;"))
        counts(reload(7, adjusted), 0, 5)
        assert query("call answer")["value"] == 45


def array_edits(src, native):
    source = """module values;
enum Direction { East, West };
type Pair=Direction[2];
Pair pair(){return [Direction.West,Direction.East];}
Direction first(Pair p){return p[0];}
i32 answer(){
    Pair v=pair();
    auto p=[Direction.East,first(v)];
    u8[2] a=[252,253];
    v[0]=p[0];
    if(p.len==2 && v[0]==Direction.East && p[1]==Direction.West){return cast<i32>(a[0]);}
    return 0;
}
i32 trap(){return cast<i32>([1,2][2]);}
i32 bump(){return 1;}
"""
    with session(src, source, 5, native) as (query, reload):
        for i in range(5):
            shifted = "/* shift 🌎 */\n" * i + source.replace("return 1;",f"return {i+2};")
            counts(reload(i+1, shifted), 4, 1)
            assert query("call answer")["value"] == 252
            trap = query("call trap")
            assert trap["trap"] == "T0006", trap
            assert shifted.encode()[trap["start"]:trap["end"]] == b"[1,2][2]", trap
        assert not reload(6, shifted.replace("Direction[2]", "Direction[3]"))["ok"]
        assert not reload(6, shifted.replace("Pair pair()", "i32 pair()"))["ok"]
        assert query("call answer")["value"] == 252
        counts(reload(6, shifted.replace("252","251")), 4, 1)
        assert query("call answer")["value"] == 251


def main():
    with tempfile.TemporaryDirectory(prefix="semantic-cache-") as tmp:
        src = Path(tmp) / "edit.c100"
        scalar_edits(src, False)
        scalar_edits(src, True)
        imported(src)
        fallback(src)
        enum_edits(src, False)
        enum_edits(src, True)
        record_edits(src, False)
        record_edits(src, True)
        array_edits(src, False)
        array_edits(src, True)
    print("Semantic reuse, effect propagation, fresh diagnostics, offsets and conservative fallback passed")


if __name__ == "__main__":
    main()
