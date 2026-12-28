"""Check the typed reduction fast path and its checked fallback."""
import os
from pathlib import Path
import tempfile

from test_seed_native import BUILD, SEEDS, oracle, run, tool_env


PROGRAM = """module accum;
TOTAL add(slice<ITEM> xs, usize pos, TOTAL result0) {
    TOTAL acc = result0;
    while (pos < xs.len) {
        acc = acc + cast<TOTAL>(xs[pos]);
        pos = pos + 1;
    }
    #check(pos >= xs.len);
    return acc;
}
i32 main() {
    ITEM[4] values = [1,0,1,MAXIMUM];
    #check(add(view(values,0,4),0,0)==SUM);
    #check(add(view(values,1,4),1,0)==PART);
    #check(add(view(values,2,2),0,19)==19);
    #check(add(view(values,0,4),18446744073709551615,37)==37);
    #check(add(view(values,1,2),0,HIGH)==HIGH);
    #check(add(view(values,0,4),3,EXACT)==HIGH);
    #check(add(view(values,0,4),0,LOW)==NEGATIVE);
    CHECK
    return 42;
}
"""


def cases():
    base = None
    for element, size in (("u8", 8), ("u16", 16)):
        top = 2**size-1
        for total, low, high in (("i32", -2**31, 2**31-1), ("u32", 0, 2**32-1)):
            data = PROGRAM.replace("ITEM", element).replace("TOTAL", total)
            for name, value in dict(MAXIMUM=top, SUM=top+2, PART=top+1, HIGH=high,
                                    EXACT=high-top, LOW=low, NEGATIVE=low+top+2).items():
                data = data.replace(name, str(value))
            if base is None:
                base = data.replace("CHECK", "")
            yield data.replace("CHECK", ""), 42, True
            limited = data.replace("while (pos < xs.len)",
                                   "usize end = xs.len; while (pos < end)")
            yield limited.replace("CHECK", ""), 42, True
            short = limited.replace("usize end = xs.len;", "usize end = 5;")
            yield short.replace("CHECK", ""), ("T0006", "xs[pos]"), True
            # The first part of the sum fits but the final add must fail.
            source = data.replace("CHECK", f"auto ignored=add(view(values,0,4),0,{high-top-1});")
            yield source, ("T0001", f"acc + cast<{total}>(xs[pos])"), True

    yield base.replace("while (pos < xs.len)", "while (pos < pos)"), (
        "T0003", "#check(pos >= xs.len);"), False

    # A similar-looking expression may address a different slice or use
    # a different destination. Neither may inherit the range check.
    src = base.replace("i32 acc = result0;", "i32 acc = result0; usize other=9;")
    yield src.replace("xs[pos]", "xs[other]"), ("T0006", "xs[other]"), False
    src = base.replace("i32 acc = result0;", "i32 acc = result0; i32 alternate=4;")
    src = src.replace("acc = acc +", "alternate = acc +")
    yield src, ("T0003", "#check(add(view(values,0,4),0,0)==257);"), False
    src = base.replace("while (pos < xs.len) {", "while (pos < xs.len) #invariant(pos < 2) {")
    yield src, ("T0008", "#invariant(pos < 2)"), False


def check(compiler, folder, env):
    src = folder/"input.c100"
    ll = folder/"program.ll"
    obj = folder/"program.o"
    exe = folder/"program"
    for source, expected, fast in cases():
        src.write_text(source)
        status, streams = oracle(src, source, expected)
        ir, errors = run(compiler, "emit-llvm", src, "--print-result", env=env)
        assert not errors
        bound = b", 16843009\n" if "slice<u8>" in source else b", 65537\n"
        assert (bound in ir) == fast
        assert b"call { i32, i1 } @llvm." in ir
        ll.write_bytes(ir)
        for level in ["0", "2", "opt"]:
            if level == "opt":
                if not os.getenv("C100_OPT"):
                    continue
                optimized = folder/"optimized.ll"
                run(env["C100_OPT"], "-passes=default<O2>", "-S", "-o", optimized, ll, env=env)
                ll.write_bytes(optimized.read_bytes())
                level = "2"
            run(env["C100_LLC"], "-filetype=obj", f"-O={level}", "-o", obj, ll, env=env)
            run(env["C100_LD"], "-static", "-e", "_start", "-o", exe, obj, env=env)
            assert run(exe, status=status, env=env) == streams, (source, level)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        check(SEEDS[-1], Path(folder), tool_env())
    print("Checked reductions, headroom boundaries, exclusions and overflow spans passed")
