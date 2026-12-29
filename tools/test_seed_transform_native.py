"""Run standalone direct freestanding objects against both ABI 2 entries on both targets."""
import argparse
import ctypes as ct
import mmap
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile

import test_aarch64 as cross
import test_buffer_ranges as intervals
import test_compress as compression
import test_reduction as reduction
import test_transform as abi
import test_seed_array_native as array_tests
from test_seed_ownership import MATRIX_ALIASES, THIN_SLOTS, deep_rows
from test_seed_record_native import CALLBACK_ROW_TYPES, INBOX_TYPES, PACKET_TYPES, READING_TYPES, TAG_NESTED

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bench"))
from direct import kernel_cases, combined_cases, split_program


FILL_TEST = """module fills;
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    usize i=cast<usize>(src[0]);
    usize limit=cast<usize>(src[1]);
    usize step=cast<usize>(src[2]);
    if(src[2]==255){step=18446744073709551615;}
    u8 value=src[3];
    while(i<limit){dst[i]=value;i=i+step;}
    #check(src[4]==0);
    if(i>255){return -1;}
    return cast<i32>(i);
}
"""


def fill_budget(frames):
    # Overshooting is valid even with an oversized bound. An invalid
    # destination precedes addition overflow, which precedes a late check.
    return """
int test_runner(void) {
    const unsigned steps[]={0,1,2,4,255};
    for(unsigned length=0;length<=6;length++)
    for(unsigned first=0;first<=7;first++)
    for(unsigned limit=0;limit<=7;limit++)
    for(unsigned k=0;k<5;k++)
    for(unsigned fail=0;fail<2;fail++)
    for(unsigned shortfall=0;shortfall<2;shortfall++){
        if(!steps[k] && first<limit && first<length) continue;
        uint8_t in[5]={first,limit,steps[k],251,fail};
        uint8_t dst[8], expected[8];
        for(unsigned j=0;j<8;j++) dst[j]=expected[j]=j;
        size_t cells=FRAME+5+length-shortfall;
        int32_t answer=-99;
        unsigned i=first;
        int trap=shortfall?7:0;
        while(!trap && i<limit){
            if(i>=length){trap=6;break;}
            expected[i+1]=251;
            if(steps[k]==255){
                if(i) trap=1;
                else i=256;
                break;
            }
            i+=steps[k];
        }
        if(!trap && fail) trap=3;
        scratch[cells]=123456;
        CHECK(checked_run(scratch,cells,in,5,dst+1,length,&answer)==trap);
        CHECK(scratch[cells]==123456);
        CHECK(answer==(trap?-99:i>255?-1:(int32_t)i));
        for(unsigned j=0;j<8;j++) CHECK(dst[j]==(trap?j:expected[j]));
    }
    return 0;
}
""".replace("FRAME", str(frames["transform_main"]))


def fill_checks(stream):
    for before, after, fast in (
            ("i<limit", "i<limit", True), ("i<limit", "i<dst.len", True),
            ("i<limit", "i<7", True), ("=value;", "=0;", True),
            ("i+step", "i+1", True), ("i+step", "i+i", False),
            ("i+step", "i-step", False), ("i<limit", "i<=limit", False),
            ("i<limit", "i<i", False), ("i<limit", "i<src.len", False),
            ("dst[i]", "dst[step]", False), ("=value;", "=src[0];", False),
            ("i=i+step", "step=i+step", False),
            ("limit){", "limit) #invariant(i<=limit){", False)):
        source = FILL_TEST.replace(before, after)
        ir = run(stream, "--transform", data=source.encode())
        # Both unsigned comparisons must guard the register loop.
        guard = rb"(?:%x\d+ = icmp ule i64 %x\d+, %x\d+\n){2}%x\d+ = and i1 "
        assert bool(re.search(guard, ir)) == fast, after


SHIFT_TEST = """module shift;
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    usize i=cast<usize>(src[0]);
    if(src[0]==255){i=18446744073709551615;}
    u8 key=src[1];
    while(i>0 && dst[i-1]>key){dst[i]=dst[i-1];i=i-1;}
    #check(src[2]==0);
    return cast<i32>(i);
}
"""


def shift_budget(frames):
    # At exactly len the predecessor is readable. The destination
    # only traps when the comparison succeeds. Use both outcomes.
    return """
int test_runner(void) {
    const uint8_t keys[]={0,1,3,4,5,7,255};
    for(unsigned length=0;length<=8;length++)
    for(unsigned first=0;first<=10;first++)
    for(unsigned k=0;k<sizeof keys;k++)
    for(unsigned fail=0;fail<2;fail++)
    for(unsigned shortfall=0;shortfall<2;shortfall++){
        uint8_t in[3]={first==10?255:first,keys[k],fail};
        uint8_t dst[10], expected[10];
        for(unsigned j=0;j<10;j++) dst[j]=expected[j]=j;
        size_t cells=FRAME+3+length-shortfall;
        int32_t answer=-99;
        unsigned i=first;
        int trap=shortfall?7:i>length?6:0;
        while(!trap && i>0 && expected[i]>keys[k]){
            if(i==length){trap=6;break;}
            expected[i+1]=expected[i];
            --i;
        }
        if(!trap && fail) trap=3;
        scratch[cells]=123456;
        CHECK(checked_run(scratch,cells,in,3,dst+1,length,&answer)==trap);
        CHECK(scratch[cells]==123456);
        CHECK(answer==(trap?-99:(int32_t)i));
        for(unsigned j=0;j<10;j++) CHECK(dst[j]==(trap?j:expected[j]));
    }
    return 0;
}
""".replace("FRAME", str(frames["transform_main"]))


def shift_checks(stream):
    # A two-step cursor has four exits and two explicit decrements.
    for op in (">", "<", "==", "!=", "<=", ">="):
        src = SHIFT_TEST.replace("]>key", "]"+op+"key")
        ir = run(stream, "--transform", data=src.encode())
        assert len(re.findall(rb"= sub i64 %x\d+, 1\n", ir)) == 2
    for original, replacement in (
            ("i>0", "i>1"), ("i>0", "i>=0"), ("i-1]>key", "i-2]>key"),
            ("dst[i]=", "dst[0]="), ("=dst[i-1]", "=src[i-1]"),
            ("=dst[i-1]", "=dst[i-2]"), ("i=i-1", "i=i-2"),
            ("key){", "key) #invariant(i<=dst.len){")):
        src = SHIFT_TEST.replace(original, replacement)
        ir = run(stream, "--transform", data=src.encode())
        assert not re.search(rb"= sub i64 %x\d+, 1\n", ir), replacement


STAGING = """module grouped;
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    usize i=0;
    i32 total=0;
    while(i<src.len){total=total+cast<i32>(src[i]);i=i+1;}
    if(dst.len>0){dst[dst.len-1]=13;}
    if(src.len>0){#check(src[0]!=0);}
    return total;
}
"""


CHECK_STAGING = """
int test_runner(void) {
    for(size_t n=0;n<=80;++n){
        size_t m=(n*11)%81;
        for(unsigned fail=0;fail<2;++fail){
            uint8_t input[82], output[82];
            for(unsigned j=0;j<82;++j){
                input[j]=j==1 && fail ? 0 : 253-j;
                output[j]=100+j;
            }
            int32_t total=0, result=-99;
            for(unsigned j=1;j<=n;++j) total+=input[j];
            int trap=checked_run(scratch,CELLS,input+1,n,output+1,m,&result);
            CHECK(trap==(n && fail ? 3 : 0));
            CHECK(result==(trap ? -99 : total));
            for(unsigned j=0;j<82;++j){
                CHECK(input[j]==(j==1 && fail ? 0 : 253-j));
                CHECK(output[j]==(!trap && m && j==m ? 13 : 100+j));
            }
        }
    }
    return 0;
}
"""


LIMITED = """module limited;
i32 part(slice<u8> xs, usize first, usize limit, i32 seed) {
    usize i=first;
    i32 total=seed;
    while(i<limit){total=total+cast<i32>(xs[i]);i=i+1;}
    #check(i>=limit);
    return total;
}
i32 fixed(slice<u8> xs) {
    usize i=0;
    i32 total=-5;
    while(i<4){total=total+cast<i32>(xs[i]);i=i+1;}
    return total;
}
i32 large(slice<u8> xs, usize n, u32 seed) {
    usize i=0;
    u32 total=seed;
    while(i<n){total=total+cast<u32>(xs[i]);i=i+1;}
    #check(total==4294967295);
    return 42;
}
i32 transform_main(slice<u8> src,slice_mut<u8> dst){
    dst[0]=93;
    auto xs=view(src,1,src.len);
    u8 tag=src[0];
    usize big=18446744073709551615;
    if(tag==0){return part(xs,1,3,0);}
    if(tag==1){return part(xs,0,5,0);}
    if(tag==2){return part(xs,0,5,2147483647);}
    if(tag==3){return part(xs,5,5,-13);}
    if(tag==4){return part(xs,1,big,0);}
    if(tag==5){return part(xs,big-1,big,0);}
    if(tag==6){return part(xs,big,0,-9);}
    if(tag==7){return fixed(xs);}
    if(tag==8){return fixed(view(xs,0,3));}
    if(tag==9){return part(xs,0,4,-2147483648);}
    if(tag==10){return large(xs,1,4294967295);}
    return large(xs,4,4294966783);
}
"""


CHECK_LIMITED = """
int test_runner(void) {
    const int traps[]={0,6,1,0,6,6,0,0,6,0,1,0};
    const int values[]={255,0,0,-13,0,0,-9,507,0,512-2147483647-1,0,42};
    for(uint8_t tag=0;tag<12;++tag){
        uint8_t src[]={tag,255,254,1,2}, out=75;
        int32_t result=83;
        CHECK(checked_run(scratch,CELLS,src,5,&out,1,&result)==traps[tag]);
        CHECK(out==(traps[tag] ? 75 : 93) && result==(traps[tag] ? 83 : values[tag]));
    }
    return 0;
}
"""


TREES = """module trees;
i32 branch(i32 n) {
    if(n<2){return n;}
    return branch(n-1)+branch(n-2);
}
i32 later(i32 n) {
    if(n==0){return 7;}
    return later(n-1)+later(1/0);
}
i32 earlier(i32 n) {
    if(n<=0){return 1;}
    return earlier(2147483647+n)-earlier(n-1);
}
u16 factorial(u16 n) {
    if(n<=1){return 1;}
    return n*factorial(n-1);
}
u8 ascending(u8 n) {
    if(n>=240){return 42;}
    return ascending(n+1);
}
i32 checked(i32 n) {
    if(n<2){return n;}
    #check(n!=2);
    return checked(n-1);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0]=13;
    if(src[0]==0){return branch(8);}
    if(src[0]==1){return later(2);}
    if(src[0]==2){return earlier(2);}
    if(src[0]==3){return cast<i32>(factorial(8));}
    if(src[0]==4){return cast<i32>(factorial(9));}
    if(src[0]==5){return cast<i32>(ascending(230));}
    return checked(5);
}
"""


def check_trees(frames):
    # The left operand of later needs three active frames before the
    # right argument traps. In earlier the first argument overflows
    # before either child can enter, even with no scratch left.
    costs = [("branch", 8), ("later", 3), ("earlier", 1), ("factorial", 8),
             ("factorial", 9), ("ascending", 11), ("checked", 4)]
    exact = [2+frames["transform_main"]+depth*frames[name] for name, depth in costs]
    return """
int test_runner(void) {
    const size_t exact[]={EXACT};
    const int traps[]={0,2,1,0,1,0,3};
    const int answers[]={21,0,0,40320,0,42,0};
    for(uint8_t tag=0;tag<7;++tag){
        for(unsigned step=0;step<3;++step){
            uint8_t out=75;
            int32_t result=83;
            size_t cells=step==2 ? CELLS-1 : exact[tag]-1+step;
            scratch[cells]=12345;
            int status=step ? traps[tag] : 7;
            CHECK(checked_run(scratch,cells,&tag,1,&out,1,&result)==status);
            CHECK(out==(status ? 75 : 13) && result==(status ? 83 : answers[tag]));
            CHECK(scratch[cells]==12345);
        }
    }
    return 0;
}
""".replace("EXACT", ",".join(map(str, exact)))


IDENTITY = """module identity;
i32 down(i32 n){
    if(n<2){return n;}
    return down(n-1);
}
i32 contracted(i32 n) #requires(n>=2) {
    if(n<2){return n;}
    return contracted(n-1);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst){
    dst[0]=91;
    if(src[0]==0){return down(511);}
    if(src[0]==1){return down(512);}
    if(src[0]==2){return contracted(2);}
    return down(2);
}
"""


def check_identity(frames):
    return """
int test_runner(void) {
    for(uint8_t tag=0;tag<4;++tag){
        for(unsigned extra=0;extra<3;++extra){
            uint8_t dst=3;
            int32_t result=417;
            size_t exact = 2 + ROOT + CHILD * (tag==3 ? 2 : 511);
            size_t cells = extra==2 ? CELLS : exact-1+extra;
            int code = tag==2 ? 4 : !extra ? 7 : tag==1 ? 11 : 0;
            CHECK(checked_run(scratch,cells,&tag,1,&dst,1,&result)==code);
            CHECK(dst==(code ? 3 : 91) && result==(code ? 417 : 1));
        }
    }
    return 0;
}
""".replace("ROOT", str(frames["transform_main"])).replace("CHILD", str(frames["down"]))


PRODUCTS = """module products;
i32 dot(slice<u8> a,slice<u8> b,usize start,usize end,usize x,usize y,
        usize row,usize col,usize stride,i32 seed) {
    usize i=start;
    i32 total=seed;
    while(i<end){
        total=total+cast<i32>(a[x+row*stride+i])*cast<i32>(b[y+i*stride+col]);
        i=i+1;
    }
    return total;
}
i32 transform_main(slice<u8> src,slice_mut<u8> dst){
    dst[0]=21;
    auto a=view(src,1,src.len);
    usize big=18446744073709551615;
    u8 tag=src[0];
    if(tag==0){return dot(a,a,0,a.len,0,0,0,0,1,0);}
    if(tag==1){return dot(a,a,2,6,1,1,1,1,2,-3);}
    if(tag==2){return dot(a,a,0,2,big,big,big,big,big,0);}
    if(tag==3){return dot(a,a,0,2,big,0,1,0,1,0);}
    if(tag==4){return dot(a,a,0,2,a.len,big,0,1,1,0);}
    if(tag==5){return dot(a,a,0,a.len+1,0,0,0,0,1,2147483647);}
    if(tag==6){return dot(a,a,0,1,0,0,0,0,1,-2147483648);}
    if(tag==7){return dot(a,a,1,1,big,big,big,big,big,-17);}
    if(tag==8){return dot(a,view(a,0,3),0,4,0,0,0,0,1,0);}
    return dot(a,a,0,a.len,0,0,0,0,1,0);
}
"""


CHECK_PRODUCTS = """
int test_runner(void) {
    static uint8_t src[66053];
    const int traps[]={0,0,1,1,6,1,0,0,6,0};
    const int values[]={16*65025,4*65025-3,0,0,0,0,65025-2147483647-1,-17,0,0};
    for(unsigned tag=0;tag<10;++tag){
        src[0]=tag;
        for(int i=1;i<=16;++i) src[i]=tag==9 ? 0 : 255;
        uint8_t dst=29;
        int32_t result=83;
        size_t count=tag==9 ? sizeof(src) : 17;
        CHECK(checked_run(scratch,CELLS,src,count,&dst,1,&result)==traps[tag]);
        CHECK(dst==(traps[tag] ? 29 : 21));
        CHECK(result==(traps[tag] ? 83 : values[tag]));
    }
    return 0;
}
"""


GUARDS = """module guards;
i32 worker(u8 n) #requires(n!=4) {
    if(n==1){return 2147483647+1;}
    if(n==2){return 1/0;}
    usize i=0;
    while(i<1) #invariant(i==0) {i=i+1;}
    return 0;
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst){
    dst[0]=99;
    return worker(src[0]);
}
"""


CHECK_GUARDS = """
int test_runner(void) {
    for(uint8_t tag=1; tag<=8; tag*=2){
        int32_t result=137;
        uint8_t src=tag, dst=13;
        CHECK(checked_run(scratch,CELLS,&src,1,&dst,1,&result)==tag);
        CHECK(src==tag && dst==13 && result==137);
    }
    return 0;
}
"""


RECURSION = """module recursive;
i32 deep(i32 n) #requires(n>=0) #ensures(result>0) {
    if(n==0){return 1;}
    return deep(n-1)+deep(0);
}
i32 transform_main(slice<u8> input, slice_mut<u8> output){
    output[0]=11;
    if(input[0]==0){return deep(510);}
    if(input[0]==1){return deep(511);}
    return deep(-1);
}
"""


def budget(frames):
    cells = 2 + frames["transform_main"] + 511 * frames["deep"]
    return """
int test_runner(void) {
    for (uint8_t tag=0; tag<=2; ++tag) {
        for (unsigned step=0; step<3; ++step) {
            size_t limit = step==2 ? CELLS-1 : EXACT-1+step;
            uint8_t out[3]={97,98,99};
            int32_t result=777;
            scratch[limit]=123456;
            int trap=checked_run(scratch,limit,&tag,1,out+1,1,&result);
            CHECK(trap==(tag==2 ? 4 : !step ? 7 : tag==1 ? 11 : 0));
            CHECK(result==(trap ? 777 : 511));
            CHECK(out[0]==97 && out[1]==(trap ? 98 : 11) && out[2]==99);
            CHECK(scratch[limit]==123456);
        }
    }
    return 0;
}
""".replace("EXACT", str(cells))


