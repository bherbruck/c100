"""Proof, resource and runtime checks for match and propagation."""
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve(strict=True)


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:800], p.stderr[:800])
    return p


def report(path, *options, status=0):
    data = json.loads(run(CC, "prove", path, "--json", *options, status=status).stdout)
    assert data["ok"] == (status == 0)
    return data["obligations"]


def differential(path, tmp, status=0):
    vm = run(CC, "run", path, status=status)
    out = tmp / "test"
    for level in ("0", "2"):
        run(CC, "build", path, "--opt", level, "-o", out)
        native = run(out, status=status)
        assert (vm.stdout, vm.stderr) == (native.stdout, native.stderr)
    return vm


def resource_checks(path, tmp):
    consume = "i32 consume(own i32* p,i32 n){free(p);return n;} "
    rejected = [
        "Option<i32> read(Option<i32> r){auto p=alloc(1); i32 n=r?; free(p);return Some(n);}",
        "Result<i32,u8> read(own i32* p,Result<i32,u8> r){return Ok(consume(move p,r?));}",
        "Result<i32,u8> read(Result<i32,u8> r){return Ok(consume(alloc(1),r?));}",
        "Option<i32> read(Option<i32> r){auto p=alloc(1); "
        "match(r){None=>{free(p);} Some(n)=>{}} return r;}",
        "Option<i32> read(Option<i32> r){i32 x=0; auto p=&x; x=1; "
        "match(r){None=>{return Some(*p);} Some(n)=>{return r;}}}",
        "Option<i32> read(Option<i32> r){auto p=alloc(1); "
        "match(r){None=>{return None;} Some(n)=>{free(p);return r;}}}",
    ]
    for body in rejected:
        path.write_text("module flow; " + consume + body)
        p = run(CC, "check", path, status=1)
        assert "E0500" in p.stderr, (body, p.stderr)
        if "?" in body:
            assert "Live owner at function exit" in p.stderr
    path.write_text("module flow; " + consume + """
        Option<i32> read(Option<i32> r) {
            i32 n=r?;
            auto p=alloc(1);
            return Some(consume(move p,n));
        }
        i32 test(Option<i32> r) {
            auto p=alloc(2);
            match(read(r)) {
                Some(n) => {free(p); return n;}
                None => {free(p); return 0;}
            }
        }
        i32 main(){return test(None)+test(Some(42));}
    """)
    differential(path, tmp, 42)


def guards(path, tmp):
    # A failure return is normal. Both paths use the original parameter
    # values, and both release the nested arenas after the guarded contract.
    program = """module flow;
        Result<i32,u8> read(bool gate, Result<i32,u8> r) #ensures(gate) {
            gate=true;
            arena outer {
                auto x=alloc(outer,1);
                arena inner {
                    auto y=alloc(inner,2);
                    i32 n=r?;
                    return Ok(n);
                }
            }
        }
        i32 main(){auto v=read(false,Err(7));return 0;}
    """
    path.write_text(program)
    for flags, status, enforcement in [((), 0, "guarded"), (("--strict",), 1, "blocked")]:
        checks = [o for o in report(path, *flags, status=status) if o["kind"] == "ensures"]
        assert len(checks) == 2 and all(o["enforcement"] == enforcement for o in checks)
        start = program.index("r?")
        assert sorted(o["path"][0] for o in checks) == [[start, start+2, b] for b in (False, True)]
    ir = run(CC, "ir", path).stdout
    ops = re.findall(r"^\s+\d+\s+(\w+)", ir, re.M)
    assert " ".join(ops).count("guard release release ret") == 2, ops
    assert differential(path, tmp, 101).stderr.startswith("T0005")
    path.write_text(program.replace("gate=true", "gate=false").replace("read(false", "read(true"))
    differential(path, tmp)
    # Traps in a payload remain traps, even when the call is followed by '?'.
    path.write_text("""module flow;
        Option<i32> bad(){return Some(1/0);}
        Option<i32> read(){return Some(bad()?);}
        i32 main(){auto x=read();return 0;}""")
    assert any(o["status"] == "refuted" for o in report(path, "--strict", status=1))
    assert differential(path, tmp, 101).stderr.startswith("T0002")


