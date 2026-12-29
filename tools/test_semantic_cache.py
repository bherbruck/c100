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


def shifted_contracts(src, native):
    source = """module contracts;
i32 bounded(i32 x) #requires(x>=0) #ensures(result!=2) {
    i32 count=0;
    while(count<x) #invariant(count<3) { count=count+1; }
    return count;
}
"""
    with session(src, source, 1, native) as (query, reload):
        shifted = "// shift 🚦\n" + source
        for rev, text in enumerate((shifted, source), 1):
            result = reload(rev, text)
            counts(result, 1, 0)
            assert result["syntax_reused"] == result["reused"] == 1, result
            # Reject a partial invariant without losing the cloned guard
            # list or rebasing its trap spans to the failed revision.
            bad = reload(rev+1, text.replace("count<3", "count<"))
            assert bad["diagnostics"][0]["code"] == "E0100", bad
            assert query("call bounded 1")["value"] == 1
            for number, code, clause in [
                (-1, "T0004", b"#requires(x>=0)"),
                (2, "T0005", b"#ensures(result!=2)"),
                (3, "T0008", b"#invariant(count<3)"),
            ]:
                trap = query(f"call bounded {number}")
                assert trap["trap"] == code and trap["revision"] == rev+1, trap
                assert text.encode()[trap["start"]:trap["end"]] == clause, trap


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
            counts(reload(i+1, source.replace("return x;", f"return x+{i};")), 2, 3)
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
        counts(reload(1, generic), 4, 0)
        changed = generic.replace("return x;", "return x+1;")
        counts(reload(2, changed), 3, 1)
        assert query("call keep")["value"] == 44
        bad = changed.replace("return x+1;", "return missing;")
        assert not reload(3, bad)["ok"]
        assert query("call keep")["value"] == 44
        counts(reload(3, generic), 3, 1)
        assert query("call keep")["value"] == 43
        # Recover from a rejected specialization with a freshly checked
        # call site, a reused instance body and unchanged scalar callers.
        bad = generic.replace("return x;", "return true;")
        assert not reload(4, bad)["ok"]
        counts(reload(4, generic.replace("(42)", "(10)")), 3, 1)
        assert query("call keep")["value"] == 11
        assert query("call answer")["value"] == 10


def generic_collisions(src, native):
    # Aa and BB collide in the symbol hash. Both calls use identical
    # argument types. A recursive instance must find itself in the queue.
    base="""module user;
T Aa<T>(T x) {return x+1;}
T BB<T>(T x) {return x+2;}
T down<T>(T x, i32 depth){
    if(depth==0){return x;}
    return down::<T>(x-1,depth-1);
}
i32 entry(){return Aa::<i32>(10)*10+BB::<i32>(10)+down::<i32>(5,3);}
"""
    with session(src,base,4,native) as (query,reload):
        counts(reload(1,base),4,0)
        assert query("call entry")["value"]==124
        changed=base.replace("x+2","x+3")
        counts(reload(2,changed),3,1)
        assert query("call entry")["value"]==125
        # Reversing instance order cannot redirect published slots.
        reordered=changed.replace("Aa::<i32>(10)*10+BB::<i32>(10)",
                                  "BB::<i32>(10)*10+Aa::<i32>(10)")
        assert "restart" in reload(3,reordered)["error"]
        assert query("call entry")["value"]==125
        counts(reload(3,base),3,1)
        assert query("call entry")["value"]==124


def generic_limit(src):
    # Replayed call sites and newly checked sites share the same budget.
    source=("module boundary;\n"
            +"".join(f"T id{i}<T>(T n){{return n;}}\n" for i in range(1025))
            +"".join(f"i32 f{i}(){{return id{i}::<i32>({i});}}\n" for i in range(1024))
            +"i32 entry(){return id0::<i32>(42);}\n")
    with session(src,source,2049) as (query,reload):
        counts(reload(1,source),2049,0)
        too_many=source.replace("id0::<i32>(42)","id1024::<i32>(42)")
        bad=reload(2,too_many)
        assert not bad["ok"] and "Specialization limit" in str(bad["diagnostics"]),bad
        assert query("call entry")["value"]==42
        counts(reload(2,source.replace("id0::<i32>(42)","id0::<i32>(43)")),2048,1)
        assert query("call entry")["value"]==43


