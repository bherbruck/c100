"""Compare the standalone C100 interpreter with the stage-zero oracle."""
import json
from pathlib import Path
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, ZERO, oracle, run, scalar_fixtures, tool_env
from test_seed_stream import command, compile_module


def cases():
    yield from scalar_fixtures()
    for name in ("count", "finite"):
        yield name, (ROOT / f"examples/{name}.c100").read_text(), 0
    yield "mutual", """module calls;
bool odd(u8 n){if(n==0){return false;}return even(n-1);}
bool even(u8 n){if(n==0){return true;}return odd(n-1);}
i32 sum(i32 x,i32 y){return x+y;}
i32 main(){
    #check(odd(21) && !even(21));
    return sum(sum(8,9), sum(12,13));
}
""", 42
    yield "short", """module short;
bool bad(){#check(false);return true;}
i32 main(){
    #check((true || bad()) && !(false && bad()));
    if(false){return 1/0;}else{if(true){return -42;}}
    return 0;
}
""", -42
    yield "void_post", """module void_post;
void update(i8 n) #ensures(n == 2) {n=n+1;}
i32 main(){update(1);return 0;}
""", ("T0005", "#ensures(n == 2)")
    yield "final_test", """module final_test;
i32 main(){i32 n=0;while(n<2) #invariant(n<2){n=n+1;}return 0;}
""", ("T0008", "#invariant(n<2)")
    for index, expr in enumerate(("cast<u8>(-1)", "cast<i8>(128)", "cast<i64>(top)")):
        yield f"cast{index}", f"module narrowing; const u64 top=18446744073709551615; i32 main(){{auto x={expr};return 0;}}", ("T0009", expr)


def manifest(exe):
    entries = json.loads((ROOT / "tests/manifest.json").read_bytes())
    for item in entries:
        path = ROOT / "tests" / item["file"]
        wanted = item["expect"]
        if isinstance(wanted, int):
            status = 0
            expected = f"{wanted}\n".encode()
        elif wanted.startswith("T"):
            status = 101
            expected = command([ZERO, "run", path, "--print-result"], status=status)
            assert expected.startswith(wanted.encode() + b" at [")
        else:
            status = 1
            raw, errors = run(ZERO, "check", path, "--json", status=1)
            error, = json.loads(raw)["diagnostics"]
            assert not errors and error["code"] == wanted
            expected = f"{wanted} at [{error['start']},{error['end']})\n".encode()
        assert command([exe, "--interpret"], path.read_bytes(), status) == expected, item
    return len(entries)


def rejection(exe):
    # The entry would trap. A later error must always prevent execution.
    prefix = b"module late; i32 main(){return 1/0;} "
    for suffix, code in [
        (b"i32 broken(){return false;}", b"E0400"),
        (b"const u8 x=255+1;", b"E0401"),
        (b"#terminates i32 spin(){return spin();}", b"E0700"),
        (b"i32 unknown(u32 n){#prove(n>0);return 0;}", b"E0700"),
        (b"\x00", b"E0001"),
    ]:
        expected = command([exe, "--check"], prefix + suffix, 1)
        assert expected.startswith(code + b" at [")
        assert command([exe, "--interpret"], prefix + suffix, 1) == expected
    for suffix in [
        b"void f(){auto a=[1,2];}",
        b"async i32 f(){return 0;}",
        b"i32 f(i32* p){return 0;}",
        b"i32 f(f32 n){return 0;}",
        b"const f32 x=1;",
        b"void f(){auto fnptr=main;}",
        b"i32 f<T>(T n){return 1;}",
    ]:
        error = command([exe, "--interpret"], prefix + suffix, 1)
        assert error.startswith(b"E0700 at ["), (suffix, error)
    assert command([exe, "--interpret"], b"module library; i32 f(){return 1;}", 1) == b"E0301 at [0,0)\n"
    loop = b"module busy; i32 main(){while(true){}return 1;}"
    start = loop.index(b"true")
    expected = f"T0010 at [{start},{start+4})\n".encode()
    assert command([exe, "--interpret"], loop, 101) == expected

    # Each recursive call reserves 513 slots. A full value stack must
    # trap before either the next store or the 513th active call.
    locals_ = "".join(f"i32 v{i}=0;" for i in range(512))
    stress = f"module stack; i32 f(){{{locals_}return f();}}i32 main(){{return f();}}".encode()
    start = stress.index(b"=0") + 1
    expected = f"T0010 at [{start},{start+1})\n".encode()
    assert command([exe, "--interpret"], stress, 101) == expected


def check(folder, exe):
    count = manifest(exe)
    for name, text, result in cases():
        path = folder / (name + ".c100")
        path.write_text(text)
        status, (out, err) = oracle(path, text, result)
        actual = command([exe, "--interpret"], text.encode(), status)
        assert actual == (err if status else out), (name, actual, out, err)
        count += 1
    rejection(exe)
    print(f"{exe.name} interpreted {count} scalar cases and passed rejection and fuel checks")


def main():
    # Only the compiler itself needs to be built. Every invocation of the
    # interpreter below gets an empty PATH and no compiler or linker hints.
    tools = tool_env()
    module = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
    with tempfile.TemporaryDirectory(prefix="interpret ", dir=BUILD) as tmp:
        folder = Path(tmp)
        for level in (0, 2):
            _, exe = compile_module(folder, f"interpreter-O{level}", module, level, tools)
            check(folder, exe)


if __name__ == "__main__":
    main()
