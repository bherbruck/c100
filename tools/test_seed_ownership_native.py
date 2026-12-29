"""Check direct ownership, loans, heap failures and scope cleanup."""
from pathlib import Path
import tempfile

import test_seed_ownership as scalar
import test_seed_projected_views as views
import test_seed_aggregate_ownership as objects
import test_seed_tagged_ownership as tagged
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, run, tool_env
from test_seed_stream import command, compile_module


PACKED = """module packed;
type Row = u8[9];
struct Packet { u32 start; Row data; u64 tail; };
Option<Packet> pack(Packet p) { return Some(p); }
i32 main(){
    Packet p=Packet{start:5,data:[0,1,2,3,4,5,6,7,255],tail:18446744073709551615};
    Packet[2] frames=[p,p];
    auto shared=view(frames[0].data,1,9);
    auto guard=fn[p,shared]()->u8{#check(p.data[7]==7);return shared[7];};
    #check(guard()==255);
    auto slot=&mut frames[1].data[7];
    *slot=112;
    auto writable=view_mut(frames[1].data,1,9);
    writable[7]=42;
    #check(frames[1].data[6]==6 && frames[1].data[7]==112 && frames[1].start==5);
    #check(frames[1].tail==18446744073709551615 && frames[0].data[7]==7);
    auto payload=pack(frames[1]);
    match(payload){
        Some(q)=>{
            auto heap=alloc(q);
            auto snapshot=*heap;
            free(heap);
            #check(snapshot.data[8]==42 && snapshot.tail==18446744073709551615);
        }
        None=>{return 1;}
    }
    arena a{
        mut Row* local=alloc(a,frames[1].data);
        auto saved=*local;
        #check(saved[7]==112 && saved[8]==42);
    }
    return cast<i32>(frames[1].data[8]);
}
"""


LABELS = """module labels;
enum Action{alloc,view,view_mut,free};
type Read=fn(i32* free)->i32;
type Add=fn(i32 view,i32 view_mut)->i32;
i32 read(i32* p){return *p;}
i32 add(i32 a,i32 b){return a+b;}
i32 run(fn(i32* alloc)->i32 f,Add g,i32* x){return g(f(x),2);}
i32 main(){
    Action pick=(Action).view_mut;
    if(pick==Action.free || pick!=Action.view_mut){return 0;}
    i32 v=40;
    Read reader=read;
    return run(reader,add,&v);
}
"""


GROUPED = """module grouped;
struct Row {i32[2] view; i32 view_mut; i32 alloc; i32 free;};
i32 main(){
    Row row=Row{view:[41,1],view_mut:0,alloc:0,free:0};
    auto parent=((view_mut))(row.view,0,2);
    auto child=(((view_mut))(parent,0,2));
    child[0]=child[0]+child[1];
    auto slice1=(view)(parent,0,1);
    auto p=((alloc))(slice1[0]);
    row.view_mut=*p;
    (free)(p);
    arena t{
        auto q=(alloc)((t),row.view_mut);
        row.alloc=*q;
        row.free=row.alloc;
    }
    return row.free;
}
"""

# The bounds trap precedes evaluation of the store's right-hand side.
GROUPED_BOUNDS = "module bounds; i32 main(){i32[2] a=[1,2];((view_mut))(a,0,3)[0]=1/0;return 0;}"
GROUPED_DIV = "module div; i32 main(){auto p=(alloc)(1/0);(free)(p);return 0;}"


def fixtures():
    yield pressure(), 42
    yield ("module heap; struct Empty{}; i32 main(){auto p=alloc(Empty{});"
           "auto v=*p;free(p);return 42;}"), 42
    yield PACKED, 42
    yield LABELS, 42
    yield GROUPED, 42
    yield GROUPED_BOUNDS, b"T0006"
    yield GROUPED_DIV, b"T0002"
    yield scalar.IMMEDIATE, 42
    yield objects.IMMEDIATE, 42
    yield tagged.IMMEDIATE, 42
    yield scalar.IMMEDIATE_TRAP, b"T0006"
    yield scalar.POINTER_CALLS, 42
    yield scalar.OWNER_CALLBACKS, 42
    yield scalar.OWNER_AGGREGATE, 42
    yield scalar.OWNER_GUARD, 42
    yield scalar.OWNER_TRAP, b"T0004"
    yield scalar.POINTER_LAYOUTS, 42
    yield scalar.CALLBACK_ROWS, 42
    yield scalar.CALLBACK_ROWS_TRAP, b"T0004"
    yield scalar.CALLBACK_TAG_ROWS, 42
    yield scalar.CALLBACK_WIDE, 42
    yield scalar.CALLBACK_MATRIX, 42
    yield scalar.MATRIX_ALIASES, 42
    yield scalar.MATRIX_ALIAS_TRAP, b"T0004"
    yield scalar.POINTER_ALIASES, 42
    yield scalar.POINTER_ALIAS_TRAP, b"T0004"
    yield scalar.POINTER_TRAP, b"T0004"
    yield scalar.THIN_HEAP, 42
    yield scalar.THIN_LOANS, 42
    yield scalar.THIN_SLOTS, 42
    yield scalar.THIN_TRAP, b"T0004"
    for program in (views.POINTERS, views.ORDER, views.RECORDS, views.INDEX_PATH):
        yield program, 42
    for body, trap in views.TRAPS:
        yield views.PREFIX + "i32 main(){" + body + "return 0;}", trap
    for expr in ("view_mut(*t,0,3)", "view(*t,2,1)", "view(*t,0,18446744073709551615)"):
        yield (views.PREFIX + "i32 main(){" + views.TABLE +
               "auto v=" + expr + ";free(t);return 0;}"), b"T0006"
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


