"""Exercise the installed single-module compiler without a C runtime."""
import json
from pathlib import Path
import subprocess
import tempfile
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env


def command(args, data=b"", status=0):
    p = subprocess.run(args, input=data, capture_output=True, timeout=180,
                       env={"PATH": "", "LC_ALL": "C"})
    assert p.returncode == status, (args, p.returncode, p.stderr[:500])
    if status:
        assert not p.stdout, (args, "published a partial module")
        return p.stderr
    assert not p.stderr, (args, p.stderr[:500])
    return p.stdout


def compile_module(folder, name, module, level, tools):
    obj, exe = folder / (name + ".o"), folder / name
    command([tools["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, "-"], module)
    command([tools["C100_LD"], "-static", "-e", "_start", "--build-id=none",
             "--fatal-warnings", "-o", exe, obj])
    return obj, exe


def check(folder, first, source, level, tools):
    module = first
    initial = None
    for generation in range(1, 4):
        obj, exe = compile_module(folder, f"s{generation}", module, level, tools)
        result = (obj.read_bytes(), exe.read_bytes())
        if initial is None:
            initial = result
        assert result == initial, (generation, "object or executable mismatch")
        module = command([exe, "--compiler"], source)
        assert module == first, (generation, "compiler changed its own translation")

    services(folder, exe)
    acceptance(folder, exe, level, tools)

    # The last executable has no host driver. Require the same result
    # on an ordinary input and the exact diagnostic on rejection.
    midpoint = ROOT / "examples/midpoint.c100"
    ir = command([exe, "--print-result"], midpoint.read_bytes())
    assert ir == command([SEEDS[-1], "emit-llvm", midpoint, "--print-result"])
    _, mid = compile_module(folder, "midpoint", ir, level, tools)
    assert command([mid]) == b"0\n"
    assert command([exe], b"module bad; i32 main(){return true;}", 1) == b"E0400 at [30,34)\n"
    assert command([exe], b"module bad; i32 main(){return 2147483648;}", 1) == b"E0401 at [30,40)\n"
    # Diagnosis after an entire function was emitted must discard it too.
    late = b"module bad; i32 one(){return 1;} i32 main(){return true;}"
    pos = late.index(b"true")
    assert command([exe], late, 1) == f"E0400 at [{pos},{pos+4})\n".encode()
    command([exe, "--unknown"], source, 2)
    command([exe, "--print-result", "--compiler"], source, 2)
    command([exe], bytes(2 * 1024 * 1024 + 1), 2)
    print(f"Direct compiler -O{level} passed three generations, application and rejection checks")


def services(folder, compiler):
    # No entry point is needed to check a library, and checking must work
    # independently of whether LLVM lowering supports a given construct.
    standalone = [compiler, "--check"]
    tokens = [compiler, "--tokens"]
    assert command(standalone, b"module lib; f32 value(){return 1.0;}") == b""
    assert command(tokens) == b""
    assert command(tokens, b" // comment\n") == b""
    assert command(tokens, b"module ok; /*", 1) == b"E0001 at [11,13)\n"
    for name in ("compiler/seed", "examples/async", "examples/borrowed",
                 "examples/ownership", "examples/numerical/accuracy",
                 "examples/numerical/multiply_add", "examples/parallel/batch",
                 "examples/parallel/try_map"):
        path = ROOT / (name + ".c100")
        source = path.read_bytes()
        assert command(standalone, source) == b"", name
        assert command(tokens, source) == command([SEEDS[-1], "tokens", path]), name

    path = folder / "invalid.c100"
    for data, code in (
        (b"module bad; i32 main(){auto p=alloc(0);free(p);return *p;}", "E0500"),
        (b"module bad; #pure #terminates i32 f(i32 a){return f(a);}", "E0700"),
        (b"module bad; i32 f(){return true;}", "E0400"),
    ):
        path.write_bytes(data)
        raw, errors = run(SEEDS[-1], "check", path, "--json", status=1)
        assert not errors
        error, = json.loads(raw)["diagnostics"]
        assert error["code"] == code
        expected = f"{code} at [{error['start']},{error['end']})\n".encode()
        assert command(standalone, data, 1) == expected
    print("Standalone checking, token spans and rejection diagnostics passed")


def acceptance(folder, compiler, level, tools):
    cases = json.loads((ROOT / "tests/manifest.json").read_text())
    for case in cases:
        src = ROOT / "tests" / case["file"]
        expected, data = case["expect"], src.read_bytes()
        if str(expected).startswith("E"):
            raw, errors = run(ZERO, "check", src, "--json", status=1)
            assert not errors
            err, = json.loads(raw)["diagnostics"]
            assert err["code"] == expected
            actual = command([compiler, "--print-result"], data, 1)
            assert actual == f"{expected} at [{err['start']},{err['end']})\n".encode(), (case, actual)
            assert command([compiler, "--check"], data, 1) == actual, case
            continue
        assert command([compiler, "--check"], data) == b"", case
        ir = command([compiler, "--print-result"], data)
        _, exe = compile_module(folder, "case", ir, level, tools)
        if isinstance(expected, int):
            assert command([exe]) == f"{expected}\n".encode(), case
        else:
            trap = command([ZERO, "run", src, "--print-result"], status=101)
            assert trap.startswith(expected.encode() + b" at ["), (case, trap)
            assert command([exe], status=101) == trap, case
    print(f"Direct compiler -O{level} passed all {len(cases)} manifest cases including spans")


def main():
    tools = tool_env()
    path = ROOT / "compiler/seed.c100"
    source = path.read_bytes()
    modules = {command([cc, "emit-llvm", path, "--compiler"]) for cc in SEEDS}
    assert len(modules) == 1
    first = modules.pop()
    assert b"@io_read(" in first and b"@io_write(" in first
    with tempfile.TemporaryDirectory(prefix="self-host ", dir=BUILD) as tmp:
        for level in (0, 2):
            check(Path(tmp), first, source, level, tools)


if __name__ == "__main__":
    main()
