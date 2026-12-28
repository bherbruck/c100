"""Check direct ownership, loans, heap failures and scope cleanup."""
from pathlib import Path
import tempfile

import test_seed_ownership as scalar
import test_seed_aggregate_ownership as objects
import test_seed_tagged_ownership as tagged
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_stream import command, compile_module


def fixtures():
    for program in (scalar.TRANSFERS, scalar.FLOW, scalar.LOANS, scalar.ARENAS,
                    scalar.TYPED, scalar.QUALIFIED, objects.RECORDS, objects.ARRAYS,
                    objects.ORDER, objects.PROJECTIONS, objects.CLIENT, tagged.OWNERS,
                    tagged.BRANCHES, tagged.FIELDS, tagged.GENERIC, tagged.CLIENT):
        yield program, 42
    for body, trap in objects.P_TRAPS:
        yield objects.P_PREFIX + "i32 main(){" + body + "return 0;}", trap
    for ty, expr in (("i8", "127+1"), ("u8", "0-1"), ("i64", "-9223372036854775808/-1"),
                     ("u64", "18446744073709551615+1")):
        yield (f"module trap; i32 main(){{own {ty}* p=alloc(0);"
               f"*p={expr};free(p);return 0;}}"), b"T0001"
    table = ",".join(["0"]*255+["42"])
    yield (f"module full;type Big=u64[256];i32 main(){{own Big* p=alloc([{table}]);"
           "auto saved=*p;free(p);return cast<i32>(saved[255]);}"), 42
    yield "module saved; i32 main(){auto p=alloc(42);free(p);return 0;}", 0
    yield "module saved; i32 main(){auto a=[1];auto v=view(a,0,1);auto p=&v[0];return *p;}", 1


def failures(folder, compiler, tools):
    source = b"module heap; i32 main(){auto p=alloc(42);i32 n=*p;free(p);return n;}"
    for level in (0, 2):
        ir = command([compiler, "--print-result"], source)
        _, exe = compile_module(folder, "heap", ir, level, tools)
        trace = folder / "trace"
        args = ["strace", "-qq", "-e", "trace=mmap,munmap", "-o", trace]
        normal = run(*args, exe)
        assert normal == (b"42\n", b"")
        events = trace.read_text().splitlines()
        assert len(events) == 2 and events[0].startswith("mmap(") and events[1].startswith("munmap(")
        for call, site in (("mmap", b"alloc(42)"), ("munmap", b"free(p)")):
            start = source.index(site)
            expected = f"T0007 at [{start},{start+len(site)})\n".encode()
            assert run(*args, "-e", f"inject={call}:error=ENOMEM", exe, status=101) == (b"", expected)


def check(folder, compiler, tools):
    path = folder / "root.c100"
    (folder / "prim.c100").write_text("module prim;pub type Word=u64;pub enum State{One,Two};"
                                     "pub own Word* make(){return alloc(0);}")
    (folder / "objects.c100").write_text(objects.LIB)
    (folder / "packets.c100").write_text(tagged.LIB)
    for i, (source, expected) in enumerate(fixtures()):
        path.write_text(source)
        status = 101 if isinstance(expected, bytes) else 0
        reference = run(ZERO, "run", path, "--print-result", status=status)
        if status:
            assert reference[1].startswith(expected + b" at ["), (i, reference)
        else:
            assert reference == (f"{expected}\n".encode(), b""), (i, reference)
        ir = command(["/bin/sh", "-c",
                      'exec "$1" --project-print-result < "$2" 3< "$3" 4< "$4"',
                      "check", compiler, path, folder, ROOT])
        assert ir == command([SEEDS[i % len(SEEDS)], "emit-llvm", path, "--print-result"])
        for level in (0, 2):
            _, exe = compile_module(folder, "owner", ir, level, tools)
            assert run(exe, status=status) == reference, (i, level)
    for prefix, suite in ((objects.P_PREFIX, objects.P_BAD), (objects.PREFIX, objects.BAD)):
        for code, cases in suite.items():
            for text in cases:
                data = (prefix+"i32 main(){"+text+"return 0;}").encode()
                error = command([compiler], data, 1)
                assert error.startswith(code.encode()+b" at ["), (text, error)
    failures(folder, compiler, tools)


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="direct owners ") as tmp:
        folder = Path(tmp)
        ir = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
        _, compiler = compile_module(folder, "stream", ir, 0, tools)
        check(folder, compiler, tools)
    print("Direct owners, arena lifetimes, projections, guards and allocation failures passed")


if __name__ == "__main__":
    main()
