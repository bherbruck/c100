"""Specialization, bounds, concrete layouts and live publication."""
import argparse
import json
import os
import shutil
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("compiler", type=Path, nargs="?", default=ROOT / "build/c100")
parser.add_argument("--standalone", action="store_true")
options = parser.parse_args()
CC = options.compiler.resolve(strict=True)


def run(*args, status=0):
    p = subprocess.run(args, text=True, capture_output=True, timeout=25)
    assert p.returncode == status, (args, p.returncode, p.stdout[:500], p.stderr[:500])
    return p


def differential(path, tmp, status=0):
    # Standalone interpret reports an integer on stdout. Request the same
    # ABI from both optimized and unoptimized executables, including traps.
    code = status if not options.standalone or status == 101 else 0
    vm = run(CC, "interpret" if options.standalone else "run", path, status=code)
    if options.standalone:
        assert vm.stdout == ("" if code == 101 else f"{status}\n"), vm
    out = tmp / "test"
    for level in ("0", "2"):
        flags = ["--print-result"] if options.standalone else []
        run(CC, "build", path, "--opt", level, *flags, "-o", out)
        native = run(out, status=code)
        assert (vm.stdout, vm.stderr) == (native.stdout, native.stderr)
    return vm


def generics(tmp):
    example = ROOT / "examples/generics.c100"
    differential(example, tmp)
    ir = run(CC, "ir", example).stdout
    names = [line.split()[2] for line in ir.splitlines() if line.startswith("fn ")]
    if options.standalone:
        assert names.count("generics.identity") == 2 and names.count("generics.repeat") == 1, names
    else:
        assert sum(name.startswith("identity$") for name in names) == 2, names
        assert sum(name.startswith("repeat$") for name in names) == 1, names
    path = tmp / "main.c100"
    library = tmp / "library.c100"
    library.write_text("""module library;
pub T id<T>(T x) { return x; }
pub T first<T>(T x, T y) { return id::<T>(x); }
pub T increase<T>(T x) { return x+1; }
T private<T>(T x) { return x; }""")
    path.write_text("""module app; import library;
type Number = u16;
struct Pair {i32 a; i32 b;};
i32 main(){
    Pair x = Pair{a:40,b:2};
    auto y = library.first::<Pair>(x,x);
    #check(y.a+y.b==42);
    #check(library.id::<Number>(42)==library.id::<u16>(42));
    auto z = library.id::<Option<Pair>>(Some(y));
    match(z){None => {return 1;} Some(p) => {return p.a+p.b;}}
}""")
    differential(path, tmp, 42)
    # One record, one integer (two spellings), and one tagged instantiation.
    ir = run(CC, "ir", path).stdout
    if options.standalone:
        assert sum(line.split()[2] == "library.id" for line in ir.splitlines() if line.startswith("fn ")) == 3
    else:
        assert ir.count(" id$") == 3
    path.write_text("module test; T plus<T>(T x) #requires(x>0){return x+1;} "
                    "i32 main(){return plus::<i32>(0);}")
    assert differential(path, tmp, 101).stderr.startswith("T0004")
    path.write_text("module test; T plus<T>(T x){return x+1;} "
                    "i32 main(){return cast<i32>(plus::<u8>(255));}")
    assert differential(path, tmp, 101).stderr.startswith("T0001")
    rejects = [
        "T id<T>(T x){return x;} i32 main(){return id(42);}",
        "T id<T,T>(T x){return x;}",
        "T id<T>(T x){return x;} i32 main(){return id::<u8,u8>(1);}",
        "i32 id(i32 x){return x;} i32 main(){return id::<i32>(1);}",
        "void f<T>(){} i32 main(){f::<void>(); return 0;}",
        "void f<T>(){} i32 main(){f::<own i32*>(); return 0;}",
        "void f<T>(){} i32 main(){f::<slice<i32>>(); return 0;}",
        "T main<T>(){return 0;}",
        "import library; i32 main(){return library.private::<i32>(42);}",
        "import library; i32 main(){return library.id::<i32>(false);}",
        "T id<T>(T x){return x;} i32 main(){return id::<i32>(true);}",
    ]
    for body in rejects:
        path.write_text("module test; " + body)
        assert not json.loads(run(CC,"check",path,"--json",status=1).stdout)["ok"]
    path.write_text("module test; import library; bool f(){return library.increase::<bool>(true);}")
    data = json.loads(run(CC,"check",path,"--json",status=1).stdout)
    assert {d["file"] for d in data["diagnostics"]} == {str(path), str(library)}, data
    path.write_text("module test; void grow<T>(){grow::<Option<T>>();} "
                    "i32 main(){grow::<u8>();return 0;}")
    data = json.loads(run(CC,"check",path,"--json",status=1).stdout)
    assert len(data["diagnostics"]) <= 9 and "Expanding generic recursion" in str(data), data
    first = data["diagnostics"][0]
    assert first["code"] == "E0400" and path.read_text()[first["start"]:first["end"]] == "grow::<Option<T>>()"
    if options.standalone:
        assert first["message"] == "Expanding generic recursion at 'grow' exceeds depth 48", first
        # Two extra tag layers per use really do hit storage first.
        path.write_text(path.read_text().replace("Option<T>", "Option<Option<T>>"))
        report = json.loads(run(CC, "check", path, "--json", status=1).stdout)
        assert report["diagnostics"][0]["message"] == (
            "Expanding generic recursion at 'grow' exceeds tagged type depth 48"), report
        # A mutual expansion also repeats a template on the current path.
        path.write_text("module test; void a<T>(){b::<Option<T>>();} void b<T>(){a::<T>();} "
                        "i32 main(){a::<u8>();return 0;}")
        chain = json.loads(run(CC, "check", path, "--json", status=1).stdout)["diagnostics"]
        assert len(chain) == 9 and all(d["code"] == "E0400" for d in chain), chain
        assert [path.read_text()[d["start"]:d["end"]] for d in chain] == (
            ["b::<Option<T>>()"] * 4 + ["a::<T>()"] * 5), chain
        assert "Expanding generic recursion at 'a' exceeds depth 48" in chain[4]["message"], chain
        # A long acyclic chain reaches the same structural bound.
        chain = "".join(f"void f{i}<T>(){{f{i+1}::<T>();}}" for i in range(49))
        path.write_text("module test; " + chain + "void f49<T>(){} i32 main(){f0::<u8>();return 0;}")
        error = json.loads(run(CC, "check", path, "--json", status=1).stdout)["diagnostics"][0]
        assert error["code"] == "E0400" and "recursion" not in error["message"], error


