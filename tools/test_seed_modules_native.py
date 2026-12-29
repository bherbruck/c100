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

    # The stream spans are absolute offsets in the original bundle.
    # Diagnose a broken import before requesting any of its dependencies.
    for broken, token in (
        (b"module main; import missing; import bad. ;", b";"),
        (b"module main; import missing; import std.slice", b""),
        (b"module main; import missing; i32 f(){return 0;} import late;", b"import"),
        (b"module main; pub import late;", b"import"),
        (b"module main; import left;\0module left; import missing; import a.i32;", b"i32"),
    ):
        pos = broken.rindex(token)
        expected = f"E0100 at [{pos},{pos+len(token)})\n".encode()
        for mode in ("--check-modules", "--modules", "--lock"):
            assert command([stream, mode], broken, 1) == expected, (mode, broken)

    # Check every graph edge and the pin before qualifier conflicts.
    # No failing command may return a partial module or lock.
    conflict = bundle.replace(b"import right;", b"import left; import right;")
    missing = conflict.split(b"\0" + RIGHT)[0]
    for graph, clause, code in ((conflict, b"import left;", "E0302"),
                                (missing, b"import right;", "E0301")):
        pos = graph.rindex(clause)
        failure = f"{code} at [{pos},{pos+len(clause)})\n".encode()
        for mode in ("--check-modules", "--modules", "--lock"):
            assert command([stream, mode], graph, 1) == failure, (mode, graph)
    stale = pinned.replace(b"import right;", b"import left; import right;")
    for mode in ("--check-locked", "--locked"):
        assert command([stream, mode], stale, 1) == b"E0304 at [0,0)\n"

    # Unknown, unsupported, cyclic and extra files must never cause partial
    # output, even when a prefix of the graph is valid.
    deep = SHARED + b" i32 deep(){return " + b"1+"*132 + b"1;}"
    for malformed, code in (
        (bundle.split(b"\0", 1)[0], b"E0301"),
        (bundle.replace(b"module left", b"module other"), b"E0303"),
        (bundle + b"\0" + SHARED, b"E0303"),
        (bundle + b"\0", b"E0303"),
        (bundle.replace(SHARED, b"module shared; import left;"), b"E0303"),
        (bundle.replace(SHARED, deep), b"E0700"),
        (bundle.replace(b"pub i32 plus", b"i32 plus"), b"E0301"),
        (b"module main;import std.x;i32 main(){return 0;}\0module std.x;", b"E0301"),
    ):
        err = command([stream, "--modules"], malformed, 1)
        assert err.startswith(code + b" at ["), (err, code, malformed)
        if code == b"E0700":
            assert command([stream, "--check-modules"], malformed) == b""
        else:
            assert command([stream, "--check-modules"], malformed, 1) == err
    shared.write_bytes(deep)
    for cc in seeds:
        err = command([cc, "emit-llvm", root], status=1)
        assert b"E0700" in err and b"shared.c100" in err, err
    print("Direct local modules, shared dependencies, lock rejection, spans and stream order passed")


