"""Check positional arithmetic, independently replayed maps, exact pins and cache reuse."""
import itertools
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile

from test_live_certificate import CC, REJECTED, start

ROOT = Path(__file__).resolve().parents[1]
FOLD = "byte-fold-v1"
WINDOW = "mapped-byte-fold-v1"
CLAIMS = {
    FOLD: ["widening-safe", "multiply-safe", "add-safe", "argument-permutation",
           "positional-value", "tight-bounds", "termination"],
    WINDOW: ["map-replayed", "fold-replayed", "entry-witness", "offset-safe",
             "index-safe", "mapped-positional-value", "tight-bounds", "termination"],
}
LIBS = {"compress": ("little", 256, "3210"),
        "utf8": ("assemble", 64, "0123"), "json": ("combine_hex", 16, "0123")}
NIBBLE = [x-87 if x >= 97 else x-55 if x >= 65 else x-48 if x >= 48 else 0 for x in range(256)]
MODULE = "module app;\n"
MAP = "pub u8 decode(u8 x){if(x<128){return 2;}return 255;}\n"
VALUES = [2]*128+[255]*128
PROBE = """i32 probe(){
    u8[4] a=[5,5,5,5];
    return cast<i32>(test(view(a,0,4),0));
}
i32 main(){#check(probe()>0);return 0;}
"""


def invoke(*args, status=0, driver=CC, native=False):
    p = subprocess.run([driver, *args], cwd=tmp, capture_output=True, timeout=40,
                       env=None if native else dict(os.environ, PATH=""))
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:400])
    return p.stdout


def report(*args, **kw):
    d = json.loads(invoke(*args, "--json", **kw))
    assert d["ok"] == (kw.get("status", 0) == 0), d
    if not d["ok"] and "rule" in d:
        assert not d["checked"] and not {"parameterOrder", "weights", "radix", "minimumValue",
                                         "maximumValue", "windowLength", "byteMap"} & d.keys()
    return d


def encode(values):
    return "".join(f"{n:02x}" for n in values)


def exact(row, radix, order, values=None):
    rule = WINDOW if values is not None else FOLD
    assert row["ok"] and row["rule"] == rule and row["checked"] == CLAIMS[rule]
    assert row["scope"] == "typed-ast" and not row["whole_program"] and not row["native_code"]
    assert row["radix"] == radix and row["parameterOrder"] == list(map(int, order))
    assert row["width"] == 32 and not row["signed"]
    weights = [radix**j for j in reversed(range(len(order)))]
    assert row["weights"] == weights
    assert "radix-expansion-v1" in row["trusted"]
    bound = f'{row["function"]}@{rule}={radix}:{order}'
    if rule == WINDOW:
        assert row["profile"] == "checked-slice-v1" and row["windowLength"] == len(order)
        assert [r["rule"] for r in row["dependencies"]] == ["byte-map-v1", FOLD]
        assert row["byteMap"] == encode(values)
        bound += ":"+encode(values)
    else:
        assert row["profile"] == "checked-byte-v1" and "dependencies" not in row
        values = range(256)
    assert row["minimumValue"] == min(values)*sum(weights)
    assert row["maximumValue"] == max(values)*sum(weights)
    return bound


def value(data, radix, order):
    return sum(data[int(pos)]*radix**i for i, pos in enumerate(reversed(order)))


def run_all(flags):
    invoke("run", src, *flags)
    exe = tmp / "program"
    for level in ("0", "2"):
        invoke("build", src, *flags, "--opt", level, "-o", exe, native=True)
        invoke(driver=exe)


