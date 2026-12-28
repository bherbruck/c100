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


def fixtures():
    yield PACKED, 42
    yield scalar.THIN_HEAP, 42
    yield scalar.THIN_LOANS, 42
    yield scalar.THIN_TRAP, b"T0004"
    for program in (views.POINTERS, views.ORDER, views.RECORDS):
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


def failures(folder, compiler, tools):
    trace = folder / "trace"
    args = ["strace", "-qq", "-e", "trace=mmap,munmap", "-o", trace]
    source = b"module heap; i32 main(){auto p=alloc(42);i32 n=*p;free(p);return n;}"
    # One word for a scalar or thin slot. A packed record uses one for start,
    # two for nine bytes and one for tail. The arena needs no syscall.
    for program, size, reserve, release in (
            (source, 8, b"alloc(42)", b"free(p)"),
            (scalar.THIN_HEAP.encode(), 8, b"alloc(inc)", b"free(p)"),
            (PACKED.encode(), 32, b"alloc(q)", b"free(heap)")):
        ir = command([compiler, "--print-result"], program)
        assert ir.count(b"define internal i64 @cells16(") == 1
        assert ir.count(f"call i64 @cells16(i32 0, i64 {size//8}, i64 0,".encode()) == 2
        for level in (0, 2):
            _, exe = compile_module(folder, "heap", ir, level, tools)
            assert run(*args, exe) == (b"42\n", b"")
            allocated, released = trace.read_text().splitlines()
            assert allocated.startswith(f"mmap(NULL, {size}, PROT_READ|PROT_WRITE, MAP_PRIVATE|MAP_ANONYMOUS,")
            address = allocated.split()[-1]
            assert address.startswith("0x") and released.startswith(f"munmap({address}, {size})")
            for fault, site in (("mmap:error=ENOMEM", reserve), ("mmap:retval=0", reserve),
                                ("munmap:error=ENOMEM", release), ("munmap:retval=1", release)):
                start = program.index(site)
                expected = f"T0007 at [{start},{start+len(site)})\n".encode()
                assert run(*args, "-e", "inject="+fault, exe, status=101) == (b"", expected)
                # No release on a rejected reservation and no retry on
                # a failed release, which could target a reused address.
                assert len(trace.read_text().splitlines()) == (1 if site == reserve else 2)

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
        if source in (scalar.THIN_HEAP, scalar.THIN_LOANS, scalar.THIN_TRAP):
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
