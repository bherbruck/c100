"""Native publication and rollback in the standalone compiler."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import resource
import shutil
import subprocess
import tempfile
import time

from test_seed_native import BUILD, ROOT, SEEDS, oracle, scalar_fixtures, tool_env
from test_seed_stream import command, compile_module


ENV = {"PATH": "", "C100_LLC": "/missing", "C100_LD": "/missing",
       "C100_CLANG": "/missing", "LD_PRELOAD": ""}


def native(exe, source, tools):
    return [exe, "--live-native", source, tools["C100_LLC"], tools["C100_LD"]]


def batch(args, lines, status=0):
    proc = subprocess.run(args, input=lines, capture_output=True, timeout=30,
                          env=ENV, text=True)
    assert proc.returncode == status, (args, proc.returncode, proc.stdout, proc.stderr)
    return [json.loads(line) for line in proc.stdout.splitlines()]


def differential(exe, source, tools):
    count = 0
    for name, text, expected in scalar_fixtures():
        source.write_text(text)
        oracle(source, text, expected)
        args = native(exe, source, tools)
        first, actual = batch(args, "call main\nquit\n")
        assert first["native"] and first["revision"] == 1, (name, first)
        if isinstance(expected, int):
            assert actual["value"] == expected, (name, actual)
        else:
            code, span = expected
            start = text.encode().index(span.encode())
            assert (actual["trap"], actual["start"], actual["end"]) == (
                code, start, start+len(span.encode())), (name, actual)
        count += 1

    # A live command can also select a non-main function. Compare VM-specific
    # fuel sites, the signed limits of the packet format and void results.
    source.write_text("""module select;
i32 busy(){while(true){}return 42;}
void noop(){}
i64 low(i64 x){return x;}
u64 high(u64 x){return x;}
bool invert(bool x){return !x;}
i8 tiny(i32 x){return cast<i8>(x);}
i32 pre(i32 x) #requires(x>=0){return x;}
""")
    calls = """call noop
call low -9223372036854775808
call high 18446744073709551615
call invert true
call tiny 128
call pre -1
call busy
quit
"""
    result = batch(native(exe, source, tools), calls)
    assert result[1:] == batch([exe, "--live", source], calls)[1:], result
    assert result[-1]["trap"] == "T0010"
    # Exhaust the guest cell limit before the recursion limit. The caller
    # site must match the standalone VM, including the final parenthesis.
    slots = "".join(f"i32 a{i}=n;" for i in range(514))
    source.write_text("module p;i32 foo(i32 n){" + slots +
                      "if(n==0){return 0;}return foo(n-1);}")
    calls = "call foo 511\nquit\n"
    result = batch(native(exe, source, tools), calls)
    assert result[1:] == batch([exe, "--live", source], calls)[1:], result
    assert result[-1]["trap"] == "T0010"

    params = ",".join(f"i32 x{i}" for i in range(64))
    source.write_text("module many;i32 test("+params+"){return x63;}")
    calls = "call test "+" ".join(map(str, range(64)))+"\nquit\n"
    assert batch(native(exe, source, tools), calls)[1]["value"] == 63
    source.write_text("module many;i32 test("+params+",i32 x64){return x64;}")
    failed, = batch(native(exe, source, tools), "", 1)
    assert failed["diagnostics"][0]["code"] == "E0200"
    return count


def floating_calls(exe, source, tools):
    """Interactive IEEE encodings are opaque, including signaling NaNs."""
    text = """module exact;
f32 small(f32 x){return x;}
f64 wide(f64 x){return x;}
f64 scale(f64 x,i32 y,bool minus){if(minus){return -x;}return fma(x,2.0,cast<f64>(y));}
f32 zero(){return -0.0;}
i32 integer(f32 x){return cast<i32>(x);}
i32 inc(i32 x){return x+1;}
"""
    lines, words = [], []
    for function, ty, values in [
            ("small", "f32", ["00000000", "80000000", "00000001", "7F800000",
                              "ff800000", "7f800001", "ffc0ff01", "ffffffff"]),
            ("wide", "f64", ["0000000000000000", "8000000000000000", "0000000000000001",
                             "7ff0000000000000", "fff0000000000000", "7ff0000000000001",
                             "FFF81ABCDEF12345", "ffffffffffffffff"])]:
        for word in values:
            lines.append(f"call {function} --bits {word}")
            words.append((ty, word.lower()))
    lines += ["call scale --bits 4034000000000000 2 false",
              "call scale --bits 0000000000000001 3 true",
              "call scale --bits 7ff0000000000001 1 false", "call zero --bits"]
    words += [("f64", "4045000000000000"), ("f64", "8000000000000001"),
              ("f64", "7ff8000000000000"), ("f32", "80000000")]
    bad = ["zero", "zero --bits 0", "inc --bits 1", "small 00000000",
           "small --bits", "small --bits 1234567", "small --bits 012345678",
           "small --bits ff00g000", "small --bits -0000001", "small --bits 0x123456",
           "wide --bits 3f800000", "wide --bits 0000000000000000 extra",
           "scale --bits 0000000000000000 1 1", "integer 42"]
    lines += ["call "+case for case in bad]
    lines += ["step inc", "call integer --bits 7f800000", "call integer --bits 42280000",
              "step inc", "quit"]
    source.write_text(text)
    vm = [exe, "--live", source]
    args = native(exe, source, tools)
    commands = "\n".join(lines)+"\n"
    rows = batch(vm, commands)[1:]
    assert batch(args, commands)[1:] == rows
    assert len(rows) == len(lines)-1
    for row, (ty, word) in zip(rows, words):
        assert row["ok"] and row["type"] == ty and row["result_bits"] == word, row
        assert "value" not in row
    for row in rows[len(words):-4]:
        assert row["error"] == "invalid scalar arguments", row
    assert rows[-3]["trap"] == "T0009" and rows[-2]["value"] == 42
    assert rows[-4]["value"] == 1 and rows[-1]["value"] == 2

    for argv in (vm, args):
        source.write_text(text)
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=ENV, text=True) as proc:
            def query(line):
                print(line, file=proc.stdin, flush=True)
                return json.loads(proc.stdout.readline())

            try:
                assert json.loads(proc.stdout.readline())["revision"] == 1
                target = query("handle small")["handle"]
                call = f"call {target} --bits 7f800001"
                assert query(call)["result_bits"] == "7f800001"
                source.write_text(text.replace("return x;", "return -x;", 1))
                update = query("reload 1")
                assert update["revision"] == 2, update
                if argv == args:
                    assert update["native_emitted"] == 1 and update["native_reused"] == 5
                assert query(call)["result_bits"] == "ff800001"
                source.write_text(text.replace("f32 small(f32", "f64 small(f64"))
                assert not query("reload 2")["ok"]
                assert query(call)["result_bits"] == "ff800001"
            finally:
                proc.communicate("quit\n", timeout=10)
            assert proc.returncode == 0
    factory = """module factory;
type FloatOp=fn(f32)->f32;
FloatOp select(f64 x){
    #check(x==1.0);
    return fn(f32 v)->f32{return -v;};
}
"""
    for argv in (vm, args):
        source.write_text(factory)
        with loan_session(argv) as ask:
            assert not ask("call select 1")["ok"]
            assert ask("call select --bits 0000000000000000")["trap"] == "T0003"
            target = ask("call select --bits 3ff0000000000000")["handle"]
            assert not ask(f"call {target} 0")["ok"]
            assert ask(f"call {target} --bits 7f800001")["result_bits"] == "ff800001"
            source.write_text(factory.replace("return -v;", "return v;"))
            assert ask("reload 1")["ok"]
            assert ask(f"call {target} --bits 7f800001")["result_bits"] == "7f800001"

    print("Exact f32/f64 live arguments, traps, patching and rollback passed")


def floating_relocation(exe, source, tools):
    """A moved decimal, signed zero or contextual integer keeps every limb."""
    text = """module exact;
i32 pad(){return 1;}
f32 small(){return -0.0;}
const f64 NEXT_UP=1.0000000000000002;
f64 wide(){return NEXT_UP;}
f64 integral(){return 42;}
f32 tiny(){return 1.401298464324817e-45;}
f64 scaled(f64 x){f64 a=x+2.0;return a*0.5;}
i32 trap(){return cast<i32>(1e400);}
i32 main(){return cast<i32>(integral());}
"""
    vm = [exe, "--live", source]
    fast = native(exe, source, tools)
    checks = [("small --bits", "80000000"), ("wide --bits", "3ff0000000000001"),
              ("integral --bits", "4045000000000000"), ("tiny --bits", "00000001"),
              ("scaled --bits 4000000000000000", "4000000000000000")]
    for argv in (vm, fast):
        source.write_text(text)
        with loan_session(argv) as ask:
            handle = ask("handle wide")["handle"]
            # Keep or change token and instruction counts separately.
            # A shift beyond 4095 also exercises the per-cell fallback.
            for rev, expr in enumerate(("1+1", "(1)", " 1 ", "1+2+3", "1", "1", "1", "1", "1"), 1):
                current = text.replace("return 1;", f"return {expr};")
                if rev == 6:
                    current = current.replace("return 1;", "{}"*2048 + "return 1;")
                if rev == 8:
                    current = current.replace("return 1;", "i32 n=0;" + "n=n+1;"*200 + "return n;")
                source.write_text(current)
                update = ask(f"reload {rev}")
                assert update["ok"] and update["revision"] == rev+1, update
                assert update["semantic_checked"] == 1 and update["semantic_reused"] == 7, update
                if argv == fast:
                    assert update["native_emitted"] == 1 and update["native_reused"] == 7, update
                for call, bits in checks:
                    answer = ask("call " + call)
                    assert answer.get("result_bits") == bits, (rev, call, answer)
                trap = ask("call trap")
                assert trap["trap"] == "T0009" and current[trap["start"]:trap["end"]] == "cast<i32>(1e400)", trap
                assert ask("call main")["value"] == 42
                # Fail after other functions were reused. The handle and
                # the old payload must still refer to the committed image.
                source.write_text(current.replace("return NEXT_UP", "return missing"))
                rejected = ask(f"reload {rev+1}")
                assert not rejected["ok"] and rejected["revision"] == rev+1, rejected
                assert ask(f"call {handle} --bits")["result_bits"] == "3ff0000000000001"
            # A resource rejection cannot expose partially restored code.
            oversized = text.replace("return 1;", "i32 n=0;" + "n=n+1;"*1024 + "return n;")
            source.write_text(oversized)
            refused = ask(f"reload {rev+1}")
            assert not refused["ok"] and refused["revision"] == rev+1, refused
            issue = refused["diagnostics"][0]
            assert (issue["code"], issue["resource"], issue["limit"]) == (
                "E0200", "temporary-slots-per-function", 1024), issue
            assert ask("call small --bits")["result_bits"] == "80000000"

        # Even an unused pointer parameter prevents a scalar cache hit.
        pointer = text.replace("i32 pad()", "i32 pad(f32* p)")
        source.write_text(pointer)
        with loan_session(argv) as ask:
            source.write_text(pointer.replace("return 1;", "return 2;"))
            update = ask("reload 1")
            assert update["ok"] and update["semantic_checked"] == 8, update
            assert ask("call main")["value"] == 42


def float_record_relocation(exe, source, tools):
    text = """module coordinates;
f64 before(f64 n){return make(n).wide;}
i32 pad(){return 1;}
struct Pair { f32 tiny; bool valid; f64 wide; };
Pair make(f64 n){Pair p=Pair{tiny:1.401298464324817e-45,valid:true,wide:n};Pair q=p;return q;}
f32 read(Pair p){return p.tiny;}
f32 small(){return read(make(0.0));}
f64 zero(){return Pair{tiny:1.0,valid:false,wide:-0.0}.wide;}
i32 trap(){return cast<i32>(make(1e400).wide);}
i32 main(){return cast<i32>(before(42.0));}
"""
    vm = [exe, "--live", source]
    for args in (vm, native(exe, source, tools)):
        source.write_text(text)
        with loan_session(args) as ask:
            handle = ask("handle before")["handle"]
            for rev, expr in enumerate(("1+1", "(1)", "1", "1+2+3", "1+2+3", "(1)", "(1)"), 1):
                current = text.replace("return 1;", f"return {expr};")
                if rev == 3:
                    current = current.replace("return 1;", "{}"*2048+"return 1;")
                # Change only the record producer, move its users, then
                # restore it. The existing handle must see each version.
                if rev in (5, 6):
                    current = current.replace("1.401298464324817e-45", "-0.0")
                source.write_text(current)
                update = ask(f"reload {rev}")
                assert update["ok"] and update["semantic_checked"] == 1, update
                assert update["semantic_reused"] == 7, update
                if args != vm:
                    assert update["native_emitted"] == 1 and update["native_reused"] == 7, update
                calls = ["call before --bits 7ff8000000000042", "call zero --bits",
                         "call small --bits", "call main", "call trap"]
                cold = batch(vm, "\n".join(calls+["quit", ""]))
                replies = [ask(c) for c in calls]
                assert replies == [{**r, "revision":rev+1} for r in cold[1:]], replies
                assert [r["result_bits"] for r in replies[:3]] == [
                    "7ff8000000000042", "8000000000000000", "80000000" if rev in (5, 6) else "00000001"]
                assert replies[3]["value"] == 42
                trap = replies[4]
                assert trap["trap"] == "T0009" and current[trap["start"]:trap["end"]] == "cast<i32>(make(1e400).wide)"
                assert ask("call make --bits 0000000000000000")["error"] == "invalid scalar arguments"
                for bad in (current.replace("f32 tiny", "f64 tiny"),
                            current.replace("p.tiny", "p.missing")):
                    source.write_text(bad)
                    rejected = ask(f"reload {rev+1}")
                    assert not rejected["ok"] and rejected["revision"] == rev+1, rejected
                    assert ask(f"call {handle} --bits 7ff8000000000042")["result_bits"] == "7ff8000000000042"


def floating_constants(exe, source, tools):
    from test_seed_float_native import SKIPPED_FLOATS
    base = SKIPPED_FLOATS
    for args in ([exe, "--live", source], native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for text, code in ((base.replace("ENABLE=false", "ENABLE=true"), "E0400"),
                               (base.replace("N+1.0", "N%1.0"), "E0400"),
                               (base.replace("!LOWER && UPPER", "LOWER && UPPER"), "E0701")):
                source.write_text(text)
                row = ask("reload 1")
                assert not row["ok"] and row["diagnostics"][0]["code"] == code and row["revision"] == 1, row
                assert ask("call main")["value"] == 42
            source.write_text(base.replace("return 42", "return 43"))
            assert ask("reload 1")["revision"] == 2
            assert ask("call main")["value"] == 43


def nested_float_reload(exe, source, tools):
    from test_seed_float import NESTED
    for args in ([exe, "--live", source], native(exe, source, tools)):
        source.write_text(NESTED)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            # Failed inference, an incompatible typed operand and a
            # changed third argument in a callback contract all roll back.
            for bad in (NESTED.replace("Small q=", "auto q="),
                        NESTED.replace("),y,0.0)", "),wide,0.0)"),
                        NESTED.replace("arg==abs(fma(1,2,3))", "arg==abs(fma(1,2,4))")):
                source.write_text(bad)
                row = ask("reload 1")
                assert not row["ok"] and row["revision"] == 1 and row["diagnostics"][0]["code"] == "E0400", row
                assert ask("call main")["value"] == 42
            source.write_text(NESTED.replace("y,abs(fma(1,2,3))", "y,abs(fma(1,2,4))"))
            assert ask("reload 1")["revision"] == 2
            assert ask("call main")["value"] == 47


def propagated_float_reload(exe, source, tools):
    from test_seed_float import PROPAGATED
    for args in ([exe, "--live", source], native(exe, source, tools)):
        source.write_text(PROPAGATED)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for bad, code in (("auto extra=abs(Some(-2.0)?);", "E0400"),
                              ("i32 extra=abs(Some(2)?);", "E0400"),
                              ("auto extra=finite(Some(-2.0)?);", "E0400"),
                              ("auto extra=fma(1,None?,2);", "E0400"),
                              ("auto p=alloc(1);Small extra=abs(None?);free(p);", "E0500")):
                mark = "Small a=abs(Some(-2.0)?);"
                source.write_text(PROPAGATED.replace(mark, bad + mark))
                row = ask("reload 1")
                assert not row["ok"] and row["revision"] == 1 and row["diagnostics"][0]["code"] == code, row
                assert ask("call main")["value"] == 42
            source.write_text(PROPAGATED.replace("x,Ok(7)?", "x,Ok(8)?"))
            assert ask("reload 1")["revision"] == 2
            assert ask("call main")["value"] == 43


def fp_worker(exe, source, tools, commands):
    log = source.with_suffix(".fp-trace")
    args = [shutil.which("strace"), "-f", "-qq", "-xx", "-s", "1048576",
            "-e", "trace=pwrite64", "-o", log, *native(exe, source, tools)]
    results = batch(args, commands)[1:]
    assert results == batch([exe, "--live", source], commands)[1:]
    writes = [bytes.fromhex(raw.replace("\\x", "")) for raw in
              re.findall(r'pwrite64\(\d+, "([^"]*)", ', log.read_text())]
    module, startup, *packets = writes
    assert not any(startup) and len(packets) == len(results)
    return module, packets, results


def live_fp_controls(exe, source, tools):
    """Count real probes in a replay of the emitted worker and its requests."""
    import struct

    text = """module controls;
i32 identity(i32 n){return n;}
i32 fold(i32 n){
    if(n==0){return 0;}
    f64 x=1.0;
    if(n<0){return cast<i32>(cast<f64>(1/(n+1)));}
    while(n>0){x=(x+2.0)*1.0;n=n-1;}
    return cast<i32>(x);
}
i32 both(i32 n){
    f32 y=cast<f32>(n);
    i32 m=identity(n);
    if(m==1){return cast<i32>(y+3.0);}
    return cast<i32>(y-2.0);
}
i32 nested(i32 n){
    f64 y=cast<f64>(n);
    i32 m=fold(n);
    return cast<i32>(y+cast<f64>(m));
}
"""
    source.write_text(text)
    commands = "call fold 0\ncall fold 40\ncall fold -1\ncall both 1\ncall both 9\ncall nested 5\nquit\n"
    module, packets, results = fp_worker(exe, source, tools, commands)
    assert module.count(b"%fpReady = alloca i1") == 3
    # Use the unused last argument of these one-argument packets to
    # induce FTZ at probe K. Keep the actual control reads and guards.
    hook = b"define i1 @fpEnv() {\n"
    report = b"  call void @write(i64 1, ptr %a, i64 16)"
    assert module.count(hook) == module.count(report) == 1
    module = module.replace(hook, b"""@probes = internal global i32 0