def library():
    rng = random.Random(421)
    samples = [[0]*4, [255]*4, [0, 1, 2, 3], [0, 127, 128, 255], list(b"AbC0"),
               list(b"/:Gg"), *[[rng.randrange(256) for _ in range(4)] for _ in range(15)]]
    for module, (name, radix, order) in LIBS.items():
        path = ROOT / f"std/{module}.c100"
        rows = report("prove", path, "--certificate-coverage")["functions"]
        source = path.read_bytes()
        names = [name] if module != "json" else ["nibble", name, "unit_value"]
        parts, flags = [], []
        for item in names:
            row, = [r for r in rows if r["function"] == item]
            parts.append(source[row["start"]:row["end"]].decode())
            if item == "nibble":
                continue
            data = report("prove", path, "--certify", item, "-o", cert)
            assert data == report("replay-proof", path, item, cert) == row
            pin = exact(data, radix, order, NIBBLE if item == "unit_value" else None)
            invoke("check", path, "--require-cert", pin, cert)
            flags.extend(["--require-cert", pin, tmp / item])
        checks = []
        for i, sample in enumerate(samples):
            text = ",".join(map(str, sample))
            checks.append(f"#check({name}({text})=={value(sample, radix, order)});")
            if module == "json":
                answer = value([NIBBLE[x] for x in sample], radix, order)
                checks.append(f"u8[6] a{i}=[0,{text},0];")
                checks.append(f"#check(unit_value(view(a{i},0,5),1)=={answer});")
                checks.append(f"#check(unit_value(view(a{i},1,6),0)=={answer});")
        src.write_text("\n".join([MODULE, *parts, "i32 main(){", *checks, "return 0;}"]))
        for i in range(0, len(flags), 3):
            report("prove", src, "--certify", flags[i+1].split("@")[0], "-o", flags[i+2])
        run_all(flags)


def fold(radix, order, split=0, name="test"):
    params = ",".join(f"u8 x{i}" for i in range(len(order)))
    ret = f"u32 {name}({params}){{"
    acc = f"cast<u32>(x{order[0]})"
    for i, digit in enumerate(order[1:], 1):
        if i == split:
            ret += f"u32 top={acc};"
            acc = "top"
        acc = f"({acc}*{radix}+cast<u32>(x{digit}))"
    return ret+f"return {acc};}}\n"


def window(count, local=False):
    args = ["helper.decode(a[i])"] + [f"helper.decode(a[i+{j}])" for j in range(1, count)]
    part = ""
    if local:
        part = "u8 first="+args[0]+";"
        args[0] = "first"
    return MODULE+"import helper;\nu32 test(slice<u8> a,usize i)"+(
        f"#requires(i<=a.len && a.len-i>={count}){{{part}return helper.fold({','.join(args)});}}\n")


def helper(radix=16, order="0123", mapping=MAP, split=2):
    return "module helper;\n"+mapping+"pub "+fold(radix, order, split, "fold")


def permutations():
    count = 0
    for n in (2, 3, 4):
        for positions in itertools.permutations("0123"[:n]):
            order = "".join(positions)
            radix = (256, 2, 3, 255, 16, 64)[count % 6]
            src.write_text(MODULE+fold(radix, order, count % n))
            row = report(*issue)
            assert row == report(*replay)
            pin = exact(row, radix, order)
            invoke("check", src, "--require-cert", pin, cert)
            count += 1
    assert count == 32
    for order, radix in (("10", 2), ("201", 3), ("3210", 256)):
        for local in (True, False):
            leaf.write_text(helper(radix, order, split=1))
            src.write_text(window(len(order), local))
            row = report(*issue)
            assert row == report(*replay)
            pin = exact(row, radix, order, VALUES)
            invoke("check", src, "--require-cert", pin, cert)
    # Even with a valid artifact the caller still checks the full
    # precondition, including at the largest possible offset.
    for offset in ("1", "18446744073709551615"):
        src.write_text(window(4)+PROBE.replace("0,4),0", "0,4),"+offset))
        report(*issue)
        p = subprocess.run([CC, "run", src, "--require-cert", pin, cert],
                           capture_output=True, timeout=30)
        assert p.returncode == 101 and b"T0004" in p.stderr, p


