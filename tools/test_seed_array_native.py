"""Exercise fixed-array values, caller-owned copies and checked native indexing."""
import json
from pathlib import Path
import resource
import subprocess
import tempfile

from test_seed_native import BUILD, SEEDS, ZERO, oracle, run, tool_env


COPY = """module copy;
type Pair = i32[2];
type Count = i32;
type Flag = bool;
type Bits = bool[3];
type Word = u64;

Pair transform(Pair a, Pair b, Flag right)
    #requires(a.len == 2 && b.len == 2)
    #ensures(result.len == a.len) {
    a[1]=a[1]+1;
    #check(b[1]==41);
    if(right){b=a;b[0]=42;return b;}
    return a;
}
Pair identity(Pair a){return a;}
void forget(Pair a){a=[-1,-2];}
Bits negate(Bits bits){
    bits=[!bits[0],!bits[1],!bits[2]];
    return bits;
}
Count main(){
    Pair original=[40,41];
    Pair edited=transform(original,original,false);
    #check(edited[1]==42 && original[1]==41);
    edited[0]=39;
    #check(original[0]==40 && transform(original,original,true)[0]==42);
    Pair copy=original;
    original=[original[1],original[0]];
    #check(original[0]==41 && original[1]==40 && copy[1]==41);
    forget(copy);
    copy=copy;
    #check(identity([17,18])[1]==18 && copy[1]==41);
    #check([3,5,7][2]==7 && [3,4].len==2);
    const Bits bits=[false,true,false];
    auto flipped=negate(bits);
    flipped[1]=true;
    #check(!bits[0] && bits[1] && flipped[0] && flipped[1] && flipped[2]);
    Word hi=18446744073709551615;
    auto words=[hi,hi-1];
    #check(words[0]==hi && words[1]==hi-1);
    return edited[1];
}
"""

LOOPS = """module loops;
i32[3] step(i32[3] values){
    values[2]=values[2]+1;
    return values;
}
i32 main(){
    i32[3] state=[0,1,0];
    usize i=0;
    while(i<10000){
        auto current=step(state);
        i=i+1;
        usize j=0;
        while(j<current.len){
            auto scratch=[current[j],current[j]];
            j=j+1;
            if(j==1){continue;}
            if(j==3){break;}
            current[j-1]=scratch[0];
        }
        state=current;
        if(i%2==0){continue;}
    }
    return state[2];
}
"""

GUARDS = """module guards;
i32[2] pick(bool good) #requires(good){return [40,42];}
usize index(){return 2;}
usize trouble(){return 1/0;}
i32 main(){
    i32[2] cells=[40,42];
    // The trap position counts UTF-8 bytes, including λ.
    BODY
}
"""


def widths():
    checks = []
    for name in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize"):
        size = 64 if name.endswith("size") else int(name[1:])
        low = -(1 << (size-1)) if name[0] == "i" else 0
        high = low + (1 << size) - 1
        checks.append(f"""
    {name}[2] a{name}=[{low},{high}];
    auto b{name}=a{name};
    b{name}[0]=a{name}[1];
    #check(a{name}[0]=={low} && b{name}[0]=={high});
    #check(b{name}[0]==b{name}[1]);
""")
    return "module widths; i32 main(){" + "".join(checks) + "return 42;}"


def table(n):
    return "[" + ",".join(str(i) for i in range(n)) + "]"


def tables():
    # The compiler source itself uses 171-limb words and a three-entry
    # operation table. Also exercise the seed's maximum array length.
    return f"""module tables;
type Limbs = u64[171];
Limbs bump(Limbs x){{x[170]=x[170]+1;return x;}}
i32 main(){{
    const i32[3] ops = [43,45,42];
    const Limbs limbs = {table(171)};
    auto changed = bump(limbs);
    #check(changed[170]==171 && limbs[170]==170);
    u8[256] bytes = {table(256)};
    #check(bytes[bytes.len-1]==255 && bytes[0]==0);
    return ops[2];
}}
"""


