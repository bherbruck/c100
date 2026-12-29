"""Exercise installed live revisions on a tool-free PATH."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import tempfile


def live_commands(folder, edits=80):
    cli = folder / "bin/c100"
    base = """module hot;
const i32 cap=42;
i32 tick(i32 n){return n+1;}
i32 read(){return tick(cap);}
bool on(bool v){return !v;}
u64 wide(u64 n){return n;}
i32 main(){return read();}
"""
    with tempfile.TemporaryDirectory(dir=folder) as work:
        file = Path(work)/"hot $ input.c100"
        file.write_text(base)
        env = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
        with subprocess.Popen([cli, "live", file], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=env) as proc:
            def request(line):
                if line is not None:
                    proc.stdin.write(line.encode()+b"\n")
                    proc.stdin.flush()
                data = proc.stdout.readline()
                assert data, (line,proc.poll())
                return json.loads(data)

            try:
                before = request(None)
                assert before["ok"] and before["revision"] == 1
                handle = request("handle tick")["handle"]
                assert request("step "+handle)["value"] == 1
                assert request("call on true")["value"] is False
                assert request("call wide 18446744073709551615")["value"] == 2**64-1
                assert request("call tick 2147483647")["trap"] == "T0001"
                for bad in ("call tick -", "call wide -1", "call missing", "step on", "step tick 1",
                            "reload 2", "call @0", "call @9999", "call tick 1 2", "call tick\x001",
                            "reload 2147483648", "x"*40000, "quit now"):
                    response = request(bad)
                    assert not response["ok"] and response["revision"] == 1, (bad[:60], response)
                for invalid in ("module hot; i32 unfinished(",
                                base.replace("n+1", "true"),
                                base.replace("return n+1;", "#prove(false);return n+1;"),
                                base.replace("n+1", "n+2").replace("cap=42","cap=41"),
                                base.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"),
                                base.replace("module hot", "module other"),
                                base.replace("tick(i32 n){return n+1", "tick(i32 k){return k+1"),
                                base+"i32 other(){return 0;}"):
                    file.write_text(invalid)
                    response = request("reload 1")
                    assert not response["ok"] and response["revision"] == 1, (invalid,response)
                    assert request("call read")["value"] == 43
                file.unlink()
                assert not request("reload 1")["ok"]
                file.symlink_to(cli)
                assert not request("reload 1")["ok"]
                file.unlink()
                file.write_text(base.replace("n+1","1/(n-1)"))
                assert request("reload 1")["ok"]
                assert request("step tick")["trap"] == "T0002"
                assert not request("reload 1")["ok"]
                replace = file.with_suffix(".tmp")
                for i in range(edits):
                    replace.write_text(base.replace("n+1",f"n+{i}"))
                    os.replace(replace,file)
                    response = request(f"reload {i+2}")
                    assert response["ok"] and response["revision"] == i+3, response
                    assert request("call "+handle+" 2")["value"] == 2+i
                    assert request("call main")["value"] == 42+i
                assert request("step tick")["value"] == edits
                assert request("status")["revision"] == edits+2
                same = request(f"reload {edits+2}")
                assert same["semantic_reused"] == same["reused"] == 5 and not same["semantic_checked"]
                assert request("status") == same
                assert request("step tick")["value"] == 2*edits-1
                # All declaration offsets now land in the upper half of
                # the live snapshot. Exercise both fresh and prior reads.
                large = base.replace("n+1","n+7").rjust(4194304)
                file.write_text(large)
                assert request(f"reload {edits+3}")["ok"]
                assert request("call "+handle+" 2")["value"] == 9
                file.write_text(large+" ")
                rejected = request(f"reload {edits+4}")
                assert not rejected["ok"] and rejected["revision"] == edits+4, rejected
                assert request("call "+handle+" 2")["value"] == 9
                file.write_text(base)
                assert request(f"reload {edits+4}")["ok"]
                assert request("call "+handle+" 2")["value"] == 3
                assert len(os.listdir(f"/proc/{proc.pid}/fd")) == 3
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        file.write_text("module bad;i32 main(){return false;}")
        bad = subprocess.run([cli,"live",file], capture_output=True, env=env, timeout=10)
        assert bad.returncode == 1 and json.loads(bad.stdout)["diagnostics"]
    print(f"Standalone live session passed {edits} replacements, rollback, handles, traps and recovery")
    live_async(folder)
    live_captures(folder)
    live_maps(folder)
    live_generics(folder)
    live_async_generics(folder)
    live_generic_trivia(folder)
    live_source_words(folder)
    live_token_edits(folder)
    live_range_copy(folder)
    column_relocation(folder)
    declaration_blocks(folder)
    planned_prefixes(folder)
    live_classifier_edits(folder)
    live_wide_arrays(folder)
    live_scope_loans(folder)


CAPTURE_ROWS = """module rows;
async i32 answer(){
    auto a=[[1,2,3],[4,5,42]];
    auto f=fn[a]()->i32{return a[1][2];};
    a[1][2]=9;
    await yield_now();
    return f();
}
"""


def live_maps(folder):
    """Serial live VM batches stage all outputs and pin the checked worker."""
    from test_seed_parallel_native import cases
    from test_seed_parallel_map import TRY_WORDS, TRY_WORKER

    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root / "main.c100"
        (root / "worker.c100").write_text(TRY_WORKER)
        for name, text, expected in [*cases(), ("project", TRY_WORDS, 0)]:
            src.write_text(text)
            args = ["--project", root] if name == "project" else [src]
            commands = "call main\nreload 1\ncall main\nquit\n"
            proc = subprocess.run([cli, "live", *args], input=commands, text=True,
                                  capture_output=True, timeout=20, env={"PATH": ""})
            assert proc.returncode == 0 and not proc.stderr, (name, proc)
            opened, first, reload, second = map(json.loads, proc.stdout.splitlines())
            assert opened["revision"] == 1 and reload["revision"] == 2
            for rev, row in enumerate((first, second), 1):
                assert row["revision"] == rev, (name, row)
                if isinstance(expected, str):
                    assert not row["ok"] and row["trap"] == expected, (name, row)
                    assert 0 <= row["start"] < row["end"] <= len(text.encode())
                else:
                    assert row["ok"] and row["value"] == expected, (name, row)

        source = """module live_maps;
#pure #terminates i32 inc(i32 x) #requires(x < 90){return x+1;}
i32 map(i32 x){
    auto input=alloc([1,x,3]);
    auto output=alloc([0,0,0]);
    parallel_map(view(*input,0,3),view_mut(*output,0,3),inc,3);
    i32 y=(*output)[1];
    free(input);
    free(output);
    return y;
}
async i32 task(){
    await yield_now();
    return map(41);
}
"""
        src.write_text(source)
        with subprocess.Popen([cli, "live", src], text=True, env={"PATH": ""},
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            def query(line=None, ok=True):
                if line:
                    print(line, file=proc.stdin, flush=True)
                result = json.loads(proc.stdout.readline())
                assert result["ok"] == ok, (line, result)
                return result

            try:
                assert query()["revision"] == 1
                assert query("start task")["generation"] == 1
                assert query("poll")["pending"]
                trap = query("call map 90", False)
                assert trap["trap"] == "T0004" and trap["pending"]
                assert source[trap["start"]:trap["end"]] == "#requires(x < 90)"
                edited = source.replace("return x+1", "return x+2")
                src.write_text(edited)
                assert query("reload 1", False)["error"] == "busy"
                assert query("drain")["value"] == 42
                assert query("reload 1")["revision"] == 2
                assert query("call map 41")["value"] == 43
                for bad, code in (("return x+2147483647", "E0700"), ("return false", "E0400")):
                    src.write_text(source.replace("return x+1", bad))
                    report = query("reload 2", False)
                    assert report["revision"] == 2 and report["diagnostics"][0]["code"] == code, report
                    assert query("call map 41")["value"] == 43
                out, err = proc.communicate("quit\n", timeout=10)
                assert proc.returncode == 0 and not out and not err
            finally:
                if proc.poll() is None:
                    proc.kill()
    print("Live batches passed ordered traps, cancellation, active tasks and rollback")


@contextmanager
def live_session(cli, *args):
    with subprocess.Popen([cli, "live", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env={"PATH": ""}, text=True) as proc:
        def query(cmd=None, ok=True):
            if cmd is not None:
                print(cmd, file=proc.stdin, flush=True)
            reply = json.loads(proc.stdout.readline())
            assert reply["ok"] == ok, (cmd, reply)
            return reply

        try:
            assert query()["revision"] == 1
            query.pid = proc.pid
            yield query
            out, err = proc.communicate("quit\n", timeout=10)
            assert proc.returncode == 0 and not out and not err
        finally:
            if proc.poll() is None:
                proc.kill()


def live_wide_arrays(folder):
    """Change element rank allocation before a stationary wide array."""
    from test_seed_native import tool_env
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    def source(kind, size):
        return f"""module columns;
i32 prefix(){{
    {kind}[{size}] other=[{','.join(['1']*size)}];
    #check(other.len=={size});
    return cast<i32>(other[{size-1}]);
}}
i32 tail(usize n){{
    u16[512] a=[{','.join(map(str,range(512)))}];
    auto p=&mut a;
    auto last=view_mut(*p,510,512);
    last[1]=41;
    return cast<i32>(a[n]);
}}
i32 main(){{return prefix()+tail(511);}}
"""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"wide.c100"
        for backend in ([], native):
            src.write_text(source("u16",257))
            with live_session(folder/"bin/c100", src, *backend) as ask:
                target = ask("handle tail")["handle"]
                assert ask("call main")["value"] == 42
                edits = [("i32",257), ("u8",1), ("u16",512), ("u16",513), ("u16",769), ("u16",768),
                         ("u8",1025), ("u8",1793), ("u8",2048), ("u8",2049), ("u8",4096), ("u8",4097), ("u8",7937)]
                for rev, (kind, size) in enumerate(edits,1):
                    data = source(kind,size)
                    src.write_text(data)
                    assert ask(f"reload {rev}")["revision"] == rev+1
                    assert ask("call main")["value"] == 42
                    assert ask("call "+target+" 510")["value"] == 510
                    trap = ask("call "+target+" 512",False)
                    assert trap["trap"] == "T0006" and data[trap["start"]:trap["end"]] == "a[n]", trap
                    src.write_text(source(kind,65537))
                    rejected = ask(f"reload {rev+1}",False)
                    issue, = rejected["diagnostics"]
                    assert rejected["revision"] == rev+1 and issue["code"] == "E0200"
                    assert (issue["resource"], issue["limit"], issue["requested"]) == ("cells-per-array",65536,65537)
                    assert ask("call "+target+" 511")["value"] == 41
    print("Live wide arrays preserved rank identity, handles, bounds spans and rollback")


def live_scope_loans(folder):
    """The indexed module boundary must never hide local loans."""
    from test_seed_native import tool_env
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    cli = folder / "bin/c100"
    base = """module loans;
const i32 answer=42;
i32 echo(slice_mut<i32> p,i32 n){return p[0]+n;}
i32 helper(slice_mut<i32> p){auto q=view_mut(p,0,1);return q[0];}
i32 main(){auto a=[answer];return helper(view_mut(a,0,1));}
"""
    # Leave q just beyond the 64 tracked loans. Both the earlier
    # bindings near the module head and the untracked tail must count.
    locals64 = "".join(f"auto a{i}=[{i}];auto p{i}=view_mut(a{i},0,1);" for i in range(64))
    wide = base.replace("auto q", locals64+"auto q")
    rejected = [
        base.replace("return q", "p[0]=0;return q"),
        base.replace("auto q=view_mut", "const auto q=view").replace("return q", "p[0]=0;return q"),
        wide.replace("return q", "p[0]=0;return q"),
        wide.replace("return q", "a0[0]=0;return p0[0]+q"),
        base.replace("return q[0];", "i32 n=0;while(n<2){n=q[0];p[0]=0;}return n;"),
        base.replace("helper(view_mut(a,0,1))", "echo(view_mut(a,0,1),a[0])"),
        base.replace("return helper(view_mut(a,0,1));",
                     "auto v=view(a,0,1);auto f=fn[v]()->i32{return v[0];};a[0]=0;return f();"),
    ]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"loans.c100"
        for backend in ([], native):
            src.write_text(base)
            with live_session(cli, src, *backend) as ask:
                assert ask("call main")["value"] == 42
                src.write_text(wide)
                assert ask("reload 1")["revision"] == 2
                # The module boundary relies on rejecting nonscalar
                # globals. A local const can still bind a slice.
                invalid_global = base.replace("const i32 answer", "const slice<i32> answer")
                for text, code in [(case, "E0500") for case in rejected] + [(invalid_global, "E0400")]:
                    src.write_text(text)
                    cold = subprocess.run([cli, "interpret", src], capture_output=True,
                                          text=True, env={"PATH": ""}, timeout=10)
                    failed = ask("reload 2", False)
                    issue, = failed["diagnostics"]
                    assert issue["code"] == code and cold.returncode == 1, (cold, failed)
                    assert cold.stderr == f'{code} at [{issue["start"]},{issue["end"]})\n', (cold, failed)
                    assert failed["revision"] == 2 and ask("call main")["value"] == 42
                # Once the last use is past, a write through the parent is legal.
                src.write_text(base.replace("return q[0];", "i32 saved=q[0];p[0]=0;return saved+1;"))
                assert ask("reload 2")["revision"] == 3 and ask("call main")["value"] == 43


def live_classifier_edits(folder):
    """Compare token-range classification with full scans on the same edits."""
    from test_seed_native import tool_env
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    base = """module changes;
i32 head(i32 x){return x+1;}
i32 changed(i32 n){return n+1;}
i32 another(i32 n){return head(n);}
i32 main(){return another(changed(40));}
"""
    # Move from scalar to mixed to ineligible syntax and back. Changing
    # one classifier must not silently enable a different classifier.
    variants = [
        "return n+1;",
        "return n+2;",
        "i32[1] a=[n];return a[0]+1;",
        "i32[1] a=[n];return a[0]+2;",
        "auto p=&n;return *p+2;",
        "auto p=&n;return *p+1;",
        "i32[1] a=[n];return a[0]+1;",
        "auto f=fn[n]()->i32{return n+1;};return f();",
        "return n+1;",
        "return n+2;",
        "return n+3;",
    ]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"main.c100"
        for backend in ([], native):
            def run(suffix):
                def save(body):
                    src.write_text(base.replace("return n+1;",body.ljust(80)) + suffix)
                save(variants[0])
                rows = []
                with live_session(folder/"bin/c100", src, *backend) as ask:
                    for rev, body in enumerate(variants[1:], 1):
                        save(body)
                        row = ask(f"reload {rev}")
                        rows.append((row["semantic_checked"],row["semantic_reused"],
                                     ask("call main")["value"]))
                        if rev == 2:
                            # The array established a mixed profile. An
                            # unsupported token still takes precedence
                            # over name lookup. A capture list forces
                            # the complete VM profile check.
                            for invalid, code, span in (
                                    ("return missing; #unknown", "E0200", "#unknown"),
                                    ("auto f=fn[n,]()->i32{return n;};return f();", "E0700", "]")):
                                save(invalid)
                                bad = ask("reload 3", False)
                                start = src.read_text().index(span)
                                assert bad["revision"] == 3 and bad["diagnostics"] == [
                                    {"code": code, "start": start, "end": start+len(span)}], bad
                                assert ask("call main")["value"] == rows[-1][2]
                return rows
            full = run("")
            assert full == run(" " * 16384), full
            assert full[0] == (1,3,43) and full[-1] == (1,3,44), full
            assert full[4] == (4,0,42), full
    print("Live scalar, mixed, loan and capture transitions matched complete scans")


def planned_prefixes(folder):
    """Reuse mixed headers without hiding a changed declaration."""
    from test_seed_native import tool_env
    tools = tool_env()
    original = """module signature;