def generic_instances(src, native):
    dependency=src.with_name("maths.c100")
    lib="""module maths;
pub T leaf<T>(T x) {return x+1;}
pub T relay<T>(T x){return leaf::<T>(x);}
"""
    dependency.write_text(lib)
    root="""module demo;
import maths;
#pure i32 answer(){return maths.relay::<i32>(40)+1;}
u8 tiny(u8 n){return maths.relay::<u8>(n);}
i32 other(){return 0;}
"""
    with session(src,root,7,native) as (query,reload):
        answer=query("handle answer")["handle"]
        tiny=query("handle tiny")["handle"]
        counts(reload(1,root),7,0)
        changed=root.replace("(40)","(39)")
        counts(reload(2,changed),6,1)
        assert query("call "+answer)["value"]==41
        updated=lib.replace("x+1","x+2")
        dependency.write_text(updated)
        counts(reload(3,changed),5,2)
        assert query("call "+answer)["value"]==42
        assert query("call "+tiny+" 253")["value"]==255
        assert query("call "+tiny+" 254")["trap"]=="T0001"
        moved="// moved 🚦\n"+updated
        dependency.write_text(moved)
        counts(reload(4,changed),7,0)
        trap=query("call "+tiny+" 254")
        assert trap["trap"]=="T0001" and trap["start"]==moved.encode().index(b"x+2"),trap
        for bad in (updated.replace("x+2","x+256"),updated.replace("x+2","missing"),
                    updated.replace("return x+2","auto p=alloc(x);free(p);return x"),
                    updated.replace("leaf<T>(T x)", "leaf<T>(T x,T y)"),
                    updated+"pub i32 x(){return 1;}"):
            dependency.write_text(bad)
            failed=reload(5,changed)
            assert not failed["ok"] and failed["diagnostics"],(failed,bad)
            assert query("call "+answer)["value"]==42
        dependency.write_text(moved)
        # Check the new specialization even if the previous instance in
        # the same discovery position happened to be well typed.
        for typed in ('bool','u16'):
            fresh=changed.replace('maths.relay::<i32>(39)+1',
                                  f'cast<i32>(maths.relay::<{typed}>('+
                                  ('true' if typed=='bool' else '39')+'))')
            reply=reload(5,fresh)
            assert not reply["ok"],reply
            if typed=='u16':
                assert 'restart' in reply["error"],reply
            else:
                assert reply["diagnostics"],reply
        counts(reload(5,changed),7,0)
        assert query("call "+answer)["value"]==42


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


TAGGED = """module test;
enum Error { Empty, Short };
struct Value{ i32 field; };
#pure #terminates Result<Value,Error> head(slice<i32> input) {
    if(input.len>0){return Ok(Value{field:input[0]});}
    return Err(Error.Empty);
}
#pure Result<i32,Error> read(slice<i32> input) {
    auto item=head(input)?;
    return Ok(item.field);
}
Option<i32> convert(slice<i32> source) {
    match(read(source)) {
        Ok(ok)=>{return Some(ok);}
        Err(reason)=>{return None;}
    }
}
i32 answer(i32 a){
    auto values=[a,1];
    auto region=view(values,0,2);
    match(convert(region)){
        Some(val)=>{return val+1;}
        None=>{return 0;}
    }
}
void write(slice_mut<i32> target){target[0]=41;}
i32 update(){auto arr=[0];write(view_mut(arr,0,1));return answer(arr[0]);}
i32 trap(){auto arr=[9];return view(arr,0,0)[0];}
i32 unrelated(){return 1;}
"""


