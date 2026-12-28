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
# Each blocked statement must actually fail for the supplied input.
# Unsupported endpoints must stay unknown even under negation.
WITNESSES = [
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
        for kind, value, statement, trap in WITNESSES:
            path.write_text(f"module counterexample; void witness({kind} x){{{statement}}}"
                            f" i32 main(){{witness({value});return 0;}}")
            report = json.loads(invoke("prove", path, "--strict", "--json", status=1).stdout)
            assert any(o["enforcement"] == "blocked" and o["function"] == "witness"
                       for o in report["obligations"]), (statement, report)
            actual = invoke("run", path, status=101)
            assert actual.stderr.startswith(trap), (statement, actual)
    print("Constant-scale interval proofs, signed endpoints and overflow witnesses passed")


if __name__ == "__main__":
    main()
