"""Freestanding scalar recursion: selection, precise traps and logical frames."""
import ctypes as ct
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from test_leaf import CC, CLANG, ROOT, capture, run


# Exercise overwrite and control-flow hazards independent of current lowering.
PROBE = r"""
#include "bootstrap/ir.c"
#include "bootstrap/llvm.c"
#include <assert.h>

static Source source;
static Type int_type={.kind=TY_INT}, signature={.kind=TY_FN,.elem=&int_type};
static Node param={.kind=N_PARAM,.type=&int_type};
static NodeExtra metadata={.params=&param};
static Node decl={.kind=N_FUNC,.extra=&metadata,.type=&signature};
static Ins seq[]={
    {K_CONST,6,0,0,3},
    {K_CONST,2,0,0,7}, /* self */
    {K_CONST,3,0,0,0}, /* implicit environment */
    {K_COPY,4,1,0,1},
    {K_CONST,7,0,0,17},
    {K_CALL,5,2,3,2},
    {K_RET,0,5,0,1}
};
static Function fn={.id=7,.slots=10,.input=2,.result=1,.decl=&decl,
                    .code=seq,.count=sizeof seq/sizeof *seq,.origin={&source,0,0}};

static void expect(int index,Ins replacement,bool expected) {
    Ins old=seq[index];
    seq[index]=replacement;
    for (unsigned i=0; i<fn.count; ++i) {
        seq[i].span.source=&source;
        assert(valid(&fn,seq[i]));
    }
    Leaf leaf;
    assert(!private_leaf(&leaf,&fn));
    assert(private_frame(&leaf,&fn,true)==expected);
    seq[index]=old;
}
int main(void) {
    expect(0,seq[0],true);
    expect(0,(Ins){K_BRANCH,0,1,0,2},false); /* path skipping callee */
    expect(0,(Ins){K_BRANCH,0,1,0,3},false); /* path skipping environment */
    expect(1,(Ins){K_CONST,2,0,0,8},false);  /* another function */
    expect(2,(Ins){K_CONST,3,0,0,1},false);  /* nonempty environment */
    expect(4,(Ins){K_COPY,2,6,0,1},false);
    expect(4,(Ins){K_COPY,3,6,0,1},false);
    expect(4,(Ins){K_COPY,1,6,0,2},false);   /* overlapping write */
    expect(4,(Ins){K_ADDR,4,1,0,0},false);
    expect(4,(Ins){K_LOAD,4,1,0,1},false);
    expect(4,(Ins){K_STORE,1,4,0,1},false);
    expect(4,(Ins){K_CALL,2,2,3,2},false);   /* earlier call overwrites callee */
    expect(5,(Ins){K_CALL,5,2,3,1},false);
    expect(6,(Ins){K_JUMP,0,0,0,0},false);
    decl.effects=EFFECT_EXTERNAL;
    expect(0,seq[0],false);
    decl.effects=0;
    int_type.kind=TY_PTR;
    expect(0,seq[0],false);
}
"""

SOURCE = """module recursion;
i32 down(i32 n){if(n==0){return 0;}return down(n-1)+1;}
#pure i32 tree(i32 n){if(n<2){return n;}return tree(n-1)+tree(n-2);}
i32 add(i32 n){if(n==0){return 2147483647;}return add(n-1)+1;}
i32 div(i32 n){if(n==0){return 1/0;}return div(n-1);}
i32 require(i32 n) #requires(n>0) {return require(n-1);}
i32 endless(i32 n){return endless(n);}
i32 check_value(i32 n){#check(n>0);return check_value(n-1);}
i32 deep(i32 n){if(n==0){return 1;}return deep(n-1)+deep(0);}
i32 both(i32 n){if(n==0){return 2147483647;}return both(n-1)+both(0);}
i32 wide(i32 n){if(n==0){return 1;}return wide(n-1)+wide(0)+0+0+0;}
i32 helper(i32 n){return n;}
i32 calls(i32 n){if(n==0){return n;}return calls(n-1)+helper(1);}
i32 indirect(i32 n){auto f=indirect;if(n==0){return n;}return f(n-1);}
i32 writes(i32 n){if(n==0){return n;}n=n-1;return writes(n);}
i32 bytes_main(slice<u8> data){
    i32 n=cast<i32>(data[1])*256+cast<i32>(data[2]);
    if(data[0]==0){return down(n);}
    if(data[0]==1){return tree(n);}
    if(data[0]==2){return add(n);}
    if(data[0]==3){return div(n);}
    if(data[0]==4){return require(n);}
    if(data[0]==5){return endless(n);}
    if(data[0]==6){return check_value(n);}
    if(data[0]==7){return calls(n);}
    if(data[0]==8){return indirect(n);}
    if(data[0]==10){return deep(n);}
    if(data[0]==11){return both(n);}
    if(data[0]==12){return wide(n);}
    return writes(n);
}
"""
# Two direct self-call sites. tree is at the 27-op cap. wide
# exceeds the total expansion budget and must keep one level.
DOUBLE = ("tree", "deep", "both")
BINARY = ("deep", "both", "wide")
FAST = ["down", "tree", "add", "div", "require", "endless", "check_value"]


