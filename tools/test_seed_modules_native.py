"""The filesystem and stream loaders must compile the same checked graph."""
from pathlib import Path
import tempfile
from test_seed_native import BUILD, SEEDS, ZERO, run, tool_env
from test_seed_stream import command, compile_module

MAIN = b"module main; import left; import right; i32 main(){return left.a()+right.b();}"
LEFT = b"module left; import shared; pub i32 a(){return shared.plus(18);}"
RIGHT = b"module right; import shared; pub i32 b(){return shared.plus(22);}"
SHARED = b"module shared; pub i32 plus(i32 a) #requires(a < 100){ return a + 1; }"


def exercise(folder, seeds, stream, tools):
    root = folder / "main.c100"
    shared = folder / "shared.c100"
    out = folder / "app"
    pin = folder / "pin.lock"
    nodes = (MAIN, LEFT, SHARED, RIGHT)
    for name, data in zip(("main", "left", "shared", "right"), nodes):
        (folder / (name+".c100")).write_bytes(data)
    bundle = b"\0".join(nodes)
    assert command([stream, "--check-modules"], bundle) == b""
    invalid = bundle.replace(b"a + 1", b"true")
    pos = invalid.index(b"true")
    diagnostic = f"E0400 at [{pos},{pos+4})\n".encode()
    assert command([stream, "--check-modules"], invalid, 1) == diagnostic
    ir = command([stream, "--modules-print-result"], bundle)
    plain = command([stream, "--modules"], bundle)
    assert plain != ir
    assert command([ZERO, "run", root, "--print-result"]) == b"42\n"
    command([seeds[0], "lock", root, "-o", pin])
    expected = pin.read_bytes()
    assert command([stream, "--lock"], bundle) == expected
    pinned = bundle + b"\0\0" + expected
    assert command([stream, "--check-locked"], pinned) == b""
    assert command([stream, "--locked"], pinned) == plain
    assert command([stream, "--locked-print-result"], pinned) == ir
    # Only the dependencies and the root import list are pinned.
    edit = pinned.replace(b"a()+right.b()", b"a()+right.b()+1")
    assert command([stream, "--locked"], edit) != plain
    for stale in (bundle, bundle+b"\0", bundle+b"\0"+expected, pinned[:-1],
                  pinned+b"\0", pinned+b"x", pinned.replace(b"ABI=", b"abi="),
                  pinned.replace(SHARED, SHARED+b" ", 1),
                  pinned.replace(b"a < 100", b"a < 101", 1)):
        for mode in ("--check-locked", "--locked", "--locked-print-result"):
            assert command([stream, mode], stale, 1) == b"E0304 at [0,0)\n", mode
    assert command([stream, "--lock"], invalid, 1) == diagnostic
    for cc in seeds:
        assert command([cc, "emit-llvm", root]) == plain
        for extra in ([], ["--locked", pin]):
            assert command([cc, "emit-llvm", root, "--print-result", *extra]) == ir
        for level in ("0", "2"):
            run(cc, "build", root, "--native", "--print-result", "--opt", level,
                "--locked", pin, "-o", out, env=tools)
            assert command([out]) == b"42\n"
    committed = out.read_bytes()
    trap = SHARED.replace(b"100", b"20")
    shared.write_bytes(trap)
    expected = command([ZERO, "run", root, "--print-result"], status=101)
    assert expected == b"T0004 at [35,52)\n"
    changed = command([stream, "--modules-print-result"], bundle.replace(SHARED, trap))
    assert ir != changed
    for cc in seeds:
        assert command([cc, "emit-llvm", root, "--print-result"]) == changed
        raw, errors = run(cc, "build", root, "--native", "--locked", pin, "-o", out,
                          env=tools, status=1)
        assert not raw and b"E0304" in errors and out.read_bytes() == committed
    for level in (0, 2):
        _, exe = compile_module(folder, "trap", changed, level, tools)
        assert command([exe], status=101) == expected

    # Unknown, unsupported, cyclic and extra files must never cause partial
    # output, even when a prefix of the graph is valid.
    for malformed, code in (
        (bundle.split(b"\0", 1)[0], b"E0301"),
        (bundle.replace(b"module left", b"module other"), b"E0303"),
        (bundle + b"\0" + SHARED, b"E0303"),
        (bundle + b"\0", b"E0303"),
        (bundle.replace(SHARED, b"module shared; import left;"), b"E0303"),
        (bundle.replace(SHARED, SHARED + b" f32 unsupported(){f32[1] a=[1];return a[0];}"), b"E0700"),
        (bundle.replace(b"pub i32 plus", b"i32 plus"), b"E0301"),
        (b"module main;import std.x;i32 main(){return 0;}\0module std.x;", b"E0301"),
    ):
        err = command([stream, "--modules"], malformed, 1)
        assert err.startswith(code + b" at ["), (err, code, malformed)
        if code == b"E0700":
            assert command([stream, "--check-modules"], malformed) == b""
        else:
            assert command([stream, "--check-modules"], malformed, 1) == err
    shared.write_bytes(SHARED + b" f32 unsupported(){f32[1] a=[1];return a[0];}")
    for cc in seeds:
        err = command([cc, "emit-llvm", root], status=1)
        assert b"E0700" in err and b"shared.c100" in err, err
    print("Direct local modules, shared dependencies, lock rejection, spans and stream order passed")


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder = Path(tmp)
        source = BUILD.parent / "compiler/seed.c100"
        ir = command([SEEDS[-1], "emit-llvm", source, "--compiler"])
        _, stream = compile_module(folder, "stream", ir, 0, tools)
        exercise(folder, SEEDS, stream, tools)


if __name__ == "__main__":
    main()