# Use the same by-value arguments, reassignments, temporaries, Boolean
# and integer arrays and postcondition snapshots as the hosted backend.
ARRAY_BYTES = array_tests.COPY.replace("Count main()", "i32 bytes_main(slice<u8> src)")
ARRAY_WIDTHS = array_tests.widths().replace("i32 main()", "i32 bytes_main(slice<u8> src)")


def array_bytes_budget(frames):
    # At most one helper runs inside the caller in these two fixtures.
    need = frames["bytes_main"] + max((n for key, n in frames.items() if key != "bytes_main"), default=0)
    return """
int test_runner(void) {
    CHECK(check(NULL,0,NEED-1,7,0));
    CHECK(check(NULL,0,NEED,0,42));
    return 0;
}
""".replace("NEED", str(need))


ARRAY_TRANSFORM = """module tables;
type Block = u8[9];
i32 f(){auto a=[1,2];return a[0];}
enum Choice { First, Last };
Block descend(Block x, i32 n) #requires(x.len == 9) #ensures(result.len == x.len) {
    if(n==0){x[8]=42;return x;}
    return descend(x,n-1);
}
i32 transform_main(slice<u8> input,slice_mut<u8> output) {
    output[0]=31;
    Block x=[8,7,6,5,4,3,2,1,0];
    u8 mode=input[0];
    if(mode==1){return cast<i32>(x[18446744073709551615]);}
    if(mode==2){x[x.len]=1/0;}
    if(mode==3){return cast<i32>(view(x,2,1).len);}
    if(mode==4){return cast<i32>(view(x,1,10).len);}
    if(mode==5){auto unused=[1/0,2].len;return cast<i32>(unused);}
    if(mode==6){x=[1,2,3,4,5,6,7,8,255+mode];}
    if(mode==7){return cast<i32>(descend(x,512)[8]);}
    if(mode==8){return cast<i32>(descend(x,510)[8]);}
    auto y=x;
    view_mut(x,1,9)[7]=17;
    #check(y[8]==0 && x[8]==17 && view(x,9,9).len==0);
    Choice[2] z=[Choice.Last,Choice.First];
    #check(z[1]==Choice.First);
    usize i=0;
    while(i<4000){
        Block local=[8,7,6,5,4,3,2,1,0];
        local[0]=x[8];
        i=i+1;
        if(i%2==0){continue;}
        y[8]=local[0];
    }
    output[0]=y[8];
    return 42;
}
"""


def array_budget(frames):
    return """
int test_runner(void) {
    const int traps[]={0,6,6,6,6,2,1,11,0};
    for (uint8_t tag=0; tag<9; ++tag) {
        size_t need=2+ROOT+(tag<7 ? 0 : 511*CHILD);
        for (unsigned step=0; step<3; ++step) {
            size_t limit=step==2 ? CELLS-1 : need-1+step;
            int32_t result[3]={83,84,85};
            uint8_t out[3]={23,24,25};
            scratch[limit]=123456;
            int trap=checked_run(scratch,limit,&tag,1,out+1,1,result+1);
            CHECK(trap==(step ? traps[tag] : 7));
            CHECK(out[0]==23 && out[1]==(trap ? 24 : tag ? 31 : 17) && out[2]==25);
            CHECK(result[0]==83 && result[1]==(trap ? 84 : 42) && result[2]==85);
            CHECK(scratch[limit]==123456);
        }
    }
    return 0;
}
""".replace("ROOT", str(frames["transform_main"])).replace("CHILD", str(frames["descend"]))


CAPTURE = """module capture;
struct Marker { i32 n; };
type Call = fn_ref(i32) -> i32;
i32 invoke(Call f, i32 n) { return f(n); }
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 11;
    auto start = Marker{n: 1};
    u8 delta = 3;
    i32 factor = 7;
    u8[3] a = [1,2,3];
    u8[3] b = [4,5,6];
    auto op = fn[delta, &factor, a, &b, &start](i32 n) -> i32 {
        usize i = cast<usize>(n);
        return cast<i32>(delta + a[i] + b[i]) + factor + start.n;
    };
    a[0] = 8;
    auto copy = op;
    return invoke(borrow_fn(copy), cast<i32>(src[0]));
}
"""

BORROW = """module borrow;
type Call = fn_ref(slice_mut<u8>, i32) -> i32;
i32 invoke(Call f, slice_mut<u8> out, i32 n) { return f(out, n); }
i32 step(slice_mut<u8> out, i32 n) {
    out[0] = 17;
    #check(n >= 0);
    if (n == 0) { return 42; }
    if (n == 255) { n = 0; }
    auto next = step;
    return invoke(borrow_fn(next), out, n - 1);
}
i32 start(slice_mut<u8> out, i32 n) { return step(out, n); }
i32 relay(slice_mut<u8> out, i32 n) { return start(out, n); }
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 5;
    i32 n = cast<i32>(src[0]);
    return relay(dst, n);
}
"""


def capture_budget(frames):
    # The borrowed lambda takes a packed environment. Its copied byte row
    # keeps the old value while the other row and record share addresses.
    return """
int test_runner(void) {
    for (uint8_t i = 0; i < 4; ++i) {
        for (size_t n = NEED-1; n <= NEED; ++n) {
            int32_t result = 43;
            uint8_t dst = 27;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,&i,1,&dst,1,&result);
            CHECK(trap == (n < NEED ? 7 : i == 3 ? 6 : 0));
            CHECK(dst == (trap ? 27 : 11));
            CHECK(result == (trap ? 43 : 16+2*i));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("NEED", str(2 + sum(frames.values())))


def borrow_budget(frames):
    # Four frames enter step. Each recursive call adds invoke, a checked
    # adapter and step. The last adapter at depth 512 must fail before
    # consuming scratch. Case 255 fails inside the adapted function.
    first = 2 + sum(frames[s] for s in ("transform_main", "relay", "start", "step"))
    cycle = sum(frames[s] for s in ("invoke", "<thin-adapter>", "step"))
    return """
int test_runner(void) {
    const uint8_t cases[] = {0,169,170,255,1};
    const size_t depths[] = {0,169,169,1,1};
    for (unsigned i = 0; i < 5; ++i) {
        size_t needed = FIRST + depths[i]*CYCLE + (i == 2 ? INVOKE : 0);
        for (size_t n = needed-1; n <= needed; ++n) {
            int32_t result = 43;
            uint8_t dst = 27;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,cases+i,1,&dst,1,&result);
            CHECK(trap == (n < needed ? 7 : i == 2 ? 11 : i == 3 ? 3 : 0));
            CHECK(dst == (trap ? 27 : 17));
            CHECK(result == (trap ? 43 : 42));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("FIRST", str(first)).replace("CYCLE", str(cycle)).replace("INVOKE", str(frames["invoke"]))


GRID = """module grid;
struct Head { i32 count; };
struct Row { Head h; u8[3] bytes; };
struct Grid { Row[2] rows; };
Grid write(Grid g, usize row, usize col) {
    g.rows[row].bytes[col] = 41;
    g.rows[row].h.count = 1;
    return g;
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 11;
    auto blank = Row{h: Head{count: 0}, bytes: [1, 2, 3]};
    auto g = Grid{rows: [blank, blank]};
    usize r = cast<usize>(src[0]);
    usize c = cast<usize>(src[1]);
    auto copy = write(g, r, c);
    copy.rows[1-r] = copy.rows[r];
    copy.rows[r].bytes[c] = 5;
    #check(g.rows[r].h.count == 0 && g.rows[r].bytes[c] == cast<u8>(c + 1));
    dst[0] = copy.rows[r].bytes[c];
    return cast<i32>(copy.rows[1-r].bytes[c]) + copy.rows[1-r].h.count;
}
"""


def grid_budget(frames):
    # The host contributes two input bytes and one transactional output byte.
    # Independently fail the outer record array and its packed inner row.
    return """
int test_runner(void) {
    const uint8_t cases[][2] = {{0,0}, {1,2}, {2,0}, {1,3}, {0,1}};
    for (unsigned i = 0; i < 5; ++i) {
        for (size_t n = NEED-1; n <= NEED; ++n) {
            int32_t result = 19;
            uint8_t dst = 23;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,cases[i],2,&dst,1,&result);
            CHECK(trap == (n < NEED ? 7 : i == 2 || i == 3 ? 6 : 0));
            CHECK(dst == (trap ? 23 : 5));
            CHECK(result == (trap ? 19 : 42));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("NEED", str(3 + sum(frames.values())))


DISPATCH = """module dispatch;
type Op = fn(slice_mut<u8>, i32) -> i32;
struct Driver { Op call; };
i32 set_byte(slice_mut<u8> out, i32 n) {
    out[0] = 17; #check(n != 1);
    return 42;
}
i32 descend(slice_mut<u8> out, i32 n) {
    if (n == 0) { out[0] = 19; return 43; }
    Op again = descend;
    return again(out, n - 1);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 5;
    auto table = [set_byte, descend];
    usize index = cast<usize>(src[0]);
    auto driver = Driver{call: table[index]};
    table[0] = descend;
    i32 n = 256 + cast<i32>(src[1]);
    if (src[0] == 0) { n = cast<i32>(src[1]); }
    return driver.call(dst, n);
}
"""


SLOT_DISPATCH = """module dispatch;
type Op = fn(slice_mut<u8> out, i32 n) -> i32 #requires(n >= 0);
struct Driver { Op call; };
i32 set_byte(slice_mut<u8> out, i32 n) #requires(n >= 0) {
    out[0] = 17; #check(n != 1);
    return 42;
}
i32 descend(slice_mut<u8> out, i32 n) #requires(n >= 0) {
    if (n == 0) { out[0] = 19; return 43; }
    Op again = descend;
    return (*(&again))(out, n - 1);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 5;
    Op[2] table = [set_byte, descend];
    usize index = cast<usize>(src[0]);
    auto driver = Driver{call: descend};
    auto slot = &mut driver.call;
    *slot = table[index];
    table[0] = descend;
    i32 n = 256 + cast<i32>(src[1]);
    if (src[0] == 0) { n = cast<i32>(src[1]); }
    if (src[1] == 2) { n = -1; }
    return (*(&*slot))(dst, n);
}
"""


def dispatch_budget(frames, guarded=False):
    # At depth 511 the last callee fits. One deeper must trap before
    # consuming another frame. A failed call cannot publish earlier writes.
    return """