struct Point {i32 x;};
i32 first(i32 n){return n+1;}
i32 field(Point p){return p.x;}
const i32 OFFSET=2;
i32 local(){i32[2] a=[2,3];return a[0];}
i32 main(){return first(37)+field(Point{x:0})+local()+OFFSET;}
"""
    # A record body has a negative marker. The array body has none.
    # Shift both and change a declaration's spacing without changing
    # its token stream. Then change a token at the same width.
    revised = original.replace("n+1", "(n+2)").replace("field(Point", "field( Point", 1)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"main.c100"
        for backend in ([], ["--native", tools["C100_LLC"], tools["C100_LD"]]):
            src.write_text(original)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                src.write_text(revised)
                update = ask("reload 1")
                assert update["revision"] == 2 and update["semantic_reused"] > 0, update
                assert ask("call main")["value"] == 43
                for old, new in (("OFFSET=2", "OFFSET=3"), ("Point", "Pixel"),
                                 ("field", "fetch"), ("local", "other"), ("first", "other")):
                    src.write_text(revised.replace(old, new))
                    rejection = ask("reload 2", False)
                    assert rejection["revision"] == 2 and rejection["error"] == "incompatible interface", rejection
                    assert ask("call main")["value"] == 43
                src.write_text(original)
                assert ask("reload 2")["revision"] == 3
                assert ask("call main")["value"] == 42
    print("Mixed prefix reuse passed record shifts, gaps, interface changes and rollback")


def declaration_blocks(folder):
    """Revisit the same opening token with a different closing token."""
    from test_seed_native import tool_env
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    base = """module braces;
struct Pair {i32 x; i32 y;};
i32 choose(i32 n){if(n==0){return 40;}return 7;}
i32 main(){return choose(0)+2;}
"""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"main.c100"
        for backend in ([], native):
            src.write_text(base)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                longer = base.replace("return 40;", "/* } */ if(n<1){return 41;} return 8;")
                src.write_text(longer)
                assert ask("reload 1")["revision"] == 2
                assert ask("call main")["value"] == 43
                for bad in (longer.replace("return 41;}", "return 41;"),
                            longer.replace("return 41;", "return 41;}}"),
                            longer.replace("return 41;", "return missing;"),
                            longer.rstrip()[:-1]):
                    src.write_text(bad)
                    failure = ask("reload 2", False)
                    assert failure["revision"] == 2 and failure["diagnostics"], failure
                    assert ask("call main")["value"] == 43
                src.write_text(base.replace("if(n==0){return 40;}",""))
                assert ask("reload 2")["revision"] == 3
                assert ask("call main")["value"] == 9
            # Keep large, balanced bodies on each side of the edit.
            # Both braces of the changed body match, but one of its
            # nested closing tokens is in the uncertain lexical window.
            pad = "/*" + "}" * 8200 + "*/"
            head = "module balanced; i32 left(){if(true){return 1;}return 0;}" + pad
            middle = "i32 middle(){if(true){return 40;}return 0;}"
            tail = pad + "i32 offset(){return 1;} i32 right(){if(true){return offset();}return 0;}"
            tail += "i32 main(){return left()+middle()+right();}"
            src.write_text(head+middle+tail)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                widened = middle.replace("40", "(2+39)")
                src.write_text(head+widened+tail)
                assert ask("reload 1")["revision"] == 2
                assert ask("call main")["value"] == 43
                for invalid in (widened.replace(";}", "; ", 1),
                                widened.replace(";}", ";}}", 1),
                                widened.replace("(2+39)", "missing"),
                                widened.replace("if(true){", "if(true)/*{*/")):
                    src.write_text(head+invalid+tail)
                    failed = ask("reload 2", False)
                    assert failed["revision"] == 2 and failed["diagnostics"], failed
                    assert ask("call main")["value"] == 43
                src.write_text(head+middle+tail)
                assert ask("reload 2")["revision"] == 3
                assert ask("call main")["value"] == 42
            # Match a raw prefix and shifted suffix on both sides of
            # this mixed module. A second edit in the distant body must
            # invalidate the suffix, even at the same byte and token width.
            first = "module intervals; type Num=i32; i32 left(){return 10;}"
            second = "i32 middle(){return 20;}"
            last = "i32 right(){return 12;} i32 main(){return left()+middle()+right();}"
            src.write_text(first+pad+second+pad+last)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                for revision, (term, end, value) in enumerate([
                    ("1+20", "12", 43), ("22", "13", 45), ("2+21", "13", 46),
                    ("24", "14", 48), ("20", "12", 42),
                ], 1):
                    current = first+pad+second.replace("20", term)+pad+last.replace("12", end)
                    src.write_text(current)
                    assert ask(f"reload {revision}")["revision"] == revision+1
                    assert ask("call main")["value"] == value
                    # Rejection cannot leak the comparison ranges or body
                    # markers of this candidate into the following edit.
                    bad = current.replace("10;", "11;").replace(f"return {end};", "return xx;")
                    src.write_text(bad)
                    rejected = ask(f"reload {revision+1}", False)
                    assert rejected["revision"] == revision+1
                    problem, = rejected["diagnostics"]
                    assert problem == {"code": "E0301", "start": bad.index("xx"),
                                       "end": bad.index("xx")+2}, rejected
                    assert ask("call main")["value"] == value
            # Keep an identical region on each side of the reader's
            # 128-byte rescan boundary. Length changes displace the
            # suffix by a byte count unrelated to the token shift.
            # A second edit can invalidate just the signature of a
            # distant helper. A rejected plan must leave the previous
            # values and revision visible to both engines.
            lead = "module runs; type Word=i32; i32 low(){return 8;}" + pad
            pivot = "i32 change(){return 11;}"
            rest = ("i32 high(){return 23;}" + pad +
                    "i32 main(){return low()+change()+high();}")
            src.write_text(lead+pivot+rest)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                for rev, (expr, spaces, total) in enumerate([
                    ("10+2", 129, 43), ("13", 1, 44), ("7+7", 256, 45),
                    ("15", 128, 46), ("11", 0, 42),
                ], 1):
                    current = lead+pivot.replace("11", expr)+" "*spaces+rest
                    src.write_text(current)
                    response = ask(f"reload {rev}")
                    assert response["revision"] == rev+1 and response["semantic_reused"] >= 2
                    assert ask("call main")["value"] == total
                    src.write_text(current.replace("return 8;", "return 9;")
                                   .replace("high(){", "high(i32 n){"))
                    failed = ask(f"reload {rev+1}", False)
                    assert failed["revision"] == rev+1 and failed["diagnostics"]
                    assert ask("call main")["value"] == total
            # The reader compares in eight-byte units. Put the next
            # differing byte immediately before, at and after its first
            # possible suffix. The middle constant remains a declaration.
            for offset in (127, 128, 129):
                start = lead + "i32 change(){return "
                start += " " * (-len(start) % 8)
                gap = ";} const i32 bias=1; i32 high(){return "
                gap += " " * (offset-1-len(gap))
                end = ";}"+pad+"i32 main(){return low()+change()+bias+high();}"
                src.write_text(start+"1"+gap+"2"+end)
                with live_session(folder/"bin/c100", src, *backend) as ask:
                    assert ask("call main")["value"] == 12
                    src.write_text(start+"3"+gap+"4"+end)
                    assert ask("reload 1")["revision"] == 2
                    assert ask("call main")["value"] == 16
                    src.write_text(start+"7"+gap+"x"+end)
                    failure = ask("reload 2", False)
                    issue, = failure["diagnostics"]
                    assert issue["code"] == "E0301" and issue["start"] == len(start)+offset
                    assert ask("call main")["value"] == 16
            # An unchanged body cannot validate a new signature. Move
            # type declarations across the body and check each malformed
            # parameter list or contract against a cold parse.
            alias = "type Row=i32[2];"
            entry = "i32 main(){return answer(41);}"
            signature = "i32 answer(i32 n)#requires((n>=0) && (n<100))"
            good = "module header;" + pad + alias + signature + "{return n+1;}" + pad + entry
            src.write_text(good)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                for text in (
                    good.replace("i32 n)", "i32 n}"),
                    good.replace("i32 n)", "i32 n;"),
                    good.replace("i32 n)", "i32 n"),
                    good.replace("i32 n)", "Pair{x:1})"),
                    good.replace("(n<100)", "(n[0)"),
                    good.replace("i32 n)", "fn(i32 a->i32 n)"),
                    good.split("n<100")[0],
                ):
                    src.write_text(text)
                    cold = subprocess.run([folder/"bin/c100", "interpret", src],
                                          capture_output=True, env={"PATH": ""}, timeout=10)
                    failure = ask("reload 1", False)
                    issue, = failure["diagnostics"]
                    expected = f'{issue["code"]} at [{issue["start"]},{issue["end"]})\n'
                    assert cold.returncode == 1 and cold.stderr == expected.encode(), (text, failure, cold)
                    assert failure["revision"] == 1 and ask("call main")["value"] == 42
                src.write_text(good.replace(alias, "").replace(entry, alias+entry))
                moved = ask("reload 1", False)
                assert moved["error"] == "incompatible interface" and moved["revision"] == 1
                assert ask("call main")["value"] == 42
                src.write_text(good.replace("n+1", "n+2"))
                assert ask("reload 1")["revision"] == 2
                assert ask("call main")["value"] == 43

            # A type following many ordinary declarations must end the
            # cached run. Invalid fields, array aliases and callback
            # signatures still fail in their original resolution passes.
            prefix = "".join(f"i32 prior{i}(){{return {i};}}" for i in range(20))
            record = "struct Point {i32 x;};"
            callback = "type Step=fn(i32)->i32;"
            good = ("module outline;" + pad + prefix + alias + signature +
                    "{return n+1;}" + record + "i32 other(){return 3;}" +
                    callback + pad + entry)
            src.write_text(good)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                assert ask("call main")["value"] == 42
                for text in (good.replace(alias, "type Row=Missing[2];"),
                             good.replace(record, "struct Point {Missing x;};"),
                             good.replace(callback, "type Step=fn(Missing)->i32;"),
                             good.replace("return 10;", "return 10;{"),
                             good.replace("prior9()", "prior9(")):
                    src.write_text(text)
                    cold = subprocess.run([folder/"bin/c100", "interpret", src],
                                          capture_output=True, env={"PATH": ""}, timeout=10)
                    rejected = ask("reload 1", False)
                    issue, = rejected["diagnostics"]
                    expected = f'{issue["code"]} at [{issue["start"]},{issue["end"]})\n'
                    assert cold.returncode == 1 and cold.stderr == expected.encode(), (rejected, cold)
                    assert rejected["revision"] == 1 and ask("call main")["value"] == 42
                src.write_text(good.replace("n+1", "n+2"))
                assert ask("reload 1")["revision"] == 2
                assert ask("call main")["value"] == 43

    print("Recomputed balanced blocks and rolled back failed edits in both engines")


def live_range_copy(folder):
    """Probe bounds and immutable source protection in the emitted adapter."""
    import ctypes as ct
    import mmap
    from test_seed_native import tool_env

    tools = tool_env()
    # Expose only the emitted primitive and substitute private sparse tables.
    ir = subprocess.check_output([folder/"bin/c100-ir", "--compiler"],
                                 input=b"module probe; i32 main(){return 0;}", timeout=10)
    function = ir.split(b"define internal i32 @lex_range(", 1)[1].split(b"\n}", 1)[0]
    policy = ir.split(b"define internal i64 @slide158(", 1)[1].split(b"\n}", 1)[0]
    intrinsics = b"".join(s for s in ir.splitlines(keepends=True) if s.startswith(b"declare ") and b"@llvm." in s)
    probe = (b"@cells = global [67108864 x i8] zeroinitializer\n@live_table = global ptr null\n"
             b"declare void @llvm.trap()\n"
             b"define internal void @guard(i1 %ok, i32 %code, i32 %a, i32 %b) {\n"
             b"  call void @llvm.trap()\n  unreachable\n}\n" + intrinsics +
             b"define internal i64 @slide158(" + policy + b"\n}\n"
             b"define i32 @lex_range(" + function + b"\n}\n")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        obj, lib = Path(tmp)/"copy.o", Path(tmp)/"copy.so"
        subprocess.run([tools["C100_LLC"], "-O=2", "-relocation-model=pic", "-filetype=obj",
                        "-o", obj, "-"], input=probe, check=True, timeout=20)
        subprocess.run([tools["C100_LD"], "-shared", "-Bsymbolic", "-z", "defs",
                        "-o", lib, obj], check=True, timeout=20)
        api = ct.CDLL(str(lib.resolve()))
    copy = api.lex_range
    copy.argtypes = [ct.c_int32]*3 + [ct.c_void_p]
    copy.restype = ct.c_int32
    live = ct.c_void_p.in_dll(api, "live_table")
    rows = 1 << 19
    stride = rows * 4

    def cell(base, column, index):
        return ct.c_int32.from_address(base + column*stride + index*4)

    with mmap.mmap(-1, 64<<20) as previous, mmap.mmap(-1, 64<<20) as work:
        old = ct.addressof(ct.c_byte.from_buffer(previous))
        active = old + 4096
        shadow = active + 53473280
        live.value = ct.addressof(ct.c_byte.from_buffer(work))
        # The first candidate can save the lexical image before any
        # previous bank exists. The saved upper bound protects reads.
        for column in range(3):
            cell(live.value + stride, column, 3).value = 100 + column
        assert copy(43, 1, 3, None) == 1
        assert cell(live.value + 53473280, 0, 0).value == 3
        for column in range(3):
            assert cell(live.value + 53473280, column, 3).value == 100 + column
        for op in (42, 44, 45, 46, 47, 48):
            assert copy(op, 1, 3, None) == 0
        for op in (42, 48):
            assert copy(op, 1, 3, old) == 0
        cell(shadow, 0, 0).value = rows-1
        for op, source in ((44, shadow), (46, active+stride), (47, active+13*stride)):
            # Instructions occupy only the lower half of each bank.
            limit = rows//2 if op == 47 else rows
            dest = live.value + (13 if op == 47 else 1)*stride
            for first, last, shift in ((1, 3, 0), (1, 4, 1), (2, 5, -1),
                                       (limit-4096, limit-4096, 4095), (4097, 4098, -4096)):
                for column in range(3):
                    for i in range(first-1, last+2):
                        cell(dest, column, i+shift).value = -1
                    for i in range(first, last+1):
                        cell(source, column, i).value = column*rows+i
                assert copy(op, first+shift*rows, last, old) == 1
                for column in range(3):
                    for i in range(first, last+1):
                        assert cell(source, column, i).value == column*rows+i
                        assert cell(dest, column, i+shift).value == column*rows+i
                    assert cell(dest, column, first+shift-1).value == -1
                    assert cell(dest, column, last+shift+1).value == -1
            # A rejected copy must leave even the in-range rows alone.
            cell(dest, 0, 1).value = -7
            cell(dest, 0, limit-1).value = -8
            for first, last, shift in ((0, 2, 1), (3, 2, 0), (1, 3, -1), (1, 3, -2),
                                       (limit-2, limit-1, 1), (limit-1, limit, -1)):
                assert copy(op, first+shift*rows, last, old) == 0
            assert copy(op, rows+1, 3, None) == 0
            assert cell(dest, 0, 1).value == -7
            assert cell(dest, 0, limit-1).value == -8
        for op in (43, 45):
            assert copy(op, rows+1, 3, old) == 0
        cell(shadow, 0, 0).value = 2
        assert copy(44, rows+1, 3, old) == 0
        cell(shadow, 1, 2).value = 73
        assert copy(45, 2, 2, old) == 73
        assert copy(45, 2, 3, old) == 0
        for addr in (None, active, ct.addressof(ct.c_byte.in_dll(api, "cells"))):
            live.value = addr
            assert copy(46, rows+1, 3, old) == 0
            assert copy(47, rows+1, 3, old) == 0
    print("Checked shifted range bounds and protected active tables")


def column_relocation(folder):
    """A caller's PC and token range can stay fixed while its target moves."""
    from test_seed_native import tool_env
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    base = """module columns;
i32 first(i32 n){return last(n)+2;}
i32 pad(i32 x){return x+1;}
i32 last(i32 n){return n+1;}
i32 main(){return first(39);}
"""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"main.c100"
        for backend in ([], native):
            src.write_text(base)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                target = ask("handle last")["handle"]
                for rev, expr in enumerate(("x+2+3", "x", "x+9", "x +  9"), 1):
                    src.write_text(base.replace("x+1",expr))
                    edit = ask(f"reload {rev}")
                    assert edit["semantic_reused"] >= 3, edit
                    assert ask("call main")["value"] == 42
                    assert ask("call "+target+" 41")["value"] == 42
                    edge, = ask("callers " + target)["callers"]
                    assert edge["handle"] == "@1" and edge["calls"] == 1
                    assert not ask("callers pad")["callers"]
                src.write_text(base.replace("n+1", "n+missing"))
                assert ask("reload 5", False)["revision"] == 5
                assert ask("call main")["value"] == 42
                bad = base.replace("n+1", "1/(n-39)")
                src.write_text(bad)
                assert ask("reload 5")["semantic_reused"] >= 2
                row = ask("call main",False)
                assert row["trap"] == "T0002" and row["start"] == bad.index("1/("), row

            # Parentheses shift tokens without adding instructions.
            # Move short and long bodies across overlapping ranges in
            # both directions, then change only the byte displacement.
            moved = """module moved;
i32 pad(){return 2;}
i32 short(){return 40;}
i32 route(i32 n){
    #check(n>=0 && n<2);
    i32 x=short();
    while(n>0){n=n-1;x=x+pad();}
    return x;
}
i32 main(){return route(1);}
"""
            src.write_text(moved)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                edits = ("(3)", "4", "("*12+"5"+")"*12, "6", " 7  ", "2")
                for rev, expr in enumerate(edits, 1):
                    text = moved.replace("return 2;", f"return {expr};")
                    src.write_text(text)
                    row = ask(f"reload {rev}")
                    assert row["semantic_reused"] == 3, row
                    assert ask("call main")["value"] == 40 + int(expr.strip(" ()"))
                    trap = ask("call route -1", False)
                    assert trap["trap"] == "T0003", trap
                    assert text[trap["start"]:trap["end"]] == "#check(n>=0 && n<2);", trap

            # Shift instructions independently of source tokens. The
            # first two expressions use the same token count. Branches,
            # the loop backedge, direct calls and the check must move.
            src.write_text(moved)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                handle = ask("handle route")["handle"]
                for rev, (expr, value) in enumerate((
                    ("(3)", 3), ("2+2", 4), ("(5)", 5), ("6*3-11", 7), ("2", 2)
                ), 1):
                    text = moved.replace("return 2;", f"return {expr};")
                    src.write_text(text)
                    edit = ask(f"reload {rev}")
                    assert edit["semantic_reused"] == 3, edit
                    assert ask(f"call {handle} 0")["value"] == 40
                    assert ask("call main")["value"] == 40+value
                    trap = ask(f"call {handle} 2", False)
                    assert trap["trap"] == "T0003", trap
                    assert text[trap["start"]:trap["end"]] == "#check(n>=0 && n<2);", trap
                    src.write_text(text.replace(expr+";", "missing;", 1))
                    assert ask(f"reload {rev+1}", False)["revision"] == rev+1
                    assert ask(f"call {handle} 1")["value"] == 40+value

            # Shift typed literals, load/store sites and a named constant.
            # The same number of tokens can produce different PC offsets.
            # The local addition must still trap at 8 bits after relocation.
            narrow = """module narrow;
const u8 STEP=1;
i32 pad(){return 1;}
i32 test(bool add){
    u8 n=254;
    n=n+STEP;
    if (add) { n=n+1; }
    return cast<i32>(n);
}
i32 main(){return test(false)-213;}
"""
            src.write_text(narrow)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                handle = ask("handle test")["handle"]
                for rev, expr in enumerate(("(1)", "1+0", " 1 ", "((1))", "1"), 1):
                    text = narrow.replace("return 1;", f"return {expr};")
                    src.write_text(text)
                    row = ask(f"reload {rev}")
                    assert row["semantic_reused"] >= 2, row
                    assert ask("call main")["value"] == 42
                    trap = ask(f"call {handle} true", False)
                    assert trap["trap"] == "T0001", trap
                    assert text[trap["start"]:trap["end"]] == "n+1", trap
                    src.write_text(text.replace("254", "256"))
                    assert ask(f"reload {rev+1}", False)["revision"] == rev+1
                    assert ask(f"call {handle} false")["value"] == 255

            # The same number of tokens can add a branch displacement,
            # while a byte-only shift must still preserve checked spans.
            # Casts read the right child, binary operations the left.
            scalar = """module scalar;
i32 pad(){return 1;}
i32 route(i32 n){
    #check(n>=0 && n<=255);
    u8 small=cast<u8>(n);
    if (!(n==0 || 84/n>1)) {return -n;}
    return cast<i32>(small)+pad();
}
i32 main(){return route(41);}
"""
            src.write_text(scalar)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                handle = ask("handle route")["handle"]
                for rev, (expr, value) in enumerate((
                    ("2", 2), ("   3", 3), ("(4)", 4), ("1+4", 5), ("(6)", 6), ("1", 1)
                ), 1):
                    text = scalar.replace("return 1;", f"return {expr};")
                    src.write_text(text)
                    edit = ask(f"reload {rev}")
                    assert edit["semantic_reused"] == 2, edit
                    assert ask(f"call {handle} 0")["value"] == value
                    assert ask(f"call {handle} 42")["value"] == 42 + value
                    assert ask(f"call {handle} 255")["value"] == -255
                    trap = ask(f"call {handle} 256", False)
                    assert trap["trap"] == "T0003", trap
                    assert text[trap["start"]:trap["end"]] == "#check(n>=0 && n<=255);", trap
                    src.write_text(text.replace("84/n", "84/unknown"))
                    assert ask(f"reload {rev+1}", False)["revision"] == rev+1
                    assert ask("call main")["value"] == 41 + value

            # Empty blocks and a unary minus displace all later bodies
            # by 4095 rows, then 4096. Exercise both directions of the
            # packed copy and the checked fallback. Keep a raw token tail.
            large = moved + "/*" + " " * 16384 + "*/\n"
            src.write_text(large)
            with live_session(folder/"bin/c100", src, *backend) as ask:
                handle = ask("handle route")["handle"]
                for rev, count in enumerate((4095, 0, 4096, 0), 1):
                    value = -2 if count % 2 else 2
                    pad = "{}" * (count//2) + f"return {value};"
                    text = large.replace("return 2;", pad)
                    src.write_text(text)
                    row = ask(f"reload {rev}")
                    assert row["semantic_reused"] == 3, row
                    assert ask("call main")["value"] == 40+value
                    src.write_text(text.replace("return route(1);", "return missing;"))
                    assert ask(f"reload {rev+1}", False)["revision"] == rev+1
                    assert ask(f"call {handle} 1")["value"] == 40+value
                    trap = ask(f"call {handle} -1", False)
                    assert trap["trap"] == "T0003", trap
                    assert text[trap["start"]:trap["end"]] == "#check(n>=0 && n<2);", trap
    print("Stationary callers remapped moved targets, traps and handles")


def live_token_edits(folder):
    """The prior check rewrites spans. A reload must still match a fresh scan."""
    from test_seed_native import tool_env
    cli = folder / "bin/c100"
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    head = (b"module tokens;\n" + b"// kept prefix\n"*580 +
            b"i32 earlier(i32 n){return (n+2)*3;}\n")
    middle = b"i32 target(){/* short */ return 20+22;}\n"
    tail = (b"i32 caller(){return earlier(target());}\n" +
            b"/* kept suffix */\n"*530 + b"i32 main(){return target();}\n")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"tokens.c100"

        def cold(data):
            src.write_bytes(data)
            run = subprocess.run([cli, "live", src], input=b"call main\nquit\n",
                                 env={"PATH": ""}, capture_output=True, timeout=15)
            rows = list(map(json.loads,run.stdout.splitlines()))
            assert rows and run.returncode == (0 if rows[0]["ok"] else 1), run.stderr
            if rows[0]["ok"]:
                return rows[1]["value"]
            return rows[0]["diagnostics"][0]

        # Put a four-byte character across each end of the verified
        # 128-byte gap. Damage the leading or trailing side while all
        # bytes in the outer ranges still match the accepted snapshot.
        edge = 16384
        suffix = edge + 128
        tail_bytes = b" " * 256 + b"*/ i32 main(){return 42;}"
        for character, split in [(b"\r\n", 1)] + [(b"\xf0\x9f\x9a\x80", i) for i in (1, 2, 3)]:
            start = b"module tokens; /*".ljust(edge-split) + character
            valid = start.ljust(suffix-split) + character + tail_bytes
            src.write_bytes(valid)
            with live_session(cli, src) as ask:
                # Fail at the first character crossing the prefix. A
                # truncation exactly at the matched boundary must fail too.
                bad = [valid[:edge] + b" " + valid[edge+1:], valid[:edge]]
                if len(character) == 4:
                    # Remove the second lead and leave orphaned continuation
                    # bytes in the exact suffix, in both shift directions.
                    changed = valid[:edge] + b"\x96" + valid[edge+1:suffix-split]
                    for shift in (0, 3):
                        bad.append(changed + b" "*(split+shift) + valid[suffix:])
                    if split < 3:
                        bad.append(changed + b" "*split + valid[suffix+1:])
                # Byte validation precedes scanning, even when the edit
                # also inserts a lexical error or changes the file start.
                bad += [b"\xef\xbb\xbf" + valid, b"@" + valid[1:] + b"\0"]
                for data in bad:
                    expected = cold(data)
                    failed = ask("reload 1", False)
                    assert expected["code"] == "E0001" and failed["diagnostics"] == [expected], failed
                    assert failed["revision"] == 1 and ask("call main")["value"] == 42
                fixed = valid[:edge+1] + b" " + valid[edge+1:]
                if len(character) == 4:
                    fixed = valid[:edge] + b"\x96" + valid[edge+1:]
                assert cold(fixed) == 42
                assert ask("reload 1")["revision"] == 2 and ask("call main")["value"] == 42

        for backend in ([], native):
            for lane in range(8 if not backend else 1):
                original = head + b" "*lane + middle + tail
                src.write_bytes(original)
                with live_session(cli, src, *backend) as ask:
                    rev = 1
                    value = 42
                    for old, new in [
                            (b"20+22", b"30-23"),
                            # Both token and byte displacements, followed
                            # by undo and a change beyond the fast path.
                            (b"20+22", b"1+2+3+4+5"),
                            (b"20+22", b"  6"),
                            (b"20+22", b"1+"*68+b"2"),
                            (b"20+22", b"7"),
                            (b"20+22", b"((((3))))"),
                            (b"20+22", b"20+22 /* long */"),
                            (b"20+22", b"1+2+3"),
                            (b"20+22", b"  9  "),
                            (b"20+22", b"15/**"),
                            (b"20+22", b"1.0e+"),
                            (b"20+22", b"2e-12"),
                            (b"20+22", b"true "),
                            (b"20+22", b"20 22"),
                            (b"20+22", b"2x+22"),
                            (b"short", b"s\xffort"),
                            (b"short", b"s\rort"),
                            (b"/* short */", b"// short */"),
                            (b"/* short */", b"/*s*/ /*s*/"),
                            (b"return 20", b"return+20"),
                            (b"return 20", b"return20 "),
                            (b"20+22", b" 1+ 1"),
                            (b"20+22", b"35+12"),
                            (b"20+22", b"12"),
                            (b"20+22", b"20+22")]:
                        data = original.replace(old,new,1)
                        expected = cold(data)
                        result = ask(f"reload {rev}", isinstance(expected, int))
                        if isinstance(expected, int):
                            rev += 1
                            value = expected
                        else:
                            diag = result["diagnostics"][0]
                            for key in ("code", "start", "end"):
                                assert diag[key] == expected[key], (old,new,result,expected)
                        assert result["revision"] == rev
                        assert ask("call main")["value"] == value
                        assert ask("call caller")["value"] == (value+2)*3
                    # Two distant edits prevent early convergence.
                    data = original.replace(b"20+22", b"10+22").replace(b"return target();", b"return 17      ;")
                    assert cold(data) == 17
                    assert ask(f"reload {rev}")["revision"] == rev+1
                    assert ask("call main")["value"] == 17
                    assert ask("call target")["value"] == 32

            # Rejoin just before EOF. Moving a short suffix to the right
            # overwrites part of the new expression before it is rescanned.
            # Exercise the 128-token limit, undo, then the 129-token fallback.
            prefix = b"module shift;" + b" "*16384 + b"i32 main(){return "
            suffix = b"/*" + b"x"*180 + b"*/;}"
            src.write_bytes(prefix + b"1" + suffix)
            extended = b"1+"*64 + b"2"
            cases = ((extended, 66), (b"3", 3), (b"-" + extended, 64))
            with live_session(cli, src, *backend) as ask:
                for rev, (expr, value) in enumerate(cases, 1):
                    text = prefix + expr + suffix
                    assert cold(text) == value
                    assert ask(f"reload {rev}")["revision"] == rev+1
                    assert ask("call main")["value"] == value
                expected = cold(text + b"/*")
                assert expected == {"code": "E0001", "start": len(text), "end": len(text)+2}, expected
                rejected = ask("reload 4", False)
                assert rejected["revision"] == 4 and rejected["diagnostics"] == [expected], rejected
                assert ask("call main")["value"] == 64

        # One VM session at the token cap. Empty blocks give an overlapping
        # tail without exhausting the instruction budget. The program starts
        # with 23 + 2*262067 tokens and the first edit adds exactly 128.
        head = b"module cap;i32 edit(){return "
        tail = b";}i32 main(){" + b"{}"*262067 + b"return edit();}"
        src.write_bytes(head + b"1" + tail)
        with live_session(cli, src) as ask:
            expr = b"1+"*64 + b"2"
            assert cold(head + expr + tail) == 66
            assert ask("reload 1")["revision"] == 2
            over = head + b"-" + expr + tail
            expected = cold(over)
            assert expected == {"code": "E0100", "start": len(over)-1, "end": len(over)}, expected
            rejected = ask("reload 2", False)
            assert rejected["revision"] == 2 and rejected["diagnostics"] == [expected], rejected
            assert ask("call main")["value"] == 66
            assert cold(head + b"3" + tail) == 3
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 3
    print("Lexical reuse matched fresh scans, boundaries, spans and failed reloads")


def live_source_words(folder):
    """Exercise every byte of a word and every length of trailing fragment."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp) / "unaligned.c100"
        for case in range(16):
            prefix = "module words; i32 f(){" + " " * (case % 8) + "return "
            # Keep the digit inside a full word, then move it to the tail.
            suffix = ";" + (" " * 8 if case < 8 else "") + "} i32 main(){return f();}"
            src.write_text(prefix + "1" + suffix)
            with live_session(cli, src) as ask:
                assert ask("call main")["value"] == 1
                src.write_text(prefix + "2" + suffix)
                row = ask("reload 1")
                assert (row["semantic_checked"], row["semantic_reused"]) == (1, 1), row
                assert ask("call main")["value"] == 2
                src.write_text(prefix + "x" + suffix)
                failure = ask("reload 2", False)
                assert failure["revision"] == 2 and failure["diagnostics"][0]["code"] == "E0301", failure
                assert ask("call main")["value"] == 2
                # Shift the unchanged caller relative to the published snapshot.
                src.write_text(" " + prefix + "3" + suffix)
                assert ask("reload 2")["revision"] == 3
                assert ask("call main")["value"] == 3

        # Exercise every word in a 256-byte block, including its last
        # byte, at different alignments. Both liveIdentical (file origin)
        # and the body comparison (opening brace) must see the edit.
        for lane in range(8):
            head = "module words;" + " "*lane + "i32 f()"
            body = "{return 1;"+ " "*512 + "}"
            tail = "i32 main(){return f();}"
            source = head + body + tail
            src.write_text(source)
            with live_session(cli, src) as ask:
                revision = 1
                for word in range(lane, 32, 8):
                    offset = 256 + 8*word + lane
                    for origin in (0, len(head)):
                        at = origin + offset
                        assert source[at] == " "
                        src.write_text(source[:at] + "@" + source[at+1:])
                        failed = ask(f"reload {revision}", False)
                        assert failed["revision"] == revision
                        assert failed["diagnostics"] == [
                            {"code": "E0001", "start": at, "end": at+1}], failed
                        assert ask("call main")["value"] == 1
                    # Keep the same token count and the body width.
                    width = offset - len("{return ")
                    changed = head + "{" + " "*width + "return 2;" + " "*(512-width) + "}" + tail
                    assert len(source) == len(changed)
                    for value in (1, 2):
                        src.write_text(changed.replace("return 2;", f"return {value};"))
                        result = ask(f"reload {revision}")
                        revision += 1
                        assert result["revision"] == revision
                        assert result["semantic_checked"] == 1 and result["semantic_reused"] == 1
                        assert ask("call main")["value"] == value
                    src.write_text(source)
                    assert ask(f"reload {revision}")["revision"] == revision+1
                    revision += 1

        # Return ranges even when the declaration exceeds a command packet.
        # Reused callers must move with trivia inserted before the callee.
        body = "pub #pure i32 f(){" + " " * 65536 + "return 42;}i32 main(){return f();}"
        src.write_text("module words;" + body)
        with live_session(cli, src) as ask:
            for rev in (1, 2):
                if rev == 2:
                    src.write_text("module words;   " + body)
                    ask("reload 1")
                listing = json.loads(subprocess.check_output([cli, "index", src], timeout=8))
                for symbol in listing["symbols"]:
                    item = ask(f'definition {symbol["name"]} {rev}')
                    assert (item["start"], item["end"]) == (symbol["start"], symbol["end"])
                    assert src.read_bytes()[item["nameStart"]:item["nameEnd"]] == symbol["name"].encode()


def live_generic_trivia(folder):
    """Reuse a whole validated graph, preserving bindings and byte locations."""
    from test_extension_syntax import SOURCE
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp) / "extension.c100"
        src.write_text(SOURCE)

        def hit(rev, text, syntax, semantic):
            src.write_text(text)
            row = ask(f"reload {rev}")
            assert row["revision"] == rev+1 and row["syntax_reused"] == syntax, row
            assert row["semantic_reused"] == row["reused"] == semantic, row
            assert not row["semantic_checked"] and row == ask("status"), row

        def reject(rev, text, code):
            src.write_text(text)
            row = ask(f"reload {rev}", False)
            assert row["revision"] == rev and row["diagnostics"][0]["code"] == code, row
            diagnostic = row["diagnostics"][0]
            cold = subprocess.run([cli, "interpret", src], capture_output=True, env={"PATH": ""}, timeout=10)
            assert cold.returncode == 1 and cold.stderr == (
                f'{code} at [{diagnostic["start"]},{diagnostic["end"]})\n'.encode()), (row, cold)

        with live_session(cli, src) as ask:
            hit(1, "// shift byte offsets\n" + SOURCE, 5, 5)
            assert ask("call main")["value"] == 42
            reject(2, SOURCE + "i32 Ok(i32 n) { return n; }\n", "E0400")
            # The non-trivia bytes agree, but identifier boundaries changed.
            reject(2, SOURCE.replace("i32 main", "i32m ain"), "E0301")
            assert ask("call main")["value"] == 42
            hit(2, SOURCE.replace("r?", "r /* π */ ?").replace("Ok(n)", "Ok (n)"), 5, 5)
            assert ask("call main")["value"] == 42
            src.write_text(SOURCE.replace("-42", "-43"))
            row = ask("reload 3")
            assert row["semantic_checked"] == 5 and not row["syntax_reused"], row
            assert ask("call main")["value"] == 43

        # Two unused templates change syntax counts but have no instance.
        # Trap endpoints include trivia inside an expression and exclude
        # newly inserted trivia before the adjacent semicolon.
        base = """module traps;
T first<T>(T x){return x;}
T second<T>(T x){return x;}
T ratio<T>(T n){return 7/n;}
i32 tick(i32 x) #requires(x>=0){return x+1;}
i32 main(){return ratio::<i32>(0);}
async i32 task(){await yield_now();return main();}
"""
        src.write_text(base)
        moved = ("// π\r\n" + base.replace("7/n;", "7 /* a */ / n /* b */ ;")
                 .replace("x>=0", "x >= 0").replace("return x+1;", "return x  +  1;") + " // trailing")

        def trap(cmd, text, fragment=b"7 /* a */ / n"):
            err = ask(cmd, False)
            lo = text.encode().index(fragment)
            assert (err["trap"], err["start"], err["end"]) == ("T0002", lo, lo+len(fragment)), err

        with live_session(cli, src) as ask:
            assert ask("handle tick")["handle"] == "@1"
            hit(1, moved, 6, 4)
            guard = ask("call tick -1", False)
            assert guard["trap"] == "T0004"
            assert moved.encode()[guard["start"]:guard["end"]] == b"#requires(x >= 0)"
            trap("call main", moved)
            assert ask("start task")["generation"] == 2
            assert ask("poll")["pending"]
            src.write_text(base)
            assert ask("reload 2", False)["error"] == "busy"
            trap("call main", moved)
            trap("drain", moved)
            assert ask("step @1")["value"] == 1
            # An edit stages new displacements before the bad token.
            # Neither those offsets nor the invalid body can survive.
            reject(2, "/* different */" + base.replace("x+1", "x+true"), "E0400")
            reject(2, moved.replace("return x  +  1;", "#prove(false);return x;"), "E0701")
            reject(2, moved + "\n/* incomplete", "E0001")
            reject(2, moved + "\x00", "E0001")
            trap("call main", moved)
            assert ask("step @1")["value"] == 2
            hit(2, moved, 6, 4)
            trap("call main", moved)
            hit(3, base, 6, 4)
            trap("call main", base, b"7/n")
            hit(4, moved, 6, 4)
            src.write_text("/* very long previous prefix */\n" + base.replace("7/n", "8/n"))
            assert ask("reload 5")["semantic_checked"] == 4
            trap("call main", src.read_text(), b"8/n")
            hit(6, "// shorter\n" + base.replace("7/n", "8/n"), 6, 4)
            trap("call main", src.read_text(), b"8/n")
            hit(7, src.read_text().split("\n", 1)[1].replace("8/n", "8 / n"), 6, 4)
            trap("call main", src.read_text(), b"8 / n")

        # 128 changes fit the relocation mailbox. A larger map must
        # take the complete checker path even if all tokens still match.
        def many(count):
            return ("module large;T id<T>(T x){return x;}i32 main(){"
                    + "".join(" "*int(i < count) + "#check(true);" for i in range(129))
                    + "return id::<i32>(42);}")

        src.write_text(many(0))
        with live_session(cli, src) as ask:
            hit(1, many(128), 2, 2)
            src.write_text(many(129))
            row = ask("reload 2")
            assert row["semantic_checked"] == 2 and not row["syntax_reused"], row
            assert ask("call main")["value"] == 42


def live_async_generics(folder):
    """Specialize task bodies without making instances addressable by handle."""
    from test_seed_generics import UNUSED_ASYNC

    cli = folder / "bin/c100"
    base = """module jobs;
async T pause<T>(T x){
    await yield_now();
    return x;
}
async i32 answer(){
    scope {
        auto child=spawn pause::<i32>(40);
        u8 extra=await pause::<u8>(2);
        return await child+cast<i32>(extra);
    }
}
i32 sync(){return 21;}
"""
    changed = base.replace("return x;", "return x+1;")
    fault = base.replace("return x;", "return x/(x-x);")
    with tempfile.TemporaryDirectory(dir=folder) as work:
        root = Path(work)
        src = root / "main.c100"
        src.write_text(UNUSED_ASYNC)
        with live_session(cli, src) as ask:
            assert ask("status")["semantic_checked"] == 1
            assert ask("start dormant", False)["error"] == "unknown function"
            assert ask("call main")["value"] == 42
            src.write_text(UNUSED_ASYNC.replace("return await child;", "return await child+;"))
            assert ask("reload 1", False)["diagnostics"][0]["code"] == "E0100"
            assert ask("call main")["value"] == 42

        src.write_text(base)
        with live_session(cli, src) as ask:
            assert ask("status")["semantic_checked"] == 4
            for cmd in ("handle pause", "start pause", "start @3", "call @4"):
                assert ask(cmd, False)["error"] == "unknown function"
            assert ask("start @1")["pending"]
            assert ask("poll")["slot"] == 1
            src.write_text(changed)
            assert ask("reload 1", False)["error"] == "busy"
            assert ask("call sync")["value"] == 21
            # Both instances run under the same pinned root. Each has a
            # distinct private trace ordinal after the two ordinary bodies.
            for task, slot in ((2, 3), (3, 4), (2, 3), (3, 4)):
                row = ask("poll")
                assert (row["task"], row["slot"], row["function_id"]) == (task, slot, 1), row
            assert ask("drain")["value"] == 42
            assert ask("reload 1")["semantic_checked"] == 4
            assert ask("start answer")["generation"] == 2
            assert ask("drain")["value"] == 44
            for bad, code in (("false", "E0400"), ("missing", "E0301")):
                src.write_text(base.replace("return x;", f"return {bad};"))
                error = ask("reload 2", False)["diagnostics"][0]
                assert error["code"] == code and src.read_bytes()[error["start"]:error["end"]] == bad.encode()
                assert ask("start @1")["generation"] == 2
                assert ask("drain")["value"] == 44
            src.write_text(base.replace("async T", "T").replace("await yield_now();", "")
                           .replace("spawn pause::<i32>(40)", "spawn answer()")
                           .replace("await pause::<u8>(2)", "pause::<u8>(2)"))
            assert ask("reload 2", False)["error"] == "incompatible interface"
            for rev, text in ((2, fault), (3, "/* moved π */\n" + fault)):
                src.write_text(text)
                report = ask(f"reload {rev}")
                assert report["semantic_reused"] == (4 if rev == 3 else 0), report
                assert ask("start @1")["generation"] == rev + 1
                err = ask("drain", False)
                assert (err["trap"], err["slot"], err["pending"]) == ("T0002", 3, False), err
                assert src.read_bytes()[err["start"]:err["end"]] == b"x/(x-x)"
            src.write_text(base.replace("await pause::<u8>(2)", "2"))
            assert ask("reload 4")["semantic_checked"] == 3
            assert ask("start @1")["generation"] == 5
            assert ask("drain")["value"] == 42

        # Source positions for a private task are relative to its definition.
        src.write_text("module app;import lib;async i32 run(){return await lib.pause::<i32>(42);}")
        dep = root / "lib.c100"
        dep.write_text("module lib;pub async T pause<T>(T x){await yield_now();return x;}")
        with live_session(cli, "--project", root) as ask:
            assert ask("start @1")["pending"]
            assert ask("drain")["value"] == 42
            dep.write_text("// π\n" + dep.read_text().replace("return x;", "return x/(x-x);"))
            assert ask("reload 1")["semantic_checked"] == 2
            assert ask("start @1")["generation"] == 2
            err = ask("drain", False)
            assert (err["trap"], err["slot"], err["origin"]) == ("T0002", 2, "lib"), err
            assert dep.read_bytes()[err["start"]:err["end"]] == b"x/(x-x)"
    print("Interpreted async templates passed private slots, rollback, pinned polls and imported traps")


def live_generics(folder, backend=()):
    """Private specializations must track the current, fully checked graph."""
    cli = folder / "bin/c100"
    base = """module generic;
const i32 cap=41;
type Op=fn(i32)->i32 #pure;
T identity<T>(T x){return x;}
#pure i32 plus(i32 n){return n+1;}
#pure i32 next(i32 n){return n+2;}
i32 tick(i32 n){Op f=identity::<Op>(plus);return f(identity::<i32>(n));}
i32 main(){return tick(cap);}
T late<T>(T n){return n;}
"""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root / "main.c100"

        def cold(*flags):
            return subprocess.run([cli, "interpret", *(flags or [src])], env={"PATH": ""},
                                  capture_output=True, timeout=10)

        src.write_text(base)
        with live_session(cli, src, *backend) as ask:
            assert ask("status")["semantic_checked"] == 6
            assert ask("handle tick")["handle"] == "@3"
            assert ask("handle main")["handle"] == "@4"
            for hidden in ("handle identity", "handle late", "call identity 1", "call @5", "step @6",
                           "callers identity", "callers @5", "callers @6"):
                assert ask(hidden, False)["error"] == "unknown function"
            assert not ask("callers plus")["callers"]  # Passed through a generic as a value.
            assert ask("step @3")["value"] == 1 and ask("call main")["value"] == 42
            assert cold().stdout == b"42\n"

            def publish(rev, text, count):
                src.write_text(text)
                row = ask(f"reload {rev}")
                assert row["revision"] == rev+1 and row["semantic_checked"] == count, row
                assert row["semantic_reused"] == row["syntax_reused"] == 0, row
                assert ask("handle tick")["handle"] == "@3"
                assert ask("call @5", False)["error"] == "unknown function"

            # A same-size edit must not leave a stale callback. Add
            # private instances on both sides of the public declarations.
            swap = base.replace("(plus)", "(next)")
            publish(1, swap, 6)
            assert ask("call @4")["value"] == 43 and cold().stdout == b"43\n"
            more = swap.replace("return x;", "return late::<T>(x);")
            publish(2, more, 8)
            assert ask("step tick")["value"] == 3
            assert ask("reload 2", False)["error"] == "stale revision"
            same = ask("reload 3")
            assert same["semantic_reused"] == 8 and same["semantic_checked"] == 0

            for old, new in (
                ("cap=41", "cap=40"),
                ("fn(i32)", "fn(i32 arg)"),
                ("T late<T>(T n)", "T late<T>(T n) #requires(true)"),
                ("T identity<T>", "#pure T identity<T>"),
                ("return n;}", "auto p=alloc(0);free(p);return n;}"),
                ("", "i32 extra(){return 0;}"),
            ):
                src.write_text(more.replace(old, new) if old else more+new)
                assert cold().returncode == 0
                assert ask("reload 4", False)["error"] == "incompatible interface"
                assert ask("call @4")["value"] == 43

            for replacement, code in (("return n+1;", "E0400"), ("#prove(false);return n;", "E0701")):
                src.write_text(more.replace("return n;}", replacement+"}"))
                failed = ask("reload 4", False)
                diag = failed["diagnostics"][0]
                assert failed["revision"] == 4 and diag["code"] == code, failed
                assert cold().stderr == f'{code} at [{diag["start"]},{diag["end"]})\n'.encode()
                assert ask("call @4")["value"] == 43

            trapping = "/* moved π */\n"+more.replace("return n;}", "i32 d=0;auto a=7/(d+0);return n;}")
            publish(4, trapping, 8)
            fault = ask("step @3", False)
            assert fault["trap"] == "T0002"
            assert src.read_bytes()[fault["start"]:fault["end"]] == b"7/(d+0)", fault
            assert cold().stderr == f'T0002 at [{fault["start"]},{fault["end"]})\n'.encode()
            # Drop three instances. A trapped step never advanced state.
            publish(5, base.replace("identity::<i32>(n)", "n"), 5)
            assert ask("step @3")["value"] == 4 and ask("call @4")["value"] == 42

        if not backend:
            # A pending worker and calls dispatched alongside it both use the
            # published bindings until the scheduler releases the snapshot.
            task = "async i32 work(){await yield_now();return tick(cap);}"
            src.write_text(base+task)
            with live_session(cli, src) as ask:
                assert ask("start @5")["pending"] and ask("poll")["pending"]
                src.write_text(swap+task)
                assert ask("reload 1", False)["error"] == "busy"
                assert ask("call @4")["value"] == ask("drain")["value"] == 42
                assert ask("reload 1")["semantic_checked"] == 7
                assert ask("start work")["generation"] == 2 and ask("drain")["value"] == 43

        # Guarded snapshots must replay the proof even for identical
        # source bytes. The proof selector refers to a real declaration.
        example = Path(__file__).resolve().parents[1]/"examples/midpoint.c100"
        src.write_text(example.read_text()+"T helper<T>(T x){return x;}"
                       "i32 tick(i32 n){return helper::<i32>(n+1);}")
        proof = root / "required.cert"
        subprocess.run([cli, "prove", src, "--certify", "midpoint", "-o", proof],
                       check=True, timeout=10)
        with live_session(cli, src, "--require-cert", "midpoint@ordered-quotient-v1", proof, *backend) as ask:
            report = ask("reload 1")
            assert report["semantic_checked"] == 4 and report["semantic_reused"] == 0
            proof.write_bytes(proof.read_bytes()[:-1])
            assert ask("reload 2", False)["diagnostics"][0]["code"] == "E0700"
            if not backend:
                # A trivia-only edit must not mask bad evidence.
                src.write_text("// moved\n" + src.read_text())
                assert ask("reload 2", False)["diagnostics"][0]["code"] == "E0700"
            assert ask("call tick 41")["value"] == 42

        # A module containing only a public template has no handles.
        # Check through its EOF, even when it follows the final root body.
        dep = root / "dep.c100"
        leaf = "module dep;pub T add<T>(T x){return x+1;}"
        src.write_text("module app;import dep;i32 main(){return dep.add::<i32>(41);}")
        dep.write_text(leaf)
        pins = root / "pins"
        args = ["--project", root, "--locked", pins]

        def lock():
            fresh = root / "fresh"
            subprocess.run([cli, "lock", "--project", root, "--entry", "-o", fresh],
                           check=True, timeout=10)
            pins.mkdir(exist_ok=True)
            (fresh / "main.c100.lock").replace(pins / "main.c100.lock")
            fresh.rmdir()

        lock()
        with live_session(cli, *args, *backend) as ask:
            assert ask("call @1")["value"] == 42 and cold(*args).stdout == b"42\n"
            assert ask("handle add", False)["error"] == "unknown function"
            assert ask("call @2", False)["error"] == "unknown function"
            dep.write_text("/* shifted */\n"+leaf.replace("x+1", "x/(x-41)"))
            assert ask("reload 1", False)["diagnostics"][0]["code"] == "E0304"
            assert ask("call main")["value"] == 42
            lock()
            assert ask("reload 1")["semantic_checked"] == 2
            trap = ask("call main", False)
            assert trap["origin"] == "dep" and trap["trap"] == "T0002", trap
            assert dep.read_bytes()[trap["start"]:trap["end"]] == b"x/(x-41)"
            assert cold(*args).stderr == f'T0002 at [{trap["start"]},{trap["end"]})\n'.encode()
            dep.write_text(leaf+"const i32 other=0;")
            lock()
            assert ask("reload 2", False)["error"] == "incompatible interface"
            assert ask("call main", False) == trap
            dep.write_text(leaf.replace("x+1", "x+2"))
            lock()
            assert ask("reload 2")["revision"] == 3 and ask("call @1")["value"] == 43
    mode = "native" if backend else "interpreted"
    print(f"Live {mode} generic snapshots passed private calls, full checks and project locks")


def live_captures(folder):
    """Lambdas stay internal to a checked image, even across poll boundaries."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root / "main.c100"
        sync = """type Read=fn_ref()->i32;
i32 invoke(Read f){return f();}
i32 tick(i32 x){auto f=fn[x]()->i32{return x+1;};return f();}
i32 shared(i32 x){
    i32 y=1;auto f=fn[x,&y]()->i32{return x+y;};
    x=0;auto copy=f;
    i32 value=invoke(borrow_fn(copy)); y=0; return value;
}
i32 tail(){return 3;}
"""
        src.write_text(CAPTURE_ROWS + sync)
        with live_session(cli, src) as ask:
            assert ask("handle answer")["handle"] == "@1"
            assert ask("handle tick")["handle"] == "@3"
            assert ask("handle tail")["handle"] == "@5"
            for hidden in ("handle f", "call @6", "call invoke 0"):
                ask(hidden, False)
            assert ask("start @1")["generation"] == 1
            assert ask("poll")["pending"]
            changed = (CAPTURE_ROWS + sync).replace("5,42", "5,43").replace(
                "return x+1;", "return fn[&x]()->i32{return x+1;}();")
            src.write_text(changed)
            assert ask("reload 1", False)["error"] == "busy"
            assert ask("step @3")["value"] == 1
            assert ask("call shared 41")["value"] == 42
            assert ask("drain")["value"] == 42
            report = ask("reload 1")
            assert report["revision"] == 2 and report["semantic_checked"] == 5
            assert ask("call @5")["value"] == 3
            for bad, code in (
                (changed.replace("x=0;auto", "y=0;auto"), "E0500"),
                (changed.replace("fn[a]", "fn[&a]").replace("a[1][2]=9;", ""), "E0500"),
                (changed.replace("return a[1][2]", "await yield_now();return a[1][2]"), "E0400"),
                (changed.replace("return a[1][2]", "#prove(false);return a[1][2]"), "E0701"),
                (changed.replace("return x+y;", "auto p=&x;*p=0;return *p+y;"), "E0400"),
                (changed.replace("fn[x,&y]", "fn[x,&]"), "E0700"),
                (changed.replace("fn[x,&y]", "fn[x,&x]"), "E0302"),
            ):
                src.write_text(bad)
                failed = ask("reload 2", False)
                assert failed["revision"] == 2 and failed["diagnostics"][0]["code"] == code, failed
            assert ask("start @1")["generation"] == 2 and ask("drain")["value"] == 43
            trap = changed.replace("a[1][2];", "a[1][2]/0;")
            src.write_text(trap)
            assert ask("reload 2")["revision"] == 3
            assert ask("start @1")["pending"] and ask("poll")["pending"]
            assert ask("step @3")["value"] == 2
            err = ask("drain", False)
            assert err["trap"] == "T0002" and not err["pending"]
            assert trap[err["start"]:err["end"]] == "a[1][2]/0", err
            assert ask("step tick")["value"] == 3
            src.write_text(changed.replace("return x+y;", "auto p=&x;return *p+y;"))
            assert ask("reload 3")["revision"] == 4
            assert ask("call shared 41")["value"] == 42

        # A same-size edit must rebuild the hidden closure and all edges,
        # including inferred effects. Only top-level functions count.
        code = "module hot;" + sync
        src.write_text(code)
        with live_session(cli, src) as ask:
            src.write_text(code.replace("x+1", "x+2"))
            report = ask("reload 1")
            assert report["semantic_checked"] == 4 and report["semantic_reused"] == 0
            src.write_text(code.replace("return x+1;", "auto a=[x];auto v=view_mut(a,0,1);return v[0]+1;"))
            assert ask("reload 2", False)["error"] == "incompatible interface"
            assert ask("step @2")["value"] == 2

        # The worker retains its original evidence while pending. A
        # byte-identical reload must replay it again after completion.
        midpoint = Path(__file__).resolve().parents[1]/"examples/midpoint.c100"
        src.write_text(midpoint.read_text() + CAPTURE_ROWS.split(";", 1)[1] +
                       "i32 owned(){auto p=alloc(42);i32 n=*p;free(p);return n;}")
        proof = root / "required.cert"
        subprocess.run([cli,"prove",src,"--certify","midpoint","-o",proof], check=True, timeout=10)
        with live_session(cli, src,"--require-cert","midpoint@ordered-quotient-v1",proof) as ask:
            assert ask("start answer")["pending"] and ask("poll")["pending"]
            proof.write_bytes(proof.read_bytes()[:-1])
            assert ask("reload 1", False)["error"] == "busy"
            assert ask("drain")["value"] == 42
            assert ask("reload 1", False)["diagnostics"][0]["code"] == "E0700"
            assert ask("call owned")["value"] == 42
            assert ask("start answer")["generation"] == 1 and ask("drain")["value"] == 42

        src.write_text("module app; import dep; i32 main(){return dep.add(41);}")
        dep = root / "dep.c100"
        dep.write_text("module dep;pub i32 add(i32 x){return fn[&x]()->i32{return x+1;}();}")
        pins = root / "pins"
        subprocess.run([cli,"lock","--project",root,"--entry","-o",pins], check=True, timeout=10)
        with live_session(cli, "--project",root,"--locked",pins) as ask:
            assert ask("call @1")["value"] == 42
            ask("call @2",False)
            dep.write_text(dep.read_text().replace("+1","+2"))
            assert ask("reload 1", False)["diagnostics"][0]["code"] == "E0304"
            assert ask("call @1")["value"] == 42

    print("Live interpreted captures passed stable slots, loans, suspended frames, effects and rollback")


def live_async(folder):
    """A pending root pins a checked image and one running scheduler."""
    cli = folder / "bin/c100"
    examples = Path(__file__).resolve().parents[1] / "examples"
    offline = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
    base = (examples / "async.c100").read_text() + """
i32 tick(i32 n){return n+1;}
i32 fail(i32 n){return n/0;}
i32 sync(){return 7;}
"""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root / "main.c100"
        body = "async i32 job(){await yield_now();return 42;}"
        src.write_text("module grow;" + body)
        with live_session(cli, src) as ask:
            assert ask("start job")["function_id"] == 1
            item = ask("definition @1 1")
            assert item["pending"] and item["async"] and item["arity"] == 0
            empty = ask("callers job 1")
            assert empty["pending"] and empty["callers"] == []
            assert src.read_bytes()[item["start"]:item["end"]] == body.encode()
            src.write_text("module grow;async i32 earlier(){return 41;}" + body)
            assert ask("extend 1", False)["error"] == "busy"
            assert ask("drain")["value"] == 42
            assert ask("extend 1")["revision"] == 2
            for num, name, value in ((1, "job", 42), (2, "earlier", 41)):
                assert ask("handle " + name)["handle"] == f"@{num}"
                pending = ask(f"start @{num}")
                assert pending["slot"] == pending["function_id"] == num, pending
                assert ask("drain")["value"] == value
        src.write_text(base)
        with subprocess.Popen([cli, "live", src], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env=offline, text=True) as proc:
            def query(cmd=None, ok=True):
                if cmd is not None:
                    print(cmd, file=proc.stdin, flush=True)
                data = proc.stdout.readline()
                assert data, (cmd, proc.poll())
                result = json.loads(data)
                assert result["ok"] == ok, (cmd, result)
                return result

            try:
                assert query()["revision"] == 1
                handle = query("handle answer")["handle"]
                assert handle == "@2"
                for bad in ("start identity", "start sync", "start @0", "start", "start answer 1",
                            "start answer --input-hex", "start answer --input-hex 4",
                            "start answer --input-hex 41zz", "start answer --input-hex 00 00",
                            "step identity", "call "+handle, "poll", "drain"):
                    assert query(bad, False)["revision"] == 1
                assert query("step tick")["value"] == 1
                assert query("start "+handle)["task"] == 0
                trace = [query("poll")]
                edited = base.replace("return a + b;", "return a + b + 1;")
                src.write_text(edited)
                for cmd in ("reload 1", "start answer", "start @1"):
                    busy = query(cmd, False)
                    assert busy["error"] == "busy" and busy["pending"], busy
                    assert busy["revision"] == busy["generation"] == busy["task"] == 1
                for cmd in ("call answer", "poll extra", "drain extra", "quit extra"):
                    assert query(cmd, False)["pending"]
                assert query("step tick")["value"] == 2
                assert query("step fail", False)["trap"] == "T0002"
                assert query("call sync")["value"] == 7
                assert query("status")["task"] == 1
                while trace[-1]["pending"]:
                    assert len(trace) < 10
                    trace.append(query("poll"))
                # Same dispatch sequence as the hosted tools/test_async.py.
                assert [(e["task"], e["slot"], e["clock"]) for e in trace] == [
                    (1, 2, 0), (2, 1, 0), (3, 1, 0), (2, 1, 0), (3, 1, 0),
                    (2, 1, 1), (1, 2, 1), (3, 1, 3), (1, 2, 3)]
                assert trace[-1]["value"] == 42
                assert query("drain", False)["error"] == "no async run"
                assert query("reload 1")["revision"] == 2
                for broken in (edited.replace("i32 sync()", "async i32 sync()"),
                               edited.replace("return a + b + 1;", "return false;"),
                               edited.replace("return a + b + 1;", "#prove(false);return a;"),
                               edited.replace("u32 a = await left;", "u32 a = 0;")):
                    src.write_text(broken)
                    assert query("reload 2", False)["revision"] == 2
                    assert query("start "+handle)["generation"] == 2
                    assert query("drain")["value"] == 43
                trap = edited.replace("a + b + 1", "a / 0")
                src.write_text(trap)
                assert query("reload 2")["revision"] == 3
                assert query("start answer")["pending"]
                assert query("poll")["pending"]
                assert query("step tick")["value"] == 3
                err = query("drain", False)
                at = trap.index("a / 0")
                assert (err["pending"], err["trap"], err["start"], err["end"]) == (
                    False, "T0002", at, at+5), err
                assert query("step tick")["value"] == 4
                assert query("start answer")["pending"]
                assert query("poll")["pending"]
                print("quit", file=proc.stdin, flush=True)
                assert proc.wait(timeout=10) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.stdin.close()
                    proc.kill()

        def batch(args, commands):
            out = subprocess.run([cli, "live", *args], text=True, input=commands,
                                 capture_output=True, env=offline, timeout=20)
            assert out.returncode == 0 and not out.stderr, out
            return [json.loads(line) for line in out.stdout.splitlines()]

        # Exercise both sides of the buffered input handoff. Cancellation
        # must leave byte zero, byte 255 and EOF distinguishable. A large
        # function table must never initialize scheduler or tracing fields.
        src.write_text((examples / "cancel.c100").read_text() +
                       "".join(f"i32 f{i}(){{return {i};}}\n" for i in range(1100)))
        rows = batch([src], "start race --input-hex 00\npoll\n"+"x"*9000+"\n"
                     "call f1099\ndrain\nstart race --input-hex FF"+"00"*5000+
                     "\ndrain\nstart race\ndrain\ncall f1099\nstart race\npoll\n")
        assert len(rows) == 13, rows
        assert rows[2]["pending"] and rows[3]["pending"] and not rows[3]["ok"]
        assert [r["value"] for r in rows if "value" in r] == [1099, 0, 255, -1, 1099], rows
        assert rows[-1]["pending"]

        # A full job table must trap on the next constructor. The worker
        # and all suspended frames disappear before the next command.
        src.write_text("module recurse;async i32 recursion(){return await recursion();}"
                       "async i32 ok(){return 42;}")
        rows = batch([src], "start recursion\ndrain\nstart ok\ndrain\nquit\n")
        assert rows[2]["trap"] == "T0007" and rows[2]["task"] == 4096 and not rows[2]["pending"]
        assert (rows[2]["start"], rows[2]["end"]) == (15, 63)
        assert rows[4]["task"] == 1 and rows[4]["value"] == 42

        # Project calls use root handles and report dependency-local spans.
        src.write_text("module app;import lib;async i32 root(){return await lib.run();}")
        lib = "module lib;pub async i32 run(){await yield_now();return 2/0;}"
        (root / "lib.c100").write_text(lib)
        rows = batch(["--project", root], "start run\nstart root\npoll\ndrain\nquit\n")
        assert not rows[1]["ok"] and rows[2]["pending"] and rows[3]["pending"]
        err = rows[4]
        at = lib.index("2/0")
        assert (err["pending"], err["origin"], err["trap"], err["start"], err["end"]) == (
            False, "lib", "T0002", at, at+3), err

        # A callback can cross suspension and invoke an imported constructor
        # inside the guest. Only declared root functions have command handles.
        base = """module app;import lib;
type Job=async fn()->i32;
Job choose(bool local){if(local){return answer;}return lib.other;}
async i32 answer(){
    async fn()->i32 target=choose(false);
    await yield_now();
    return await target();
}
i32 sync(){return 42;}
i32 extra(async fn(i32)->i32 step){return 0;}
"""
        src.write_text(base)
        dep = root / "lib.c100"
        dep.write_text("module lib;pub async i32 other(){return 41;}")
        with live_session(cli, "--project", root) as ask:
            assert ask("call choose true")["handle"] == ask("handle answer")["handle"] == "@2"
            for cmd in ("call choose false", "handle other", "start @5", "call extra @2", "call extra 2"):
                assert "handle" not in ask(cmd, False)
            assert ask("start @2")["pending"]
            assert ask("poll")["pending"]
            assert ask("call choose true")["handle"] == "@2"
            assert ask("call choose false", False)["pending"]
            assert ask("drain")["value"] == 41
            # Keep all existing handles when a helper is inserted before
            # the factory, including an async result chosen after the edit.
            edited = base.replace("Job choose", "async i32 next(){return 42;} Job choose")
            edited = edited.replace("return lib.other;", "return next;")
            src.write_text(edited)
            assert ask("extend 1")["revision"] == 2
            assert ask("call @1 true")["handle"] == "@2"
            assert ask("call @1 false")["handle"] == ask("handle next")["handle"] == "@5"
            for bad in (edited.replace("return next;", "return sync;"),
                        edited.replace("async fn()->i32 target", "fn()->i32 target"),
                        edited.replace("return await target();", "auto t=target();return 0;"),
                        edited.replace("await yield_now();", "#prove(false);")):
                src.write_text(bad)
                assert ask("reload 2", False)["diagnostics"]
                assert ask("call @1 false")["handle"] == "@5"
                assert ask("start @2")["generation"] == 2
                assert ask("drain")["value"] == 42

        # Preconditions apply to the cold indirect call, before a later
        # statement or suspension can change the first reported trap.
        src.write_text("""module guarded;
type Step=async fn(i32 x)->i32 #requires(x>0);
async i32 worker(i32 x) #requires(x>0){return x;}
async i32 answer(){Step f=worker;auto t=f(0);#check(false);return await t;}
""")
        with live_session(cli, src) as ask:
            assert ask("start answer")["pending"]
            trap = ask("drain", False)
            assert trap["trap"] == "T0004" and not trap["pending"], trap
    print("Standalone async live passed FIFO, cancellation, callback handles, isolation and publication")


def guarded_project(folder, backend):
    """Replay a dependency bundle in the candidate, against the current graph."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        root = work / "source $ project"
        root.mkdir()
        entry = root / "main.c100"
        helper = root / "helper.c100"
        proof = work / "proof $ file"
        pins = work / "pins"
        lock = pins / "main.c100.lock"
        body = """module demo;
import helper;
#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) #ensures(a<=result && result<=b){
    return helper.half(a,b);
}
i32 tick(i32 n){return n+1;}
i32 main(){return cast<i32>(midpoint(40,44));}
"""
        leaf = ("module helper;pub #pure u32 half(u32 a,u32 b) #requires(a<=b)"
                " #ensures(a<=result&&result<=b){return a+(b-a)/2;}")
        project = ["--project", root]
        guard = ["--require-cert", "midpoint@ordered-calls-v1", proof]
        certify = [cli, "prove", entry, "--certify", "midpoint", "-o", proof]

        def refresh():
            fresh = work / "fresh"
            subprocess.run([cli, "lock", *project, "--entry", "-o", fresh], check=True, timeout=10)
            pins.mkdir(exist_ok=True)
            (fresh / lock.name).replace(lock)
            fresh.rmdir()

        for locked in ([], ["--locked", pins]):
            entry.write_text(body)
            helper.write_text(leaf)
            refresh()
            subprocess.run(certify, check=True, timeout=10)
            good = proof.read_bytes()
            assert b"rule ordered-calls-v1" in good and b"module helper" in good
            flags = [*backend, *guard] if not locked else [*guard, *locked, *backend]
            check = [cli, "check", *project, "--entry", *locked, *guard]
            subprocess.run(check, check=True, timeout=10)
            for name in ("midpoint@ordered-quotient-v1", "half"):
                # A helper in the dependency graph is not a root selector.
                result = subprocess.run([cli, "live", *project, *backend, *locked,
                                         "--require-cert", name, proof], input=b"",
                                        capture_output=True, timeout=10)
                assert result.returncode == 1, result
                reply = json.loads(result.stdout)
                assert reply["revision"] == 0 and reply["diagnostics"][0]["code"] == "E0700"
            with live_session(cli, *project, *flags) as ask:
                def refuse(code):
                    result = ask("reload 1", False)
                    assert result["revision"] == 1 and result["diagnostics"][0]["code"] == code, result
                    assert ask("call @1 40 44")["value"] == 42
                    return result["diagnostics"][0]

                def regular(code):
                    d = refuse(code)
                    reference = subprocess.run(check, capture_output=True, timeout=10)
                    expected = f"{code} at [{d['start']},{d['end']})".encode()
                    assert reference.returncode == 1 and expected in reference.stderr, reference

                assert ask("step tick")["value"] == 1
                assert ask("call midpoint 44 40", False)["trap"] == "T0004"
                for bad in (good[:-1], good+b"\n", b"x"*8193):
                    proof.write_bytes(bad)
                    refuse("E0700")
                proof.unlink()
                refuse("E0700")
                copy = work / "proof-copy"
                copy.write_bytes(good)
                proof.symlink_to(copy)
                refuse("E0700")
                copy.replace(proof)
                helper.write_text(leaf.replace("/2", "/3"))
                if locked:
                    regular("E0304")
                    refresh()
                # A freshly pinned dependency still needs fresh evidence.
                regular("E0700")
                subprocess.run(certify, check=True, timeout=10)
                subprocess.run(check, check=True, timeout=10)
                patch = ask("reload 1")
                assert patch["revision"] == 2 and patch["semantic_checked"] == 4, patch
                if backend:
                    assert patch["native_emitted"] == 1 and patch["native_reused"] == 3, patch
                assert ask("call main")["value"] == 41 and ask("step tick")["value"] == 2
                # A valid but differently derived proof cannot change a pinned rule.
                entry.write_text(body.replace("helper.half(a,b)", "a+(b-a)/2"))
                subprocess.run(certify, check=True, timeout=10)
                subprocess.run([*check[:-2], "midpoint", proof], check=True, timeout=10)
                failed = ask("reload 2", False)
                assert failed["revision"] == 2 and failed["diagnostics"][0]["code"] == "E0700"
                assert ask("call main")["value"] == 41


def floating_project_reuse(folder, backend=(), guarded=False):
    """Move IEEE literal limbs, qualified constants and forward calls independently."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        entry, dep, config = (root / f"{n}.c100" for n in ("main", "dep", "config"))
        source = """module app; import dep; import config;
i32 pad(){return 1;}
f32 tiny(){return dep.bits();}
f64 exact(){return config.up;}
f64 zero(){return dep.zero();}
i32 trap(){return cast<i32>(dep.large());}
i32 main(){return cast<i32>(dep.number());}
"""
        other = """module dep;
pub f64 number(){return 42;}
pub f64 zero(){return -0.0;}
pub f32 bits(){return 1.401298464324817e-45;}
pub f64 large(){return 1e400;}
"""
        fixed = "module config; pub const f64 up=1.0000000000000002;"
        flags = []
        if guarded:
            proof = root / "quotient.cert"
            source += ("#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
                       "#ensures(a<=result && result<=b){return a+(b-a)/2;}")
            flags = ["--require-cert", "midpoint@ordered-quotient-v1", proof]
        entry.write_text(source)
        dep.write_text(other)
        config.write_text(fixed)
        if guarded:
            subprocess.run([cli, "prove", entry, "--certify", "midpoint", "-o", proof],
                           check=True, timeout=10, stdout=subprocess.DEVNULL)
            good = proof.read_bytes()
        checked = 2 if guarded else 1
        with live_session(cli, "--project", root, *flags, *backend) as ask:
            handle = ask("handle exact")["handle"]
            for rev, expr in enumerate(("1+1", "1+1", "1", "(1)", "(1)"), 1):
                text = source.replace("return 1;", f"return {expr};")
                if rev == 3:
                    text = text.replace("return 1;", "{}"*2048+"return 1;")
                lib = other.replace("return 42;", "return 42.0+0.5;") if 2 <= rev <= 4 else other
                entry.write_text(text)
                dep.write_text(lib)
                if guarded:
                    proof.write_bytes(good[:-1] + b"!")
                    bad = ask(f"reload {rev}", False)
                    assert bad["revision"] == rev and bad["diagnostics"][0]["code"] == "E0700", bad
                    assert ask(f"call {handle} --bits")["result_bits"] == "3ff0000000000001"
                    proof.write_bytes(good)
                row = ask(f"reload {rev}")
                assert row["semantic_checked"] == checked and row["semantic_reused"] == 9, row
                if backend:
                    assert row["native_emitted"] == 1 and row["native_reused"] == (10 if guarded else 9), row
                calls = ["call tiny --bits", "call zero --bits", "call exact --bits", "call main"]
                with live_session(cli, "--project", root, *flags) as cold:
                    for cmd, result in zip(calls, ("00000001", "8000000000000000", "3ff0000000000001", 42)):
                        got = ask(cmd)
                        assert got == {**cold(cmd), "revision":rev+1}, got
                        assert got.get("result_bits", got.get("value")) == result, got
                    fault = ask("call trap", False)
                    assert fault == {**cold("call trap", False), "revision":rev+1}, fault
                    assert fault["trap"] == "T0009" and text[fault["start"]:fault["end"]] == "cast<i32>(dep.large())"
                dep.write_text(lib.replace("return -0.0;", "return missing;"))
                rejected = ask(f"reload {rev+1}", False)
                assert rejected["revision"] == rev+1 and rejected["diagnostics"][0]["code"] == "E0301"
                assert ask(f"call {handle} --bits")["result_bits"] == "3ff0000000000001"
                dep.write_text(lib)
            config.write_text(fixed.replace("1.0000000000000002", "-0.0"))
            reset = ask(f"reload {rev+1}", False)
            assert reset["error"] == "incompatible interface" and reset["revision"] == rev+1, reset
            assert ask(f"call {handle} --bits")["result_bits"] == "3ff0000000000001"
            config.write_text(fixed)
            entry.write_text(source)
            final = ask(f"reload {rev+1}")
            assert final["semantic_checked"] == checked and final["semantic_reused"] == 9, final
            if guarded:
                # A new quotient cannot borrow the original evidence.
                entry.write_text(source.replace("(b-a)/2", "(b-a)/3"))
                failed = ask(f"reload {rev+2}", False)
                assert failed["revision"] == rev+2 and failed["diagnostics"][0]["code"] == "E0700", failed
                assert ask("call midpoint 40 44")["value"] == 42
                assert ask("call zero --bits")["result_bits"] == "8000000000000000"


