"""Replay byte conversion tables and compare every result to independent oracles."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, start

ROOT = Path(__file__).resolve().parents[1]
PLAIN = "byte-map-v1"
TAGGED = "byte-result-map-v1"
B64 = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
ESCAPES = dict(zip(b'bfnrt', b'\b\f\n\r\t'))
QUOTES = {v: k for k, v in ESCAPES.items()} | {34: 34, 92: 92}
ERRORS = {
    "base64": ("Base64Error", "LengthOverflow,InvalidLength,InvalidByte,InvalidPadding,"
                              "NonCanonical,OutputTooSmall"),
    "utf8": ("Utf8Error", "InvalidOffset,Truncated,InvalidLead,InvalidContinuation,"
                          "Overlong,Surrogate,OutOfRange"),
}
LIBRARIES = {
    "base64": {
        "symbol": lambda x: B64[min(63, x)],
        "sextet": lambda x: B64.index(x) if x in B64 else 259 if x == 61 else 258,
    },
    "utf8": {"continuation": lambda x: x & 63 if 128 <= x < 192 else 259},
    "json": {
        "nibble": lambda x: x-87 if x >= 97 else x-55 if x >= 65 else x-48 if x >= 48 else 0,
        "simple_escape": lambda x: ESCAPES.get(x, x),
        "short_escape": lambda x: QUOTES.get(x, 0),
        "hex_digit": lambda x: b"0123456789abcdef"[x & 15],
    },
}


def invoke(*args, status=0, native=False, driver=CC):
    proc = subprocess.run([driver, *args], cwd=tmp, capture_output=True, timeout=45,
                          env=None if native else dict(os.environ, PATH=""))
    assert proc.returncode == status, (args, proc.returncode, proc.stdout[:400], proc.stderr[:400])
    return proc.stdout


def report(*args, **kw):
    d = json.loads(invoke(*args, "--json", **kw))
    assert d["ok"] == (kw.get("status", 0) == 0), d
    if not d["ok"] and "rule" in d:
        assert d["checked"] == [] and not {"outputMap", "errorType", "errorMembers"} & d.keys()
    return d


def exact(row, values, error=None):
    assert row["ok"] and row["scope"] == "typed-ast" and not row["whole_program"]
    assert not row["native_code"] and row["width"] == 8 and not row["signed"]
    assert row["profile"] == "checked-byte-v1"
    claims = ["byte-coverage", "first-exit", "arithmetic-safe"]
    if error:
        enum, members = error
        assert row["errorType"] == enum and row["errorMembers"] == members.split(",")
        assert row["rule"] == TAGGED
        claims += ["exact-ok-values", "exact-errors"]
        width, prefix = 3, f"{enum}:{members}:"
    else:
        assert "errorType" not in row and "errorMembers" not in row
        assert row["rule"] == PLAIN
        claims += ["exact-values"]
        width, prefix = 2, ""
    assert row["checked"] == claims + ["termination"]
    digits = "".join(f"{n:0{width}x}" for n in values)
    assert len(values) == 256 and row["outputMap"] == digits
    return f'{row["function"]}@{row["rule"]}={prefix}{digits}'


def libraries():
    for module, cases in LIBRARIES.items():
        path = ROOT / f"std/{module}.c100"
        rows = report("prove", path, "--certificate-coverage")["functions"]
        checked = {r["function"]: r for r in rows if r["rule"] in (PLAIN, TAGGED)}
        assert checked.keys() == cases.keys(), checked
        source = path.read_bytes()
        declarations, arrays, checks, original, copied = [], [], [], [], []
        if module in ERRORS:
            enum, members = ERRORS[module]
            declarations.append(f"pub enum {enum} {{{members}}};")
        for name, model in cases.items():
            proof = tmp / name
            vals = [model(x) for x in range(256)]
            tagged = name in ("sextet", "continuation")
            error = (f"std.{module}.{enum}", members) if tagged else None
            row = report("prove", path, "--certify", name, "-o", proof)
            assert row == report("replay-proof", path, name, proof) == checked[name]
            original += ["--require-cert", exact(row, vals, error), proof]
            declarations.append(source[row["start"]:row["end"]].decode())
            arrays.append(f"u16[256] t_{name}=[" + ",".join(map(str, vals)) + "];")
            call, expected = f"{name}(cast<u8>(i))", f"t_{name}[i]"
            if tagged:
                bad = " || ".join(f"(e=={enum}.{m} && {expected}=={256+j})"
                                  for j, m in enumerate(members.split(",")))
                checks.append(f"match ({call}) {{Ok(v)=>{{#check(cast<u16>(v)=={expected});}}"
                              f"Err(e)=>{{#check({bad});}}}}")
            else:
                checks.append(f"#check(cast<u16>({call})=={expected});")
        report("check", path, *original)
        src.write_text("\n".join(["module app;", *declarations, "i32 main(){", *arrays,
                                  "usize i=0;while(i<256){", *checks, "i=i+1;}return 0;}"]))
        for name, model in cases.items():
            row = report("prove", src, "--certify", name, "-o", tmp / name)
            error = ("app." + enum, members) if name in ("sextet", "continuation") else None
            copied += ["--require-cert", exact(row, [model(x) for x in range(256)], error),
                       tmp / name]
        invoke("run", src, *copied)
        for level in ("0", "2"):
            exe = tmp / "parity"
            invoke("build", src, *copied, "--opt", level, "-o", exe, native=True)
            invoke(driver=exe)


# The two guards overlap at 100..199. Only the first may apply there.
BASE = """module app;
u8 test(u8 x){
    if(x<200){return x+1;}
    if(x>=100){return 255-x;}
    return 255+x;
}
i32 probe(){return 7;}
"""
ENUM = "module errors; pub enum Error {Bad, Late, Other};\n"
TAG = """module app;
import errors;
Result<u8,errors.Error> test(u8 x){
    if(x==255){return Err(errors.Error.Bad);}
    if(x!=0){return Ok(x+1);}
    return Err(errors.Error.Late);
}
i32 probe(){return 7;}
"""
TAG_INFO = ("errors.Error", "Bad,Late,Other")
PLAIN_TABLE = [x+1 if x < 200 else 255-x for x in range(256)]
TAG_TABLE = [257, *range(2, 256), 256]


def generated():
    # Exercise both orientations of + and -, every comparison, extremal
    # error ordinal, modulus, and the maximum guard count under the fuel cap.
    heads = "module app; u8 test(u8 x){"
    forms = [
        ("if(x==0){return 255;}return x-1;", lambda x: (x-1) % 256),
        ("if(x>127){return 255-x;}return 128+x;", lambda x: x+128 if x < 128 else 255-x),
        ("u8 v=x%255;if(v<=254){return v+1;}return v;", lambda x: x % 255+1),
        ("if(x!=1 && x==1){return 255+x;}"*7+"return 255-x;", lambda x: 255-x),
        ("if(x<1 || x>=255){return 1;}return x;", lambda x: x if 0 < x < 255 else 1),
        ("u8 v=x%1;if(v!=0){return 0-v;}return v;", lambda x: 0),
    ]
    for body, expected in forms:
        src.write_text(heads+body+"}")
        row = report(*issue)
        assert row == report(*replay)
        exact(row, [expected(x) for x in range(256)])
    members = ",".join(f"E{i}" for i in range(256))
    body = "Result<u8,E> test(u8 x){if(x!=255){return Ok(x);}return Err(E.E255);}"
    src.write_text("module app;enum E{"+members+"};"+body)
    policy = exact(report(*issue), [*range(255), 511], ("app.E", members))
    invoke("check", src, "--require-cert", policy, cert)
    # Size and unsupported limits apply per declaration.
    src.write_text("module app;enum E{"+members+",extra};"+body)
    assert report(*issue, status=1)["certificate"] == "unsupported"
    long_names = members.replace("E254,", "X"*8192+",")
    # Keep the enum at 256 members and exceed only the header limit.
    src.write_text("module app;enum E{"+long_names+"};"+body)
    assert report(*issue, status=2)["failure"] == "artifact-size-limit"
    saved = cert.read_bytes()
    for body in ("if(x!=0){return x+1;}return 0;", "if(x==0){return x-1;}return x;",
                 "if(x!=255){return x;}return 254-x;",
                 "u8 v=x%0;if(v>1){return v;}return 0;"):
        src.write_text(heads+body+"}")
        assert report(*issue, status=1)["certificate"] == "rejected"
        assert cert.read_bytes() == saved
    for text in (
        heads+"if(x<2){return x;}"*8+"return 0;}",
        heads+"if(x<2){x=0;return x;}return 0;}",
        heads+"if(x<2){return x;}else{return 0;}}",
        heads+"if(x<2){return x*2;}return 0;}",
        heads+"if(x<2 && x<=1 && x!=0){return x;}return 0;}",
        heads+"u8 v=x%16;if(v>0){return x;}return v;}",
        heads+"if(x>7){#check(true);return x;}return 0;}",
        heads+"if(x>7){return cast<u8>(x);}return 0;}",
        BASE.replace("u8 test(u8 x){", "u8 test(u8 x) #requires(x>0){"),
        BASE.replace("u8", "u16"),
        "module app;Option<u8> test(u8 x){if(x>0){return Some(x);}return None;}",
        "module app;Result<u8,u8> test(u8 x){if(x>0){return Ok(x);}return Err(0);}",
    ):
        src.write_text(text)
        assert report(*issue, status=1).get("certificate") == "unsupported", text
        assert cert.read_bytes() == saved


def adversarial():
    for text, prefix, original, edit in (
        (BASE, "map ", "x<200", "x<201"), (TAG, "tag ", "x!=0", "x!=1"),
    ):
        src.write_text(text)
        report(*issue)
        saved = cert.read_text()
        lines = saved.splitlines(keepends=True)
        assert len([r for r in lines if r.startswith(prefix)]) == 22

        def forged(value):
            assert value != saved
            cert.write_text(value)
            assert report(*replay, status=1)["certificate"] == "rejected"

        forged(saved+lines[-1])
        forged("".join(lines[:-1]))
        forged(saved.replace("arithmetic-safe", "unchecked"))
        forged(saved.replace("first-exit", "last-exit"))
        forged(saved.replace("v=x\n", "v=x%255\n"))
        for index, field, diff in ((0, 1, 1), (1, 2, 512), (2, 3, 262144), (3, 4, 1 << 27),
                                   (21, 2, 512), (21, 3, 1), (21, 4, 1)):
            row = index-22
            fields = lines[row].split()
            fields[field] = str(int(fields[field])+diff)
            bad = lines.copy()
            bad[row] = " ".join(fields)+"\n"
            forged("".join(bad))
        cert.write_text(saved)
        src.write_text(text.replace(original, edit))
        assert report(*replay, status=1)["certificate"] == "rejected"
        # Forge the new canonical header on the old table.
        forged(saved.replace(original.replace("x", "v"), edit.replace("x", "v")))
        cert.write_text(saved)
    src.write_text(TAG)
    for mutated in ("Late, Bad, Other", "Bad, Late, Renamed"):
        errors.write_text(ENUM.replace("Bad, Late, Other", mutated))
        assert report(*replay, status=1)["certificate"] == "rejected"
    errors.write_text(ENUM)
    # The old tag at 255 is 256, numerically equal to the overflowing
    # tentative payload. A forged header cannot turn an Err into this Ok.
    src.write_text(TAG.replace("Err(errors.Error.Bad)", "Ok(x+1)"))
    assert report(*issue, status=1)["certificate"] == "rejected"
    forged(saved.replace("return Err 0", "return Ok v+1"))
    # An equally truthful table for the reduced value cannot hide zero
    # modulus, even when the result never reads it.
    src.write_text("module app;u8 test(u8 x){u8 v=x%1;if(v==0){return 2;}return 2;}")
    report(*issue)
    saved = cert.read_text()
    src.write_text(src.read_text().replace("x%1", "x%0"))
    forged(saved.replace("x%1", "x%0"))


def policies():
    for text, values, error, edit in (
        (BASE, PLAIN_TABLE, None, BASE.replace("x<200", "x<201")),
        (TAG, TAG_TABLE, TAG_INFO, TAG.replace("Error.Bad", "Error.Other")),
    ):
        src.write_text(text)
        cache = tmp / ("tags" if error else "maps")
        cached = [*issue, "--proof-cache", cache]
        row = report(*cached)
        assert not row["cacheHit"]
        bound = exact(row, values, error)
        expected = bound.split("@")[1]
        rule = expected.split("=")[0]
        saved = cert.read_bytes()
        assert report(*cached)["cacheHit"]
        slot, = cache.iterdir()
        entry = slot.read_text()
        slot.write_text(entry[:-2]+"1\n")
        assert not report(*cached)["cacheHit"]
        assert slot.read_text() == entry and cert.read_bytes() == saved
        flags = ["--require-cert", bound, cert]
        assert report("check", src, *flags)["requiredRule"] == expected
        other = TAGGED if not error else PLAIN
        for bad in (bound[:-1]+("0" if bound[-1] != "0" else "1"), "test@"+other,
                    "test@byte-predicate-v1="+"0"*64):
            assert report("check", src, "--require-cert", bad, cert,
                          status=1)["certificate"] == "rejected"
        invalid = [bound[:-1], bound+"0", bound[:-1]+'"', bound[:-1]+"A"]
        if error:
            invalid += [bound.replace("Error:", "Error::"), bound.replace("Bad,", ","),
                        bound.replace("errors.", ""), bound.replace(":101", ":201")]
            for old, new in (("Bad,Late", "Late,Bad"), ("Other", "Renamed"),
                             ("errors.Error", "other.Error"), (",Other:", ":")):
                invoke("check", src, "--require-cert", bound.replace(old, new), cert, status=1)
        for bad in invalid:
            invoke("check", src, "--require-cert", bad, cert, status=2)
        for options in (flags, ["--derive-cert", bound]):
            src.write_text(text)
            report(*issue)
            with start("live", src, *options) as (proc, read):
                assert read()["activeCertificate"]["requiredRule"] == expected
                src.write_text(edit.replace("return 7", "return 9"))
                assert not report(*cached)["cacheHit"]
                invoke("check", src, "--require-cert", "test@"+rule, cert)
                assert read("reload 1")["error"] == REJECTED
                assert read("call probe")["value"] == 7
                src.write_text(text.replace("return 7", "return 8"))
                report(*issue)
                assert read("reload 1")["revision"] == 2
                assert read("call probe")["value"] == 8
                proc.stdin.write(b"quit\n")
                assert proc.wait(timeout=10) == 0
            # Fresh cache for the second trial.
            cache = tmp / ("other-"+cache.name)
            cached = [*issue, "--proof-cache", cache]


def independent():
    install = tmp / "install"
    driver = install / "build/c100"
    driver.parent.mkdir(parents=True)
    tools = install / "tools"
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    maker = (ROOT / "tools/derive.c100").read_text()
    unsafe = maker.replace("packed = packed+place*code;", "packed = 0;")
    assert unsafe != maker
    for text in (BASE, TAG):
        src.write_text(text)
        report(*issue)
        saved = cert.read_bytes()
        assert report(*replay, driver=driver)["certificate"] == "checked"
        (tools / "derive.c100").write_text(unsafe)
        assert report(*issue, driver=driver, status=1)["certificate"] == "rejected"
        assert cert.read_bytes() == saved
        (tools / "derive.c100").unlink()


with tempfile.TemporaryDirectory(prefix="byte conversion ") as directory:
    tmp = Path(directory)
    src = tmp / "app.c100"
    cert = tmp / "proof"
    issue = ["prove", src, "--certify", "test", "-o", cert]
    replay = ["replay-proof", src, "test", cert]
    libraries()
    errors = tmp / "errors.c100"
    errors.write_text(ENUM)
    generated()
    adversarial()
    policies()
    independent()
    print("Byte maps verified all outputs of seven library functions, error tags, forgeries and rollback")
