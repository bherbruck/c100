"""Compare product, quotient and remainder enclosures to exact 8-bit domains."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

CC = Path(sys.argv[1]).resolve()


def quotient(a, b):
    return abs(a) // abs(b) * (-1 if (a < 0) != (b < 0) else 1)


def values(op, a, d):
    q = quotient(a, d)
    return q if op == '/' else a - q*d


def check(root, typ):
    low, high = (-128, 127) if typ == "i8" else (0, 255)
    domain = range(low, high+1)
    divisors = ([2, 3, 7, 11, 17, 32, 65, 127] if low else [2, 3, 7, 16, 17, 64, 128, 255])
    if low:
        divisors += [-2, -3, -7, -11, -17, -32, -65, -128]
    cases = {}

    def add(expr, safe):
        cases['f'+str(len(cases))] = expr, safe

    for op in ('/', '%'):
        for d in divisors:
            image = {values(op, x, d) for x in domain}
            # The two intervals touch the type boundary and miss by one.
            for bump in (0, 1):
                n = high - max(image) + bump
                if n <= high:
                    add(f"(x {op} {d}) + {n}", max(image)+n <= high)
                n = min(image) - low + bump
                if n <= high:
                    add(f"(x {op} {d}) - {n}", min(image)-n >= low)
            for b in divisors:
                other = {values('%', y, b) for y in domain}
                safe = all(low <= x*y <= high for x in image for y in other)
                add(f"(x {op} {d}) * (y % {b})", safe)
    source = root / 'cases.c100'
    rows = list(cases.items())
    for pos in range(0, len(rows), 48):
        part = rows[pos:pos+48]
        source.write_text('module cases;\n' + ''.join(
            f'#pure {typ} {name}({typ} x,{typ} y){{return {expr};}}\n'
            for name, (expr, _) in part))
        report = json.loads(subprocess.check_output([CC, 'prove', source, '--json'], timeout=30))
        assert report['ok'] and not report['timeout']
        overflow = {o['function']:o for o in report['obligations'] if o['kind']=='overflow'}
        assert len(overflow) == len(part)
        for name, (expr, safe) in part:
            o = overflow[name]
            assert (o['status']=='proved') == safe, (typ, expr, safe, o)
            if not safe:
                assert o['enforcement']=='guarded'
    return len(rows)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    total = sum(check(root, typ) for typ in ('i8','u8'))
    src = root/'limits.c100'
    for typ, expr in [('i64','x / -1'), ('i64','x % -1'), ('u64','x / 0'),
                      ('u64','x % 0'), ('u64','x * y'), ('u64','(x / 2 + 1) * 2'),
                      ('u64','(x % 18446744073709551615) + 2')]:
        src.write_text(f'module limits; #pure {typ} bad({typ} x,{typ} y){{return {expr};}}')
        p = subprocess.run([CC, 'prove', src, '--strict', '--json'], capture_output=True, timeout=20)
        assert p.returncode==1 and 'E070' in p.stdout.decode(), (expr, p)
    src.write_text('module limits; #pure u64 ok(u64 x){return x / 2 + 9223372036854775808;}')
    subprocess.run([CC, 'prove', src, '--strict'], check=True, capture_output=True)
    print(f'Checked {total} exact 8-bit expression domains and full-width overflow and divisor limits')