def probe(tmp):
    source, exe = tmp / "selector.c", tmp / "selector"
    source.write_text(PROBE)
    run(CLANG, "-std=c99", "-DC100_INTERPRETER", "-ffunction-sections",
        "-Wl,--gc-sections", "-I", ROOT, source, "bootstrap/interp.c", "runtime/trap.c",
        "runtime/task.c", "-lm", "-o", exe)
    run(exe)


def build(tmp, path, opt, names):
    obj, lib = tmp / "code.o", tmp / f"code{opt}.so"
    run(CC, "build", path, "--freestanding", "--opt", opt, "-o", obj, env=capture(tmp))
    ir = (tmp / "input.ll").read_text()
    chosen = re.findall(r"define internal fastcc i64 @rec(\d+)\(", ir)
    assert [names[i] for i in chosen] == (FAST + list(BINARY) if opt == "2" else []), chosen
    for i in chosen:
        # Budget exhaustion reports the original function entry, not a call site.
        wrapper = ir.split("define internal void @f" + i + "(", 1)[1].split("\n}")[0]
        body = ir.split("define internal fastcc i64 @rec" + i + "(", 1)[1].split("\n}")[0]
        span = re.search(r"@rt_enter\(.*?(i64 \d+, i64 \d+)\)", wrapper)[1]
        assert f"@rt_fail(ptr %m, i32 %trap, {span})" in body
        assert f"call fastcc i64 @child{i}(" in body
        child = ir.split("define internal fastcc i64 @child" + i + "(", 1)[1].split("\n}")[0]
        assert f"@rt_fail(ptr %m, i32 %trap, {span})" in child
        clone = f"define internal fastcc i64 @grandchild{i}("
        assert (clone in ir) == (names[i] in DOUBLE)
        last = child
        if names[i] in DOUBLE:
            assert child.count(f"call fastcc i64 @grandchild{i}(") == 2
            last = ir.split(clone, 1)[1].split("\n}")[0]
            assert f"@rt_fail(ptr %m, i32 %trap, {span})" in last
            # Every arithmetic guard and source span must survive unchanged.
            # Only the call target and inlining hint should differ.
            def normalized(text):
                return re.sub(r"@(?:rec|child|grandchild)" + i + r"\(", "@self(",
                              text.replace("alwaysinline ", ""))
            assert normalized(body) == normalized(child) == normalized(last)
            for level in (body, child, last):
                assert level.count("br i1 %empty, label %exhausted") == 2
                assert level.count("i64 %next)") == 2
                assert "%next = sub i64 %budget, 1" in level
        assert "alwaysinline" in child and "alwaysinline" in last
        assert f"call fastcc i64 @rec{i}(" in last
    assert not run("nm", "-u", obj).stdout.strip()
    run(CLANG, "-shared", obj, "-o", lib)
    invoke = ct.CDLL(str(lib)).c100_run
    invoke.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t, ct.c_void_p]
    return invoke


def entry_trap(tmp):
    source = """module stack;
i32 walk(i32 n) {
    if (n == 0) {return 0;}
    return walk(n-1);
}
i32 main() { return walk(513); }
"""
    path = tmp / "too_deep.c100"
    path.write_text(source)
    start, end = source.index("i32 walk"), source.index("\ni32 main")
    expected = f"T0011 at [{start},{end})\n".encode()
    commands = [[CC, "run", path]]
    for opt in ("0", "2"):
        exe = tmp / ("walk" + opt)
        run(CC, "build", path, "--opt", opt, "-o", exe)
        commands.append([exe])
    for command in commands:
        result = subprocess.run(command, capture_output=True, timeout=20)
        assert (result.returncode, result.stdout, result.stderr) == (101, b"", expected), result


def cross(tmp, path, base, slots):
    # Use the same libc-free stack/register checker as the cross-target
    # suite. On AArch64 this checks preserved registers at every return,
    # including returns through the trap continuation.
    from test_aarch64 import execute
    lines = ["int test_runner(void) {"]
    for tag, name in enumerate(BINARY, 10):
        for n in (1, 3, 4, 509, 510, 511, 512):
            cells = base + min(511, n+1) * slots[name]
            trap = 11 if n >= 511 else int(name == "both")
            lines += [f"    {{ uint8_t input[3] = {{{tag},{n//256},{n%256}}};",
                      f"      CHECK(check(input,3,{cells-1},7,0));",
                      f"      CHECK(check(input,3,{cells},{trap},{n+1})); }}"]
    lines += ["    return 0;", "}"]
    for arm in (False, True):
        for opt in ("0", "2"):
            execute(tmp, path, "\n".join(lines), opt, arm)
    print("Freestanding x86-64 and AArch64 recursion budgets and rollback passed")