int test_runner(void) {
    const uint8_t input[][2] = {{0,0}, {0,1}, {1,254}, {1,255}, {2,0}, {0,2}};
    const int traps[] = {0,3,0,11,6,4};
    for (size_t i = 0; i < CASES; ++i) {
        size_t needed = ROOT + (i < 2 || i == 5 ? LEAF : i < 4 ? 511*RECURSE : 0);
        for (size_t n = needed-1; n <= needed; ++n) {
            int32_t result = 81;
            uint8_t dst = 99;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,input[i],2,&dst,1,&result);
            CHECK(trap == (n < needed ? 7 : traps[i]));
            CHECK(result == (trap ? 81 : i ? 43 : 42));
            CHECK(dst == (trap ? 99 : i ? 19 : 17));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("ROOT", str(frames["transform_main"]+3)).replace(
        "LEAF", str(frames["set_byte"])).replace("RECURSE", str(frames["descend"])).replace(
        "CASES", "6" if guarded else "5")


LOCAL_LOANS = """module local;
i32 plus(i32* x) {
    auto child = &*x;
    i32 n = *child;
    return *(&n) + 1;
}
void advance(mut i32* ptr, i32 step) {
    auto shared = &*ptr;
    i32 before = *shared;
    auto child = &mut *ptr;
    auto nested = &mut *child;
    *nested = before + step;
    #check(*child == *ptr);
}
i32 descend(mut i32* remaining) {
    if (*remaining == 0) { return 42; }
    *remaining = *remaining - 1;
    return descend(&mut *remaining);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 7;
    if (src[0] >= 3) {
        i32 count = 507 + cast<i32>(src[0]);
        return descend(&mut count);
    }
    i32 value = 40;
    if (src[0] == 1) { value = 2147483647; }
    auto shared = &value;
    auto alias = shared;
    i32 added = plus(&*alias);
    auto exclusive = &mut value;
    *exclusive = added;
    i32 step = 1;
    advance(exclusive, *(&mut step));
    auto final = &value;
    auto read = fn[final]() -> i32 { return *(&*final); };
    #check(src[0] != 2 && *(&value) == 42);
    dst[0] = cast<u8>(read());
    return value;
}
"""


def local_budget(frames):
    # Overflow happens in plus, before advance. The recursive path
    # reborrows the same exclusive loan through 511 checked activations.
    return """
int test_runner(void) {
    const uint8_t tags[] = {0,1,2,3,4,0};
    const int traps[] = {0,1,3,0,11,0};
    for (unsigned i = 0; i < 6; ++i) {
        size_t needed = ROOT + (tags[i] >= 3 ? RECURSE : tags[i] == 1 ? PLUS : ADVANCE);
        for (size_t n = needed - 1; n <= needed; ++n) {
            int32_t result = -5;
            uint8_t dst = 17;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,tags+i,1,&dst,1,&result);
            CHECK(trap == (n < needed ? 7 : traps[i]));
            CHECK(dst == (trap ? 17 : tags[i] == 3 ? 7 : 42));
            CHECK(result == (trap ? -5 : 42));
            CHECK(scratch[n] == 123456);
        }
    }
    uint8_t byte = 0;
    int32_t result = -5;
    CHECK(checked_run(scratch,CELLS,&byte,1,&byte,1,&result) == 7);
    CHECK(byte == 0 && result == -5);
    return 0;
}
""".replace("ROOT", str(2+frames["transform_main"])).replace(
        "RECURSE", str(511*frames["descend"])).replace("PLUS", str(frames["plus"])).replace(
        "ADVANCE", str(frames["advance"]))


PROJECTED_LOANS = """module places;
struct Head { bool ok; i16 value; };
struct Row { i32 id; u8[9] bytes; Head head; };
usize index(mut i32* calls) { *calls = *calls + 1; return 1; }
void store(mut u8* p, u8 x) {
    auto child = &mut *p;
    *child = x;
    #check(*(&*p) == x);
}
i32 update(slice_mut<Row> rows, slice<u8> src, slice_mut<u8> dst) {
    i32 calls = 0;
    auto field = &mut rows[index(&mut calls)].head.value;
    *field = *field + 1;
    #check(calls == 1 && *field == 41);
    auto ok = &mut rows[1].head.ok;
    *ok = true;
    auto last = &mut rows[1].bytes[8];
    *last = 42;
    store(&mut dst[0], *(&rows[1].bytes[8]));
    auto mode = &src[0];
    if (*mode == 1) { auto p = &mut rows[1].bytes[9]; *p = 0; }
    if (*mode == 2) { auto p = &mut view_mut(rows[1].bytes,9,9)[0]; *p = 0; }
    if (*mode == 3) { return cast<i32>(*(&view(rows[1].bytes,0,10)[1/0])); }
    if (*mode == 4) { auto p = &mut rows[1].bytes[1]; *p = *p + 1; }
    if (*mode == 5) { #check(*(&dst[0]) == 0); }
    if (*mode == 6) { auto p = &rows[18446744073709551615].head.value; return cast<i32>(*p); }
    auto write = &mut view_mut(rows[1].bytes,6,9)[1];
    *write = 31;
    auto read = &view(rows[1].bytes,7,9)[1];
    return cast<i32>(*read);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 23;
    auto row = Row{id:9,bytes:[0,255,2,3,4,5,6,7,8],head:Head{ok:false,value:40}};
    auto pair = [1,2];
    auto first = &pair[0];
    auto id = &row.id;
    #check(*first == 1 && *id == 9);
    auto rows = [row,row];
    auto answer = update(view_mut(rows,0,2),src,dst);
    #check(!rows[0].head.ok && rows[0].bytes[8] == 8 && rows[0].head.value == 40);
    #check(rows[1].head.ok && rows[1].head.value == 41 && rows[1].id == 9);
    #check(rows[1].bytes[6] == 6 && rows[1].bytes[7] == 31 && rows[1].bytes[8] == 42);
    return answer;
}
"""


RECORD_LOANS = """module records;
struct Head { i16 amount; bool ready; };
struct Row { i32 id; u8[9] bytes; Head head; };
Row snapshot(Row* p) { return *p; }
i32 clear(mut Row* p) { p.id = 0; return 1; }
i32 sum(Row saved, i32 n) { return saved.id + n; }
void increment(mut Head* head) {
    auto value = &mut (*head).amount;
    *value = *value + 1;
    head.ready = true;
}
i32 update(mut Row* p, slice_mut<u8> dst, u8 mode) {
    auto saved = snapshot(&*p);
    auto copy = *p;
    auto head = &mut p.head;
    increment(head);
    auto last = &mut (*p).bytes[8];
    *last = 42;
    auto middle = view_mut(p.bytes,6,9);
    middle[1] = 31;
    auto shared = &*p;
    auto read = fn[shared]() -> i16 { return shared.head.amount; };
    #check(read() == 41 && p.head.ready);
    #check(!saved.head.ready && copy.head.amount == 40 && copy.bytes[8] == 8);
    auto current = *p;
    *p = saved;
    #check(!p.head.ready && (*p).bytes[7] == 7 && p.bytes[8] == 8);
    *p = current;
    dst[0] = p.bytes[8];
    if (mode == 1) { auto bad = &mut p.bytes[9]; *bad = 0; }
    if (mode == 2) { p.bytes[1] = p.bytes[1] + 1; }
    if (mode == 3) { #check(!(*p).head.ready); }
    if (mode == 4) { return p.id/0; }
    if (mode == 5) { return cast<i32>(view(p.bytes,2,1)[1/0]); }
    return p.id + cast<i32>((*p).head.amount);
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 23;
    auto row = Row{id:1,bytes:[0,255,2,3,4,5,6,7,8],head:Head{amount:40,ready:false}};
    auto local = &mut row;
    #check(sum(*local,clear(&mut *local)) == 2 && local.id == 0);
    local.id = 9;
    auto rows = [row,row];
    auto right = &mut rows[1];
    (*right).id = 1;
    auto resultValue = update(&mut *right,dst,src[0]);
    #check(row.id == 9 && rows[0].id == 9 && rows[0].head.amount == 40);
    #check(rows[1].id == 1 && rows[1].head.ready && rows[1].head.amount == 41);
    #check(rows[1].bytes[6] == 6 && rows[1].bytes[7] == 31 && rows[1].bytes[8] == 42);
    return resultValue;
}
"""


# The first operation survives replacement of the borrowed slot. Both
# alternatives are called after crossing equivalent signature aliases,
# one by success propagation and the other after repacking the error.
TAGGED_SLOTS = """module slots;
type Op=fn(i32 n)->i32 #requires(n>0);
type Alias=fn(i32 x)->i32 #requires(x>0);
type Choice=Result<Op,Op>;
struct Box {i32 head; Option<Op> next; u8[9] tail;};
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
Choice take(mut Option<Op>* p) {
    match (*p) {
        Some(f)=>{*p=None;return Ok(f);}
        None=>{return Err(dec);}
    }
}
Result<i32,Alias> run(Result<fn(i32 v)->i32 #requires(v>0),Alias> op,i32 n){
    return Ok(op?(n));
}
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=17;
    auto box=Box{head:7,next:Some(inc),tail:[1,2,3,4,5,6,7,8,9]};
    auto first=take(&mut box.next);
    auto stale=*(&box.next);
    auto empty=take(&mut box.next);
    box.next=Some(dec);
    match(stale){Some(f)=>{return -1;}None=>{}}
    match(run(first,41)){
        Ok(n)=>{dst[0]=cast<u8>(n);}
        Err(f)=>{return -2;}
    }
    #check(box.head==7 && box.tail[8]==9);
    if (src[0]==1){auto x=run(first,0);}
    match(run(empty,0)){
        Ok(n)=>{return -3;}
        Err(f)=>{
            if (src[0]==2){return f(0);}
            if (src[0]==3){return f(43)/0;}
            if (src[0]==4){return cast<i32>(box.tail[9]);}
            return f(43);
        }
    }
}
"""


def tagged_slot_budget(frames):
    # run invokes inc before any trap cases can replace the staged result.
    peak = max(frames["take"], frames["run"] + frames["inc"], frames["dec"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,4,4,2,6))


MATRIX_TRANSFORM = MATRIX_ALIASES.replace("i32 main(){return run(0);}", """
i32 transform_main(slice<u8> src,slice_mut<u8> dst){
    dst[0]=17;
    i32 n=run(src[0]);
    dst[0]=cast<u8>(n);
    return n;
}
""")


def matrix_alias_budget(frames):
    # edit and read both invoke inc before any trapping branch.
    peak = max(n + (frames["inc"] if fn in ("edit", "read") else 0)
               for fn, n in frames.items() if fn not in ("run", "transform_main"))
    return loan_runner(2 + frames["transform_main"] + frames["run"] + peak, (0,6,6,3,4))


# An async signature can name an absent branch. The program contains
# no async implementation and never converts a payload into a task.
INACTIVE_SLOTS = """module passive;
type Work=async fn(i32)->i32;
type Answer=Result<i32,Work>;
struct Pending {i32 before; Option<Work> task; i32 after;};
Result<u8,async fn(i32)->i32> narrow(Answer* p) {
    return Ok(cast<u8>((*p)?));
}
i32 recover(Result<Work,i32> r) {
    match(r) {
        Ok(noTask)=>{return -1;}
        Err(code)=>{return code;}
    }
}
type Done=void;
Done reset(mut Option<Work>* p) { *p=None; }
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=17;
    auto state=Pending{before:1,task:None,after:2};
    reset(&mut state.task);
    Option<async fn(i32)->i32> copy=*(&state.task);
    match(copy) {
        Some(noTask)=>{return -1;}
        None=>{#check(state.before==1 && state.after==2);}
    }
    Answer reply=Ok(42);
    match(narrow(&reply)) {
        Ok(n)=>{dst[0]=n;}
        Err(noTask)=>{return -2;}
    }
    if (src[0]==1) { reply=Ok(256);auto ignored=narrow(&reply); }
    if (src[0]==2) { #check(false); }
    if (src[0]==3) { return cast<i32>(src[1]); }
    return recover(Err(42));
}
"""


def inactive_slot_budget(frames):
    # The slot for each pattern is charged even in an unreachable arm.
    peak = max(frames["reset"], frames["narrow"], frames["recover"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,9,3,6))


ROW_LOANS = """module rows;
type Row=u8[9];
type Table=Row[2];
type Cube=Table[2];
struct Box { i32 before; Table data; i32 after; };
usize column(mut Table* t) {
    (*t)[1][8]=42;
    return 8;
}
void update(slice_mut<Row> rows) {
    auto saved=rows[1];
    rows[1]=rows[0];
    auto tail=view_mut(rows[1],7,9);
    tail[1]=42;
    #check(saved[8]==8 && rows[1][7]==17 && rows[0][8]==18);
}
Result<u8,Table> read(Result<Table,Table>* p) {
    auto table=(*p)?;
    return Ok(table[1][8]);
}
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=17;
    Table data=[[10,255,12,13,14,15,16,17,18],[0,1,2,3,4,5,6,7,8]];
    auto box=Box{before:1,data:data,after:2};
    auto p=&mut box.data;
    auto saved=*p;
    update(view_mut(*p,0,2));
    auto row=&mut (*p)[1];
    auto byte=&mut (*row)[7];
    *byte=41;
    #check((*p).len==2 && (*p)[1].len==9 && (*p)[1][7]==41);
    #check(box.data[1][8]==42 && box.before==1 && box.after==2);
    #check(saved[1][8]==8 && data[1][7]==7);
    Cube cube=[data,box.data];
    auto grid=&mut cube;
    auto child=&mut (*grid)[0];
    auto copy=*(&*child);
    (*child)[1]=(*child)[0];
    #check((*grid)[0][1][8]==18 && (*grid)[1][1][8]==42);
    (*grid)[0]=(*grid)[1];
    #check(copy[1][8]==8 && (*grid)[0][1][7]==41);
    #check((*(&data))[1][column(&mut data)]==42);
    Result<Table,Table> r=Err(data);
    match(read(&r)) { Err(err)=>{#check(err[1][8]==42);} Ok(v)=>{#check(false);} }
    r=Ok(box.data);
    match(read(&r)) { Err(err)=>{#check(false);} Ok(n)=>{dst[0]=n;} }
    auto live=&mut cube;
    if (src[0]==1) { (*live)[2][1/0][0]=1/0; }
    if (src[0]==2) { (*live)[0][2][1/0]=0; }
    if (src[0]==3) { (*live)[0][0][9]=1/0; }
    if (src[0]==4) { (*live)[0][0][1]=(*live)[0][0][1]+1; }
    if (src[0]==5) { #check((*live)[1][0][8]==42); }
    if (src[0]==6) { return cast<i32>(view((*live)[0][0],0,10)[1/0]); }
    if (src[0]==7) { return 1/0; }
    return cast<i32>((*live)[0][1][8]);
}
"""


def row_loan_budget(frames):
    # Physical storage rounds each packed row up to two words. Checked
    # scratch includes every logical byte, including the inactive arm.
    peak = max(frames["column"], frames["update"], frames["read"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,6,6,1,3,6,2))


TAG_LOANS = """module tagged;
struct Row { i32 id; u8[9] bytes; };
enum Fault { Missing, Closed };
type Data=Option<Row>;
type Reply=Result<Data,Fault>;
type Write=mut Reply*;
struct Box { Reply reply; i32 guard; };
i32 clear(Write p) { *p=Err(Fault.Closed); return 1; }
i32 previous(Reply before, i32 delta) {
    match(before) {
        Ok(maybe)=>{match(maybe){ Some(row)=>{return row.id+delta;} None=>{return 0;} }}
        Err(reason)=>{return -1;}
    }
}
Result<u8,Fault> extract(mut Result<Option<Row>,Fault>* p) {
    auto item=(*p)?;
    *p=Err(Fault.Missing);
    match(item) {
        Some(row)=>{return Ok(row.bytes[8]);}
        None=>{return Err(Fault.Closed);}
    }
}
i32 consume(mut Option<Row>* p) {
    match(*p) {
        Some(row)=>{*p=None;return row.id;}
        None=>{return -1;}
    }
}
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=17;
    auto row=Row{id:41,bytes:[0,255,2,3,4,5,6,7,42]};
    auto box=Box{reply:Ok(Some(row)),guard:27};
    auto boxes=[box,box];
    auto root=&mut boxes[1];
    auto slot=&mut root.reply;
    auto saved=*(&*slot);
    #check(previous(*slot,clear(&mut *slot))==42);
    match(extract(&mut *slot)) {
        Ok(n)=>{#check(false);}
        Err(e)=>{#check(e==Fault.Closed);}
    }
    *slot=Ok(None);
    match(extract(&mut *slot)) {
        Ok(n)=>{#check(false);}
        Err(e)=>{#check(e==Fault.Closed);}
    }
    *slot=saved;
    auto shared=&*slot;
    auto read=fn[shared]()->Reply{return *shared;};
    auto copy=read();
    match(extract(&mut *slot)) {
        Ok(n)=>{dst[0]=n;}
        Err(e)=>{#check(false);}
    }
    match(*slot) {
        Ok(x)=>{#check(false);}
        Err(e)=>{#check(e==Fault.Missing);}
    }
    #check(root.guard==27 && previous(copy,1)==42 && previous(boxes[0].reply,1)==42);
    Data option=Some(row);
    auto named=&mut option;
    #check(consume(&mut *named)==41 && consume(&mut *named)==-1);
    *named=Some(row);
    match(*(&mut option)) { Some(x)=>{#check(x.id==41);} None=>{#check(false);} }
    Result<u8,Row> big=Err(row);
    auto other=&mut big;
    match(*other) {
        Ok(n)=>{#check(false);}
        Err(y)=>{*other=Ok(0);#check(y.id==41 && y.bytes[8]==42);}
    }
    if (src[0]==1) { auto q=&mut boxes[2].reply; *q=Err(Fault.Missing); }
    if (src[0]==2) { *other=Ok(row.bytes[1]+1); }
    if (src[0]==3) { #check(previous(copy,1)==0); }
    if (src[0]==4) { *other=Ok(1/0); }
    return cast<i32>(dst[0]);
}
"""


def tag_loan_budget(frames):
    # All helpers run before selecting a trap. extract reserves a
    # complete narrower result on the early propagation path.
    peak = max(frames[name] for name in ("clear", "previous", "extract", "consume", "<lambda>"))
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2))


ARRAY_LOANS = """module immediate;
struct Row { i32 x; u8[9] data; };
usize next(mut i32* calls) { *calls=*calls+1; return 1; }
usize change(mut Row* row) { row.data[8]=42; return 8; }
i32 old(Row before, mut Row* target) { target.x=0; return before.x; }
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0]=13;
    auto row=Row{x:41,data:[0,255,2,3,4,5,6,7,8]};
    auto rows=[row,row];
    i32 calls=0;
    auto copy=*(&rows[next(&mut calls)]);
    #check((*(&mut rows[next(&mut calls)])).x==41 && calls==2);
    #check((&rows[next(&mut calls)]).data[8]==8 && calls==3);
    #check(old(*(&row),&mut row)==41 && row.x==0);
    #check((*(&row)).data[change(&mut row)]==42);
    row.data[8]=7;
    #check((&row).data[change(&mut row)]==42);
    #check((*(&row.data)).len==9 && (*(&mut row.data))[8]==42);
    auto table=&mut rows;
    auto snapshot=*table;
    auto item=&mut (*table)[1];
    auto raw=&mut item.data;
    auto bytes=&mut *raw;
    auto saved=*(&*bytes);
    *bytes=[0,255,2,3,4,5,6,7,42];
    auto end=view_mut(*bytes,7,9);
    end[0]=40;
    auto last=&mut (*bytes)[8];
    *last=*last-1;
    #check((*bytes).len==9 && saved[8]==8 && (*bytes)[7]==40);
    (*bytes)[8]=(*bytes)[8]+1;
    #check((*table)[0].data[8]==8 && (*table)[1].data[8]==42);
    auto checkrows=*(&rows);
    #check(copy.data[8]==8 && snapshot[1].data[8]==8);
    #check((*(&checkrows))[1].data[7]==40);
    auto field=&mut rows[1].data;
    dst[0]=(*field)[8];
    if (src[0]==1) { return cast<i32>((*field)[9]); }
    if (src[0]==2) { (*field)[1]=(*field)[1]+1; }
    if (src[0]==3) { #check((*field)[8]==0); }
    if (src[0]==4) { return rows[0].x/0; }
    if (src[0]==5) { return cast<i32>((*(&rows[2])).data[1/0]); }
    if (src[0]==6) { return cast<i32>(view(*field,3,2)[1/0]); }
    return cast<i32>((*field)[8]);
}
"""


# One byte beyond the short array length encoding. Loan types in a
# function signature and in a capture must preserve the complete size.
WIDE_LOANS = """module wide;
type Bytes=u8[257];
type Read=Bytes*;
type Write=mut Bytes*;
u8 last(Read p){return (*p)[256];}
void set(Write p,u8 n){(*p)[256]=n;}
i32 main(){
    Bytes data=[VALUES];
    auto p=&mut data;
    auto old=*p;
    set(&mut *p,42);
    auto shared=&*p;
    auto get=fn[shared]()->u8{return (*shared)[256];};
    #check(old[256]==0 && (*p).len==257 && get()==42);
    return cast<i32>(last(&*p));
}
""".replace("VALUES", ",".join(["0"] * 257))


def array_loan_budget(frames):
    # All three helpers run to completion before selecting a trap.
    peak = max(frames["next"], frames["change"], frames["old"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2,6,6))


def projected_budget(frames):
    # index and store run before all mode-specific traps. The check
    # includes the input and staged output, each one byte long.
    needed = 2 + frames["transform_main"] + frames["update"] + max(frames["index"], frames["store"])
    return loan_runner(needed, (0,6,6,6,1,3,6))


def record_budget(frames):
    # Whole-record snapshots and the helper's argument copies count at
    # logical width even though the native byte field takes two words.
    nested = max(frames["snapshot"], frames["increment"], frames["<lambda>"])
    peak = max(frames["clear"], frames["sum"], frames["update"] + nested)
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2,6))


def loan_runner(needed, traps):
    return """
int test_runner(void) {
    const int traps[] = {TRAPS};
    for (uint8_t mode = 0; mode < sizeof traps / sizeof *traps; ++mode) {
        for (size_t n = NEEDED - 1; n <= NEEDED; ++n) {
            uint8_t input = mode;
            uint8_t output[3] = {9,10,11};
            int32_t result[3] = {-1,-2,-3};
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,&input,1,output+1,1,result+1);
            CHECK(trap == (n == NEEDED ? traps[mode] : 7));
            CHECK(input == mode && scratch[n] == 123456);
            CHECK(output[0] == 9 && output[1] == (trap ? 10 : 42) && output[2] == 11);
            CHECK(result[0] == -1 && result[1] == (trap ? -2 : 42) && result[2] == -3);
        }
    }
    return 0;
}
""".replace("NEEDED", str(needed)).replace("TRAPS", ",".join(map(str, traps)))


SCALAR_LOANS = """module mixed;
enum State { Idle, Ready };
i32 reset(i32 old, mut i32* target) { *target = 0; return old; }
void publish(mut bool* flag, mut State* state) {
    auto ok = &mut *flag;
    *ok = true;
    auto prior = &*state;
    #check(*prior == State.Idle);
    *state = State.Ready;
}
i32 main() {
    bool ok = false;
    State status = State.Idle;
    publish(&mut ok, &mut status);
    auto valid = &ok;
    auto ready = &status;
    #check(*valid && *ready == State.Ready);
    #check(*(&ok) && *(&mut status) == State.Ready);
    i32 old = 41;
    #check(reset(*(&((old))), &mut old) == 41 && old == 0);
    i32 value = 41;
    auto p = &value;
    auto q = &*p;
    return *q + 1;
}
"""


