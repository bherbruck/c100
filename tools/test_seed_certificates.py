"""Exercise the standalone P1 issuer and checker against C100-CERT 1."""
import argparse
from fractions import Fraction
from itertools import permutations, product
import json
import operator
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "examples/midpoint.c100").read_bytes()


def run(folder, *cmd, data=b"", status=0):
    # The standalone commands run with no tools on PATH and no project files.
    p = subprocess.run(cmd, cwd=folder, input=data, capture_output=True,
                       timeout=20, env={"PATH": ""})
    assert p.returncode == status, (cmd, status, p.returncode, p.stdout[:300], p.stderr[:300])
    if status:
        assert not p.stdout, (cmd, p.stdout[:300])
        return p.stderr
    assert not p.stderr, p.stderr[:300]
    return p.stdout


OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge,
       "==": operator.eq, "!=": operator.ne}


def pair(rule, test, exits="xy", ty="i32", otherwise=False):
    selector = rule == "select"
    if selector:
        claim = "(c && result==x) || (!c && result==y)"
    else:
        op = "<=" if rule == "min" else ">="
        claim = f"result{op}x && result{op}y && (result==x || result==y)"
    suffix = f"return {exits[1]};"
    if otherwise:
        suffix = "else {" + suffix + "}"
    prefix = "bool c," if selector else ""
    return (f"module choose; {ty} f({prefix}{ty} x,{ty} y) #ensures({claim})"
            f"{{if({test}){{return {exits[0]};}} {suffix}}}").encode()


def clamp(first="x<a", second="x>b", exits="abx", ty="i32"):
    return (f"module choose; {ty} f({ty} x,{ty} a,{ty} b)"
            "#requires(a<=b)#ensures(a<=result && result<=b){"
            f"if({first}){{return {exits[0]};}} if({second}){{return {exits[1]};}}"
            f"return {exits[2]};}}").encode()


def check_orders(issue, replay, interchange):
    # Use the matrix sources with ordinary module names. Standard modules
    # can only claim their namespace under the installed project loader.
    scalars = (ROOT / "tests/replay/scalars.c100").read_bytes()
    interchange(scalars, "least")
    interchange(scalars, "greatest")
    for module, name in (("math", "clamp"), ("core", "select_u32")):
        source = (ROOT / f"std/{module}.c100").read_bytes().replace(b"module std.", b"module ")
        interchange(source, name)
    for ty in ("i8", "u8", "i16", "u16", "i32", "u32", "i64", "u64", "isize"):
        interchange(pair("min", "((y) >= (x))", ty=ty, otherwise=True), "f")
        interchange(pair("max", "x<y", "yx", ty), "f")
        interchange(pair("select", "!(c)", "yx", ty, True), "f")
        interchange(clamp("b<=x", "a>=x", "bax", ty), "f")

    def check(program, valid):
        result = issue(program, "f", int(not valid))
        if valid:
            assert json.loads(replay(program, result, "f"))["ok"]
        else:
            assert result.startswith(b"E0700"), (program, result)
        return int(valid)

    # Compare independently with concrete inputs, including ties, signed
    # extremes, swapped binders and duplicate reads of the same operand.
    domain = (-2**31, -3, 0, 2**31-1)
    pairs = list(product("xy", repeat=2))
    accepted = 0
    for rule, operation in (("min", min), ("max", max)):
        for op, (l, r), exits in product(OPS, pairs, pairs):
            valid = True
            for x, y in product(domain, repeat=2):
                values = dict(x=x, y=y)
                selected = exits[0] if OPS[op](values[l], values[r]) else exits[1]
                if values[selected] != operation(x, y):
                    valid = False
                    break
            accepted += check(pair(rule, l+op+r, exits), valid)
    assert accepted == 16
    for negated, exits in product((False, True), pairs):
        valid = all(exits[int(c == negated)] == ("x" if c else "y") for c in (False, True))
        accepted += check(pair("select", "!c" if negated else "c", exits), valid)
    assert accepted == 18
    for first, second in (("x<a", "x>b"), ("b<x", "a>=x"), ("x==a", "b!=x"), ("x<x", "a==b")):
        for exits in product("xab", repeat=3):
            valid = True
            for x, a, b in product(domain, repeat=3):
                if a > b:
                    continue
                v = dict(x=x, a=a, b=b)
                chosen = exits[2]
                for i, predicate in enumerate((first, second)):
                    if OPS[predicate[1:-1]](v[predicate[0]], v[predicate[-1]]):
                        chosen = exits[i]
                        break
                if not a <= v[chosen] <= b:
                    valid = False
                    break
            check(clamp(first, second, exits), valid)

    for program, tag, count in ((clamp(), b"ord ", 8), (pair("min", "x<y"), b"ext ", 3),
                                (pair("max", "x>y"), b"ext ", 3), (pair("select", "c"), b"sel ", 2)):
        good = interchange(program, "f")
        rows = [line for line in good.splitlines(True) if line.startswith(tag)]
        assert len(rows) == count

        def reject(proof, src=program):
            assert proof != good or src != program
            assert replay(src, proof, "f", 1).startswith(b"E0700")

        for row in rows:
            reject(good.replace(row, b""))
            for field in range(1, 5):
                words = row.split()
                words[field] = b"0" if words[field] != b"0" else b"1"
                reject(good.replace(row, b" ".join(words) + b"\n"))
        reject(good.replace(rows[0]+rows[1], rows[1]+rows[0]))
        reject(good.replace(rows[0], rows[1]))
        reject(good+rows[-1])
        reject(good.replace(tag, b"lin ", 1))
        reject(good.replace(b"i32", b"u32"))
        for old, new in ((b"i32", b"usize"), (b"return x;", b"return (x+0);"),
                         (b"return x;", b"#check(true);return x;"),
                         (b"#ensures", b"#requires(true)#ensures"),
                         (b"if(", b"x=x;if(")):
            changed = program.replace(old, new)
            assert issue(changed, "f", 1).startswith(b"E0700")
            reject(good, changed)
        # A different exit with all corresponding rows updated is a
        # consistent trace of an invalid claim. The checker must reject it.
        changed = program.replace(b"return x;", b"return y;")
        forged = good.replace(b"return x", b"return y")
        if tag == b"ord ":
            changed = program.replace(b"return a;", b"return x;")
            forged = good.replace(b"return a", b"return x")
        else:
            for row in rows:
                if row.endswith(b" 0 0\n"):
                    forged = forged.replace(row, row[:-2]+b"1\n")
            reject(good, program.replace(b"return y;", b"else {return y;}"))
        reject(forged, changed)

    for changed in (pair("min", "x<y").replace(b"result==y", b"result==x"),
                    pair("max", "x>y").replace(b" && (result==x || result==y)", b""),
                    pair("select", "c==true"), pair("select", "c").replace(b"!c &&", b"c &&"),
                    pair("min", "x<y && x==x"), clamp().replace(b"a<=b", b"a<b"),
                    clamp().replace(b"result<=b", b"result<=a")):
        assert issue(changed, "f", 1).startswith(b"E0700")