WRITES = """module edit;
#effects(external) i32 read(slice_mut<i32> input){return 42;}
#pure i32 caller(slice_mut<i32> input){return read(input);}
i32 main(){auto values=[42];return caller(view_mut(values,0,1));}
"""


TREE = """module tree;
#pure #terminates i32 leaf(){return 42;}
#pure #terminates i32 left_branch(){return leaf();}
#pure #terminates i32 right_branch(){return leaf();}
#pure #terminates bool root(){return left_branch()==right_branch();}
i32 user(){auto value=leaf();#prove(value==42);return value;}
i32 spare(){return 17;}
"""


def tags_and_loans(src, native):
    # A closure forces fresh IR lowering from the replayed typed syntax.
    extra = "i32 fun(){auto f=fn()->i32{return 1;};return f();}\n"
    source = TAGGED + extra
    with session(src, source, 9, native) as (query, reload):
        for i in range(1, 7):
            text = "/* tag 🧪 */\n"*i + source.replace("return 1;}", f"return {i+1};}}")
            result = reload(i, text)
            counts(result, 7, 2)
            assert not result["reused"] and result["proof_reused"] == 1
            assert query("call update")["value"] == 42
            trap = query("call trap")
            assert trap["trap"] == "T0006"
            assert text.encode()[trap["start"]:trap["end"]] == b"view(arr,0,0)[0]"
        # Contextual constructors and pattern names participate in negative lookup.
        for name in ("Ok", "Err", "Some", "None"):
            assert reload(7, text+f"i32 {name}(){{return 3;}}")["diagnostics"][0]["code"] == "E0400"
        for name in ("val", "reason", "ok", "region"):
            assert reload(7, text+f"const i32 {name}=0;")["diagnostics"][0]["code"] == "E0302"
        for old, new, code in [
            ("target[0]=41", "target[0]=41;target[0]=missing", "E0301"),
            ("view(values,0,2);", "view(values,0,2);values[0]=0;", "E0500"),
            ("slice_mut<i32> target", "slice<i32> target", "E0400"),
            ("head(slice<i32>", "head(slice_mut<i32>", "E0400"),
            ("return Some(ok)", "return Some(false)", "E0400"),
            ("if(input.len>0)", "if(input.len>=0)", "E0700"),
        ]:
            result = reload(7, text.replace(old, new))
            assert code in [d["code"] for d in result["diagnostics"]], result
            assert query("call update")["value"] == 42
        empty = text.replace("view(values,0,2)", "view(values,0,0)")
        counts(reload(7, empty), 7, 2)
        assert query("call update")["value"] == 0
        counts(reload(8, "/*shift*/"+empty), 8, 1)
        assert query("call update")["value"] == 0
    # The published upper bound stays the same. Calls must still propagate
    # reads through an exclusive borrow, including after replay of the reader.
    with session(src, WRITES, 3, native) as (query, reload):
        counts(reload(1, WRITES), 3, 0)
        impure = WRITES.replace("return 42;", "return input[0];")
        assert reload(2, impure)["diagnostics"][0]["code"] == "E0600"
        assert query("call main")["value"] == 42
    impure = impure.replace("#pure ", "")
    with session(src, impure, 3, native) as (query, reload):
        counts(reload(1, impure), 3, 0)
        assert reload(2, impure.replace("i32 caller", "#pure i32 caller"))["diagnostics"][0]["code"] == "E0600"
        assert query("call main")["value"] == 42