def transform(tmp):
    # The caller has already staged a write when recursion exhausts its
    # budget or overflows. Neither trap may publish any host output.
    source = tmp / "transform.c100"
    source.write_text("""module nested;
i32 deep(i32 n){if(n==0){return 1;}return deep(n-1)+deep(0);}
i32 both(i32 n){if(n==0){return 2147483647;}return both(n-1)+both(0);}
i32 transform_main(slice<u8> input, slice_mut<u8> output){
    output[0]=11;
    if(input[0]==0){return deep(510);}
    if(input[0]==1){return deep(511);}
    return both(510);
}
""")
    ir = run(CC, "ir", source).stdout.decode()
    slots = {k: int(n)+1 for k, n in re.findall(r"^fn \d+ (\S+) slots=(\d+)", ir, re.M)}
    for opt in ("0", "2"):
        obj, lib = tmp/"nested.o", tmp/f"nested{opt}.so"
        run(CC, "build", source, "--freestanding", "--opt", opt, "-o", obj)
        assert not run("nm", "-u", obj).stdout.strip()
        run(CLANG, "-shared", obj, "-o", lib)
        call = ct.CDLL(str(lib)).c100_transform
        call.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t,
                         ct.c_void_p, ct.c_size_t, ct.c_void_p]
        for tag, trap in ((0, 0), (1, 11), (2, 1)):
            cells = 2 + slots["transform_main"] + 511 * slots["both" if tag == 2 else "deep"]
            for cap, status in ((cells-1, 7), (cells, trap), (65536, trap)):
                scratch = (ct.c_uint64 * (cap+2))()
                scratch[0] = scratch[-1] = 0xabcdef
                output = (ct.c_uint8 * 3)(97, 98, 99)
                result = ct.c_int32(-1)
                assert call(ct.byref(scratch, 8), cap, bytes([tag]), 1,
                            ct.byref(output, 1), 1, ct.byref(result)) == status
                assert result.value == (-1 if status else 511)
                assert list(output) == [97, 98 if status else 11, 99]
                assert scratch[0] == scratch[-1] == 0xabcdef


def main(tmp):
    transform(tmp)
    entry_trap(tmp)
    probe(tmp)
    path = tmp / "recursion.c100"
    path.write_text(SOURCE)
    rows = re.findall(r"^fn (\d+) (\S+) slots=(\d+)", run(CC, "ir", path).stdout.decode(), re.M)
    names = {fn: name for fn, name, _ in rows}
    slots = {name: int(count) + 1 for _, name, count in rows}
    assert b"@rec" not in run(CC, "llvm", path).stdout
    engines = [build(tmp, path, opt, names) for opt in ("0", "2")]
    scratch = (ct.c_uint64 * 65538)()

    def check(tag, n, cells, trap, value):
        packet = bytes([tag, n // 256, n % 256])
        for fn in engines:
            scratch[0] = scratch[cells+1] = 0xBADF00D
            out = ct.c_int32(-123)
            result = fn(ct.byref(scratch, 8), cells, packet, len(packet), ct.byref(out))
            assert (result, out.value) == (trap, -123 if trap else value), (tag, n, cells, result, out.value)
            assert scratch[0] == scratch[cells+1] == 0xBADF00D

    base = 3 + slots["bytes_main"]
    if "--cross" in sys.argv[2:]:
        cross(tmp, path, base, slots)
    for tag, name in enumerate(FAST):
        for n in (0, 1, 2, 3, 5, 17, 509, 510, 511, 512, 65535):
            if tag == 1 and n > 17:
                continue
            depth = 511 if tag == 5 else min(511, n+1)
            if tag == 1:
                depth = max(1, n)  # each sibling gets the same budget
            cells = base + depth * slots[name]
            trap = [0, 0, int(n > 0), 2, 4, 11, 3][tag]
            if n >= 511:
                trap = 11  # stack beats allocation at a tie
            a, b = 0, 1
            if tag == 1:
                for _ in range(n):
                    a, b = b, a+b
            value = [n, a, 2147483647, 0, 0, 0, 0][tag]
            check(tag, n, cells - 1, 7, 0)
            check(tag, n, cells, trap, value)
            check(tag, n, 65536, trap, value)
    # One long path plus an independent sibling at every depth. The
    # first successful child must restore the sibling's full budget.
    for tag, name in enumerate(BINARY, 10):
        for n in (0, 1, 2, 3, 4, 5, 6, 7, 508, 509, 510, 511, 512, 65535):
            cells = base + min(511, n+1) * slots[name]
            trap = 11 if n >= 511 else int(name == "both" and n > 0)
            value = 2147483647 if name == "both" else n+1
            check(tag, n, cells-1, 7, 0)
            check(tag, n, cells, trap, value)
            check(tag, n, 65536, trap, value)
    for i, value in enumerate((42, 0, 0), 7):
        check(i, 42, 65536, 0, value)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="recursive frames ") as folder:
        main(Path(folder))
    print("Scalar recursion selection, guard priority, exact capacities and rollback passed")