def rejection():
    base = fold(16, "0123", 2)
    src.write_text(MODULE+base)
    report(*issue)
    good = cert.read_bytes()
    for invalid in (fold(16, "0122"), fold(1, "0123"), fold(0, "0123"), fold(257, "0123"),
                    fold(2147483647, "01"), base.replace("*16", "*15", 1)):
        src.write_text(MODULE+invalid)
        assert report(*issue, status=1)["certificate"] == "rejected"
        assert cert.read_bytes() == good
    for invalid in (fold(16, "01234"), base.replace("u8 x0", "u16 x0"),
                    base.replace("u8 ", "i8 "), base.replace("u32", "u64"),
                    base.replace("x3))", "x3+0))"), base.replace("x3))", "0))"),
                    base.replace("x2))", "x0+1))"), base.replace("return", "top=0;return"),
                    base.replace("return", "#check(true);return"), base.replace("*16", "/16"),
                    base.replace("{", "#requires(x0<255){"), fold(4294967295, "01"),
                    fold(16, "0123").replace("return", "u32 spare=1/0;return")):
        src.write_text(MODULE+invalid)
        result = report(*issue, status=1)
        assert result.get("certificate") == "unsupported", (invalid, result)
    leaf.write_text(helper())
    app = window(4, True)
    src.write_text(app)
    report(*issue)
    good = cert.read_bytes()
    for old, new in ((">=4", ">=3"), (">=4", ">=5"), ("i+1", "i+0"),
                     ("i+2", "i+1"), ("i+3", "i+4")):
        src.write_text(app.replace(old, new))
        assert report(*issue, status=1)["certificate"] == "rejected"
        assert cert.read_bytes() == good
    for old, new in (("a[i]", "a[i+0]"), ("i+1", "1+i"), ("i+2", "i-2"),
                     ("i+3", "3"), ("first,helper", "0,helper"),
                     ("a.len-i>=4", "a.len-i>3"), ("return", "first=0;return"),
                     ("i<=a.len && a.len-i>=4", "a.len-i>=4 && i<=a.len")):
        src.write_text(app.replace(old, new))
        assert report(*issue, status=1).get("certificate") == "unsupported", (old, new)
    src.write_text(app)
    for mapping in ("pub u8 decode(u8 x){return x;}\n", MAP.replace("return 2;", "return x+255;")):
        leaf.write_text(helper(mapping=mapping))
        assert report(*issue, status=1)["certificate"] in ("unsupported", "rejected")
    leaf.write_text(helper(mapping=MAP+MAP.replace("decode", "other")))
    src.write_text(app.replace("helper.decode(a[i+3])", "helper.other(a[i+3])"))
    assert report(*issue, status=1)["certificate"] == "unsupported"


def adversarial():
    for composed in (False, True):
        leaf.write_text(helper())
        text = window(4, True) if composed else MODULE+fold(16, "0123", 2)
        src.write_text(text)
        report(*issue)
        good = cert.read_text()
        lines = good.splitlines(keepends=True)
        tags = [i for i, line in enumerate(lines) if line[:4] in ("map ", "fld ", "win ")]
        assert len(tags) == (52 if composed else 8)

        def deny(altered):
            assert altered != good
            cert.write_text(altered)
            assert report(*replay, status=1)["certificate"] == "rejected"

        # Alter every row in turn, including both child proofs.
        for number, i in enumerate(tags):
            changed = lines.copy()
            parts = lines[i].split()
            j = 1+number%4
            parts[j] = str(int(parts[j])+1)
            changed[i] = " ".join(parts)+"\n"
            deny("".join(changed))
        deny("".join(lines[:-1]))
        deny(good+lines[-1])
        deny(good.replace("tight-bounds", "coarse-bounds"))
        deny(good.replace("radix-expansion-v1", "radix-expansion-v2"))
        deny(good.replace("fld 0 0 0 4096", "fld 0 0 0 2147483647"))
        deny(good.replace("fld 0 0 255 0", "fld 0 0 255 65536"))
        deny(good.replace("fld 0 0 255 0", "fld 0 0 0255 0"))
        if not composed:
            # Bind an altered body and change the order row to agree.
            # The weight equations still hold but the inputs repeat.
            src.write_text(text.replace("x3))", "x2))"))
            deny(good.replace("arg3", "arg2").replace("fld 3 3 16", "fld 3 2 16"))
            src.write_text(text.replace("*16", "*17", 1))
            deny(good.replace("acc*16", "acc*17", 1).replace("fld 1 1 16", "fld 1 1 17"))
        else:
            # The map is constant within every block. Replacing a
            # witness with a later tie violates canonical framing.
            deny(good.replace("win 0 2 0 2", "win 1 2 0 2"))
            deny(good.replace("win 1 1 2 256", "win 1 1 2 16"))
            deny(good.replace("win 4 0 4 0", "win 4 1 4 0"))
            # Rebind the exact changed goal and offer true local slack,
            # but skip a byte by reading displacement 2 twice.
            src.write_text(text.replace("i+1", "i+2"))
            deny(good.replace("i+1", "i+2").replace("win 1 1 2 256", "win 1 2 1 256"))
            src.write_text(text)
            leaf.write_text(helper(order="1023"))
            assert report(*replay, status=1)["certificate"] == "rejected"
            # Splice a valid new map and its checked header under old
            # parent rows. Even unchanged extrema do not justify a false
            # per-block witness.
            leaf.write_text(helper(mapping=MAP.replace("x<128", "x<112")))
            report(*issue)
            new = cert.read_text()
            old_parent = good[good.index("\nwin "):]
            deny(new[:new.index("\nwin ")]+old_parent)