def scan_directives(src, native):
    # A skipped scan is only a negative syntactic fact. Editing a body
    # into one with a directive has to clear that fact, even when a
    # previous candidate with the same signature was rejected.
    source = "module edit; i32 leaf(){return 1;} i32 read(){return leaf();}"
    with session(src, source, 2, native) as (query, reload):
        edited = source.replace("return 1;", "return 2;")
        counts(reload(1, edited), 1, 1)
        invalid = edited.replace("return leaf();", "#prove(false);return leaf();")
        assert not reload(2, invalid)["ok"]
        assert query("call read")["value"] == 2
        proof = edited.replace("return leaf();", "auto x=leaf();#prove(x==2);return x;")
        counts(reload(2, proof), 1, 1)
        assert not reload(3, proof.replace("return 2;", "return 3;"))["ok"]
        assert query("call read")["value"] == 2
        counts(reload(3, source), 0, 2)
        assert query("call read")["value"] == 1


def proof_dependencies(src, native):
    # A diamond of terminating functions and a proof using an inlined value.
    with session(src, TREE, 6, native) as (query, reload):
        text = TREE.replace("return 17;", "return 9;")
        changed = reload(1, text)
        counts(changed, 5, 1)
        assert changed["proof_reused"] == 5
        for body in ("43", "left_branch()", "leaf()"):
            failure = reload(2, text.replace("return 42;", f"return {body};"))
            assert failure["diagnostics"][0]["code"] in ("E0700", "E0701"), failure
            assert query("call user")["value"] == 42
        same = text.replace("return 42;", "return 40+2;")
        changed = reload(2, same)
        counts(changed, 5, 1)
        assert changed["proof_reused"] == 0
        assert query("call root")["value"] is True
        # Only one branch and its caller need fresh proofs on this edit.
        edited = same.replace("left_branch(){return leaf();}", "left_branch(){return 41;}")
        changed = reload(3, edited)
        counts(changed, 5, 1)
        assert changed["proof_reused"] == 3
        assert query("call root")["value"] is False
        assert reload(4, "/* offset */"+edited)["proof_reused"] == 5


def imported_proofs(src, native):
    dep = src.with_name("numbers.c100")
    library = """module numbers;
pub enum Fault { Invalid };
pub struct Number { i32 bits; };
pub #pure #terminates i32 leaf(){return 42;}
pub #pure #terminates i32 middle(){return leaf();}
pub Result<Number,Fault> number(){return Ok(Number{bits:leaf()});}
"""
    source = """module editor;
import numbers;
#pure #terminates i32 top(){return numbers.middle();}
Result<numbers.Number,numbers.Fault> another(){
    auto got=numbers.number()?;
    return Ok(got);
}
i32 answer(){match(another()){Ok(value)=>{return value.bits;}Err(fault)=>{return 0;}}}
i32 checked(){auto k=numbers.leaf();#prove(k==42);return k;}
"""
    dep.write_text(library)
    with session(src, source, 7, native) as (query, reload):
        for rev in range(1, 5):
            dep.write_text("/* changed offset */"*rev + library)
            result = reload(rev, source)
            counts(result, 7, 0)
            assert result["proof_reused"] == 4, result
            assert query("call answer")["value"] == 42
        dep.write_text(library.replace("return 42", "return 43"))
        assert reload(5, source)["diagnostics"][0]["code"] == "E0701"
        assert query("call checked")["value"] == 42
        dep.write_text(library.replace("return 42", "return 6*7"))
        result = reload(5, source)
        counts(result, 6, 1)
        assert result["proof_reused"] == 0
        assert query("call answer")["value"] == 42
        assert query("call top")["value"] == 42


def ordered_headers(src, native):
    # Reordering two declarations of the same type invalidates stable slots
    # even if their bodies match. A subsequent edit must use the old order.
    first = "async i32 first(){return 21;}"
    second = "async i32 second(){return 21;}"
    source = "module order;"+first+second+"async i32 root(){return await first()+await second();}"
    with session(src, source, 3, native) as (query, reload):
        handle = query("handle first")["handle"]
        counts(reload(1, source), 3, 0)
        for bad in [source.replace(first+second, second+first),
                    source.replace("return 21;", "await yield_now();return 21;", 1)]:
            reply=reload(2, bad)
            assert "incompatible interface" in reply["error"], reply
            assert query("start "+handle)["pending"]
            assert query("drain")["value"] == 21
        counts(reload(2, source.replace("return 21;", "return 42;", 1)), 2, 1)
        assert query("start "+handle)["pending"]
        assert query("drain")["value"] == 42


