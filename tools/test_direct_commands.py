"""Independent test of the command planner from a trusted local release."""
from itertools import permutations, product
from pathlib import Path
import os
import subprocess
import tarfile
import tempfile

BUILD = Path(__file__).resolve().parents[1] / "build"
NAME = "c100-ir-linux-x86_64"


def invoke(planner, data, expected):
    result = subprocess.run([planner], input=data, capture_output=True,
                            env={"PATH": ""}, timeout=10)
    assert result.returncode == expected and not result.stderr, (data, result)
    return result.stdout


def verify(planner):
    runs = 0
    for command in ("check", "lock", "build", "run"):
        for root, pin, debug, printing in product((False, True), repeat=4):
            if command == "lock" and pin:
                continue
            if command in ("check", "lock") and (debug or printing):
                continue
            flags = []
            if root:
                flags.append(["--root", "root"])
            if pin:
                flags.append(["--locked", "pin"])
            if command in ("build", "lock"):
                flags.append(["-o", "out"])
            if command in ("run", "build"):
                flags.append(["--opt", "0" if debug else "2"])
            if printing:
                flags.append(["--print-result"])
            for order in permutations(flags):
                args = [command, "source"] + [arg for pair in order for arg in pair]
                expected = [len(args)]
                for value in ("root", "pin", "out"):
                    expected.append(args.index(value) + 1 if value in args else 0)
                if command == "check":
                    expected.append(2 if pin else 1)
                elif command == "lock":
                    expected.extend([3, 11])
                else:
                    if pin:
                        expected.append(291)
                    expected.extend([4 + int(pin) + 2 * int(printing), 8 if debug else 9,
                                     10, 12 if command == "run" else 11])
                data = ("\0".join(args) + "\0\0").encode()
                actual = invoke(planner, data, 0)
                assert list(map(int, actual.split())) == expected, (args, actual)
                runs += 1
    # Worker selection changes the translation step only. Keep the
    # private graph snapshot for applications and suite review for tests.
    for mode, pin, printed in product(("--threads","--serial"), (False,True), (False,True)):
        for verb in ("build","run","test"):
            if printed and verb=="test":
                continue
            args=[verb,"--project","app",mode,"--opt","2"]
            if pin:
                args.extend(["--locked","pins"])
            if printed:
                args.append("--print-result")
            if verb=="build":
                args.extend(["-o","out"])
            expected=[len(args),3,8 if pin else 0,len(args) if verb=="build" else 0]
            action=294 if mode=="--threads" else 300
            if verb=="test":
                expected.extend([62,action+2+int(pin),9,10,14])
            else:
                expected.extend([61,290,action+1+2*int(printed),9,10,11 if verb=="build" else 12])
            frame=("\0".join(args)+"\0\0").encode()
            assert list(map(int,invoke(planner,frame,0).split()))==expected,args
            for mixed in (mode,"--threads" if mode=="--serial" else "--serial"):
                bad=("\0".join([*args,mixed])+"\0\0").encode()
                assert invoke(planner,bad,2)==b"",args

    # Keep the complete list of obligations ahead of the JSON action.
    head = b"check\0source\0--json\0"
    frame = b"".join(b"--require-cert\0f%d\0cert\0" % i for i in range(32))
    guards = [item for n in range(5,101,3) for item in (47,n,n+1)]
    full = invoke(planner, head + frame + b"\0", 0)
    assert list(map(int, full.split())) == [99, 0, 0, 0, *guards, 164]
    for invalid in (frame + b"--require-cert\0more\0other\0", frame[:-1],
                    frame.replace(b"f31", b"f0"), frame.replace(b"f7", b"bad@pin")):
        assert not invoke(planner, head + invalid + b"\0", 2)
    # Enumeration must replay evidence, check the locked main and
    # only then enumerate the selected function on the same graph.
    args = ["exhaustive", "--project", "app", "probe", "--fuel", "1024",
            "--locked", "pins", "--require-cert", "x", "proof", "--json"]
    frame = ("\0".join(args) + "\0\0").encode()
    assert list(map(int, invoke(planner, frame, 0).split())) == [
        12, 3, 8, 0, 61, 292, 47, 10, 11, 64, 50, 0, 0, 6, 0]
    # Reject missing evidence paths before emitting any project, lock,
    # proof or publication actions. Do not swallow the next graph flag.
    for args in (("check", "src"), ("check", "--project", "dir", "--entry"),
                 ("build", "src", "-o", "out", "--c-api"),
                 ("build", "--project", "dir", "-o", "out"),
                 ("run", "src"), ("live", "src"), ("fuzz", "src", "f"),
                 ("exhaustive", "--project", "dir", "f"),
                 ("watch", "src"), ("serve", "src", "--session", "demo")):
        prefix = ("\0".join([*args, "--require-cert", "f"]) + "\0").encode()
        assert invoke(planner, prefix + b"./--locked\0\0", 0), args
        for flag in (b"--locked", b"--root", b"--json", b"--unknown"):
            assert not invoke(planner, prefix + flag + b"\0\0", 2), args
    # Truncated and surplus data, prefixes, noncanonical levels, empty
    # paths and repeated selectors must never produce usable actions.
    for invalid in (
        b"", b"\0", b"build", b"check\0x\0", b"check\0x\0\0trailer",
        b"check\0x\0\0\0", b"run\0x\0--print-resultz\0\0",
        b"run\0x\0--opt\x0002\0\0", b"build\0x\0-o\0\0\0",
        b"lock\0x\0-o\0out\0--root\0dir\0--root\0other\0\0",
    ):
        assert invoke(planner, invalid, 2) == b"", invalid
    # A complete decimal return value is required. Neither malformed
    # program output nor an out-of-range value can certify a test.
    for raw, code in (
        (b"0\n", 0), (b"256\n", 3), (b"2147483647\n", 3), (b"-2147483648\n", 3),
        (b"", 2), (b"0", 2), (b"-0\n", 2), (b"0\n0\n", 2), (b"0\0\n", 2),
        (b"2147483648\n", 2), (b"-2147483649\n", 2),
    ):
        p = subprocess.run([planner, "--check"], input=raw, capture_output=True,
                           env={"PATH": ""}, timeout=10)
        assert p.returncode == code and not p.stdout and not p.stderr, (raw, p)
    full = invoke(planner, b"test\0" + b"case\0" * 256 + b"\0", 0)
    assert list(map(int, full.split())) == [257, 0, 0, 0, 13, 6, 8, 10, 14, 0, *range(2, 258)]
    print(f"Direct command planner passed {runs} valid orders and invalid framing checks")


def test_batch_protocol(planner):
    """Project results must survive the pipe byte for byte."""
    def check(frame, status=2, output=b""):
        p = subprocess.run([planner, "--interpret"], input=b"\0" + frame, capture_output=True,
                           env={"PATH": ""}, timeout=10)
        assert (p.returncode, p.stdout, p.stderr) == (status, output, b""), (frame[:60], p)

    check(b"R00\n\0000\0", 0)
    check(b"R0-2147483648\n\0000\0", 3, b"Returned -2147483648\n")
    check(b"R14294967295\n\0000\0", 3, b"Returned 4294967295\n")
    check(b"R0\0001\0", 1)
    check(b"R1\000101\0", 101)
    for value in (b"", b"0", b"@0\n", b"-0\n", b"0\n\n", b"0\0\n", b"0\n0\n",
                  b"2147483648\n", b"-2147483649\n"):
        check(b"R0" + value + b"\0000\0")
    for tail in (b"\0000", b"\0000\0x", b"\00000\0", b"\0001\0", b"\000101\0", b"\0003\0"):
        check(b"R00\n" + tail)
    def native(frame, status=2, output=b"c100: missing or invalid test result\n"):
        p = subprocess.run([planner,"--check"],input=b"\0R"+frame,capture_output=True,
                           env={"PATH":""},timeout=10)
        assert (p.returncode,p.stdout,p.stderr)==(status,output,b""),(frame[:60],p)

    native(b"00\n\0000\0",0,b"")
    native(b"0-2147483648\n\0000\0",3,b"Returned -2147483648\n")
    native(b"14294967295\n\0000\0",3,b"Returned 4294967295\n")
    native(b"1\000101\0",101,b"")
    for rc in (1,2,3,127,255):
        native(b"00\n\0%d\0"%rc,2,b"c100: unexpected program status %d\n"%rc)
    for broken in (b"",b"20\n",b"0",b"0@0\n",b"1@0\n",b"00\n\0000",b"00\n\0",
                   b"00\n\0000\0x",b"00\n\0000\0000\0",b"00\n\000101\0",
                   b"00\n\00000\0",b"00\n\000256\0",b"04294967295\n\0000\0",
                   b"14294967296\n\0000\0",b"0-2147483649\n\0000\0"):
        native(broken)
    stamp=b"0000"+b"a"*240+b"\0"
    frame=b"j"+stamp*2
    check(frame+b"0 \0",0,b"1 passed, 0 failed, 0 errors\n")
    check(frame+b"101 \0",1,b"0 passed, 1 failed, 0 errors\n")
    stale=frame.replace(b"0000",b"0304")
    check(stale+b"1 \0",1,b"0 passed, 1 failed, 0 errors\n")
    for bad in (stale,frame.replace(b"a",b"b",1),frame[:-1],frame+stamp,
                frame.replace(b"a",b"z"),b"j"+stamp,frame+b"0 "):
        check(bad+b"0 \0")
    check(b"B0\0", 0, b"PASS")
    check(b"B101\0", 0, b"FAIL (trap)")
    check(b"B255\0", 0, b"ERROR (tool or input)")
    probe=b"0000"+b"a"*128
    other=b"0000"+b"b"*128
    check(b"K3\0"+probe+b"!"+probe+b"\0",0,b"+!+")
    check(b"K256\0"+probe*256+b"\0",0,b"+"*256)
    check(b"k256\0"+(probe*256+b"\0")*2+b"0 "*256+b"\0",0,b"256 passed, 0 failed, 0 errors\n")
    check(b"k2\0"+(probe+b"!\0")*2+b"0 2 \0",2,b"1 passed, 0 failed, 1 errors\n")
    check(b"k2\0"+(probe+other+b"\0")*2+b"1 0 \0",1,b"1 passed, 1 failed, 0 errors\n")
    for bad in (b"K0\0\0", b"K1\0"+probe, b"K257\0"+probe*257+b"\0",
                b"K1\0"+probe+b"\0x", b"K2\0"+probe+b"\0", b"K1\0"+probe[:-1]+b"g\0",
                b"k1\0!\0!\x000 \0", b"k1\0!\0!\x001 \0",
                b"k1\0"+(b"0304"+probe[4:]+b"\0")*2+b"0 \0",
                b"k2\0"+probe+other+b"\0"+other+probe+b"\x000 0 \0",
                b"k1\0"+(probe+b"\0")*2+b"0 0 \0",
                b"k1\0"+(probe+b"\0")*2+b"0 \0x"):
        check(bad)
    check(b"J4\0000 1 3 101 \0", 1, b"1 passed, 3 failed, 0 errors\n")
    check(b"J5\0000 1 3 101 2 \0", 2, b"1 passed, 3 failed, 1 errors\n")
    check(b"J4096\0" + b"0 " * 4096 + b"\0", 0, b"4096 passed, 0 failed, 0 errors\n")
    # A complete matrix receipt identifies each pass and its actual
    # compiler actions. Keep count boundaries independent of tagging.
    vm, debug, opt = b"VM:65 ", b"O0:7 8 10 14 ", b"O2:7 9 10 14 "
    check(b"N1\0" + vm + b"0 " + debug + b"3 " + opt + b"101 \0",
          1, b"1 passed, 2 failed, 0 errors\n")
    check(b"N1\0" + vm + b"0 " + debug + b"1 " + opt + b"2 \0",
          2, b"1 passed, 1 failed, 1 errors\n")

    def passes(n):
        return b"".join(tag + b"0 " * n for tag in (vm, debug, opt))

    check(b"N4096\0" + passes(4096) + b"\0", 0, b"12288 passed, 0 failed, 0 errors\n")
    for invalid in (b"N1\0000 0 0 \0", b"N1\0000 3 101 \0", b"N1\0000 1 2 \0",
                    b"N1\0" + vm + b"0 " + debug + opt + b"0 \0",
                    b"N1\0" + vm + b"0 " + debug + b"0 0 " + opt + b"0 \0",
                    b"N0\0" + passes(0) + b"\0", b"N4097\0" + passes(4097) + b"\0"):
        check(invalid)
    for data in (b"J0\0\0", b"J1\0\0", b"J2\0000 \0", b"J1\0000 0 \0", b"J1\0000 ",
                 b"J1\0000 \0x", b"J1\00000 \0", b"J1\000256 \0", b"B256\0", b"B1\0x"):
        check(data)


def attached_plan(planner,root,raw,*parts,expected=b"",status=None):
    """Run a trusted planner on private descriptors without any PATH helpers."""
    launch='exec "$@"'
    for fd,payload in enumerate(parts,3):
        if payload is None:
            launch+=f' {fd}<&-'
        elif isinstance(payload,bytes):
            (root/f"stream{fd}").write_bytes(payload)
            launch+=f' {fd}<stream{fd}'
        else:
            assert payload=="."
            launch+=f' {fd}<.'
    result=subprocess.run(["/bin/sh","-c",launch,"sh",planner.resolve(),"--lock-project"],
                          env={"PATH":""},cwd=root,input=raw,capture_output=True,timeout=20)
    if status is None:
        status=0 if expected else 2
    assert (result.returncode,result.stdout,result.stderr)==(status,expected,b""),(
        raw[:80],result.returncode,result.stdout[:100],result.stderr[:100])


def schedule_parser(planner):
    """Only a complete framed trace can yield schedule option words."""
    import json

    # Forward an empty script and only the original trial options.
    request=b"schedule\0--project\0root\0--locked\0dir\0task\0--input-hex\0\0--steps\0003\0--save\0file\0\0"
    assert invoke(planner,request,0).split()==b"12 3 5 12 284:7 284:8 284:9 284:10 61 292 193 6 0".split()
    replay_request=b"schedule\0file\0task\0--replay\0sample\0\0"
    assert invoke(planner,replay_request,0).split()==b"5 0 0 0 292 193 3 5".split()

    frame = b"C100-SCHEDULE-1\n"
    maximum = 2**64-1
    event = dict(task=1,slot=2,clock=0,choice=0,nextReady=1,read=0,cancel=0,event="yield")
    base = dict(schema=1,executor=1,revision="r0123456789abcdef",target="x86_64-pc-linux-gnu",
                abi=4,function="race",seed=maximum,budget=10000,fuel=10000000,input="2a",
                schedule=[event],status="complete",steps=1,clock=0)

    def encode(**changes):
        return json.dumps(dict(base,**changes),separators=(",",":")).encode()+b"\n"

    def check(request,expected=None):
        result = subprocess.run([planner,"--editor-symbols"],input=request,capture_output=True,
                                env={"PATH":""},timeout=15)
        assert result.returncode==(2 if expected is None else 0), (request[:512],result.returncode)
        assert not result.stderr and result.stdout==(expected or b""), (request[:512],result.stdout[:100])

    words = f"--seed {maximum} --steps 10000 --input-hex 2a\n".encode()
    trace = encode(value=42)
    check(frame+trace,words)
    check(frame+encode(seed=0,budget=1,input="",value=-2**31),b"--seed 0 --steps 1\n")
    check(frame+encode(value=2**32-1),words)
    check(frame+encode(status="limit"),words)
    for status,number in (("limit",10),("trap",1),("property",3)):
        check(frame+encode(status=status,trap=f"T{number:04}",start=4,end=9),words)
    for label in ("read","yield","await","sleep","complete","trap"):
        check(frame+encode(schedule=[dict(event,event=label,clock=maximum)],value=0),words)
    # Shape and bounds are checked here. The caller must still compare
    # the full regenerated trace to authenticate each event in order.
    check(frame+encode(schedule=[event]*10000,steps=10000,status="limit"),words)
    large = b"ab"*32768
    check(frame+encode(input=large.decode(),value=1),words[:-3]+large+b"\n")
    for request in (trace,frame,frame.replace(b"-1",b"-2")+trace,frame+trace[:-1],
                    frame+trace+b"\0",frame+trace+trace,frame+trace+b" "*2000000,
                    frame+trace.replace(b'"seed":',b'"seed":0,"seed":'),
                    frame+trace.replace(b'"budget":10000',b'"budget":01'),
                    frame+trace.replace(b'"input"',b'"\\u0069nput"'),
                    frame+trace.replace(b"2a",b"\xff\xff"),
                    frame+trace.replace(b'"clock":0',b'"extra":0')):
        check(request)
    mutations = {
        "seed": [-1,True,maximum+1,"0","$(id)"],"budget": [0,10001,1.5,"2"],
        "input": ["2A","f","00 --steps 9","00;id","*","$()","00\0","\n",large.decode()+"00",1],
        "function": ["","-option","bad/path","a;id","x $(id)"],
        "revision": ["r123","r0123456789abcdeG"],"abi": [True],"steps": [10001],
        "clock": [maximum+1],"status": ["unknown"],"value": [2**32,-2**31-1,None],
        "schedule": [[event]*10001,[{}],[dict(event,event="other")],
                     [dict(event,choice=False)],[dict(event,cancel="0")],[dict(event,extra=0)]],
    }
    for key, values in mutations.items():
        for value in values:
            check(frame+encode(**{"value":42,key:value}))
    check(b'["direct-vm-1","failure",100,0,1,0,1]\n',b"failure 100 0 1 0 1")
    # Normalization is separate from argv extraction. Reordering keys
    # and decoding equivalent ASCII escapes must preserve event order.
    def normalize(data,expected=None):
        result = subprocess.run([planner,"--navigation"],input=data,capture_output=True,
                                env={"PATH":""},timeout=15)
        assert result.returncode==(2 if expected is None else 0), (data[:512],result.returncode)
        assert not result.stderr and result.stdout==(expected or b""), (data[:512],result.stdout[:100])

    normalize(frame+trace,trace)
    reordered = json.dumps(json.loads(trace),sort_keys=True,indent=1).encode()
    escaped = (reordered.replace(b'"input"',b'"\\u0069nput"')
               .replace(b'"race"',b'"r\\u0061ce"').replace(b'"2a"',b'"2\\u0061"')
               .replace(b'"slot"',b'"s\\u006cot"'))
    check(frame+escaped)
    normalize(frame+b"\xef\xbb\xbf \r\n"+escaped+b"\t ",trace)
    normalize(frame+reordered.ljust(2000000),trace)
    normalize(frame+reordered.ljust(2000001))
    long_trace = encode(schedule=[event]*10000,steps=10000,status="limit",input=large.decode())
    normalize(frame+long_trace,long_trace)

    # Saves only consume one complete report from the current compiler.
    # Older identities and inconsistent step counts can be compared by
    # replay but cannot be the output of an installed trial.
    def save(payload, status=0, expected=None):
        frame = b"\0T" + str(status).encode() + b"race\0" + payload
        result = subprocess.run([planner, "--interpret"], input=frame, capture_output=True,
                                env={"PATH": ""}, timeout=15)
        assert result.returncode == (2 if expected is None else 0), (payload[:128], result.returncode)
        assert not result.stderr and result.stdout == (expected or b""), result.stdout[:200]

    def report(data, runs=1, reductions=0):
        return f'{{"runs":{runs},"reductions":{reductions},"trace":'.encode() + data[:-1] + b"}\n"

    save(report(trace, 1000), expected=trace)
    save(report(long_trace), 1, long_trace)
    prop = encode(status="property", trap="T0003", start=4, end=9)
    save(report(prop, reductions=3), 1, prop)
    save(report(trace), 1)
    save(report(prop))
    save(report(prop, reductions=81), 1)
    save(report(prop.replace(b"T0003", b"T0002")), 1)
    trapped = encode(status="trap", trap="T0002", start=0, end=10)
    save(report(trapped), 1, trapped)
    save(report(trapped.replace(b"T0002", b"T0010")), 1)
    save(report(trace), 2)
    for bad in (b"", report(trace)[:-2], report(trace) + b"\n", report(trace) + report(trace),
                report(trace) + b"\0", report(trace, 0), report(trace, 1001), report(trace, reductions=1),
                report(trace).replace(b'"trace":', b'"trace":{},"trace":'), report(b"{}\n"),
                report(encode(value=42, schedule=[event, event], steps=2, budget=1))):
        save(bad)
    for key, value in (("function", "other"), ("steps", 2), ("executor", 2), ("schema", 2),
                       ("target", "another"), ("abi", 3), ("input", "ff0")):
        save(report(encode(value=42, **{key: value})))
    for status in ("limit","trap","property"):
        updated = encode(status=status,trap="T0003",start=1,end=2)
        reshuffled = json.dumps(json.loads(updated),sort_keys=True).encode()
        normalize(frame+reshuffled,updated)
    # These values must remain in the JSON for comparison, never
    # replace a replay parameter or make the parser assume equality.
    changed = encode(schema=2,executor=2,abi=3,target="another-triple.0",value=42,
                     schedule=[dict(event,event="read"),event])
    normalize(frame+json.dumps(json.loads(changed),sort_keys=True).encode(),changed)
    check(frame+changed,words)

    # The run path checks the actual task, graph, seed, budget and
    # script independently of the trace producer before publication.
    graph = b'{"schema":1,"revision":"r0123456789abcdef","ok":true,"diagnostics":[]}\n'
    args = b"\0r0race\0"+str(maximum).encode()+b"\00010000\0002A\0"
    request = args+graph+b"\0000\0"+trace+b"\00000+"
    def run_trace(data, expected=2):
        result = subprocess.run([planner, "--interpret"], input=data,
                                capture_output=True, env={"PATH": ""}, timeout=20)
        assert result.returncode==expected and not result.stderr, (data[:512],result)
        assert result.stdout==(trace if expected==0 else b"")

    run_trace(request, 0)
    for invalid in (request[:-1], request+b"+", request[:-3]+b"11+",
                    request.replace(graph,b""), request.replace(b'":true',b'":false'),
                    request.replace(trace,b""), request.replace(trace,trace+trace),
                    request.replace(trace,trace[:-1]), request.replace(trace,trace+b"\0"),
                    request.replace(args,args.replace(b"2A",b"2b")),
                    request.replace(args,args.replace(b"race",b"main"))):
        run_trace(invalid)
    for field,value in (("revision","r1123456789abcdef"),("function","other"),
                        ("seed",0),("budget",3),("input","42"),("steps",3)):
        run_trace(request.replace(trace,encode(value=42,**{field:value})))

    def replay(witness, actual, expected=2, prefix=b"\0P0race\0", separator=b"\0"):
        result = subprocess.run([planner, "--interpret"], input=prefix+witness+separator+actual,
                                capture_output=True, env={"PATH": ""}, timeout=20)
        assert result.returncode == expected and not result.stderr, (result.returncode, result.stderr)
        if expected == 2:
            assert not result.stdout, result.stdout[:200]
        else:
            # Preserve the public report, including the raw trace's final LF.
            truth = b"true" if expected == 0 else b"false"
            assert result.stdout == b'{"reproduced":'+truth+b',"trace":'+actual+b'}\n'

    for valid in (trace, long_trace, prop, trapped, encode(status="limit")):
        replay(valid, valid, 0)
    replay(changed, trace, 1)  # older identities are valid inputs
    replay(trace, changed)     # a new producer must use the current executor
    replay(trace, prop, 1)
    replay(trace, encode(value=43), 1)
    replay(long_trace, long_trace.replace(b'"clock":0}', b'"clock":1}'), 1)
    for broken in (b"", trace[:-1], trace+trace, trace+b"\0", b"{}\n", trace+b"garbage"):
        replay(broken, trace)
        replay(trace, broken)
    for field, value in (("schema", 9), ("executor", 2), ("abi", 0), ("target", "stale"),
                         ("function", "other"), ("steps", 2)):
        stale = encode(value=42, **{field: value})
        replay(stale, trace, 1)
        replay(trace, stale)
    replay(trace, trace, prefix=b"\0P1race\0")
    replay(trace, trace, prefix=b"\0P0\0")
    replay(trace, trace, separator=b"")
    replay(trace, trace, separator=b"\0\0")
    for request in (b"",trace,frame,frame[:-1]+trace,frame+trace+trace,frame+trace+b"\0",
                    frame+trace.replace(b'"seed":',b'"s\\u0065ed":1,"seed":'),
                    frame+trace.replace(b'"task":',b'"task":1,"task":'),
                    frame+trace.replace(b'"task":',b'"t\\u0061sk":1,"task":'),
                    frame+trace.replace(b'"task":',b'"extra":1,"task":'),
                    frame+trace.replace(b'"abi":',b'"unused":4,"abi":'),
                    frame+trace.replace(b'"input"',b'"\\u0000nput"'),
                    frame+trace.replace(b'"input"',b'"\\uD800nput"'),
                    frame+trace.replace(b'"input"',b'"\\u00;;nput"'),
                    frame+trace.replace(b'"input"',b'"i\xffput"'),
                    frame+trace.replace(b'"slot":2,',b""),
                    frame+trace.replace(b'"slot":2,',b'"slot":2,,'),
                    frame+trace.replace(b'"slot":2,',b'"slot":{"a":3},'),
                    frame+trace.replace(b'"event":"yield"',b'"event":"yield",'),
                    frame+trace.replace(b'}]',b'},]'),
                    frame+trace.replace(b"}\n",b",}"),
                    frame+b'["direct-vm-1","failure",100,0,1,0,1]\n'):
        normalize(request)
    for key, values in mutations.items():
        for value in values:
            normalize(frame+encode(**{"value":42,key:value}))
    for n in range(0,len(trace)-1,11):
        normalize(frame+trace[:n])
    for n in range(0,len(trace),11):
        normalize(frame+trace[:n]+b"\0"+trace[n:])
    # Attached replay normalizes once. Its first line is bound to the
    # compact witness consumed by the final comparison, even on mismatch.
    with tempfile.TemporaryDirectory() as temp:
        def attached(*args,**kwargs):
            attached_plan(planner,Path(temp),*args,**kwargs)
        prefix=b"\0P0race\0"
        packet=words+trace
        attached(b"\0n",escaped,expected=packet)
        attached(b"\0n",reordered.ljust(2000000),expected=packet)
        for bad in (None,".",trace+b"\0",reordered.ljust(2000001),trace*2):
            attached(b"\0n",bad)
        attached(b"\0T0race\0",report(trace),b"",expected=trace)
        attached(b"\0T1race\0",report(long_trace),b"",expected=long_trace)
        attached(b"\0T1race\0",b"",b"E0400 at [0,1)\n",status=3,expected=b"E0400 at [0,1)\n")
        attached(b"\0T0race\0",report(trace),b"unexpected",status=4,expected=b"unexpected")
        attached(b"\0T1race\0",report(prop),b"unexpected",status=4,expected=b"unexpected")
        attached(prefix,trace,b"",packet,expected=b'{"reproduced":true,"trace":'+trace+b'}\n')
        attached(prefix,prop,b"",packet,status=1,expected=b'{"reproduced":false,"trace":'+prop+b'}\n')
        for bad in (None,".",packet[:-1],packet+b"\0",packet.replace(b"--seed",b"--blah"),
                    packet.replace(b"10000",b"1000",1),packet.replace(b"2a",b"2b",1),
                    packet.replace(str(maximum).encode(),b"0",1),words+b"\n"+trace):
            attached(prefix,trace,b"",bad)
        attached(prefix,trace,b"x",packet,status=4,expected=b"x")
        attached(prefix,trace+b"\0",b"",packet)

    def trial(payload,tail,expected=2):
        result=subprocess.run([planner,"--interpret"],input=b"\0t0race\0"+payload+tail,
                              env={"PATH":""},capture_output=True,timeout=20)
        assert result.returncode==expected and not result.stderr
        assert result.stdout==(payload if expected!=2 else b"")
    trial(report(trace),b"\00000+",0)
    trial(report(long_trace),b"\00010+",1)
    trial(b"",b"\00011+",1)
    for tail in (b"\00000",b"\00000+x",b"\00010+",b"\00001+",b"\00000+\00000+"):
        trial(report(trace),tail)
    print("Schedule witness parser passed canonical, boundary, isolation and injection checks")


def task_plans(planner):
    # Require exact positions even when paths and data resemble shell
    # syntax. A file or descriptor is a launch argument only for run.
    total = 0
    for cmd, mode, pin, level in product(("build", "run"), ("file", "root", "project"),
                                         (False, True), ("0", "2")):
        project = mode == "project"
        for source, key, value in (
            (0, "", ""), (13, "--input-hex", "Ff00"), (13, "--input-hex", ""),
            (14, "--stdin", ""), (15, "--input-file", "a $file\n'"),
            (16, "--input-tcp", "2147483647"),
        ):
            printing = source in (0, 13) and level == "2"
            flags = [["--async", "_entry2"], ["--opt", level]]
            if cmd == "build":
                flags.append(["-o", "out"])
            if mode == "root":
                flags.append(["--root", "root"])
            if pin:
                flags.append(["--locked", "pin"])
            if printing:
                flags.append(["--print-result"])
            has_arg = source == 13 or (source >= 15 and cmd == "run")
            if key:
                flags.append([key, value] if has_arg else [key])
            for order in (flags, reversed(flags)):
                args = [cmd, "--project", "root"] if project else [cmd, "src"]
                args += [v for pair in order for v in pair]
                # Project builds and runs create a private lock even without --locked.
                pinned = pin or project
                plan = [len(args), *(args.index(w)+1 if w in args else 0
                                     for w in ("root", "pin", "out")),
                        f"23:{args.index('_entry2')+1}",
                        *([f"{source}:{args.index(value)+1 if has_arg else 0}"] if source else []),
                        *([61, 290] if project else [291] if pin else []),
                        4+int(pinned)+2*int(printing), 8 if level == "0" else 9,
                        10, 11 if cmd == "build" else 12]
                data = ("\0".join(args)+"\0\0").encode()
                assert invoke(planner, data, 0).split() == [str(v).encode() for v in plan], args
                total += 1
    for args in (
        ["run", "x", "--input-hex", "23"], ["build", "x", "--stdin", "-o", "out"],
        ["check", "x", "--async", "go"],
        ["test", "--async", "go"], ["test", "x", "--input-hex", ""],
        *(["test", "x", "--async", "go", *flags] for flags in (
            ["--async", "again"], ["--stdin"], ["--input-file", "path"],
            ["--input-tcp", "3"], ["--input-hex", "aa", "--input-hex", ""],
            ["--input-hex", "f"], ["--input-hex", "00"*32769],
        )),
        ["build", "x", "-o", "out", "--input-file", "path", "--async", "go"],
        ["build", "--project", "p", "--async", "go", "--input-file", "path", "-o", "out"],
        ["build", "--project", "p", "--async", "go", "--input-tcp", "3", "-o", "out"],
        ["build", "--project", "p", "--async", "go", "--input-tcp", "--print-result", "-o", "out"],
        ["run", "--project", "p", "--stdin"],
        *([cmd, "--project", "p", "--async", "go", "--stdin"]
          for cmd in ("interpret", "test", "emit-llvm")),
        ["build", "x", "--async", "go", "--c-api", "-o", "out"],
        ["build", "x", "--c-api", "-o", "out", "--async", "go"],
        *(["run", "x", "--async", name] for name in ("", "2", "x;y", "--stdin", "x y")),
        *(["run", *origin, "--async", "go", *flags]
          for origin in (["x"], ["--project", "root"]) for flags in (
            ["--async", "go"], ["--input-file"], ["--input-file", "--stdin"],
            ["--input-tcp"], ["--input-hex"], ["--input-hex", "A"],
            ["--input-hex", "00"*32769], ["--input-hex", "Q1"],
            ["--input-hex", "ab", "--input-hex", "ab"],
            ["--stdin", "--stdin"], ["--input-file", "x", "--stdin"],
            ["--stdin", "--print-result"], ["--input-tcp", "3", "--print-result"],
            ["--input-file", "x", "--print-result"], ["--input-hex", "", "--stdin"],
        )),
        *(["run", *origin, "--input-tcp", fd, "--async", "go"]
          for origin in (["x"], ["--project", "root"])
          for fd in ("0", "1", "2", "03", "+3", "-4", " 3", "3x", "2147483648", "9"*100)),
    ):
        data = ("\0".join(args)+"\0\0").encode()
        assert invoke(planner, data, 2) == b"", args
    print(f"Async planner passed {total} plans plus malformed options and bounds")


def input_selectors(folder):
    """A slot always refers to the original argv, even after appending exports."""
    import shutil
    planner = folder / "bin/c100-plan"
    for raw, expected in (
        ("lock --project root --entry --async job -o pins", "8 3 0 8 68:6 66 68 237"),
        ("lock --project root --entry --threads --async job -o pins", "9 3 0 9 298:0 68:7 66 68 237"),
        ("build src --threads-record --async job -o out", "7 0 0 7 324:0 23:5 291 295 8 10 11"),
        ("build src --root lib --async job --threads-replay --locked pin --opt 2 -o out",
         "13 4 9 13 325:0 23:6 291 295 9 10 11"),
        ("run src --threads --async job --stdin", "6 0 0 0 298:0 23:5 14:0 291 295 8 10 12"),
        ("build --project app --threads --async job --locked pins -o out",
         "10 3 8 10 298:0 23:6 61 290 295 8 10 11"),
        ("lock --project root --entry --freestanding --target aarch64-linux-gnu --verify pins",
         "9 3 9 0 273:0 68 237"),
        ("prove --project root --entry --async job --certify half --strict --proof-cache cache -o art --json",
         "14 3 0 13 23:6 236:0 72:11 39:8 61 39 11 41"),
        ("prove --project root --entry --async job --strict --json", "8 3 0 0 157:6 157 1"),
        ("replay-proof --project root --entry half art --async job --json", "9 3 0 0 23:8 39:5 40:6 61 40"),
        ("build --project root --cache cache --locked pins --threads --require-cert half art -o out",
         "13 3 7 13 182:5 61 290 47 10 11 295 8 10 11"),
        ("build test --serial --cache cache --print-result -o out", "8 0 0 8 182:5 290 303 8 10 11"),
        ("build --project root --cache cache --locked pins --require-cert half art -o out",
         "12 3 7 12 182:5 61 290 47 9 10 5 8 10 11"),
        ("check --project root --entry --c-api --export hi --export there --c-declarations reviewed",
         "11 3 0 0 150:7 150:9 268:11 61 15 140 16 17 142"),
        ("run --project root --require-cert half cert", "6 3 0 0 61 291 47 5 6 5 8 10 12"),
        ("check app --require-cert half cert", "5 0 0 0 290 47 4 5 2"),
        ("run app --c-imports bridge", "4 0 0 0 128:4 293 128 8 129 12"),
        ("run app --c-object obj", "4 0 0 0 127:4 128 8 129 12"),
        ("run app --c-object obj --locked pin", "6 0 6 0 127:4 293 128 8 129 12"),
        ("fuzz app probe", "3 0 0 0 49 0 0 0 0"),
        ("fuzz --project root probe", "4 3 0 0 61 292 49 0 0 0 0"),
        ("schedule --project root goal", "4 3 0 0 61 193 4 0"),
        ("schedule --project root goal --replay file", "6 3 0 0 61 292 193 4 6"),
        ("test --async go --input-hex ff input", "6 0 0 0 23:3 13:5 13 6 8 10 14 0 6"),
        ("run src --trace --steps 7 --seed 2 --async race --input-hex 2a",
         "11 0 0 0 23:9 13:11 36:7 286:5 285"),
        ("run --project root --trace --steps 7 --seed 2 --async race --input-hex ff --locked pins",
         "14 3 14 0 23:10 13:12 36:8 286:6 61 285"),
        ("run --project root --async race --trace", "6 3 0 0 23:5 61 285"),
        ("test x --locked pin", "4 0 4 0 13 65 0 2"),
        ("test --root lib --locked pin --opt 2 --async go --input-hex ff -- x",
         "13 3 5 0 23:9 13:11 13 7 9 10 14 0 13"),
    ):
        data = ("\0".join(raw.split())+"\0\0").encode()
        assert invoke(planner, data, 0).split() == expected.encode().split(), raw

    # Fault the private planner reply and verify no child gains access
    # to the source, including when asked for a just-appended argument.
    proxy = folder / "slot checks"
    proxy.mkdir()
    shutil.copy2(folder / "bin/c100", proxy / "c100")
    (proxy / "app").write_text("module app; i32 main(){return 0;}")
    for tool, script in (("c100-plan", 'printf "2 0 0 0 %s " "$FIELDS"'),
                         ("c100-ir", ": > invoked")):
        path = proxy / tool
        path.write_text("#!/bin/sh\n" + script + "\n")
        path.chmod(0o700)
    for fields in ("150:2 23:3 1", "23:0 1", "13: 1", "127:-1 1", "23:02 1",
                   "150:2:2 1", "44:2 1", "999:1 1", "23:2", "45:2 1", "36:0 1", "272:0 1",
                   "47 1 2 2", "5 8 10 12", "7 9 10 11", "291", "294 5 8 10 12", "298:0 1",
                   "298:0 23:2 294 8 10 12", "298:0 23:2 295 8 10 12",
                   "324:0 23:2 295 8 10 11", "325:0 23:2 291 295 9 10 12",
                   "324:0 325:0 23:2 291 295 9 10 11"):
        proc = subprocess.run([proxy / "c100", "check", "app"], cwd=proxy,
                              env={"PATH": "", "FIELDS": fields}, capture_output=True, timeout=5)
        assert proc.returncode == 2 and not proc.stdout and not (proxy / "invoked").exists(), (fields, proc)

    (proxy / "c100-plan").write_text('#!/bin/sh\nprintf "7 0 0 7 %s " "$FIELDS"\n')
    for fields in ("324:0 23:5 23:5", "325:0 23:5 14:0", "36:1 324:0 23:5", "325:0 23:5 68:5"):
        proc = subprocess.run([proxy/"c100", "build", "app", "--threads-record", "--async", "run", "-o", "out"],
                              cwd=proxy, env={"PATH": "", "FIELDS": fields+" 291 295 8 10 11"},
                              capture_output=True, timeout=5)
        assert proc.returncode == 2 and b"invalid CPU trace selectors" in proc.stderr, (fields, proc)
        assert not proc.stdout and not (proxy/"invoked").exists() and not (proxy/"out").exists()


def exercise_tasks(folder):
    import json
    import test_tcp

    cli = folder / "bin/c100"
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/clang")
    src = folder / "async $reader.c100"
    root = folder / "local tasks"
    root.mkdir()
    helper = root / "reader.c100"
    helper.write_text("""module reader;
pub async i32 receive(){
    match(await read_byte()){
        None=>{return -1;}
        Some(n)=>{return cast<i32>(n);}
    }
}""")
    src.write_text("""module work; import reader;
async i32 answer(){
    scope {
        auto t=spawn reader.receive();
        await yield_now();
        request_cancel(t);
        #check(await t==-1);
    }
    return await reader.receive();
}
async u32 high(){return 4294967295;}
async i32 trap(){await yield_now();return 1/0;}
#pure u32 midpoint(u32 a,u32 b) #requires(a<=b)
    #ensures(a<=result && result<=b){return a+(b-a)/2;}
""")
    pin = folder / "async.lock"
    app = folder / "reader"
    data = folder / "byte $file\n'$(false)"
    data.write_bytes(b"*")
    graph = [src, "--root", root, "--locked", pin]
    task = [*graph, "--async", "answer"]

    def run(*args, status=0, stdin=b"", expected=b"", **kwargs):
        p = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True,
                           input=stdin, timeout=30, **kwargs)
        assert (p.returncode, p.stdout) == (status, expected), (args, p)
        assert not list(folder.glob(".c100.*")), args
        return p.stderr

    run("lock", src, "--root", root, "-o", pin)
    # Emission selects the same task, including its scripted input, with
    # no optimizer, linker or runtime input provider available.
    (root / "main.c100").write_bytes(src.read_bytes())
    pins = folder / "task pins"
    project = ["--project", root]
    chosen = ["--async", "answer"]
    env_empty = dict(env, PATH="")
    badpins = folder / "failed task pins"
    assert b"E0400" in run("lock", *project, "--entry", "--async", "missing",
                            "-o", badpins, status=1)
    assert not badpins.exists()
    run("lock", *project, *chosen, "--entry", "-o", pins)
    assert (pins / "main.c100.lock").read_bytes() == pin.read_bytes()
    locked = [*project, "--locked", pins]
    selected = [*locked, *chosen]
    for args, value in [
        (["lock", *project, "--entry", *chosen, "--verify", pins], b""),
        (["check", *locked, "--entry", *chosen], b""),
        (["interpret", *selected, "--input-hex", "2A"], b"42\n"),
        (["interpret", *selected, "--input-hex", ""], b"-1\n"),
        (["interpret", *project, "--async", "high"], b"4294967295\n"),
    ]:
        p = subprocess.run([cli, *args], env=env_empty, capture_output=True, timeout=15)
        assert (p.returncode, p.stdout, p.stderr) == (0, value, b""), (args, p)
    assert b"E0400" in run("lock", *project, "--entry", "--async", "absent",
                            "--verify", pins, status=1)
    assert b"E0400" in run("check", *locked, "--entry", "--async", "absent", status=1)
    assert b"T0002" in run("interpret", *locked, "--async", "trap", status=101)
    def report(args, code=None):
        p = subprocess.run([cli, "check", *args, "--entry", "--json"], env=env_empty,
                           capture_output=True, timeout=15)
        assert p.returncode == int(bool(code)) and not p.stderr, p
        body = json.loads(p.stdout)
        assert body["ok"] == (code is None), body
        assert [d["code"] for d in body["diagnostics"]] == ([code] if code else []), body
        return body
    assert report(selected) == report([*project, *chosen])
    assert report(selected)["revision"] == report([*project, "--async", "high"])["revision"]
    report([*locked, "--async", "absent"], "E0400")
    report([*project, "--async", "receive"], "E0400")
    for form in (["X"], ["X", "bad.name"], ["X", "1name"], ["X", "answer", "extra"]):
        p = subprocess.run([folder/"bin/c100-ir", "--check-json", form[0], "main.c100",
                            "root", "std", *form[1:]], input=src.read_bytes(), env=env_empty,
                           capture_output=True, timeout=15)
        assert p.returncode == 2 and not p.stdout, p
    product = folder / "task product"
    for opt in ("0", "2"):
        run("run", *project, *chosen, "--opt", opt, "--input-hex", "2a",
            "--print-result", expected=b"42\n")
        run("build", *project, *chosen, "--input-hex", "2a", "--opt", opt, "-o", product)
        assert subprocess.run([product], timeout=15).returncode == 42
        run("build", *selected, "--print-result", "--input-hex", "2a",
            "--opt", opt, "-o", product)
        p = subprocess.run([product], timeout=15, capture_output=True)
        assert (p.returncode, p.stdout, p.stderr) == (0, b"42\n", b""), p
    evidence = folder / "midpoint proof"
    require = ["--require-cert", "midpoint@ordered-quotient-v1", evidence]
    run("prove", root / "main.c100", "--root", root, "--certify", "midpoint", "-o", evidence)
    def guarded_json(status):
        p = subprocess.run([cli, "check", *selected, "--entry", "--json", *require],
                           env=env, capture_output=True, timeout=15)
        assert p.returncode == status and not p.stderr, p
        return json.loads(p.stdout)
    assert guarded_json(0)["certificate"] == "checked"
    run("build", *selected, *require, "--input-hex", "2a", "-o", product)
    assert subprocess.run([product], timeout=15).returncode == 42
    prior = product.read_bytes()
    evidence.write_bytes(evidence.read_bytes() + b"forged")
    assert guarded_json(1)["diagnostics"][0]["code"] == "E0700"
    assert b"E0700" in run("build", *selected, *require, "-o", product, status=1)
    assert b"E0700" in run("build", *selected, *require, "--input-tcp", "-o", product, status=1)
    with test_tcp.connection() as (reader, writer):
        fd = reader.fileno()
        writer.sendall(b"*")
        assert b"E0700" in run("run", *selected, *require, "--input-tcp", str(fd),
                                pass_fds=(fd,), status=1)
        reader.settimeout(1)
        assert reader.recv(1) == b"*"
    assert product.read_bytes() == prior
    for args in (["build", *selected, "--cache", root, "-o", product],
                 ["lock", *project, *chosen, "-o", badpins],
                 ["lock", *project, "--entry", "--c-api", *chosen, "-o", badpins],
                 ["check", *selected], ["check", *selected, "--entry", "--input-hex", ""],
                 ["run", *selected, "--stdin", "--print-result"], ["interpret", *selected, "--input-hex", "x"],
                 ["build", *selected, "--c-api", "-o", badpins],
                 ["run", *project, "--input-hex", "2a"]):
        run(*args, status=2)
    assert not badpins.exists() and prior == product.read_bytes()

    def inspect(*args, status=0):
        p = subprocess.run([cli, *args], env={"PATH": ""}, input=b"",
                           capture_output=True, timeout=15)
        assert p.returncode == status, (args, p.stderr[:160])
        if status:
            assert not p.stdout and p.stderr
            return p.stderr
        assert not p.stderr and b"@task_switch" in p.stdout
        return p.stdout

    for flags in ([], ["--print-result"]):
        modes = ["--async", "answer", *flags]
        for script in ("", "2A"):
            options = ["--input-hex", script]
            unit = inspect("emit-llvm", *graph, *options, *modes)
            assert unit == inspect("llvm", src, *modes, "--root", root, *options)
            assert unit == inspect("llvm", "--project", root, *modes, "--locked", pins, *options)
            if not script:
                assert unit == inspect("emit-llvm", "--project", root, *modes)
                empty = unit
            else:
                assert empty != unit
    assert b"E0400" in inspect("llvm", *graph, "--async", "absent", status=1)
    for args in (["--input-hex", "00"], ["--async", "bad.name"], ["--async", "answer"]*2,
                 ["--async", "answer", "--input-hex", "12"]*2, ["--async", "answer", "--stdin"],
                 ["--async", "answer", "--input-hex", "x0"], ["--async", "answer", "--c-api"],
                 ["--transform", "--async", "answer"], ["--async", "answer", "--input-hex", "0"]):
        inspect("llvm", src, *args, status=2)
        inspect("emit-llvm", "--project", root, *args, status=2)
    run("run", *graph, "--async", "high", "--print-result", expected=b"4294967295\n")
    for opt in ("0", "2"):
        # Each test must start a fresh scheduler with its own script.
        log = run("test", src, "--input-hex", "00", "--root", root,
                  "--async", "answer", "--opt", opt, "--", src,
                  expected=b"2 passed, 0 failed, 0 errors\n")
        assert log.count(b" --async answer\n") == log.count(b"PASS ") == 2
        run("run", *task, "--opt", opt, "--input-hex", "2A", "--print-result", expected=b"42\n")
        for location in (task, selected):
            run("run", *location, "--opt", opt, "--stdin", stdin=b"*", status=42)
            run("run", *location, "--opt", opt, "--input-file", data, status=42)
            run("build", *location, "--opt", opt, "--input-file", "-o", app)
            assert subprocess.run([app, data], timeout=10).returncode == 42
            with test_tcp.connection() as (reader, writer):
                fd = reader.fileno()
                writer.sendall(b"*")
                run("run", *location, "--opt", opt, "--input-tcp", str(fd),
                    pass_fds=(fd,), status=42)
            run("build", *location, "--opt", opt, "--input-tcp", "-o", app)
            test_tcp.transfer([app], b"*", 42, close=False)
            if location is task:
                from_file = app.read_bytes()
            else:
                assert app.read_bytes() == from_file
        run("build", *project, *chosen, "--opt", opt, "--stdin", "-o", app)
        assert subprocess.run([app], input=b"*", timeout=10).returncode == 42
    for selector, diagnostic in (("answer", b"Returned -1"), ("high", b"Returned 4294967295"),
                                 ("trap", b"T0002"), ("absent", b"E0400")):
        assert diagnostic in run("test", "--async", selector, src, "--root", root,
                                 status=1, expected=b"0 passed, 1 failed, 0 errors\n")
    assert b"Returned -1" in run("test", src, "--root", root, "--async", "answer",
                                 "--input-hex", "", status=1, expected=b"0 passed, 1 failed, 0 errors\n")
    for location in (task, selected):
        assert b"TCP" in run("run", *location, "--input-tcp", "2147483647", status=2)
        assert b"regular input file" in run("run", *location, "--input-file", root, status=2)
    run("run", *task, "--input-hex", "", "--print-result", expected=b"-1\n")
    run("run", *task, "--input-hex", "2a"+"00"*32767, status=42)
    assert b"T0002" in run("run", *graph, "--async", "trap", status=101)
    # A stale lock, an invalid entry or an invalid flag must not reach
    # the lowering tools or replace the existing output.
    before = app.read_bytes()
    env["C100_LLC"] = "/missing/llc"
    assert b"E0400" in run("build", *graph, "--async", "absent", "-o", app, status=1)
    assert b"c100 run" in run("build", *task, "--input-hex", "1", "-o", app, status=2)
    helper.write_text(helper.read_text()+"\n")
    assert b"E0304" in run("build", *task, "-o", app, status=1)
    for args in (["build", *selected, "-o", product], ["run", *selected],
                 ["build", *selected, "--input-file", "-o", product],
                 ["run", *selected, "--input-tcp", "3"],
                 ["check", *selected, "--entry"], ["interpret", *selected],
                 ["lock", *project, "--entry", *chosen, "--verify", pins]):
        assert b"E0304" in run(*args, status=1), args
    report(selected, "E0304")
    helper.write_text("module reader; pub async i32 receive(){return missing;}")
    rejected = report([*project, *chosen], "E0301")["diagnostics"][0]
    assert Path(rejected["file"]) == helper
    assert helper.read_bytes()[rejected["start"]:rejected["end"]] == b"missing", rejected
    assert prior == product.read_bytes()
    assert b"E0304" in inspect("llvm", *task, status=1)
    assert b"E0304" in inspect("emit-llvm", "--project", root, "--locked", pins,
                               "--async", "answer", status=1)
    assert app.read_bytes() == before
    print("Async CLI passed locked projects, input modes, cancellation, traps and rollback")


def test_case_modes(folder):
    """Only test plans request a budget. Ordinary programs remain unrestricted."""
    engine = folder / "bin/c100-ir"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        root = Path(temp)
        entry = root/"main.c100"
        pin = root/"main.lock"
        entry.write_text("module fixture; i32 main(){return 0;} async u32 check(){return 0;}")
        env = {"PATH": ""}
        with pin.open("wb") as out:
            subprocess.run(["/bin/sh", "-c", 'exec "$1" --lock-project <"$2" 3<"$3" 4<"$4"',
                            "lock", engine, entry, root, folder], env=env, check=True, stdout=out)

        def invoke(*args, status=0):
            result = subprocess.run(["/bin/sh", "-c",
                'exec 0<"$1" 3<"$2" 4<"$3" 5<"$4"; shift 4; exec "$@"',
                "test", entry, root, folder, pin, engine, *args], env=env,
                capture_output=True, timeout=10)
            assert result.returncode == status, (args, result.stderr[:200], result.returncode)
            return result.stdout

        for suffix in ("", "-locked"):
            mode = "--project"+suffix
            task = ["--async", "check"]
            script = ["--input-hex", ""]
            for args in ([mode+"-print-result"], [mode,*task,"--print-result"],
                         [mode,*task,*script,"--print-result"]):
                assert b"c100_fixture" not in invoke(*args)
                assert b"callq c100_fixture" in invoke("--test-case", *args)
            for args in (["--interpret-project"+suffix],["--eval-project"+suffix,*task,*script]):
                assert invoke("--test-case",*args) == invoke(*args) == b"0\n"
        for invalid in ([], ["--compiler"], ["--test-case"], ["--print-result"], ["--live", "x"],
                        ["--project"], ["--project", "--async", "check", "--stdin"],
                        ["--project", "--async", "check", "--print-result", "extra"],
                        ["--interpret-project", "extra"], ["--eval-project", "main"]):
            assert not invoke("--test-case", *invalid, status=2)


def exercise_programs(folder):
    cli = folder / "bin/c100"
    env = dict(os.environ, TMPDIR=str(folder))
    library = folder / "no-main.c100"
    library.write_text("module lib;pub i32 inc(i32 n){return n+1;}")
    output = folder / "missing-entry"
    for words in (["build", library, "-o", output], ["run", library]):
        p = subprocess.run([cli, *words], env=env, capture_output=True, timeout=10)
        assert p.returncode == 1 and not p.stdout and b"E0301" in p.stderr, p
    assert not output.exists()
    good = 'valid $entry.c100'
    (folder / good).write_text('module ok; i32 main(){return 0;}')
    (folder / '-return').write_text('module result_test; i32 main(){return 256;}')
    trap = 'module trap; i32 main(){#check(false);return 0;}'
    (folder / 'trap').write_text(trap)
    bad = 'module bad; i32 main(){return false;}'
    (folder / 'bad').write_text(bad)
    # Each root needs a separate import base unless --root overrides it.
    for name, answer in [('left', 41), ('right', 42)]:
        directory = folder / name
        directory.mkdir()
        (directory / 'helper.c100').write_text(
            f'module helper; pub i32 answer(){{return {answer};}}')
        (directory / 'test.c100').write_text(
            f'module entry; import helper; i32 main(){{return helper.answer()-{answer};}}')

    def batch(*args, status=0, **overrides):
        result = subprocess.run([cli, "test", *args], cwd=folder, capture_output=True,
                                env={**env, **overrides}, timeout=60)
        assert result.returncode == status, (args, result)
        assert not list(folder.glob('.c100.*')), args
        return result.stdout, result.stderr

    for level in ("0", "2"):
        out, err = batch('left/test.c100', '--opt', level, 'right/test.c100')
        assert out == b'2 passed, 0 failed, 0 errors\n'
        assert err.count(b'PASS ') == 2
        out, err = batch('left/test.c100', '--root', 'right', status=1)
        assert b'Returned 1\n' in err
        out, err = batch(good, '--opt', level, 'trap', 'bad', '--', '-return', good, status=1)
        assert out == b'2 passed, 3 failed, 0 errors\n'
        t = trap.index('#check')
        b = bad.index('false')
        assert err.decode() == (
            f'TEST {good}\nPASS {good}\n'
            f'TEST trap\nT0003 at [{t},{t+14})\nFAIL (trap) trap\n'
            f'TEST bad\nE0400 at [{b},{b+5})\nFAIL (source) bad\n'
            f'TEST -return\nReturned 256\nFAIL (result) -return\n'
            f'TEST {good}\nPASS {good}\n'
        ), err

    out, err = batch('trap', 'missing', good, status=2)
    assert out == b'1 passed, 1 failed, 1 errors\n'
    assert b'ERROR (tool or input) missing' in err
    # A late edit to the first entry during the second link must
    # invalidate the entire list. A replacement can keep every byte.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        linker=Path(tmp)/"change"
        linker.write_text("""#!/bin/sh
set -eu
"$REAL" "$@"
if [ -e "$0.second" ]; then
    if [ "$METHOD" = replace ]; then
        cp -- "$EDIT" "$0.copy"
        mv -- "$0.copy" "$EDIT"
    else
        printf ' ' >> "$EDIT"
    fi
    rm "$0.second"
else
    : > "$0.second"
fi
""")
        linker.chmod(0o700)
        for method, name in (("append","helper.c100"), ("append","test.c100"), ("replace","test.c100")):
            target=folder/"left"/name
            original=target.read_bytes()
            out,err=batch('left/test.c100',good,status=2,C100_LD=linker,
                          REAL=os.environ.get("C100_LD","ld"),METHOD=method,EDIT=target)
            assert not out and err.count(b"PASS ")==2 and not Path(str(linker)+".second").exists(),err
            assert b"changed file inputs" in err
            target.write_bytes(original)
    for tool in ('C100_LLC', 'C100_LD'):
        out, err = batch(good, status=2, **{tool: 'false'})
        assert out == b'0 passed, 0 failed, 1 errors\n'
        assert b'ERROR (tool or input)' in err
    # A controlled backend supplies invalid program responses to the
    # real test launcher. A leading @ from the program cannot opt into
    # task results, and no program output is reread through cat.
    import shutil
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tools = Path(tmp)
        for name in ("mktemp","rm","cp"):
            (tools/name).symlink_to(shutil.which(name))
        for name,body in (("llc",'printf x > "$4"'),
                          ("ld",'while [ "$1" != -o ]; do shift; done; cp "$FIXTURE" "$2"'),
                          ("case",r'printf "%b" "$VALUE"; exit "$STATUS"')):
            script = tools/name
            script.write_text("#!/bin/sh\nset -eu\n"+body+"\n")
            script.chmod(0o700)
        fake = dict(C100_LLC=str(tools/"llc"),C100_LD=str(tools/"ld"),
                    PATH=str(tools),FIXTURE=str(tools/"case"))
        for value,rc in ((r"@0\n",0),(r"@4294967295\n",0),(r"0\n\0000\000",0),
                         ("",0),(r"0\n",1),(r"0\n",101),("",3)):
            out,err = batch(good,status=2,VALUE=value,STATUS=str(rc),**fake)
            assert out==b"0 passed, 0 failed, 1 errors\n" and b"ERROR (tool or input)" in err
            assert b"Returned " not in err and b"FAIL (" not in err and b"PASS " not in err
        task = tools/"task.c100"
        task.write_text("module answer; async u32 high(){return 4294967295;}")
        out,err = batch(task,"--async","high",status=1,VALUE=r"4294967295\n",STATUS="0",**fake)
        assert out==b"0 passed, 1 failed, 0 errors\n" and b"Returned 4294967295\n" in err
    for args in (['--'], ['--root', '.'], [good, '--opt', '1'], [good, '--opt', '2', '--opt', '0'],
                 [good, '--locked'], [good, '-o', 'out'], [good, '--root', ''],
                 [good, '--unknown'], [good, '--async', '1bad'], [good, '--async', 'go', '--stdin'],
                 [good, '--input-hex', 'ff'], [good] * 257):
        out, err = batch(*args, status=2)
        assert not out and b'TEST ' not in err and b'c100 test' in err
    print("Standalone tests passed case ordering, imports, full results, traps and cleanup")


def session_derivation(folder,zero):
    """Compare proof-guarded edits without supplying a certificate file."""
    import json
    import time
    import uuid
    from test_seed_native import tool_env
    cli=folder/"bin/c100"
    name="derive-"+uuid.uuid4().hex
    tools=tool_env()
    native=("--native",tools["C100_LLC"],tools["C100_LD"])
    offline=dict(PATH="",C100_LLC="/missing",C100_LD="/missing")
    text=(BUILD.parent/"examples/midpoint.c100").read_text()
    guard=("--derive-cert","midpoint@ordered-quotient-v1")
    def active(revision):
        return dict(function="midpoint",requiredRule="ordered-quotient-v1",evidence="derived",
                    revision=revision,scope="typed-ast",status="checked")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        root=Path(tmp)
        app=root/"main.c100"
        project=("--project",root)
        def trial(tool,source,options,interactive=False):
            def client(*args):
                if interactive:
                    p.stdin.write((" ".join(args)+"\n").encode())
                    p.stdin.flush()
                    return json.loads(p.stdout.readline())
                response=subprocess.run([tool,"client",name,*args],capture_output=True,
                                        env=offline,check=True,timeout=10)
                assert not response.stderr,response
                return json.loads(response.stdout)
            def edit(value,ok):
                update=app.with_suffix(".new")
                update.write_text(text.replace("return a + (b - a) / 2;",value))
                update.replace(app)
                if "--watch" in options:
                    end=time.monotonic()+15
                    while True:
                        result=client("update")
                        if result["ok"]==ok and result["revision"]==1+int(ok):
                            break
                        assert time.monotonic()<end,result
                        time.sleep(.025)
                else:
                    result=client("reload","1")
                assert result["ok"]==ok and result["revision"]==1+int(ok),result
                assert result["activeCertificate"]==active(result["revision"]),result
                assert client("status")["activeCertificate"]==result["activeCertificate"]
                if not ok:
                    assert result["failedCertificate"]=="midpoint",result
                    if tool!=zero:
                        assert result["diagnostics"][0]["code"]=="E0700",result
                return client("call","midpoint","40","48")["value"]

            app.write_text(text)
            args=[tool,"serve",*source,"--session",name,*guard,*options]
            if interactive:
                args=[tool,"live",*source,*guard,*options]
            with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,env=offline) as p:
                try:
                    first=json.loads(p.stdout.readline())
                    assert first["ok"] and first["revision"]==1,first
                    assert first["activeCertificate"]==active(1),first
                    assert client("call","midpoint","40","48")["value"]==44
                    if "--locked" in options:
                        pins=options[options.index("--locked")+1]
                        if source==project: pins=pins/"main.c100.lock"
                        good=pins.read_bytes()
                        pins.write_bytes(good[:-1])
                        stale=client("reload","1")
                        assert not stale["ok"] and stale["activeCertificate"]==active(1),stale
                        assert "failedCertificate" not in stale,stale
                        assert client("call","midpoint","40","48")["value"]==44
                        pins.write_bytes(good)
                    assert edit("return a;",False)==44
                    assert edit("return a + (b - a) / 4;",True)==42
                    if interactive:
                        p.stdin.write(b"quit\n")
                        p.stdin.flush()
                    else:
                        assert client("stop")["activeCertificate"]==active(2)
                    assert p.wait(timeout=5)==0 and not p.stdout.read() and not p.stderr.read()
                finally:
                    if p.poll() is None:
                        p.kill()

        trial(zero,(app,),(),True)
        for source in ((app,), (app,"--root",root), project):
            options=()
            if len(source)>1:
                app.write_text(text)
                pins=root/("pins" if source==project else "graph.lock")
                entry=("--entry",) if source==project else ()
                subprocess.run([cli,"lock",*source,*entry,"-o",pins],check=True,timeout=10)
                options=("--locked",pins)
            for backend in ((), native):
                trial(cli,source,(*options,*backend),True)
        trial(zero,(app,),())
        trial(cli,(app,),())
        trial(cli,(app,),("--root",root,*native))
        trial(cli,project,("--watch",))
        trial(cli,project,("--watch",*native))

        # Candidate derivation uses private scratch, never the running
        # task's input bytes. An async entry and the guard have independent
        # selectors, both of which survive the first publication.
        async_text=text.split("i32 main",1)[0]+"""
async i32 task() {
    match (await read_byte()) {
        Some(x) => { return cast<i32>(midpoint(40,48))+cast<i32>(x); }
        None => { return -1; }
    }
}"""
        app.write_text(async_text)
        args=[cli,"serve",*project,"--session",name,*guard,"--async","task"]
        with subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=offline) as p:
            def ask(*words):
                return json.loads(subprocess.check_output([cli,"client",name,*words],env=offline,timeout=8))
            try:
                assert json.loads(p.stdout.readline())["ok"]
                assert ask("start","task","--input-hex","01")["pending"]
                assert ask("status")["activeCertificate"]==active(1)
                app.write_text(async_text.replace(" / 2;", " / 4;"))
                assert ask("reload","1")["error"]=="busy"
                assert ask("drain")["value"]==45
                assert ask("reload","1")["revision"]==2
                assert ask("start","task","--input-hex","02")["generation"]==2
                assert ask("drain")["value"]==44
                assert ask("status")["activeCertificate"]==active(2)
                app.write_text("module broken; ???")
                invalid=ask("reload","2")
                assert not invalid["ok"] and invalid["activeCertificate"]==active(2)
                assert "failedCertificate" not in invalid
                assert ask("stop")["ok"]
                assert p.wait(timeout=5)==0 and not p.stdout.read() and not p.stderr.read()
            finally:
                if p.poll() is None:
                    p.kill()

        app.write_text(text)
        # A stale or absent supplied proof is never a request to derive.
        for args in ([cli,"watch",app], [cli,"watch",app,"--root",root], [cli,"watch",*project],
                     [cli,"live",app], [cli,"live",app,"--root",root], [cli,"live",*project],
                     [cli,"serve",app,"--session",name], [cli,"serve",*project,"--session",name]):
            supplied=("--require-cert","midpoint",root/"missing")
            for bad in (("--derive-cert",),("--derive-cert",""),("--derive-cert","bad name"),
                        (*guard,*guard),(*supplied,*guard),(*guard,*supplied),(*guard,"artifact")):
                p=subprocess.run([*args,*bad],env=offline,capture_output=True,timeout=5)
                assert p.returncode==2 and not p.stdout,p
            if args[1]=="watch":
                continue  # A watcher waits for repairs after an initial rejection.
            for rejected in (supplied,("--derive-cert","absent")):
                p=subprocess.run([*args,*rejected],env=offline,capture_output=True,timeout=5)
                assert p.returncode==1 and not json.loads(p.stdout)["ok"],p
                result=json.loads(p.stdout)
                assert result["failedCertificate"]==rejected[1] and "activeCertificate" not in result,result
        # Keep an overlong selector out of the packet altogether. Do not
        # truncate it to the name of another function.
        for size in (14336,14337):
            selector="x"*size
            p=subprocess.run([cli,"serve",app,"--session",name,"--derive-cert",selector],
                             env=offline,capture_output=True,timeout=10)
            assert p.returncode==1 and len(p.stdout)<32768,(size,p.returncode)
            result=json.loads(p.stdout)
            assert "activeCertificate" not in result
            assert result.get("failedCertificate") == (selector if size==14336 else None),size
    print("Interactive and named sessions derived and replayed fresh evidence on each checked edit")


def run_trace_commands(folder, zero):
    """Run the same task under both interpreters with no host utilities."""
    import shutil
    cli=folder/"bin/c100"
    env=dict(os.environ,PATH="",TMPDIR="/missing",C100_LLC="/missing",C100_LD="/missing")
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        work=Path(temp)
        def run(*args,tool=cli,status=0):
            proc=subprocess.run([tool,"run",*args],capture_output=True,cwd=work,env=env,timeout=20)
            assert proc.returncode==status and (not proc.stdout if status else not proc.stderr),proc
            return proc

        def compare(*args):
            data=run(*args).stdout
            assert data==run(*args,tool=zero).stdout and data.endswith(b"}\n"),data
            return data

        race=BUILD.parent/"examples/cancel.c100"
        entry=work/"main.c100"
        entry.write_bytes(race.read_bytes())
        for flags in ((),("--steps","1"),("--seed","3","--input-hex","Ff"),
                      ("--seed",str(2**64-1),"--input-hex","")):
            expected=compare(race,"--trace",*flags,"--async","race")
            assert run("--project",work,"--trace",*flags,"--async","race").stdout==expected
        for flags in (("--trace",),("--seed","3"),("--steps","1"),("--async","race","--trace","--opt","0"),
                      *(("--async","race","--trace",*bad) for bad in (
                          ("--print-result",),("--stdin",),("--input-file","x"),("--input-tcp","4"),
                          ("--steps","0"),("--steps","10001"),("--seed",str(2**64)),("--trace",),
                          ("--seed","2","--seed","3"),("--input-hex","a"),("--seed","-1"),
                          ("--steps","1","--steps","2"),("--require-cert","race","proof")))):
            run(race,*flags,status=2)
            run("--project",work,*flags,status=2)
        entry.unlink()
        entry.symlink_to(race)
        run("--project",work,"--async","race","--trace",status=2)

        deps=work/"deps"
        deps.mkdir()
        dep=deps/"value.c100"
        dep.write_text("module value; pub i32 get(){return 7;}")
        pin=work/"test lock"
        app=work/"app $\n"
        app.write_text("""module caller; import value; i32 main(){return 0;}
            async i32 task(){return value.get();}
            async i32 trap(){#check(false);return 0;}
            async bool wrong(){return true;}
            async i32 input(i32 n){return n;}""")
        subprocess.run([zero,"lock",app,"--root",deps,"-o",pin],cwd=work,env=env,
                       capture_output=True,check=True,timeout=20)
        args=(app,"--locked",pin,"--root",deps,"--trace","--async")
        # Stage zero spells this as an explicit entry, import root and lock.
        # Exercise directory resolution and the same complete graph receipt.
        (deps/"main.c100").write_bytes(app.read_bytes())
        pins=work/"project locks"
        project=("--project",deps,"--locked",pins,"--trace","--async")
        subprocess.run([cli,"lock","--project",deps,"--entry","--async","task","-o",pins],
                       cwd=work,capture_output=True,check=True,timeout=20)
        assert (pins/"main.c100.lock").read_bytes()==pin.read_bytes()
        for name,expected in (("task",b'"value":7'),("trap",b'"trap":"T0003"')):
            trace=compare(*args,name)
            assert expected in trace and run(*project,name).stdout==trace
        for name in ("main","missing","wrong","input"):
            for tool in (cli,zero):
                assert b"E0400" in run(*args,name,tool=tool,status=1).stderr
            assert b"E0400" in run(*project,name,status=1).stderr
        dep.write_text(dep.read_text()+" ")
        for tool in (cli,zero):
            assert b"E0304" in run(*args,"task",tool=tool,status=1).stderr
        assert b"E0304" in run(*project,"task",status=1).stderr
        (pins/"main.c100.lock").unlink()
        (pins/"main.c100.lock").symlink_to(pin)
        run(*project,"task",status=2)

        # A valid, unlocked replacement between check and VM cannot
        # publish a trace for a different source graph.
        proxy=work/"bin"
        proxy.mkdir()
        for name in ("c100","c100-plan"):
            shutil.copy2(folder/"bin"/name,proxy/name)
        worker=proxy/"c100-ir"
        worker.write_text('#!/bin/sh\nset -eu\ncase $1 in --eval-project) printf " " >>deps/value.c100 ;; esac\n'
                          'exec "$real" "$@"\n')
        worker.chmod(0o700)
        env["real"]=str(folder/"bin/c100-ir")
        before=dep.read_bytes()
        run(app,"--trace","--async","task","--root",deps,tool=proxy/"c100",status=2)
        assert dep.read_bytes()==before+b" "
        before=dep.read_bytes()
        run("--project",deps,"--trace","--async","task",tool=proxy/"c100",status=2)
        assert dep.read_bytes()==before+b" "
        trace=compare(app,"--trace","--async","task","--root",deps)
        assert run("--project",deps,"--trace","--async","task").stdout==trace


def pinned_file_tests(folder, zero):
    """Match stage zero on a single locked test, including stale imports."""
    cli=folder/"bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        work=Path(temp)
        deps=work/"deps"
        deps.mkdir()
        source=work/"reader $test"
        dep=deps/"value.c100"
        pin=work/"test\nlock"
        source.write_text("module reader; import value; i32 main(){return value.get();}")
        dep.write_text("module value; pub i32 get(){return 0;}")
        for tool,target in ((zero,work/"reference"),(cli,pin)):
            subprocess.run([tool,"lock",source,"--root",deps,"-o",target],cwd=work,
                           capture_output=True,timeout=20,check=True)
        assert pin.read_bytes()==(work/"reference").read_bytes()

        def test(*args,status=0,tool=cli,**changes):
            env=dict(os.environ,TMPDIR=str(work))
            if "--opt" not in args:
                env.update(PATH="",C100_LLC="/missing",C100_LD="/missing",TMPDIR="/missing")
            proc=subprocess.run([tool,"test",*args],cwd=work,env={**env,**changes},
                                capture_output=True,timeout=30)
            assert proc.returncode==status and not list(work.glob(".c100.*")),proc
            return proc

        locked=(source,"--locked",pin,"--root",deps)
        passed=b"1 passed, 0 failed, 0 errors\n"
        failed=b"0 passed, 1 failed, 0 errors\n"
        test(*locked,tool=zero)
        assert test(*locked).stdout==passed
        for args in ((source,"--locked",work),(source,"--locked",work/"absent"),
                     (*locked,source),(*locked,"--locked",pin),("--locked",pin),
                     (source,"--locked","--root"),("--root","--locked",source)):
            bad=test(*args,status=2)
            assert not bad.stdout and b"TEST " not in bad.stderr,bad
        alias=work/"alias"
        alias.symlink_to(pin)
        assert not test(source,"--locked",alias,status=2).stdout

        # A stale file pin must reject before any LLVM process runs.
        backend=work/"linker"
        backend.write_text("#!/bin/sh\n: > invoked\nexit 2\n")
        backend.chmod(0o700)
        original=dep.read_bytes()
        dep.write_bytes(original+b" ")
        assert b"E0304" in test(*locked,status=1,tool=zero).stderr
        for flags in ((),("--opt","0"),("--opt","2")):
            stale=test(*locked,*flags,status=1,C100_LLC=backend,C100_LD=backend)
            assert stale.stdout==failed and b"E0304" in stale.stderr,stale
            assert not (work/"invoked").exists()
        dep.write_bytes(original)
        backend.write_text('#!/bin/sh\nset -eu\n"$REAL" "$@"\nprintf " " >> "$EDIT"\n')
        for target in (source,pin,dep):
            before=target.read_bytes()
            race=test(*locked,"--opt","0",status=2,C100_LD=backend,
                      REAL=os.environ.get("C100_LD","ld"),EDIT=target)
            assert not race.stdout and target.read_bytes()==before+b" ",race
            target.write_bytes(before)
        assert test(*locked,"--opt","0").stdout==passed

        # The same import lock can check an edited task-only entry.
        task=work/"-async\nreader"
        task.write_text("""module reader; import value;
            async i32 go(){match(await read_byte()){
                Some(n)=>{return cast<i32>(n)-42+value.get();} None=>{return 256;}
            }}""")
        flags=("--async","go","--locked",pin,"--root",deps)
        for level in ((),("--opt","0"),("--opt","2")):
            assert test(*level,*flags,"--input-hex","2a","--",task.name).stdout==passed
        large=test(*flags,"--",task.name,status=1)
        assert large.stdout==failed and b"Returned 256" in large.stderr
    print("Locked file tests passed VM, native, async, stale dependency and late edit cases")


def test_pipeline_protocol(planner):
    """No partial producer can publish an LLVM profile or cache identity."""
    def check(frame, status=2, output=b""):
        p = subprocess.run([planner, "--editor-check"], input=frame, capture_output=True,
                           env={"PATH": ""}, timeout=10)
        assert (p.returncode, p.stdout, p.stderr) == (status, output, b""), (frame[:100], p)

    version = b"19.1.7~vendor+1"
    banner = b"Debian LLVM version " + version + b" (tag)\r\n  Targets:\n\0+"
    first = b"L/path with\nspaces/llc-19\0"
    second = b"O" + version + b"\0"
    check(first+b"\0"+banner, 0, b"S"+version)
    check(first+b"/other/opt\0"+banner, 0, b"E"+version)
    check(first+b"off\0"+banner, 0,
          b'{"schema":1,"pipeline":"codegen","llc":"19.1.7~vendor+1","opt":null,"level":2}')
    check(second+banner, 0,
          b'{"schema":1,"pipeline":"default<O2>","llc":"19.1.7~vendor+1","opt":"19.1.7~vendor+1","level":2}')
    check(second+banner.replace(b"+1", b"+2"), 4, b"19.1.7~vendor+2")
    check(second+banner.replace(b"~vendor+1", b""), 4, b"19.1.7")
    for name in (b"wrapper", b"llc-", b"llc-next", b"another-llc"):
        prefix = b"L/bin/"+name+b"\0"
        check(prefix+b"\0"+banner, 3)
        check(prefix+b"offx\0"+banner, 0, b"E"+version)
    for prefix in (first+b"\0", first+b"off\0", second):
        for invalid in (banner[:-1], banner[:-2], banner[:-1]+b"-", banner+b"\0+",
                        banner.replace(b"vendor", b"ven\0dor"), b"prefix\n"+banner,
                        b'LLVM version 19.1.7"\0+', b"\0+"):
            check(prefix+invalid)
    check(b"O19.1.7 suffix\0"+banner)
    check(b"L/bin/llc\0"+banner)


def exercise_optimizer(folder):
    cli = folder / "bin/c100"
    source = folder / "opt.c100"
    source.write_text("module demo; i32 main(){return 42;}")
    output = folder / "saved"
    tools = folder / "tools with spaces"
    tools.mkdir()
    marker = folder / "optimizer.argv"
    lower = folder / "lowered"
    opt = tools / "opt"
    import json
    import shutil
    from test_seed_float_native import VECTORS, casts, fused, proof_example
    # Even valid IR on stdout is unpublished if the optimizer fails.
    def fake(path, body, version="19.1.7"):
        path.write_text('#!/bin/sh\nif [ "$1" = --version ]; then echo "LLVM version '+version+
                        '"; exit 0; fi\n'+body+'\n')
        path.chmod(0o700)

    fake(opt, 'printf "%s\\n" "$@" > optimizer.argv\ncat\nexit 1')
    llc = tools / "observe"
    fake(llc, ': > lowered\nexit 1')
    env = dict(os.environ, TMPDIR=str(folder), PATH=str(tools) + os.pathsep + os.environ["PATH"])
    requested = env.pop("C100_OPT", None)

    def command(*args, status=0, **overrides):
        p = subprocess.run([cli, *args], cwd=folder, capture_output=True, timeout=20,
                           env={**env, **overrides})
        assert p.returncode == status and not list(folder.glob(".c100.*")), (args, p)
        return p

    build = ["build", source, "-o", output, "--opt", "2", "--print-result"]
    # A decoy opt earlier on PATH must never be used implicitly.
    selected = json.loads(command("toolchain").stdout)
    assert selected["pipeline"]=="default<O2>" and selected["opt"]==selected["llc"]
    fast = json.loads(command("toolchain", C100_OPT="off").stdout)
    assert fast == dict(selected, pipeline="codegen", opt=None)
    result = command(*build, C100_REPORT_PIPELINE="1")
    assert json.loads(result.stderr)==selected
    command(*build, C100_OPT="")
    command("run", source, "--opt", "0", "--print-result", C100_OPT=str(opt))
    assert not marker.exists(), "unexpected optimizer discovery"
    inode, original = output.stat().st_ino, output.read_bytes()
    missing = folder / "no optimizer"
    missing.mkdir()
    backend = missing / "llc-19"
    backend.symlink_to(Path(shutil.which(env.get("C100_LLC") or "llc")).resolve())
    command(*build, status=2, C100_LLC=str(backend))
    assert output.stat().st_ino == inode
    other = missing / "opt-19"
    fake(other, ": > lowered", "0.0.1")
    assert b"mismatch" in command(*build, status=2, C100_LLC=str(backend)).stderr
    for version in ("19", "19.1.", "wrong", "19.1.7!"):
        fake(other, ": > lowered", version)
        command(*build, status=2, C100_LLC=str(backend))
    # Bash and dash discard NUL bytes in command substitutions. Neither
    # the raw version nor a complete banner followed by failure is valid.
    for query in ("printf 'LLVM version 19.1.\\0007\\n'",
                  "printf 'LLVM version 19.1.7\\n'; exit 1"):
        other.write_text('#!/bin/sh\nif [ "$1" = --version ]; then '+query+
                         '; exit 0; fi\n: > lowered\nexit 1\n')
        for backend_tool, optimizer in ((llc, other), (other, opt)):
            pair = dict(C100_LLC=str(backend_tool), C100_OPT=str(optimizer))
            assert not command("toolchain", status=2, **pair).stdout
            command(*build, status=2, **pair)
            assert not marker.exists() and not lower.exists()
            assert output.stat().st_ino == inode and output.read_bytes() == original
    empty = tools / "empty"
    fake(empty, "exit 0")
    for value in (str(opt), str(tools / "missing"), str(empty), "true"):
        command(*build, status=2, C100_OPT=value, C100_LLC=str(llc))
        assert not lower.exists() and output.stat().st_ino == inode
        assert output.read_bytes() == original
    assert marker.read_text().splitlines() == ["-passes=default<O2>", "-S", "-o", "-", "-"]
    assert subprocess.check_output([output], timeout=5) == b"42\n"
    command(*build, C100_LLC=str(backend), C100_OPT="off")
    if requested and requested!="off":
        command(*build, C100_LLC=str(backend), C100_OPT=requested)

    run = ["run", source, "--opt", "2", "--print-result"]
    for program, trap in (
        ("i32 add(i32 n){return n+1;} i32 main(){return add(2147483647);}", b"T0001"),
        ("i32 pos(i32 n) #requires(n>0){return n;} i32 main(){return pos(0);}", b"T0004"),
        ("i32 main(){i32[2] x=[1,2];usize i=2;return x[i];}", b"T0006"),
    ):
        source.write_text("module demo; " + program)
        direct = command(*run, status=101, C100_OPT="off")
        optimized = command(*run, status=101)
        assert not direct.stdout and not optimized.stdout
        assert direct.stderr.startswith(trap + b" at [") and direct.stderr == optimized.stderr
    for program in (casts(), fused(), VECTORS, proof_example()):
        source.write_text(program)
        for mode in ("off", ""):
            result = command(*run, C100_OPT=mode)
            assert result.stdout==b"42\n" and not result.stderr
    print("Automatic LLVM O2 and codegen-only paths retain trap spans and strict FP vectors")

    # Exercise the installed project path as well as the raw worker
    # backend. Full O2 must observe job changes across the handoff even
    # when all callbacks are inlined and the batch loop is optimized.
    from test_seed_parallel_native import CANCEL, repeated
    from test_seed_parallel_map import TRY_WORDS, TRY_WORKER
    pool = folder / "pool"
    pool.mkdir()
    (pool/"worker.c100").write_text(TRY_WORKER)
    entry = pool/"main.c100"
    flags = ("run","--project",pool,"--opt","2","--print-result")
    for sample, answer in ((repeated(128), b"42\n"), (TRY_WORDS, b"0\n"), (CANCEL, b"0\n")):
        entry.write_text(sample)
        for mode in ("off",""):
            result = command(*flags, C100_OPT=mode)
            assert result.stdout==answer and not result.stderr, (mode, result)
    entry.write_text(CANCEL.replace("6,0,99", "6,99,0"))
    serial = entry.read_text().replace("pick,3","pick,1")
    failures = [command(*flags,status=101,C100_OPT=mode) for mode in ("off","")]
    entry.write_text(serial)
    reference = command(*flags,status=101,C100_OPT="off")
    assert reference.stderr.startswith(b"T0004 at [")
    assert all(not r.stdout and r.stderr==reference.stderr for r in failures)
    print("Installed pooled dispatch, imported callbacks, cancellation and ordered traps passed")
    print("Optimizer selection and atomic failure checks passed")


def export_tests(folder):
    # Only the independent C caller needs cc. All production steps use
    # the binaries extracted from the release and the LLVM toolchain.
    cli = folder / "bin/c100"
    source = folder / "numbers.c100"
    samples = BUILD.parent / "examples/c-api"
    source.write_bytes((samples / "numbers.c100").read_bytes())

    def export(dest, *args, src=source, status=0, **tools):
        p = subprocess.run([cli, "build", src, "--c-api", "-o", dest, *args], cwd=folder,
                           env={**os.environ, **tools}, capture_output=True, timeout=30)
        assert p.returncode == status and not p.stdout, (args, p)
        assert not list(folder.rglob(".c100.*"))
        return p.stderr

    for level in ("0", "2"):
        dest = folder / ("api $" + level)
        export(dest, "--opt", level)
        assert sorted(f.name for f in dest.iterdir()) == ["c100.h", "libc100.so"]
        lib = dest / "libc100.so"
        out = folder / "caller"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c99", "-I", dest, samples / "caller.c",
                        lib, "-o", out], timeout=30, check=True)
        assert subprocess.check_output([out], timeout=10) == b"sum = 42\ncaught T0004\nquotient = 42\n"
        old = lib.read_bytes()
        export(dest, status=2)
        assert lib.read_bytes() == old
    assert (folder / "api $0/c100.h").read_bytes() == (folder / "api $2/c100.h").read_bytes()

    absent = folder / "unpublished"
    for options in (["--root", ".", "--root", "."], ["--locked", "missing"], ["--print-result"], ["--c-api"],
                    ["--export", "add", "--export", "add"], ["--opt", "1"]):
        export(absent, *options, status=2)
    oversized = folder / "oversized.c100"
    with oversized.open("wb") as stream:
        stream.truncate(4194305)
    assert b"exceeds 4 MiB" in export(absent, src=oversized, status=2)
    bad = folder / "unsupported.c100"
    bad.write_text("module bad; pub i32 first(slice<i32> v){return v[0];}")
    from test_interop import first_view
    view = folder / "view"
    export(view, src=bad)
    first_view(folder, view, "c100_bad_first")
    bad.write_text("module bad; struct Hidden{i32 x;};pub i32 first(slice<Hidden> v){return v[0].x;}")
    assert export(absent, src=bad, status=1, C100_LLC="false").startswith(b"E0400 ")
    bad.write_text("module bad; import missing; pub i32 answer(){return 42;}")
    assert export(absent, src=bad, status=1).startswith(b"E0301 ")
    for tool in ("C100_LLC", "C100_LD", "C100_OPT"):
        export(absent, "--opt", "2", status=2, **{tool: "false"})
    assert not absent.exists()

    indirect = folder / "indirect"
    indirect.symlink_to(folder, target_is_directory=True)
    export(indirect / absent.name, status=2)
    export(absent, src=indirect / source.name, status=2)
    link = folder / "link"
    link.symlink_to(absent)
    export(link, status=2)
    assert link.is_symlink() and not absent.exists()

    wrapper = folder / "tool shim"

    def shim(body):
        wrapper.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        wrapper.chmod(0o700)

    # Even a successful backend warning prevents publication.
    shim('echo frame-warning >&2; exec "${C100_LLC_REAL:-llc}" "$@"')
    err = export(absent, status=2, C100_LLC=str(wrapper),
                 C100_LLC_REAL=os.environ.get("C100_LLC", "llc"))
    assert b"frame-warning" in err and not absent.exists()

    # A stale linker result with a different exported function, followed
    # by a truncated image. Both must be refused without loading either.
    bad.write_text("module other; pub i32 one(){return 1;}")
    stale = folder / "stale"
    export(stale, src=bad)
    shim('while [ "$1" != -o ]; do shift; done; cp stale/libc100.so "$2"')
    for _ in range(2):
        err = export(absent, status=2, C100_LD=str(wrapper))
        assert b"invalid library" in err and not absent.exists()
        (stale / "libc100.so").write_bytes(b"truncated")

    # Preserve a directory created after the destination check, even
    # when the racing directory is empty.
    linker = dict(C100_LD=str(wrapper), LD_REAL=os.environ.get("C100_LD", "ld"))
    shim('mkdir unpublished; exec "$LD_REAL" "$@"')
    export(absent, status=2, **linker)
    assert absent.is_dir() and not list(absent.iterdir())
    target = folder / "target"
    target.mkdir()
    shim('mv target original; ln -s unpublished target; exec "$LD_REAL" "$@"')
    export(target / "published", status=2, **linker)
    assert target.is_symlink() and not list(absent.iterdir()) and not list((folder / "original").iterdir())
    # Exercise the same scalar caller used by the hosted builds, including
    # all integer widths, thread-local trap status, depth and fuel.
    # Use the same imported helper and export visibility checks too.
    import test_interop as interop

    def library(path, dest, *args):
        export(dest, *args, src=path)

    interop.execution(folder, library)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        # Reuse the stage-zero selector suite, including stale-signature
        # links, imported C type diagnostics and private/generic refusals.
        original = interop.C100
        try:
            interop.C100 = cli
            interop.compatibility(Path(tmp))
        finally:
            interop.C100 = original
    source.write_text("module scalar; pub f64 same(f64 x){return x;}"
                      "pub f32 sum(f32 a,f32 b){return a+b;}")
    dest = folder / "floating"
    export(dest, "--opt", "2")
    caller = folder / "numbers.c"
    caller.write_text("""#include "c100.h"
#include <assert.h>
#include <fenv.h>
#include <string.h>
int main(void) {
    uint64_t payload=UINT64_C(0x7ff8000000000123), bits=0;
    double x, y;
    memcpy(&x, &payload, sizeof x);
    assert(c100_scalar_same(x, &y)==0);
    memcpy(&bits, &y, sizeof bits);
    assert(bits==payload);
    float f=21;
    assert(!fesetround(FE_DOWNWARD));
    assert(c100_scalar_sum(f, f, &f)==14 && f==21);
    assert(!fesetround(FE_TONEAREST));
    assert(c100_scalar_sum(f, f, &f)==0 && f==42);
    return 0;
}
""")
    subprocess.run([interop.CC, "-std=c99", "-I", dest, caller, dest / "libc100.so",
                    "-lm", "-o", out], timeout=30, check=True)
    subprocess.run([out], timeout=10, check=True)
    print("Standalone ABI 1 passed C calls, traps, ELF checks, warnings, refusal and publication races")


def inspect_export(cli, *args, status=0, command='c-header', **tools):
    """Inspection shares the export checks without invoking native tools."""
    env = dict(os.environ, C100_CC="/missing", C100_CLANG="/missing", C100_LLC="/missing",
               C100_LD="/missing", C100_OPT="/missing", **tools)
    folder = cli.parent.parent
    result = subprocess.run([cli, command, *args], cwd=folder, env=env,
                            capture_output=True, timeout=30)
    assert result.returncode == status, (args, result)
    assert not list(folder.rglob(".c100.*"))
    if status:
        assert not result.stdout, result
        return result.stderr
    assert result.stdout and not result.stderr, result
    return result.stdout


def export_projects(folder):
    """Check root-only exports, locked transitive imports and fail-closed publication."""
    import test_interop as interop

    cli = folder / "bin/c100"
    root = folder / "api $ project"
    (root / "pkg").mkdir(parents=True)
    nested = root / "pkg/numbers.c100"
    helper = root / "helper.c100"
    entry = root / "main.c100"
    pins = folder / "API pins"
    pin = pins / "main.c100.lock"
    absent = folder / "refused library"
    nested.write_text("module pkg.numbers; import std.math;"
                      "pub i32 value(i32 x){return math.clamp(x,0,41);}")
    helper.write_text("module helper; import pkg.numbers;"
                      "pub i32 value(i32 x)#requires(x>0){return numbers.value(x)+1;}")
    entry.write_text("module api; import helper; pub i32 value(i32 x){return helper.value(x);}")

    def run(*args, status=0, **tools):
        result = subprocess.run([cli, *args], cwd=folder, capture_output=True, timeout=30,
                                env={**os.environ, "C100_CC": "/missing", **tools})
        assert result.returncode == status and not result.stdout, (args, result)
        assert not list(folder.rglob(".c100.*")) and not absent.exists()
        return result.stderr

    # A silent or incorrectly tagged preflight must fail before the
    # API snapshot can reach compilation, even with a valid source.
    planner = cli.with_name("c100-plan")
    actual = planner.with_suffix(".original")
    planner.rename(actual)
    try:
        planner.write_text("""#!/bin/sh
if [ "${1-}" = --scan-graph ]; then printf '%s' "$REPLY"; exit 0; fi
exec "${0%/*}/c100-plan.original" "$@"
""")
        planner.chmod(0o700)
        for reply in ("", "H+", "A+", "S", "S++"):
            err = run("build", entry, "--c-api", "-o", absent, status=2,
                      C100_LLC="/missing", REPLY=reply)
            assert b"invalid ABI size receipt" in err
    finally:
        actual.replace(planner)

    lock = ("lock", "--project", root, "--c-api", "--entry")
    build = ("build", "--project", root, "--c-api")
    run(*lock, "-o", pins)
    run(*lock, "--verify", pins, PATH="")
    # --root never substitutes another same-named entry.
    copy = folder / "external.c100"
    copy.write_bytes(entry.read_bytes())
    (root / copy.name).write_text("module api;pub i32 value(i32 x){return 100;}")
    src, exe = folder / "graph.c", folder / "graph-caller"
    src.write_text("""#include "c100.h"
#include <assert.h>
int main(void) {
    int32_t n=11;
    assert(c100_api_value(-1,&n)==4 && n==11);
    assert(!c100_api_value(99,&n) && n==42);
    return 0;
}
""")
    single = ("build", copy, "--root", root, "--c-api")
    capture = folder / "capture llc"
    module = folder / "export.ll"
    capture.write_text('#!/bin/sh\nset -eu\ncat > "$CAPTURE"\nexec "$REAL_LLC" "$@" < "$CAPTURE"\n')
    capture.chmod(0o700)
    for i, command in enumerate((build, (*build,"--locked",pins),
                                 single, (*single,"--locked",pin))):
        dest = folder / f"export graph {i}"
        # Compare both spellings with the exact unoptimized input to llc.
        tools = dict(C100_LLC=str(capture), CAPTURE=str(module), REAL_LLC=os.environ.get("C100_LLC","llc"))
        run(*command, "-o", dest, "--opt", "2" if i%2 else "0", **(tools if i==0 else {}))
        assert inspect_export(cli, *command[1:]) == (dest/"c100.h").read_bytes()
        assert inspect_export(cli, *command[1:], command="emit-llvm") == module.read_bytes()
        names = interop.run("nm","-D","--defined-only",dest/"libc100.so").stdout.splitlines()
        assert len(names)==1 and names[0].endswith(" c100abi1_api_value_ii"), names
        interop.link(src, exe, dest)
        interop.run(exe)

    for command in (build, single):
        for extra in (("--opt", "0"), ("--export", "value")*2, ("--async", "task"),
                      ("--c-api",), ("--c-imports", entry), ("-o", absent), ("--print-result",)):
            inspect_export(cli, *command[1:], *extra, status=2)
            inspect_export(cli, *command[1:], *extra, command="llvm", status=2)
        inspect_export(cli, *command[1:], "--export", "missing", status=1)
        inspect_export(cli, *command[1:-1], "--require-cert", "value", pin, status=2)
        inspect_export(cli, *command[1:-1], "--require-cert", "value", pin, command="llvm", status=2)
    # A lock file is not certificate evidence.
    assert run(*build, "-o", absent, "--require-cert", "value", pin,
               status=1, C100_LLC="/missing").startswith(b"E0700 ")
    for args in [("--print-result",),
                 ("--root", root), ("--c-api",), ("--locked", pin)]:
        run(*build, "-o", absent, *args, status=2)
    run("lock", "--project", root, "--c-api", "-o", absent, status=2)
    run("run", "--project", root, "--c-api", status=2)
    # A stale transitive dependency must never reach a backend.
    saved = nested.read_bytes()
    nested.write_bytes(saved+b"\n")
    assert run(*lock, "--verify", pins, status=1).startswith(b"E0304 ")
    for cmd, dependency in [(build,pins),(single,pin)]:
        for command in ("llvm", "c-header"):
            error = inspect_export(cli, *cmd[1:], "--locked", dependency, command=command, status=1)
            assert error.startswith(b"E0304 ")
        assert run(*cmd,"--locked",dependency,"-o",absent,status=1,
                   C100_LLC="/missing").startswith(b"E0304 ")
    nested.write_bytes(saved)
    # A shadow of an installed module or a redirected local file is forbidden.
    (root/"std").mkdir()
    shadow = root/"std/math.c100"
    shadow.write_bytes((folder/"std/math.c100").read_bytes())
    assert run(*build, "-o", absent, status=1).startswith(b"E0302 ")
    shadow.unlink()
    redirected = folder / "redirect-api"
    nested.rename(redirected)
    nested.symlink_to(redirected)
    run(*build, "-o", absent, status=1)
    nested.unlink()
    redirected.rename(nested)
    nested.write_bytes(saved+b"\ni32 unsupported(){auto p=alloc(0);free(p);return 0;}")
    assert run(*build, "-o", absent, status=1).startswith(b"E0700 ")
    nested.write_bytes(saved)

    # Editing a dependency between header and IR must be rejected before
    # llc, even when the planner made the pin privately.
    engine = folder / "bin/c100-ir"
    real = engine.with_suffix(".original")
    engine.rename(real)
    try:
        engine.write_text('#!/bin/sh\nset -eu\n"$REAL_IR" "$@"\n'
                          'if [ "$1" = --c-api-header-project-locked ]; then printf "\\n" >> "$EDIT"; fi\n')
        engine.chmod(0o700)
        for command in (build, (*single, "--locked", pin)):
            # A late dependency edit invalidates a fully generated header
            # before a single byte reaches the caller.
            error = inspect_export(cli, *command[1:], status=1, EDIT=str(nested), REAL_IR=str(real))
            assert error.startswith(b"E0304 ") and nested.read_bytes() == saved+b"\n"
            nested.write_bytes(saved)
            error = run(*command, "-o", absent, status=1, C100_LLC="/missing",
                        EDIT=str(nested), REAL_IR=str(real))
            assert error.startswith(b"E0304 ") and nested.read_bytes() == saved+b"\n"
            nested.write_bytes(saved)
    finally:
        real.replace(engine)

    # Even a successful link cannot publish after the entry, supplied
    # lock, or an indirectly imported body changes during the build.
    shim = folder / "link-and-edit"
    shim.write_text('#!/bin/sh\nset -eu\n"$REAL_LD" "$@"\nprintf "\\n" >> "$EDIT"\n')
    shim.chmod(0o700)
    for target, status in [(entry,2),(pin,2),(nested,1)]:
        before = target.read_bytes()
        run(*build,"--locked",pins,"-o",absent,status=status,
            C100_LD=str(shim),REAL_LD=os.environ.get("C100_LD","ld"),EDIT=str(target))
        assert target.read_bytes() == before+b"\n"
        target.write_bytes(before)
    print("Standalone ABI 1 passed imported C calls, pin validation, root visibility and graph rollback")


def export_evidence(folder):
    """Require proofs independently of the exported symbol list."""
    import test_interop as interop

    cli = folder / "bin/c100"
    root = folder / "API proof $ root"
    root.mkdir()
    entry = root / "main.c100"
    external = folder / "proof external.c100"
    original = (BUILD.parent / "examples/midpoint.c100").read_text()
    original = original.replace("module demo;", "module demo; import helper;").replace("#pure", "pub #pure")
    original += """
#pure u32 mid(u32 x,u32 y) #requires(x<=y) #ensures(x<=result && result<=y) {
    return x+(y-x)/3;
}
pub u32 adjust(slice_mut<u32> v,u32 upper) {
    v[1]=17;
    v[0]=midpoint(v[0],upper);
    return helper.plus(v[0]);
}
"""
    entry.write_text(original)
    external.write_text(original)
    (root / external.name).write_text("module demo;pub i32 wrong(){return 0;}")
    dependency = root / "helper.c100"
    dependency.write_text("module helper;pub u32 plus(u32 x){return x+1;}")
    pins = folder / "certified locks"
    pin = pins / "main.c100.lock"
    private = root / "proof '$ (mid)\nfile"
    public = root / "proof $(touch injected)"
    absent = folder / "refused API"
    caller, exe = folder / "certified.c", folder / "certified"
    caller.write_text("""#include "c100.h"
#include <assert.h>
int main(void) {
    uint32_t v[] = {40,99}, out = 12;
    assert(c100_demo_adjust(v,2,44,v)==C100_CALL_ALIAS);
    assert(c100_demo_adjust(v,2,39,&out)==4 && v[1]==99 && out==12);
    assert(!c100_demo_adjust(v,2,44,&out) && v[0]==42 && v[1]==17 && out==43);
    v[0]=UINT32_MAX; v[1]=99;
    assert(c100_demo_adjust(v,2,UINT32_MAX,&out)==1 && v[1]==99 && out==43);
    assert(!c100_demo_midpoint(2,4,&out) && out==3);
    return 0;
}
""")

    def run(*args, status=0, **tools):
        r = subprocess.run([cli,*args],cwd=folder,env={**os.environ,"C100_CC":"/missing",**tools},
                           capture_output=True,timeout=30)
        assert r.returncode==status and not r.stdout, (args,r)
        assert not absent.exists() and not list(folder.rglob(".c100.*"))
        return r.stderr

    graph = ("--project",root)
    single = (external,"--root",root)
    run("lock",*graph,"--c-api","--entry","-o",pins)
    run("prove",*single,"--certify","midpoint","--locked",pin,"-o",public)
    run("prove",entry,"--certify","mid","-o",private)
    first = ("--require-cert","midpoint",public)
    second = ("--require-cert","mid",private)
    gated = (*first,"--export","adjust","--c-api",*second,"--export","midpoint")
    for i, args in enumerate((single,graph,(*single,"--locked",pin),(*graph,"--locked",pins))):
        dest = folder / f"certified API {i}"
        run("build",*args,*gated,"--opt","2" if i%2 else "0","-o",dest)
        header = (dest/"c100.h").read_bytes()
        assert b"c100_demo_mid(" not in header and b"c100_demo_midpoint(" in header
        assert header == (folder/"certified API 0/c100.h").read_bytes()
        assert inspect_export(cli, *args, *gated) == header
        selection = ("--entry",) if args[0] == "--project" else ()
        assert not run("check", *args, *selection, *gated, "--c-declarations", dest/"c100.h",
                       C100_LLC="/missing", C100_OPT="/missing", C100_LD="/missing")
        module = inspect_export(cli, *args, *gated, command="llvm")
        assert b"@c100abi1_demo_midpoint_" in module and b"@c100abi2_demo_6_adjust_" in module
        if i == 0:
            first_module = module
        assert module == first_module
        interop.link(caller,exe,dest)
        interop.run(exe)
    selected = inspect_export(cli, *graph, "--c-api", "--export", "midpoint", *first, command="llvm")
    assert b"@c100abi1_demo_midpoint_" in selected and b"@c100abi2_demo_6_adjust_" not in selected
    policy = ("--require-cert","midpoint@ordered-quotient-v1",public)
    other_rule = ("--require-cert","midpoint@integer-minimum-v1",public)
    pinned = folder / "pinned API"
    locked = ("build",*graph,"--locked",pins,"--c-api")
    run(*locked,*policy,*second,"-o",pinned)
    interop.link(caller,exe,pinned)
    interop.run(exe)
    for repeated in ((*first,*policy),(*policy,*first),(*policy,*other_rule)):
        run(*locked,*repeated,"-o",absent,status=2)
    assert run(*locked,*other_rule,"-o",absent,status=1,C100_LLC="/missing").startswith(b"E0700 ")
    assert inspect_export(cli, *locked[1:], *policy, *second) == (pinned/"c100.h").read_bytes()
    checked = ("check", *locked[1:], "--entry", "--c-declarations", pinned/"c100.h")
    assert run(*checked, *other_rule, status=1).startswith(b"E0700 ")
    for command in ("c-header", "llvm"):
        assert inspect_export(cli, *locked[1:], *other_rule, status=1, command=command).startswith(b"E0700 ")
    # Requiring a private function alone leaves the default ABI intact.
    all_public = folder / "default API"
    run("build",entry,"--c-api","-o",all_public,*second)
    interop.link(caller,exe,all_public)
    interop.run(exe)
    assert not (folder/"injected").exists()

    blocked = dict(C100_LLC="/missing",C100_LD="/missing",C100_OPT="/missing")
    refusal = ("build",*graph,*gated,"-o",absent)
    for evidence in (public,private):
        valid = evidence.read_bytes()
        for changed in (valid[:-1],valid+b"x",valid+b"x"*8192,b""):
            evidence.write_bytes(changed)
            assert run(*refusal,status=1,**blocked).startswith(b"E0700 ")
        evidence.unlink()
        run(*refusal,status=2,**blocked)
        evidence.symlink_to(public if evidence==private else private)
        run(*refusal,status=2,**blocked)
        evidence.unlink()
        os.mkfifo(evidence)
        run(*refusal,status=2,**blocked)
        evidence.unlink()
        evidence.write_bytes(valid)
    redirected = folder/"certificate symlink"
    redirected.symlink_to(root,target_is_directory=True)
    run("build",*single,"--c-api",*first[:-1],redirected/public.name,"-o",absent,status=2,**blocked)
    for other in (first,("--require-cert","mid"),("--require-cert","a.b",private),
                  ("--require-cert","mid@unknown",private)):
        run("build",*single,"--c-api","-o",absent,*first,*other,status=2,**blocked)
    run("build",*graph,"--c-api","-o",absent,*first,*first,status=2,**blocked)
    run("build",*graph,"--c-api","-o",absent,*first[:-1],private,status=1,**blocked)
    for text, code in ((original.replace("/ 2","/ 3"),b"E0700 "),
                       (original+"void bad(){#prove(false);}",b"E0701 ")):
        entry.write_text(text)
        assert run(*refusal,status=1,**blocked).startswith(code)
    # A valid proof cannot authorize allocation in another exported
    # call graph. The direct profile excludes allocation throughout.
    entry.write_text(original+"i32 nested(){own i32* p=alloc(1);free(p);return 0;}"
                     "pub i32 effect(){return nested();}")
    assert run("build",entry,"--c-api",*first,"-o",absent,status=1,**blocked).startswith(b"E0700 ")
    entry.write_text(original)

    # Include every distinct name at the C API boundary and refuse 17.
    for args in (("--project","dir"),("source",)):
        plan = ["build",*args,"--c-api","-o","dest"]
        for i in range(17):
            plan += ["--require-cert",f"func{i}","proof"]
            if i>=15:
                result = invoke(cli.with_name("c100-plan"),("\0".join(plan)+"\0\0").encode(),0 if i==15 else 2)
                if i==15:
                    fields=list(map(int,result.split()))
                    offset=fields.index(140)+1
                    assert fields[offset:offset+48]==[x for j in range(16)
                                                      for x in (47,plan.index(f"func{j}")+1,plan.index(f"func{j}")+2)]

    # Between replays the first import must remain locked, even when no
    # lock was supplied. A silent tool success cannot count as evidence.
    engine = cli.with_name("c100-ir")
    real = engine.with_suffix(".before")
    engine.rename(real)
    before = dependency.read_bytes()
    try:
        engine.write_text("""#!/bin/sh
set -eu
if [ "$1" = --replay-proof-project-locked ] && [ "$2" = midpoint ]; then
    [ "$EDIT" != silent ] || exit 0
    "$REAL_IR" "$@"
    printf '\\n' >> "$EDIT"
    exit 0
fi
exec "$REAL_IR" "$@"
""")
        engine.chmod(0o700)
        assert run(*refusal,status=1,REAL_IR=real,EDIT=dependency,**blocked).startswith(b"E0304 ")
        dependency.write_bytes(before)
        assert b"missing API proof" in run(*refusal,status=2,REAL_IR=real,EDIT="silent",**blocked)
        assert b"missing API proof" in inspect_export(cli, *graph, *gated, status=2,
                                                            REAL_IR=real, EDIT="silent")
        before = public.read_bytes()
        error = run(*checked, *first, status=2, REAL_IR=real, EDIT=public, **blocked)
        assert b"certificate changed" in error and public.read_bytes() == before+b"\n"
        public.write_bytes(before)
        for command in ("c-header", "emit-llvm"):
            error = inspect_export(cli, *graph, *gated, command=command, status=2, REAL_IR=real, EDIT=public)
            assert b"certificate changed" in error and public.read_bytes() == before+b"\n"
            public.write_bytes(before)
    finally:
        real.replace(engine)
    # Late replacement of either proof must cancel publication.
    shim = folder/"api edit evidence"
    shim.write_text('#!/bin/sh\nset -eu\n"$REAL_LD" "$@"\nprintf "x" >> "$EDIT"\n')
    shim.chmod(0o700)
    for target in (public,private):
        before = target.read_bytes()
        assert b"certificate changed" in run(*refusal,"--locked",pins,status=2,EDIT=target,
                                            C100_LD=shim,REAL_LD=os.environ.get("C100_LD","ld"))
        assert target.read_bytes()==before+b"x"
        target.write_bytes(before)
    # The final proof and declaration comparisons can also span an edit.
    # Recheck the graph after both, even for header-only inspection.
    import shutil
    tools = folder/"API comparison tools"
    tools.mkdir()
    compare = tools/"cmp"
    compare.write_text("""#!/bin/sh
set -eu
"$REAL_CMP" "$@"
case "$PHASE:${4-}" in
    proof:*/guard.*.compare|review:*/reviewed.h)
        if [ ! -f "$MARK" ]; then : > "$MARK"; printf " " >> "$EDIT"; fi ;;
esac
""")
    compare.chmod(0o700)
    mark = tools/"edited"
    control = dict(PATH=str(tools)+os.pathsep+os.environ["PATH"], MARK=mark, REAL_CMP=shutil.which("cmp"))
    for target, command, phase in (
            (dependency, (*locked, *first, "-o", absent), "proof"),
            (pin, (*checked, *first), "review"),
            (external, ("build", *single, "--c-api", "--c-declarations", pinned/"c100.h", "-o", absent), "review"),
            (dependency, ("c-header", *graph, "--c-api", *first), "proof"),
            (entry, ("llvm", *graph, "--c-api", *first), "proof")):
        before = target.read_bytes()
        try:
            error = run(*command, status=2, EDIT=target, PHASE=phase, **control)
            assert error and target.read_bytes()==before+b" ", (command, target, error)
            mark.unlink()
        finally:
            target.write_bytes(before)
    assert inspect_export(cli, *graph, "--c-api", *first) == (pinned/"c100.h").read_bytes()
    print("C exports passed file, project, selector, evidence replay and late-edit checks")


def export_selection(folder):
    import test_interop as interop

    cli = folder / "bin/c100"
    engine = folder / "bin/c100-ir"
    root = folder / "select $dir"
    root.mkdir()
    entry, helper = root / "main.c100", root / "helper.c100"
    helper.write_text("module helper; pub i32 increment(i32 n){return n+1;}"
                      "pub T unused<T>(T n){return n;}")
    program = """module chosen; import helper;
        pub T spare<T>(T value){return value;}
        pub i32 first(i32 n){return helper.increment(n);}
        pub i32 first_more(i32 n){return n;}
        pub i32 unsupported(slice<i32> a){return a[0];}
        pub bool second(bool b){return !b;}
        i32 private(){return 4;}
    """
    entry.write_text(program)
    pins = root / "locks"
    bad = root / "refused"
    flags = ["--export", "second", "--export", "first"]

    def run(*args, status=0):
        env = dict(os.environ, C100_CC="/missing")
        if status:
            env.update(C100_LLC="/missing", C100_OPT="/missing", C100_LD="/missing")
        r = subprocess.run([cli, *args], cwd=folder, env=env, capture_output=True, timeout=30)
        assert r.returncode == status and (not r.stdout or args[0]=="emit-llvm" and not status), (args,r)
        assert not bad.exists() and not list(root.glob(".c100.*"))
        return r

    lock = ("lock", "--project", root, "--entry", "--c-api")
    run(*lock, *flags, "-o", pins)
    run(*lock, "--export", "first", "--verify", pins)
    run(*lock, "--export", "missing", "--verify", pins, status=1)
    graph = ("build", "--project", root, "--locked", pins)
    file = ("build", entry, "--locked", pins / "main.c100.lock")
    client = root / "client.c"
    client.write_text("""#include "c100.h"
#include <assert.h>
int main(void) {
    int32_t n=17;
    bool flag=true;
    assert(c100_chosen_first(INT32_MAX,&n)==1 && n==17);
    assert(!c100_chosen_first(41,&n) && n==42);
    assert(!c100_chosen_second(true,&flag) && !flag);
    return 0;
}
""")
    for level, args in [("0", graph), ("2", file)]:
        dest = root / level
        run(*args, "--export", "second", "--c-api", "-o", dest, "--opt", level, "--export", "first")
        header = (dest / "c100.h").read_bytes()
        assert header.index(b"c100_chosen_first(") < header.index(b"c100_chosen_second(")
        assert all(n not in header for n in (b"first_more",b"unsupported",b"increment",b"private",b"spare",b"unused"))
        names = interop.run("nm", "-D", "--defined-only", dest / "libc100.so").stdout.splitlines()
        assert {line.split()[-1] for line in names} == {"c100abi1_chosen_first_ii", "c100abi1_chosen_second_bb"}
        interop.link(client, root / "caller", dest)
        interop.run(root / "caller")
    assert (root / "0/c100.h").read_bytes()==(root / "2/c100.h").read_bytes()
    # Keep the original declaration named "unsupported" and verify that
    # its view is now admitted, including through a locked project graph.
    view = root / "view"
    run(*graph, "--export", "first", "--export", "unsupported", "--c-api", "-o", view)
    interop.first_view(root, view, "c100_chosen_unsupported")
    hidden = root / "hidden.c100"
    hidden.write_text("module hidden; struct Row{i32 item;};pub i32 first(){return 42;}"
                      "pub i32 private_row(slice_mut<Row> rows){return rows[0].item;}")
    assert run("build", hidden, "--export", "first", "--export", "private_row", "--c-api",
               "-o", bad, status=1).stderr.startswith(b"E0400 ")
    hidden.unlink()
    for name in ["missing", "increment", "private", "spare", "unused", "chosen.first", "fir",
                 "first second", "first\nsecond", "$(touch injected)", "*"]:
        run(*graph, "--export", "first", "--export", name, "--c-api", "-o", bad, status=1)
    assert not (folder / "injected").exists()
    for extra in [[], ["--print-result"], ["--c-api", "--export", "first"],
                  ["--c-api", "--export"], ["--c-api", "--export", ""]]:
        run(*graph, "--export", "first", "-o", bad, *extra, status=2)
    helper.write_text(helper.read_text()+"\n")
    assert run(*graph, "--export", "first", "--c-api", "-o", bad, status=1).stderr.startswith(b"E0304 ")
    helper.write_text(helper.read_text().rstrip())
    for suffix in ["pub i32 wrong(){return true;}", "void invalid(){#prove(false);}",
                   "T broken<T>(T x){return x+;}",
                   "i32 hidden(){return spare::<i32>(false);}",
                   "void forbidden(){auto p=alloc(0);free(p);}"]:
        entry.write_text(program+suffix)
        run(*file, "--c-api", *flags, "-o", bad, status=1)
    # Check the exact selector bound, including direct raw calls without the planner.
    names = [f"x{i}" for i in range(65)]
    entry.write_text("module many;"+"".join(f"pub i32 {n}(){{return 0;}}" for n in names))
    options = [arg for n in names[:64] for arg in ("--export", n)]
    run("build",entry,"--c-api",*options,"-o",root/"full")
    run("build",entry,"--c-api",*options,"--export",names[-1],"-o",bad,status=2)
    ir = run("emit-llvm",entry,"--export","x1","--c-api").stdout
    assert ir.count(b"define i32 @c100abi1_")==1 and b"@c100abi1_many_x1_i(" in ir
    run("emit-llvm",entry,"--export","x1",status=2)
    plain = b"module plain;pub i32 ok(){return 42;}"
    unused = b"pub T spare<T>(T value){return value;}"
    for mode in ["--c-api", "--c-api-header"]:
        # Appending a template without a concrete use emits no LLVM
        # function, declaration, or wrapper in either raw output.
        outputs = []
        for text in (plain, plain + unused):
            result = subprocess.run([engine, mode, "ok"], input=text, capture_output=True, timeout=10)
            assert result.returncode == 0 and not result.stderr and result.stdout
            outputs.append(result.stdout)
        assert outputs[0] == outputs[1]
        denied = subprocess.run([engine, mode, "spare"], input=plain + unused,
                                capture_output=True, timeout=10)
        assert denied.returncode == 1 and denied.stderr.startswith(b"E0301 ") and not denied.stdout
        for words in [["x1","x1"], [""], names]:
            raw = subprocess.run([engine,mode,*words], input=entry.read_bytes(), capture_output=True, timeout=10)
            assert raw.returncode==2 and not raw.stdout, (mode,words,raw.returncode)
    print("Standalone ABI selection passed C callers, exact symbols, graph checks and selector bounds")


def slot_batch(stamp):
    """Expand a compact test receipt into the adapter's named stat records."""
    prefix, tail = stamp.split(b"42 7 81 41c0\n"*2,1)
    names = [b"/proc/self/fd/6/cache\nroot\0",b"/proc/self/fd/7/.\0"]
    directory = b"42 7 81 41c0 "
    rows = (names[0]+directory+b"2 0 1.000000000 2.000000000\n"+
            names[1]+directory+b"3 40 3.000000000 4.000000000\n")
    if stamp.startswith(b"1"):
        names.append(b"/proc/self/fd/7/slot\0")
        rows += names[-1]
    return b"@"+prefix+b"".join(names)+rows+tail


def bad_slot_batches(stamp):
    raw = slot_batch(stamp)
    assert stamp.startswith(b"1")
    for bad in (raw[:-1], raw+b"+", raw.replace(b"cache\nroot",b"cache",1),
                raw.replace(b"/7/.\0",b"/7\0",1), raw.replace(b"/slot\0",b"/other\0",1),
                raw.replace(b"7 81",b"7 83",1), raw.replace(b"42 7",b"43 7",1),
                raw.replace(b"41c0",b"41ed"), raw.replace(b"41c0",b"a1ff"),
                raw.replace(b"3 40 ",b"0 40 "),raw.replace(b"4.000000000",b"4.00000000"),
                raw.replace(b"8180",b"a1ff"), raw.replace(b"8180 1 ",b"8180 2 ")):
        assert bad!=raw
        yield bad


def split_rows(rows):
    return b"".join(str(len(row)).encode()+b"\n"+row for row in rows[:-1])+rows[-1]


def proof_slots(planner):
    """Validate binary observations and all slot headers before a miss."""
    def check(raw,rc=2,expected=b""):
        result=subprocess.run([planner,"--compiler"],input=raw,capture_output=True,
                              timeout=8,env={"PATH":""})
        assert (result.returncode,result.stdout,result.stderr)==(rc,expected,b""),(
            raw[:100],result.returncode,result.stdout[:100],result.stderr[:100])

    # A clock request is exactly one byte. Read the monotonic sample
    # with no fallback helper available and bound the planner receipt.
    check(b"C\n")
    check(b"C\x00")
    check(b"CC")
    import time
    before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    result = subprocess.run([planner,"--compiler"],input=b"C",capture_output=True,
                            timeout=8,env={"PATH":""},check=True)
    after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
    stamp = int(result.stdout)
    assert before <= stamp <= after and result.stdout == f"{stamp}\n".encode()
    assert not result.stderr

    # A clock sample and its event are inseparable. Lookup misses
    # and rejected replays request fresh checked evidence. No other
    # error, malformed response or empty success may signal a retry.
    for raw,rc,event in ((b"JL100",0,b"A"),(b"JL003",3,b"D"),(b"JA100",0,b"H"),
                         (b"JA011",3,b"R"),(b"JA101",3,b"R")):
        before = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        result = subprocess.run([planner,"--compiler"],input=raw+b"\n",capture_output=True,
                                timeout=8,env={"PATH":""})
        after = time.clock_gettime_ns(time.CLOCK_MONOTONIC)
        assert result.returncode==rc and not result.stderr, result
        stamp = int(result.stdout[1:])
        assert before<=stamp<=after and result.stdout==event+f"{stamp}\n".encode()
    for bad in (b"J",b"JL100",b"JL000\n",b"JL101\n",b"JL013\n",b"JA110\n",b"JA000\n",
                b"JA001\n\0",b"JA011\n+",b"JL10-1\n",b"JA10256\n",b"JA1001\n",b"JX100\n"):
        check(bad)
    for code in (2,3,71,255):
        check(f"JA11{code}\n".encode(),4)

    # Bulk splitting must match independent single-row selection in
    # manifest order. Include repeated slot IDs, different row counts,
    # a single unframed result, and the full set of sixteen lemmas.
    bound = b"C100-CERT 1\nbound\n"
    for count in (1,4,16):
        manifest = bound+b"\0"
        product = bound
        expected = []
        for i in range(count):
            header = f"C100-LEMMA 1\nlocal {i}\n".encode()
            body = f"row {i}\n".encode()*(1+i%3)
            manifest += bytes((i%4,1+i%3))+header+b"\0"
            product += body
            expected.append(header+body)
        manifest += b"\xff"
        for i,row in enumerate(expected,1):
            check(b"S"+manifest+f"{i}\n".encode()+product,0,row)
        frame = b"G"+manifest+product+b"\0+"
        check(frame,0,split_rows(expected))
        for bad in (frame[:-1], frame+b"X", frame[:-3]+b"\0+", frame[:-2]+b"extra\n\0+",
                    frame.replace(b"row 0",b"row\x000"), frame.replace(b"bound",b"wrong",1)):
            check(bad)
    for n in (8192,8193):
        header = b"x"*(n-2)
        raw = b"G"+bound+b"\0\1\1"+header+b"\0\xff"+bound+b"x\n\0+"
        if n==8192:
            check(raw,0,header+b"x\n")
        else:
            check(raw)

    header = b"h"*8190
    for count in (16,17):
        many = b"G"+bound+b"\0"+(b"\1\1"+header+b"\0")*count+b"\xff"+bound+b"x\n"*count+b"\0+"
        if count==16:
            check(many,0,split_rows([header+b"x\n"]*count))
        else:
            check(many)

    def slot(number,payload=None,size=None):
        prefix=f"{number:02}\n42\n".encode()+b"42 7 81 41c0\n"*2
        if payload is None:
            return b"0"+prefix+b"++"
        if size is None:
            size=len(payload)
        stamp=f"42 7 82 8180 1 {size} 1.123456789 2.123456789\n+".encode()
        return b"1"+prefix+stamp+payload+b"+"

    head=b"C100-LEMMA 1\n"
    bound=b"C100-CERT 1\n"
    payload=head+b"row+\0\xff+\n"
    large=payload.ljust(8193,b"+")
    prefix=b"B"+bound+b"\0"+b"".join(bytes((n,1))+head+b"\0" for n in (34,9))+b"\xff"
    empty=slot(34)
    first=slot(34,payload)
    last=slot(9,payload)
    for valid in (empty,first,last,slot(34,large),slot(34,large,9000)):
        check(b"P"+valid,0,valid)
        check(b"P"+slot_batch(valid),0,valid)
    for bad in bad_slot_batches(first):
        check(b"P"+bad)
    for bad in (empty[:-1],first[:-1],last+b"+",slot(64),slot(34,b"unrelated"),
                slot(34,large[:-1],9000),slot(34,large+b"+"),slot(34,payload,len(payload)-1),
                first.replace(b"8180 1 ",b"8180 2 "),first.replace(b"41c0",b"41ed")):
        check(b"P"+bad)
    check(prefix+first+last+b"+",0,bound+b"row+\0\xff+\n"*2)
    check(prefix+empty+last+b"+",3)
    check(prefix+slot(34,large,9000)+last+b"+",3)
    # The first slot is absent. A damaged final row still invalidates
    # the entire lookup and must not authorize a fresh derivation.
    for bad in (b"",first,last[:-1],last+b"+",last.replace(b"109\n",b"110\n"),
                last.replace(b"8180 1 ",b"8180 2 "),last.replace(head,b"unrelated!!!\n")):
        check(prefix+empty+bad+b"+")


def certificate_cache(folder):
    from concurrent.futures import ThreadPoolExecutor
    import json

    cli = folder / "bin/c100"
    proof_slots(cli.with_name("c100-plan"))
    source = folder / "cache.c100"
    target = folder / "bound.cert"
    cache = folder / "private $ cache"
    data = (BUILD.parent/"examples/midpoint.c100").read_bytes()
    source.write_bytes(data)
    def run(*args, status=0):
        result = subprocess.run([cli,*args],cwd=folder,capture_output=True,timeout=15)
        assert result.returncode == status, (args,result.returncode,result.stderr[:300])
        if status:
            if status==1 and "--json" in args and "--certify" in args:
                report = json.loads(result.stdout)
                assert not result.stderr and not report["ok"] and report["certificate"]=="rejected"
                assert report["checked"]==[] and not report["native_code"]
            else:
                assert not result.stdout
            return
        return json.loads(result.stdout) if result.stdout else None

    def issue(hit, name="midpoint", root=source, art=target):
        report = run("prove",root,"--json","--proof-cache",cache,"--certify",name,"-o",art)
        if hit is not None:
            assert report["cacheHit"] is hit, report
        assert report["checked"] and not report["native_code"]
        assert report["cacheHit"] == (report["derive_ns"] == 0)
        assert report["replay_ns"] > 0 and report["cache_ns"] > 0
        assert report["lemmaHits"] == int(report["cacheHit"]) and report["lemmas"] == 1
        assert run("replay-proof",root,name,art)["certificate"] == "checked"

    issue(False)
    slot, = cache.iterdir()
    assert slot.name == "c100-proof-34" and cache.stat().st_mode & 0o777 == 0o700
    lemma = slot.read_bytes()
    proof = target.read_bytes()
    assert lemma == proof.replace(b"C100-CERT", b"C100-LEMMA").replace(
        b"module demo\nfunction midpoint\n", b"module *\nfunction *\n")
    run("replay-proof",source,"midpoint",slot,status=1)
    issue(True)
    source.write_bytes(b"// independent binding\n"+data.replace(b"midpoint",b"lower").replace(b"demo",b"fresh"))
    issue(True,"lower")
    assert b"module fresh\nfunction lower\n" in target.read_bytes() and slot.read_bytes()==lemma
    source.write_bytes(data.replace(b"/ 2",b"/ 66"))
    issue(False)
    assert b"/66\n" in slot.read_bytes()
    source.write_bytes(data)
    issue(False)

    # A complete hit still needs replay and never invokes the constructor.
    # Poisoning an otherwise well-formed row must force fresh evidence.
    stream = folder / "bin/c100-ir"
    actual = folder / "bin/real-ir"
    stream.rename(actual)
    poisoned = lemma.replace(b"lin 4 1 1 1", b"lin 4 1 1 0")
    assert poisoned != lemma
    try:
        # A worker can exit zero with unmatched output ending in '}'.
        # Neither a fresh split nor a hit may publish that transaction.
        stream.write_text("""#!/bin/sh
set -eu
if [ "$1" = --replay-proof-project-locked ]; then
    "${0%/*}/real-ir" "$@"
    echo '{}'
    exit 0
fi
exec "${0%/*}/real-ir" "$@"
""")
        stream.chmod(0o700)
        target.write_bytes(b"previous")
        args = ("prove",source,"--certify","midpoint","-o",target,"--json")
        empty = folder/"cold receipt"
        for flags in ((),("--proof-cache",cache),("--proof-cache",empty)):
            run(*args,*flags,status=2)
            assert target.read_bytes()==b"previous" and slot.read_bytes()==lemma
        assert not list(empty.iterdir())
        target.write_bytes(proof)
        stream.write_text('#!/bin/sh\n[ "$1" != --certify-project-locked ] || exit 2\n'
                          'exec "${0%/*}/real-ir" "$@"\n')
        stream.chmod(0o700)
        issue(True)
        slot.write_bytes(poisoned)
        request = ("prove",source,"--certify","midpoint","--proof-cache",cache)
        run(*request,"-o",target,status=2)
        assert slot.read_bytes()==poisoned and target.read_bytes()==proof
    finally:
        actual.replace(stream)
    for bad in (poisoned, lemma[:-1], lemma+b"\0", lemma+b"x"*8192,
                lemma.replace(b"linear-v1", b"linear-v0"), lemma.replace(b"u32",b"u16"),
                lemma.replace(b"x86_64",b"arm64")):
        assert bad != lemma
        slot.write_bytes(bad)
        issue(False)
        assert slot.read_bytes()==lemma and target.read_bytes()==proof

    for invalid in ((*request,"-o",slot), (*request,"-o",target,"--proof-cache",cache),
                    ("replay-proof",source,"midpoint",target,"--proof-cache",cache)):
        run(*invalid,status=2)
    cache.chmod(0o755)
    run(*request,"-o",target,status=2)
    cache.chmod(0o700)
    link = folder / "indirect-cache"
    link.symlink_to(cache)
    for path in (link,link/"child"):
        run(*request[:-1],path,"-o",target,status=2)
    assert not (cache/"child").exists()
    slot.write_bytes(b"unrelated")
    run(*request,"-o",target,status=2)
    assert slot.read_bytes()==b"unrelated"
    slot.unlink()
    slot.symlink_to(source)
    run(*request,"-o",target,status=2)
    slot.unlink()
    os.link(source,slot)
    run(*request,"-o",target,status=2)
    slot.unlink()
    os.mkfifo(slot)
    run(*request,"-o",target,status=2)
    slot.unlink()
    assert target.read_bytes()==proof and source.read_bytes()==data

    # Concurrent writers collide in four slots. Check every returned
    # artifact individually, including commands that lost an eviction.
    def writer(n):
        root = folder / f"thread{n}.c100"
        root.write_bytes(data.replace(b"/ 2", f"/ {2+n%4+64*(n//4)}".encode()))
        issue(None, root=root, art=root.with_suffix(".cert"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(writer,range(16)))
    assert len(list(cache.iterdir()))==4 and all(p.name.startswith("c100-proof-") for p in cache.iterdir())
    # Derive a diamond with a repeated leaf. Reusing one wrapper as
    # the entry must exclude its former sibling from the header.
    def interval(name, expr):
        return (f"#pure u32 {name}(u32 x,u32 y)#requires(x<=y)"
                f"#ensures(x<=result&&result<=y){{return {expr};}}")
    source.write_text("module local;"+interval("half","x+(y-x)/2")+
                      interval("low","half(x,x)")+interval("high","half(y,y)")+
                      interval("range","half(low(x,x),high(y,y))"))
    graph = folder / "graph"
    def bundle(name):
        return run("prove",source,"--certify",name,"--proof-cache",str(graph)+"/","-o",target,"--json")
    # Split once and validate all four rows before replacing even
    # the first slot. A corrupted bulk frame or a truncated publication
    # decision must also preserve the previous certificate.
    planner = folder/"bin/c100-plan"
    original = planner.with_suffix(".original")
    prior = target.read_bytes()
    planner.rename(original)
    try:
        planner.write_text("""#!/bin/sh
set -eu
tool=${0%/*}/c100-plan.original
if [ "${1:-}" != --compiler ]; then exec "$tool" "$@"; fi
cat > plan.frame.$$
case $(head -c1 plan.frame.$$) in
    G)
        echo batch >> splits
        cp plan.frame.$$ bulk
        case $(cat fault) in
            fail) "$tool" --compiler < plan.frame.$$; exit 2 ;;
            corrupt) "$tool" --compiler < plan.frame.$$; echo x; exit 0 ;;
            short) "$tool" --compiler < plan.frame.$$ | head -c -1; exit 0 ;;
            huge) echo 8193; exit 0 ;;
            swapped) cat reversed; exit 0 ;;
        esac ;;
    T)
        cp plan.frame.$$ captured
        if [ "$(cat fault)" = late ]; then
            "$tool" --compiler < plan.frame.$$
            set -- graph/.c100.*/4
            printf x >> "$1"
            exit 0
        fi
        if [ "$(cat fault)" = truncate ]; then echo W; echo '{}'; exit 0; fi ;;
esac
exec "$tool" --compiler < plan.frame.$$
""")
        planner.chmod(0o700)
        for fault in ("fail","corrupt","short","huge","swapped","late","truncate"):
            (folder/"fault").write_text(fault)
            (folder/"splits").write_text("")
            run("prove",source,"--certify","range","--proof-cache",graph,"-o",target,"--json",status=2)
            assert (folder/"splits").read_bytes()==b"batch\n"
            assert target.read_bytes()==prior and not list(graph.iterdir())
            if fault=="fail":
                def split(raw):
                    return subprocess.run([original,"--compiler"],input=raw,env={"PATH":""},
                                          timeout=10,check=True,capture_output=True).stdout
                batch = (folder/"bulk").read_bytes()
                assert batch.startswith(b"G") and batch.endswith(b"\0+")
                manifest,product = batch[1:-2].split(b"\xff",1)
                rows = [split(b"S"+manifest+b"\xff"+f"{i}\n".encode()+product) for i in range(1,5)]
                assert split(batch)==split_rows(rows)
                assert rows[0]!=rows[1]
                (folder/"reversed").write_bytes(split_rows([rows[1],rows[0],*rows[2:]]))
    finally:
        original.replace(planner)

    def transaction(frame,status=2):
        checked = subprocess.run([planner,"--compiler"],input=frame,capture_output=True,env={"PATH":""},timeout=5)
        assert checked.returncode==status and not checked.stderr,checked
        if status:
            assert not checked.stdout
        else:
            plan,report = checked.stdout.split(b"\n",1)
            assert plan==b"WWWW"
            return json.loads(report)

    captured = (folder/"captured").read_bytes()
    import re
    match = re.search(rb'S\d+\nD\d+\nP\d+\nC\d+\nE\d+\n',captured)
    assert match
    def clocks(times):
        return captured[:match.start()]+times+captured[match.end():]
    elapsed = transaction(clocks(b"S100\nD130\nP170\nC220\nE280\n"),0)
    assert (elapsed["derive_ns"],elapsed["replay_ns"],elapsed["cache_ns"])==(40,50,90)
    retry = transaction(clocks(b"S0\nA10\nR50\nD100\nP110\nC160\nE9000000000000000000\n"),0)
    assert (retry["derive_ns"],retry["replay_ns"],retry["cache_ns"])==(10,90,8999999999999999900)
    for bad in (b"S10\nD20\nP0\nC30\nE50\n", b"S01\nD2\nP3\nC4\nE5\n",
                b"S10\nD20\nP30\nE50\n", b"S10\nA20\nH30\nE40\n",
                b"S10\nD20\nP30\nC40\nE9223372036854775808\n"):
        transaction(clocks(bad))
    for damaged in (captured[:-1],captured+b"+",captured[:-2]+b"X+",
                    captured.replace(b'"function":"range"',b'"function":"wrong"')):
        transaction(damaged)
    cold = bundle("range")
    assert not cold["cacheHit"] and cold["lemmas"] == 4
    assert bundle("range")["cacheHit"]
    assert bundle("low")["lemmaHits"] == 2 and bundle("high")["cacheHit"]
    assert bundle("half")["cacheHit"]
    assert len(list(graph.iterdir()))==4
    source.write_bytes(source.read_bytes().replace(b"/2;",b"/66;"))
    changed = bundle("range")
    assert not changed["cacheHit"] and changed["lemmaHits"] == 0
    assert b"/66\n" in target.read_bytes()
    assert run("replay-proof",source,"range",target)["certificate"] == "checked"
    # A checked arithmetic key binds every initializer and comparison.
    # A stale record must not authorize an overflow in an unused local.
    graph = folder / "affine"
    shift = ("module shift;u32 next(u32 x)#requires(x<4294967295)"
             "#ensures(result==x){auto y=x+1;return x+0;}")
    source.write_text(shift)
    assert bundle("next")["lemmaHits"] == 0
    assert bundle("next")["cacheHit"]
    source.write_text(shift.replace("auto y","auto renamed"))
    assert bundle("next")["cacheHit"]
    source.write_text(shift.replace("x<4294967295","x<4294967294"))
    assert not bundle("next")["cacheHit"]
    last = target.read_bytes()
    source.write_text(shift.replace("x<4294967295","x<=4294967295"))
    run("prove",source,"--certify","next","--proof-cache",graph,"-o",target,"--json",status=1)
    assert target.read_bytes() == last

    # A comparator can be retrieved as an independent entry. Its own
    # branch key must match even when first issued inside an equality.
    source.write_bytes((BUILD.parent/"std/mem.c100").read_bytes().replace(b"module std.mem;",b"module local;"))
    graph = folder / "equality"
    assert bundle("equal")["lemmaHits"] == 0
    assert bundle("equal")["cacheHit"] and bundle("compare")["cacheHit"]

    # Imported byte-map and fold goals occupy separate records. Changing
    # one child invalidates its parent but leaves its sibling reusable.
    helper = folder / "transform.c100"
    helper.write_text("module transform;pub u8 decode(u8 x){if(x<10){return 3;}return x-5;}"
                      "pub u32 join(u8 x,u8 y){return cast<u32>(y)*16+cast<u32>(x);}")
    source.write_text("module app;import transform;"
                      "u32 unit(slice<u8> a,usize i)#requires(i<=a.len&&a.len-i>=2){"
                      "return transform.join(transform.decode(a[i]),transform.decode(a[i+1]));}")
    graph = folder / "mapped"
    cold = bundle("unit")
    assert cold["lemmas"] == 3 and cold["lemmaHits"] == 0
    assert bundle("unit")["cacheHit"]
    assert all(child["module"] == "transform" for child in cold["dependencies"])
    for old,new in (("x-5","x-6"),("*16","*17")):
        helper.write_text(helper.read_text().replace(old,new))
        changed = bundle("unit")
        assert not changed["cacheHit"] and changed["lemmaHits"] == 1, changed
        assert bundle("unit")["cacheHit"]
    # An invalid dependency leaves the published proof untouched.
    last = target.read_bytes()
    helper.write_text(helper.read_text().replace("cast<u32>(y)","cast<u32>(x)"))
    run("prove",source,"--certify","unit","--proof-cache",graph,"-o",target,"--json",status=1)
    assert target.read_bytes() == last

    print("Direct lemma rebinding, replay on hits, tampering, slot safety and collisions passed")


def proof_issue_schedule(folder):
    """Drive the checked scheduler through an actual locked project."""
    import json
    import shutil
    root = folder/"scheduled proof"
    project = root/"source"
    proxy = root/"bin"
    project.mkdir(parents=True)
    proxy.mkdir()
    original = folder/"bin"
    cli = proxy/"c100"
    shutil.copy2(original/"c100",cli)
    worker = proxy/"c100-ir"
    worker.write_text("""#!/bin/sh
set -eu
case $1 in
    --certify-project-locked) printf D >> steps ;;
    --replay-proof-project-locked)
        printf A >> steps
        case $FAULT in
            fatal) printf 'worker stopped' >&2; exit 71 ;;
            empty) exit 0 ;;
            warning) printf 'unexpected' >&2 ;;
            reject)
                if [ ! -e retry ]; then touch retry; printf 'rejected' >&2; exit 1; fi ;;
        esac ;;
esac
exec "$REAL/c100-ir" "$@"
""")
    planner = proxy/"c100-plan"
    planner.write_text("""#!/bin/sh
set -eu
if [ "${1:-}" != --compiler ]; then exec "$REAL/c100-plan" "$@"; fi
cat > request.$$
case "$FAULT/$(head -c2 request.$$)" in
    drop/JA) exit 0 ;;
    dirty/B*) printf 'lookup failure' >&2; exit 3 ;;
esac
exec "$REAL/c100-plan" "$@" < request.$$
""")
    for path in (worker,planner):
        path.chmod(0o700)
    source = (folder/"examples/midpoint.c100").read_text().replace("module demo;","module demo; import other;")
    (project/"main.c100").write_text(source)
    (project/"other.c100").write_text("module other;")
    env = dict(os.environ,REAL=str(original),FAULT="")
    subprocess.run([cli,"lock","--project",project,"--entry","-o","pins"],
                   cwd=root,env=env,check=True,capture_output=True,timeout=20)
    cache, certificate, steps = root/"cache",root/"artifact",root/"steps"

    def issue(fault, expected, status=0):
        steps.write_bytes(b"")
        certificate.write_bytes(b"previous")
        prior = {p:p.read_bytes() for p in cache.glob("*")}
        result = subprocess.run([cli,"prove","--project",project,"--entry","--locked","pins",
                                 "--certify","midpoint","--proof-cache",cache,"--json","-o",certificate],
                                cwd=root,env=dict(env,FAULT=fault),capture_output=True,timeout=20)
        assert result.returncode==status and steps.read_text()==expected,(fault,steps.read_text(),result)
        assert not list(root.rglob(".c100.*"))
        if status:
            assert not result.stdout and certificate.read_bytes()==b"previous"
            assert {p:p.read_bytes() for p in cache.iterdir()}==prior
            if fault=="fatal":
                assert result.stderr==b"worker stopped"
            return
        report = json.loads(result.stdout)
        assert not result.stderr and report["checked"] and report["cacheHit"]==(expected=="A")
        assert (report["derive_ns"]==0)==(expected=="A")
        return certificate.read_bytes()

    issued = issue("", "DA")
    assert issue("", "A")==issued
    for fault in ("empty","warning","drop"):
        issue(fault,"A",2)
    issue("dirty","",2)
    issue("fatal","A",71)
    assert issue("reject","ADA")==issued
    assert issue("", "A")==issued
    print("Checked proof scheduling preserved replay, retry, worker status and rollback")


def proof_publication_races(folder):
    """Mutate cache inputs after transaction validation and before rename."""
    import json
    import shutil

    root = folder / "proof publication"
    proxy = root / "bin"
    proxy.mkdir(parents=True)
    cli = proxy / "c100"
    shutil.copy2(folder / "bin/c100", cli)
    worker = proxy / "c100-ir"
    worker.write_text('#!/bin/sh\n[ "$1" != --certify-project-locked ] || touch constructed\n'
                      'exec "${REAL%/*}/c100-ir" "$@"\n')
    worker.chmod(0o700)
    shim = proxy / "c100-plan"
    real = folder / "bin/c100-plan"
    shim.write_text(r'''#!/bin/sh
set -eu
if [ "${1:-}" != --compiler ]; then exec "$REAL" "$@"; fi
cat > frame.$$
case $(head -c1 frame.$$) in
    T)
        "$REAL" "$@" < frame.$$
        case $EDIT in
            early) cp rival "$SLOT" ;;
            replace) cp "$SLOT" twin; mv -T twin "$SLOT" ;;
            bytes) cp rival "$SLOT" ;;
            unrelated) printf unrelated > "$SLOT" ;;
            staged) set -- cache/.c100.*/1; printf extra >> "$1" ;;
            linked) ln cache/.c100.*/1 linked ;;
            product) set -- .c100.*/product; printf extra >> "$1" ;;
            directory) mv cache old; mkdir -m 700 cache ;;
        esac
        exit 0 ;;
    Q)
        cp frame.$$ captured
        "$REAL" "$@" < frame.$$
        if [ "$EDIT" = late ]; then cp rival "$SLOT"; fi
        if [ "$EDIT" = source ]; then printf '\n// changed after slot review\n' >> main.c100; fi
        exit 0 ;;
esac
exec "$REAL" "$@" < frame.$$
''')
    shim.chmod(0o700)
    # Model both coreutils conventions and genuine publication errors.
    mover = proxy / "mv"
    mover.write_text("""#!/bin/sh
if [ "$1" = -Tn ]; then
    case "$EDIT" in
        skip0|skip1) cp rival "$SLOT"; exit "${EDIT#skip}" ;;
        invalid) printf unrelated > "$SLOT"; exit 1 ;;
        failed) exit 1 ;;
    esac
fi
exec "$MV" "$@"
""")
    mover.chmod(0o700)
    env = dict(os.environ, MV=shutil.which("mv"), PATH=f"{proxy}:{os.environ['PATH']}")
    src, out, cache = root / "main.c100", root / "artifact", root / "cache"
    slot = cache / "c100-proof-34"
    text = (folder / "examples/midpoint.c100").read_text()

    def issue(change, divisor=2, status=0):
        src.write_text(text.replace("/ 2", f"/ {divisor}"))
        out.write_bytes(b"previous")
        result = subprocess.run([cli, "prove", src, "--json", "--proof-cache", cache,
                                 "--certify", "midpoint", "-o", out], cwd=root, timeout=15,
                                env=dict(env, EDIT=change, REAL=str(real), SLOT=str(slot)),
                                capture_output=True)
        assert result.returncode == status, (change, result)
        if status:
            assert not result.stdout and out.read_bytes() == b"previous"
        else:
            assert not json.loads(result.stdout)["cacheHit"]
            subprocess.run([cli, "replay-proof", src, "midpoint", out], cwd=root, check=True,
                           timeout=15, env=dict(os.environ, REAL=str(real), EDIT=""),
                           capture_output=True)

    # The last slot review can take long enough for a save. A failed
    # proof must leave both the existing artifact and the cache alone.
    issue("source", status=2)
    assert src.read_text().endswith("// changed after slot review\n")
    assert not slot.exists(), "published a lemma from a stale source"
    # All three valid goals collide. Preserve a newly created slot,
    # even after the final decision, and an inode replaced in place
    # with exactly the original bytes.
    issue("", 130)
    rival = slot.read_bytes()
    slot.rename(root / "rival")
    for change in ("early", "late", "skip0", "skip1"):
        issue(change)
        assert slot.read_bytes() == rival
        slot.unlink()
    issue("failed", status=2)
    assert not slot.exists()
    issue("invalid", status=2)
    assert slot.read_bytes() == b"unrelated"
    slot.unlink()
    issue("", 66)
    prior = slot.read_bytes()
    for divisor in (66, 2):  # direct hit, then a colliding replacement
        issue("source", divisor, status=2)
        assert src.read_text().endswith("// changed after slot review\n")
        assert slot.read_bytes() == prior
    issue("replace")
    assert slot.read_bytes() == prior
    issue("bytes")
    assert slot.read_bytes() == rival
    for change in ("staged", "linked", "product", "directory"):
        issue(change, status=2)
        if change == "linked":
            assert (root / "linked").is_file()
        if change == "directory":
            cache.rmdir()
            (root / "old").rename(cache)
        assert list(cache.iterdir()) == [slot] and slot.read_bytes() == rival
    issue("unrelated", status=2)
    assert slot.read_bytes() == b"unrelated"
    (root / "constructed").unlink()
    issue("", status=2)
    assert not (root / "constructed").exists()
    slot.unlink()
    issue("")
    receipt = (root / "captured").read_bytes()
    assert receipt.startswith(b"QTB")
    for bad in (receipt[:-1], receipt+b"+", receipt[:-3]+b"Z\0+",
                receipt.replace(b"+W\0C100", b"+-\0C100", 1),
                receipt.replace(b"\xff034\n", b"\xff033\n", 1),
                receipt.replace(b"\000034\n", b"\000033\n", 1)):
        assert bad != receipt
        checked = subprocess.run([real, "--compiler"], input=bad, capture_output=True, timeout=10)
        assert checked.returncode == 2 and not checked.stdout, checked
    print("Proof publication preserved competing records and rejected stale staging and receipts")


def certificate_publication(folder):
    """The public proof must match the one verified for this graph."""
    import json
    import shutil

    root = folder / "proof destination"
    proxy = root / "bin"
    proxy.mkdir(parents=True)
    cli = proxy / "c100"
    shutil.copy2(folder / "bin/c100", cli)
    shim = proxy / "c100-ir"
    shim.write_text(r'''#!/bin/sh
set -eu
"$REAL" "$@"
[ "$1" = --replay-proof-project-locked ] || exit 0
case "$EDIT" in
    append) printf ' ' >> "$TARGET" ;;
    replace) cp "$TARGET" same; mv -T same "$TARGET" ;;
    create) printf winner > "$TARGET" ;;
    bytes) set -- .c100.*/product; printf x | dd of="$1" bs=1 seek=42 conv=notrunc status=none ;;
    linked) ln .c100.*/product alias ;;
    moved) mv dest old; mkdir dest ;;
esac
''')
    shim.chmod(0o700)
    planner = proxy / "c100-plan"
    planner.write_text(r'''#!/bin/sh
set -eu
if [ "$EDIT" = reviewed ] && [ "${1:-}" = --compiler ]; then
    cat > request.$$
    "$PLAN" "$@" < request.$$
    if [ "$(head -c1 request.$$)" = Q ]; then printf ' ' >> "$TARGET"; fi
    exit 0
fi
if [ "$EDIT" = late ] && [ "${1:-}" = --interpret ]; then
    cat > request
    "$PLAN" "$@" < request
    if [ "$(head -c3 request | tail -c2)" = ZD ]; then printf winner > "$TARGET"; fi
    exit 0
fi
exec "$PLAN" "$@"
''')
    planner.chmod(0o700)
    src, dep, pin, out = [root/name for name in ("main.c100","other.c100","pin","evidence")]
    text = (folder / "examples/midpoint.c100").read_text().replace("module demo;", "module demo;import other;")
    src.write_text(text)
    dep.write_text("module other; pub i32 value(){return 1;}")
    subprocess.run([folder / "bin/c100", "lock", src, "-o", pin], check=True, timeout=15)
    snapshot = {p:p.read_bytes() for p in (src, dep, pin)}
    cache = root / "lemmas"
    cached = ("--proof-cache", cache)

    def issue(edit, target, *flags, path=out, status=2, project=False):
        args = ("--project", root, "--entry") if project else (src, "--locked", pin)
        cmd = [cli,"prove",*args,"--certify","midpoint","--json","-o",path,*flags]
        proc = subprocess.run(cmd, cwd=root, capture_output=True, timeout=15,
                              env=dict(os.environ, EDIT=edit, TARGET=str(target),
                                       PLAN=str(folder/"bin/c100-plan"), REAL=str(folder/"bin/c100-ir")))
        assert proc.returncode == status, (cmd, proc)
        if status:
            assert not proc.stdout and proc.stderr, proc
            if edit == "reviewed" and project and target == dep:
                assert proc.stderr.startswith(b"E0304 at "), proc
        else:
            return json.loads(proc.stdout)

    for edit in ("create", "late"):
        issue(edit, out)
        assert out.read_bytes() == b"winner"
        out.unlink()
    out.write_bytes(b"previous")
    for edit,target in (("append",src), ("replace",src), ("append",pin), ("replace",pin),
                        ("append",dep), ("bytes",None), ("linked",None), ("replace",out)):
        issue(edit, target, *cached)
        assert out.read_bytes() == b"previous" and not list(cache.iterdir())
        if target in snapshot:
            target.write_bytes(snapshot[target])
    # Change the graph or destination after the planner has checked
    # every slot. No lemma may escape from a rejected publication.
    for target in (src, pin, dep, out):
        before = target.read_bytes()
        issue("reviewed", target, *cached)
        assert target.read_bytes() == before + b" "
        assert not list(cache.iterdir())
        target.write_bytes(before)
        assert out.read_bytes() == b"previous"
    for target in (src, dep):
        issue("reviewed", target, *cached, project=True, status=1 if target == dep else 2)
        assert target.read_bytes() == snapshot[target] + b" "
        assert out.read_bytes() == b"previous" and not list(cache.iterdir())
        target.write_bytes(snapshot[target])
    issue("bytes", None, project=True)
    assert out.read_bytes() == b"previous"
    destination = root / "dest"
    destination.mkdir()
    (destination / "proof").write_bytes(b"previous")
    issue("moved", None, path=destination/"proof")
    assert (root/"old/proof").read_bytes()==b"previous" and not list(destination.iterdir())
    assert not issue("", None, *cached, status=0)["cacheHit"]
    before = {p:(p.stat().st_ino,p.read_bytes()) for p in (*cache.iterdir(), out)}
    issue("append", dep, *cached)
    assert before == {p:(p.stat().st_ino,p.read_bytes()) for p in (*cache.iterdir(), out)}
    dep.write_bytes(snapshot[dep])
    assert issue("", None, *cached, status=0)["cacheHit"]
    subprocess.run([folder/"bin/c100","replay-proof",src,"midpoint",out,"--locked",pin],
                   check=True, capture_output=True, timeout=15)
    print("Standalone proof publication preserved graph, evidence, directory and cache consistency")


def rule_pins(folder):
    """A matching proof is required on every request, including cache hits."""
    import json
    import re
    import shutil

    cli = folder / "bin/c100"
    root = folder / "rule pins"
    root.mkdir()
    source = root / "main.c100"
    source.write_bytes((BUILD.parent/"examples/midpoint.c100").read_bytes())
    proof = root / "proof $(touch BAD)\nfile"
    out, pin, cache = root / "app", root / "lock", root / "cache"
    env = dict(os.environ, C100_REPORT_CACHE="1", C100_OPT="off")
    valid = "midpoint@ordered-quotient-v1"
    wrong = "midpoint@ordered-calls-v1"
    good = ("--require-cert",valid,proof)
    bad = ("--require-cert",wrong,proof)
    plain = ("--require-cert","midpoint",proof)

    def run(*args, status=0, data=b"", **tools):
        result = subprocess.run([cli,*args],cwd=root,input=data,capture_output=True,
                                env=dict(env,**tools),timeout=30)
        assert result.returncode == status, (args,result)
        return result

    # The standalone spellings must be complete and collision-free.
    table = (BUILD.parent/"bootstrap/certificate.c").read_text()
    rules = re.findall(r'^    \[\w+\]=\{"([a-z0-9-]+-v[12])",', table, re.M)
    assert len(set(rules)) == len(rules) >= 29
    valid_packs = ("64:16:48:8:32:32","32:8:16:8:8:8","64:8:55:8:47:32")
    for layout in (*valid_packs,"64:16:49:8:32:32","64:16:48:8:31:32","64:16:39:8:32:32",
                   "64:16:048:8:32:32","64:16:48:0:32:32","64:16:48:8::32","64:16:48:8:32",
                   "64:16:48:8:32:32:","64:16:-1:8:32:32","64:16:4294967344:8:32:32","16:8:8:8:0:8"):
        selector = ("f@unsigned-pack-v1="+layout).encode()
        frame = b"check\0src\0--require-cert\0"+selector+b"\0cert\0\0"
        invoke(folder/"bin/c100-plan",frame,0 if layout in valid_packs else 2)
    for layout in ("64:0:32","16:8:8","32:13:16","64:56:8","64:032:8","64:57:8",
                   "64:32","64:8:8:","16:0:16","64:-1:8","64:0:0","65536:0:32"):
        selector = ("f@unsigned-field-v1="+layout).encode()
        frame = b"check\0src\0--require-cert\0"+selector+b"\0cert\0\0"
        valid_layout = layout in ("64:0:32","16:8:8","32:13:16","64:56:8")
        invoke(folder/"bin/c100-plan",frame,0 if valid_layout else 2)
    for rule in rules:
        request = b"check\0src\0--require-cert\0f@" + rule.encode() + b"\0cert\0\0"
        invoke(folder/"bin/c100-plan", request, 0)
        invoke(folder/"bin/c100-plan", request.replace(b"\0cert", b"x\0cert"), 2)
    run("lock",source,"-o",pin)
    run("prove",source,"--certify","midpoint","-o",proof)
    evidence = proof.read_bytes()
    # A genuine proof in the working directory must not make a missing
    # artifact operand succeed or publish an accidentally unlocked build.
    previous = root / "previous"
    previous.write_bytes(b"keep")
    for flag in ("--locked", "--root", "--json"):
        (root / flag).write_bytes(evidence)
        for command in (("check", source), ("build", source, "-o", previous)):
            assert not run(*command, *plain[:2], flag, status=2).stdout
        assert previous.read_bytes() == b"keep"
        run("check", source, *plain[:2], "./" + flag, "--locked", pin)
    expected = json.loads(run("replay-proof",source,"midpoint",proof).stdout)
    assert expected["rule"] == "ordered-quotient-v1" and "requiredRule" not in expected
    for _ in range(2):
        report = json.loads(run("replay-proof",source,valid,proof,"--json").stdout)
        assert report == dict(expected,requiredRule=expected["rule"])
        assert run("replay-proof",source,wrong,proof,status=1).stderr.startswith(b"E0700 ")
    for name in ("@ordered-quotient-v1","midpoint@","midpoint@@ordered-quotient-v1",
                 valid+"@"+valid, valid+"\n",valid+"=1",valid.upper(),
                 valid.replace("v1","v2"),"midpoint@unknown", valid[:-1]+"é"):
        run("check",source,"--require-cert",name,proof,status=2)
    for pair in ((*plain,*good),(*good,*plain),(*good,*bad),(*good,*good)):
        run("check",source,*pair,status=2)
    # JSON check identifies obligations by name. Keep repeated plain
    # checks outside this report compatible with existing invocations.
    for args in ((*plain,*plain), (*good,*plain), (*good,*bad),
                 (*good,"--json"), ("--require-cert",valid,"--locked"),
                 ("--require-cert","malicious\"key",proof),
                 ("--require-cert",valid+'","ok":true',proof),
                 ("--require-cert","digit@byte-predicate-v1="+"0"*63+'"',proof)):
        for subject in ((source,), ("--project",root,"--entry")):
            assert not run("check",*subject,"--json",*args,status=2).stdout
    assert not run("check","--project",root,"--json",*good,status=2).stdout
    for provider in (root/"symlink",root/"fifo"):
        if provider.name == "fifo":
            os.mkfifo(provider)
        else:
            provider.symlink_to(proof)
        broken = run("check",source,"--json",*good[:2],provider,status=2)
        assert json.loads(broken.stdout)["certificate"] == "tool failure" and not broken.stderr
    # Trigger edits immediately after real replay. A racing update must
    # never publish the previously buffered success, including in a project.
    proxy = root/"proxy"
    proxy.mkdir()
    shutil.copy2(cli,proxy/"c100")
    (proxy/"c100-plan").symlink_to(cli.with_name("c100-plan"))
    engine = proxy/"c100-ir"
    engine.write_text('#!/bin/sh\nset -eu\n"$ENGINE" "$@"\n'
                      'if [ "$1" = --replay-proof-project-locked ]; then printf x >> "$EDIT"; fi\n')
    engine.chmod(0o700)
    for subject in ((source, "--locked", pin), ("--project", root, "--entry")):
        for change in ((proof, source, pin) if pin in subject else (proof, source)):
            old = change.read_bytes()
            result = subprocess.run([proxy/"c100","check",*subject,"--json",*good],
                                    env=dict(env,ENGINE=str(cli.with_name("c100-ir")),EDIT=str(change)),
                                    capture_output=True,timeout=10)
            assert result.returncode == 2 and not result.stdout and change.read_bytes() == old+b"x", result
            change.write_bytes(old)
    # A replay worker returning success must supply exactly the receipt
    # bound to this selector. The outer summary consumes all rows in order.
    checked = run("check",source,"--json").stdout
    receipt = run("replay-proof",source,valid,proof).stdout
    approved = run("check",source,"--json",*good).stdout
    def frame(*selectors):
        return b"\0U"+checked+b"\0"+b"".join(s.encode()+b"\0" for s in selectors)+b"\0"
    def summary(raw, expected=b""):
        result = subprocess.run([folder/"bin/c100-plan","--interpret"],input=raw,
                                capture_output=True,timeout=5,env={"PATH":""})
        assert (result.returncode,result.stdout,result.stderr)==(0 if expected else 2,expected,b""),result

    row = b"0"+receipt+b"\0"
    target = frame(valid)
    summary(target+row+b"\0",approved)
    for invalid in (target+b"\0",target+row,target+row*2+b"\0",target+b"1R\0\0\0",
                    frame(valid,valid)+row*2+b"\0",frame(valid,"other")+row+b"\0",
                    frame("other",valid)+row*2+b"\0",target.replace(checked,checked*2)+row+b"\0"):
        summary(invalid)

    rejected = run("check",source,"--json",*bad,status=1).stdout
    diagnostic = b"700\n"+rejected.split(b',"certificate":')[0]+b"}\n"
    failure = b"1R\0"+run("replay-proof",source,wrong,proof,status=1).stderr+b"\0"
    summary(frame(wrong)+failure+diagnostic+b"\0\0",rejected)
    for stale in (diagnostic.replace(b'"revision":"r',b'"revision":"rx'),
                  diagnostic.replace(b'E0700',b'E0301'),diagnostic.replace(b'for midpoint',b'for other'),
                  diagnostic+diagnostic):
        summary(frame(wrong)+failure+stale+b"\0\0")
    summary(frame(wrong)+b"2M\0"+diagnostic+b"\0\0")
    summary(frame(wrong)+failure+diagnostic+b"\0"+row+b"\0")

    # Installed joins read bounded regular files directly. The launcher
    # retains the revision it received before replay and supplies the
    # successful prefix length, independent of any worker output.
    rev=json.loads(checked)["revision"][1:].encode()
    swapped=checked.replace(rev,b"0"*16)
    assert checked!=swapped
    def attached(raw,*parts,expected=b""):
        attached_plan(folder/"bin/c100-plan",root,raw,*parts,expected=expected)
    def command(name,tail):
        return b"\0U"+rev+b"\n"+name.encode()+b"\0\0"+tail
    attached(b"\0V",checked,expected=rev+b"\n")
    attached(b"\0V",checked+checked)
    attached(b"\0H"+valid.encode()+b"\0",receipt,expected=b"ok\n")
    attached(b"\0H"+valid.encode()+b"\0",receipt+b"\0")
    request=command(valid,b"0S1+")
    stream=receipt+b"\0"
    error=failure[3:-1]
    denial=command(wrong,b"1A0+")
    attached(request,checked,stream,b"",b"",expected=approved)
    attached(denial,checked,b"",error,diagnostic,expected=rejected)
    for broken in (None,".",swapped,checked[:-1],checked+b"\0"):
        attached(request,broken,stream,b"",b"")
    for broken in (None,".",b"",receipt,stream*2,b"\0"+stream,stream+b"x"*(4*1024*1024)):
        attached(request,checked,broken,b"",b"")
    for malformed in (request[:-1],request+b"x",command(valid,b"0S0+"),command(valid,b"0A1+"),
                      command(valid,b"1A1+"),command("",b"0S1+"),command(valid+"\0"+valid,b"0S2+")):
        attached(malformed,checked,stream,b"",b"")
    attached(request,checked,stream,error,b"")
    attached(request,checked,stream,b"",diagnostic)
    attached(denial,checked,stream,error,diagnostic)
    attached(denial,checked,b"",error+error,diagnostic)
    attached(denial,checked,b"",error,diagnostic.replace(b'E0700',b'E0301'))
    attached(command(wrong,b"1C0+"),checked,b"",error,diagnostic)

    # A genuine rejection with unexpected stdout or extra diagnostics
    # must not be published. Exercise the installed path for a stale
    # source check even when the compiler just replayed the right proof.
    scratch=root/"scratch"
    scratch.mkdir()
    swap=root/"replacement"
    swap.write_bytes(swapped)
    engine.write_text('''#!/bin/sh
"$ENGINE" "$@"
status=$?
case "$CHANGE/$1" in
    stale/--replay-proof-project-locked)
        for file in "$TMPDIR"/.c100.*/check; do cat "$SWAP" > "$file" || exit 3; done ;;
    noise/--replay-proof-project-locked) printf 'unexpected\\n' ;;
    early/--check-json) printf x >&2 ;;
    mixed/--check-json) if [ "$2" = A ]; then printf 'unexpected\\n' >&2; fi ;;
esac
exit "$status"
''')
    for change,guard in (("stale",good),("noise",bad),("mixed",bad),("early",good)):
        result=subprocess.run([proxy/"c100","check",source,"--json",*guard],
                              env=dict(env,ENGINE=str(cli.with_name("c100-ir")),TMPDIR=str(scratch),
                                       CHANGE=change,SWAP=str(swap)),capture_output=True,timeout=10)
        assert result.returncode==2 and not result.stdout,result
        message={"early":b"unexpected entry diagnostics","mixed":b"unexpected rejection diagnostics"}
        assert message.get(change,b"invalid guarded check report") in result.stderr,result

    # Preserve the old output and keep the backend idle on malformed
    # receipts, even with a valid, independently issued proof.
    engine.write_text('#!/bin/sh\nset -eu\n'
                      'if [ "$1" = --replay-proof-project-locked ]; then exec cat "$REPORT"; fi\n'
                      'exec "$ENGINE" "$@"\n')
    payload = root/"worker report"
    for broken in (receipt[:-1],receipt+b"x",receipt+receipt,receipt.replace(b"midpoint",b"wrong"),
                   receipt.replace(b'"requiredRule"',b'"rule"'),
                   receipt.replace(b'ordered-quotient-v1',b'ordered-calls-v1',1),
                   receipt.replace(b'"width":32',b'"width":32,"ok":false'),
                   receipt.replace(b'"checked":[',b'"checked":[],"ignored":['),
                   receipt.replace(b"false}",b"true}")):
        assert broken!=receipt
        payload.write_bytes(broken)
        for request in (("check","--project",root,"--entry","--json"),("check",source),
                        ("build",source,"-o",previous)):
            attempt = subprocess.run([proxy/"c100",*request,*good],
                                     env=dict(env,ENGINE=str(cli.with_name("c100-ir")),REPORT=str(payload),
                                              C100_LLC="/missing"),capture_output=True,timeout=10)
            assert attempt.returncode==2 and not attempt.stdout and b"report" in attempt.stderr,attempt
            assert previous.read_bytes()==b"keep"
    run("prove",source,"--certify",valid,"-o",proof,status=2)
    assert proof.read_bytes()==evidence
    run("check",source,*good)
    run("check",source,*bad,status=1)
    run("check",source,*good)
    assert run("run",source,*good,"--print-result").stdout == b"0\n"
    run("run",source,*bad,status=1,C100_LLC="/missing")
    for guard, status in ((good,0),(bad,1)):
        run("fuzz",source,"midpoint","--runs","4",*guard,status=status)
        live = run("live",source,*guard,data=b"quit\n",status=status,PATH="")
        assert json.loads(live.stdout)["revision"] == 1-status
    locked = ("--locked",pin)
    build = ("build",source,"--cache",cache,"-o",out,*locked)
    assert json.loads(run(*build).stderr)["nativeCache"]=="miss"
    original = out.read_bytes()
    slot, = cache.iterdir()
    cached = slot.read_bytes()
    assert json.loads(run(*build,*good).stderr)["nativeCache"]=="hit"
    assert out.read_bytes()==original
    out.write_bytes(b"previous")
    assert run(*build,*bad,status=1).stderr.startswith(b"E0700 ")
    for forged, guard in ((evidence[:-1],good), (evidence+b"x",good),
                          (evidence+b"x"*8192,good),
                          (evidence.replace(b"ordered-quotient",b"ordered-calls"),bad)):
        proof.write_bytes(forged)
        assert run(*build,*guard,status=1).stderr.startswith(b"E0700 ")
    proof.write_bytes(evidence)
    assert out.read_bytes()==b"previous" and slot.read_bytes()==cached
    # A valid certificate at the exact cache slot must survive a miss.
    slot.write_bytes(evidence)
    run(*build,*good[:-1],slot,status=2)
    assert out.read_bytes()==b"previous" and slot.read_bytes()==evidence
    slot.write_bytes(cached)
    assert json.loads(run(*build,*good).stderr)["nativeCache"]=="hit"
    # Even a valid replay cannot publish if a tool edits the inputs.
    linker = root / "linker"
    linker.write_text('#!/bin/sh\nset -eu\n"$REAL_LD" "$@"\nprintf x >> "$EDIT"\n')
    linker.chmod(0o700)
    actual = shutil.which(os.environ.get("C100_LD","ld"))
    assert actual
    out.write_bytes(b"previous")
    for target in (proof,pin,source):
        tools = dict(C100_LD=str(linker),REAL_LD=actual,EDIT=str(target))
        old = target.read_bytes()
        for command in (("build",source,"-o",out),("run",source,"--print-result")):
            assert not run(*command,*good,*locked,status=2,**tools).stdout
            assert target.read_bytes()==old+b"x" and out.read_bytes()==b"previous"
            target.write_bytes(old)
    assert not (root/"BAD").exists()
    print("Standalone rule pins passed replay, live, campaign, cache and snapshot checks")


def file_replay_protocol(folder):
    """File replay must never publish one unchecked or stale receipt."""
    import re
    import shutil

    root = folder / "replay protocol"
    proxy = root / "bin"
    proxy.mkdir(parents=True)
    cli = proxy / "c100"
    plan = folder / "bin/c100-plan"
    shutil.copy2(folder / "bin/c100", cli)
    (proxy / "c100-plan").symlink_to(plan)
    # Only the C100 diagnostic reader may classify the bytes on stderr.
    # The outer report checker gets two flags in its receipt. A plain
    # source rejection differs from a valid negative VM verdict.
    def reader(role, body, status=2, output=b""):
        result = subprocess.run([plan,"--scan-graph",role],input=b"\0"+role.encode()+body,
                                env={"PATH":""},capture_output=True,timeout=10)
        assert (result.returncode,result.stdout,result.stderr)==(status,output,b""),(body[:80],result)
    ok = b"\0000\0"
    failed = b"\0001\0"
    message = b"E0301 at [0,1)\n"
    limit = b"Exceeded cells per array (limit 4096, requested 4097)\n"
    for role in ("P","F","E","T"):
        reader(role,ok,100)
        reader(role,failed,2 if role=="P" else 110)
        reader(role,message+failed,111,message)
        reader(role,b"unexpected\n"+ok,2,b"unexpected\n")
        for reason in (b"E0200 at [4,5)\n"+limit,limit+b"E0200 at [4,5)\n"):
            reader(role,reason+failed,111,reason)
        for bad in (b"",ok[:-1],ok+b"!",b"\00000\0",b"\000256\0",b"\0"+ok,
                    b"\0"+failed,b"x"*4097+failed,message+b"\0"+failed):
            reader(role,bad)
        for bad in (b"\n",b"unexpected\n",message[:-1],message+b"\n",message*2,
                    b"E0301 at [1,0)\n",b"E0301 at [0,4194305)\n",b"T0002 at [0,1)\n",
                    message+limit,b"E0200 at [4,5)\nExceeded bogus\n"):
            reader(role,bad+failed,2,bad)
    raw = proxy / "c100-ir"
    raw.write_text(r'''#!/bin/sh
case "$1" in
    --replay-proof-project|--replay-proof-project-locked) ;;
    --check-json)
        if [ "$CHANGE" = noisy ]; then printf 'unexpected\n' >&2; fi
        if [ "$CHANGE" = missing ]; then exit 0; fi
        exec "$REAL" "$@" ;;
    *) exec "$REAL" "$@" ;;
esac
printf r >> calls
case "$CHANGE" in
    report) exec "$CAT" receipt ;;
    error) "$REAL" "$@"; exit 1 ;;
    diagnostic) printf 'unexpected\n' >&2 ;;
    nul) printf '\000' >&2 ;;
    newline) printf '\n' >&2 ;;
    noise) printf 'unexpected\n' >&2; exit 1 ;;
esac
"$REAL" "$@" || exit $?
if [ ! -e once ]; then
    : > once
    case "$CHANGE" in
        proof|pin) printf x >> "$CHANGE" ;;
    esac
elif [ "$CHANGE" = late ]; then
    printf '\n' >> main.c100
fi
''')
    raw.chmod(0o700)
    source, proof, pin = root / "main.c100", root / "proof", root / "pin"
    source.write_bytes((BUILD.parent / "examples/midpoint.c100").read_bytes())
    real = folder / "bin/c100"
    issued = subprocess.check_output([real, "prove", source, "--certify", "midpoint",
                                      "-o", proof, "--json"], cwd=root, timeout=10)
    subprocess.check_call([real, "lock", source, "-o", pin], cwd=root, timeout=10)
    env = dict(os.environ, PATH="", TMPDIR="/missing", REAL=str(folder / "bin/c100-ir"),
               CAT=shutil.which("cat"))

    def run(change="", status=0, selector="midpoint", locked=True):
        (root / "once").unlink(missing_ok=True)
        (root / "calls").write_bytes(b"")
        args = ["--locked", pin] if locked else []
        result = subprocess.run([cli, "replay-proof", source, selector, proof, *args, "--json"],
                                cwd=root, env=dict(env, CHANGE=change), capture_output=True, timeout=10)
        assert result.returncode == status, (change, selector, result)
        if status:
            assert not result.stdout, result
        else:
            assert not result.stderr and (root / "calls").read_bytes() == b"rr"
        return result

    assert run(locked=False).stdout == issued
    pinned = run(selector="midpoint@ordered-quotient-v1").stdout
    assert b'"requiredRule":"ordered-quotient-v1"' in pinned
    assert run(status=1, selector="midpoint@ordered-calls-v1").stderr.startswith(b"E0700 ")
    assert (root / "calls").read_bytes() == b"r"
    for change, path in (("proof", proof), ("pin", pin), ("late", source)):
        before = path.read_bytes()
        run(change, 2, locked=change != "late")
        assert path.read_bytes() != before and (root / "calls").read_bytes() == b"rr"
        path.write_bytes(before)
        assert run().stdout == issued
    for change in ("error", "diagnostic", "noisy", "missing", "nul", "newline", "noise"):
        run(change, 2)
    for bad in (b"", issued[:-1], issued + issued, issued + b"\0", pinned,
                issued.replace(b"midpoint", b"elsewhere"),
                issued.replace(b'"width":32', b'"width":65'),
                issued.replace(b'"trusted":', b'"ok":true,"trusted":'),
                issued.replace(b'"native_code":false', b'"native_code":true'),
                issued.replace(b"ordered-quotient-v1", b"byte-literal-v1=ff")):
        assert bad != issued
        (root / "receipt").write_bytes(bad)
        run("report", 2)

    # Exercise the planner's binding checks separately. The checker
    # reconstructs each actual proof, the planner checks wire identity.
    graph = subprocess.check_output([real, "check", source, "--json"], cwd=root, timeout=10)

    def frame(report=issued, second=None, final=graph):
        return b"\0".join((b"", b"hmidpoint", graph, b"0", report, b"00",
                            second or report, b"00", final, b"0", b"+"))

    def inspect(data, output=b""):
        result = subprocess.run([plan, "--interpret"], input=data, capture_output=True, timeout=10)
        assert result.returncode == (0 if output else 2) and result.stdout == output, (data, result)

    table = (BUILD.parent / "bootstrap/certificate.c").read_bytes()
    rules = re.findall(rb'^    \[\w+\]=\{"([-a-z0-9]+-v[12])","([-a-z0-9]+)"', table, re.M)
    assert len(rules) >= 29
    for rule, profile in rules:
        report = issued.replace(b"ordered-quotient-v1", rule)
        other = b"checked-order-v1" if profile == b"checked-byte-v1" else b"checked-byte-v1"
        inspect(frame(report.replace(b"checked-unsigned-v1", other)))
        report = report.replace(b"checked-unsigned-v1", profile)
        inspect(frame(report), report)
    for data in (frame()[:-1], frame() + b"x", frame(second=issued.replace(b"32", b"16")),
                 frame(final=graph.replace(b'"revision":"r', b'"revision":"r0')),
                 frame().replace(b"\0" + b"00\0", b"\0" + b"01\0")):
        inspect(data)
    print("Standalone replay receipts, rule profiles, stale graphs and rollback passed")


def proof_failure_protocol(folder):
    """A matching graph prefix alone cannot authorize retry output."""
    import json
    import shutil

    root = folder / "proof refusal"
    proxy = root / "bin"
    proxy.mkdir(parents=True)
    cli = proxy / "c100"
    shutil.copy2(folder / "bin/c100", cli)
    (proxy / "c100-plan").symlink_to(folder / "bin/c100-plan")
    raw = proxy / "c100-ir"
    raw.write_text(r'''#!/bin/sh
if [ "$1" = --lock-project ] && [ "$CHANGE" = extra ]; then
    "$REAL" "$@"
    printf 'unexpected\n' >&2
    exit 1
fi
if [ "$1" != --check-json ]; then exec "$REAL" "$@"; fi
printf '%s' "$2" > mode
"$REAL" "$@" > retry
rc=$?
case "$CHANGE" in
    success) sed 's/"ok":false/"ok":true/' retry ;;
    status) cat retry; rc=2 ;;
    selector) sed 's/"function":"main"/"function":"else"/' retry ;;
    hit) sed 's/"cacheHit":false/"cacheHit":true/' retry ;;
    span) sed 's/"end":[0-9]*/"end":0/' retry ;;
    code) sed 's/E0400/E0700/' retry ;;
    truncate) head -c -2 retry ;;
    extra) cat retry ;;
    duplicate) cat retry retry ;;
    nul) cat retry; printf '\000' ;;
    note) sed 's/Exceeded/Exceeded other/' retry ;;
    limit) sed 's/"limitBytes":8192/"limitBytes":1/' retry ;;
    *) exit 2 ;;
esac
exit "$rc"
''')
    raw.chmod(0o700)
    src, out, pin = root / "m.c100", root / "artifact", root / "lock"
    good = "module app; i32 main(){return 42;}"
    src.write_text(good)
    out.write_bytes(b"kept")
    subprocess.run([folder / "bin/c100", "lock", src, "-o", pin], check=True, timeout=15)
    frozen = pin.read_bytes()

    def refuse(kind, change, *extra):
        marker = root / "mode"
        marker.unlink(missing_ok=True)
        process = subprocess.run([cli, "prove", src, "--json", *extra], cwd=root,
                                 env=dict(os.environ, CHANGE=change, REAL=str(folder / "bin/c100-ir")),
                                 capture_output=True, timeout=15)
        assert process.returncode == 1 and marker.read_text() == kind, (change, process)
        assert json.loads(process.stdout) == {
            "schema": 1, "revision": None, "ok": False, "diagnostics": []
        }, (change, process)
        assert out.read_bytes() == b"kept" and pin.read_bytes() == frozen

    src.write_text(good.replace("42", "false"))
    for change in ("success", "status", "code", "span", "truncate", "duplicate", "extra", "nul"):
        refuse("4", change)
    refuse("5", "success", "--locked", pin)
    # Exercise both one past the installed capacity and twice the limit.
    # test_seed_parity checks each original diagnostic against both tools.
    for cells in (65537, 131072):
        src.write_text(f"module app; void f(u8[{cells}] a){{}}")
        refuse("4", "note")
    src.write_text(good)
    named = ("--certify", "main", "-o", out)
    refuse("7", "selector", *named)
    refuse("7", "status", *named)
    refuse("9", "hit", *named, "--proof-cache", root / "cache")
    huge = "f"*8192
    src.write_text((folder / "examples/midpoint.c100").read_text().replace("midpoint", huge))
    refuse("7", "limit", "--certify", huge, "-o", out)
    # The mandatory retry succeeds without running inventory analysis.
    # Require the original, complete and matching stdout/stderr pair.
    def check_inventory(packet, want=None):
        response = subprocess.run([proxy / "c100-plan", "--interpret"], input=packet,
                                  capture_output=True, timeout=10, env={"PATH": ""})
        assert response.returncode == 0 and not response.stderr, response
        if want is None:
            assert json.loads(response.stdout) == {
                "schema": 1, "revision": None, "ok": False, "diagnostics": []
            }, response
        else:
            assert response.stdout == want, response

    for counter, bound in (("functions", 20000), ("events", 87000), ("sites", 32000),
                           ("goals", 21000), ("analysis-steps", 2000000),
                           ("terms", 256000), ("facts", 52000)):
        message = f"Exceeded inventory {counter.replace('-', ' ')} (limit {bound}, requested {bound+1})"
        error = dict(severity="error", code="E0200", start=0, end=0, resource="inventory-"+counter,
                     limit=bound, requested=bound+1, message=message)
        report = json.dumps(dict(schema=1, ok=False, diagnostics=[error]), separators=(",", ":")).encode()+b"\n"
        first = b"\0O5\0E0200 at [0,0)\n"+message.encode()+b"\n\0"
        packet = first+b"\0000\0I"+report+b"\0+"
        check_inventory(packet, report)
    for bad in (packet.replace(b"O5", b"O4"), packet.replace(b"\0000\0I", b"\0001\0I"),
                packet.replace(b"\0000\0I", b"x\0000\0I"), packet.replace(b"facts", b"terms"),
                packet.replace(b"52000", b"52001"), packet.replace(b"52001", b"52002"),
                packet.replace(b"Exceeded", b"Changed", 1), packet.replace(b"[0,0)", b"[1,1)"),
                packet.replace(b'"ok":false', b'"ok":true'), packet.replace(report, report+report),
                packet.replace(report, report[:-1]), packet[:-1], packet+b"\0"):
        check_inventory(bad)
    print("Standalone proof retries rejected malformed, unrelated and contradictory reports")


def exact_pins(folder):
    """Pin every parameter group independently of the generated JSON."""
    import json
    from test_seed_certificates import CURSOR_CASES, MAPPED_SOURCE, PREFIX_SOURCE, window

    cli = folder / "bin/c100"
    root = folder / "exact policy"
    root.mkdir()
    source = root / "main.c100"
    proof = root / "proof"
    raw = folder / "bin/c100-ir"

    def run(*args,status=0,**tools):
        r = subprocess.run([cli,*args],cwd=root,env=dict(os.environ,**tools),
                           capture_output=True,timeout=15)
        assert r.returncode==status,(args,r)
        return r.stdout

    def check(program,name,rule,value,*others):
        source.write_bytes(program)
        run("prove",source,"--certify",name,"-o",proof)
        base = f"{name}@{rule}="
        report = json.loads(run("replay-proof",source,base+value,proof,"--json"))
        assert report["requiredRule"]==rule+"="+value and report["rule"]==rule
        run("check",source,"--require-cert",base+value,proof)
        accepted = json.loads(run("check",source,"--json","--require-cert",base+value,proof))
        assert accepted["certificate"] == "checked" and accepted["requiredRule"] == rule+"="+value
        for mismatch in others:
            refused = json.loads(run("check",source,"--require-cert",base+mismatch,proof,"--json",status=1))
            assert refused["certificate"] == "rejected" and refused["requiredRule"] == rule+"="+mismatch
            assert not run("check",source,"--require-cert",base+mismatch,proof,status=1)
        run("check",source,"--require-cert",base+value,proof)
        return "--require-cert",base+value,proof

    def mask(lo,hi):
        return f"{(1 << hi) - (1 << lo):064x}"

    decimal = mask(48,58)
    check(PREFIX_SOURCE,"accept","byte-predicate-v1",decimal,mask(48,57),mask(49,58))
    check(PREFIX_SOURCE,"prefix","byte-prefix-v1","clamped:"+decimal,
          "bounded:"+decimal,"clamped:"+mask(48,59))
    bounded = PREFIX_SOURCE.replace(
        b"usize i){\n    if(i>a.len){return a.len;}",
        b"usize s)#requires(s<=a.len)#ensures(s<=result&&result<=a.len){usize i=s;"
    ).replace(b"#invariant(i",b"#invariant(s<=i&&i").replace(b"&&accept",b"&&!accept")
    opposite = f"{int(decimal,16)^((1<<256)-1):064x}"
    check(bounded,"prefix","byte-prefix-v1","bounded:"+opposite,
          "clamped:"+opposite,"bounded:"+decimal)
    check(b"module windows;"+CURSOR_CASES["allowed"][3].encode(),"allowed","byte-range-v1",
          mask(20,220),mask(20,219),mask(21,220))
    sequence = b"\0\xff"+bytes(range(14))
    check(b"module windows;"+window(sequence),"test","byte-literal-v1",
          sequence.hex(),sequence[:-1].hex(),sequence[::-1].hex())

    # A perfectly good replacement proof can change the accepted set.
    # An unchanged rule name cannot authorize it under a retained mask.
    predicate = b"module digits;bool digit(u8 x){return x>=48&&x<=57;}i32 main(){return 0;}"
    gate = check(predicate,"digit","byte-predicate-v1",decimal)
    cache, app = root/"native cache",root/"guarded app"
    compile_cmd = ("build",source,"--cache",cache,"-o",app)
    run(*compile_cmd,*gate)
    prior = {p:p.read_bytes() for p in cache.iterdir()}
    assert prior
    app.write_bytes(b"unchanged")
    with subprocess.Popen([cli,"live",source,*gate],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,env={"PATH":""}) as proc:
        try:
            assert json.loads(proc.stdout.readline())["revision"]==1
            source.write_bytes(predicate.replace(b"<=57",b"<=58"))
            run("prove",source,"--certify","digit","-o",proof)
            output,errors = proc.communicate(b"reload 1\ncall digit 58\nquit\n",timeout=10)
            refused, kept = map(json.loads,output.splitlines())
            assert not refused["ok"] and refused["revision"]==1 and kept["value"] is False
            assert proc.returncode==0 and not errors
        finally:
            if proc.poll() is None:
                proc.kill()
    run(*compile_cmd,*gate,status=1)
    assert app.read_bytes()==b"unchanged" and prior=={p:p.read_bytes() for p in cache.iterdir()}
    updated = ("--require-cert","digit@byte-predicate-v1="+mask(48,59),proof)
    run(*compile_cmd,*updated)
    current = app.read_bytes()
    assert current!=b"unchanged"
    run(*compile_cmd,*gate,status=1)
    assert app.read_bytes()==current

    table = bytes(3 if x<10 else x-5 for x in range(256)).hex()
    changed = table[:-2]+"00"
    check(MAPPED_SOURCE,"unit","mapped-byte-fold-v1","16:10:"+table,
          "16:01:"+table,"15:10:"+table,"16:10:"+changed)
    check(MAPPED_SOURCE,"join","byte-fold-v1","16:10","16:01","16:102","17:10")
    members = ",".join(f"M{i}" for i in range(256))
    enum = (f"module sample;enum Fault{{{members}}};"
            "Result<u8,Fault> read(u8 x){if(x==0){return Err(Fault.M0);}"
            "if(x==255){return Err(Fault.M255);}return Ok(x);}").encode()
    codes = "100"+"".join(f"{i:03x}" for i in range(1,255))+"1ff"
    tagged = "sample.Fault:"+members+":"+codes
    check(enum,"read","byte-result-map-v1",tagged,tagged.replace("sample.","sample.x."),
          tagged.replace("M4,M5","M5,M4"),tagged[:-3]+"0ff",tagged.replace("M13,",""))
    # The raw reader must also enforce policy syntax, even with no planner.
    data = enum+b"\0"+proof.read_bytes()
    for suffix,status in ((tagged,0),(tagged+"0",1),(tagged[:-1],1),('x"',1),("",1)):
        r = subprocess.run([raw,"--replay-proof","read@byte-result-map-v1="+suffix],
                           input=data,capture_output=True,timeout=10)
        assert r.returncode==status
        if status:
            assert not r.stdout and r.stderr.startswith(b"E0700 ")
        else:
            assert json.loads(r.stdout)["requiredRule"]=="byte-result-map-v1="+tagged
    program = MAPPED_SOURCE.replace(b"u8 convert",b"pub u8 convert")
    guard = check(program,"convert","byte-map-v1",table,changed)
    out = root / "lib"
    build = ("build",source,"--c-api","-o",out)
    run(*build,"--require-cert","convert@byte-map-v1="+changed,proof,status=1,C100_LLC="/missing")
    assert not out.exists()
    run(*build,*guard)
    assert (out/"c100.h").is_file()

    examples = BUILD.parent/"examples/numerical"
    helper = (examples/"accuracy.c100").read_bytes()
    (root/"accuracy.c100").write_bytes(helper)
    check(helper,"product","ieee-product-v1","64:1:1000000000","32:1:1000000000",
          "64:2:2000000000","64:18446744073709551615:1000000000","64:0:1")
    single = helper.replace(b"f64",b"f32").replace(b"1000000000",b"32")
    check(single,"product","ieee-product-v1","32:1:32","64:1:32")
    rounding = (examples/"multiply_add.c100").read_bytes()
    check(rounding,"fused","ieee-fma-v1","64:1000:1000:1000:1:17179869184",
          "64:1000:1000:1000:1:8589934592")
    check(rounding,"separate","ieee-mul-add-v1","64:1000:1000:1000:1:8589934592",
          "64:1000:999:1000:1:8589934592")
    exact = "64:800:800:12:1:8589934592:1:1000000000"
    fields = exact.split(":")
    changes = [":".join(fields[:i]+[str(v)]+fields[i+1:])
               for i,v in enumerate((32,799,801,13,2,8589934591,2,999999999))]
    check((examples/"product_add.c100").read_bytes(),"blend","ieee-product-add-v1",exact,*changes)

    for rule, values in {
        "byte-predicate-v1": ("",decimal.upper(),decimal[:-1]),
        "byte-prefix-v1": (decimal,"otherxx:"+decimal,"clamped:"+decimal+"0"),
        "byte-result-map-v1": ("Fault:Yes:"+codes,"m.E::"+codes,
                               tagged[:-3]+"200",tagged.replace("M4,","M4,More,")),
        "byte-map-v1": (table.upper(),table+"0",table[:-1]),
        "byte-fold-v1": ("016:01","1:01","257:01","10:11","10:02","10:0","10:12340"),
        "mapped-byte-fold-v1": ("16:10","16:01:"+table[:-1]),
        "byte-literal-v1": ("","1","aA","00"*17),
        "ieee-product-v1": ("32:0:0","64:1:1:0","16:2:3","64:18446744073709551616:1"),
        "ieee-product-add-v1": (exact+":",exact[:-10]+"0",exact.replace("12:","012:"),
                               exact.replace("12:","0:"),exact.replace("12:","1001:"))
    }.items():
        for value in values:
            run("check",source,"--require-cert","blend@"+rule+"="+value,proof,status=2)
    print("Exact byte, map, fold, tagged enum and numerical policies passed")


def installed_status_guards(folder):
    """Keep installed identity through guarded checks, including plain output."""
    import json
    import shutil

    root = folder / "installed guards"
    tools = root / "bin"
    tools.mkdir(parents=True)
    (root/"std").mkdir()
    net = root/"std"/"net.c100"
    original = (folder/"std"/"net.c100").read_bytes()
    net.write_bytes(original)
    shadow = root/"net.c100"
    shadow.write_bytes(original)
    cli = tools/"c100"
    for name in ("c100","c100-plan"):
        shutil.copy2(folder/"bin"/name,tools/name)
    worker = tools/"c100-ir"
    worker.write_text("""#!/bin/sh
set -eu
"$REAL" "$@"
if [ "$1" = --replay-proof-project-locked ]; then
    case "$EDIT" in
        inode) cp std/net.c100 twin && mv -T twin std/net.c100 ;;
        proof) printf x >> proof ;;
        lock) printf x >> lock ;;
    esac
fi
""")
    worker.chmod(0o700)

    def command(*args, edit="", status=0):
        env = dict(os.environ,REAL=str(folder/"bin/c100-ir"),EDIT=edit)
        result = subprocess.run([cli,*args],cwd=root,env=env,capture_output=True,timeout=20)
        assert result.returncode == status, (args,edit,result)
        if status == 2 or "--json" not in args:
            assert not result.stdout, (args,edit,result)
            return
        return json.loads(result.stdout)

    proof, lock = root/"proof", root/"lock"
    command("lock",net,"-o",lock)
    gate = ("--require-cert","after_close@status-selection-v1",proof)
    issue = ("prove",net,"--certify","after_close","-o",proof,"--proof-cache",root/"cache","--json")
    assert not command(*issue)["cacheHit"] and command(*issue)["cacheHit"]
    good = proof.read_bytes()
    pin = lock.read_bytes()
    for output in ((),("--json",)):
        for flags in ((),("--locked",lock)):
            result = command("check",net,*gate,*flags,*output)
            if output:
                assert result["certificate"]=="checked" and result["requiredRule"]=="status-selection-v1"
        for edit in ("inode","proof","lock"):
            command("check",net,*gate,"--locked",lock,*output,edit=edit,status=2)
            proof.write_bytes(good)
            lock.write_bytes(pin)
    wrong = command("check",net,gate[0],"after_close@branch-selection-v1",proof,"--json",status=1)
    assert wrong["certificate"]=="rejected" and wrong["diagnostics"][0]["code"]=="E0700"
    invalid = command("check",shadow,*gate,"--json",status=1)
    assert invalid["diagnostics"][0]["code"]=="E0302"
    assert net.read_bytes()==shadow.read_bytes()==original


def certificates(folder):
    import json

    cli = folder / "bin/c100"
    source = folder / "input $ midpoint.c100"
    proof = folder / "output $ midpoint.cert"
    data = (BUILD.parent/"examples/midpoint.c100").read_bytes()
    source.write_bytes(data)
    env = dict(os.environ, TMPDIR=str(folder), C100_LLC="/missing", C100_LD="/missing")

    def execute(*args, status=0):
        run = subprocess.run([cli,*args],cwd=folder,env=env,capture_output=True,timeout=10)
        assert run.returncode == status, (args,run.returncode,run.stderr[:512])
        if status==1 and "--json" in args and "--certify" in args:
            report = json.loads(run.stdout)
            assert not run.stderr and not report["ok"] and report["diagnostics"]
        elif status:
            assert not run.stdout
        return run.stdout

    issue = ("prove",source,"--certify","midpoint","-o",proof)
    replay = ("replay-proof",source,"midpoint",proof)
    issued = json.loads(execute(*issue,"--json"))
    assert issued["certificate"] == "checked" and not issued["native_code"]
    assert json.loads(execute(*replay)) == issued
    good = proof.read_bytes()
    assert good.startswith(b"C100-CERT 1")
    source.write_bytes(data.replace(b"a <= b",b"a >= b"))
    execute(*issue,status=1)
    execute(*replay,"--json",status=1)
    assert proof.read_bytes() == good
    source.write_bytes(data)
    for invalid in (good[:-1],good+b"x",good.replace(b"midpoint",b"midpoinT")):
        proof.write_bytes(invalid)
        execute(*replay,status=1)
    assert not execute(*issue) and proof.read_bytes() == good
    for invalid in (issue[:-1],replay[:-1],(*issue,"--json","--json"),
                    (*replay,"--extra"),(*issue[:-1],source)):
        execute(*invalid,status=2)
    assert proof.read_bytes() == good and source.read_bytes() == data
    gate = ("--require-cert","midpoint",proof)
    second = folder / "second proof"
    second.write_bytes(good)
    other = (*gate[:2],second)
    assert not execute("check",source,*gate,*other)
    out = folder / "guarded app"
    out.write_bytes(b"previous")
    build = ("build",source,*gate,"-o",out,*other)
    second.write_bytes(good[:-1])
    for rejected in (build,("check",source,*other),("run",source,*other)):
        execute(*rejected,status=1)  # no llc or linker available
    assert out.read_bytes() == b"previous"
    second.unlink()
    second.symlink_to(proof)
    for bad in (build,("build",source,*gate,"-o",proof),
                ("live",source,*gate,*gate),("check",source,*gate[:-1]),
                ("check",source,*gate*33),("run",source,*gate,"--async","go"),
                ("build",source,*gate,"--c-api","-o",out)):
        execute(*bad,status=2)
    assert proof.read_bytes() == good and out.read_bytes() == b"previous"
    second.unlink()
    second.write_bytes(good)
    env = dict(os.environ, TMPDIR=str(folder))
    execute(*build,"--print-result")
    assert subprocess.check_output([out]) == b"0\n"
    assert execute("run",source,*gate,"--print-result") == b"0\n"
    source.write_bytes(data.replace(b"/ 2",b"/ 3"))
    execute("check",source,*gate,status=1)
    source.write_bytes(data)
    # Keep the import root distinct from both the entry and the private
    # proof snapshot. A library member chosen by its own name isn't a
    # valid substitute for a root declaration.
    root = folder / "proof $ root"
    root.mkdir()
    helper = root / "accuracy.c100"
    caller = folder / "product add.c100"
    pin = folder / "proof pin"
    artifact = folder / "blend.cert"
    product = (BUILD.parent/"examples/numerical/accuracy.c100").read_bytes()
    helper.write_bytes(product)
    caller.write_bytes((BUILD.parent/"examples/numerical/product_add.c100").read_bytes())
    project = ("--root", root)
    execute("lock", caller, *project, "-o", pin)
    locked = (*project, "--locked", pin)
    export = ("prove", caller, "-o", artifact, "--json", "--certify", "blend")
    check = ("replay-proof", caller, "blend", artifact)
    report = json.loads(execute(*export, *locked))
    assert report["dependencies"][0]["module"] == "accuracy"
    assert report == json.loads(execute(*check, *project))
    assert report == json.loads(execute(*check, "--json", *locked))
    # A valid helper cannot satisfy a pin on the root.
    assert report["rule"] == "ieee-product-add-v1"
    execute("check", caller, *locked, "--require-cert", "blend@ieee-product-add-v1", artifact)
    execute("check", caller, *locked, "--require-cert", "blend@ieee-product-v1", artifact, status=1)
    original = artifact.read_bytes()
    for invalid in ((*check, *project, *project), (*export, *locked, "--locked", pin),
                    (*export, "--certify", "blend"), (*check, "--locked"),
                    ("prove", caller, *locked, "--certify", "blend", "-o", pin)):
        execute(*invalid, status=2)
    helper.write_bytes(product.replace(b"1000000000)", b"999999999)"))
    execute(*check, *project, status=1)
    execute(*export, *locked, status=1)
    helper.write_bytes(product.replace(b"return x * y;", b"return y * x;"))
    execute(*export, *project, status=1)
    assert artifact.read_bytes() == original
    helper.write_bytes(product)
    assert json.loads(execute(*export, *project)) == report

    # The root and imported lemma have independent postorder slots.
    # A corrupt helper invalidates the attempted replay even when the
    # caller's complete goal and rows still match.
    directory = folder / "numerical lemmas"
    cached = (*export, "--proof-cache", directory)
    assert json.loads(execute(*cached, *locked))["lemmaHits"] == 0
    warm = json.loads(execute(*cached, *locked))
    assert warm["cacheHit"] and warm["lemmas"] == warm["lemmaHits"] == 2
    records = {p:p.read_bytes() for p in directory.iterdir()}
    child, = [p for p,b in records.items() if b"rule ieee-product-v1" in b and b"pad " not in b]
    child.write_bytes(records[child].replace(b"prd 52", b"prd 51"))
    assert child.read_bytes()!=records[child]
    retry = json.loads(execute(*cached, *locked))
    assert not retry["cacheHit"] and retry["lemmaHits"] == 1
    assert {p:p.read_bytes() for p in directory.iterdir()} == records
    helper.write_bytes(product+b"\n")
    execute(*cached, *locked, status=1)
    assert json.loads(execute(*cached, *project))["cacheHit"]
    helper.write_bytes(product.replace(b"1000000000)", b"999999999)"))
    changed = json.loads(execute(*cached, *project))
    assert not changed["cacheHit"] and changed["lemmaHits"] == 0
    assert artifact.read_bytes()!=original
    helper.write_bytes(product)
    execute(*cached, *locked)
    assert artifact.read_bytes()==original

    # Project coverage reads a lock with an empty PATH and writes no
    # evidence. A stale lock fails before any row can claim a theorem.
    scan = ("prove", caller, "--certificate-coverage", "--json")
    blank = dict(PATH="", C100_LLC="/missing", C100_LD="/missing")
    def inventory(status):
        p = subprocess.run([cli, *scan, *locked], cwd=folder, env=blank, capture_output=True, timeout=10)
        assert p.returncode == status, (status, p.returncode, p.stderr)
        return json.loads(p.stdout)
    assert inventory(0)["functions"] == [report]
    assert json.loads(execute(*scan,*project))["functions"] == [report]
    for invalid in (scan[:-1], (*scan,"--certificate-coverage"), (*scan,"--certify","blend"),
                    (*scan,"-o",artifact), (*scan,"--proof-cache",root), (*scan,"--strict","--timeout","0")):
        execute(*invalid, status=2)
    helper.write_bytes(product+b"\n")
    stale = inventory(1)
    assert "functions" not in stale and stale["diagnostics"][0]["code"] == "E0304"
    assert artifact.read_bytes() == original
    helper.write_bytes(product)

    # Every consuming command must see the same imports as every proof.
    # Force an edit after successful replay, before returning to the adapter.
    source.write_bytes(data.replace(b"module demo;", b"module demo; import lib;") +
                       b"#pure bool test(bool b){return lib.flip(b);}")
    lib = root / "lib.c100"
    before = b"module lib;pub #pure bool flip(bool x){return !x;}"
    lib.write_bytes(before)
    execute("lock", source, *project, "-o", pin)
    execute(*issue, *locked)
    for campaign in ("exhaustive", "fuzz"):
        assert json.loads(execute(campaign, source, "test", *gate, *locked))["ok"]
    app = out.read_bytes()
    stream = folder / "bin/c100-ir"
    actual = folder / "bin/actual-ir"
    stream.rename(actual)
    try:
        stream.write_text('#!/bin/sh\nset -e\n"${0%/*}/actual-ir" "$@"\n'
                          'if [ "$1" = "$EDIT_AFTER" ]; then\n'
                          '  printf "\\n" >> "$EDIT_DURING_PROOF"\nfi\n')
        stream.chmod(0o700)
        imported_pin = folder / "numerical pin"
        execute("lock", caller, *project, "-o", imported_pin)
        env["EDIT_DURING_PROOF"] = str(helper)
        env["EDIT_AFTER"] = "--proof-goals-project-locked"
        for options in (project, (*project, "--locked", imported_pin)):
            helper.write_bytes(product)
            artifact.write_bytes(b"previous evidence")
            execute(*cached, *options, status=1)
            assert helper.read_bytes() == product+b"\n"
            assert artifact.read_bytes() == b"previous evidence"
        helper.write_bytes(product)
        env["EDIT_DURING_PROOF"] = str(lib)
        env["EDIT_AFTER"] = "--replay-proof-project-locked"
        for request in (("check",source,*gate), ("build",source,*gate,"-o",out),
                        ("run",source,*gate,"--print-result"), ("exhaustive",source,"test",*gate),
                        ("fuzz",source,"test",*gate), ("check",source,*gate,*other)):
            for options in (project, locked):
                lib.write_bytes(before)
                execute(*request, *options, status=1)
                assert lib.read_bytes() == before+b"\n"
                assert out.read_bytes() == app
        env["EDIT_AFTER"] = "--certify-project-locked"
        proof.write_bytes(b"previous evidence")
        for options in (project, locked):
            lib.write_bytes(before)
            execute(*issue, *options, status=1)
            assert lib.read_bytes() == before+b"\n"
            assert proof.read_bytes() == b"previous evidence"
    finally:
        actual.replace(stream)
    print("Direct certificate publication, replay, mutation and refusal passed")


def project_loopback(folder):
    """The loopback grant selects both the writer and locked translation."""
    import shutil

    cli = folder/"bin/c100"
    planner = folder/"bin/c100-plan"
    for raw, plan in (
            ("lock --project app --entry --linux-loopback -o pins", [7,3,0,7,"36:0",66,68,237]),
            ("lock --project app --linux-loopback --entry --verify pins", [7,3,7,0,"36:0",68,237]),
            ("run --project app --input-file request --locked pins --linux-loopback",
             [8,3,7,0,"36:0","37:5",61,290,35,8,10,12]),
            ("build --project app --linux-loopback --opt 2 -o program", [8,3,0,8,"36:0",61,290,35,9,10,11])):
        frame = ("\0".join(raw.split()) + "\0\0").encode()
        assert invoke(planner, frame, 0).split() == [str(v).encode() for v in plan]
    base = BUILD.parent/"examples/network"
    root = folder/"loopback $project"
    root.mkdir()
    entry = root/"main.c100"
    frames = root/"frames.c100"
    shutil.copy2(base/"loopback.c100", entry)
    shutil.copy2(base/"frames.c100", frames)
    pins = folder/"loopback pins"
    bad = folder/"failed pins"
    product = folder/"loopback executable"
    request = folder/"input $file\nrequest"
    request.write_bytes(b"\x04ping")
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/clang", CC="/missing/cc")
    project = ("--project", root, "--linux-loopback")
    locked = (*project, "--locked", pins)
    def run(*args, status=0, driver=cli, **overrides):
        p = subprocess.run([driver, *args], cwd=folder, env=dict(env, **overrides),
                           capture_output=True, timeout=30)
        assert (p.returncode, p.stdout) == (status, b""), (args,p.returncode,p.stderr[:300])
        assert not list(folder.glob(".c100.*")), args
        return p.stderr

    run("lock", *project, "--entry", "-o", pins)
    pin = pins/"main.c100.lock"
    plain = folder/"loopback file lock"
    run("lock", base/"loopback.c100", "--linux-loopback", "-o", plain)
    assert pin.read_bytes() == plain.read_bytes()
    run("lock", *project, "--entry", "--verify", pins, PATH="")
    for opt, selection in (("0", project), ("2", locked)):
        run("build", *selection, "--opt", opt, "-o", product)
        subprocess.run([product], check=True, timeout=10)
        run("run", *selection, "--opt", opt, "--input-file", request)
    old = product.read_bytes()
    # The pin alone does not authorize platform operations. The planner
    # must never drop a certificate, input or provider selection.
    run("build", "--project", root, "--locked", pins, "-o", product, status=1)
    run("lock", *project, "-o", bad, status=2)
    run("lock", *project, "--entry", "--c-api", "-o", bad, status=2)
    for flags in (("--require-cert", "main", plain), ("--async", "answer"),
                  ("--linux-loopback-tls",), ("--linux-loopback",), ("--print-result",),
                  ("--stdin",), ("--input-tcp",), ("--input-file",), ("--cache", root)):
        run("build", *locked, *flags, "-o", product, status=2)
    run("run", *locked, "--input-file", "--print-result", status=2)
    run("run", *locked, "--input-tcp", "3", status=2)
    frames.write_bytes(frames.read_bytes()+b"\n")
    assert b"E0304" in run("build", *locked, "-o", product, status=1, C100_LLC="/absent")
    assert b"E0304" in run("lock", *project, "--entry", "--verify", pins, status=1, PATH="")
    shutil.copy2(base/"frames.c100", frames)
    original = entry.read_bytes()
    entry.write_bytes(original.replace(b"linux_timer", b"other_timer"))
    run("lock", *project, "--entry", "-o", bad, status=1)
    run("build", *locked, "-o", product, status=1)
    entry.write_bytes(original)
    assert not bad.exists() and product.read_bytes() == old

    # A missing success receipt cannot publish a new lock. A source or
    # lock change while linking must stop publication and temporary runs.
    tools = folder/"test tools"
    tools.mkdir()
    driver = Path(shutil.copy2(cli, tools/"c100"))
    shutil.copy2(planner, tools/"c100-plan")
    proxy = tools/"c100-ir"
    proxy.write_text('#!/bin/sh\nif [ "$1" = --check-json ]; then exit 0; fi\nexec "$REAL" "$@"\n')
    proxy.chmod(0o700)
    assert b"graph changed" in run("lock", *project, "--entry", "-o", bad, driver=driver,
                                    REAL=folder/"bin/c100-ir", status=2)
    assert not bad.exists()
    linker = tools/"link"
    linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
    linker.chmod(0o700)
    for target in (entry, pin, frames):
        saved = target.read_bytes()
        options = dict(REAL=env.get("C100_LD", "ld"), C100_LD=linker, CHANGE=target)
        for args in (("build", *locked, "-o", product), ("run", *locked)):
            run(*args, status=1 if target==frames else 2, **options)
            assert target.read_bytes() == saved+b" " and product.read_bytes() == old
            target.write_bytes(saved)
    run("run", *locked, C100_LD="/absent", status=2)
    print("Project loopback passed explicit grants, receipts, locked execution and rollback")


def peer_commands(folder):
    """The launch pin is runtime authority. Never persist it in the graph."""
    import shutil
    import socket

    cli, planner = folder/"bin/c100", folder/"bin/c100-plan"
    local = "--linux-loopback"
    pin = "4:7f000002:257"
    flag = "--tcp-peer"
    root = folder/"peer $project"
    root.mkdir()
    entry = root/"main.c100"
    example = folder/"examples/network/peer.c100"
    entry.write_bytes(example.read_bytes())
    file_lock, graph_lock = folder/"peer pin", folder/"peer pins"
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/cc", CC="/missing/cc")

    def request(args, code):
        return invoke(planner, ("\0".join(args)+"\0\0").encode(), code)

    def call(*args, status=0, **overrides):
        p = subprocess.run([cli, *args], cwd=folder, env={**env, **overrides}, capture_output=True, timeout=30)
        assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:300])
        return p.stderr

    # Only the slot number survives planning. Check both option orders
    # and canonical boundaries without ever launching a nonlocal dial.
    for project in (False, True):
        where = ["--project", "d"] if project else ["src"]
        for value in (pin, "4:c0000201:65535", "6:20010db8"+"0"*23+"1:1"):
            for options in ([flag, value, local], [local, flag, value]):
                args = ["run", *where, *options, "--opt", "2"]
                role = f"312:{args.index(value)+1}"
                expected = ([len(args), 3, 0, 0, "36:0", role, 61, 290] if project else
                            [len(args), 0, 0, 0, role, 291])
                assert request(args, 0).split() == [str(x).encode() for x in (*expected, 35, 9, 10, 12)]
        for value in ("", "--input-file", "--tcp-peer", "-o", "4:7F000002:1", "4:7f000002:01",
                      "4:7f000002:65536", "4:7f000002:0", "4:7f000002:1\n", "4:7f000002:1 x",
                      "4:00000000:1", "4:e0000000:2", "6:"+"0"*32+":1", "6:ff02"+"0"*28+":1",
                      "6:fe80"+"0"*28+":1", "6:"+"0"*20+"ffff7f000001:80"):
            assert not request(["run", *where, local, flag, value], 2)
        for extra in ([flag, pin], ["--input-file", "file"], ["--input-tcp", "3"], ["--stdin"],
                      ["--async", "test"], ["--print-result"], ["--cache", "x"], ["--threads"],
                      ["--require-cert", "main", "proof"], ["--c-api"], ["--tls", "ca", "cert", "key"]):
            assert not request(["run", *where, local, flag, pin, *extra], 2)
        for args in (["run", *where, local, flag], ["run", *where, flag, pin],
                     ["run", *where, "--async", "job", flag, pin],
                     ["run", *where, "--linux-loopback-tls", "--tls", "ca", "cert", "key", flag, pin],
                     ["build", *where, local, flag, pin, "-o", "app"],
                     ["lock", *where, *(["--entry"] if project else []), local, flag, pin, "-o", "file"]):
            assert not request(args, 2)

    no_peer = folder/"no-peer.c100"
    no_peer.write_text("module local; #extern_c i64 linux_clock(); i32 main(){return 0;}")
    call("run", no_peer, local, flag, pin, status=2)
    call("lock", example, local, "-o", file_lock)
    call("lock", "--project", root, "--entry", local, "-o", graph_lock)
    graph = graph_lock/"main.c100.lock"
    original = file_lock.read_bytes()
    assert graph.read_bytes() == original
    for selected, lock in (((example,), file_lock), (("--project", root), graph_lock)):
        # Neither a pin in the environment nor the provider's lock is a grant.
        call("run", *selected, local, "--locked", lock, status=3,
             C100_TCP_PEER=pin, peer_slot="1", selected=pin)
        for family, host, opt in ((socket.AF_INET, "127.0.0.2", "0"), (socket.AF_INET6, "::1", "2")):
            with socket.socket(family, socket.SOCK_STREAM) as server:
                server.bind((host, 0))
                server.listen(1)
                server.settimeout(30)
                target = ("6:" if opt=="2" else "4:")+socket.inet_pton(family, host).hex()
                target += ":"+str(server.getsockname()[1])
                args = [cli, "run", *selected, flag, target, local, "--opt", opt]
                if opt=="2":
                    args.extend(["--locked", lock])
                trace = folder/"peer exec"
                if shutil.which("strace"):
                    args = ["strace", "-qq", "-f", "-s", "512", "-e", "execve", "-o", trace, *args]
                with subprocess.Popen(args, cwd=folder, env=env, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE) as proc:
                    with server.accept()[0] as conn:
                        conn.settimeout(5)
                        payload = b""
                        while part := conn.recv(8):
                            payload += part
                            assert len(payload) <= 4
                        assert payload == b"ping"
                        conn.sendall(b"PING")
                    output = proc.communicate(timeout=10)
                    assert proc.returncode == 0 and output == (b"", b""), output
                if trace.exists():
                    passed = [line for line in trace.read_text().splitlines() if target in line]
                    assert len(passed)==2 and "/product\"" in passed[1], passed
                    assert f'"--tcp-peer", "{target}"' in passed[1]
                assert target.encode() not in original
                assert original == graph.read_bytes() == file_lock.read_bytes()

    # Abort before launch if a linker changed an already pinned input.
    linker = folder/"changed peer"
    linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
    linker.chmod(0o700)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.2", 0))
        listener.listen(1)
        listener.setblocking(False)
        target = "4:7f000002:"+str(listener.getsockname()[1])
        for selected, lock in (((entry,), file_lock), (("--project", root), graph_lock)):
            for changed in (entry, file_lock if lock==file_lock else graph):
                saved = changed.read_bytes()
                try:
                    call("run", *selected, local, "--locked", lock, flag, target, status=2,
                         C100_LD=linker, REAL=env.get("C100_LD", "ld"), CHANGE=changed)
                    assert changed.read_bytes()==saved+b" "
                finally:
                    changed.write_bytes(saved)
        try:
            listener.accept()[0].close()
            raise AssertionError("stale graph made an outbound connection")
        except BlockingIOError:
            pass
    # Use the installed build path for both sides. The products receive
    # separate launch grants after compilation, with no C host or proxy.
    from test_seed_platform import process_pair, process_pair_sources
    with tempfile.TemporaryDirectory(dir=folder, prefix="service pair ") as tmp:
        apps = []
        for i, source in enumerate(process_pair_sources()):
            src = Path(tmp)/f"endpoint {i}.c100"
            src.write_bytes(source)
            exe = Path(tmp)/f"endpoint {i}"
            call("build", src, local, "--opt", "2", "-o", exe)
            apps.append(exe)
        process_pair(apps, audit=bool(shutil.which("strace")))
    print("Direct TCP peers passed separate C100 processes, launch isolation and stale graph rejection")


def endpoint_commands(folder, flag):
    """The launch selects one numeric endpoint after reviewing the graph."""
    import shutil
    import socket
    from test_seed_platform import batch_example, incoming_example, incoming_exchange, local_pin, udp_example, udp_exchange

    cli, planner = folder/"bin/c100", folder/"bin/c100-plan"
    grant_role, label, example = {
        "--tcp-listen": (314, "server", incoming_example),
        "--udp-peer": (316, "udp", udp_example),
        "--tcp-serve": (318, "batch", batch_example),
    }[flag]
    udp = flag=="--udp-peer"
    count = ["2"] if flag=="--tcp-serve" else []
    local, pin = "--linux-loopback", "4:7f000002:257"
    root = folder/(label+" $project")
    root.mkdir()
    entry = root/"main.c100"
    entry.write_bytes(example())
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/cc", CC="/missing/cc")

    def run(*args, status=0, **overrides):
        p = subprocess.run([cli, *args], cwd=folder, env={**env, **overrides}, capture_output=True, timeout=30)
        assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:300])

    def request(args, code):
        return invoke(planner, ("\0".join(args)+"\0\0").encode(), code)

    for project in (False, True):
        where = ["--project", "d"] if project else ["src"]
        for value in (pin, "4:c0000201:65535", "6:20010db8"+"0"*23+"1:1"):
            for options in ([flag, value, *count, local], [local, flag, value, *count]):
                args = ["run", *where, *options, "--opt", "2"]
                role = f"{grant_role}:{args.index(value)+1}"
                expected = ([len(args), 3, 0, 0, "36:0", role, 61, 290] if project else
                            [len(args), 0, 0, 0, role, 291])
                assert request(args, 0).split() == [str(x).encode() for x in (*expected, 35, 9, 10, 12)]
        for value in ("", "--input-file", flag, "4:7F000002:1", "4:7f000002:01", "4:7f000002:0",
                      "4:00000000:1", "6:"+"0"*32+":1", "6:fe80"+"0"*28+":1"):
            assert not request(["run", *where, local, flag, value, *count], 2)
        if count:
            assert not request(["run", *where, local, flag, pin], 2)
            for invalid in ("", "0", "00", "01", "+1", "-1", "65", "2 ", "255", "--opt", "--tcp-serve"):
                assert not request(["run", *where, local, flag, pin, invalid], 2)
            assert request(["run", *where, local, flag, pin, "64"], 0)
        for extra in (["--tcp-serve", pin, "2"], ["--tcp-listen", pin], ["--udp-peer", pin], ["--input-file", "f"],
                      ["--tcp-peer", pin], ["--dns-query", pin, "node.test", "A"], ["--stdin"],
                      ["--async", "job"], ["--print-result"], ["--cache", "x"], ["--threads"],
                      ["--tls-peer", "ca", "name.test", pin], ["--tls", "ca", "cert", "key"]):
            assert not request(["run", *where, local, flag, pin, *count, *extra], 2)
            assert not request(["run", *where, local, *extra, flag, pin, *count], 2)
        for args in (["run", *where, local, flag], ["run", *where, flag, pin, *count],
                     ["run", *where, "--async", "job", flag, pin, *count],
                     ["run", *where, "--linux-loopback-tls", "--tls", "ca", "cert", "key", flag, pin, *count],
                     ["build", *where, local, flag, pin, *count, "-o", "app"],
                     ["lock", *where, *(["--entry"] if project else []), local, flag, pin, *count, "-o", "file"]):
            assert not request(args, 2)

        selected = ["--project", root] if project else [entry]
        lock = folder/(label+(" pins" if project else " pin"))
        run("lock", *selected, *(["--entry"] if project else []), local, "-o", lock)
        graph = lock/"main.c100.lock" if project else lock
        original = graph.read_bytes()
        run("run", *selected, local, "--locked", lock, status=3,
            C100_TCP_LISTEN=pin, listen_slot="1", C100_UDP_PEER=pin, udp_slot="1",
            C100_TCP_SERVE=pin, serve_slot="1", selected=pin)
        for family, host, opt in ((socket.AF_INET, "127.0.0.2", "0"), (socket.AF_INET6, "::1", "2")):
            target = "PIN" if udp else local_pin(family, host)
            args = [cli, "run", *selected, flag, target, *count, local, "--opt", opt]
            if opt == "2":
                args.extend(["--locked", lock])
            trace = folder/(label+" exec")
            if shutil.which("strace"):
                args = ["strace", "-qq", "-f", "-s", "512", "-e", "execve", "-o", trace, *args]
            if udp:
                target = udp_exchange(args, family, cwd=folder, env=env)
            else:
                incoming_exchange(args, host, target, accepted=2 if count else 1, cwd=folder, env=env)
            if trace.exists():
                passed = [line for line in trace.read_text().splitlines() if target in line]
                assert len(passed) == 2 and '/product"' in passed[1], passed
                expected = f'"{flag}", "{target}"'+(', "2"' if count else '')
                assert expected in passed[1]
            assert target.encode() not in original and graph.read_bytes() == original

        # A post-link edit must stop launch. The reserved port would
        # cause the example to exit 1 if an unchecked launch occurred.
        linker = folder/("changed "+label)
        linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
        linker.chmod(0o700)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM if udp else socket.SOCK_STREAM) as held:
            held.bind(("127.0.0.2", 0))
            target = "4:7f000002:"+str(held.getsockname()[1])
            for changed in (entry, graph):
                saved = changed.read_bytes()
                try:
                    run("run", *selected, local, "--locked", lock, flag, target, *count, status=2,
                        C100_LD=linker, REAL=env.get("C100_LD", "ld"), CHANGE=changed)
                    assert changed.read_bytes() == saved+b" "
                finally:
                    changed.write_bytes(saved)
            if udp:
                held.setblocking(False)
                try:
                    packet = held.recv(64)
                except BlockingIOError:
                    continue
                raise AssertionError(packet)
    print(flag, "passed file and project runs, graph review and exclusive argument checks")


def resolver_commands(folder):
    """One authorized query reaches the reviewed product, never a build tool."""
    import shutil
    import socket
    from test_seed_platform import dns_example, dns_exchange

    cli, planner = folder/"bin/c100", folder/"bin/c100-plan"
    flag, local, pin = "--dns-query", "--linux-loopback", "4:7f000002:257"
    grant = [flag, pin, "node.test", "A"]
    root = folder/"query $project"
    root.mkdir()
    entry = root/"main.c100"
    entry.write_bytes(dns_example())
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/cc", CC="/missing/cc")

    def run(*args, status=0, **overrides):
        p = subprocess.run([cli, *args], cwd=folder, env={**env, **overrides}, capture_output=True, timeout=30)
        assert p.returncode == status and not p.stdout, (args, p.returncode, p.stderr[:300])

    def request(args, code):
        return invoke(planner, ("\0".join(args)+"\0\0").encode(), code)

    for project in (False, True):
        where = ["--project", "d"] if project else ["src"]
        for value, kind in ((pin, "A"), ("6:20010db8"+"0"*23+"1:1", "AAAA")):
            for options in ([flag, value, "node.test", kind, local], [local, flag, value, "node.test", kind]):
                args = ["run", *where, *options, "--opt", "2"]
                role = f"315:{args.index(value)+1}"
                expected = ([len(args), 3, 0, 0, "36:0", role, 61, 290] if project else
                            [len(args), 0, 0, 0, role, 291])
                assert request(args, 0).split() == [str(x).encode() for x in (*expected, 35, 9, 10, 12)]
        for index, values in ((1, ("--opt", "4:00000000:1", "4:e0000001:1", "4:7f000002:01")),
                              (2, ("--opt", "Node.test", "n.test.", "n..test", "127.0.0.1", "x"*64)),
                              (3, ("--opt", "a", "AA", "AAA", "AAAAA", "CNAME"))):
            for value in values:
                invalid = grant.copy()
                invalid[index] = value
                assert not request(["run", *where, local, *invalid], 2)
        for extra in (grant, ["--input-file", "f"], ["--tcp-peer", pin], ["--tcp-listen", pin],
                      ["--async", "job"], ["--print-result"], ["--cache", "x"], ["--threads"],
                      ["--tls-peer", "ca", "name.test", pin], ["--tls", "ca", "cert", "key"]):
            assert not request(["run", *where, local, *grant, *extra], 2)
            assert not request(["run", *where, local, *extra, *grant], 2)
        for args in (["run", *where, local, *grant[:2]], ["run", *where, local, *grant[:3]],
                     ["run", *where, *grant], ["run", *where, "--linux-loopback-tls", *grant],
                     ["build", *where, local, *grant, "-o", "app"],
                     ["lock", *where, *(["--entry"] if project else []), local, *grant, "-o", "file"]):
            assert not request(args, 2)

        selected = ["--project", root] if project else [entry]
        lock = folder/("resolver pins" if project else "resolver pin")
        run("lock", *selected, *(["--entry"] if project else []), local, "-o", lock)
        graph = lock/"main.c100.lock" if project else lock
        original = graph.read_bytes()
        run("run", *selected, local, "--locked", lock, status=3,
            C100_DNS_QUERY=pin, dns_slot="1", selected=pin)
        for family, opt in ((socket.AF_INET, "0"), (socket.AF_INET6, "2")):
            args = [cli, "run", *selected, "QUERY", local, "--opt", opt]
            if opt == "2":
                args.extend(["--locked", lock])
            trace = folder/"resolver exec"
            if shutil.which("strace"):
                args = ["strace", "-qq", "-f", "-s", "512", "-e", "execve", "-o", trace, *args]
            target = dns_exchange(args, family, cwd=folder, env=env)
            if trace.exists():
                passed = [line for line in trace.read_text().splitlines() if target in line]
                assert len(passed) == 2 and '/product"' in passed[1], passed
                assert f'"--dns-query", "{target}", "node.test", "A"' in passed[1]
            assert target.encode() not in original and graph.read_bytes() == original

        linker = folder/"changed resolver"
        linker.write_text('#!/bin/sh\n"$REAL" "$@" || exit 2\nprintf " " >> "$CHANGE"\n')
        linker.chmod(0o700)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as held:
            held.bind(("127.0.0.2", 0))
            target = "4:7f000002:"+str(held.getsockname()[1])
            for changed in (entry, graph):
                saved = changed.read_bytes()
                try:
                    run("run", *selected, local, "--locked", lock, flag, target, "node.test", "A", status=2,
                        C100_LD=linker, REAL=env.get("C100_LD", "ld"), CHANGE=changed)
                    assert changed.read_bytes() == saved+b" "
                finally:
                    changed.write_bytes(saved)
            held.setblocking(False)
            try:
                packet = held.recv(300)
            except BlockingIOError:
                continue
            raise AssertionError(packet)
    print("DNS grants passed file and project runs, graph review and exclusive argument checks")


def loopback_commands(folder):
    cli = folder / "bin/c100"
    env = dict(os.environ, TMPDIR=str(folder), C100_CLANG="/missing/clang", CC="/missing/cc")
    base = BUILD.parent/"examples/network"
    source = base/"loopback.c100"
    lock = folder/"owner lock"
    app = folder/"ping"
    data = folder/"input $name"
    data.write_bytes(b"\x04ping")

    def run(action, *args, status=0):
        p = subprocess.run([cli,action,source,"--linux-loopback",*args], cwd=folder,
                           env=env, capture_output=True, timeout=15)
        assert p.returncode == status and not p.stdout, (args,p.returncode,p.stderr[:300])
        return p.stderr

    run("lock","--root",base,"-o",lock)
    run("build","--locked",lock,"-o",app)
    old = app.read_bytes()
    subprocess.run([app],check=True,timeout=10)
    run("run","--locked",lock,"--root",base,"--input-file",data,"--opt","2")
    data.write_bytes(b"")
    run("run","--input-file",data,status=1)
    for flags in (["--input-file",data], ["--input-tcp"], ["--stdin"], ["--print-result"],
                  ["--c-api"], ["--async","main"], ["--linux-loopback"]):
        run("build","-o",app,*flags,status=2)
    lock.write_bytes(lock.read_bytes()+b"x")
    assert run("build","--locked",lock,"-o",app,status=1).startswith(b"E0304 ")
    assert app.read_bytes() == old
    # The packaged transport is a real graph dependency. A stale
    # library pin must stop the build before replacing the program.
    lock = folder/"library lock"
    run("lock", "-o", lock)
    net = folder/"std/net.c100"
    saved = net.read_bytes()
    try:
        net.write_bytes(saved + b"// changed driver policy\n")
        assert run("build", "--locked", lock, "-o", app, status=1).startswith(b"E0304 ")
        assert app.read_bytes() == old
    finally:
        net.write_bytes(saved)
    run("run", "--locked", lock)
    for stem in ("loopback", "datagrams", "resolver"):
        source = folder/(stem + "6.c100")
        original = (base/(stem + ".c100")).read_bytes()
        # The UDP examples also pass the binder as a thin callback.
        source.write_bytes(original.replace(b"linux_datagram", b"linux_datagram6")
                           .replace(b"linux_listen(", b"linux_listen6("))
        run("run", "--root", base, "--opt", "2")
    for name in ("wire.c100", "partial.c100"):
        for mode in (["interpret"], ["run", "--opt", "0"], ["run", "--opt", "2"]):
            result = subprocess.run([cli, mode[0], folder/"examples"/name, *mode[1:]], cwd=folder,
                                    env=env, capture_output=True, timeout=20, check=True)
            assert result.stdout == (b"0\n" if mode[0]=="interpret" else b""), result
    print("Standalone loopback passed IPv4/IPv6, library pins, file grants, refusal and rollback")


def stream_commands(folder):
    # Neither the CLI nor streams may discover tools from the surrounding host.
    env = dict(PATH="", C100_LLC="/missing", C100_LD="/missing", C100_OPT="/missing")
    cli, raw = folder/"bin/c100", folder/"bin/c100-ir"
    source = folder/"a $ \n path.c100"
    main = b"module demo;i32 main(){return -123;}"
    bridge = b"module demo;#extern_c i32 helper();i32 main(){return helper();}"
    transform = b"module demo;i32 transform_main(slice<u8> src,slice_mut<u8> dst){return 0;}"
    cases = [
        ("eval", ["dec","-99"], ["--eval","dec","-99"], b"module demo; i32 dec(i32 x){return x-1;}", 0),
        ("eval", ["main"], ["--eval","main"], main, 0),
        ("eval", ["main","--fuel","100"], ["--eval","main","--fuel","100"], main, 0),
        ("eval", ["main","--fuel","1"], ["--eval","main","--fuel","1"], main, 101),
        ("eval", ["missing"], ["--eval","missing"], main, 2),
        ("ir", [], ["--eval", "--ir"], main, 0),
        ("ir", [], ["--eval", "--ir"], main.replace(b"-123", b"1/0"), 0),
        ("ir", [], ["--eval", "--ir"], main.replace(b"-123", b"true"), 1),
        ("interpret", [], ["--interpret"], main, 0),
        ("interpret", [], ["--interpret"], main.replace(b"-123", b"1/0"), 101),
        ("interpret", [], ["--interpret"], main.replace(b"-123", b"true"), 1),
        ("tokens", [], ["--tokens"], main, 0),
        ("emit-llvm", [], [], main, 0),
        ("llvm", [], [], main, 0),
        ("llvm", [], [], main.replace(b"-123", b"true"), 1),
        ("c-header", [], ["--c-header"], bridge, 0),
    ]
    for flag, data in [("--print-result", main), ("--c-imports", bridge),
                       ("--c-api", b"module demo;pub i32 f(){return 7;}"),
                       ("--transform", transform), ("--transform-aarch64", transform)]:
        for spelling in ("emit-llvm", "llvm"):
            cases.append((spelling, [flag], [flag], data, 0))

    def result(args, status, data=None):
        p = subprocess.run(args, input=data, env=env, capture_output=True, timeout=10)
        assert p.returncode == status, (args, status, p.stderr[:500])
        assert bool(p.stdout) == (status == 0), (args, p.stdout[:100])
        return p.stdout, p.stderr

    for command, flags, expected, data, status in cases:
        source.write_bytes(data)
        actual = result([cli, command, source, *flags], status)
        assert actual == result([raw, *expected], status, data)
        if command == "interpret" and status == 0:
            assert actual == (b"-123\n", b"")
    # A shared root option never opens a graph for a token-only query.
    source.write_bytes(b"module scan;import unknown;i32 answer(){return 42;}")
    missing = folder / "no such root"
    expected = result([BUILD/"c100", "tokens", source, "--root", missing], 0)
    assert result([cli, "tokens", source], 0) == expected
    assert result([cli, "tokens", source, "--root", missing], 0) == expected
    for options in (["--root"], ["--root", ""], ["--root", missing]*2,
                    ["--root", folder, "--locked", missing]):
        result([cli, "tokens", source, *options], 2)
    # Inspect checked library IR without inventing a process entry.
    for body in (b"pub i32 inc(i32 n) #requires(n>0){return n+1;}",
                 b"f64 f(f64 a){return a;}", b"i32 f(i32[2] a){return a[0];}",
                 b"async i32 f(){await yield_now();return 2;}",
                 b"T id<T>(T x){return x;} i32 f(){return id::<i32>(3);}"):
        data = b"module lib;" + body
        source.write_bytes(data)
        ir, err = result([raw, "--emit-llvm"], 0, data)
        assert not err and b"define internal" in ir
        assert b"@c100_start" not in ir and b".globl _start" not in ir
        for spelling in ("llvm", "emit-llvm"):
            assert result([cli, spelling, source], 0) == (ir, b"")
            assert b"E0301" in result([cli, spelling, source, "--print-result"], 1)[1]
        assert b"E0301" in result([raw], 1, data)[1]
    result([raw, "--emit-llvm", "extra"], 2, data)
    for body in (b"i32 main(i32 n){return n;}", b"i32 bad(){return true;}"):
        data = b"module lib;" + body
        source.write_bytes(data)
        assert result([cli, "llvm", source], 1) == result([raw, "--emit-llvm"], 1, data)
    listing = result([cli, "ir", folder / "examples/midpoint.c100"], 0)[0]
    assert b"demo.midpoint slots=5 input=2 result=1" in listing
    for instruction in (b"binary <= u32 [61,67)", b"const 2 u32 [137,138)",
                        b"guard 4 [51,68)", b"guard 5 [73,109)", b"guard 3 [160,191)"):
        assert instruction in listing, listing
    source.write_bytes(main + b"#terminates i32 bad(){return 1/0;}")
    assert b"E070" in result([cli, "ir", source], 1)[1]
    result([cli, "eval", source, "--ir"], 2)
    for command in ("ir", "interpret", "tokens", "emit-llvm", "llvm", "c-header"):
        result([cli, command], 2)
        for flags in (["--locked", "path"], ["--opt", "2"], ["--stdin"],
                      ["--print-result", "--transform"], ["--c-imports", "--c-api"]):
            result([cli, command, source, *flags], 2)
    params = ",".join(f"i32 a{i}" for i in range(64))
    source.write_text(f"module many; i32 last({params}){{return a63;}}")
    full = [cli, "eval", source, "last", *map(str, range(64))]
    assert result([*full, "--fuel", "1000"], 0) == (b"63\n", b"")
    result([*full, "64", "--fuel", "1000"], 2)
    with_root = [*full[:4], "--root", folder, *full[4:]]
    assert result([*with_root, "--fuel", "1000"], 0) == (b"63\n", b"")
    result([*with_root, "64", "--fuel", "1000"], 2)
    # Names, arguments and fuel words include their terminating NULs.
    # Directory words are sent on descriptors, outside that byte budget.
    planner = folder/"bin/c100-plan"
    capacity = 32768 - sum(len(word)+1 for word in ("pick", "", "--fuel", "1"))
    for flags in (["--root", "path", "pick"], ["pick", "--root", "path"]):
        for size, status in ((capacity, 0), (capacity+1, 2)):
            words = ["eval", "file", *flags, "9"*size, "--fuel", "1"]
            frame = ("\0".join(words)+"\0\0").encode()
            assert bool(invoke(planner, frame, status)) == (status == 0)
    # Root entry selection and trap ranges belong to their defining files.
    root = folder / "local $ modules"
    root.mkdir()
    lib = root / "helper.c100"
    lib.write_bytes(b"module helper; pub i32 divide(i32 d){return 42/d;}")
    source.write_bytes(b"module demo;import helper;i32 main(){return helper.divide(0);}"
                       b"i32 call(i32 n){return helper.divide(n);}")
    start = lib.read_bytes().index(b"42/d")
    listing = result([cli, "ir", source, "--root", root], 0)[0]
    for flags in (["--root",root]*2, ["--c-api","--root",root,"--print-result"], ["--root",root,"--transform","--print-result"],
                  ["--root",root,"--c-imports","--transform"], ["--root", root, "--print-result", "--print-result"]):
        result([cli, "emit-llvm", source, *flags], 2)
    for flags in ([], ["--print-result"]):
        args = [source, "--root", root, *flags]
        assert result([cli, "llvm", *args], 0) == result([cli, "emit-llvm", *args], 0)
    assert b"helper.divide" in listing and b"demo.main" in listing
    assert f"binary / i32 [{start},{start+4})".encode() in listing
    for args in (["interpret",source,"--root",root], ["eval",source,"--root",root,"call","0"]):
        assert result([cli,*args],101) == (b"", f"T0002 at [{start},{start+4})\n".encode())
    call = [cli,"eval",source,"--root",root]
    assert result([*call,"call","1"],0) == (b"42\n",b"")
    # Keep the original path words intact, including shell metacharacters
    # and newlines. The same lock is understood by the cold checker.
    lock = folder/"call $ \n pin"
    snapshot = result(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2" 3< "$3" 4< "$4"',
                       "lock", raw, source, root, folder], 0)[0]
    lock.write_bytes(snapshot)
    rooted, locked = ["--root", root], ["--locked", lock]
    local = root/"entry.c100"
    local.write_bytes(source.read_bytes())
    assert result([cli, "eval", local, "call", *locked, "2"], 0) == (b"21\n", b"")
    for graph in (rooted, rooted+locked, locked+rooted):
        for n, status in (("-2", 0), ("0", 101)):
            reference = result([BUILD/"c100", "eval", source, "call", *graph, n], status)
            for words in (["call", *graph], [*graph, "call"]):
                assert result([cli, "eval", source, *words, n], status) == reference
    for args in (["call", *rooted, *rooted, "1"], ["call", *locked, *locked],
                 [*rooted, "call", *locked, "1"], ["call", "1", *rooted],
                 ["call", "--locked"], ["call", "--root"]):
        result([cli, "eval", source, *args], 2)
    invocation = [cli, "eval", source, "call", *locked, *rooted, "1", "--fuel", "100"]
    saved = lib.read_bytes()
    lib.write_bytes(saved+b" ")
    assert result(invocation, 1) == (b"", b"E0304 at [0,0)\n")
    assert lock.read_bytes() == snapshot
    lib.write_bytes(saved)
    assert result(invocation, 0) == (b"42\n", b"")
    library = folder / "imported library.c100"
    library.write_bytes(b"module wrapper;import helper;pub i32 f(i32 x){return helper.divide(x);}")
    library_pin = folder / "library pin"
    library_pin.write_bytes(result(["/bin/sh", "-c", 'exec "$1" --lock-project < "$2" 3< "$3" 4< "$4"',
                                    "lock", raw, library, root, folder], 0)[0])
    ir, err = result([cli, "llvm", library, *rooted], 0)
    assert not err and b"@c100_start" not in ir and b".globl _start" not in ir
    for spelling in ("llvm", "emit-llvm"):
        args = [cli, spelling, library, *rooted, "--locked", library_pin]
        assert result(args, 0) == (ir, b"")
        assert b"E0301" in result([*args, "--print-result"], 1)[1]
        lib.write_bytes(saved+b" ")
        assert result(args, 1) == (b"", b"E0304 at [0,0)\n")
        lib.write_bytes(saved)
    import json
    race = folder / "race.c100"
    race.write_text("module race;async i32 race(){await yield_now();return 42;}")
    flags = ["race", "--trace", "--seed", "0", "--input-hex", "2a"]
    assert result([*call,"call","1","--fuel","100"],0) == (b"42\n",b"")
    result([cli, "eval", race, "race", "--fuel", "1"], 2)
    result([*call,"call","1","--fuel","0"],2)
    result([*call,"call","1","--fuel","2","--fuel","1"],2)
    event, err = result([cli, "eval", race, *flags], 0)
    assert not err and json.loads(event)["value"] == 42
    assert result([raw, "--eval", *flags], 0, race.read_bytes()) == (event, b"")
    assert result([cli, "eval", race, "race", "--root", folder, *flags[1:]], 0) == (event, b"")
    for args in (["divide","1"], ["--root",root,"call","1"], [], ["--locked"]):
        result([*call,*args],2)
    lib.write_bytes(lib.read_bytes()+b"async i32 ready(){return 1;}")
    assert result([*call,"call","1"],0) == (b"42\n",b"")
    lib.write_bytes(lib.read_bytes()+b"async i32 invalid(){return false;}")
    assert result([*call,"call","1"],1)[1].startswith(b"E04")
    lib.unlink()
    lib.symlink_to(source)
    assert result([*call,"call","1"],1)[1].startswith(b"E03")
    lib.unlink()
    print("Standalone interpretation, token spans and LLVM emission passed with empty PATH")


def schedule_commands(folder):
    """Exercise checked exploration, publication and replay with no LLVM or C tools."""
    import json
    cli = folder / "bin/c100"
    root = folder / "schedule inputs"
    root.mkdir()
    env = dict(os.environ, TMPDIR=str(root), C100_LLC="/missing", C100_LD="/missing")
    source = root / "probe.c100"
    saved = root / "- witness $()"
    pin = root / "pin"
    source.write_text("""module probe;
        async i32 run(){
            match(await read_byte()){
                Some(x)=>{#check(x!=42);}
                None=>{return 0;}
            }
            return 1;
        }""")

    def run(*flags, status=0):
        p = subprocess.run([cli, "schedule", source, *flags], env=env, capture_output=True, timeout=30)
        assert p.returncode == status, (flags, p.returncode, p.stderr[:250])
        assert not list(root.glob(".c100.*"))
        if status == 2:
            assert not p.stdout
            return
        assert not p.stderr, p.stderr
        return json.loads(p.stdout)

    subprocess.run([cli, "lock", source, "-o", pin], env=env, check=True)
    selected = ["--root",root,"--locked",pin,"run"]
    data = run(*selected, "--runs", "3", "--seed", str(2**64-1))
    assert data["runs"] == 3 and data["trace"]["seed"] == 1 and data["trace"]["value"] == 0
    assert run(*selected, "--input-hex", "", "--runs", "3", "--seed", str(2**64-1)) == data
    assert run("run", "--input-hex", "") == run("run")
    run("run", "--input-hex", status=2)
    run("run", "--input-hex", "", "--input-hex", "", status=2)
    limited = run("run", "--steps", "1", status=1)
    assert limited["trace"]["status"] == "limit"
    result = run(*selected, "--input-hex", "2a03616263", "--runs", "4", "--seed", "33",
                 "--shrink", "--save", saved, status=1)
    trace = result["trace"]
    assert (result["runs"], result["reductions"]) == (1, 3)
    assert (trace["status"], trace["seed"], trace["input"]) == ("property", 0, "2a")
    original = saved.read_bytes()
    assert original == json.dumps(trace, separators=(",", ":")).encode() + b"\n"
    run("run", "--save", saved, status=2)
    assert saved.read_bytes() == original
    assert run(*selected, "--replay", saved) == {"reproduced": True, "trace": trace}
    saved.write_text(json.dumps(trace, indent=2, sort_keys=True))
    assert run(*selected, "--replay", saved) == {"reproduced": True, "trace": trace}
    for before, after in ((b'"abi":4', b'"abi":3'), (b'"target":"x86_64-pc-linux-gnu"', b'"target":"other"'),
                          (b'"choice":0', b'"choice":1'), (b'"read":1', b'"read":0'),
                          (b'"start":', b'"start":1'), (b'"function":"run"', b'"function":"other"')):
        assert before in original
        saved.write_bytes(original.replace(before, after, 1))
        assert run(*selected, "--replay", saved, status=1) == {"reproduced": False, "trace": trace}
    for broken in (original + original, original[:40], b'{}', b'["direct-vm-1","failure",100,0,1,0,1]\n'):
        saved.write_bytes(broken)
        run("run", "--replay", saved, status=2)
    saved.write_bytes(original)
    source.write_text(source.read_text().replace("42", "43"))
    assert not run("run", "--replay", saved, status=1)["reproduced"]
    refused = root / "refused"
    for args in (["--runs", "0"], ["--runs", "1001"], ["--runs", "2", "--runs", "3"],
                 ["--shrink", "--shrink"], ["--steps", "0"], ["--input-hex", "f"],
                 ["--seed", "1", "--replay", saved], ["--replay", saved]):
        run("run", *args, "--save", refused, status=2)
        assert not refused.exists()
    # A complete or budget-limited trace remains replayable after save.
    for flags, code in (((), 0), (("--input-hex", ""), 0), (("--steps", "1"), 1)):
        trial = run("run", *flags, "--save", refused, status=code)
        assert run("run", "--replay", refused) == {"reproduced": True, "trace": trial["trace"]}
        refused.unlink()

    # One bad producer must never leave a witness or a success report.
    engine = cli.with_name("c100-ir")
    backup = engine.with_suffix(".saved")
    output = root / "producer"
    engine.rename(backup)
    # The actual compiler must still take and check the private lock.
    env["REAL"] = str(backup)
    worker = ('#!/bin/sh\ncase $1 in --eval-project|--eval-project-locked) ;; '
              '*) exec "$REAL" "$@" ;; esac\n')
    try:
        engine.write_text(worker + 'cat "$PRODUCER"\nexit "$STATUS"\n')
        engine.chmod(0o700)
        env["PRODUCER"] = str(output)
        report = json.dumps(data, separators=(",", ":")).encode() + b"\n"
        for code, payload in ((0, b""), (1, b""), (0, report[:-1]), (0, report[:-2]+b"\n"),
                              (0, report + b"extra\n"), (0, report.replace(b'"steps":', b'"bad":')),
                              (1, report), (2, report)):
            env["STATUS"] = str(code)
            output.write_bytes(payload)
            run("run", status=2)
            run("run", "--save", refused, status=2)
            assert not refused.exists()
        # A genuine successful trace plus a diagnostic cannot pass either
        # the PATH-free stream or the descriptor-based save request.
        engine.write_text(worker + '"$REAL" "$@"\nprintf "unexpected\\n" >&2\n')
        for args in ((),("--save",refused)):
            mixed=subprocess.run([cli,"schedule",source,"run",*args],env=env,
                                 capture_output=True,timeout=10)
            assert mixed.returncode==2 and not mixed.stdout and b"unexpected" in mixed.stderr
            assert not refused.exists()
        # Even a valid report cannot hide NUL output on the diagnostic
        # channel or supply a final trailer if the checker fails.
        engine.write_text(r"""#!/bin/sh
"$CAT" "$PRODUCER"
printf '\000' >&2
""")
        import shutil
        for payload in (report, report+b"\00000+"):
            output.write_bytes(payload)
            rejected = subprocess.run([cli,"schedule",source,"run"],
                env=dict(env,PATH="",CAT=shutil.which("cat")),capture_output=True,timeout=10)
            assert rejected.returncode==2 and not rejected.stdout,rejected
        # A producer may claim source rejection without a trace.
        # Require the same complete diagnostic for both private routes.
        noise = root / "noise"
        engine.write_text(worker + 'cat "$NOISE" >&2\nexit 1\n')
        for args in (("--save", refused), ("--replay", saved)):
            for err in (b"tool failure\n", b"E0400 at [5,1)\n", b"E0400 at [1,5)",
                        b"E0400 at [1,5)\nextra\n", b"E0400 at [1,4194305)\n",
                        b"E0400 at [1,5)\n\x00", b"\x1b[2J", b"x"*4096, b"x"*4097):
                noise.write_bytes(err)
                result = subprocess.run([cli,"schedule",source,"run",*args],
                                        env=dict(env,NOISE=str(noise)),capture_output=True,timeout=10)
                assert result.returncode == 2 and not result.stdout, result
                if len(err) > 4096 or b"\0" in err or b"\x1b" in err:
                    assert err not in result.stderr
                else:
                    assert result.stderr == err
                assert saved.read_bytes() == original and not refused.exists()
        engine.write_text(worker + 'cat "$PRODUCER"\nexit "$STATUS"\n')
        # A bad regeneration is a tool failure. It must not become a JSON
        # mismatch or change the original witness.
        for code, payload in ((0, b""), (0, original[:-1]), (0, original+original),
                              (0, original+b"extra\n"), (0, report), (0, b"{}\n"),
                              (0, original.replace(b'"run"', b'"other"')),
                              (1, original), (2, original)):
            env["STATUS"] = str(code)
            output.write_bytes(payload)
            run("run", "--replay", saved, status=2)
            assert saved.read_bytes() == original
    finally:
        backup.replace(engine)
    source.write_text("module probe; async i32 run(){return true;}")
    invalid = subprocess.run([cli, "schedule", source, "run", "--save", refused], env=env,
                             capture_output=True, timeout=10)
    assert invalid.returncode == 1 and b"E0400" in invalid.stderr and not invalid.stdout
    assert not refused.exists()
    invalid = subprocess.run([cli, "schedule", source, "run", "--replay", saved], env=env,
                             capture_output=True, timeout=10)
    assert invalid.returncode == 1 and b"E0400" in invalid.stderr and not invalid.stdout
    assert saved.read_bytes() == original
    saved.unlink()
    saved.symlink_to(source)
    run("run", "--replay", saved, status=2)
    run("run", "--save", saved, status=2)
    print("Schedule trials, seed wrap, failure shrinking, exclusive save, replay and mismatch checks passed")


def project_schedules(folder):
    """Exercise pinned trials and prevent late edits from publishing stale traces."""
    import json
    cli = folder/"bin/c100"
    root = folder/"schedule $ project"
    root.mkdir()
    pins = root/"async pins"
    pin = pins/"main.c100.lock"
    source, helper = root/"main.c100", root/"helper.c100"
    helper.write_text("module helper; pub bool ok(u8 n){return n!=42;}")
    source.write_text("""module app; import helper;
async i32 run(){
    match(await read_byte()){
        Some(n)=>{#check(helper.ok(n));}
        None=>{return 0;}
    }
    return 1;
}""")
    graph = ("--project", root)
    locked = (*graph, "--locked", pins)
    file = (source, "--root", root, "--locked", pin)
    saved, refused = root/"$ witness\n1", root/"refused"
    env = dict(os.environ, TMPDIR=str(root), C100_LLC="/missing", C100_CLANG="/missing")
    subprocess.run([cli, "lock", *graph, "--entry", "--async", "run", "-o", pins],
                   env=env, capture_output=True, check=True, timeout=15)

    def run(*args, status=0, error=None, **extra):
        result = subprocess.run([cli, "schedule", *args], cwd=folder, env={**env, **extra},
                                capture_output=True, timeout=30)
        assert result.returncode == status, (args, result)
        assert not refused.exists() and not list(root.rglob(".c100.*"))
        if error is not None:
            assert not result.stdout and error in result.stderr, result
            return
        assert not result.stderr
        return json.loads(result.stdout)

    empty = run(*file, "run", "--input-hex", "", PATH="")
    assert empty == run(*graph, "run", PATH="") == run(*locked, "run", "--input-hex", "", PATH="")
    flags = ("run", "--seed", "9", "--runs", "4", "--input-hex", "2a616263", "--shrink")
    trial = run(*file, *flags, status=1, PATH="")
    assert trial["trace"]["status"] == "property" and trial["trace"]["input"] == "2a"
    assert trial == run(*locked, *flags, "--save", saved, status=1)
    original = saved.read_bytes()
    replay = ("run", "--replay", saved)
    expected = {"reproduced": True, "trace": trial["trace"]}
    for args in (file, graph, locked):
        assert run(*args, *replay) == expected
    for args in ((*locked, "run", "--save", saved), (*locked, "run", "--save", pins/"trial"),
                 (*locked, "run", "--save", root/"trial.c100"), (*locked, "run", "--replay", root),
                 (*graph, "--root", root, "run"), (*graph, "--locked", pin, "run"),
                 (*locked, "--locked", pins, "run"), (*locked, *replay, "--save", refused)):
        run(*args, status=2, error=b"")
    assert not (pins/"trial").exists() and saved.read_bytes() == original
    before = helper.read_bytes()
    helper.write_bytes(before.replace(b"42", b"43"))
    for args in (("run",), replay, (*flags, "--save", refused)):
        run(*locked, *args, status=1, error=b"E0304")
    assert not run(*graph, *replay, status=1)["reproduced"]
    helper.write_bytes(before)

    # Mutate one input after the real VM returned the correct bytes.
    # Check both an implicit private graph and an explicit lock set.
    engine = cli.with_name("c100-ir")
    backup = engine.with_suffix(".saved")
    engine.rename(backup)
    try:
        engine.write_text('#!/bin/sh\nstatus=0\n"$REAL" "$@" || status=$?\n'
                          'if [ "$1" = --eval-project-locked ]; then printf "\\n" >> "$EDIT"; fi\n'
                          'exit "$status"\n')
        engine.chmod(0o700)
        for args, changed, status, error in ((locked, source, 2, b"entry changed"),
                                             (locked, pin, 2, b"lock changed"),
                                             (graph, helper, 1, b"E0304"),
                                             (locked, saved, 2, b"witness changed"),
                                             (file, source, 2, b"source changed"),
                                             (file, pin, 2, b"lock changed"),
                                             (file, saved, 2, b"witness changed"),
                                             ((source, "--root", root), helper, 1, b"E0304")):
            for operation in (replay, ("run", "--save", refused)):
                if changed == saved and operation != replay:
                    continue
                before = changed.read_bytes()
                run(*args, *operation, status=status, error=error, REAL=backup, EDIT=changed)
                assert changed.read_bytes() == before+b"\n"
                changed.write_bytes(before)
        # A byte comparison alone would accept this replacement.
        engine.write_text('#!/bin/sh\nstatus=0\n"$REAL" "$@" || status=$?\n'
                          'if [ "$1" = --eval-project-locked ]; then\n'
                          '  cp -- "$EDIT" "$EDIT.swap" && mv -- "$EDIT.swap" "$EDIT" || exit 2\n'
                          'fi\nexit "$status"\n')
        for changed in (source, pin, saved):
            old = changed.stat().st_ino
            run(*file, *replay, status=2, error=b"campaign inputs changed", REAL=backup, EDIT=changed)
            assert changed.stat().st_ino != old
    finally:
        backup.replace(engine)
    assert saved.read_bytes() == original and run(*locked, *replay) == expected
    print("Project schedules passed locked shrinking, replay, invalid combinations and late edit rejection")


def async_project_commands(folder):
    """Check the same eventual result in a PATH-empty VM and both LLVM modes."""
    cli=folder/"bin/c100"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        app=Path(tmp)
        tests=app/"tests"
        tests.mkdir()
        helper=app/"helper.c100"
        helper.write_text("module helper; pub i32 status(){return 0;}")
        pins=app/"pins"
        def run(command,*args,status=0,native=False):
            env=dict(os.environ,script="12")
            if not native:
                env["PATH"]=""
            p=subprocess.run([cli,command,"--project",app,*args],env=env,
                             capture_output=True,timeout=30)
            assert p.returncode==status,(args[:4],p.stdout,p.stderr)
            return p

        reader="""module reader; import helper;
            i32 main(){return 42;}
            async i32 verify(){
                await yield_now();
                match(await read_byte()){Some(n)=>{#check(n==0);} None=>{return -1;}}
                match(await read_byte()){Some(n)=>{#check(n==255);} None=>{return -1;}}
                match(await read_byte()){Some(n)=>{return 1;} None=>{return helper.status();}}
            }"""
        for name in (".first source","second"):
            (tests/(name+".c100")).write_text(reader)
        run("lock","-o",pins,native=True)
        flags=("--async","verify")
        modes=((),("--opt","0"),("--opt","2"))
        for opt in modes:
            p=run("test","--input-hex","00fF","--locked",pins,*flags,*opt,native=bool(opt))
            assert p.stdout==b"2 passed, 0 failed, 0 errors\n" and p.stderr.count(b"--async verify")==2,p
        for extra in ((),("--input-hex","")):
            p=run("test",*flags,*extra,status=1)
            assert p.stderr.count(b"Returned -1\n")==2,p
        for bad in (("--async",),("--async","a/b"),("--input-hex","00"),
                    (*flags,"--stdin"),(*flags,*flags),(*flags,"--input-hex","-1"),
                    (*flags,"--input-hex","0"),(*flags,"--input-hex","00"*32769),
                    (*flags,"--input-hex","","--input-hex","00")):
            p=run("test",*bad,status=2)
            assert b"TEST " not in p.stderr,p
        helper.write_text("module helper; pub i32 status(){return 1;}")
        for opt in modes:
            p=run("test",*flags,"--input-hex","00ff","--locked",pins,*opt,
                  native=bool(opt),status=1)
            assert p.stderr.count(b"E0304")==2 and b"Returned" not in p.stderr,p
        for file in tests.iterdir():
            file.unlink()
        examples=["async i32 verify(){return -2147483648;}",
                  "async i32 verify(){return 256;}",
                  "async u32 verify(){return 4294967295;}",
                  "async i32 verify(){return 1/0;}",
                  "i32 verify(){return 0;}",
                  "async i32 wrong(){return 0;}",
                  "async bool verify(){return false;}",
                  "async i32 verify(i32 a){return a;}",
                  "async u32 verify(){return 0;}"]
        for i,decl in enumerate(examples):
            (tests/f"case{i}.c100").write_text("module t; "+decl)
        for opt in modes:
            p=run("test",*flags,*opt,native=bool(opt),status=1)
            assert p.stdout==b"1 passed, 8 failed, 0 errors\n",p
            assert p.stderr.count(b"E0400")==4 and p.stderr.count(b"FAIL (trap)")==1,p
            for n in (-2147483648,256,4294967295):
                assert f"Returned {n}\n".encode() in p.stderr,p
        for file in tests.iterdir():
            file.unlink()
        (tests/"max.c100").write_text("""module max;
            async i32 verify(){match(await read_byte()){
                Some(n)=>{return cast<i32>(n)-255;} None=>{return 1;}
            }}""")
        for opt in modes:
            run("test",*flags,"--input-hex","ff"*32768,*opt,native=bool(opt))
    print("Async project scripts, fresh input, locks, traps and full results passed")


def file_lock_publication(folder):
    """A staged dependency pin must survive a fresh locked check and commit."""
    import shutil

    root = folder / "pin checks"
    proxy = root / "bin"
    proxy.mkdir(parents=True)
    cli = proxy / "c100"
    shutil.copy2(folder / "bin/c100", cli)
    (proxy / "c100-plan").symlink_to(folder / "bin/c100-plan")
    writer = proxy / "c100-ir"
    writer.write_text(r'''#!/bin/sh
set -eu
case "$1:$CHANGE" in
    --lock-project:other) exec cat unrelated ;;
    --lock-project:noise) printf 'unexpected\n' >&2 ;;
    --check-json:silent) exit 0 ;;
    --check-json:partial) printf '{"schema":1'; exit 0 ;;
esac
"$REAL" "$@"
case "$1:$CHANGE" in
    --lock-project:dependency) printf ' ' >> dep.c100 ;;
    --lock-project:trailing) printf '\000' ;;
    --check-json:truncated) exit 1 ;;
    --check-json:nul) printf '\000' ;;
    --check-json:diagnostic) printf 'unexpected\n' >&2 ;;
    --check-json:candidate) printf ' ' >> /proc/self/fd/5 ;;
    --check-json:source) printf ' ' >> "$SOURCE" ;;
    --check-json:destination) printf competing > "$DEST" ;;
    --check-json:parent) "$MOVE" output old; mkdir output ;;
esac
''')
    writer.chmod(0o700)
    # Force a lost race after the complete publication decision.
    move = proxy / "mv"
    move.write_text('''#!/bin/sh
if [ "$CHANGE" = late ]; then printf competing > "$DEST"; fi
exec "$MOVE" "$@"
''')
    move.chmod(0o700)
    source = root / "root $ \nfile.c100"
    dep = root / "dep.c100"
    output = root / "output"
    output.mkdir()
    dest = output / "dependency pin"
    source.write_text("module app; import dep; i32 main(){return dep.answer();}")
    dep.write_text("module dep; pub i32 answer(){return 0;}")
    engine = folder / "bin/c100-ir"
    base = dict(os.environ, REAL=engine, MOVE=shutil.which("mv"), SOURCE=source, DEST=dest,
                PATH=str(proxy) + os.pathsep + os.environ["PATH"])

    def request(change="", status=2):
        result = subprocess.run([cli, "lock", source, "--root", root, "-o", dest],
                                env=dict(base, CHANGE=change), cwd=root, capture_output=True, timeout=15)
        assert result.returncode == status and not result.stdout, (change, result)
        assert bool(result.stderr) == bool(status) and not list(root.rglob(".c100.*")), (change, result)
        return result

    src, helper = source.read_bytes(), dep.read_bytes()
    source.write_text("module unrelated;")
    request(status=0)
    dest.rename(root / "unrelated")
    source.write_bytes(src)
    request(status=0)
    good = dest.read_bytes()
    assert good == subprocess.check_output(["/bin/sh", "-c",
        'exec "$0" --lock-project < "$1" 3< "$2" 4< "$3"', engine, source, root, folder])
    dest.write_bytes(b"previous")
    for edit in ("other", "noise", "trailing", "dependency", "source", "silent", "partial",
                 "truncated", "nul", "diagnostic", "candidate", "parent"):
        request(edit)
        if edit == "parent":
            assert not list(output.iterdir())
            output.rmdir()
            (root / "old").rename(output)
        assert dest.read_bytes() == b"previous"
        assert (source.read_bytes() != src) == (edit == "source")
        assert (dep.read_bytes() != helper) == (edit == "dependency")
        source.write_bytes(src)
        dep.write_bytes(helper)
    source.write_text("module app; i32 main(){return false;}")
    assert b"E0400" in request(status=1).stderr and dest.read_bytes() == b"previous"
    source.write_bytes(src)
    alias = output / "also a pin"
    os.link(dest, alias)
    request()
    assert dest.read_bytes() == alias.read_bytes() == b"previous"
    alias.unlink()
    request("destination")
    assert dest.read_bytes() == b"competing"
    dest.unlink()
    request("late")
    assert dest.read_bytes() == b"competing"
    request(status=0)
    assert dest.read_bytes() == good
    print("File locks rejected malformed receipts, stale pins, changed inputs and competing writers")


def project_lock_edits(folder):
    """Edit a previous root or its only dependency during the last lock write."""
    from concurrent.futures import ThreadPoolExecutor
    import shutil

    app = folder/"changing project"
    tests = app/"tests"
    tests.mkdir(parents=True)
    first, last = tests/"a.c100", tests/"b.c100"
    dep = app/"dep.c100"
    first.write_text("module a; import dep; i32 main(){return dep.answer();}")
    last.write_text("module b; i32 main(){return 0;}")
    dep.write_text("module dep; pub i32 answer(){return 0;}")
    target = app/"new locks"
    bin_dir = app/"installation"/"bin"
    bin_dir.mkdir(parents=True)
    for exe in ("c100", "c100-plan"):
        shutil.copy2(folder/"bin"/exe, bin_dir/exe)
    # This test-only adapter runs as part of the private test installation.
    # No executable under the test root should ever be discovered or run.
    helper = bin_dir/"c100-ir"
    helper.write_text("""#!/bin/sh
set -eu
if [ "$1" = --lock-project ] && [ -n "$EDIT" ]; then
    if [ -e "$MARK" ]; then
        printf ' ' >> "$EDIT"
    else
        : > "$MARK"
    fi
fi
exec "$ENGINE" "$@"
""")
    helper.chmod(0o700)
    mark = app/"mark"
    def lock(edit):
        return subprocess.run([bin_dir/"c100", "lock", "--project", app, "-o", target],
                              cwd=app, capture_output=True, timeout=30,
                              env=dict(os.environ, ENGINE=str(folder/"bin/c100-ir"),
                                       EDIT=str(edit), MARK=str(mark)))

    for path, status in [(first, 2), (dep, 1), (tests/"new.c100", 2)]:
        before = path.read_bytes() if path.exists() else b""
        result = lock(path)
        assert path.read_bytes() == before+b" ", result
        assert result.returncode == status and not target.exists(), result
        assert not list(app.glob(".c100.*"))
        if path == dep:
            assert b"E0304" in result.stderr
        mark.unlink()
        if before:
            path.write_bytes(before)
        else:
            path.unlink()
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lock, [""]*4))
    assert sorted(r.returncode for r in results) == [0, 2, 2, 2], results
    assert sorted(p.name for p in target.iterdir()) == ["a.c100.lock", "b.c100.lock"]
    assert not list(app.glob(".c100.*"))
    subprocess.run([folder/"bin/c100", "lock", "--project", app, "--verify", target],
                   cwd=app, env={"PATH": ""}, check=True, timeout=30)
    # The second test has no imports. A change after its check would
    # escape a launcher that only visits each graph once. Repeat with
    # an existing lock directory, keeping --verify offline.
    helper.write_text("""#!/bin/sh
set -eu
if [ "$1" = --check-json ]; then
    case $CHANGE in
        silent) exit 0 ;;
        early) if [ ! -e "$MARK" ]; then exit 0; fi ;;
        late) if [ -e "$MARK" ]; then
            printf '%s\\n' '{"schema":1,"revision":"r0123456789abcdef","ok":true,"diagnostics":[]}'
            exit 0
        fi ;;
    esac
fi
"$ENGINE" "$@"
if [ "$1" = --check-project-locked ]; then
    if [ ! -e "$MARK" ]; then : > "$MARK"; exit 0; fi
    case $CHANGE in
        edit) printf ' ' >> "$VICTIM" ;;
        insert) : > "$VICTIM/.unexpected" ;;
        extra)
            for f in "$VICTIM"/.c100.*/locks; do : > "$f/.unexpected"; done ;;
        replace)
            "$MOVE" "$VICTIM" "$VICTIM.saved"
            "$COPY" -R "$VICTIM.saved" "$VICTIM" ;;
        parent)
            "$MOVE" "$VICTIM" "$VICTIM.saved"
            "$MAKE" "$VICTIM" ;;
    esac
fi
""")
    other = app/"parent"
    other.mkdir()
    creation = other/"fresh"
    for verify, change, victim in ((False, "edit", dep), (False, "extra", other),
                                   (False, "silent", other), (False, "parent", other),
                                   (True, "edit", dep), (True, "edit", first),
                                   (True, "replace", target), (True, "replace", tests),
                                   (True, "insert", target), (True, "silent", other),
                                   (True, "early", other), (True, "late", other)):
        before = victim.read_bytes() if victim.is_file() else None
        args = ("--verify", target) if verify else ("-o", creation)
        env = dict(os.environ, ENGINE=str(folder/"bin/c100-ir"), MARK=str(mark),
                   CHANGE=change, VICTIM=str(victim), MOVE=shutil.which("mv"),
                   COPY=shutil.which("cp"), MAKE=shutil.which("mkdir"))
        if verify:
            env["PATH"] = ""
        result = subprocess.run([bin_dir/"c100", "lock", "--project", app, *args],
                                cwd=app, capture_output=True, timeout=30, env=env)
        assert result.returncode == 2 and not result.stdout and not creation.exists(), (change, result)
        assert not list(app.rglob(".c100.*")), result
        assert mark.exists(), (change, result)
        mark.unlink()
        if change == "edit":
            assert victim.read_bytes() == before+b" "
            victim.write_bytes(before)
        if change == "insert":
            (victim/".unexpected").unlink()
        if change in ("replace", "parent"):
            saved = Path(str(victim)+".saved")
            if change == "parent":
                assert not list(saved.iterdir()) and not list(victim.iterdir())
            shutil.rmtree(victim)
            saved.rename(victim)
    subprocess.run([folder/"bin/c100", "lock", "--project", app, "--verify", target],
                   cwd=app, env={"PATH": ""}, check=True, timeout=30)

    # The launcher must not mistake a silent or malformed comparison
    # receipt for permission to publish the lock set or the graph.
    planner = bin_dir/"c100-plan"
    actual = planner.with_suffix(".real")
    planner.rename(actual)
    try:
        planner.write_text("""#!/bin/sh
if [ "${1-}" = --scan-graph ] && [ "${2-}" = "$ROLE" ]; then
    : > "$SEEN"
    printf '%s' "$REPLY"
    exit 0
fi
exec "${0%/*}/c100-plan.real" "$@"
""")
        planner.chmod(0o700)
        seen = app/"inventory visited"
        for role, args in (("K", ["lock","--project",app,"-o",creation]),
                           ("G", ["doc","--project",app,"--locked",target])):
            for reply in ("","0","1+"):
                env = dict(os.environ,ENGINE=str(folder/"bin/c100-ir"),MARK=str(mark),
                           CHANGE="unchanged",ROLE=role,SEEN=str(seen),REPLY=reply)
                if role == "G":
                    env["PATH"] = ""
                result = subprocess.run([bin_dir/"c100",*args],cwd=app,capture_output=True,
                                        timeout=30,env=env)
                assert result.returncode==2 and not result.stdout and seen.exists(),result
                assert not creation.exists() and not list(app.rglob(".c100.*")),result
                seen.unlink()
    finally:
        actual.replace(planner)

    # The private planner sorts by source names even when removing the
    # .lock suffix changes the order. Omitted, duplicate and truncated
    # checks or inventory markers invalidate the entire pass.
    def frame(raw, status=0):
        result = subprocess.run([planner, "--interpret"], input=raw, capture_output=True, timeout=10)
        assert result.returncode == status and not result.stderr, (raw, result)
        if status:
            assert not result.stdout
        return result.stdout
    assert frame(b"\0La.c100!.c100.lock\0a.c100.lock\0\0") == b"a.c100\na.c100!.c100\n"
    row = b'\1{"schema":1,"revision":"r0123456789abcdef","ok":true,"diagnostics":[]}\n'
    assert frame(b"\0V2\0"+row*2+b"\0") == b"0123456789abcdef"*2+b"\n"
    for raw in (b"\0L\0", b"\0La.c100.lock\0", b"\0La.c100.lock\0a.c100.lock\0\0",
                b"\0La.c100.lock\0.extra\0\0", b"\0L../a.c100.lock\0\0",
                b"\0V1\0"+row, b"\0V2\0"+row+b"\0", b"\0V1\0"+row*2+b"\0",
                b"\0V2\0"+row+row[1:]+b"\0", b"\0V2\0\1"+row+row[1:]+b"\0",
                b"\0V1\0"+row.replace(b"true", b"false")+b"\0", b"\0V0\0\0"):
        frame(raw, 2)
    # The original sorted catalogue and actual lock directory must
    # agree byte for byte. Filenames are data, even when reordered.
    original = b".dot.c100\na.c100\na.c100!.c100\n"
    pins = b"a.c100!.c100.lock\0.dot.c100.lock\0a.c100.lock\0\0"
    check = b"\0K"+(original+b"\0")*2+pins
    # Both requests start with K. A leading digit alone cannot
    # distinguish a file count from a numeric source filename.
    numeric = b"1.c100\n\0"
    assert frame(b"\0K"+numeric*2+b"1.c100.lock\0\0") == b"1\n"
    assert frame(b"\0K1\0!\0") == b"!"
    frame(b"\0K1\0!!\0", 2)
    frame(b"\0K1.c100\0"+numeric+b"1.c100.lock\0\0", 2)
    assert frame(check) == b"1\n"
    for raw in (check[:-1], check+b"\0", check.replace(b".dot", b".Dot", 1),
                check.replace(b"\n\0", b"\0"), check.replace(b"\n\0", b"\n\n\0"),
                check.replace(b".dot.c100.lock\0", b""), check.replace(b".dot.c100\n", b""),
                check.replace(pins, b".extra\0"+pins), check.replace(pins, b"a.c100.lock\0"+pins),
                check.replace(pins, pins.replace(b".dot", b".new")),
                check.replace(original, b"", 1), check.replace(b"\0.dot", b"\0.new", 1),
                check.replace(original, b"a.c100\n.dot.c100\na.c100!.c100\n")):
        frame(raw, 2)

    # The wide scanner consumes raw listings. Lock checks may only
    # omit the suite scan for a single, explicit main.c100 selection.
    def scan(role, raw, valid=False):
        result = subprocess.run([planner,"--scan-graph",role],input=raw,
                                capture_output=True,timeout=15)
        assert (result.returncode,result.stdout,result.stderr)==(
            (0,b"1\n",b"") if valid else (2,b"",b"")), (role,raw[:80],result)

    listing = b"a.c100\0.dot.c100\0ignored\0a.c100!.c100\0\0"
    sources = original+b"\0"+listing
    for role, prefix, tail in (("K", b"\0K69\0", pins), ("G", b"\0G", b"")):
        scan(role,prefix+sources+tail,True)
        for broken in (sources[:-1],sources+b"\0",sources.replace(b"ignored",b"a.c100"),
                       sources.replace(b"ignored",b".extra.c100"),sources.replace(b"\0.dot",b"\0.new"),
                       sources.replace(b"a.c100\n",b""),sources.replace(b"a.c100\0",b"../a.c100\0"),
                       sources.replace(b"ignored\0",b"x\0"*16382)):
            scan(role,prefix+broken+tail)
        scan(role,prefix+sources+tail+b"\0")
        scan("K" if role=="G" else "G",prefix+sources+tail)
    for action in (b"68",b"144"):
        entry = b"\0K"+action+b"\0main.c100\n\0\0main.c100.lock\0\0"
        scan("K",entry,True)
        for broken in (entry[:-1],entry.replace(action,b"069"),entry.replace(action,b"69"),
                       entry.replace(action,b"143"),entry.replace(b"main",b"else"),
                       entry.replace(b"\n\0\0",b"\n\0main.c100\0\0"),
                       entry.replace(b"main.c100.lock",b".extra\0main.c100.lock")):
            scan("K",broken)
    for bad in (pins[:-1],b"unexpected\0"+pins,b".dot.c100.lock\0"+pins,
                pins.replace(b".dot.c100.lock\0",b""),pins.replace(b".dot",b".new")):
        scan("K",b"\0K69\0"+sources+bad)

    def final(action, count, prior, reports):
        return b"\0W%d\0%d\0" % (action, count)+prior+b"\0"+reports+b"\0"

    a, b = b"0123456789abcdef", b"fedcba9876543210"
    second = row.replace(a, b)
    for create, verify in ((66, 68), (143, 144)):
        assert frame(final(create, 1, b"", row)) == b"-\n"
        assert frame(final(verify, 1, a, row)) == b"-\n"
        frame(final(create, 2, b"", row*2), 2)
        frame(final(verify, 2, a*2, row*2), 2)
    assert frame(final(67, 1, b"", row)) == b"Published 1 project lock in\n"
    assert frame(final(69, 2, a+b, row+second)) == b"Verified 2 project locks in\n"
    for raw in (final(67, 1, a, row), final(69, 1, b"", row), final(69, 1, a[:-1], row),
                final(69, 2, b+a, row+second), final(69, 2, a+b, row*2),
                final(69, 1, a, row)[:-1], final(69, 1, a, row)+b"\0",
                final(62, 1, a, row), final(0, 1, b"", row), final(69, 4097, a*4097, row*4097)):
        frame(raw, 2)
    # Retain the complete suite limit and maximum lock component length.
    names = [b"%04d" % i+b"x"*241+b".c100" for i in range(4096)]
    full = b"\0K"+(b"\n".join(names)+b"\n\0")*2+b"".join(p+b".lock\0" for p in reversed(names))+b"\0"
    assert frame(full) == b"1\n"
    scan("K",b"\0K69\0"+b"\n".join(names)+b"\n\0"+b"\0".join(reversed(names))+b"\0\0"+
         b"".join(p+b".lock\0" for p in reversed(names))+b"\0",True)
    assert frame(final(69, 4096, a*4096, row*4096)) == b"Verified 4096 project locks in\n"
    print("Project lock revalidation rejected mid-build edits and preserved one complete winner")


def freestanding_projects(folder):
    """Compare project and file graphs before and after target-specific object staging."""
    import json

    cli = folder / "bin/c100"
    root = folder / "transform $ project"
    root.mkdir()
    entry, helper = root/"main.c100", root/"helper.c100"
    helper.write_text("module helper; pub i32 answer(){return 42;}")
    project = ("--project", root)
    profile = (*project, "--entry", "--freestanding")
    out = folder/"freestanding.o"
    proxy = folder/"edit after lowering"
    proxy.write_text('#!/bin/sh\nset -eu\n"$REAL_LLC" "$@"\nprintf "\\n" >> "$EDIT"\n')
    proxy.chmod(0o700)

    def run(*args, status=0, **tools):
        env = dict(os.environ, C100_LD="/missing", C100_CC="/missing", C100_CLANG="/missing")
        if args[0] in ("check", "llvm", "emit-llvm") or "--verify" in args:
            env["PATH"] = ""
        result = subprocess.run([cli, *args], cwd=folder, env={**env, **tools},
                                capture_output=True, timeout=30)
        assert result.returncode == status, (args, result)
        assert status or not result.stderr, result
        assert not list(folder.rglob(".c100.*"))
        if "--json" in args:
            return json.loads(result.stdout)
        if not status and args[0] in ("llvm", "emit-llvm"):
            assert result.stdout
            return result.stdout
        assert not result.stdout, (args, result)
        return result.stderr

    absent = folder/"absent"
    assert run("check", *profile, "--json", "--locked", absent, status=2) == {
        "schema": 1, "revision": "r"+"0"*16, "ok": False, "diagnostics": []}
    targets = ("x86_64-pc-linux-gnu", "aarch64-linux-gnu")
    for i, target in enumerate(targets):
        name = ("transform_main(slice<u8> s,slice_mut<u8> d)", "bytes_main(slice<u8> s)")[i]
        entry.write_text("module demo; import helper; i32 "+name+"{return helper.answer();}")
        pins, ref = folder/(target+" pins"), folder/(target+".pin")
        pin = pins/"main.c100.lock"
        flags = ("--target", target)
        lock = ("lock", *profile, *flags)
        run(*lock, "-o", pins)
        run(*lock, "--verify", pins)
        run("lock", entry, "--freestanding", *flags, "-o", ref)
        assert pin.read_bytes() == ref.read_bytes()
        check = ("check", *profile, *flags, "--locked", pins)
        run(*check)
        report = run(*check, "--json")
        assert report["ok"] and report == run("check", entry, "--freestanding", *flags, "--locked", ref, "--json")
        module = run("emit-llvm", *project, "--locked", pins, "--freestanding", *flags)
        assert module.startswith((b"; c100_transform\n", b"; c100_run\n")[i])
        assert b'target triple = "' + (b"x86_64", b"aarch64")[i] + b'-unknown-linux-gnu"' in module
        alias = ("--transform", "--transform-aarch64")[i]
        assert module == run("llvm", *project, alias)
        assert module == run("llvm", entry, *flags, "--freestanding")
        other = ("--target", targets[1-i])
        for args in ((*project, "--locked", pins), (entry, "--root", root, "--locked", ref)):
            assert module == run("llvm", *args, alias)
            assert module == run("emit-llvm", *args, *flags, "--freestanding")
            assert b"E0304" in run("llvm", *args, *other, "--freestanding", status=1)
            for invalid in ((alias, *flags), (*flags, alias), (alias, "--freestanding"), (alias, "--c-api"),
                            (alias, "--print-result"), ("--freestanding", "--async", "read"),
                            ("--freestanding", *flags, *flags), flags, (alias, "--input-hex", "")):
                run("emit-llvm", *args, *invalid, status=2)
        assert b"E0304" in run("lock", *profile, *other, "--verify", pins, status=1)
        wrong = run("check", *profile, *other, "--json", "--locked", pins, status=1)
        assert wrong["diagnostics"][0]["code"] == "E0304"
        missing = folder / "missing lock"
        missing.symlink_to(pins)
        run("check", *profile, *flags, "--locked", missing, status=2)
        missing.unlink()
        build = ("build", *project, "--freestanding", "-o", out)
        reference = folder/"file.o"
        for level in ("0", "2"):
            # Exercise a private pin, a supplied pin and the default x86 target.
            run(*build, *(flags if i or level=="2" else ()), "--opt", level,
                *(("--locked", pins) if level=="2" else ()))
            run("build", entry, "--freestanding", *flags, "--locked", ref, "--opt", level, "-o", reference)
            assert reference.read_bytes() == out.read_bytes()
        saved = out.read_bytes()
        assert saved[:4] == b"\x7fELF" and saved[18:20] == (b">\0", b"\xb7\0")[i]
        assert (b"c100_transform\0", b"c100_run\0")[i] in saved
        assert b"E0304" in run(*build, *other, "--locked", pins, status=1)
        for invalid in (entry, pin, pins/"nested.o"):
            run("build", *project, "--freestanding", *flags, "--locked", pins, "-o", invalid, status=2)
        for arg in (entry, pin, helper):
            before = arg.read_bytes()
            error = run(*build, *flags, "--locked", pins, status=1 if arg==helper else 2,
                        REAL_LLC=os.environ.get("C100_LLC", "llc"), C100_LLC=proxy, EDIT=arg)
            assert arg.read_bytes() == before+b"\n" and out.read_bytes() == saved
            if arg==helper:
                assert b"E0304" in error and b"E0304" in run(*lock, "--verify", pins, status=1)
                assert b"E0304" in run("llvm", *project, alias, "--locked", pins, status=1)
                assert run(*check, "--json", status=1)["diagnostics"][0]["code"] == "E0304"
            arg.write_bytes(before)
        run(*lock, "--verify", pins)
    for invalid in (("--async", "read"), ("--c-api",), ("--linux-loopback",), ("--cache", root),
                    ("--print-result",), ("--require-cert", "read", entry), ("--c-object", entry),
                    ("--freestanding",), ("--target","unknown"), flags*2):
        run(*build, *invalid, status=2)
    run("check", *project, "--freestanding", status=2)
    run("check", *project, "--entry", *flags, status=2)
    run("lock", *project, "--freestanding", "-o", absent, status=2)
    run("run", *project, "--freestanding", status=2)
    entry.write_text("module demo; i32 main(){return 42;} i32 bytes_main(slice<u8> s){return 0;}")
    run(*lock, "-o", absent, status=1)
    assert out.read_bytes() == saved and not absent.exists()
    print("Freestanding project checks, pins and object rollback passed for x86-64 and AArch64")


def project_eval(folder):
    """Check project calls against file input without external tools."""
    cli, planner = folder/"bin/c100", folder/"bin/c100-plan"
    root = folder/"eval $ project"
    root.mkdir()
    entry, helper = root/"main.c100", root/"helper.c100"
    pins = root/"entry pins"
    pin = pins/"main.c100.lock"
    helper.write_text("module helper; pub i32 divide(i32 n){return 42/n;}")
    body = """module app;
import helper;
i32 call(i32 x){return helper.divide(x);}
async i32 reader(){
    match(await read_byte()){
        Some(n)=>{return cast<i32>(n);}
        None=>{return -1;}
    }
}
"""
    entry.write_text(body)
    project = ("--project", root)
    subprocess.run([cli, "lock", *project, "--entry", "--async", "reader", "-o", pins],
                   check=True, capture_output=True, timeout=30)

    def run(*args, status=0):
        result = subprocess.run([cli, "eval", *args], env={"PATH": ""}, capture_output=True, timeout=15)
        assert result.returncode == status, (args, result)
        if status:
            assert not result.stdout
        else:
            assert not result.stderr
        return result.stderr if status else result.stdout

    def compare(name, *args, status=0):
        reference = run(entry, "--root", root, "--locked", pin, name, *args, status=status)
        for prefix in ((*project, name), (*project, "--locked", pins, name), (*project, name, "--locked", pins)):
            assert run(*prefix, *args, status=status) == reference
        return reference

    assert compare("call", "-2", "--fuel", "1000") == b"-21\n"
    assert compare("call", "0", status=101).startswith(b"T0002 ")
    assert compare("call", "1", "--fuel", "1", status=101).startswith(b"T0010 ")
    assert compare("reader", "--input-hex", "2a") == b"42\n"
    assert compare("reader", "--input-hex", "") == compare("reader") == b"-1\n"
    assert b'"input":""' in compare("reader", "--trace", "--input-hex", "")
    for bad in ((), ("--root", root, "call", "2"), ("helper.divide", "2"), ("missing",),
                ("--locked", pin, "call", "2"), ("call", "2", "--locked", pins),
                ("call", "--locked", pins, "--locked", pins), ("call", *project, "2"),
                ("reader", "--input-hex"), ("reader", "--input-hex", "", "--input-hex", ""),
                ("call", "2", "--fuel", "1", "3"), ("--locked", pins)):
        run(*project, *bad, status=2)
    redirected = root/"redirect"
    redirected.symlink_to(pins)
    run(*project, "call", "--locked", redirected, "1", status=2)
    old = helper.read_bytes()
    helper.write_bytes(old.replace(b"42/n", b"84/n"))
    for suffix in (("--locked", pins, "call"), ("call", "--locked", pins)):
        assert b"E0304" in run(*project, *suffix, "2", status=1)
    assert run(*project, "call", "2") == b"42\n"
    helper.write_bytes(old)
    assert compare("call", "2") == b"21\n"

    # Keep the 64-argument and 32768-byte boundaries independent of paths.
    params = ",".join("i32 a%d" % n for n in range(64))
    entry.write_text(body+"i32 last("+params+"){return a63;}")
    assert compare("last", *map(str, range(64))) == b"63\n"
    run(*project, "last", *map(str, range(65)), status=2)
    for prefix in (("--locked", "pins", "call"), ("call", "--locked", "pins")):
        for size, status in ((32762, 0), (32763, 2)):
            words = ("eval", "--project", "root", *prefix, "1"*size)
            assert bool(invoke(planner, ("\0".join(words)+"\0\0").encode(), status)) == (status == 0)
    print("Project evaluation passed locked calls, script traces, VM limits, stale pins and traps")


def project_test_edits(folder):
    """The single-backend runner must withhold counts for mixed inputs."""
    import shutil

    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        work = Path(tmp)
        cli = work/"bin/c100"
        cli.parent.mkdir()
        for name in ("c100","c100-plan"):
            shutil.copy2(folder/"bin"/name, cli.parent/name)
        app = work/"application"
        tests = app/"tests"
        tests.mkdir(parents=True)
        a,b = tests/"a.c100",tests/"second $.c100"
        helper = app/"helper.c100"
        helper.write_text("module helper; pub i32 get(){return 0;}")
        a.write_text("module a; import helper; i32 main(){return helper.get();}")
        b.write_text("module b; i32 main(){return 0;}")
        pins = work/"locks"
        pin = pins/"a.c100.lock"
        mark = work/"ran"
        mirror = work/"original"
        engine = cli.with_name("c100-ir")
        graph = ("--project",app)
        locked = ("--locked",pins)
        subprocess.run([folder/"bin/c100","lock",*graph,"-o",pins],check=True,
                       stdout=subprocess.PIPE,timeout=20)
        # Interpose on the real worker, including when the VM has no
        # PATH or writable scratch. Edit inputs after the first test.
        engine.write_text(r"""#!/bin/sh
set -eu
if [ "$1" = --check-json ]; then
    case $FAULT in
        silent) exit 0 ;;
        truncated) printf '%s' "$2"; exit 0 ;;
        second) if [ "$3" = "$LAST" ]; then exit 0; fi ;;
        mismatch) if [ "$3" = "$LAST" ]; then "$REAL" "$@"; exit 1; fi ;;
        forged) if [ "$3" = "$LAST" ]; then "$REAL" "$@"; printf '\000/0\000\000'; exit 0; fi ;;
        late) if [ -e "$MARK" ]; then exit 0; fi ;;
    esac
fi
"$REAL" "$@"
if [ "$1" = --test-case ] && [ ! -e "$MARK" ]; then
    : > "$MARK"
    case $FAULT in
        edit) printf ' ' >> "$EDIT" ;;
        replace) "$MOVE" "$EDIT" "$OLD"; "$COPY" -a "$OLD" "$EDIT" ;;
        insert) : > "$EDIT" ;;
    esac
fi
""")
        engine.chmod(0o700)
        env = dict(os.environ, REAL=str(folder/"bin/c100-ir"), TMPDIR=str(work),
                   MARK=str(mark), OLD=str(mirror), MOVE=shutil.which("mv"), COPY=shutil.which("cp"))

        def run(*args, status=2, **changes):
            settings = {**env, "FAULT":"none", **changes}
            if "--opt" not in args:
                settings.update(PATH="",TMPDIR="/unavailable")
            mark.unlink(missing_ok=True)
            result = subprocess.run([cli,"test",*graph,*args],cwd=work,env=settings,
                                    capture_output=True,timeout=30)
            assert result.returncode==status and not list(work.glob(".c100.*")),result
            if status==2:
                assert not result.stdout and result.stderr,result
            return result

        passed = b"2 passed, 0 failed, 0 errors\n"
        for fault in ("silent","truncated","second","mismatch","forged","late"):
            bad = run(*locked,FAULT=fault,LAST=b)
            assert mark.exists()==(fault=="late") and (b"TEST " in bad.stderr)==mark.exists(),bad
        # A planner that writes all the right bytes but exits with
        # ordinary success has not explicitly authorized execution.
        planner = cli.with_name("c100-plan")
        checked = planner.rename(work/"checked")
        try:
            planner.write_text('#!/bin/sh\ncode=0\n"$CHECKED" "$@" || code=$?\n'
                               'if [ "$code" = 100 ]; then exit 0; fi\nexit "$code"\n')
            planner.chmod(0o700)
            bad = run(*locked,CHECKED=checked)
            assert not mark.exists() and b"TEST " not in bad.stderr,bad
        finally:
            checked.replace(planner)
        assert run(*locked,status=0).stdout==passed
        for fault,path,flags in (("edit",a,()),("edit",b,locked),("edit",helper,()),
                                 ("replace",a,locked),("replace",pin,locked),
                                 ("replace",tests,locked),("replace",pins,locked),
                                 ("insert",tests/".added.c100",())):
            old = path.read_bytes() if path.is_file() else None
            run(*flags, FAULT=fault, EDIT=path)
            assert mark.exists()
            if fault=="insert":
                path.unlink()
            elif fault=="edit":
                assert path.read_bytes()==old+b" "
                path.write_bytes(old)
            else:
                if path.is_dir():
                    shutil.rmtree(path)
                mirror.replace(path)
        assert run(*locked,status=0).stdout==passed
        # With an already stale lock, keep the affected root's source
        # failure and the other root's result. Never lower rejected IR.
        linker = work/"link"
        linker.write_text('#!/bin/sh\nprintf "L" >> "$LINKS"\nexec "$LD_REAL" "$@"\n')
        linker.chmod(0o700)
        links = work/"links"
        original = helper.read_bytes()
        helper.write_bytes(original+b" ")
        stale = run(*locked,"--opt","0",C100_LD=linker,LINKS=links,
                    LD_REAL=os.environ.get("C100_LD","ld"),status=1)
        assert links.read_bytes()==b"L" and stale.stderr.count(b"E0304")==1,stale
        assert stale.stdout==b"1 passed, 1 failed, 0 errors\n",stale
        helper.write_bytes(original)
        linker.write_text('#!/bin/sh\nset -eu\n"$LD_REAL" "$@"\nprintf " " >> "$EDIT"\n')
        for flags in ((),locked):
            run(*flags,"--opt","0",C100_LD=linker,EDIT=helper,LD_REAL=os.environ.get("C100_LD","ld"))
            assert helper.read_bytes()==original+b"  "
            helper.write_bytes(original)
        assert run(*locked,"--opt","2",status=0).stdout==passed
    print("Project tests rejected changed sources, imports, pins, inventories and broken probes")


def project_backend_matrix(folder):
    """Pin one source set across VM, native debug and native optimized runs."""
    import shutil
    cli = folder/"bin/c100"
    root, pins = folder/"matrix $(false)", folder/"reviewed pins"
    base = root/"tests"
    base.mkdir(parents=True)
    helper, entry = root/"helper.c100", base/"call me.c100"
    helper.write_text("module helper; pub i32 value(){return 0;}")
    valid = "module test; import helper; i32 main(){return helper.value();}"
    entry.write_text(valid)
    graph = ("--project", root)
    modes = ("test", *graph, "--all-backends")
    pin = pins/(entry.name+".lock")
    locked = (*modes, "--locked", pins)

    def run(*args, status=0, **changes):
        env = dict(os.environ, C100_CLANG="/missing", C100_CC="/missing", TMPDIR=str(folder))
        p = subprocess.run([cli,*args], cwd=folder, env={**env, **changes}, timeout=45, capture_output=True)
        assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr[:500])
        assert not list(folder.glob(".c100.*"))
        return p

    run("lock", *graph, "-o", pins)
    expected = b"3 passed, 0 failed, 0 errors\n"
    for args in (modes, locked):
        passed = run(*args)
        assert passed.stdout == expected
        assert passed.stderr.splitlines() == [
            f"{tag} [{mode}] {entry}".encode() for mode in ("VM", "O0", "O2") for tag in ("TEST", "PASS")]
    for args in ((*modes, "--opt", "2"), ("test", *graph, "--opt", "0", "--all-backends"),
                 (*modes, "--all-backends"), ("test", "--all-backends", entry),
                 (*modes, "--stage", "all"), ("check", *graph, "--all-backends")):
        bad = run(*args, status=2)
        assert not bad.stdout and b"TEST " not in bad.stderr

    # Check the private schedule and receipts without trusting the launcher.
    # Preserve the total number of zero statuses in the malformed examples.
    def frame(data, status=2):
        result = subprocess.run([cli.with_name("c100-plan"), "--interpret"],
                                input=data, capture_output=True, env={"PATH": ""}, timeout=10)
        assert (result.returncode, result.stderr) == (status, b""), (data, result)
        if status >= 2:
            assert not result.stdout, (data, result)
        return result.stdout

    schedule = b"\0n65 0 7 8 10 14 0 7 9 10 14\0"
    assert frame(schedule, 0) == b"VM O0 O2"
    for cut in range(len(schedule)):
        frame(schedule[:cut])
    for malformed in (schedule + b"\0", schedule.replace(b"9", b"8"),
                      schedule.replace(b" 0 ", b" 00 "), schedule.replace(b" 0 ", b"  ")):
        frame(malformed)
    vm, debug, opt = b"VM:65 0 0 ", b"O0:7 8 10 14 0 0 ", b"O2:7 9 10 14 0 0 "
    start = b"\0N2\0"
    receipt = start + vm + debug + opt + b"\0"
    assert frame(receipt, 0) == b"6 passed, 0 failed, 0 errors\n"
    assert frame(receipt.replace(b"65 0 ", b"65 101 "), 1) == b"5 passed, 1 failed, 0 errors\n"
    for rows in (b"0 " * 6, vm * 3, vm + opt + debug, vm + debug + debug,
                 vm[:-2] + debug + b"0 " + opt, vm + debug + opt.replace(b" 9 ", b" 8 "),
                 vm + debug + opt.replace(b"O2:", b"O0:"), vm + debug + opt + b"0 "):
        frame(start + rows + b"\0")
    for cut in range(len(receipt)):
        frame(receipt[:cut])
    frame(receipt + b"\0")

    # Installed schedule, inventory and summary requests carry exact
    # named stat rows. Only their checked numeric stamps enter the shell.
    names = [b"/tools\nroot/"+leaf+b"\0" for leaf in (b"c100",b"c100-ir",b"c100-plan")]
    stats = [f"42 {n} 81c0 1 9 1.000000000 2.111111111\n".encode() for n in (7,8,9)]
    facts = b"".join(names)+b"".join(a+b for a,b in zip(names,stats))+b"+"
    before = b"".join(stats)+b"+"
    initial = b"\0m"+schedule[2:]
    assert frame(initial+facts,0)==b"VM O0 O2|"+before
    summary = b"\0M"+before+b"\0"
    assert frame(summary+facts+receipt[2:],0)==b"6 passed, 0 failed, 0 errors\n"
    inventory = b"\0K277\0a.c100\n\0a.c100\0\0a.c100.lock\0\0"+before+b"\0"
    def review(raw, status):
        result = subprocess.run([cli.with_name("c100-plan"), "--scan-graph", "K"],
                                input=inventory+raw,capture_output=True,env={"PATH":""},timeout=10)
        expected = b"1\n" if status==0 else b""
        assert (result.returncode,result.stdout,result.stderr)==(status,expected,b""),result
    review(facts,0)
    for bad in (b"",facts[:-1],facts+b"x",facts.replace(b"81c0",b"a1ff"),
                facts.replace(b"1 9 ",b"1 0 "),facts.replace(b"111111111",b"11111111"),
                facts.replace(b"c100-ir",b"c100-plan"),facts.replace(names[0],names[1],1),
                facts.replace(b"42 8",b"42 \x008"),facts.replace(names[1]+stats[1],b"")):
        frame(initial+bad)
    for stale in (facts[:-1],facts.replace(b"42 7",b"42 8"),facts.replace(b"81c0",b"81ed"),
                  facts.replace(b"1 9 ",b"2 9 "),facts.replace(b"111111111",b"111111112")):
        frame(summary+stale+receipt[2:],3)
        review(stale,3)

    # An empty successful stat used to authorize all passes. Refuse
    # before any execution, even on failure after printing all records.
    tools = folder/"matrix probes"
    tools.mkdir()
    stat = tools/"stat"
    stat.write_text(r"""#!/bin/sh
set -eu
case $MODE in
    empty) exit 0 ;;
    failed) "$STAT" "$@"; exit 1 ;;
    nul) "$STAT" "$@"; printf '\000'; exit 0 ;;
    swapped) exec "$STAT" "$1" "$2" -- "$5" "$4" "$6" ;;
    second)
        if [ -e marker ]; then exit 0; fi
        : > marker ;;
esac
exec "$STAT" "$@"
""")
    stat.chmod(0o700)
    inject = dict(PATH=str(tools)+os.pathsep+os.environ["PATH"],STAT=shutil.which("stat"))
    for mode in ("empty","failed","nul","swapped","second"):
        bad = run(*locked,status=2,MODE=mode,**inject)
        assert not bad.stdout and b"TEST " not in bad.stderr and b"tool" in bad.stderr, bad
    stat.unlink()

    # Incomplete action streams must not run the VM three times.
    planner = cli.with_name("c100-plan")
    real = planner.with_suffix(".real")
    planner.rename(real)
    try:
        planner.write_text('#!/bin/sh\nif [ "$#" = 0 ]; then cat >/dev/null; echo "$PLAN"; exit 0; fi\n'
                           'exec "$REAL" "$@"\n')
        planner.chmod(0o700)
        for tail in ("", " 65", " 65 0 65 0 65", " 65 0 7 8 10 14 0 7 8 10 14"):
            malformed = run(*modes, status=2, REAL=real, PLAN="4 3 0 0 62 277"+tail)
            assert not malformed.stdout and b"TEST " not in malformed.stderr
            assert b"incomplete project test plan" in malformed.stderr
    finally:
        real.replace(planner)

    # An ordinary program result of 101 is distinct from a trap.
    entry.write_text(valid.replace("helper.value()", "101"))
    failed = run(*locked, status=1)
    assert failed.stdout == b"0 passed, 3 failed, 0 errors\n"
    assert failed.stderr.count(b"Returned 101\n") == failed.stderr.count(b"FAIL (result)") == 3
    entry.write_text(valid.replace("helper.value()", "1/helper.value()"))
    trapped = run(*locked, status=1)
    assert trapped.stdout == failed.stdout and trapped.stderr.count(b"FAIL (trap)") == 3
    broken = run(*locked, status=2, C100_LLC="/missing/llc")
    assert broken.stdout == b"0 passed, 1 failed, 2 errors\n" and broken.stderr.count(b"ERROR (tool or input)") == 2
    entry.write_text(valid)

    # A mutation while linking must not change the input for O2 or allow
    # a clean summary after the final locked recheck.
    wrapper = folder/"changing linker"
    wrapper.write_text('#!/bin/sh\nset -eu\n"$REAL" "$@"\nprintf " " >> "$EDIT"\n')
    wrapper.chmod(0o700)
    added = base/"late.c100"
    for file, error in ((entry, b"test changed"), (pin, b"test lock changed"),
                        (helper, b"graph changed"), (added, b"inventory changed")):
        before = file.read_bytes() if file.exists() else None
        p = run(*locked, status=2, C100_LD=wrapper, EDIT=file, REAL=os.environ.get("C100_LD", "ld"))
        assert not p.stdout and error in p.stderr, p
        if file != helper:
            assert b"PASS [O2]" in p.stderr
        if before is None:
            file.unlink()
        else:
            assert before != file.read_bytes()
            file.write_bytes(before)
    wrapper.write_text('#!/bin/sh\nset -eu\n"$REAL" "$@"\ntouch "$EDIT"\n')
    p = run(*locked, status=2, C100_LD=wrapper, EDIT=cli.with_name("c100-ir"), REAL=os.environ.get("C100_LD", "ld"))
    assert not p.stdout and b"project test tools changed" in p.stderr
    # The last pin comparison follows the last inventory. A changed
    # compiler in that interval must invalidate the complete summary.
    cmp = tools/"cmp"
    cmp.write_text("""#!/bin/sh
set -eu
"$CMP" "$@"
if [ "$3" = "$PIN" ]; then
    echo x >> compared
    if [ "$(wc -l < compared)" = 3 ]; then touch "$EDIT"; fi
fi
""")
    cmp.chmod(0o700)
    p = run(*locked,status=2,CMP=shutil.which("cmp"),PIN=pin,EDIT=cli.with_name("c100-ir"),**inject)
    assert (folder/"compared").read_bytes()==b"x\n"*3
    assert not p.stdout and b"PASS [O2]" in p.stderr and b"project test tools changed" in p.stderr
    assert run(*locked).stdout == expected
    print("Project backend matrix passed ordered runs, results, trap separation and final graph validation")


def project_commands(folder):
    """Exercise the actual launcher, including directory discovery without PATH."""
    cli=folder/"bin/c100"
    planner=folder/"bin/c100-plan"
    app=folder/"project $ \n root"
    tests=app/"tests"
    tests.mkdir(parents=True)
    entry=app/"main.c100"
    helper=app/"helper.c100"
    helper.write_text("module helper; pub i32 delta(){return 0;}\n")
    program="module demo; import helper; i32 main(){return helper.delta();}\n"
    entry.write_text(program)
    pins=folder/"entry pins"
    suite=folder/"test pins\n"
    out=folder/"product"
    def invoke(command,*args,status=0,offline=True):
        env={"PATH":""} if offline else os.environ
        proc=subprocess.run([cli,command,"--project",app,*args],
                            env=env,capture_output=True,timeout=15)
        assert proc.returncode==status,(args,proc)
        return proc
    invoke("test",status=2)
    invoke("check","--entry")
    assert not invoke("lock","--entry","-o",pins,offline=False).stdout
    assert [p.name for p in pins.iterdir()]==["main.c100.lock"]
    assert not invoke("lock","--entry","--verify",pins).stdout
    invoke("lock","--entry","-o",pins,offline=False,status=2)
    invoke("check","--locked",pins,"--entry")
    listing = invoke("ir","--locked",pins).stdout
    assert b"helper.delta" in listing and listing == invoke("ir").stdout
    for flags in ([], ["--print-result"]):
        module = invoke("emit-llvm", "--locked", pins, *flags).stdout
        assert b"@c100_start(" in module and invoke("emit-llvm", *flags).stdout == module
        for options in ([*flags, "--root", app], ["--root", app, *flags, "--locked", pins/"main.c100.lock"]):
            result = subprocess.run([cli, "emit-llvm", entry, *options], env={"PATH": ""},
                                    capture_output=True, timeout=15, check=True)
            assert result.stdout == module and not result.stderr
    for args in (["--print-result"]*2, ["--c-api"]*2, ["--root", app], ["--locked",pins]*2):
        invoke("emit-llvm", *args, status=2)
    prior = helper.read_bytes()
    helper.write_bytes(prior + b" // stale")
    stale = invoke("emit-llvm", "--locked", pins, "--print-result", status=1)
    assert not stale.stdout and b"E0304" in stale.stderr
    assert b"E0304" in invoke("ir","--locked",pins,status=1).stderr
    helper.write_bytes(prior)
    assert invoke("interpret","--locked",pins).stdout==b"0\n"
    assert invoke("run","--print-result","--locked",pins,offline=False).stdout==b"0\n"
    invoke("build","-o",out,"--locked",pins,"--opt","2",offline=False)
    subprocess.run([out],check=True,env={"PATH":""},timeout=5)
    saved=out.read_bytes()
    # A dependency changed by the trusted linker must not publish a stale
    # executable. The same applies to the root and the supplied pin.
    linker=folder/"racing linker"
    linker.write_text('#!/bin/sh\nset -e\n"$ORIGINAL" "$@"\nprintf "\\n" >> "$REPLACE"\n')
    linker.chmod(0o700)
    for target in (helper,entry,pins/"main.c100.lock"):
        prior=target.read_bytes()
        env=dict(os.environ,ORIGINAL=os.environ.get("C100_LD","ld"),
                 C100_LD=str(linker),REPLACE=str(target))
        result=subprocess.run([cli,"build","--project",app,"--locked",pins,"-o",out],
                              capture_output=True,env=env,timeout=15)
        assert target.read_bytes()!=prior and result.returncode in (1,2),result
        assert out.read_bytes()==saved
        target.write_bytes(prior)
    entry.write_text("module demo; i32 other(){return 0;}")
    invoke("check","--entry",status=1)
    invoke("build","-o",out,"--locked",pins,status=1,offline=False)
    assert out.read_bytes()==saved
    entry.write_text("module demo; async i32 main(){return 0;}")
    invoke("check","--entry",status=1)
    entry.unlink()
    entry.symlink_to(helper)
    invoke("check","--entry",status=2)
    entry.unlink()
    # The suite does not depend on a main.c100 or read nested entries.
    (tests/"nested").mkdir()
    (tests/"nested"/"skip.c100").write_text("broken")
    (tests/"README").write_text("ignore")
    cases=["a b.c100",".dot.c100"," -\\*.c100","x$.c100","b.c100"]
    for name in cases:
        (tests/name).write_text(program)
    assert invoke("lock","-o",suite,offline=False).stdout == b"Published 5 project locks in "+os.fsencode(suite)+b"\n"
    assert invoke("lock","--verify",suite).stdout == b"Verified 5 project locks in "+os.fsencode(suite)+b"\n"
    invoke("check","--locked",suite)
    run=invoke("test","--locked",suite)
    assert run.stdout==b"5 passed, 0 failed, 0 errors\n"
    offsets=[run.stderr.index(b"TEST "+os.fsencode(tests/name)+b"\n") for name in sorted(cases)]
    assert offsets==sorted(offsets)
    invoke("test","--locked",suite,"--opt","0",offline=False)
    extra=suite/".extra"
    extra.symlink_to("missing")
    invoke("lock","--verify",suite,status=2)
    extra.unlink()
    helper.write_text("module helper; pub i32 delta(){return 256;}\n")
    invoke("lock","--verify",suite,status=1)
    invoke("check","--locked",suite,status=1)
    entry.write_text(program)
    invoke("check","--entry","--locked",pins,status=1)
    (tests/cases[0]).write_text("module t; i32 main(){return 42/0;}")
    (tests/cases[1]).write_text("module t; i32 main(){return 0;}")
    run=invoke("test",status=1)
    assert b"Returned 256" in run.stderr and b"T0002" in run.stderr
    assert run.stdout==b"1 passed, 4 failed, 0 errors\n"
    for name in (".c100","bad\nname.c100","bad\t.c100","é.c100","alias.c100"):
        bad=tests/name
        if name=="alias.c100":
            bad.symlink_to(entry)
        else:
            bad.write_text(program)
        assert b"TEST " not in invoke("test",status=2).stderr
        bad.unlink()
    for cmd,args in [("test",["--entry"]),("check",["--entry","--entry"]),
                     ("lock",["-o",out,"--verify",pins]),("run",["--root",app]),
                     ("build",["--entry","-o",out]),("interpret",["--print-result"])]:
        invoke(cmd,*args,status=2)
    for raw in (b"\0",b"a.c100\0",b"../a.c100\0\0",b"a.c100\0a.c100\0\0",
                b"z.c100\0"+b"a\0"*16384+b"\0",
                b"".join(f"{i}.c100\0".encode() for i in range(4097))+b"\0"):
        proc=subprocess.run([planner,"--interpret"],input=raw,capture_output=True,timeout=5)
        assert proc.returncode==2
    print("Project entries, ordered test discovery, lock sets and offline interpretation passed")



def identity_commands(folder):
    """Compiler identity belongs to the binary, even with stdin held open."""
    cli = folder / "bin/c100"
    env = {"PATH": "", "C100_LLC": "/missing", "C100_LD": "/missing"}
    reference = subprocess.check_output([BUILD / "c100", "--version"], env=env, timeout=10)
    assert b"(stage 0, " in reference
    expected = reference.replace(b"(stage 0, ", b"(self-hosted, ")
    for exe in (cli, folder / "bin/c100-ir"):
        with subprocess.Popen([exe, "--version"], cwd="/", env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                assert proc.wait(timeout=5) == 0
                assert proc.communicate() == (expected, b"")
            finally:
                if proc.poll() is None:
                    proc.kill()
    helptext = subprocess.run([cli, "--help"], env=env, capture_output=True, check=True, timeout=5)
    assert not helptext.stderr
    assert all(flag in helptext.stdout for flag in
               (b"--version", b"self-rebuild", b"status", b"--bindings", b"build", b"run"))
    for args in ([], ["--help", "--version"], ["--version", "src"], ["--Version"]):
        bad = subprocess.run([cli, *args], env=env, capture_output=True, timeout=5)
        assert bad.returncode == 2 and not bad.stdout and bad.stderr == helptext.stdout


def binding_lambda_layouts(source, run, reference):
    """Compare complete lambda environments independently of call traversal order."""
    import json

    def layouts(program):
        source.write_text(program)
        actual = json.loads(run("index", source, "--bindings").stdout)
        hosted = json.loads(run("index", source, exe=reference).stdout)
        fields = ("caller", "callerTypeArguments", "callee", "start", "end", "representation",
                  "result", "size", "alignment", "captures")

        def ordered(table):
            rows = [{key: row[key] for key in fields} for row in table["calls"] if row["target"] is None]
            return sorted(rows, key=lambda r: (r["start"], r["end"], r["callerTypeArguments"]))

        expected = ordered(hosted)
        rows = ordered(actual)
        assert rows == expected, (rows, expected)
        return rows

    rows = layouts("""module layouts;
        enum Pick { Red, Green };
        struct Box { u8 left; u8 right; };
        type Item=i32;
        i32 test(bool enabled,u8 step,i16 bias,u32 value,u64 extra,f32 low,f64 number,Pick color,Box box) {
            auto mixed=fn[enabled,step,bias,value,extra,low,number,color,box](i32 x)->Item{return x;};
            auto narrow=fn[bias,step]()->u8{return step;};
            auto both=fn[&box,&enabled](u8 n)->bool{return enabled;};
            auto alias=mixed;
            auto val=narrow();
            if (both(val)){return mixed(7);}
            return alias(9);
        }
        i32 values(slice<u8> bytes, u8[3] row, Option<Box> item) {
            auto record=fn[bytes,row,item]()->Option /* text */ <Box> { return item; };
            auto v=record();
            return fn()->i32{return 5;}();
        }
    """)
    named = {r["callee"]: r for r in rows}
    mixed = named["mixed"]
    assert mixed["result"] == "Item" and mixed["size"] == 56 and mixed["alignment"] == 8
    assert [c["offset"] for c in mixed["captures"]] == [0, 1, 2, 4, 8, 16, 24, 32, 40]
    assert mixed["captures"] == named["alias"]["captures"]
    assert mixed["captures"][-1]["size"] == 16
    assert [(c["mode"], c["size"]) for c in named["both"]["captures"]] == [("shared", 8)] * 2
    # Two bytes followed by one require a byte of tail padding.
    assert (named["narrow"]["alignment"], named["narrow"]["size"]) == (2, 4)
    assert named["record"]["result"] == "Option /* text */ <Box>"
    assert [c["size"] for c in named["record"]["captures"]] == [16, 24, 24]
    thin, = [r for r in rows if r["representation"] == "thin"]
    assert thin["size"] == thin["alignment"] == 8 and thin["captures"] == []

    # The source result spelling is shared across two concrete instances,
    # but each capture uses the width of the instantiated type.
    rows = layouts("""module generic;
        T pick<T>(T x){return fn[x]()->T{return x;}();}
        i32 main(){auto a=pick::<u8>(7);return pick::<i32>(42);}
    """)
    assert len(rows) == 2 and all(r["result"] == "T" for r in rows)
    assert {tuple(r["callerTypeArguments"]): r["size"] for r in rows} == {("u8",): 1, ("i32",): 4}

    full = "module cap;u8 full(u8[256] a){return fn[a]()->u8{return a[255];}();}"
    row, = layouts(full)
    assert row["size"] == row["captures"][0]["size"] == 2048
    # Never publish a prefix for an environment past the standalone
    # capture budget or a mutation conflicting with a shared loan.
    for program, code in [
        (full.replace("] a)", "] a,u8 n)").replace("fn[a]", "fn[a,n]"), b"E0200"),
        ("module cap;i32 value(){i32 a=1;auto f=fn[&a]()->i32{return a;};a=4;return f();}", b"E0500"),
    ]:
        source.write_text(program)
        failed = run("index", source, "--bindings", status=1)
        assert not failed.stdout and code in failed.stderr


def discovery_services(folder, reports):
    """Check installed catalogue snapshots against independent hosted CLI reports."""
    import io
    import json

    cli = folder / "bin/c100"
    host = "x86_64-pc-linux-gnu"
    arm = "aarch64-linux-gnu"
    bad = 'a"b\n'
    cases = [
        (("search", "STD"), {"query": "STD"}),
        (("describe", "std.math.midpoint"), {"id": "std.math.midpoint"}),
        (("examples", "std.stream"), {"id": "std.stream"}),
        (("capabilities",), {"target": host}),
        (("capabilities", "--target", arm), {"target": arm}),
        (("examples", "std.text", "--target", arm), {"id": "std.text", "target": arm}),
        (("search", "std", "--target=" + arm), {"query": "std", "target": arm}),
        (("describe", "std.real.sqrt", "--target", arm), {"id": "std.real.sqrt", "target": arm}),
        (("capabilities", "--target="+bad), {"target": bad}),
        (("describe", "std.real.sqrt"), {"id": "std.real.sqrt"}),
    ]

    def service(name, data):
        result = subprocess.run([cli, name], input=data, env={"PATH": ""}, cwd=folder,
                                capture_output=True, timeout=60)
        assert not result.returncode and not result.stderr, (name, result.stderr[:256])
        return result.stdout

    def frame(method, seq=None, **params):
        obj = dict(jsonrpc="2.0", method=method, params=params)
        if seq is not None:
            obj["id"] = seq
        body = json.dumps(obj).encode()
        return b"Content-Length: %d\r\n\r\n" % len(body) + body

    frames = [frame("initialize", 0)]
    for seq, (args, params) in enumerate(cases, 1):
        frames.append(frame("c100/"+args[0], seq, **params))
    frames.extend([frame("shutdown", 100), frame("exit")])
    incoming = io.BytesIO(service("lsp", b"".join(frames)))
    replies = []
    while header := incoming.readline():
        size = int(header.split(b":")[1])
        assert incoming.readline() == b"\r\n"
        replies.append(json.loads(incoming.read(size)))
    assert [item["id"] for item in replies] == [*range(len(cases)+1), 100]
    for (args, _), item in zip(cases, replies[1:-1]):
        assert item["result"] == reports[args], args

    # MCP must use the same projections and unavailable revisions as LSP.
    messages = []
    for seq, (args, params) in enumerate(cases):
        payload = dict(name="c100_"+args[0], arguments=dict(scope="library", **params))
        messages.append(json.dumps(dict(jsonrpc="2.0", id=seq, method="tools/call", params=payload)).encode())
    replies = [json.loads(line)["result"] for line in service("mcp", b"\n".join(messages)+b"\n").splitlines()]
    assert len(replies) == len(messages)
    for (args, _), result in zip(cases, replies):
        assert result["structuredContent"] == reports[args] == json.loads(result["content"][0]["text"]), args
        assert result["isError"] is (not reports[args]["ok"]), args


def project_bindings(folder):
    """Entry-only project queries resolve definitions in both import roots."""
    import json
    cli = folder / "bin/c100"
    planner = folder / "bin/c100-plan"

    def run(*args, status=0, exe=cli):
        result = subprocess.run([exe, *args], env={"PATH": ""}, cwd="/",
                                capture_output=True, timeout=10)
        assert result.returncode == status, (args, result)
        if status:
            assert not result.stdout and result.stderr, result
        else:
            assert result.stdout and not result.stderr, result
        return result

    # Invalid requests never fall back to a file query or a catalogue.
    for command in ("index", "status"):
        for rest in ("", "-", "--bindings", "dir --bindings --bindings", "dir --root other",
                     "dir --locked", "dir --locked --bindings", "dir --locked a --locked b",
                     "dir --entry", "dir --json", "dir --export main", "dir --async",
                     "dir --async 1name", "dir --async a.b", "dir --async --bindings",
                     "dir --async run --async run", "dir --async run --input-hex 01",
                     "dir --async run --stdin", "dir --async run --input-tcp 4"):
            data = "\0".join([command, "--project", *rest.split()]) + "\0\0"
            assert invoke(planner, data.encode(), 2) == b""

    def diagnostic(data):
        return subprocess.run(
            [planner, "--interpret"], input=b"\0I"+data+b"\0", capture_output=True,
            env={"PATH": ""}, timeout=10)

    for reason in (b"", b"E5000 at [0,0)", b"E5301 at [3,1)", b"T0001 at [0,1)",
                   b"E5301 at [0,1", b"E5301 at [0,1)\0extra",
                   b"E0301 at [0,0)\nR2", b"E0301 at [0,0)\nR1\nR1",
                   b"E5301 at [0,1)\nR1", b"E0400 at [0,1)\nT0001 at [0,1)",
                   b"E0301 at [0,0)\nN0 0", b"E0400 at [0,1)\nTbool i32\x1b",
                   b"E0301 at [0,1)\nD0 1", b"E0302 at [0,1)\nD0 0", b"E0302 at [0,1)\nD1",
                   b"E0302 at [0,1)\nD1 1", b"E0302 at [0,5000)\nD0 4097",
                   b"E0400 at [0,1)\nR27", b"E0400 at [0,1)\nR32",
                   b"E0400 at [0,1)\nR97", b"E0400 at [0,1)\nR067",
                   b"E0401 at [0,1)\nR2", b"E0401 at [0,1)\nR01",
                   b"E0400 at [0,1)\nTi32 cold task!",
                   b"E0400 at [0,1)\nTi32 join hand",
                   b"E0400 at [0,1)\nTjoin handle i32",
                   b"E0400 at [0,1)\nTcold task i32",
                   b"E0400 at [0,1)\nTi32 join  handle",
                   b"E0400 at [0,1)\nTOption i32",
                   b"E0400 at [0,1)\nTResult task",
                   b"E0400 at [0,1)\nTarray cold task!",
                   b"E0400 at [0,1)\nTOptionX join handle",
                   b"E0400 at [0,1)\nTi32 Option",
                   b"E0400 at [0,1)\nT!cold task! i32",
                   b"E0400 at [0,1)\nT!i32 bool",
                   b"E0400 at [0,1)\nT!join handle task",
                   b"E0400 at [0,1)\nT!cold task %01",
                   b"E0400 at [0,1)\nT%0 i32",
                   b"E0400 at [0,1)\nT%00 cold task",
                   b"E0400 at [0,1)\nT%0 join handle!",
                   b"E0400 at [0,1)\nTi32 %0",
                   b"E0400 at [0,1)\nTvoid %00", b"E0400 at [0,1)\nTvoid %1!",
                   b"E0400 at [0,1)\nT"+b"a"*127):
        result = diagnostic(reason)
        assert result.returncode == 2 and not result.stdout, result
    for code, note in (("0301", "R1"), ("0301", "N0 7"), ("0302", "N1 4"), ("0302", "D3 4"),
                       ("0400", "Ti32 join handle"), ("0400", "Tbool cold task"), ("0400", "Tvoid cold task"),
                       ("0400", "TOption join handle"), ("0400", "TResult cold task"), ("0400", "Tarray cold task"),
                       ("0400", "T!cold task i32"), ("0400", "T!join handle cold task"),
                       ("0400", "T%100 join handle"), ("0400", "T!cold task %100"), ("0400", "Tvoid %100"),
                       ("0400", "Tbool i32"), ("0400", "R2"), ("0400", "R67"), ("0400", "R68"),
                       ("0400", "R69"), ("0400", "R70"), ("0400", "R71"), ("0400", "R72"),
                       ("0400", "R73"), ("0400", "R74"), ("0400", "R75"), ("0400", "R76"),
                       ("0400", "R77"), ("0400", "R78"), ("0400", "R79"), ("0400", "R80"),
                       ("0400", "R81"), ("0400", "R82"), ("0400", "R83"), ("0400", "R84"),
                       ("0401", "R1"), ("0701", "R1")):
        line = f"E{code} at [0,9)".encode()
        result = diagnostic(line + b"\n" + note.encode())
        assert result.returncode == 0 and result.stdout == line + b"\n", result
    note = b"Exceeded cells per array (limit 2048, requested 4097)"
    assert diagnostic(b"E0200 at [1,2)\n"+note).stdout == note + b"\nE0200 at [1,2)\n"
    converted = diagnostic(b"capacity note\nE5200 at [1,2)")
    assert converted.returncode == 0 and converted.stdout == b"capacity note\nE0200 at [1,2) (imported module)\n"

    # Check the private raw channel independently of the source parser.
    # Every closed rule set must agree with editor.ruleNote.
    def raw(data, status=2, output=b""):
        result = subprocess.run([planner,"--interpret"],input=b"\0i"+data,
                                capture_output=True,env={"PATH":""},timeout=10)
        assert (result.returncode,result.stdout,result.stderr)==(status,output,b""),(data,result)
    ok = b"\0000\0"
    rejected = b"\0001\0"
    raw(ok,0)
    for code,limit in ((100,22),(301,1),(400,96),(401,1),(500,33),(600,7),(700,4),(701,4)):
        line = b"E%04d at [0,0)\n"%code
        for rule in range(1,limit+1):
            frame = line+b"R%d\n"%rule+rejected
            if code==400 and rule in (27,32):
                raw(frame)
            else:
                raw(frame,1,line)
        for bad in (b"0",b"01",b"-1",b"%d"%(limit+1)):
            raw(line+b"R"+bad+b"\n"+rejected)
    line = b"E0100 at [0,1)\n"
    raw(line+rejected,1,line)
    raw(note+b"\nE5200 at [1,2)\n"+rejected,1,note+b"\nE0200 at [1,2) (imported module)\n")
    for packet in (b"",b"\0",b"\00000\0",b"\0002\0",ok+b"\0",rejected,line+ok,
                   line+rejected[:-1],line+rejected+b"x",line+b"R1"+rejected,
                   line+b"R1\0\n"+rejected,line+b"R1\n\n"+rejected,line+b"R1\n\00001\0",
                   b"E0301 at [0,1)\nR1\n"+rejected,b"E0301 at [0,1)\nN0 2\n"+rejected,
                   b"E0301 at [0,1)\nM@0 2\n"+rejected,b"E0400 at [0,1)\nV2\n"+rejected,
                   b"E0200 at [0,0)\nExceeded bogus\n"+rejected,
                   b"unexpected\nE5200 at [0,0)\n"+rejected,
                   b"E0100 at [0,4194305)\n"+rejected,
                   note.replace(b"4097",b"18446744073709551616")+b"\nE0200 at [0,0)\n"+rejected):
        raw(packet)

    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        root = Path(tmp) / "entry $ project"
        root.mkdir()
        source = root / "main.c100"
        pins = Path(tmp) / "lock set"
        dep = root / "answer.c100"
        leaf = root / "base.c100"
        # A valid parser error record must propagate as a source rejection.
        # R23 and malformed rule fields remain protocol errors above.
        nested = "module entry; Option<i32> f(){return " + "("*127 + "Some" + ")"*127 + "(42);} i32 main(){return 0;}"
        source.write_text(nested)
        at = nested.index("Some")
        for command in ("index", "status"):
            error = run(command, "--project", root, "--bindings", status=1)
            assert error.stderr == f"E0100 at [{at},{at+4})\n".encode(), error
        source.write_text("module entry; import answer; import std.math; i32 main(){return math.clamp(answer.get(),0,42);}")
        dep.write_text("module answer; /* π */ import base; pub i32 get(){return base.read();}")
        leaf.write_text("module base; pub i32 read(){return 42;}")
        project = ("--project", root)
        subprocess.run([cli, "lock", *project, "--entry", "-o", pins], check=True, timeout=15)
        locked = ("--locked", pins)
        expected = run("index", source, "--bindings").stdout
        report = json.loads(expected)
        hosted = json.loads(run("index", source, exe=BUILD / "c100").stdout)
        for row in hosted["symbols"]:
            path = Path(row["file"]).resolve()
            if path == source:
                row["file"] = None
            elif path == dep:
                row["file"] = dep.name
            else:
                assert path == BUILD.parent / "std/math.c100"
                row["file"] = "std/math.c100"
        for field in ("symbols", "revision", "api"):
            assert hosted[field] == report[field]
        refs = {row["file"]: row for row in report["symbols"] if not row["declaration"]}
        for path, use, definition in ((dep.name, b"answer.get", b"pub i32 get(){return base.read();}"),
                                      ("std/math.c100", b"math.clamp", b"i32 clamp(")):
            row = refs[path]
            assert source.read_bytes()[row["start"]:row["end"]] == use
            target = dep if path == dep.name else folder / path
            assert definition in target.read_bytes()[row["definition"]:row["definitionEnd"]]
        for command in ("index", "status"):
            for opts in ((), ("--bindings",), locked, (*locked, "--bindings"), ("--bindings", *locked)):
                assert run(command, *project, *opts).stdout == expected
            run(command, *project, "--locked", pins / "main.c100.lock", status=2)
        # Shell strings would discard trailing newlines and embedded
        # NULs. Verify that neither reaches the client as a valid note.
        worker = folder/"bin/c100-ir"
        backup = worker.with_suffix(".real")
        worker.rename(backup)
        try:
            for payload,rc in ((r"\n",0),(r"\000",0),(r"E0100 at [0,1)",1),
                               (r"E0100 at [0,1)\nR1\n\n",1),
                               (r"E0100 at [0,1)\nR\0001\n",1)):
                worker.write_text(f"#!/bin/sh\nprintf '{payload}' >&2\nexit {rc}\n")
                worker.chmod(0o700)
                for command,args in (("index",project),("status",(*project,*locked))):
                    failed = run(command,*args,status=2)
                    assert failed.stderr==b"c100: invalid project binding response\n",failed
        finally:
            backup.replace(worker)
        leaf.write_text(leaf.read_text().replace("42", "43"))
        changed = json.loads(run("status", *project).stdout)
        assert changed["revision"] != report["revision"] and changed["symbols"] == report["symbols"]
        assert run("index", *project, *locked, status=1).stderr == b"E0304 at [0,0)\n"
        leaf.write_text("module base; pub i32 read(){return missing;}")
        assert run("index", *project, status=1).stderr == b"E0301 at [14,28) (imported module)\n"
        assert source.read_bytes()[14:28] == b"import answer;"
        checked = subprocess.run([cli, "check", *project, "--entry", "--json"], env={"PATH": ""},
                                 cwd="/", capture_output=True, timeout=10)
        assert checked.returncode == 1
        diag, = json.loads(checked.stdout)["diagnostics"]
        assert diag["code"] == "E0301" and Path(diag["file"]) == leaf
        assert leaf.read_bytes()[diag["start"]:diag["end"]] == b"missing"
        leaf.rename(root / "outside.c100")
        leaf.symlink_to("outside.c100")
        run("status", *project, status=1)
        source.write_text("module library; i32 helper(){return 42;}")
        run("index", source, "--bindings")
        assert run("index", *project, status=1).stderr == b"E0301 at [0,0)\n"
        source.rename(root / "lib.c100")
        source.symlink_to("lib.c100")
        run("status", *project, status=2)

    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        source = Path(tmp) / "main.c100"
        for body, message in (("enum E{view,view};i32 main(){return 0;}", b"E0302 at [26,30)\n"),
                              ("void main(){}", b"E0400 at [14,27)\n"),
                              ("i32 main(){return true;}", b"E0400 at [32,36)\n"),
                              ("i32 main(){return 999999999999;}", b"E0401 at [32,44)\n")):
            source.write_text("module entry; " + body)
            assert run("index", "--project", tmp, status=1).stderr == message

        for body,span in (("return 0}",b"[33,34)"),("return 0;",b"[34,34)")):
            source.write_text("module entry; i32 main(){"+body)
            for command in ("index","status"):
                result = run(command,"--project",tmp,status=1)
                assert result.stderr==b"E0100 at "+span+b"\n",result

    # The task selector is checked on the same graph as the bindings.
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        root = Path(tmp) / "task project"
        root.mkdir()
        source = root / "main.c100"
        dep = root / "worker.c100"
        pins = Path(tmp) / "task locks"
        source.write_text("""module entry;
import worker;
async i32 run_1(){await yield_now(); return worker.value();}
async u32 other(){return 7;}
async bool flag(){return true;}
async i32 argument(i32 n){return n;}
i32 plain(){return 9;}
""")
        dep.write_text("module worker; pub i32 value(){return 42;} pub async i32 hidden(){return 11;}")
        project = ("--project", root)
        task = ("--async", "run_1")
        locked = ("--locked", pins)
        subprocess.run([cli, "lock", *project, "--entry", *task, "-o", pins], check=True, timeout=15)
        expected = run("index", source, "--bindings").stdout
        check = run("check", *project, "--entry", *task, *locked, "--json")
        assert json.loads(expected)["revision"] == json.loads(check.stdout)["revision"]
        for command in ("index", "status"):
            assert run(command, *project, status=1).stderr == b"E0301 at [0,0)\n"
            assert run(command, *project, *task).stdout == expected
            for order in permutations((task, locked, ("--bindings",))):
                assert run(command, *project, *sum(order, ())).stdout == expected
            # Locks pin the graph, each request still selects its own entry.
            assert run(command, *project, *locked, "--async", "other").stdout == expected
            for name in ("absent", "hidden", "argument", "plain", "flag"):
                result = run(command, *project, *locked, "--async", name, status=1)
                assert result.stderr == b"E0400 at [0,0)\n"
            run(command, source, *task, status=2)
        # The private extension is limited to project bindings.
        for mode, args in (("--mcp-file", ("--editor-bindings", *task)),
                           ("--mcp-main", ("--editor-inventory", *task)),
                           ("--mcp-main", ("--editor-bindings", "--async")),
                           ("--mcp-locked", ("--editor-bindings", "--async", "")),
                           ("--mcp-locked", ("--editor-bindings", "--stdin", "run_1")),
                           ("--mcp-locked", ("--editor-bindings", *task, "--stdin"))):
            result = subprocess.run(["/bin/sh", "-c", 'exec "$@" 3<"$ROOT" 4<"$STD" 5<"$PINS"',
                                     "worker", folder / "bin/c100-ir", mode, *args],
                                    env={"PATH": "", "ROOT": root, "STD": folder, "PINS": pins},
                                    input=source.read_bytes(), capture_output=True, timeout=10)
            assert result.returncode == 2 and not result.stdout, result
        dep.write_text(dep.read_text().replace("42", "43"))
        assert run("index", *project, *task, *locked, status=1).stderr == b"E0304 at [0,0)\n"
        assert run("index", *project, *task).stdout != expected
        source.write_text(source.read_text() + "i32 main(){return 0;}")
        assert run("index", *project).stdout == run("status", *project, *task).stdout
        assert run("index", *project, "--async", "absent", status=1).stderr == b"E0400 at [0,0)\n"
        dep.write_text("module worker; pub i32 value(){return missing;}")
        assert run("status", *project, *task, status=1).stderr == b"E0301 at [14,28) (imported module)\n"


def discovery_metadata(folder):
    """Compare capabilities, ownership and higher-order signatures in a small installation."""
    import json
    import shutil

    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        home = Path(tmp)
        for directory in ("bin", "std", "examples", "tools"):
            (home / directory).mkdir()
        for tool in ("c100", "c100-ir", "c100-plan"):
            shutil.copy(folder / "bin" / tool, home / "bin" / tool)
        shutil.copy(BUILD / "c100", home / "bin/reference")
        for source in ("discover.c100", "rounding.c100", "ieee.c100"):
            shutil.copy(BUILD.parent / "tools" / source, home / "tools")
        env = {"PATH": "", "C100_LLC": "/missing", "C100_LD": "/missing", "C100_OPT": "/missing"}

        def compare(*args, plain=False, status=0):
            outputs = []
            for tool in ("reference", "c100"):
                command = [home / "bin" / tool, *args]
                if not plain:
                    command.append("--json")
                r = subprocess.run(command, cwd="/", env=env, capture_output=True, timeout=30)
                assert (r.returncode, r.stderr) == (status, b""), (command, r)
                outputs.append(r.stdout if plain else json.loads(r.stdout))
            assert outputs[0] == outputs[1], (args, outputs)
            return outputs[1]

        jobs = home / "std/jobs.c100"
        demo = home / "examples/demo.c100"
        # A valid library can have exports but no known capability prefix.
        jobs.write_text("module std.jobs; pub #effects(foreign) i32 answer(){return 42;}")
        demo.write_text("module demo; import std.jobs; i32 main(){return jobs.answer();}")
        assert b"core" not in compare("capabilities", plain=True).splitlines()
        assert compare("capabilities")["capabilities"] == []
        assert compare("describe", "std.jobs.answer")["capabilities"] is None
        shutil.copy(BUILD.parent / "std/proof.c100", home / "std")
        jobs.write_text("""module std.jobs;
pub i32 answer(){return 42;}
pub async i32 quick(){return 42;}
pub async i32 tick(){await yield_now();return 42;}
pub async i32 input(){auto data=await read_byte();return 42;}
pub #effects(external) i32 wide(){return 42;}
pub async i32 unsafe_call(){if(cancelled()){return 0;}return wide();}
pub type Poll=fn() -> i32 #effects(external);
pub async i32 indirect(Poll action){if(cancelled()){return 0;}return action();}
pub async i32 observed(){if(cancelled()){return 0;}return 42;}
pub f64 product(f64 x,f64 y)
    #requires(finite(x) && finite(y))
    #requires(abs(x) <= 1000.0 && abs(y) <= 1000.0)
    #ensures(finite(result))
    #ensures(abs(real(result) - real(x) * real(y)) <= rational(1, 1000000000))
{return x*y;}
pub own i32* create(){return alloc(42);}
pub void consume(own i32* value){free(value);}
""")
        ops = home / "std/ops.c100"
        ops.write_text("""module std.ops;
pub enum Failure{Bad, Gone};
pub type Item=i32;
pub type Work=fn_ref(Item item) -> Result<Item, Failure> #pure #requires(item > 0);
pub type Async=async fn(i32) -> i32;
pub type Allocator=fn() -> Option<i32> #effects(alloc);
pub type View=fn(i32*,mut i32*,own i32*) -> Item;
pub i32 load(i32* value){return *value;}
pub void update(mut i32* value){*value=42;}
pub Result<Item,Failure> run(Work operation,Item n){return operation(n);}
pub i32 callback(View operation,Allocator make, Async job){return 42;}
pub i32 apply(fn(i32 x) -> i32 #pure #requires(x>0) #ensures(result==x) operation)
    #ensures(result==42){return operation(42);}
pub type Pair=fn(i32,i32)->i32;
pub type Nested=fn(Pair) -> Result<Pair,Pair>;
pub i32 nested(Nested operation){return 42;}
""")
        report = compare("search", "std")
        rows = {row["id"]: row for row in report["matches"]}
        for name in ("quick", "tick"):
            assert rows["std.jobs." + name]["capabilities"] == ["core", "alloc", "async"]
        assert rows["std.jobs.input"]["capabilities"] == ["core", "alloc", "async", "io"]
        assert rows["std.jobs.unsafe_call"]["capabilities"] is None
        assert rows["std.jobs.indirect"]["capabilities"] is None
        assert rows["std.jobs.observed"]["capabilities"] == ["core", "alloc", "async"]
        assert rows["std.jobs.product"]["ensures"][-1].endswith("rational(1, 1000000000)")
        assert rows["std.jobs.create"]["resultMode"] == "own"
        assert rows["std.jobs.consume"]["modes"] == ["own"]
        assert rows["std.ops.load"]["modes"] == ["shared"]
        assert rows["std.ops.update"]["modes"] == ["exclusive"]
        borrowed = rows["std.ops.run"]["parameters"][0]
        assert borrowed["mode"] == "shared" and borrowed["callable"]["requires"] == ["item > 0"]
        assert borrowed["callable"]["representation"] == "fn_ref" and borrowed["callable"]["size"] == 16
        assert borrowed["callable"]["errors"] == ["std.ops.Failure.Bad", "std.ops.Failure.Gone"]
        view, make, job = [p["callable"] for p in rows["std.ops.callback"]["parameters"]]
        assert view["modes"] == ["shared", "exclusive", "own"] and view["result"] == "Item"
        assert make["errors"] == ["None"] and make["effects"] == ["alloc"]
        assert job["kind"] == "async" and job["allocation"] == "required"
        nested = rows["std.ops.nested"]["parameters"][0]["callable"]
        assert nested["errors"] == ["fn(i32,i32)->i32"]
        apply = compare("describe", "std.ops.apply")
        assert apply["requires"] == [] and apply["ensures"] == ["result==42"]
        slot = apply["parameters"][0]["callable"]
        assert slot["effects"] == [] and slot["requires"] == ["x>0"] and slot["ensures"] == ["result==x"]
        assert compare("capabilities", plain=True).splitlines()[1:5] == [b"alloc", b"async", b"core", b"io"]
        assert compare("examples", "std.jobs")["examples"][0]["id"] == "examples/demo.c100"
        arm = ("--target", "aarch64-linux-gnu")
        available = compare("search", "std", *arm)["matches"]
        assert {row["id"] for row in available if not row["id"].startswith("std.proof.")} == {
            "std.ops.apply", "std.ops.callback", "std.ops.load", "std.ops.run", "std.ops.nested"}
        compare("describe", "std.jobs.input", *arm, status=1)

        # Corrupt a real compiler frame. A bad mode, callback kind or
        # incomplete extension cannot publish even the preceding rows.
        raw = subprocess.run(
            ["/bin/sh", "-c", 'exec bin/c100-ir --document 0 C < std/ops.c100 3< . 4< .'],
            cwd=home, env=env, capture_output=True, check=True, timeout=30).stdout

        def render(frame, expected):
            prefix = b"search\0std\0--json\0\0x86_64-pc-linux-gnu\0M\0"
            r = subprocess.run([home / "bin/c100-plan", "--document", "0"],
                               input=prefix + frame + b"Z\0", cwd="/", env=env,
                               capture_output=True, timeout=30)
            assert (r.returncode, r.stderr) == (expected, b""), r
            assert bool(r.stdout) == (expected == 0)

        render(raw, 0)
        modes = b"000123\0"
        assert raw.count(modes) == 1
        for bad in (b"000923\0", b"200123\0", b"020123\0", b"00\0"):
            render(raw.replace(modes, bad), 2)
        render(raw.split(modes)[0] + modes + b"unknown\n\0", 2)
        render(raw[:-4], 2)

        # The promised bound alone changes the callback interface.
        ops.write_text(ops.read_text().replace("#effects(alloc)", "#pure"))
        changed = compare("describe", "std.ops.callback")
        assert changed["indexRevision"] != report["indexRevision"]
        assert changed["parameters"][1]["callable"]["effectSummary"] == {
            "version": 2, "declared": [], "inferred": "unknown", "published": []}

        # Compare the API table exposed to MCP with installed discovery.
        # Only cancellation may explain an async external effect. A write
        # through a subview and opaque writer calls are outside the simple
        # mutable slice exception, even for otherwise pure callbacks.
        sample = home / "report.c100"
        sample.write_text("""module report;
pub type Safe=fn() -> i32 #pure;
pub type Unclear=fn() -> i32;
pub type Bad=fn() -> i32 #effects(external);
pub type Memory=fn() -> i32 #effects(alloc);
pub #effects(external) i32 wide(){return 42;}
pub i32 purecall(){return 42;}
pub async i32 action(Safe safe){if(cancelled()){return 0;}return safe();}
pub async i32 uncertain(Unclear f){if(cancelled()){return 0;}return f();}
pub async i32 bad(Bad f){if(cancelled()){return 0;}return f();}
pub async i32 memory(Memory f){if(cancelled()){return 0;}return f();}
pub async i32 indirect(){if(cancelled()){return 0;}return wide();}
pub async i32 callee(){if(cancelled()){return 0;}return purecall();}
pub async i32 read(){if(cancelled()){return 0;}auto input=await read_byte();return 42;}
pub async i32 idle(){if(cancelled()){return 0;}await yield_now();return 42;}
pub void rewrite(slice_mut<i32> a){a[0]=purecall();}
pub void rewriteVia(slice_mut<i32> a){auto x=view_mut(a,0,1);x[0]=42;}
pub void callIndirect(slice_mut<i32> a,Safe safe){a[0]=safe();}
pub void callWide(slice_mut<i32> a){a[0]=wide();}
pub void baseline(slice_mut<i32> a){a[0]=42;}
""")
        (home / "std/report.c100").write_text(sample.read_text().replace("module report;", "module std.report;"))
        indexed = []
        for name, flags in (("reference", ()), ("c100", ("--bindings",))):
            command = [home / "bin" / name, "index", sample, *flags]
            raw = subprocess.run(command, env=env, capture_output=True, check=True, timeout=30)
            assert not raw.stderr, raw.stderr
            indexed.append(json.loads(raw.stdout)["api"])
        assert indexed[0] == indexed[1]
        expected = {"std." + row["id"]: row["capabilities"] for row in indexed[0]}
        found = {row["id"]: row["capabilities"] for row in compare("search", "std.report")["matches"]}
        assert len(expected) == 15 and found == expected, (expected, found)
        for name in ("action", "memory", "idle", "callee"):
            assert expected["std.report." + name] == ["core", "alloc", "async"]
        for name in ("bad", "indirect", "uncertain", "callIndirect", "rewriteVia"):
            assert expected["std.report." + name] is None
        assert expected["std.report.rewrite"] == ["core"]


def discovery_commands(folder):
    """Compare offline checked profiles, including graph revisions and all row metadata."""
    import json
    import re

    cli = folder / "bin/c100"
    reference = BUILD / "c100"
    env = {"PATH": "", "C100_LLC": "/missing", "C100_LD": "/missing", "C100_OPT": "/missing"}
    arm = "aarch64-linux-gnu"

    def run(*argv, exe=cli, status=0):
        result = subprocess.run([exe, *argv], cwd="/", env=env, capture_output=True, timeout=30)
        assert result.returncode == status, (argv, status, result.returncode, result.stdout[:120], result.stderr)
        if status == 2:
            assert not result.stdout and result.stderr, (argv, result)
        return result

    def plain(*args, status=0):
        actual = run(*args, status=status)
        expected = run(*args, status=status, exe=reference)
        assert actual.stdout == expected.stdout and actual.stderr == expected.stderr, args

    reports = {}

    def compare(*args, status=0):
        actual = run(*args, "--json", status=status)
        expected = run(*args, "--json", exe=reference, status=status)
        assert not actual.stderr and not expected.stderr
        data = json.loads(actual.stdout)
        assert re.fullmatch(r"i[0-9a-f]{16}", data["indexRevision"])
        reports[args] = json.loads(expected.stdout)
        assert data == reports[args], (args, data["indexRevision"], reports[args]["indexRevision"])
        return data["indexRevision"]

    hosted = compare("capabilities")
    # Status uses the same validated discovery snapshot. Its executable
    # path belongs to the installation and must be escaped independently.
    status = json.loads(run("status").stdout)
    assert status == json.loads(run("status", "--json").stdout)
    assert status["indexRevision"] == status["revision"] == hosted
    reference_status = json.loads(run("status", exe=reference).stdout)
    assert Path(status.pop("compiler")) == cli.resolve()
    assert Path(reference_status.pop("compiler")) == reference.resolve()
    assert status["queries"] == reference_status["queries"]
    for report in (status, reference_status):
        assert report["indexRevision"] == report["revision"]
    assert status == reference_status
    source = folder / "examples/midpoint.c100"
    assert run("status", source).stdout == run("index", source).stdout
    for args in (("--json", "--json"), ("--target", arm), ("--target="+arm,),
                 ("--", "--json"), (source, "--json")):
        run("status", *args, status=2)
    # Revisions, executor settings and generic signatures are shared
    # between checked queries, including async and unused templates.
    def detail(path):
        report = json.loads(run("index", path, "--bindings").stdout)
        assert report["scope"] == "bindings" and report["ok"]
        hosted = json.loads(run("index", path, exe=reference).stdout)
        for field in ("schema", "ok", "module", "revision", "runtimeABI", "target",
                      "executor", "diagnostics", "templates"):
            assert report[field] == hosted[field], (path, field, report[field])
        # Compare every root declaration and concrete specialization.
        # Multiple caller instances may contribute the same source range.
        from collections import Counter
        for row in hosted["api"]:
            if "firstUse" in row:
                assert Path(row["firstUse"]["file"]) == path
                row["firstUse"]["file"] = None
        expected = Counter(json.dumps(r, sort_keys=True) for r in hosted["api"])
        actual = Counter(json.dumps(r, sort_keys=True) for r in report["api"])
        assert actual == expected, (path, next(iter(expected-actual), None), next(iter(actual-expected), None))
        assert all(row["revision"] == report["revision"] for row in report["api"])
        return report, hosted["symbols"]

    examples = BUILD.parent / "examples"
    for path in sorted([*examples.glob("*.c100"), *examples.glob("*/*.c100")]):
        report, rows = detail(path)
        if path.name not in ("midpoint.c100", "async.c100"):
            continue
        for row in rows:
            assert Path(row["file"]) == path
            row["file"] = None
        assert report["symbols"] == rows
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        root = Path(tmp) / "local imports"
        root.mkdir()
        source = Path(tmp) / "entry.c100"
        dep = root / "answer.c100"
        pin = Path(tmp) / "entry lock"
        binding_lambda_layouts(source, run, reference)
        source.write_bytes(b"module kind;\r\npub async T one<T>(T x){return x;}\r\n"
                           b"async i32 answer(){return await one::<i32>(42);}"
                           b"T unused<T,U>(T x,U y) /* } */ {return x;}")
        template_report, _ = detail(source)
        answer, instance = template_report["api"]
        assert answer["id"] == "kind.answer" and instance["id"] == "kind.one"
        assert instance["typeArguments"] == ["i32"] and instance["kind"] == "async"
        assert instance["signature"] == "pub async T one<T>(T x)"
        assert instance["public"] and instance["result"] == "i32"
        use = instance["firstUse"]
        assert use["file"] is None and source.read_bytes()[use["start"]:use["end"]] == b"one::<i32>(42)"
        templates = template_report["templates"]
        assert [t["kind"] for t in templates] == ["async", "sync"]
        assert [t["typeParameters"] for t in templates] == [["T"], ["T", "U"]]
        assert all(t["verification"] == "unknown" for t in templates)
        # Only an instantiated body has an actual verification status.
        source.write_text("""module small;
            #pure #terminates T id<T>(T n) #ensures(result==n){return n;}
            i32 main(){auto x=id::<u8>(1);return id::<i32>(41);}
        """)
        verified, _ = detail(source)
        assert verified["templates"][0]["verification"] == "unknown"
        checked = [r for r in verified["api"] if r["id"] == "small.id"]
        assert len(checked) == 2 and all(r["verification"] == "verified" for r in checked)
        # The nested id calls have no independent original name tokens
        # for each specialization. Two outer<Box> uses still share one row.
        source.write_text("""module cases;
            enum Fault{Bad, Closed};
            struct Box { i32 x; };
            type Transform=fn(i32)->i32 #pure;
            #pure i32 same(i32 n){return n;}
            pub #pure Result<T,E> wrap<T,E>(bool ok,T value,E err)
                #requires( true /* ) */ ) #ensures(true){if(ok){return Ok(value);}return Err(err);}
            T id<T>(T n){return n;}
            T outer<T>(T n){return id::<T>(n);}
            i32 invoke<T>(T f){return f(0);}
            i32 main(){
              auto b=Box{x:1};
              auto a=outer::<Box>(b);
              auto typed=wrap::<Box,Fault>(true,b,Fault.Bad);
              auto d=outer::<Box>(a);
              auto cb=invoke::<Transform>(same);
              return outer::<i32>(d.x);
            }
        """)
        api = detail(source)[0]["api"]
        instances = [r for r in api if "firstUse" in r]
        assert len(instances) == 6
        by_type = {(r["id"], tuple(r["typeArguments"])): r for r in instances}
        box = by_type["cases.outer", ("cases.Box",)]
        use = box["firstUse"]
        assert source.read_bytes()[use["start"]:use["end"]] == b"outer::<Box>(b)"
        assert by_type["cases.id", ("cases.Box",)]["firstUse"] == by_type["cases.id", ("i32",)]["firstUse"]
        tagged = by_type["cases.wrap", ("cases.Box", "cases.Fault")]
        assert tagged["requires"] == [" true /* ) */ "] and tagged["ensures"] == ["true"]
        assert tagged["errors"] == ["cases.Fault.Bad", "cases.Fault.Closed"]
        assert tagged["public"] and tagged["parameters"][1]["type"] == "cases.Box"
        invoke, = [r for r in instances if r["id"] == "cases.invoke"]
        assert invoke["parameters"][0]["callable"]["effects"] == invoke["effects"] == []
        # Editing in a new callback tuple must not inherit the existing
        # specialization's effect summary, even with the same actual function.
        source.write_text(source.read_text()
                          .replace("type Transform=", "type Allocator=fn(i32)->i32 #effects(alloc);type Transform=")
                          .replace("auto cb=", "auto mem=invoke::<Allocator>(same); auto cb="))
        variants = [r for r in detail(source)[0]["api"] if r["id"] == "cases.invoke"]
        assert len(variants) == 2
        assert {tuple(r["effectSummary"]["inferred"]) for r in variants} == {(), ("alloc",)}
        assert {r["allocation"] for r in variants} == {"none", "possible"}
        # A valid tuple followed by an invalid one cannot publish a prefix.
        source.write_text(source.read_text().replace("return outer::<i32>(d.x);", "return outer::<i32>(true);"))
        assert not run("index", source, "--bindings", status=1).stdout
        # Preserve escaped source spellings, contract text, typed errors,
        # and the distinction between a slot's promised and inferred effects.
        source.write_text("""module codec;
            enum Code { Missing, Dirty, Fault };
            type Item=u32;
            type Work=fn_ref(Item input) -> Result<Item, Code> #pure;
            type Async=async fn(i32) -> i32;
            pub #pure Result<Item, Code> run(Work fn_value, Item n)
                #requires(n != 0)
                #ensures( true /* ) 🌒 } "quoted" */ )
                {return fn_value(n);}
            pub #pure Option<Item> maybe(Item n){if(n==0){return None;}return Some(n);}
            pub void clear(slice_mut<u8> data){if(data.len>0){data[0]=0;}}
            void callback(Async f){}
            pub #pure #terminates u32 keep(u32 n){return n;}
        """.replace("\n", "\r\n"))
        rows = detail(source)[0]["api"]
        assert rows[0]["errors"] == ["codec.Code." + e for e in ("Missing", "Dirty", "Fault")]
        assert rows[0]["ensures"] == [' true /* ) 🌒 } "quoted" */ ']
        work = rows[0]["parameters"][0]["callable"]
        assert work["representation"] == "fn_ref" and work["size"] == 16
        assert work["effectSummary"]["inferred"] == "unknown" and work["effects"] == []
        assert rows[1]["errors"] == ["None"]
        assert rows[2]["modes"] == ["exclusive"] and rows[2]["capabilities"] == ["core"]
        assert rows[3]["parameters"][0]["callable"]["pollAllocation"] == "unknown"
        assert [f["id"] for f in rows if f["verification"] == "verified"] == ["codec.keep"]
        source.write_text("""module caps;
            type Call=fn(slice_mut<u8> bytes)->void #effects(external_write);
            void apply(Call writer,slice_mut<u8> bytes){writer(bytes);}
            void direct(slice_mut<u8> bytes){if(bytes.len!=0){bytes[0]=2;}}
            void wrapper(slice_mut<u8> bytes){direct(bytes);}
            void subview(slice_mut<u8> bytes){if(bytes.len>1){auto a=view_mut(bytes,0,1);a[0]=2;}}
        """)
        rows = detail(source)[0]["api"]
        assert [r["capabilities"] for r in rows] == [None, ["core"], None, None]
        source.write_text("module ffi; #extern_c i32 sample(i32 x) /* ; */ ;")
        foreign, = detail(source)[0]["api"]
        assert foreign["signature"] == "#extern_c i32 sample(i32 x) /* ; */ "
        assert foreign["result"] == "i32" and foreign["verification"] == "unknown"
        assert foreign["capabilities"] is None and "foreign" in foreign["effects"]
        # A failure after a valid declaration must not publish any API rows.
        source.write_text("module broken; i32 early(){return 0;}"
                          "pub #pure #terminates u8 bad(u8 n){return n+1;}")
        failed = run("index", source, "--bindings", status=1)
        assert not failed.stdout and b"E0700" in failed.stderr
        source.write_text("module empty; type Number=u32;")
        assert not detail(source)[0]["api"]
        source.write_text("module entry; import answer; i32 main(){return answer.get();}")
        dep.write_text("module answer; pub i32 get(){return 42;}")
        subprocess.run([cli, "lock", source, "--root", root, "-o", pin], check=True, timeout=15)
        opts = ["--root", root, "--locked", pin]
        expected = run("index", source, "--root", root).stdout
        snapshot = json.loads(expected)
        assert snapshot["revision"] == json.loads(run("check", source, *opts, "--json").stdout)["revision"]
        main, = snapshot["api"]
        assert main["id"] == "entry.main" and main["effects"] == []
        rows = snapshot["symbols"]
        use, = [r for r in rows if r["name"] == "get"]
        assert use["file"] == dep.name and not use["declaration"]
        assert dep.read_bytes()[use["definition"]:use["definitionEnd"]] == b"pub i32 get(){return 42;}"
        assert source.read_bytes()[use["start"]:use["end"]] == b"answer.get"
        for command in ("index", "status"):
            assert run(command, source, *opts).stdout == expected
            for flags in permutations((("--bindings",), ("--locked", pin), ("--root", root))):
                assert run(command, source, *sum(flags, ())).stdout == expected
            for bad in (("--bindings", "--bindings"), ("--locked",), ("--root", root, "--root", root),
                        ("--locked", pin, "--locked", pin), ("--bindings", "--json")):
                run(command, source, *bad, status=2)
        dep.write_text(dep.read_text().replace("42", "43"))
        changed = json.loads(run("status", source, "--root", root).stdout)
        assert changed["revision"] != snapshot["revision"]
        assert changed["symbols"] == rows
        assert changed["api"] == [dict(main, revision=changed["revision"])]
        for command in ("index", "status"):
            assert not run(command, source, *opts, status=1).stdout
        dep.write_text("module answer; pub i32 get(){auto p=alloc(43);free(p);return 43;}")
        changed = json.loads(run("index", source, "--bindings", "--root", root).stdout)
        assert changed["api"][0]["effects"] == ["alloc", "external"]
        assert changed["api"][0]["revision"] == changed["revision"] != snapshot["revision"]
        assert not run("index", source, "--bindings", *opts, status=1).stdout
        dep.write_text("module answer; pub i32 get(){return true;}")
        assert not run("index", source, "--root", root, status=1).stdout
        dep.unlink()
        dep.symlink_to(source)
        assert not run("status", source, "--root", root, status=1).stdout
    for args in (("2",), ("0", "extra"), ("",), ("01",)):
        raw = subprocess.run([folder / "bin/c100-ir", "--bindings", *args],
                             input=b"module test;", env=env, capture_output=True, timeout=10)
        assert raw.returncode == 2 and not raw.stdout
    # Relocation changes the launcher path but leaves the index intact.
    import shutil
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        moved = Path(tmp) / 'mounted "here"\n'
        shutil.copytree(folder, moved, symlinks=True)
        result = json.loads(run("status", exe=moved / "bin/c100").stdout)
        assert Path(result["compiler"]) == (moved / "bin/c100").resolve()
        assert result["indexRevision"] == hosted
    assert compare("search", "STD") == hosted
    assert compare("search", "empty slice", "--target=x86_64-pc-linux-gnu") == hosted
    assert compare("describe", "std.math.midpoint") == hosted
    assert compare("describe", "std.workers.plan") == hosted
    assert compare("describe", "std.workers.linux_limits") == hosted
    assert compare("describe", "std.real.sqrt") == hosted
    assert compare("examples", "std.real") == hosted
    assert compare("examples", "std.stream") == hosted
    assert compare("examples", "std.math.midpoint") == hosted
    assert compare("describe", 'unknown"\\\n', status=1) == hosted
    assert compare("capabilities", '--target=a"b\n', status=1) != hosted
    core = compare("capabilities", "--target", arm)
    assert core != hosted and compare("search", "std", "--target=" + arm) == core
    assert compare("examples", "std.text", "--target", arm) == core
    assert compare("examples", "std.compress", "--target", arm) == core
    assert compare("describe", "std.real.sqrt", "--target", arm, status=1) == core
    assert compare("examples", "std.real", "--target", arm, status=1) == core
    assert compare("describe", "std.stream.read_message", "--target", arm, status=1) == core
    discovery_services(folder, reports)
    plain("describe", "std.test.first_mismatch")
    plain("examples", "std.math")
    plain("search", "--", "--json")
    plain("search", "!!!")
    plain("capabilities", "--target", arm)
    plain("examples", "missing", status=1)
    for argv in (("describe",), ("capabilities", "extra"), ("search", " "),
                 ("examples", "x" * 4097), ("search", b"\xff"), ("search", "bad", "--json", "--json"),
                 ("search", "--target", "--json"), ("capabilities", "--target="),
                 ("describe", "--target", arm, "--target=" + arm, "x")):
        run(*argv, status=2)

    # Recheck whole units, even unused declarations and imports. Do not
    # publish a partial report after a later read or verification error.
    std = folder / "std"
    samples = folder / "examples"
    extras = {
        std / "mixed.c100": ("module std.mixed; pub #effects(alloc) i32 broad(){return 2;}"
                             "pub #pure i32 narrow(){i32 f64=1;return f64;}"),
        std / "private_heap.c100": ("module std.private_heap; pub #pure i32 simple(){return 42;}"
                                    "i32 unused(){auto p=alloc(2);free(p);return 2;}"),
        std / "private_float.c100": ("module std.private_float; pub #pure i32 simple(){return 42;}"
                                     "f64 unused(f64 x){return x;}"),
        std / "indirect_float.c100": ("module std.indirect_float; import std.private_float; "
                                      "pub #pure i32 simple(){return 42;}"),
        std / "indirect.c100": ("module std.indirect; import std.stream; "
                                "pub #pure i32 simple(){return 42;}"),
    }
    for name, suffix in {"ok": "", "async_job": "async i32 unused(){return 0;}",
                         "float_job": "i32 unused(){auto x=1.0;return 0;}",
                         "arena_job": "i32 unused(){arena r{} return 0;}",
                         "duplicate_entry": "i32 bytes_main(slice<u8> b){return 1;}",
                         "wide": "i32 other(){return mixed.broad();}"}.items():
        extras[samples / (name + ".c100")] = (
            "module sample; import std.mixed; i32 main(){return mixed.narrow();}" + suffix)
    for path, source in extras.items():
        assert not path.exists()
        path.write_text(source)
    hosted_data = json.loads(run("describe", "std.mixed.narrow", "--json").stdout)
    assert hosted_data["indexRevision"] != hosted and len(hosted_data["examples"]) == 6
    core_data = json.loads(run("search", "std", "--target", arm, "--json").stdout)
    rows = {row["id"]: row for row in core_data["matches"]}
    assert rows["std.mixed.narrow"]["examples"] == ["examples/ok.c100"]
    assert not rows.keys() & {"std.mixed.broad", "std.private_heap.simple", "std.indirect.simple",
                              "std.private_float.simple", "std.indirect_float.simple"}
    for path in extras:
        path.unlink()
    bad = samples / "zzz.c100"
    bad.symlink_to(samples / "modules.c100")
    run("search", "std", "--json", status=2)
    bad.unlink()
    bad.write_text("module zzz; #pure #terminates i32 unproved(i32 n){return n+1;}")
    run("capabilities", "--json", status=2)
    run("status", status=2)
    bad.unlink()
    assert compare("capabilities") == hosted
    print("Standalone discovery matched checked host and freestanding catalogues and rejected partial scans")


def native_compare(planner, request, saved, expected=b""):
    """A separate regular file must exactly match the new observations."""
    with tempfile.TemporaryDirectory() as tmp:
        launch = 'exec "$1" --lock-project'
        if isinstance(saved, bytes):
            (Path(tmp)/"saved").write_bytes(saved)
            launch += ' 3<saved'
        else:
            launch += ' 3<&-' if saved is None else ' 3</dev/null'
        p = subprocess.run(["/bin/sh", "-c", launch, "sh", planner.resolve()], input=request,
                           cwd=tmp, capture_output=True, env={"PATH":""}, timeout=10)
        assert (p.returncode, p.stdout, p.stderr)==(0 if expected else 2,expected,b""), p


def native_inputs(planner, identity):
    """Count both inputs before assembling the key. No oversized reads."""
    with tempfile.TemporaryDirectory() as tmp:
        def request(args, first, second=None, data=b"", expected=None):
            launch = 'exec "$@"'
            for fd, value in enumerate((first,second), 3):
                if value is None:
                    launch += f' {fd}<&-'
                elif value == "/dev/null":
                    launch += f' {fd}</dev/null'
                else:
                    with (Path(tmp)/str(fd)).open("wb") as stream:
                        if isinstance(value, int):
                            stream.truncate(value)
                        else:
                            stream.write(value)
                    launch += f' {fd}<{fd}'
            p = subprocess.run(["/bin/sh", "-c", launch, "sh", planner.resolve(), *args],
                               input=data, cwd=tmp, env={"PATH":""}, capture_output=True, timeout=10)
            assert (p.returncode, p.stdout, p.stderr)==(0 if expected else 2,expected or b"",b""), p

        key = ["--check-json","K"]
        product = ["--check-json","W"]
        for size in (512001, 2**31+1, 2**32+1):
            request(key, 1, size, expected=b"B")
            request(product, size, expected=b"B")
        request(key, 1, 511999, expected=b"K512000")
        request(key, 1, 512000, expected=b"B")
        request(product, 512000, expected=b"W")
        for bad in (None, "/dev/null", 0):
            request(product, bad)
            request(key, 512001, bad)
            request(key, bad, 1)
        request(key, 1, 1, b"x")
        request([*key, "x"], 1, 1)
        request(["--check-json", "X"], 1, 1)
        code = b"llvm\0body"
        size = str(len(identity)+len(code)).encode()
        request(key, identity, code, expected=b"K"+size)
        join = ["--lock-project"]
        header = b"\0I"+size+b"\n"
        request(join, identity, code, header, identity+code)
        for left,right in ((identity[:-1],b"+"+code), (identity+code[:1],code[1:]),
                           (identity,code[:-1]), (identity[:-1]+b"x",code), (identity,None)):
            request(join, left, right, header)
        request(join,identity,code,header+b"x")


def cache_admission(planner):
    def check(frame, result=None):
        p = subprocess.run([planner, "--compiler"], input=frame, capture_output=True,
                           env={"PATH": ""}, timeout=5)
        assert p.returncode == (2 if result is None else 0), (frame, p)
        assert not p.stderr and p.stdout == (result or b""), (frame, p)

    for uid in (b"0", b"1001", b"4294967294"):
        for op, attr, result in ((b"D", b"700", b"D"+uid), (b"P", b"1", b"P")):
            prefix = b"N"+op+uid+b"\n\0"
            record = uid+b":"+attr+b"\n\0+"
            check(prefix+record, result)
            for bad in (record[:-1], record[:-1]+b"-", record+b"\0+", b"99"+record,
                        uid+b":0"+attr+b"\n\0+", uid+b":"+attr+b"\0\n\0+"):
                check(prefix+bad)
    for uid in (b"", b"00", b"+1", b"4294967295", b"4294967296"):
        check(b"ND"+uid+b"\n\0"+uid+b":700\n\0+")
    for op, expected in ((b"K", b"K512000"), (b"W", b"W")):
        check(b"N"+op+b"512000\n\0+", expected)
        check(b"N"+op+b"512001\n\0+", b"B")
        check(b"N"+op+b"9223372036854775807\n\0+", b"B")
        for value in (b"", b"-1", b"0", b"01", b"52\x000", b"512000\n"):
            check(b"N"+op+value+b"\n\0+")
    check(b"NR1:1536010\n\0+", b"R")
    check(b"NR1:1536011\n\0+", b"M")
    for detail in (b"2:4096", b"1:", b"1:4096\0", b"-1:1", b"1:01"):
        check(b"NR"+detail+b"\n\0+")


    # IB creates a binary cache identity. IF compares it with a fresh
    # tool report. Empty fields and newlines in paths must survive.
    header = b"c100-direct-v2 x86_64-pc-linux-gnu ABI=4 effects=2\n"
    stamp = b"1 456 81ed 1 700 1.123456789 2.123456789\n"
    def identity(level=b"0", opt=b"", explicit=False):
        pipeline = b"codegen-O0"
        env = [b"/cwd",b"/a\nb:/tools",b"",b"",b"",b"llc-19",opt,b"/tools/ld"]
        paths = [b"/bin/c100", b"/bin/c100-ir", b"/bin/c100-plan", b"/a\nb/llc-19", b"/tools/ld"]
        if level==b"2":
            if opt==b"off":
                pipeline = b'{"schema":1,"pipeline":"codegen","llc":"19.1.7","opt":null,"level":2}'
            else:
                pipeline = b'{"schema":1,"pipeline":"default<O2>","llc":"19.1.7","opt":"19.1.7","level":2}'
                paths.append(b"/tools/optimizer" if explicit else b"/a\nb/opt-19")
        args = [b"-O="+level,pipeline,*env,*paths]
        reports = b"".join(path+b"\0"+stamp for path in paths)
        return b"\0".join(args)+b"\0"+reports+b"+"
    debug = identity()
    native_inputs(planner, header+debug)
    full = identity(b"2")
    disabled = identity(b"2",b"off")
    for facts in (debug,full,disabled,identity(b"2",b"/tools/optimizer",True),
                  identity(b"2",b"optimizer",True)):
        check(b"IB"+facts,header+facts)
        check(b"IF"+header+facts+facts,b"ok")
        for bad in (facts[:-1], facts+b"+",facts[:-1]+b"-",facts[:-1]+stamp+b"+",
                    facts.replace(stamp,b"",1),facts.replace(b" 700 ",b" 0 ",1),
                    facts.replace(b" 81ed ",b" 41ed ",1),facts.replace(b".123",b".12\0",1),
                    facts.replace(b"/bin/c100-ir",b"/other/c100-ir"),
                    facts.replace(b"/bin/c100\0"+stamp,b"/bin/c100-ir\0"+stamp),
                    facts.replace(b"/tools/ld\0",b"/tools/wrong\0",1),
                    facts.replace(b"llc-19\0",b"wrong\0",1)):
            check(b"IB"+bad)
            check(b"IF"+header+facts+bad)
        check(b"IF"+header+facts+facts.replace(b" 700 ",b" 701 ",1))
        check(b"IF"+header.replace(b"v2",b"v1")+facts+facts)
    for bad in (debug.replace(b"-O=0",b"-O=2"),disabled.replace(b"off",b""),
                full.replace(b"19.1.7",b"19.1.8",1),full.replace(b"opt-19",b"opt-18"),
                full.replace(b"/a\nb/opt",b"/alt/opt"),full.replace(b"19.1.7",b"bad")):
        check(b"IB"+bad)
    check(b"IF"+header+debug+full)
    for facts in (debug,full,disabled):
        request = b"\0F"+facts
        prior = header+facts
        native_compare(planner, request, prior, b"ok")
        # NUL G, used for final publication, requires an exact successful
        # locked check and the adapter's independent process status.
        graph = b'{"schema":1,"revision":"r0123456789abcdef","ok":true,"diagnostics":[]}\n'
        trailer = graph+b"\x000+"
        review = b"\0G"+facts
        native_compare(planner, review+trailer, prior, b"ok")
        native_compare(planner, b"\0J"+trailer, None, b"ok")
        for damaged in (b"", graph, trailer[:-1], trailer+b"+", graph+b"\x001+", graph+trailer,
                        trailer.replace(b"abcdef", b"abcdeg"), trailer.replace(b"true", b"false"),
                        trailer.replace(b"[]", b"[{}]"), trailer+b"\x000+"):
            native_compare(planner, review+damaged, prior)
            native_compare(planner, b"\0J"+damaged, None)
        native_compare(planner, review+trailer, prior.replace(b" 700 ",b" 701 ",1))
        for bad in (None, "/dev/null", prior[:-1], prior+b"\0", header+facts+b"+",
                    prior.replace(b"v2",b"v1"), prior.replace(b" 700 ",b" 701 ",1)):
            native_compare(planner, request, bad)
        native_compare(planner, request[:-1], b"+"+prior)
        native_compare(planner, request+prior[:1], prior[1:])
        native_compare(planner, request[:-1], prior)


def native_records(planner, slot, image):
    """Descriptor boundaries are strict. The record format and slot hash stay fixed."""
    saved = slot.read_bytes()
    digits, body = saved.split(b"\n", 1)
    key = body[:int(digits)]
    number = slot.name.split("-")[-1].encode()
    assert body[len(key):] == image*2

    with tempfile.TemporaryDirectory(dir=slot.parent) as tmp:
        def joined(op, raw=key, payload=None, header=digits+b"\n", status=0):
            launch = 'exec "$1" --lock-project'
            for fd, data in enumerate((raw, payload), 3):
                if isinstance(data, bytes):
                    (Path(tmp)/str(fd)).write_bytes(data)
                    launch += f' {fd}<{fd}'
                elif data is None:
                    launch += f' {fd}<&-'
                else:
                    launch += f' {fd}<{data}'
            p = subprocess.run(["/bin/sh", "-c", launch, "sh", planner], input=b"\0"+op+header,
                               cwd=tmp, env={"PATH":""}, capture_output=True, timeout=15)
            assert p.returncode==status and not p.stderr and (not status or not p.stdout), (op, p)
            return p.stdout

        for op, payload, expected in ((b"K", None, number), (b"W", image, saved), (b"R", saved, image)):
            packed = op+digits+b"\n"+key+(payload or b"")
            p = subprocess.run([planner, "--compiler"], input=packed, env={"PATH":""},
                               capture_output=True, timeout=15)
            assert (p.returncode, p.stdout, p.stderr)==(0, expected, b""), op
            assert joined(op, key, payload)==expected
            for bad in (None, "/dev/null", ".", key[:-1], key+b"\0"):
                joined(op, bad, payload, status=2)
            for bad in (b"", b"0\n", b"0"+digits+b"\n", digits, digits+b"\n\0", b"512001\n"):
                joined(op, key, payload, bad, status=2)
            if payload:
                # Same bytes if concatenated, wrong descriptor boundaries.
                joined(op, key[:-1], key[-1:]+payload, status=2)
                joined(op, key+payload[:1], payload[1:], status=2)
                for missing in (None, "/dev/null", "."):
                    joined(op, key, missing, status=2)
        joined(b"W", key, image[:64], status=2)
        for damaged in (b"", saved[:-1], saved+b"\0", b"x"+saved[1:]):
            joined(b"R", key, damaged, status=3)


def native_publication(planner, slot, image):
    """Neither a stale slot nor a prefix of a product can authorize a rename."""
    def check(raw, expected=b""):
        result = subprocess.run([planner,"--compiler"], input=b"U"+raw, capture_output=True,
                                env={"PATH":""}, timeout=10)
        assert (result.returncode,result.stdout,result.stderr)==(0 if expected else 2,expected,b""),result

    saved = slot.read_bytes()
    size, _ = saved.split(b"\n",1)
    key = saved[:len(size)+1+int(size)]
    number = slot.name.split("-")[-1].encode()
    folder = b"42 7 81 41c0\n"
    prefix = number+b"\n42\n"+folder*2
    empty = b"0"+prefix+b"+"
    existing = b"1"+prefix+f"42 7 82 8180 1 {len(saved)} 1.123456789 2.123456789\n+".encode()
    payload = key+saved+b"\0"+image+b"+"
    raw = key[len(size)+1:]
    packed = size+b"\n"+saved+b"\0"+image+b"+"
    for op,before,verdict in ((b"m",empty,b"N"),(b"m",existing,b"R"),(b"h",existing,b"H")):
        request = b"\0"+op+before+b"\0"+before+packed
        native_compare(planner, request, raw, verdict)
        native_compare(planner, b"\0"+op+before+b"\0"+slot_batch(before)+packed, raw, verdict)
        for wrong in (None, "/dev/null", raw[:-1], raw+b"\0", bytes([raw[0]^1])+raw[1:]):
            native_compare(planner, request, wrong)
        for wrong in (request[:-1], request+b"+", request[:-2]+bytes([request[-2]^1])+b"+",
                      request[:-len(packed)]+b"0"+packed, request[:-len(packed)]+size+b"\n"+saved[:-1]):
            native_compare(planner, wrong, raw)
    native_compare(planner, b"\0h"+empty+b"\0"+empty+packed, raw)
    for before, verdict in ((empty,b"N"),(existing,b"R")):
        check(b"B"+before,before)
        check(b"B"+slot_batch(before),before)
        check(b"M"+before+b"\0"+slot_batch(before)+payload,verdict)
        check(b"M"+before+b"\0"+before+payload,verdict)
        check(b"H"+before+b"\0"+before+payload,b"H" if verdict==b"R" else b"")
        for invalid in (before[:-1], before+b"\0", before.replace(b"41c0",b"41ed"),
                        before.replace(b"42 7",b"43 7"),before.replace(b"7 81",b"7 83",1),
                        before[:1]+b"65521"+before[1+len(number):]):
            check(b"B"+invalid)
            check(b"M"+invalid+b"\0"+invalid+payload)
    for broken in bad_slot_batches(existing):
        check(b"B"+broken)
        check(b"M"+existing+b"\0"+broken+payload)
    fresh_batch = slot_batch(existing)
    for changed in (fresh_batch.replace(b"7 81",b"7 83"),fresh_batch.replace(b"7 82",b"7 84"),
                    fresh_batch.replace(b"456789",b"456788"),slot_batch(empty)):
        check(b"H"+existing+b"\0"+changed+payload)
    for changed in (existing.replace(b"8180",b"a1ff"),existing.replace(b"8180 1 ",b"8180 2 "),
                    existing.replace(b"42 7 82",b"99 7 82")):
        check(b"B"+changed)
    for fresh in (empty,existing.replace(b"456789",b"456788"),existing.replace(b"7 82",b"7 83")):
        check(b"M"+existing+b"\0"+fresh+payload)
    longer = existing.replace(b"8180 1 ",b"8180 1 1")
    check(b"H"+longer+b"\0"+longer+payload)
    other = b"0"+str((int(number)+1)%65521).encode()+empty[1+len(number):]
    check(b"M"+other+b"\0"+other+payload)
    for damaged in (payload[:-1], payload+b"+", payload[:-2]+b"+", b"0"+payload,
                    key+saved[:-1]+bytes([saved[-1]^1])+b"\0"+image+b"+", key+saved+b"x"+image+b"+",
                    payload[:-2]+bytes([payload[-2]^1])+b"+"):
        check(b"M"+empty+b"\0"+empty+damaged)


def threaded_native_tests(folder):
    """Keep bounded fixture emission and exact graph review with real maps."""
    root = folder/"thread tests"
    cases = root/"tests"
    cases.mkdir(parents=True)
    source, cancel = cases/"batch.c100", cases/"cancel.c100"
    lib, pins = root/"worker.c100", root/"pins"
    text = (BUILD.parent/"examples/parallel/batch.c100").read_text()
    worker, main = text[text.index("#pure"):].split("i32 main()")
    lib.write_text("module worker;\npub "+worker)
    source.write_text("module app;\nimport worker;\ni32 main()"+main.replace("add_five,", "worker.add_five,"))
    cancel.write_bytes((BUILD.parent/"examples/parallel/try_map.c100").read_bytes())
    cli = folder/"bin/c100"
    project = ["--project",root]
    subprocess.run([cli,"lock",*project,"-o",pins],cwd=root,check=True,capture_output=True,timeout=20)
    file = [source,"--root",root,"--locked",pins/"batch.c100.lock"]
    locked = [*project,"--locked",pins]
    passed=b"2 passed, 0 failed, 0 errors\n"
    observed = root/"emitted.ll"
    stream = cli.with_name("c100-ir")
    real = stream.rename(root/"compiler")

    def test(*args,status=0,**changes):
        observed.unlink(missing_ok=True)
        env=dict(os.environ, REAL_IR=real, OBSERVED=observed, TMPDIR=root, MUTATE_TEST="")
        env.update(changes)
        p=subprocess.run([cli,"test",*args],cwd=root,env=env,capture_output=True,timeout=40)
        assert p.returncode==status and not list(root.glob(".c100.*")),p
        return p

    try:
        # Capture the actual product, including the fixture budget
        # installed before _start, without changing the test executable.
        stream.write_text("""#!/bin/sh
set -eu
case "$1" in
    --test-case)
        "$REAL_IR" "$@" > "$OBSERVED"
        if [ -n "$MUTATE_TEST" ]; then printf ' ' >> "$MUTATE_TEST"; fi
        cat "$OBSERVED" ;;
    *) exec "$REAL_IR" "$@" ;;
esac
""")
        stream.chmod(0o700)
        for inputs, flags in ((file,["--opt","0","--threads"]),
                              (locked,["--threads","--opt","2"]),
                              (project,["--opt","0","--threads"]),
                              (["--root",root,"--",source,cancel],["--threads","--opt","2"])):
            args = [*flags,*inputs] if "--" in inputs else [*inputs,*flags]
            result=test(*args)
            assert result.stdout==(b"1 passed, 0 failed, 0 errors\n" if inputs==file else passed),result
            ir=observed.read_bytes()
            assert b'module asm "callq c100_fixture"' in ir and b"@threadSpawn" in ir
            assert b"@poolWorker" not in ir
        # Reuse exactly the same locks and test files in serial mode.
        assert test(*file,"--opt","0","--serial").stdout==b"1 passed, 0 failed, 0 errors\n"
        assert test(*locked,"--serial","--opt","2").stdout==passed
        ir=observed.read_bytes()
        assert b'module asm "callq c100_fixture"' in ir and b"@solos70" in ir
        assert b"@threadSpawn" not in ir and b"@poolWorker" not in ir
        for args in ([*file,"--opt","0","--threads"],[*locked,"--opt","2","--serial"],locked):
            p=test(*args,"--serial",status=2)
            assert not p.stdout and b"TEST " not in p.stderr and not observed.exists(),p
        # A normal native test remains bounded and process-backed.
        assert test(*locked,"--opt","0").stdout==passed
        ir=observed.read_bytes()
        assert b'module asm "callq c100_fixture"' in ir and b"@poolWorker" in ir
        assert b"@threadSpawn" not in ir
        for args in (file,project,["--opt","0"],[*file,"--opt","2","--threads"],
                     [*locked,"--all-backends"],[*locked,"--opt","2","--async","main"],
                     [*file,"--opt","0",cancel],["--opt","0","--"]):
            p=test(*args,"--threads",status=2) if "--" not in args else test("--threads",*args,status=2)
            assert not p.stdout and b"TEST " not in p.stderr and not observed.exists(),p

        before=lib.read_bytes()
        # Mutating a dependency after translation must suppress even a
        # successful execution's totals, for file and directory locks.
        for inputs in (file,locked):
            race=test(*inputs,"--threads","--opt","0",status=2,MUTATE_TEST=lib)
            assert not race.stdout and lib.read_bytes()!=before,race
            lib.write_bytes(before)
        # A trap is one failed test. The next root still executes and
        # verifies that cooperative cancellation retained its destination.
        contract=b"#requires(x != 4)"
        rewritten=before.replace(b"#requires",contract+b" #requires")
        lib.write_bytes(rewritten)
        start=rewritten.index(contract)
        trap=f"T0004 at [{start},{start+len(contract)})".encode()
        trapped=test(*project,"--threads","--opt","2",status=1)
        assert trapped.stdout==b"1 passed, 1 failed, 0 errors\n" and trap in trapped.stderr,trapped
        serial=test(*project,"--serial","--opt","2",status=1)
        assert serial.stdout==trapped.stdout and serial.stderr==trapped.stderr,serial
        stale=test(*file,"--threads","--opt","2",status=1,C100_LLC="/missing",C100_LD="/missing")
        assert stale.stdout==b"0 passed, 1 failed, 0 errors\n" and b"E0304" in stale.stderr,stale
        lib.write_bytes(before)
        assert test(*locked,"--threads","--opt","0").stdout==passed
    finally:
        real.replace(stream)
    print("Threaded native tests preserved fixture bounds, ordered status and lock checks")


def thread_commands(folder):
    """Ordinary native commands select joined threads without changing pins."""
    import shutil
    cli = folder/"bin/c100"
    root = folder/"thread project"
    root.mkdir()
    entry, lib = root/"main.c100", root/"worker.c100"
    pins, out = root/"pins", root/"app"
    text = (BUILD.parent/"examples/parallel/batch.c100").read_text()
    worker, main = text[text.index("#pure"):].split("i32 main()")
    lib.write_text("module worker;\npub "+worker)
    entry.write_text("module app;\nimport worker;\ni32 main()"+main.replace(
        "add_five,", "worker.add_five,").replace("return 0;", "return 42;"))
    project = ["--project", root]
    file = [entry, "--root", root]
    locked = [*project, "--locked", pins]
    pinned = [*file, "--locked", pins/"main.c100.lock"]

    def invoke(*args, status=0):
        result = subprocess.run([cli,*args], cwd=root, capture_output=True, timeout=30)
        assert result.returncode==status, (args, result)
        if status==0:
            assert not result.stderr, result
        return result.stdout

    # Obtain a width from the installed library with no local copy.
    # The library sees a 3.5 CPU quota and a 6 CPU affinity mask.
    planned = root / "planned.c100"
    setup = """auto limits=workers.Limits{online:8,affinity:6,quota:350000,period:100000,
        unlimited:false,user:4,callers:1,serial:false};
    auto choice=workers.plan(input.len,8,limits);
    #check(choice.width==3 && choice.reason==workers.Reason.Quota);
    parallel_map(input,output,worker.add_five,choice.width);"""
    first = main.index("parallel_map(")
    tail = main.index(";",first)+1
    planned.write_text("module planned;import worker;import std.workers;i32 main()"+
                       main[:first]+setup+main[tail:])
    for flags in ([], ["--threads", "--opt", "0"], ["--threads", "--opt", "2"]):
        assert invoke("run",planned,"--root",root,*flags,"--print-result")==b"0\n"
    planned.unlink()
    invoke("lock", *project, "--entry", "-o", pins)
    for i, (source, options) in enumerate(((file, []), (pinned, []),
                                            (file, ["--print-result"]), (locked, ["--print-result"]))):
        printed = bool(options)
        invoke("build", *source, *options, "--threads", "--opt", str(2*(i%2)), "-o", out)
        # Inspect the actual generated executable independently of the
        # planner. No child process may stand in for a shared worker.
        cmd = [out]
        if shutil.which("strace"):
            trace = root/"trace"
            cmd = ["strace","-f","-qq","-e","trace=clone,fork,vfork","-o",trace,out]
        r = subprocess.run(cmd, capture_output=True, timeout=15)
        assert (r.returncode,r.stdout,r.stderr)==((0,b"42\n",b"") if printed else (42,b"",b"")), r
        if len(cmd)>1:
            calls=trace.read_text()
            assert calls.count("CLONE_THREAD")==3 and calls.count("CLONE_VM")==3, calls
            assert "fork(" not in calls, calls
    assert invoke("run", *project, "--threads", "--print-result")==b"42\n"
    assert invoke("run", *pinned, "--threads", status=42)==b""
    assert invoke("run", *locked, "--serial", "--print-result")==b"42\n"
    assert invoke("run", *file, "--serial", status=42)==b""
    invoke("build",*pinned,"--opt","2","--serial","-o",out)
    serial = subprocess.run([out],capture_output=True,timeout=15)
    assert (serial.returncode,serial.stdout,serial.stderr)==(42,b"",b""),serial
    invoke("build",*file,"--serial","--print-result","-o",out)
    assert subprocess.check_output([out],timeout=15)==b"42\n"

    out.write_bytes(b"previous")
    prior=lib.read_bytes()
    lib.write_bytes(prior+b" // stale")
    for target in (pinned,locked):
        assert not invoke("build",*target,"--threads","-o",out,status=1)
        assert not invoke("build",*target,"--serial","-o",out,status=1)
        assert not invoke("run",*target,"--threads","--print-result",status=1)
    lib.write_bytes(prior)
    for target in (file,project):
        for bad in (["--threads"],["--async","entry","--print-result"],["--linux-loopback"],
                    ["--cache",root/"cache","--cache",root/"cache"],["--c-api"],["--freestanding"],
                    ["--c-object",root/"app.o"]):
            assert not invoke("build",*target,"--threads",*bad,"-o",out,status=2)
        assert not invoke("check",*target,"--threads",status=2)
        # Live code is replaceable. No command may silently retain a
        # reusable worker entry from a generation that can be retired.
        for service, args in (("live",[]),("serve",["--session","forbidden"])):
            for selector in ("--threads","--serial"):
                assert not invoke(service,*target,*args,"--native","/llc","/ld",selector,status=2)
        for bad in (["--serial"],["--threads"],["--cache",root/"cache","--cache",root/"cache"],["--async","entry"]):
            assert not invoke("build",*target,"--serial",*bad,"-o",out,status=2)
    assert out.read_bytes()==b"previous" and not (root/"cache").exists()
    assert not list(root.glob(".c100.*"))
    assert invoke("run",*locked,"--print-result","--threads")==b"42\n"
    # Share one store across all worker profiles. The checked LLVM includes
    # the worker implementation, so changing just the selector must miss.
    import json
    cache = root / "cache"
    for opt in ("0", "2"):
        binaries = set()
        for selection in ([], ["--threads"], ["--serial"]):
            binary = None
            for expected, target in (("miss", file), ("hit", locked)):
                r = subprocess.run([cli, "build", *target, "--cache", cache,
                                    *selection, "--opt", opt, "--print-result", "-o", out],
                                   env=dict(os.environ, C100_REPORT_CACHE="1"), cwd=root,
                                   capture_output=True, timeout=60)
                assert r.returncode == 0 and not r.stdout, r
                assert json.loads(r.stderr) == {"schema": 1, "nativeCache": expected}, r
                if binary is None:
                    binary = out.read_bytes()
                    assert binary not in binaries
                    binaries.add(binary)
                    out.write_bytes(b"replace me")
                else:
                    assert out.read_bytes() == binary
            cmd = [out]
            if shutil.which("strace"):
                trace = root / "cached.trace"
                cmd = ["strace", "-f", "-qq", "-e", "trace=clone,fork,vfork", "-o", trace, out]
            assert subprocess.check_output(cmd, timeout=15) == b"42\n"
            if len(cmd) > 1:
                calls = trace.read_text()
                if selection == ["--threads"]:
                    assert calls.count("CLONE_THREAD") == 3 and calls.count("CLONE_VM") == 3, calls
                elif selection == ["--serial"]:
                    assert "clone(" not in calls and "fork(" not in calls, calls
                else:
                    assert "fork(" in calls and "CLONE_VM" not in calls, calls
            # A warm executable does not authorize stale source, even when
            # the edit would leave its LLVM and slot unchanged.
            lib.write_bytes(prior + b" // stale")
            try:
                for target in (pinned, locked):
                    assert not invoke("build", *target, *selection, "--opt", opt, "--print-result",
                                      "--cache", cache, "-o", out, status=1)
                    assert out.read_bytes() == binary
            finally:
                lib.write_bytes(prior)
    print("Threaded file and project commands preserve pinned graphs and reject mixed backends")


def async_thread_commands(folder):
    """Real suspended pairs in an import, including lock and launch review."""
    import shutil
    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(dir=folder, prefix="async team ") as where:
        root = Path(where)
        app = root / "project"
        app.mkdir()
        entry, lib = app/"main.c100", app/"cpu_await.c100"
        pins, pin, out = root/"pins", root/"file.lock", root/"app"
        helper, body = (BUILD.parent/"tests/parallel/cpu_await.c100").read_text().split("async i32 run()")
        lib.write_text(helper.replace("#effects", "pub #effects"))
        entry.write_text("module app; import cpu_await; async i32 run()"+
                         body.replace("solve(", "cpu_await.solve(")+"""
async i32 read_one() {
    match (await read_byte()) {
        None => { return 1; }
        Some(value) => { #check(value == 65); }
    }
    return await run();
}
""")
        project, file = ["--project", app], [entry, "--root", app]
        task = ["--threads", "--async", "run"]
        stdin = ["--async", "read_one", "--stdin", "--threads"]

        def call(*args, status=0, **extra):
            result = subprocess.run([cli,*args], cwd=root, input=b"A", capture_output=True,
                                    env=dict(os.environ, **extra), timeout=45)
            assert result.returncode == status and not result.stdout, (args, result)
            if status in (0,42):
                assert not result.stderr, result
            return result.stderr

        call("lock", *project, "--entry", *task, "-o", pins)
        call("lock", *project, "--entry", *task, "--verify", pins)
        call("lock", *file, *task, "-o", pin)
        project_pin = pins/"main.c100.lock"
        assert pin.read_bytes() == project_pin.read_bytes() and b"cpu_await" in pin.read_bytes()
        locked, pinned = [*project,"--locked",pins], [*file,"--locked",pin]
        for target, flags in ((project, task), (file, stdin), (locked, stdin), (pinned, task)):
            call("run", *target, *flags, "--opt", "0", status=42)
        for target, flags, opt in ((locked, task, "2"), (pinned, stdin, "0")):
            call("build", *target, *flags, "--opt", opt, "-o", out)
            cmd = [out]
            trace = root/"trace"
            if shutil.which("strace"):
                cmd = ["strace","-f","-qq","-e","trace=clone,fork,vfork","-o",trace,out]
            result = subprocess.run(cmd, input=b"A", capture_output=True, timeout=15)
            assert (result.returncode, result.stdout, result.stderr) == (42,b"",b""), result
            if len(cmd)>1:
                calls = trace.read_text()
                assert calls.count("CLONE_THREAD")==2 and "fork(" not in calls, calls

        # Build against the same graph by explicit pin and by private
        # snapshot. Replaying a recorded cancellation must re-run the
        # source's sentinel check without launching any helper threads.
        capture = ["--threads-record", "--async", "run"]
        replay = ["--threads-replay", "--async", "run"]
        call("build", *pinned, *capture, "-o", out)
        raw = subprocess.run([out], capture_output=True, timeout=15)
        assert raw.returncode == 42 and not raw.stderr and raw.stdout[48:56] == b"C10JOBS1", raw
        call("build", *file, *replay, "--opt", "2", "-o", out)
        cmd = [out]
        if shutil.which("strace"):
            cmd = ["strace", "-f", "-qq", "-e", "trace=clone,clone3,fork,vfork,poll,futex", "-o", trace, out]
        result = subprocess.run(cmd, input=raw.stdout, capture_output=True, timeout=15)
        assert (result.returncode, result.stdout, result.stderr) == (42,b"",b""), result
        if len(cmd)>1:
            assert not trace.read_bytes(), trace.read_text()

        def reject_trace(data):
            proc = subprocess.run([out], input=data, capture_output=True, timeout=15)
            assert (proc.returncode,proc.stdout,proc.stderr)==(101,b"",b"T0012 at [0,0)\n"), proc

        reject_trace(raw.stdout[:-1])
        prior = lib.read_bytes()
        lib.write_bytes(prior + b" // changed")
        previous = out.read_bytes()
        assert b"E0304" in call("build", *pinned, *replay, "-o", out, status=1, C100_LLC="/missing")
        assert out.read_bytes() == previous
        call("build", *file, *replay, "-o", out)
        reject_trace(raw.stdout)
        lib.write_bytes(prior)
        out.write_bytes(b"previous")
        for mode in (capture, replay):
            for bad in (["--cache",root/"cache"], ["--serial"], ["--threads"], ["--stdin"],
                        ["--print-result"], ["--input-hex","41"], ["--trace"], ["--input-file"],
                        ["--threads-record"], ["--threads-replay"], ["--require-cert","run","cert"]):
                call("build", *file, *mode, *bad, "-o", out, status=2)
            call("build", *file, mode[0], "-o", out, status=2)
            call("build", *project, *mode, "-o", out, status=2)
            call("lock", *file, *mode, "-o", out, status=2)
            call("run", *file, *mode, status=2)
            plain = root/"plain.c100"
            plain.write_text("module plain; async i32 run(){return 1;}")
            assert b"E0600" in call("build", plain, *mode, "-o", out, status=1)
        assert out.read_bytes() == b"previous"
        for target in (locked, pinned):
            assert b"E0600" in call("run", *target, "--async", "run", status=1)
            for bad in (["--cache",root/"cache"], ["--serial"], ["--print-result"],
                        ["--input-file"], ["--input-tcp"], ["--input-hex","aa"],
                        ["--require-cert","solve","cert"], ["--c-api"], ["--threads"]):
                call("build", *target, *task, *bad, "-o", out, status=2)
            call("run", *target, "--trace", *task, status=2)
        for flags in (["--threads"], ["--serial","--async","run"], [*task,"--stdin"]):
            call("lock", *file, *flags, "-o", out, status=2)
        for target in (file, [*project, "--entry"]):
            bad = root/"bad"
            assert b"E0400" in call("lock", *target, "--threads", "--async", "missing", "-o", bad, status=1)
            assert not bad.exists()
        assert out.read_bytes() == b"previous"
        lib.write_bytes(prior+b" // stale")
        assert b"E0304" in call("lock", *project, "--entry", *task, "--verify", pins, status=1)
        for target in (locked, pinned):
            assert b"E0304" in call("build", *target, *task, "-o", out, status=1, C100_LLC="/missing")
        lib.write_bytes(prior)
        # Race the final graph and source checks after a successful link.
        ld = root/"linker"
        ld.write_text('#!/bin/sh\nset -eu\n"$REAL_LD" "$@"\nprintf " " >> "$MUTATE"\n')
        ld.chmod(0o700)
        for target, path in ((file,lib), (project,lib), (locked,project_pin), (pinned,entry)):
            original = path.read_bytes()
            for verb, dest in (("run", []), ("build", ["-o",out])):
                call(verb, *target, *task, *dest, status=2, C100_LD=ld, MUTATE=path,
                     REAL_LD=shutil.which(os.environ.get("C100_LD","ld")))
                assert path.read_bytes() == original+b" " and out.read_bytes() == b"previous"
                path.write_bytes(original)
        for mode, path in ((capture, lib), (replay, pin), (replay, entry), (capture, out), (replay, root/"new")):
            original = path.read_bytes() if path.exists() else b""
            call("build", *pinned, *mode, "-o", path if not original else out, status=2,
                 C100_LD=ld, MUTATE=path, REAL_LD=shutil.which(os.environ.get("C100_LD","ld")))
            assert path.read_bytes() == original+b" "
            if original:
                path.write_bytes(original)
            assert out.read_bytes() == b"previous"
        assert not (root/"cache").exists() and not list(root.glob(".c100.*"))
    print("Async CPU joins held imports, lock receipts and publication through final review")


def locked_launch_edits(folder):
    """Never run or publish a stale locked file after link or proof review."""
    import shutil
    root = folder / "locked launches"
    tools, pins = root / "tools", root / "pins"
    tools.mkdir(parents=True)
    cli = folder/"bin/c100"
    entry, lib = root/"main.c100", root/"dep.c100"
    pin, cert, product = pins/"main.c100.lock", root/"mid.cert", root/"result"
    content = (BUILD.parent/"examples/midpoint.c100").read_text()
    entry.write_text(content.replace("module demo;", "module demo; import dep;").replace(
        "return 0;", "return dep.answer();"))
    lib.write_text("module dep;pub i32 answer(){return 42;}")
    project = ["--project", root]
    locked = [entry, "--locked", pin]
    guard = ["--require-cert", "midpoint", cert]
    subprocess.run([cli, "lock", *project, "--entry", "-o", pins], check=True, cwd=root)
    subprocess.run([cli, "prove", *locked, "--certify", "midpoint", "-o", cert], check=True, cwd=root)
    # Alter one input immediately after the real linker, or after the
    # last evidence read, past any earlier compiler or byte comparison.
    (tools/"ld").write_text("""#!/bin/sh
set -eu
"$REAL_LD" "$@"
if [ "$WHEN" = link ]; then printf ' ' >> "$CHANGE"; fi
""")
    (tools/"dd").write_text("""#!/bin/sh
set -eu
"$REAL_DD" "$@"
case "$WHEN:$2" in proof:of=*/guard.*.final) printf ' ' >> "$CHANGE" ;; esac
""")
    for wrapper in tools.iterdir():
        wrapper.chmod(0o700)
    env = dict(os.environ, PATH=str(tools)+os.pathsep+os.environ["PATH"], C100_LD=str(tools/"ld"),
               REAL_LD=shutil.which(os.environ.get("C100_LD", "ld")), REAL_DD=shutil.which("dd"))
    for operation in ("build", "run"):
        product.write_bytes(b"previous")
        output = ["-o", product] if operation=="build" else []
        for origin, phase, selected in (
                (locked, "link", (entry, pin, lib)),
                ([*locked, "--threads"], "link", (lib,)),
                ([*project, "--locked", pins, "--threads", *guard], "proof", (pin,)),
                ([*locked, *guard], "proof", (entry, pin, lib)),
                ([entry, *guard], "proof", (lib,)),
                ([*project, *guard], "proof", (entry, lib)),
                ([*project, "--locked", pins, *guard], "proof", (pin, lib))):
            args = [cli, operation, *origin, *output]
            if phase=="proof":
                args.append("--print-result")
            for path in selected:
                before = path.read_bytes()
                try:
                    p = subprocess.run(args, cwd=root, env=dict(env, WHEN=phase, CHANGE=str(path)),
                                       capture_output=True, timeout=30)
                    assert path.read_bytes()==before+b" ", (phase,path,p)
                    assert p.returncode==2 and not p.stdout and p.stderr, (phase,path,p)
                    assert product.read_bytes()==b"previous" and not list(root.glob(".c100.*"))
                finally:
                    path.write_bytes(before)
        for origin in (locked, [*project, "--locked", pins, *guard]):
            p = subprocess.run([cli, operation, *origin, "--print-result", *output],
                               env=dict(env, WHEN="normal"), cwd=root, capture_output=True, timeout=30)
            assert p.returncode==0 and not p.stderr, p
            if operation=="build":
                assert not p.stdout and subprocess.check_output([product])==b"42\n"
            else:
                assert p.stdout==b"42\n" and product.read_bytes()==b"previous"
    # Even a matching cached translation must pass the final proof and
    # pin checks. The wrappers see the same tool paths on both attempts.
    import json
    for target, mode, path in ((locked, "--serial", lib), ([*project, "--locked", pins], "--threads", pin)):
        args = [cli, "build", *target, mode, *guard, "--cache", root / mode, "-o", product]
        def cached(when):
            return subprocess.run(args, cwd=root, env=dict(env, WHEN=when, CHANGE=str(path),
                                  C100_REPORT_CACHE="1"), capture_output=True, timeout=60)
        first = cached("normal")
        assert first.returncode == 0 and json.loads(first.stderr)["nativeCache"] == "miss", first
        original = path.read_bytes()
        product.write_bytes(b"previous")
        try:
            stale = cached("proof")
            assert path.read_bytes() == original + b" " and stale.returncode == 2, stale
            assert not stale.stdout and product.read_bytes() == b"previous"
        finally:
            path.write_bytes(original)
        warm = cached("normal")
        assert warm.returncode == 0 and json.loads(warm.stderr)["nativeCache"] == "hit", warm
        assert subprocess.run([product], timeout=15).returncode == 42
    print("Locked executable builds and runs rejected late edits and recovered")


def native_publication_races(folder):
    import shutil
    import time
    root = folder/"native slot races"
    tools, cache, out = root/"tools", root/"cache", root/"app"
    tools.mkdir(parents=True)
    source, leaf = root/"main.c100", root/"leaf.c100"
    source.write_text("module app; import dep; i32 main(){return dep.answer()+0;}")
    (root/"dep.c100").write_text("module dep; import leaf; pub i32 answer(){return leaf.value();}")
    leaf.write_text("module leaf; pub i32 value(){return 42;}")
    ready, go = root/"ready", root/"go"
    command = [folder/"bin/c100", "build", "--project", root, "--cache", cache, "-o", out]
    env = dict(os.environ, PATH=str(tools)+os.pathsep+os.environ["PATH"],
               C100_LD=str(tools/"linker"), REAL_LD=shutil.which(os.environ.get("C100_LD","ld")),
               REAL_MV=shutil.which("mv"), REAL_DD=shutil.which("dd"), C100_REPORT_CACHE="")
    # Pause the actual linker while a separate writer changes the
    # filesystem after lookup, without participating in the cache flock.
    (tools/"linker").write_text("""#!/bin/sh
set -eu
if [ "$FAULT" = wait ]; then
    : > ready
    n=0
    while [ ! -e go ]; do
        [ "$n" -lt 3000 ] || exit 42
        n=$((n+1))
        sleep 0.01
    done
fi
exec "$REAL_LD" "$@"
""")
    # Change the cache again after the output rename, or at the actual
    # cache rename after the final check. Never replace a competing file.
    (tools/"mv").write_text("""#!/bin/sh
set -eu
case "$4" in
    */app)
        "$REAL_MV" "$@"
        case $FAULT in
            late) printf winner > "$SLOT" ;;
            damage) for file in cache/.c100.*/record; do printf x >> "$file"; done ;;
        esac
        exit 0 ;;
    */c100-native-*)
        if [ "$FAULT" = commit ]; then printf winner > "$4"; fi ;;
esac
exec "$REAL_MV" "$@"
""")
    (tools/"dd").write_text("""#!/bin/sh
set -eu
"$REAL_DD" "$@"
case "$FAULT:$1" in
    hit_input:if=*/observed|miss_input:if=*/record)
        : > ready
        n=0
        while [ ! -e go ]; do
            [ "$n" -lt 3000 ] || exit 42
            n=$((n+1))
            sleep 0.01
        done ;;
esac
case "$1" in
    if=*/c100-native-*) if [ "$FAULT" = hit ]; then printf winner > "$SLOT"; fi ;;
    if=*/record)
        case $FAULT in
            truncate) printf x ;;
            hardlink) ln "${1#if=}" duplicate ;;
        esac ;;
esac
""")
    for path in tools.iterdir():
        path.chmod(0o700)
    def run(fault,status=0):
        result = subprocess.run(command,cwd=root,capture_output=True,timeout=60,env=dict(env,FAULT=fault))
        assert result.returncode==status and not result.stdout,(fault,result)
        assert not list(root.rglob(".c100.*"))
        return result.stderr
    assert not run("initial")
    slot, = cache.iterdir()
    env.update(SLOT=str(slot))
    out.write_bytes(b"previous")
    # Hold the final review open after the entry and pin byte checks.
    # Neither an old hit nor a newly linked record may escape after
    # the caller edits those original files during the review.
    pins = root/"pins"
    subprocess.run([command[0],"lock","--project",root,"--entry","-o",pins],
                   cwd=root,check=True,timeout=30)
    pin = pins/"main.c100.lock"
    file_build = [command[0], "build", source, "--cache", cache, "-o", out]
    saved_slot = root/"saved slot"
    original = slot.read_bytes()
    for fault in ("hit_input","miss_input"):
        if fault=="miss_input":
            slot.rename(saved_slot)
        # Exercise the command's private dependency lock too. A stale
        # executable or record must never escape on either review path.
        for args, path in [([*command, "--locked", pins], p) for p in (source, pin, leaf)] + [
                ([*file_build, "--locked", pin], p) for p in (source, pin, leaf)] + [
                (command, leaf), (file_build, leaf)]:
            before = path.read_bytes()
            with subprocess.Popen(args, cwd=root,stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE,env=dict(env,FAULT=fault)) as proc:
                try:
                    deadline = time.monotonic()+25
                    while not ready.exists() and proc.poll() is None and time.monotonic()<deadline:
                        time.sleep(.01)
                    assert ready.is_file(),(fault,path)
                    if path == pin:
                        path.write_bytes(before+b" ")
                    else:
                        stamp = path.stat()
                        path.write_bytes(before.replace(b"42", b"43").replace(b"+0", b"+1"))
                        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                finally:
                    go.touch()
                    stdout,stderr = proc.communicate(timeout=30)
                message = b"project input, destination or compiler changed"
                if path == leaf:
                    message = b"invalid final native graph check"
                elif "--project" not in args:
                    message = b"source changed" if path == source else b"lock changed"
                assert proc.returncode==2 and not stdout and message in stderr, (fault,args,path,stderr)
            assert out.read_bytes()==b"previous" and not list(root.rglob(".c100.*"))
            if fault=="hit_input":
                assert list(cache.iterdir())==[slot] and slot.read_bytes()==original
            else:
                assert not list(cache.iterdir())
            path.write_bytes(before)
            ready.unlink()
            go.unlink()
    saved_slot.rename(slot)
    assert not run("recovered") and subprocess.run([out],timeout=10).returncode==42
    out.write_bytes(b"previous")
    assert b"changed before publication" in run("hit",2)
    assert out.read_bytes()==b"previous" and slot.read_bytes()==b"winner"
    for conflict in ("absent","replaced","symlink","directory"):
        slot.unlink()
        if conflict!="absent":
            slot.write_bytes(b"stale")
        with subprocess.Popen(command,cwd=root,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=dict(env,FAULT="wait")) as proc:
            try:
                deadline = time.monotonic()+25
                while not ready.exists() and proc.poll() is None and time.monotonic()<deadline:
                    time.sleep(.01)
                assert ready.is_file(),conflict
                if conflict=="directory":
                    cache.rename(root/"old")
                    shutil.copytree(root/"old",cache)
                if conflict=="replaced":
                    slot.rename(root/"old slot")
                if conflict=="symlink":
                    # Same underlying inode and unchanged slot. The cache
                    # name itself became indirect after the initial probe.
                    cache.rename(root/"held")
                    cache.symlink_to(root/"held",target_is_directory=True)
                else:
                    slot.write_bytes(b"winner")
            finally:
                go.touch()
                stdout,stderr = proc.communicate(timeout=30)
            assert proc.returncode==2 and not stdout and b"changed before publication" in stderr,(conflict,stderr)
        if conflict=="symlink":
            assert cache.is_symlink() and slot.read_bytes()==b"stale"
            cache.unlink()
            (root/"held").rename(cache)
        else:
            assert slot.read_bytes()==b"winner"
        assert out.read_bytes()==b"previous" and not list(root.rglob(".c100.*"))
        ready.unlink()
        go.unlink()
    slot.unlink()
    for fault in ("truncate","hardlink"):
        assert b"changed before publication" in run(fault,2)
        assert out.read_bytes()==b"previous" and not slot.exists()
    (root/"duplicate").unlink()
    for fault in ("late","commit","damage"):
        assert b"cannot update native cache" in run(fault)
        assert subprocess.run([out],timeout=10).returncode==42
        if fault=="damage":
            assert not slot.exists()
        else:
            assert slot.read_bytes()==b"winner"
            slot.unlink()
    assert not run("retry") and slot.is_file()
    assert not run("reuse")
    print("Native cache races preserved competing slots and respected the executable commit point")


def native_cache(folder):
    from concurrent.futures import ThreadPoolExecutor
    import json
    import shutil

    cli = folder/"bin/c100"
    root = folder/"cache project"
    root.mkdir()
    cache = root/"cache with $spaces"
    src = root/"main.c100"
    dep = root/"number.c100"
    out = root/"app"
    pin = root/"entry.lock"
    source = "module demo;import number;i32 main(){return number.value();}"
    value = "module number;pub i32 value(){return 42;}"
    src.write_text(source)
    dep.write_text(value)
    log = root/"backend.log"
    wrapper = root/"code generator"
    llc = shutil.which(os.environ.get("C100_LLC", "llc"))
    assert llc
    wrapper.write_text("""#!/bin/sh
set -eu
if [ "$1" != --version ]; then
    echo compile >> backend.log
    case ${MODE-} in
        fail) exit 42 ;;
        change) echo ' ' >> number.c100 ;;
        tool) touch "$0" ;;
    esac
fi
exec "$REAL_LLC" "$@"
""")
    wrapper.chmod(0o700)
    env = dict(os.environ, REAL_LLC=llc, C100_LLC=str(wrapper),
               C100_OPT="off", C100_REPORT_CACHE="1")

    def invoke(*args, status=0, **changes):
        result = subprocess.run([cli, *args], cwd=root, capture_output=True, timeout=60,
                                env=dict(env, **changes))
        assert result.returncode == status, (args, result)
        return result

    def build(expected, *flags, output=out, entry=(src,), **changes):
        result = invoke("build", *entry, "--cache", cache, "-o", output, *flags, **changes)
        assert not result.stdout and json.loads(result.stderr) == {"schema":1,"nativeCache":expected}
        return output.read_bytes()

    invoke("lock", src, "-o", pin)
    original = build("miss")
    record, = cache.iterdir()
    saved = record.read_bytes()
    native_records(folder/"bin/c100-plan",record,original)
    native_publication(folder/"bin/c100-plan",record,original)
    assert record.stat().st_mode & 0o777 == 0o600
    assert out.stat().st_ino != record.stat().st_ino
    out.write_bytes(b"edited")
    assert build("hit", "--locked", pin, MODE="fail") == original
    assert build("hit", entry=("--project", root), MODE="fail") == original
    assert subprocess.run([out], timeout=10).returncode == 42
    assert log.read_text().splitlines() == ["compile"]
    # A malformed or failed metadata probe cannot be accepted as mode
    # 0700. Shell command substitution formerly stripped the embedded NUL.
    stat = root/"stat"
    stat.write_text(r"""#!/bin/sh
if [ "$2" = '%u:%a' ]; then
    case "$MODE" in
        nul) printf '%s:7\00000\n' "$(id -u)" ;;
        failed) printf '%s:700\n' "$(id -u)"; exit 1 ;;
    esac
    case "$MODE" in nul|failed) exit 0 ;; esac
fi
if [ "$1" = '--printf=%n\0%u %d %i %f %h %s %.9Y %.9Z\n' ]; then
    case "$MODE" in
        swapped_cache) exec "$REAL_STAT" "$1" -- "$4" "$3" "$5" ;;
        failed_cache) "$REAL_STAT" "$@"; exit 1 ;;
        short_cache) exec "$REAL_STAT" "$1" -- "$3" "$4" ;;
        late_cache)
            if [ -e "$SEEN" ]; then "$REAL_STAT" "$@"; exit 1; fi
            : > "$SEEN" ;;
    esac
fi
if [ "$1" = -L ] && [ "$#" -ge 8 ]; then
    case "$MODE" in
        empty_tools) exit 0 ;;
        partial_tools) exec "$REAL_STAT" "$1" "$2" -- "$4" ;;
        swapped_tools) exec "$REAL_STAT" "$1" "$2" -- "$5" "$4" "$6" "$7" "$8" ;;
        nul_tools) printf '\000' ;;
        failed_tools) "$REAL_STAT" "$@"; exit 1 ;;
        late_tools)
            if [ -f "$SEEN" ]; then exit 0; fi
            : > "$SEEN" ;;
    esac
fi
exec "$REAL_STAT" "$@"
""")
    stat.chmod(0o700)
    for mode in ("nul", "failed"):
        p = invoke("build", "--project", root, "--cache", cache, "-o", out,
                   PATH=str(root)+os.pathsep+os.environ["PATH"], REAL_STAT=shutil.which("stat"),
                   MODE=mode, status=2)
        assert b"expected a private cache" in p.stderr and not p.stdout
        assert out.read_bytes() == original and record.read_bytes() == saved
    inject = dict(PATH=str(root)+os.pathsep+os.environ["PATH"], REAL_STAT=shutil.which("stat"))
    # A silent, failed or false size report cannot reach a backend.
    # Keep the original tool identities intact for subsequent hit tests.
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        tools = shutil.copytree(cli.parent, Path(tmp)/"bin")
        planner = tools/"c100-plan"
        planner.rename(planner.with_suffix(".original"))
        planner.write_text("""#!/bin/sh
if [ "${1-}" = --check-json ] && [ "${2-}" = K ]; then
    printf '%s' "$SIZE"
    exit "$RESULT"
fi
exec "${0%/*}/c100-plan.original" "$@"
""")
        planner.chmod(0o700)
        for size,result in (("",0), ("W",0), ("K1",0), ("K999999",0), ("B",1)):
            p = subprocess.run([tools/"c100", "build", src, "--cache", cache, "-o", out],
                               cwd=root, capture_output=True, timeout=60,
                               env=dict(env, SIZE=size, RESULT=str(result)))
            assert p.returncode==2 and (b"cache key" in p.stderr or b"cannot read build inputs" in p.stderr), p
            assert p.stderr and not p.stdout and log.read_text().splitlines()==["compile"]
            assert out.read_bytes()==original and list(cache.iterdir())==[record]
            assert record.read_bytes()==saved and not list(root.glob(".c100.*"))
    for mode in ("empty_tools", "partial_tools", "swapped_tools", "nul_tools", "failed_tools"):
        p = invoke("build", "--project", root, "--cache", cache, "-o", out,
                   **inject, MODE=mode, status=2)
        assert b"cannot identify build tools" in p.stderr and not p.stdout
        assert out.read_bytes()==original and list(cache.iterdir())==[record]
        assert record.read_bytes()==saved and not list(root.glob(".c100.*"))
    link = root/"second link"
    os.link(record, link)
    invoke("build", src, "--cache", cache, "-o", out, status=2)
    assert out.read_bytes() == original and link.read_bytes() == saved
    link.unlink()
    assert log.read_text().splitlines() == ["compile"]
    # Either half can exceed the cache budget independently. Both builds
    # still produce a working executable without replacing any cache slot.
    padded = root/"large linker"
    padded.write_text("""#!/bin/sh
set -eu
"$REAL_LD" "$@"
while [ "$1" != -o ]; do shift; done
dd if=/dev/zero bs=512001 count=1 status=none >> "$2"
""")
    padded.chmod(0o700)
    image = build("bypass", C100_LD=str(padded), REAL_LD=shutil.which(os.environ.get("C100_LD","ld")))
    assert len(image)>512000 and subprocess.run([out], timeout=10).returncode == 42
    dep.write_text(value+"".join(f"i32 fn{i}(i32 x){{return x+{i};}}" for i in range(1100)))
    image = build("bypass", entry=("--project", root))
    assert len(image)<512000 and subprocess.run([out], timeout=10).returncode == 42
    dep.write_text(value)
    assert list(cache.iterdir()) == [record] and record.read_bytes() == saved
    assert build("miss", "--opt", "2") != b""
    build("hit", "--opt", "2", MODE="fail")
    build("miss", "--print-result")
    assert subprocess.check_output([out], timeout=10) == b"42\n"
    build("miss", C100_CACHE_TOOLCHAIN="different")
    assert build("hit") == original

    # Damage either image, the stored key, and the framing independently.
    for data in (saved[:-1], saved+b"x", b"x"*1536011,
                 saved[:25]+bytes([saved[25]^1])+saved[26:],
                 saved[:-1]+bytes([saved[-1]^1])):
        record.write_bytes(data)
        assert build("miss") == original and record.read_bytes() == saved
    dep.write_text(value.replace("42","43"))
    invoke("build", src, "--locked", pin, "--cache", cache, "-o", out, status=1)
    invoke("build", src, "--cache", cache, "-o", out, MODE="fail", status=2)
    assert out.read_bytes() == original and record.read_bytes() == saved
    build("miss")
    assert subprocess.run([out], timeout=10).returncode == 43
    # A valid executable from another key in this slot must still miss.
    other = next(p for p in cache.iterdir() if p.read_bytes().endswith(out.read_bytes()))
    record.write_bytes(other.read_bytes())
    dep.write_text(value)
    assert build("miss") == original
    src.write_text(source.replace("number.value()", "missing()"))
    invoke("build", src, "--cache", cache, "-o", out, status=1)
    src.write_text(source)
    for mode in ("change", "tool"):
        invoke("build", src, "--cache", cache, "-o", out, MODE=mode,
               C100_CACHE_TOOLCHAIN=mode, status=(1 if mode=="change" else 2))
        assert out.read_bytes() == original
        dep.write_text(value)
    build("miss")  # touching the backend invalidates the old identity
    alias = root/"alias"
    alias.symlink_to(cache, target_is_directory=True)
    for destination, location in ((out,alias),(cache/"unsafe",cache)):
        invoke("build", src, "--cache", location, "-o", destination, status=2)
    cache.chmod(0o755)
    invoke("build", src, "--cache", cache, "-o", out, status=2)
    cache.chmod(0o700)
    for extra in (("--cache", cache), ("--async", "run"), ("--freestanding",),
                  ("--c-api",), ("--c-imports",src), ("--linux-loopback",)):
        invoke("build", src, "--cache", cache, "-o", out, *extra, status=2)
    invoke("run", src, "--cache", cache, status=2)
    assert out.read_bytes() == original

    # Losing the final probe must cancel both a cache hit and a miss.
    build("miss", entry=("--project", root), **inject, MODE="normal", C100_CACHE_TOOLCHAIN="")
    snapshot = {p:p.read_bytes() for p in cache.iterdir()}
    assert b"c100-direct-v2 " in saved
    # The cache key includes PATH. Target the warm entry created
    # with the stat wrapper installed and distrust either observation.
    for mode in ("swapped_cache","failed_cache","short_cache","late_cache"):
        before = log.read_bytes()
        out.write_bytes(b"unchanged")
        p = invoke("build", "--project", root, "--cache", cache, "-o", out, **inject,
                   MODE=mode, SEEN=str(root/"probe"), C100_CACHE_TOOLCHAIN="", status=2)
        reason = b"changed before publication" if mode=="late_cache" else b"unsafe native cache entry"
        assert reason in p.stderr and not p.stdout, p
        assert out.read_bytes()==b"unchanged" and {p:p.read_bytes() for p in cache.iterdir()}==snapshot
        assert log.read_bytes()==before and not list(root.glob(".c100.*"))
    for label in ("", "fresh"):
        seen = root/"seen"
        before = log.read_bytes()
        out.write_bytes(b"unchanged")
        p = invoke("build", "--project", root, "--cache", cache, "-o", out,
                   **inject, MODE="late_tools", SEEN=str(seen), C100_CACHE_TOOLCHAIN=label, status=2)
        assert b"build tools changed" in p.stderr and not p.stdout and seen.exists()
        assert log.read_bytes()==before+(b"compile\n" if label else b"")
        assert out.read_bytes()==b"unchanged" and {p:p.read_bytes() for p in cache.iterdir()}==snapshot
        assert not list(root.glob(".c100.*"))
        seen.unlink()

    # Independent processes serialize the first compilation. No outputs
    # share an inode, including after user edits and failed cache reads.
    def race(n):
        result = invoke("build", src, "--cache", cache, "-o", root/str(n),
                        C100_CACHE_TOOLCHAIN="parallel")
        return json.loads(result.stderr)["nativeCache"]
    log.write_text("")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(race, range(6)))
    assert results.count("miss")==1 and results.count("hit")==5, results
    assert log.read_text().splitlines()==["compile"]
    assert all((root/str(i)).read_bytes()==original for i in range(6))
    assert len({(root/str(i)).stat().st_ino for i in range(6)})==6
    assert not list(cache.glob(".c100.*")) and not list(root.glob(".c100.*"))
    print("Standalone native cache passed hits, corruption, dependency edits, rollback and concurrent publication")


def source_limits(folder):
    cli = folder / "bin/c100"
    planner = folder / "bin/c100-plan"
    # ABI preflight counts embedded NULs. Empty source diagnostics
    # remain with the compiler. Headers and binary adapters must exist.
    for kind, limit in (("S", 4194304), ("A", 8388608), ("H", 8388608)):
        for n in (0, 1, limit, limit+1):
            ok = n<=limit and (n>0 or kind=="S")
            p = subprocess.run([planner, "--scan-graph", kind], input=b"\0"*n,
                               env={"PATH":""}, capture_output=True, timeout=20)
            assert p.returncode == (0 if ok else 2) and not p.stderr, (kind,n,p)
            assert p.stdout == ((kind+"+").encode() if ok else b"")
    for args in [(), ("Z",), ("SA",), ("S","A")]:
        p = subprocess.run([planner, "--scan-graph", *args], input=b"raw",
                           env={"PATH":""}, capture_output=True, timeout=10)
        assert p.returncode == 2 and not p.stdout
    with tempfile.TemporaryDirectory(dir=folder) as name:
        src = Path(name) / "big.c100"
        good = b"module app; i32 main(){return 42;}".rjust(4194304)
        out = Path(name) / "previous"
        out.write_bytes(b"previous")

        def check(*args, status=0):
            p = subprocess.run([cli, *args], cwd=name, env={"PATH": ""}, capture_output=True, timeout=30)
            assert p.returncode == status and not p.stdout, (args, p)

        src.write_bytes(good)
        check("check", src)
        src.write_bytes(good+b" ")
        check("check", src, status=2)
        check("build", src, "-o", out, status=2)
        assert out.read_bytes() == b"previous"


def installed_commands(folder):
    import json

    cli = folder / "bin/c100"
    # The default suite belongs to this installation. A lookalike in
    # the caller's directory must never select an alternate manifest.
    cwd = folder / "project with tests"
    (cwd / "tests").mkdir(parents=True)
    (cwd / "tests/manifest.json").write_text("invalid")

    def run(*flags, status=0, **env):
        result = subprocess.run([cli, "test", *flags], cwd=cwd, capture_output=True,
                                env={**os.environ, **env}, timeout=60)
        assert result.returncode == status, (flags, result)
        assert not list(cwd.glob(".c100.*"))
        if status == 2:
            assert not result.stdout and result.stderr, result
        return result

    for flags in [(), ("--opt", "0"), ("--opt", "2"), ("--all-backends",)]:
        assert run(*flags).stdout == b"26 cases, 0 failures\n"
    assert run(C100_LLC="/missing", C100_LD="/missing").stdout == b"26 cases, 0 failures\n"
    run("--opt", "0", status=2, C100_LLC="/missing")
    for flags in (("--lint", "--lint"), ("--lint", "--opt", "0"), ("--opt", "2", "--lint"),
                  ("--lint", "file.c100"), ("--lint", "--manifest", "manifest.json"),
                  ("--all-backends", "--lint"), ("--lint", "--all-backends"),
                  ("--opt", "2", "--all-backends"), ("--all-backends", "--opt", "0"),
                  ("--all-backends", "--all-backends")):
        run(*flags, status=2)
    for flags in (("--opt",), ("--opt", "1"), ("--opt", "2", "--opt", "0"),
                  ("--root", "."), ("--opt", "0", "--"), ("--manifest",)):
        run(*flags, status=2)

    suite = folder / "tests"
    manifest = suite / "manifest.json"
    cases = suite / "cases"
    zero = cases / "zero.c100"
    original = manifest.read_bytes()
    entries = json.loads(original)
    assert entries[0]["file"] == "cases/zero.c100"
    entries[0]["expect"] = 1
    manifest.write_text(json.dumps(entries))
    # Lint accepts a legal expectation without executing the program.
    assert run("--lint").stdout == b"Linted 26 cases, 0 failures\n"
    failed = run(status=1)
    assert failed.stdout == b"26 cases, 1 failures\n" and failed.stderr == b"FAIL cases/zero.c100\n"
    manifest.write_bytes(original)

    engine = folder / "bin/c100-ir"
    backup = engine.with_suffix(".saved")
    engine.rename(backup)
    try:
        engine.write_text("#!/bin/sh\necho launched > engine-launched\nexit 2\n")
        engine.chmod(0o700)
        assert run("--lint", C100_LLC="/missing", C100_LD="/missing").stdout == b"Linted 26 cases, 0 failures\n"
        for item in (suite, cases, zero, manifest):
            moved = folder / "saved"
            item.rename(moved)
            run(status=2)
            item.symlink_to(moved)
            run("--lint", status=2)
            run(status=2)
            item.unlink()
            moved.rename(item)
        for name in ("extra.c100", ".hidden.c100"):
            extra = cases / name
            extra.write_bytes(zero.read_bytes())
            run(status=2)
            extra.unlink()
        zero.rename(moved)
        manifest.write_text(json.dumps(entries[1:]))
        run(status=2)  # Removing both a file and its expectation must fail.
        moved.rename(zero)
        # Changing one name in both inventories preserves the count but
        # cannot stand in for an installed acceptance case.
        substitute = cases/"replacement.c100"
        zero.rename(substitute)
        entries[0] = {"file":"cases/replacement.c100", "expect":0}
        manifest.write_text(json.dumps(entries))
        run(status=2)
        run("--lint", status=2)
        run("--all-backends", status=2)
        substitute.rename(zero)
        manifest.write_text("not JSON")
        run(status=2)
        manifest.write_bytes(original)
        assert not (cwd / "engine-launched").exists()
    finally:
        backup.replace(engine)
    print("Installed corpus passed all backend modes, unrelated working directory and preflight rejection")


def manifest_lint(folder):
    """Share the hosted lint corpus, using an explicit three-case inventory."""
    import shutil
    from test_accept import CASES, invalid, manifest

    cli = folder / "bin/c100"
    root = folder / "lint suite"
    cases = root / "tests/cases"
    cases.mkdir(parents=True)
    for entry in CASES:
        shutil.copy2(BUILD.parent / "tests" / entry["file"], cases)
    manifest(root, CASES)

    def run(root, env, *args, status=0, summary=None):
        result = subprocess.run([cli, "test", "--manifest", root / "tests/manifest.json", *args],
                                env=env, cwd=folder, text=True, capture_output=True, timeout=10)
        assert result.returncode == status, (args, status, result)
        if summary:
            assert result.stdout == summary + "\n", result
        else:
            assert not result.stdout and result.stderr, result

    invalid(root, dict(os.environ, C100_LLC="/missing", C100_LD="/missing"), run)


def manifest_commands(folder):
    cli = folder / "bin/c100"
    base = folder / "suite $data"
    cases = base / "cases"
    cases.mkdir(parents=True)
    manifest = base / "tests.json"
    fixture = cases / "one case.c100"
    entry = '{"expect":101,"file":"cases/one case.c100"}'
    valid = '[' + entry + ']'

    def run(status, *flags, path=manifest, **env):
        result = subprocess.run([cli, 'test', '--manifest', path, *flags], cwd=folder,
                                capture_output=True, env={**os.environ, **env}, timeout=60)
        assert result.returncode == status, (flags, result)
        return result

    def single():
        fixture.write_bytes(b'module answer; i32 main(){ return 101; }\n')
        manifest.write_text(valid)

    single()
    for flags in [(), ('--opt', '0'), ('--opt', '2')]:
        assert run(0, *flags).stdout == b'1 cases, 0 failures\n'
        assert run(0, *flags, path=BUILD.parent/'tests/manifest.json').stdout == b'26 cases, 0 failures\n'
    # The two executables are independent even when the second linker
    # claims success without writing anything. Edits between lanes must
    # suppress a summary, including a change to only the expectation.
    wrapper = folder/"matrix linker"
    log = folder/"matrix links"
    wrapper.write_text("""#!/bin/sh
set -eu
if [ -s "$LOG" ] && [ "$ACTION" = omit ]; then exit 0; fi
"$REAL" "$@"
if [ ! -s "$LOG" ] && [ "$ACTION" = edit ]; then printf " " >> "$EDIT"; fi
echo linked >> "$LOG"
""")
    wrapper.chmod(0o700)
    for mode, target in (("omit",fixture), ("edit",fixture), ("edit",manifest), ("ok",fixture)):
        log.write_bytes(b"")
        single()
        result = run(0 if mode == "ok" else 2, "--all-backends", C100_LD=wrapper,
                     ACTION=mode, EDIT=target, LOG=log, REAL=os.environ.get("C100_LD", "ld"))
        assert log.read_text().splitlines() == ["linked"]*(1 if mode == "omit" else 2)
        if mode == "ok":
            assert result.stdout == b"1 cases, 0 failures\n"
        else:
            assert not result.stdout and result.stderr
    # Check the two actual llc calls, independent of the receipt tags.
    wrapper.write_text("""#!/bin/sh
set -eu
if [ "$1" = -filetype=obj ]; then echo "$2" >> "$LOG"; fi
exec "$REAL" "$@"
""")
    log.write_bytes(b"")
    passed = run(0, "--all-backends", C100_LLC=wrapper, C100_OPT="off",
                 LOG=log, REAL=os.environ.get("C100_LLC", "llc"))
    assert passed.stdout == b"1 cases, 0 failures\n" and log.read_bytes() == b"-O=0\n-O=2\n"
    # Automatic sibling discovery must leave the current fixture name intact.
    assert run(0, "--opt", "2", C100_OPT="").stdout == b"1 cases, 0 failures\n"
    run(2, '--opt', '1')
    run(2, '--opt', '0', C100_LLC='/missing-llc')
    for wrong in ['102', '"T0001"', '"E1000"']:
        manifest.write_text(valid.replace("101", wrong))
        result = run(1, '--opt', '0')
        assert result.stdout == b'1 cases, 1 failures\n' and b'FAIL cases/one case.c100' in result.stderr
    # During preflight even a correct first fixture must never be run.
    engine = folder / "bin/c100-ir"
    backup = engine.with_suffix(".saved")
    engine.rename(backup)
    try:
        engine.write_text("#!/bin/sh\necho bad > engine-launched\nexit 2\n")
        engine.chmod(0o700)
        assert run(0, "--lint").stdout == b"Linted 1 cases, 0 failures\n"
        for more in (("--lint", "--lint"), ("--lint", "--opt", "0"), ("--opt", "2", "--lint"),
                     ("--lint", "--all-backends"), ("--all-backends", "--opt", "0"),
                     ("--all-backends", "--all-backends"), ("--opt", "2", "--all-backends")):
            run(2, *more)
        for invalid in [
            '[]', '[{},]', valid+'x', valid.replace('101','256'), valid.replace('101', '01'),
            valid.replace('101','"T123"'), valid.replace('101','101,"expect":101'),
            valid.replace('101','101,"other":true'), '['+entry+','+entry+']',
            valid.replace('one case','../one'), valid.replace('one case',r'one\u0020case'),
            valid.replace('cases/', '/cases/'), valid.replace('cases/', 'cases//'),
            valid+' '*1048576, valid.replace('one case', 'missing'),
        ]:
            manifest.write_text(invalid)
            run(2, "--lint")
            run(2)
        single()
        extra = cases / ".hidden.c100"
        extra.write_bytes(fixture.read_bytes())
        run(2)
        fixture.unlink()
        fixture.symlink_to(extra)
        run(2)
        fixture.unlink()
        single()
        manifest.write_text('['+entry+','+entry.replace('one case', '.hidden')+']')
        for bad in [b'', b' \t\n', b'bad\x00', b'\xed\xa0\x80', b'\xff', b'\xe2', b'x'*4194305]:
            extra.write_bytes(bad)
            run(2, "--lint")
            run(2)
        assert not (folder / "engine-launched").exists()
    finally:
        backup.replace(engine)
    # An edit during execution cannot publish an earlier fixture, a
    # different manifest or a now-incomplete directory as a passing run.
    extra.unlink()
    single()
    engine.rename(backup)
    try:
        engine.write_text('#!/bin/sh\nprintf " " >> "$CHANGE"\nprintf "101\\n"\n')
        engine.chmod(0o700)
        for path in (manifest, fixture, extra):
            result = run(2, CHANGE=str(path))
            assert not result.stdout and result.stderr
            if path == extra:
                extra.unlink()
            single()
        engine.write_text('#!/bin/sh\nexit 0\n')
        assert not run(2).stdout
    finally:
        backup.replace(engine)

    # Translation is still compared on rejection fixtures. Even if the
    # compiler accepts one, no code generator, linker or program may run.
    backend = folder / "denied backend"
    backend.write_text("#!/bin/sh\n: > backend-started\nexit 2\n")
    backend.chmod(0o700)
    blocked = dict(C100_LLC=backend, C100_LD=backend, C100_OPT=backend)
    engine.rename(backup)
    try:
        engine.write_text("""#!/bin/sh
if [ "$1" = --test-print-result ]; then
    case "$TRANSLATION" in
        warn) printf 'diagnostic\\n' >&2 ;;
        large) dd if=/dev/zero bs=1048576 count=5 2>/dev/null; exit 0 ;;
        mixed) printf 'partial IR'; printf 'E0001 at [0,1)\\n' >&2; exit 1 ;;
        empty) exit 0 ;;
        failed) exit 2 ;;
    esac
fi
exec "${0%/*}/c100-ir.saved" "$@"
""")
        engine.chmod(0o700)
        for options in (("--opt", "0"), ("--opt", "2"), ("--all-backends",)):
            for mode, expected in (("ok",1), ("warn",1), ("mixed",1), ("large",1), ("empty",2), ("failed",2)):
                single()
                if mode in ("ok", "large"):
                    manifest.write_text(valid.replace("101", '"E1000"'))
                result = run(expected, *options, TRANSLATION=mode, **blocked)
                assert not (folder / "backend-started").exists()
                if expected == 1:
                    assert result.stdout == b"1 cases, 1 failures\n"
                    assert result.stderr == b"FAIL cases/one case.c100\n"
                else:
                    assert not result.stdout and result.stderr
    finally:
        backup.replace(engine)
    single()

    # Even if a verdict worker exits successfully, it must have produced
    # its own complete record. Silently dropping a row cannot shrink the
    # suite. The final planner must not print any partial summary.
    planner = cli.with_name("c100-plan")
    actual = planner.with_suffix(".saved")
    planner.rename(actual)
    try:
        # A successful but silent validator must not authorize lint or
        # interpreter execution. A short plan must fail before the first VM.
        engine.rename(backup)
        try:
            engine.write_text("#!/bin/sh\n: > engine-launched\nexit 2\n")
            engine.chmod(0o700)
            planner.write_text("""#!/bin/sh
if [ "${1-}" = --format-map ]; then printf '%s' "$RECEIPT"; exit 0; fi
exec "${0%/*}/c100-plan.saved" "$@"
""")
            planner.chmod(0o700)
            size = str(fixture.stat().st_size)
            for receipt in ("", size, "0+", size + "++", size + "+extra"):
                for options in ((), ("--lint",)):
                    assert not run(2, *options, RECEIPT=receipt).stdout
            # An independent pre-copy measurement must agree with the
            # parser for the manifest and the validator for each fixture.
            planner.write_text("""#!/bin/sh
if [ "${1-}" = --editor-buffer ]; then
    if [ "$MEASURE" = manifest ] || [ -e measured ]; then
        printf '%s' "$SIZE"
        exit 0
    fi
    : > measured
fi
exec "${0%/*}/c100-plan.saved" "$@"
""")
            for measured in ("manifest", "fixture"):
                for value in ("", "0", "1", "+1", "4194305", size + "x"):
                    for options in ((), ("--lint",)):
                        assert not run(2, *options, MEASURE=measured, SIZE=value).stdout
                        (folder/"measured").unlink(missing_ok=True)
            planner.write_text("""#!/bin/sh
if [ "${1-}" = --project-locked ]; then printf '%s' "$PLAN"; exit 0; fi
exec "${0%/*}/c100-plan.saved" "$@"
""")
            first = "101\t1\tone case.c100\n"
            for bad in ("", "=111:1:1", "=111:1:2+", "=112:8:1+", "=111:8:1+"):
                assert not run(2, PLAN=first+bad).stdout
            assert not (folder/"engine-launched").exists()
        finally:
            backup.replace(engine)
        # A corrupted expectation in the case list could otherwise turn
        # a required rejection into an executable before final comparison.
        planner.write_text("""#!/bin/sh
if [ "${1-}" = --project-locked ] && [ ! -e manifest-injected ]; then
    : > manifest-injected
    printf '101\\t1\\tone case.c100\\n=279:89:1+'
    exit 0
fi
exec "${0%/*}/c100-plan.saved" "$@"
""")
        manifest.write_text(valid.replace("101", '"E1000"'))
        assert not run(2, "--all-backends", **blocked).stdout
        assert (folder/"manifest-injected").exists() and not (folder/"backend-started").exists()
        single()
        planner.write_text("""#!/bin/sh
set -eu
tool=${0%/*}/c100-plan.saved
if [ "${1-}" = --project ]; then exit 0; fi
exec "$tool" "$@"
""")
        planner.chmod(0o700)
        assert not run(2).stdout
        assert not run(2, "--opt", "0", **blocked).stdout
        assert not (folder/"backend-started").exists()

        # A truncated or reordered dispatch must fail before either llc.
        planner.write_text("""#!/bin/sh
set -eu
tool=${0%/*}/c100-plan.saved
if [ "${1-}" = --check-project ]; then
    "$tool" "$@" > actual.plan
    if echo 89 | cmp -s - actual.plan; then echo "$PLAN"; else cat actual.plan; fi
    exit 0
fi
exec "$tool" "$@"
""")
        for plan in ("8", "9", "98", "89\n", "88", "C"):
            assert not run(2, "--all-backends", PLAN=plan, **blocked).stdout
            assert not (folder/"backend-started").exists()
        # A syntactically correct launch for a rejection fixture is still
        # forbidden. A changed stream after authorization is fatal too.
        planner.write_text("""#!/bin/sh
set -eu
if [ "${1-}" = --check-project ]; then
    if [ "$FAULT" = launch ]; then printf '89\\n'; exit 0; fi
    "${0%/*}/c100-plan.saved" "$@"
    frame=$(readlink /proc/self/fd/0)
    case $FAULT in
        empty) : > "${frame%/*}/module.ll" ;;
        mixed) printf 'changed' > "${frame%/*}/stderr" ;;
    esac
    exit 0
fi
exec "${0%/*}/c100-plan.saved" "$@"
""")
        for fault in ("empty", "mixed", "launch"):
            if fault == "launch":
                manifest.write_text(valid.replace("101", '"E1000"'))
            assert not run(2, "--all-backends", FAULT=fault, **blocked).stdout
            assert not (folder/"backend-started").exists()
        single()
    finally:
        actual.replace(planner)

    manifest_protocol(folder, entry)
    rebuild_transcript(folder / 'bin/c100-plan')


def rebuild_transcript(planner):
    """Two identical but incorrect stage outcomes must block publication."""
    import json
    manifest = (BUILD.parent / "tests/manifest.json").read_bytes()
    rows = json.loads(manifest)
    with tarfile.open(BUILD / (NAME + ".tar"), "r:") as archive:
        paths = [str(Path(e.name).relative_to(NAME)).encode() for e in archive
                 if e.isfile() and e.mode == 0o644]
    inventory = b"\0B" + b"\0".join(paths) + b"\0\0"
    sources, schedule = [], []
    for path in paths:
        if not path.endswith(b".c100") or path.startswith(b"tests/"):
            schedule.append(b"-\n")
            continue
        route = b"T0 "
        item = path + b"\0T0+-0+-"
        if path.startswith(b"examples/"):
            grant = b"G"
            if path.startswith(b"examples/network/") and not path.endswith(b"/frames.c100"):
                grant = b"S" if path.endswith(b"/secure.c100") else b"N"
            route += grant+b"0 "+grant.lower()+b"0 "
            item += grant + b"0+-0+-" + grant.lower() + b"0+-0+-"
        sources.append(item)
        schedule.append(route+b"\n")
    prefix = inventory + b"".join(sources)

    def observation(mode, status, shape):
        return mode + (str(status).encode() + shape) * 2

    cases = []
    for row in sorted(rows, key=lambda r: r["file"]):
        want = str(row["expect"])
        bad = want.startswith("E")
        trap = want.startswith("T")
        lex = want == "E0001"
        schedule.append(f"T{int(lex)} C{int(bad)} D{int(bad)} I{101 if trap else int(bad)} L{int(bad)} \n".encode())
        cases.append(Path(row["file"]).name.encode() + b"\0" +
                     observation(b"T", int(lex), b"-+" if lex else b"+-") +
                     observation(b"C", int(bad), b"-+" if bad else b"--") +
                     observation(b"D", int(bad), b"-+" if bad else b"+-") +
                     observation(b"I", 101 if trap else int(bad), b"-+" if bad or trap else b"+-") +
                     b"Z" + Path(row["file"]).name.encode() + b"\0" +
                     observation(b"L", int(bad), b"-+" if bad else b"+-"))

    with tempfile.TemporaryDirectory() as temp:
        src = Path(temp)/"manifest"

        def check(frame, ok=False, data=manifest, expected=b"ok\n"):
            src.write_bytes(data)
            p = subprocess.run(["/bin/sh", "-c", 'exec "$1" --project 3< "$2"', "stages", planner, src],
                               input=frame, capture_output=True, timeout=10, env={"PATH": ""})
            assert (p.returncode, p.stdout, p.stderr) == ((0, expected, b"") if ok else (2, b"", b"")), p

        # Both stages can agree on a plausible but incorrect result.
        # Check the value, the code and the span against the actual input.
        def value(name, status, out, err, valid=False, source=b"x"*47, data=manifest):
            key = b"Z"+name.encode()+b".c100\0"
            raw = b"\0"+key+str(status).encode()+b"\n"
            attached_plan(planner, Path(temp), raw, data, source, out, err,
                          expected=key if valid else b"")

        value("zero", 0, b"0\n", b"", True)
        value("zero", 0, b"1\n", b"")
        value("zero", 0, b"0\n", b"\0")
        value("zero", 0, b"0\n\0", b"")
        value("zero", 0, b"0\n", b"", data=manifest+b"x")
        value("zero", 0, b"0\n", b"", source=None)
        value("zero", 0, b"0\n", None)
        value("zero", 0, b"0\n", b"", source=".")
        value("zero", 0, b"0\n", b"", source=b"")
        value("lex", 1, b"", b"E0001 at [33,34)\n", True)
        value("lex", 1, b"", b"E0100 at [33,34)\n")
        value("add_overflow", 101, b"", b"T0001 at [33,47)\n", True)
        value("add_overflow", 101, b"", b"T0002 at [33,47)\n")
        value("add_overflow", 101, b"", b"T0001 at [33,48)\n")
        value("add_overflow", 101, b"", b"T0001 at [33,47)\n", source=b"x"*46)
        value("add_overflow", 1, b"", b"T0001 at [33,47)\n")

        # Preflight grants no paths and uses manifest outcomes in archive
        # order. Reject incomplete inventories before emitting a single step.
        plan = b"\0P" + inventory[2:]
        routes = b"".join(schedule) + b"+\n"
        check(plan, True, expected=routes)
        check(plan, True, json.dumps(rows[::-1]).encode(), routes)
        for wrong in (plan[:-1], plan+b"\0", plan+b" T0", plan+cases[0],
                      plan.replace(b"secure.c100", b"frames.c100"),
                      plan.replace(b"cases/lex.c100", b"cases/add_overflow.c100")):
            assert wrong != plan
            check(wrong)
        for changed in (rows[:-1], [*rows[1:], rows[-1]],
                        [{**rows[0], "file":"cases/foreign.c100"}, *rows[1:]]):
            check(plan, data=json.dumps(changed).encode())
        check(plan, data=manifest+b"\0")
        good = prefix + b"".join(cases)
        check(good, True)
        check(good, True, json.dumps(rows[::-1]).encode())
        check(good, data=manifest + b"\0")
        check(good, data=json.dumps(rows[:-1]).encode())
        check(good, data=json.dumps([{**row, "expect": 0} for row in rows]).encode())
        check(prefix + cases[0] + b"".join(cases[:-1]))
        check(inventory + b"".join(sources[1:]+sources[:1]) + b"".join(cases))
        check(inventory + sources[0] + b"".join(sources[:-1]) + b"".join(cases))
        check(good.replace(sources[-1], b"", 1))
        check(good.replace(sources[0], sources[0]*2, 1))
        for wrong in (good[:-1], good+b"\0", good+b"\n", good[0:2]+good[9:]):
            check(wrong)
        for old, new in (
            (b"n0+-0+-", b"g0+-0+-"), (b"s0+-0+-", b"n0+-0+-"),
            (b"g0+-0+-", b""), (b"g0+-0+-", b"g0--0--"),
            (b"n0+-0+-", b"n0+-1-+"), (b"s0+-0+-", b"s0+-0++"),
            (b"N0+-0+-", b"G0+-0+-"), (b"S0+-0+-", b"N0+-0+-"),
            (b"G0+-0+-", b""), (b"G0+-0+-", b"G0--0--"),
            (b"T0+-0+-", b"T0--0--"), (b"T1-+1-+", b"T0+-0+-"),
            (b"C0--0--", b"C0+-0+-"), (b"C1-+1-+", b"C1-+0--"),
            (b"D0+-0+-", b"D0--0--"), (b"D1-+1-+", b""),
            (b"Zzero.c100\0", b"Zgroup.c100\0"), (b"Zlex.c100\0", b""),
            (b"I101-+101-+", b"I0+-0+-"), (b"I0+-0+-", b"I101-+101-+"),
            (b"I1-+1-+", b"I1-+1+-"), (b"L0+-0+-", b"L0--0--"),
            (b"L1-+1-+", b"L0+-0+-"), (b"L0+-0+-", b"L00+-0+-"),
            (b"zero.c100\0", b"fake.c100\0"),
        ):
            assert old in good
            check(good.replace(old, new, 1))


def manifest_protocol(folder, entry):
    planner = folder/"bin/c100-plan"
    valid = '[' + entry + ']'

    for raw, expected in ((b"", b""), (b"a\0b", b"3"), (b"x"*4194304, b"4194304"),
                          (b"x"*4194305, b"")):
        p = subprocess.run([planner, "--editor-buffer"], input=raw, env={"PATH":""},
                           capture_output=True, timeout=10)
        assert p.returncode == (0 if expected else 2) and p.stdout == expected, p

    def check(raw, status=0):
        p = subprocess.run([planner, "--symbols"], input=raw, env={"PATH":""},
                           capture_output=True, timeout=10)
        assert p.returncode == status and not p.stderr, (p.returncode, raw[:140], p.stderr)
        if status == 2:
            assert not p.stdout, p.stdout
        return p.stdout

    def frame(op="Q", mode=111, text=valid, paths=b"one case.c100\0"):
        body = text.encode()
        return f"\0{op}{mode} {len(body)}\n".encode()+body+b"\0"+paths+b"\0"

    def row(kind=b"I", want=b"101", value=b"101\n\0\0", status=b"0", size=b"40", extra=b"0"):
        raw = b"\0O"+kind+extra+b" one case.c100\0!"+want+b" "+status+b" "+size+b"\n"+value
        return b"\1"+check(raw)

    lint = frame(mode=239)
    receipt = b"\1one case.c100\0"
    assert check(lint+receipt+b"\2") == b"Linted 1 cases, 0 failures\n"
    for wrong in (b"\2", receipt, receipt*2+b"\2", receipt+b"\2x",
                  b"\1two case.c100\0\2", row()+b"\2"):
        check(lint+wrong, 2)
    check(frame(mode=238)+receipt+b"\2", 2)
    check(frame()+receipt+b"\2", 2)
    good = row()
    optimized = row(b"N")
    # Exercise the actual descriptor reader independently of the adapter.
    # Compare to the packed protocol. File boundaries must not be forgeable
    # by moving any byte, even a NUL, into an adjacent descriptor.
    def joined(mode, header, *parts, status=0):
        launch = 'exec "$@"'
        for fd, payload in enumerate(parts, 3):
            if payload is None:
                launch += f" {fd}<&-"
            elif isinstance(payload, bytes):
                (folder/f"stream{fd}").write_bytes(payload)
                launch += f" {fd}<stream{fd}"
            else:
                launch += f" {fd}<{payload}"
        p = subprocess.run(["/bin/sh", "-c", launch, "sh", planner, mode], input=header,
                           cwd=folder, env={"PATH":""}, capture_output=True, timeout=10)
        assert p.returncode == status and not p.stderr and (status!=2 or not p.stdout), (header, p)
        return p.stdout

    files = b"one case.c100\0\0"
    hdr = f"111 {len(valid)}\n".encode()
    published = good+b"\2"
    listing = joined("--project-locked", hdr, valid.encode(), files)
    assert listing == check(frame("M"))
    assert joined("--check-project-locked", hdr, valid.encode(), files, published) == check(frame()+published)
    for part in (None, "/dev/null", ".", published[:-1], published+b"x"):
        joined("--check-project-locked", hdr, valid.encode(), files, part, status=2)
    joined("--check-project-locked", hdr, valid.encode(), files+published[:1], published[1:], status=2)
    joined("--project-locked", hdr, valid.encode()[:-1], valid[-1:].encode()+files, status=2)
    joined("--project-locked", hdr+b"x", valid.encode(), files, status=2)

    observe = b"\0OI0 one case.c100\0!101 0 40\n"
    assert joined("--project", observe, b"101\n", b"") == good[1:]
    for out, err in ((b"101", b"\n"), (b"101\n\0", b""), (b"", b"101\n"), (b"101\n", b"\0")):
        assert joined("--project", observe, out, err).startswith(b"I1")
    for out, err in ((b"",b""), (None,b""), (b"101\n","."), (b"101\n",None),
                     ("/dev/null",b""), (b"x"*4194304,b"")):
        joined("--project", observe, out, err, status=2)
    joined("--project", observe+b"101\n", b"101\n", b"", status=2)
    joined("--check-project", observe, b"101\n", b"", status=2)

    authorize = b"\0A279 0 10 101 40 one case.c100\0" + f"1 {len(valid)}\n".encode()
    assert joined("--check-project", authorize, good[1:], valid.encode()) == b"89\n"
    for flags, action in ((b"0 10", b"89\n"), (b"1 01", b"C\n"), (b"0 11", b"C\n")):
        header = authorize.replace(b"0 10", flags)
        assert joined("--lock-project", header, good[1:], valid.encode(), action) == action
        for reply in (None, ".", "/dev/null", b"", action[:-1], action+b"\n", action+b"\0",
                      b"8\n", b"9\n", b"089\n", b"89\n" if action == b"C\n" else b"C\n"):
            joined("--lock-project", header, good[1:], valid.encode(), reply, status=2)
    for record, text in ((None, valid.encode()), (good[1:], None), (optimized[1:], valid.encode()),
                         (good[1:-1], b"\0"+valid.encode()), (good[1:]+b"x", valid.encode()),
                         (good[1:], valid.replace("101", "102").encode())):
        joined("--check-project", authorize, record, text, status=2)
        joined("--lock-project", authorize, record, text, b"89\n", status=2)
    # Only an exact interpreter receipt and a clean translation can
    # request a backend. The application optimization level is fixed by
    # the manifest action selected up front.
    def decision(mode, flags=b"0 10", want=b"101", size=b"40", name=b"one case.c100",
                 record=good, text=valid, offset=1):
        body = text.encode()
        return (b"\0A%d "%mode+flags+b" "+want+b" "+size+b" "+name+b"\0"
                + f"{offset} {len(body)}\n".encode()+record+body)

    for mode, output in ((112,b"8\n"), (113,b"9\n"), (133,b"8\n"), (134,b"9\n"),
                         (278,b"89\n"), (279,b"89\n")):
        assert check(decision(mode)) == output
        for flags in (b"0 11", b"1 11", b"1 01"):
            assert check(decision(mode,flags)) == b"C\n"
        for flags in (b"0 00", b"1 00", b"1 10", b"0 01", b"0 21", b"0 12", b"00 10",
                      b"0 1", b"2 01", b"3 01", b"101 01", b"128 01", b"255 11"):
            check(decision(mode, flags), 2)
    for bad in (decision(132), decision(111), decision(238), decision(239),
                decision(114), decision(112,size=b"39"), decision(112,want=b"100"),
                decision(112,name=b"other.c100"), decision(112)[:-1], decision(112)+b" ",
                decision(112,offset=0), decision(112,offset=2), decision(112,offset=len(valid)),
                decision(112,text=valid.replace("one case", "another")),
                decision(112,text=valid.replace("101", '"E1000"'))):
        check(bad, 2)
    for bad in (b"", good[:-1], good[1:], good+good, good+b"\0", optimized,
                good.replace(b"101\n", b"100\n")):
        check(decision(112,record=bad), 2)
    for action, route in ((111,1), (112,8), (113,9), (239,0), (279,89)):
        assert check(frame("M", mode=action)) == f"101\t1\tone case.c100\n={action}:{route}:1+".encode()
    assert check(frame()+good+b"\2") == b"1 cases, 0 failures\n"
    # Two distinct names land in the same casePath bucket. Comparing
    # just the count or bucket would miss a single-file substitution.
    a = entry.replace("one case", "case0107")
    b = entry.replace("one case", "case0060")
    pair = frame("M", text="["+a+","+b+"]", paths=b"case0060.c100\0case0107.c100\0")
    assert check(pair) == f"101\t1\tcase0107.c100\n101\t{len(a)+2}\tcase0060.c100\n=111:1:2+".encode()
    check(frame("M", text="["+a+"]", paths=b"case0060.c100\0"), 2)
    for corrupt in (frame("M")[:-1], frame("M", paths=b"one case.c100\0"*2),
                    frame("M", paths=b".hidden.c100\0"), frame("M", paths=b"one case.c100\0.c100\0"),
                    frame("M", text=valid+"\0x"), frame("M", mode=132),
                    frame()+good, frame()+good+b"\2\2", frame()+good[:-1]+b"\2",
                    frame()+b"\1\2", frame()+good*2+b"\2", frame()+optimized+b"\2",
                    frame()+good.replace(b"one case", b"new case")+b"\2",
                    frame(text=valid.replace("101","100"))+good+b"\2",
                    frame(mode=112)+good+b"\2", frame(mode=113)+good*2+b"\2",
                    frame(mode=113)+good+row(b"N",size=b"39")+b"\2"):
        check(corrupt, 2)
    assert check(frame(mode=113)+good+optimized+b"\2") == b"1 cases, 0 failures\n"
    wrong = row(b"N", extra=b"1")
    failed = b"FAIL cases/one case.c100\n1 cases, 1 failures\n"
    assert check(frame(mode=113)+good+wrong+b"\2", 1) == failed
    # Neither a missing second lane nor an untagged or duplicated
    # single-mode receipt can stand in for the matrix.
    matrix = frame(mode=279)+good
    debug, opt = row(b"8"), row(b"9")
    assert check(matrix+debug+opt+b"\2") == b"1 cases, 0 failures\n"
    for corrupt in (debug, opt, debug+debug, opt+debug, optimized+opt, debug+optimized,
                    debug+row(b"9",size=b"39"),debug+opt+opt):
        check(matrix+corrupt+b"\2", 2)
    check(frame(mode=112)+good+debug+b"\2", 2)
    assert check(matrix+row(b"8", extra=b"1")+opt+b"\2", 1) == failed
    # Require equality of both byte spans, even when the codes agree.
    trap = frame(mode=112, text=valid.replace("101", '"T0001"'))
    def trapped(kind, end):
        return row(kind, b"10001", b"\0T0001 at [1,"+end+b")\n\0", status=b"101")
    pair = trap+trapped(b"I",b"3")
    assert check(pair+trapped(b"N",b"3")+b"\2") == b"1 cases, 0 failures\n"
    assert check(pair+trapped(b"N",b"4")+b"\2", 1) == failed
    trap_matrix = frame(mode=279, text=valid.replace("101", '"T0001"'))
    lanes = trap_matrix+trapped(b"I",b"3")+trapped(b"8",b"3")
    assert check(lanes+trapped(b"9",b"4")+b"\2", 1) == failed
    # A rejection must come from translation, never a native executable.
    rejected = frame(mode=112, text=valid.replace("101", '"E0001"'))
    def rejection(kind):
        return row(kind, b"20001", b"\0E0001 at [0,1)\n\0", status=b"1")
    assert check(rejected+rejection(b"I")+rejection(b"C")+b"\2") == b"1 cases, 0 failures\n"
    assert check(rejected+rejection(b"I")+rejection(b"N")+b"\2", 1) == failed
    def rejected_plan(mode):
        return decision(mode,want=b"20001",record=rejection(b"I"),text=valid.replace("101",'"E0001"'))
    assert check(rejected_plan(112)) == b"C\n"
    refused = row(b"C", b"20001", b"\0\0", status=b"0",extra=b"32")
    assert check(rejected+rejection(b"I")+refused+b"\2", 1) == failed
    rejected_matrix = frame(mode=279, text=valid.replace("101", '"E0001"'))
    assert check(rejected_matrix+rejection(b"I")+rejection(b"C")+b"\2") == b"1 cases, 0 failures\n"
    assert check(rejected_plan(279)) == b"C\n"
    print("Direct manifest interpreter, native parity and invalid inventory tests passed")


def body_times(row):
    if row["engine"] == "standalone-native":
        parts = row["native_totals_us"]
        assert set(parts) == {"prepare", "llc", "merge", "link", "probe"}
        assert all(type(v) is int and v >= 0 for v in parts.values())
        assert sum(parts.values()) == row["phase_totals_us"]["native"], row
        if not row["totals"]["native_emitted"]:
            assert all(parts[k] == 0 for k in ("llc", "merge", "link", "probe")), row
    else:
        assert "native_totals_us" not in row
    times = row["body_totals_us"]
    assert set(times) == {"resolve", "check", "relocate"}
    assert all(type(v) is int and v >= 0 for v in times.values())
    assert sum(times.values()) == row["phase_totals_us"]["bodies"], row
    if not row["totals"]["semantic_reused"]:
        assert times["relocate"] == 0, row


def callback_bench_commands(folder, zero):
    """Edit a worker behind a cold task without exposing callback handles."""
    import json
    import shlex
    import shutil

    cli = folder / "bin/c100"
    stream = cli.with_name("c100-ir")
    with tempfile.TemporaryDirectory(prefix="async edits ", dir=folder) as tmp:
        work = Path(tmp)
        root, pins, tools = (work / name for name in ("app", "pins", "tools"))
        for path in (root, pins, tools):
            path.mkdir()
        for name in ("cat", "cmp", "cp", "dd", "mktemp", "rm"):
            (tools / name).symlink_to(shutil.which(name))
        launched = work / "native-launch"
        backend = tools / "forbidden"
        backend.write_text("#!/bin/sh\n: > " + shlex.quote(str(launched)) + "\nexit 1\n")
        backend.chmod(0o700)
        env = dict(PATH=str(tools), TMPDIR=tmp, C100_LLC=str(backend), C100_LD=str(backend))
        src = root / "main.c100"
        dep = root / "workers.c100"
        pin = pins / "main.c100.lock"
        signature = "async fn(i32)->i32 #effects(suspend)"
        alias = "type Step=" + signature + ";\n"
        workers = ("async i32 increment(i32 x){await yield_now();return x+1;}",
                   "async i32 twice(i32 x){return x*2;}",
                   "async i32 trap(i32 x){return x/0;}",
                   "async i32 timer(i32 x){await sleep_ticks(1);return x;}")

        def run(old, new, *, target=("answer",), expected=None, locked=False, native=False):
            paths = [src] + ([dep, pin] if project else [])
            saved = [path.read_bytes() for path in paths]
            args = ["--project", root] if project else [src]
            if locked:
                args.extend(["--locked", pins])
            args.extend(["--replace", old, new])
            if native:
                args.extend(["--native", backend, backend])
            proc = subprocess.run([cli, "bench", *args, "--samples", "2", "--warmup", "1",
                                   "--call", *target], capture_output=True, timeout=30, env=env)
            assert [path.read_bytes() for path in paths] == saved and not launched.exists()
            assert not list(work.glob(".c100.*"))
            if expected is None:
                assert proc.returncode == 2 and not proc.stdout and proc.stderr, (args, target, proc)
                return
            assert proc.returncode == 0 and not proc.stderr, (args, proc)
            data = json.loads(proc.stdout)
            assert data["engine"] == "standalone-vm" and data["results"] == [42, expected], data
            assert data["samples"] == 2 and data["warmup"] == 1 and len(data["cold_us"]) == 2
            assert data["totals"]["semantic_checked"] >= 4, data
            if project:
                graph = data["project"]
                assert graph["locked"] == locked and graph["result_bits"] == [
                    "000000000000002a", f"{expected:016x}"], graph

        for project in (False, True):
            prefix = "workers." if project else ""
            for inline in (False, True):
                decls = list(workers) if inline else [alias, *workers]
                if project:
                    dep.write_text("module workers;\n" + "\n".join("pub " + d for d in decls))
                    header = "import workers;"
                else:
                    header = "\n".join(decls)
                ty = signature if inline else prefix + "Step"
                # Reassignment must preserve the pending constructor and
                # the second callback must survive the parent's suspension.
                text = ("module edits;" + header + f"""
async i32 apply({ty} cb,i32 n){{return await cb(n);}}
async i32 answer(){{
    {ty} op={prefix}increment;
    auto pending=op(20);
    op={prefix}twice;
    i32 n=await pending;
    return await apply(op,n);
}}
i32 main(){{return 0;}}
""")
                if not inline:
                    text += f"{ty} factory(){{return {prefix}increment;}}"
                src.write_text(text)
                if project:
                    pin.write_bytes(subprocess.check_output(
                        ["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                         "lock", stream, root, folder], env=env, timeout=10))
                assert subprocess.check_output([zero, "eval", src, "answer"], timeout=15) == b"42\n"
                run("op(20)", "op(21)", expected=44, locked=project)
                run("op="+prefix+"increment", "op="+prefix+"twice", expected=80)
                run("op="+prefix+"increment", "op="+prefix+"trap", locked=project)
                run("op="+prefix+"increment", "op="+prefix+"timer")
                run("op(20)", "op(21)", native=True, target=("main",), locked=project)
                if not inline:
                    for target in (("factory",), ("apply", "1", "20"), ("@1",)):
                        run("op(20)", "op(21)", target=target)
                if not project:
                    run("x+1", "x+2", expected=44)
                    run("x+1", "x/0")
                    run("op(20)", "op(true)")
                    # Interactive sessions still have handles. Raw benchmark
                    # packets cannot select even a valid zero-argument slot.
                    data = subprocess.check_output([stream, "--live", src], env=env,
                                                   input=b"handle answer\nquit\n", timeout=10)
                    handle = json.loads(data.splitlines()[1])["handle"]
                    assert handle.startswith("@")
                    edit = work / "edited.c100"
                    edit.write_text(text.replace("op(20)", "op(21)"))
                    raw = subprocess.run([stream, "--bench", src, edit], env=env,
                                         input=f"call 1 0\ncall {handle}\n".encode(),
                                         capture_output=True, timeout=10)
                    assert raw.returncode == 2 and not raw.stdout, raw
            # A concrete root can spawn a private specialization. The
            # benchmark drains the task while instance handles stay hidden.
            generic = "async T pause<T>(T x){await yield_now();return x;}"
            if project:
                dep.write_text("module workers;pub " + generic)
                header = "import workers;"
            else:
                header = generic
            src.write_text("module edits;" + header + f"""
async i32 answer(){{
    scope {{
        auto child=spawn {prefix}pause::<i32>(40);
        u8 n=await {prefix}pause::<u8>(2);
        return await child+cast<i32>(n);
    }}
}}
i32 main(){{return 0;}}
""")
            if project:
                pin.write_bytes(subprocess.check_output(
                    ["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
                     "lock", stream, root, folder], env=env, timeout=10))
            else:
                run("return x;", "return x+1;", expected=44)
                run("return x;", "return x/(x-x);")
            run("i32>(40)", "i32>(41)", expected=43, locked=project)
            run("i32>(40)", "i32>(41)", target=("pause",), locked=project)
            run("i32>(40)", "i32>(41)", target=("main",), native=True, locked=project)
    print("Async callback edits passed files, locked projects, traps and handle restrictions")


def project_bench_commands(folder):
    import json
    import shutil

    cli = folder / "bin/c100"
    root = folder / 'bench app "$ dir'
    pins = folder / "bench pins"
    tools = folder / "project benchmark tools"
    root.mkdir()
    pins.mkdir()
    tools.mkdir()
    for tool in ("cat", "cmp", "cp", "dd", "mktemp", "rm"):
        (tools / tool).symlink_to(shutil.which(tool))
    env = dict(PATH=str(tools), TMPDIR=str(folder), C100_LLC="/missing", C100_LD="/missing")
    src = root / "main.c100"
    dep = root / "lib.c100"
    leaf = root / "leaf.c100"
    pin = pins / "main.c100.lock"
    src.write_text("module demo; import lib; i32 go(i32 n){return lib.inc(n)+2;}"
                   "i32 main(){return go(39);}")
    dep.write_text("module lib; import leaf; pub i32 inc(i32 n){return leaf.add(n);}")
    leaf.write_text("module leaf; pub i32 add(i32 n){return n+1;}")
    (root / "ignored.c100").write_text("invalid unrelated module")
    pin.write_bytes(subprocess.check_output(
        ["/bin/sh", "-c", 'exec "$1" --lock-project < "$2/main.c100" 3< "$2" 4< "$3"',
         "lock", cli.with_name("c100-ir"), root, folder], env=env))
    locked = ("--locked", pins)
    edit = ("--replace", "inc(n)+2", "inc(n)+4")
    call = ("--call", "go", "39")
    counts = ("--samples", "2", "--warmup", "1")
    native = ("--native", *(Path(shutil.which(os.environ.get("C100_"+name, name.lower()))).resolve()
                             for name in ("LLC", "LD")))

    def inputs():
        return {p: (p.stat().st_ino, p.stat().st_ctime_ns, p.read_bytes())
                for parent in (root, pins) for p in parent.iterdir() if p.is_file()}

    def run(*args, failure=False, change=None):
        before = inputs()
        process = subprocess.run([cli, "bench", "--project", root, *args], capture_output=True,
                                 env=dict(env, BENCH_EDIT=str(change or "")), timeout=60)
        if change is None:
            assert inputs() == before, "benchmark modified its inputs"
        assert not list(folder.glob(".c100.*"))
        if failure:
            assert process.returncode == 2 and not process.stdout and process.stderr, (args, process)
            return process
        assert process.returncode == 0 and not process.stderr, process
        data = json.loads(process.stdout)
        assert data["schema"] == 1 and len(data["cold_us"]) == 2
        assert data["engine"] == ("standalone-native" if "--native" in args else "standalone-vm")
        assert data["samples"] == 2 and data["warmup"] == 1
        assert len(data["times_us"]) == len(data["ready_us"]) == len(data["reused"]) == 2
        body_times(data)
        assert sum(data["times_us"]) == sum(data["phase_totals_us"].values())
        assert sum(data["ready_us"]) + data["phase_totals_us"]["execute"] == sum(data["times_us"])
        assert (data["p50_us"], data["p95_us"]) == (min(data["times_us"]), max(data["times_us"]))
        return data

    for options in ((), locked, native, (*locked, *native)):
        data = run(*edit, *options, *counts, *call)
        assert data["results"] == [42, 44]
        assert data["project"] == dict(entry="main.c100", locked="--locked" in options,
                                       requirements=[], result_bits=["000000000000002a", "000000000000002c"])
        totals = data["totals"]
        assert totals["semantic_checked"] == 2 and totals["semantic_reused"] == 6
        assert data["reused"] == [3, 3] and totals["ir_reused"] == 6
        if "--native" in options:
            assert totals["native_emitted"] == 2 and totals["native_reused"] == 6
    data = run(*locked, "--replace", "inc(n)+2", "inc(n)-41", *counts, *call)
    assert data["results"] == [42, -1] and data["project"]["result_bits"][1] == "00000000ffffffff"
    for args in [(*edit, *locked, *locked, *call), (*edit, "--locked", pin, *call),
                 (*edit, "--root", root, *call), (*edit, "--samples", "0", *call),
                 (*edit, *call, *locked), (*edit, "--call", "inc", "39"),
                 (*edit, "--call", "go", "2147483648"), (*edit, "--native", native[1], "/bin/true", *call),
                 ("--replace", "n", "z", *call), ("--replace", "i32 main", "i32 other", *call),
                 ("--replace", "i32 go", "u32 go", *call), ("--replace", "import lib;", "import lib;import leaf;", *call),
                 ("--replace", "+2", "+missing", *call), ("--replace", "+2", "/0", *native, *counts, *call)]:
        run(*args, failure=True)
    before = src.read_bytes()
    src.write_bytes(before + b"async i32 timed(){await yield_now();return go(39);}")
    data = run(*locked, *edit, *counts, "--call", "timed")
    assert data["results"] == [42, 44] and data["project"]["locked"]
    assert data["project"]["result_bits"] == ["000000000000002a", "000000000000002c"]
    run(*edit, *counts, "--call", "timed", "1", failure=True)
    run(*locked, *edit, *native, *counts, "--call", "timed", failure=True)
    src.write_bytes(before)
    for path in (leaf, pin):
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        run(*edit, *locked, *counts, *call, failure=True)
        path.write_bytes(original)
    for path in (leaf, src, pin):
        backup = path.with_name("saved")
        path.rename(backup)
        path.symlink_to(backup)
        run(*edit, *locked, *counts, *call, failure=True)
        path.unlink()
        backup.rename(path)
    # Check installed imports and exact 64-bit results beyond the
    # precision of a double. A project-local std shadow must fail.
    base = src.read_bytes()
    src.write_text("module demo; import std.math; "
                   "u64 large(){return 18446744073709551615;} "
                   "i32 main(){return math.clamp(42,0,42);}")
    wide = ("--replace", "615", "614", *counts, "--call", "large")
    assert run(*wide)["project"]["result_bits"] == ["ffffffffffffffff", "fffffffffffffffe"]
    shadow = root / "std"
    shadow.mkdir()
    shutil.copy2(folder / "std/math.c100", shadow)
    run(*wide, failure=True)
    # Supply a proof for a separate entry function. Both versions still
    # call the same imported helper. No semantic cache hit can skip replay.
    src.write_bytes(base + b"#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
                    b"#ensures(a<=result && result<=b){return a+(b-a)/2;}")
    proof = pins / 'reviewed "$ proof'
    subprocess.run([cli, "prove", src, "--certify", "midpoint", "-o", proof], check=True, timeout=20)
    original = proof.read_bytes()
    rule = "ordered-quotient-v1"
    guard = ("--require-cert", "midpoint@" + rule, proof)
    # The proof path here is argument 11. It must not select the
    # build publisher or add a stat dependency to an offline benchmark.
    reordered = run(*edit, *locked, *guard, *counts, *call)
    assert reordered["results"] == [42, 44] and reordered["totals"]["certificate_replays"] == 2
    for backend in ((), native):
        row = run(*guard, *locked, *edit, *backend, *counts, *call)
        assert row["project"] == dict(entry="main.c100", locked=True,
                                      requirements=[dict(function="midpoint", evidence="supplied",
                                                         requiredRule=rule)],
                                      result_bits=["000000000000002a", "000000000000002c"])
        totals = row["totals"]
        assert totals["certificate_replays"] == 2 and totals["semantic_checked"] == 4, row
        assert totals["semantic_reused"] == totals["ir_reused"] == 6 and totals["proof_reused"] == 0
        assert row["results"] == [42, 44] and row["reused"] == [3, 3]
        if backend:
            assert totals["native_emitted"] == 2 and totals["native_reused"] == 8
        # Both quotients are legal. Only the original satisfies this proof.
        run(*locked, "--replace", ")/2", ")/3", *backend, *guard, *counts, *call, failure=True)
    guarded = src.read_bytes()
    # Relocate the unchanged quotient and the imported graph, then
    # change only trivia inside the certified body. Its edited bytes
    # require the full path even though the checked quotient is the same.
    row = run(*guard, *locked, "--replace", "inc(n)+2", "inc(n)+3+1", *counts, *call)
    assert row["results"] == [42, 44] and row["reused"] == [3, 3], row
    row = run(*guard, "--replace", ")/2", ") / 2", *counts, *call)
    assert row["results"] == [42, 42] and row["reused"] == [0, 0], row
    assert row["totals"]["certificate_replays"] == 2 and row["totals"]["proof_reused"] == 0
    # A second contract, even on an unrelated helper, must not
    # enter the scalar importer. No unchecked guards may be copied.
    src.write_bytes(guarded.replace(b"go(i32 n)", b"go(i32 n) #requires(n>0)"))
    row = run(*guard, *locked, *edit, *counts, *call)
    assert row["reused"] == [0, 0] and row["totals"]["semantic_checked"] == 10, row
    src.write_bytes(guarded + b"async i32 later(){await yield_now();return go(39);}")
    row = run(*edit, *counts, "--require-cert", "midpoint", proof, "--call", "later")
    assert row["results"] == [42, 44] and row["totals"]["certificate_replays"] == 2
    assert row["reused"] == [0, 0] and row["totals"]["semantic_checked"] == 12, row
    assert row["project"]["requirements"] == [dict(function="midpoint", evidence="supplied")]
    assert not row["project"]["locked"]
    src.write_bytes(guarded)
    for name in ("midpoint@branch-selection-v1", "midpoint@unknown", "inc", "go"):
        run(*edit, "--require-cert", name, proof, *counts, *call, failure=True)
    run(*guard, *edit, *guard, *counts, *call, failure=True)
    run(*guard, *counts, *call, failure=True)
    run(*guard, *edit, *counts, *call, *guard, failure=True)
    for invalid in (original[:-1], b"", original+b"x"*8192):
        proof.write_bytes(invalid)
        run(*edit, *guard, *counts, *call, failure=True)
    proof.unlink()
    run(*guard, *edit, *counts, *call, failure=True)
    proof.symlink_to(pin)
    run(*guard, *edit, *counts, *call, failure=True)
    proof.unlink()
    os.mkfifo(proof)
    run(*guard, *edit, *counts, *call, failure=True)
    proof.unlink()
    proof.write_bytes(original)
    # An exact selector includes the entire policy argument. A different
    # byte set of the same size must fail even with the original proof.
    (root / "digits.c100").write_text("module digits; pub bool digit(u8 n){return n>=48 && n<=57;}")
    src.write_text("module app; import digits; bool accepts(u8 c){return digits.digit(c)||c==65;}"
                   "i32 decode(u8 c){if(accepts(c)){return 1;}return 0;} i32 main(){return 0;}")
    evidence = pins / "digits.proof"
    subprocess.run([cli, "prove", src, "--certify", "accepts", "-o", evidence], check=True, timeout=20)
    masks = [f"{sum(1 << n for n in [*range(48, 58), extra]):064x}" for extra in (65, 66)]
    rules = ["byte-predicate-v1=" + m for m in masks]
    patch = ("--replace", "return 1;", "return 2;", *counts, "--call", "decode", "65")
    row = run("--require-cert", "accepts@" + rules[0], evidence, *patch)
    assert row["project"]["requirements"] == [
        dict(function="accepts", evidence="supplied", requiredRule=rules[0])]
    assert row["results"] == [1, 2] and row["totals"]["certificate_replays"] == 2
    run("--require-cert", "accepts@" + rules[1], evidence, *patch, failure=True)
    src.write_bytes(base)
    # Simulate a concurrent save after the final sample but before
    # publication. Every kind of stale input invalidates the whole report.
    stream = cli.with_name("c100-ir")
    saved = stream.with_suffix(".saved")
    stream.rename(saved)
    try:
        stream.write_text('#!/bin/sh\n"$0.saved" "$@" || exit $?\n'
                          'case "$1" in --bench-project*) printf " " >> "$BENCH_EDIT" ;; esac\n')
        stream.chmod(0o700)
        for path in (src, leaf, pin, proof):
            if path == proof:
                src.write_bytes(guarded)
            original = path.read_bytes()
            options = guard if path == proof else ()
            denied = run(*edit, *locked, *options, *counts, *call, failure=True, change=path)
            assert path.read_bytes() == original + b" ", (path, denied)
            path.write_bytes(original)
    finally:
        saved.replace(stream)
    print("Standalone project bench passed VM/native edits, certificate replay, locks, result bits and stale inputs")


def final_link_probe(work, llc, ld):
    """An ELF linker shim for the native execveat path, with no shell or C frontend."""
    # Three static links for two cold revisions and one sample. Keep the
    # relocation merge and all real links. Edit one input just as the
    # last link begins. The process receives no environment or inherited
    # descriptors except those of the real linker. The first option
    # distinguishes -static from -r. Each append opens with O_WRONLY,
    # O_APPEND and O_CLOEXEC and returns the previous file length.
    asm = """
.text
.globl _start
_start:
    mov 16(%rsp), %rax
    cmpb $115, 1(%rax)
    jne forward
    lea links(%rip), %rdi
    call append
    cmp $2, %rax
    jne forward
    lea target(%rip), %rdi
    call append
forward:
    lea linker(%rip), %rdi
    lea 8(%rsp), %rsi
    xor %edx, %edx
    mov $59, %eax
    syscall
    ud2
append:
    mov $525313, %esi
    mov $2, %eax
    syscall
    mov %rax, %rdi
    xor %esi, %esi
    mov $2, %edx
    mov $8, %eax
    syscall
    push %rax
    lea space(%rip), %rsi
    mov $1, %edx
    mov $1, %eax
    syscall
    pop %rax
    ret
"""
    constants = {"links": "links", "target": "target", "linker": "./real-ld", "space": " "}
    module = 'target triple = "x86_64-unknown-linux-gnu"\n'
    module += "".join('module asm "' + line + '"\n' for line in asm.splitlines())
    for name, text in constants.items():
        module += f'@{name} = constant [{len(text)+1} x i8] c"{text}\\00"\n'
    obj, probe = work / "probe.o", work / "link probe"
    (work / "real-ld").symlink_to(ld)
    subprocess.run([llc, "-filetype=obj", "-o", obj, "-"], input=module.encode(), check=True)
    subprocess.run([ld, "-static", "-o", probe, obj], check=True)
    return probe


def rooted_bench_commands(folder):
    import json
    import shutil

    cli = folder / "bin/c100"
    llc = Path(shutil.which(os.environ.get("C100_LLC", "llc"))).resolve()
    ld = Path(shutil.which(os.environ.get("C100_LD", "ld"))).resolve()
    with tempfile.TemporaryDirectory(prefix="rooted bench ", dir=folder) as tmp:
        work = Path(tmp)
        inputs, root, pins, tools = [work / s for s in ("inputs", 'import "$ dir', "locks", "tools")]
        for path in (inputs, root, pins, tools):
            path.mkdir()
        for tool in ("cat", "cmp", "cp", "mktemp", "rm", "mv"):
            (tools / tool).symlink_to(shutil.which(tool))
        env = dict(PATH=str(tools), TMPDIR=tmp, C100_LLC="/missing", C100_LD="/missing")
        src = inputs / 'other "\n$ file.c100'
        pin = pins / "named pin"
        dep, leaf = root / "lib.c100", root / "leaf.c100"
        src.write_text("module api; import lib; i32 go(i32 n){return lib.inc(n)+2;}")
        dep.write_text("module lib; import leaf; pub i32 inc(i32 n){return leaf.add(n);}")
        leaf.write_text("module leaf; pub i32 add(i32 n){return n+1;}")
        (root / "main.c100").write_text("invalid")
        (inputs / "lib.c100").write_text("invalid")
        (inputs / "main.c100").write_text("invalid")
        (pins / "main.c100.lock").write_text("invalid")
        rooted, locked = ("--root", root), ("--locked", pin)
        edit = ("--replace", "inc(n)+2", "inc(n)+4")
        call = ("--samples", "1", "--warmup", "0", "--call", "go", "39")
        # Publishing a lock requires identity checks. Keep stat off
        # the benchmark PATH and require failure before publication.
        lock = [cli, "lock", src, *rooted, "-o", pin]
        refused = subprocess.run(lock, cwd=work, capture_output=True, env=env)
        assert refused.returncode == 2 and not pin.exists() and not refused.stdout, refused
        (tools / "stat").symlink_to(shutil.which("stat"))
        subprocess.run(lock, cwd=work, check=True, env=env)
        (tools / "stat").unlink()

        def run(*args, failure=False, change=None):
            watched = (src, dep, leaf, pin)
            saved = [(p.stat(), p.read_bytes()) for p in watched]
            proc = subprocess.run([cli, "bench", src, *args], env=env, cwd=work,
                                  capture_output=True, timeout=30)
            for path, (stat, value) in zip(watched, saved):
                if path == change:
                    assert path.read_bytes() == value + b" ", proc
                else:
                    assert path.stat().st_ctime_ns == stat.st_ctime_ns and path.read_bytes() == value
            assert not list(work.glob(".c100.*"))
            if failure:
                assert proc.returncode == 2 and proc.stderr and not proc.stdout, (args, proc)
                return proc.stderr
            assert not proc.returncode and not proc.stderr, (args, proc)
            row = json.loads(proc.stdout)
            assert "project" not in row and row["results"] == [42, 44]
            assert row["engine"] == ("standalone-native" if "--native" in args else "standalone-vm")
            if "--derive-cert" in args or "--require-cert" in args:
                return row
            assert "file" not in row
            assert row["reused"] == [2] and row["totals"]["semantic_checked"] == 1
            if "--native" in args:
                assert row["totals"]["native_emitted"] == 1 and row["totals"]["native_reused"] == 2

        for backend in ((), ("--native", llc, ld)):
            run(*rooted, *edit, *backend, *call)
            run(*locked, *backend, *edit, *rooted, *call)
            run(*edit, *backend, *locked, *rooted, *call)
            run(*rooted, *locked, "--replace", "inc(n)+2", "inc(n)/0", *backend, *call, failure=True)
        for options in ((), locked, (*rooted, *rooted), (*rooted, *locked, *locked),
                        ("--root", ""), (*rooted, "--locked", ""), (*rooted, "--locked", pins),
                        (*rooted, "--derive-cert", "go"), (*rooted, "--require-cert", "go", pin)):
            run(*options, *edit, *call, failure=True)
        run(*rooted, *edit, *call, *locked, failure=True)
        run(*rooted, *locked, "--replace", "import lib;", "import lib;import leaf;", *call, failure=True)
        run(*rooted, *locked, *edit, "--call", "inc", "39", failure=True)
        alias = work / "alias"
        alias.symlink_to(root)
        run("--root", str(alias)+"/", *locked, *edit, *call, failure=True)
        alias.unlink()
        alias.symlink_to(pin)
        run(*rooted, "--locked", alias, *edit, *call, failure=True)
        old = leaf.read_bytes()
        leaf.write_bytes(old + b" ")
        run(*rooted, *locked, *edit, *call, failure=True)
        leaf.write_bytes(old)
        # A pin alone grants the file parent as the source root. With
        # neither option the original single-module scope stays isolated.
        (inputs / "lib.c100").write_bytes(dep.read_bytes())
        (inputs / "leaf.c100").write_bytes(leaf.read_bytes())
        run(*locked, *edit, *call)
        run(*edit, *call, failure=True)

        # The raw entry grant is exactly one leaf. Reject even a valid
        # nested path beneath descriptor 6, and never add proof options.
        arguments = b"call 1 0 1\ncall go 39\n"
        original, candidate = work / "original", work / "candidate"
        original.write_bytes(src.read_bytes())
        candidate.write_text(src.read_text().replace(edit[1], edit[2]))
        (work / "main.c100.lock").write_bytes(pin.read_bytes())
        (inputs / "nested").mkdir()
        (inputs / "nested" / "valid").write_bytes(src.read_bytes())
        for extra in ((src.name,), ("nested/valid",), ("../original",), (".",), (), (src.name, "--derive-cert", "go")):
            command = ('exec 3< "$2" 4< "$3" 5< . 6< "$4"; ir=$1; shift 4; '
                       'exec "$ir" --bench-rooted original candidate "$@"')
            raw = subprocess.run(["/bin/sh", "-c", command, "bench", cli.with_name("c100-ir"),
                                  root, folder, inputs, *extra], cwd=work, env=env,
                                 input=arguments, capture_output=True, timeout=10)
            if extra == (src.name,):
                assert raw.returncode == 0 and json.loads(raw.stdout)["results"] == [42, 44]
            else:
                assert raw.returncode == 2 and not raw.stdout, raw

        probe = final_link_probe(work, llc, ld)
        links, target = work / "links", work / "target"
        for changed in (src, leaf, pin):
            target.symlink_to(changed)
            links.write_bytes(b"")
            saved = changed.read_bytes()
            error = run(*edit, *rooted, *locked, "--native", llc, probe, *call, failure=True, change=changed)
            assert links.read_bytes() == b"   " and b"stale benchmark" in error, error
            changed.write_bytes(saved)
            target.unlink()
        # A proof guard opts into a frozen graph, preserving the real
        # leaf even when the entry is outside the import root.
        (tools / "dd").symlink_to(shutil.which("dd"))
        cert = pins / 'checked "$ proof'
        src.write_text(src.read_text() + "#pure u32 midpoint(u32 a,u32 b) #requires(a<=b) "
                       "#ensures(a<=result && result<=b){return a+(b-a)/2;}")
        subprocess.run([cli, "prove", src, *rooted, "--certify", "midpoint", "-o", cert],
                       check=True, cwd=work)
        original = cert.read_bytes()
        rule = "ordered-quotient-v1"
        selector = "midpoint@" + rule
        supplied = ("--require-cert", selector, cert)
        derived = ("--derive-cert", selector)
        for guard, evidence in ((supplied, "supplied"), (derived, "derived")):
            for backend in ((), ("--native", llc, ld)):
                for graph in ((), (*locked, *rooted)):
                    row = run(*guard, *edit, *graph, *backend, *call)
                    assert row["file"] == dict(locked=bool(graph),
                        requirements=[dict(function="midpoint", evidence=evidence, requiredRule=rule)],
                        result_bits=["000000000000002a", "000000000000002c"]), row
                    assert row["totals"]["certificate_replays"] == 1
                    assert row["totals"]["proof_reused"] == 0
                    assert str(cert) not in json.dumps(row)
                run(*rooted, "--replace", "(b-a)/2", "(b-a)/0", *guard, *backend, *call, failure=True)
            run(*rooted, *edit, *guard, *guard, *call, failure=True)
        cert.write_bytes(original[:-1])
        run(*supplied, *edit, *call, failure=True)
        cert.write_bytes(original)
        alias.unlink()
        alias.symlink_to(cert)
        run("--require-cert", selector, alias, *edit, *call, failure=True)
        run("--derive-cert", "midpoint@byte-predicate-v1", *edit, *call, failure=True)
        assert cert.read_bytes() == original
        links.write_bytes(b"")
        target.symlink_to(cert)
        error = run(*edit, *supplied, *rooted, *locked, "--native", llc, probe, *call, failure=True)
        assert links.read_bytes() == b"   " and cert.read_bytes() == original + b" ", error
        assert b"stale benchmark certificate" in error, error
        target.unlink()
        # The original unrooted path must also withhold stale reports.
        src.write_text("module api; i32 go(i32 n){return n+3;}")
        links.write_bytes(b"")
        target.symlink_to(src)
        error = run("--replace", "n+3", "n+5", "--native", llc, probe, *call, failure=True, change=src)
        assert links.read_bytes() == b"   " and b"stale benchmark entry" in error
    print("File benchmarks passed rooted imports, private locks, native links and stale input rejection")


def bench_plans(planner):
    """All six benchmark modes have fixed positional fields and a numeric control tail."""
    edit = ["--replace", "quoted $from", "to\nline"]
    call = ["--call", "step", "-7", "true"]
    native = ["--native", "/bin/llc local", "/bin/ld"]
    root = ["--root", "root"]
    locked = ["--locked", "pin"]
    proof = ["--require-cert", "inc", "evidence"]
    derive = ["--derive-cert", "inc"]
    for project, rooted, pinned, backend in product((False, True), repeat=4):
        if project and rooted:
            continue
        for guard in ([], proof, derive):
            graph = project or rooted or pinned or bool(guard)
            if project:
                action = 246 if backend else 245
            elif graph:
                action = 244 if backend else 243
            else:
                action = 248 if backend else 247
            args = ["bench", "--project", "dir"] if project else ["bench", "source"]
            if rooted:
                args += root
            args += edit + guard
            if pinned:
                args += locked
            if backend:
                args += native
            if guard:
                args += ["--warmup", "0", "--samples", "256"]
            args += call

            def position(flag):
                return args.index(flag)+2 if flag in args else 0

            expected = [len(args), position("--project" if project else "--root"),
                        position("--locked"), 0]
            if project:
                expected += [61]
            expected += [action, position("--call")-1, position("--replace"), position("--native")]
            if guard == proof:
                expected += [47, position("--require-cert"), position("--require-cert")+1]
            elif guard == derive:
                expected += [235, position("--derive-cert"), 0]
            else:
                expected += [0, 0, 0]
            expected += [256, 0] if guard else [30, 3]
            if graph:
                expected += [int(pinned)]
            data = ("\0".join(args)+"\0\0").encode()
            assert invoke(planner, data, 0).split() == [str(i).encode() for i in expected], args
    # A partially valid request must never produce a usable prefix.
    for extra in (root + root, proof + derive, derive + proof, proof + proof, derive + derive,
                  ["--derive-cert", "fn@"], ["--require-cert", "bad!", "cert"],
                  locked + locked, native + native,
                  ["--samples", "0"], ["--warmup", "65"]):
        args = ["bench", "source", *edit, *extra, *call]
        assert not invoke(planner, ("\0".join(args)+"\0\0").encode(), 2), args
    print("Benchmark planner matched file, rooted and project controls for VM and native")


def bench_commands(folder):
    import json
    import shutil

    cli = folder / "bin/c100"
    tools = folder / "benchmark tools"
    tools.mkdir()
    for tool in ("cat", "cmp", "cp", "mktemp", "rm"):
        (tools / tool).symlink_to(shutil.which(tool))
    original = folder / 'benchmark "$ file.c100'
    source = b"""module edit;
i32 delta(i32 x) { return x+2; }
i32 go(i32 x) { return delta(x); }
i32 main() { return go(40); }
"""
    original.write_bytes(source)
    env = dict(PATH=str(tools), TMPDIR=str(folder), C100_LLC="/missing", C100_LD="/missing")

    def run(*args, failure=False):
        saved = original.read_bytes()
        p = subprocess.run([cli, "bench", original, *args], env=env,
                           capture_output=True, timeout=90)
        assert original.read_bytes() == saved and not list(folder.glob(".c100.*"))
        if failure:
            assert p.returncode == 2 and p.stderr and not p.stdout, (args, p)
            return
        assert not p.returncode and not p.stderr, (p.returncode, p.stderr[:500])
        r = json.loads(p.stdout)
        native = "--native" in args
        engine = "standalone-native" if native else "standalone-vm"
        assert r["schema"] == 1 and r["engine"] == engine
        n = r["samples"]
        times = r["times_us"]
        assert len(r["cold_us"]) == 2 and min(r["cold_us"]) >= 0
        assert len(times) == len(r["ready_us"]) == len(r["reused"]) == n
        assert all(0 <= a <= b for a, b in zip(r["ready_us"], times))
        assert r["p50_us"] == sorted(times)[(n-1)//2]
        assert r["p95_us"] == sorted(times)[(n*95-1)//100]
        assert r["peak_rss_kib"] > 0
        body_times(r)
        phases = r["phase_totals_us"]
        expected = {"snapshot", "lex", "declarations", "plan",
                    "bodies", "finish", "publish", "execute"}
        if native:
            expected.add("native")
            t = r["totals"]
            assert t["native_emitted"] + t["native_reused"] == t["semantic_checked"] + t["semantic_reused"]
        assert set(phases) == expected
        assert all(type(t) is int and t >= 0 for t in phases.values())
        assert sum(phases.values()) == sum(times)
        assert sum(times) - phases["execute"] == sum(r["ready_us"])
        assert sum(r["reused"]) == r["totals"]["semantic_reused"]
        return r

    call = ("--call", "go", "40")
    edit = ("--replace", "x+2", "x-1")
    for count, warm in [(1, 0), (6, 1), (21, 3)]:
        r = run(*edit, "--warmup", str(warm), "--samples", str(count), *call)
        assert (r["warmup"], r["samples"]) == (warm, count)
        assert r["results"] == [42, 39]
        assert r["reused"] == [2] * count and r["totals"]["semantic_checked"] == count
    llc = Path(shutil.which(os.environ.get("C100_LLC", "llc"))).resolve()
    ld = Path(shutil.which(os.environ.get("C100_LD", "ld"))).resolve()
    native = ("--native", llc, ld)
    fast = ("--samples", "4", "--warmup", "1")
    r = run(*edit, *native, *fast, *call)
    assert r["results"] == [42, 39] and r["reused"] == [2]*4
    assert r["totals"]["native_emitted"] == 4 and r["totals"]["native_reused"] == 8
    r = run("--replace", "module edit;", "module edit; // gap", *native, *fast, *call)
    assert r["results"] == [42, 42] and r["totals"]["native_emitted"] == 0
    for option in (("--native", "llc", ld), ("--native", llc, "/missing-ld"),
                   ("--native", "/bin/false", ld), ("--native", llc, "/bin/false"),
                   (*native, *native), (*fast, *native)):
        run(*edit, *option, *call, failure=True)
    for variant in ("x/0", "garbage", "true", "x*2147483647"):
        run("--replace", "x+2", variant, *native, *fast, *call, failure=True)
    # The largest request packet and longest distributions must not overlap.
    params = ",".join(f"i32 a{i}" for i in range(64))
    original.write_text(f"module many;i32 pick({params}){{return a63+1;}}")
    r = run("--replace", "a63+1", "a63+2", *native, "--samples", "256",
            "--warmup", "0", "--call", "pick", *map(str, range(64)))
    assert r["results"] == [64, 65] and r["totals"]["native_emitted"] == 256
    original.write_bytes(source)
    for variant in ("x+2", "x/0", "garbage", "true", "x*2147483647"):
        run("--replace", "x+2", variant, *call, failure=True)
    for prefix in ("x", "absent", "", "i32"):
        run("--replace", prefix, "1", *call, failure=True)
    for option in (("--warmup", "65"), ("--samples", "257"), ("--samples", "0"),
                   ("--warmup", "-1"), ("--samples", "1", "--samples", "1"), ("--native",)):
        run(*edit, *option, *call, failure=True)
    for args in [(), ("--call", "unknown"), ("--call", "go"),
                 ("--call", "go", "40\nquit"), ("--call", "go", "2147483648")]:
        run(*edit, *args, failure=True)
    run("--replace", "i32 delta", "u32 delta", *call, failure=True)
    original.write_bytes(source + b"// aaa")
    run("--replace", "aa", "b", *call, failure=True)
    original.write_bytes(source + b"\0")
    run(*edit, *call, failure=True)
    original.write_bytes(b"module unsigned;u64 result64(){return 18446744073709551615;}")
    r = run("--replace", "615", "614", "--samples", "2", "--call", "result64")
    assert r["results"] == [2**64 - 1, 2**64 - 2]
    # Timer wakeups and both joins must complete before the result
    # comparison. Dispatch progress must not overwrite the cold results.
    original.write_bytes((BUILD.parent / "examples/async.c100").read_bytes())
    async_edit = ("--replace", "identity(22)", "identity(23)")
    r = run(*async_edit, *fast, "--call", "answer")
    assert r["results"] == [42, 43]
    run(*async_edit, *fast, "--call", "identity", "20", failure=True)
    run(*async_edit, *fast, "--call", "answer", "1", failure=True)
    run(*async_edit, *native, *fast, "--call", "answer", failure=True)
    run("--replace", "identity(22)", "identity(1)", *fast, "--call", "answer", failure=True)
    original.write_bytes((BUILD.parent / "compiler/seed.c100").read_bytes())
    r = run("--replace", "48 <= c", "49 <= c", "--samples", "2", "--warmup", "0",
            "--call", "digit", "48")
    assert r["results"] == [1, 0] and min(r["reused"]) > 1000
    assert r["totals"]["semantic_checked"] >= 2
    assert min(r["body_totals_us"].values()) > 0, r
    print("Standalone bench passed clean results, compiler edits, counts, quantiles and rollback")


def imported_type_errors(folder, zero):
    """Compare the original cause and every application in hosted diagnostic order."""
    import json

    cli = folder / "bin/c100"
    with tempfile.TemporaryDirectory(prefix='templates "λ" ', dir=folder) as tmp:
        root = Path(tmp)
        lib = root / "library.c100"
        app, module = "demo", "library"
        header = f"module {app}; import {module}; // λ\r\n"
        target = "library.increase::<bool>(true)"

        def compare(entry, body, sites):
            entry.write_text(header + body)
            reports = []
            for tool in (zero, cli):
                proc = subprocess.run([tool, "check", entry, "--root", root, "--json"],
                                      env={"PATH": ""}, capture_output=True, timeout=15)
                assert proc.returncode == 1 and not proc.stderr, proc
                report = json.loads(proc.stdout)
                assert not report["ok"]
                rows = report["diagnostics"]
                assert len(rows) == len(sites)+1, report
                for row in rows:
                    assert row["code"] == "E0400" and row["severity"] == "error", row
                    if not row["message"].startswith("While specializing "):
                        message = row.pop("message")
                        assert row["file"] == str(lib) and message, row
                        assert lib.read_bytes()[row["start"]:row["end"]] == b"1", row
                calls = [r for r in rows if "message" in r]
                assert len(calls) == len(sites), report
                for row, (name, spelling) in zip(calls, sites):
                    assert row["file"] == str(entry) and row["message"] == f"While specializing '{name}'"
                    p = entry.read_bytes().index(spelling.encode())
                    assert (row["start"], row["end"]) == (p, p+len(spelling.encode())), row
                reports.append(report)
            assert reports[0] == reports[1], reports

        for prefix in ("pub T id<T>(T x){return x;}",
                       "struct Packet{u8 a;}; pub T first<T>(T x,T y){return x;}"):
            lib.write_text(f"module {module}; // 🍁\r\n" + prefix + " pub T increase<T>(T x){return x+1;}")
            for path in ("@entry.c100", "test.c100"):
                entry = root / path
                # A successful specialization and a duplicate use of the bad
                # one must not displace the first checked call's own span.
                compare(entry, "i32 ok(){return library.increase::<i32>(0);}"
                        f"bool bad(){{return ({target}) && {target};}}", [("increase", target)])
                compare(entry, "bool bad(){auto f=fn()->bool{return " + target +
                        ";};return f();}", [("increase", target)])
                compare(entry, "bool bad(){return (fn()->bool{return " + target +
                        ";})();}", [("increase", target)])
                compare(entry, "bool bad(){return wrap::<bool>(true);}"
                        "T wrap<T>(T n){return (library.increase)::<T>(n);}",
                        [("wrap", "wrap::<bool>(true)"), ("increase", "library.increase)::<T>(n)")])
        # A bad argument is the caller's own error. The concrete body
        # was never checked and contributes no use diagnostic.
        entry.write_text(header + "i32 f(){return library.increase::<i32>(true);}")
        for tool in (zero, cli):
            p = subprocess.run([tool, "check", entry, "--root", root, "--json"],
                               env={"PATH": ""}, capture_output=True, timeout=15)
            assert p.returncode == 1 and not p.stderr, p
            row, = json.loads(p.stdout)["diagnostics"]
            assert row["file"] == str(entry) and not row["message"].startswith("While specializing "), row


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder = Path(tmp)
        (folder / 'bin').mkdir()
        with tarfile.open(BUILD / (NAME + ".tar"), "r:") as archive:
            for tool in ("c100", "c100-plan", "c100-ir", "c100-lsp"):
                path = folder / "bin" / tool
                entry = archive.getmember(NAME + "/bin/" + tool)
                assert entry.isfile() and entry.mode == 0o755
                path.write_bytes(archive.extractfile(entry).read())
                path.chmod(0o700)
            catalogue = [Path(entry.name).relative_to(NAME) for entry in archive
                         if Path(entry.name).parent in (Path(NAME, "std"), Path(NAME, "examples"))
                         and entry.name.endswith(".c100")]
            corpus = [Path("tests/manifest.json"), Path("examples/network/peer.c100"), *catalogue,
                      *sorted(p.relative_to(BUILD.parent) for p in (BUILD.parent / "tests/cases").glob("*.c100"))]
            for rel in corpus:
                entry = archive.getmember(f"{NAME}/{rel}")
                assert entry.isfile() and entry.mode == 0o644
                path = folder / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archive.extractfile(entry).read())
                assert path.read_bytes() == (BUILD.parent / rel).read_bytes()
        bench_plans(folder/"bin/c100-plan")
        bench_commands(folder)
        rooted_bench_commands(folder)
        project_bench_commands(folder)
        callback_bench_commands(folder, BUILD / "c100")
        imported_type_errors(folder, BUILD / "c100")
        identity_commands(folder)
        discovery_metadata(folder)
        discovery_commands(folder)
        project_bindings(folder)
        source_limits(folder)
        installed_commands(folder)
        cache_admission(folder/"bin/c100-plan")
        native_cache(folder)
        native_publication_races(folder)
        locked_launch_edits(folder)
        thread_commands(folder)
        async_thread_commands(folder)
        threaded_native_tests(folder)
        manifest_commands(folder)
        manifest_lint(folder)
        project_commands(folder)
        project_test_edits(folder)
        project_backend_matrix(folder)
        project_eval(folder)
        freestanding_projects(folder)
        file_lock_publication(folder)
        project_lock_edits(folder)
        async_project_commands(folder)
        schedule_commands(folder)
        project_schedules(folder)
        stream_commands(folder)
        from test_seed_live import live_commands, project_live, reuse, guarded_live, shared_sessions, helper_growth, live_file_graph
        live_commands(folder)
        project_live(folder)
        project_live(folder, native=True)
        guarded_live(folder)
        shared_sessions(folder)
        helper_growth(folder)
        live_file_graph(folder)
        session_derivation(folder,BUILD / "c100")
        reuse(folder/"bin/c100-ir")
        loopback_commands(folder)
        project_loopback(folder)
        peer_commands(folder)
        for flag in ("--tcp-listen", "--udp-peer", "--tcp-serve"):
            endpoint_commands(folder, flag)
        resolver_commands(folder)
        certificate_cache(folder)
        proof_issue_schedule(folder)
        proof_publication_races(folder)
        certificate_publication(folder)
        installed_status_guards(folder)
        certificates(folder)
        rule_pins(folder)
        exact_pins(folder)
        file_replay_protocol(folder)
        proof_failure_protocol(folder)
        schedule_parser(folder / "bin/c100-plan")
        verify(folder / "bin/c100-plan")
        test_batch_protocol(folder / "bin/c100-plan")
        task_plans(folder / "bin/c100-plan")
        input_selectors(folder)
        exercise_tasks(folder)
        test_case_modes(folder)
        exercise_programs(folder)
        run_trace_commands(folder, BUILD / "c100")
        pinned_file_tests(folder, BUILD / "c100")
        test_pipeline_protocol(folder / "bin/c100-plan")
        exercise_optimizer(folder)
        export_tests(folder)
        export_projects(folder)
        export_selection(folder)
        export_evidence(folder)
