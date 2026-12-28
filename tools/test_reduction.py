"""Differential tests for packed, guarded reduction loops."""
from pathlib import Path
import re
import tempfile

from test_leaf import CC, CLANG, ROOT, capture, run
from test_transform import PREAMBLE

SOURCE = """
module reductions;
i32 linear(slice<u8> a, usize start, i32 seed) {
    usize i = start;
    i32 total = seed;
    while (i < a.len) {
        total = total + cast<i32>(a[i]);
        i = i + 1;
    }
    return total;
}
i32 product(slice<u8> a, usize n, usize stride, usize base) {
    usize i = 0;
    u32 total = 0;
    while (i < n) {
        total = total + cast<u32>(a[i]) * cast<u32>(a[i*stride+base]);
        i = i + 1;
    }
    return cast<i32>(total);
}
i32 intermediate(slice<u8> a, usize stride) {
    usize i = 0;
    i32 total = 0;
    while (i < a.len) {
        total = total + cast<i32>(a[i*stride*0]);
        i = i + 1;
    }
    return total;
}
i32 skipped(slice<u8> a) {
    usize i = 0;
    i32 total = 0;
    while (i < a.len) { total = total + cast<i32>(a[i]); i = i + 2; }
    return total;
}
i32 changing(slice<u8> a) {
    usize i = 0;
    i32 total = 0;
    while (i < a.len) {
        total = total + cast<i32>(a[i]);
        i = i + 1;
        total = total + 1;
    }
    return total;
}
i32 transform_main(slice<u8> input, slice_mut<u8> output) {
    u8 tag = input[0];
    auto a = view(input, 1, input.len);
    output[0] = 33;
    if (tag == 0) { return linear(a, 0, 0); }
    if (tag == 1) { return linear(a, 3, 1); }
    if (tag == 2) { return linear(a, 0, -17); }
    if (tag == 3) { return linear(a, 0, 2147483646); }
    if (tag == 4) { return product(a, a.len/3, 3, 2); }
    if (tag == 5) { return product(a, a.len, 1, 1); }
    if (tag == 6) { return product(a, 3, 18446744073709551615, 1); }
    if (tag == 7) { return product(a, 3, 18446744073709551615, 0); }
    if (tag == 8) { return skipped(a); }
    if (tag == 10) { return intermediate(a, 18446744073709551615); }
    if (tag == 11) { return linear(a, 0, 2147483500); }
    return changing(a);
}
"""

CHECK_REDUCTION = r"""
int test_runner(void) {
    uint8_t input[259], out[2];
    for (unsigned n=0; n<=258; ++n) {
        for (unsigned j=1; j<=n; ++j) input[j]=(uint8_t)(n*37+j*43);
        for (unsigned tag=0; tag<12; ++tag) {
            input[0]=(uint8_t)tag;
            out[0]=9; out[1]=19;
            int expected=0;
            int64_t sum=tag==1 ? 1 : tag==2 ? -17 : tag==3 ? 2147483646 : tag==11 ? 2147483500 : 0;
            if (tag==4) {
                for (unsigned i=0; i<n/3; ++i) sum+=input[i+1]*input[3*i+3];
            } else if (tag==5) expected=n ? 6 : 0;
            else if (tag==6) expected=n<2 ? 6 : 1;
            else if (tag==10) {
                expected=n>=3 ? 1 : 0;
                if (n) sum=n*input[1];
            }
            else if (tag==7) expected=6; /* bounds before the later overflow */
            else {
                for (unsigned i=(tag==1 ? 3 : 0); i<n; i+=(tag==8 ? 2 : 1))
                    sum+=input[i+1]+(tag==9);
                if (sum>2147483647) expected=1;
            }
            int32_t result=123;
            int trap=checked_run(scratch,CELLS,input,n+1,out,2,&result);
            CHECK(trap==expected);
            CHECK(result==(trap ? 123 : sum));
            CHECK(out[0]==(trap ? 9 : 33) && out[1]==19);
        }
    }
    return 0;
}
"""


def main(tmp):
    src, obj = tmp/'reduce.c100', tmp/'reduce.o'
    host, exe = tmp/'caller.c', tmp/'caller'
    src.write_text(SOURCE)
    host.write_text(PREAMBLE + CHECK_REDUCTION + '\nint main(void) { return test_runner(); }\n')
    for level in ('0', '2'):
        run(CC, 'build', src, '--freestanding', '--opt', level, '-o', obj, env=capture(tmp))
        ll = (tmp/'input.ll').read_text()
        chosen = [int(num) for num, body in re.findall(
            r'define internal void @f(\d+)\(.*?\{(.*?)\n}', ll, re.S) if 'slow' in body]
        assert chosen == ([1, 2, 3] if level == '2' else []), chosen
        assert ll.count('load <16 x i8>') == int(level == '2')
        run(CLANG, '-O2', '-I', ROOT, host, obj, '-o', exe)
        run(exe)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder))
    print('Guarded byte reductions, stride, tails, overflow and trap order passed at O0 and O2')
