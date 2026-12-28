"""Run the packaged standard library subset without a stage-zero fallback."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
STAGES = [ROOT / "build" / name for name in ("c100", "stage1", "stage2", "stage3")]
NO_TOOLS = dict(os.environ, PATH="", C100_CLANG="/nonexistent/clang")


def run(*cmd, status=0, env=None):
    p = subprocess.run(cmd, cwd=folder, env=env, capture_output=True, timeout=30)
    assert p.returncode == status, (cmd, p.returncode, p.stderr[:600], p.stdout[:500])
    return p.stdout, p.stderr


def compare(source, status):
    expected = run(STAGES[0], "run", source, status=status, env=NO_TOOLS)
    if status == 101:
        assert expected[1].startswith(b"T0004"), expected
    assert len({run(cc, "emit-c", source, env=NO_TOOLS) for cc in STAGES[1:]}) == 1
    for cc in STAGES[1:]:
        for opt in ("0", "2"):
            run(cc, "build", source, "--opt", opt, "-o", "app")
            assert run("./app", status=status, env=NO_TOOLS) == expected


with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
    folder = Path(tmp)
    for module in ("async", "base64", "channels", "compress", "core", "csv", "http", "io", "json", "math", "mem", "position",
                   "search", "slice", "stream", "text", "url", "utf8", "ws"):
        src = ROOT / "std" / (module + ".c100")
        for cc in STAGES:
            data, _ = run(cc, "check", src, "--json", env=NO_TOOLS)
            assert json.loads(data)["ok"]
    compare(ROOT / "examples/seed_library.c100", 0)
    src = folder / "interval.c100"
    src.write_text("""module interval;
import std.math;
import std.slice;
import std.core;
#effects() #terminates u32 half(u32 a, u32 b) #requires(a<=b) {
    return math.midpoint(a,b);
}
i32 main(){
    u8[1] data=[0];
    #check(slice.is_empty(view(data,1,1)));
    #check(math.clamp(-2147483648,-10,10)==-10);
    #check(half(4294967293,4294967295)==4294967294);
    #check(core.select_u32(false,0,42)==42);
    return 0;
}
""")
    compare(src, 0)
    src.write_text("module interval;import std.math;i32 main(){return math.clamp(0,1,0);}")
    compare(src, 101)
    # The proof cannot rely on the actual input supplied from main.
    src.write_text("module interval;import std.math;"
                   "#terminates u32 half(u32 a,u32 b){return math.midpoint(a,b);}"
                   "i32 main(){#check(half(1,3)==2);return 0;}")
    for cc in STAGES:
        data, _ = run(cc, "check", src, "--json", status=1, env=NO_TOOLS)
        assert json.loads(data)["diagnostics"][0]["code"] == "E0700", data
print("Seed standard library examples, checked calls and guard locations passed")
