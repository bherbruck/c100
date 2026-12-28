"""Assert properties of generated relocatable objects, independent of timing."""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1]).resolve()
TARGET = sys.argv[2] if len(sys.argv) > 2 else 'x86_64-pc-linux-gnu'

# Exposing scalar stores to LLVM originally allowed this cold block to
# become a call to libc memset at O2, despite Clang's -ffreestanding flag.
LARGE = """
module cold;
u8 helper(u8 x) {
    if (x == 255) { u8[128] z = """ + str([0]*128) + """; return z[0]; }
    return x + 1;
}
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    if (input.len != output.len) { return -1; }
    usize i = 0;
    while (i < input.len) {
        output[i] = helper(input[i]);
        i = i + 1;
    }
    return 0;
}
"""


def check(src, opt, fallback):
    subprocess.run([CC, 'build', src, '--freestanding', '--target', TARGET, '--opt', opt,
                    '-o', obj], check=True, timeout=60)
    assert not subprocess.check_output(['nm', '-u', obj]).strip()
    # Only relocation references are relevant. The embedded runtime
    # still provides the c100_move definition even when no code uses it.
    refs = subprocess.check_output(['readelf', '-Wr', obj], text=True)
    sites = [line for line in refs.splitlines() if re.search(r'\bc100_move\b', line)]
    assert bool(sites) == fallback, (src, TARGET, opt, sites[:2])
    print(src.name, TARGET, opt, len(sites), 'move references, no undefined symbols')


with tempfile.TemporaryDirectory() as folder:
    obj = Path(folder)/'unit.o'
    large = Path(folder)/'cold.c100'
    large.write_text(LARGE)
    for level in ('0', '2'):
        check(ROOT/'bench/kernels.c100', level, False)
        check(large, level, True)
