"""Check interval proofs and run witnesses against unsafe arithmetic claims."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
SAFE = """
module endpoints;

#pure #terminates
u32 pack(u8 a, u8 b, u8 c, u8 d) {
    return ((cast<u32>(a)*256 + cast<u32>(b))*256 + cast<u32>(c))*256 + cast<u32>(d);
}

#pure #terminates
i16 reverse(i8 x) {
    return 127 - 255 * cast<i16>(x);
}

#pure #terminates
i16 negative(i8 x) {
    return cast<i16>(x) * -255;
}

#pure #terminates
u64 high(u8 x) {
    return cast<u64>(x) * 72057594037927936;
}

#terminates
i32 main() {
    if (pack(255,255,255,255) != 4294967295) { return 1; }
    if (reverse(-128) != 32767 || reverse(127) != -32258) { return 2; }
    if (negative(-128) != 32640 || negative(127) != -32385) { return 3; }
    if (high(255) != 18374686479671623680) { return 4; }
    return 0;
}
"""

ENDPOINTS = """module endpoints;
        u64 inc(u64 x) { if (18446744073709551615==x) {return x;}
            #prove(x<18446744073709551615); return x+1; }
        i64 pred(i64 x) { if (x!=-9223372036854775808) {
            #prove(x>-9223372036854775808); return x-1; } return x; }
        i8 step(i8 x) { if (127!=x) { #prove(x<127); return x+1; } return x; }
        #terminates u32 sub(u32 x) { if (x==0) {return 0;} #prove(x>0); return x-1; }
    """
GUARD = """module guard;
        u32 sub(u32 x) { #check(0!=x); #prove(x>0); return x-1; }
        i32 main() { auto ignored=sub(0); return 0; }
    """
SIGNED_WRITES = """module snapshots;
i32 guarded(i32 x) {
    #check(x>1);
    i32 old=x;
    x=0;
    #prove(old>0);
    #prove(x==0);
    return old;
}
i32 main() { return guarded(42); }
"""
MIXED = """
module corners;
#terminates i16 product(i8 x, i8 y) { return cast<i16>(x) * cast<i16>(y); }
#terminates i32 lift(i16 n) { return cast<i32>(n) * 65536; }
#terminates i64 widen(i32 n) { return cast<i64>(n); }
i32 main() {
    if (product(-128,-128)!=16384 || product(-128,127)!=-16256) { return 1; }
    if (lift(-32768)!=-2147483648 || lift(32767)!=2147418112) { return 2; }
    if (widen(-2147483648)!=-2147483648) { return 3; }
    return 0;
}
"""

# Each blocked statement must actually fail for the supplied input.
# Unsupported endpoints must stay unknown even under negation.
WITNESSES = [
    ("i8", "-128", "i16 n=128 - 255 * cast<i16>(x) - 1;", "T0001"),
    ("i16", "-32768", "i32 n=cast<i32>(x) * 65537;", "T0001"),
    ("i16", "-32768", "i32 n=cast<i32>(x) * -65536;", "T0001"),
    ("i32", "-2147483648", "i32 n=x*x;", "T0001"),
    ("i8", "-128", "i16 n=cast<i16>(x) * -256;", "T0001"),
    ("i8", "-128", "i16 n=128 - 255 * cast<i16>(x);", "T0001"),
    ("u8", "255", "u16 n=258 * cast<u16>(x);", "T0001"),
    ("u64", "2", "u64 n=x * 18446744073709551615;", "T0001"),
    ("i64", "-9223372036854775808", "i64 n=-1 * x;", "T0001"),
    ("u64", "18446744073709551615", "u64 n=x+1;", "T0001"),
    ("u8", "255", "#check(257 * cast<u16>(x) < 65535);", "T0003"),
    ("u32", "1", "#check(5 - (x % 2) >= 5);", "T0003"),
    ("i16", "1", "#check(cast<i32>(x) * -2 >= 0);", "T0003"),
]


def invoke(*args, status=0):
    p = subprocess.run([CC, *args], capture_output=True, text=True, timeout=15)
    assert p.returncode == status, (args, p.returncode, p.stdout, p.stderr)
    return p


def main():
    with tempfile.TemporaryDirectory(prefix="c100 intervals ") as temp:
        path = Path(temp) / "arithmetic.c100"
        path.write_text(SAFE)
        report = json.loads(invoke("prove", path, "--strict", "--json").stdout)
        assert report["termination"]["proved"] == 5 and not report["unknown"]
        invoke("run", path)
        path.write_text(MIXED)
        invoke("run", path)
        for kind, value, statement, trap in WITNESSES:
            path.write_text(f"module counterexample; void witness({kind} x){{{statement}}}"
                            f" i32 main(){{witness({value});return 0;}}")
            report = json.loads(invoke("prove", path, "--strict", "--json", status=1).stdout)
            assert any(o["enforcement"] == "blocked" and o["function"] == "witness"
                       for o in report["obligations"]), (statement, report)
            actual = invoke("run", path, status=101)
            assert actual.stderr.startswith(trap), (statement, actual)
            path.write_text(path.read_text().replace("void witness", "#terminates void witness"))
            refusal = invoke("check", path, status=1)
            assert "E0700" in refusal.stderr or "E0701" in refusal.stderr, (statement, refusal)
    print("Constant-scale interval proofs, signed endpoints and overflow witnesses passed")


if __name__ == "__main__":
    main()