def project_source_words(folder, backend=()):
    """Compare large bodies on either side of a logical module boundary."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        project = Path(tmp)
        entry, dep = project / "main.c100", project / "dep.c100"
        head = "module app; import dep; i32 main(){return dep.value();"
        entry.write_text(head + " " * 512 + "}")
        prefix = "module dep; pub i32 value()"
        body = "{return 1;" + " " * 768 + "}"
        dep.write_text(prefix + body)
        with live_session(cli, "--project", project, *backend) as ask:
            assert ask("call main")["value"] == 1
            revision = 1
            for lane in range(8):
                # Shift the module separator while preserving both bodies.
                entry.write_text(" " * (lane+1) + head + " " * 512 + "}")
                for digit in ("2", "x", "1"):
                    # Keep the length fixed and put the change in a full block.
                    at = 256 + lane*33
                    changed = "{" + " " * (at-8) + "return " + digit + ";"
                    changed += " " * (len(body)-len(changed)-1) + "}"
                    dep.write_text(prefix + changed)
                    if digit == "x":
                        fail = ask(f"reload {revision}", False)
                        assert fail["revision"] == revision and fail["diagnostics"][0]["code"] == "E0301", fail
                        assert ask("call main")["value"] == 2
                        continue
                    row = ask(f"reload {revision}")
                    revision += 1
                    assert row["revision"] == revision, row
                    assert (row["semantic_checked"], row["semantic_reused"]) == (1, 1), row
                    assert ask("call main")["value"] == int(digit)


def project_local_types(folder, backend=()):
    """Re-evaluate each module's type declarations after every edit."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        (root / "main.c100").write_text("module app; import mid; i32 main(){return mid.answer();}")
        dep = root / "mid.c100"
        (root / "leaf.c100").write_text("module leaf; pub type Count=i32;")
        head = "module mid; import leaf; "
        plain = head + "pub leaf.Count answer(){return 42;}"
        typed = head + "type N=leaf.Count; pub leaf.Count answer(){N x=43;return x;}"
        invalid = head + "type P=R;struct R{P self;}; pub leaf.Count answer(){return 44;}"
        for initial, other, value in ((plain, typed, 42), (typed, plain, 43)):
            dep.write_text(initial)
            with live_session(cli, "--project", root, *backend) as ask:
                assert ask("call main")["value"] == value
                for revision in (1, 2):
                    dep.write_text(invalid)
                    row = ask(f"reload {revision}", False)
                    # Live reload diagnostics use the concatenated graph offset.
                    start = len((root / "main.c100").read_bytes()) + 1 + len(head)
                    assert row["diagnostics"] == [
                        {"code": "E0400", "start": start, "end": start + len("type P=R;")}], row
                    assert row["revision"] == revision and ask("call main")["value"] == value
                    dep.write_text(other)
                    row = ask(f"reload {revision}", False)
                    assert row["error"] == "incompatible interface" and not row["diagnostics"], row
                    assert row["revision"] == revision and ask("call main")["value"] == value
                    dep.write_text(initial.replace(str(value), str(value + 1)))
                    initial = dep.read_text()
                    value += 1
                    assert ask(f"reload {revision}")["revision"] == revision + 1
                    assert ask("call main")["value"] == value


