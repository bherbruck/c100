"""Proof, resource and runtime checks for match and propagation."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("compiler", type=Path, nargs="?", default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
options = parser.parse_args()
CC = options.compiler.resolve(strict=True)


def run(*args, status=0):
    p = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert p.returncode == status, (args, p.returncode, p.stdout[:800], p.stderr[:800])
    return p


def report(path, *options, status=0):
    data = json.loads(run(CC, "prove", path, "--json", *options, status=status).stdout)
    assert data["ok"] == (status == 0)
    return data["obligations"]


def differential(path, tmp, status=0):
    # Standalone interpret reports an integer on stdout. Request the same
    # ABI from both optimized and unoptimized executables, including traps.
    code = status if not options.standalone or status == 101 else 0
    vm = run(CC, "interpret" if options.standalone else "run", path, status=code)
    if options.standalone:
        assert vm.stdout == ("" if code == 101 else f"{status}\n"), vm
    out = tmp / "test"
    for level in ("0", "2"):
        flags = ["--print-result"] if options.standalone else []
        run(CC, "build", path, "--opt", level, *flags, "-o", out)
        native = run(out, status=code)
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
            if options.standalone:
                start = path.read_text().index("r?")
                assert p.stderr == f"E0500 at [{start},{start+2})\n", p.stderr
            else:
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
    if options.standalone:
        # Scoped locals live in distinct cells in the invocation's frame.
        # Both the propagation and normal return use one guarded epilogue.
        body = ir.split("\nfn ")[0]
        function = body.split()[1]
        assert len(set(re.findall(r" scoped (\d+) ", body))) == 2, body
        assert " alloc " not in body and " free " not in body
        assert f" try {function} " in body and " post " in body
        assert " ".join(ops).count("post load guard ret") == 1 and f" ret {function} " in body
    else:
        assert " ".join(ops).count("guard release release ret") == 2, ops
    assert differential(path, tmp, 101).stderr.startswith("T0005")
    path.write_text(program.replace("Err(7)", "Ok(7)"))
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


def returned_tags(path):
    # The failure edge exits only the callee. Its caller receives the
    # original alternative and still executes every reachable assertion.
    for ty, ok, fail, pattern in [("Option<i32>", "Some", "None", "None"),
                                  ("Result<i32,bool>", "Ok", "Err(false)", "Err(e)")]:
        helper = f"module flow; {ty} read({ty} r){{return {ok}(r?);}} "
        for arg in (fail, f"{ok}(2)"):
            for reject_success in (False, True):
                yes, no = ("#prove(false);", "") if reject_success else ("", "#prove(false);")
                body = (f"i32 main(){{auto x=read({arg}); match(x){{"
                        f"{pattern}=>{{{no}}}{ok}(i)=>{{{yes}}}}} return 0;}}")
                path.write_text(helper + body)
                if reject_success == (arg != fail):
                    assert "E0701" in run(CC, "check", path, status=1).stderr
                else:
                    assert not report(path, "--strict")
        # The actual constructor can still trap during evaluation.
        body = f"i32 main(){{auto x=read({ok}(1/0));return 0;}}"
        path.write_text(helper + body)
        assert any(o["status"] == "refuted" for o in report(path, "--strict", status=1))
        # Changing the returned tag invalidates the identity immediately.
        body = (f"i32 main(){{auto x=read({fail});match(x){{"
                f"{ok}(i)=>{{#prove(false);}}{pattern}=>{{}}}}return 0;}}")
        path.write_text(helper.replace("r?", "1") + body)
        run(CC, "check", path, status=1)
        # Knowing the returned tag cannot prove a helper terminates.
        path.write_text(helper + "#terminates " + body)
        assert "E0700" in run(CC, "check", path, status=1).stderr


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
        if options.standalone:
            errors = json.loads(run(CC, "check", path, "--json", status=1).stdout)["diagnostics"]
            codes = [d["code"] for d in errors]
            assert codes == (["E0700", "E0701"] if body.startswith("#terminates") else ["E0701"]), errors
            if body.startswith("#terminates"):
                span = path.read_text()[errors[1]["start"]:errors[1]["end"]]
                assert span == ("1/0" if "1/0" in body else "#ensures(false)"), errors
        else:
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


def literal_paths(path, tmp):
    # A syntactically present trap is harmless only on a dead path.
    # Check nested arms, normal joins and fallthrough after a return.
    source = """module flow;
        #terminates bool a(){return false && (1/0==0);}
        #terminates bool b(){return true || (1%0==0);}
        #terminates i32 c(bool p){if(false){if(p){return 1/0;}} return 40;}
        #terminates i32 d(){if(true){return 2;}else{return 1/0;}}
        #terminates i32 e(){if(true){return 0;}return 1/0;}
        i32 main(){if(a()){return 1;}if(!b()){return 2;}return c(true)+d()+e();}
    """
    path.write_text(source)
    obligations = report(path)
    proved = {o["function"] for o in obligations if o["kind"] == "termination" and o["status"] == "proved"}
    assert proved == {"a", "b", "c", "d", "e"}, obligations
    assert not any(o["kind"] == "nonzero divisor" for o in obligations), obligations
    differential(path, tmp, 42)
    for old, new in [("false &&", "true &&"), ("true ||", "false ||"),
                     ("if(false)", "if(true)"), ("if(true){return 2", "if(false){return 2"),
                     ("if(true){return 0", "if(false){return 0")]:
        edited = source.replace(old, new)
        path.write_text(edited)
        errors = json.loads(run(CC, "check", path, "--json", status=1).stdout)["diagnostics"]
        assert errors[0]["code"] == "E0700", (new, errors)
        assert errors[0]["start"] <= source.index(old) < errors[0]["end"], (new, errors)
    for body, code in [
        ("#terminates void f(){if(false){f();}}", "E0700"),
        ("#terminates i32 f(bool p){if(p){return 1/0;}return 1;}", "E0700"),
        ("#terminates bool f(bool p){return p || (1/0==0);}", "E0700"),
        ("#terminates i32 f(){if(false){return true;}return 1;}", "E0400"),
        ("#terminates void f() #requires(false) {}", "E0700"),
    ]:
        path.write_text("module flow; " + body)
        errors = json.loads(run(CC, "check", path, "--json", status=1).stdout)["diagnostics"]
        assert errors[0]["code"] == code, (body, errors)


def messages(tmp):
    parser = (CC.parent.parent if options.standalone else ROOT) / "std/text.c100"
    checks = report(parser, "--strict")
    assert {"index bounds", "overflow", "cast", "termination"} <= {o["kind"] for o in checks}
    assert all(o["status"] == "proved" for o in checks)
    if options.standalone:
        pin = tmp / "text.lock"
        run(CC, "lock", parser, "-o", pin)
        assert report(parser, "--strict", "--locked", pin) == checks
        expired = report(parser, "--timeout", "0", status=1)
        assert any(o["status"] == "unknown" for o in expired)
        pin.write_bytes(b"stale")
        stale = json.loads(run(CC, "prove", parser, "--json", "--locked", pin, status=1).stdout)
        assert not stale["ok"] and stale["diagnostics"][0]["code"] == "E0304", stale
        shadow = tmp / "text.c100"
        shadow.write_bytes(parser.read_bytes())
        local = json.loads(run(CC, "prove", shadow, "--json", status=1).stdout)
        assert not local["ok"] and local["diagnostics"][0]["code"] == "E0302", local
    flags = ["--bindings"] if options.standalone else []
    index = json.loads(run(CC, "index", parser, *flags).stdout)
    fn = next(a for a in index["api"] if a["id"] == "std.text.parse_message")
    assert fn["effects"] == [] and fn["allocation"] == "none" and fn["modes"] == ["shared"]
    assert not re.search(r"^\s+\d+\s+(alloc|call|free|mark|release|scoped)\s", run(CC, "ir", parser).stdout, re.M)
    differential(ROOT / "examples/message.c100", tmp)


with tempfile.TemporaryDirectory() as directory:
    folder = Path(directory)
    path = folder / "flow.c100"
    resource_checks(path, folder)
    returned_tags(path)
    guards(path, folder)
    proof_checks(path)
    literal_paths(path, folder)
    messages(folder)
print("Propagation, ownership, proof branches, borrowed callback effects and byte messages passed")