def live(tmp, native):
    path = tmp / "live.c100"
    program = """module hot;
T add<T,U>(T x){return x+1;}
Result<u32,i32> get(){return Ok(cast<u32>(add::<u32,u64>(41)));}
i32 answer(){match(get()){Ok(x) => {return cast<i32>(x);} Err(e) => {return e;}}}
"""
    path.write_text(program)
    backend = ["--native"] if native else []
    if native and options.standalone:
        for tool in ("llc", "ld"):
            executable = shutil.which(os.environ.get("C100_" + tool.upper(), tool))
            assert executable, tool
            backend.append(str(Path(executable).absolute()))
    with subprocess.Popen([CC, "live", path, *backend],
                          stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as p:
        def req(line):
            print(line, file=p.stdin, flush=True)
            return json.loads(p.stdout.readline())
        try:
            assert json.loads(p.stdout.readline())["ok"]
            handle = req("handle answer")["handle"]
            assert req("call " + handle)["value"] == 42
            for rev in range(1, 5):
                path.write_text(program.replace("+1", f"+{rev+1}"))
                assert req(f"reload {rev}")["ok"]
                assert req("call " + handle)["value"] == 42 + rev
            for bad in (program.replace("T,U", "U,T"), program.replace("u32", "u64"), program.replace("x+1","x+true"),
                        program.replace(",i32>", ",i8>").replace("return e;", "return cast<i32>(e);")):
                path.write_text(bad)
                assert not req("reload 5")["ok"]
                assert req("call " + handle)["value"] == 46
        finally:
            if p.poll() is None:
                print("quit", file=p.stdin, flush=True)
            p.wait(timeout=10)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        generics(tmp)
        live(tmp, False)
        live(tmp, True)
    print("Generic instances, imports, recursion, contracts, live rollback and native parity passed")