def project_column_moves(folder, backend=()):
    """Relocate checked imports across short circuits, casts, guards and calls."""
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        entry = root / "main.c100"
        dep = root / "dep.c100"
        leaf = root / "leaf.c100"
        cli = folder / "bin/c100"
        base = ("module app; import dep; i32 pad(){return 1;} "
                "i32 go(i32 n){return dep.use(n)+pad();} i32 main(){return go(2);}")
        source = ("module dep; import leaf; pub i32 use(i32 n){"
                  "if(n==0||8/n>4){return 0;} #check(n!=3);"
                  "return leaf.sum(cast<u8>(n));}")
        dep.write_text(source)
        leaf.write_text("module leaf; pub i32 sum(u8 x){return cast<i32>(x)+39;}")
        entry.write_text(base)
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 42
            for rev, (expr, value) in enumerate((("1+2", 3), ("1", 1), ("(1)", 1),
                                                 ("1+2+3", 6), ("2", 2)), 1):
                entry.write_text(base.replace("return 1;", f"return {expr};"))
                row = ask(f"reload {rev}")
                assert row["revision"] == rev+1 and row["semantic_checked"] == 1, row
                assert row["semantic_reused"] == row["reused"] == 4, row
                assert ask("call main")["value"] == 41+value
                assert ask("call go 0")["value"] == value
                assert ask("call go 1")["value"] == value
                trap = ask("call go 3", False)
                assert trap["origin"] == "dep" and trap["trap"] == "T0003", trap
                assert source[trap["start"]:trap["end"]] == "#check(n!=3);", trap
                dep.write_text(source.replace("leaf.sum", "leaf.missing"))
                refused = ask(f"reload {rev+1}", False)
                assert refused["revision"] == rev+1 and refused["diagnostics"][0]["code"] == "E0301"
                assert ask("call main")["value"] == 41+value
                dep.write_text(source)


def scalar_project_reuse(folder, backend=()):
    """Relocate unchanged scalar callers through both root and dependency edits."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        project = Path(tmp)
        entry = project / "main.c100"
        helper = project / "helper.c100"
        leaf = project / "leaf.c100"
        settings = project / "settings.c100"
        pins = project / "pins"
        pins.mkdir()
        pin = pins / "main.c100.lock"
        base = """module app; import helper; import settings;