# The fixed callback is checked against its complete frame type.
# Public ABI 2 supplies the actual bytes through borrowed views.
def frame_windows(size):
    readers = array_tests.WIDE_READERS.replace("u8[16384]", f"u8[{size}]")
    return readers + f"""
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {{
    auto codec=reader();
    auto high=view(src,{size//2},{size});
    dst[{size//2}]=codec.window(high,0);
    usize index={size//2-1};
    if (src[0]==1) {{ index={size//2}; }}
    dst[{size-1}]=codec.window(high,index);
    return cast<i32>(dst[{size-1}]);
}}
"""


def frame_budget(frames, size):
    need = 2*size + frames["transform_main"] + max(frames["reader"], frames["window"])
    return f"""
enum {{ SIZE={size}, NEED={need} }};
static uint8_t input[SIZE], guarded[SIZE+2];
int test_runner(void) {{
    input[SIZE/2]=41; input[SIZE-1]=42;
    for (uint8_t mode=0; mode<2; ++mode) {{
        input[0]=mode;
        for (size_t n=NEED-1; n<=NEED; ++n) {{
            guarded[0]=3; guarded[SIZE/2+1]=7; guarded[SIZE]=9; guarded[SIZE+1]=5;
            scratch[n]=87;
            int32_t result=-1;
            int trap=checked_run(scratch,n,input,SIZE,guarded+1,SIZE,&result);
            CHECK(trap==(n<NEED ? 7 : mode ? 6 : 0));
            CHECK(scratch[n]==87 && guarded[0]==3 && guarded[SIZE+1]==5);
            CHECK(input[0]==mode && input[SIZE/2]==41 && input[SIZE-1]==42);
            CHECK(guarded[SIZE/2+1]==(trap ? 7 : 41) && guarded[SIZE]==(trap ? 9 : 42));
            CHECK(result==(trap ? -1 : 42));
        }}
    }}
    return 0;
}}
"""


CALLBACK_TABLE = CALLBACK_ROW_TYPES + """
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=17;
    Left row=[Some(dec),None];
    auto p=&mut row;
    Right before=*p;
    fill(view_mut(*p,0,2));
    Relay send=echo;
    Right copy=send(row);
    #check(apply(before[1],1)== -1 && apply(copy[0],43)==42);
    dst[0]=cast<u8>(apply(copy[1],41));
    if (src[0]==1) {return apply(row[1],0);}
    if (src[0]==2) {return apply(row[2],1/0);}
    if (src[0]==3) {#check(false);}
    if (src[0]==4) {return apply(row[0],0);}
    return cast<i32>(dst[0]);
}
"""


def callback_table_budget(frames):
    peak = max(frames["fill"], frames["echo"], frames["apply"] + max(frames["inc"], frames["dec"]))
    return loan_runner(2 + frames["transform_main"] + peak, (0,4,6,3,4))


INBOX_LOANS = INBOX_TYPES + """
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=13;
    Inbox box=Inbox{head:7,grid:[Ok([Some(make(9)),None]),Err(17)],tail:19};
    auto p=&mut box.grid;
    Grid before=*p;
    fill(view_mut(*p,0,2));
    auto q=&mut (*p)[0];
    *q=Err(3);
    #check(read(before[0])==1 && read(before[1])== -17);
    #check(box.head==7 && box.tail==19 && read(box.grid[0])== -3);
    dst[0]=cast<u8>(read(box.grid[1]));
    if (src[0]==1) { box.grid[2]=Err(1/0); }
    if (src[0]==2) { box.grid[1]=Err(dst[0]+255); }
    if (src[0]==3) { #check(false); }
    if (src[0]==4) { box.grid[1]=Err(1/0); }
    return cast<i32>(dst[0]);
}
"""


READING_LOANS = READING_TYPES + """
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=13;
    Batch b=Batch{head:7,entries:[Err(make(17)),Ok(None)],tail:19};
    auto root=&mut b.entries;
    Log before=*root;
    fill(view_mut(*root,0,2));
    auto q=&mut (*root)[0];
    *q=Ok(Some(make(3)));
    #check(read(before[0])== -17 && read(before[1])==1);
    #check(b.head==7 && b.tail==19 && read(b.entries[0])==3);
    dst[0]=cast<u8>(read(b.entries[1]));
    if (src[0]==1) { b.entries[2]=Err(make(1/0)); }
    if (src[0]==2) { b.entries[1]=Err(make(dst[0]+255)); }
    if (src[0]==3) { #check(false); }
    if (src[0]==4) { b.entries[1]=Err(make(1/0)); }
    return cast<i32>(dst[0]);
}
"""


def reading_budget(frames):
    # Charge ten logical cells per record and every discriminant.
    # An Inbox row holds two complete slots plus its own discriminant.
    # fill calls make before the selected trap, including for None.
    peak = max(frames["read"], frames["fill"] + frames["make"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2))


PACKET_LOANS = PACKET_TYPES + """
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    dst[0]=13;
    Batch b=Batch{head:7,entries:[Err([2,17]),Ok(None)],tail:19};
    auto row=&mut b.entries;
    Table before=*row;
    fill(view_mut(*row,0,2));
    auto q=&mut (*row)[0];
    *q=Ok(Some([8,7,6,5,4,3,2,1,3]));
    #check(value(before[0])==17 && value(before[1])==1);
    #check(b.head==7 && b.tail==19 && value(b.entries[0])==3);
    dst[0]=cast<u8>(value(b.entries[1]));
    if (src[0]==1) { b.entries[2]=Err([1,1/0]); }
    if (src[0]==2) { b.entries[1]=Ok(Some([0,1,2,3,4,5,6,7,dst[0]+255])); }
    if (src[0]==3) { #check(false); }
    if (src[0]==4) { b.entries[1]=Err([1,1/0]); }
    return cast<i32>(dst[0]);
}
"""


def packet_loan_budget(frames):
    # The nine-byte payload packs into two native words. Each slot
    # still costs nine logical cells and two discriminants.
    peak = max(frames["value"], frames["fill"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2))


TAG_ROWS = """module batches;
type Step=Result<Option<u8>,u8>;
type Pair=Step[2];
type Values=slice<Result<Option<u8>,u8>>;
struct Block { u8 before; Pair row; u8 after; };
u8 lookup(Values row,usize i) {
    match(row[i]) {
        Ok(item)=>{match(item){Some(x)=>{return x;}None=>{return 1;}}}
        Err(e)=>{return e;}
    }
}
void update(slice_mut<Step> row){row[1]=Ok(Some(42));}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0]=13;
    Block block=Block{before:11,row:[Err(17),Ok(None)],after:19};
    auto row=&mut block.row;
    Pair copy=*row;
    update(view_mut(*row,0,2));
    #check(lookup(view(copy,0,2),1)==1 && lookup(view(*row,0,2),1)==42);
    auto ptr=&mut (*row)[0];
    *ptr=Ok(Some(41));
    #check(block.before==11 && block.after==19 && lookup(view(copy,0,2),0)==17);
    dst[0]=lookup(view(block.row,0,2),1);
    if(src[0]==1) { dst[0]=lookup(view(block.row,0,2),2); }
    if(src[0]==2) { block.row[1]=Ok(Some(dst[0]+255)); }
    if(src[0]==3) { #check(false); }
    if(src[0]==4) { block.row[1]=Err(1/0); }
    return cast<i32>(dst[0]);
}
"""

def tag_row_budget(frames):
    # Both helpers run before any selected fault. Each slot costs
    # three logical cells even when its active member uses fewer.
    peak = max(frames["update"], frames["lookup"])
    return loan_runner(2 + frames["transform_main"] + peak, (0,6,1,3,2))


TAGGED_ARRAYS = """module parray;
struct Head { i32 count; };
struct Row { Head head; u8[3] bytes; };
struct Packet { Option<Row[2]> rows; };
type Error = u8[3];
type Wide = Result<Packet,Error>;
type Small = Result<i32,Error>;
Wide read(u8 key) #ensures(key != 5) {
    if (key == 1) { return Err([3, 4, 7]); }
    if (key == 2) { return Ok(Packet{rows: None}); }
    auto row = Row{head: Head{count: 40}, bytes: [1, 2, 3]};
    return Ok(Packet{rows: Some([row, row])});
}
Small reduce(u8 key) {
    auto packet = read(key)?;
    match (packet.rows) {
        Some(rows) => {
            rows[0].head.count = 11;
            rows[1].bytes[1] = 13;
        }
        None => { return Ok(-13); }
    }
    match (packet.rows) {
        Some(rows) => {
            usize i = 1;
            if (key == 3) { i = 2; }
            return Ok(rows[0].head.count + cast<i32>(rows[i].bytes[1]));
        }
        None => { return Ok(-14); }
    }
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 17;
    auto value = reduce(src[0]);
    match (value) {
        Ok(n) => { return n; }
        Err(bytes) => { dst[0] = bytes[1]; return -cast<i32>(bytes[2]); }
    }
}
"""


def tagged_array_budget(frames):
    # The wide tag contains two records with packed byte arrays. On
    # failure, ? forwards a short byte-array error into a narrower tag.
    return """
int test_runner(void) {
    const uint8_t cases[] = {0, 1, 2, 3, 5, 0};
    const int traps[] = {0, 0, 0, 6, 5, 0};
    const int values[] = {42, -7, -13, 0, 0, 42};
    for (unsigned i = 0; i < 6; ++i) {
        for (size_t n = NEED-1; n <= NEED; ++n) {
            int32_t result = 83;
            uint8_t out = 23;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,cases+i,1,&out,1,&result);
            CHECK(trap == (n < NEED ? 7 : traps[i]));
            CHECK(result == (trap ? 83 : values[i]));
            CHECK(out == (trap ? 23 : i == 1 ? 4 : 17));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("NEED", str(2 + sum(frames.values())))


TAGGED_TABLE = """module tagtable;
type Op = fn(i32) -> i32;
i32 inc(i32 n) { return n + 1; }
i32 twice(i32 n) { return n * 2; }
i32 main() {
    Option<Op[2]> table = Some([inc, twice]);
    match (table) {
        Some(ops) => { ops[1] = inc; }
        None => { return 1; }
    }
    match (table) {
        Some(ops) => { return ops[1](21); }
        None => { return 2; }
    }
}
"""


NESTED_TAGS = """module tagged;
struct Item { i32 n; Option<i32> extra; };
type Read = Result<i32,Option<i32>>;
type Lookup = Result<Option<Item>,Option<i32>>;
Read read(u8 tag) {
    if (tag == 1 || tag == 5) { return Err(Some(17)); }
    if (tag == 2) { return Err(None); }
    return Ok(40);
}
Lookup find(u8 tag) #ensures(tag != 5) {
    i32 n = read(tag)?;
    if (tag == 3) { return Ok(None); }
    if (tag == 4) { return Ok(Some(Item{n: n, extra: None})); }
    return Ok(Some(Item{n: n, extra: Some(2)}));
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 11;
    auto saved = find(src[0]);
    match (saved) {
        Ok(hit) => {
            match (hit) {
                Some(item) => { item.n = 1; item.extra = None; }
                None => { return -19; }
            }
        }
        Err(reason) => {
            match (reason) {
                Some(code) => { return -code; }
                None => { return -18; }
            }
        }
    }
    match (saved) {
        Ok(hit) => {
            match (hit) {
                Some(item) => {
                    match (item.extra) {
                        Some(n) => { return item.n + n; }
                        None => { return item.n; }
                    }
                }
                None => { return -20; }
            }
        }
        Err(reason) => { return -21; }
    }
}
"""


def nested_budget(frames):
    # The propagated error is shorter than the success layout. Case 5
    # traps in the outgoing postcondition before the caller can publish.
    return """
int test_runner(void) {
    int expected[] = {42, -17, -18, -19, 40, 0};
    for (uint8_t tag = 0; tag < 6; ++tag) {
        for (size_t n = NEED-1; n <= NEED; ++n) {
            int32_t value = 83;
            uint8_t out = 17;
            scratch[n] = 123456;
            int trap = checked_run(scratch,n,&tag,1,&out,1,&value);
            CHECK(trap == (n < NEED ? 7 : tag == 5 ? 5 : 0));
            CHECK(value == (trap ? 83 : expected[tag]));
            CHECK(out == (trap ? 17 : 11));
            CHECK(scratch[n] == 123456);
        }
    }
    return 0;
}
""".replace("NEED", str(2 + sum(frames.values())))


def example_budget(frames, *, transport=None):
    # The deepest path in each example is selected by its own checks.
    if transport=="server":
        calls = ("main", "server_lifetime", "serve", "next_peer", "ready_with", "poll", "wait")
    elif transport=="udp":
        calls = ("main", "datagram_lifetime", "with_datagrams", "after_close")
    elif "find" in frames:
        calls = ("main", "find", "insertion_index", "lower_bound")
    elif "server_lifetime" in frames and transport is None:
        paths = [("server_lifetime", "serve", "next_peer", "ready_with", "poll", "wait"),
                 ("lifetime", "with_connection", "accept_connected", "next_peer", "ready_with", "poll", "wait"),
                 ("file_lifetime", "read_file", "fill", "ready_with", "poll", "wait")]
        calls = ("main",) + max(paths, key=lambda path: sum(frames[name] for name in path))
    elif "file_lifetime" in frames and transport!="tcp":
        calls = ("main", "file_lifetime", "read_file", "fill", "ready_with", "poll", "wait")
    elif "with_connection" in frames:
        calls = ("main", "lifetime", "with_connection", "accept_connected", "next_peer",
                 "ready_with", "poll", "wait")
    elif "text_header" in frames:
        calls = ("main", "text_header", "parse_header", "finish")
    elif "append" in frames:
        calls = ("main", "append")
    else:
        calls = ("main", "increase")
    return """
int test_runner(void) {
    CHECK(check(NULL,0,NEED-1,7,0));
    CHECK(check(NULL,0,NEED,0,0));
    return 0;
}
""".replace("NEED", str(sum(frames[name] for name in calls)))


PROPAGATION = """module propagation;
struct Tiny { i32 n; };
struct Wide { i32 a; i32 b; i32 c; };
struct Problem { i32 code; u8 line; };
Result<Tiny,Problem> read_one(u8 tag,slice_mut<u8> dst) #ensures(tag!=5) {
    dst[0]=dst[0]+1;
    if(tag==1 || tag==4){return Err(Problem{code:20,line:2});}
    return Ok(Tiny{n:17});
}
Result<Wide,Problem> expand(u8 tag,slice_mut<u8> dst) #ensures(tag!=4) {
    Tiny item=read_one(tag,dst)?;
    dst[0]=dst[0]+1;
    Wide w=Wide{a:item.n,b:20,c:5};
    if(tag==6){w.c=2147483647;}
    w.c=w.c+1;
    if(tag==2){return Err(Problem{code:30,line:3});}
    return Ok(w);
}
Result<i32,Problem> project(u8 tag,slice_mut<u8> dst) {
    Wide w=expand(tag,dst)?;
    dst[0]=dst[0]+1;
    return Ok(w.a+w.b+w.c);
}
Option<Wide> optional(u8 tag) {
    if(tag==7 || tag==8){return None;}
    return Some(Wide{a:4,b:8,c:16});
}
Option<Tiny> narrow(u8 tag) #ensures(tag!=8) {
    return Some(Tiny{n:optional(tag)?.b});
}
Tiny change(Tiny t){t.n=t.n+1;return t;}
i32 transform_main(slice<u8> src,slice_mut<u8> dst) {
    u8 tag=src[0];
    dst[0]=10;
    if(tag>=7){
        match(narrow(tag)){
            Some(v)=>{return change(v).n+v.n;}
            None=>{return -1;}
        }
    }
    auto saved=project(tag,dst);
    match(saved){
        Ok(v)=>{return v;}
        Err(error)=>{error.code=0;}
    }
    match(saved){
        Ok(v)=>{return -2;}
        Err(error)=>{return error.code+cast<i32>(error.line);}
    }
}
"""


def propagation_budget(frames):
    # The Err payload is wider than the success value in read_one and
    # narrower in expand. Early returns must still check #ensures.
    result = 2 + sum(frames[k] for k in ("transform_main", "project", "expand", "read_one"))
    option = 2 + sum(frames[k] for k in ("transform_main", "narrow", "optional"))
    return """
int test_runner(void) {
    const int traps[]={0,0,0,0,5,5,1,0,5,0};
    const int answers[]={43,22,33,43,0,0,0,-1,0,17};
    const int writes[]={13,11,12,13,0,0,0,10,0,10};
    for(uint8_t tag=0;tag<10;++tag){
        for(unsigned step=0;step<3;++step){
            size_t exact=tag<7 ? RESULT_CELLS : OPTION_CELLS;
            size_t limit=step==2 ? CELLS-1 : exact-1+step;
            int32_t result=84;
            uint8_t dst=75;
            scratch[limit]=123456;
            int trap=checked_run(scratch,limit,&tag,1,&dst,1,&result);
            CHECK(trap==(step ? traps[tag] : 7));
            CHECK(result==(trap ? 84 : answers[tag]));
            CHECK(dst==(trap ? 75 : writes[tag]));
            CHECK(scratch[limit]==123456);
        }
    }
    return 0;
}
""".replace("RESULT_CELLS", str(result)).replace("OPTION_CELLS", str(option))


def gunzip_budget(frames):
    # Exhaust the final checksum helper after the decoder has written
    # every byte. Compare the trap with a normal negative return after
    # the same writes. Only the trap rolls back the host destination.
    path = ("transform_main", "gunzip", "verify", "crc32", "exclusive_or", "combine_nibbles")
    raw = b"abc" * 128
    wire = compression.encoded(raw)
    assert wire[10] & 7 == 3
    exact = len(wire) + len(raw) + sum(frames[k] for k in path)
    # Reuse the existing corruption, truncation, invalid distance and
    # short-buffer corpus. A negative result leaves the interior unspecified.
    rejects = []
    for packet in compression.invalid():
        reason, capacity, length = struct.unpack_from("<BHH", packet)
        data = packet[9:]
        assert length == 0 and 0 < reason <= len(compression.ERRORS) and capacity <= 512 and len(data) <= 64
        result = -2 if compression.ERRORS[reason-1] == "OutputTooSmall" else -1
        payload = ",".join(map(str, data)) or "0"
        rejects.append("{%d,%d,%d,{%s}}" % (result, capacity, len(data), payload))
    return """
