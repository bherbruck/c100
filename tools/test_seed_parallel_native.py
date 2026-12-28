"""Direct process workers, ordered failures and publication boundaries."""
from pathlib import Path
import re
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_parallel_map import BATCH, ORDERED, TRY
from test_seed_stream import command, compile_module


TYPES = """module types;
#pure #terminates i8 copy(i8 x){ return x; }
#pure #terminates bool test(i8 x){ return x<0; }
#pure #terminates u64 choose(bool b){ if(b){return 18446744073709551615;} return 0; }
usize width(slice_mut<usize> n) {n[0]=n[0]+1; return n[0];}
i32 main(){
    i8[5] input = [0, -128, 0, 127, 0];
    i8[4] copied = [7,7,7,7];
    usize[1] calls=[1];
    auto a=view(input,1,4);
    auto b=view_mut(copied,1,4);
    (parallel_map)(a,b,copy,width(view_mut(calls,0,1)));
    #check(calls[0]==2 && copied[0]==7 && copied[1]==-128 && copied[2]==0 && copied[3]==127);
    bool[3] flags=[false,false,false];
    parallel_map(view(copied,1,4),view_mut(flags,0,3),test,1);
    u64[3] out=[0,1,1];
    parallel_map(view(flags,0,3),view_mut(out,0,3),choose,16);
    #check(out[0]==18446744073709551615 && out[1]==0 && out[2]==0);
    parallel_map(view(flags,3,3),view_mut(out,3,3),choose,16);
    return 42;
}
"""


def cases():
    yield "pool", BATCH, 0
    yield "serial", BATCH.replace("add_five, 3", "add_five, 1"), 0
    yield "types", TYPES, 42
    yield "ordered", ORDERED, "T0004"
    yield "one", ORDERED.replace("add_five, 3", "add_five, 1"), "T0004"
    yield "unequal", BATCH.replace("output, 0, 5", "output, 0, 4"), "T0006"
    for width in ("0", "17", "18446744073709551615"):
        source = BATCH.replace("add_five, 3", "add_five, " + width)
        yield "width", source, "T0006"
    empty = BATCH.replace("0, 5)", "0, 0)").replace("add_five, 3", "add_five, 0")
    yield "empty", empty, "T0006"


def inject(folder, exe, fault, workers):
    # Observe just the parent. Inject the second fork failing to check
    # cleanup after a partial launch, and the first wait interrupted.
    log = folder / "trace"
    attempt = subprocess.run(["strace", "-qq", "-o", log, "-e",
                              "trace=mmap,munmap,pipe,close,fork,wait4", "-e", "inject="+fault,
                              exe], capture_output=True, timeout=15)
    trace = log.read_text()
    assert "INJECTED" in trace, trace
    launched = re.findall(r"^fork\(\)\s+= (\d+)$", trace, re.M)
    reaped = re.findall(r"^wait4\((\d+),.* = \1$", trace, re.M)
    assert len(launched) == workers and launched == reaped, trace
    if "EINTR" in fault:
        assert (attempt.returncode, attempt.stdout, attempt.stderr) == (0, b"0\n", b"")
    else:
        start = BATCH.index("parallel_map(")
        end = BATCH.index(";", start)
        expected = f"T0007 at [{start},{end})\n".encode()
        assert (attempt.returncode, attempt.stdout, attempt.stderr) == (101, b"", expected), (
            fault, attempt, trace)


def watch_output(ir):
    # The program exits on a failure. For a separate instrumented run,
    # examine its first destination cell just before the parent reports
    # the trap. Job zero would replace its initial zero with ten.
    enter = b"i64 %request, i32 %a, i32 %b) {\nentry:\n"
    report = b"report:\n  call void @report"
    assert ir.count(enter) == ir.count(report) == 1
    ir = ir.replace(enter, enter+b"  store ptr %dst, ptr @watched\n")
    return ir.replace(report, b"""report:
  %watched = load ptr, ptr @watched
  %first = load i64, ptr %watched
  %unchanged = icmp eq i64 %first, 0
  br i1 %unchanged, label %continue, label %lost
lost:
  call void @exit(i32 99)
  unreachable
continue:
  call void @report""") + b"\n@watched = internal global ptr null\n"


def exercise(folder, stream, tools):
    src = folder / "map.c100"
    for name, text, expected in cases():
        src.write_text(text)
        status = 0 if isinstance(expected, int) else 101
        reference = run(ZERO, "run", src, "--print-result", status=status)
        if status:
            assert reference[1].startswith(expected.encode()+b" at ["), (name, reference)
        else:
            assert reference == (f"{expected}\n".encode(), b"")
        ir = command([stream, "--print-result"], text.encode())
        for cc in SEEDS:
            assert command([cc, "emit-llvm", src, "--print-result"]) == ir
        for level in (0, 2):
            _, exe = compile_module(folder, "map", ir, level, tools)
            for _ in range(12 if name == "ordered" else 1):
                assert run(exe, status=status) == reference, (name, level)
            if name in ("ordered", "one", "pool"):
                _, observed = compile_module(folder, "watch", watch_output(ir), level, tools)
                assert run(observed, status=status) == reference
            if name == "pool":
                # An abnormal worker exit invalidates all staged output
                # even when another worker has completed every job.
                observed_ir = watch_output(ir)
                marker = b"done:\n  call void @exit(i32 0)\n  unreachable\nerror:"
                assert observed_ir.count(marker) == 1
                abnormal = observed_ir.replace(marker, marker.replace(b"i32 0", b"i32 2"))
                _, failed = compile_module(folder, "abnormal", abnormal, level, tools)
                first = text.index("parallel_map(")
                last = text.index(";", first)
                assert command([failed], status=101) == f"T0007 at [{first},{last})\n".encode()
                for fault, workers in (("mmap:error=ENOMEM", 0), ("pipe:error=EMFILE", 0),
                                       ("fork:error=EAGAIN:when=2", 1),
                                       ("close:error=EIO:when=2", 3),
                                       ("wait4:error=EINTR:when=1", 3),
                                       ("wait4:error=ECHILD:when=1", 3),
                                       ("munmap:error=ENOMEM", 3)):
                    inject(folder, observed, fault, workers)
    for code, text in [
        ("E0500", BATCH.replace("view_mut(output", "view_mut(input")),
        ("E0400", BATCH.replace("#pure ", "")),
        ("E0700", BATCH.replace("x + 5", "x + 6")),
        ("E0700", TRY),
    ]:
        err = command([stream], text.encode(), 1)
        assert err.startswith(code.encode()+b" at ["), (code, err)


def main():
    tools = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="process map ") as tmp:
        folder = Path(tmp)
        compiler = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
        _, stream = compile_module(folder, "compiler", compiler, 0, tools)
        exercise(folder, stream, tools)
    print("Direct serial and process workers, ordered traps, failure cleanup and rollback passed")


if __name__ == "__main__":
    main()