i32 bump(i32 n){return n+1;}
i32 go(i32 n){return helper.next(bump(n))+settings.bias;}
i32 main(){return go(39);}
"""
        other = "module leaf; pub i32 plus(i32 n){return n+1;}"
        config = "module settings; pub const i32 bias=1;"
        entry.write_text(base)
        helper.write_text("module helper; import leaf; pub i32 next(i32 n){return leaf.plus(n);}")
        leaf.write_text(other)
        settings.write_text(config)
        env = {"PATH": ""}
        args = [cli, "live", "--project", project, "--locked", pins, *backend]

        def update():
            pin.write_bytes(subprocess.check_output(
                ["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                 "lock", cli.with_name("c100-ir"), project, folder], env=env))

        update()
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, env=env) as proc:
            def ask(line=None, ok=True):
                if line:
                    print(line, file=proc.stdin, flush=True)
                row = json.loads(proc.stdout.readline())
                assert row["ok"] is ok, (line, row)
                return row

            def commit(rev, checked, expected):
                row = ask(f"reload {rev}")
                assert row["revision"] == rev+1 and row["semantic_checked"] == checked, row
                assert row["semantic_reused"] == row["reused"] == 5-checked, row
                if backend:
                    assert row["native_emitted"] + row["native_reused"] == 5
                assert ask("call @3")["value"] == expected
                # A fresh process parses the same graph without any prior declarations.
                cold = subprocess.check_output(args[:6], input="call main\nquit\n", text=True, env=env, timeout=10)
                assert json.loads(cold.splitlines()[1])["value"] == expected

            try:
                assert ask()["semantic_checked"] == 5
                assert ask("call main")["value"] == 42
                assert ask("step bump")["value"] == 1
                # The new root body moves both an unchanged direct caller
                # and every imported declaration to different token IDs.
                shifted = base.replace("n+1", "n+1+1")
                entry.write_text(shifted)
                commit(1, 1, 43)
                entry.write_text(shifted.replace("n+1+1", "n+missing"))
                assert ask("reload 2", False)["revision"] == 2
                assert ask("step @1")["value"] == 3
                entry.write_text(shifted)
                # Change a leaf before the trailing constants-only module.
                # The caller and constant now have different displacements.
                newer = other.replace("n+1", "n+1+2")
                leaf.write_text(newer)
                assert ask("reload 2", False)["diagnostics"][0]["code"] == "E0304"
                assert ask("call main")["value"] == 43
                update()
                commit(2, 1, 45)
                commit(3, 0, 45)
                # Even with a fresh valid pin, immutable input changes
                # cannot be published under the old graph's interface.
                for path, text in [(settings, config.replace("=1", "=2")),
                                   (leaf, newer.replace("i32 n", "i32 x").replace("n+1", "x+1")),
                                   (entry, shifted.replace("import helper; import settings;",
                                                           "import settings; import helper;"))]:
                    saved = path.read_text()
                    path.write_text(text)
                    update()
                    refused = ask("reload 4", False)
                    assert refused["revision"] == 4 and "incompatible interface" in refused["error"], refused
                    assert ask("call main")["value"] == 45
                    path.write_text(saved)
                trap = other.replace("n+1", "1/(n-41)")
                leaf.write_text(trap)
                update()
                assert ask("reload 4")["semantic_checked"] == 1
                entry.write_text("/* relocated */\n"+shifted)
                assert ask("reload 5")["semantic_reused"] == 5
                failed = ask("call main", False)
                assert failed["origin"] == "leaf" and failed["trap"] == "T0002"
                assert trap[failed["start"]:failed["end"]] == "1/(n-41)"
                # A proof in a previously scalar body disables reuse on
                # both transitions and restores it only on another hit.
                leaf.write_text(newer)
                update()
                entry.write_text(shifted.replace("return n+1+1;", "#prove(true);return n+1+1;"))
                commit(6, 5, 45)
                entry.write_text(shifted)
                commit(7, 5, 45)
                commit(8, 0, 45)
                print("quit", file=proc.stdin, flush=True)
                assert proc.wait(timeout=10) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()


def large_project_scopes(folder, backend=()):
    """Separate the current module index from sibling and private names."""
    cli = folder / "bin/c100"
    # All three large modules declare both names. They share bucket
    # 11033 under the live hash before adding the module ID.
    padding = "".join(f"i32 p{i}(i32 n){{return n+1;}}" for i in range(80))
    app = """module app; import left; import right;
i32 f190(){return 1;}
i32 f4601(){return 2;}
i32 main(){return f190()+f4601()+left.answer()+right.answer();}
""" + padding
    library = """module left;
i32 f190(){return 10;}
i32 f4601(){return 3;}
pub i32 answer(){return f190()+f4601();}
""" + padding
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        entry, left, right = (root/(name+".c100") for name in ("main", "left", "right"))
        entry.write_text(app)
        left.write_text(library)
        # The right module sees both a large sibling whose body comes
        # later in this pass and a small import with no scope index.
        (root / "tiny.c100").write_text("module tiny; pub i32 answer(){return 0;}")
        sibling = library.replace("module left;", "module right; import left; import tiny;")
        sibling = sibling.replace("10;", "23;").replace("f4601();", "f4601()+tiny.answer()*left.answer();")
        right.write_text(sibling)
        args = [cli, "live", "--project", root]
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 42
            patch = library.replace("return 10", "return 10+1")
            left.write_text(patch)
            row = ask("reload 1")
            assert row["semantic_checked"] == 1 and row["semantic_reused"] == 249, row
            assert ask("call main")["value"] == 43
            for path, changed, code in (
                    (entry, app.replace("left.answer()", "left.f190()"), "E0301"),
                    (entry, app.replace("i32 f190()", "i32 left()"), "E0302"),
                    (left, patch.replace("i32 f4601()", "i32 f190()"), "E0302"),
                    (left, patch.replace("return 3;", "i32 f190=3;return f190;"), "E0302")):
                saved = path.read_text()
                path.write_text(changed)
                rejected = ask("reload 2", False)
                cold = subprocess.run(args, input=b"quit\n", capture_output=True, env={"PATH": ""}, timeout=15)
                assert cold.returncode == 1 and json.loads(cold.stdout)["diagnostics"] == rejected["diagnostics"], rejected
                assert rejected["revision"] == 2 and rejected["diagnostics"][0]["code"] == code, rejected
                assert ask("call main")["value"] == 43
                path.write_text(saved)
            entry.write_text(app.replace("return 2;", "return 5;"))
            assert ask("reload 2")["semantic_checked"] == 1
            assert ask("call main")["value"] == 46

        # 14 tokens including EOF, plus a unary minus and 31,493 pairs
        # of braces, place the two module IDs exactly 63,001 tokens
        # apart. Both answer names hash to the same bucket even after
        # adding the module ID. The small caller has no index of its own.
        entry.write_text("module app; import left; import right; "
                         "i32 main(){return left.answer()+right.answer();}")
        left.write_text("module left; pub i32 answer(){" + "{}"*31493 + "return -10;}")
        second = "module right; pub i32 answer(){" + "{}"*550 + "return 52;}"
        right.write_text(second)
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 42
            right.write_text(second.replace("pub ", ""))
            rejected = ask("reload 1", False)
            assert rejected["diagnostics"][0]["code"] == "E0301", rejected
            assert ask("call main")["value"] == 42
            right.write_text(second.replace("52", "53"))
            assert ask("reload 1")["semantic_checked"] == 1
            assert ask("call main")["value"] == 43


def project_declaration_edits(folder, backend=()):
    """Compare edited imports to a fresh interpreter without live indexes."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        main, left, right = (root/(name+".c100") for name in ("main", "left", "right"))

        def compare(edits, reused):
            # Each graph has three checked bodies including concrete
            # template instances. Only main is called through handle @1.
            revision, value = 1, 42
            with live_session(cli, "--project", root, *backend) as ask:
                assert ask("call main")["value"] == value
                for changes, expected in edits:
                    saved = {path: path.read_text() for path in changes}
                    for path, source in changes.items():
                        path.write_text(source)
                    cold = subprocess.run([cli, "interpret", "--project", root], capture_output=True,
                                          env={"PATH": ""}, timeout=10, text=True)
                    publish = isinstance(expected, int)
                    row = ask(f"reload {revision}", publish)
                    if publish:
                        assert cold.returncode == 0 and cold.stdout == f"{expected}\n", cold
                        assert row["semantic_checked"] == 3-reused and row["semantic_reused"] == reused, row
                        revision, value = revision+1, expected
                    else:
                        if expected == "incompatible interface":
                            # A valid new program may still change the published declarations.
                            assert cold.returncode == 0 and cold.stdout == f"{value}\n", cold
                            assert row["error"] == expected and not row["diagnostics"], row
                        else:
                            diag, = row["diagnostics"]
                            assert diag["code"] == expected and cold.returncode == 1, (row, cold)
                            assert cold.stderr == f'{expected} at [{diag["start"]},{diag["end"]})\n', (row, cold)
                        for path, source in saved.items():
                            path.write_text(source)
                    assert row["revision"] == revision and ask("call @1")["value"] == value, row

        # Both modules have 14 tokens plus 505 pairs of braces. Removing
        # one pair switches from the shared table to one local table and
        # moves the second module. Reversing the edit must rebuild both.
        main.write_text("module app; import left; import right; i32 main(){return left.answer()+right.answer();}")
        first = "module left; pub i32 answer(){" + "{}"*505 + "return 10;}"
        second = first.replace("left", "right").replace("10;", "32;")
        left.write_text(first)
        right.write_text(second)
        compare([
            ({left: first.replace("{}", "", 1).replace("10;", "11;")}, 43),
            ({right: second.replace("pub ", "    ")}, "E0301"),
            ({right: second.replace("answer()", "answer(i32 n)")}, "E0400"),
            ({right: second.replace("32;", "33;")}, 44),
            ({left: first}, 43),
            ({left: first.replace("pub ", "    ")}, "E0301"),
            ({left: first.replace("10;", "12;")}, 45),
        ], reused=2)

        # Warm the imported body snapshot. A root digit edit alone can
        # hit it, but a simultaneous same-width edit in the transitive
        # alias-only module must invalidate it and recheck the caller.
        app = "module app; import right; i32 main(){return right.answer()+offset();} i32 offset(){return 1;}"
        alias = "module left; pub type Count=i32;"
        main.write_text(app)
        left.write_text(alias)
        right.write_text("module right; import left; pub left.Count answer(){return 41;}")
        pending = app.replace("1;", "3;")
        compare([
            ({main: app.replace("1;", "2;")}, 43),
            ({main: pending, left: alias.replace("i32", "u32")}, "E0400"),
            ({main: pending, left: alias.replace("pub ", "    ")}, "E0301"),
            ({main: pending}, 44),
        ], reused=1)

        # These dependencies have no ordinary functions. Recheck both
        # specializations, even if a same-width change leaves the caller,
        # the other template and both qualified spellings untouched.
        main.write_text("module app; import left; import right; "
                        "i32 main(){return left.add::<left.Count>(9)+right.add::<right.Count>(29);}")
        first = "module left; pub type Count=i32; pub T add<T>(T n){return n+1;}"
        second = first.replace("left", "right").replace("n+1", "n+3")
        left.write_text(first)
        right.write_text(second)
        changed = first.replace("n+1", "n+2")
        compare([
            ({left: changed}, 43),
            ({left: changed.replace("Count=i32", "Count=u32")}, "E0400"),
            ({left: changed.replace("Count=i32", "Count=Count")}, "E0400"),
            ({left: changed.replace("pub type", "    type")}, "E0301"),
            ({right: second.replace("pub T", "    T")}, "E0301"),
            ({right: second.replace("T n)", "T n,T m)")}, "E0400"),
            ({right: second.replace("n+3", "x+3")}, "E0301"),
            ({right: second.replace("T n){return n", "T x){return x")}, "incompatible interface"),
            ({right: second.replace("n+3", "n+3+1")}, 44),
        ], reused=0)


def project_lexical_snapshots(folder, backend):
    """Alternate raw and checked snapshots, byte positions and token origins."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        entry, dep, leaf = (root / f"{n}.c100" for n in ("main", "dep", "leaf"))
        src = "module app; import dep; i32 n(){return 1;} i32 main(){return dep.f()+n();}"
        mid = "module dep; import leaf; pub i32 f(){return leaf.g();}"
        # Cross several token pages and include non-ASCII comment bytes.
        low = "module leaf; pub i32 g(){" + "{}"*1550 + "return 40;}/*é*/"
        entry.write_text(src)
        dep.write_text(mid.ljust(16384))
        leaf.write_text(low.ljust(19000))
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 41
            rev = 1

            def commit(expected):
                nonlocal rev
                row = ask(f"reload {rev}")
                rev += 1
                assert row["revision"] == rev, row
                with live_session(cli, "--project", root) as cold:
                    assert ask("call main") == {**cold("call main"), "revision": rev}
                assert ask("call main")["value"] == expected

            for digit in (2, 3):
                entry.write_text(src.replace("return 1", f"return {digit}"))
                commit(40 + digit)
            valid = leaf.read_bytes()
            for invalid in (valid.replace("é".encode(), b"\xc3!"), valid[:-1]+b"\x00"):
                leaf.write_bytes(invalid)
                error = ask(f"reload {rev}", False)
                assert error["revision"] == rev and error["diagnostics"][0]["code"] == "E0001", error
                assert ask("call main")["value"] == 43
            leaf.write_bytes(valid.replace(b"40", b"41"))
            commit(44)
            # Shift a separator by one byte across the eligibility threshold.
            dep.write_text(mid.ljust(16383))
            commit(44)
            dep.write_text(mid.ljust(16384))
            commit(44)
            # Keep the byte origin fixed while changing the token count.
            entry.write_text(src.replace("return 1", "return(1)").replace("; import", ";import"))
            commit(42)
            entry.write_text(src)
            commit(42)
            # Alternate the shadow formats. A completed page list must
            # never be mistaken for raw lexical columns or vice versa.
            complex_src = src.replace("return 1;", "i32[2] v=[1,2];return v[0];")
            for text, result in ((complex_src, 42), (complex_src.replace("[1,2]", "[3,2]"), 44),
                                 (src, 42), (src.replace("return 1", "return 2"), 43)):
                entry.write_text(text)
                commit(result)

        # Adding a template changes the live interface. Start a fresh
        # session whose unused callback template keeps the raw shadow
        # active. Refresh that import before either invalid edit.
        callback = low + " T apply<T>(fn(T)->T op,T n){return op(n);}"
        leaf.write_text(callback.ljust(19000))
        entry.write_text(src)
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 41
            entry.write_text(src.replace("return 1", "return 3"))
            rev = ask("reload 1")["revision"]
            assert rev == 2 and ask("call main")["value"] == 43
            for path, broken, code in (
                    (dep, mid.replace("leaf.g()", "leaf.unknown()").ljust(16384), "E0301"),
                    (leaf, callback.replace("->T op", "->fn_ref(T)->T op").ljust(19000), "E0100")):
                original = path.read_text()
                path.write_text(broken)
                error = ask(f"reload {rev}", False)
                assert error["revision"] == rev and error["diagnostics"][0]["code"] == code, error
                assert ask("call main")["value"] == 43
                path.write_text(original)
            leaf.write_text(callback.replace("40", "41").ljust(19000))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 44


def complex_project_reuse(folder, backend):
    """Restore only the dependency prefix of a fresh, validated project."""
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        entry = root / "main.c100"
        dep = root / "lib.c100"
        original = """module main;
import lib;
u8 literal(){return 101;}
i32 main(){u8[2] a=[literal(),0];return lib.inc(cast<i32>(a[0]));}
"""
        util = "module lib; pub i32 inc(i32 v){return v+1;}"
        entry.write_text(original)
        dep.write_text(util)
        with live_session(cli, "--project", root, *backend) as ask:
            assert ask("call main")["value"] == 102
            for rev, number in enumerate((102, 103), 1):
                entry.write_text(original.replace("101", str(number)))
                if backend and rev == 2:
                    # Exhaust the worker's descriptors during a patch.
                    # Neither the new image nor its prefix may be published.
                    from test_seed_live_native import limit_fds
                    files = Path(f"/proc/{ask.pid}/fd")
                    count = len(list(files.iterdir()))
                    with limit_fds(ask.pid, count + 4):
                        failed = ask("reload 2", False)
                    assert failed["error"] == "worker failed", failed
                    assert failed["revision"] == 2 and ask("call main")["value"] == 103
                    assert len(list(files.iterdir())) == count
                reply = ask(f"reload {rev}")
                if backend:
                    assert reply["native_emitted"] == 1 and reply["native_reused"] == 2, reply
                assert reply["semantic_reused"] == 1, reply
                assert reply["semantic_checked"] == 2, reply
                assert ask("call main")["value"] == number + 1

            # A bad literal has the same width and passes the edit filter.
            # The entry still has to be checked, even after a cache hit.
            entry.write_text(original.replace("101", "256"))
            failed = ask("reload 3", False)
            assert failed["revision"] == 3 and failed["diagnostics"], failed
            assert ask("call main")["value"] == 104
            entry.write_text(original.replace("101", "104"))
            again = ask("reload 3")
            assert again["semantic_reused"] == 1, again
            assert ask("call main")["value"] == 105

            # Same-length dependency edits and invalid dependencies must
            # invalidate the prefix, even with an eligible root edit.
            entry.write_text(original.replace("101", "105"))
            dep.write_text(util.replace("v+1", "x+1"))
            failed = ask("reload 4", False)
            assert failed["revision"] == 4 and failed["diagnostics"], failed
            assert ask("call main")["value"] == 105
            dep.write_text(util.replace("v+1", "v+2"))
            assert ask("reload 4")["semantic_reused"] == 0
            assert ask("call main")["value"] == 107
            entry.write_text(original.replace("101", "9"))
            assert ask("reload 5")["semantic_reused"] == 0
            assert ask("call main")["value"] == 11


def project_live(folder, native=False):
    """Exercise the same project edits using the installed VM and native adapters."""
    import shutil
    from contextlib import contextmanager

    offline = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        (work / "bin").mkdir()
        for tool in ("c100", "c100-plan", "c100-ir"):
            shutil.copy(folder / "bin" / tool, work / "bin" / tool)
        (work / "std").mkdir()
        math = work / "std/math.c100"
        shutil.copy(Path(__file__).resolve().parents[1] / "std/math.c100", math)
        cli = work / "bin/c100"
        root = work / "project $ input"
        pins = work / "project pins"
        (root / "pkg").mkdir(parents=True)
        entry = root / "main.c100"
        dep = root / "pkg/numbers.c100"
        helper = root / "helper.c100"
        tail = root / "settings.c100"
        app = """module app;
import helper;
import std.math;
import settings;
i32 tick(i32 n){return helper.next(n);}
i32 main(){return math.clamp(tick(40),0,100);}
"""
        util = "module helper; import pkg.numbers; pub i32 next(i32 n){return numbers.plus(n);}"
        # Force the lock reader across its 4096-byte refill boundary.
        util += " " * 4096
        base = "module pkg.numbers; pub i32 plus(i32 n){return n+2;}"
        settings = "module settings; const i32 cap=100;"
        entry.write_text(app)
        helper.write_text(util)
        dep.write_text(base)
        tail.write_text(settings)
        lock = pins / "main.c100.lock"
        launch = [cli, "live", "--project", root]
        backend = []
        if native:
            from test_seed_native import tool_env
            tools = tool_env()
            backend = ["--native", tools["C100_LLC"], tools["C100_LD"]]
            live_generics(folder, backend)
        guarded_project(folder, backend)
        project_source_words(folder, backend)
        scalar_project_reuse(folder, backend)
        project_local_types(folder, backend)
        project_column_moves(folder, backend)
        floating_project_reuse(folder, backend)
        floating_project_reuse(folder, backend, guarded=True)
        large_project_scopes(folder, backend)
        project_declaration_edits(folder, backend)
        project_lexical_snapshots(folder, backend)
        complex_project_reuse(folder, backend)
        args = [*launch, *backend]
        locked = [*args, "--locked", pins]

        def issue():
            fresh = work / "fresh pins"
            subprocess.run([cli, "lock", "--project", root, "--entry", "-o", fresh],
                           check=True, cwd=work, timeout=10)
            pins.mkdir(exist_ok=True)
            (fresh / lock.name).replace(lock)
            fresh.rmdir()

        def save(path, text):
            pending = work / "edit"
            pending.write_text(text)
            pending.replace(path)

        @contextmanager
        def session(command):
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=work, env=offline) as proc:
                def request(line=None, ok=True):
                    if line is not None:
                        proc.stdin.write(line.encode()+b"\n")
                        proc.stdin.flush()
                    reply = json.loads(proc.stdout.readline())
                    assert reply["ok"] is ok, (line, reply)
                    return reply

                try:
                    first = request()
                    assert first["revision"] == 1 and first.get("native", False) == native
                    yield request
                    expected = 5 + ("--locked" in command) + (4 if native else 0)
                    assert len(os.listdir(f"/proc/{proc.pid}/fd")) == expected
                    proc.stdin.write(b"quit\n")
                    proc.stdin.flush()
                    assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
                finally:
                    if proc.poll() is None:
                        proc.kill()

        # Single-file project sessions share the watch reuse plan.
        # Locks still gate an exact hit, including after a failed edit.
        solo = """module solo;