def check_ieee(issue, replay, interchange):
    product_src = (ROOT / "examples/numerical/accuracy.c100").read_bytes()
    multiply_add = (ROOT / "examples/numerical/multiply_add.c100").read_bytes()

    def reject_rows(source, name, good, tag, count):
        rows = [line for line in good.splitlines(True) if line.startswith(tag)]
        assert len(rows) == count
        for row in rows:
            for field, new in product(range(1, 5), (b"0", b"2147483647")):
                words = row.split()
                words[field] = new if words[field] != new else b"1"
                bad = good.replace(row, b" ".join(words)+b"\n", 1)
                assert replay(source, bad, name, 1).startswith(b"E0700")
        for bad in (good.replace(rows[0], b""), good.replace(rows[1], rows[0]),
                    good.replace(b"strict-ieee-v1", b"strict-ieee-v2"),
                    good.replace(b"nearest-even-gradual-v1", b"truncate-v1"),
                    good.replace(b"finite-result", b"finite-inputs")):
            assert replay(source, bad, name, 1).startswith(b"E0700")

    for source, name, tag, count in ((product_src, "product", b"prd ", 2),
                                     (multiply_add, "fused", b"fma ", 3),
                                     (multiply_add, "separate", b"mad ", 3)):
        reject_rows(source, name, interchange(source, name), tag, count)

    # Independently compute the half-gaps as rational numbers. These
    # include a power-of-two endpoint, equal exponents and a ten-binade gap.
    for width, precision in ((32, 24), (64, 53)):
        ty = f"f{width}"
        scale = 1 << (precision-19)
        source = product_src.replace(b"f64", ty.encode()).replace(b"1000000000", str(scale).encode())
        good = interchange(source, "product")
        assert Fraction(json.loads(replay(source, good, "product"))["halfGap"]) == Fraction(1, scale)
        too_tight = source.replace(f"1, {scale}".encode(), f"1, {scale+1}".encode())
        assert issue(too_tight, "product", 1).startswith(b"E0701")
        assert replay(too_tight, good, "product", 1).startswith(b"E0701")
        for a, b, c in ((1, 1, 1), (1, 1, 1000), (7, 9, 1), (1000, 1000, 1000)):
            p = precision-((a*b).bit_length()-1)
            z = precision-((a*b+c).bit_length()-1)
            evidence = []
            for rounds in (1, 2):
                bound = Fraction(1, 1 << z)
                if rounds == 2:
                    bound += Fraction(1, 1 << p)
                op = "fma(x,y,z)" if rounds == 1 else "x*y+z"
                quote = f"{bound.numerator},{bound.denominator}"
                code = (f"module ieee; {ty} f({ty} x,{ty} y,{ty} z)"
                        "#requires(finite(x)&&finite(y)&&finite(z))"
                        f"#requires(abs(x)<={a}.0&&abs(y)<={b}.0&&abs(z)<={c}.0)"
                        "#ensures(finite(result))"
                        "#ensures(abs(real(result)-(real(x)*real(y)+real(z)))"
                        f"<=rational({quote})){{return {op};}}").encode()
                proof = interchange(code, "f")
                report = json.loads(replay(code, proof, "f"))
                assert report["roundings"] == rounds
                assert Fraction(report["errorEnclosure"]) == bound
                assert report["inputRadii"] == [a, b, c]
                evidence.append((code, proof))
                wide = code.replace(quote.encode(), b"18446744073709551615,18446744073709551615")
                interchange(wide, "f")
                assert replay(wide, proof, "f", 1).startswith(b"E0700")
            fused, separate = evidence
            if a == b == c == 1:
                # The nested intrinsic now type-checks in both widths,
                # but does not prove the specified product of x and y.
                nested = fused[0].replace(b"fma(x,y,z)", b"fma(abs(fma(1,2,3)),y,z)")
                refusal = issue(nested, "f", 1)
                assert refusal.startswith(b"E0700") and replay(nested, fused[1], "f", 1) == refusal
            # Replace only the proof rows, retaining the source-matched
            # header. The arithmetic claim can be valid under both modes.
            switched = separate[1].split(b"\nmad ")[0]+b"\nmad "+fused[1].split(
                b"\nfma ", 1)[1].replace(b"\nfma ", b"\nmad ")
            assert replay(separate[0], switched, "f", 1).startswith(b"E0700")
            assert replay(separate[0], fused[1], "f", 1).startswith(b"E0700")
        # At an exact power-of-two join the gap doubles just outside
        # the admissible interval. Check every reachable exponent of
        # the product and sum. Use P = S/2 = 2^k whenever C fits.
        # The final box tests alignment at 1025 / 2^54 in binary64.
        boxes = [(1 << (k//2), 1 << ((k+1)//2), 1 << k if k <= 9 else 1)
                 for k in range(19)]
        boxes.extend((1 << (k//2), (1 << ((k+1)//2))-1, 1 << (k//2)) for k in range(11, 19))
        boxes.extend([(765, 685, 263), (1, 1, 1000)])
        for a, b, c in boxes:
            ab = a*b
            hp = Fraction(1 << (ab-1).bit_length(), 1 << (precision+1))
            hs = Fraction(1 << (ab+c-1).bit_length(), 1 << (precision+1))
            for name, op, bound in (("fused", "fma(x,y,z)", hs), ("separate", "x*y+z", hp+hs)):
                ratio = f"{bound.numerator},{bound.denominator}"
                code = (f"module box; {ty} {name}({ty} x,{ty} y,{ty} z)"
                        "#requires(finite(x)&&finite(y)&&finite(z))"
                        f"#requires(abs(x)<={a}.0&&abs(y)<={b}.0&&abs(z)<={c}.0)"
                        "#ensures(finite(result))"
                        "#ensures(abs(real(result)-(real(x)*real(y)+real(z)))"
                        f"<=rational({ratio})){{return {op};}}").encode()
                proof = interchange(code, name)
                assert Fraction(json.loads(replay(code, proof, name))["errorEnclosure"]) == bound
                maximum = (1 << 64)-1
                least = (bound.numerator*maximum + bound.denominator-1)//bound.denominator
                issue(code.replace(ratio.encode(), f"{least},{maximum}".encode()), name)
                tighter = code.replace(ratio.encode(), f"{least-1},{maximum}".encode())
                assert issue(tighter, name, 1).startswith((b"E0700", b"E0701"))
                if a == b == c == 1:
                    reject_rows(code, name, proof, b"mad " if name == "separate" else b"fma ", 3)
        # The linked product keeps its own, wider lemma. Reject both
        # stale edge data and any forged tighter proof of that lemma.
        unit = local_product().replace(b"f64", ty.encode()).replace(b"800.0", b"1.0").replace(b"12.0", b"1.0")
        unit = unit.replace(b"1000000000", str(scale).encode()).replace(
            b"1, 8589934592", f"3, {1 << (precision+1)}".encode())
        linked_proof = interchange(unit, "blend")
        assert f"pad {precision+1} {precision} 3 {precision+1}".encode() in linked_proof
        reject_rows(unit, "blend", linked_proof, b"prd ", 2)
        reject_rows(unit, "blend", linked_proof, b"pad ", 4)
        # Widening x now produces a concrete counterexample before the
        # verifier can inspect the supplied certificate.
        wider = unit.replace(b"1.0", b"2.0", 1)
        refuted = issue(wider, "blend", 1)
        assert refuted.startswith(b"E0701")
        assert replay(wider, linked_proof, "blend", 1) == refuted
        # With a valid bound on the wider box the old evidence must still
        # fail as stale, even though a fresh certificate checks both ways.
        valid = wider.replace(b"rational(3,", b"rational(6,", 1)
        assert interchange(valid, "blend") != linked_proof
        assert replay(valid, linked_proof, "blend", 1).startswith(b"E0700")
    good = issue(product_src, "product")
    for old, new in ((b"return x * y;", b"return y * x;"),
                     (b"return x * y;", b"#check(true);return x * y;"),
                     (b"1000.0", b"999.0"), (b"1000000000", b"0"),
                     (b"real(x)", b"real(y)")):
        changed = product_src.replace(old, new, 1)
        assert issue(changed, "product", 1) == replay(changed, good, "product", 1)
    # A helper call requires its own evidence and ordered argument binding.
    linked = local_product()
    good = interchange(linked, "blend")
    assert good.count(b"C100-DEPENDENCY") == 1
    # Shape failures precede arithmetic replay. Stale valid evidence
    # cannot discharge a changed leaf or a reordered call. Even a
    # refutable bound cannot yield a witness for an invalid expression.
    tight = linked.replace(b"1000000000)", b"17179869185)")
    for broken in (tight.replace(b"product(x, y)", b"product(y, x)"),
                   tight.replace(b"return x * y;", b"return x + y;")):
        lo = broken.index(b"#ensures(abs(real")
        hi = broken.index(b"\n", lo)
        denial = f"E0700 at [{lo},{hi})\n".encode()
        assert issue(broken, "blend", 1) == replay(broken, good, "blend", 1) == denial
    assert issue(linked, "blend") == good
    reject_rows(linked, "blend", good, b"prd ", 2)
    reject_rows(linked, "blend", good, b"pad ", 4)
    dep = good.index(b"C100-DEPENDENCY")
    prd = good.index(b"prd ")
    pad = good.index(b"pad ")
    for bad in (good[:dep]+good[pad:], good[:prd]+good[pad:], good[:pad],
                good[:prd]+good[pad:]+good[prd:pad], good[:pad]+good[prd:],
                good.replace(b"call p product_add product x y", b"call p product_add product y x"),
                good.replace(b"product-replayed", b"assumed"),
                good.replace(b"signature 3 0 0", b"signature 1 0 0", 1),
                good[:dep]+good[dep:].replace(b"signature 3 0 0", b"signature 1 0 0"),
                good.replace(b"1000000000)", b"999999999)")):
        assert bad != good and replay(linked, bad, "blend", 1).startswith(b"E0700")
    for attr in (b"", b"#pure", b"pub #noalloc", b"pub #noblock", b"#effects(io)",
                 b"pub #pure #terminates #noblock #noalloc"):
        data = linked.replace(b"pub #pure", attr)
        interchange(data, "blend")
        assert replay(data, good, "blend", 1).startswith(b"E0700")
    for data in (linked.replace(b"product(x, y)", b"product(y, x)"),
                 linked.replace(b"return x * y;", b"return y * x;"),
                 linked.replace(b"1000000000)", b"17179869185)")):
        assert issue(data, "blend", 1) == replay(data, good, "blend", 1)
    for data in (linked.replace(b"1000000000)", b"999999999)"),
                 linked.replace(b"product(x, y)", b"x*y"),
                 linked.replace(b"product(", b"other(")):
        interchange(data, "blend")
        assert replay(data, good, "blend", 1).startswith(b"E0700")
    single = linked.replace(b"f64", b"f32").replace(b"1000000000)", b"32)").replace(
        b"8589934592)", b"16)")
    interchange(single, "blend")
    assert replay(single, good, "blend", 1).startswith(b"E0700")


def local_product():
    caller = (ROOT / "examples/numerical/product_add.c100").read_bytes()
    helper = (ROOT / "examples/numerical/accuracy.c100").read_bytes()
    local = caller.replace(b"import accuracy;", b"").replace(b"accuracy.product", b"product")
    return local + helper.split(b";", 1)[1]


def field_publication(stream,zero):
    # A new proof for a different bit offset is valid in isolation.
    # A pinned session must still keep the previous image and revision.
    pinned_layout(stream,zero,"pick@unsigned-field-v1=64:32:8",extract_bits(64,8,32),
                  b"/4294967296",b"/65536","call pick 4294967296",1)
    pinned_layout(stream,zero,"pick@unsigned-pack-v1=32:8:21:8:10:8",
                  pack_src(32,8,21,8,10,8,"pick"),b"*2097152",b"*4194304",
                  "call pick 1 2 3",(1<<21)|(2<<10)|3)


def pinned_layout(stream,zero,pin,decl,old,new,call,value):
    data = b"module packed;"+decl+b"i32 revision(){return 1;}"
    with tempfile.TemporaryDirectory(prefix="field guards ") as tmp:
        src,proof = Path(tmp)/"packed.c100",Path(tmp)/"field.cert"

        def update(body):
            src.write_bytes(body)
            proof.write_bytes(run(tmp,stream,"--certify","pick",data=body))

        def request(line=None):
            if line:
                proc.stdin.write(line.encode()+b"\n")
                proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        for driver,command in ((stream,"--live"),(zero,"live")):
            for guard in (("--derive-cert",pin),("--require-cert",pin,proof)):
                update(data)
                with subprocess.Popen([driver,command,src,*guard],stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE,stderr=subprocess.PIPE,env={"PATH":""}) as proc:
                    try:
                        assert request()["revision"]==1
                        assert request(call)["value"]==value
                        update(data.replace(old,new))
                        assert not request("reload 1")["ok"]
                        assert request(call)["value"]==value
                        update(data.replace(b"return 1;",b"return 2;"))
                        assert request("reload 1")["revision"]==2
                        assert request("call revision")["value"]==2
                        proc.stdin.write(b"quit\n")
                        proc.stdin.flush()
                        assert proc.wait(timeout=5)==0 and not proc.stderr.read()
                    finally:
                        if proc.poll() is None:
                            proc.kill()


def guarded_replay(stream):
    def request(command=None):
        if command:
            proc.stdin.write(command.encode()+b"\n")
            proc.stdin.flush()
        return json.loads(proc.stdout.readline())

    # Optional integration with the guarded live service. Each accepted
    # revision has an independently readable integer result for rollback.
    data = (ROOT / "examples/numerical/multiply_add.c100").read_bytes()
    data += b"\ni32 revision(){return 1;}\n"
    with tempfile.TemporaryDirectory(prefix="guarded ieee ") as tmp:
        src = Path(tmp) / "run.c100"
        proof = Path(tmp) / "run.cert"
        issue = [stream, "--certify", "separate"]
        good = run(tmp, *issue, data=data)
        src.write_bytes(data)
        proof.write_bytes(good)
        with subprocess.Popen([stream, "--live", src, "--require-cert", "separate", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            try:
                assert request()["revision"] == 1
                for invalid in (good[:-1], good.replace(b"mad 34", b"mad 2147483647"),
                                run(tmp, stream, "--certify", "fused", data=data)):
                    proof.write_bytes(invalid)
                    assert not request("reload 1")["ok"]
                    assert request("call revision")["value"] == 1
                proof.write_bytes(good)
                updated = data.replace(b"return x * y + z;", b"return fma(x,y,z);").replace(b"return 1;", b"return 2;")
                src.write_bytes(updated)
                assert not request("reload 1")["ok"]
                assert request("call revision")["value"] == 1
                proof.write_bytes(run(tmp, *issue, data=updated))
                assert request("reload 1")["revision"] == 2
                assert request("call revision")["value"] == 2
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stderr.read()
            finally:
                if proc.poll() is None:
                    proc.kill()

        # A complete caller proof cannot authorize a changed child.
        linked = local_product()
        src.write_bytes(linked)
        good = run(tmp, stream, "--certify", "blend", data=linked)
        for cert, expected in ((good, 0), (good.replace(b"prd 52", b"prd 23"), 1)):
            proof.write_bytes(cert)
            p = subprocess.run([stream, "--live", src, "--require-cert", "blend", proof],
                               input=b"quit\n", capture_output=True, env={"PATH": ""}, timeout=10)
            assert p.returncode == expected and json.loads(p.stdout)["ok"] == (expected == 0)

        chain = (b"module sample;" + interval_fn("half", "x+(y-x)/2") +
                 interval_fn("range", "half(x,half(x,y))"))
        src.write_bytes(chain)
        proof.write_bytes(run(tmp, stream, "--certify", "range", data=chain))
        with subprocess.Popen([stream, "--live", src, "--require-cert", "range", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            assert request("call range 0 36")["value"] == 9
            changed = chain.replace(b"/2", b"/3")
            src.write_bytes(changed)
            assert not request("reload 1")["ok"]
            assert request("call range 0 36")["value"] == 9
            proof.write_bytes(run(tmp, stream, "--certify", "range", data=changed))
            assert request("reload 1")["revision"] == 2
            assert request("call range 0 36")["value"] == 4
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # On a changed literal the old proof cannot authorize the new
        # behavior, even if only one byte changes inside the same window.
        app = (b"module bytes;" + window(b"\x00\xff") +
               b"i32 main(){u8[2] a=[0,255];if(test(view(a,0,2),0,2)){return 1;}return 0;}")
        src.write_bytes(app)
        good = run(tmp, stream, "--certify", "test", data=app)
        proof.write_bytes(good)
        with subprocess.Popen([stream, "--live", src, "--require-cert", "test", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            assert request("call main")["value"] == 1
            changed = app.replace(b"]==255", b"]==254")
            src.write_bytes(changed)
            assert not request("reload 1")["ok"]
            assert request("call main")["value"] == 1
            updated = run(tmp, stream, "--certify", "test", data=changed)
            proof.write_bytes(updated.replace(b"lit 1 1 0 254", b"lit 1 1 1 254"))
            assert not request("reload 1")["ok"]
            assert request("call main")["value"] == 1
            proof.write_bytes(updated)
            assert request("reload 1")["revision"] == 2
            assert request("call main")["value"] == 0
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # Changing the modulus changes both the bound and all results.
        # Require a matching table before switching to the new revision.
        app = (b"module mapped;u8 f(u8 x){u8 d=x%16;if(d<10){return d;}return 99;}"
               b"i32 main(){return cast<i32>(f(15));}")
        src.write_bytes(app)
        proof.write_bytes(run(tmp, stream, "--certify", "f", data=app))
        with subprocess.Popen([stream, "--live", src, "--require-cert", "f", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            assert request("call main")["value"] == 99
            changed = app.replace(b"%16", b"%10")
            src.write_bytes(changed)
            assert not request("reload 1")["ok"]
            assert request("call main")["value"] == 99
            updated = run(tmp, stream, "--certify", "f", data=changed)
            assert updated.endswith(b" 0 0\n")
            proof.write_bytes(updated[:-2]+b"1\n")
            assert not request("reload 1")["ok"]
            assert request("call main")["value"] == 99
            proof.write_bytes(updated)
            assert request("reload 1")["revision"] == 2
            assert request("call main")["value"] == 5
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # An old proof still predicts the same byte and ordinal after an
        # unused member rename. The exact enum premise must block reload.
        app = (b"module mapped;enum Fault{Invalid,Other};"
               b"Result<u8,Fault> read(u8 x){if(x<10){return Ok(x+48);}return Err(Fault.Invalid);}"
               b"i32 revision(){return 1;}")
        src.write_bytes(app)
        proof.write_bytes(run(tmp, stream, "--certify", "read", data=app))
        with subprocess.Popen([stream, "--live", src, "--require-cert", "read", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            changed = app.replace(b"Other", b"Changed").replace(b"return 1;", b"return 2;")
            src.write_bytes(changed)
            assert request("reload 1")["diagnostics"][0]["code"] == "E0700"
            assert request("call revision")["value"] == 1
            proof.write_bytes(run(tmp, stream, "--certify", "read", data=changed))
            assert request("reload 1")["error"] == "incompatible interface"
            assert request("call revision")["value"] == 1
            changed = changed.replace(b"Changed", b"Other").replace(b"Fault.Invalid", b"Fault.Other")
            src.write_bytes(changed)
            proof.write_bytes(run(tmp, stream, "--certify", "read", data=changed))
            assert request("reload 1")["revision"] == 2
            assert request("call revision")["value"] == 2
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # Replaying a stale affine bound must not replace the running
        # arithmetic, even if the edited code passes ordinary checking.
        app = (b"module shift;i32 next(i32 x)#requires(0<=x&&x<=40)"
               b"#ensures(0<=result&&result<=42){return x+1;}")
        src.write_bytes(app)
        good = run(tmp,stream,"--certify","next",data=app)
        proof.write_bytes(good)
        with subprocess.Popen([stream,"--live",src,"--require-cert","next",proof],
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            for new,cert in ((b"x+2",good),(b"x+3",good.replace(b"v1+1",b"v1+3"))):
                src.write_bytes(app.replace(b"x+1",new))
                proof.write_bytes(cert)
                assert request("reload 1")["diagnostics"][0]["code"] == "E0700"
                assert request("call next 40")["value"] == 41
            changed = app.replace(b"x+1",b"x+2")
            src.write_bytes(changed)
            proof.write_bytes(run(tmp,stream,"--certify","next",data=changed))
            assert request("reload 1")["revision"] == 2
            assert request("call next 40")["value"] == 42
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # A fresh child with a stale root and a fully stale artifact both
        # fail. Execute the old revision after each rejection, then the new.
        for name,source,old,new,probe,tag,before,after in (
                ("allowed", RANGE_SOURCE, b"x<20", b"x<21",
                 b"i32 probe(){u8[2] a=[20,219];if(allowed(view(a,0,2),0,2)){return 1;}return 0;}",
                 b"\nrng ", 1, 0),
                ("prefix", PREFIX_SOURCE, b">=48", b">=49",
                 b"i32 probe(){u8[2] a=[48,49];return cast<i32>(prefix(view(a,0,2),0));}",
                 b"\npfx ", 2, 0),
                ("unit", MAPPED_SOURCE, b"*16", b"*17",
                 b"i32 probe(){u8[2] a=[12,14];return cast<i32>(unit(view(a,0,2),0));}",
                 b"\nwin ", 151, 160)):
            src.write_bytes(source+probe)
            good = run(tmp,stream,"--certify",name,data=source+probe)
            proof.write_bytes(good)
            with subprocess.Popen([stream,"--live",src,"--require-cert",name,proof],
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  env={"PATH": ""}) as proc:
                assert request()["revision"] == 1
                changed = source.replace(old,new)+probe
                src.write_bytes(changed)
                fresh = run(tmp,stream,"--certify",name,data=changed)
                for invalid in (good,fresh[:fresh.index(tag)]+good[good.index(tag):]):
                    proof.write_bytes(invalid)
                    assert request("reload 1")["diagnostics"][0]["code"] == "E0700"
                    assert request("call probe")["value"] == before
                proof.write_bytes(fresh)
                assert request("reload 1")["revision"] == 2
                assert request("call probe")["value"] == after
                proc.stdin.write(b"quit\n")
                proc.stdin.flush()
                assert proc.wait(timeout=5) == 0 and not proc.stderr.read()

        # Changing significance needs fresh evidence even when both
        # revisions pass ordinary bounds and termination checks.
        probe = (b"i32 probe(){u8[4] bytes=[0,0,0,0];"
                 b"match(convert(view_mut(bytes,0,4),0,16909060)){"
                 b"Ok(next)=>{return cast<i32>(bytes[0]);}Err(code)=>{return -1;}}}")
        app = codec_source(True)+probe
        src.write_bytes(app)
        proof.write_bytes(run(tmp, stream, "--certify", "convert", data=app))
        with subprocess.Popen([stream, "--live", src, "--require-cert", "convert", proof],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              env={"PATH": ""}) as proc:
            assert request()["revision"] == 1
            assert request("call probe")["value"] == 4
            changed = codec_source(True, order="big")+probe
            src.write_bytes(changed)
            assert not request("reload 1")["ok"]
            assert request("call probe")["value"] == 4
            updated = run(tmp, stream, "--certify", "convert", data=changed)
            proof.write_bytes(updated.replace(b"wrt 5 6 0 14", b"wrt 5 6 1 14"))
            assert not request("reload 1")["ok"]
            assert request("call probe")["value"] == 4
            proof.write_bytes(updated)
            assert request("reload 1")["revision"] == 2
            assert request("call probe")["value"] == 1
            proc.stdin.write(b"quit\n")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0 and not proc.stderr.read()


def interval_fn(name, expression):
    return (f"#pure u32 {name}(u32 x,u32 y)#requires(x<=y)"
            f"#ensures(x<=result&&result<=y){{return {expression};}}").encode()


def check_calls(issue, replay, interchange):
    base = b"module local;" + interval_fn("half", "x+(y-x)/2")

    def compose(expr):
        return base + interval_fn("range", expr)

    for width in ("u8", "u16", "u32"):
        for expr in ("half(x,half(x,y))", "half(half(x,y),y)", "half(half(x,x),half(y,y))",
                     "half(x," * 8 + "y" + ")" * 8):
            interchange(compose(expr).replace(b"u32", width.encode()), "range")
    # A complete row and header cannot jointly assume the reverse order.
    good = interchange(compose("half(x,y)"), "range")
    reversed_proof = good.replace(b"half 0 1", b"half 1 0").replace(b"use 1 0 1 2", b"use 1 1 0 2")
    bad = compose("half(y,x)")
    assert issue(bad, "range", 1) == replay(bad, reversed_proof, "range", 1)
    for expr in ("range(x,y)", "x", "half(x,y)+1", "half(y,half(x,y))", "half(half(y,y),half(x,x))",
                 "half(half(x,y),x)", "half(x," * 9 + "y" + ")" * 9):
        program = compose(expr)
        assert issue(program, "range", 1) == replay(program, good, "range", 1)
    mutual = b"module local;" + interval_fn("range", "other(x,y)") + interval_fn("other", "range(x,y)")
    generic = (b"module local;" + interval_fn("half<T>", "x+(y-x)/2").replace(b"u32", b"T") +
               interval_fn("range", "half::<u32>(x,y)"))
    for unsupported in (mutual, generic):
        refusal = issue(unsupported, "range", 1)
        assert refusal.startswith(b"E0700") and refusal == replay(unsupported, good, "range", 1)
    # Two wrappers share a leaf. Each dependency occurs only once. The
    # first occurrence of a target determines its ID within that body.
    diamond = (base + interval_fn("low", "half(x,x)") + interval_fn("high", "half(y,y)") +
               interval_fn("range", "half(low(x,x),high(y,y))"))
    bundle = interchange(diamond, "range")
    assert bundle.count(b"C100-DEPENDENCY 1") == 3 and bundle.count(b"lin ") == 5
    assert bundle.endswith(b"use 1 0 0 2\nuse 2 1 1 3\nuse 3 2 3 4\n")
    for line in bundle.splitlines(True):
        if line.startswith((b"use ", b"lin ")):
            for j in range(1, 5):
                words = line.split()
                words[j] = b"2147483647"
                forged = bundle.replace(line, b" ".join(words)+b"\n", 1)
                assert replay(diamond, forged, "range", 1).startswith(b"E0700")
    # Intermediate proofs are checked even when the root's rows match.
    changed = diamond.replace(b"half(x,x)", b"half(y,x)")
    forged = bundle.replace(b"call 2 local half 0 0", b"call 2 local half 1 0", 1)
    forged = forged.replace(b"use 1 0 0 2", b"use 1 1 0 2", 1)
    assert issue(changed, "range", 1) == replay(changed, forged, "range", 1)
    for length, calls in ((16, 1), (17, 1), (16, 8)):
        chain = base
        target = "half"
        for i in range(1, length):
            expr = f"{target}(x," * calls + "y" + ")" * calls
            target = f"level{i}"
            chain += interval_fn(target, expr)
        if length == 16 and calls == 1:
            assert interchange(chain, target).count(b"C100-DEPENDENCY 1") == 15
        else:
            assert issue(chain, target, 1).startswith(b"E0700")


def project_proofs(folder, stream, zero):
    """Independent exchange over actual project and evidence descriptors."""
    graph = folder / "lib $ modules"
    nested = graph / "numbers"
    nested.mkdir(parents=True)
    src = folder / "entry.c100"
    helper = nested / "accuracy.c100"
    extra = graph / "extra.c100"
    pin = folder / "project pin"
    proof = folder / "evidence"
    main = (ROOT / "examples/numerical/product_add.c100").read_bytes()
    product = (ROOT / "examples/numerical/accuracy.c100").read_bytes()
    # Resolve the helper through a shared import. A same-named declaration
    # in another file must not supply the module name or signature.
    main = main.replace(b"import accuracy;", b"import extra; import numbers.accuracy;")
    product = product.replace(b"module accuracy;", b"module numbers . /* join */ accuracy;")
    src.write_bytes(main)
    helper.write_bytes(product)
    extra.write_bytes(b"module extra; import numbers.accuracy; pub i32 product(){return 42;}")
    pin.touch()
    proof.touch()

    def command(mode, name="blend", status=0):
        script = 'exec "$1" "$2" "$3" < "$4" 3< "$5" 4< "$6" 5< "$7" 6< "$8"'
        if mode == "--lock-project":
            script = 'exec "$1" "$2" < "$4" 3< "$5" 4< "$6"'
        return run(folder, "/bin/sh", "-c", script, "proof", stream, mode, name,
                   src, graph, ROOT, pin, proof, status=status)

    pin.write_bytes(command("--lock-project"))
    run(folder, zero, "prove", src, "--root", graph, "--certify", "blend", "-o", proof, "--json")
    good = proof.read_bytes()
    assert b"call p numbers.accuracy product x y" in good
    expected = json.loads(run(folder, zero, "replay-proof", src, "blend", proof, "--root", graph, "--json"))
    expected.pop("trusted")
    goals = command("--proof-goals-project-locked")
    assert goals.startswith(b"C100-CERT 1\n") and goals.endswith(b"\0")
    assert goals.count(b"C100-LEMMA 1\n") == 2
    for issue, replay in (("--certify-project", "--replay-proof-project"),
                          ("--certify-project-locked", "--replay-proof-project-locked"),
                          ("--editor-certify", "--editor-replay")):
        assert command(issue) == good
        report = json.loads(command(replay))
        report.pop("trusted")
        assert report == expected
        assert report["dependencies"][0]["module"] == "numbers.accuracy"
        assert command(issue, "product", 1) == b"E0700 at [0,0)\n"
        for invalid in (good[:-1], good+b"\0", b"", b"x"*8193,
                        good.replace(b"numbers.accuracy", b"extra"),
                        good.replace(b"prd 52", b"prd 23")):
            assert invalid != good
            proof.write_bytes(invalid)
            assert command(replay, status=1).startswith(b"E0700 ")
        proof.write_bytes(good)
    # No import authority is granted by the original single-file modes.
    assert run(folder, stream, "--certify", "blend", data=main, status=1).startswith(b"E0301 ")
    helper.write_bytes(product+b"\n")
    assert command("--proof-goals-project-locked", status=1).startswith(b"E0304 ")
    assert command("--certify-project") == good
    assert command("--replay-proof-project-locked", status=1).startswith(b"E0304 ")
    helper.write_bytes(product.replace(b"1000000000)", b"999999999)"))
    assert command("--replay-proof-project", status=1).startswith(b"E0700 ")
    assert command("--certify-project-locked", status=1).startswith(b"E0304 ")
    helper.write_bytes(product.replace(b"return x * y;", b"return y * x;"))
    assert command("--certify-project", status=1) == command("--replay-proof-project", status=1)
    helper.write_bytes(product)
    extra.write_bytes(extra.read_bytes()+b"void invalid(){#prove(false);}")
    assert command("--certify-project", status=1) == command("--replay-proof-project", status=1)
    extra.unlink()
    extra.symlink_to(helper)
    assert command("--certify-project", status=1).startswith(b"E0301 ")

    # An actual installed module and a second imported module sharing
    # that declaration form a postorder graph, independent of DFS import order.
    extra.unlink()
    extra.write_bytes(b"module extra; import std.math; pub " +
                      interval_fn("lower", "math.midpoint(x,math.midpoint(x,y))"))
    src.write_bytes(b"module app; import extra; import std.math;" +
                    interval_fn("range", "math.midpoint(extra.lower(x,y),y)"))
    pin.write_bytes(command("--lock-project"))
    run(folder, zero, "prove", src, "--root", graph, "--certify", "range", "-o", proof, "--json")
    good = proof.read_bytes()
    assert command("--certify-project-locked", "range") == good
    actual = json.loads(command("--replay-proof-project-locked", "range"))
    assert [d["module"] for d in actual["dependencies"]] == ["std.math", "extra"]
    assert actual["rule"] == "ordered-calls-v1"
    for old, new in ((b"call 3 std.math midpoint 2 1", b"call 3 std.math midpoint 1 2"),
                     (b"signature 11", b"signature 3"), (b"use 2 2 1 3", b"use 1 2 1 3"),
                     (b"return 3", b"return 2"), (b"/2", b"/3")):
        forged = good.replace(old,new,1)
        proof.write_bytes(forged)
        assert forged != good and command("--replay-proof-project", "range", 1).startswith(b"E0700")


    # A checked predicate can be called from two modules. Its complete
    # set is a premise in each, with only one copy in the final bundle.
    helper.write_bytes(b"module numbers.accuracy; pub bool digit(u8 x){return x>=48 && x<=57;}")
    extra.write_bytes(b"module extra; import numbers.accuracy;"
                      b"pub bool saved(u8 x){return accuracy.digit(x)||x==65;}")
    src.write_bytes(b"module app; import extra; import numbers.accuracy;"
                    b"bool test(u8 c){return extra.saved(c)||accuracy.digit(c);}")
    pin.write_bytes(command("--lock-project"))
    run(folder, zero, "prove", src, "--root", graph, "--certify", "test", "-o", proof, "--json")
    good = proof.read_bytes()
    assert command("--certify-project-locked", "test") == good and good.count(b"\nset ")==12
    result = json.loads(command("--replay-proof-project-locked", "test"))
    assert result["acceptedBytes"] == sorted(b"0123456789A")
    assert [d["function"] for d in result["dependencies"]] == ["digit", "saved"]
    helper.write_bytes(helper.read_bytes().replace(b"x>=48",b"x>=49"))
    assert command("--replay-proof-project-locked", "test", 1).startswith(b"E0304")
    assert command("--replay-proof-project", "test", 1).startswith(b"E0700")

    # A range can call two imported predicates sharing one leaf.
    # Even a semantically equivalent edit must invalidate old evidence.
    src.write_bytes(b"module app;import extra;import numbers.accuracy;" +
                    RANGE_BODY.replace(b"!valid(x)||low(x)",b"!(extra.saved(x)||accuracy.digit(x))"))
    pin.write_bytes(command("--lock-project"))
    run(folder,zero,"prove",src,"--root",graph,"--certify","allowed","-o",proof,"--json")
    good = proof.read_bytes()
    assert command("--certify-project-locked","allowed") == good
    result = json.loads(command("--replay-proof-project-locked","allowed"))
    assert result["acceptedBytes"] == sorted(b"123456789A")
    assert [d["module"] for d in result["dependencies"]] == ["numbers.accuracy","extra"]
    helper.write_bytes(helper.read_bytes().replace(b"x>=49",b"x>48"))
    assert command("--replay-proof-project-locked","allowed",1).startswith(b"E0304")
    assert command("--replay-proof-project","allowed",1).startswith(b"E0700")
    pin.write_bytes(command("--lock-project"))
    proof.write_bytes(command("--certify-project-locked","allowed"))
    assert proof.read_bytes()!=good
    assert json.loads(command("--replay-proof-project-locked","allowed")) == result

    # Same enum spelling and ordinal, different defining modules.
    # A changed but unused error alternative also invalidates the proof.
    helper.write_bytes(b"module numbers.accuracy; pub enum Reason{Invalid,Missing};")
    extra.write_bytes(b"module extra; pub enum Reason{Invalid,Missing};")
    app = (b"module app; import extra; import numbers.accuracy;"
           b"Result<u8,accuracy.Reason> read(u8 x){if(x==0){return Err(accuracy.Reason.Invalid);}"
           b"return Ok(x-1);}")
    src.write_bytes(app)
    pin.write_bytes(command("--lock-project"))
    run(folder, zero, "prove", src, "--root", graph, "--certify", "read", "-o", proof, "--json")
    good = proof.read_bytes()
    assert command("--certify-project-locked", "read") == good
    actual = json.loads(command("--replay-proof-project-locked", "read"))
    assert actual["errorType"] == "numbers.accuracy.Reason"
    assert actual["errorMembers"] == ["Invalid","Missing"]
    src.write_bytes(app.replace(b"accuracy.Reason", b"extra.Reason"))
    assert command("--replay-proof-project", "read", 1).startswith(b"E0700")
    src.write_bytes(app)
    helper.write_bytes(helper.read_bytes().replace(b"Missing", b"Unused"))
    assert command("--replay-proof-project-locked", "read", 1).startswith(b"E0304")
    assert command("--replay-proof-project", "read", 1).startswith(b"E0700")


def window(data, name="test"):
    tests = ["a[s]=="+str(data[0])] + [f"a[s+{j}]=={x}" for j,x in enumerate(data[1:],1)]
    return (f"bool {name}(slice<u8> a,usize s,usize e){{"
            f"if(e>a.len||s>e||e-s!={len(data)}){{return false;}}"
            "return "+" && ".join(tests)+";}").encode()


def codec_source(writing=False, width=32, order="little"):
    n = width // 8
    word = f"u{width}"
    ty = "usize" if writing else word
    flags = "#effects(external)" if writing else "#pure"
    data = "slice_mut" if writing else "slice"
    extra = f",{word} v" if writing else ""
    src = ("module codec;pub enum Failure{InvalidOffset,Truncated};"
           f"pub {flags} #terminates Result<{ty},Failure> convert({data}<u8> a,usize p{extra}){{"
           "if(p>a.len){return Err(Failure.InvalidOffset);}"
           f"if(a.len-p<{n}){{return Err(Failure.Truncated);}}")
    for i in range(n):
        index = f"p+{i}" if i else "p"
        if writing:
            weight = 256**(i if order == "little" else n-i-1)
            term = f"(v/{weight})" if weight != 1 else "v"
            src += f"a[{index}]=cast<u8>({term}%256);"
        else:
            src += f"{word} b{i}=cast<{word}>(a[{index}]);"
    if writing:
        value = f"p+{n}"
    else:
        digits = list(range(n))
        if order == "little":
            digits.reverse()
        value = f"b{digits[0]}"
        for i in digits[1:]:
            value = f"({value}*256+b{i})"
    return (src + f"return Ok({value});}}").encode()


CURSOR_CASES = {
    "locate": ("slice-scan-v2", "ind", 15, """#pure #terminates
        usize locate(slice<u16> a,u16 v) #ensures(result<=a.len){
        usize i=0;while(i<a.len)#invariant(i<=a.len)#decreases(a.len-i){
        if(a[i]==v){return i;}i=i+1;}return a.len;}"""),
    "set_all": ("slice-fill-v1", "fil", 12, """#effects(external) #terminates
        void set_all(i16 v,slice_mut<i16> a){usize i=0;
        while(a.len>i)#invariant(i<=a.len)#decreases(a.len-i){
        a[i]=v;i=i+1;}return;}"""),
    "order": ("slice-compare-v1", "lex", 20, """#pure #terminates
        i32 order(slice<i16> a,slice<i16> b)
        #ensures(-1<=result&&result<=1)#ensures(result!=0||a.len==b.len){
        usize i=0;while(i<a.len&&i<b.len)#invariant(i<=a.len&&i<=b.len)#decreases(b.len-i){
        i16 x=a[i];i16 y=b[i];if(y>x){return -1;}if(x>y){return 1;}i=i+1;}
        if(a.len<b.len){return -1;}if(a.len>b.len){return 1;}return 0;}"""),
    "bisect": ("slice-bisect-v2", "bis", 29, """#pure #terminates
        usize bisect(slice<u16> a,u16 v)#ensures(result<=a.len){
        usize lo=0;usize hi=a.len;while(lo<hi)#invariant(lo<=hi&&hi<=a.len)#decreases(hi-lo){
        usize mid=lo+(hi-lo)/2;if(a[mid]<v){lo=mid+1;continue;}hi=mid;}return lo;}"""),
    "allowed": ("byte-range-v1", "rng", 24, """#pure #terminates
        bool allowed(slice<u8> a,usize s,usize e){if(e>a.len||s>e){return false;}
        usize i=s;while(i<e)#invariant(i<=e&&e<=a.len)#decreases(e-i){
        u8 x=a[i];if(x<20||x>=220){return false;}i=i+1;}return true;}""")
}


# Put each caller before its helpers. The prefix uses a repeated
# dependency, and the mapped fold reverses positional significance.
PREFIX_BODY = b"""#terminates usize prefix(slice<u8> a,usize i){
    if(i>a.len){return a.len;}
    while(i<a.len&&accept(a[i]))#invariant(i<=a.len)#decreases(a.len-i){
        i=i+1;
    }return i;
}"""
PREFIX_SOURCE = (b"module app;" + PREFIX_BODY +
                 b"bool accept(u8 x){return part(x)&&part(x)&&x<=57;}"
                 b"bool part(u8 x){return x>=48;}")
MAPPED_SOURCE = b"""module app;
u32 unit(slice<u8> a,usize i)#requires(i<=a.len&&a.len-i>=2){
    u8 x=convert(a[i]);return join(x,convert(a[i+1]));
}
u8 convert(u8 x){if(x<10){return 3;}return x-5;}
u32 join(u8 x,u8 y){return cast<u32>(y)*16+cast<u32>(x);}
"""
EQUAL_SOURCE = (b"module app;#pure #terminates bool same(slice<i16> a,slice<i16> b)"
                b"#ensures(!result||a.len==b.len){if(a.len!=b.len){return false;}"
                b"return 0==order(b,a);}" + CURSOR_CASES["order"][3].encode())


AFFINE = (b"module demo; i32 sum(i32 a,i32 b)"
          b"#requires(-30<=a && a<=20)#requires(a<b && b<=100)"
          b"#ensures(-59<=result && result<=120){auto t=a+b;return (t-a)+a;}")


def check_affine(issue, replay, interchange):
    proof = interchange(AFFINE,"sum")
    row = json.loads(replay(AFFINE,proof,"sum"))
    assert row["rule"] == "checked-affine-v1" and row["operations"] == 3
    assert (row["preconditions"],row["postconditions"]) == (4,2)
    # Replay checks feasibility, not whether the constructor picked this
    # particular point. The lower left corner (-30,-29) works as well.
    other = proof.replace(b"aff 32768 20 32768 100", b"aff 32767 65506 32767 65507")
    assert other != proof and json.loads(replay(AFFINE,other,"sum")) == row
    for old,new in (
            (b"32768 20 32768 100",b"32768 20 32768 20"),
            (b"32768 20",b"65536 20"),
            (b"conjunctions 12",b"conjunctions 2"),
            (b"v3=v6",b"v3=v4"),(b"local v4",b"temp v4"),
            (b"aff 5 2 7 1",b"aff 5 2 8 1"),(b"aff 5 2 7 1",b"aff 7 1 5 2"),
            (b"aff 5 2",b"aff 5 8193"),(b"aff 5 2",b"aff 2147483647 2"),
            (b"aff 5 2",b"aff 5 02"),(b"aff 3 1 0 0",b"aff 3 1 1 0"),
            (b"aff 3 1 0 0",b"aff 3 2 4 1")):
        assert old in proof
        assert replay(AFFINE,proof.replace(old,new,1),"sum",1).startswith(b"E0700")
    for bad in (proof[:-1],proof+b"aff 0 0 0 0\n",proof.split(b"\naff")[0]+b"\n"):
        assert replay(AFFINE,bad,"sum",1).startswith(b"E0700")
    for src,old,new,claim,replacement in (
            (AFFINE,b"-59",b"-58",b"-59",b"-58"),
            (AFFINE,b"a<b",b"a<=b",b"v1<v2",b"v1<=v2"),
            (b"module m;i32 sum(i32 x)#requires(x>=0&&x<1)#ensures(result==x){return x+0;}",
             b"x<1",b"x<0",b"v1<1",b"v1<0"),
            (b"module m;u32 sum(u32 x)#requires(x<4294967295)#ensures(result==x){return (x+1)-1;}",
             b"x<4",b"x<=4",b"v1<4",b"v1<=4")):
        good = interchange(src,"sum")
        changed = src.replace(old,new)
        assert claim in good and changed != src
        assert issue(changed,"sum",1).startswith(b"E0700")
        assert replay(changed,good.replace(claim,replacement),"sum",1).startswith(b"E0700")
    for sign,width in product("iu",(8,16,32)):
        ty = sign+str(width)
        high = 2**(width-int(sign=="i"))-1
        low = -high-1 if sign=="i" else 0
        for end,op in ((low,"<="),(high,">=")):
            src = (f"module edge;{ty} edge({ty} x)#requires(x{op}{end})#ensures(result=={end})"
                   f"{{return (x-({end}))+({end});}}").encode()
            evidence = interchange(src,"edge")
            assert f"forall v1 {ty}\n".encode() in evidence
            if end == -2147483648:
                assert b"aff 0 0 32768 0" in evidence

    # The ordered-call matcher sees these clauses first. Its failed
    # traversal must not supply a premise or preclude affine replay.
    interchange(b"module local;u32 sum(u32 x,u32 y)#requires(x<=y)"
                b"#ensures(x<=result&&result<=y){return (y-x)+x;}","sum")
    pre = "#requires(x<=x)"*4+"#requires(-5<=x&&x<=8)#requires(-5<=y&&y<=8)"
    post = "#ensures(-20480<=result&&result<=32768)#ensures(result>=-20480&&result<=32768)"
    ops = "auto a0=x+y;"+"".join(f"auto a{j}=a{j-1}+a{j-1};" for j in range(1,12))
    limit = "module m;i32 sum(i32 x,i32 y)"+pre+post+"{"+ops+"return a11;}"
    full = interchange(limit.encode(),"sum")
    assert full.count(b"\naff ") == 29 and b"aff 10 2048 12 2048" in full
    for old,new in (("return a11;","return a11+a11;"),(pre,pre+"#requires(x<9)"),
                    (post,post+"#ensures(result<=32768)"),("a0=x+y","a0=x*y"),
                    ("auto a0","x=x+1;auto a0"),("auto a0","#check(true);auto a0"),
                    ("a0=x+y","a0=x"),("x<=x","x==x"),("x<=x","x<=y||x>y")):
        changed = limit.replace(old,new,1).encode()
        assert issue(changed,"sum",1).startswith(b"E0700")
        assert replay(changed,full,"sum",1).startswith(b"E0700")


def affine_coverage(scan):
    # Exhaust feasible byte-sized boxes near both type limits. Every
    # intermediate must fit independently of the final equality.
    cases = []
    expected = []
    for ty,lo,hi in (("i8",-128,127),("u8",0,255)):
        for left,right,op in product((lo,hi-4),(lo,hi-4),("<","<=",">=",">")):
            for first,second in (("+","-"),("-","+")):
                name = f"f{len(cases)}"
                cases.append(f"{ty} {name}({ty} x,{ty} y)"
                             f"#requires({left}<=x&&x<={left+4}&&{right}<=y&&y<={right+4}&&x{op}y)"
                             f"#ensures(result==x){{auto t=x{first}y;return t{second}y;}}")
                points = [x+y if first=="+" else x-y for x in range(left,left+5)
                          for y in range(right,right+5) if OPS[op](x,y)]
                expected.append(bool(points) and min(points)>=lo and max(points)<=hi)
    cases.append("i8 dead(i8 x)#ensures(result==x){i8 t=127+1;return x+0;}")
    expected.append(False)
    rows = scan(("module cases;"+"".join(cases)).encode(),1)["functions"]
    assert any(expected) and all(r["rule"]=="checked-affine-v1" for r in rows)
    assert [r["certificate"] for r in rows] == ["checked" if ok else "rejected" for ok in expected]
    assert all(r["ok"] or "operations" not in r for r in rows)


def check_bundles(issue, replay, interchange):
    cases = {"same": (EQUAL_SOURCE, b"equ", 6, ["order"]),
             "prefix": (PREFIX_SOURCE, b"pfx", 20, ["part","accept"]),
             "unit": (MAPPED_SOURCE, b"win", 20, ["convert","join"])}
    proofs = {}
    for name, (src,label,count,children) in cases.items():
        good = proofs[name] = interchange(src,name)
        result = json.loads(replay(src,good,name))
        assert [child["function"] for child in result["dependencies"]] == children
        if name == "same":
            assert result["signed"] and result["width"] == 16
        if name == "prefix":
            assert result["acceptedBytes"] == list(range(48,58))
        if name == "unit":
            assert result["weights"] == [16,1] and result["parameterOrder"] == [1,0]
            assert (result["minimumValue"],result["maximumValue"]) == (51,4250)
        lines = good.splitlines(keepends=True)
        base = next(i for i,line in enumerate(lines) if line.startswith(label+b" "))
        assert len(lines)-base == count
        # Every root field and at least one row from each child.
        child_rows = [i for i,line in enumerate(lines[:base])
                      if line.split()[0] in (b"lex",b"set",b"map",b"fld")]
        for i in [*child_rows[::4],*range(base,len(lines))]:
            for j in range(1,5):
                words = lines[i].split()
                words[j] = str(int(words[j])+1).encode()
                bad = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
                assert replay(src,bad,name,1).startswith(b"E0700")
        for bad in (good[:-1],good+lines[-1],b"".join(lines[:base]),b"".join(lines[base:])):
            assert replay(src,bad,name,1).startswith(b"E0700")

    # Freshly checked children still cannot authenticate a stale caller.
    for name,old,new,label in (
            ("prefix", b">=48", b">=49", b"pfx"),
            ("unit", b"x-5", b"x-6", b"win"),
            ("unit", b"*16", b"*17", b"win")):
        src = cases[name][0].replace(old,new)
        fresh = interchange(src,name)
        stale = proofs[name]
        assert replay(src,stale,name,1).startswith(b"E0700")
        forged = fresh[:fresh.index(b"\n"+label+b" ")] + stale[stale.index(b"\n"+label+b" "):]
        assert replay(src,forged,name,1).startswith(b"E0700")

    bounded = PREFIX_SOURCE.replace(
        b"usize i){\n    if(i>a.len){return a.len;}",
        b"usize s)#requires(s<=a.len)#ensures(s<=result&&result<=a.len){usize i=s;"
    ).replace(b"#invariant(i",b"#invariant(s<=i&&i").replace(b"&&accept",b"&&!accept")
    proof = interchange(bounded,"prefix")
    result = json.loads(replay(bounded,proof,"prefix"))
    assert result["startPolicy"] == "bounded" and result["predicateNegated"]
    assert result["acceptedBytes"] == [x for x in range(256) if x not in range(48,58)]
    interchange(MAPPED_SOURCE.replace(b"u8 x=convert(a[i]);return join(x,",
                                      b"return join(convert(a[i]),"),"unit")

    # Match the header to the edit so a shape-only parser or an
    # unchecked use of a child lemma would admit the changed program.
    for name,old,new,claim,replacement in (
            ("same",b"order(b,a)",b"order(a,a)",b"order b a",b"order a a"),
            ("same",b"0==order",b"0!=order",b"0==order",b"0!=order"),
            ("same",b"return false",b"return true",b"return false",b"return true"),
            ("same",b"y>x",b"y<x",b"y>x",b"y<x"),
            ("prefix",b"i>a.len",b"i<a.len",b"i>a.len",b"i<a.len"),
            ("prefix",b"i=i+1",b"i=i+2",b"i=i+1",b"i=i+2"),
            ("prefix",b"i<a.len",b"i<=a.len",b"i<a.len",b"i<=a.len"),
            ("unit",b"i+1",b"i+0",b"i+1",b"i+0"),
            ("unit",b"i>=2",b"i>=1",b"i>=2",b"i>=1")):
        data = cases[name][0].replace(old,new)
        forged = proofs[name].replace(claim,replacement)
        assert data != cases[name][0] and forged != proofs[name]
        assert issue(data,name,1).startswith(b"E0700")
        assert replay(data,forged,name,1).startswith(b"E0700")
    for name,old,new in (
            ("same",b"return 0",b"#check(true);return 0"),
            ("prefix",b"a[i]",b"a[0]"),
            ("prefix",b"i=i+1",b"i=i+1;i=i+1"),
            ("unit",b"join(x,",b"join(1,"),
            ("unit",b"return join",b"x=1;return join"),
            ("unit",b"u8 x=convert(a[i])",b"u8 x=convert(a[i+1])")):
        data = cases[name][0].replace(old,new)
        assert issue(data,name,1).startswith(b"E0700")
        assert replay(data,proofs[name],name,1).startswith(b"E0700")


# The range checks the negation of a predicate that calls a second,
# shared predicate. Both calls bind the byte loaded in this iteration.
RANGE_BODY = CURSOR_CASES["allowed"][3].encode().replace(b"x<20||x>=220",b"!valid(x)||low(x)")
RANGE_HELPERS = (b"#pure #terminates bool valid(u8 x){return !low(x)&&x<220;}"
                 b"#pure #terminates bool low(u8 x){return x<20;}")
RANGE_SOURCE = b"module app;"+RANGE_BODY+RANGE_HELPERS


def check_range_calls(folder, stream, issue, replay, interchange):
    def exact(src, expected):
        good = interchange(src,"allowed")
        row = json.loads(replay(src,good,"allowed"))
        assert row["rule"] == "byte-range-v1" and row["acceptedBytes"] == sorted(expected)
        assert row["acceptedMask"] == f"{sum(1<<x for x in expected):064x}"
        assert [d["function"] for d in row["dependencies"]] == ["low","valid"]
        assert good.count(b"\nset ") == 8 and good.count(b"\nrng ") == 24
        return good

    good = exact(RANGE_SOURCE,range(20,220))
    exact(RANGE_SOURCE.replace(b"!valid(x)||low(x)",b"valid(x)&&!low(x)"),
          set(range(256))-set(range(20,220)))
    exact(RANGE_SOURCE.replace(b"low(x)",b"low(x)||low(x)",1),range(20,220))
    # Removing a helper's purity or termination annotation still works
    # when the root's own mandatory proof reaches this total helper.
    exact(RANGE_SOURCE.replace(RANGE_HELPERS,RANGE_HELPERS.replace(b"#pure #terminates ",b"")),
          range(20,220))
    # A local loop proof may rely on independently checked total,
    # effect-free predicates, without a whole-function termination claim.
    unmarked = RANGE_SOURCE.replace(b"#pure #terminates",b"",1)
    run(folder,stream,"--check",data=unmarked)
    exact(unmarked,range(20,220))
    prefix = PREFIX_SOURCE.replace(b"#terminates usize",b"usize").replace(b"bool ",b"#pure #terminates bool ")
    interchange(prefix,"prefix")
    for old,new in (
            (b"#pure #terminates bool valid",b"#pure bool valid"),
            (b"#pure #terminates bool low",b"#terminates bool low"),
            (b"low(u8 x){",b"low(u8 x)#requires(x<200){"),
            (b"return x<20;",b"return x+1<20;"),
            (b"valid(x)",b"valid(x+1)")):
        changed = unmarked.replace(old,new)
        assert run(folder,stream,"--check",data=changed,status=1).startswith(b"E0700")
        refusal = issue(changed,"allowed",1)
        assert refusal.startswith(b"E0700") and refusal == replay(changed,good,"allowed",1)

    for old,new in ((b"bind 0 app valid x",b"bind 0 app low x"),
                    (b"call0 ! call1",b"call1 ! call0"),
                    (b"function low",b"function valid"),(b"return false",b"return true")):
        assert old in good
        assert replay(RANGE_SOURCE,good.replace(old,new,1),"allowed",1).startswith(b"E0700")
    lines = good.splitlines(keepends=True)
    # Every helper limb and all four complemented acceptance rows.
    for i,line in enumerate(lines):
        if line.startswith(b"set ") or i>=len(lines)-4:
            for field in range(1,5):
                words = line.split()
                words[field] = str(int(words[field]) ^ 1).encode()
                forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
                assert replay(RANGE_SOURCE,forged,"allowed",1).startswith(b"E0700")
    changed = RANGE_SOURCE.replace(b"x<20",b"x<21")
    fresh = exact(changed,range(21,220))
    for forged in (good,good.replace(b"x<20",b"x<21"),
                   fresh[:fresh.index(b"\nrng ")]+good[good.index(b"\nrng "):]):
        assert replay(changed,forged,"allowed",1).startswith(b"E0700")
    for old,new in ((b"valid(x)",b"valid(0)"),(b"valid(x)",b"valid(a[i])"),
                    (b"low(x)",b"low(1)"),(b"return x<20;",b"return x%2==0;")):
        changed = RANGE_SOURCE.replace(old,new,1)
        assert issue(changed,"allowed",1).startswith(b"E0700")
        assert replay(changed,good,"allowed",1).startswith(b"E0700")
    for count in (8,9):
        calls = b"||".join([b"low(x)"]*count)
        src = RANGE_SOURCE.replace(b"!valid(x)||low(x)",calls)
        if count==8:
            assert interchange(src,"allowed").count(b"\nset ") == 4
        else:
            assert issue(src,"allowed",1).startswith(b"E0700")


def check_cursors(issue, replay, interchange):
    sources = {}
    proofs = {}
    for name,(rule,label,count,body) in CURSOR_CASES.items():
        src = sources[name] = ("module cursors;" + body).encode()
        proof = proofs[name] = interchange(src,name)
        row = json.loads(replay(src,proof,name))
        assert row["rule"] == rule and row["signed"] == (name in ("set_all","order"))
        if name == "allowed":
            assert row["acceptedBytes"] == list(range(20,220))
        if name == "bisect":
            assert row["conditional"]["assumption"] == "nondecreasing(a)"
        lines = proof.splitlines(keepends=True)
        base = next(i for i,line in enumerate(lines) if line.startswith(label.encode()+b" "))
        assert len(lines)-base == count
        # Every coefficient, reference, order class, region, mask limb
        # and exit is checked. Exercise every field of every proof row.
        for i in range(base,len(lines)):
            for j in range(1,5):
                words = lines[i].split()
                words[j] = str(int(words[j])+1).encode()
                forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
                assert replay(src,forged,name,1).startswith(b"E0700")
        for extra in (proof+lines[-1], proof[:-1], b"".join(lines[:-1])):
            assert replay(src,extra,name,1).startswith(b"E0700")

    # Every relation has a first-match proof. For bisection only
    # the strict less-than test establishes a conditional lower bound.
    for op in OPS:
        scan = sources["locate"].replace(b"]==v", b"]"+op.encode()+b"v")
        assert json.loads(replay(scan,interchange(scan,"locate"),"locate"))["predicate"] == "a[i]"+op+"v"
        bs = sources["bisect"].replace(b"]<v", b"]"+op.encode()+b"v")
        evidence = interchange(bs,"bisect")
        report = json.loads(replay(bs,evidence,"bisect"))
        assert ("conditional" in report) == (op=="<")
        assert report["rule"] == ("slice-bisect-v2" if op=="<" else "slice-bisect-v1")
        if op!="<":
            assert replay(bs,proofs["bisect"],"bisect",1).startswith(b"E0700")

    # Matching edits to the statement and the header cannot authorize
    # a false iteration, order, guard result or byte mask.
    for name,old,new,claim,replacement in (
            ("order", "y>x", "y<x", "y>x", "y<x"),
            ("allowed", "x<20", "x<21", "x<20", "x<21"),
            ("allowed", "return true;", "return false;", "return true", "return false"),
            ("allowed", "e>a.len", "e>=a.len", "e>a.len", "e>=a.len"),
            ("locate", "i=i+1", "i=i+0", "i=i+1", "i=i+0"),
            ("set_all", "i=i+1", "i=i+2", "i=i+1", "i=i+2"),
            ("bisect", "(hi-lo)/2", "(hi-lo)/1", "(hi-lo)/2", "(hi-lo)/1")):
        changed = sources[name].replace(old.encode(),new.encode(),1)
        forged = proofs[name].replace(claim.encode(),replacement.encode(),1)
        assert changed != sources[name] and forged != proofs[name]
        assert replay(changed,forged,name,1).startswith(b"E0700")

    for name,old,new in (
            ("order", "i16 y=b[i]", "i16 y=a[i]"),
            ("locate", "return i;", "return a.len;"),
            ("locate", "i=i+1", "i=i+1;#check(true)"),
            ("set_all", "a[i]=v", "a[i]=v;a[i]=v"),
            ("set_all", "a[i]=v", "a[i]=0"),
            ("bisect", "hi=mid", "hi=mid;#check(true)"),
            ("allowed", "u8 x=a[i]", "u8 x=0"),
            ("allowed", "x>=220", "x>=x")):
        changed = sources[name].replace(old.encode(),new.encode())
        assert changed != sources[name]
        assert replay(changed,proofs[name],name,1).startswith(b"E0700")
        assert issue(changed,name,1).startswith(b"E0700")


def check_codecs(issue, replay, interchange):
    for writing, width, order in product((False,True),(16,32),("little","big")):
        data = codec_source(writing,width,order)
        proof = interchange(data,"convert")
        row = json.loads(replay(data,proof,"convert"))
        assert row["width"] == width and row["byteOrder"] == order
        assert row["errorType"] == "codec.Failure"
        assert row["rule"] == ("byte-write-v1" if writing else "byte-read-v1")
        n = width//8
        assert proof.count(b"\nwrt " if writing else b"\nbyt ") == (13+4*n if writing else 7+3*n)
        # Reversed operands are equivalent but have distinct canonical goals.
        reversed_data = data.replace(b"p>a.len",b"a.len<p").replace(
            f"a.len-p<{n}".encode(),f"{n}>a.len-p".encode())
        assert interchange(reversed_data,"convert") != proof
        assert replay(reversed_data, proof, "convert", 1).startswith(b"E0700")

    for writing, label in ((False,b"byt "), (True,b"wrt ")):
        data = codec_source(writing)
        proof = issue(data, "convert")
        lines = proof.splitlines(keepends=True)
        base = next(i for i,line in enumerate(lines) if line.startswith(label))
        # Every error path, symbolic bound, weight, endpoint, frame and
        # source is binding, including both extreme regions of a write.
        for i in range(base, len(lines)):
            for j in range(1,5):
                words = lines[i].split()
                words[j] = str(int(words[j])+1).encode()
                forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
                assert replay(data, forged, "convert", 1).startswith(b"E0700")
        for old,new in ((b"little-endian",b"big-endian"), (b"usize64",b"u64"),
                        (b"codec.Failure",b"other.Failure"), (b"Truncated=1",b"Truncated=0"),
                        (label+b"0 ",label+b"00 "), (label+b"1 ",label+b"2147483648 ")):
            assert old in proof and replay(data, proof.replace(old,new,1), "convert", 1).startswith(b"E0700")
        # Change both the source and matching header. Where possible,
        # compensate the corresponding rows for the false premise.
        edits = [
            (b"p>a.len", b"p>=a.len", b"offset>len", b"offset>=len", {1:b"0 1 1 0"}),
            (b"p<4", b"p<=4", b"offset<4", b"offset<=4", {4:b"1 1 1 1"}),
            (b"Failure.InvalidOffset", b"Failure.Truncated", b"Err(InvalidOffset)",
             b"Err(Truncated)", {2:b"0 2 1 1"}),
            (b"p+1", b"p+0", b"offset+1", b"offset+0", {9:b"4 1 3 3"}),
        ]
        if writing:
            edits += [
                (b"v/65536",b"v/256",b"value/65536",b"value/256",{19:b"2 1 256 255"}),
                (b"v%256",b"v%255",b"value%256",b"value%255",{17:b"0 0 1 254"}),
                (b"Ok(p+4)",b"Ok(p+3)",b"Ok(offset+4)",b"Ok(offset+3)",{15:b"4 1 3 1"}),
            ]
            explicit = data.replace(b"v%256",b"(v/1)%256")
            assert interchange(explicit,"convert") != proof
            extras = ((b"a[p]=", b"v=0;a[p]="), (b"return Ok", b"a[p]=0;return Ok"),
                      (b"return Err(Failure.Truncated)", b"a[0]=0;return Err(Failure.Truncated)"))
        else:
            edits += [
                (b"256+b2",b"256+b1",b"256+b2",b"256+b1",{16:b"1 65536 0 65535"}),
                (b"256+b0",b"255+b0",b"256+b0",b"255+b0",{}),
            ]
            extras = ((b"u32 b1=",b"b0=0;u32 b1="), (b"a[p+2]",b"a[p+1+1]"),
                      (b"u32 b0",b"u8 unused=a[p];u32 b0"))
        for old,new,before,after,changes in edits:
            assert old in data and before in proof
            changed = data.replace(old,new,1)
            forged = lines.copy()
            for index,fields in changes.items():
                forged[base+index] = label+fields+b"\n"
            forged = b"".join(forged).replace(before,after,1)
            assert issue(changed, "convert", 1).startswith(b"E0700")
            assert replay(changed, forged, "convert", 1).startswith(b"E0700")
        for old,new in extras+((b"#terminates", b""), (b"Truncated", b"Short"),
                               (b"InvalidOffset,Truncated", b"Truncated,InvalidOffset"),
                               (b"InvalidOffset,Truncated", b"InvalidOffset,Truncated,More")):
            assert old in data
            changed = data.replace(old,new,1 if old!=b"Truncated" else -1)
            assert issue(changed, "convert", 1).startswith(b"E0700")
            assert replay(changed, proof, "convert", 1).startswith(b"E0700")


def check_result_maps(issue, replay, interchange):
    def program(body, names="First,Second,Unused", visibility=""):
        return (f"module sample;{visibility}enum Fault{{{names}}};"
                f"Result<u8,Fault> read(u8 x){{{body}}}").encode()

    def exact(data, names, model):
        artifact = interchange(data, "read")
        row = json.loads(replay(data, artifact, "read"))
        assert row["rule"] == "byte-result-map-v1" and artifact.count(b"\ntag ") == 22
        assert row["errorType"] == "sample.Fault" and row["errorMembers"] == names.split(",")
        assert row["outputMap"] == "".join(f"{model(x):03x}" for x in range(256))
        assert row["checked"] == ["byte-coverage", "first-exit", "arithmetic-safe",
                                  "exact-ok-values", "exact-errors", "termination"]
        return artifact

    # Err(ordinal 0) and Ok(0) must remain distinct. Cover every tag
    # bit, payload bits at both extremes, and the unused final bytes.
    names = ",".join(f"M{i}" for i in range(256))
    body = ("if(x==0){return Err(Fault.M0);}if(x==255){return Err(Fault.M255);}"
            "if(x==1){return Ok(0);}if(x==254){return Ok(255);}return Ok(x);")
    data = program(body, names)
    proof = exact(data, names, lambda x: {0:256, 1:0, 254:255, 255:511}.get(x,x))
    assert issue(program(body,names+",M256"),"read",1).startswith(b"E0700")
    lines = proof.splitlines(keepends=True)
    base = next(i for i,line in enumerate(lines) if line.startswith(b"tag "))
    for slot in range(264):
        i = base + slot//12
        j = 1 + slot%12//3
        for mask in ((1, 255, 256) if slot in (0,1,254,255) else (256,)):
            words = lines[i].split()
            words[j] = str(int(words[j]) ^ (mask << (9*(slot%3)))).encode()
            forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
            assert replay(data, forged, "read", 1).startswith(b"E0700")

    body = ("u8 v=x%16;if(v<10){return Ok(v+48);}if(v==12){return Err(Fault.First);}"
            "if(v<=12){return Ok(255-v);}return Err(Fault.Second);")
    data = program(body)
    def model(x):
        v = x%16
        if v < 10:
            return v+48
        if v == 12:
            return 256
        return 255-v if v < 12 else 257
    proof = exact(data, "First,Second,Unused", model)
    # Type aliases resolve to the same nominal declaration.
    aliased = data.replace(b"Result<u8,Fault>", b"type E=Fault; Result<u8,E>").replace(b"Fault.", b"E.")
    assert interchange(aliased, "read") == proof
    for changed in (program(body,visibility="pub "), program(body,"First,Second,Third"),
                    program(body,"First,Second,Unused,More"), program(body,"Second,First,Unused"),
                    data.replace(b"Fault",b"Other"), data.replace(b"%16",b"%15"),
                    data.replace(b"Fault.First",b"Fault.Second"),
                    data.replace(b"Err(Fault.First)",b"Ok(0)")):
        assert replay(changed, proof, "read", 1).startswith(b"E0700")
        assert interchange(changed, "read") != proof
    for old,new in ((b"Err 0",b"Ok 0"), (b"Err 1",b"Err 0"), (b"enum 0",b"enum 1"),
                    (b"byte-result-map-v1",b"byte-map-v1"), (b"tag ",b"map ")):
        assert old in proof and replay(data, proof.replace(old,new), "read", 1).startswith(b"E0700")

    # A result that overflows may have exactly the bits of a legal
    # Err code. Supply a matching header with those rows unchanged.
    for test, value, expr in (("x==255","First","x+1"), ("x==255","Second","2+x"),
                              ("x==0","First","x-1"), ("x==2","First","1-x")):
        body = f"if({test}){{return Err(Fault.{value});}}return Ok(x);"
        proof = interchange(program(body), "read")
        invalid = program(body.replace(f"Err(Fault.{value})",f"Ok({expr})"))
        forged = proof.replace(b"Err 0" if value=="First" else b"Err 1",
                               b"Ok "+expr.replace("x","v").encode())
        assert issue(invalid, "read", 1).startswith(b"E0700")
        assert replay(invalid, forged, "read", 1).startswith(b"E0700")
    for unsupported in (b"Result<u8,u8> read(u8 x){if(x<8){return Ok(x);}return Err(0);}",
                        b"Option<u8> read(u8 x){if(x<8){return Some(x);}return None;}",
                        b"Result<u8,E> read(u8 x){if(x<8){return Ok(x);}return Err(other());}"
                        b"E other(){return E.Fail;}"):
        assert issue(b"module m;enum E{Fail};"+unsupported, "read", 1).startswith(b"E0700")


def check_maps(issue, replay, interchange):
    def source(body, flags=""):
        return f"module maps;{flags}u8 f(u8 x){{{body}}}".encode()

    def exact(data, expected):
        artifact = interchange(data, "f")
        result = json.loads(replay(data, artifact, "f"))
        assert result["rule"] == "byte-map-v1" and result["profile"] == "checked-byte-v1"
        values = bytes(expected(i) for i in range(256))
        assert result["outputMap"] == values.hex()
        words = [int(w) for line in artifact.splitlines() if line.startswith(b"map ")
                 for w in line.split()[1:]]
        padded = values + bytes(8)
        assert words == [sum(padded[i+j] << (9*j) for j in range(3)) for i in range(0,264,3)]
        return artifact

    for op, compare in OPS.items():
        for cutoff in (0, 129, 255):
            data = source(f"if(x{op}{cutoff}){{return 255-x;}}return x;")
            exact(data, lambda x: 255-x if compare(x, cutoff) else x)

    # Read guards in order. Overflow in an unselected expression must
    # never be evaluated, even when that arm's guard is also true.
    data = source("if(x<10||x==255){return 1;}"
                  "if(x<10){return x-10;}"
                  "if(x>=10&&x<=20){return x+10;}"
                  "if(x<=30){return x-20;}"
                  "if(x<40){return 40+x;}"
                  "if(x<50){return 50-x;}"
                  "if(x==255){return x+1;}return x;", "pub #pure ")
    def conversion(x):
        if x < 10 or x == 255:
            return 1
        if x <= 20:
            return x+10
        if x <= 30:
            return x-20
        if x < 40:
            return 40+x
        return 50-x if x < 50 else x
    proof = exact(data, conversion)
    assert issue(data.replace(b"return x;", b"if(x==100){return x;}return x;"), "f", 1).startswith(b"E0700")

    # Change each encoded byte and every unused digit, including
    # padding that would otherwise be discarded after input 255.
    lines = proof.splitlines(keepends=True)
    base = next(i for i,line in enumerate(lines) if line.startswith(b"map "))
    for slot in range(264):
        i = base + slot//12
        j = 1 + slot%12//3
        words = lines[i].split()
        words[j] = str(int(words[j]) ^ (1 << (9*(slot%3)))).encode()
        forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
        assert replay(data, forged, "f", 1).startswith(b"E0700")
    first = lines[base].split()[1]
    for word in (int(first)+2**27, int(first)+256, 2147483647, 2147483648):
        forged = proof.replace(b"map "+first, b"map "+str(word).encode(), 1)
        assert replay(data, forged, "f", 1).startswith(b"E0700")

    for decl, divisor in (("u8",1), ("auto",16), ("const u8",255)):
        body = f"{decl} v=(x)%({divisor});if(v<10){{return 48+v;}}return v;"
        data = source(body)
        proof = exact(data, lambda x: 48+x%divisor if x%divisor<10 else x%divisor)
        for flags in ("#pure ", "#effects(io) "):
            changed = source(body, flags)
            interchange(changed, "f")
            assert replay(changed, proof, "f", 1).startswith(b"E0700")
        for old,new in (("v<10","v<11"), (f"%({divisor})","%17"), ("48+v","47+v")):
            assert replay(source(body.replace(old,new)), proof, "f", 1).startswith(b"E0700")

    # Match a forged header to the *current* source while keeping
    # rows that would be correct only under wrapping byte arithmetic.
    for test, good, unsafe in (("x==255","0","x+1"), ("x==0","255","x-1"),
                               ("x==1","0","255+x"), ("x==2","255","1-x")):
        body = f"if({test}){{return {good};}}return x;"
        proof = interchange(source(body), "f")
        changed = source(body.replace("return "+good, "return "+unsafe))
        forged = proof.replace(b"return "+good.encode(), b"return "+unsafe.replace("x","v").encode())
        assert issue(changed, "f", 1).startswith(b"E0700")
        assert replay(changed, forged, "f", 1).startswith(b"E0700")

    for body in ("u8 v=x%0;if(v<10){return v;}return 0;",
                 "u8 v=x%16;if(v<10){return x;}return 0;",
                 "u8 v=x%16;if(x<10){return v;}return 0;",
                 "u8 v=x%16;v=2;if(v<10){return v;}return 0;",
                 "if(x<10){return (x+1)+1;}return x;",
                 "if(x<10){return x;}return x+1;",
                 "if(x<10){return x;}else{return 0;}"):
        assert issue(source(body), "f", 1).startswith(b"E0700")


def check_windows(issue, replay, interchange):
    module = b"module windows;"
    for length in range(1,17):
        literal = bytes((i*255) % 256 for i in range(length))
        src = module + window(literal)
        proof = interchange(src, "test")
        result = json.loads(replay(src, proof, "test"))
        assert result["literalHex"] == literal.hex() and result["windowLength"] == length
        assert result["rule"] == "byte-literal-v1" and result["profile"] == "checked-slice-v1"
        assert proof.count(b"\nlit ") == 13+length

    # All four fields of every row are binding, including intermediate
    # actions, the existence witness, slack and the final byte.
    lines = proof.splitlines(keepends=True)
    for i,line in enumerate(lines):
        if not line.startswith(b"lit "):
            continue
        for j in range(1,5):
            words = line.split()
            words[j] = str(int(words[j])+1).encode()
            forged = b"".join(lines[:i]+[b" ".join(words)+b"\n"]+lines[i+1:])
            assert replay(src, forged, "test", 1).startswith(b"E0700")
    for bad in (proof[:-1], proof+lines[-1], proof.replace(b"lit 0 ", b"lit 00 ", 1),
                proof.replace(b"lit 0 ", b"lit 2147483648 ", 1)):
        assert replay(src, bad, "test", 1).startswith(b"E0700")

    src = module+window(b"\x00\xff")
    proof = issue(src, "test")
    for attr in (b"pub #pure ", b"#effects(io) ", b"#noblock #noalloc "):
        changed = module+attr+window(b"\x00\xff")
        interchange(changed, "test")
        assert replay(changed, proof, "test", 1).startswith(b"E0700")
    assert interchange(src.replace(b"e-s!=2", b"((e)-(s))!=(2)").replace(
        b"a[s+1]", b"(a[(s)+(1)])"), "test") == proof
    assert replay(module+window(b"\x00\xfe"), proof, "test", 1).startswith(b"E0700")

    # Forge the goal text as well as rows to match the edited source.
    # Replay must independently require safe offsets and exact equality.
    for old,new,row,replacement in (
            (b"a[s+1]",b"a[s+0]",b"lit 1 1 0 255",b"lit 1 0 1 255"),
            (b"a[s+1]",b"a[s+2]",b"lit 1 1 0 255",b"lit 1 2 0 255"),
            (b"e-s!=2",b"e-s!=1",b"lit 2 0 2 2",b"lit 1 0 1 1"),
            (b"e-s!=2",b"e-s==2",b"lit 2 1 5 1",b"lit 2 1 4 0"),
            (b"e>a.len",b"e>=a.len",b"lit 0 1 2 1",b"lit 0 1 3 0"),
            (b"s>e",b"s<=e",b"lit 1 1 2 1",b"lit 1 1 1 0"),
            (b"return false",b"return true",b"lit 0 2 2 0",b"lit 0 2 2 0"),
            (b"]==255",b"]!=255",b"lit 1 4 1 1",b"lit 1 5 0 0")):
        bad = src.replace(old,new)
        assert old in src and old in proof and row in proof
        fake = proof.replace(old,new).replace(row,replacement)
        assert issue(bad, "test", 1).startswith(b"E0700"), bad
        assert replay(bad, fake, "test", 1).startswith(b"E0700")

    for bad in (
            module+window(bytes(17)),
            src.replace(b"e>a.len||s>e", b"s>e||e>a.len"),
            src.replace(b"e-s", b"s-e"),
            src.replace(b"s>e", b"e>s"),
            src.replace(b"a[s]", b"a[e]"),
            src.replace(b"s+1", b"e+1"),
            src.replace(b" && ", b" || "),
            src.replace(b"if(", b"#check(true);if("),
            src.replace(b"return false", b"#check(true);return false"),
            src.replace(b"return a", b"#check(true);return a"),
            src.replace(b"slice<u8>", b"slice_mut<u8>"),
            src.replace(b"{if", b"#requires(true){if")):
        assert issue(bad, "test", 1).startswith(b"E0700"), bad
        assert replay(bad, proof, "test", 1).startswith(b"E0700")


def check_folds(issue, replay, interchange):
    def source(order, radix, split):
        params = ",".join(f"u8 b{i}" for i in range(len(order)))
        body = f"module folded; u32 fold({params}){{"
        expr = ""
        for i, pos in enumerate(order):
            if i and i == split:
                body += f"u32 high={expr};"
                expr = "high"
            widened = f"cast<u32>(b{pos})"
            expr = f"({expr}*{radix}+{widened})" if i else widened
        return f"{body}return {expr};}}".encode()

    for n in range(2,5):
        for case, order in enumerate(permutations(range(n))):
            base = (256,2,3,64,16,255)[case%6]
            program = source(order,base,case%n)
            proof = interchange(program,"fold")
            row = json.loads(replay(program,proof,"fold"))
            assert row["rule"] == "byte-fold-v1" and row["radix"] == base
            assert row["parameterOrder"] == list(order)
            assert row["weights"] == [base**p for p in reversed(range(n))]
            assert row["minimumValue"] == 0 and row["maximumValue"] == sum(row["weights"])*255
            for values in product((0,1,255),repeat=n):
                value = 0
                for k in order:
                    value = base*value+values[k]
                assert value == sum(w*values[k] for k,w in zip(row["parameterOrder"],row["weights"]))

    program = source((3,2,1,0),256,2)
    good = issue(program,"fold")
    for i, line in enumerate(good.splitlines(True)):
        if not line.startswith(b"fld "):
            continue
        for j in range(1,5):
            altered = good.splitlines(True)
            words = line.split()
            words[j] = str(int(words[j])+1).encode()
            altered[i] = b" ".join(words)+b"\n"
            assert replay(program,b"".join(altered),"fold",1).startswith(b"E0700")
    # The initializer must be used in order and the verified positions
    # form a permutation even when source and trace agree on a duplicate.
    repeated = source((3,2,1,1),256,2)
    forged = good.replace(b"arg0",b"arg1").replace(b"fld 3 0 256",b"fld 3 1 256")
    assert replay(repeated,forged,"fold",1) == issue(repeated,"fold",1)
    for invalid in (source((0,1),0,0),source((0,1),1,1),source((0,1),257,0),
                    source((0,1,2,3),2147483647,0),source((0,1,2,3),4294967295,0),
                    program.replace(b"return",b"high=0;return"),
                    program.replace(b"return",b"#check(true);return"),
                    program.replace(b"*256",b"*255",1),program.replace(b"*256",b"/256"),
                    program.replace(b"u8 b0",b"u16 b0"),program.replace(b"b1)",b"b1+0)"),
                    source((0,1),2,0).replace(b"return",b"u32 unused=1/0;return")):
        assert issue(invalid,"fold",1).startswith(b"E0700")
        assert replay(invalid,good,"fold",1).startswith(b"E0700")


def check_partitions(issue, replay, interchange):
    def classify(ty, cuts):
        signature = f"module bounds; #pure #terminates {ty} width(u8 c)"
        body = "".join(f"if(c{op}{n}){{return {i+1};}}" for i,(op,n) in enumerate(cuts))
        return (signature + "#ensures(1<=result&&result<=8){" + body + "return 8;}").encode()

    for ty in ("u8", "u16", "u32", "u64", "usize"):
        for length in range(1,8):
            cuts = [("<",n+1) if i%2 else ("<=",n)
                    for i,n in enumerate([0,1,2,3,4,5,254][:length])]
            proof = interchange(classify(ty,cuts),"width")
            rows = [list(map(int, row.split()[1:])) for row in proof.splitlines() if row.startswith(b"cut ")]
            for b in range(256):
                first = next((i for i,(op,n) in enumerate(cuts) if OPS[op](b,n)),length)
                value = first+1 if first<length else 8
                assert [(j,v) for lo,hi,j,v in rows if lo<=b<hi] == [(first,value)]

    program = classify("u32",[("<",128),("<=",239)])
    proof = interchange(program, "width")
    for row in proof.splitlines(True):
        if not row.startswith(b"cut "):
            continue
        for field in range(1,5):
            parts = row.split()
            parts[field] = str(int(parts[field])+1).encode()
            invalid = proof.replace(row,b" ".join(parts)+b"\n")
            assert replay(program,invalid,"width",1).startswith(b"E0700")
    # A contiguous trace can still claim the wrong first exit.
    forged = proof.replace(b" 128 ",b" 127 ")
    assert replay(program,forged,"width",1).startswith(b"E0700")
    # Accurate rows for the edited source must not authorize a result
    # outside the declared interval, or a classifier with a dead arm.
    wrong = program.replace(b"return 1",b"return 0")
    forged = proof.replace(b"return 1",b"return 0").replace(b"cut 0 128 0 1",b"cut 0 128 0 0")
    assert issue(wrong,"width",1) == replay(wrong,forged,"width",1)
    for invalid in (classify("u32",[("<",0)]), classify("u16",[("<=",255)]),
                    classify("usize",[("<",100),("<",99)]),
                    classify("u8",[("<",n) for n in range(1,9)]),
                    program.replace(b"#pure",b""), program.replace(b"#terminates",b""),
                    program.replace(b"return 1;",b"return 1+0;"),
                    program.replace(b"1<=result",b"1<result"),
                    program.replace(b"u8 c",b"u16 c")):
        assert issue(invalid,"width",1).startswith(b"E0700")
        assert replay(invalid,proof,"width",1).startswith(b"E0700")


def check_predicates(issue, replay, interchange):
    def source(expr, prefix=""):
        return f"module predicates; {prefix} bool accept(u8 c){{return {expr};}}".encode()

    def exact(src, expected):
        evidence = interchange(src, "accept")
        result = json.loads(replay(src, evidence, "accept"))
        assert result["rule"] == "byte-predicate-v1"
        assert result["acceptedBytes"] == sorted(expected)
        assert result["acceptedMask"] == f"{sum(1 << x for x in expected):064x}"
        return evidence

    for op, compare in OPS.items():
        for n in (0, 127, 255):
            exact(source(f"c{op}{n}"), {x for x in range(256) if compare(x,n)})
    extra = ("bool digit(u8 x){return x>=48 && x<=57;} "
             "bool extended(u8 x){return digit(x) || x==65;}")
    program = source("!(extended(c) || (c==90 && !digit(c)))", extra)
    good = exact(program, set(range(256))-set(b"0123456789AZ"))
    assert good.count(b"C100-DEPENDENCY 1") == 2 and good.count(b"\nset ") == 12
    lines = good.splitlines(True)
    for i, line in enumerate(lines):
        if line.startswith(b"set "):
            for field in range(1,5):
                parts = line.split()
                parts[field] = str(int(parts[field]) ^ 1).encode()
                changed = lines[:i]+[b" ".join(parts)+b"\n"]+lines[i+1:]
                assert replay(program, b"".join(changed), "accept", 1).startswith(b"E0700")
    for old, new in ((b"\nset 0",b"\nset 65536"), (b"call0",b"call1"), (b" !",b" "),
                     (b"bind 0 predicates extended",b"bind 0 predicates digit"),
                     (b"signature 0 ",b"signature 2 "), (b"x>=48",b"x>48")):
        invalid = good.replace(old,new,1)
        assert invalid != good and replay(program, invalid, "accept", 1).startswith(b"E0700")
    # Mutate the source and the corresponding header in tandem. The
    # old bit set must still disagree with the independently replayed leaf.
    edited = program.replace(b"x>=48",b"x>48")
    assert replay(edited,good.replace(b"x>=48",b"x>48"),"accept",1).startswith(b"E0700")
    exact(source(" || ".join(f"c=={i}" for i in range(16))), set(range(16)))
    exact(source(" || ".join(["digit(c)"]*8),extra),set(b"0123456789"))
    for src in (source(" || ".join(f"c=={i}" for i in range(17))),
                source(" || ".join(["digit(c)"]*9),extra),
                source("c>=0 || accept(c)"), source("c<=255 || digit(c+1)",extra),
                source("digit(42)",extra),source("2<c"),source("c==c"),source("true"),
                program.replace(b"(u8 x){", b"(u8 x)#requires(x<255){", 1)):
        assert issue(src,"accept",1).startswith(b"E0700")
        assert replay(src,good,"accept",1).startswith(b"E0700")


def optional_sum(ty, bits, guard="xy", add="xy", op=">", name="f"):
    return (f"#pure #terminates Option<{ty}> {name}({ty} x,{ty} y){{"
            f"if({guard[0]}{op}{2**bits-1}-{guard[1]}){{return None;}}"
            f"return Some({add[0]}+{add[1]});}}").encode()


def sum_oracle(folder,stream,zero):
    # Compare all six tests and all ordered binder pairs with a direct
    # byte-domain evaluation. Execute the checked subtraction first.
    # A wrong exit, wrong value or evaluation of an overflowing sum fails.
    pairs = ("xx","xy","yx","yy")
    data = []
    expected = []
    for guard,add,op in product(pairs,pairs,OPS):
        def valid(x,y):
            env = {"x":x,"y":y}
            if OPS[op](env[guard[0]],255-env[guard[1]]):
                return x+y>255
            return env[add[0]]+env[add[1]]==x+y<=255
        expected.append(all(valid(x,y) for x in range(256) for y in range(256)))
        data.append(optional_sum("u8",8,guard,add,op,"f"+str(len(data))))
    assert len(data)==96 and sum(expected)==4
    src = folder/"sum.c100"
    for i,(decl,ok) in enumerate(zip(data,expected)):
        program = b"module sums;"+decl
        src.write_bytes(program)
        art = folder/f"sum-{i}.cert"
        direct = run(folder,stream,"--certify",f"f{i}",data=program,status=int(not ok))
        cmd = [zero,"prove",src,"--json","--certify",f"f{i}","-o",art]
        result = subprocess.run(cmd,cwd=folder,capture_output=True,env={"PATH":""},timeout=20)
        assert result.returncode==int(not ok), (decl,result.stdout,result.stderr)
        row = json.loads(result.stdout)
        if ok:
            assert row["rule"]=="unsigned-sum-v1" and row["certificate"]=="checked"
            assert art.read_bytes()==direct
        else:
            # A possible trap may fail mandatory #terminates checks
            # before certificate construction. Neither path may issue.
            assert not art.exists() and direct.startswith(b"E070")
            if "diagnostics" in row:
                assert row["diagnostics"][0]["code"].startswith("E070")
            else:
                assert row["certificate"]=="rejected" and not row["checked"]


def check_sum(issue,replay,interchange):
    prefix = b"module sums;"
    for ty,n in (("u8",8),("u16",16),("u32",32),("u64",64),("usize",64)):
        for guard,add in product(("xy","yx"),repeat=2):
            src = prefix+optional_sum(ty,n,guard,add)
            good = interchange(src,"f")
            observed = json.loads(replay(src,good,"f@unsigned-sum-v1"))
            assert observed["width"]==n and not observed["signed"]
            assert observed["checked"]==["sub-safe","overflow-iff-none","add-safe","some-exact","termination"]
            rows = [line for line in good.splitlines(keepends=True) if line.startswith(b"sum ")]
            assert len(rows)==7 and sum(int(w)<<(16*i) for i,w in enumerate(rows[0].split()[1:]))==2**n-1
            assert rows[1]==(b"sum 1 0 2 1\n" if guard=="xy" else b"sum 0 1 2 1\n")
            other = prefix+optional_sum(ty,n,guard,add[::-1])
            assert replay(other,good,"f",1).startswith(b"E0700")
    src = prefix+optional_sum("usize",64)
    good = issue(src,"f")
    assert b"forall x y usize64" in good
    assert replay(src.replace(b"usize",b"u64"),good,"f",1).startswith(b"E0700")
    rows = good.splitlines(keepends=True)
    for i in range(-7,0):
        for j in range(1,5):
            forged = rows.copy()
            fields = rows[i].split()
            fields[j] = str(int(fields[j]) ^ 1).encode()
            forged[i] = b" ".join(fields)+b"\n"
            assert replay(src,b"".join(forged),"f",1).startswith(b"E0700")
    for bad in (good+rows[-1],good[:-len(rows[-1])],good.replace(rows[-2],rows[-3]),
                good.replace(rows[-4],b"sum 2147483647 2 0 0\n")):
        assert replay(src,bad,"f",1).startswith(b"E0700")
    # Forge the source, its statement and the arithmetic witness together.
    small = src.replace(b"615-", b"614-")
    forged = good.replace(b"615-", b"614-").replace(b"sum 65535", b"sum 65534")
    assert replay(small,forged,"f",1).startswith(b"E0700")
    for old,new in ((b"x>",b"x>="),(b"-y",b"-x"),(b"+y",b"+x"),(b"615-",b"614-"),
                    (b"None",b"Some(x)"),(b"Some(x+y)",b"None"),(b"#pure ",b""),
                    (b"#terminates ",b""),(b" y){",b" y)#requires(false){"),
                    (b"return Some",b"#check(true);return Some")):
        bad = src.replace(old,new)
        assert bad!=src
        assert issue(bad,"f",1).startswith(b"E070"),bad
        assert replay(bad,good,"f",1).startswith(b"E070"),bad


def pack_src(n,x,s,y,t,z,name="f"):
    return (f"#pure #terminates u{n} {name}(u{x} a,u{y} b,u{z} c){{return "
            f"cast<u{n}>(a)*{1<<s}+cast<u{n}>(b)*{1<<t}+cast<u{n}>(c);}}").encode()


def pack_layouts():
    for n in (32,64):
        for x,y,z in product((8,16,32),repeat=3):
            for t in range(z,n+1):
                for s in range(t+y,n-x+1):
                    yield n,x,s,y,t,z


def pack_oracle(scan,folder,stream,zero):
    # Check every ordered, disjoint placement. The per-function suite
    # below also interchanges complete evidence for representative
    # layouts. Here compare whole inventories in bounded batches.
    cases = list(pack_layouts())
    assert len(cases)==4452
    prefix = b"module pack;"
    for at in range(0,len(cases),64):
        group = cases[at:at+64]
        body = b"".join(pack_src(*p,f"f{i}") for i,p in enumerate(group))
        rows = scan(prefix+body,individual=False)["functions"]
        assert len(rows)==len(group)
        for row,(n,x,s,y,t,z) in zip(rows,group):
            assert row["ok"] and row["rule"]=="unsigned-pack-v1"
            assert row["inputWidths"]==[x,y,z] and row["bitOffsets"]==[s,t,0]
            assert row["width"]==n and row["signed"] is False
    # Both execution engines must agree on zero, each input basis bit,
    # all ones and a mixed pattern. The oracle uses shifts and bitwise OR.
    tmp = folder/"pack.c100"
    for layout in PACK_SAMPLES:
        n,x,s,y,t,z = layout
        values = [(0,0,0), (2**x-1,2**y-1,2**z-1)]
        values.append(tuple(0xa5966677 % 2**w for w in (x,y,z)))
        for j,width in enumerate((x,y,z)):
            values.extend(tuple(1<<i if k==j else 0 for k in range(3)) for i in range(width))
        checks = [f"#check(f({a},{b},{c})=={(a<<s)|(b<<t)|c});" for a,b,c in values]
        code = prefix+pack_src(*layout)+b"i32 trial(){"+("".join(checks)+"return 42;}").encode()
        tmp.write_bytes(code)
        assert run(folder,stream,"--eval","trial",data=code)==b"42\n"
        assert run(folder,zero,"eval",tmp,"trial")==b"42\n"


PACK_SAMPLES = ((32,8,16,8,8,8),(32,16,16,8,8,8),(32,8,23,8,13,8),
                (64,32,32,16,16,16),(64,8,56,8,45,32),(64,16,48,8,32,32))


def check_pack(issue,replay,interchange):
    prefix = b"module pack;"
    for n,x,s,y,t,z in PACK_SAMPLES:
        src = prefix+pack_src(n,x,s,y,t,z)
        good = interchange(src,"f")
        selector = f"unsigned-pack-v1={n}:{x}:{s}:{y}:{t}:{z}"
        result = json.loads(replay(src,good,"f@"+selector))
        assert result["requiredRule"]==selector and result["inputWidths"]==[x,y,z]
        assert result["bitOffsets"]==[s,t,0]
        rows = [r for r in good.splitlines() if r.startswith(b"pck ")]
        assert len(rows)==3+n//4
        data = [list(map(int,r.split()[1:])) for r in rows]
        assert data[:2]==[[x,s,y,t],[z,n,s-t-y,t-z]]
        bits = [0]*n
        for offset,width,base in ((s,x,1),(t,y,33),(0,z,65)):
            bits[offset:offset+width] = range(base,base+width)
        assert sum(data[2:-1],[])==bits
        assert sum(w<<(16*i) for i,w in enumerate(data[-1]))==(((2**x-1)<<s)|((2**y-1)<<t)|(2**z-1))
    # The last layout matches the standard library. Mutate every field
    # including unused bits and attack shift arithmetic with INT_MAX.
    lines = good.splitlines(keepends=True)
    for i in range(-19,0):
        for j in range(1,5):
            forged = lines.copy()
            fields = lines[i].split()
            fields[j] = str(int(fields[j]) ^ 1).encode()
            forged[i] = b" ".join(fields)+b"\n"
            assert replay(src,b"".join(forged),"f",1).startswith(b"E0700")
    for bad in (good+lines[-1],good[:-len(lines[-1])],good.replace(lines[-2],lines[-3]),
                good.replace(b"pck 16 48",b"pck 16 2147483647"),
                good.replace(b"48 8 32",b"48 8 2147483647")):
        assert bad!=good and replay(src,bad,"f",1).startswith(b"E0700")
    shifted = prefix+pack_src(64,16,47,8,32,32)
    other = interchange(shifted,"f")
    assert replay(shifted,good,"f",1).startswith(b"E0700")
    assert replay(shifted,other,"f@"+selector,1).startswith(b"E0700")
    # Match the source and header when forging the multipliers.
    # The first multiplier is one below its power. The second overlaps z.
    for old,new in ((b"281474976710656",b"281474976710655"),(b"4294967296",b"2147483648")):
        assert replay(src.replace(old,new),good.replace(old,new),"f",1).startswith(b"E0700")
    for old,new in ((b"(a)",b"(b)"),(b"(c)",b"(a)"),(b"(b)",b"(c)"),
                    (b"*4294967296",b"*4294967295"),(b"*4294967296",b"/4294967296"),
                    (b"*281474976710656",b"*0"),(b"return ",b"#check(true);return "),
                    (b"#pure ",b""),(b"#terminates ",b""),(b"u64",b"usize"),
                    (b" c){",b" c)#requires(false){")):
        bad = src.replace(old,new)
        assert bad!=src
        assert issue(bad,"f",1).startswith(b"E070"),bad
        assert replay(bad,good,"f",1).startswith(b"E070"),bad


def extract_bits(n,m,shift,name="pick",divide=True):
    value = f"(x/{1<<shift})" if divide else "x"
    return (f"#pure #terminates u{m} {name}(u{n} x)"
            f"{{return cast<u{m}>({value}%{1<<m});}}").encode()


def bit_oracle(scan,folder,stream,zero):
    # Exercise every field placement, including unaligned shifts and the
    # highest bit of a u64. The execution oracle uses shifts and masks.
    count = 0
    prefix = b"module packed;"
    for n,m in ((16,8),(32,8),(32,16),(64,8),(64,16),(64,32)):
        functions = [extract_bits(n,m,s,f"f{s}") for s in range(n-m+1)]
        rows = scan(prefix+b"".join(functions))["functions"]
        assert len(rows)==n-m+1
        for shift,row in enumerate(rows):
            assert row["rule"]=="unsigned-field-v1" and row["signed"] is False
            assert (row["inputWidth"],row["width"],row["bitOffset"])==(n,m,shift)
        count += len(rows)
        words = (0,(1<<n)-1,1<<(n-1),0xBADC0FFEE0DDF00D % (1<<n))
        calls = [f"#check(f{s}({x})=={(x>>s)&((1<<m)-1)});" for s in range(n-m+1) for x in words]
        source = prefix+b"".join(functions)+b"i32 trial(){"+("".join(calls)+"return 42;}").encode()
        tmp = folder/"extraction.c100"
        tmp.write_bytes(source)
        assert run(folder,stream,"--eval","trial",data=source)==b"42\n"
        assert run(folder,zero,"eval",tmp,"trial")==b"42\n"
    assert count==190


def check_bits(issue,replay,interchange):
    prefix = b"module packed;"
    for n,m,shift in ((16,8,8),(32,16,13),(64,8,32),(64,32,0),(64,32,32)):
        src = prefix+extract_bits(n,m,shift,divide=shift!=0)
        good = interchange(src,"pick")
        pin = f"unsigned-field-v1={n}:{shift}:{m}"
        assert json.loads(replay(src,good,"pick@"+pin))["requiredRule"]==pin
        wrong = f"pick@unsigned-field-v1={n}:{0 if shift else 1}:{m}"
        assert replay(src,good,wrong,1).startswith(b"E0700")
        assert interchange(src.replace(b" x)",b" word)").replace(b"(x",b"(word"),"pick")==good
        shifted = prefix+extract_bits(n,m,(shift+1)%(n-m+1))
        assert replay(shifted,good,"pick",1).startswith(b"E0700")
        if shift==0:
            explicit = prefix+extract_bits(n,m,0)
            assert interchange(explicit,"pick")!=good
            assert replay(explicit,good,"pick",1).startswith(b"E0700")
        rows = good.splitlines(keepends=True)
        data = rows[-(2+m//2):]
        assert all(line.startswith(b"bit ") for line in data)
        numbers = [list(map(int,line.split()[1:])) for line in data]
        assert numbers[0]==[shift,m,n-shift,n-shift-m]
        mapping = sum(numbers[1:-1],[])
        assert mapping[::2]==list(range(m)) and mapping[1::2]==list(range(shift,shift+m))
        assert sum(x<<(16*j) for j,x in enumerate(numbers[-1]))==((1<<m)-1)<<shift
        if (n,m,shift) not in ((64,8,32),(64,32,0)):
            continue
        for i in range(-len(data),0):
            for j in range(1,5):
                fields = rows[i].split()
                fields[j] = str(int(fields[j]) ^ 1).encode()
                forged = rows.copy()
                forged[i] = b" ".join(fields)+b"\n"
                assert replay(src,b"".join(forged),"pick",1).startswith(b"E0700")
        for bad in (good+rows[-1],good[:-len(rows[-1])],good.replace(rows[-2],rows[-3]),
                    good.replace(b"bit ",b"bit 0",1),good.replace(data[0],b"bit 2147483647 1 1 1\n")):
            assert replay(src,bad,"pick",1).startswith(b"E0700")
    src = prefix+extract_bits(64,8,32)
    good = issue(src,"pick")
    # Change the typed expression and all header occurrences together.
    # Evidence must establish exact powers and the target width.
    for old,new in ((b"4294967296",b"4294967297"),(b"%256",b"%255")):
        assert replay(src.replace(old,new),good.replace(old,new),"pick",1).startswith(b"E0700")
    for old,new in ((b"4294967296",b"3"),(b"4294967296",b"0"),(b"%256",b"%255"),
                    (b"4294967296",b"9223372036854775808"),(b"u64",b"usize"),(b"u8",b"u16"),
                    (b"/",b"%"),(b"return",b"#check(true);return"),(b"#pure ",b""),
                    (b"#terminates ",b""),(b"x){",b"x)#requires(x>0){")):
        bad = src.replace(old,new)
        assert bad!=src
        assert issue(bad,"pick",1).startswith(b"E070"),bad
        assert replay(bad,good,"pick",1).startswith(b"E070"),bad


SHARE = (b"module workers; #pure #terminates usize f(usize n,usize p){if(p<1){return 1;}"
         b"usize q=n/p;if(q==0){return 1;}return q;}")


def share_oracle(scan):
    # Each accepted guard must return the fallback exactly on zero.
    # Compute branch identity as well as the concrete quotient. A guard
    # returning 1 for q==1 has the same value but takes the wrong exit.
    rows, valid = [], []
    for i,(guard,op,limit) in enumerate(product(("<1","<=0","==0","<=1"),OPS,(0,1))):
        sample = SHARE.split(b"; ",1)[1].replace(b" f(",f" f{i}(".encode())
        rows.append(sample.replace(b"p<1",("p"+guard).encode()).replace(b"q==0",f"q{op}{limit}".encode()))
        for n,p in product((0,1,2,3,9,2**64-1),repeat=2):
            if OPS[guard[:-1]](p,int(guard[-1])) != (p==0):
                break
            if p and OPS[op](n//p,limit) != (n//p==0):
                break
        else:
            valid.append(i)
    results = scan(b"module shares;"+b"".join(rows),1)["functions"]
    assert len(results)==len(rows) and all(row["rule"]=="guarded-share-v1" for row in results)
    assert [i for i,r in enumerate(results) if r["ok"]]==valid and len(valid)==9


def check_share(issue,replay,interchange):
    good = interchange(SHARE,"f")
    renamed = SHARE.replace(b" q",b" quotient").replace(b"(q",b"(quotient")
    assert interchange(renamed,"f")==good
    assert interchange(SHARE.replace(b"p<1",b"p==0"),"f")!=good
    changed = SHARE.replace(b"p<1",b"p<=0").replace(b"q==0",b"q<1")
    assert interchange(changed,"f")!=good
    assert replay(changed,good,"f",1).startswith(b"E0700")
    rows = good.splitlines(keepends=True)
    for i in range(-7,0):
        assert rows[i].startswith(b"shr ")
        for j in range(1,5):
            fields = rows[i].split()
            fields[j] = str(int(fields[j]) ^ 1).encode()
            forged = rows.copy()
            forged[i] = b" ".join(fields)+b"\n"
            assert replay(SHARE,b"".join(forged),"f",1).startswith(b"E0700")
    for bad in (good[:-len(rows[-1])],good+rows[-1],good.replace(rows[-2],rows[-3]),
                good.replace(b"shr 0",b"shr 00"),good.replace(b"max(1,n)",b"max(2,n)")):
        assert replay(SHARE,bad,"f",1).startswith(b"E0700")
    # A plausible rank table cannot substitute a different numerator.
    altered = SHARE.replace(b"n/p",b"p/p")
    assert replay(altered,good.replace(b"q=n/p",b"q=p/p"),"f",1).startswith(b"E0700")
    for old,new in ((b"p<1",b"p<=1"),(b"p<1",b"p>0"),(b"n/p",b"p/p"),(b"n/p",b"n/n"),
                    (b"q==0",b"q<=1"),(b"q==0",b"q!=0"),(b"q==0",b"p==0"),
                    (b"return 1;",b"return 0;"),(b"return q",b"return n"),
                    (b"return q",b"return p"),(b"#pure ",b""),(b"#terminates ",b""),
                    (b"n/p",b"n%p"),(b"usize",b"u64"),(b"p){if",b"p)#requires(p>0){if"),
                    (b"return q;",b"#check(true);return q;")):
        bad = SHARE.replace(old,new)
        assert bad != SHARE
        assert issue(bad,"f",1).startswith(b"E070"),bad
        assert replay(bad,good,"f",1).startswith(b"E070"),bad


STATUS = (b"module close; i64 f(i64 x,i64 y){if(x>0){return -5;}if(x<0){return x;}"
          b"if(y>0){return -5;}return y;}")


def status_oracle(scan):
    # Enumerate all eight guard combinations and all 81 exit vectors.
    # Use actual unequal payloads and integer extremes independently of
    # the checkers' symbolic signs. The chosen value must be preserved.
    accepted = 0
    for a,b,c in product("<>",repeat=3):
        functions = ["module close;"]
        valid = []
        for i,exits in enumerate(product(("x","y","-5"),repeat=4)):
            functions.append(f"i64 f{i}(i64 x,i64 y){{if(x{a}0){{return {exits[0]};}}"
                             f"if(x{b}0){{return {exits[1]};}}if(y{c}0){{return {exits[2]};}}"
                             f"return {exits[3]};}}")
            for x,y in product((-2**63,-7,0,9,2**63-1),repeat=2):
                selected = x or y
                expected = -5 if selected>0 else selected
                index = (0 if OPS[a](x,0) else 1 if OPS[b](x,0) else
                         2 if OPS[c](y,0) else 3)
                if {"x":x,"y":y,"-5":-5}[exits[index]] != expected:
                    break
            else:
                valid.append(i)
        rows = scan("".join(functions).encode(),1)["functions"]
        assert len(rows)==81 and all(r["rule"]=="status-selection-v1" for r in rows)
        assert [i for i,r in enumerate(rows) if r["ok"]] == valid
        accepted += len(valid)
    assert accepted == 2


def check_status(issue,replay,interchange):
    good = interchange(STATUS,"f")
    grouped = STATUS.replace(b"x",b"primary").replace(b"return -5;",b"return ((-5));")
    assert interchange(grouped,"f") == good
    reordered = STATUS.replace(b"if(x>0){return -5;}if(x<0){return x;}",
                               b"if(x<0){return x;}if(x>0){return -5;}")
    assert interchange(reordered,"f") != good
    assert replay(reordered,good,"f",1).startswith(b"E0700")
    # Keep the header, source and all nine rows consistent while
    # returning Y on primary failure. Replay must still demand X.
    forged = good.replace(b"return x",b"return y")
    for y in range(3):
        forged = forged.replace(f"sts 0 {y} 1 0".encode(),f"sts 0 {y} 1 1".encode())
    assert replay(STATUS.replace(b"return x",b"return y"),forged,"f",1).startswith(b"E0700")
    lines = good.splitlines(keepends=True)
    assert all(line.startswith(b"sts ") for line in lines[-9:])
    for i in range(-9,0):
        for j in range(1,5):
            fields = lines[i].split()
            fields[j] = str(int(fields[j]) ^ 1).encode()
            changed = lines.copy()
            changed[i] = b" ".join(fields)+b"\n"
            assert replay(STATUS,b"".join(changed),"f",1).startswith(b"E0700")
    for forged in (good+lines[-1],good[:-len(lines[-1])],good.replace(lines[-2],lines[-3]),
                   good.replace(b"positive=-5",b"positive=-6"),good.replace(b"sts 0",b"sts 00")):
        assert replay(STATUS,forged,"f",1).startswith(b"E0700")
    for old,new in ((b"return x;",b"return y;"),(b"return y;",b"return x;"),
                    (b"x>0",b"x<0"),(b"y>0",b"y<0"),(b"y>0",b"x>0"),
                    (b"y>0",b"y>=0"),(b"y>0",b"y>1"),(b"-5",b"-6"),
                    (b"i64",b"isize"),(b"i64",b"i32"),(b"i64 f",b"async i64 f"),
                    (b"y){if",b"y)#requires(x<=0){if"),
                    (b"return x;",b"return x+0;"),(b"return y;",b"#check(true);return y;")):
        bad = STATUS.replace(old,new)
        assert bad != STATUS
        assert issue(bad,"f",1).startswith(b"E0700"), bad
        assert replay(bad,good,"f",1).startswith(b"E0700"), bad


def coverage(folder, stream, zero):
    """Compare inventories and claims independently of the selected target."""
    src = folder / "inventory.c100"

    def scan(data, status=0, reference=True, individual=True):
        src.write_bytes(data)
        def report(*args):
            p = subprocess.run(args, cwd=folder, input=data, capture_output=True,
                               env={"PATH": ""}, timeout=20)
            assert p.returncode == status, (args, status, p.returncode, p.stderr[:400])
            assert len(p.stdout.splitlines()) == 1
            result = json.loads(p.stdout)
            assert result["ok"] == (status == 0)
            return result
        seen = report(stream, "--certificate-coverage")
        if reference:
            expected = report(zero, "prove", src, "--certificate-coverage", "--json")
            for row in expected["functions"]:
                assert row["trusted"][2] == "C100 checker and interpreter"
                row["trusted"][2] = "C100 stream checker"
            assert seen == expected, (seen, expected)
        if "functions" in seen:
            for row in seen["functions"]:
                assert row["ok"] == bool(row["checked"]) == (row["certificate"] == "checked")
                if row["ok"] and individual:
                    name = row["function"]
                    proof = run(folder, stream, "--certify", name, data=data)
                    assert row == json.loads(run(folder, stream, "--replay-proof", name,
                                                 data=data+b"\0"+proof))
        return seen

    pack_oracle(scan,folder,stream,zero)
    sum_oracle(folder,stream,zero)
    bit_oracle(scan,folder,stream,zero)
    share_oracle(scan)
    status_oracle(scan)
    assert not scan(b"module empty;")["functions"]
    mixed = (b"module mixed; void f(){} void g(){} pub T identity<T>(T x){return x;}"
             b"i32 use(){return identity::<i32>(42);} async i32 later(){return 42;}" +
             interval_fn("bad", "half(y,x)") + interval_fn("half", "x+(y-x)/2") +
             interval_fn("cycle", "cycle(x,y)") + interval_fn("quarter", "half(x,half(x,y))"))
    rows = scan("// moved \u2603\n".encode()+mixed, 1)["functions"]
    assert [r["function"] for r in rows] == [
        "f","g","identity","use","later","bad","half","cycle","quarter"]
    assert [r["certificate"] for r in rows][-4:] == ["rejected","checked","unsupported","checked"]
    for data in (SOURCE, local_product(), (ROOT/"examples/numerical/multiply_add.c100").read_bytes(),
                 pair("select","c"), pair("max","x>y"), pair("min","x<y"), clamp()):
        scan(data)
    scan(clamp(exits="xbx"), 1)
    # An exact byte count matters. Failure of one declaration must not
    # prevent replay of the following independent proof.
    prototype = b"module cap;" + interval_fn("m", "x+(y-x)/2")
    size = len(run(folder, stream, "--certify", "m", data=prototype))
    name = "m"*(8193-size)
    data = b"module cap;" + b"".join(interval_fn(n, "x+(y-x)/2") for n in (name,name+"x","tail"))
    result = scan(data, 2)
    assert result["summary"] == dict(total=3, checked=2, failed=1, rejected=0, unsupported=0)
    assert result["functions"][1]["failure"] == "artifact-size-limit"
    assert result["functions"][1]["limitBytes"] == 8192
    for invalid in (SOURCE+b"void unrelated(){#prove(false);}", SOURCE+b"i32 broken(){return true;}"):
        bad = scan(invalid, 1, reference=False)
        assert bad["diagnostics"] and "functions" not in bad

    # A rejected window cannot contaminate the row or goal storage of
    # the next proof. Exercise both maximum length and one-byte cases.
    windows = (b"module many;" + window(bytes(range(16)), "first") +
               window(b"abc", "bad").replace(b"s+1", b"s+2") +
               window(b"z", "last") + interval_fn("mid", "x+(y-x)/2"))
    assert [r["certificate"] for r in scan(windows, 1)["functions"]] == [
        "checked", "rejected", "checked", "checked"]

    maps = (b"module more;u8 first(u8 x){u8 v=x%16;if(v<10){return 48+v;}return v;}"
            b"u8 bad(u8 x){if(x==255){return x+1;}return x;}"
            b"u8 last(u8 y){if(y>=5){return y-5;}return y;}" + window(b"a"))
    rows = scan(maps, 1)["functions"]
    assert [r["certificate"] for r in rows] == ["checked", "rejected", "checked", "checked"]
    assert "outputMap" not in rows[1]

    result_maps = (b"module msg;enum E{A,B};Result<u8,E> first(u8 x){"
                   b"if(x<4){return Err(E.A);}return Ok(x-4);}"
                   b"Result<u8,E> bad(u8 x){if(x==255){return Ok(x+1);}return Err(E.B);}"
                   b"u8 middle(u8 x){if(x==255){return 0;}return x+1;}"
                   b"enum F{C}; Result<u8,F> last(u8 x){if(x<5){return Err(F.C);}return Ok(x);}")
    rows = scan(result_maps, 1)["functions"]
    assert [r["certificate"] for r in rows] == ["checked", "rejected", "checked", "checked"]
    assert not {"outputMap","errorType","errorMembers"} & rows[1].keys()
    assert rows[0]["errorType"] == "msg.E" and rows[3]["errorType"] == "msg.F"
    assert "errorType" not in rows[2]

    # The issuer must distinguish safe execution from correct byte
    # significance. A bad writer must leave no frame or claim behind.
    prefix = b"module codec;pub enum Failure{InvalidOffset,Truncated};"
    reader = codec_source()
    writer = codec_source(True).removeprefix(prefix).replace(b"convert",b"write")
    wrong = writer.replace(b"write",b"wrong").replace(b"p+1",b"p+0")
    rows = scan(reader+wrong+writer, 1)["functions"]
    assert [row["certificate"] for row in rows] == ["checked","rejected","checked"]
    assert not {"byteOrder","errorType"} & rows[1].keys()

    # Clearing a range predicate must also clear the first scratch
    # node. Exercise accepted and rejected goals followed by a predicate.
    cursor = ("module consecutive;" + CURSOR_CASES["allowed"][3]).encode()
    tail = b"bool whitespace(u8 v){return v==32||v==9;}"
    assert scan(cursor+tail)["functions"][1]["acceptedBytes"] == [9,32]
    rows = scan(cursor.replace(b"return true;",b"return false;")+tail,1)["functions"]
    assert rows[0]["certificate"] == "rejected" and "acceptedMask" not in rows[0]
    assert rows[1]["acceptedBytes"] == [9,32]

    # Failed caller rows publish no checked fields. The same helpers
    # remain independently checkable later in this coverage traversal.
    for invalid in (EQUAL_SOURCE.replace(b"0==order",b"0!=order"),
                    MAPPED_SOURCE.replace(b"i+1",b"i+0")):
        rows = scan(invalid,1)["functions"]
        assert rows[0]["certificate"] == "rejected"
        assert not {"weights","minimumValue","maximumValue","byteMap"} & rows[0].keys()
        assert all(r["ok"] for r in rows[1:])

    affine_coverage(scan)

    # Each coverage root must rebuild the dependency order and masks.
    # An incomplete DAG cannot leave a checked mask for the next root.
    reserved = RANGE_BODY.replace(b"allowed(",b"unsupported(").replace(b"valid(x)",b"valid(0)")
    rows = scan(b"module app;"+reserved+RANGE_BODY+RANGE_HELPERS)["functions"]
    assert rows[0]["certificate"]=="unsupported" and "acceptedMask" not in rows[0]
    assert [r["acceptedBytes"] for r in rows[1:]] == [list(range(20,220))]*2+[list(range(20))]

    # Cross-check source membership independently, including private
    # declarations, on every installed standard library module.
    total = checked = 0
    for source in sorted((ROOT/"std").glob("*.c100")):
        script = 'exec "$1" --certificate-coverage-project < "$2" 3< "$3" 4< "$3"'
        observed = json.loads(run(folder, "/bin/sh", "-c", script, "coverage", stream, source, ROOT))
        original = zero.parent.parent / "std" / source.name
        if not original.is_file():
            original = source
        baseline = json.loads(run(folder, zero, "prove", original, "--certificate-coverage", "--json"))
        def spans(report):
            return [(r["function"], r["start"], r["end"]) for r in report["functions"]]
        assert spans(observed) == spans(baseline), source
        def exchange(row, ref):
            name = ref["function"]
            proof = folder/"conversion.cert"
            run(folder,zero,"prove",original,"--certify",name,"-o",proof,"--json")
            issue = 'exec "$1" --certify-project "$4" < "$2" 3< "$3" 4< "$3"'
            direct = run(folder,"/bin/sh","-c",issue,"conversion",stream,source,ROOT,name)
            assert direct == proof.read_bytes()
            replay = 'exec "$1" --replay-proof-project "$4" < "$2" 3< "$3" 4< "$3" 6< "$5"'
            seen = run(folder,"/bin/sh","-c",replay,"conversion",stream,source,ROOT,name,proof)
            assert json.loads(seen) == row
            proof.write_bytes(direct)
            assert json.loads(run(folder,zero,"replay-proof",original,name,proof,"--json")) == ref

        for row, ref in zip(observed["functions"],baseline["functions"]):
            assert row["certificate"] == ref["certificate"], (source,row["function"])
            if ref["rule"] == "unsigned-pack-v1":
                assert source.name=="workers.c100" and row["function"]=="make_job"
                assert row["inputWidths"]==[16,8,32] and row["bitOffsets"]==[48,32,0]
                assert {**ref,"trusted":row["trusted"]}==row
                exchange(row,ref)
            if ref["rule"] == "unsigned-sum-v1":
                assert source.name=="workers.c100" and row["function"]=="checked_sum"
                assert {**ref,"trusted":row["trusted"]}==row
                exchange(row,ref)
            if ref["rule"] == "unsigned-field-v1":
                assert source.name=="workers.c100" and row["inputWidth"]==64
                assert (row["width"],row["bitOffset"])=={"job_kind":(8,32),"job_data":(32,0)}[row["function"]]
                assert {**ref,"trusted":row["trusted"]}==row
                exchange(row,ref)
            if ref["rule"] == "guarded-share-v1":
                assert source.name == "workers.c100" and row["function"] == "share"
                assert {**ref,"trusted":row["trusted"]} == row
                exchange(row,ref)
            if ref["rule"] == "status-selection-v1":
                assert source.name == "net.c100" and row["function"] == "after_close"
                assert {**ref,"trusted":row["trusted"]} == row
                exchange(row,ref)
            if ref["rule"] in ("slice-equal-v1","byte-prefix-v1","mapped-byte-fold-v1"):
                assert row["ok"] and row["dependencies"] == ref["dependencies"]
                assert {**ref,"trusted":row["trusted"]} == row
                exchange(row,ref)
            if ref["rule"] in ("slice-scan-v2","slice-fill-v1","slice-bisect-v2","slice-compare-v1",
                                "byte-range-v1"):
                assert row["ok"] and row["width"] == ref["width"] and row["signed"] == ref["signed"]
                for key in ("acceptedBytes", "acceptedMask", "predicate", "conditional"):
                    assert row.get(key) == ref.get(key)
                exchange(row,ref)
            if ref["rule"] in ("byte-map-v1", "byte-result-map-v1"):
                name = ref["function"]
                assert row["ok"] and row["outputMap"] == ref["outputMap"]
                exchange(row,ref)
                if ref["rule"] == "byte-result-map-v1":
                    assert row["errorType"] == ref["errorType"]
                    assert row["errorMembers"] == ref["errorMembers"]
                    if name == "sextet":
                        alphabet = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
                        values = [alphabet.index(i) if i in alphabet else 259 if i == 61 else 258
                                  for i in range(256)]
                    else:
                        assert name == "continuation"
                        values = [i%64 if 128<=i<=191 else 259 for i in range(256)]
                    assert row["outputMap"] == "".join(f"{v:03x}" for v in values)
            if row["ok"]:
                assert ref["ok"] and row["checked"] == ref["checked"] and row["rule"] == ref["rule"]
                if row["rule"] == "byte-fold-v1":
                    assert row["weights"] == ref["weights"] and row["maximumValue"] == ref["maximumValue"]
                if row["rule"] == "byte-predicate-v1":
                    assert row["acceptedMask"] == ref["acceptedMask"] and row["acceptedBytes"] == ref["acceptedBytes"]
            else:
                assert row["certificate"] == "unsupported" and not row["checked"]
        if source.name == "io.c100":
            expected = {f"{mode}_u{width}_{order[0]}e": (mode,width,order)
                        for mode,width,order in product(("read","write"),(16,32),("little","big"))}
            for row,ref in zip(observed["functions"],baseline["functions"]):
                name = row["function"]
                if name not in expected:
                    continue
                mode,width,order = expected.pop(name)
                assert row["ok"] and row["rule"] == f"byte-{mode}-v1"
                assert row["width"] == width and row["byteOrder"] == order
                assert row["errorType"] == "std.io.ByteError"
                exchange(row,ref)
            assert not expected
        if source.name == "http.c100":
            for name, expected in (("options_method", b"OPTIONS"), ("connect_method", b"CONNECT")):
                row = next(r for r in observed["functions"] if r["function"] == name)
                assert row["rule"] == "byte-literal-v1" and row["literalHex"] == expected.hex()
                assert row["windowLength"] == len(expected)
                proof = folder/"method.cert"
                run(folder, zero, "prove", original, "--certify", name, "-o", proof, "--json")
                issue = 'exec "$1" --certify-project "$4" < "$2" 3< "$3" 4< "$3"'
                direct = run(folder, "/bin/sh", "-c", issue, "method", stream, source, ROOT, name)
                assert direct == proof.read_bytes()
        total += observed["summary"]["total"]
        checked += observed["summary"]["checked"]
    assert (total, checked) == (216, 48), (total, checked)


def exercise(folder, stream, zero):
    isolated = folder / "empty"
    isolated.mkdir()
    src = folder / "input.c100"
    proof = folder / "proof.cert"

    def issue(data, name="midpoint", status=0):
        return run(isolated, stream, "--certify", name, data=data, status=status)

    def replay(data, evidence, name="midpoint", status=0):
        return run(isolated, stream, "--replay-proof", name, data=data+b"\0"+evidence, status=status)

    def interchange(data, name="midpoint"):
        # Each issuer must produce the other's accepted artifact. The
        # interpreter and the standalone implementation differ in trust.
        src.write_bytes(data)
        run(folder, zero, "prove", src, "--certify", name, "-o", proof, "--json")
        reference = proof.read_bytes()
        checked = json.loads(replay(data, reference, name))
        candidate = issue(data, name)
        assert candidate == reference
        proof.write_bytes(candidate)
        baseline = json.loads(run(folder, zero, "replay-proof", src, name, proof, "--json"))
        assert "C100 stream checker" in checked.pop("trusted")
        assert "C100 checker and interpreter" in baseline.pop("trusted")
        assert checked == baseline, (checked, baseline)
        assert checked["checked"]
        if name == "midpoint":
            assert checked["checked"] == ["sub-safe", "divisor-nonzero", "add-safe", "range"]
        assert not checked["whole_program"] and not checked["native_code"]
        return candidate

    good = interchange(SOURCE)
    # Evidence for an unrelated function never bypasses declaration
    # checking. The legal short circuit keeps the same midpoint proof.
    skipped = SOURCE + b"const bool K=false && (cast<i32>(1.0)==1);"
    assert interchange(skipped) == good
    for bad in (skipped.replace(b"false &&", b"true &&"), skipped.replace(b"cast<i32>", b"cast<bool>")):
        expected = run(isolated, stream, "--check", data=bad, status=1)
        assert expected.startswith(b"E0400") and issue(bad, status=1) == replay(bad, good, status=1) == expected
    remapped = b"// moved\n" + SOURCE.replace(b"u32 a", b"u32 low").replace(b"(a ", b"(low ").replace(
        b"return a ", b"return low ").replace(b"- a)", b"- low)")
    assert interchange(remapped) == good
    template = (b"module local . /* join */ math; pub #pure u32 span(u32 lo,u32 hi) "
                b"#requires(lo<=hi) #ensures(lo<=result && result<=hi) "
                b"{return (lo+((hi-lo)/2));}")
    for width in (8, 16, 32):
        for divisor in (1, 2, 3, min(2**width - 1, 2147483647)):
            source = template.replace(b"u32", f"u{width}".encode()).replace(b"/2", f"/{divisor}".encode())
            certificate = interchange(source, "span")
            if divisor == 1:
                # The fixed reference is required even when multiplied by zero.
                forged = certificate.replace(b"lin 7 1 6 0", b"lin 7 1 5 0")
                assert replay(source, forged, "span", 1).startswith(b"E0700")
    name_span = b"E0700 at [24,32)\n"
    # All header bytes, including line endings, are binding. Parsing
    # accepts exactly five rows with four canonical i32 fields each.
    for i in range(len(good)):
        forged = good[:i]+bytes([good[i] ^ 1])+good[i+1:]
        assert replay(SOURCE, forged, status=1) == name_span, (i, forged)
    for bad in (b"", b"\0"+good, good+b"\0", good[:-1], good+b"lin 4 1 9 1\n",
                good.replace(b"\n", b"\r\n"), b"a"*8193, good.replace(b"lin 4", b"lin 12"),
                good.replace(b"lin 4", b"lin 04"), good.replace(b"lin 4", b"lin -1"),
                good.replace(b"lin 4", b"lin 2147483648"), good.replace(b"lin 4", b"lin 4294967300"),
                good.replace(b"lin 4", b"lin 4 "), good.replace(b"lin 7 1 6 1", b"lin 6 1 7 1")):
        assert replay(SOURCE, bad, status=1) == name_span
    assert run(isolated, stream, "--replay-proof", "midpoint", data=SOURCE, status=1) == name_span
    assert issue(SOURCE+b"\0"+good, status=1).startswith(b"E0001")
    for old, new in ((b"demo", b"test"), (b"/ 2", b"/ 3"), (b"u32", b"u16")):
        assert replay(SOURCE.replace(old, new), good, status=1) == name_span
    for old, new in (
        (b"a <= b", b"a < b"), (b"a <= b", b"b <= a"), (b"a <= b", b"a <= a"),
        (b"#ensures", b"#requires(a <= b) #ensures"),
        (b"#ensures", b"#ensures(result == result) #ensures"),
        (b"a <= result", b"b <= result"), (b"result <= b", b"result <= a"),
        (b"result <= b", b"result < b"), (b"&&", b"||"),
        (b"return a", b"return b"), (b"b - a", b"a - b"),
        (b"return a", b"#check(true); return a"), (b"/ 2", b"/ 0"),
        (b"/ 2", b"/ 2147483648"), (b"/ 2", b"/ (1 + 1)"),
        (b"u32", b"i32"), (b"u32", b"u64"),
    ):
        changed = SOURCE.replace(old, new)
        expected = issue(changed, status=1)
        assert expected.startswith(b"E0700 at [14,"), (old, new, expected)
        assert replay(changed, good, status=1) == expected
    # Matching a name in a monomorphized body cannot select a generic
    # declaration. This instance has the exact supported shape and types.
    generic = SOURCE.replace(b"u32", b"T").replace(b"midpoint(T", b"midpoint<T>(T")
    generic = generic.replace(b"midpoint(40", b"midpoint::<u32>(40")
    assert issue(generic, status=1) == replay(generic, good, status=1) == b"E0700 at [0,0)\n"
    # Force the issuer past the artifact size cap, after a partial header.
    huge = b"x"*8192
    assert issue(SOURCE.replace(b"midpoint", huge), huge, 1).startswith(b"E0700")
    for mode in ("--certify", "--replay-proof"):
        run(isolated, stream, mode, data=SOURCE, status=2)
        run(isolated, stream, mode, "midpoint", "extra", data=SOURCE, status=2)
    for data, name in ((SOURCE, "missing"), (SOURCE, "main"),
                       (b"module m; async u32 f(u32 n){return n;}", "f"),
                       (b"module m; T f<T>(T x){return x;} i32 main(){return f::<i32>(0);}", "f")):
        expected = issue(data, name, 1)
        assert expected.startswith(b"E0700"), expected
        assert replay(data, good, name, 1) == expected
    # A rejected candidate must not publish a certificate even if the
    # selected declaration is valid and every supplied byte is correct.
    for suffix in (b"i32 later(){return true;}", b"void later(){#prove(false);}"):
        bad = SOURCE+suffix
        expected = run(isolated, stream, "--check", data=bad, status=1)
        assert issue(bad, status=1) == replay(bad, good, status=1) == expected
    assert issue(SOURCE) == good
    assert run(isolated, stream, "--eval", "midpoint", "40", "44", data=SOURCE) == b"42\n"
    check_pack(issue, replay, interchange)
    check_sum(issue, replay, interchange)
    check_bits(issue, replay, interchange)
    check_share(issue, replay, interchange)
    check_status(issue, replay, interchange)
    check_orders(issue, replay, interchange)
    check_calls(issue, replay, interchange)
    check_predicates(issue, replay, interchange)
    check_partitions(issue, replay, interchange)
    check_cursors(issue, replay, interchange)
    check_range_calls(folder, stream, issue, replay, interchange)
    check_affine(issue, replay, interchange)
    check_bundles(issue, replay, interchange)
    check_codecs(issue, replay, interchange)
    check_result_maps(issue, replay, interchange)
    check_maps(issue, replay, interchange)
    check_windows(issue, replay, interchange)
    check_folds(issue, replay, interchange)
    check_ieee(issue, replay, interchange)
    project_proofs(folder, stream, zero)
    coverage(folder, stream, zero)
    assert not list(isolated.iterdir())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--zero", type=Path, default=ROOT / "build/c100")
    parser.add_argument("--guarded-live", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="proof interchange ") as tmp:
        exercise(Path(tmp), args.stream.resolve(strict=True), args.zero.resolve(strict=True))
    if args.guarded_live:
        field_publication(args.stream.resolve(strict=True),args.zero.resolve(strict=True))
        guarded_replay(args.stream.resolve(strict=True))
    print("standalone integer and numerical certificates passed")


if __name__ == "__main__":
    main()