def project(folder, cc, stream, tools):
    install = BUILD.parent
    entry = folder / "root.c100"
    helper = folder / "local.c100"
    pin = folder / "graph.lock"
    entry.write_bytes(b"module demo; import local; i32 main(){return local.answer();}")
    library = (b"module local; import std.core; pub i32 answer(){"
               b"return cast<i32>(core.select_u32(true,42,0));}")
    # Force the pin reader over a buffer boundary.
    helper.write_bytes(library + b" " * 4096)

    def invoke(flag, source=entry, status=0, lock=False, sysroot=install):
        # Redirection is the only setup. Supply descriptors without
        # assuming particular numbers are free in the Python test process.
        shell = 'exec "$1" "$2" < "$3" 3< "$4" 4< "$5"'
        if lock:
            shell += ' 5< "$6"'
        return command(["/bin/sh", "-c", shell, "project", stream, flag,
                        source, folder, sysroot, pin], status=status)

    assert invoke("--check-project") == b""
    command([cc, "lock", entry, "-o", pin])
    canonical = pin.read_bytes()
    assert invoke("--lock-project") == canonical
    assert invoke("--check-project-locked", lock=True) == b""
    for suffix, extra in (("", []), ("-print-result", ["--print-result"])):
        ir = command([cc, "emit-llvm", entry, *extra])
        assert invoke("--project"+suffix) == ir
        assert invoke("--project-locked"+suffix, lock=True) == ir
    _, app = compile_module(folder, "installed", ir, 2, tools)
    assert command([app]) == b"42\n"
    for stale in (canonical[:-1], canonical+b"x", b"", canonical.replace(b"ABI=", b"abi=")):
        pin.write_bytes(stale)
        assert invoke("--project-locked", status=1, lock=True) == b"E0304 at [0,0)\n"
    pin.write_bytes(canonical)
    helper.write_bytes(library)
    assert invoke("--check-project-locked", status=1, lock=True) == b"E0304 at [0,0)\n"
    assert invoke("--project-locked", status=1) == b"E0304 at [0,0)\n"

    # Verify each installed standard root by identity, including its imports.
    for src in sorted((install / "std").glob("*.c100")):
        assert invoke("--check-project", src) == b"", src
    core = install / "std/core.c100"
    copy = folder / "copy.c100"
    copy.write_bytes(core.read_bytes())
    assert invoke("--check-project", copy, 1).startswith(b"E0302 ")
    assert invoke("--check-project", status=1, sysroot=folder).startswith(b"E0200 ")
    (folder / "std").mkdir()
    shadow = folder / "std/core.c100"
    shadow.write_bytes(core.read_bytes())
    assert invoke("--project", status=1).startswith(b"E0302 ")
    shadow.unlink()
    shadow.symlink_to(core)
    assert invoke("--project", status=1).startswith(b"E0302 ")
    shadow.unlink()
    (folder / "std").rmdir()
    (folder / "std").symlink_to(install / "std")
    assert invoke("--project", status=1).startswith(b"E0302 ")
    (folder / "std").unlink()
    helper.write_bytes(library+b"\0module other;")
    assert invoke("--lock-project", status=1).startswith(b"E0001 ")
    helper.unlink()
    helper.hardlink_to(entry)
    assert invoke("--check-project", status=1).startswith(b"E0303 ")
    helper.unlink()
    helper.symlink_to(copy)
    assert invoke("--check-project", status=1).startswith(b"E0301 ")
    helper.unlink()
    helper.mkdir()
    assert invoke("--project", status=1).startswith(b"E0301 ")
    helper.rmdir()
    assert invoke("--project", status=1).startswith(b"E0301 ")
    print("Directory imports, installed library, identities and project lock checks passed")


def grouped_qualifiers(folder, stream, tools):
    # The same requirements occur in the alias and the implementation.
    # Grouping the import must preserve both binding and predicate identity.
    lib = b"""module lib;
pub type Num=i32;
pub enum Color {Red,Green};
pub type Shade=Color;
pub const Color GOOD=Color.Green;
pub const Num K=40;
pub const bool YES=true;
const Num SECRET=9;
pub i32 add(i32 n) #requires(n>0) #ensures(result==n+K){return n+K;}
"""
    mid = b"""module mid;
import lib;
pub const lib.Shade Chosen=((lib).Shade).Green;
pub const lib.Num K=(lib).K;
pub i32 answer(i32 n) #requires((lib).YES && n>0) #ensures(result==n+((lib)).K){
    return (lib).add(n);
}
"""
    root = b"""module entry;
import mid; import lib;
type Tint=lib.Shade;
type Step=fn(i32 n)->i32 #requires(lib.YES && n>0);
const lib.Num Base=((mid)).K;
const bool Green=(lib.Color).Green==(mid).Chosen;
i32 step(i32 n) #requires((lib).YES && n>0){
    return ((mid).answer)(n);
}
i32 main(){
    #check(Green && (Tint).Green==((lib).Shade).Green);
    #check((lib /* dot */).K==Base);
    Step op=step;
    return op(2);
}
"""
    entry = folder / "entry.c100"
    (folder / "mid.c100").write_bytes(mid)
    (folder / "lib.c100").write_bytes(lib)
    # The second call violates a precondition in the imported module.
    for text, status in ((root, 0), (root.replace(b"answer)(n)", b"answer)(n-2)"), 101)):
        entry.write_bytes(text)
        bundle = b"\0".join((text, mid, lib))
        assert not command([stream, "--check-modules"], bundle)
        expected = command([ZERO, "run", entry, "--print-result"], status=status)
        if status:
            clause = b"#requires((lib).YES && n>0)"
            first = mid.index(clause)
            assert expected == f"T0004 at [{first},{first+len(clause)})\n".encode()
        else:
            assert expected == b"42\n"
        actual = command(["/bin/sh", "-c",
                          'exec "$1" --interpret-project < "$2" 3< "$3" 4< "$4"',
                          "groups", stream, entry, folder, BUILD.parent], status=status)
        assert actual == expected
        ir = command([stream, "--modules-print-result"], bundle)
        for level in (0, 2):
            _, program = compile_module(folder, "grouped", ir, level, tools)
            assert command([program], status=status) == expected
    # Keep private members hidden and enforce the actual predicate, even
    # if the rest of the imported signature is identical.
    for bad, code, span in (
        (root.replace(b"((mid)).K", b"((lib)).SECRET"), "E0301", b"lib)).SECRET"),
        (root.replace(b"(lib.Color).Green", b"(lib.Color).Blue"), "E0301", b"lib.Color).Blue"),
        (root.replace(b"lib.YES && n>0", b"lib.YES && n>=0"), "E0400", b"step"),
    ):
        entry.write_bytes(bad)
        first = bad.rindex(span)
        last = first + len(span)
        expected = f"{code} at [{first},{last})\n".encode()
        for mode in ("--check-modules", "--modules-print-result"):
            assert command([stream, mode], b"\0".join((bad, mid, lib)), 1) == expected
        assert command([ZERO, "check", entry], status=1).startswith(
            f"{entry}:{first}-{last}: {code} ".encode())