int test_runner(void) {
    static const struct {
        int32_t result;
        size_t capacity, n;
        uint8_t wire[64];
    } bad[]={REJECTS};
    static const uint8_t stored[]={STORED};
    uint8_t data[]={WIRE};
    uint8_t out[386];
    for(unsigned step=0;step<4;++step){
        size_t limit=EXACT-(step==0);
        for(unsigned i=0;i<386;++i) out[i]=75;
        int32_t result=84;
        scratch[limit]=123456;
        if(step==2 || step==3) data[sizeof(data)-8]^=1;
        int trap=checked_run(scratch,limit,data,sizeof(data),out+1,384,&result);
        CHECK(trap==(step ? 0 : 7));
        CHECK(result==(!step ? 84 : step==2 ? -1 : 384));
        for(unsigned i=0;i<384;++i) CHECK(out[i+1]==(step ? 'a'+i%3 : 75));
        CHECK(out[0]==75 && out[385]==75 && scratch[limit]==123456);
    }
    for(unsigned i=0;i<386;++i) out[i]=75;
    int32_t result=84;
    CHECK(!checked_run(scratch,CELLS,stored,sizeof(stored),out+1,384,&result));
    CHECK(result==384 && out[0]==75 && out[385]==75);
    for(unsigned i=0;i<384;++i) CHECK(out[i+1]=='a'+i%3);
    for(unsigned i=0;i<sizeof(bad)/sizeof(bad[0]);++i) {
        uint8_t output[514];
        for(unsigned j=0;j<514;++j) output[j]=75;
        result=84;
        size_t m=bad[i].capacity;
        CHECK(!checked_run(scratch,CELLS,bad[i].wire,bad[i].n,output+1,m,&result));
        CHECK(result==bad[i].result && output[0]==75 && output[m+1]==75);
    }
    return 0;
}
""".replace("WIRE", ",".join(map(str, wire))).replace("EXACT", str(exact)).replace(
        "STORED", ",".join(map(str, compression.encoded(raw, 0)))).replace("REJECTS", ",".join(rejects))


def checksum_source():
    # Compile the actual helpers and both 256-element tables, stopping
    # before the DEFLATE parser's record payloads and propagation.
    source = (ROOT/"std/compress.c100").read_text()
    first = source.index("#pure #terminates\nu32 little(")
    last = source.index("\n}", source.index("u32 crc32(", first)) + 2
    return "module checksum;\n" + source[first:last] + """
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    u32 crc=crc32(src);
    dst[0]=cast<u8>(crc%256);
    return cast<i32>(crc/256);
}
"""


def checksum_budget(frames):
    need = 10 + sum(frames[key] for key in ("transform_main", "crc32", "exclusive_or", "combine_nibbles"))
    # CRC-32("123456789") is 0xcbf43926. Empty input has checksum zero.
    return """
int test_runner(void) {
    const uint8_t data[]="123456789";
    for(unsigned i=0; i<3; ++i) {
        size_t limit=i==2 ? CELLS-1 : NEED-1+i;
        uint8_t out=75;
        int32_t result=-1;
        scratch[limit]=123456;
        CHECK(checked_run(scratch,limit,data,9,&out,1,&result)==(i ? 0 : 7));
        CHECK(out==(i ? 0x26 : 75) && result==(i ? 0xcbf439 : -1));
        CHECK(scratch[limit]==123456);
        CHECK(!checked_run(scratch,limit,NULL,0,&out,1,&result));
        CHECK(out==0 && result==0);
    }
    return 0;
}
""".replace("NEED", str(need))


def checksum_batch():
    # Timed only on request. Validate all 32 bits on every invocation.
    return """
int test_runner(void) {
    uint8_t data[1024];
    for(unsigned i=0;i<1024;++i) data[i]=(uint8_t)i;
#ifdef __aarch64__
    const unsigned repeats=128;
#else
    const unsigned repeats=1024;
#endif
    for(unsigned repeat=0;repeat<repeats;++repeat) {
        uint8_t out=0;
        int32_t result=-1;
        CHECK(!checked_run(scratch,CELLS,data,1024,&out,1,&result));
        CHECK(out==0x26 && result==0xb70b4c);
    }
    return 0;
}
"""


def time_checksum(tmp, arm):
    from statistics import median
    from time import perf_counter_ns
    samples = {"reference": [], "runner": []}
    for i in range(8):
        for executable in (reversed(samples) if i % 2 else samples):
            cmd = [cross.QEMU, tmp/executable] if arm else [tmp/executable]
            start = perf_counter_ns()
            run(*cmd)
            elapsed = perf_counter_ns()-start
            if i:
                samples[executable].append(round(elapsed / 1e6, 3))
    for name, timings in samples.items():
        print("QEMU AArch64" if arm else "x86-64", name, timings, "median ms", median(timings))


def workloads(cases):
    # The C caller and its expected bytes are test fixtures. They are
    # compiled independently of the C100 object, with no target libc.
    lines = ["int test_runner(void) {", "    int32_t result;"]
    for source, initial, answer, output in cases:
        lines.append("    {")
        for name, raw in (("a", source), ("b", initial), ("x", source), ("y", output)):
            data = b"\x91" + raw + b"\xe7"
            text = "".join(f"\\x{b:02x}" for b in data)
            lines.append(f'        static uint8_t {name}[{len(data)}]="{text}";')
        lines += [
            "        result=-99;",
            "        CHECK(!checked_run(scratch,CELLS,a+1,sizeof(a)-2,b+1,sizeof(b)-2,&result));",
            f"        CHECK(result=={answer});",
            "        for(unsigned j=0;j<sizeof(a);++j) CHECK(a[j]==x[j]);",
            "        for(unsigned j=0;j<sizeof(b);++j) CHECK(b[j]==y[j]);",
            "    }",
        ]
    return "\n".join(lines+["    return 0;", "}", ""])


def run(*cmd, data=None, status=0, env=None):
    p = subprocess.run(cmd, input=data, timeout=90, capture_output=True, env=env)
    assert p.returncode == status, (cmd, p.returncode, p.stderr[:600])
    return p.stdout


def caller(tmp, body, arm, symbol):
    entry = tmp / "entry.S"
    entry.write_text(cross.arm_entry(symbol) if arm else cross.X86_ENTRY)
    source = tmp / "caller.c"
    preamble = cross.HARNESS if symbol == "c100_run" else abi.PREAMBLE.replace("65536", "150000")
    source.write_text(preamble + body)
    target = ["--target=aarch64-linux-gnu"] if arm else []
    for src in (entry, source):
        run(cross.CLANG, *target, "-c", "-ffreestanding", "-fno-builtin",
            "-fno-stack-protector", "-Wall", "-Werror", "-O2", "-I", ROOT,
            src, "-o", src.with_suffix(".o"))


def page_limits(fn):
    # An extra load in a vectorized tail can read beyond an input
    # without changing its bytes. Stop both spans at inaccessible pages.
    size = mmap.PAGESIZE
    protect = ct.CDLL(None).mprotect
    protect.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_int]
    scratch = (ct.c_uint64 * 1024)()
    with mmap.mmap(-1, 2*size) as source, mmap.mmap(-1, 2*size) as output:
        end = ct.addressof(ct.c_char.from_buffer(source)) + size
        limit = ct.addressof(ct.c_char.from_buffer(output)) + size
        assert protect(end, size, 0) == protect(limit, size, 0) == 0
        # Cross both sides of the short transfer cutoff at the end of
        # a page. An empty span can have a null or inaccessible address.
        # A late check must roll back bytes and the separate result.
        for n in range(5):
            for m in range(5):
                for fail in range(2 if n else 1):
                    for nullable in (False, True):
                        src = None if nullable and not n else end-n
                        dst = None if nullable and not m else limit-m
                        data = bytes([0 if fail else 7, 11, 13, 17][:n])
                        source[size-n:size] = data
                        output[size-m-1:size] = b"+" * (m+1)
                        result = ct.c_int32(-1)
                        trap = fn(scratch, 1024, src, n, dst, m, ct.byref(result))
                        assert trap == (3 if fail else 0)
                        assert result.value == (-1 if fail else sum(data))
                        assert source[size-n:size] == data
                        expected = b"+" * (m+1) if fail or not m else b"+" * m + b"\r"
                        assert output[size-m-1:size] == expected
        for n in range(65):
            m = 64 - n
            ct.memset(end-n, 7, n)
            ct.memset(limit-m, 43, m)
            result = ct.c_int32(-1)
            assert fn(scratch, 1024, end-n, n, limit-m, m, ct.byref(result)) == 0
            assert result.value == n * 7
            if m:
                assert ct.string_at(limit-m, m) == b"+" * (m-1) + b"\r"


def wrapped_endpoints(fn):
    # Even aligned pointers can overflow before a comparison. Neither
    # scratch nor result may be touched in any of these cases.
    scratch = (ct.c_uint64 * 1024)()
    result = ct.c_int32(42)
    high = 1 << 64
    for s, n, r in ((high-8, 1024, ct.byref(result)),
                    (scratch, 1024, high-4),
                    (scratch, 1 << 60, ct.byref(result))):
        assert fn(s, n, None, 0, None, 0, r) == 7
        assert not any(scratch) and result.value == 42
    # Empty ranges need no valid address, even at the address limit.
    assert fn(scratch, 1024, high-1, 0, high-1, 0, ct.byref(result)) == 0
    assert result.value == -1


def admission_matrix(fn):
    # Exercise overlaps with the *unused* tail of scratch too. Compare
    # raw intervals independently of the policy's endpoint comparisons.
    storage = (ct.c_uint64 * 136)()
    base = ct.addressof(storage)
    spans = [(offset, length) for offset in (0, 4, 7, 8, 1031, 1032, 1036)
             for length in (0, 1, 2)]
    for r in (0, 4, 8, 1028, 1032, 1036):
        for x, n in spans:
            for y, m in spans:
                occupied = [range(8, 1032), range(r, r+4), range(x, x+n), range(y, y+m)]
                valid = len({i for span in occupied for i in span}) == 1028+n+m
                ct.memset(base, 17, ct.sizeof(storage))
                before = bytes(storage)
                status = fn(base+8, 128, base+x, n, base+y, m, base+r)
                if not valid:
                    assert status == 7 and bytes(storage) == before, (x, n, y, m, r)
                    continue
                assert status == 0, (x, n, y, m, r)
                assert ct.c_int32.from_address(base+r).value == (-1 if not n else -2 if not m else 17)
                if n and m:
                    assert ct.c_uint8.from_address(base+y).value == 18


def cli_rejections(tmp, args, src, output):
    # The driver must reject malformed options and preserve the existing
    # output even if a backend returns success with an unusable object.
    original = output.read_bytes()
    cmd = (args.cli, "build", src, "--freestanding", "-o", output)
    for flags in (("--freestanding",), ("--target", "unknown"),
                  ("--target", "aarch64-linux-gnu", "--target", "aarch64-linux-gnu"),
                  ("--print-result",), ("--c-api",), ("--locked", src, "--locked", src)):
        run(*cmd, *flags, status=2)
    run(args.cli, "check", src, "--target", "aarch64-linux-gnu", status=2)
    unsupported = tmp/"ambiguous.c100"
    unsupported.write_text("module example;i32 main(){return 0;}i32 bytes_main(slice<u8> b){return 1;}")
    run(args.cli, "build", unsupported, "--freestanding", "-o", output, status=1)
    fake = tmp/"substitute llc"
    fake.write_text('#!/bin/sh\nwhile [ "$1" != -o ]; do shift; done\ncp "$IMAGE" "$2"\n')
    fake.chmod(0o700)
    image = tmp/"substitute.o"
    # Include a well-formed object with the right entry and an undefined reference.
    run(args.llc, "-filetype=obj", "-o", image, "-", data=b"""
target triple = "x86_64-pc-linux-gnu"
declare void @missing()
define void @c100_transform() { call void @missing()
  ret void }
""")
    for bad in (image.read_bytes(), b"", original[:64],
                original[:18] + b"\xb7\0" + original[20:],
                original.replace(b"c100_transform\0", b"c100_transforx\0")):
        image.write_bytes(bad)
        run(*cmd, env=dict(os.environ, C100_LLC=str(fake), IMAGE=str(image)), status=2)
        assert output.read_bytes() == original


BYTES = """module outcomes;
Option<i32> choose(slice<u8> input) {
    if (input.len==0) { return None; }
    i32 v=cast<i32>(input[0]);
    if(v==1){ return Some(2147483647+v); }
    if(v==2){ return Some(1/(v-2)); }
    if(v==3){ return Some(cast<i32>(input[1])); }
    return Some(v);
}
Option<i32> copy(Option<i32> x) { return x; }
i32 bytes_main(slice<u8> input) {
    Option<i32> r=choose(input);
    auto q=copy(r);
    match(q){
        Some(v) => { return v; }
        None => { return -1; }
    }
}
"""


def byte_budget(frames):
    need = frames["bytes_main"] + max(frames["choose"], frames["copy"])
    return """