def cases():
    yield "copy", COPY, 42
    yield "widths", widths(), 42
    yield "tables", tables(), 42
    yield "loops", LOOPS, 10000
    for i, (body, code, span) in enumerate((
        ("return cells[18446744073709551615];", "T0006", "cells[18446744073709551615]"),
        ("cells[index()]=1/0; return 0;", "T0006", "cells[index()]"),
        ("return pick(true)[2];", "T0006", "pick(true)[2]"),
        ("cells[trouble()]=cells[2]; return 0;", "T0002", "1/0"),
        ("return pick(false)[trouble()];", "T0004", "#requires(good)"),
        ("auto n=pick(false).len; return 0;", "T0004", "#requires(good)"),
        ("auto n=[2/0,cells[index()]].len; return 0;", "T0002", "2/0"),
        ("cells[0]=cells[cells.len]; return 0;", "T0006", "cells[cells.len]"),
    )):
        yield f"guard{i}", GUARDS.replace("BODY", body), (code, span)


def small_stack():
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (512 * 1024, hard))


def compare(folder, env):
    out = folder / "program"
    for i, (name, text, expected) in enumerate(cases()):
        src = folder / (name + ".c100")
        src.write_text(text)
        status, streams = oracle(src, text, expected)
        modules = {run(cc, "emit-llvm", src, "--print-result", env=env) for cc in SEEDS}
        assert len(modules) == 1, name
        module, errors = modules.pop()
        assert not errors and b"#include" not in module and b"_start" in module
        for level in ("0", "2"):
            cc = SEEDS[(i + int(level)) % len(SEEDS)]
            args = (cc, "build", src, "--opt", level, "--print-result", "-o", out)
            if name in ("copy", "widths", "tables", "loops"):
                run(*args)
                assert run(out, status=status) == streams, (cc, level, name, "legacy")
                out.unlink()
            run(*args, "--native", env=env)
            result = subprocess.run([out], capture_output=True, timeout=30, env=env,
                                    preexec_fn=small_stack if name == "loops" else None)
            assert (result.returncode, result.stdout, result.stderr) == (status, *streams), (
                cc, level, name, result, streams)
            out.unlink()


def rejection(folder, env):
    src, out = folder / "bad.c100", folder / "app"
    out.write_bytes(b"before")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for i, (code, decl) in enumerate((
        ("E0400", "i32 main(){i32[2] a=[1];return 0;}"),
        ("E0400", "i32 main(){const auto a=[1];a[0]=2;return 0;}"),
        ("E0400", "i32 main(){i32[1] a=[1];bool b=false;return a[b];}"),
        ("E0401", "i32 main(){u8[1] bytes=[256];return 0;}"),
        ("E0700", "i32 f(){return 0;} i32 main(){auto a=[f];return a[0]();}"),
        ("E0700", "i32 main(){f32[1] a=[1];return 0;}"),
        ("E0700", "i32 main(){auto a=[1];auto v=view(a,0,1);return v[0];}"),
        ("E0200", f"i32 main(){{u16[257] a={table(257)};return 42;}}"),
        ("E0200", f"i32 main(){{u8[256] a={table(256)};auto b=a;auto c=b;auto d=c;return 42;}}"),
    )):
        src.write_text("module unsupported; " + decl)
        run(ZERO, "check", src, status=int(code in ("E0400", "E0401")))
        for cc in SEEDS:
            for args in [("emit-llvm", src), ("build", src, "--native", "-o", out)]:
                text, errors = run(cc, *args, "--json", status=1, env=blocked)
                reply = json.loads(text)
                assert not errors and not reply["ok"] and reply["diagnostics"][0]["code"] == code, (
                    cc, i, reply, errors)
                assert out.read_bytes() == b"before"


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="array values ") as tmp:
        compare(Path(tmp), env)
        rejection(Path(tmp), env)
    print("Seed LLVM fixed-array values, calling convention, bounds, loop storage and refusals passed")


if __name__ == "__main__":
    main()
