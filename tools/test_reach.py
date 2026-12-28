"""Freestanding transforms must pack exactly the proven direct-call graph."""
import ctypes as ct
from pathlib import Path
import re
import tempfile

from test_leaf import CC, CLANG, capture, run
from test_packed import execute


ROOT = """module reach;
import bridge;
u8 spare(){u8[2] pair=[4,5];return pair[1];}
i32 transform_main(slice<u8> data, slice_mut<u8> out) {
    if (data.len<2 || out.len<2) {return -1;}
    out[1]=data[1];
    if (data[0]==0) {return cast<i32>(out[0]);}
    if (data[0]==1) {return bridge.direct(data);}
    if (data[0]==2) {return bridge.even(cast<i32>(data[1]));}
    if (data[0]==3) {return bridge.even(520);}
    if (data[0]==4) {return bridge.fail(data);}
    if (data[0]==5) {return bridge.select(data);}
    return -77;
}
"""
# The second edge from select to direct and the mutual recursion must
# neither lose a callee nor repeatedly enqueue an already reached slot.
BRIDGE = """module bridge;
import leaf;
pub i32 direct(slice<u8> b) {return leaf.last(b);}
i32 unused(slice<u8> b) {return leaf.indirect(b);}
pub i32 select(slice<u8> b) {
    if (b[1]==1) {return direct(b);}
    if (b[1]==2) {return cast<i32>(b[0]);}
    return leaf.TARGET(b);
}
pub i32 fail(slice<u8> b) {return cast<i32>(b[b.len]);}
pub i32 even(i32 n){if(n==0){return 6;}return odd(n-1);}
i32 odd(i32 n){if(n==0){return 7;}return even(n-1);}
"""
LEAF = """module leaf;
pub i32 hidden(){u8[2] pair=[7,6];return cast<i32>(pair[1]);}
pub i32 last(slice<u8> b) {return cast<i32>(b[b.len-1]);}
pub i32 pointer(slice<u8> b) {auto ptr=&b[1];return cast<i32>(*ptr);}
pub i32 array(slice<u8> b) {u8[2] pair=[b[0],b[1]];return cast<i32>(pair[1]);}
pub i32 alias(slice<u8> b) {auto f=last;return f(b);}
pub i32 indirect(slice<u8> b) {
    auto f=last;
    if(b[1]==43){f=array;}
    return f(b);
}
pub i32 capture(slice<u8> b) {
    u8 x=b[1];
    auto f=fn[x]()->u8{return x;};
    return cast<i32>(f());
}
"""
ACTIVE = {"transform_main", "direct", "select", "even", "odd", "last", "fail"}
# Input opcode, second byte, signed result. All successful cases change
# only byte 1 of the output. In particular, 43 selects an array callee.
VALUES = [(0,128,230), (1,255,255), (2,0,6), (2,33,7), (2,254,6), (5,1,1),
          (5,2,5), (5,42,42), (5,43,43), (5,255,255), (255,129,-77)]


def vm(tmp):
    hosted = tmp/"hosted.c100"
    text = [ROOT, "i32 main(){"]
    for op, value, answer in VALUES:
        text.append(f"""{{ u8[2] src=[{op},{value}]; u8[3] dst=[230,9,15];
            #check(transform_main(view(src,0,2),view_mut(dst,0,3))=={answer});
            #check(dst[0]==230 && dst[1]=={value} && dst[2]==15); }}""")
    hosted.write_text("\n".join(text)+"return 0;}")
    run(CC, "run", hosted)
    for op, trap in ((3,11),(4,6)):
        hosted.write_text(ROOT+f"""i32 main(){{
            u8[2] src=[{op},128]; u8[3] dst=[230,9,15];
            return transform_main(view(src,0,2),view_mut(dst,0,3));}}""")
        assert run(CC, "run", hosted, status=101).stderr.startswith(f"T{trap:04d} ".encode())


def verify_ir(path, rows, packed):
    # Inspect Clang's input rather than deducing reachability from timings
    # or post-link stripping. In packed mode omitted slots must remain null.
    ir = path.read_text()
    assert ("declare hidden ptr @c100_reserve(" in ir) == packed
    definitions = set(re.findall(r"^define internal void @f(\d+)\(", ir, re.M))
    kept = {id_ for id_, name, _ in rows if not packed or name in ACTIVE}
    assert definitions == kept, (definitions,kept)
    slots = next(line for line in ir.splitlines() if line.startswith("@slots ="))
    expected = ["null"] + ["@f"+id_ if id_ in kept else "null" for id_,_,_ in rows]
    assert re.findall(r"ptr (@f\d+|null)", slots) == expected, slots