i32 tick(i32 n){return n+2;}
i32 main(){return tick(40);}
"""
        save(entry, solo)
        issue()
        approved = lock.read_text()
        with session(locked) as request:
            assert request("step tick")["value"] == 2
            save(entry, solo.replace("n+2", "n+3"))
            changed = request("reload 1")
            assert changed["semantic_reused"] == (0 if native else 1), changed
            assert request("call @2")["value"] == 43
            save(entry, solo.replace("n+2", "n+x"))
            assert request("reload 2", False)["revision"] == 2
            assert request("step @1")["value"] == 5
            save(entry, solo.replace("n+2", "n+3"))
            save(lock, "invalid")
            assert request("reload 2", False)["revision"] == 2
            # An opened but unreadable entry still needs the lock probe.
            # Restoring only the pin must expose the source failure next.
            entry.unlink()
            entry.mkdir()
            lock.unlink()
            refused = request("reload 2", False)
            assert refused["revision"] == 2 and refused["diagnostics"][0]["code"] == "E0304", refused
            save(lock, approved)
            unavailable = request("reload 2", False)
            assert unavailable["revision"] == 2 and unavailable["error"] == "source unavailable", unavailable
            assert request("call main")["value"] == 43
            entry.rmdir()
            save(entry, solo.replace("n+2", "n+3"))
            same = request("reload 2")
            assert same["semantic_reused"] == (0 if native else 2), same
            assert request("call main")["value"] == 43
        lock.unlink()
        pins.rmdir()
        save(entry, app)

        with session(args) as request:
            assert request("handle tick")["handle"] == "@1"
            assert request("handle main")["handle"] == "@2"
            for name in ("next", "plus", "clamp", "@3", "@4", "helper.next"):
                assert request("call "+name, False)["error"] == "unknown function"
            assert request("step @1")["value"] == 2
            assert request("call main")["value"] == 42
            save(dep, base.replace("n+2", "n+3"))
            assert request("call main")["value"] == 42
            assert request("reload 0", False)["error"] == "stale revision"
            changed = request("reload 1")
            assert changed["semantic_checked"] == 7 and changed["semantic_reused"] == 0, changed
            if native:
                assert changed["native_emitted"] == 1 and changed["native_reused"] == 6, changed
            assert request("call @2")["value"] == 43
            same = request("reload 2")
            assert same["reused"] == 0
            if native:
                assert same["native_emitted"] == 0 and same["native_reused"] == 7, same
            trapping = "/* moved */" + base.replace("n+2", "1/(n-2)")
            save(dep, trapping)
            request("reload 3")
            result = request("step tick", False)
            start = trapping.index("1/(n-2)")
            assert (result["origin"], result["trap"], result["start"], result["end"]) == (
                "pkg.numbers", "T0002", start, start+7), result
            save(dep, base)
            request("reload 4")
            assert request("step tick")["value"] == 4
            for path, text, error in (
                    (dep, base.replace("n+2", "true"), None),
                    (dep, base.replace("n+2", "n+4")+"i32 extra(){return 0;}", "incompatible interface"),
                    (dep, base.replace("{return", "#requires(n>=0){return"), "incompatible interface"),
                    (entry, app.replace("import helper;", ""), None),
                    (dep, base+"async i32 task(){return 0;}", None if native else "incompatible interface"),
                    (tail, settings.replace("100", "200"), "incompatible interface"),
                    (helper, util.replace("next", "renamed"), None),
                    (dep, base+" "*4194304, None)):
                old = path.read_text()
                save(path, text)
                response = request("reload 5", False)
                assert response["revision"] == 5, response
                if error:
                    assert response["error"] == error, response
                else:
                    assert response["diagnostics"], response
                assert request("call @2")["value"] == 42
                save(path, old)
            for path in (entry, dep):
                moved = work / "moved"
                path.rename(moved)
                path.symlink_to(moved)
                assert request("reload 5", False)["revision"] == 5
                moved.replace(path)
            (root / "std").mkdir()
            shadow = root / "std/math.c100"
            shutil.copy(math, shadow)
            assert request("reload 5", False)["revision"] == 5
            shadow.unlink()
            assert request("reload 5")["revision"] == 6
            # The directory descriptor, not the path, identifies the project.
            original = work / "original"
            root.rename(original)
            root.mkdir()
            entry.write_text("module other;")
            assert request("reload 6")["revision"] == 7
            assert request("call main")["value"] == 42
            entry.unlink()
            root.rmdir()
            original.rename(root)
        # The same client packet can address either project engine.
        import time
        import uuid
        from concurrent.futures import ThreadPoolExecutor
        name = "project-"+uuid.uuid4().hex
        serve = [cli, "serve", "--project", str(root)+"//", "--session", name]

        def client(*words, status=0):
            p = subprocess.run([cli, "client", name, *words], env=offline, cwd=work,
                               capture_output=True, timeout=12)
            assert p.returncode == status, (words, p.returncode, p.stderr)
            if status:
                assert not p.stdout
                return None
            assert not p.stderr and p.stdout.count(b"\n")==1
            return json.loads(p.stdout)

        @contextmanager
        def shared(*options):
            command = [*serve, *options]
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=work, env=offline) as proc:
                try:
                    initial = json.loads(proc.stdout.readline())
                    assert initial["revision"] == 1 and initial.get("native", False) == native
                    assert initial == client("status")
                    duplicate = subprocess.run(command, capture_output=True, env=offline, timeout=6)
                    assert duplicate.returncode == 2 and not duplicate.stdout
                    yield initial
                    assert client("stop")["ok"]
                    assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
                finally:
                    if proc.poll() is None:
                        proc.kill()
            client("status", status=2)

        def update(rev, ok):
            until = time.monotonic()+10
            while time.monotonic()<until:
                item = client("update")
                if item["revision"] == rev and item["ok"] is ok:
                    return item
                time.sleep(.02)
            raise AssertionError(item)

        with shared(*backend) as initial:
            handle = client("handle", "tick")["handle"]
            item = client("definition", "tick", "1")
            assert item == client("definition", handle)
            assert item["handle"] == handle and item["revision"] == 1
            assert item["arity"] == 1 and not item["async"]
            assert app[item["start"]:item["end"]] == "i32 tick(i32 n){return helper.next(n);}"
            assert app[item["nameStart"]:item["nameEnd"]] == "tick"
            for bad in ((), ("tick", "x"), ("tick", "2147483648"), ("tick", "1", "1")):
                assert client("definition", *bad)["error"] == "invalid command"
            for bad in ("plus", "helper.next", "@0", "@3", "@65537"):
                assert client("definition", bad)["error"] == "unknown function"
                assert client("callers", bad)["error"] == "unknown function"
            users = client("callers", handle)
            assert users == client("callers", "tick", "1") and users["next"] is None
            main, = users["callers"]
            assert app[main["nameStart"]:main["nameEnd"]] == "main" and main["calls"] == 1
            # A query reads only the published image even if the source disappears.
            entry.unlink()
            assert client("definition", handle) == item
            assert client("callers", handle) == users
            save(entry, app)
            assert client("step", handle)["value"] == 2
            assert client("call", "plus")["error"] == "unknown function"
            save(dep, base.replace("n+2", "n+3"))
            for extra in (("--project", root), ("--locked", pins), ("--native", "/bin/false")):
                assert not client("reload", "1", *extra)["ok"]
            assert client("status") == initial and client("call", "main")["value"] == 42
            with ThreadPoolExecutor(4) as pool:
                replies = list(pool.map(lambda _: client("reload", "1"), range(4)))
            assert sum(r["ok"] for r in replies) == 1 and all(r["revision"] == 2 for r in replies)
            assert client("step", handle)["value"] == 5
            save(entry, app.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"))
            assert client("reload", "2")["error"] == "incompatible interface"
            assert client("definition", handle, "2") == dict(item, revision=2)
            assert client("callers", handle, "2") == dict(users, revision=2)
            stale = client("definition", "tick", "1")
            assert stale["error"] == "stale revision" and "start" not in stale
            assert client("call", "main")["value"] == 43
            save(entry, app)
            save(dep, base)
        # Two exactly full pages separated by a non-caller. A rejected
        # replacement preserves the page token, a successful one expires it.
        many = "module many; i32 tick(i32 n){return n+1;}\n"
        for i in range(32):
            if i == 16:
                many += "i32 unrelated(){return 0;}\n"
            many += f"i32 f{i}(){{return tick(tick({i}));}}\n"
        many += "i32 main(){return f0();}"
        save(entry, many)
        with shared(*backend):
            page = client("callers", "tick")
            assert len(page["callers"]) == 16 and page["next"] is not None
            more = ("callers", page["handle"], "1", str(page["next"]))
            rest = client(*more)
            assert len(rest["callers"]) == 16 and rest["next"] is None
            for i, row in enumerate(page["callers"] + rest["callers"]):
                assert row["calls"] == 2
                assert many[row["nameStart"]:row["nameEnd"]] == f"f{i}"
                assert many[row["start"]:row["end"]].startswith(f"i32 f{i}()")
            for bad in ((), ("tick", "1", "-1"), ("tick", "1", "35"),
                        ("tick", "1", "2147483648"), ("tick", "1", "0", "1")):
                assert client("callers", *bad)["error"] == "invalid command"
            save(entry, many.replace("tick(tick(0))", "missing()"))
            assert not client("reload", "1")["ok"] and client(*more) == rest
            save(entry, many.replace("tick(tick(0))", "42"))
            assert client("reload", "1")["revision"] == 2
            stale = client(*more)
            assert stale["error"] == "stale revision" and "callers" not in stale
            fresh = client("callers", "tick", "2")
            assert len(fresh["callers"]) == 16 and fresh["callers"][0]["handle"] == "@3"
            assert len(client("callers", "@1", "2", str(fresh["next"]))["callers"]) == 15
            assert client("call", "main")["value"] == 42
        save(entry, app)
        with shared("--watch", *backend) as initial:
            save(dep, base.replace("n+2", "true"))
            assert update(1, False)["diagnostics"]
            assert client("status") == initial and client("call", "main")["value"] == 42
            save(dep, base)
            update(2, True)
            # Explicit reload must replace the probe list as well.
            assert client("reload", "2")["revision"] == 3
            assert client("update") == client("status")
            save(dep, base.replace("n+2", "n+3"))
            update(4, True)
            assert client("call", "main")["value"] == 43
        save(dep, base)
        issue()
        with shared(*backend, "--locked", pins) as initial:
            old = client("definition", "main")
            save(dep, base.replace("n+2", "n+3"))
            assert client("reload", "1")["diagnostics"][0]["code"] == "E0304"
            assert client("definition", old["handle"], "1") == old
            assert client("status") == initial and client("call", "main")["value"] == 42
            save(dep, base)
            assert client("reload", "1")["revision"] == 2
        # A dependency edit is rejected until the reviewed lock changes.
        # Metadata of each failed attempt drives the next automatic retry.
        with shared("--locked", pins, *backend, "--watch") as initial:
            assert client("update") == initial
            assert client("step", "tick")["value"] == 2
            save(dep, base.replace("n+2", "n+4"))
            assert update(1, False)["diagnostics"][0]["code"] == "E0304"
            assert client("call", "main")["value"] == 42
            issue()
            active = update(2, True)
            if native:
                assert active["native_emitted"] == 1 and active["native_reused"] == 6
            assert client("step", "tick")["value"] == 6
            dep.unlink()
            update(2, False)
            assert client("call", "main")["value"] == 44
            save(dep, base.replace("n+2", "n+4"))
            update(3, True)
            assert client("step", "tick")["value"] == 10
            lock.unlink()
            assert update(3, False)["diagnostics"][0]["code"] == "E0304"
            issue()
            update(4, True)
            time.sleep(.25)
            assert client("status")["revision"] == 4
        save(dep, base)
        # Named sessions keep the guard fixed while accepting new client
        # requests. Both automatic and explicit attempts must replay it.
        guarded = app + ("#pure u32 center(u32 a,u32 b) #requires(a<=b) "
                         "#ensures(a<=result && result<=b){return math.midpoint(a,b);}")
        save(entry, guarded)
        issue()
        proof = work / "project $ proof"
        subprocess.run([cli, "prove", entry, "--certify", "center", "-o", proof],
                       check=True, timeout=10)
        good = proof.read_text()
        guard = ["--require-cert", "center@ordered-calls-v1", proof]
        for policy in ([], ["--locked", pins]):
            with shared(*backend, *guard, *policy) as initial:
                assert client("step", "tick")["value"] == 2
                save(proof, good[:-1])
                assert not client("reload", "1", "--require-cert", "center", str(lock))["ok"]
                failed = client("reload", "1")
                assert failed["revision"] == 1 and failed["diagnostics"][0]["code"] == "E0700"
                assert client("status") == initial
                assert client("call", "center", "40", "44")["value"] == 42
                save(proof, good)
                assert client("reload", "1")["revision"] == 2
                assert client("step", "tick")["value"] == 4
            with shared(*guard, *policy, "--watch", *backend):
                proof.unlink()
                assert update(1, False)["diagnostics"][0]["code"] == "E0700"
                assert client("call", "main")["value"] == 42
                save(proof, good)
                accepted = update(2, True)
                if native:
                    assert accepted["native_emitted"] == 0 and accepted["native_reused"] == 8
                save(dep, base.replace("n+2", "n+4"))
                if policy:
                    assert update(2, False)["diagnostics"][0]["code"] == "E0304"
                    issue()
                update(3, True)
                assert client("call", "main")["value"] == 44
                time.sleep(.25)
                assert client("status")["revision"] == 3
            save(dep, base)
        proof.unlink()
        denied = subprocess.run([*serve, "--watch", *backend, *guard], capture_output=True,
                                env=offline, timeout=10)
        assert denied.returncode == 1 and json.loads(denied.stdout)["diagnostics"][0]["code"] == "E0700"
        save(entry, app)
        for flags in (["--native", "llc", "ld"], ["--locked"], ["--watch", "--watch"],
                      ["--root", root], ["--session", name], ["--extend", "--extend"],
                      ["--require-cert", "tick"], [*guard, *guard]):
            bad = subprocess.run([*serve, *flags], capture_output=True, env=offline, timeout=5)
            assert bad.returncode == 2 and not bad.stdout
        # A named project requires main even though live can open a library.
        save(entry, "module bare; i32 read(){return 42;}")
        for flags in ([], ["--watch"]):
            bad = subprocess.run([*serve, *flags, *backend], capture_output=True, env=offline, timeout=5)
            assert bad.returncode == 1 and json.loads(bad.stdout)["diagnostics"][0]["code"] == "E0301"
        save(entry, app)
        issue()
        if native:
            with session([*launch, "--locked", pins, *backend]) as request:
                assert request("call main")["value"] == 42
        with session(locked) as request:
            # Project locks permit entry body edits. Dependency bytes and
            # lock files must both be reread even for an unchanged entry.
            save(entry, app.replace("tick(40)", "tick(41)"))
            request("reload 1")
            assert request("call main")["value"] == 43
            saved = lock.read_bytes()
            for invalid in (saved[:-1], saved+b"extra"):
                lock.write_bytes(invalid)
                assert request("reload 2", False)["diagnostics"][0]["code"] == "E0304"
            lock.unlink()
            assert request("reload 2", False)["diagnostics"][0]["code"] == "E0304"
            other = work / "good lock"
            other.write_bytes(saved)
            lock.symlink_to(other)
            assert request("reload 2", False)["diagnostics"][0]["code"] == "E0304"
            other.replace(lock)
            save(dep, base.replace("n+2", "n+4"))
            assert request("reload 2", False)["diagnostics"][0]["code"] == "E0304"
            assert request("call main")["value"] == 43
            issue()
            # The child's lock reader must not consume queued commands.
            assert request("reload 2\ncall main\nstatus")["revision"] == 3
            assert request()["value"] == 45
            assert request()["semantic_reused"] == 0
            save(math, math.read_text()+"\n")
            assert request("reload 3", False)["diagnostics"][0]["code"] == "E0304"
            assert request("call @2")["value"] == 45
        error = subprocess.run(locked, input=b"call main\n", capture_output=True, env=offline, timeout=5)
        assert error.returncode == 1 and json.loads(error.stdout)["revision"] == 0
        for flags in (["--native", "llc", "ld"], ["--native", "/llc"], ["--entry"], ["--root", root],
                      ["--locked", pins, "--locked", pins], ["--watch"], ["--require-cert", "tick"],
                      ["--require-cert", "tick@unknown-rule", lock],
                      ["--require-cert", "tick", lock, "--require-cert", "main", lock]):
            bad = subprocess.run([*args, *flags], input=b"", capture_output=True, env=offline, timeout=5)
            assert bad.returncode == 2 and not bad.stdout, bad
        # Even a currently import-free project must take the graph path.
        save(entry, "module bare; i32 read(){return 42;}")
        with session(args) as request:
            assert request("call read")["value"] == 42
            assert request("reload 1")["semantic_reused"] == (0 if native else 1)
            save(entry, "module bare; import missing; i32 read(){return 42;}")
            assert request("reload 2", False)["diagnostics"][0]["code"] == "E0301"
            assert request("call @1")["value"] == 42
            save(entry, "module bare; i32 read(){return 43;}")
            assert request("reload 2")["semantic_checked"] == 1
            assert request("call @1")["value"] == 43
    mode = "native" if native else "interpreted"
    print(f"Standalone {mode} projects passed locked transitive reload, snapshots, traps and rollback")


def reuse(exe, edits=80):
    """Check relocation, cache invalidation, hash collisions and rollback."""
    import re
    import random
    rng = random.Random(68)
    # Find two valid identifiers in the same top-level bucket.
    names = {}
    for n in range(63002):
        name = f"f{n}"
        bucket = 0
        for c in name.encode():
            bucket = (bucket*131+c)%63001
        if bucket in names:
            a,b = names[bucket],name
            break
        names[bucket] = name
    base = """module edits;
