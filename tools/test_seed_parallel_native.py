"""Direct process workers, ordered failures and publication boundaries."""
from pathlib import Path
import re
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_parallel_map import BATCH, ORDERED, TRY, TRY_WORDS, TRY_WORKER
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


PACKED = """module packed;
#pure #terminates u64 widen(u8 x){return cast<u64>(x);}
#pure #terminates Option<u8> narrow(u64 x){
    if(x==0){return None;}
    if(x>255){return None;}
    return Some(cast<u8>(x));
}
i32 main(){
    u8[11] input=[0,1,2,3,4,5,6,7,8,255,0];
    u64[9] words=[0,0,0,0,0,0,0,0,0];
    u8[11] output=[13,0,0,0,0,0,0,0,0,0,12];
    parallel_map(view(input,1,10),view_mut(words,0,9),widen,3);
    #check(words[0]==1 && words[7]==8 && words[8]==255);
    auto first=parallel_try_map(view(words,0,9),view_mut(output,1,10),narrow,3);
    match(first){Ok(n)=>{#check(n==9);} Err(i)=>{return 1;}}
    #check(output[0]==13 && output[1]==1 && output[8]==8 && output[9]==255 && output[10]==12);
    words[0]=55;
    words[8]=0;
    auto second=parallel_try_map(view(words,0,9),view_mut(output,1,10),narrow,3);
    match(second){Ok(n)=>{return 2;} Err(i)=>{#check(i==8);}}
    #check(output[0]==13 && output[1]==1 && output[8]==8 && output[9]==255 && output[10]==12);
    return 42;
}
"""


CANCEL = """module competing;
#pure #terminates
Option<u32> pick(u32 x) #requires(x!=99) #requires(x!=98) {
    if(x==0){return None;}
    return Some(x);
}
i32 main(){
    u32[5] data=[98,6,0,99,98];
    u32[5] out=[1,0,2,3,4];
    auto answer=parallel_try_map(view(data,1,4),view_mut(out,1,4),pick,3);
    match(answer){
        Ok(n)=>{return 1;}
        Err(i)=>{#check(i==1);}
    }
    #check(out[0]==1 && out[1]==0 && out[2]==2 && out[3]==3 && out[4]==4);
    return 0;
}
"""

# Replay the hosted scalar, empty batch and ? tests with the worker
# in the same stream. Pass a checked view to the effectful width
# expression because the direct path does not support raw pointers.
PAYLOADS = (TRY_WORDS
            .replace("import worker;", TRY_WORKER.split(";", 1)[1])
            .replace("worker.signed_copy", "signed_copy")
            .replace("usize width(mut usize* n){*n=*n+1;return *n;}",
                     "usize width(slice_mut<usize> n){n[0]=n[0]+1;return n[0];}")
            .replace("usize count=0;", "usize[1] count=[1];")
            .replace("width(&mut count)", "width(view_mut(count,0,1))")
            .replace("count==1", "count[0]==2"))


def force_reverse_completion(ir):
    # The three-element fixtures fail at view positions one and two.
    # In this separate instrumented run, delay the earlier job until
    # the later one actually sets the stop bit. Bound the test wait.
    entry = b"run:\n  store i32 %index, ptr %record"
    assert ir.count(entry) == 1
    return ir.replace(entry, b"""run:
  %hold = icmp eq i32 %index, 1
  br i1 %hold, label %delay, label %invoke
delay:
  %poll = phi i64 [0, %run], [%nextPoll, %more]
  %current = load atomic i32, ptr %claims acquire, align 4
  %stopped = icmp slt i32 %current, 0
  br i1 %stopped, label %invoke, label %more
more:
  %nextPoll = add i64 %poll, 1
  %timeout = icmp eq i64 %nextPoll, 1000000000
  br i1 %timeout, label %stuck, label %delay
stuck:
  call void @exit(i32 99)
  unreachable
invoke:
  store i32 %index, ptr %record""")


# At caller depth 511 the worker can enter, but a nested helper traps.
# Reverse the failure race and verify that input order still wins.
DEPTH_RACE = """module budget;
#pure #terminates i32 keep(i32 x){return x;}
#pure #terminates Option<i32> maybe(i32 x){
    if(x==0){return None;}if(x==1){return Some(x);}
    return Some(keep(x));
}
i32 descend(i32 n){
    if(n>0){return descend(n-1);}
    auto src=[1,SOURCE];
    auto dst=[0,8,9];
    auto status=parallel_try_map(view(src,0,3),view_mut(dst,0,3),maybe,3);
    match(status){Ok(nItems)=>{return 1;} Err(i)=>{#check(i==1);}}
    #check(dst[0]==0 && dst[1]==8);
    return 42;
}
i32 main(){return descend(509);}
"""


def depth_cases():
    # Count main, descend and its n recursive entries. Width two starts
    # forked workers. Each must see the same budget as the serial path.
    for optional in (False, True):
        if optional:
            worker = "Option<i32> keep(i32 x){return Some(x);}"
            invoke = ("auto status=parallel_try_map(ARGS);"
                      "match(status){Ok(nItems)=>{#check(nItems==NITEMS);}Err(i)=>{return 1;}}")
        else:
            worker = "i32 keep(i32 x){return x;}"
            invoke = "parallel_map(ARGS);"
        source = ("module depth;#pure #terminates " + worker +
                  "i32 descend(i32 n){if(n>0){return descend(n-1);}"
                  "auto src=[42,7];auto dst=[1,2];" + invoke +
                  "return dst[0];}i32 main(){return descend(RECUR);}")
        for width in (1, 2):
            for depth, count, expected in (
                (511, 2, 42), (512, 2, "T0011"), (512, 0, 1),
            ):
                args = f"view(src,0,{count}),view_mut(dst,0,{count}),keep,{width}"
                text = source.replace("ARGS", args).replace("NITEMS", str(count))
                yield f"depth_{depth}_{optional}_{width}_{count}", text.replace("RECUR", str(depth-2)), expected