def qualified_slices(folder, stream, tools):
    root = b"""module demo;
import k;
type Read=slice<k.N>;
type Write=slice_mut<k.N>;
void put(Write s){s[0]=42;}
i32 first(Read s){return s[0];}
i32 main(){k.N[1] a=[41];put(view_mut(a,0,1));return first(view(a,0,1));}
"""
    library = b"module k;pub type N=i32;"
    source = folder / "demo.c100"
    source.write_bytes(root)
    (folder / "k.c100").write_bytes(library)
    assert command([ZERO, "run", source, "--print-result"]) == b"42\n"
    for text, status in ((root, 0), (root.replace(b"s[0]=42", b"s[1]=42"), 101)):
        graph = text + b"\0" + library
        assert not command([stream, "--check-modules"], graph)
        ir = command([stream, "--modules-print-result"], graph)
        pos = text.index(b"s[1]") if status else 0
        expected = f"T0006 at [{pos},{pos+4})\n".encode() if status else b"42\n"
        for level in (0, 2):
            _, program = compile_module(folder, "qualified", ir, level, tools)
            assert command([program], status=status) == expected
    pos = root.index(b"k.N")
    for bad in (library.replace(b"pub ", b""), library.replace(b"N=", b"M=")):
        for mode in ("--check-modules", "--modules-print-result"):
            error = command([stream, mode], root + b"\0" + bad, 1)
            assert error == f"E0301 at [{pos},{pos+3})\n".encode()


def applications(folder, stream, tools):
    root = BUILD.parent
    # Explicit list so a regression in the backend cannot silently
    # remove an example from the differential suite.
    cases = """
        base64 binary callback chunked compress count csv_fields finite fuzz
        generics http json_encode json_members json_pointer json_tokens ledger
        memory message midpoint modules ownership positions quarter radical ratios regions seed_arrays
        seed_dispatch seed_enums seed_library seed_mutable seed_nested seed_slices seed_structs
        seed_tags unicode url ws network/scripted
    """.split()
    for name in cases:
        src = root / "examples" / (name+".c100")
        reference = command([ZERO, "run", src, "--print-result"])
        assert reference == (b"42\n" if name == "callback" else b"0\n"), name
        ir = command(["/bin/sh", "-c",
                      'exec "$1" --project-print-result < "$2" 3< "$3" 4< "$4"',
                      "example", stream, src, src.parent, root])
        for level in (0, 2):
            _, program = compile_module(folder, "program", ir, level, tools)
            assert command([program]) == reference, (name, level)
    print(f"Standalone LLVM matched the interpreter on {len(cases)} applications at O0/O2")


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        folder = Path(tmp)
        source = BUILD.parent / "compiler/seed.c100"
        ir = command([SEEDS[-1], "emit-llvm", source, "--compiler"])
        _, stream = compile_module(folder, "stream", ir, 0, tools)
        exercise(folder, SEEDS, stream, tools)
        project(folder, SEEDS[-1], stream, tools)
        qualified_slices(folder, stream, tools)
        grouped_qualifiers(folder, stream, tools)
        applications(folder, stream, tools)


if __name__ == "__main__":
    main()