@badControl = internal constant i32 40832
define i1 @fpEnv() {
  %prior = load i32, ptr @probes
  %count = add i32 %prior, 1
  store i32 %count, ptr @probes
  %stop = load i32, ptr getelementptr (i32, ptr @request, i32 192)
  %bad = icmp eq i32 %count, %stop
  br i1 %bad, label %fault, label %probe
fault:
  call void asm sideeffect "ldmxcsr ($0)", "r,~{memory}"(ptr @badControl)
  br label %probe
probe:
""").replace(report, b"  call void @write(i64 1, ptr @probes, i64 4)\n"+report)
    obj, worker = source.with_suffix(".fp.o"), source.with_suffix(".fp")

    def run(index, fault=0):
        packet = packets[index]
        assert len(packet) == 193*4 and not any(packet[-4:])
        reply = subprocess.run([worker], input=packet[:-4]+struct.pack("<i", fault),
                               check=True, capture_output=True, timeout=5)
        return struct.unpack("<5i", reply.stdout)

    for level in (0, 2):
        subprocess.run([tools["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, "-"],
                       input=module, check=True, timeout=15)
        subprocess.run([tools["C100_LD"], "-o", worker, obj], check=True, timeout=15)
        for i, (expected, value) in enumerate(((0, 0), (1, 81), (0, None), (2, 4), (2, 7), (3, 16))):
            count, code, a, b, c = run(i)
            assert count == expected, (i, count)
            if value is None:
                assert code == -2 and run(i, 1) == (count, code, a, b, c)
            else:
                assert code > 0 and c == value == results[i]["value"]
        for i, k, owner, site in ((1, 1, "fold", "x+2.0"), (3, 2, "both", "y+3.0"),
                                 (4, 2, "both", "y-2.0"), (5, 2, "fold", "x+2.0"),
                                 (5, 3, "nested", "cast<f64>(m)")):
            count, code, start, end, fn = run(i, k)
            pos = text.index(site)-text.index("i32 "+owner+"(")
            assert (count, code, start, end) == (k, -14, pos, pos+len(site)), (i, k, start, end, fn)



def floating(exe, source, tools):
    """Cross-check rounded cells, ordinary traps and the scalar packet."""
    from test_seed_float_native import fixtures
    floating_constants(exe, source, tools)
    nested_float_reload(exe, source, tools)
    propagated_float_reload(exe, source, tools)
    floating_calls(exe, source, tools)
    floating_relocation(exe, source, tools)
    float_record_relocation(exe, source, tools)

    args = native(exe, source, tools)
    vm = [exe, "--live", source]
    for name, text, trap in fixtures():
        if name not in ("vectors", "casts", "fused", "shadow", "proof") and not name.startswith("trap"):
            continue
        source.write_text(text)
        commands = "call main\nquit\n"
        opened, actual = batch(args, commands)
        assert opened["native"] and actual == batch(vm, commands)[1], (name, actual)
        assert actual.get("trap") == trap and (trap or actual["value"] == 42), (name, actual)

    # Copies preserve a signaling NaN payload. Negation toggles only
    # its sign bit. The second operand is the least negative subnormal.
    source.write_text("""module hot;
struct Pair{f32 small;f64 large;};
Pair replace(Pair x){x.small=-x.small;x.large=abs(x.large);return x;}
Option<f64> guarded(f64 x){if(finite(x)){return Some(x);}return None;}
Result<f64,f32> alter(Pair p){
    auto q=replace(p);
    #check(f32_bits(p.small)==2143289345);
    #check(f32_bits(q.small)==4290772993);
    match(guarded(q.large)){Some(n)=>{return Ok(n);}None=>{return Err(q.small);}}
}
u64 roundtrip(u64 word){
    auto p=Pair{small:f32_from_bits(2143289345),large:f64_from_bits(word)};
    match(alter(p)){Ok(n)=>{return f64_bits(n);}Err(e)=>{return cast<u64>(f32_bits(e));}}
}
f64 make(){return -0.0;}
i32 take(f64 x){return cast<i32>(x);}
""")
    commands = """call roundtrip 9223372036854775809
call roundtrip 18446744073709551615
call make
call take 0
step take
quit
"""
    replies = batch(args, commands)[1:]
    assert replies == batch(vm, commands)[1:]
    assert [a["value"] for a in replies[:2]] == [1, 4290772993]
    assert [a["error"] for a in replies[2:]] == ["invalid scalar arguments"]*2 + ["step expects i32(i32)"]

    # No decimal token or FP builtin is needed to create a float.
    # Integer-only relocation would lose the checked bits of 42.
    simple = ("module hot;i32 edit(i32 n){return n+1;}"
              "f64 value(){return 42;}i32 read(){return cast<i32>(value());}")
    for command_line in (args, vm):
        source.write_text(simple)
        with subprocess.Popen(command_line, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=ENV, text=True) as proc:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            source.write_text(simple.replace("n+1", "n+2+4"))
            out, err = proc.communicate("reload 1\ncall read\nquit\n", timeout=15)
            edit, result = map(json.loads, out.splitlines())
            assert not err and proc.returncode == 0
            assert edit["semantic_checked"] == 1 and edit["semantic_reused"] == 2, edit
            if command_line == args:
                assert edit["native_reused"] == 2
            assert result["value"] == 42

    # An integer-only initial image must support a later patch using
    # all three FP helpers. The unchanged caller keeps its original code.
    initial = "module hot;i32 delta(i32 n){return n+1;}i32 tick(i32 n){return delta(n);}"
    source.write_text(initial)
    patch = initial.replace("n+1", "cast<i32>(fma(cast<f64>(n),1.0,2.0))")
    failure = patch.replace("1.0,2.0", "1.0,1e400")
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def publish(rev, text, emitted=1):
            source.write_text(text)
            row = query(f"reload {rev}")
            assert row["revision"] == rev+1 and row["native_emitted"] == emitted, row
            assert row["native_reused"] == 2-emitted, row
            # Entering the mixed profile requires a full check. After
            # that, the integer caller survives literal edits and shifts
            # of the module prefix. The floating body is always checked.
            reused = int(rev > 1)
            assert row["semantic_reused"] == reused and row["semantic_checked"] == 2-reused, row

        try:
            assert query()["native_emitted"] == 2
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            publish(1, patch)
            assert query("step "+handle)["value"] == 3
            for bad in (patch.replace("fma(", "missing("),
                        patch.replace("delta(i32 n)", "delta(i32 n) #requires(n>=0)"),
                        patch.replace("return cast", "auto p=alloc(1.0);free(p);return cast")):
                source.write_text(bad)
                row = query("reload 2")
                assert not row["ok"] and row["revision"] == 2, row
                assert query("call tick 40")["value"] == 42
            publish(2, failure)
            shifted = "// move a retained trap\n"+failure
            publish(3, shifted, 0)
            trap = query("step "+handle)
            assert trap["trap"] == "T0009" and trap["start"] == shifted.index("cast<i32>"), trap
            assert trap["end"] == shifted.index(";}i32 tick"), trap
            sizes = set()
            descriptors = Path(f"/proc/{proc.pid}/fd")
            for i in range(6):
                publish(4+i, patch.replace("2.0", f"{i+2}.0"))
                assert query("call tick 0")["value"] == i+2
                sizes.add(tuple(sorted(f.stat().st_size for f in descriptors.iterdir()
                                       if "memfd:" in str(f.readlink()))))
            assert len(sizes) == 1 and len(next(iter(sizes))) == 2, sizes
            assert query("step "+handle)["value"] == 10
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def tagged(exe, source, tools):
    # A nested error is wider than the original success and narrower than
    # the next one. Both match orders, mutable copies, early return during
    # an addition and a failing postcondition exercise the guest stack.
    program = """module tagged;
type Small = Result<i32,Option<i32>>;
#terminates i32 base(){
    Result<i32,bool> r=Ok(40);
    match(r){
        Ok(x)=>{#prove(x==40);return x;}
        Err(e)=>{#prove(false);return 0;}
    }
}
Small fetch(i32 n){
    if(n<0){return Err(Some(n));}
    if(n==0){return Err(None);}
    return Ok(n+base());
}
Result<Option<Option<i32>>,Option<i32>> widen(i32 n){
    return Ok(Some(Some(1+fetch(n)?)));
}
Small narrow(i32 n){
    auto saved=widen(n)?;
    auto copy=saved;
    saved=None;
    match(copy){
        None=>{return Err(None);}
        Some(o)=>{match(o){Some(x)=>{return Ok(x);}None=>{return Err(None);}}}
    }
}
i32 tick(i32 n){
    match(narrow(n)){
        Err(e)=>{match(e){None=>{return 1;}Some(x)=>{return x;}}}
        Ok(x)=>{return x;}
    }
}
Option<i32> early(Option<i32> r,bool good) #ensures(good){
    good=false;
    return Some(2+r?+1/0);
}
i32 guard(bool good){
    match(early(None,good)){Some(x)=>{return x;}None=>{return 42;}}
}
i32 read(Option<i32> o){match(o){Some(x)=>{return x;}None=>{return 0;}}}
i32 main(){return tick(1);}
"""
    source.write_text(program)
    commands = """call main
call tick -8
call tick 0
call tick 1
call tick 2147483647
call guard true
call guard false
call read 1
call fetch 9
quit
"""
    log = source.with_suffix(".tag-trace")
    results = batch([shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat",
                     "-o", log, *native(exe, source, tools)], commands)
    assert results[0]["native"]
    # One startup probe and seven native calls, including both traps.
    # Commands with tagged parameters or results never execute an image.
    assert log.read_text().count('["live"], NULL, AT_EMPTY_PATH') == 8
    assert results[1:] == batch([exe, "--live", source], commands)[1:], results
    assert [r.get("value") for r in results[1:7]] == [42, -8, 1, 42, None, 42]
    assert results[5]["trap"] == "T0001" and results[7]["trap"] == "T0005"
    assert all(r["error"] == "invalid scalar arguments" for r in results[8:])

    # Pin the scalar entry by handle. A failed proof or changed ABI leaves
    # the prior checked revision, native code and step state intact.
    with subprocess.Popen(native(exe, source, tools), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=ENV) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            initial = query()
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            source.write_text(program.replace("Ok(40)", "Ok(41)"))
            rejected = query("reload 1")
            assert rejected["diagnostics"][0]["code"] == "E0700", rejected
            assert query("status") == initial and query("call main")["value"] == 42
            changed = program.replace("read(Option<i32>", "read(Option<Option<i32>>")
            source.write_text(changed.replace("return x;}None=>{return 0;", "return -1;}None=>{return 0;"))
            assert query("reload 1")["error"] == "incompatible interface"
            assert query("status") == initial
            # Insert another tag in the body, recompile only this producer
            # and keep consumers and declaration-relative trap sites.
            changed = program.replace("return Ok(n+base());",
                                      "Option<bool> temp=Some(true);return Ok(n+base()+1);")
            source.write_text(changed)
            info = query("reload 1")
            assert info["revision"] == 2 and info["native_emitted"] == 1, info
            assert info["native_reused"] == 8 and info["proof_reused"] == 0
            assert query("step "+handle)["value"] == 43
            assert query("call tick -9")["value"] == -9
            trap = query("call guard false")
            assert trap["trap"] == "T0005" and trap["start"] == changed.index("#ensures")
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()

    # Three cells per local exhaust the guest stack before 512 frames.
    slots = "".join(f"Option<Option<i32>> a{i}=None;" for i in range(173))
    source.write_text("module limited;i32 dive(i32 n){" + slots +
                      "if(n==0){return 0;}return dive(n-1);}")
    commands = "call dive 511\nquit\n"
    result = batch(native(exe, source, tools), commands)
    assert result[1:] == batch([exe, "--live", source], commands)[1:], result
    assert result[1]["trap"] == "T0010"


def enum_values(exe, source, tools):
    """Nominal values stay internal, including across patches and rollback."""
    from test_seed_native import ZERO

    hosted = [ZERO, "live", source]
    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)
    sample = (ROOT / "examples/seed_enums.c100").read_text()
    for text, expected in [(sample, 0), (sample.replace("return Light.Green;", "return Light.Red;"),
                                         ("T0005", "#ensures(result != current)"))]:
        source.write_text(text)
        oracle(source, text, expected)
        lines = "call main\nquit\n"
        reference = batch(hosted, lines)[1]
        assert batch(vm, lines)[1] == batch(compiled, lines)[1] == reference

    original = """module game;
enum Color { Red, Green, Blue };
enum Failure { Bad, Missing };
type Shade=Color;
type Row=Shade[2];
const Shade bright=Shade.Blue;
struct Palette { Color line; Row picks; };
Shade pick(bool b){if(b){return bright;}return Color.Green;}
bool red(Color c){return c==Color.Red;}
Result<Color,Failure> lookup(slice<Shade> a,usize n){
    if(n==9){return Err(Failure.Missing);}
    return Ok(a[n]);
}
Result<bool,Failure> ok(Row a,usize n){
    Shade c=lookup(view(a,0,2),n)?;
    return Ok(red(c));
}
i32 calc(usize n){
    Palette p=Palette{line:pick(true),picks:[Color.Red,pick(false)]};
    match(ok(p.picks,n)){
        Ok(good)=>{if(good && p.line!=Color.Green){return 42;}return 0;}
        Err(c)=>{if(c==Failure.Missing){return -1;}return -2;}
    }
}
i32 main(){return calc(0);}
"""
    # Recompile one callee. The cached bounds trap must move with lookup.
    patch = "/* shift */"+original.replace("return bright;", "Shade c=Color.Green;return c;")
    for text, expected in [(original, 42), (patch, 0)]:
        source.write_text(text)
        oracle(source, text, expected)
    for args in (hosted, vm, compiled):
        source.write_text(original)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            assert ask("call calc 1")["value"] == 0
            assert ask("call calc 9")["value"] == -1
            for line in ("call pick 1", "call red 0", "call red 2"):
                denied = ask(line)
                assert not denied["ok"] and "scalar" in denied["error"], denied
            source.write_text(patch)
            row = ask("reload 1")
            assert row["ok"] and row["revision"] == 2, row
            if args == compiled:
                assert row["native_emitted"] == 1 and row["native_reused"] == 5, row
            assert ask("call main")["value"] == 0
            trap = ask("call calc 2")
            assert trap["trap"] == "T0006" and patch[trap["start"]:trap["end"]] == "a[n]", trap
            for before, after, code in [("Red, Green", "Green, Red", None),
                                        ("c=Color.Green", "c=Failure.Bad", "E0400"),
                                        ("c=Color.Green", "c=Color.Nope", "E0301")]:
                source.write_text(patch.replace(before, after))
                failed = ask("reload 2")
                assert not failed["ok"] and failed["revision"] == 2, failed
                if code:
                    assert failed["diagnostics"][0]["code"] == code, failed
                else:
                    assert failed["error"].startswith("incompatible interface"), failed
                assert ask("call main")["value"] == 0 and ask("call calc 2") == trap
            source.write_text(original)
            assert ask("reload 2")["revision"] == 3 and ask("call main")["value"] == 42


def sequences(exe, source, tools):
    """Compare temporary and borrowed storage, projection, traps and patching."""
    from test_seed_array_native import array_fixtures, table
    from test_seed_float_native import CELLS

    args = native(exe, source, tools)
    vm = [exe, "--live", source]

    def compare(commands):
        opened, *values = batch(args, commands)
        assert opened["native"] and values == batch(vm, commands)[1:], (opened, values)
        return values

    for name, text, expected in [*array_fixtures(), ("floating fields", CELLS, 42)]:
        source.write_text(text)
        oracle(source, text, expected)
        value, = compare("call main\nquit\n")
        if isinstance(expected, int):
            assert value["value"] == expected, (name, value)
        else:
            code, span = expected
            start = text.encode().index(span.encode())
            assert (value["trap"], value["start"], value["end"]) == (code, start, start+len(span.encode()))

    # Packed temporary accounting does not reduce the logical width of
    # guest frames. Both engines must trap at the same recursive call.
    for width in (1025, 2048, 4096):
        values = ",".join(["0"] * width)
        text = (f"module stack; type Big=u8[{width}]; i32 f(Big xs,bool yes){{return f(xs,yes);}}"
                f"i32 main(){{return f([{values}],true);}}")
        source.write_text(text)
        failure, = compare("call main\nquit\n")
        site = text.index("f(xs,yes)")
        assert (failure["trap"], failure["start"], failure["end"]) == ("T0010", site, site+len("f(xs,yes)"))

    # A borrowed destination can survive a call or a successful '?',
    # while propagation discards the descriptor and the partial sum.
    source.write_text("""module arrays;
type Row = i32[2];
struct Cell{u8 flag;Row data;};
struct Batch{Cell[2] rows;};
void edit(slice_mut<Cell> s,i32 n){
    auto p=view_mut(s[0].data,1,2);
    p[0]=n;
}
Row array(Row a){a[1]=42;return a;}
i32 read(slice<i32> s){return s[0];}
Option<i32> pick(bool good){if(good){return Some(42);}return None;}
Option<i32> extract(bool good){
    Row r=[1,2];
    r[0]=4+pick(good)?;
    return Some(r[0]);
}
i32 checkCopy(bool good){
    auto first=Cell{flag:0,data:[11,22]};
    Batch b=Batch{rows:[first,first]};
    auto copy=b;
    edit(view_mut(b.rows,1,b.rows.len),42);
    #check(b.rows[1].data[1]==42 && copy.rows[1].data[1]==22);
    #check(array(copy.rows[0].data)[1]==42);
    #check(read(view(view(b.rows,1,2)[0].data,1,2))==42);
    match(extract(good)){Some(x)=>{return x;}None=>{return -1;}}
}
""")
    copied, early, returned, borrowed = compare("call checkCopy true\ncall checkCopy false\n"
                                                "call array 1\ncall read 1\nquit\n")
    assert copied["value"] == 46 and early["value"] == -1
    assert returned["error"] == borrowed["error"] == "invalid scalar arguments"

    # The argument copy and its pre-state each occupy 256 guest cells.
    # Exhaust storage before hitting the 512-frame recursion limit.
    source.write_text("module limit; i32 dive(i32[256] a,i32 n){if(n==0){return a[255];}"
                      "return dive(a,n-1);}i32 start(i32 n){return dive("+table(256)+",n);}")
    ok, exhausted = compare("call start 1\ncall start 511\nquit\n")
    assert ok["value"] == 255 and exhausted["trap"] == "T0010"

    initial = "module seq;i32 update(i32 n){return n+1;}i32 tick(i32 n){return update(n);}"
    local = "auto a=[n,n];auto s=view_mut(a,1,a.len);s[0]=n+2;return s[0];"
    source.write_text(initial.replace("return n+1;", local.replace("n+2", "n+1")))
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def edit(rev, body):
            source.write_text(initial.replace("return n+1;", body))
            return query(f"reload {rev}")

        try:
            assert query()["native_emitted"] == 2
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            accepted = edit(1, local)
            assert accepted["native_emitted"] == accepted["native_reused"] == 1, accepted
            assert query("step "+handle)["value"] == 3
            for body in (local.replace("s[0]=", "a[0]="), local.replace("view_mut", "view"),
                         "auto f=[fn[n]()->i32{return n;}];"+local):
                refused = edit(2, body)
                assert not refused["ok"] and refused["revision"] == 2 and refused["diagnostics"], refused
                assert query("call tick 40")["value"] == 42
            # A trap after mutation must leave step state at 3.
            trapped = local.replace("return s[0]", "return s[18446744073709551615]")
            assert edit(2, trapped)["native_emitted"] == 1
            trap = query("step "+handle)
            assert trap["trap"] == "T0006" and trap["start"] == source.read_bytes().index(b"s[184")
            assert edit(3, local)["native_emitted"] == 1
            assert query("step "+handle)["value"] == 5
            assert edit(4, "auto f=[tick];"+local)["native_emitted"] == 1
            assert query("step "+handle)["value"] == 7
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def records(exe, source, tools):
    # Copies must survive slot mutation. read can propagate a four-cell
    # error with the assignment target still below its call on the stack.
    program = """module records;
struct Row { i8 low; bool flag; i32 num; u64 last; };
struct Unit {};
struct Box { i32 arg; };
Unit empty(){return Unit{};}
Box make(i32 x){return Box{arg:x};}
i32 unbox(Box b){return b.arg;}
Row construct(i32 n) {
    return Row{low:-128,flag:true,num:n,last:18446744073709551615};
}
i32 next(i32 n) #requires(n>=0){return n+1;}
Row update(Row r) {
    r.num=next(r.num);
    r.low=42;
    r.flag=false;
    return r;
}
i32 tick(i32 n){
    Unit one=empty();
    Unit two=one;
    Row r=construct(n);
    Row copy=r;
    copy=update(copy);
    #check(r.num==n && r.low==-128 && r.flag);
    #check(copy.low==42 && !copy.flag && copy.last==18446744073709551615);
    return unbox(make(copy.num));
}
Result<i32,Row> read(i32 x){
    if(x<0){return Err(construct(x));}
    return Ok(x);
}
Result<Row,Row> write(i32 x){
    Row r=construct(1);
    r.num=read(x)?;
    return Ok(update(r));
}
i32 parse(i32 x){
    match(write(x)){Ok(r)=>{return r.num;}Err(e)=>{return e.num;}}
}
i32 main(){return tick(41);}
"""
    source.write_text(program)
    oracle(source, program, 42)
    commands = """call main
call tick 2147483647
call tick -2
call parse -9
call parse 41
call empty
call make 1
call unbox 1
quit
"""
    args = native(exe, source, tools)
    log = source.with_suffix(".record-trace")
    traced = [shutil.which("strace"), "-f", "-qq", "-s", "262144", "-e",
              "trace=execveat,pwrite64", "-o", log, *args]
    replies = batch(traced, commands)
    assert replies[1:] == batch([exe, "--live", source], commands)[1:], replies
    assert replies[1]["value"] == 42 and replies[2]["trap"] == "T0001"
    assert replies[3]["trap"] == "T0004"
    assert replies[4]["value"] == -9 and replies[5]["value"] == 42
    assert all(r["error"] == "invalid scalar arguments" for r in replies[6:])
    # A single-cell record (including an empty one) cannot become a
    # scalar dispatcher entry. The probe and five valid calls run.
    trace = log.read_text()
    assert trace.count('["live"], NULL, AT_EMPTY_PATH') == 6
    # Dispatcher labels follow the runtime and function bodies.
    # A truncated trace can hide a forbidden scalar entry.
    assert not any('"...,' in line for line in trace.splitlines()
                   if "pwrite64(" in line and "target triple" in line)
    assert re.findall(r"\\nrun(\d+):", trace) == ["5", "7", "10", "11"]

    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            initial = query()
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            # A wider integer occupies the same number of guest cells.
            incompatible = program.replace("i8 low", "i16 low")
            source.write_text(incompatible)
            oracle(source, incompatible, 42)
            assert query("reload 1")["error"] == "incompatible interface"
            assert query("status") == initial and query("call main")["value"] == 42
            # Adding a heap effect changes the checked interface even
            # when the allocated value does not affect the result.
            source.write_text(program.replace("r.low=42;", "auto a=alloc(1);free(a);r.low=42;"))
            assert query("reload 1")["error"] == "incompatible interface"
            assert query("status") == initial
            trapped = program.replace("next(r.num)", "next(r.num+2147483646)")
            source.write_text(trapped)
            patch = query("reload 1")
            assert patch["native_emitted"] == 1 and patch["native_reused"] == 10, patch
            failure = query("step "+handle)
            assert failure["trap"] == "T0001" and failure["start"] == trapped.index("n+1")
            # The rejected candidates and the trapped step left state at 1.
            changed = program.replace("next(r.num)", "next(r.num+1)")
            source.write_text(changed)
            patch = query("reload 2")
            assert patch["native_emitted"] == 1 and patch["native_reused"] == 10, patch
            assert query("step "+handle)["value"] == 3
            assert query("call parse 40")["value"] == 42
            assert query("reload 3")["native_emitted"] == 0
            # A local array holding a checked, contracted callback
            # used to be rejected even if it never escaped the producer.
            source.write_text(program.replace("r.low=42;", "auto a=[next];r.low=42;"))
            assert query("reload 4")["native_emitted"] == 1
            assert query("step "+handle)["value"] == 4
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()

    # An assignment spanning a recursive call keeps its descriptor slot.
    # Even a full-width scalar record must obey the VM's cell limit.
    fields = "".join(f"i32 f{i};" for i in range(64))
    values = ",".join(f"f{i}:{i}" for i in range(64))
    copies = "".join(f"Wide c{i}=w;" for i in range(7))
    source.write_text("module wide;struct Wide{"+fields+"};"
                      "i32 dive(Wide w,i32 n){"+copies+
                      "if(n>0){w.f63=dive(w,n-1);}return w.f63;}"
                      "i32 start(i32 n){return dive(Wide{"+values+"},n);}")
    commands = "call start 2\ncall start 511\nquit\n"
    replies = batch(args, commands)
    assert replies[1:] == batch([exe, "--live", source], commands)[1:], replies
    assert replies[1]["value"] == 63 and replies[2]["trap"] == "T0010"

    for field in ("Option<i32>", "Other"):
        source.write_text("module reject;struct Other{i32 x;};i32 main(){return 42;}"
                          "struct Hidden{"+field+" x;};")
        assert batch([exe, "--live", source], "call main\nquit\n")[1]["value"] == 42
        assert batch(args, "call main\nquit\n")[1]["value"] == 42


def nested_records(exe, source, tools):
    # Each nested layout is declared after its parent. Assignment must
    # preserve the pending offset across a call and copy the entire item,
    # including the empty slot and both cells of its tagged tail.
    program = """module nested;
struct Outer { i64 first; Box body; u8 last; };
struct Box { bool active; Inner item; u64 tail; };
struct Inner { Unit blank; i8 low; i32[3] values; Option<i32> guard; };
struct Unit {};
Outer make(i32 n){
    Inner x=Inner{blank:Unit{},low:-8,values:[-1,n,12],guard:Some(n)};
    return Outer{first:-13,body:Box{active:true,item:x,tail:18446744073709551615},last:99};
}
void bump(mut Inner* v){
    v.values[1]=v.values[1]+1;
}
i32 tick(i32 n){
    Outer p=make(0);
    p.body.item=make(n).body.item;
    Outer before=p;
    bump(&mut p.body.item);
    #check(before.body.item.values[1]==n && p.body.item.low==-8);
    #check(p.first==-13 && p.body.active && p.body.tail==18446744073709551615 && p.last==99);
    #check(p.body.item.values[0]==-1 && p.body.item.values[2]==12);
    match(p.body.item.guard){Some(k)=>{#check(k==n);} None=>{return -2;}}
    return p.body.item.values[1];
}
i32 main(){return tick(41);}
"""
    source.write_text(program)
    oracle(source, program, 42)
    compiled = native(exe, source, tools)
    vm = [exe, "--live", source]
    commands = "call main\ncall tick 2147483647\ncall make 0\ncall bump 1\nquit\n"
    rows = batch(compiled, commands)[1:]
    assert rows == batch(vm, commands)[1:], rows
    assert rows[0]["value"] == 42 and rows[1]["trap"] == "T0001"
    assert program[rows[1]["start"]:rows[1]["end"]] == "v.values[1]+1"
    assert all(row["error"] == "invalid scalar arguments" for row in rows[2:])

    for args in (vm, compiled):
        source.write_text(program)
        with loan_session(args) as ask:
            handle = ask("handle tick")["handle"]
            assert ask("step "+handle)["value"] == 1
            # Even a same-width edit to a leaf invalidates the interface.
            source.write_text(program.replace("i8 low", "i16 low"))
            rejected = ask("reload 1")
            assert rejected["revision"] == 1 and rejected["error"] == "incompatible interface", rejected
            assert ask("call main")["value"] == 42
            # Retain the active nested loan on a second use, then reject
            # the intervening write to the same field.
            source.write_text(program.replace("bump(&mut p.body.item);",
                "mut Inner* q=&mut p.body.item;bump(q);p.body.item.low=0;bump(q);"))
            denied = ask("reload 1")
            assert denied["revision"] == 1 and denied["diagnostics"][0]["code"] == "E0500", denied
            for rev, change in ((1, "/0"), (2, "+2")):
                text = program.replace("v.values[1]+1", "v.values[1]"+change)
                source.write_text(text)
                patch = ask(f"reload {rev}")
                assert patch["ok"] and patch["revision"] == rev+1, patch
                if args == compiled:
                    assert patch["native_emitted"] == 1 and patch["native_reused"] == 3, patch
                row = ask("step "+handle)
                if rev == 1:
                    assert row["trap"] == "T0002" and text[row["start"]:row["end"]] == "v.values[1]/0", row
                else:
                    assert row["value"] == 3, row

    # Recheck the logical size of opaque fields in the native planner.
    # A 255-dimensional one-cell field fits, but the enclosing record
    # already consumes the last edge before a by-value function call.
    rank = "type A0=u8;" + "".join(f"type A{i+1}=A{i}[1];" for i in range(255))
    for decl, code in (("type L=u8[1152921504606846974];struct Box{Result<i32,L> value;};", "E0200"),
                       ("struct Box{Option<Entry>[2] v;};struct Entry{u64[1024] a;};", "E0200"),
                       (rank + "struct Box{A129[65537] value;};", "E0200"),
                       (rank + "struct Box{A255 value;};", "E0400")):
        text = "module sizes;" + decl + "i32 main(){return 42;}"
        edited = text + "void take(Box x){}"
        for args in (vm, compiled):
            source.write_text(text)
            oracle(source, text, 42)
            with loan_session(args) as ask:
                assert ask("call main")["value"] == 42
                source.write_text(edited)
                denied = ask("reload 1")
                assert denied["revision"] == 1 and denied["diagnostics"][0]["code"] == code, denied
                assert ask("call main")["value"] == 42

    # Two 511-word children leave one storage word, enough for up
    # to eight packed bytes. Wider declarations consume no frame slots.
    # Build a shared DAG to catch narrowing or recursive revalidation.
    reader = "i32 read(Pair p){return p.a.lo[0];}"
    for flag in ("u8", "u8[2]", "u8[8]", "u8[9]", "i32[2]"):
        decl = ("module layouts;struct Pair { Block a; Block b; "+flag+" extra; };"
                "struct Block {i32[256] lo; i32[255] hi; };")
        if flag == "u8":
            decl += reader
        else:
            decl += "struct Wide0 {Pair a;Pair b;};"
            decl += "".join(f"struct Wide{i+1} {{Wide{i} a; Wide{i} b;}};" for i in range(22))
        text = decl+"i32 main(){return 42;}"
        source.write_text(text)
        oracle(source, text, 42)
        for args in (vm, compiled):
            assert batch(args, "call main\nquit\n")[1]["value"] == 42
        if flag == "u8":
            continue
        # The parameter must fit the separate logical and packed limits.
        source.write_text(text+reader)
        for args in (vm, compiled):
            if flag in ("u8[2]", "u8[8]"):
                assert batch(args, "call main\nquit\n")[1]["value"] == 42
                continue
            diag = batch(args, "", 1)[0]["diagnostics"][0]
            start = len(text)+reader.index("Pair")
            assert (diag["code"], diag["start"], diag["end"]) == ("E0200", start, start+4), diag


@contextmanager
def limit_fds(pid, limit):
    previous = resource.prlimit(pid, resource.RLIMIT_NOFILE)
    resource.prlimit(pid, resource.RLIMIT_NOFILE, (limit, previous[1]))
    try:
        yield
    finally:
        resource.prlimit(pid, resource.RLIMIT_NOFILE, previous)


def replace(exe, source, tools):
    base = """module edits;
i32 tick(i32 n){return n+1;}
i32 loop(i32 n){
    i32 total=0;
    while(n>0){n=n-1;if(n==2){continue;}total=total+tick(n);}
    return total;
}
i32 guard(i32 x){#check(x==0 || 10/x>0);return cast<i32>(cast<i8>(x));}
i32 main(){return tick(41);}
"""
    source.write_text(base)
    grants = {}
    for key in ("C100_LLC", "C100_LD"):
        path = source.parent / (exe.name + key + " $ tool")
        path.symlink_to(tools[key])
        grants[key] = path
    with subprocess.Popen(native(exe, source, grants), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=ENV) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            row = proc.stdout.readline()
            assert row, (line, proc.poll())
            return json.loads(row)

        def reject(text, rev=1):
            source.write_text(text)
            result = query(f"reload {rev}")
            assert not result["ok"] and result["revision"] == rev, result
            assert query("call main")["value"] == 42

        try:
            opened = query()
            assert opened["native"] and opened["semantic_checked"] == 4
            assert opened["native_emitted"] == 4 and opened["native_reused"] == 0
            # The open files remain pinned even after replacement. No user
            # source or argument should be passed via a shell or tool argv.
            for path in grants.values():
                path.unlink()
                path.symlink_to("/bin/false")
            handle = query("handle tick")["handle"]
            assert query("step "+handle)["value"] == 1
            assert query("call loop 4")["value"] == 7
            assert query("call guard 0")["value"] == 0
            for bad in ("call missing", "call tick 2147483648", "step tick 1",
                        "step main", "reload 0", "call tick 1;exit"):
                assert not query(bad)["ok"], bad
            for change in ("return true;", "return unknown;", "return 2147483648;",
                           "#prove(false);return 1;", "auto a=[1,2];auto v=view(a,0,2);v[1]=n;return n;",
                           "auto p=alloc(n);i32 x=*p;free(p);return x;"):
                reject(base.replace("return n+1;", change))
            reject(base.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"))
            source.unlink()
            source.symlink_to(exe)
            assert query("reload 1")["error"] == "source unavailable"
            source.unlink()
            # 3 standard descriptors, two pinned tools and a sealed image and object.
            descriptors = Path(f"/proc/{proc.pid}/fd")
            assert len(list(descriptors.iterdir())) == 7
            with limit_fds(proc.pid, 7):
                assert query("step tick")["error"] == "worker failed"
            source.write_text(base.replace("n+1", "n+2"))
            # Exhaust the image, object, snapshot and patch reservations
            # independently. A failed attempt must retain both active files,
            # including their identities, and release its temporary files.
            def files():
                return {f.name: (f.stat().st_dev, f.stat().st_ino) for f in descriptors.iterdir()}

            active = files()
            for cap in (7, 8, 9, 11):
                with limit_fds(proc.pid, cap):
                    assert query("reload 1")["error"] == "worker failed"
                assert query("status") == opened
                assert files() == active
            assert query("call main")["value"] == 42
            source.write_text(base.replace("n+1", "9/(n-1)"))
            edit = query("reload 1")
            assert edit["semantic_reused"] == 3 and edit["semantic_checked"] == 1, edit
            assert query("step "+handle)["trap"] == "T0002"
            same = query("reload 2")
            assert same["semantic_reused"] == same["native_reused"] == 4
            sizes = set()
            for i in range(1, 13):
                changed = base.replace("n+1", f"n+{i}*2")
                source.write_text(changed)
                info = query(f"reload {i+2}")
                assert info["revision"] == i+3 and info["semantic_reused"] == 3, info
                assert info["native_emitted"] == 1 and info["native_reused"] == 3
                sizes.add(tuple(sorted(f.stat().st_size for f in descriptors.iterdir()
                                       if "memfd:" in str(f.readlink()))))
                assert query("call "+handle+" 1")["value"] == 1+i*2
                assert query("call loop 4")["value"] == 4+i*6
                trap = query("call guard -1")
                assert trap["trap"] == "T0003" and trap["start"] == changed.index("#check")
                assert len(list(descriptors.iterdir())) == 7
            # No cumulative file symbols, history of replaced COMDAT groups
            # or duplicate runtime images for same-size immediate changes.
            assert len(sizes) == 1 and len(next(iter(sizes))) == 2, sizes
            assert query("step tick")["value"] == 25
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stdout.read()
            assert not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def failures(exe, source, tools):
    source.write_text("module m; i32 x(i32 n){return n;}")
    args = native(exe, source, tools)
    for invalid in (args[:3], args+["extra"], args[:3]+["llc", args[-1]],
                    args[:-1]+["/missing"], args[:-1]+["/"]):
        assert batch(invalid, "", 2) == []
    for index in (3, 4):
        failed = args.copy()
        failed[index] = "/bin/false"
        result, = batch(failed, "", 1)
        assert result["revision"] == 0 and result["error"] == "worker failed", result
    # A zero linker status alone cannot publish a broken executable.
    result, = batch(args[:-1]+["/bin/true"], "", 1)
    assert result["error"] == "worker failed", result
    source.write_text("module m;i32 x(i32 n){return false;}")
    result, = batch(args, "", 1)
    assert not result["ok"] and result["diagnostics"][0]["code"] == "E0400"


def tool_pins(exe, source, tools):
    """Reject before execution and release each refused descriptor once."""
    source.write_text("module pin;i32 main(){return 42;}")
    args = native(exe, source, tools)
    trace = shutil.which("strace")
    with tempfile.TemporaryDirectory(dir=source.parent) as scratch:
        log = Path(scratch) / "pin"
        plain = Path(scratch).resolve() / "data"
        plain.write_text("data")
        plain.chmod(0o644)
        for index in (3, 4):
            for fault in ("nonexec", "directory", "stat"):
                command = args.copy()
                prefix = [trace, "-qq", "-s", "256", "-e",
                          "trace=open,fstat,close,execveat", "-o", log]
                if fault == "stat":
                    prefix.extend(["-e", f"inject=fstat:error=EIO:when={index-2}"])
                else:
                    command[index] = plain if fault == "nonexec" else plain.parent
                assert batch(prefix + command, "", 2) == []
                data = log.read_text()
                assert "execveat(" not in data, data
                opened = re.findall(r"^open\(.*O_CLOEXEC.*O_PATH.*= (\d+)$", data, re.M)
                assert len(opened) == 2, data
                fd = opened[index-3]
                assert len(re.findall(rf"^close\({fd}\)\s+= 0$", data, re.M)) == 1, data
                if fault == "stat":
                    assert re.search(rf"^fstat\({fd},.*EIO.*INJECTED", data, re.M), data


def launch_grants(exe, source, tools):
    """Trace tool descriptor grants, interrupted reaping and failed setup."""
    trace = shutil.which("strace")
    original = "module launch;i32 tick(i32 n){return n+1;}i32 main(){return tick(40);}"
    source.write_text(original)
    args = native(exe, source, tools)
    with tempfile.TemporaryDirectory(dir=source.parent) as scratch:
        log = Path(scratch) / "process"
        selected = "trace=dup2,close_range,execveat,wait4"
        run = [trace, "-ff", "-qq", "-s", "256", "-e", selected, "-o", log,
               "-e", "inject=wait4:error=EINTR:when=1", *args]
        with loan_session(run) as ask:
            source.write_text(original.replace("n+1", "n+2"))
            edit = ask("reload 1")
            assert edit["revision"] == 2 and edit["native_emitted"] == 1, edit
            assert ask("call main")["value"] == 42

        launched = set()
        merged = 0
        interrupted = set()
        reaped = set()
        for path in Path(scratch).glob("process.*"):
            data = path.read_text()
            interrupted.update(re.findall(r"^wait4\((\d+),.*EINTR.*INJECTED", data, re.M))
            reaped.update(re.findall(r"^wait4\((\d+),.*WEXITSTATUS.*== 0.*= \1$", data, re.M))
            setup, sep, command = data.partition("execveat(")
            if not sep:
                continue
            launched.add(path.suffix[1:])
            calls = [s for s in setup.splitlines() if s.startswith(("dup2(", "close_range("))]
            line = command.splitlines()[0]
            assert "AT_EMPTY_PATH" in line and 'NULL,' in line, line
            assert re.fullmatch(r"dup2\(\d+, 0\) += 0", calls[0]), calls
            assert re.fullmatch(r"dup2\(\d+, 1\) += 1", calls[1]), calls
            assert re.fullmatch(r"close_range\(3, (?:4294967295|~0U), CLOSE_RANGE_CLOEXEC\) += 0",
                                calls[2]), calls
            if '"-r"' in line:
                assert '"/proc/self/fd/3"' in line and len(calls) == 4, line
                assert re.fullmatch(r"dup2\(\d+, 3\) += 3", calls[3]), calls
                merged += 1
            else:
                assert len(calls) == 3, calls
        assert merged == 1 and launched & interrupted and launched <= reaped, (
            merged, launched, interrupted, reaped)

        # Break each child setup step. No compiler, linker or image may
        # execute after a failed duplication or close-on-exec seal.
        for fault in ("dup2:error=EBADF:when=1", "dup2:error=EBADF:when=2",
                      "close_range:error=EINVAL:when=1"):
            run = [trace, "-f", "-qq", "-e", selected, "-o", log, "-e", "inject="+fault, *args]
            reply, = batch(run, "", 1)
            assert reply["error"] == "worker failed" and reply["revision"] == 0, reply
            data = log.read_text()
            assert "INJECTED" in data and "execveat(" not in data, data

        # Only a patch merge needs the third duplication. A failure
        # there cannot publish or consume the previous generation.
        source.write_text(original)
        run = [trace, "-ff", "-qq", "-e", selected, "-o", log.with_name("merge"),
               "-e", "inject=dup2:error=EBADF:when=3", *args]
        with loan_session(run) as ask:
            source.write_text(original.replace("n+1", "n+2"))
            failed = ask("reload 1")
            assert failed["revision"] == 1 and failed["error"] == "worker failed", failed
            assert ask("call main")["value"] == 41
        records = (p.read_text() for p in Path(scratch).glob("merge.*"))
        faults = [record for record in records if re.search(r"dup2\(\d+, 3\).*INJECTED", record)]
        assert len(faults) == 1 and "execveat(" not in faults[0], faults


def trace(exe, source, tools):
    # Observe the native path independently of the response metadata.
    log = source.with_suffix(".trace")
    source.write_text("module m;i32 step(i32 n){return n+1;}")
    run = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat,fcntl",
           "-o", log, *native(exe, source, tools)]
    replies = batch(run, "step step\nreload 1\ncall step 2147483647\nquit\n")
    assert replies[1]["value"] == 1 and replies[3]["trap"] == "T0001"
    record = log.read_text()
    assert record.count("F_ADD_SEALS") == 2
    assert record.count("-filetype=obj") == record.count("--fatal-warnings") == 1
    # One probe and two native calls. No rebuild on identical reload.
    assert record.count('["live"], NULL, AT_EMPTY_PATH') == 3, record


def replace_during_link(proc, log, path, data):
    length = log.stat().st_size
    print("reload 1", file=proc.stdin, flush=True)
    deadline = time.monotonic()+10
    while "-filetype=obj" not in log.read_text()[length:]:
        assert time.monotonic()<deadline, log.read_text()[-1000:]
        time.sleep(.005)
    swap = path.with_suffix(".new")
    swap.write_bytes(data)
    swap.replace(path)


def manual_race(exe, source, tools):
    """Replace detached inputs after the worker has checked its private copy."""
    text = (ROOT/'examples/midpoint.c100').read_text() + "i32 tick(i32 n){return n+1;}\n"
    candidate = text.replace("n+1", "n+2")
    source.write_text(text)
    cert = source.with_suffix(".cert")
    proof = command([exe, "--certify", "midpoint"], text.encode())
    cert.write_bytes(proof)
    log = source.with_suffix(".race.trace")
    # Delay the fixed compiler, linker and probe launches. Once the
    # compiler starts, both inputs are checked and the linker has not
    # yet published any output. Avoid relying on compilation duration.
    args = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat",
            "-e", "inject=execveat:delay_enter=150ms", "-o", log,
            *native(exe, source, tools), "--require-cert", "midpoint", cert]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def raced(path, data):
            replace_during_link(proc, log, path, data)
            rejected = ask()
            assert rejected["revision"] == 1 and rejected["error"] == "stale inputs", rejected
            assert rejected["activeCertificate"] == opened["activeCertificate"], rejected
            assert "failedCertificate" not in rejected
            assert ask("status") == opened
            assert ask("call @3 5")["value"] == 6

        try:
            opened = ask()
            assert opened["revision"] == 1 and opened["native"], opened
            assert ask("handle tick")["handle"] == "@3"
            assert ask("step tick")["value"] == 1
            source.write_text(candidate)
            raced(source, text.encode())
            source.write_text(candidate)
            raced(cert, proof[:-1])
            cert.write_bytes(proof)
            assert ask("reload 1")["revision"] == 2
            assert ask("step @3")["value"] == 3
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stdout.read() and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.stdin.close()
                proc.wait(timeout=10)

    # An unchanged, unguarded VM reload bypasses checking and emission.
    # Failure of the parent's second sample still blocks that revision.
    traced = [shutil.which("strace"), "-f", "-qq", "-e", "trace=newfstatat",
              "-e", "inject=newfstatat:error=EINTR:when=2", "-o", log,
              exe, "--live", source]
    first, refused, retained, retry = batch(traced, "reload 1\nstatus\nreload 1\nquit\n")
    assert refused["revision"] == 1 and refused["error"] == "stale inputs"
    assert first == retained and retry["revision"] == 2 and retry["semantic_checked"] == 0
    assert "INJECTED" in log.read_text()


def guarded(exe, source, tools):
    """A matching sealed image is never sufficient evidence for a reload."""
    log = source.with_suffix(".guard-trace")
    proof = source.with_suffix(".cert")
    original = (ROOT / "examples/midpoint.c100").read_text() + "i32 tick(i32 n){return n+1;}\n"
    # The unchanged caller needs the checked proof of its changing callee.
    original += """#pure u32 quarter(u32 a,u32 b)
#requires(a<=b) #ensures(a<=result && result<=b) {return midpoint(a,midpoint(a,b));}
"""
    changed = original.replace("/ 2", "/ 3")
    source.write_text(original)
    good = command([exe, "--certify", "quarter"], original.encode())
    newer = command([exe, "--certify", "quarter"], changed.encode())
    assert b"rule ordered-calls-v1" in good and good != newer
    bad_row = good.replace(b"lin 4 1 1 1", b"lin 4 1 1 0")
    assert bad_row != good
    base = native(exe, source, tools)
    args = [*base, "--require-cert", "quarter", proof]
    for malformed in (args[:-1], args+["extra"], base+["--proof", "midpoint", proof]):
        assert batch(malformed, "", 2) == []
    traced = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat", "-o", log, *args]
    proof.write_bytes(bad_row)
    denied, = batch(traced, "call main\nquit\n", 1)
    assert denied["revision"] == 0 and denied["diagnostics"][0]["code"] == "E0700"
    assert "execveat(" not in log.read_text()
    proof.write_bytes(good)
    wrong_name, = batch([*base, "--require-cert", "midpoint", proof], "", 1)
    assert wrong_name["diagnostics"][0]["code"] == "E0700"
    # A valid replay cannot turn a failed backend into a VM session.
    broken = args.copy()
    broken[3] = "/bin/false"
    stopped, = batch(broken, "", 1)
    assert stopped["error"] == "worker failed" and stopped["revision"] == 0
    with subprocess.Popen(traced, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def deny(previous):
            reply = query(f"reload {previous['revision']}")
            assert reply["revision"] == previous["revision"] and not reply["ok"], reply
            assert reply["diagnostics"][0]["code"] == "E0700", reply
            assert query("status") == previous
            assert query("call @1 4 10")["value"] == 7

        try:
            initial = query()
            assert initial["native"] and initial["native_emitted"] == 4
            assert query("handle midpoint")["handle"] == "@1"
            assert query("call quarter 4 10")["value"] == 5
            assert query("step tick")["value"] == 1
            # Change only the detached input. No request may reuse the
            # previous revision's proof, even if all code still matches.
            for bad in (bad_row, good[:-1], good+b"\n", b"x"*8193, newer):
                proof.write_bytes(bad)
                deny(initial)
            proof.unlink()
            deny(initial)
            other = source.with_suffix(".copy")
            other.write_bytes(good)
            proof.symlink_to(other)
            deny(initial)
            other.replace(proof)
            same = query("reload 1")
            assert same["revision"] == 2 and same["native_reused"] == 4
            assert same["semantic_checked"] == 4 and same["proof_reused"] == 0
            assert same["semantic_reused"] == same["native_emitted"] == 0
            source.write_text(changed)
            deny(same)
            proof.write_bytes(newer)
            source.write_text(changed.replace("tick(i32 n)", "tick(i32 n) #requires(n>0)"))
            assert query("reload 2")["error"] == "incompatible interface"
            assert query("status") == same
            assert query("call @1 4 10")["value"] == 7
            source.write_text(changed)
            result = query("reload 2")
            assert result["revision"] == 3 and result["native_emitted"] == 1, result
            assert result["native_reused"] == 3 and result["semantic_checked"] == 4
            assert query("call @1 4 10")["value"] == 6
            assert query("call quarter 4 10")["value"] == 4
            assert query("step tick")["value"] == 2
            assert query("call @1 10 4")["trap"] == "T0004"
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
    # Only startup and the final authorized replacement may invoke llc
    # and ld. Only the latter may merge a patch against the old object.
    record = log.read_text()
    assert record.count("-filetype=obj") == record.count("-static") == 2, record
    assert record.count('"/proc/self/fd/3"') == 1, record


def incremental(exe, source, tools):
    # Observe actual IR submitted to llc independently of reuse counters.
    # The same caller must see every changed dependency through relocations.
    log = source.with_suffix(".reuse")
    original = """module reload;
i32 outer(i32 n){return twice(n)+1;}
i32 leaf(i32 n){return n+1;}
i32 twice(i32 n){return leaf(leaf(n));}
i32 rec(i32 n){if(n==0){return 0;}return rec(n-1);}
i32 trap(i32 n) #requires(n>=0){return outer(n)/n;}
"""
    source.write_text(original)
    args = [shutil.which("strace"), "-f", "-qq", "-s", "262144", "-e",
            "trace=execveat,pwrite64", "-o", log, *native(exe, source, tools)]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def query(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def edit(text, revision, count):
            source.write_text(text)
            info = query(f"reload {revision}")
            assert info["native_emitted"] == count and info["native_reused"] == 5-count, info
            assert info["revision"] == revision+1

        def trap(line, text, code, selection):
            result = query(line)
            start = text.encode().index(selection.encode())
            assert (result["trap"], result["start"], result["end"]) == (
                code, start, start+len(selection.encode())), result

        try:
            assert query()["native_emitted"] == 5
            assert query("call outer 3")["value"] == 6
            changed = original.replace("n+1", "n*2+1")
            edit(changed, 1, 1)
            assert query("call outer 3")["value"] == 16
            # Relocation-only edit shifts every span but emits no object.
            shifted = "// λλλ\n"+changed
            edit(shifted, 2, 0)
            trap("call trap -1", shifted, "T0004", "#requires(n>=0)")
            trap("call trap 0", shifted, "T0002", "outer(n)/n")
            trap("call rec 512", shifted, "T0011", original.splitlines()[4])
            # One replacement references another new definition. A new
            # call site also targets a function inherited from the cache.
            multi = shifted.replace("n*2+1", "n+4").replace("leaf(leaf(n))", "leaf(n)+rec(1)")
            edit(multi, 3, 2)
            assert query("call outer 3")["value"] == 8
            source.write_text(multi.replace("#requires(n>=0)", "#requires(n>0)"))
            assert query("reload 4")["error"] == "incompatible interface"
            assert query("call outer 3")["value"] == 8
            edit(multi.replace("n+4", "n+5"), 4, 1)
            assert query("call outer 3")["value"] == 9
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
    record = log.read_text()
    ir = [line for line in record.splitlines() if "pwrite64(" in line and "define void @fn" in line]
    modules = [re.findall(r"define void @fn(\d+)\(", line) for line in ir]
    assert modules == [["1", "2", "3", "4", "5"], ["2"], ["2", "3"], ["2"]], modules
    dependencies = [re.findall(r"declare void @fn(\d+)\(", line) for line in ir]
    assert dependencies == [[], [], ["4"], []], dependencies
    assert record.count("-filetype=obj") == 4
    assert record.count('"/proc/self/fd/3"') == 3


def llvm_linker(exe, folder, tools, lld):
    """Exercise the explicit ELF driver, including patch rollback and pinning."""
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        root = Path(temp).resolve()
        linker = root / "ld.lld"
        linker.symlink_to(lld)
        alternate = {**tools, "C100_LD": str(linker)}
        source = root / "leaf.c100"
        incremental(exe, source, alternate)
        trace = source.with_suffix(".reuse").read_text()
        assert trace.count('["ld", "--threads=1", "-static", "--fatal-warnings", '
                           '"-o", "-", "/proc/self/fd/0"]') == 4
        assert trace.count('["ld", "--threads=1", "-r", "-x", "--fatal-warnings", '
                           '"-o", "-", "/proc/self/fd/0", "/proc/self/fd/3"]') == 3
        guarded(exe, source, alternate)

        # Select from the supplied basename once, even after retargeting
        # the symlink. Verify old code survives a rejected replacement.
        initial = "module leaf;i32 leaf(i32 n){return n+1;}"
        source.write_text(initial)
        with subprocess.Popen(native(exe, source, alternate), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=root, text=True, env=ENV) as proc:
            try:
                assert json.loads(proc.stdout.readline())["revision"] == 1
                linker.unlink()
                linker.symlink_to("/bin/false")
                source.write_text(initial.replace("+1", "+4"))
                print("reload 1", file=proc.stdin, flush=True)
                assert json.loads(proc.stdout.readline())["revision"] == 2
                source.write_text(initial.replace("+1", "+false"))
                out, err = proc.communicate("reload 2\ncall leaf 6\nquit\n", timeout=20)
                bad, value = map(json.loads, out.splitlines())
                assert not bad["ok"] and bad["revision"] == 2
                assert value["value"] == 10 and proc.returncode == 0 and not err
            finally:
                if proc.poll() is None:
                    proc.kill()
        assert not (root / "-").exists()
        source.write_text(initial)
        failed, = batch(native(exe, source, alternate), "", 1)
        assert failed["error"] == "worker failed"
        print("LLD static link, incremental merge, spans, evidence, pin and rollback passed")


def graph_race(exe, folder, tools):
    """An entry, import or lock replacement during linking rejects a graph patch."""
    root = folder / (exe.name + " graph race")
    root.mkdir()
    lock = root / "main.c100.lock"
    entry = root / "main.c100"
    leaf = root / "math.c100"
    text = "module root; import math; i32 tick(i32 n){return math.plus(n);} i32 main(){return tick(40);}"
    lib = "module math; pub i32 plus(i32 n){return n+1;}"
    entry.write_text(text)
    leaf.write_text(lib)
    shell = ["/bin/sh", "-c"]
    grants = [exe, root, folder, root, tools["C100_LLC"], tools["C100_LD"]]
    pinned = command([*shell, 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                      "lock", *grants])
    lock.write_bytes(pinned)
    log = root / "patch.trace"
    args = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat",
            "-e", "inject=execveat:delay_enter=150ms", "-o", log, *shell,
            'printf "%s" "$$" > "$2/worker.pid" && '
            'exec "$1" --live-project-native-locked "$5" "$6" 3< "$2" 4< "$3" 5< "$4"',
            "manual", *grants]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line=None):
            if line:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            opened = ask()
            assert opened["revision"] == 1 and opened["native"], opened
            assert ask("step tick")["value"] == 1
            pid = (root/"worker.pid").read_text()
            parent = Path("/proc") / pid

            def granted():
                return {p.name:p.stat().st_ino for p in (parent/"fd").iterdir()}

            def tables():
                return [m for m in (parent/"maps").read_text().splitlines() if "rw-s" in m]

            initial, mappings = granted(), tables()
            changed = text.replace("math.plus(n)", "math.plus(n)+1")
            for path in (leaf, lock, entry):
                entry.write_text(changed)
                good = path.read_bytes()
                replace_during_link(proc, log, path, b"replaced")
                refused = ask()
                assert refused.get("error") == "stale inputs" and refused["revision"] == 1, refused
                assert ask("status") == opened
                assert ask("call tick 40")["value"] == 41
                assert granted() == initial and tables() == mappings
                path.write_bytes(good)
            assert ask("reload 1")["revision"] == 2
            assert ask("step tick")["value"] == 3
            assert len(granted()) == len(initial)
            assert len(tables()) == len(mappings)
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stdout.read() and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.stdin.close()
                proc.wait(timeout=10)


def project(exe, folder, tools):
    """Observe graph patches with shared imports and repeated function names."""
    root = folder / (exe.name + " project")
    root.mkdir()
    pins = root / "locks"
    pins.mkdir()
    lock = pins / "main.c100.lock"
    entry = root / "main.c100"
    main = """module root; import left; import right;
i32 tick(i32 n){return left.value(n)+right.value(n);}
i32 main(){return tick(13);}
"""
    side = root / "right.c100"
    right = "module right; import leaf; pub i32 value(i32 n){return leaf.value(n)*2;}"
    leaf = root / "leaf.c100"
    template = "module leaf; pub i32 value(i32 n){return n+1;}"
    (root / "left.c100").write_text(right.replace("right", "left").replace("*2", ""))
    side.write_text(right)
    entry.write_text(main)
    grants = [exe, root, folder, pins, tools["C100_LLC"], tools["C100_LD"]]
    shell = ["/bin/sh", "-c"]
    args = [*shell, 'exec "$1" --live-project-native-locked "$5" "$6" 3< "$2" 4< "$3" 5< "$4"',
            "session", *grants]

    def issue():
        content = command([*shell, 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                           "lock", *grants])
        lock.write_bytes(content)

    vm = [*shell, 'exec "$1" --live-project-locked 3< "$2" 4< "$3" 5< "$4"', "vm", *grants]

    def cold():
        return batch(vm, "call main\nquit\n")[1]

    # A scalar record is supported even after the final function.
    template += "struct Hidden { i32 x; };"
    leaf.write_text(template)
    issue()
    assert batch(args, "call main\nquit\n")[1] == cold()
    # Rebuild a nested field in the shared import. Even an unused
    # imported child must satisfy the native profile on initial load.
    template = template.replace("return n+1;", "Nested h=Nested{item:Hidden{x:n+1}};return h.item.x;")
    template += "struct Nested { Hidden item; };"
    unused = template+"struct Unused { Child child; };struct Child { Shade tint; };enum Shade { Blue };"
    leaf.write_text(unused)
    issue()
    assert cold()["value"] == 42
    assert batch(args, "call main\nquit\n")[1] == cold()
    leaf.write_text(template)
    issue()
    for index in (-1, -2):
        denied = args.copy()
        denied[index] = "/bin/false"
        failed, = batch(denied, "", 1)
        assert failed["error"] == "worker failed" and failed["revision"] == 0
    log = root / "calls.trace"
    traced = [shutil.which("strace"), "-f", "-qq", "-s", "262144", "-e",
              "trace=execveat,pwrite64", "-o", log, *args]
    with subprocess.Popen(traced, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def query(line=None):
            if line is not None:
                print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def compare(rev, emitted, value):
            issue()
            report = query(f"reload {rev}")
            assert report["ok"] and report["revision"] == rev+1, report
            assert report["native_emitted"] == emitted and report["native_reused"] == 5-emitted
            assert report["semantic_reused"] == 0 and report["semantic_checked"] == 5
            actual = query("call main")
            assert actual == {**cold(), "revision": rev+1}, actual
            if value is None:
                assert actual["trap"] == "T0002" and actual["origin"] == "leaf"
                assert actual["start"] == leaf.read_bytes().index(b"1/(n-13)")
            else:
                assert actual["value"] == value, actual

        try:
            initial = query()
            assert initial["native_emitted"] == 5
            assert query("call main") == cold()
            leaf.write_text(template.replace("n+1", "n+2"))
            assert query("reload 1")["diagnostics"][0]["code"] == "E0304"
            assert query("status") == initial and query("call main")["value"] == 42
            compare(1, 1, 45)
            # An updated lock cannot authorize a field layout change.
            leaf.write_text(template.replace("n+1}", "n+2,y:true}").replace("i32 x;", "i32 x;bool y;"))
            issue()
            assert cold()["value"] == 45
            assert query("reload 2")["error"] == "incompatible interface"
            assert query("call main")["value"] == 45
            leaf.write_text(template.replace("n+1", "n+2"))
            # A fresh valid pin does not permit changed binding order.
            entry.write_text(main.replace("import left; import right;", "import right; import left;"))
            issue()
            assert cold()["value"] == 45
            assert query("reload 2")["error"] == "incompatible interface"
            assert query("call main")["value"] == 45
            entry.write_text(main.replace("+right", "-right"))
            side.write_text(right.replace("*2", "*3"))
            compare(2, 2, -30)
            trapping = template.replace("n+1", "1/(n-13)")
            leaf.write_text(trapping)
            compare(3, 1, None)
            leaf.write_text("/* updated origin */\n"+trapping)
            compare(4, 0, None)
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()
    record = log.read_text()
    ir = [line for line in record.splitlines() if "pwrite64(" in line and "define void @fn" in line]
    modules = [re.findall(r"define void @fn(\d+)\(", line) for line in ir]
    assert modules == [["1", "2", "3", "4", "5"], ["4"], ["1", "5"], ["4"]], modules
    assert re.findall(r"\\nrun(\d+):", ir[0]) == ["1", "2"], ir[0][-2000:]
    assert record.count("-filetype=obj") == record.count("-static") == 4
    assert record.count('"/proc/self/fd/3"') == 3

    # A root client can consume a tagged value across an import, while
    # the live packet still sees just the scalar entry point.
    entry.write_text("""module root; import leaf;
Option<i32> run(i32 n){return Some(1+leaf.find(n)?);}
i32 main(){match(run(40)){Some(x)=>{return x;}None=>{return -1;}}}
""")
    leaf.write_text("""module leaf;
pub type Found=Option<i32>;
pub Found find(i32 n){if(n<0){return None;}return Some(n+1);}
""")
    issue()
    opened, result = batch(args, "call main\nquit\n")
    assert opened["native_emitted"] == 3 and result == cold() and result["value"] == 42

    # Mutating a record argument in a different module leaves the
    # caller's original copy unchanged. Only the scalar entry is public.
    entry.write_text("""module root; import leaf;
i32 main(){
    auto input=leaf.Point{x:41,ok:true};
    leaf.Point output=leaf.bump(input);
    #check(input.x==41 && output.ok);
    return output.x;
}
""")
    leaf.write_text("""module leaf;
pub struct Point{ i32 x; bool ok; };
pub Point bump(Point p){if(p.ok){p.x=p.x+1;}return p;}
""")
    issue()
    opened, result = batch(args, "call main\nquit\n")
    assert opened["native_emitted"] == 2 and result == cold() and result["value"] == 42

    # An imported declaration can be called through a thin callback
    # inside the guest but cannot become a command handle.
    entry.write_text("""module root; import leaf;
type Op=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
Op choose(bool local){if(local){return inc;}return leaf.bump;}
i32 main(){return choose(false)(40);}
""")
    leaf.write_text("module leaf; pub i32 bump(i32 n){return n+2;}")
    issue()
    for process in (vm, args):
        with loan_session(process) as ask:
            assert ask("call main")["value"] == 42
            assert ask("call choose true")["handle"] == ask("handle inc")["handle"]
            assert ask("call choose false")["error"] == "invalid scalar arguments"
            assert ask("call main")["value"] == 42

    # The borrowed window addresses only the two middle elements
    # in the caller's frame, even across an imported function boundary.
    entry.write_text("""module root; import leaf;
i32 main(){
    i32[4] a=[11,40,1,22];
    leaf.bump(view_mut(a,1,3));
    #check(a[0]==11 && a[3]==22);
    return a[1]+a[2];
}
""")
    leaf.write_text("module leaf;pub void bump(slice_mut<i32> s){s[1]=s[1]+1;}")
    issue()
    opened, result = batch(args, "call main\nquit\n")
    assert opened["native_emitted"] == 2 and result == cold() and result["value"] == 42
    leaf.write_text("module leaf;pub void bump(slice_mut<i32> s){s[2]=1;}")
    issue()
    opened, result = batch(args, "call main\nquit\n")
    assert result == cold() and result["trap"] == "T0006" and result["origin"] == "leaf"

    # A floating-point helper can be replaced behind the same integer
    # caller only after its imported bytes have been pinned again.
    entry.write_text("module root;import leaf;i32 main(){return cast<i32>(leaf.shift(40));}")
    helper = "module leaf;pub f64 shift(f64 x){return x+2.0;}"
    leaf.write_text(helper)
    issue()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 2
            assert ask("call main") == cold()
            leaf.write_text(helper.replace("x+2.0", "fma(x,1.0,3.0)"))
            blocked = ask("reload 1")
            assert not blocked["ok"] and blocked["revision"] == 1
            assert ask("call main")["value"] == 42
            issue()
            changed = ask("reload 1")
            assert changed["native_reused"] == changed["native_emitted"] == 1, changed
            assert ask("call main") == {**cold(), "revision": 2, "value": 43}
            leaf.write_text(helper.replace("f64", "f32"))
            issue()
            assert ask("reload 2")["error"] == "incompatible interface"
            assert ask("call main")["value"] == 43
            # A private function in an import retains its owner's
            # ordinal, source origin and lock, including after relocation.
            captured = helper.replace("x+2.0", "fn[&x]()->f64{return x+2.0;}()")
            leaf.write_text(captured)
            issue()
            patch = ask("reload 2")
            assert patch["native_emitted"] == patch["native_reused"] == 1, patch
            assert ask("call main") == {**cold(), "revision": 3, "value": 42}
            bad = captured.replace("x+2.0", "cast<f64>(1/0)")
            leaf.write_text(bad)
            assert ask("reload 3")["diagnostics"][0]["code"] == "E0304"
            assert ask("call main")["value"] == 42
            issue()
            patch = ask("reload 3")
            assert patch["native_emitted"] == patch["native_reused"] == 1, patch
            trap = ask("call main")
            assert trap == {**cold(), "revision": 4} and trap["trap"] == "T0002", trap
            assert trap["origin"] == "leaf" and bad[trap["start"]:trap["end"]] == "1/0"
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()

    # Imported named and private targets have no public handle. The
    # import's byte offsets can change without moving any root slot.
    entry.write_text("module root; import leaf; i32 main(){return leaf.pick()(41);}")
    helper = """module leaf;
pub type Op=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
pub Op pick(){return inc;}
"""
    leaf.write_text(helper)
    issue()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 3
            assert ask("call main") == cold() and cold()["value"] == 42
            assert not ask("call @2")["ok"] and not ask("call @3")["ok"]
            changed = helper.replace("return inc;", "return fn(i32 n)->i32{return 1/(n-41);};")
            leaf.write_text(changed)
            assert ask("reload 1")["diagnostics"][0]["code"] == "E0304"
            assert ask("call @1")["value"] == 42
            issue()
            patch = ask("reload 1")
            assert patch["native_emitted"] == 2 and patch["native_reused"] == 1, patch
            trap = ask("call @1")
            assert trap == {**cold(), "revision": 2} and trap["trap"] == "T0002", trap
            assert trap["origin"] == "leaf" and changed[trap["start"]:trap["end"]] == "1/(n-41)"
            leaf.write_text(helper.replace("n+1", "n+3"))
            issue()
            assert ask("reload 2")["native_emitted"] == 3
            assert ask("call @1") == {**cold(), "revision": 3, "value": 44}
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()

    borrowed_project(args, entry, leaf, issue, cold)
    loan_project(args, entry, leaf, issue, cold)
    enum_project(args, entry, leaf, issue, cold)
    tagged_callbacks_project(args, entry, leaf, issue, cold)
    heap_project(vm, entry, leaf, issue)
    heap_project(args, entry, leaf, issue)
    guarded_native_project(grants, entry, leaf, issue)


def guarded_native_project(grants, entry, leaf, issue):
    """Neither a rejected initial graph nor a rejected patch may invoke tools."""
    proof = entry.parent / "live proof"
    log = entry.parent / "proof.trace"
    body = (ROOT / "examples/midpoint.c100").read_text().replace("module demo;", "module demo;import leaf;")
    entry.write_text(body.replace("return 0;", "return leaf.read();"))
    leaf.write_text("module leaf;pub i32 read(){return 42;}")
    issue()
    shell = ["/bin/sh", "-c"]
    good = command([*shell, 'exec "$1" --certify-project midpoint < "$2/main.c100" 3< "$2" 4< "$3"',
                    "cert", *grants])
    args = [*shell, 'exec "$1" --live-project-native-locked "$5" "$6" --require-cert midpoint "$7" '
            '3< "$2" 4< "$3" 5< "$4"', "guard", *grants, proof]
    for malformed in ('--wrong midpoint "$7"', '--require-cert midpoint', '--require-cert midpoint "$7" extra'):
        bad = args.copy()
        bad[2] = bad[2].replace('--require-cert midpoint "$7"', malformed)
        assert batch(bad, "", 2) == []
    traced = [shutil.which("strace"), "-f", "-qq", "-e", "trace=execveat", "-o", log, *args]
    proof.write_bytes(good[:-1])
    denied, = batch(traced, "", 1)
    assert denied["revision"] == 0 and denied["diagnostics"][0]["code"] == "E0700"
    assert "execveat(" not in log.read_text()
    proof.write_bytes(good)
    with loan_session(traced) as ask:
        leaf.write_text(leaf.read_text().replace("42", "43"))
        assert ask("reload 1")["diagnostics"][0]["code"] == "E0304"
        issue()
        proof.write_bytes(good+b"\n")
        assert ask("reload 1")["diagnostics"][0]["code"] == "E0700"
        assert ask("call main")["value"] == 42
    trace = log.read_text()
    # Exactly one backend and one linker, for the initial image.
    assert trace.count("-filetype=obj") == trace.count("--fatal-warnings") == 1, trace


def tagged_callbacks_project(args, entry, leaf, issue, cold):
    """Private callback identities and spans belong to the published module."""
    entry.write_text("module root;import leaf;i32 main(){match(leaf.pick()){"
                     "Some(f)=>{return f(41);}None=>{return 0;}}}")
    body = ("module leaf;pub type Op=fn(i32)->i32;i32 inc(i32 x){return x+1;}"
            "pub Option<Op> pick(){return Some(inc);}")
    leaf.write_text(body)
    issue()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 3
            assert ask("call @1") == cold() and ask("call main")["value"] == 42
            assert not ask("call @2")["ok"]
            failed = body.replace("Some(inc)", "Some(fn(i32 x)->i32{return x/0;})")
            leaf.write_text(failed)
            blocked = ask("reload 1")
            assert blocked["revision"] == 1 and blocked["diagnostics"][0]["code"] == "E0304"
            assert ask("call main")["value"] == 42
            issue()
            row = ask("reload 1")
            assert row["native_emitted"] == 2 and row["native_reused"] == 1, row
            trap = ask("call main")
            assert trap == {**cold(), "revision": 2} and trap["trap"] == "T0002", trap
            assert trap["origin"] == "leaf" and failed[trap["start"]:trap["end"]] == "x/0"
            leaf.write_text(body.replace("Some(inc)", "None"))
            issue()
            assert ask("reload 2")["revision"] == 3
            assert ask("call @1") == {**cold(), "revision": 3} and ask("call main")["value"] == 0
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def borrowed_project(args, entry, leaf, issue, cold):
    """An imported adapter must trap at its original borrow site."""
    from test_seed_native import THUNK_DEPTH
    entry.write_text("module root;import leaf;i32 a(){return leaf.down(170);}"
                     "i32 b(){return a();}i32 main(){return b();}")
    depth = THUNK_DEPTH.replace("module depth;", "module leaf;").replace("i32 down", "pub i32 down")
    leaf.write_text(depth.replace("n==0", "n<=1"))
    issue()
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 5
            assert ask("call main") == cold() and ask("call @3")["value"] == 42
            for rev, prefix in enumerate(("", "/* shift borrow */"), 1):
                shifted = depth.replace("auto step", prefix+"auto step")
                leaf.write_text(shifted)
                blocked = ask(f"reload {rev}")
                assert blocked["revision"] == rev and blocked["diagnostics"][0]["code"] == "E0304"
                if rev == 1:
                    assert ask("call @3")["value"] == 42
                issue()
                row = ask(f"reload {rev}")
                assert row["native_emitted"] == 2 and row["native_reused"] == 3, row
                trap = ask("call @3")
                assert trap == {**cold(), "revision": rev+1} and trap["trap"] == "T0011", trap
                assert trap["origin"] == "leaf"
                assert shifted[trap["start"]:trap["end"]] == "borrow_fn(step)"
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def missing_patch(module, folder, tools):
    # Simulate a successful compiler process that wrote no patch. GNU ld
    # can otherwise accept the empty file and publish the stale code.
    call = b"%compiled = call i1 @native_exec(i64 %llc, ptr @native_llargs, i64 %src, i64 %dst)"
    assert module.count(call) == 1
    altered = module.replace(call, b"""%test_candidate = load i64, ptr @native_pending
  %patch = icmp ne i64 %dst, %test_candidate
  br i1 %patch, label %skip, label %make
make:
  %built = call i1 @native_exec(i64 %llc, ptr @native_llargs, i64 %src, i64 %dst)
  br label %skip
skip:
  %compiled = phi i1 [true, %compile], [%built, %make]""")
    _, exe = compile_module(folder, "missing-patch", altered, 0, tools)
    source = folder / "missing.c100"
    source.write_text("module m;i32 tick(i32 n){return n+1;}")
    with subprocess.Popen(native(exe, source, tools), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=ENV) as proc:
        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            source.write_text("module m;i32 tick(i32 n){return n+2;}")
            out, _ = proc.communicate("reload 1\nstep tick\nquit\n", timeout=20)
            first, second = map(json.loads, out.splitlines())
            assert first["error"] == "worker failed" and first["revision"] == 1
            assert second["value"] == 1
        finally:
            if proc.poll() is None:
                proc.kill()


def publication_faults(module, folder, tools):
    # Faults exist only in this test build. Select an operation via the
    # comment on the candidate. Preserve the real compiler, linker and
    # packet transport, including the attempted publication on recovery.
    hook = b"define internal i32 @native_step(i32 %action, i32 %a, i32 %b) {\nentry:\n"
    word = b"%value = trunc i64 %reply to i32\n  ret i32 %value"
    assert module.count(hook) == module.count(word) == 1
    altered = module.replace(hook, hook + b"""  %selector = call i32 @io_read(i32 0, i32 2)
  %injected = icmp eq i32 %action, %selector
  %trialfd = load i64, ptr @native_trial
  %number64 = sext i32 %a to i64
  %isimage = icmp eq i64 %trialfd, %number64
  %sealing = icmp eq i32 %action, 53
  %imageseal = and i1 %sealing, %isimage
  %second = icmp eq i32 %selector, 56
  %selected = select i1 %imageseal, i1 %second, i1 %injected
  br i1 %selected, label %bad, label %continue
bad:
  ret i32 0
continue:
""").replace(word,b"""%original = trunc i64 %reply to i32
  %which = sub i32 %selector, 65
  %reading = icmp eq i32 %action, 55
  %target = icmp eq i32 %which, %a
  %damage = and i1 %reading, %target
  %mask = zext i1 %damage to i32
  %value = xor i32 %original, %mask
  ret i32 %value""")
    _, exe = compile_module(folder, "publication-faults", altered, 0, tools)
    source = folder / "trial.c100"
    def write(marker, value):
        source.write_text(f"//{marker}\nmodule trial;i32 tick(i32 n){{return n+{value};}}")
    write("-", 1)
    with loan_session(native(exe, source, tools)) as ask:
        handle = ask("handle tick")["handle"]
        # 0–6 select creation, write, compilation, merge, link, object
        # seal and probe. 8 selects the image seal. A–D flip a reply bit.
        for marker in "01234568ABCD":
            write(marker, 2)
            bad = ask("reload 1")
            assert bad["error"] == "worker failed" and bad["revision"] == 1, (marker,bad)
            assert ask("call "+handle+" 41")["value"] == 42
        write("-", 2)
        assert ask("reload 1")["revision"] == 2
        assert ask("call "+handle+" 41")["value"] == 43
    print("Native publication rejected eight failed steps and four corrupt probe words")


def captures(exe, source, tools):
    """Compare the shared local-call profile and keep wider VM cases distinct."""
    from test_seed_live import CAPTURE_ROWS
    from test_seed_native import ZERO

    def compare(text, lines, status=0):
        source.write_text(text)
        reference = batch([ZERO, "live", source], lines, status)
        direct = batch([exe, "--live", source], lines, status)
        assert len(reference) == len(direct)
        for expected, actual in zip(reference, direct):
            for key in ("revision", "ok", "value", "trap", "start", "end", "handle",
                        "generation", "function_id", "pending", "clock", "task", "slot"):
                assert actual.get(key) == expected.get(key), (key, actual, expected)
        if status:
            for key in ("code", "start", "end"):
                assert reference[0]["diagnostics"][0][key] == direct[0]["diagnostics"][0][key]
        return direct

    def all_three(text, lines):
        vm = compare(text, lines)
        compiled = batch(native(exe, source, tools), lines)
        assert compiled[0]["native"] and compiled[1:] == vm[1:], compiled
        return compiled[1:]

    steps = "handle answer\nstart @1\npoll\ndrain\nquit\n"
    assert compare(CAPTURE_ROWS, steps)[-1]["value"] == 42
    assert compare(CAPTURE_ROWS.replace("a[1][2];", "a[1][2]/0;"), steps)[-1]["trap"] == "T0002"
    compare(CAPTURE_ROWS.replace("fn[a]", "fn[&a]").replace("a[1][2]=9;", ""), "", 1)
    compare(CAPTURE_ROWS.replace("return a[1][2]", "#prove(false);return a[1][2]"), "", 1)
    compare("module hot;#pure i32 f(i32 n){return fn[n]()->i32{auto a=[n];"
            "auto v=view_mut(a,0,1);return v[0];}();}", "", 1)
    large = ("module hot;i32 f(i32 n){auto a=[" + ",".join(["42"]*256) +
             "];return fn[a]()->i32{return a[255];}();}")
    assert all_three(large, "call f 0\nquit\n")[-1]["value"] == 42
    source.write_text(large.replace("fn[a]", "fn[a,n]"))
    too_big, = batch([exe, "--live", source], "", 1)
    assert too_big["diagnostics"][0]["code"] == "E0200"
    assert batch(native(exe, source, tools), "", 1)[0]["diagnostics"] == too_big["diagnostics"]
    literal = "fn[&n]()->i32{return down(n-1);}"
    recurse = ("module depth;type Read=fn_ref()->i32;i32 invoke(Read f){return f();}"
               "i32 down(i32 n){if(n==0){return 42;}auto step=" + literal +
               ";return invoke(borrow_fn(step));}i32 a(){return down(170);}"
               "i32 b(){return a();}i32 main(){return b();}")
    safe, trapped = all_three(recurse, "call a\ncall main\nquit\n")
    assert safe["value"] == 42 and trapped["trap"] == "T0011"
    assert recurse[trapped["start"]:trapped["end"]] == literal
    for capture in ("x", "&x"):
        text = f"module hot;i32 read(i32 x){{return fn[{capture}]()->i32{{return x;}}();}}"
        assert all_three(text, "call read 42\nquit\n")[-1]["value"] == 42
    assert all_three("module hot;i32 read(){return fn()->i32{return 42;}();}",
                     "call read\nquit\n")[0]["value"] == 42
    assert all_three("module hot;i32 a(){return 42;}i32 b(){auto f=a;return f();}",
                     "call b\nquit\n")[0]["value"] == 42
    assert all_three("module hot;type F=fn_ref()->i32;i32 a(){return 42;}",
                     "call a\nquit\n")[0]["value"] == 42
    for rejected in (CAPTURE_ROWS,
                     "module hot;type F=async fn()->i32;i32 a(){return 42;}"):
        source.write_text(rejected)
        denied, = batch(native(exe, source, tools), "", 1)
        assert denied["revision"] == 0 and denied["diagnostics"][0]["code"] == "E0700", denied

    # Multi-cell arguments shift over the descriptor. Shared aliases
    # observe the lexical frame and value copies stay frozen.
    sample = """module demo;
struct Pair { i32 left; i32 right; };
i32 scalar(i32 x){
    i32 y=1;auto add=fn[x,&y](i32 z)->i32{return x+y+z;};
    x=0;auto copy=add;i32 value=copy(1);y=4;return value;
}
i32 nested(i32 n){
    auto values=[[1,2,3],[4,5,n]];
    auto f=fn[values]()->i32{return fn[&values]()->i32{return values[1][2];}();};
    values[1][2]=0;return f();
}
i32 fields(i32 x){
    Pair p=Pair{left:1,right:2};
    auto adjust=fn[x,p](Pair v,i32 z)->Pair{return Pair{left:x+p.left+v.right,right:z};};
    p.left=0;return adjust(p,42).left;
}
i32 views(i32 n){
    auto a=[1,n,2];auto s=view(a,1,3);
    auto f=fn[s](i32 z)->i32{return s[0]+s[1]+z;};
    return f(0);
}
i32 tagged(i32 x){
    Option<i32> n=Some(x); auto plus=fn[n]()->i32{match(n){Some(y)=>{return y+1;}None=>{return 0;}}};
    return plus();
}
i32 traps(i32 x){return fn[x]()->i32{return 42/x;}();}
i32 recur(i32 n){if(n==0){return 42;}return fn[&n]()->i32{return recur(n-1);}();}
i32 deep(i32 n){return recur(n);}
i32 floating(){f64 a=41.0; return fn[a](f64 x)->i32{return cast<i32>(a+x);}(1.0);}
"""
    lines = ("call scalar 40\ncall nested 42\ncall fields 39\ncall views 40\ncall tagged 41\n"
             "call traps 0\ncall recur 255\ncall recur 256\ncall deep 256\ncall floating\nquit\n")
    replies = all_three(sample, lines)
    assert [row.get("value", row.get("trap")) for row in replies] == [
        42, 42, 42, 42, 42, "T0002", 42, "T0011", "T0011", 42]

    # The live stack and instruction budgets are specific to the
    # standalone engine. Compare exact spans, including inside a literal.
    source.write_text("module depth;i32 down(i32 n){auto a=[" + ",".join(["42"]*256) +
                      "];auto f=fn[a]()->i32{return a[0];};if(n>0){return down(n-1);}return f();}"
                      "i32 busy(i32 n){return fn[n]()->i32{while(true){}return n;}();}")
    lines = "call down 510\ncall busy 1\ncall down 506\nquit\n"
    replies = batch(native(exe, source, tools), lines)[1:]
    assert replies == batch([exe, "--live", source], lines)[1:]
    assert replies[0]["trap"] == replies[1]["trap"] == "T0010" and replies[2]["value"] == 42


def capture_reload(exe, source, tools):
    """Publish a whole private call graph behind one guarded public slot."""
    original = (ROOT / "examples/midpoint.c100").read_text() + """
i32 tick(i32 n){auto f=fn[n]()->i32{return n+1;};return f();}
i32 read(){return tick(41);}
"""
    nested = original.replace("n+1", "fn[&n]()->i32{return n+2;}()")
    proof = source.with_suffix(".cert")
    good = command([exe, "--certify", "midpoint"], original.encode())
    source.write_text(original)
    proof.write_bytes(good)
    args = [*native(exe, source, tools), "--require-cert", "midpoint", proof]
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def patch(version, text, emitted=1):
            source.write_text(text)
            row = ask(f"reload {version}")
            assert row["ok"] and row["revision"] == version+1, row
            assert row["native_emitted"] == emitted and row["native_reused"] == 4-emitted, row

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 4
            assert ask("handle tick")["handle"] == "@3"
            assert not ask("call @5")["ok"] and ask("step @3")["value"] == 1
            source.write_text(nested)
            proof.write_bytes(good[:-1])
            denied = ask("reload 1")
            assert denied["revision"] == 1 and denied["diagnostics"][0]["code"] == "E0700", denied
            assert ask("call read")["value"] == 42
            proof.write_bytes(good)
            patch(1, nested)
            assert ask("call read")["value"] == 43
            assert ask("step @3")["value"] == 3
            source.write_text(original.replace("fn[n]", "fn[&n]").replace("return f();", "n=0;return f();"))
            denied = ask("reload 2")
            assert denied["revision"] == 2 and denied["diagnostics"][0]["code"] == "E0500", denied
            source.write_text(original.replace("return n+1;", "auto a=[n];auto v=view_mut(a,0,1);return v[0];"))
            assert ask("reload 2")["error"] == "incompatible interface"
            assert ask("call @3 40")["value"] == 42
            bad = nested.replace("n+2", "n/0")
            patch(2, bad)
            result = ask("step @3")
            assert result["trap"] == "T0002" and bad[result["start"]:result["end"]] == "n/0", result
            # Removing and reintroducing all private symbols must not keep
            # a stale environment or advance the state of the failed step.
            patch(3, original.replace("auto f=fn[n]()->i32{return n+1;};return f();", "return n+4;"))
            assert ask("step @3")["value"] == 7
            patch(4, original)
            assert ask("call read")["value"] == 42 and not ask("call @5")["ok"]
            # Shift the unchanged owner, forcing a fresh set of private
            # ordinals. Its caller and the guarded function remain reusable.
            shifted = original.replace("return 0;", "i32 k=8;return k;")
            patch(5, shifted, emitted=2)
            assert ask("call main")["value"] == 8 and ask("call read")["value"] == 42
            # Introducing a thin dispatcher in a previously closure-only
            # session requires fresh evidence before it can be published.
            thin = shifted.replace("fn[n]()->i32{return n+1;};return f();",
                                   "fn(i32 x)->i32{return x+4;};return f(n);")
            source.write_text(thin)
            proof.write_bytes(good[:-1])
            denied = ask("reload 6")
            assert denied["revision"] == 6 and denied["diagnostics"][0]["code"] == "E0700"
            assert ask("call read")["value"] == 42
            proof.write_bytes(good)
            # The auto slot of a thin function has an unrestricted
            # effect bound. An explicit pure slot preserves tick's ABI.
            assert ask("reload 6")["error"] == "incompatible interface"
            patch(6, thin.replace("auto f=", "fn(i32)->i32 #pure f="))
            assert ask("call read")["value"] == 45
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def thin_values(exe, source, tools):
    """Compare the VM, hosted checker and native selector protocol."""
    from test_seed_native import fixtures

    def compare(text, expected=42):
        source.write_text(text)
        oracle(source, text, expected)
        lines = "call main\nquit\n"
        initial, reply = batch(native(exe, source, tools), lines)
        assert initial["native"] and reply == batch([exe, "--live", source], lines)[1], reply
        if isinstance(expected, int):
            assert reply["value"] == expected, reply
        else:
            trap, site = expected
            assert reply["trap"] == trap and text[reply["start"]:reply["end"]] == site, reply

    for name in ("callables", "seed_dispatch", "seed_lambdas"):
        compare((ROOT / "examples" / (name+".c100")).read_text(), 0)
    for name, text, expected in fixtures():
        if name == "total_callback":
            compare(text, expected)
            break
    else:
        raise AssertionError("missing total callback fixture")

    # An argument may overwrite the selected slot. Evaluate the callee
    # exactly once, before the argument, including across alias wrappers.
    compare("""module selected;
type Op=fn(i32)->i32;
type Other=fn(i32)->i32;
i32 inc(i32 x){return x+1;}
i32 twice(i32 x){return x*2;}
i32 replace(slice_mut<Other> table){table[0]=twice;return 41;}
i32 main(){
    Op[2] original=[inc,twice];
    Other[2] copy=original;
    #check(original[0](replace(view_mut(original,0,2)))==42);
    #check(copy[0](41)==42);
    auto invoke=fn[copy]()->i32{return copy[0](41);};
    #check(invoke()==42);
    return original[0](21);
}
""")
    compare("""module arrays;
type Pair=i32[2];
type Adjust=fn(Pair,i32)->Pair;
Pair adjust(Pair v,i32 delta){v[1]=v[1]+delta;return v;}
i32 main(){
    Adjust f=adjust;
    auto a=[1,40];
    Pair b=f(a,2);
    #check(a[1]==40);
    return b[1];
}
""")
    checked = """module guarded;
type Checked=fn(i32 n)->i32 #requires(n>0) #ensures(result==n+1);
struct Box{ Checked step; };
i32 inc(i32 a) #requires(a>0) #ensures(result==a+1){return a+1;}
Box make(){return Box{step:inc};}
i32 main(){Box[1] items=[make()];return items[0].step(41);}
"""
    from test_seed_record_native import INLINE_GUARDS
    for guarded in (checked, INLINE_GUARDS):
        compare(guarded)
        compare(guarded.replace("step(41)", "step(0)"), ("T0004", "#requires(a>0)"))
        compare(guarded.replace("return a+1", "return a+2"), ("T0005", "#ensures(result==a+1)"))

    source.write_text("""module limits;
i32 down(i32 n){if(n==0){return 42;}auto f=down;return f(n-1);}
i32 busy(){auto f=fn()->i32{while(true){}return 0;};return f();}
i32 wide(i32 n){auto f=wide;auto table=[""" + ",".join(["f"]*256) +
                      "];auto copy=table;if(n>0){return copy[0](n-1);}return 42;}")
    lines = "call down 511\ncall down 512\ncall busy\ncall wide 511\ncall wide 1\nquit\n"
    replies = batch(native(exe, source, tools), lines)[1:]
    assert replies == batch([exe, "--live", source], lines)[1:], replies
    assert [r.get("value", r.get("trap")) for r in replies] == [42, "T0011", "T0010", "T0010", 42]


def published_effects(exe, source, tools):
    from test_seed_native import ZERO
    # Changing the inferred effects is allowed under the same explicit
    # promise. Retained native callers must see the new target permissions.
    base = """module ceiling;
type Op=fn(i32)->i32;
i32 clean(i32 n){return n+1;}
i32 dirty(i32 n){i32[1] a=[n];auto v=view_mut(a,0,1);return v[0];}
#noalloc i32 choose(i32 n){return clean(n);}
Op pick(){return choose;}
i32 main(){return pick()(41);}
"""
    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            handle = ask("call pick")["handle"]
            assert ask("call main")["value"] == 42
            wide = base.replace("return clean", "return dirty")
            for revision, text, want in ((1, wide, 41), (2, base, 42)):
                source.write_text(text)
                row = ask(f"reload {revision}")
                assert row["ok"], row
                if args[1] == "--live-native":
                    # choose, the producer and its indirect caller
                    assert row["native_emitted"] == 3, row
                assert ask("call pick")["handle"] == handle
                assert ask("call " + handle + " 41")["value"] == want
                assert ask("call main")["value"] == want
            for invalid in (base.replace("#noalloc", "#noblock"),
                            base.replace("return clean(n);", "auto p=alloc(n);free(p);return n;")):
                source.write_text(invalid)
                assert not ask("reload 3")["ok"]
                assert ask("call main")["value"] == 42
        # Without a promise the inferred public bound must stay fixed.
        source.write_text(base.replace("#noalloc ", ""))
        with loan_session(args) as ask:
            source.write_text(wide.replace("#noalloc ", ""))
            row = ask("reload 1")
            assert not row["ok"] and row["error"].startswith("incompatible interface"), row
            assert ask("call main")["value"] == 42
        # A dependent pure caller still has to check after the edit.
        direct = base.replace("i32 main(){return pick()(41);}", "#pure i32 main(){return choose(41);}")
        source.write_text(direct)
        with loan_session(args) as ask:
            source.write_text(direct.replace("return clean", "return dirty"))
            row = ask("reload 1")
            assert not row["ok"] and row["diagnostics"][0]["code"] == "E0600", row
            assert ask("call main")["value"] == 42


def named_results(exe, source, tools):
    from test_seed_native import ZERO
    base = """module factory;
type Op=fn(i32)->i32;
i32 plus(i32 n){return n+1;}
i32 twice(i32 n){return n*2;}
Op select(bool first){if(first){return plus;}return twice;}
Op chained(){return select(false);}
Op hidden(){return fn(i32 n)->i32{return n;};}
i32 through(i32 n){return hidden()(n);}
i32 main(){return select(true)(41);}
"""
    # Hosted and installed named results identify the same declarations.
    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            plus = ask("call select true")["handle"]
            twice = ask("call chained")["handle"]
            assert plus == ask("handle plus")["handle"] and twice == ask("handle twice")["handle"]
            assert ask("call select false")["handle"] == twice
            assert ask("call " + plus + " 41")["value"] == 42
            assert ask("call " + twice + " 21")["value"] == 42
            literal = ask("call hidden")["handle"]
            assert ask("call " + literal + " 41")["value"] == 41
            assert ask("call through 41")["value"] == 41
            # Relocate the declarations and the selected target.
            changed = base.replace("n+1", "n+2+3")
            source.write_text(changed)
            assert ask("reload 1")["ok"]
            assert ask("call chained")["handle"] == twice
            assert ask("call select true")["handle"] == plus
            assert ask("call " + plus + " 41")["value"] == 46
            source.write_text(changed.replace("return plus;", "return missing;"))
            assert not ask("reload 2")["ok"]
            assert ask("call select true")["handle"] == plus
            assert ask("call " + plus + " 41")["value"] == 46


def anonymous_results(exe, source, tools):
    base = """module factory;
type Op=fn(i32)->i32;
i32 plus(i32 n){return n+1;}
Op pick(bool anon){if(anon){return fn(i32 n)->i32{return n+2;};}return plus;}
i32 main(){return pick(true)(40);}
"""
    for args in ([exe, "--live", source], native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            # An ordinary in-program invocation cannot expose a private site.
            assert ask("call main")["value"] == 42
            assert ask("call @65538 1")["error"] == "unknown function"
            selected = ask("call pick true")["handle"]
            assert selected == "@65538" and ask(f"call {selected} 1")["value"] == 3
            assert ask(f"definition {selected}")["error"] == "unknown function"
            assert ask(f"callers {selected}")["error"] == "unknown function"
            # Returning a function value is not a direct call.
            assert not ask("callers plus")["callers"]
            caller, = ask("callers pick")["callers"]
            assert caller["handle"] == "@3" and caller["calls"] == 1
            assert ask("call pick false")["handle"] == ask("handle plus")["handle"]
            assert not ask(f"call {selected} false")["ok"]
            edited = base.replace("n+2", "n+4").replace("n+1", "n+1+5")
            source.write_text(edited)
            assert ask("reload 1")["ok"]
            assert ask(f"call {selected} 1")["value"] == 5
            # Reorder by inserting a helper before the owner and add
            # another private literal, displacing both IDs.
            extended = edited.replace("i32 plus", "i32 zero(){return fn()->i32{return 0;}();} i32 plus")
            source.write_text(extended)
            assert ask("extend 2")["ok"]
            assert ask("call pick true")["handle"] == selected
            assert ask(f"call {selected} 1")["value"] == 5
            literal = "fn(i32 n)->i32{return n+4;}"
            for replacement in ("plus", "fn(i32 x)->i32{return x+4;}",
                                literal + ";}if(!anon){return (" + literal + ")"):
                source.write_text(extended.replace(literal, replacement))
                row = ask("reload 3")
                assert row.get("error") == "incompatible interface" and row["revision"] == 3, row
                assert ask(f"call {selected} 1")["value"] == 5
            trapping = extended.replace("n+4", "n/0")
            source.write_text(trapping)
            assert ask("reload 3")["ok"]
            row = ask(f"call {selected} 1")
            assert row["trap"] == "T0002" and trapping[row["start"]:row["end"]] == "n/0", row


def inline_field_reload(exe, source, tools):
    from test_seed_native import ZERO

    original = """module router;
struct Box {fn(i32 n)->i32 #pure #requires(n>=0) run;};
#pure i32 inc(i32 a) #requires(a>=0){return a+1;}
#pure i32 other(i32 a) #requires(a>=0){return a+2;}
i32 noisy(i32 a) #requires(a>=0){auto p=alloc(a);free(p);return a;}
#pure i32 odd(i32 a) #requires(a>1){return a+2;}
i32 tick(i32 a){Box b=Box{run:inc};return b.run(a);}
i32 main(){return tick(41);}
"""
    compiled = native(exe, source, tools)
    for args in ([ZERO, "live", source], [exe, "--live", source], compiled):
        source.write_text(original)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for target, code in (("odd", "E0400"), ("noisy", "E0600"),
                                 ("fn[a](i32 n)->i32{return a+n;}", "E0400")):
                source.write_text(original.replace("run:inc", "run:" + target))
                denied = ask("reload 1")
                assert not denied["ok"] and denied["revision"] == 1, denied
                assert denied["diagnostics"][0]["code"] == code, denied
                assert ask("call main")["value"] == 42
            source.write_text(original.replace("run:inc", "run:other"))
            changed = ask("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            if args == compiled:
                assert changed["native_emitted"] == 1 and changed["native_reused"] == 5, changed
            assert ask("call main")["value"] == 43


def thin_reload(exe, source, tools):
    inline_field_reload(exe, source, tools)
    original = """module hot;
type Op=fn(i32)->i32 #pure;
#pure i32 inc(i32 n){return n+1;}
#pure i32 twice(i32 n){return n*2;}
#pure Op pick(){return inc;}
#pure i32 tick(i32 n){return pick()(n);}
i32 read(){return tick(41);}
i32 effect(i32 n){auto a=[n];auto v=view_mut(a,0,1);return v[0];}
#pure i32 wrong(bool v){if(v){return 1;}return 2;}
#pure i32 positive(i32 n) #requires(n>0){return n;}
"""
    source.write_text(original)
    with subprocess.Popen(native(exe, source, tools), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def patch(version, text, emitted=2):
            source.write_text(text)
            row = ask(f"reload {version}")
            assert row["ok"] and row["revision"] == version+1, row
            assert row["native_emitted"] == emitted and row["native_reused"] == 8-emitted, row

        try:
            initial = json.loads(proc.stdout.readline())
            assert initial["native_emitted"] == 8 and ask("handle tick")["handle"] == "@4"
            assert ask("step @4")["value"] == 1
            selected = ask("call pick")["handle"]
            assert selected == ask("handle inc")["handle"]
            assert ask("call " + selected + " 41")["value"] == 42
            for name, code in (("wrong", "E0400"), ("positive", "E0400"), ("effect", "E0600")):
                source.write_text(original.replace("return inc;", f"return {name};"))
                denied = ask("reload 1")
                assert denied["revision"] == 1 and denied["diagnostics"][0]["code"] == code, denied
                assert ask("status") == initial and ask("call read")["value"] == 42
            patch(1, original.replace("return inc;", "return twice;"))
            assert ask("call pick")["handle"] == ask("handle twice")["handle"]
            assert ask("call " + selected + " 41")["value"] == 42
            assert ask("step @4")["value"] == 2 and ask("call read")["value"] == 82
            hidden = original.replace("return inc;", "return fn(i32 x)->i32{return inc(x);};")
            patch(2, hidden)
            # Keep this literal private so it may still be removed below.
            assert ask("call @65539 41")["error"] == "unknown function"
            assert ask("step @4")["value"] == 3 and not ask("call @9")["ok"]
            failed = hidden.replace("inc(x)", "x/0")
            patch(3, failed)
            trap = ask("step @4")
            assert trap["trap"] == "T0002" and failed[trap["start"]:trap["end"]] == "x/0", trap
            # Move both the signature use and the anonymous target. The
            # caller of tick stays linked and the failed step did not commit.
            patch(4, hidden.replace("n+1", "n+1+5"), emitted=3)
            assert ask("step @4")["value"] == 9 and ask("call read")["value"] == 47
            # Remove the entire switch, then bring it back.
            patch(5, original.replace("pick()(n)", "fn(i32 v)->i32{return v*3;}(n)"), emitted=3)
            assert ask("call read")["value"] == 123
            patch(6, original)
            assert ask("call read")["value"] == 42
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def thin_gate(exe, folder, tools):
    """Inject invalid guest selectors into private copies of the emitted image."""
    source = folder / "gate.c100"
    # 1,024 distinct positional contracts need 523,776 comparisons.
    # One more signature must stop before invoking a backend. A known
    # failing backend distinguishes this rejection from reaching llc.
    shapes = [f"type Sig{i}=fn(i32 x)->i32 #requires(x!={i});"
              f"i32 test{i}(Sig{i} f){{return f(0);}}\n" for i in range(1025)]
    text = "module caps;\n"+"".join(shapes)
    args = native(exe, source, tools)
    args[3] = "/bin/false"
    source.write_text(text.removesuffix(shapes[-1]))
    assert batch(args, "", 1)[0]["error"] == "worker failed"
    source.write_text(text)
    denied, = batch(args, "", 1)
    diag = denied["diagnostics"][0]
    assert diag["code"] == "E0700" and text[diag["start"]:diag["end"]] == "Sig1024", denied

    source.write_text("""module gate;
type Op=fn(i32)->i32 #pure;
#pure i32 inc(i32 x){return x+1;}
#pure i32 other(bool x){if(x){return 42;}return 0;}
i32 change(i32 x){auto a=[x];auto v=view_mut(a,0,1);return v[0]+1;}
i32 main(){Op f=inc;auto g=other;auto h=change;return f(41);}
""")
    log = folder / "gate.trace"
    args = [shutil.which("strace"), "-qq", "-f", "-s", "262144", "-e", "trace=pwrite64",
            "-o", log, *native(exe, source, tools)]
    assert batch(args, "call main\nquit\n")[1]["value"] == 42
    line, = [row for row in log.read_text().splitlines() if "define internal void @indirect(" in row]
    module, _ = json.JSONDecoder().raw_decode(line.split(", ", 1)[1])
    head, body = module.split("define void @fn4(")
    right, wrong_type, wrong_effect, literal = re.findall(r"store i64 (\d+), ptr %x", body)
    assert literal == "41"
    request = (4).to_bytes(4, "little") + bytes(768)
    for replacement in (right, "0", wrong_type, wrong_effect):
        local = body.replace(f"store i64 {right},", f"store i64 {replacement},", 1)
        _, image = compile_module(folder, "gate"+replacement,
                                  (head+"define void @fn4("+local).encode(), 2, tools)
        run = subprocess.run([image], input=request, capture_output=True, timeout=10, env=ENV)
        if replacement == right:
            assert run.returncode == 0 and len(run.stdout) == 16 and run.stdout[12:] == b"*\0\0\0"
        else:
            assert run.returncode == 2 and not run.stdout and not run.stderr, run


def borrowed_values(exe, source, tools):
    """The hosted engine, VM and static live image must agree exactly."""
    from test_borrowed import BAD, CONTEXTUAL, CONTRACT, FORWARD, HIGHER, HIGHER_GUARD
    from test_seed_borrowed import REJECT, SIDE_EFFECTS, STORED
    from test_seed_native import ZERO, fixtures

    def compare(text, expected=42):
        source.write_text(text)
        lines = "call main\nquit\n"
        reference = batch([ZERO, "live", source], lines)[1]
        direct = batch([exe, "--live", source], lines)[1]
        opened, actual = batch(native(exe, source, tools), lines)
        assert opened["native"] and actual == direct, (actual, direct)
        for key in ("ok", "value", "trap", "start", "end"):
            assert actual.get(key) == reference.get(key), (actual, reference)
        if isinstance(expected, int):
            assert actual["value"] == expected, actual
        else:
            code, span = expected
            assert actual["trap"] == code and text[actual["start"]:actual["end"]] == span, actual

    names = {"borrowed", "captures", "adapters", "borrow_guard",
             "depth_limit", "depth_invoke", "depth_source", "depth_site"}
    for name, text, expected in fixtures():
        if name in names:
            compare(text, expected)
            names.remove(name)
    assert not names
    for text in (FORWARD, CONTRACT, CONTEXTUAL, STORED, SIDE_EFFECTS, HIGHER):
        compare(text)
    compare(HIGHER_GUARD, ("T0004", "#requires(v>0)"))
    # Recursive activations of the very same literal own different
    # frames. Each outer borrow survives the inner call and its unwind.
    compare("""module frames;
type Read=fn_ref()->i32;
i32 pair(Read first,Read second){return first()*100+second();}
i32 relay(Read prior,i32 n){
    i32 local=n;
    auto get=fn[&local]()->i32{return local;};
    if(n>0){#check(relay(borrow_fn(get),n-1)==100*n+n-1);}
    return pair(prior,borrow_fn(get));
}
i32 main(){
    i32 k=42;
    auto parent=fn[&k]()->i32{
        auto initial=fn[k]()->i32{return k;};
        return relay(borrow_fn(initial),16);
    };
    return parent()-4174;
}
""")

    # No extra guest cells for forwarding and no adapter instruction
    # ticks. A pending descriptor must still fit the checked value stack.
    source.write_text("""module bounds;
type Read=fn_ref()->i32;
i32 repeat(Read f){while(true){i32 x=f();}return 0;}
i32 wide(Read f,i32 n){auto a=[""" + ",".join(["1"]*256) + """];
    auto b=a;if(n>0){return wide(f,n-1);}return f();
}
i32 read(i32 n){
    auto plain=fn()->i32{return 42;};
    if(n<0){return repeat(borrow_fn(plain));}
    return wide(borrow_fn(plain),n);
}
""")
    lines = "call read 511\ncall read -1\ncall read 1\nquit\n"
    replies = batch(native(exe, source, tools), lines)[1:]
    assert replies == batch([exe, "--live", source], lines)[1:]
    assert [r.get("value", r.get("trap")) for r in replies] == ["T0010", "T0010", 42]

    for code, text in [*BAD, *REJECT]:
        source.write_text(text)
        expected = batch([ZERO, "live", source], "", 1)[0]["diagnostics"][0]
        assert expected["code"] == code
        vm = batch([exe, "--live", source], "", 1)[0]["diagnostics"][0]
        denied, = batch(native(exe, source, tools), "", 1)
        assert denied["revision"] == 0
        assert denied["diagnostics"][0] == vm, denied
        for key in ("code", "start", "end"):
            assert vm[key] == expected[key], (text, vm, expected)


def borrowed_reload(exe, source, tools):
    original = """module owner;
type Step=fn_ref(i32)->i32 #pure;
#pure i32 use(Step f,i32 x){return f(x);}
#pure i32 relay(Step f,i32 x){return use(f,x);}
#pure i32 inc(i32 n){return n+1;}
i32 tick(i32 n){auto f=inc;return relay(borrow_fn(f),n);}
i32 read(){return tick(41);}
"""
    captured = original.replace("auto f=inc;", "i32 bias=2;auto f=fn[&bias](i32 x)->i32{return x+bias;};")
    source.write_text(original)
    with subprocess.Popen(native(exe, source, tools), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        def patch(rev, text, emitted=2):
            source.write_text(text)
            row = ask(f"reload {rev}")
            assert row["ok"] and row["revision"] == rev+1, row
            assert row["native_emitted"] == emitted and row["native_reused"] == 5-emitted, row

        try:
            assert json.loads(proc.stdout.readline())["native_emitted"] == 5
            assert ask("handle tick")["handle"] == "@4"
            assert ask("call use 1 2")["error"] == "invalid scalar arguments"
            assert ask("step @4")["value"] == 1
            patch(1, captured)
            assert ask("step @4")["value"] == 3
            source.write_text(captured.replace("return relay", "bias=8;return relay"))
            rejected = ask("reload 2")
            assert rejected["revision"] == 2 and rejected["diagnostics"][0]["code"] == "E0500"
            assert ask("call read")["value"] == 43
            failed = captured.replace("x+bias", "x/0")
            patch(2, failed)
            trap = ask("step @4")
            assert trap["trap"] == "T0002" and failed[trap["start"]:trap["end"]] == "x/0", trap
            patch(3, original.replace("n+1", "n+3"), 3)
            assert ask("step @4")["value"] == 6 and ask("call read")["value"] == 44
            # Remove all creation sites, then add a private closure back.
            direct = original.replace("auto f=inc;return relay(borrow_fn(f),n);", "return inc(n);")
            patch(4, direct, 3)
            assert ask("step @4")["value"] == 7
            patch(5, captured)
            assert ask("step @4")["value"] == 9 and not ask("call @6")["ok"]
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def borrowed_gate(exe, folder, tools):
    """Private test images must reject a dead, nonancestor or unknown borrower."""
    source = folder / "borrowed.c100"
    source.write_text("""module gate;
type Read=fn_ref()->i32;
i32 invoke(Read f){return f();}
i32 main(){
    i32 value=42;
    auto read=fn[&value]()->i32{return value;};
    return invoke(borrow_fn(read));
}
""")
    log = folder / "borrowed.trace"
    args = [shutil.which("strace"), "-qq", "-f", "-s", "262144", "-e", "trace=pwrite64",
            "-o", log, *native(exe, source, tools)]
    assert batch(args, "call main\nquit\n")[1]["value"] == 42
    row, = [line for line in log.read_text().splitlines() if "define internal void @borrowed(" in line]
    module, _ = json.JSONDecoder().raw_decode(row.split(", ", 1)[1])
    assert module.count("call void @unlend(i32 %depth)") == 1
    request = (2).to_bytes(4, "little") + bytes(768)
    for name, before, after in (
        ("live", "", ""),
        ("released", "store i64 %active, ptr %entry", "store i64 0, ptr %entry"),
        ("nonancestor", "%depth = and i32 %low, 511", "%depth = or i32 511, 0"),
        ("nosite", "%at = shl i64 %where, 41", "%at = shl i64 0, 41"),
        ("notarget", "store i64 %target, ptr %p", "store i64 0, ptr %p"),
    ):
        if before:
            assert module.count(before) == 1, name
        local = module.replace(before, after)
        _, image = compile_module(folder, "borrow-"+name, local.encode(), 2, tools)
        run = subprocess.run([image], input=request, capture_output=True, timeout=10, env=ENV)
        if name == "live":
            assert run.returncode == 0 and len(run.stdout) == 16 and run.stdout[12:] == b"*\0\0\0"
        else:
            assert run.returncode == 2 and not run.stdout and not run.stderr, run


def tagged_callbacks(exe, source, tools):
    from test_seed_native import ZERO
    from test_seed_record_native import (TAG_CALLBACKS, TAG_CALLBACK_ERRORS, TAG_INLINE,
                                         TAG_INLINE_TRAP, TAG_NESTED, TAG_NESTED_TRAP)

    hosted = [ZERO, "live", source]
    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)

    def compare(text):
        source.write_text(text)
        lines = "call main\nquit\n"
        expected = batch(hosted, lines)[1]
        assert batch(vm, lines)[1] == batch(compiled, lines)[1] == expected
        return expected

    assert compare(TAG_INLINE)["value"] == 42
    trap = compare(TAG_INLINE_TRAP)
    assert trap["trap"] == "T0004" and TAG_INLINE_TRAP[trap["start"]:trap["end"]] == "#requires(n>0)"
    assert compare(TAG_NESTED)["value"] == 42
    assert compare(TAG_NESTED_TRAP)["trap"] == "T0004"
    checks = TAG_CALLBACKS
    assert compare(checks)["value"] == 42
    checks = checks.replace("own Option<Op>* saved=alloc(select(true));", "Option<Op> saved=select(true);")
    checks = checks.replace("*saved", "saved").replace("free(saved);", "")
    assert compare(checks)["value"] == 42
    failed = checks.replace("apply(t,41)", "apply(t,0)")
    trap = compare(failed)
    assert trap["trap"] == "T0004" and failed[trap["start"]:trap["end"]] == "#requires(n>0)"

    # Resolve a callback receiving and returning structurally equal tags
    # and propagate a nested error through both live implementations.
    assert compare("""module transfers;
type A=fn(i32)->i32;
type B=fn(i32)->i32;
type Left=Result<Option<A>,Option<A>>;
type Right=Result<Option<B>,Option<B>>;
type Relay=fn(Right)->Right;
Left echo(Left x){return x;}
i32 inc(i32 n){return n+1;}
Result<i32,Option<B>> pass(Left x){auto f=x?;return Ok(0);}
i32 main(){
    Relay send=echo;
    Left input=Err(Some(inc));
    match(pass(send(input))){
        Ok(n)=>{return -1;}
        Err(x)=>{match(x){Some(g)=>{return g(41);}None=>{return -2;}}}
    }
}
""")["value"] == 42

    # Switch from the shorter to the longer alternative through a view.
    # Neighboring fields and the other array element retain their values.
    assert compare("""module tables;
type Op=fn(i32)->i32;
struct Table {u8 before; Result<i32[3],Option<Op>> slot; i64 after;};
i32 inc(i32 x){return x+1;}
i32 no(i32 x){return x-3;}
i32 read(Table row,i32 n){
    #check(row.before==7 && row.after==11);
    match(row.slot){
        Ok(a)=>{return a[1];}
        Err(cb)=>{match(cb){Some(f)=>{return f(n);}None=>{return 0;}}}
    }
}
i32 main(){
    Table row=Table{before:7,slot:Err(Some(inc)),after:11};
    auto table=[row,row];
    auto v=view_mut(table,0,2);
    v[0].slot=Err(Some(no));
    #check(read(v[0],45)==42);
    v[0].slot=Ok([21,42,23]);
    #check(read(v[0],0)==42);
    v[0].slot=Err(None);
    #check(read(v[0],0)==0);
    return read(v[1],41);
}
""")["value"] == 42
    assert compare("module saved;type Op=fn(i32)->i32;i32 inc(i32 n){return n+1;}"
                   "i32 main(){Option<Op> f=Some(inc);auto save=fn[f]()->i32{"
                   "match(f){Some(call)=>{return call(41);}None=>{return 0;}}};"
                   "f=None;return save();}")["value"] == 42
    assert compare("module borrowed;type Op=fn(i32)->i32;type Action=fn_ref(i32)->i32;"
                   "i32 invoke(Action f,i32 x){return f(x);}i32 inc(i32 n){return n+1;}"
                   "i32 main(){Option<Op> choice=Some(inc);match(choice){"
                   "Some(f)=>{return invoke(borrow_fn(f),41);}None=>{return 0;}}}")["value"] == 42

    # A VM task may retain an inline constructor across suspension.
    # The native profile still rejects its type at the async marker.
    saved = """module saved;
type Op=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
async i32 answer(){
    Option<Op> chosen=Some(inc);
    await yield_now();
    match(chosen){Some(f)=>{return f(41);}None=>{return 0;}}
}
"""
    task = """module stored;
type Job=Option<async fn()->i32>;
async i32 step(){return 42;}
async i32 answer(){
    Job j=Some(step);
    await yield_now();
    match(j){Some(f)=>{return await f();}None=>{return 0;}}
}
"""
    task_row = task.replace("Job j=Some(step);", "Job[2] jobs=[None,Some(step)];").replace(
        "match(j)", "match(jobs[1])")
    for text in (saved, task, task_row):
        source.write_text(text)
        for args in (hosted, vm):
            rows = batch(args, "start answer\npoll\nreload 1\ndrain\nquit\n")
            assert rows[2]["pending"] and rows[3]["error"] == "busy"
            assert rows[3]["generation"] == rows[4]["generation"] == 1
            assert not rows[4]["pending"] and rows[4]["value"] == 42
        diag = batch(compiled, "", 1)[0]["diagnostics"][0]
        assert diag["code"] == "E0700"
        if text in (task, task_row):
            marker = text.index("async")
            assert (diag["start"], diag["end"]) == (marker, marker+5)

    wide = ("module test;type F=fn(i32)->i32;struct Box {Result<i32[256],F> data;};"
            "i32 walk(Box b,i32 n){if(n>0){return walk(b,n-1);}match(b.data){"
            "Ok(a)=>{return a[0];}Err(f)=>{return f(41);}}}i32 inc(i32 n){return n+1;}"
            "i32 use(i32 n){return walk(Box{data:Err(inc)},n);}")
    source.write_text(wide)
    calls = "call use 1\ncall use 511\ncall use 0\nquit\n"
    rows = batch(vm, calls)[1:]
    assert batch(compiled, calls)[1:] == rows and rows[0]["value"] == rows[2]["value"] == 42
    assert rows[1]["trap"] == "T0010" and wide[rows[1]["start"]:rows[1]["end"]] == "walk(b,n-1)"

    impure = ("type F=fn(i32)->i32 #pure;i32 write(i32 v){auto a=[v];auto s=view_mut(a,0,1);"
              "s[0]=0;return s[0];}Option<F> pick(){return Some(write);}")
    nominal = ("struct A{i32 field;};struct B{i32 field;};"
               "i32 use(A a){return a.field;}Result<i32,fn(B)->i32> wrong(){return Err(use);}")
    for code, body in [*TAG_CALLBACK_ERRORS, ("E0600", impure), ("E0400", nominal)]:
        text = "module callbacks;" + body + "i32 main(){return 0;}"
        source.write_text(text)
        expected = batch(hosted, "", 1)[0]["diagnostics"][0]
        assert expected["code"] == code
        for args in (vm, compiled):
            diag = batch(args, "", 1)[0]["diagnostics"][0]
            if args is compiled and "async " in body:
                # Native live rejects an async type at its marker and
                # an async declaration at the name, before type checking.
                token = "async" if "async fn" in body else "g"
                at = text.index("async") if token == "async" else text.index("g(")
                assert diag == {"code": "E0700", "start": at, "end": at+len(token)}, diag
            else:
                assert all(diag[k] == expected[k] for k in ("code", "start", "end")), diag
        if "Option<async fn" in body:
            # Both the inline spelling and its named equivalent must
            # reject a synchronous function at the use site.
            source.write_text(text.replace("Option<async fn()->i32>",
                                           "type Task=async fn()->i32;Option<Task>"))
            ref = batch(hosted, "", 1)[0]["diagnostics"][0]
            diag = batch(vm, "", 1)[0]["diagnostics"][0]
            assert ref["code"] == code and all(diag[k] == ref[k] for k in ("code", "start", "end")), diag


def inline_tag_reload(exe, source, tools):
    """A synthetic signature's token is private to one checked snapshot."""
    from test_seed_native import ZERO

    base = """module choices;
struct Left { i32 n; };
struct Right { i32 n; };
struct Table { Option<fn(Left)->i32 #pure> op; };
i32 pad(){return 0;}
#pure i32 inc(i32 n) #requires(n>0){return n+1;}
#pure i32 triple(i32 n) #requires(n>0){return n*3;}
#pure i32 other(i32 n) #requires(n>1){return n+2;}
Option<fn(i32 arg)->i32 #requires(arg>0)> pick(){return Some(inc);}
i32 tick(i32 n){
    Option<fn(i32 v)->i32 #requires(v>0)> cb=pick();
    match(cb){Some(f)=>{return f(n);}None=>{return -1;}}
}
i32 main(){return tick(41);}
"""
    moved = base.replace("return 0;", "Option<fn(u64)->u64> hidden=None;return 0;")
    changed = moved.replace("Some(inc)", "Some(triple)")
    # The same cell count cannot justify a nominal type change. The
    # third candidate changes all contracts consistently, so it checks
    # cold but cannot replace a published signature.
    incompatible = (base.replace("fn(Left)", "fn(Right)"),
                    base.replace(" #pure>", ">"),
                    base.replace("arg>0", "arg>1").replace("v>0", "v>1")
                        .replace("Some(inc)", "Some(other)"))
    bad = changed.replace("Some(triple)", "Some(other)")
    hosted = [ZERO, "live", source]
    compiled = native(exe, source, tools)
    source.write_text(bad)
    error = batch(hosted, "", 1)[0]["diagnostics"][0]
    assert error["code"] == "E0400" and bad[error["start"]:error["end"]] == "other"
    for args in (hosted, [exe, "--live", source], compiled):
        source.write_text(base)
        with loan_session(args) as ask:
            handle = ask("handle tick")["handle"]
            assert handle == "@6" and ask("call @6 41")["value"] == 42
            reply = ask("call pick")
            assert not reply["ok"] and "value" not in reply and "handle" not in reply
            for text in incompatible:
                source.write_text(text)
                row = ask("reload 1")
                assert row["revision"] == 1 and row["error"].startswith("incompatible interface"), row
                assert ask("call @6 41")["value"] == 42
            # A scalar-only edit can retain the group. Adding a local
            # signature in an earlier body moves both the synthetic IDs
            # and the callback targets. Both dispatch sites must move too.
            edits = ((base.replace("return 0;", "return 1;"), 42, 1),
                     (moved, 42, 3), (changed, 123, 2), (base, 42, 3))
            for rev, (text, result, emitted) in enumerate(edits, 1):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["revision"] == rev+1, row
                if args == compiled:
                    assert row["native_emitted"] == emitted and row["native_reused"] == 7-emitted, row
                assert ask("call @6 41")["value"] == result
                trap = ask("call @6 0")
                guard = "#requires(n>0)"
                start = text.index(guard, text.index("triple(" if text == changed else "inc("))
                assert trap["trap"] == "T0004"
                assert (trap["start"], trap["end"]) == (start, start+len(guard)), trap
                if text == changed:
                    source.write_text(bad)
                    row = ask(f"reload {rev+1}")
                    assert not row["ok"] and row["revision"] == rev+1, row
                    diag = row["diagnostics"][0]
                    assert all(diag[k] == error[k] for k in ("code", "start", "end")), diag
                    assert ask("call @6 41")["value"] == result and ask("call @6 0") == trap


def callback_rows_reload(exe, source, tools, *, nested):
    """Check a change in one nested contract, then in the full interface."""
    from test_seed_native import ZERO

    original = """module updates;
type A=fn(i32 n)->i32 #requires(n>0);
type B=fn(i32 x)->i32 #requires(x>0);
type Table=A[2];
type Pair=B[2];
type Edit=fn(mut Table*)->i32;
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
i32 edit(mut Pair* p){(*p)[1]=inc;return (*p)[1](41);}
i32 main(){Edit f=edit;Table data=[dec,dec];return f(&mut data);}
"""
    if nested:
        original = original.replace("type Table=A[2];", "type Row=A[2];type Table=Row[2];")
        original = original.replace("type Pair=B[2];", "type Other=B[2];type Pair=Other[2];")
        original = original.replace("(*p)[1]", "(*p)[1][0]").replace("[dec,dec]", "[[dec,dec],[dec,dec]]")
    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(original)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            changed = original.replace("n+1", "n+2")
            source.write_text(changed)
            assert ask("reload 1")["revision"] == 2
            prior = ask("call main")
            assert prior["value"] == 43
            source.write_text(changed.replace("x>0", "x>1"))
            row = ask("reload 2")
            assert not row["ok"] and row["revision"] == 2 and row["diagnostics"][0]["code"] == "E0400", row
            assert ask("call main") == prior
            source.write_text(changed.replace(">0", ">1"))
            row = ask("reload 2")
            assert not row["ok"] and row["revision"] == 2 and row["error"].startswith("incompatible interface"), row
            assert ask("call main") == prior
            source.write_text(changed.replace("n+2", "n+3"))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 44


def tagged_reload(exe, source, tools):
    from test_seed_native import ZERO

    original = """module hot;
type Op=fn(i32)->i32 #pure;
struct Table { i32 first; Option<Op> slot; bool last; };
#pure i32 inc(i32 x){return x+1;}
#pure i32 triple(i32 x){return x*3;}
#pure i32 wrong(bool v){if(v){return 1;}return 0;}
#pure Result<Op,Op> choose(bool good){
    if(good){return Ok(inc);}
    return Err(triple);
}
#pure Result<i32[3],Op> wrapped(i32 n){
    auto callback=choose(n>=0)?;
    return Ok([17,callback(n),19]);
}
i32 tick(i32 n){
    match(wrapped(n)){
        Ok(a)=>{return a[1];}
        Err(g)=>{return g(14);}
    }
}
i32 main(){return tick(41);}
"""
    hosted = [ZERO, "live", source]
    compiled = native(exe, source, tools)
    for args in (hosted, [exe, "--live", source], compiled):
        source.write_text(original)
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, env=ENV) as proc:
            def ask(line):
                print(line, file=proc.stdin, flush=True)
                return json.loads(proc.stdout.readline())

            def edit(rev, text, emitted):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["revision"] == rev+1, row
                if args == compiled:
                    assert row["native_emitted"] == emitted and row["native_reused"] == 7-emitted, row

            try:
                assert json.loads(proc.stdout.readline())["revision"] == 1
                assert ask("step @6")["value"] == 1
                assert ask("call tick -1")["value"] == 42
                source.write_text(original.replace("Ok(inc)", "Ok(wrong)"))
                rejected = ask("reload 1")
                assert rejected["revision"] == 1 and rejected["diagnostics"][0]["code"] == "E0400"
                source.write_text(original.replace("Option<Op>", "Option<i32>"))
                changed = ask("reload 1")
                assert changed["revision"] == 1 and changed["error"].startswith("incompatible interface")
                assert ask("call main")["value"] == 42
                # Republish the selector and both dispatch sites. Exercise
                # both branches and the widening error path through '?'.
                edit(1, original.replace("Ok(inc)", "Ok(triple)"), 3)
                assert ask("call main")["value"] == 123 and ask("step @6")["value"] == 3
                edit(2, original.replace("Err(triple)", "Err(inc)"), 3)
                assert ask("call tick -1")["value"] == 15
                failed = original.replace("x+1", "x/0")
                edit(3, failed, 4)
                trap = ask("step @6")
                assert trap["trap"] == "T0002" and failed[trap["start"]:trap["end"]] == "x/0", trap
                edit(4, original.replace("x+1", "x+2+3"), 4)
                assert ask("step @6")["value"] == 8
                if args != hosted:
                    # Standalone helpers have no public handles and may
                    # appear or disappear without changing the interface.
                    hidden = original.replace("Ok(inc)", "Ok(fn(i32 x)->i32{return x/0;})")
                    edit(5, hidden, 4)
                    assert not ask("call @8")["ok"]
                    trap = ask("step @6")
                    assert trap["trap"] == "T0002" and hidden[trap["start"]:trap["end"]] == "x/0"
                    edit(6, original, 3)
                    assert ask("step @6")["value"] == 9
                # Grouping a constructor name preserves payload checks
                # and dispatch. A rejected edit cannot replace the new code.
                rev = 5 if args == hosted else 7
                grouped = original.replace("Ok(inc)", "((Ok))(triple)").replace("Err(triple)", "(Err)(inc)")
                edit(rev, grouped, 3)
                assert ask("call main")["value"] == 123 and ask("call tick -1")["value"] == 15
                source.write_text(grouped.replace("((Ok))(triple)", "((Ok))(wrong)"))
                rejected = ask(f"reload {rev+1}")
                assert rejected["revision"] == rev+1 and rejected["diagnostics"][0]["code"] == "E0400"
                assert ask("call main")["value"] == 123
                print("quit", file=proc.stdin, flush=True)
                assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()


STACK_LOANS = """module app;
type Row=i32[3];
struct Cell {i32 first; Row values; i32 last;};
void set(mut i32* p, i32 x){*p=x+1;}
void bump(mut Cell* p){
    p.last=p.first+1;
    i32 x=p.first; set(&mut p.values[1],x);
}
i32 read(Row* p){return (*p)[1];}
i32 tick(i32 n){
    Cell c=Cell{first:n,values:[0,n,2],last:-1};
    arena r{
        mut Cell* p=alloc(r,c);
        bump(p);
        #check(p.last==n+1);
        #check(c.last==-1 && c.values[1]==n);
        return read(&p.values);
    }
}
i32 main(){return tick(41);}
"""


def stack_loans(exe, source, tools):
    from test_seed_native import ZERO
    from test_seed_ownership import ARENAS, LOANS
    from test_seed_loan_captures import LOCAL
    from test_seed_projected_loans import ORDER, SLICE_ORDER

    hosted = [ZERO, "live", source]
    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)
    # Same projected loans and effectful index order as the regular
    # owner fixture, changing only the storage to a scoped slot.
    order = ORDER.replace("auto p=alloc(table);", "arena region{auto p=alloc(region,table);")
    order = order.replace("free(p);", "").replace("return answer;", "return answer;}")
    for body in (ARENAS, LOANS, SLICE_ORDER, LOCAL, order, STACK_LOANS):
        source.write_text(body)
        assert command([exe, "--eval", "main"], body.encode()) == b"42\n"
        for args in (hosted, vm, compiled):
            assert batch(args, "call main\nquit\n")[1]["value"] == 42, body

    # Heap loans use the same descriptor and projection checks.
    owned = STACK_LOANS.replace("mut Cell* p=alloc(r,c);", "own Cell* p=alloc(c);")
    owned = owned.replace("bump(p);", "bump(&mut *p);")
    owned = owned.replace("return read(&p.values);", "i32 y=read(&p.values);free(p);return y;")
    source.write_text(owned)
    assert command([exe, "--eval", "main"], owned.encode()) == b"42\n"
    for args in (hosted, vm, compiled):
        assert batch(args, "call main\nquit\n")[1]["value"] == 42

    # More than a heap's worth of loop iterations use one array slot.
    # Three lexical sites per recursion instead reserve three payloads.
    wide = ("module levels;type Row=i32[256];"
            "i32 walk(Row* base,i32 n){arena a{auto x0=alloc(a,*base);auto x1=alloc(a,*base);"
            "auto x2=alloc(a,*base);if(n>0){return walk(base,n-1);}return (*x2)[0];}}"
            "i32 run(i32 n){Row base=[" + ",".join(["42"]*256) + "];"
            "if(n>=0){return walk(&base,n);}"
            "while(n<0){arena r{auto p=alloc(r,base);(*p)[0]=n;#check((*p)[0]==n);}n=n+1;}"
            "return base[0];}")
    source.write_text(wide)
    # Each walk frame needs 776 cells, including the parameter copies.
    # The next activation fits, but its first 256-cell dereference cannot.
    lines = "call run -260\ncall run 335\ncall run 336\ncall run 1\nquit\n"
    rows = batch(vm, lines)[1:]
    assert batch(compiled, lines)[1:] == rows
    assert rows[0]["value"] == rows[1]["value"] == rows[3]["value"] == 42
    assert rows[2]["trap"] == "T0010" and wide[rows[2]["start"]:rows[2]["end"]] == "*base", rows
    assert command([exe, "--eval", "run", "336"], wide.encode(), 101) == (
        f'T0010 at [{rows[2]["start"]},{rows[2]["end"]})\n'.encode())

    # Tasks may call a scoped helper or allocate after a suspension.
    # No loan or active region may survive suspension.
    source.write_text("""module apply;
i32 tick(i32 x){
    arena r{auto p=alloc(r,[x,x+1]);return (*p)[1];}
}
async i32 answer(){
    i32 n=tick(40);
    await yield_now();
    arena r{auto p=alloc(r,n+1);return *p;}
}
""")
    for args in (hosted, vm):
        rows = batch(args, "start answer\npoll\nstep tick\nreload 1\ndrain\nquit\n")
        assert rows[2]["pending"] and rows[3]["value"] == 1
        assert rows[4]["error"] == "busy" and rows[5]["value"] == 42
    assert batch(compiled, "", 1)[0]["diagnostics"][0]["code"] == "E0700"
    for code, text in (
        ("E0500", STACK_LOANS.replace("p.values[1],x", "p.values[1],p.first")),
        ("E0400", STACK_LOANS.replace("set(mut", "set(")),
        ("E0500", "module bad;i32* leak(){arena r{auto x=alloc(r,1);return &*x;}}"),
        ("E0500", "module bad;void test(){arena a{arena b{auto p=alloc(a,1);}}}"),
        ("E0500", "module bad;struct Bad {i32* p;};"),
        ("E0500", "module bad;i32 test(){arena r{auto p=alloc(r,42);auto f=&*p;*p=0;return *f;}}"),
        ("E0500", "module bad;async i32 test(){arena r{auto p=alloc(r,42);await yield_now();return *p;}}"),
        ("E0500", "module bad;async i32 test(){i32 x=42;auto p=&x;await yield_now();return *p;}"),
        ("E0600", "module bad;#noalloc void test(){arena r{auto p=alloc(r,1);}}"),
    ):
        source.write_text(text)
        expected = batch(hosted, "", 1)[0]["diagnostics"][0]
        assert expected["code"] == code
        for args in (vm, compiled):
            diag = batch(args, "", 1)[0]["diagnostics"][0]
            if args == compiled and "async " in text:
                assert diag["code"] == "E0700"
            else:
                assert all(diag[k] == expected[k] for k in ("code", "start", "end")), diag


@contextmanager
def loan_session(args):
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        def ask(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            yield ask
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def generic_callback_reload(exe, source, tools):
    from test_seed_native import ZERO

    original = """module choose;
fn(T)->T #pure pass<T>(fn(T)->T #pure f){return f;}
i32 step(i32 n){return n+1;}
i32 next(i32 n){return n+2;}
i32 noisy(i32 n){auto p=alloc(n);free(p);return n;}
i32 tick(i32 n){return pass::<i32>(step)(n);}
i32 main(){return tick(41);}
"""
    def check(args, original):
        source.write_text(original)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for target, code in (("noisy", "E0600"), ("fn[n](i32 x)->i32{return n+x;}", "E0400")):
                source.write_text(original.replace("(step)", f"({target})"))
                denied = ask("reload 1")
                assert not denied["ok"] and denied["revision"] == 1, denied
                assert denied["diagnostics"][0]["code"] == code, denied
                assert ask("call main")["value"] == 42
            source.write_text(original.replace("(step)", "(next)"))
            changed = ask("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            assert ask("call main")["value"] == 43

    # The same effect gate and rollback must hold through a lambda
    # with inline parameter and result signatures in a specialization.
    nested = original.replace("return f;", """
        auto select=fn(fn(T)->T #pure op)->fn(T)->T #pure{return op;};
        return select(f);
    """)
    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        check(args, original)
        check(args, nested)


def unused_async_reload(exe, source, tools):
    """An uninstantiated declaration has no code, handle or task state."""
    from test_seed_generics import UNUSED_ASYNC
    base = UNUSED_ASYNC
    source.write_text(base)
    changed = base.replace("unresolved(x)", "unresolved(x+1)")
    bad = changed.replace("return await child;", "return await child+;")
    used = changed.replace("42", "dormant::<i32>(42)")
    concrete = changed.replace("i32 main", "async i32 run(){return 44;} i32 main")
    compiled = native(exe, source, tools)
    with loan_session(compiled) as ask:
        row = ask("status")
        assert row["native"] and row["semantic_checked"] == row["native_emitted"] == 1, row
        assert ask("handle main")["handle"] == "@1"
        for hidden in ("handle dormant", "call dormant", "call @2"):
            assert ask(hidden)["error"] == "unknown function"
        source.write_text(changed)
        row = ask("reload 1")
        assert row["ok"] and row["revision"] == 2, row
        assert row["native_reused"] == 1 and row["native_emitted"] == 0, row
        for text, code in ((bad, "E0100"), (used, "E0700"), (concrete, "E0700")):
            source.write_text(text)
            cold, = batch(compiled, "", 1)
            row = ask("reload 2")
            assert not row["ok"] and row["revision"] == 2 and row["diagnostics"] == cold["diagnostics"], row
            assert row["diagnostics"][0]["code"] == code, row
            assert ask("call @1")["value"] == 42
        source.write_text(changed.replace("dormant<T>", "dormant<T,U>"))
        assert ask("reload 2")["error"] == "incompatible interface"
        assert ask("call @1")["value"] == 42
        source.write_text(changed.replace("42", "43"))
        assert ask("reload 2")["revision"] == 3
        assert ask("call @1")["value"] == 43

    edit = source.with_suffix(".candidate")
    source.write_text(base)
    edit.write_text(base.replace("42", "43"))
    report, = batch([exe, "--bench-native", source, edit, tools["C100_LLC"], tools["C100_LD"]],
                    "call 1 0\ncall main\n")
    assert report["engine"] == "standalone-native" and report["results"] == [42,43], report
    assert report["totals"]["semantic_checked"] == report["totals"]["native_emitted"] == 1, report

    # Only a concrete root gets a callable slot. The locked dependency
    # is still part of the snapshot, even for a template-only edit.
    with tempfile.TemporaryDirectory(dir=source.parent) as td:
        root = Path(td)
        pins = root / "locks"
        pins.mkdir()
        source_text = "module client;import pending;i32 main(){return pending.value();}"
        (root / "main.c100").write_text(source_text)
        dep = root / "pending.c100"
        dep.write_text(base.replace("i32 main()", "pub i32 value()"))
        grants = [exe, root, source.parent, pins, tools["C100_LLC"], tools["C100_LD"]]
        shell = ["/bin/sh", "-c"]
        args = [*shell, 'exec "$1" --live-project-native-locked "$5" "$6" 3< "$2" 4< "$3" 5< "$4"',
                "session", *grants]

        def issue():
            lock = command([*shell, 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                            "pin", *grants])
            (pins / "main.c100.lock").write_bytes(lock)

        issue()
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            assert ask("handle dormant")["error"] == "unknown function"
            dep.write_text(changed.replace("i32 main()", "pub i32 value()"))
            row = ask("reload 1")
            assert row["revision"] == 1 and row["diagnostics"][0]["code"] == "E0304", row
            assert ask("call main")["value"] == 42
            issue()
            row = ask("reload 1")
            assert row["ok"] and row["revision"] == 2 and row["native_reused"] == 2, row
            dep.write_text("module pending;pub async T dormant<T>(T x){return x;}"
                           "async i32 run(){return await dormant::<i32>(42);}"
                           "pub i32 value(){return 43;}")
            issue()
            row = ask("reload 2")
            assert row["revision"] == 2 and row["diagnostics"][0]["code"] == "E0700", row
            assert ask("call main")["value"] == 42


def generic_reload(exe, source, tools):
    """Reorder, remove and restore private slots under unchanged public callers."""
    from test_seed_native import ZERO
    unused_async_reload(exe, source, tools)
    generic_callback_reload(exe, source, tools)

    base = """module tuples;
struct Cell { i64 low; i32 value; bool valid; };
T keep<T>(T x){return x;}
T bump<T>(T n) #requires(n>=0){return n+1;}
i32 lead(){return cast<i32>(bump::<u8>(255));}
i32 tick(i32 n){
    Cell p=keep::<Cell>(Cell{low:-1,value:n,valid:true});
    #check(p.valid && p.low==-1);
    return bump::<i32>(p.value);
}
i32 relay(i32 n){return tick(n);}
i32 main(){return relay(41);}
"""
    old = "cast<i32>(bump::<u8>(255))"
    # Change discovery order without changing the signature of any
    # declaration or the body of tick. Its earlier Cell and i32 calls
    # must not resolve to the new u8 and Cell instances.
    reordered = base.replace(old, "bump::<i32>(cast<i32>(bump::<u8>(40)))")
    fewer = base.replace(old, "bump::<i32>(255)")
    nested = "/* π */"+fewer.replace("return n+1;", "auto f=fn[n]()->T{return n+2;};return f();")
    plain = base.replace(old, "42").replace(
        "keep::<Cell>(Cell{low:-1,value:n,valid:true})", "Cell{low:-1,value:n,valid:true}").replace(
        "bump::<i32>(p.value)", "p.value+3")
    source.write_text(base)
    compiled = native(exe, source, tools)
    vm = [exe, "--live", source]
    hosted = [ZERO, "live", source]
    commands = ("call lead", "call tick 2147483647", "call tick -1", "call main")
    script = "\n".join(commands)+"\nquit\n"
    log = source.with_suffix(".generic-trace")
    traced = [shutil.which("strace"), "-f", "-qq", "-s", "262144", "-e",
              "trace=pwrite64", "-o", log, *compiled]
    with loan_session(traced) as ask:
        for rev, (text, instances, answer) in enumerate(
                ((base, 3, 42), (reordered, 3, 42), (fewer, 2, 42),
                 (nested, 2, 43), (plain, 0, 44), (base, 3, 42)), 1):
            source.write_text(text)
            row = ask("status" if rev == 1 else f"reload {rev-1}")
            assert row["ok"] and row["revision"] == rev, row
            assert row["semantic_checked"] == 4+instances and row["semantic_reused"] == 0, row
            # relay and main call only stable public definitions.
            reused = 0 if rev == 1 else 2
            assert row["native_reused"] == reused and row["native_emitted"] == 4+instances-reused, row
            assert ask("handle tick")["handle"] == "@2"
            for hidden in ("handle bump", "call keep", "call @5", "call @7"):
                assert ask(hidden)["error"] == "unknown function"
            expected = batch(vm, script)[1:]
            assert batch(hosted, script)[1:] == expected and expected[-1]["value"] == answer
            assert [ask(cmd) for cmd in commands] == [{**r, "revision": rev} for r in expected]
            if rev == 4:
                for before, after in (("i64 low", "i32 low"), ("n>=0", "n>0")):
                    source.write_text(text.replace(before, after))
                    assert ask("reload 4")["error"] == "incompatible interface"
                source.write_text(text.replace("return n+2;", "return false;"))
                diag = batch(vm, "", 1)[0]["diagnostics"][0]
                rejected = ask("reload 4")
                assert diag["code"] == "E0400" and rejected["diagnostics"][0] == diag
                assert ask("status") == row and ask("call main")["value"] == 43

    # Verify the generated dispatcher itself, beyond the command parser.
    trace = log.read_text()
    assert re.findall(r"\\nrun(\d+):", trace) == ["1", "2", "3", "4"]
    assert re.findall(r"define void @fn(\d+)\(", trace) == ["1", "2", "3", "4"]+["1", "2"]*5
    suffix = r"\([^)]*\) nounwind comdat\(\$revision\)"
    assert re.findall(r"define internal void @fn(\d+)"+suffix, trace) == (
        ["5", "6", "7"]*2+["5", "6"]*2+["5", "6", "7"])
    assert re.search(r"define internal void @local\d+"+suffix, trace)

    # Declaration traps use the public template's defining span, even
    # when its concrete copy lives beyond the lexical token arena.
    recursive = "module recur;pub T dive<T>(T n){return dive::<T>(n);}i32 main(){return dive::<i32>(42);}"
    source.write_text(recursive)
    lines = "call main\nquit\n"
    trap = batch(compiled, lines)[1]
    assert trap == batch(vm, lines)[1] == batch(hosted, lines)[1]
    assert trap["trap"] == "T0011" and recursive[trap["start"]:trap["end"]] == (
        "pub T dive<T>(T n){return dive::<T>(n);}")



def mixed_reload(exe, source, tools):
    from test_seed_parallel_map import PAIR_DISTINCT
    program = PAIR_DISTINCT.split("#check(left")[0] + "return left+right;}"
    for compiled in (False, True):
        source.write_text(program)
        args = native(exe, source, tools) if compiled else [exe, "--live", source]
        with loan_session(args) as ask:
            assert ask("call main --pool" if compiled else "call main")["value"] == 43
            changed = program.replace("n+2", "n+3")
            source.write_text(changed)
            edited = ask("reload 1")
            assert edited["revision"] == 2 and edited["ok"], edited
            if compiled:
                assert edited["native_emitted"] == 1, edited
            assert ask("call main --threads" if compiled else "call main")["value"] == 44
            # Replacing just the caller must link both prior declarations.
            source.write_text(changed.replace("other(b)", "other(a)"))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main --pool" if compiled else "call main")["value"] == 66
            source.write_text(changed.replace("#pure #terminates i32 other", "i32 other"))
            denied = ask("reload 3")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0400", denied
            assert ask("call main")["value"] == 66


def pair_reload(exe, source, tools):
    from test_seed_parallel_map import PAIR
    program = PAIR.split("#check(left")[0] + "return left+right;}"
    for compiled in (False, True):
        source.write_text(program)
        args = native(exe, source, tools) if compiled else [exe, "--live", source]
        with loan_session(args) as ask:
            assert ask("call main --pool" if compiled else "call main")["value"] == 42
            changed = program.replace("n+1", "n+2")
            source.write_text(changed)
            assert ask("reload 1")["revision"] == 2
            assert ask("call main --threads" if compiled else "call main")["value"] == 44
            source.write_text(program.replace("job(b)", "job(left)"))
            failed = ask("reload 2")
            assert not failed["ok"] and failed["diagnostics"][0]["code"] == "E0400", failed
            assert ask("call main --pool" if compiled else "call main")["value"] == 44


def job_reload(exe, source, tools):
    from test_seed_parallel_map import JOBS
    program = JOBS.replace("#check(out[0]==42 && out[1]==1);\n    return 0;", "return cast<i32>(out[0]);")
    for compiled in (False, True):
        source.write_text(program)
        args = native(exe, source, tools) if compiled else [exe, "--live", source]
        with loan_session(args) as ask:
            assert ask("call main --pool" if compiled else "call main")["value"] == 42
            # Change one statically dispatched arm without touching the
            # other worker, dispatcher, capture list or join.
            source.write_text(program.replace("n / 2", "n / 3"))
            changed = ask("reload 1")
            assert changed["ok"] and changed["revision"] == 2, changed
            assert ask("call main --threads" if compiled else "call main")["value"] == 28
            source.write_text(program.replace("#pure #terminates\nu64 dispatch", "u64 dispatch"))
            denied = ask("reload 2")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0400", denied
            assert ask("call main --pool" if compiled else "call main")["value"] == 28


def map_reload(exe, source, tools):
    """Both direct engines must keep the current worker and caller paired."""
    from test_seed_parallel_native import cases

    for name, text, expected in cases():
        source.write_text(text)
        lines = "call main\nquit\n"
        result = batch(native(exe, source, tools), "call main --threads\ncall main --pool\n"+lines)
        assert result[0]["native"], (name, result)
        reference = batch([exe, "--live", source], lines)
        assert result[1] == result[2] == result[3] == reference[1], (name, result, reference)
        assert result[1].get("trap", result[1].get("value")) == expected, name
        if name in ("pair-ordered", "pair-second"):
            expected_span = "#requires(n<31)" if name=="pair-ordered" else "#requires(n<9)"
            assert text[result[1]["start"]:result[1]["end"]] == expected_span
        if name == "pair-trap":
            assert text[result[1]["start"]:result[1]["end"]] == "#requires(n!=31)"
        if name == "jobs-trap":
            assert text[result[1]["start"]:result[1]["end"]] == "#requires(ticket!=84)"

    # The map loop must charge both the call and staging instruction
    # for each item, even when the worker itself does no arithmetic.
    fuel = """module fuel;
#pure #terminates i32 keep(i32 n){return n;}
i32 spin(){
    auto input=[2,4,6];
    auto output=[1,3,5];
    while(true){
        parallel_map(view(input,0,3),view_mut(output,0,3),keep,2);
    }
    return 0;
}
"""
    source.write_text(fuel)
    lines = "call spin\nquit\n"
    trap = batch(native(exe, source, tools), lines)[1]
    assert trap == batch([exe, "--live", source], lines)[1]
    assert trap["trap"] == "T0010" and fuel[trap["start"]:trap["end"]].startswith("parallel_map")

    original = """module live_batch;
#pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}
i32 run(i32 x){
    auto a=[0,x,2];auto b=[0,0,0];
    parallel_map(view(a,0,3),view_mut(b,0,3),inc,3);
    return b[1];
}
i32 twice(i32 n){return run(run(n));}
"""
    for compiled in (False, True):
        args = native(exe, source, tools) if compiled else [exe, "--live", source]
        source.write_text(original)
        with loan_session(args) as ask:
            def reload(rev, text, emitted):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["revision"] == rev+1, row
                if compiled:
                    assert row["native_emitted"] == emitted and row["native_reused"] == 3-emitted, row

            assert ask("step twice")["value"] == 2
            changed = original.replace("n+1", "n+2")
            reload(1, changed, 1)
            assert ask("step twice")["value"] == 6
            # Rebuild just the caller, forwarding the existing worker.
            shifted = changed.replace("inc,3", "inc,1")
            reload(2, shifted, 1)
            assert ask("call twice 38")["value"] == 42
            source.write_text(shifted.replace("n+2", "n+2147483647"))
            rejected = ask("reload 3")
            assert not rejected["ok"] and rejected["diagnostics"][0]["code"] == "E0700", rejected
            assert ask("call run 40")["value"] == 42
            trap = ask("call twice 89")
            assert trap["trap"] == "T0004"
            assert shifted[trap["start"]:trap["end"]] == "#requires(n<90)"
            bad_width = shifted.replace("inc,1", "inc,17")
            reload(3, bad_width, 1)
            failed = ask("step twice")
            assert failed["trap"] == "T0006", failed
            assert bad_width[failed["start"]:failed["end"]].endswith("inc,17)")
            reload(4, shifted, 1)
            assert ask("step twice")["value"] == 10
            short = shifted.replace("view(a,0,3),view_mut(b,0,3),inc,1", "a,b,inc")
            reload(5, short, 1)
            assert ask("call twice 38")["value"] == 42
            source.write_text(short.replace("a,b,inc", "a,a,inc"))
            denied = ask("reload 6")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0500", denied
            assert ask("call twice 38")["value"] == 42

            fresh = short.replace("auto b=[0,0,0];", "").replace(
                "parallel_map(a,b,inc)", "auto b=parallel_map(a,inc)")
            reload(6, fresh, 1)
            assert ask("call twice 38")["value"] == 42
            advanced = fresh.replace("n+2", "n+3")
            reload(7, advanced, 1)
            trap = ask("call run 90")
            assert trap["trap"] == "T0004"
            assert advanced[trap["start"]:trap["end"]] == "#requires(n<90)"
            source.write_text(advanced.replace("a,inc", "view(a,0,3),inc"))
            denied = ask("reload 8")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0400", denied
            assert ask("call twice 36")["value"] == 42
            siblings = advanced.replace("auto b=parallel_map(a,inc);",
                "parallel_map(view(a,1,2),view_mut(a,2,3),inc,2);").replace("return b[1]", "return a[2]")
            reload(8, siblings, 1)
            assert ask("call twice 36")["value"] == 42
            source.write_text(siblings.replace("view_mut(a,2,3)", "view_mut(a,1,2)"))
            denied = ask("reload 9")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0500", denied
            assert ask("call twice 36")["value"] == 42

            indexed = short.replace("n+2", "n+3").replace("parallel_map(a,b,inc);",
                "parallel for (i in a,2) { b[i]=inc(a[i]); }")
            reload(9, indexed, 1)
            assert ask("call twice 36")["value"] == 42
            reload(10, indexed.replace("n+3", "n+2"), 1)
            assert ask("call twice 38")["value"] == 42
            source.write_text(indexed.replace("b[i]", "b[i+1]"))
            denied = ask("reload 11")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0100", denied
            assert ask("call twice 38")["value"] == 42

            inplace = indexed.replace("n+3", "n+2").replace("b[i]", "a[i]").replace("return b[1]", "return a[1]")
            reload(11, inplace, 1)
            assert ask("call twice 38")["value"] == 42
            update = inplace.replace("n+2", "n+3")
            reload(12, update, 1)
            assert ask("call twice 36")["value"] == 42
            trap = ask("call run 90")
            assert trap["trap"] == "T0004" and update[trap["start"]:trap["end"]] == "#requires(n<90)"
            source.write_text(inplace.replace("a[i]", "a[i+1]", 1))
            denied = ask("reload 13")
            assert not denied["ok"] and denied["diagnostics"][0]["code"] == "E0100", denied
            assert ask("call twice 36")["value"] == 42

    mixed_reload(exe, source, tools)
    pair_reload(exe, source, tools)
    job_reload(exe, source, tools)
    pool_lifetime(exe, source, tools)
    pool_project(exe, source, tools)
    pool_session_reload(exe, source, tools, "pool")
    pool_session_reload(exe, source, tools, "threads")


def verify_pool_joins(folder, expected):
    logs = [f.read_text() for f in folder.glob("events.*")]
    owners = [log for log in logs if "socketpair(" in log]
    assert len(owners) == expected, len(owners)
    for log in owners:
        launched = re.findall(r"^fork\(\)\s+= (\d+)$", log, re.M)
        reaped = re.findall(r"^wait4\((\d+),.* = \1$", log, re.M)
        assert launched == reaped and len(launched) == 3, log
        assert log.count("shutdown(") == 3, log
        assert log.rfind("wait4(") < log.index("munmap(") < log.index("write(1,"), log


def pool_lifetime(exe, source, tools):
    """Each published invocation owns all its workers, including on failure."""
    original = """module cohort;
#pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}
i32 run(i32 x){
    auto a=[0,x,2,3];auto b=[0,0,0,0];
    parallel_map(a,b,inc,2);
    parallel_map(b,a,inc,3);
    return a[1];
}
"""
    source.write_text(original)
    args = native(exe, source, tools)
    vm = [exe, "--live", source]
    invalid = batch(vm, "call run --pool 1\nstep run --pool\ncall run --threads 1\nstep run --threads\nquit\n")
    assert all(not r["ok"] for r in invalid[1:]), invalid
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        folder = Path(tmp)
        trace = [shutil.which("strace"), "-qq", "-ff", "-o", folder / "events",
                 "-e", "trace=fork,wait4,socketpair,shutdown,munmap,write", *args]
        with loan_session(trace) as ask:
            handle = ask("handle run")["handle"]
            assert ask(f"step {handle} --pool")["value"] == 2
            assert ask("call run 40")["value"] == 42
            changed = original.replace("n+1", "n+2")
            source.write_text(changed)
            patch = ask("reload 1")
            assert patch["native_emitted"] == patch["native_reused"] == 1, patch
            assert ask(f"step {handle} --pool")["value"] == 6
            source.write_text(changed.replace("n+2", "n+2147483647"))
            rejected = ask("reload 2")
            assert rejected["revision"] == 2 and rejected["diagnostics"][0]["code"] == "E0700"
            assert ask("call run --pool 38")["value"] == 42
            # Retain the edited worker through a caller-only patch. The
            # second batch fails after the first worker team has grown.
            shifted = "  "+changed.replace("return a[1]", "return a[1]+1")
            source.write_text(shifted)
            patch = ask("reload 2")
            assert patch["native_emitted"] == patch["native_reused"] == 1, patch
            trap = ask("call run --pool 88")
            assert trap == ask("call run 88") and trap["trap"] == "T0004", trap
            assert shifted[trap["start"]:trap["end"]] == "#requires(n<90)"
            assert ask(f"step {handle} --pool")["value"] == 11
            assert not ask("step run --pool --pool")["ok"]

        # There are five pooled calls across three revisions. Within a
        # call, the second map recruits only one additional worker.
        verify_pool_joins(folder, 5)

    source.write_text("""module bits;
#pure #terminates f64 keep(f64 x){return x;}
f64 run(f64 x){
    auto a=[0.0,x,2.0];auto b=[0.0,0.0,0.0];
    parallel_map(a,b,keep,3);
    return b[1];
}
""")
    _, threads, pooled, direct = batch(args, "call run --threads --bits 7ff0000000000001\n"
                                             "call run --pool --bits 7ff0000000000001\n"
                                             "call run --bits 7ff0000000000001\nquit\n")
    assert threads == pooled == direct and pooled["result_bits"] == "7ff0000000000001"

    # Owned inputs and outputs live above the logical operand stack.
    # A shifted second input must still be visible to a reused worker.
    # On cancellation the destination owner must retain the first result.
    owned = """module owned;
#pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}
#pure #terminates Option<i32> keep(i32 n){
    if(n==0){return None;}
    return Some(n);
}
i32 run(i32 x){
    auto a=alloc([0,x,2,3,0]);auto b=alloc([0,0,0,0,0]);
    parallel_map(view(*a,1,4),view_mut(*b,1,4),inc,3);
    parallel_map(view(*b,1,4),view_mut(*a,1,4),inc,2);
    auto answer=parallel_try_map(view(*a,1,5),view_mut(*b,0,4),keep,3);
    match(answer){Ok(n)=>{#check(false);}Err(i)=>{#check(i==3);}}
    #check((*b)[0]==0 && (*b)[1]==x+1 && (*b)[2]==3 && (*b)[3]==4);
    // A cancelled report must be clear before the next launch.
    parallel_map(view(*a,1,4),view_mut(*b,1,4),inc,3);
    #check((*b)[1]==x+3 && (*b)[2]==5 && (*b)[3]==6);
    i32 value=(*a)[1];
    free(a);free(b);
    return value;
}
"""
    source.write_text(owned)
    for x, expected in ((40, 42), (89, "T0004")):
        lines = f"call run {x}\nquit\n"
        _, checked = batch(vm, lines)
        _, thread, pool, serial = batch(args, f"call run --threads {x}\ncall run --pool {x}\n"+lines)
        assert checked == serial == pool == thread, (checked, serial, pool, thread)
        assert pool.get("trap", pool.get("value")) == expected, pool

    # Keep declared effects stable using the same indirect call. The
    # first map needs new entry and trap handlers. Later removal and
    # reintroduction should keep the existing runtime.
    full = original.replace("i32 run", "i32 copy(i32 n){return n;} type Op=fn(i32)->i32; i32 run")
    full = full.replace("auto a=", "Op f=copy; x=f(x); auto a=")
    initial = full[:full.index("auto a=")] + "return x;}"
    source.write_text(initial)
    with loan_session(args) as ask:
        assert ask("step run --pool")["value"] == 0
        for rev, (text, emitted, value) in enumerate(((full, 3, 2), (initial, 1, 2), (full, 1, 4)), 1):
            source.write_text(text)
            response = ask(f"reload {rev}")
            assert response["native_emitted"] == emitted, response
            assert ask("step run --pool")["value"] == value
            assert ask("call run --threads 40")["value"] == (40 if text == initial else 42)

    # Failed startup and final retirement both refuse the pending step.
    # A subsequent serial invocation sees the unchanged initial state.
    source.write_text(original)
    for fault, site in (("socketpair:error=EMFILE:when=2", "parallel_map(a,b,inc,2)"),
                        ("shutdown:error=EIO:when=1", "parallel_map(b,a,inc,3)")):
        log = source.with_suffix(".pool")
        traced = [shutil.which("strace"), "-qq", "-f", "-o", log,
                  "-e", "trace=socketpair,shutdown", "-e", "inject="+fault, *args]
        _, failed, ok = batch(traced, "step run --pool\nstep run\nquit\n")
        assert "INJECTED" in log.read_text()
        assert failed["trap"] == "T0007" and original[failed["start"]:failed["end"]] == site, failed
        assert ok["value"] == 2, ok
    # Partial creation failures drain every launched thread. A fatal
    # signal terminates the guest group, leaving the live owner intact.
    for failure in ("error=EAGAIN", "signal=SIGKILL"):
        log = source.with_suffix(".threads")
        traced = [shutil.which("strace"), "-qq", "-f", "-o", log,
                  "-e", "trace=clone,munmap", "-e", f"inject=clone:{failure}:when=2", *args]
        _, failed, ok = batch(traced, "step run --threads\nstep run\nquit\n")
        records = log.read_text()
        assert "CLONE_THREAD" in records and ok["value"]==2, (records,ok)
        if failure.startswith("signal"):
            assert failed["error"]=="worker failed" and "SIGKILL" in records, failed
        else:
            assert "INJECTED" in records and ", 33554432)" in records, records
            assert failed["trap"]=="T0007" and original[failed["start"]:failed["end"]]=="parallel_map(a,b,inc,2)", failed
    pool_budget(exe, source, tools)


def pool_session_reload(exe, source, tools, backend):
    """A same-UID client can request a reload while a parallel step is active."""
    import os
    import socket
    import struct
    import uuid
    original = """module cohort;
#pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}
i32 run(i32 x){
    auto a=[0,x,2,3];auto b=[0,0,0,0];
    i32 i=0;
    while(i<1000){parallel_map(a,b,inc,3);i=i+1;}
    return b[1];
}
"""
    if backend == "threads":
        # Three fresh teams per step. Keep the 1,000-batch test for
        # process pools where it exercises reuse of the same workers.
        original = original.replace("i<1000","i<3")
    source.write_text(original)
    name = "map-"+uuid.uuid4().hex
    client = [exe, "--client", name]

    def ask(*tokens):
        r = subprocess.run([*client,*tokens], env=ENV, capture_output=True,
                           check=True, timeout=30)
        return json.loads(r.stdout)

    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        folder = Path(tmp)
        startup = "clone" if backend=="threads" else "socketpair"
        trace = [shutil.which("strace"), "-qq", "-ff", "-o", folder/"events",
                 "-e", "trace=fork,wait4,socketpair,shutdown,munmap,write,clone,exit",
                 "-e", f"inject={startup}:delay_enter=150ms:when=2",
                 exe, "--allow-"+backend, "--serve", name, source, tools["C100_LLC"], tools["C100_LD"]]
        with subprocess.Popen(trace, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=ENV) as proc:
            try:
                opened = json.loads(proc.stdout.readline())
                assert opened["revision"] == 1 and opened[backend+"_allowed"], opened
                step = ["step", ask("handle","run")["handle"], "--"+backend]
                with subprocess.Popen([*client,*step],stdout=subprocess.PIPE,env=ENV) as active:
                    # Wait for the first worker launch. Delay the second one so the
                    # source edit and reload request can overlap the old generation.
                    deadline = time.monotonic()+10
                    pattern = b"CLONE_THREAD" if backend=="threads" else b"socketpair("
                    while not any(pattern in f.read_bytes() for f in folder.glob("events.*")):
                        assert time.monotonic()<deadline and active.poll() is None
                        time.sleep(.01)
                    source.write_text(original.replace("n+1","n+2"))
                    # Queue the complete packet before checking that the
                    # first client is still waiting for its result.
                    addr = b"\0c100.vm1."+struct.pack("<I",os.geteuid())+name.encode()
                    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as peer:
                        peer.settimeout(30)
                        peer.connect(addr)
                        peer.sendall(b"reload\x001\x00")
                        assert active.poll() is None
                        patch = json.loads(peer.recv(32768))
                    prior = json.loads(active.communicate(timeout=5)[0])
                    assert active.returncode == 0 and prior["revision"] == prior["value"] == 1, prior
                assert patch["revision"] == 2 and patch["native_emitted"] == patch["native_reused"] == 1, patch
                later = ask(*step)
                assert later["revision"] == 2 and later["value"] == 3, later
            finally:
                if proc.poll() is None:
                    ask("stop")
                    assert proc.wait(timeout=5) == 0

        if backend=="pool":
            verify_pool_joins(folder, 2)
            return

        # Each generation produces three fresh teams of three threads.
        # Worker tickets are acknowledged by the raw thread exit path.
        logs = {f.suffix[1:]: f.read_text() for f in folder.glob("events.*")}
        owners = [log for log in logs.values() if ", 1048928)" in log and "CLONE_THREAD" in log]
        assert len(owners)==2, len(owners)
        for log in owners:
            assert "socketpair(" not in log and "fork(" not in log, log
            tids = re.findall(r"^clone\(.*CLONE_THREAD.*\)\s+= (\d+)\b", log, re.M)
            assert len(tids)==9, log
            assert all("exit(0)" in logs[tid] and "write(" not in logs[tid] for tid in tids)
            assert log.count(", 50331648)")==3, log
            assert log.rfind(", 50331648)") < log.index(", 1048928)") < log.index("write(1,"), log


def pool_project(exe, source, tools):
    """Editing one pinned worker retains the caller and its public handle."""
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        root = Path(tmp)
        entry = root / "main.c100"
        leaf = root / "worker.c100"
        lock = root / "main.c100.lock"
        entry.write_text("""module main; import worker;
i32 run(i32 x){
    auto a=[0,x,2,3];auto b=[0,0,0,0];
    parallel_map(a,b,worker.inc,2);
    return b[1];
}
""")
        body = "module worker; pub #pure #terminates i32 inc(i32 n) #requires(n<90){return n+1;}"
        leaf.write_text(body)
        grants = [exe, root, source.parent, root, tools["C100_LLC"], tools["C100_LD"]]
        shell = ["/bin/sh", "-c"]
        args = [*shell, 'exec "$1" --live-project-native-locked "$5" "$6" 3< "$2" 4< "$3" 5< "$4"',
                "session", *grants]

        def issue():
            lock.write_bytes(command([*shell, 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                                      "lock", *grants]))

        issue()
        with loan_session(args) as ask:
            handle = ask("handle run")["handle"]
            assert ask(f"call {handle} --pool 41")["value"] == 42
            edited = body.replace("n+1", "n+2")
            leaf.write_text(edited)
            assert ask("reload 1")["diagnostics"][0]["code"] == "E0304"
            assert ask(f"call {handle} --pool 41")["value"] == 42
            issue()
            patch = ask("reload 1")
            assert patch["native_emitted"] == patch["native_reused"] == 1, patch
            assert ask(f"call {handle} --pool 40")["value"] == 42
            trap = ask(f"call {handle} --pool 90")
            assert trap["trap"] == "T0004" and trap["origin"] == "worker"
            assert edited[trap["start"]:trap["end"]] == "#requires(n<90)"


def pool_budget(exe, source, tools):
    """A test guest reads a small budget from one unused packet word."""
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        folder = Path(tmp)
        log = folder / "module.trace"
        args = [shutil.which("strace"), "-qq", "-f", "-s", "524288", "-o", log,
                "-e", "trace=pwrite64", *native(exe, source, tools)]
        assert batch(args, "quit\n")[0]["native"]
        row, = [r for r in log.read_text().splitlines() if "define internal i32 @liveBatch(" in r]
        module, _ = json.JSONDecoder().raw_decode(row.split(", ", 1)[1])
        site = "  %selector = load i32, ptr @request"
        assert module.count(site) == 1
        probe = module.replace(site, """  %extra = getelementptr i32, ptr @request, i32 192
  %testBudget = load i32, ptr %extra
  store i32 %testBudget, ptr @fuel
"""+site)
        for level in (0, 2):
            _, image = compile_module(folder, "meter", probe.encode(), level, tools)

            def invoke(budget, flag):
                request = (2+flag).to_bytes(4, "little") + bytes(764) + budget.to_bytes(4, "little")
                packet = command([image], request)
                assert len(packet) == 16, packet
                return packet

            # Sweep every guest instruction boundary including worker
            # prologues, staging, aggregate exhaustion and outer return.
            for budget in range(256):
                serial = invoke(budget, 0)
                pooled = invoke(budget, 1048576)
                threaded = invoke(budget, 2097152)
                assert serial == pooled == threaded, (budget, serial, pooled, threaded)
                code = int.from_bytes(serial[:4], "little", signed=True)
                if code > 0:
                    assert budget > 30 and int.from_bytes(serial[12:], "little") == 2
                    break
                assert code == -10, (budget, serial)
            else:
                raise AssertionError("budget did not reach the return")


def frame_reader_reload(exe, source, tools):
    from test_seed_array_native import WIDE_PROGRAM
    from test_seed_native import ZERO

    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(WIDE_PROGRAM)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            # The smaller row shares the low length byte with Frame.
            wrong = WIDE_PROGRAM.replace("Frame* frame", "Small* frame").replace(
                "type Frame", "type Small=u8[8192];type Frame")
            source.write_text(wrong)
            error = ask("reload 1")
            assert not error["ok"] and error["revision"] == 1, error
            assert error["diagnostics"][0]["code"] == "E0400", error
            assert ask("call main")["value"] == 42
            if args[0] == exe:
                # Stage zero accepts a 65,537-byte parameter.
                source.write_text(WIDE_PROGRAM.replace("16384", "65537"))
                error = ask("reload 1")
                assert not error["ok"] and error["revision"] == 1, error
                d, = error["diagnostics"]
                assert (d["code"], d["resource"], d["limit"], d["requested"]) == (
                    "E0200", "cells-per-array", 65536, 65537), error
                assert ask("call main")["value"] == 42
            broken = WIDE_PROGRAM.replace("1,3),1", "1,3),2")
            source.write_text(broken)
            assert ask("reload 1")["revision"] == 2
            trap = ask("call main")
            assert trap["trap"] == "T0006" and broken[trap["start"]:trap["end"]] == "bytes[i]", trap
            source.write_text(WIDE_PROGRAM.replace("41,42", "41,43"))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 43


def tagged_row_edits(exe, source, tools, rows, failures, fault, repair):
    from test_seed_native import ZERO

    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(rows)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for old, new, code in failures:
                source.write_text(rows.replace(old, new))
                error = ask("reload 1")
                assert not error["ok"] and error["revision"] == 1, error
                assert error["diagnostics"][0]["code"] == code, error
                assert ask("call main")["value"] == 42
            old, new, site = fault
            broken = rows.replace(old, new)
            source.write_text(broken)
            assert ask("reload 1")["revision"] == 2
            trap = ask("call main")
            assert trap["trap"] == "T0006" and broken[trap["start"]:trap["end"]] == site, trap
            source.write_text(rows.replace(*repair))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 43


def propagated_row_reload(exe, source, tools):
    from test_seed_record_native import PROPAGATED_ROWS

    tagged_row_edits(exe, source, tools, PROPAGATED_ROWS, (
        ("Ok(inc)?", "Some(inc)?", "E0400"),
        ("Ok([2,41])?", "Ok([41])?", "E0400"),
        ("#requires(y>0)", "#requires(y>1)", "E0400"),
        ("Step[1] steps=[Ok(inc)?];", "auto x=alloc(1);Step[1] steps=[Ok(inc)?];free(x);", "E0500"),
    ), ("steps[0](src.row[1])", "steps[1](1/0)", "steps[1]"), ("[2,41]", "[2,42]"))


def packet_row_reload(exe, source, tools):
    from test_seed_record_native import PACKET_ROWS

    tagged_row_edits(exe, source, tools, PACKET_ROWS, (
        ("7,42]", "7,true]", "E0400"),
        ("Table before", "b.entries[0]=Ok(None);Table before", "E0500"),
    ), ("rows[1][1]=Err([7,8])", "rows[1][2]=Err([7,1/0])", "rows[1][2]"), ("7,42]", "7,43]"))


def allocated_literal_reload(exe, source, tools):
    from test_seed_record_native import ALLOCATED_LITERALS

    tagged_row_edits(exe, source, tools, ALLOCATED_LITERALS, (
        ("Some(42)", "Some(true)", "E0400"),
        ("own Pair* p=((alloc))", "auto p=((alloc))", "E0400"),
        ("Pair copy=*p;", "Pair copy=*p;auto v=&*p;free(p);copy=*v;", "E0500"),
    ), ("read(copy[1])", "read(copy[2])", "copy[2]"), ("Some(42)", "Some(43)"))


def allocated_row_reload(exe, source, tools):
    from test_seed_record_native import ALLOCATED_ROWS

    tagged_row_edits(exe, source, tools, ALLOCATED_ROWS, (
        ("#requires(y>0)", "#requires(y>1)", "E0400"),
        ("type Functions=Step[2];", "type Functions=Step[1];", "E0400"),
        ("free(saved);", "free(saved);auto again=*saved;", "E0500"),
    ), ("apply(stored[1],41)", "apply(stored[2],1/0)", "stored[2]"),
        ("apply(stored[1],41)", "apply(stored[1],42)"))


def callback_row_reload(exe, source, tools):
    from test_seed_record_native import CALLBACK_ROWS

    tagged_row_edits(exe, source, tools, CALLBACK_ROWS, (
        ("#requires(y>0)", "#requires(y>1)", "E0400"),
        ("#requires(y>0)", "#pure #requires(y>0)", "E0400"),
        ("Right before", "row[1]=None;Right before", "E0500"),
        ("Some(dec)", "Some(true)", "E0400"),
    ), ("row[1]=None;", "row[2]=Some(dec);", "row[2]"),
        ("apply(row[1],41)", "apply(row[1],42)"))


def inbox_reload(exe, source, tools):
    from test_seed_record_native import INBOX_ROWS

    tagged_row_edits(exe, source, tools, INBOX_ROWS, (
        ("make(42)", "make(true)", "E0400"),
        ("Grid before", "box.grid[0]=Err(9);Grid before", "E0500"),
        ("struct Item {", "struct Item {Grid nested;", "E0400"),
    ), ("box.grid[1]=Err(8)", "box.grid[2]=Err(1/0)", "box.grid[2]"),
        ("make(42)", "make(43)"))


def reading_reload(exe, source, tools):
    from test_seed_record_native import READING_ROWS

    tagged_row_edits(exe, source, tools, READING_ROWS, (
        ("make(42)", "make(true)", "E0400"),
        ("Log before", "b.entries[0]=Ok(None);Log before", "E0500"),
        ("struct Reading {", "struct Reading {Entry[1] list;", "E0400"),
    ), ("b.entries[1]=Err(make(8))", "b.entries[2]=Err(make(1/0))", "b.entries[2]"),
        ("make(42)", "make(43)"))


def tag_row_reload(exe, source, tools):
    from test_seed_native import ZERO
    from test_seed_record_native import TAG_ROWS

    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(TAG_ROWS)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            for old, new, code in (
                    ("Some(42)", "Some(true)", "E0400"),
                    ("Pair before", "b.slots[0]=Ok(None);Pair before", "E0500"),
                    ("[a[1],None]", "[a[1],Err(0)]", "E0400")):
                source.write_text(TAG_ROWS.replace(old, new))
                error = ask("reload 1")
                assert not error["ok"] and error["revision"] == 1, error
                assert error["diagnostics"][0]["code"] == code, error
                assert ask("call main")["value"] == 42
            broken = TAG_ROWS.replace("rows[1][1]=Err(-1)", "rows[1][2]=Err(1/0)")
            source.write_text(broken)
            assert ask("reload 1")["revision"] == 2
            trap = ask("call main")
            assert trap["trap"] == "T0006", trap
            assert broken[trap["start"]:trap["end"]] == "rows[1][2]", trap
            source.write_text(TAG_ROWS.replace("Some(42)", "Some(43)"))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 43


def owner_callback_reload(exe, source, tools):
    from test_seed_native import ZERO
    from test_seed_ownership import OWNER_GUARD, OWNER_TRAP

    for args in ([ZERO, "live", source], [exe, "--live", source], native(exe, source, tools)):
        source.write_text(OWNER_GUARD)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            cycle = "type P=own F*;"
            for text, code in (
                    (OWNER_GUARD.replace("type Owned", cycle + "type F=fn()->P;type Owned"), "E0400"),
                    (OWNER_GUARD.replace("free(p);", ""), "E0500"),
                    (OWNER_GUARD.replace("free(p);", "free(p);free(p);"), "E0500"),
                    (OWNER_GUARD.replace("x>0", "x>1"), "E0400")):
                source.write_text(text)
                error = ask("reload 1")
                assert not error["ok"] and error["revision"] == 1, error
                assert error["diagnostics"][0]["code"] == code, error
                if cycle in text:
                    d = error["diagnostics"][0]
                    assert text[d["start"]:d["end"]] == cycle, error
                assert ask("call main")["value"] == 42
            source.write_text(OWNER_TRAP)
            assert ask("reload 1")["revision"] == 2
            trapped = ask("call main")
            assert trapped["trap"] == "T0004", trapped
            assert OWNER_TRAP[trapped["start"]:trapped["end"]] == "#requires(x>0)"
            source.write_text(OWNER_GUARD.replace("f(42)", "f(43)"))
            assert ask("reload 2")["revision"] == 3
            assert ask("call main")["value"] == 43


def loan_reload(exe, source, tools):
    from test_seed_native import ZERO

    owner_callback_reload(exe, source, tools)
    tag_row_reload(exe, source, tools)
    packet_row_reload(exe, source, tools)
    propagated_row_reload(exe, source, tools)
    reading_reload(exe, source, tools)
    inbox_reload(exe, source, tools)
    callback_row_reload(exe, source, tools)
    allocated_row_reload(exe, source, tools)
    allocated_literal_reload(exe, source, tools)
    frame_reader_reload(exe, source, tools)
    original = STACK_LOANS
    hosted = [ZERO, "live", source]
    compiled = native(exe, source, tools)
    for args in (hosted, [exe, "--live", source], compiled):
        source.write_text(original)
        with loan_session(args) as ask:
            def edit(rev, text, emitted):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["revision"] == rev+1, row
                if args != hosted:
                    assert row["semantic_checked"] == 5 and row["semantic_reused"] == 0
                if args == compiled:
                    assert row["native_emitted"] == emitted and row["native_reused"] == 5-emitted, row

            assert ask("step @4")["value"] == 1
            assert ask("call read 1")["error"] == "invalid scalar arguments"
            assert not ask("call bump 0")["ok"]
            edit(1, original.replace("x+1", "x+2"), 1)
            assert ask("step @4")["value"] == 3
            for rev, before, after, count, code, span in (
                (2, "x+1", "x/0", 1, "T0002", "x/0"),
                (3, "p.values[1]", "p.values[3]", 2, "T0006", "p.values[3]"),
            ):
                failed = original.replace(before, after)
                edit(rev, failed, count)
                trap = ask("step @4")
                assert trap["trap"] == code and failed[trap["start"]:trap["end"]] == span, trap
            edit(4, original.replace("x+1", "x+3"), 2)
            assert ask("step @4")["value"] == 6
            source.write_text(original.replace("p.values[1],x", "p.values[1],p.first"))
            failed = ask("reload 5")
            assert failed["revision"] == 5 and failed["diagnostics"][0]["code"] == "E0500"
            source.write_text(original.replace("mut Cell* p=alloc(r,c);", "Cell z=c;mut Cell* p=&mut z;"))
            changed = ask("reload 5")
            assert changed["revision"] == 5 and changed["error"].startswith("incompatible interface")
            assert ask("step @4")["value"] == 9

            grouped = original.replace("alloc(r,c)", "((alloc))((r),c)")
            # The mutable view conflicts with the call's argument.
            # A failed edit preserves both the live generation and state.
            source.write_text(grouped.replace("bump(p);", "auto part=(view_mut)(p.values,0,2);"
                                              "bump(p);part[1]=0;"))
            failed = ask("reload 5")
            assert failed["revision"] == 5 and failed["diagnostics"][0]["code"] == "E0500", failed
            assert ask("step @4")["value"] == 12
            edit(5, grouped, 2)
            assert ask("step @4")["value"] == 13


def enum_project(args, entry, leaf, issue, cold):
    """The declaration in the locked import fixes the caller's ordinals."""
    entry.write_text("module root;import leaf;i32 main(){leaf.Color c=leaf.pick();"
                     "if(c==leaf.Color.Green){return 42;}return 0;}")
    original = "module leaf;pub enum Color{Red,Green};pub Color pick(){return Color.Green;}"
    leaf.write_text(original)
    issue()
    with loan_session(args) as ask:
        assert ask("call main") == cold() and ask("call @1")["value"] == 42
        patch = original.replace("return Color.Green;", "return Color.Red;")
        leaf.write_text(patch)
        issue()
        row = ask("reload 1")
        assert row["native_emitted"] == row["native_reused"] == 1, row
        assert ask("call main") == {**cold(), "revision": 2} and ask("call @1")["value"] == 0
        leaf.write_text(original.replace("Red,Green", "Green,Red"))
        issue()
        assert cold()["value"] == 42
        failed = ask("reload 2")
        assert failed["revision"] == 2 and failed["error"].startswith("incompatible interface"), failed
        assert ask("call @1")["value"] == 0


def loan_project(args, entry, leaf, issue, cold):
    entry.write_text("module root;import leaf;i32 main(){arena a{auto p=alloc(a,[41,0]);"
                     "leaf.bump(p);return (*p)[0];}}")
    original = "module leaf;type Row=i32[2];pub void bump(mut Row* p){(*p)[0]=(*p)[0]+1;}"
    leaf.write_text(original)
    issue()
    with loan_session(args) as ask:
        assert ask("call main") == cold() and ask("call @1")["value"] == 42
        failed = original.replace("[0]+1", "[2]+1")
        leaf.write_text(failed)
        rejected = ask("reload 1")
        assert rejected["revision"] == 1 and rejected["diagnostics"][0]["code"] == "E0304"
        assert ask("call main")["value"] == 42
        issue()
        patch = ask("reload 1")
        assert patch["native_emitted"] == patch["native_reused"] == 1, patch
        trap = ask("call main")
        assert trap == {**cold(), "revision": 2} and trap["trap"] == "T0006", trap
        # Both checkers start an indexed dereference at its '*' token.
        assert trap["origin"] == "leaf" and failed[trap["start"]:trap["end"]] == "*p)[2]", trap


def heap_gate(exe, folder, tools):
    """Check the live policy bodies and inject impossible owner operations."""
    source = folder / "heap.c100"
    source.write_text("module heap;i32 main(){auto p=alloc([41,0,1]);auto data=*p;"
                      "free(p);return data[0]+data[2];}")
    log = folder / "heap.trace"
    args = [shutil.which("strace"), "-qq", "-f", "-s", "262144", "-e", "trace=pwrite64",
            "-o", log, *native(exe, source, tools)]
    assert batch(args, "call main\nquit\n")[1]["value"] == 42
    row, = [r for r in log.read_text().splitlines() if "define internal i64 @buddy28(" in r]
    module, _ = json.JSONDecoder().raw_decode(row.split(", ", 1)[1])
    pack = command([exe, "--compiler"], (ROOT / "tools/pack-ir.c100").read_bytes()).decode()
    definitions = re.findall(r'^define internal i(?:64|1) @f\d+\([^\n]+\n.*?^}\n', pack, re.M | re.S)
    for i in (28, 29, 30, 155):
        prefix = "reach" if i == 155 else "buddy"
        expected = re.sub(r"@f\d+\(", f"@{prefix}{i}(", definitions[i], count=1)
        assert module.count(expected) == 1

    # Cell 262147 is padding after the three-cell array. Reject even
    # a partial overrun before writing, and never let stack exhaustion
    # address the adjacent heap. The command packet carries no pointers.
    release, = re.findall(r"call void @release\(i32 3, i32 \d+, i32 \d+\)", module)
    request = (1).to_bytes(4, "little") + bytes(768)
    for name, injected, trap in (
        ("live", release, 0),
        ("wrong-width", release.replace("i32 3,", "i32 4,"), 7),
        ("interior", "call i32 @reserve(i32 262145, i32 3, i32 1, i32 2)", 7),
        ("padding", "call void @payload(i32 262145, i32 0, i32 3, i1 false, i32 1, i32 2)", 7),
        ("stale", release+"\ncall void @payload(i32 262144, i32 0, i32 1, i1 true, i32 1, i32 2)", 7),
        ("double", release+"\ncall i32 @reserve(i32 262144, i32 3, i32 1, i32 2)", 7),
        ("stack", "call void @payload(i32 262144, i32 262142, i32 3, i1 true, i32 1, i32 2)", 10),
        ("empty", "call void @payload(i32 262144, i32 0, i32 0, i1 false, i32 1, i32 2)", 10),
        ("outside", "call void @payload(i32 294912, i32 0, i32 1, i1 true, i32 1, i32 2)", 7),
        ("priority", "call void @payload(i32 -1, i32 262144, i32 1, i1 false, i32 1, i32 2)", 10),
        ("bad-limit", "store i64 32769, ptr @bounds\n"
                      "call void @payload(i32 262144, i32 0, i32 1, i1 true, i32 1, i32 2)", 7),
        ("leak", "call ptr @pop()", 7),
    ):
        local = module.replace(release, injected)
        _, image = compile_module(folder, "heap-"+name, local.encode(), 2, tools)
        run = subprocess.run([image], input=request, capture_output=True, timeout=10, env=ENV)
        assert run.returncode == 0 and len(run.stdout) == 16 and not run.stderr, run
        if trap:
            assert int.from_bytes(run.stdout[:4], "little", signed=True) == -trap, (name, run)
            if "@payload" in injected:
                assert run.stdout[4:12] == (1).to_bytes(4, "little") + (2).to_bytes(4, "little"), run
        else:
            assert run.stdout[12:] == b"*\0\0\0", run


def heap_first_edit(exe, source, tools):
    """Only the first allocating generation should link the buddy routines."""
    initial = ("module first;type Op=fn(i32)->i32;i32 next(i32 n){return n+1;}"
               "i32 tick(i32 n){Op f=next;return f(n);}")
    # The unconstrained indirect call already accounts for these effects.
    changed = initial.replace("return f(n);", "auto p=alloc(f(n));i32 x=*p;free(p);return x+1;")
    source.write_text(initial)
    log = source.with_suffix(".first-heap")
    args = [shutil.which("strace"), "-qq", "-f", "-s", "262144", "-e", "trace=pwrite64",
            "-o", log, *native(exe, source, tools)]
    with loan_session(args) as ask:
        assert ask("step @2")["value"] == 1
        for rev, (text, value) in enumerate(((changed, 3), ("  "+changed, 5), (initial, 6), (changed, 8)), 1):
            source.write_text(text)
            accepted = ask(f"reload {rev}")
            assert accepted["revision"] == rev+1 and accepted["native_reused"] == 1, accepted
            assert ask("step @2")["value"] == value
    modules = [r for r in log.read_text().splitlines() if "define void @fn2(" in r]
    assert len(modules) == 5
    assert ["define internal i64 @buddy28(" in r for r in modules] == [False, True, False, False, False]
    # The resident payload adapter can be called by a future allocating
    # generation. Its extent check must already be present, exactly once.
    assert ["define internal i64 @reach155(" in r for r in modules] == [True, False, False, False, False]

    # If sealing the first allocating patch fails, the previous image
    # still runs and a retry must link the allocator again.
    source.write_text(initial)
    with subprocess.Popen(native(exe, source, tools), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=ENV, text=True) as proc:
        def query(line):
            print(line, file=proc.stdin, flush=True)
            return json.loads(proc.stdout.readline())

        try:
            assert json.loads(proc.stdout.readline())["revision"] == 1
            assert query("step @2")["value"] == 1
            source.write_text(changed)
            with limit_fds(proc.pid, 11):
                assert query("reload 1")["error"] == "worker failed"
            assert query("step @2")["value"] == 2
            assert query("reload 1")["revision"] == 2
            assert query("step @2")["value"] == 4
            print("quit", file=proc.stdin, flush=True)
            assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
        finally:
            if proc.poll() is None:
                proc.kill()


def heap_calls(exe, source, tools):
    from test_seed_native import ZERO
    from test_seed_ownership_native import fixtures, scalar, tagged

    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)
    for text, expected in fixtures():
        if "import " in text or "alloc(" not in text:
            continue
        source.write_text(text)
        lines = "call main\nquit\n"
        reference = batch([ZERO, "live", source], lines)[1]
        actual = batch(vm, lines)[1]
        assert actual == reference, (text, actual, reference)
        if text in (scalar.TYPED, tagged.OWNERS):
            # Compare enum payloads and their integer equivalents.
            assert batch(compiled, lines)[1] == reference
            text = text.replace("enum State{Low,High};", "type State=i32;")
            text = text.replace("State.High", "1").replace("State.Low", "0")
            text = text.replace("enum Error{Empty,Other};", "type Error=i32;").replace("Error.Empty", "0")
            source.write_text(text)
            assert batch(vm, lines)[1] == reference
        assert batch(compiled, lines)[1] == actual, (text, actual)
        if isinstance(expected, bytes):
            assert actual["trap"] == expected.decode()
        else:
            assert actual["value"] == expected

    # Each call gets the whole 32,768-cell heap, even in a synchronous
    # child of a suspended worker. Within the worker, its own spawned
    # jobs and saved frames share that budget with its allocations.
    allocation = "alloc([" + ",".join(["42"]*255) + "])"
    pressure = ("module pressure;type Big=i32[255];"
                "i32 fill(i32 n){own Big* p=" + allocation + ";if(n>0){#check(fill(n-1)==42);}"
                "auto x=(*p)[254];free(p);return x;}"
                "i32 tick(i32 n){auto p=alloc(n+1);auto x=*p;free(p);return x;}"
                "i32 depth(i32 n){auto p=alloc(n);i32 x=0;if(n>0){x=depth(*p-1);}free(p);return x+1;}"
                "async i32 answer(){auto a=[1,2,40];await yield_now();return a[2]+tick(1);}"
                "async i32 contend(){scope{auto other=spawn answer();i32 n=fill(127);return n+await other;}}")
    source.write_text(pressure)
    start = pressure.index(allocation)
    failure = f"T0007 at [{start},{start+len(allocation)})\n".encode()
    assert command([exe, "--eval", "contend"], pressure.encode(), 101) == failure
    with loan_session(vm) as ask:
        def full(row):
            assert row["trap"] == "T0007" and row["start"] == start
            assert pressure[start:row["end"]] == allocation

        assert ask("call depth 511")["value"] == 512
        deep = ask("call depth 512")
        assert deep["trap"] == "T0011" and pressure[deep["start"]:deep["end"]].startswith("i32 depth(")
        for pending in (False, True):
            if pending:
                assert ask("start answer")["pending"] and ask("poll")["pending"]
            assert ask("call fill 127")["value"] == 42
            full(ask("call fill 128"))
            assert ask("call fill 127")["value"] == 42
            if pending:
                assert ask("step tick")["value"] == 1
                assert ask("reload 1")["error"] == "busy"
                assert ask("drain")["value"] == 42
        assert ask("start contend")["pending"]
        full(ask("drain"))
        assert ask("step tick")["value"] == 2
        assert ask("call fill 127")["value"] == 42

    # No async declaration may enter the native profile, even unused.
    assert batch(compiled, "", 1)[0]["diagnostics"][0]["code"] == "E0700"
    # Release in a different order from acquisition, split a freed
    # block, then require all 128 large blocks in the same invocation.
    merge = ("i32 merge(){auto p=alloc([1,2,3]);auto q=alloc(7);auto r=alloc(8);"
             "free(p);auto s=alloc(*r+*q);free(q);free(r);#check(*s==15);free(s);return fill(127);}")
    source.write_text(pressure.split("async i32 answer")[0]+merge)
    calls = "call depth 511\ncall depth 512\ncall fill 127\ncall fill 128\ncall fill 127\ncall merge\nquit\n"
    results = batch(vm, calls)[1:]
    assert batch(compiled, calls)[1:] == results
    assert [r.get("value", r.get("trap")) for r in results] == [512, "T0011", 42, "T0007", 42, 42]

    # An owner fits, but materializing two copies of its pointee in
    # every recursive frame eventually exhausts the operand stack.
    stack = ("module pressure;type Big=i32[256];"
             "void touch(Big* p){auto a=*p;auto b=*p;touch(p);}"
             "i32 main(){auto data=alloc([" + ",".join(["0"]*256) + "]);touch(data);free(data);return 0;}")
    source.write_text(stack)
    trap = batch(vm, "call main\nquit\n")[1]
    assert trap["trap"] == "T0010" and trap["start"] == stack.index("*p;")
    assert stack[trap["start"]:trap["end"]] == "*p"
    assert batch(compiled, "call main\nquit\n")[1] == trap


def heap_reload(exe, source, tools):
    from test_seed_native import ZERO

    original = """module live;
type Row=i32[2];
struct Item { u64 id; Row data; };
own Item* make(i32 n){return alloc(Item{id:18446744073709551615,data:[n,1]});}
i32 take(own Item* p){
    #check(p.id==18446744073709551615);
    auto copy=*p;
    free(p);
    return copy.data[0]+copy.data[1];
}
i32 tick(i32 n){
    auto p=make(n);
    return take(move p);
}
i32 main(){return tick(41);}
"""
    vm = [exe, "--live", source]
    for args in (vm, native(exe, source, tools)):
        source.write_text(original)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42 and ask("step @3")["value"] == 1
            assert ask("call make 1")["error"] == ask("call take 0")["error"] == "invalid scalar arguments"
            changed = original.replace("[n,1]", "[n,2]")
            source.write_text(changed)
            accepted = ask("reload 1")
            assert accepted["revision"] == 2 and accepted["semantic_checked"] == 4, accepted
            if args != vm:
                assert accepted["native_emitted"] == 1 and accepted["native_reused"] == 3
            assert ask("step @3")["value"] == 3
            for invalid in (
                changed.replace("free(p);", ""),
                changed.replace("free(p);", "free(p);free(p);"),
                changed.replace("free(p);", "free(p);auto stale=*p;"),
                changed.replace("free(p);", "auto loan=&*p;free(p);auto stale=*loan;"),
                changed.replace("take(move p)", "take(p)"),
                changed+"async i32 suspend(){auto p=make(41);await yield_now();return take(move p);}",
            ):
                source.write_text(invalid)
                expected = batch([ZERO, "live", source], "", 1)[0]["diagnostics"][0]
                rejected = ask("reload 2")
                assert rejected["revision"] == 2 and not rejected["ok"], rejected
                diag = rejected["diagnostics"][0]
                if "async " in invalid and args != vm:
                    assert diag["code"] == "E0700"
                else:
                    assert diag["code"] == "E0500" and all(diag[k] == expected[k] for k in ("code", "start", "end"))
                assert ask("call main")["value"] == 43
            # Trap with an unreleased owner. The previous step state survives
            # and the next call after a successful edit starts with a fresh heap.
            failed = changed.replace("auto copy=*p;", "auto copy=*p;copy.data[0]=1/0;")
            source.write_text(failed)
            assert ask("reload 2")["revision"] == 3
            trap = ask("step @3")
            assert trap["trap"] == "T0002" and failed[trap["start"]:trap["end"]] == "1/0"
            source.write_text(original)
            assert ask("reload 3")["revision"] == 4 and ask("step @3")["value"] == 4


def heap_project(args, entry, leaf, issue):
    entry.write_text("module root;import leaf;i32 main(){auto p=leaf.make(41);return leaf.take(move p);}")
    original = ("module leaf;pub own i32* make(i32 n){return alloc(n);}"
                "pub i32 take(own i32* p){i32 x=*p;free(p);return x+1;}")
    leaf.write_text(original)
    issue()
    with loan_session(args) as ask:
        assert ask("call @1")["value"] == 42 and not ask("call @2")["ok"]
        changed = original.replace("x+1", "x/0")
        leaf.write_text(changed)
        rejected = ask("reload 1")
        assert rejected["revision"] == 1 and rejected["diagnostics"][0]["code"] == "E0304"
        assert ask("call main")["value"] == 42
        issue()
        assert ask("reload 1")["revision"] == 2
        trap = ask("call main")
        assert trap["trap"] == "T0002" and trap["origin"] == "leaf"
        assert changed[trap["start"]:trap["end"]] == "x/0"


def stable_dispatch(exe, source, tools):
    # Unchanged producers and consumers share a generation of dispatch
    # tables. Patching a named target must update old indirect calls too.
    original = """module dispatch;
type Step=fn_ref(i32)->i32 #pure;
#pure i32 use(Step f,i32 x){return f(x);}
#pure i32 inc(i32 n){return n+1;}
#pure i32 alt(i32 n){return n+3;}
i32 pick(i32 n){auto f=inc;return use(borrow_fn(f),n);}
i32 direct(i32 n){auto f=inc;return f(n);}
i32 main(){return pick(40)+direct(0);}
"""
    source.write_text(original)
    vm = [exe, "--live", source]
    with loan_session(native(exe, source, tools)) as ask:
        def edit(revision, text, count, value):
            source.write_text(text)
            row = ask(f"reload {revision}")
            assert row["ok"] and row["native_emitted"] == count, row
            assert row["native_reused"] == 6-count, row
            hot = ask("call main")
            cold = batch(vm, "call main\nquit\n")[1]
            assert hot == {**cold, "revision": revision+1}, hot
            if isinstance(value, int):
                assert hot["value"] == value
            else:
                assert hot["trap"] == value and text[hot["start"]:hot["end"]] == "n/0"

        edit(1, original.replace("n+1", "n+102"), 1, 244)
        edit(2, original.replace("n+1", "n/0"), 1, "T0002")
        source.write_text(original.replace("n+1", "n+missing"))
        assert ask("reload 3")["diagnostics"][0]["code"] == "E0301"
        assert ask("call main")["trap"] == "T0002"
        edit(3, original, 1, 42)
        alternate = original.replace("auto f=inc", "auto f=alt", 1)
        edit(4, alternate, 3, 44)
        edit(5, alternate.replace("n+3", "n+4"), 1, 45)
        # Removing a site with no other declaration movement must
        # still rebuild the surviving dispatchers as a unit.
        simple = alternate.replace("auto f=inc;return f(n);", "i32 f=n;return inc(f);")
        edit(6, simple, 4, 44)
        edit(7, original, 3, 42)
        # Shift token indices. Rebuild all three indirect sites
        # even though the only changed definition is scalar.
        edit(8, original.replace("n+1", "(n)+2"), 4, 44)


def mixed_reload(exe, source, tools):
    # The mutable view in dirty still needs a fresh check.
    # A new call can invalidate a pure caller two reused edges away.
    base = """module hybrid;
const i32 extra=1;
i32 clean(i32 x){return x+extra;}
i32 dirty(i32 x){i32[1] a=[x];auto v=view_mut(a,0,1);return v[0];}
i32 choose(i32 x){return clean(x);}
i32 forward(i32 x){return choose(x)+extra;}
#pure i32 main(){return forward(40);}
i32 fail(i32 x){return 12/x;}
"""
    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)
    for args in (vm, compiled):
        source.write_text(base)
        with loan_session(args) as ask:
            for revision, amount in enumerate((2, 105, 51, 999, 0, 23), 1):
                text = base.replace("x+extra", f"x+{amount}")
                source.write_text(text)
                row = ask(f"reload {revision}")
                assert row["ok"] and row["semantic_reused"] == 4, row
                if args == compiled:
                    assert row["native_emitted"] == 1 and row["native_reused"] == 5
                reply = ask("call main")
                assert reply["value"] == 41 + amount
                trap = ask("call fail 0")
                assert trap["trap"] == "T0002" and text[trap["start"]:trap["end"]] == "12/x"
                cold = batch(vm, "call main\ncall fail 0\nquit\n")
                assert reply == {**cold[1], "revision": revision + 1}
                assert trap == {**cold[2], "revision": revision + 1}
                if revision == 2:
                    source.write_text(text.replace("return clean", "return dirty"))
                    rejection = ask("reload 3")
                    assert rejection["diagnostics"][0]["code"] == "E0600", rejection
                    assert ask("call main") == reply
            for edit in (base.replace("extra=1", "extra=0"),
                         base.replace("return x+extra;", "#prove(false);return x+extra;")):
                source.write_text(edit)
                assert not ask("reload 7")["ok"]
                assert ask("call main") == reply
            source.write_text(base.replace("x+extra", "x+extra+1"))
            row = ask("reload 7")
            assert row["semantic_checked"] == 2 and row["semantic_reused"] == 4, row
            assert ask("call main")["value"] == 43


def shifted_constants(exe, source, tools):
    # The second constant moves independently of its callers. Keep
    # the same number of bytes in the first edit, then shift the trap
    # and restore the initial token layout in successive revisions.
    base = """module relocate;
const i32 one=1;
i32 change(i32 x) {return x + 1;}
const i32 offset=40;
i32 middle(){return offset+one;}
i32 second(){return (1);}
i32 fail(i32 n){return middle()/n;}
i32 main(){return change(middle())+second();}
"""
    first = base.replace("x + 1", "(x)+2").replace("(1)", " 1 ")
    later = first.replace("x) {", "x) /* comment */ {").replace("(x)+2", "(x)+3")
    for args in ([exe, "--live", source], native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            for rev, (text, expected, reused) in enumerate(
                    ((first, 44, 3), (later, 45, 4), (base, 43, 3)), 1):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["semantic_reused"] == reused, row
                assert ask("call main")["value"] == expected
                trap = ask("call fail 0")
                assert trap["trap"] == "T0002" and text[trap["start"]:trap["end"]] == "middle()/n", trap
                for bad in (text.replace("offset=40", "offset=41"),
                            text.replace("offset=40", "off set=40"),
                            text.replace("middle()/n", "absent()/n")):
                    source.write_text(bad)
                    assert not ask(f"reload {rev + 1}")["ok"]
                    assert ask("call main")["value"] == expected


def folded_prefix_reload(exe, source, tools):
    # The checker widens spans across operators and whole contracts.
    # A real body edit and trivia inside those spans must still leave
    # the same interface. Check trap offsets against a fresh VM.
    base = """module folded;
const i32 extra=1+2;
i32 edit(i32 n){return n+3;}
const i32 low=-2;
i32 safe(i32 n) #requires(n>low) #ensures(result>2){return n+extra;}
i32 relay(i32 n){return safe(n)+low;}
i32 main(){return relay(edit(7));}
"""
    shifted = (base.replace("1+2", "1 + 2").replace("n+3", "n+1+4")
               .replace("-2", "- 2").replace("n>low", "n /* guard */ > low")
               .replace("result>2", "result > 2"))
    commands = ["call main", "call safe -2", "call safe -1"]
    vm = [exe, "--live", source]
    for args in (vm, native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            for rev, (text, expected) in enumerate(((shifted, 13), (base, 11)), 1):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["semantic_reused"] == 2, row
                replies = [ask(cmd) for cmd in commands]
                fresh = batch(vm, "\n".join([*commands, "quit", ""]))[1:]
                assert replies == [{**item, "revision": rev+1} for item in fresh], replies
                assert replies[0]["value"] == expected
                assert [item["trap"] for item in replies[1:]] == ["T0004", "T0005"]
                if rev == 1:
                    # A different expression with the same folded value,
                    # a changed guard and a renamed binding still fail.
                    for bad in (text.replace("1 + 2", "2 + 1"),
                                text.replace("> low", ">= low"),
                                text.replace("result > 2", "result > 1"),
                                text.replace("low", "floor")):
                        source.write_text(bad)
                        assert ask("reload 2")["error"] == "incompatible interface"
                        assert [ask(cmd) for cmd in commands] == replies

        # No following signature delimits a final folded declaration.
        source.write_text(base + "const i32 tail=5+6;")
        with loan_session(args) as ask:
            source.write_text(shifted + "const i32 tail=5 /* end */ + 6;")
            assert ask("reload 1")["ok"]
            source.write_text(base + "const i32 tail=6 + 5;")
            assert ask("reload 2")["error"] == "incompatible interface"
            assert ask("call main")["value"] == 13


def record_symbol_collision(exe, source, tools):
    # SYMBOL also stores token indices. The shift moves the root scope
    # head or a constant name to token 296, the numeric STRUCT tag.
    prefix = """module slots;
struct Box{i32 value;};
i32 change(){return 1;}
i32 count(Box b){return b.value;}
i32 answer(){return count(Box{value:change()});}
"""
    padding = "".join(f"const i32 p{i}=0;" for i in range(39))
    for tail, anchor in (("const i32 last=0;", "main"),
                         ("type T=i32;const i32 last=0;", "last")):
        base = prefix + padding + tail + "i32 main(){return answer();}"
        shifted = base.replace("return 1;", "return (2);")
        assert re.findall(r"\w+|[^\s\w]", shifted)[295] == anchor
        for args in ([exe, "--live", source], native(exe, source, tools)):
            source.write_text(base)
            with loan_session(args) as ask:
                for rev, text in enumerate((shifted, base), 1):
                    source.write_text(text)
                    row = ask(f"reload {rev}")
                    assert row["ok"] and row["semantic_reused"] == 3, row
                    assert ask("call main")["value"] == 3-rev


def shifted_records(exe, source, tools):
    # A single edit moves the declarations by different amounts. The
    # first caller stays fixed, calls through a record result survive,
    # and constructor operands include both loads and a naked literal.
    base = """module relocation;
struct Box { i32 x; };
i32 early(i32 n){return pair(n).high;}
i32 bump(i32 n){return n + 1;}
struct Pair { bool flag; i32 high; };
struct Twin { bool flag; i32 high; };
Pair pair(i32 n){Pair p=Pair{flag:true,high:bump(n)};Pair q=p;return q;}
i32 gap(){return (1);}
Box box(i32 n){return Box{x:n};}
i32 extract(Pair p){return p.high;}
i32 literal(i32 n){return Pair{flag:false,high:box(n).x}.high;}
i32 fail(i32 n){return 12/pair(n).high;}
i32 main(){return early(10)+extract(pair(20))+literal(9)+gap();}
"""
    first = base.replace("n + 1", "(n)+2").replace("(1)", " 1 ")
    second = first.replace("(n)+2", "n+3+1+1").replace("bool flag", "bool /* f */ flag")
    vm = [exe, "--live", source]
    for args in (vm, native(exe, source, tools)):
        source.write_text(base)
        with loan_session(args) as ask:
            for rev, (text, amount, changed) in enumerate(
                    ((first, 2, 2), (second, 5, 1), (base, 1, 2), (first, 2, 2)), 1):
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["semantic_checked"] == changed, row
                assert row["semantic_reused"] == 9 - changed, row
                calls = ("call main", f"call fail -{amount}")
                reply, trap = (ask(call) for call in calls)
                assert reply["value"] == 40 + 2 * amount, reply
                assert trap["trap"] == "T0002" and text[trap["start"]:trap["end"]] == "12/pair(n).high", trap
                cold = batch(vm, "\n".join((*calls, "quit", "")))
                assert reply == {**cold[1], "revision": rev+1}
                assert trap == {**cold[2], "revision": rev+1}
                assert ask("call box 1")["error"] == "invalid scalar arguments"
                for bad in (text.replace("extract(Pair", "extract(Twin"),
                            text.replace("i32 high", "u32 high", 1),
                            text.replace("p.high", "p.missing")):
                    source.write_text(bad)
                    rejected = ask(f"reload {rev+1}")
                    assert not rejected["ok"] and rejected["revision"] == rev+1, rejected
                    assert ask("call main") == reply


def record_reload(exe, source, tools):
    # Reuse the nominal layout, including projections whose operand
    # is a call or an aggregate literal without its own instruction.
    base = """module shapes;
struct Pair { bool flag; i32 high; };
struct Single { i32 x; };
i32 project(i32 n){return forward(n).high;}
Pair forward(i32 n){Pair p=choose(n);Pair q=p;return q;}
Pair choose(i32 n){return clean(n);}
Pair dirty(i32 n){i32[1] a=[n];auto v=view_mut(a,0,1);return clean(v[0]);}
Pair clean(i32 n){return Pair{flag:true,high:n+1};}
i32 literal(i32 n){return Pair{flag:false,high:n}.high;}
i32 fail(i32 n){return 12/forward(n).high;}
Single single(i32 n){return Single{x:n};}
i32 unwrap(Single n){return n.x;}
#pure i32 main(){return literal(project(41));}
"""
    vm = [exe, "--live", source]
    compiled = native(exe, source, tools)
    for args in (vm, compiled):
        source.write_text(base)
        with loan_session(args) as ask:
            assert ask("call main")["value"] == 42
            assert ask("call single 1")["error"] == "invalid scalar arguments"
            assert ask("call unwrap 1")["error"] == "invalid scalar arguments"
            for rev, amount in enumerate((15, 2, 711), 1):
                text = base.replace("n+1", f"n+{amount}")
                source.write_text(text)
                row = ask(f"reload {rev}")
                # Only clean and the mutable view in dirty need checking.
                assert row["ok"] and row["semantic_reused"] == 8, row
                if args == compiled:
                    assert row["native_emitted"] == 1 and row["native_reused"] == 9, row
                reply = ask("call main")
                assert reply["value"] == 41 + amount, reply
                trap = ask(f"call fail -{amount}")
                assert trap["trap"] == "T0002" and text[trap["start"]:trap["end"]] == "12/forward(n).high", trap
                cold = batch(vm, f"call main\ncall fail -{amount}\nquit\n")
                assert reply == {**cold[1], "revision": rev + 1}
                assert trap == {**cold[2], "revision": rev + 1}
                assert ask("call unwrap 1")["error"] == "invalid scalar arguments"
                source.write_text(text.replace("return clean(n)", "return dirty(n)"))
                rejected = ask(f"reload {rev + 1}")
                assert rejected["diagnostics"][0]["code"] == "E0600", rejected
                assert ask("call main") == reply
            for edit in (text.replace("bool flag", "i32 flag"),
                         text.replace("n.x;", "n.high;"),
                         text.replace("bool flag; i32 high;", "i32 high; bool flag;")):
                source.write_text(edit)
                assert not ask("reload 4")["ok"]
                assert ask("call main") == reply
            source.write_text(text.replace("n+711", "n+2+3"))
            row = ask("reload 4")
            assert row["ok"] and row["semantic_reused"] == 8, row
            assert ask("call main")["value"] == 46

        # Declaration identity, layout and effects all matter. A write,
        # a nested field and an empty record cannot use read-only slots.
        restricted = """module limits;
struct Box { i32 n; };
struct Twin { i32 n; };
struct Nest { Box b; };
struct Float { f32 n; };
struct Empty {};
i32 field(Box b){return b.n;}
i32 nested(Nest x){return x.b.n;}
i32 mutate(Box b){b.n=42;return b.n;}
f32 floating(Float f){return f.n;}
Empty empty(){return Empty{};}
i32 change(){return 2;}
i32 main(){return field(Box{n:change()});}
"""
        source.write_text(restricted)
        with loan_session(args) as ask:
            for rev, expr in enumerate(("11", "10+1"), 1):
                text = restricted.replace("return 2;", f"return {expr};")
                source.write_text(text)
                row = ask(f"reload {rev}")
                assert row["ok"] and row["semantic_reused"] == 3 and row["semantic_checked"] == 4, row
                assert ask("call main")["value"] == 11
                source.write_text(text.replace("field(Box", "field(Twin"))
                assert not ask(f"reload {rev+1}")["ok"]
                assert ask("call main")["value"] == 11


def insert_helpers(exe, source, tools):
    """A single extend request preserves handles even after several insertions."""
    root = source.parent / (exe.name + " grow")
    root.mkdir()
    entry = root/"main.c100"
    dep = root/"dep.c100"
    original = "module dep;pub i32 more(i32 x){return x+1;}"
    for graph in (False, True):
        path = entry if graph else source
        for machine in (False, True):
            dep.write_text(original)
            header = "module grow;" + ("import dep;" if graph else "")
            first = "i32 step(i32 n){return " + ("dep.more(n)" if graph else "n+1") + ";}"
            last = "i32 main(){return step(40);}"
            start = header + first + last
            path.write_text(start)
            if graph:
                mode = "--live-project"
                words = []
                if machine:
                    mode += '-native "$3" "$4"'
                    words = [tools["C100_LLC"], tools["C100_LD"]]
                args = ["/bin/sh", "-c", 'exec "$1" ' + mode + ' 3< "$2" 4< "$2"',
                        "checked", exe, root, *words]
            else:
                args = native(exe, source, tools) if machine else [exe, "--live", source]

            with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env=ENV) as proc:
                def ask(line=None, ok=True):
                    if line:
                        print(line, file=proc.stdin, flush=True)
                    reply = json.loads(proc.stdout.readline())
                    assert reply["ok"] == ok, (line, args, reply)
                    return reply

                def refused(text, revision):
                    path.write_text(text)
                    assert ask(f"extend {revision}", False)["revision"] == revision
                    assert ask("call @2")["value"] == (41 if revision == 1 else 45)

                try:
                    assert ask()["revision"] == 1
                    assert ask("handle step")["handle"] == "@1"
                    assert ask("handle main")["handle"] == "@2"
                    assert ask("step @1")["value"] == 1
                    helper = "i32 add(i32 n){return n+2;}"
                    changed = header + helper + first + last.replace("step(40)", "add(40)")
                    for bad in (header + "pub " + helper + first + last,
                                header + helper + last + first,
                                header + "const i32 EXTRA=1;" + helper + first + last,
                                changed.replace("n+2", "false"),
                                changed.replace("i32 step", "pub i32 step"),
                                header + "async i32 job(){return 1;}" + first + last):
                        refused(bad, 1)
                    if graph:
                        dep.write_text(original + helper)
                        refused(changed, 1)
                        dep.write_text(original)
                    path.write_text(changed)
                    ask("extend 0", False)
                    ask("reload 1", False)
                    accepted = ask("extend 1")
                    assert accepted["revision"] == 2 and accepted["semantic_reused"] == 0
                    if machine:
                        assert accepted["native_reused"] == 0
                    assert ask("step @1")["value"] == 2
                    assert ask("call @2")["value"] == 42
                    assert ask("handle add")["handle"] == "@3"
                    assert ask("call @3 1")["value"] == 3
                    more = changed.replace("n+2", "n+5")
                    path.write_text(more)
                    assert ask("reload 2")["revision"] == 3
                    assert ask("call @2")["value"] == 45
                    assert ask("call @3 4")["value"] == 9
                    refused(start, 3)
                    extra = "i32 fail(i32 n){return 8/n;}"
                    text = more.replace(first, extra + first) + "i32 read(){return main();}"
                    path.write_text(text)
                    assert ask("extend 3")["revision"] == 4
                    for number, name in enumerate(("step", "main", "add", "fail", "read"), 1):
                        assert ask("handle " + name)["handle"] == f"@{number}"
                    assert ask("call @5")["value"] == 45
                    trap = ask("call @4 0", False)
                    offset = text.index("8/n")
                    assert (trap["trap"], trap["start"], trap["end"]) == ("T0002", offset, offset+3)
                    ask("call @6", False)
                    assert ask("step @1")["value"] == 3
                    print("quit", file=proc.stdin, flush=True)
                    assert proc.wait(timeout=10) == 0 and not proc.stderr.read()
                finally:
                    if proc.poll() is None:
                        proc.kill()


def exercise(exe, folder, tools):
    source = folder / "hot $ file.c100"
    count = differential(exe, source, tools)
    insert_helpers(exe, source, tools)
    mixed_reload(exe, source, tools)
    shifted_constants(exe, source, tools)
    folded_prefix_reload(exe, source, tools)
    record_symbol_collision(exe, source, tools)
    shifted_records(exe, source, tools)
    record_reload(exe, source, tools)
    stable_dispatch(exe, source, tools)
    heap_calls(exe, source, tools)
    heap_first_edit(exe, source, tools)
    heap_reload(exe, source, tools)
    generic_reload(exe, source, tools)
    map_reload(exe, source, tools)
    stack_loans(exe, source, tools)
    loan_reload(exe, source, tools)
    tagged_callbacks(exe, source, tools)
    for nested in (False, True):
        callback_rows_reload(exe, source, tools, nested=nested)
    tagged_reload(exe, source, tools)
    inline_tag_reload(exe, source, tools)
    borrowed_values(exe, source, tools)
    borrowed_reload(exe, source, tools)
    thin_values(exe, source, tools)
    thin_reload(exe, source, tools)
    named_results(exe, source, tools)
    anonymous_results(exe, source, tools)
    published_effects(exe, source, tools)
    captures(exe, source, tools)
    capture_reload(exe, source, tools)
    live_fp_controls(exe, source, tools)
    floating(exe, source, tools)
    enum_values(exe, source, tools)
    tagged(exe, source, tools)
    records(exe, source, tools)
    nested_records(exe, source, tools)
    sequences(exe, source, tools)
    replace(exe, source, tools)
    failures(exe, source, tools)
    tool_pins(exe, source, tools)
    launch_grants(exe, source, tools)
    trace(exe, source, tools)
    manual_race(exe, source, tools)
    graph_race(exe, folder, tools)
    guarded(exe, source, tools)
    incremental(exe, source, tools)
    project(exe, folder, tools)
    print(f"{exe.name} passed {count} native live fixtures, fuel, rollback and pinned tools")


def main():
    tools = tool_env()
    module = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="native live ") as tmp:
        folder = Path(tmp)
        missing_patch(module, folder, tools)
        publication_faults(module, folder, tools)
        # The shipping launcher uses O0 for every guest object. Also
        # stress optimized initial images and patches in a test compiler.
        flag = b'@native_level = private constant [5 x i8] c"-O=0'
        assert module.count(flag) == 1
        variant = module.replace(flag, flag[:-1]+b"2")
        _, optimized = compile_module(folder, "guest-O2", variant, 0, tools)
        shifted_records(optimized, folder / "guest.c100", tools)
        heap_gate(optimized, folder, tools)
        heap_first_edit(optimized, folder / "guest.c100", tools)
        heap_reload(optimized, folder / "guest.c100", tools)
        borrowed_gate(optimized, folder, tools)
        thin_gate(optimized, folder, tools)
        generic_reload(optimized, folder / "guest.c100", tools)
        map_reload(optimized, folder / "guest.c100", tools)
        loan_reload(optimized, folder / "guest.c100", tools)
        tagged_reload(optimized, folder / "guest.c100", tools)
        borrowed_reload(optimized, folder / "guest.c100", tools)
        thin_reload(optimized, folder / "guest.c100", tools)
        capture_reload(optimized, folder / "guest.c100", tools)
        floating(optimized, folder / "guest.c100", tools)
        enum_values(optimized, folder / "guest.c100", tools)
        sequences(optimized, folder / "guest.c100", tools)
        for level in (0, 2):
            _, exe = compile_module(folder, f"live-O{level}", module, level, tools)
            exercise(exe, folder, tools)
            lld = shutil.which("ld.lld")
            if lld:
                llvm_linker(exe, folder, tools, Path(lld).absolute())
            else:
                print("LLD live tests skipped (ld.lld missing)")


if __name__ == "__main__":
    main()