def cases():
    yield from depth_cases()
    yield "depth-cancel", DEPTH_RACE.replace("SOURCE", "0,2"), 42
    yield "depth-trap", DEPTH_RACE.replace("SOURCE", "2,0"), "T0011"
    yield "packed", PACKED, 42
    yield "packed-serial", PACKED.replace(",3);", ",1);"), 42
    yield "example", TRY, 0
    yield "payloads", PAYLOADS, 0
    yield "cancel", CANCEL, 0
    yield "packed-cancel", CANCEL.replace("u32", "u8"), 0
    yield "packed-trap", CANCEL.replace("u32", "u8").replace("6,0,99", "6,99,0"), "T0004"
    yield "serial-cancel", CANCEL.replace("pick,3", "pick,1"), 0
    yield "first", CANCEL.replace("6,0,99", "0,6,99").replace("i==1", "i==0"), 0
    yield "last", CANCEL.replace("6,0,99", "6,7,0").replace("i==1", "i==2"), 0
    yield "trap-first", CANCEL.replace("6,0,99", "6,99,0"), "T0004"
    yield "cancel-twice", CANCEL.replace("6,0,99", "6,0,0"), 0
    yield "trap-twice", CANCEL.replace("6,0,99", "6,98,99"), "T0004"
    yield "try-width", CANCEL.replace("pick,3", "pick,17"), "T0006"
    yield "try-length", CANCEL.replace("out,1,4", "out,1,3"), "T0006"
    yield "empty-width", CANCEL.replace(",1,4)", ",1,1)").replace("pick,3", "pick,0"), "T0006"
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


def inject(folder, exe, fault, workers, text):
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
        start = text.index("parallel_")
        end = text.index(";", start)
        expected = f"T0007 at [{start},{end})\n".encode()
        assert (attempt.returncode, attempt.stdout, attempt.stderr) == (101, b"", expected), (
            fault, attempt, trace)


def watch_output(ir, packed=False):
    # The program exits on a failure. For a separate instrumented run,
    # examine its first destination cell just before the parent reports
    # the trap. For each observed case, job zero writes a nonzero word.
    enter = b"i64 %request, i32 %a, i32 %b) {\nentry:\n"
    report = b"report:\n  call void @report"
    assert ir.count(enter) == ir.count(report) == 1
    ir = ir.replace(enter, enter+b"  store ptr %dst, ptr @watched\n")
    check = b"""report:
  %watched = load ptr, ptr @watched
  %first = load i64, ptr %watched
  %unchanged = icmp eq i64 %first, 0
  br i1 %unchanged, label %continue, label %lost
lost:
  call void @exit(i32 99)
  unreachable
continue:
  call void @report"""
    if packed:
        check = check.replace(b"i64", b"i8")
    return ir.replace(report, check) + b"\n@watched = internal global ptr null\n"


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
            if name in ("cancel", "trap-first", "cancel-twice", "trap-twice",
                        "packed-cancel", "packed-trap", "depth-cancel", "depth-trap"):
                race = force_reverse_completion(watch_output(ir, name.startswith("packed-")))
                _, reversed_order = compile_module(folder, "reverse", race, level, tools)
                assert run(reversed_order, status=status) == reference, (name, level)
            if name in ("ordered", "one", "pool", "cancel"):
                _, observed = compile_module(folder, "watch", watch_output(ir), level, tools)
                assert run(observed, status=status) == reference
            if name in ("pool", "cancel"):
                # An abnormal worker exit invalidates all staged output
                # even when another worker has completed every job.
                observed_ir = watch_output(ir)
                marker = b"done:\n  call void @exit(i32 0)\n  unreachable\nerror:"
                assert observed_ir.count(marker) == 1
                abnormal = observed_ir.replace(marker, marker.replace(b"i32 0", b"i32 2"))
                _, failed = compile_module(folder, "abnormal", abnormal, level, tools)
                first = text.index("parallel_")
                last = text.index(";", first)
                assert command([failed], status=101) == f"T0007 at [{first},{last})\n".encode()
                for fault, workers in (("mmap:error=ENOMEM", 0), ("pipe:error=EMFILE", 0),
                                       ("fork:error=EAGAIN:when=2", 1),
                                       ("close:error=EIO:when=2", 3),
                                       ("wait4:error=EINTR:when=1", 3),
                                       ("wait4:error=ECHILD:when=1", 3),
                                       ("munmap:error=ENOMEM", 3)):
                    inject(folder, observed, fault, workers, text)
    for code, text in [
        ("E0500", BATCH.replace("view_mut(output", "view_mut(input")),
        ("E0400", BATCH.replace("#pure ", "")),
        ("E0700", BATCH.replace("x + 5", "x + 6")),
        ("E0500", TRY.replace("view_mut(output", "view_mut(input")),
        ("E0400", TRY.replace("i32[4] output", "i64[4] output")),
        ("E0400", TRY.replace("auto batch", "Result<usize,u32> batch")),
        ("E0400", TRY.replace("parallel_try_map", "parallel_map")),
        ("E0600", TRY.replace("i32 main", "#pure i32 main")),
        ("E0700", TRY.replace("#requires(x < 1000)", "")),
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
    print("Direct serial and process workers, ordered cancellation, traps, cleanup and rollback passed")


if __name__ == "__main__":
    main()
