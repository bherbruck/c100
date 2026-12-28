"""Compare explicit effects, alias conversions and call graph inference at all stages."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]
EFFECTS = "alloc external block suspend spawn io clock random foreign".split()
ALL = ",".join(EFFECTS)


def check(body, expected=None):
    path.write_text("module effects;\n" + body)
    results = []
    for cc in STAGES:
        p = subprocess.run([cc, "check", path, "--json"], cwd=ROOT, text=True,
                           capture_output=True, timeout=20)
        assert p.returncode == int(expected is not None), (cc, body, p.stdout, p.stderr)
        data = json.loads(p.stdout)
        assert data["ok"] == (expected is None)
        if expected:
            d = data["diagnostics"][0]
            assert d["code"] == expected, (cc, body, d)
            results.append((d["start"], d["end"]))
    assert len(set(results)) <= 1, (body, results)


def caller(source, dest):
    return (f"type F=fn()->i32 {source}; {dest} i32 call(F f){{return f();}}"
            "i32 main(){return 0;}")


CYCLE = """
type Timer=fn()->i32 #effects(clock);
type Input=fn()->i32 #effects(io);
i32 next(Timer t, Input f, i32 n){
    if(n==0){return t();}
    return step(t,f,n-1);
}
i32 step(Timer t, Input f, i32 n){
    if(n==0){return f();}
    return next(t,f,n-1);
}
i32 read(){return 42;}
#effects(clock,io) i32 invoke(){return next(read,read,3);}
i32 main(){return invoke();}
"""

with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
    path = Path(tmp) / "effects.c100"
    for src in ["", *EFFECTS, "external_write", ALL]:
        for dst in ["", *EFFECTS, ALL]:
            fits = set(src.replace("external_write", "external").split(",")) <= set(dst.split(","))
            check(caller(f"#effects({src})", f"#effects({dst})"), None if not src or fits else "E0600")
    check(caller("", f"#effects({ALL})"), "E0600")
    check(caller(f"#effects({ALL})", "#noalloc"), "E0600")
    check(caller("#effects(io,block) #noblock", "#effects(io)"))
    check(caller("#noalloc #effects(alloc,clock)", "#effects(clock)"))
    check(caller("#pure #effects(random)", "#effects()"))
    check(caller("#effects(io)", "#pure #effects(io)"), "E0600")
    check(caller("#effects(alloc)", "#effects(alloc) #noalloc"), "E0600")
    check(CYCLE)
    for name in ("io", "clock"):
        check(CYCLE.replace("clock,io", name), "E0600")
    check("type F=fn()->i32 #effects(); #effects(io) i32 read(){return 42;}"
          "#pure i32 main(){F f=read;return f();}")
    check("type F=fn()->i32 #effects(io); type G=fn()->i32 #effects(clock);"
          "G change(F f){return f;} i32 main(){return 0;}", "E0400")
    write = "void fill(slice_mut<i32> s){s[0]=42;} i32 main(){return 0;}"
    check("#effects(external_write) " + write)
    check("#effects(io) " + write, "E0600")
    for names in ("external,external_write", "clock,clock", "unknown", "free", "view", "external_writes"):
        check(f"#effects({names}) i32 main(){{return 0;}}", "E0600")
    for flag in ("#effects(io,)", "#effects(own)", "#effects() #effects(io)", "#effects(,io)"):
        check(flag + " i32 main(){return 0;}", "E0100")
    path.write_text("module effects;\n" + CYCLE)
    for cc in STAGES:
        out = path.with_suffix(".out")
        subprocess.run([cc, "build", path, "--opt", "2", "-o", out], check=True, timeout=20)
        assert subprocess.run([out], timeout=20).returncode == 42
print("Seed named effect sets, narrowing, cycles and callback inference passed")