def policies():
    src.write_text(MODULE+fold(16, "0123", 1))
    pin = exact(report(*issue), 16, "0123")
    for value in ("", "16:", "2:0", "0:0123", "1:0123", "257:0123", "016:0123",
                  "16:0012", "16:02", "16:01234", "16:0123:", '16:012"', "16:0123b"):
        invoke("check", src, "--require-cert", f"test@{FOLD}={value}", cert, status=2)
    for text in (fold(64, "0123"), fold(16, "1023"), fold(16, "012")):
        src.write_text(MODULE+text)
        assert report(*replay, status=1)["certificate"] == "rejected"
        report(*issue)
        invoke("check", src, "--require-cert", f"test@{FOLD}", cert)
        assert report("check", src, "--require-cert", pin, cert, status=1)["certificate"] == "rejected"
    src.write_text(window(4, True)+PROBE)
    leaf.write_text(helper())
    bound = exact(report(*issue), 16, "0123", VALUES)
    for invalid in (bound[:-1], bound+"0", bound[:-1]+"F", bound[:-1]+'"',
                    bound.replace("0123:", "0123"), bound.replace("0123:", "0122:"),
                    bound.rsplit(":", 1)[0]):
        invoke("check", src, "--require-cert", invalid, cert, status=2)
    for bad in (pin, bound.replace("0123:", "0132:"), bound.replace("=16:", "=64:"),
                bound[:-1]+"0", "test@byte-map-v1="+encode(VALUES)):
        assert report("check", src, "--require-cert", bad, cert, status=1)["certificate"] == "rejected"
    flags = ["--require-cert", bound, cert]
    exe = tmp / "protected"
    build = ["build", src, "--cache", tmp / "native", "-o", exe, *flags]
    invoke(*build, native=True)
    before = exe.read_bytes()
    for derived in (False, True):
        leaf.write_text(helper())
        src.write_text(window(4, True)+PROBE)
        report(*issue)
        args = ["--derive-cert", bound] if derived else flags
        with start("live", src, *args) as (proc, read):
            assert read()["activeCertificate"]["requiredRule"] == bound.split("@")[1]
            for change in (helper(radix=64), helper(order="0132"),
                           helper(mapping=MAP.replace("x<128", "x<127"))):
                leaf.write_text(change)
                assert report(*replay, status=1)["certificate"] == "rejected"
                report(*issue)
                invoke("check", src, "--require-cert", f"test@{WINDOW}", cert)
                invoke(*build, status=1)
                assert exe.read_bytes() == before
                assert read("reload 1")["error"] == REJECTED
                assert read("call probe")["value"] == 8738
            # Both helper bodies change without changing a single
            # output or the mathematical order. Fresh proofs can pass.
            leaf.write_text(helper(mapping=MAP.replace("x<128", "x<=127"), split=0))
            src.write_text(window(4)+PROBE.replace("return cast", "return 1+cast"))
            report(*issue)
            assert read("reload 1")["revision"] == 2
            assert read("call probe")["value"] == 8739
            proc.stdin.write(b"quit\n")
            assert proc.wait(timeout=10) == 0