i32 outer(i32 x){return tick(x)+sum(3);}
i32 A(){return 20;}
i32 tick(i32 x){return EXPR;}
i32 B(){return 22;}
i32 sum(i32 n){
    i32 i=0;i32 total=0;
    while(i<n){
        i=i+1;
        if(i==2){continue;}
        if(i>8){break;}
        total=total+tick(i);
    }
    return total;
}
i32 recur(i32 n){if(n==0){return 0;}return recur(n-1)+tick(n);}
i32 divide(i32 n){return 42/n;}
i32 guard(i32 n){#check(n==0 || 10/n>0);return cast<i32>(cast<i8>(n));}
i32 main(){return A()+B();}
""".replace("A()",a+"()").replace("B()",b+"()")
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)/"entry.c100"
        # Constants disable simple-body caching. Check the complete module
        # index handles bucket collisions and inner scopes independently.
        mixed = base.replace("module edits;", "module edits; const i32 cap=1;")
        mixed = mixed.replace("EXPR","x+cap")
        source.write_text(mixed)
        with subprocess.Popen([exe, "--live", source],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              env={"PATH":""},text=True) as child:
            def request(cmd):
                print(cmd,file=child.stdin,flush=True)
                return json.loads(child.stdout.readline())

            try:
                assert json.loads(child.stdout.readline())["ok"]
                assert request("call main")["value"] == 42
                assert request("call tick 2")["value"] == 3
                source.write_text(mixed.replace("x+cap","x+bad"))
                assert request("reload 1")["diagnostics"][0]["code"] == "E0301"
                assert request("call tick 2")["value"] == 3
                source.write_text(mixed.replace("cap=1","cap=2"))
                assert request("reload 1")["error"] == "incompatible interface"
                source.write_text(mixed.replace("x+cap","x+cap+1"))
                info = request("reload 1")
                assert info["ok"] and info["semantic_reused"] == 8,info
                assert request("call tick 2")["value"] == 4
                print("quit",file=child.stdin,flush=True)
                assert child.wait(timeout=5)==0
            finally:
                if child.poll() is None:
                    child.kill()
        # Reconstruct every reverse edge on reused bodies. A fresh call
        # through two reused functions must still fail the pure contract.
        effects = """module deep;
const i32 extra=1;
i32 pureCall(i32 x){return x+extra;}
i32 impureCall(i32 x){i32[1] arr=[x];auto xs=view_mut(arr,0,1);return xs[0];}
i32 choose(i32 x){return pureCall(x);}
i32 forward(i32 x){return choose(x)+extra;}
#pure i32 main(){return forward(40);}
i32 fail(i32 x){return 12/x;}
"""
        source.write_text(effects)
        with subprocess.Popen([exe, "--live", source],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              env={"PATH":""},text=True) as child:
            try:
                assert json.loads(child.stdout.readline())["semantic_checked"] == 6
                for rev, amount in enumerate([2,105,51,999,0,23],1):
                    text=effects.replace("x+extra",f"x+{amount}")
                    source.write_text(text)
                    info=request(f"reload {rev}")
                    assert info["ok"] and info["semantic_reused"]==4,info
                    assert request("call main")["value"]==41+amount
                    trap=request("call fail 0")
                    assert trap["trap"]=="T0002" and text[trap["start"]:trap["end"]]=="12/x",trap
                    if rev==2:
                        broken=text.replace("return pureCall","return impureCall")
                        source.write_text(broken)
                        result=request("reload 3")
                        assert result["diagnostics"][0]["code"]=="E0600",result
                        assert request("call main")["value"]==41+amount
                for invalid in (effects.replace("extra=1","extra=0"),
                                effects.replace("return x+extra;","#prove(false);return x+extra;")):
                    source.write_text(invalid)
                    assert not request("reload 7")["ok"]
                    assert request("call main")["value"]==64
                # Shift only scalar bodies. Recheck the changed body and view.
                source.write_text(effects.replace("x+extra","x+extra+1"))
                info=request("reload 7")
                assert info["ok"] and info["semantic_checked"]==2,info
                assert request("call main")["value"]==43
                print("quit",file=child.stdin,flush=True)
                assert child.wait(timeout=5)==0
            finally:
                if child.poll() is None:
                    child.kill()

        # Dense scalar runs separated by a checked aggregate. A rejected
        # contract or unbalanced edit must leave the old offsets intact.
        boundary = """module sample;
struct Box { i32 x; };
i32 adjust(i32 x) #requires(x>=0){Box b=Box{x:x};return b.x+1;}
i32 change(i32 x){if(x>0){return x+2;}return 0;}
i32 main(){return adjust(change(39));}
"""
        source.write_text(boundary)
        with subprocess.Popen([exe, "--live", source], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, env={"PATH":""}, text=True) as child:
            try:
                assert json.loads(child.stdout.readline())["ok"]
                assert request("call main")["value"] == 42
                shifted = boundary.replace("Box b=", "/* } */ Box b=").replace("b.x+1", "b.x+10")
                source.write_text(shifted)
                info = request("reload 1")
                assert info["ok"] and info["semantic_reused"] == 2, info
                assert request("call main")["value"] == 51
                for broken in (shifted.replace("x>=0", "x>=1"), shifted.replace("return x+2;}", "return x+2;")):
                    source.write_text(broken)
                    info = request("reload 2")
                    assert not info["ok"] and info["revision"] == 2, info
                    assert request("call main")["value"] == 51
                source.write_text(shifted.replace("x+2;", "x+4;"))
                info = request("reload 2")
                assert info["ok"] and info["semantic_reused"] == 1, info
                assert request("call main")["value"] == 53
                print("quit",file=child.stdin,flush=True)
                assert child.wait(timeout=5) == 0
            finally:
                if child.poll() is None:
                    child.kill()

        source.write_text(base.replace("EXPR","x+1"))
        env = {"PATH":""}
        with subprocess.Popen([exe, "--live", source],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              env=env,text=True) as proc:
            def query(line):
                print(line,file=proc.stdin,flush=True)
                return json.loads(proc.stdout.readline())

            def compare(name, *args):
                actual = query("call " + " ".join([name,*args]))
                with source.open() as src:
                    ref = subprocess.run([exe,"--eval",name,*args],stdin=src,
                                         capture_output=True,env=env,text=True,timeout=10)
                if ref.returncode == 101:
                    trap, start, end = re.fullmatch(r"(T\d+) at \[(\d+),(\d+)\)\n",ref.stderr).groups()
                    assert (actual["trap"],actual["start"],actual["end"]) == (trap,int(start),int(end)),actual
                else:
                    assert ref.returncode == 0 and actual["value"] == int(ref.stdout), (ref,actual)

            try:
                assert json.loads(proc.stdout.readline())["semantic_checked"] == 9
                for rev in range(1,edits+1):
                    expr = rng.choice(["x+N", "x-N*3", "(N+x)/2", "x+N/(x-1)", "-N"])
                    text = base.replace("EXPR",expr.replace("N",str(rev+10)))
                    source.write_text(text)
                    info = query(f"reload {rev}")
                    assert info["ok"] and info["semantic_reused"] == 8 and info["semantic_checked"] == 1,info
                    compare("main")
                    compare("outer","4")
                    compare("divide","0")
                    compare("recur","5")
                    compare("guard",rng.choice(["0","1","-1","256"]))
                for broken in (text.replace("i32 "+a+"()", "i32 "+b+"()"),
                               text.replace("return 22;", "auto p=alloc(22);auto x=*p;return x;"),
                               text.replace("return 22;", "i32 x=22;i32* p=&x;x=23;return *p;"),
                               text.replace("return 22;", "arena a{arena b{auto p=alloc(a,22);return *p;}}"),
                               text.replace("i32 "+a+"()", "async i32 "+a+"()"),
                               text+"type Async=async fn(i32*)->i32;",
                               text+"i32 extra(async fn(i32*)->i32 step){return 0;}",
                               text.replace("return 22;","return false;"),
                               text.replace("return 22;","return unknown;"),
                               text.replace("return 22;","#prove(false);return 22;")):
                    source.write_text(broken)
                    info = query(f"reload {edits+1}")
                    assert not info["ok"] and info["diagnostics"],info
                    assert query("call main")["value"] == 42
                # Both callback declarations check independently, but
                # neither can be inserted by an ordinary body edit.
                for added in ("type Async=async fn()->i32;",
                              "i32 extra(async fn(i32)->i32 step){return 0;}"):
                    source.write_text(text+added)
                    refused = query(f"reload {edits+1}")
                    assert not refused["ok"] and refused["error"] == "incompatible interface", refused
                    assert query("call main")["value"] == 42
                source.write_text(text.replace("return 22;", "i32[1] xs=[22];return xs[0];"))
                full = query(f"reload {edits+1}")
                assert full["ok"] and full["semantic_checked"] == 9,full
                compare("main")
                source.write_text(text.replace("return 22;", "i32 x=22;i32* p=&x;return *p;"))
                loan = query(f"reload {edits+2}")
                assert loan["ok"] and loan["semantic_checked"] == 9, loan
                compare("main")
                # Allocation is a new effect. Check the new program on its
                # own and verify the old publication survives the edit.
                for replacement in ("arena a{auto p=alloc(a,22);return *p;}",
                                    "auto p=alloc(22);auto x=*p;free(p);return x;"):
                    source.write_text(text.replace("return 22;", replacement))
                    denied = query(f"reload {edits+3}")
                    assert denied["revision"] == edits+3 and denied["error"] == "incompatible interface", denied
                    compare("main")
                print("quit",file=proc.stdin,flush=True)
                assert proc.wait(timeout=5) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
    print(f"Checked {edits} live edits against fresh calls with shifted loops, guards and recursion")


def guarded_live(folder):
    """Re-read evidence even if the source is unchanged. Publish only on success."""
    cli = folder / "bin/c100"
    data = (Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes()
    with tempfile.TemporaryDirectory(dir=folder) as work:
        src = Path(work)/"proof input.c100"
        proof = Path(work)/"live proof"
        src.write_bytes(data)
        issue = [cli,"prove",src,"--certify","midpoint","-o",proof]
        live = [cli,"live",src,"--require-cert","midpoint",proof]
        subprocess.run(issue,check=True)
        good = proof.read_bytes()
        from test_seed_native import tool_env
        tools = tool_env()
        backend = ["--native", tools["C100_LLC"], tools["C100_LD"]]
        guard = live[3:]
        for options in (backend+guard, guard+backend):
            run = subprocess.run([*live[:3], *options], capture_output=True, env=tools,
                                 input=b"call midpoint 4 10\nquit\n", timeout=20, check=True)
            report, value = map(json.loads, run.stdout.splitlines())
            assert report["native"] and report["native_emitted"] == 2 and value["value"] == 7
            proof.write_bytes(good[:-1])
            denied = subprocess.run([*live[:3], *options], capture_output=True, env=tools, timeout=20)
            assert denied.returncode == 1 and json.loads(denied.stdout)["revision"] == 0
            proof.write_bytes(good)
        for invalid in (backend+backend, guard+guard, backend+guard+guard, guard+backend+backend,
                        guard+["--native", "llc", "ld"], backend+guard[:-1],
                        backend+["--require-cert", "not a function", proof]):
            error = subprocess.run([*live[:3], *invalid], capture_output=True, env=tools,
                                   input=b"", timeout=10)
            assert error.returncode == 2 and not error.stdout
        with subprocess.Popen(live,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE,env={"PATH":""}) as proc:
            def request(line=None):
                if line:
                    proc.stdin.write(line.encode()+b"\n")
                    proc.stdin.flush()
                return json.loads(proc.stdout.readline())

            def reject(revision):
                result = request(f"reload {revision}")
                assert not result["ok"] and result["revision"] == revision, result
                assert request("call midpoint 4 10")["value"] == 7
            try:
                assert request()["revision"] == 1
                proof.write_bytes(good[:-1])
                reject(1)
                proof.unlink()
                reject(1)
                real = Path(work)/"real"
                real.write_bytes(good)
                proof.symlink_to(real)
                reject(1)
                proof.unlink()
                proof.write_bytes(good)
                same = request("reload 1")
                assert same["revision"] == 2 and same["semantic_checked"] == 2, same
                src.write_bytes(data.replace(b"/ 2",b"/ 3"))
                reject(2)
                subprocess.run(issue,check=True)
                assert request("reload 2")["revision"] == 3
                assert request("call midpoint 4 10")["value"] == 6
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        proof.write_bytes(good)
        bad = subprocess.run(live,capture_output=True,timeout=10)
        assert bad.returncode == 1 and not json.loads(bad.stdout)["ok"]
        # The edited function now calls a helper. Its new evidence is
        # valid for ordered-calls, with an ordered-quotient dependency.
        # A pin on the old root must reject this otherwise valid change.
        helper = b"""#pure u32 half(u32 a,u32 b) #requires(a<=b)
                     #ensures(a<=result&&result<=b) { return a+(b-a)/3; }
"""
        initial = data.replace(b"module demo;",b"module demo;\n"+helper)
        changed = initial.replace(b"a + (b - a) / 2",b"half(a,b)")
        assert changed != initial
        for options in ([],backend):
            src.write_bytes(initial)
            subprocess.run(issue,check=True)
            command = [*live[:3],*options,"--require-cert","midpoint@ordered-quotient-v1",proof]
            with subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,env=tools) as proc:
                try:
                    assert json.loads(proc.stdout.readline())["revision"]==1
                    src.write_bytes(changed)
                    subprocess.run(issue,check=True)
                    subprocess.run([cli,"check",src,"--require-cert","midpoint@ordered-calls-v1",proof],
                                   check=True,timeout=10)
                    output, errors = proc.communicate(b"reload 1\ncall midpoint 4 10\nquit\n", timeout=20)
                    refused, kept = map(json.loads,output.splitlines())
                    assert not refused["ok"] and refused["revision"]==1 and kept["value"]==7
                    assert proc.returncode==0 and not errors
                finally:
                    if proc.poll() is None:
                        proc.kill()
        # The pinned worker sees only the last verified image. A denied
        # reload after completion must not reuse stale certificate bytes.
        src.write_bytes(data+b"\nasync u32 run(){await yield_now();return midpoint(40,44);}")
        subprocess.run(issue, check=True, timeout=10)
        denied = subprocess.run([cli, "live", src, *backend], env=tools, capture_output=True, timeout=20)
        assert denied.returncode == 1 and json.loads(denied.stdout)["diagnostics"][0]["code"] == "E0700"
        with subprocess.Popen(live, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env={"PATH": ""}) as proc:
            try:
                assert json.loads(proc.stdout.readline())["revision"] == 1
                proc.stdin.write(b"start run\npoll\n")
                proc.stdin.flush()
                assert json.loads(proc.stdout.readline())["pending"]
                assert json.loads(proc.stdout.readline())["pending"]
                proof.write_bytes(proof.read_bytes()[:-1])
                out, err = proc.communicate(
                    b"reload 1\ndrain\nreload 1\nstart run\ndrain\nquit\n", timeout=20)
                busy, done, refused, started, again = map(json.loads, out.splitlines())
                assert busy["error"] == "busy" and done["value"] == again["value"] == 42
                assert not refused["ok"] and refused["revision"] == started["generation"] == 1
                assert proc.returncode == 0 and not err
            finally:
                if proc.poll() is None:
                    proc.stdin.close()
                    proc.kill()
    print("Guarded live reload passed stale, truncated, missing and redirected evidence checks")


def children(proc):
    links = Path(f"/proc/{proc.pid}/task/{proc.pid}/children")
    if links.exists():
        return [int(pid) for pid in links.read_bytes().split()]
    # The per-task children file requires CONFIG_CHECKPOINT_RESTORE.
    result = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            ppid = stat.read_bytes().rsplit(b")", 1)[1].split()[1]
        except (PermissionError, ProcessLookupError, FileNotFoundError):
            continue
        if int(ppid) == proc.pid:
            result.append(int(stat.parent.name))
    return result


def named_async(folder):
    """Pin a scheduler across independently connected named-session clients."""
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    import signal
    import socket
    import struct
    import time
    import uuid

    cli = folder / "bin/c100"
    examples = Path(__file__).resolve().parents[1] / "examples"
    offline = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
    name = "async-" + uuid.uuid4().hex
    address = b"\0c100.vm1." + struct.pack("<I", os.geteuid()) + name.encode()

    def request(*args):
        out = subprocess.run([cli, "client", name, *args], env=offline, capture_output=True, timeout=8)
        assert out.returncode == 0 and not out.stderr, (args, out)
        return json.loads(out.stdout)

    def abandon(packet):
        # A client that sends a whole command need not wait for its reply.
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
            peer.settimeout(5)
            peer.connect(address)
            peer.sendall(packet)

    def fds(proc):
        return len(os.listdir(f"/proc/{proc.pid}/fd"))

    @contextmanager
    def serve(*options):
        with subprocess.Popen([cli, "serve", *options], env=offline, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                initial = json.loads(proc.stdout.readline())
                assert initial["ok"] and initial["revision"] == 1, initial
                yield proc
                assert request("stop")["ok"]
                assert proc.wait(timeout=5) == 0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        gone = subprocess.run([cli, "client", name, "status"], env=offline,
                              capture_output=True, timeout=5)
        assert gone.returncode == 2 and not gone.stdout

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root / "main.c100"
        data = (examples / "async.c100").read_text() + """
i32 tick(i32 n){return n+1;}
i32 bad(i32 n){return n/0;}
""" + (examples / "cancel.c100").read_text().split(";", 1)[1]
        src.write_text(data)
        args = [src, "--session", name]
        with serve(*args) as proc:
            initial = fds(proc)
            assert not children(proc)
            handle = request("handle", "answer")["handle"]
            assert request("step", "tick")["value"] == 1
            for bad in (("start", "identity"), ("start", "tick"), ("call", handle),
                        ("start", "race", "--input-hex", "001x"), ("poll",), ("drain",)):
                assert not request(*bad)["ok"] and not children(proc)
            abandon(b"start\0answer\0")
            pending = request("status")
            assert pending["pending"] and pending["task"] == 0 and pending["generation"] == 1
            worker, = children(proc)
            assert fds(proc) == initial + 1
            item = request("definition", handle, "1")
            assert item["async"] and data[item["nameStart"]:item["nameEnd"]] == "answer"
            caller, = request("callers", "identity", "1")["callers"]
            assert caller["handle"] == handle and caller["calls"] == 2
            assert request("status") == pending and children(proc) == [worker]
            first = request("poll")
            assert first["task"] == 1 and first["slot"] == int(handle[1:])
            edited = data.replace("a + b;", "a + b + 1;")
            src.write_text(edited)
            assert request("reload", "0")["error"] == "stale revision"
            for cmd in (("reload", "1"), ("start", handle), ("reload", "1")):
                busy = request(*cmd)
                assert busy["error"] == "busy" and busy["generation"] == busy["revision"] == 1
            for cmd in (("poll", "x"), ("drain", "x"), ("stop", "x"), ("quit",)):
                assert not request(*cmd)["ok"]
            abandon(b"drain\0\0")
            assert request("step", "tick")["value"] == 2
            assert request("step", "bad")["trap"] == "T0002"
            assert request("call", "tick", "41")["value"] == 42
            assert children(proc) == [worker] and request("status")["task"] == 1
            # Two clients race the final dispatch. Only one receives a value.
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: request("drain"), range(2)))
            done, = [r for r in results if r["ok"]]
            refused, = [r for r in results if not r["ok"]]
            assert done["value"] == 42 and done["clock"] == 3 and not done["pending"]
            assert refused["error"] == "no async run" and not children(proc)
            assert request("reload", "1")["revision"] == 2
            assert request("step", "tick")["value"] == 3
            src.write_text(edited.replace("i32 tick", "async i32 tick"))
            assert not request("reload", "2")["ok"]
            assert request("start", handle)["generation"] == 2
            assert request("drain")["value"] == 43
            trap = edited.replace("a + b + 1", "a / 0")
            src.write_text(trap)
            assert request("reload", "2")["revision"] == 3
            assert request("start", handle)["pending"]
            fault = request("drain")
            at = trap.index("a / 0")
            assert (fault["trap"], fault["pending"], fault["start"], fault["end"]) == (
                "T0002", False, at, at + 5)
            assert request("start", "race", "--input-hex", "00ff")["pending"]
            abandon(b"poll\0")
            assert request("status")["task"] == 1
            assert request("drain")["value"] == 0
            assert request("start", "race", "--input-hex", "FF")["pending"]
            abandon(b"drain\0")
            assert not request("status").get("pending")
            assert fds(proc) == initial and not children(proc)
            # Worker loss releases the pin without publishing stale mailbox
            # contents. Even with no clients the server must reap the child.
            assert request("start", handle)["pending"]
            worker, = children(proc)
            os.kill(worker, signal.SIGKILL)
            deadline = time.monotonic() + 5
            while children(proc) and time.monotonic() < deadline:
                time.sleep(.02)
            assert not children(proc) and fds(proc) == initial
            assert not request("status").get("pending")
            assert request("step", "tick")["value"] == 4
            assert request("start", handle)["pending"]
            assert request("poll")["pending"]
            stopped, = children(proc)
        assert not Path(f"/proc/{stopped}").exists()

        def update(state, attempt, revision):
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                item = request("update")
                if item.get("watch") == {"attempt": attempt, "state": state}:
                    assert item["revision"] == revision and item["ok"] == (state != "rejected"), item
                    if state == "queued":
                        assert item["pending"] and item["generation"] == revision
                    return item
                time.sleep(.02)
            raise AssertionError((state, attempt, revision, item))

        def save(path, value):
            candidate = path.with_suffix(".new")
            candidate.write_text(value)
            candidate.replace(path)

        generic = ("module job;async T pause<T>(T n){await yield_now();return n;}"
                   "async i32 run(){return await pause::<i32>(42);}")
        save(src, generic)
        with serve(*args, "--watch"):
            update("active", 1, 1)
            assert request("start", "@1")["generation"] == 1
            assert request("poll")["pending"]
            assert request("poll")["slot"] == 2
            save(src, generic.replace("return n;", "return n+1;"))
            assert update("queued", 1, 1)["slot"] == 2
            assert request("drain")["value"] == 42
            update("active", 2, 2)
            assert request("start", "@2")["error"] == "unknown function"
            assert request("start", "@1")["generation"] == 2
            assert request("drain")["value"] == 43

        save(src, data)
        with serve(*args, "--watch") as proc:
            assert update("active", 1, 1) == request("status")
            handle = request("handle", "answer")["handle"]
            assert request("start", handle)["pending"]
            assert request("poll")["task"] == 1
            # Observe a broken edit without attempting to compile it. A
            # second save before the drain supersedes the first one.
            save(src, data.replace("a + b", "false"))
            assert update("queued", 1, 1)["task"] == 1
            save(src, edited)
            assert request("reload", "1")["error"] == "busy"
            assert request("start", "race")["error"] == "busy"
            assert request("step", "tick")["value"] == 1
            assert request("status")["watch"] == {"attempt": 1, "state": "queued"}
            assert request("drain")["value"] == 42
            update("active", 2, 2)
            assert request("start", handle)["generation"] == 2
            save(src, data.replace("a + b", "false"))
            update("queued", 2, 2)
            abandon(b"drain\0")
            assert update("rejected", 3, 2)["diagnostics"][0]["code"] == "E0400"
            active = request("status")
            assert active["ok"] and active["watch"]["state"] == "rejected"
            assert request("start", handle)["generation"] == 2
            save(src, edited.replace("i32 tick", "async i32 tick"))
            update("queued", 3, 2)
            assert request("drain")["value"] == 43
            assert update("rejected", 4, 2)["error"] == "incompatible interface"
            assert request("step", "tick")["value"] == 2
            assert request("start", "race", "--input-hex", "ff")["pending"]
            save(src, trap)
            update("queued", 4, 2)
            assert request("drain")["value"] == 255
            update("active", 5, 3)
            assert request("start", handle)["pending"]
            assert request("poll")["pending"]
            save(src, data)
            update("queued", 5, 3)
            fault = request("drain")
            assert fault["trap"] == "T0002" and not fault["pending"] and fault["generation"] == 3
            update("active", 6, 4)
            assert request("start", handle)["pending"]
            save(src, edited)
            update("queued", 6, 4)
            worker, = children(proc)
            os.kill(worker, signal.SIGKILL)
            update("active", 7, 5)
            assert request("step", "tick")["value"] == 3
            assert request("start", handle)["pending"]
            save(src, data)
            update("queued", 7, 5)
            stopped, = children(proc)
        assert not Path(f"/proc/{stopped}").exists()

        # Only a project root can start a task. A changed dependency must
        # satisfy the original pin before the checked image can be replaced.
        src.write_text("module app;import lib;async i32 root(){return await lib.run();}"
                       "i32 main(){return 0;}")
        lib = root / "lib.c100"
        lib.write_text("module lib;pub async i32 run(){await yield_now();return 42;}")
        pins = root / "pins"
        subprocess.run([cli, "lock", "--project", root, "--entry", "-o", pins],
                       check=True, timeout=8)
        with serve("--project", root, "--session", name, "--locked", pins):
            assert not request("start", "run")["ok"]
            assert request("start", "root")["pending"]
            lib.write_text(lib.read_text().replace("42", "43"))
            assert request("reload", "1")["error"] == "busy"
            assert request("drain")["value"] == 42
            rejected = request("reload", "1")
            assert not rejected["ok"] and rejected["diagnostics"][0]["code"] == "E0304"
            assert request("start", "root")["generation"] == 1
            assert request("drain")["value"] == 42

        save(lib, lib.read_text().replace("43", "42"))
        with serve("--project", root, "--session", name, "--locked", pins, "--watch"):
            assert request("start", "root")["pending"]
            assert request("poll")["pending"]
            save(lib, lib.read_text().replace("42", "43"))
            update("queued", 1, 1)
            assert request("drain")["value"] == 42
            assert update("rejected", 2, 1)["diagnostics"][0]["code"] == "E0304"
            assert request("start", "root")["pending"]
            fresh = root / "renewed"
            subprocess.run([cli, "lock", "--project", root, "--entry", "-o", fresh],
                           check=True, timeout=8)
            (fresh / "main.c100.lock").replace(pins / "main.c100.lock")
            update("queued", 2, 1)
            assert request("drain")["value"] == 42
            update("active", 3, 2)
            assert request("start", "root")["generation"] == 2
            assert request("drain")["value"] == 43

        src.write_text((examples / "midpoint.c100").read_text() +
                       "async u32 guarded(){await yield_now();return midpoint(40,44);}")
        proof = root / "proof"
        subprocess.run([cli, "prove", src, "--certify", "midpoint", "-o", proof], check=True, timeout=8)
        good = proof.read_bytes()
        for target in (args, ["--project", root, "--session", name]):
            with serve(*target, "--watch", "--require-cert", "midpoint", proof):
                assert request("start", "guarded")["pending"]
                proof.write_bytes(good[:-1])
                update("queued", 1, 1)
                assert request("drain")["value"] == 42
                update("rejected", 2, 1)
                assert request("start", "guarded")["generation"] == 1
                proof.write_bytes(good)
                update("queued", 2, 1)
                assert request("drain")["value"] == 42
                update("active", 3, 2)
        with serve(*args, "--require-cert", "midpoint", proof):
            assert request("start", "guarded")["pending"]
            proof.write_bytes(proof.read_bytes()[:-1])
            assert request("reload", "1")["error"] == "busy"
            assert request("drain")["value"] == 42
            assert not request("reload", "1")["ok"]
            assert request("start", "guarded")["generation"] == 1
            assert request("drain")["value"] == 42

        # A selected task replaces the synchronous main requirement. It
        # never starts implicitly or provides a script for future clients.
        project = ["--project", root, "--session", name]
        selector = ["--async", "read_1"]
        body = (examples / "midpoint.c100").read_text().split("i32 main()", 1)[0] + """
async u32 read_1(){
    await yield_now();
    match(await read_byte()){
        Some(b)=>{return cast<u32>(b);}
        None=>{return 256;}
    }
}
async i32 other(){return 7;}
async bool flag(){return true;}
async i32 argument(i32 n){return n;}
i32 tick(i32 n){return n+1;}
"""
        save(src, body)
        native = ["--native", "/missing/llc", "/missing/ld"]
        for flags in (["--async"], ["--async", ""], ["--async", "a.b"], [*selector, *selector],
                      [*selector, *native], [*native, *selector], [*selector, "--input-hex", "00"],
                      [*selector, "--stdin"]):
            bad = subprocess.run([cli, "serve", *project, *flags], env=offline, timeout=6, capture_output=True)
            assert bad.returncode == 2 and not bad.stdout, (flags, bad)
        bad = subprocess.run([cli, "serve", *args, *selector], env=offline, timeout=6, capture_output=True)
        assert bad.returncode == 2 and not bad.stdout
        for flags in ([], ["--async", "flag"], ["--async", "absent"], ["--async", "argument"],
                      ["--async", "tick", "--watch"]):
            bad = subprocess.run([cli, "serve", *project, *flags], env=offline, timeout=6, capture_output=True)
            assert bad.returncode == 1 and json.loads(bad.stdout)["diagnostics"][0]["code"] == (
                "E0400" if flags else "E0301"), bad
        with serve(*project, *selector, "--extend"):
            assert not request("status").get("pending")
            handle = request("handle", "read_1")["handle"]
            assert request("step", "tick")["value"] == 1
            assert request("start", handle, "--input-hex", "ff")["generation"] == 1
            save(src, body.replace("read_1", "gone") + "i32 main(){return 0;}")
            assert request("reload", "1")["error"] == "busy"
            assert request("drain")["value"] == 255
            assert not request("reload", "1", "--async", "other")["ok"]
            rejected = request("reload", "1")
            assert rejected["revision"] == 1 and rejected["diagnostics"][0]["code"] == "E0400"
            assert request("start", handle, "--input-hex", "00")["generation"] == 1
            assert request("drain")["value"] == 0
            save(src, body.replace("return 256", "return 257"))
            assert request("reload", "1")["revision"] == 2
            assert request("reload", "1")["error"] == "stale revision"
            assert request("step", "tick")["value"] == 2
            assert request("start", handle)["generation"] == 2
            assert request("drain")["value"] == 257
            assert request("start", "other")["generation"] == 2
            assert request("drain")["value"] == 7

        # Entry bodies can change under a lock. A dependency edit
        # requires explicit renewal before queued work can use its bytes.
        helper = "module lib; pub u32 fallback(){return 256;}"
        save(lib, helper)
        watched = body.replace("module demo;", "module demo; import lib;")
        save(src, watched.replace("return 256", "return lib.fallback()"))
        task_pins = root / "task pins"
        task_proof = root / "task proof"

        def issue_task_lock(path):
            subprocess.run([cli, "lock", "--project", root, "--entry", *selector, "-o", path],
                           check=True, timeout=10)

        issue_task_lock(task_pins)
        subprocess.run([cli, "prove", src, "--certify", "midpoint", "-o", task_proof],
                       check=True, timeout=10)
        with serve(*project, "--require-cert", "midpoint", task_proof, "--locked", task_pins,
                   "--watch", *selector):
            assert request("start", "read_1", "--input-hex", "2a")["pending"]
            save(lib, helper.replace("return 256", "return 259"))
            update("queued", 1, 1)
            assert request("drain")["value"] == 42
            assert update("rejected", 2, 1)["diagnostics"][0]["code"] == "E0304"
            assert request("start", "read_1")["generation"] == 1
            fresh = root / "next task pins"
            issue_task_lock(fresh)
            (fresh / "main.c100.lock").replace(task_pins / "main.c100.lock")
            update("queued", 2, 1)
            assert request("drain")["value"] == 256
            update("active", 3, 2)
            assert request("start", "read_1")["generation"] == 2
            assert request("drain")["value"] == 259
            task_proof.unlink()
            assert update("rejected", 4, 2)["diagnostics"][0]["code"] == "E0700"
    print("Named async sessions passed peer handoff, pinning, rollback and worker cleanup")


def named_file_graph(folder):
    """Independent roots and locks for interpreted and native named servers."""
    from contextlib import contextmanager
    from test_seed_native import tool_env
    import time
    import uuid
    cli = folder / "bin/c100"
    tools = tool_env()
    native = ["--native",tools["C100_LLC"],tools["C100_LD"]]
    offline = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
    name = "files-" + uuid.uuid4().hex
    def ask(*args):
        reply = subprocess.run([cli,"client",name,*args],env=offline,capture_output=True,timeout=8)
        assert not reply.returncode and not reply.stderr, (args,reply)
        return json.loads(reply.stdout)

    @contextmanager
    def serve(*args):
        with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=offline) as proc:
            try:
                initial=proc.stdout.readline()
                assert initial and json.loads(initial)["ok"],initial
                yield
                assert ask("stop")["ok"]
                assert proc.wait(timeout=5)==0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()

    def reload(auto, revision, ok):
        if auto:
            deadline = time.monotonic()+12
            while True:
                result = ask("update")
                if result["revision"]==revision+int(ok) and result["ok"]==ok:
                    return result
                assert time.monotonic()<deadline,result
                time.sleep(.025)
        result = ask("reload",str(revision))
        assert result["revision"]==revision+int(ok) and result["ok"]==ok,result
        return result

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        base=Path(tmp)
        root=base/"lib"
        root.mkdir()
        entry=base/"handler $\nfile.c100"
        pin=base/"locks"/"custom $.pin"
        pin.parent.mkdir()
        dep=root/"dep.c100"
        entry.write_text("module handler;import dep;i32 tick(i32 n){return dep.next(n);}")
        (base/"dep.c100").write_text("module dep;pub i32 next(i32 n){return n+99;}")
        (root/"main.c100").write_text("never select a project entry")
        args=[cli,"serve",entry,"--session",name,"--root",root]
        def lock():
            fresh=base/"fresh"
            subprocess.run([cli,"lock",entry,"--root",root,"-o",fresh],check=True,timeout=15)
            fresh.replace(pin)

        for backend in ([],native):
            for auto in (False,True):
                dep.write_text("module dep;pub i32 next(i32 n){return n+1;}")
                lock()
                watched=["--watch"] if auto else []
                with serve(*args,*backend,"--locked",pin,*watched,"--extend"):
                    assert ask("step","tick")["value"]==1
                    handle=ask("handle","tick")["handle"]
                    assert not ask("handle","next")["ok"]
                    fresh=dep.with_suffix(".new")
                    fresh.write_text(dep.read_text().replace("+1","+2"))
                    fresh.replace(dep)
                    assert reload(auto,1,False)["diagnostics"][0]["code"]=="E0304"
                    assert ask("step",handle)["value"]==2
                    lock()
                    reload(auto,1,True)
                    assert ask("step",handle)["value"]==4

        # Only the active generation can resume a pending task. The
        # unpinned replacement takes effect on the next successful reload.
        entry.write_text("module handler; import dep; async i32 job(){await yield_now();return dep.next(40);}")
        with serve(*args):
            assert ask("start","job")["pending"]
            dep.write_text(dep.read_text().replace("+2","+3"))
            assert ask("reload","1")["error"]=="busy"
            assert ask("drain")["value"]==42
            reload(False,1,True)
            assert ask("start","job")["generation"]==2
            assert ask("drain")["value"]==43

        for extra in (["--root",root],["--locked",pin,"--locked",pin],["--locked"],
                      ["--async","tick"],["--native","llc","ld"],["--watch","--watch"]):
            p=subprocess.run([*args,*extra],env=offline,capture_output=True,timeout=5)
            assert p.returncode==2 and not p.stdout,(extra,p)
        # Project servers still require a main when no task is selected.
        (root/"main.c100").write_text("module app;i32 helper(){return 7;}")
        for watch in ([],["--watch"]):
            p=subprocess.run([cli,"serve","--project",root,"--session",name,*watch],
                             env=offline,capture_output=True,timeout=5)
            assert p.returncode==1 and b"E0301" in p.stdout,p

        # With no --root the file grant still routes through the guard.
        entry.write_bytes((Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes())
        proof=base/"mid.cert"
        subprocess.run([cli,"prove",entry,"--certify","midpoint","-o",proof],check=True,timeout=15)
        lock()
        with serve(cli,"serve",entry,"--session",name,"--locked",pin,"--require-cert","midpoint",proof):
            evidence=proof.read_bytes()
            descriptor=dict(function="midpoint",revision=1,scope="typed-ast",status="checked")
            assert ask("status")["activeCertificate"]==descriptor
            proof.write_bytes(evidence[:-1])
            rejected=reload(False,1,False)
            assert rejected["diagnostics"][0]["code"]=="E0700"
            assert rejected["failedCertificate"]=="midpoint" and rejected["activeCertificate"]==descriptor
            assert ask("call","midpoint","40","44")["value"]==42
            proof.write_bytes(evidence)
            reload(False,1,True)

        # Keep a single regular entry and pin basename below each grant.
        saved=pin.with_suffix(".saved")
        pin.replace(saved)
        pin.symlink_to(saved)
        p=subprocess.run([*args,"--locked",pin],env=offline,capture_output=True,timeout=5)
        assert p.returncode==2 and not p.stdout,p
    print("Named file sessions passed independent imports, stale pin rollback and pin refresh")


def live_file_graph(folder):
    """Select an entry by basename, resolve imports and refresh a separate lock."""
    from test_seed_native import tool_env
    cli = folder/"bin/c100"
    tools = tool_env()
    native = ["--native",tools["C100_LLC"],tools["C100_LD"]]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        lib = root/"imports"
        lib.mkdir()
        src = root/'handler $ file.c100'
        dep = lib/"add.c100"
        decoy = root/"add.c100"
        pin = root/"pins"/"custom name.pin"
        pin.parent.mkdir()
        prefix = "module handlers; import add;"
        src.write_text(prefix+"i32 tick(i32 n){return add.delta(n);}")
        decoy.write_text("module add; pub i32 delta(i32 n){return n+90;}")
        (root/"main.c100").write_text("name must never be selected")
        (lib/"main.c100").write_text("nor this one")
        def lock():
            subprocess.run([cli,"lock",src,"--root",lib,"-o",pin],check=True,timeout=15)
        for backend in ([],native):
            dep.write_text("module add; pub i32 delta(i32 n){return n+2;}")
            lock()
            with live_session(cli,src,"--extend","--locked",pin,*backend,"--root",lib) as ask:
                assert ask("step tick")["value"]==2
                dep.write_text("module add; pub i32 delta(i32 n){return n+3;}")
                assert ask("reload 1",False)["diagnostics"][0]["code"]=="E0304"
                assert ask("step @1")["value"]==4
                lock()
                assert ask("reload 1")["revision"]==2
                assert ask("step @1")["value"]==7
                src.write_text(prefix+"i32 help(){return 1;} i32 tick(i32 n){return add.delta(n)+help();}")
                assert ask("reload 2")["revision"]==3
                assert ask("step @1")["value"]==11
                assert ask("call @2")["value"]==1
                pin.rename(pin.with_suffix(".saved"))
                pin.symlink_to(pin.with_suffix(".saved"))
                assert ask("reload 3",False)["revision"]==3
                assert ask("call tick 38")["value"]==42
                pin.unlink()
            src.write_text(prefix+"i32 tick(i32 n){return add.delta(n);}")
        with live_session(cli,src,"--root",lib) as ask:
            assert ask("call tick 39")["value"]==42
        saved = (Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes()
        src.write_bytes(saved)
        proof = root/"proof"
        subprocess.run([cli,"prove",src,"--certify","midpoint","-o",proof],check=True)
        lock()
        for backend in ([],native):
            guard = ["--require-cert","midpoint",proof]
            with live_session(cli,src,*guard,*backend,"--locked",pin) as ask:
                good = proof.read_bytes()
                proof.write_bytes(good[:-1])
                assert ask("reload 1",False)["diagnostics"][0]["code"]=="E0700"
                assert ask("call midpoint 40 44")["value"]==42
                proof.write_bytes(good)
                assert ask("reload 1")["revision"]==2
        for extra in (["--call","tick"],["--step","tick"],["--root",lib],["--locked"],
                      ["--native","/bin/false"],["--native","llc","ld"],["--extend","--extend"]):
            p = subprocess.run([cli,"live",src,"--root",lib,*extra],input=b"quit\n",
                               capture_output=True,timeout=5)
            assert p.returncode==2 and not p.stdout, (extra,p)
        raw = cli.with_name("c100-ir")
        for args in (["--live-file-locked","entry"], ["--live-file","../file"],
                     ["--live-file","entry","--native","/bin/false"],
                     ["--live-file","entry","--require-cert","f"], ["--live-file","entry","status"]):
            p = subprocess.run([raw,*args],capture_output=True,input=b"",timeout=5)
            assert p.returncode==2 and not p.stdout,(args,p)
    named_file_graph(folder)
    print("Standalone file sessions passed independent roots, locks, native edits and proof rollback")


def helper_growth(folder):
    """Opt into private additions for reload and automatic publications."""
    import time
    import uuid
    from test_seed_native import tool_env
    cli = folder/"bin/c100"
    raw = cli.with_name("c100-ir")
    tools = tool_env()
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    offline = {"PATH": ""}
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root/"main.c100"
        base = "module expand;i32 main(){return 41;}"
        more = "module expand;i32 helper(){return 42;}i32 main(){return helper();}"
        for mode in ([src], ["--project",root]):
            for backend in ([],native):
                src.write_text(base)
                with live_session(cli,*mode,"--extend",*backend) as ask:
                    assert ask("handle main")["handle"] == "@1"
                    old = ask("definition main")
                    src.write_text(more)
                    assert ask("reload 1")["revision"] == 2
                    assert ask("call @1")["value"] == 42
                    assert ask("handle helper")["handle"] == "@2"
                    new = ask("definition @1 2")
                    assert new == ask("definition main") and new["start"] > old["start"]
                    assert more[new["start"]:new["end"]] == "i32 main(){return helper();}"
                    edge, = ask("callers @2 2")["callers"]
                    assert edge["handle"] == "@1" and edge["start"] == new["start"]
                    assert not ask("callers @1")["callers"]
                    src.write_text(base)
                    assert ask("reload 2",False)["revision"] == 2
                    assert ask("definition @1") == new
                    assert ask("call @2")["value"] == 42
            for watch in ([],["--watch"]):
                name = "grow-" + uuid.uuid4().hex
                def request(*args):
                    r = subprocess.run([cli,"client",name,*args], capture_output=True,
                                       timeout=10,env=offline,check=True)
                    return json.loads(r.stdout)
                src.write_text(base)
                args = [cli,"serve",*mode,"--session",name,"--extend",*watch]
                with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=offline) as proc:
                    try:
                        assert json.loads(proc.stdout.readline())["revision"] == 1
                        other = root/"next"
                        other.write_text(more)
                        other.replace(src)
                        if watch:
                            deadline = time.monotonic()+10
                            while request("status")["revision"] == 1:
                                assert time.monotonic() < deadline, args
                                time.sleep(0.03)
                        else:
                            assert request("reload","1")["revision"] == 2
                        assert request("call","@1")["value"] == 42
                        assert request("handle","helper")["handle"] == "@2"
                        assert request("stop")["ok"]
                        assert proc.wait(timeout=8) == 0
                    finally:
                        if proc.poll() is None:
                            proc.kill()
        for args in ([cli,"live",src,"--extend","--extend"],
                     [cli,"live","--project",root,"--extend","--extend"],
                     [cli,"check",src,"--extend"], [raw,"--extend","--check"],
                     [raw,"--extend","--extend","--live",src]):
            r = subprocess.run(args,env=offline,input=base.encode(),capture_output=True,timeout=5)
            assert r.returncode==2 and not r.stdout, (args,r)
    print("Standalone private helpers passed live, named, watched and native reloads")


def shared_float_calls(folder):
    import uuid
    from test_seed_native import tool_env
    tools = tool_env()
    cli = folder/"bin/c100"
    env = {"PATH": ""}
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root/"main.c100"
        original = "module sample; f64 work(f64 x){return -x;} i32 main(){return 0;}"
        for mode in ([src], ["--project",root]):
            for backend in ([], native):
                name = "bits-"+uuid.uuid4().hex

                def request(*tokens):
                    r = subprocess.run([cli,"client",name,*tokens], env=env, check=True,
                                       capture_output=True, timeout=10)
                    return json.loads(r.stdout)

                src.write_text(original)
                args = [cli,"serve",*mode,"--session",name,*backend]
                with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
                    try:
                        opening = json.loads(proc.stdout.readline())
                        assert opening["revision"] == 1, (args, opening)
                        handle = request("handle","work")["handle"]
                        assert not request("call",handle,"--bits","0")["ok"]
                        tokens = ("call",handle,"--bits","7ff0000000000001")
                        assert request(*tokens)["result_bits"] == "fff0000000000001"
                        src.write_text(original.replace("-x","x"))
                        assert request("reload","1")["revision"] == 2
                        assert request(*tokens)["result_bits"] == "7ff0000000000001"
                        assert request("stop")["ok"]
                        assert proc.wait(timeout=5) == 0
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait()
    print("Shared VM and native IEEE calls passed in files and projects")


def shared_pool_calls(folder):
    """A named server controls pool eligibility and each client chooses its own calls."""
    import time
    import uuid
    from test_seed_native import tool_env
    tools = tool_env()
    cli, raw = folder/"bin/c100", folder/"bin/c100-ir"
    env = {"PATH": ""}
    native = ["--native", tools["C100_LLC"], tools["C100_LD"]]
    name = "maps-"+uuid.uuid4().hex
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root = Path(tmp)
        src = root/"main.c100"
        leaf = root/"worker.c100"
        worker = "#pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}"
        caller = """i32 run(i32 x){
    auto a=[0,x,2,3];auto b=[0,0,0,0];
    parallel_map(a,b,inc,2);
    parallel_map(b,a,inc,3);
    return a[1];
}
i32 main(){return run(40);}
"""
        src.write_text("module main;"+worker+caller)
        session = ["--session", name]
        for args in ([cli,"serve",src,*session,"--allow-pool"],
                     [cli,"serve",src,*session,"--allow-pool",*native,"--allow-pool"],
                     [cli,"serve","--project",root,*session,"--async","run","--allow-pool"],
                     [cli,"watch",src,*native,"--allow-pool"],
                     [cli,"serve",src,*session,"--allow-threads"],
                     [cli,"serve",src,*session,"--allow-threads",*native,"--allow-threads"],
                     [cli,"serve",src,*session,"--allow-pool",*native,"--allow-threads"],
                     [cli,"serve","--project",root,*session,*native,"--allow-threads","--allow-pool"],
                     [cli,"watch",src,*native,"--allow-threads"],
                     [raw,"--allow-threads","--serve",name,src],
                     [raw,"--allow-threads","--allow-pool","--serve",name,src,*native[1:]],
                     [raw,"--allow-threads","--client",name,"status"],
                     [raw,"--allow-pool","--serve",name,src],
                     [raw,"--allow-pool","--client",name,"status"],
                     [raw,"--allow-pool","--live-native",src,*native[1:]]):
            r = subprocess.run(args,env=env,input=b"",capture_output=True,timeout=5)
            assert r.returncode==2 and not r.stdout, (args,r)

        def request(*tokens):
            r = subprocess.run([cli,"client",name,*tokens], env=env, check=True,
                               capture_output=True, timeout=10)
            return json.loads(r.stdout)

        def lock(dest):
            subprocess.run([cli,"lock","--project",root,"--entry","-o",dest],
                           check=True, timeout=10)

        def idle_fds(proc):
            # A reply can reach the client before close(2). A watched
            # server also opens the source every 100 ms. Sample only
            # during the idle poll(2) on Linux x86-64, on both sides.
            pid = Path(f"/proc/{proc.pid}")
            syscall = pid/"syscall"
            deadline = time.monotonic()+2
            while time.monotonic() < deadline:
                if syscall.read_text().startswith("7 "):
                    files = list((pid/"fd").iterdir())
                    if syscall.read_text().startswith("7 "):
                        return files
                time.sleep(0.005)
            raise AssertionError(("server did not return to poll", proc.args))

        base = src.read_text()
        for i, (backend, watched, project) in enumerate((
            ("",False,False), ("pool",True,False), ("threads",True,False),
            ("pool",False,True), ("threads",False,True),
        )):
            allowed = bool(backend)
            grant, flag = "--allow-"+backend, "--"+backend
            src.write_text(base)
            scope = [src,*session]
            if project:
                src.write_text("module main;import worker;"+caller.replace(",inc,",",worker.inc,"))
                leaf.write_text("module worker;pub "+worker)
                pins = root/f"pins{i}"
                lock(pins)
                scope = ["--project",root,*session,"--locked",pins]
            opts = ["--extend",*native]
            if allowed:
                opts.append(grant)
            if watched:
                opts = ["--watch","--root",root,grant,*native]
            args = [cli,"serve",*scope,*opts]
            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as proc:
                try:
                    line = proc.stdout.readline()
                    assert line, (args, proc.stderr.read())
                    opening = json.loads(line)
                    for candidate in ("pool","threads"):
                        key = candidate+"_allowed"
                        assert opening.get(key) is (True if backend==candidate else None), opening
                        assert request("status").get(key, False) is (backend==candidate)
                    handle = request("handle","run")["handle"]
                    assert request("call",handle,"40")["value"] == 42
                    fds = idle_fds(proc)
                    for option in ("--pool","--threads"):
                        assert not request("step",handle,option,option)["ok"]
                        if option!=flag:
                            assert not request("step",handle,option)["ok"]
                    assert not request("step",handle,"--pool","--threads")["ok"]
                    if allowed:
                        assert request("step",handle,flag)["value"] == 2
                        trap = request("call",handle,flag,"89")
                        assert trap == request("call",handle,"89") and trap["trap"] == "T0004", trap
                        if project:
                            assert trap["origin"] == "worker"
                            leaf.write_text(leaf.read_text().replace("n+1", "n+2"))
                            assert request("reload","1")["diagnostics"][0]["code"] == "E0304"
                            assert request("call",handle,flag,"40")["value"] == 42
                            fresh = root/f"new{i}"
                            lock(fresh)
                            (fresh/"main.c100.lock").replace(pins/"main.c100.lock")
                            patch = request("reload","1")
                            assert patch["native_emitted"] == 1 and patch["native_reused"] == 2, patch
                        assert request("step",handle,flag)["value"] == (6 if project else 4)
                    current = idle_fds(proc)
                    assert len(current) == len(fds), (args, fds, current)
                    assert not children(proc)
                    assert request("stop")["ok"]
                    assert proc.wait(timeout=5) == 0
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
    print("Named native call permissions, pinned map reload and worker drainage passed")


def shared_sessions(folder):
    """Serve one fixed source, even when multiple clients race to publish."""
    shared_float_calls(folder)
    shared_pool_calls(folder)
    from concurrent.futures import ThreadPoolExecutor
    import socket
    import struct
    import uuid

    cli = folder/"bin/c100"
    name = "s-"+uuid.uuid4().hex
    env = dict(PATH="", CC="/missing", C100_LLC="/missing", C100_LD="/missing")

    def request(*args, status=0):
        r = subprocess.run([cli,"client",name,*args],env=env,capture_output=True,timeout=8)
        assert r.returncode == status, (r.returncode,r.stderr)
        if status:
            assert not r.stdout
            return None
        assert not r.stderr and r.stdout.count(b"\n")==1
        return json.loads(r.stdout)

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        src = Path(tmp)/"program $ edits.c100"
        base = "module hot;i32 tick(i32 n){return n+1;}i32 read(){return tick(42);}"
        src.write_text(base)
        server = [cli,"serve",src,"--session",name]
        request("status",status=2)
        with subprocess.Popen(server,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE) as proc:
            try:
                assert json.loads(proc.stdout.readline())["revision"]==1
                duplicate = subprocess.run(server,capture_output=True,env=env,timeout=4)
                assert duplicate.returncode==2 and not duplicate.stdout
                assert request("step","tick")["value"]==1
                handle = request("handle","tick")["handle"]
                assert request("call",handle,"3")["value"]==4
                assert request("call",handle,"2147483647")["trap"]=="T0001"
                for invalid in (("quit",),("stop","1"),("status\nstop",),("reload","0"),("call","nope")):
                    assert not request(*invalid)["ok"]
                addr = b"\0c100.vm1."+struct.pack("<I",os.geteuid())+name.encode()
                # A full packet reaches the command parser. A larger packet
                # must be discarded before its truncated prefix is visible.
                for count in (32768, 32769):
                    with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
                        peer.settimeout(5)
                        peer.connect(addr)
                        peer.sendall(b"x" * count)
                        reply = peer.recv(32768)
                        if count == 32768:
                            assert json.loads(reply)["error"] == "invalid command"
                        else:
                            assert not reply, reply[:200]
                # A bad packet cannot be joined with a later request.
                for data in (b"stop",b"stop\0\0",b"step\0tick\0extra",b"status\0"*5000,b""):
                    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as sock:
                        sock.connect(addr)
                        if data:
                            sock.sendall(data)
                assert request("status")["revision"]==1
                src.write_text(base.replace("n+1","true"))
                assert not request("reload","1")["ok"]
                assert request("call","read")["value"]==43
                src.write_text(base.replace("n+1","n+2"))
                with ThreadPoolExecutor(8) as pool:
                    results = list(pool.map(lambda _:request("reload","1"),range(8)))
                assert sum(item["ok"] for item in results)==1,results
                assert all(item["revision"]==2 for item in results)
                assert request("step",handle)["value"]==3
                assert request("call","read")["value"]==44
                same = request("reload","2")
                assert same["semantic_checked"]==0 and same["semantic_reused"]==2
                assert len(os.listdir(f"/proc/{proc.pid}/fd"))==4
                assert request("stop")["ok"]
                assert proc.wait(timeout=4)==0 and not proc.stdout.read() and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()
        request("status",status=2)
        # A client must not publish a truncated reply or retry a lost one.
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as listener:
            listener.settimeout(5)
            listener.bind(addr)
            listener.listen(1)
            for count in (32768, 32769, 0):
                reply = b"{}" + b" " * (count - 3) + b"\n" if count else b""
                with subprocess.Popen([cli, "client", name, "status"], env=env,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                    try:
                        peer, _ = listener.accept()
                        with peer:
                            peer.settimeout(5)
                            assert peer.recv(32768) == b"status\0"
                            if reply:
                                peer.sendall(reply)
                        out, err = client.communicate(timeout=5)
                        if count == 32768:
                            assert client.returncode == 0 and out == reply and not err
                        else:
                            assert client.returncode == 2 and not out, (client.returncode, out[:200], err)
                    finally:
                        if client.poll() is None:
                            client.kill()
        proof = Path(tmp)/"proof"
        src.write_bytes((Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes())
        subprocess.run([cli,"prove",src,"--certify","midpoint","-o",proof],check=True)
        with subprocess.Popen([*server,"--require-cert","midpoint",proof],
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) as proc:
            try:
                assert json.loads(proc.stdout.readline())["ok"]
                proof.write_bytes(proof.read_bytes()[:-1])
                assert not request("reload","1")["ok"]
                assert request("call","midpoint","4","6")["value"]==5
                assert request("stop")["revision"]==1
                assert proc.wait(timeout=4)==0
            finally:
                if proc.poll() is None:
                    proc.kill()
        import time

        def await_update(revision, ok):
            deadline = time.monotonic()+6
            while time.monotonic() < deadline:
                report = request("update")
                if report["revision"] == revision and report["ok"] == ok:
                    return report
                time.sleep(.02)
            raise AssertionError(report)

        src.write_text(base)
        with subprocess.Popen([*server,"--watch"],stdout=subprocess.PIPE,env=env) as proc:
            try:
                assert json.loads(proc.stdout.readline()) == request("update")
                assert request("step","tick")["value"] == 1
                replace = src.with_suffix(".tmp")
                replace.write_text(base.replace("n+1","true"))
                os.replace(replace,src)
                assert await_update(1,False)["diagnostics"]
                assert request("status")["ok"] and request("call","read")["value"]==43
                replace.write_text(base.replace("n+1","n+2"))
                os.replace(replace,src)
                assert await_update(2,True)["semantic_reused"]==1
                assert request("step","tick")["value"]==3
                src.unlink()
                assert await_update(2,False)["error"]=="source unavailable"
                assert request("call","read")["value"]==44
                src.write_text(base)
                await_update(3,True)
                time.sleep(.25)
                assert request("stop")["revision"]==3
                assert proc.wait(timeout=4)==0
            finally:
                if proc.poll() is None:
                    proc.kill()
        src.write_bytes((Path(__file__).resolve().parents[1]/"examples/midpoint.c100").read_bytes())
        subprocess.run([cli,"prove",src,"--certify","midpoint","-o",proof],check=True)
        with subprocess.Popen([*server,"--watch","--require-cert","midpoint",proof],
                              stdout=subprocess.PIPE,env=env) as proc:
            try:
                assert json.loads(proc.stdout.readline())["revision"]==1
                saved = proof.read_bytes()
                proof.write_bytes(saved[:-1])
                assert await_update(1,False)["diagnostics"]
                assert request("call","midpoint","4","6")["value"]==5
                proof.write_bytes(saved)
                assert await_update(2,True)["semantic_reused"]==0
                request("stop")
                assert proc.wait(timeout=4)==0
            finally:
                if proc.poll() is None:
                    proc.kill()
        # Native tools are fixed by the server. Clients cannot change the
        # tool paths, the source, or the guard during a reload.
        from test_seed_native import tool_env
        tools = tool_env()
        backend = ["--native", tools["C100_LLC"], tools["C100_LD"]]
        guard = ["--require-cert", "midpoint", proof]
        original = src.read_text()
        for watched in (False, True):
            src.write_text(original)
            opts = [*guard, *backend, "--extend"]
            if watched:
                opts.append("--watch")
            with subprocess.Popen([*server,*opts],stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env) as proc:
                try:
                    startup = proc.stdout.readline()
                    assert startup and json.loads(startup)["native"], (startup,proc.poll())
                    handle = request("handle","midpoint")["handle"]
                    assert request("call",handle,"4","6")["value"]==5
                    assert not request("reload","1",*backend)["ok"]
                    proof.write_bytes(saved[:-1])
                    failure = await_update(1,False) if watched else request("reload","1")
                    assert failure["diagnostics"][0]["code"]=="E0700",failure
                    assert request("call",handle,"4","6")["value"]==5
                    proof.write_bytes(saved)
                    fixed = await_update(2,True) if watched else request("reload","1")
                    assert fixed["ok"] and fixed["revision"]==2 and fixed["native_emitted"]==0, fixed
                    replace.write_text(original+"\ni32 extra(){return 42;}\n")
                    os.replace(replace,src)
                    more = await_update(3,True) if watched else request("reload","2")
                    assert more["ok"] and more["native_emitted"]==3,more
                    assert request("call","extra")["value"]==42
                    assert request("call",handle,"4","6")["value"]==5
                    assert request("stop")["ok"] and proc.wait(timeout=8)==0
                finally:
                    if proc.poll() is None:
                        proc.kill()
        for flags in (backend+backend, backend[:-1], ["--native","llc","ld"], guard+guard,
                      ["--watch","--watch"], ["--extend","--extend"]):
            result = subprocess.run([*server,*flags],env=env,capture_output=True,timeout=5)
            assert result.returncode==2 and not result.stdout,(flags,result)
        failed = subprocess.run([*server,"--native","/bin/false",backend[2]],
                                env=env,capture_output=True,timeout=10)
        assert failed.returncode==1 and json.loads(failed.stdout)["error"]=="worker failed", failed
        request("status",status=2)
        for args in ([*server,"extra"],[cli,"client",name],[*server[:-1],"x"*65],
                     [*server[:-1],"bad/name"],[*server[:-1],"bad name"]):
            assert subprocess.run(args,env=env,capture_output=True,timeout=4).returncode==2
    print("Standalone shared sessions passed race, rollback, reuse, peer framing and proof checks")
    named_async(folder)