def cancel_tasks(src, native):
    source = """module cancel;
async i32 worker() {
    await yield_now();
    if (cancelled()) {return 42;}
    return 0;
}
async i32 root() {
    scope {
        auto j=spawn worker();
        request_cancel(j);
        return await j;
    }
}
"""
    with session(src, source, 2, native) as (query, reload):
        def result():
            assert query("start root")["pending"]
            return query("drain")["value"]

        counts(reload(1, "// changed offset\n"+source), 2, 0)
        assert result() == 42
        for suffix in ["i32 cancelled(){return 0;}", "void request_cancel(){}"]:
            bad = reload(2, source+suffix)
            assert bad["diagnostics"][0]["code"] == "E0400", bad
            assert result() == 42
        counts(reload(2, source.replace("request_cancel(j);", "")), 1, 1)
        assert result() == 0
        counts(reload(3, source), 1, 1)
        assert result() == 42


def local_callbacks(src, native):
    source = """module callbacks;
type Simple = fn(i32) -> i32 #pure;
type Worker = async fn(i32) -> i32 #effects(suspend);
i32 twice(i32 n){return n*2;}
i32 synchronous(){
    Simple op=twice;
    auto alias=op;
    op=alias;
    return op(21);
}
async i32 first(i32 n){await yield_now();return n+1;}
async i32 second(i32 n){await yield_now();return n*2;}
async i32 apply(Worker initial){
    Worker slot=initial;
    auto cold=slot(19);
    slot=second;
    auto alias=slot;
    i32 part=await cold;
    return await alias(part);
}
async i32 root(){
    auto selected=first;
    Worker typed=first;
    return await apply(typed);
}
"""
    # Inferred slots carry declared, never inferred, effect bounds.
    with session(src, source, 6, native) as (query, reload):
        handle=query("handle root")["handle"]

        def answer():
            assert query("start "+handle)["pending"]
            return query("drain")["value"]

        assert answer()==40
        changed=source.replace("n+1","n+2")
        counts(reload(1, changed), 5, 1)
        assert answer()==42
        moved="// shifted\n"+changed
        counts(reload(2, moved), 6, 0)
        assert answer()==42 and query("call synchronous")["value"]==42
        for bad in (moved.replace("return n*2;", "auto p=alloc(n);free(p);return n*2;", 1),
                    moved.replace("second(i32 n){await yield_now()", "second(i32 n){await sleep_ticks(1)"),
                    moved.replace("first(i32 n)", "first(i32 n,i32 k)"),
                    moved.replace("typed=first", "typed=selected"),
                    moved+"i32 alias(){return 0;}", moved+"i32 selected(){return 0;}"):
            rejected=reload(3, bad)
            assert not rejected["ok"] and rejected["diagnostics"], rejected
            assert answer()==42
        switched=moved.replace("slot=second", "slot=initial")
        counts(reload(3, switched), 5, 1)
        assert answer()==23
        counts(reload(4, source), 4, 2)
        assert answer()==40