def reuse():
    cache = tmp / "cache"
    leaf.write_text(helper())
    src.write_text(window(4))
    cached = [*issue, "--proof-cache", cache]
    cold = report(*cached)
    assert cold["lemmas"] == 3 and cold["lemmaHits"] == 0
    assert cold["derive_ns"] > 0 and cold["replay_ns"] > 0
    good = cert.read_bytes()
    src.write_text("// shifted\n"+window(4))
    warm = report(*cached)
    assert warm["cacheHit"] and warm["derive_ns"] == 0 and warm["replay_ns"] > 0
    assert cert.read_bytes() == good
    entry, = [p for p in cache.iterdir() if "\nrule byte-fold-v1\nmodule *" in p.read_text()]
    original = entry.read_text()
    entry.write_text(original.replace("fld 0 0 0 4096", "fld 0 0 0 4095"))
    assert entry.read_text() != original
    repaired = report(*cached)
    assert repaired["lemmaHits"] == 2 and not repaired["dependencies"][1]["cacheHit"]
    assert entry.read_text() == original and cert.read_bytes() == good
    src.write_text(window(4, True))
    assert report(*cached)["lemmaHits"] == 2
    leaf.write_text(helper(mapping=MAP.replace("x<128", "x<118")))
    assert report(*replay, status=1)["certificate"] == "rejected"
    edited = report(*cached)
    assert [d["cacheHit"] for d in edited["dependencies"]] == [False, True]
    assert edited["lemmaHits"] == 1
    leaf.write_text(helper(64, mapping=MAP.replace("x<128", "x<118")))
    assert report(*replay, status=1)["certificate"] == "rejected"
    edited = report(*cached)
    assert [d["cacheHit"] for d in edited["dependencies"]] == [True, False]
    assert edited["lemmaHits"] == 1
    # Both helper declarations fit individually. Repeated references to
    # one long name push only the composite over the artifact limit.
    full = cert.read_bytes()
    long_name = "mapper"+"x"*4400
    leaf.write_text(helper().replace("decode", long_name))
    src.write_text(window(4).replace("decode", long_name))
    report("prove", leaf, "--certify", long_name, "-o", tmp / "long")
    assert report(*cached, status=2)["failure"] == "artifact-size-limit"
    assert cert.read_bytes() == full
    leaf.write_text(helper())
    # Independently verify supplied artifacts with no constructor.
    tools = tmp / "install/tools"
    driver = tmp / "install/build/c100"
    driver.parent.mkdir(parents=True)
    tools.mkdir()
    shutil.copy2(CC, driver)
    shutil.copy2(ROOT / "tools/cert.c100", tools)
    maker = (ROOT / "tools/derive.c100").read_text()
    for text, line in ((window(4), "cast<i64>(low)*scale"),
                       (MODULE+fold(16, "0123"), "sum-255,sum")):
        src.write_text(text)
        report(*issue)
        before = cert.read_bytes()
        assert report(*replay, driver=driver)["certificate"] == "checked"
        forged = maker.replace(line, "0" if text == window(4) else "0,sum")
        assert forged != maker
        (tools / "derive.c100").write_text(forged)
        assert report(*issue, status=1, driver=driver)["certificate"] == "rejected"
        assert cert.read_bytes() == before
        (tools / "derive.c100").unlink()


with tempfile.TemporaryDirectory(prefix="fold certificates ") as folder:
    tmp = Path(folder)
    src = tmp / "app.c100"
    cert = tmp / "proof"
    leaf = tmp / "helper.c100"
    issue = ["prove", src, "--certify", "test", "-o", cert]
    replay = ["replay-proof", src, "test", cert]
    library()
    permutations()
    rejection()
    adversarial()
    policies()
    reuse()
    print("Byte folds checked four standard helpers, 32 argument orders, mapped bounds and replay gates")