def check_abi(fn, slots):
    initial = bytes([230,9,15])
    for op, value, answer in VALUES:
        data = bytes([op,value])
        want = bytes([230,value,15])
        execute(fn, data, initial, 0, answer, want)
        if op == 1:
            # Three active frames through two imported modules. No omitted
            # declaration contributes to the logical scratch requirement.
            need = 5 + sum(slots[x] for x in ("transform_main","direct","last"))
            execute(fn, data, initial, 7, None, None, need-1)
            execute(fn, data, initial, 0, answer, want, need)
    execute(fn, b"", initial, 0, -1, initial)
    execute(fn, b"ab", b"", 0, -1, b"")
    # The output was already written by transform_main. All three traps
    # must leave the host's prior bytes and result intact.
    execute(fn, b"\x04\x80", initial, 6, None, None)
    execute(fn, b"\x03\x80", initial, 11, None, None)
    execute(fn, b"\x03\x80", initial, 7, None, None, 5+slots["transform_main"])


def graph(tmp, env, target):
    app = tmp/"reach.c100"
    app.write_text(ROOT)
    bridge = BRIDGE.replace("TARGET", "last" if target == "cycle" else target)
    if target == "cycle":
        # The edge to an incompatible helper appears after the backedge
        # in graph traversal. It is selected only through the odd arm.
        bridge = bridge.replace("return even(n-1);",
                                "if(n==1){return leaf.hidden();}return even(n-1);")
    (tmp/"bridge.c100").write_text(bridge)
    (tmp/"leaf.c100").write_text(LEAF)
    vm(tmp)
    ir = run(CC, "ir", app).stdout.decode()
    rows = re.findall(r"^fn (\d+) (\S+) slots=(\d+)", ir, re.M)
    slots = {name:int(count)+1 for _,name,count in rows}
    assert ACTIVE | {"spare", "unused", "hidden", "array", "alias", "indirect"} <= slots.keys()
    for level in ("0","2"):
        obj = tmp/f"{target}{level}.o"
        run(CC, "build", app, "--freestanding", "--opt", level, "-o", obj, env=env)
        verify_ir(tmp/"input.ll", rows, target == "last" and level == "2")
        assert not run("nm", "-u", obj).stdout.strip()
        lib = obj.with_suffix(".so")
        run(CLANG, "-shared", obj, "-o", lib)
        fn = ct.CDLL(str(lib)).c100_transform
        fn.argtypes = [ct.c_void_p,ct.c_size_t]*3+[ct.c_void_p]
        check_abi(fn, slots)


def invalid(tmp):
    app = tmp/"reach.c100"
    (tmp/"bridge.c100").write_text(BRIDGE.replace("TARGET","last"))
    bad = [
        ("E0400","u8 bad(){return true;}"),
        ("E0301","i32 bad(){return absent();}"),
        ("E0701","i32 bad(){#prove(false);return 0;}"),
        ("E0600","i32 bad(){auto q=alloc(0);free(q);return 0;}"),
        ("E0500","i32 bad(){auto q=alloc(0);return 0;}"),
    ]
    obj = tmp/"old.o"
    obj.write_bytes(b"previous")
    for local in (True,False):
        for code, suffix in bad:
            app.write_text(ROOT+(suffix if local else ""))
            (tmp/"leaf.c100").write_text(LEAF+("" if local else suffix))
            for level in ("0","2"):
                p = run(CC, "build", app, "--freestanding", "--opt", level, "-o", obj, status=1)
                assert code.encode() in p.stderr, p.stderr
                assert obj.read_bytes() == b"previous"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="reachable core ") as folder:
        tmp = Path(folder)
        env = capture(tmp)
        for target in ("last","pointer","array","alias","indirect","capture","cycle"):
            graph(tmp, env, target)
        invalid(tmp)
    print("Direct-call reachability, imported recursion, fallback, scratch and dead diagnostics passed")