def pressure():
    declarations = "".join(f"auto p{i}=alloc({i});" for i in range(8))
    retained = "".join(f"#check(*p{i}=={i});free(p{i});" for i in (7, 6, 4, 2, 0, 1, 5))
    return ("module pressure; i32 main(){" + declarations +
            "auto overflow=alloc(42);free(p3);auto pair=alloc([1,2]);"
            "#check((*pair)[1]==2);free(pair);" + retained +
            "i32 n=*overflow;free(overflow);return n;}")


def concurrent(folder, ir, tools):
    # Private bridges exercise the real compiled callbacks from independent
    # native threads. They are absent in production programs and public APIs.
    import ctypes as ct
    import threading
    from concurrent.futures import ThreadPoolExecutor

    bridge = b"""
define i64 @base() { ret i64 ptrtoint (ptr @owner_page to i64) }
define i64 @take(i64 %n) {
  %p = call i64 @lend_map(i32 0, i64 %n)
  ret i64 %p
}
define i64 @drop(i64 %p, i64 %n) {
  %s = call i64 @lend_unmap(i32 0, i64 %p, i64 %n)
  ret i64 %s
}
"""
    obj, lib = folder/"threads.o", folder/"threads.so"
    command([tools["C100_LLC"], "-O=2", "-relocation-model=pic", "-filetype=obj", "-o", obj, "-"], ir+bridge)
    command([tools["C100_LD"], "-shared", "-Bsymbolic", "-z", "defs", "-o", lib, obj])
    api = ct.CDLL(str(lib.resolve()))
    for fn, n in ((api.base, 0), (api.take, 1), (api.drop, 2)):
        fn.argtypes = [ct.c_int64]*n
        fn.restype = ct.c_int64
    base = api.base()
    assert base > 0 and base % 4096 == 0
    assert api.take(0) < 0 and api.take(7) < 0 and api.take(8448) < 0
    barrier = threading.Barrier(8, timeout=15)

    def use(thread):
        for turn in range(64):
            n = 8 * (1 + (turn + thread) % 64)
            address = api.take(n)
            assert base <= address < base+4096 and address % 512 == 0
            assert ct.string_at(address, 512) == bytes(512)
            # Poison all private bytes, including padding a wider owner might read.
            ct.memset(address, thread+1, 512)
            barrier.wait()
            assert api.drop(address, 8 if n != 8 else 16) != 0
            assert api.drop(address+8, n) != 0
            assert ct.string_at(address, 512) == bytes([thread+1])*512
            assert api.drop(address, n) == 0
            assert api.drop(address, n) != 0
            barrier.wait()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(use, range(8)))
    assert ct.string_at(base, 4096) == bytes(4096)