def task_callbacks(src, native):
    source = """module jobs;
type Step = async fn(i32) -> i32 #effects(suspend);
async i32 compute(i32 n){await yield_now();return n+1;}
async i32 apply(Step cb,i32 value){
    auto cold = cb(value);
    scope { auto work = spawn cold; return await work; }
}
async i32 root(){return await apply(compute,41);}
"""
    with session(src, source, 3, native) as (query, reload):
        handle = query("handle root")["handle"]

        def answer():
            assert query("start " + handle)["pending"]
            return query("drain")

        moved = "// shift 🚦\n" + source.replace("n+1", "n+2")
        counts(reload(1, moved), 2, 1)
        assert answer()["value"] == 43
        counts(reload(2, moved), 3, 0)
        # Changing implementation effects must recheck the conversion in
        # root. Changing signature invalidates its use of the named task.
        for bad in (moved.replace("yield_now()", "sleep_ticks(2)"),
                    moved.replace("compute(i32 n)", "compute(i32 n,i32 m)"),
                    moved.replace("async i32 compute", "i32 compute").replace("await yield_now();", ""),
                    moved.replace("async fn", "fn"), moved+"i32 cb(){return 3;}",
                    moved.replace("await work", "await work+await work")):
            result = reload(3, bad)
            assert not result["ok"] and result["diagnostics"], result
            assert answer()["value"] == 43
        counts(reload(3, source), 2, 1)
        assert answer()["value"] == 42


def tasks(src, native):
    source = """module jobs;
async i32 compute(i32 n) {
    await yield_now();
    return n+1;
}
#effects(alloc,spawn,suspend)
async i32 root() {
    auto cold = compute(20);
    scope {
        auto left = spawn cold;
        auto right = spawn compute(20);
        return await left + await right;
    }
}
async i32 input() {
    await sleep_ticks(3);
    match (await read_byte()) {
        Some(x) => {return cast<i32>(x);}
        None => {return -1;}
    }
}
i32 bump(){return 0;}
"""
    with session(src, source, 4, native) as (query, reload):
        root = query("handle root")["handle"]

        def answer():
            assert query("start "+root)["pending"]
            return query("drain")

        rev = 1
        for i in range(1,7):
            changed = source.replace("n+1", f"n+{i+1}")
            counts(reload(rev, changed), 3, 1)
            rev += 1
            assert answer()["value"] == 42+2*i
            assert query("start input")["pending"]
            result = query("drain")
            assert result["value"] == -1 and result["clock"] == 3, result
        counts(reload(rev, changed), 4, 0)
        rev += 1
        # Fresh checking must still detect changed declarations, propagated
        # effects, conflicting local names and newly shadowed intrinsics.
        for bad, code in [
            (changed.replace("yield_now()", "sleep_ticks(1)"), "E0600"),
            (changed.replace("compute(i32 n)", "compute(i32 n,i32 m)"), "E0400"),
            (changed+"async i32 yield_now(){return 1;}", "E0400"),
            (changed+"async i32 sleep_ticks(u32 x){return 1;}", "E0400"),
            (changed+"async i32 read_byte(){return 1;}", "E0400"),
            (changed.replace("await right", "await left"), "E0500"),
            (changed+"i32 left(){return 3;}", "E0302"),
        ]:
            reply = reload(rev, bad)
            assert not reply["ok"] and reply["diagnostics"][0]["code"] == code, (bad,reply)
            assert answer()["value"] == 54
        bad = changed.replace("n+7", "1 / (n-20)")
        counts(reload(rev, bad), 3, 1)
        before = answer()
        assert before["trap"] == "T0002"
        prefix = "// shift 🚦\n"
        counts(reload(rev+1, prefix+bad), 4, 0)
        after = answer()
        assert after["trap"] == "T0002"
        for field in ("start", "end"):
            assert after[field] == before[field]+len(prefix.encode())
        counts(reload(rev+2, source), 3, 1)
        assert answer()["value"] == 42


def main():
    with tempfile.TemporaryDirectory(prefix="semantic-cache-") as tmp:
        src = Path(tmp) / "edit.c100"
        for native in (False, True):
            shifted_contracts(src, native)
            generic_collisions(src, native)
            generic_instances(src, native)
            tasks(src, native)
            task_callbacks(src, native)
            local_callbacks(src, native)
            cancel_tasks(src, native)
            ordered_headers(src, native)
            tags_and_loans(src, native)
            scan_directives(src, native)
            proof_dependencies(src, native)
            imported_proofs(src, native)
        generic_limit(src)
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