def proof_checks(path):
    for body in [
        "i32 f(Result<i32,i32> r){match(r){Err(e)=>{#prove(false);return e;}Ok(x)=>{return x;}}}",
        "i32 f(Option<i32> r){match(r){Some(n)=>{#prove(false);return n;}None=>{return 0;}}}",
        # Assignment changes the tag identity even after successful propagation.
        "Option<i32> f(Option<i32> r){i32 x=r?;r=None;match(r){"
        "Some(n)=>{return Some(n);}None=>{#prove(false);return None;}}}",
        # A single-return callee with '?' must use its own proof context.
        "Option<i32> read(Option<i32> r){return Some(r?);} "
        "i32 main(){auto x=read(None);#prove(false);return 0;}",
        "#terminates Option<i32> f(){return Some(1/0);}",
        "#terminates Option<i32> f() #ensures(false) {i32 x=None?;return Some(x);}",
    ]:
        path.write_text("module flow; " + body)
        assert "E0701" in run(CC, "check", path, status=1).stderr, body
    path.write_text("""module flow;
        #terminates i32 payload(){
            Result<i32,bool> r=Ok(41);
            match(r) {
                Ok(x)=>{#prove(x==41);return x+1;}
                Err(e)=>{#prove(false);return 0;}
            }
        }
        #terminates Option<i32> copy(Option<i32> r, bool g) #requires(g) #ensures(g) {
            g=false;
            i32 a=r?;
            match(r) {
                Some(b)=>{#prove(a==b);return Some(a);}
                None=>{#prove(false);return None;}
            }
        }
        Option<bool> short_circuit(bool b) #ensures(!b) {
            bool result_value=b && None?;
            return Some(result_value);
        }
    """)
    checks = report(path)
    assert sum(o["kind"] == "termination" and o["status"] == "proved" for o in checks) == 2
    assert sum(o["function"] == "copy" and o["kind"] == "ensures" for o in checks) == 2
    short = [o for o in checks if o["function"] == "short_circuit"]
    assert sorted(o["status"] for o in short) == ["proved", "refuted"], short
    path.write_text("""module flow;
        T add<T>(T n) {return n+1;}
        i32 main(){auto x=add::<u8>(255);return add::<i32>(0);}
    """)
    additions = [o for o in report(path, "--strict", status=1)
                 if o["function"] == "add" and o["kind"] == "overflow"]
    assert len(additions) == 2
    origins = [o["firstUse"] for o in additions]
    assert {path.read_text()[u["start"]:u["end"]] for u in origins} == {
        "add::<u8>(255)", "add::<i32>(0)"}
    path.write_text("""module flow;
        type Op=fn_ref(i32)->i32 #effects();
        i32 apply(Op f) { i32 x=0; auto v=f(0); #prove(x==0); return v; }
    """)
    checks = report(path, "--strict", status=1)
    assert [(o["kind"], o["status"]) for o in checks] == [
        ("indirect call", "unknown"), ("prove", "proved")]


def messages(tmp):
    parser = ROOT / "std/text.c100"
    checks = report(parser, "--strict")
    assert {"index bounds", "overflow", "cast", "termination"} <= {o["kind"] for o in checks}
    assert all(o["status"] == "proved" for o in checks)
    index = json.loads(run(CC, "index", parser).stdout)
    fn = next(a for a in index["api"] if a["id"] == "std.text.parse_message")
    assert fn["effects"] == [] and fn["allocation"] == "none" and fn["modes"] == ["shared"]
    assert not re.search(r"^\s+\d+\s+(alloc|call|free|mark|release)\s", run(CC, "ir", parser).stdout, re.M)
    differential(ROOT / "examples/message.c100", tmp)


with tempfile.TemporaryDirectory() as directory:
    folder = Path(directory)
    path = folder / "flow.c100"
    resource_checks(path, folder)
    guards(path, folder)
    proof_checks(path)
    messages(folder)
print("Propagation, ownership, proof branches, borrowed callback effects and byte messages passed")