def failures(folder, compiler, tools):
    trace = folder / "trace"
    args = ["strace", "-qq", "-e", "trace=mmap,munmap", "-o", trace]
    source = b"module heap; i32 main(){auto p=alloc(42);i32 n=*p;free(p);return n;}"
    widths = b"@owner_width = internal global [8 x i64] "
    full = widths + b"[" + b", ".join([b"i64 8"]*8) + b"]"
    big = b"alloc([" + b",".join([b"0"]*64+[b"42"]) + b"])"
    large = b"module large;i32 main(){auto p="+big+b";i32 n=(*p)[64];free(p);return n;}"
    # One word for a scalar or thin slot. A packed record uses one for start,
    # two for nine bytes and one for tail. The arena needs no syscall.
    for program, size, reserve, release in (
            (source, 8, b"alloc(42)", b"free(p)"),
            (scalar.THIN_HEAP.encode(), 8, b"alloc(inc)", b"free(p)"),
            (PACKED.encode(), 32, b"alloc(q)", b"free(heap)"),
            (pressure().encode(), 8, b"alloc(42)", b"free(overflow)"),
            (large, 520, big, b"free(p)")):
        ir = command([compiler, "--print-result"], program)
        assert ir.count(b"define internal i64 @cells16(") == 1
        assert ir.count(f"call i64 @cells16(i32 0, i64 {size//8}, i64 0,".encode()) == (
            18 if program == pressure().encode() else 2)
        assert ir.count(widths+b"zeroinitializer") == 1
        if program == source:
            concurrent(folder, ir, tools)
        for level in (0, 2):
            forced = ir
            if program not in (pressure().encode(), large):
                _, exe = compile_module(folder, "heap", ir, level, tools)
                assert run(*args, exe) == (b"42\n", b"") and not trace.read_bytes()
                # Retain the exact original failure sites under slot pressure.
                forced = ir.replace(widths+b"zeroinitializer", full)
            _, exe = compile_module(folder, "heap", forced, level, tools)
            assert run(*args, exe) == (b"42\n", b"")
            allocated, released = trace.read_text().splitlines()
            assert allocated.startswith(f"mmap(NULL, {size}, PROT_READ|PROT_WRITE, MAP_PRIVATE|MAP_ANONYMOUS,")
            address = allocated.split()[-1]
            assert address.startswith("0x") and released.startswith(f"munmap({address}, {size})")
            for fault, site in (("mmap:error=ENOMEM", reserve), ("mmap:retval=0", reserve),
                                ("mmap:retval=1", reserve),
                                ("munmap:error=ENOMEM", release), ("munmap:retval=1", release)):
                start = program.index(site)
                expected = f"T0007 at [{start},{start+len(site)})\n".encode()
                # A zero-address mapping must be released once before failure.
                # Never retry a failed release, even during this rollback.
                zero = fault == "mmap:retval=0"
                extra = ["-e", "inject=munmap:error=ENOMEM"] if zero else []
                assert run(*args, "-e", "inject="+fault, *extra, exe, status=101) == (b"", expected)
                calls = trace.read_text().splitlines()
                assert len(calls) == (1 if site == reserve and not zero else 2)
                if zero:
                    assert calls[1].startswith(f"munmap(NULL, {size})")

        if program == source:
            # Wrong widths must fail at the actual release without an OS call.
            corrupt = ir.replace(b"i64 %bytes, i64 1, i64 %handle,", b"i64 16, i64 1, i64 %handle,")
            assert corrupt != ir
            _, exe = compile_module(folder, "mismatch", corrupt, 2, tools)
            start = program.index(release)
            expected = f"T0007 at [{start},{start+len(release)})\n".encode()
            assert run(*args, exe, status=101) == (b"", expected) and not trace.read_bytes()

    # A failing initializer precedes both the policy and its callbacks.
    failed = source.replace(b"alloc(42)", b"alloc(42/0)")
    ir = command([compiler, "--print-result"], failed)
    for level in (0, 2):
        _, exe = compile_module(folder, "initializer", ir, level, tools)
        result = run(*args, exe, status=101)
        assert result[1].startswith(b"T0002 at [") and not trace.read_bytes()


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
        if source in (LABELS, GROUPED, GROUPED_BOUNDS, GROUPED_DIV,
                      scalar.THIN_HEAP, scalar.THIN_LOANS, scalar.THIN_TRAP,
                      scalar.POINTER_CALLS, scalar.POINTER_LAYOUTS, scalar.POINTER_TRAP,
                      scalar.OWNER_CALLBACKS, scalar.OWNER_AGGREGATE, scalar.OWNER_GUARD, scalar.OWNER_TRAP,
                      scalar.POINTER_ALIASES, scalar.POINTER_ALIAS_TRAP,
                      scalar.CALLBACK_ROWS, scalar.CALLBACK_ROWS_TRAP,
                      scalar.CALLBACK_TAG_ROWS, scalar.CALLBACK_WIDE, scalar.CALLBACK_MATRIX,
                      scalar.MATRIX_ALIASES, scalar.MATRIX_ALIAS_TRAP):
            assert command([compiler, "--interpret"], source.encode(), status) == reference[1 if status else 0]
        if source == PACKED:
            assert b"getelementptr i8, ptr %x" in ir
            assert b"load i8, ptr %x" in ir and b"store i8 " in ir
        for level in (0, 2):
            _, exe = compile_module(folder, "owner", ir, level, tools)
            assert run(exe, status=status) == reference, (i, level)
    for prefix, suite in ((objects.P_PREFIX, objects.P_BAD), (objects.PREFIX, objects.BAD),
                          (views.PREFIX, views.CASES), (scalar.THIN_PREFIX, scalar.THIN_BAD)):
        for code, cases in suite.items():
            for text in cases:
                data = (prefix+"i32 main(){"+text+"return 0;}").encode()
                error = command([compiler], data, 1)
                assert error.startswith(code.encode()+b" at ["), (text, error)
    for code, cases in scalar.POINTER_ERRORS.items():
        for text in cases:
            error = command([compiler], (scalar.POINTER_PREFIX + text).encode(), 1)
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