int test_runner(void) {
    CHECK(check(NULL,0,NEED-1,7,0));
    CHECK(check(NULL,0,NEED,0,-1));
    const uint8_t good=42;
    const unsigned status[]={0,1,2,6};
    for(uint8_t tag=0;tag<4;++tag){
        CHECK(check(&tag,1,NEED,7,0));
        CHECK(check(&tag,1,NEED+1,status[tag],0));
        CHECK(check(&good,1,NEED+1,0,42));
    }
    return 0;
}
""".replace("NEED", str(need))


def byte_addresses(fn):
    size = mmap.PAGESIZE
    protect = ct.CDLL(None).mprotect
    protect.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_int]
    scratch = (ct.c_uint64 * 1024)()
    base = ct.addressof(scratch)
    result = ct.c_int32(42)
    out = ct.addressof(result)
    high = 1 << 64
    # Every pair overlaps in one of these calls. Include the last byte
    # of scratch, invalid sizes, misalignment and wrapping endpoints.
    for a, n, b, m, r in (
        (base, 1024, base+8191, 1, out), (base, 1024, None, 0, base+8188),
        (base, 1024, out+3, 1, out), (base, 1024, high-1, 1, out),
        (base, 1024, None, 1, out), (base, 1024, base, 0, None),
        (base, 1024, None, 0, out+1), (base, 1024, None, 0, high-4),
        (base+4, 1023, None, 0, out), (high-8, 1024, None, 0, out),
        (None, 1024, None, 0, out), (base, 1 << 60, None, 0, out),
        (base, 1024, out, high-1, out),
    ):
        assert fn(a, n, b, m, r) == 7
        assert result.value == 42 and not any(scratch)
    assert fn(base, 1024, high-1, 0, out) == 0 and result.value == -1
    with mmap.mmap(-1, 2*size) as source:
        end = ct.addressof(ct.c_char.from_buffer(source)) + size
        assert protect(end, size, 0) == 0
        for n in range(65):
            ct.memset(end-n, 42, n)
            assert fn(base, 1024, end-n, n, out) == 0
            assert result.value == (42 if n else -1)


def project_ir(stream, mode, src, pin=None, error=None, install=ROOT):
    # Project inputs are explicit directories and an optional regular file.
    command = 'exec "$1" "$2" < "$3" 3< "$4" 4< "$5"'
    inputs = [stream, mode, src, src.parent, install]
    if pin is not None:
        command += ' 5< "$6"'
        inputs.append(pin)
    else:
        command += ' 5<&-'
    p = subprocess.run(["/bin/sh", "-c", command, "test", *inputs], env={"PATH": ""},
                       timeout=15, capture_output=True)
    if error is None:
        assert p.returncode == 0 and not p.stderr, (inputs, p.returncode, p.stderr[:600])
    else:
        assert p.returncode == 1 and not p.stdout and p.stderr.startswith(error), (inputs, p.stderr)
    return p.stdout


def imported_ir(args, mode, src, arm):
    target = ["--target", cross.ARM] if arm else []
    pin = src.parent/"entry.lock"
    pin.unlink(missing_ok=True)
    run(args.zero, "lock", src, "--freestanding", *target, "-o", pin)
    lock = "--transform-aarch64-lock-project" if arm else "--lock-project"
    other = "--lock-project" if arm else "--transform-aarch64-lock-project"
    assert project_ir(args.stream, lock, src) == pin.read_bytes()
    graph = mode+"-project"
    locked = graph+"-locked"
    ir = project_ir(args.stream, graph, src)
    assert ir == project_ir(args.stream, locked, src, pin)
    project_ir(args.stream, locked, src, error=b"E0304")
    previous = pin.read_bytes()
    dependency = "compress" if src.stem == "gunzip" else "text"
    old, new = (b"match_length", b"match_lengTh") if dependency == "compress" else (b"size > 64", b"size > 63")
    for stale in (previous[:-1], previous+b"x", previous.replace(old, new),
                  project_ir(args.stream, other, src)):
        assert stale != previous
        pin.write_bytes(stale)
        project_ir(args.stream, locked, src, pin, b"E0304")
    # A stream bundle must not impersonate an installed standard module.
    bundle = src.read_bytes()+b"\0"+(ROOT/"std"/(dependency+".c100")).read_bytes()
    assert not run(args.stream, mode, data=bundle, env={"PATH": ""}, status=1)
    project_ir(args.stream, graph, src, install=src.parent, error=b"E0")
    return ir


def local_graph(tmp, stream):
    root = tmp/"local.c100"
    unit = tmp/"dep.c100"
    root.write_text("module local; import dep; i32 transform_main(slice<u8> x, slice_mut<u8> y)"
                    "{return dep.count(x);}")
    unit.write_text("module dep; pub i32 count(slice<u8> x){return cast<i32>(x.len);}")
    bundle = root.read_bytes()+b"\0"+unit.read_bytes()
    for mode in ("--transform", "--transform-aarch64"):
        ir = run(stream, mode, data=bundle, env={"PATH": ""})
        assert ir == project_ir(stream, mode+"-project", root)
        assert b"define i32 @c100_transform(" in ir
        for bad in (root.read_bytes(), bundle+b"\0", bundle.replace(b"module dep", b"module other"),
                    bundle+b"async i32 job(){return 1;}", bundle+b"f32 bad(){return 1.0;}"):
            assert not run(stream, mode, data=bad, env={"PATH": ""}, status=1)
    # Only the root can select the entry even if a dependency has the right signature.
    unit.write_text(unit.read_text()+"i32 bytes_main(slice<u8> x){return 42;}")
    project_ir(stream, "--transform-project", root)
    root.write_text("module local; import dep;")
    project_ir(stream, "--transform-project", root, error=b"E0301")
    # The star follows a qualified name in an imported tag alias.
    unit.write_text("module dep;pub type Item=Option<i32>;")
    root.write_text("module local;import dep;void fill(mut dep.Item* p){*p=Some(42);}"
                    "i32 main(){dep.Item x=None;fill(&mut x);"
                    "match(x){Some(n)=>{return n;}None=>{return 0;}}}")
    for mode in ("--transform-project", "--transform-aarch64-project"):
        assert b"define i32 @c100_run(" in project_ir(stream, mode, root)


TYPED_VIEWS = """module typed;
enum Kind { Debit, Credit };
struct Row { Kind op; bool used; i32 amount; };
i32 update(slice_mut<Row> rows, slice_mut<i32> nums, u8 mode) {
    if (mode == 1) { rows[rows.len].amount = 1/0; }
    if (mode == 2) { return nums[18446744073709551615]; }
    rows[0].amount = rows[0].amount + nums[1];
    if (mode == 3) { nums[1] = 2147483647; nums[1] = nums[1] + 1; }
    if (mode == 4) { return cast<i32>(view(rows, 0, 2).len); }
    if (mode == 5) { #check(false); }
    rows[0].used = true;
    nums[0] = -17;
    return rows[0].amount;
}
i32 transform_main(slice<u8> src, slice_mut<u8> dst) {
    dst[0] = 23;
    auto rows = [Row{op: Kind.Debit, used: true, amount: 17},
                 Row{op: Kind.Credit, used: false, amount: 10}];
    auto nums = [1, 2, 32];
    auto answer = update(view_mut(rows,1,2), view_mut(nums,1,3), src[0]);
    #check(rows[0].amount == 17 && rows[1].used && rows[1].op == Kind.Credit);
    #check(nums[0] == 1 && nums[1] == -17 && nums[2] == 32);
    dst[0] = cast<u8>(answer);
    return rows[1].amount;
}
"""


def typed_view_budget(frames):
    # Both paths touch the destination before calling the helper. A
    # short frame or any later trap must leave both publications intact.
    return """
int test_runner(void) {
    const int traps[] = {0, 6, 6, 1, 6, 3};
    for (uint8_t tag = 0; tag < sizeof traps / sizeof *traps; ++tag) {
        for (size_t cells = NEED-1; cells <= NEED; ++cells) {
            uint8_t out[3] = {23, 24, 25};
            int32_t result[3] = {83, 84, 85};
            scratch[cells] = 123456;
            int trap = checked_run(scratch,cells,&tag,1,out+1,1,result+1);
            CHECK(trap == (cells == NEED ? traps[tag] : 7));
            CHECK(out[0] == 23 && out[1] == (trap ? 24 : 42) && out[2] == 25);
            CHECK(result[0] == 83 && result[1] == (trap ? 84 : 42) && result[2] == 85);
            CHECK(scratch[cells] == 123456);
        }
    }
    return 0;
}
""".replace("NEED", str(2 + frames["transform_main"] + frames["update"]))


SCALAR = """module scalar;
i32 add(i32 x) { return x + 1; }
i32 main() { return add(-18); }
"""


def scalar_budget(frames):
    # Even main() must stage and charge any input supplied by the caller.
    # Exactly the two checked frames plus n input cells must suffice.
    return r"""
int test_runner(void) {
    const uint8_t data[] = {1, 2, 3, 4, 5, 6, 7};
    const size_t needed = FRAMES;
    CHECK(check(NULL, 0, needed, 0, -17));
    CHECK(check(NULL, 1, CELLS, 7, 0));
    for (size_t n = 0; n <= sizeof data; ++n) {
        CHECK(check(data, n, needed + n - 1, 7, 0));
        CHECK(check(data, n, needed + n, 0, -17));
    }
    return 0;
}
""".replace("FRAMES", str(frames["main"] + frames["add"]))


MAIN_DEPTH = """module depth;
i32 down(i32 n) { if (n == 0) { return 0; } return down(n - 1); }
i32 main() { return down(511); }
"""


CHECK_MAIN_DEPTH = """
int test_runner(void) {
    CHECK(check(NULL, 0, CELLS, 11, 0));
    CHECK(check(NULL, 0, 1, 7, 0));
    CHECK(check(NULL, 0, CELLS, 11, 0));
    return 0;
}
"""


def packet_budget(frames):
    return cross.PACKET.replace("needed > 6", f"needed == {5+sum(frames.values())}")


def admission_limits(tmp, args):
    # Make only the integer policy callable. Never pass synthetic
    # addresses to the entry point that dereferences them.
    ir = run(args.stream, "--transform", data=abi.SOURCE.encode(), env={"PATH": ""})
    declaration = b"define internal i64 @admit44("
    assert ir.count(declaration) == 1
    ir = ir.replace(declaration, b"define i64 @admit44(")
    for level in ("0", "2", "opt"):
        module = ir
        if level == "opt":
            module = run(args.opt, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
        obj, so = tmp/"admit.o", tmp/("admit" + level + ".so")
        run(args.llc, "-relocation-model=pic", "-filetype=obj",
            "-O=0" if level == "0" else "-O=2", "-o", obj, "-", data=module)
        run(args.ld, "-shared", "-z", "defs", obj, "-o", so)
        budget = ct.CDLL(str(so)).admit44
        budget.argtypes = [ct.c_int32] + [ct.c_uint64]*7
        budget.restype = ct.c_uint64
        for params in intervals.vectors():
            _, cells, _, n, _, m, _ = params
            expected = cells-n-m if intervals.valid(*params) else 0
            actual = budget(0, *params)
            assert actual == expected, (level, params, actual, expected)


def probe(tmp, args, name, source, tests, symbol="c100_transform"):
    src = tmp / (name + ".c100")
    src.write_text(source)
    # Only a test oracle. The stream compiler runs isolated from the
    # driver, C compiler and linker, and gets the unmodified source.
    checked = run(args.zero, "ir", src)
    # Lifted lambdas can share display names. Compare every frame in order.
    slots = re.findall(r"^fn \d+ (\S+) slots=(\d+)", checked.decode(), re.M)
    frames = {k: int(n)+1 for k, n in slots}
    if callable(tests):
        tests = tests(frames)
    for arm in (False, True):
        caller(tmp, tests, arm, symbol)
        if symbol == "c100_run" or name in ("arrays", "crc32", "gunzip", "propagation", "typed",
                                            "nested", "parray", "dispatch", "grid", "capture", "borrow",
                                            "shift", "fill", "local", "places", "records", "sequences",
                                            "slot_dispatch", "inline_dispatch", "tag_loans", "rows", "tag_slots",
                                            "matrix_alias", "inactive", "tag_rows", "packet_loans", "reading_loans",
                                            "inbox_loans", "callback_table", "frame_windows"):
            # Execute the same independent consumer against stage zero.
            target = ["--target", cross.ARM] if arm else []
            ref, exe = tmp/"reference.o", tmp/"reference"
            run(args.zero, "build", src, "--freestanding", *target, "--opt", "2", "-o", ref)
            run(args.ld, "-static", "-e", "_start", tmp/"entry.o", tmp/"caller.o", ref, "-o", exe)
            run(*([cross.QEMU, exe] if arm else [exe]))
        mode = "--transform-aarch64" if arm else "--transform"
        if name in ("packet", "gunzip"):
            ir = imported_ir(args, mode, src, arm)
        elif name in ("seed_tags", "ws", "partial", "partial_tcp", "partial_server", "partial_file", "partial_udp", "entry_names"):
            ir = project_ir(args.stream, mode+"-project", src)
        else:
            ir = run(args.stream, mode, data=source.encode(), env={"PATH": ""})
        # Check the transfer latch separately. Its hint must never
        # satisfy the assertion on checked application loops below.
        latch = b"  br i1 %loop, label %blocks, label %tail"
        suffix = b"" if arm else b", !llvm.loop !24"
        assert ir.count(latch) == 1 and latch + suffix + b"\n" in ir
        if name in ("products", "kernels", "combined", "split"):
            assert ir.count(b"icmp ult i128") == 2
            # Alignment is only a target-specific hint. Keep the original
            # scalar checked path and its full i128 range proofs above.
            application = ir.split(b"define internal void @stage(", 1)[0]
            assert (b", !llvm.loop !24" in application) == (not arm)
            assert b'!25 = !{!"llvm.loop.align", i32 32}' in ir
        if name == "staging":
            assert ir.count(b"call i32 @llvm.vector.reduce.add.v16i32") == 1
            assert b"store <16 x i8> %group, ptr %dst, align 1" in ir
        if name == "limited":
            assert ir.count(b", 16843009\n") == 3
        if name == "identity":
            # The contract on the second recurrence prevents bypassing its guard.
            assert len(re.findall(rb"icmp ult i32 %x\d+, 512", ir)) == 2
        if name == "trees":
            # Three binary and two unary trees. checked keeps its extra guard.
            assert len(re.findall(rb"icmp ult i32 %x\d+, 512", ir)) == 3*6+2*2
            assert ir.count(b"icmp ult i32 %next, 512") == 1
        actual = re.findall(rb"^%needed = add i64 0, (\d+)", ir, re.M)
        # The direct backend emits dependencies before the root.
        expected = [int(n)+1 for _, n in slots]
        if name in ("packet", "gunzip"):
            expected = expected[1:] + expected[:1]
        if name == "seed_tags":
            expected = expected[4:] + expected[:4]  # std.search, root
        if name == "ws":
            expected = expected[6:] + expected[2:6] + expected[:2]  # std.io, std.ws, root
        if name in ("partial", "partial_tcp", "partial_server", "partial_file", "partial_udp"):
            # The root ends with main. Use the stage-zero boundary so
            # adding callbacks never moves a root frame into std.net.
            root_end = next(i for i, (fn, _) in enumerate(slots, 1) if fn == "main")
            assert slots[root_end][0] == "deadline", slots
            expected = expected[root_end:] + expected[:root_end]
        assert list(map(int, actual)) == expected, (name, actual, frames)
        assert b"@guard(" not in ir and b"asm " not in ir
        for level in ("0", "2", "opt"):
            module = ir
            if level == "opt":
                module = run(args.opt, "-passes=default<O2>", "-S", "-o", "-", "-", data=ir)
            obj, exe = tmp / "program.o", tmp / "runner"
            run(args.llc, "-relocation-model=pic", "-filetype=obj",
                "-O=0" if level == "0" else "-O=2", "-o", obj, "-", data=module)
            if args.cli and name in ("scalar", "gunzip", "arrays", "transform", "bytes", "recovery",
                                     "packet", "kernels", "combined", "split", "typed", "partial", "frame_windows"):
                flags = ("--freestanding", "--target",
                         "aarch64-linux-gnu" if arm else "x86_64-pc-linux-gnu")
                env = dict(os.environ, C100_LD="/missing", C100_LLC="/missing", C100_OPT="/missing")
                if name in ("scalar", "packet", "gunzip"):
                    pin = tmp/(name+" pin")
                    pin.unlink(missing_ok=True)
                    run(args.cli, "lock", src, *flags, "--root", tmp, "-o", pin, env=env)
                    assert pin.read_bytes() == project_ir(args.stream,
                        "--transform-aarch64-lock-project" if arm else "--lock-project", src)
                    other = "x86_64-pc-linux-gnu" if arm else "aarch64-linux-gnu"
                    run(args.cli, "check", src, "--freestanding", "--target", other,
                        "--locked", pin, env=env, status=1)
                    flags += ("--root", tmp, "--locked", pin)
                run(args.cli, "check", src, *flags, env=env)
                env.update(C100_LLC=args.llc, C100_OPT=args.opt if level == "opt" else "off")
                out = tmp/"standalone object.o"
                run(args.cli, "build", src, *flags, "--opt", "0" if level == "0" else "2",
                    "-o", out, env=env)
                assert out.read_bytes() == obj.read_bytes(), (name, arm, level)
                if name == "transform" and not arm and level == "0":
                    cli_rejections(tmp, args, src, out)
                if name in ("transform", "bytes") and level == "opt":
                    # Execute the project product in the same ABI harness,
                    # including the QEMU AArch64 scratch and trap checks.
                    project = tmp / (name + (" arm" if arm else " host"))
                    project.mkdir()
                    (project/"main.c100").write_bytes(src.read_bytes())
                    pins = project/"pins"
                    graph = ("--project", project, *flags)
                    run(args.cli, "lock", *graph, "--entry", "-o", pins, env=env)
                    assert run(args.cli, "emit-llvm", *graph, "--locked", pins, env={"PATH": ""}) == ir
                    out = project/"project.o"
                    run(args.cli, "build", *graph, "--locked", pins, "--opt", "2", "-o", out, env=env)
                    assert out.read_bytes() == obj.read_bytes()
                obj = out
            cross.elf(obj, arm, 1)
            assert not run("nm", "-u", obj).strip()
            assert run("nm", "-g", "--defined-only", obj).split()[1:] == [b"T", symbol.encode()]
            run(args.ld, "-static", "-e", "_start", tmp/"entry.o", tmp/"caller.o", obj, "-o", exe)
            run(*([cross.QEMU, exe] if arm else [exe]))
            if not arm and (name in ("transform", "staging", "bytes") or (name == "gunzip" and level == "opt")):
                so = tmp / f"{name}-{level}.so"
                run(args.ld, "-shared", "-z", "defs", obj, "-o", so)
                fn = getattr(ct.CDLL(str(so)), symbol)
                if name == "bytes":
                    fn.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t, ct.c_void_p]
                    byte_addresses(fn)
                    continue
                fn.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_void_p, ct.c_size_t,
                               ct.c_void_p, ct.c_size_t, ct.c_void_p]
                if name == "gunzip":
                    abi.gunzip(fn, compression.distance_cases())
                elif name == "staging":
                    page_limits(fn)
                else:
                    abi.invalid_buffers(fn)
                    wrapped_endpoints(fn)
                    admission_matrix(fn)
        if name == "crc32" and args.benchmark_crc32:
            # runner is the last object linked above (opt + llc O2).
            time_checksum(tmp, arm)
    print(name, "passed on x86-64 and AArch64 at O0, O2 and opt + O2", flush=True)


def entry_helpers(tmp, args):
    # Generic helpers can share names with the embedding entries when
    # the helpers belong to another module. Only root main is exported.
    (tmp / "helpers.c100").write_text(
        "module helpers; pub T bytes_main<T>(T x){return x;} "
        "pub T transform_main<T>(T x){return x;}")
    source = ("module entry_names; import helpers; i32 main(){"
              "return helpers.transform_main::<i32>(helpers.bytes_main::<i32>(42));}")
    probe(tmp, args, "entry_names", source, cross.MAIN.replace("EXPECTED", "42"), "c100_run")


def retain_checks(stream):
    # A changing multiplier, non-unit step, division, or additional
    # loop guard requires the complete checked path.
    for source in (PRODUCTS.replace("row*stride+i", "row*i+i"),
                   PRODUCTS.replace("i=i+1", "i=i+2"),
                   PRODUCTS.replace("i*stride+col", "i/stride+col"),
                   PRODUCTS.replace("while(i<end){", "while(i<end) #invariant(i<=end){")):
        ir = run(stream, "--transform", data=source.encode())
        assert b"icmp ult i128" not in ir
    for source in (IDENTITY.replace("return n;", "return n+1;"),
                   IDENTITY.replace("down(i32 n){", "down(i32 n) #ensures(result>=0){")):
        ir = run(stream, "--transform", data=source.encode())
        assert b"icmp ult i32 %next, 512" not in ir
        assert not re.search(rb"icmp ult i32 %x\d+, 512", ir)
    for expression in ("down(down(n-1))", "down(n-1)+down(1)+down(0)",
                       "contracted(n-1)+down(n-1)", "down(n-1)+1+1+1+1+1+1+1"):
        source = IDENTITY.replace("return down(n-1);", "return "+expression+";")
        ir = run(stream, "--transform", data=source.encode())
        assert not re.search(rb"icmp ult i32 %x\d+, 512", ir)


def reject(stream):
    entry = "i32 transform_main(slice<u8> x,slice_mut<u8> y){return 0;}"
    reader = "i32 bytes_main(slice<u8> b){return 0;}"
    main = "i32 main(){return 0;}"
    for text in (reader+entry, reader+main, main+reader, main+entry,
                 "i32 bytes_main(i32* a){return *a;}",
                 "i32 transform_main(slice<u8> a, mut i32* b){return *b;}",
                 "async "+main, "i32 main(i32 x){return x;}", "u32 main(){return 0;}",
                 "i32 main<T>(){return 0;}", "i32 main(){auto p=alloc(1);free(p);return 0;}",
                 reader.replace("u8", "i8"), reader.replace("u8", "i32"),
                 reader.replace("slice", "slice_mut"),
                 reader.replace("i32", "usize"), reader.replace("slice<u8> b",""),
                 reader.replace(" b)", " b,i32 n)"), reader.replace("_main(", "_main<T>("),
                 "async "+reader,
                 "i32 unused(){return 0;}", entry+"i32 main(){return 0;}", entry+"i32 bytes_main(slice<u8> b){return 0;}",
                 entry.replace("slice_mut", "slice"), entry.replace("<u8>", "<i8>"),
                 entry.replace("i32", "u32"), entry.replace(",slice_mut<u8> y", ""),
                 entry.replace("_main(", "_main<T>("), entry+"i32 f(){return true;}",
                 "async "+entry, entry+"async i32 worker(){return 0;}",
                 entry+"i32 f(){auto p=alloc(1);free(p);return 0;}",
                 entry+"f32 f(f32 x){return x;}"):
        for mode in ("--transform", "--transform-aarch64"):
            p = subprocess.run([stream, mode], input=("module bad;"+text).encode(),
                               capture_output=True, timeout=10)
            assert p.returncode == 1 and not p.stdout, (mode, text, p)
            assert re.fullmatch(rb"E0[0-9]{3} at \[[0-9]+,[0-9]+\)\n", p.stderr), p.stderr

    # Float spellings and batch operations are contextual. They may be
    # ordinary values even when a call uses the same argument count.
    shadows = b"""module shadows;
i32 parallel_map(i32 x){return x;}
i32 parallel_try_map(i32 x){return x;}
i32 finite(i32 x){return x;}
i32 f64_from_bits(i32 x){return x;}
i32 main(){i32 f64=42; i32 f32=f64; return parallel_map(finite(parallel_try_map(f64_from_bits(f32))));}
"""
    for mode in ("--transform", "--transform-aarch64"):
        assert run(stream, mode, data=shadows).startswith(b"; c100_run")
        for body in ("type F=f64;", "struct S { f32 x; };", "type Op=fn(f64)->f64;",
                     "const f64 pi=1;", "i32 f(){auto x=f32_from_bits(0);return 0;}",
                     "bool f(){return finite(1);}", "i32 f(){auto x=0.5;return 0;}"):
            data = ("module test;" + body + main).encode()
            p = subprocess.run([stream, mode], input=data, capture_output=True, timeout=10)
            assert p.returncode == 1 and not p.stdout, (mode, body, p)
            assert p.stderr == b"E0200 at [0,0)\n", (mode, body, p.stderr)

    # Check both inhabited and absent alternatives, including an unused
    # branch, through each raw stream.
    for mode in ("--transform", "--transform-aarch64"):
        for body in ("type F=async fn(i32)->i32;Option<F> missing(){return None;}",
                     "type A=i32[2];struct T { A[2] n; }; i32 f(T a){return a.n[0][0];}",
                     "type A=i32[2];Option<A[2]> f(){return Some([[1,2],[3,4]]);}",
                     "type A=i32[2];struct T { Option<A[2]> o; }; Option<T> f(){return None;}",
                     "type A=u8[2];Result<i32,Option<A[2]>> f(){return Ok(42);}",
                     "type A=u8[2];void clear(mut Result<i32,Option<A[2]>>* p){*p=Ok(42);}",
                     "type Row=i32[2];Option<Option<Row[2]>> nested(){return None;}",
                     "Option<Option<i32[2]>> nested(){return None;}",
                     "Option<i32[2]> f(){return Some([1,2]);}",
                     "struct T { Option<i32[2]> o; }; Option<T> f(){return None;}",
                     "Result<i32, Option<u8[2]>> f(){return Ok(42);}"):
            assert run(stream, mode, data=("module tags;" + reader + body).encode())

        # A loan is only one slot, but the complete referent must still
        # respect the array rank and logical cell limits, even for u8.
        # Either a pointer parameter or a by-value callback row adds
        # two edges to the rank when the enclosing function is counted.
        for depth in (254, 255):
            rows = "type A0=i32;" + "".join(
                f"type A{i}=A{i-1}[1];" for i in range(1, depth+1))
            put = (f"void put(mut A{depth}* p){{auto a=&mut (*p)" + "[0]" * 64 +
                   ";auto b=&mut (*a)" + "[0]" * 64 + ";auto c=&mut (*b)" + "[0]" * 64 +
                   ";(*c)" + "[0]" * (depth-192) + "=42;}")
            data = ("module ranks;" + rows + put + main).encode()
            assert bool(run(stream, mode, data=data, status=int(depth > 254))) == (depth == 254)
            rows = "type A0=fn(i32)->i32;type B0=fn(i32)->i32;" + "".join(
                f"type A{i}=A{i-1}[1];type B{i}=B{i-1}[1];" for i in range(1, depth+1))
            convert = f"B{depth} convert(A{depth} x){{return x;}}"
            data = ("module ranks;" + rows + convert + main).encode()
            assert bool(run(stream, mode, data=data, status=int(depth > 254))) == (depth == 254)
        for width in (1024, 1025, 2047, 2048, 2049, 4095, 4096, 4097, 8191, 8192, 8193,
                      16383, 16384, 16385, 32767, 32768, 32769):
            rows = f"type Row=u8[{width}];type Table=Row[2];"
            put = "void put(mut Table* p){(*p)[1][0]=42;}"
            data = ("module sizes;" + rows + put + main).encode()
            assert bool(run(stream, mode, data=data, status=int(width * 2 > 65536))) == (width * 2 <= 65536)

    # A shared child on both branches must not trigger 2**48 visits.
    aliases = "module tags;type X0=i32;" + "".join(
        f"type X{i+1}=Result<X{i},X{i}>;" for i in range(32))
    for mode in ("--transform", "--transform-aarch64"):
        body = "X32 echo(X32 x){return x;}X32 readTag(X32* p){return *p;}" + reader
        # The second DAG also uses the signature equivalence table.
        assert run(stream, mode, data=(aliases + body).encode())
        callbacks = aliases.replace("type X0=i32;", "type X0=fn()->i32;")
        assert run(stream, mode, data=(callbacks + body).encode())
        assert not run(stream, mode, data=(callbacks + "type TooDeep=Option<X32>;" +
                                           body).encode(), status=1)

        deeper = aliases + "".join(
            f"type X{i+1}=Result<X{i},X{i}>;" for i in range(32, 48))
        wide = body.replace("X32", "X48")
        assert run(stream, mode, data=(deeper + wide).encode())
        assert not run(stream, mode, data=(deeper + "type TooDeep=Option<X48>;" +
                                           wide).encode(), status=1)

        # The spelling of an exclusive tagged pointer is scanned before
        # resolution. Both passes enforce the same nesting limit.
        for depth in (32, 33, 48, 49):
            item = "Option<" * depth + "i32" + ">" * depth
            src = f"module deep;void f(mut {item}* p){{*p=None;}}i32 main(){{return 42;}}"
            output = run(stream, mode, data=src.encode(), status=int(depth > 48))
            assert bool(output) == (depth <= 48)

    # Unsupported representations, bad shapes and conflicting loans
    # must fail before either object stream can publish any LLVM text.
    for code, function in (
        ("E0500", "i32 f(){i32 x=1;auto p=&x;x=9;return *p;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;i32 n=x;*p=n;return n;}"),
        ("E0500", "i32 f(){const i32 x=1;auto p=&mut x;return *p;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=p;return *q;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&x;auto g=fn[p]()->i32{return *p;};x=9;return g();}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto g=fn[p]()->i32{return *p;};return g();}"),
        ("E0500", "i32* f(){i32 x=41;return &x;}"),
        ("E0500", "void both(mut i32* a, mut i32* b){}i32 f(){i32 x=1;both(&mut x,&mut x);return x;}"),
        ("E0500", "i32 get(i32* a, mut i32* b){return *a+*b;}i32 f(){i32 x=1;return get(&x,&mut x);}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;return *(&x)+*p;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&x;return *(&mut x)+*p;}"),
        ("E0500", "i32 get(mut i32* a,i32 n){return n;}i32 f(){i32 x=1;return get(&mut x,*(&x));}"),
        ("E0400", "i32 f(){i32 x=1;*(&mut x)=9;return x;}"),
        ("E0400", "i32 f(){i32 x=1;auto p=&x;*p=9;return x;}"),
        ("E0400", "i32 f(){i32 x=1;auto p=&x;return cast<i32>(p);}"),
        ("E0700", "type F=async fn(i32)->i32;type Row=F[2];type Table=Row[2];void bad(Table p){}"),
        ("E0700", "type Ptr=own i32*;type Row=Ptr[2];type Table=Row[2];void bad(mut Table* p){}"),
        ("E0400", "type Row=u8[2];type Grid=Row[2];void bad(Grid* p){(*p)[0][0]=1;}"),
        ("E0400", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){(*p)[1]=[0];}"),
        ("E0400", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){*p=[[0,1]];}"),
        ("E0400", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){(*(&mut *p))[0][1]=2;}"),
        ("E0500", "type Row=u8[2];type Grid=Row[2];void bad(Grid* p){auto v=view_mut((*p)[1],0,1);}"),
        ("E0500", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){"
                  "auto q=&mut (*p)[1];(*p)[0][0]=1;(*q)[0]=2;}"),
        ("E0500", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){"
                  "auto q=&(*p)[1][0];*p=[[1,2],[3,4]];auto n=*q;}"),
        ("E0500", "type Row=u8[2];type Grid=Row[2];void bad(mut Grid* p){"
                  "auto q=view_mut((*p)[0],0,1);auto n=(*p)[1][0];q[0]=n;}"),
        ("E0500", "type Row=u8[2];type Grid=Row[2];Row* bad(mut Grid* p){return &(*p)[0];}"),
        ("E0500", "i32 f(){auto a=[1,2];auto p=&mut a[0];a[1]=0;return *p;}"),
        ("E0500", "i32 f(){auto a=[1,2];auto p=&view(a,0,1)[0];a[1]=0;return *p;}"),
        ("E0500", "i32 f(){auto a=[1,2];auto p=&mut view(a,0,1)[0];return *p;}"),
        ("E0500", "i32 get(mut i32* p,i32* q){return *p+*q;}"
                  "i32 f(){auto a=[1,2];return get(&mut a[0],&a[1]);}"),
        ("E0500", "struct S{i32 x;i32 y;};i32 f(){auto r=S{x:1,y:2};"
                  "auto p=&r.x;auto g=fn[p]()->i32{return *p;};r.y=0;return g();}"),
        ("E0400", "i32 f(){auto a=[1,2];auto p=&a[0];*p=0;return *p;}"),
        ("E0400", "struct R{i32 x;};void bad(R* p){p.x=0;}"),
        ("E0400", "struct R{i32 x;};void bad(R* p){(*p).x=0;}"),
        ("E0400", "struct R{i32 x;};struct S{i32 x;};void bad(mut R* p){*p=S{x:0};}"),
        ("E0500", "struct R{i32 x;};void bad(R* p){auto q=&mut p.x;*q=0;}"),
        ("E0500", "struct R{i32 x;};void bad(mut R* p){auto q=&p.x;*p=R{x:1};auto n=*q;}"),
        ("E0500", "struct R{i32 x;i32 y;};void bad(mut R* p){auto q=&mut p.x;p.y=1;*q=0;}"),
        ("E0500", "struct R{i32 x;};void bad(mut R* p){auto q=&*p;auto read=fn[q]()->i32{return q.x;};"
                  "p.x=0;auto n=read();}"),
        ("E0500", "struct R{i32 x;};void both(mut R* p,i32* q){}void bad(mut R* p){both(&mut *p,&p.x);}"),
        ("E0500", "struct R{i32 x;};void bad(){auto a=[R{x:1},R{x:2}];auto p=&mut a[0];a[1].x=0;p.x=0;}"),
        ("E0500", "struct R{i32 x;};R* bad(){auto r=R{x:1};return &r;}"),
        ("E0400", "struct R{i32 x;};void bad(){auto r=R{x:1};(*(&mut r)).x=0;}"),
        ("E0400", "void bad(){auto a=[1,2];(*(&mut a))[1]=3;}"),
        ("E0400", "void bad(){auto a=[1,2];auto p=&a;(*p)[0]=0;}"),
        ("E0400", "void bad(){auto a=[1,2];auto p=&mut a;*p=[0];}"),
        ("E0500", "struct R{i32 x;};void bad(){auto r=R{x:1};auto p=&mut r;auto n=(&r).x;p.x=n;}"),
        ("E0500", "struct R{i32 x;};void bad(){auto r=R{x:1};auto p=&(*(&r)).x;auto n=*p;}"),
        ("E0500", "struct R{i32[2] a;};void bad(mut R* p){auto q=&mut p.a;p.a[1]=0;(*q)[0]=1;}"),
        ("E0500", "void bad(){auto a=[1,2];auto p=&a;auto q=&mut (*p)[1];*q=0;}"),
        ("E0500", "void bad(){auto a=[1,2];auto p=&mut a;auto q=&(*p)[0];*p=[2,3];auto n=*q;}"),
        ("E0500", "void bad(){auto a=[1,2];auto p=&mut a;auto q=view_mut(*p,0,2);(*p)[1]=3;q[0]=0;}"),
        ("E0500", "void bad(){auto a=[1,2];auto p=&mut a;auto q=*(&a);(*p)[1]=0;}"),
        ("E0500", "type A=i32[2];A* bad(){auto a=[1,2];return &a;}"),
        ("E0600", "struct R{i32 x;};#pure i32 bad(R r){return (&mut r).x;}"),
        ("E0600", "#pure i32 f(mut i32* p){auto q=&*p;return *q;}"),
        ("E0500", "i32* f(i32* p){return &*p;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&x;auto q=&mut *p;return *q;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=&*p;auto r=&mut *q;return *r;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=&mut *p;*p=0;return *q;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=&mut *p;return *p+*q;}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=&*p;auto g=fn[q]()->i32{return *q;};"
                  "*p=0;return g();}"),
        ("E0500", "i32 f(){i32 x=1;auto p=&mut x;auto q=&mut *p;while(*q>0){*p=0;}return 0;}"),
        ("E0500", "i32 f(){auto a=[1,2];auto p=&mut a[0];auto q=&*p;a[1]=0;return *q;}"),
        ("E0500", "i32 get(mut i32* a,i32* b){return *a+*b;}"
                  "i32 f(){i32 x=1;auto p=&mut x;return get(&mut *p,&*p);}"),
        ("E0400", "type F=fn(i32)->i32;void bad(mut F* p,i32 n){*p=fn[n](i32 x)->i32{return x+n;};}"),
        ("E0400", "type F=fn(i32)->i32;void bad(mut F* p){*p=fn(i64 x)->i32{return 1;};}"),
        ("E0400", "type F=fn(i32)->i32;void bad(F* p){*p=fn(i32 x)->i32{return x;};}"),
        ("E0400", "type F=fn(i32)->i32 #noalloc;type G=fn(i32)->i32;"
                  "void bad(mut F* p){mut G* q=&mut *p;}"),
        ("E0400", "type F=fn(i32 n)->i32 #requires(n>0);type G=fn(i32 n)->i32 #requires(n>1);"
                  "void bad(F* p){G* q=&*p;}"),
        ("E0500", "type F=fn(i32)->i32;void bad(mut F* p){auto q=&*p;"
                  "auto use=fn[q]()->i32{return (*q)(1);};*p=fn(i32 x)->i32{return x;};auto n=use();}"),
        ("E0500", "type F=fn(i32)->i32;void both(F* a,mut F* b){}"
                  "void bad(mut F* p){both(&*p,&mut *p);}"),
        ("E0500", "type F=fn(i32)->i32;i32 inc(i32 x){return x+1;}void bad(){auto p=&inc;}"),
        ("E0500", "type F=fn(i32)->i32;F* bad(F* p){return &*p;}"),
        ("E0400", "i32 f(){return parallel_map(1);}"),
        ("E0301", "type F=f32;i32 f(){return missing;}"),
        ("E0500", "i32 f(){i32 n=4;auto op=fn[&n](i32 x)->i32{return x+n;};n=9;return op(2);}"),
        ("E0500", "i32 f(){auto a=[1,2];auto op=fn[&a]()->i32{return a[0];};a[0]=6;return op();}"),
        ("E0500", "type F=fn_ref(i32)->i32;F bad(F f){return f;}"),
        ("E0500", "type F=fn_ref(i32)->i32;i32 bad(F f){auto copy=f;return copy(1);}"),
        ("E0500", "i32 f(slice_mut<u8> x){auto op=fn[x]()->i32{return cast<i32>(x[0]);};return op();}"),
        ("E0400", "type F=fn(i32)->i32;F bad(){i32 a=1;return fn[a](i32 b)->i32{return a+b;};}"),
        ("E0700", "type F=async fn(i32)->i32;i32 bad(F f){return 0;}"),
        ("E0400", "type F=fn(i32)->bool;i32 add(i32 x){return x;}i32 f(){F a=add;return 1;}"),
        ("E0500", "type F=fn(slice_mut<u8>,slice_mut<u8>)->i32;i32 bad(F f){"
                  "u8[2] a=[1,2];return f(view_mut(a,0,1),view_mut(a,0,1));}"),
        ("E0500", "type F=fn(i32)->i32; i32 bad(F[2] a){auto v=view(a,0,1);a[0]=a[1];return v[0](1);}"),
        ("E0500", "i32 f(Option<u8[2]> data){match(data){Some(bytes)=>{"
                  "auto v=view(bytes,0,2);bytes[0]=1;return cast<i32>(v[0]);}None=>{return 0;}}}"),
        ("E0500", "struct T { u8[3] b; }; i32 f(T x){auto b=view(x.b,0,2);"
                  "x.b[1]=7;return cast<i32>(b[1]);}"),
        ("E0500", "struct T { i32 n; }; struct U { T[2] t; }; i32 f(U x){"
                  "auto b=view_mut(x.t,0,2);x.t[1].n=5;return b[1].n;}"),
        ("E0400", "struct T { i32 n; }; struct U { T t; }; i32 f(U x){x.t.n=true;return x.t.n;}"),
        ("E0500", "type F=fn_ref()->i32;type Bad=Result<u8,Option<F>>;"),
        ("E0500", "type F=fn(i32)->i32;void bad(mut Option<F>* p){"
                  "auto child=&*p;*p=None;auto saved=*child;}"),
        ("E0400", "type F=fn()->i32;Option<Option<F>> bad(i32 n){return Some(Some(fn[n]()->i32{return n;}));}"),
        ("E0400", "type A=fn(i32 x)->i32 #requires(x>0);type B=fn(i32 y)->i32 #requires(y>1);"
                  "Option<Option<A>> bad(Option<Option<B>> z){return z;}"),
        ("E0400", "type A=fn()->i32;type B=fn()->i32 #pure;"
                  "Result<i32,Option<B>> bad(Result<i32,Option<A>> z){return Ok(z?);}"),
        ("E0400", "type A=fn(i32)->i32;type B=fn(u32)->i32;"
                  "type F=fn(Option<A>)->i32;i32 get(Option<B> v){return 0;}void bad(){F f=get;}"),
        ("E0400", "type A=fn()->i32 #terminates;Option<fn()->i32> bad(Option<A> x){return x;}"),
        ("E0400", "type F=async fn(i32)->i32;i32 sync(i32 x){return x;}Option<F> bad(){return Some(sync);}"),
        ("E0400", "type F=async fn(i32)->i32;i32 bad(Option<F> x){"
                  "match(x){Some(f)=>{return f(42);}None=>{return 0;}}}"),
        ("E0400", "type F=async fn(i32)->i32;Option<fn(i32)->i32> bad(Option<F> x){return x;}"),
        ("E0400", "type F=async fn(i32)->i32;type G=async fn(u32)->i32;"
                  "Result<i32,G> bad(Result<i32,F> x){return Ok(x?);}"),
        ("E0600", "type F=async fn(i32)->i32;async i32 work(i32 x){return x;}"
                  "Option<F> bad(){return Some(work);}"),
        ("E0700", "type F=async fn(i32)->i32;Option<F> bad(F f){return Some(f);}"),
        ("E0700", "type F=async fn(i32)->i32;Option<F> bad(Option<F> x){"
                  "match(x){Some(f)=>{return Some(f);}None=>{return None;}}}"),
        ("E0700", "type F=async fn(i32)->i32;Option<F[2]> bad(){return None;}"),
        ("E0200", "void bad(mut Option<f32>* p){*p=None;}"),
        ("E0400", "void bad(Option<u8>* p){*p=None;}"),
        ("E0401", "void bad(mut Option<u8>* p){*p=Some(256);}"),
        ("E0400", "void bad(){Option<u8> x=None;Option<i8>* p=&x;}"),
        ("E0400", "void bad(){Result<i32,u8> x=Ok(42);mut Result<i32,i8>* p=&mut x;}"),
        ("E0400", "void bad(){Option<i32> x=None;*(&mut x)=Some(1);}"),
        ("E0500", "void bad(Option<i32>* p){auto q=&mut *p;*q=None;}"),
        ("E0500", "void bad(mut Option<i32>* p){auto q=&*p;*p=None;auto x=*q;}"),
        ("E0500", "void bad(mut Option<i32>* p){auto q=&*p;auto f=fn[q]()->Option<i32>{return *q;};"
                  "*p=None;auto y=f();}"),
        ("E0500", "void bad(){Option<i32> x=None;auto p=&mut x;auto y=*(&x);*p=None;}"),
        ("E0500", "struct S{Option<i32> x;i32 y;};void bad(mut S* p){auto q=&mut p.x;p.y=0;*q=None;}"),
        ("E0500", "void put(mut Option<i32>* p,Option<i32> v){}"
                  "void bad(){Option<i32> x=None;put(&mut x,*(&x));}"),
        ("E0500", "Option<i32>* bad(){Option<i32> x=None;return &x;}"),
        ("E0500", "struct Bad{Option<i32>* p;};"),
        ("E0500", "type Bad=Option<mut Result<i32,u8>*>;"),
        ("E0600", "#pure Option<i32> bad(mut Option<i32>* p){return *p;}"),
        ("E0400", "Option<i32> f(Result<i32,u8> x){return Some(x?);}"),
        ("E0400", "Result<i32,u8> f(Result<i32,u16> x){return Ok(x?);}"),
        ("E0500", "i32 f(){auto a=[1,2];auto x=view(a,0,2);a[0]=0;return x[0];}"),
        ("E0500", "struct R { i32 n; }; i32 f(){auto a=[R{n:1},R{n:2}];"
                  "auto x=view(a,0,2);a[1].n=7;return x[1].n;}"),
        ("E0500", "struct R { i32 n; }; i32 f(){auto a=[R{n:1},R{n:2}];"
                  "auto x=view_mut(a,0,2);a[1].n=7;return x[1].n;}"),
        ("E0400", "i32 f(){auto a=[1,2];a=[1];return a[0];}"),
        ("E0400", "i32 f(){auto a=[1,2];return a[false];}"),
        ("E0500", "i32 f(){u8[2] a=[1,2];auto x=view(a,0,2);a[0]=0;return cast<i32>(x[0]);}"),
        ("E0500", "i32 f(){u8[2] a=[1,2];auto x=view_mut(a,0,2);a[0]=0;return cast<i32>(x[0]);}"),
    ):
        for mode in ("--transform", "--transform-aarch64"):
            text = ("module bad;" + entry + function).encode()
            p = subprocess.run([stream, mode], input=text, capture_output=True, timeout=10)
            assert p.returncode == 1 and not p.stdout, (mode, text, p)
            assert re.fullmatch(code.encode()+rb" at \[[0-9]+,[0-9]+\)\n", p.stderr), p.stderr


def large_checks(tmp, args, combined):
    # Use stage zero's logical frame size for issue 4. The installed
    # checker has a separate counter for compiler expression storage.
    marker = "    i32 op ="
    assert combined.count(marker) == 1
    for slots in (1023, 1024, 1025, 1152, 2400):
        src = combined.replace(marker, "    #check(true);\n" * (slots - 353) + marker)
        def caller_for_size(frames):
            assert frames["transform_main"] == slots+1, frames
            return workloads(combined_cases()[3:4])
        probe(tmp, args, f"combined-{slots}", src, caller_for_size)

    # A late false assertion follows an output write. One cell short
    # must fail before the body runs, even when the condition is false.
    source = ("module checks;i32 transform_main(slice<u8> input,slice_mut<u8> output){"
              + "#check(true);" * 2400 +
              "output[0]=8;#check(input[0]!=0);return 42;}")
    def limits(frames):
        assert frames["transform_main"] > 2400
        return """
int test_runner(void) {
    for (uint8_t tag=0; tag<2; ++tag) {
        for (unsigned step=0; step<2; ++step) {
            size_t cells=EXACT-1+step;
            uint8_t out[3]={1,2,3};
            int32_t result=-1;
            scratch[cells]=1234;
            int trap=checked_run(scratch,cells,&tag,1,out+1,1,&result);
            CHECK(trap==(!step ? 7 : tag ? 0 : 3));
            CHECK(result==(trap ? -1 : 42));
            CHECK(out[0]==1 && out[1]==(trap ? 2 : 8) && out[2]==3);
            CHECK(scratch[cells]==1234);
        }
    }
    return 0;
}
""".replace("EXACT", str(frames["transform_main"]+2))
    probe(tmp, args, "large-checks", source, limits)


def partial_examples(tmp, args):
    source = (ROOT/"examples/partial.c100").read_text()
    probe(tmp, args, "partial", source, example_budget, "c100_run")
    # Keep each independent high-water mark under test even if the
    # deepest callback chain changes after a library edit.
    assert source.count("i32 main()") == 1
    for transport, case in (("tcp", "lifetime"), ("server", "server_lifetime"), ("file", "file_lifetime")):
        text = source.replace("i32 main()", "i32 full_example()")
        text += "\ni32 main(){" + case + "(net.Budget{until:20,timer:0});return 0;}\n"
        probe(tmp, args, "partial_"+transport, text,
              lambda f: example_budget(f, transport=transport), "c100_run")
    udp = source.replace("i32 main()", "i32 full_example()")
    udp += "\ni32 main(){datagram_lifetime();return 0;}\n"
    probe(tmp, args, "partial_udp", udp, lambda f: example_budget(f, transport="udp"), "c100_run")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zero", type=Path, default=ROOT/"build/c100")
    parser.add_argument("--cli", type=Path)
    parser.add_argument("--stream", type=Path, required=True)
    parser.add_argument("--llc", default=os.environ.get("C100_LLC", "llc"))
    parser.add_argument("--opt", default=os.environ.get("C100_OPT", "opt"))
    parser.add_argument("--ld", default=os.environ.get("C100_LLD", "ld.lld"))
    parser.add_argument("--benchmark-crc32", action="store_true",
                        help="time the 1 KiB CRC-32 workload against stage zero on both targets")
    args = parser.parse_args()
    args.stream = args.stream.resolve(strict=True)
    if args.benchmark_crc32:
        with tempfile.TemporaryDirectory(prefix="checksum ") as folder:
            probe(Path(folder), args, "crc32", checksum_source(), checksum_batch())
        return
    reject(args.stream)
    retain_checks(args.stream)
    shift_checks(args.stream)
    fill_checks(args.stream)
    combined = (ROOT/"bench/combined.c100").read_text()
    with tempfile.TemporaryDirectory(prefix="direct core ") as folder:
        tmp = Path(folder)
        admission_limits(tmp, args)
        local_graph(tmp, args.stream)
        entry_helpers(tmp, args)
        probe(tmp, args, "local", LOCAL_LOANS, local_budget)
        probe(tmp, args, "places", PROJECTED_LOANS, projected_budget)
        probe(tmp, args, "records", RECORD_LOANS, record_budget)
        probe(tmp, args, "tag_loans", TAG_LOANS, tag_loan_budget)
        probe(tmp, args, "inactive", INACTIVE_SLOTS, inactive_slot_budget)
        probe(tmp, args, "tag_slots", TAGGED_SLOTS, tagged_slot_budget)
        probe(tmp, args, "matrix_alias", MATRIX_TRANSFORM, matrix_alias_budget)
        probe(tmp, args, "deep_callbacks", deep_rows(254), cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "deep_scalar", deep_rows(256, local=True, scalar=True),
              cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "nested_slots", TAG_NESTED, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "rows", ROW_LOANS, row_loan_budget)
        for name, source in (("matrix", array_tests.MATRIX), ("packed", array_tests.PACKED)):
            probe(tmp, args, name, source, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "sequences", ARRAY_LOANS, array_loan_budget)
        probe(tmp, args, "wide_loans", WIDE_LOANS, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "mixed", SCALAR_LOANS, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "capture", CAPTURE, capture_budget)
        probe(tmp, args, "borrow", BORROW, borrow_budget)
        probe(tmp, args, "borrowed", (ROOT/"examples/borrowed.c100").read_text(),
              cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "grid", GRID, grid_budget)
        probe(tmp, args, "dispatch", DISPATCH, dispatch_budget)
        probe(tmp, args, "slot_dispatch", SLOT_DISPATCH, lambda f: dispatch_budget(f, guarded=True))
        # A pointer into an inline field must use the same logical slot,
        # recursive scratch budget, alias and trap rules as a named alias.
        inline = SLOT_DISPATCH.replace("Op call;", "fn(slice_mut<u8> out, i32 n) -> i32 #requires(n >= 0) call;")
        probe(tmp, args, "inline_dispatch", inline, lambda f: dispatch_budget(f, guarded=True))
        probe(tmp, args, "slots", THIN_SLOTS, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        for name in ("seed_dispatch", "seed_lambdas", "callables"):
            probe(tmp, args, name, (ROOT/"examples"/(name+".c100")).read_text(),
                  cross.MAIN.replace("EXPECTED", "0"), "c100_run")
        for size in (16384, 32768, 65536):
            probe(tmp, args, "frame_windows", frame_windows(size),
                  lambda frames, size=size: frame_budget(frames, size))
        probe(tmp, args, "callback_table", CALLBACK_TABLE, callback_table_budget)
        probe(tmp, args, "inbox_loans", INBOX_LOANS, reading_budget)
        probe(tmp, args, "reading_loans", READING_LOANS, reading_budget)
        probe(tmp, args, "packet_loans", PACKET_LOANS, packet_loan_budget)
        probe(tmp, args, "tag_rows", TAG_ROWS, tag_row_budget)
        probe(tmp, args, "parray", TAGGED_ARRAYS, tagged_array_budget)
        probe(tmp, args, "tagtable", TAGGED_TABLE, cross.MAIN.replace("EXPECTED", "42"), "c100_run")
        probe(tmp, args, "nested", NESTED_TAGS, nested_budget)
        partial_examples(tmp, args)
        for name in ("seed_tags", "ws", "seed_structs", "seed_nested"):
            probe(tmp, args, name, (ROOT/"examples"/(name+".c100")).read_text(),
                  example_budget, "c100_run")
        probe(tmp, args, "typed", TYPED_VIEWS, typed_view_budget)
        probe(tmp, args, "ledger", (ROOT/"examples/ledger.c100").read_text(),
              cross.MAIN.replace("EXPECTED", "0"), "c100_run")
        probe(tmp, args, "scalar", SCALAR, scalar_budget, "c100_run")
        probe(tmp, args, "maindepth", MAIN_DEPTH, CHECK_MAIN_DEPTH, "c100_run")
        probe(tmp, args, "arraycopy", ARRAY_BYTES, array_bytes_budget, "c100_run")
        probe(tmp, args, "arraywidths", ARRAY_WIDTHS, array_bytes_budget, "c100_run")
        probe(tmp, args, "arrays", ARRAY_TRANSFORM, array_budget)
        probe(tmp, args, "crc32", checksum_source(), checksum_budget)
        probe(tmp, args, "propagation", PROPAGATION, propagation_budget)
        probe(tmp, args, "gunzip", abi.EXAMPLE.read_text(), gunzip_budget)
        probe(tmp, args, "packet", (ROOT/"examples/packet.c100").read_text(),
              packet_budget, "c100_run")
        probe(tmp, args, "bytes", BYTES, byte_budget, "c100_run")
        probe(tmp, args, "recovery", cross.TRAPS, cross.RECOVERY, "c100_run")
        probe(tmp, args, "transform", abi.SOURCE, abi.CHECK_TRANSFORM)
        probe(tmp, args, "staging", STAGING, CHECK_STAGING)
        probe(tmp, args, "shift", SHIFT_TEST, shift_budget)
        probe(tmp, args, "fill", FILL_TEST, fill_budget)
        probe(tmp, args, "guards", GUARDS, CHECK_GUARDS)
        probe(tmp, args, "trees", TREES, check_trees)
        probe(tmp, args, "identity", IDENTITY, check_identity)
        probe(tmp, args, "products", PRODUCTS, CHECK_PRODUCTS)
        probe(tmp, args, "limited", LIMITED, CHECK_LIMITED)
        probe(tmp, args, "recursive", RECURSION, budget)
        probe(tmp, args, "reductions", reduction.SOURCE, reduction.CHECK_REDUCTION)
        probe(tmp, args, "kernels", (ROOT/"bench/kernels.c100").read_text(), workloads(kernel_cases()))
        tests = workloads(combined_cases())
        probe(tmp, args, "combined", combined, tests)
        large_checks(tmp, args, combined)
        probe(tmp, args, "split", split_program(combined), tests)


if __name__ == "__main__":
    main()
