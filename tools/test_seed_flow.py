"""Check seed loop control, lexical scope, inferred locals and checked casts."""
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGES = [BUILD / name for name in ("c100", "stage1", "stage2", "stage3")]


def run(*cmd, status=0):
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=20)
    assert p.returncode == status, (cmd, p.returncode, p.stdout[:400], p.stderr[:400])
    return p


LOOPS = """
const u32 LIMIT=5;
u32 step(u32 x){return x+1;}
bool active(u32 x){return x<LIMIT;}
i32 main(){
    auto i=cast<u32>(0);
    auto count=0;
    while(active(i)){
        i=step(i);
        if(i==2){continue;}
        auto j=cast<u32>(0);
        while(true){
            j=step(j);
            if(j==2){{continue;}}
            if(j>3){{break;}}
            count=count+cast<i32>(i);
        }
        if(i==4){break;}
    }
    #check(i==4 && count==16);
    {auto reused=true; reused=!reused; #check(!reused);}
    {const auto reused=cast<u32>(26); return count+cast<i32>(reused);}
}"""

BRANCHES = """
i32 scan(bool enabled) {
    auto i=0;
    while(i<10){
        i=i+1;
        if(enabled){
            if(i<3){continue;}else{break;}
        }else{return 39;}
    }
    return i;
}
i32 main(){return scan(true)+scan(false);}
"""

CASTS = """
const u32 MAX=4294967295;
i32 main(){
    auto x=1+(MAX-4294967295);
    x=x+41;
    const i32 n=cast<i32>(cast<u32>(cast<i32>(x)));
    #check(cast<u32>(MAX)==MAX);
    #check(cast<i32>(-2147483648)==-2147483648);
    #check(cast<i32>(2147483647)==2147483647);
    #check(true || cast<u32>(-1)==0);
    #check(!(false && cast<i32>(MAX)==0));
    return n;
}"""

ERRORS = [
    "i32 continue=0;", "i32 break=0;", "auto cast=0;", "auto auto=0;",
    "break;", "if(true){continue;}", "while(false){break;} continue;",
    "while(false){continue;} break;",
    "while(true){continue;return 1;}",
    "while(true){{break;} return 1;}",
    "while(true){if(false){break;}else{continue;} return 1;}",
    "while(true){break}", "while(true){continue}",
    "auto x;", "auto x=x;", "auto x=1;{auto x=2;}", "{auto y=1;} auto x=y;",
    "while(false){auto x=1;} x=1;", "auto x=1;x=true;", "auto x=true;x=1;",
    "auto x=4294967295;", "auto x=cast<u32>(1);i32 y=x;",
    "auto x=cast<u32>(1);x=-1;", "auto x=cast<u32>(4294967295);",
    "auto x=cast<bool>(1);", "auto x=cast<i32>(false);",
    "auto x=cast<u32>(true);", "auto x=cast<i32>();", "auto x=cast<i32>(1,2);",
    "const auto x=1;x=2;", "const bool x=true;x=false;",
]


def differential(path, out, source, status, trap=None):
    path.write_text("module flow;\n" + source)
    vm = run(STAGES[0], "run", path, status=status)
    if trap is not None:
        assert vm.stderr.startswith(trap), (source, vm.stderr)
    translations = {run(cc, "emit-c", path).stdout for cc in STAGES[1:]}
    assert len(translations) == 1, source
    for opt in ("0", "2"):
        run(STAGES[2], "build", path, "--opt", opt, "-o", out)
        native = run(out, status=status)
        assert (native.stdout, native.stderr) == (vm.stdout, vm.stderr), (source, native, vm)


with tempfile.TemporaryDirectory(dir=BUILD) as directory:
    path = Path(directory) / "seed flow.c100"
    out = path.with_suffix(".out")
    for program in (LOOPS, BRANCHES, CASTS):
        differential(path, out, program, 42)
    for expr, trap in [
        ("cast<i32>(x)", "T0009"), ("cast<u32>(-1)", "T0009"),
        ("cast<u32>(-2147483648)", "T0009"), ("cast<i32>(x+1)", "T0001"),
        ("cast<u32>(2147483647+1)", "T0001"), ("cast<u32>(1/0)", "T0002"),
    ]:
        differential(path, out, "i32 main(){u32 x=4294967295;auto n=" + expr + ";return 0;}", 101, trap)
    invalid = ["i32 main(){" + statement + "return 0;}" for statement in ERRORS]
    invalid += ["i32 main(){while(true){return 1;}}",
                "void f(){} i32 main(){auto n=f();return 0;}",
                "void f(){} i32 main(){auto n=cast<u32>(f());return 0;}",
                "void f(){while(false){continue;}} i32 main(){break;return 0;}"]
    for source in invalid:
        path.write_text("module invalid; " + source)
        for cc in STAGES:
            p = run(cc, "check", path, "--json", status=1)
            data = json.loads(p.stdout)
            assert not data["ok"] and data["diagnostics"], (source, cc, data)
print("Seed auto locals, nested loop jumps, block fallthrough and cast checks passed")
