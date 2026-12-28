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


def main():
    with tempfile.TemporaryDirectory(prefix="semantic-cache-") as tmp:
        src = Path(tmp) / "edit.c100"
        scalar_edits(src, False)
        scalar_edits(src, True)
        imported(src)
        fallback(src)
    print("Semantic reuse, effect propagation, fresh diagnostics, offsets and conservative fallback passed")


if __name__ == "__main__":
    main()
