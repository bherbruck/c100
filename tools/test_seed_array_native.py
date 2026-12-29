"""Exercise fixed-array values, caller-owned copies and checked native indexing."""
import json
import re
from pathlib import Path
import resource
import subprocess
import tempfile

from test_seed_native import BUILD, ROOT, SEEDS, ZERO, oracle, run, tool_env


# A codec can handle both a complete frame and a window into a frame.
# Keep their types distinct even when a build only needs the view path.
WIDE_READERS = """module frame;
type Frame=u8[16384];
type Fixed=fn(Frame*,usize)->u8;
type Window=fn(slice<u8>,usize)->u8;
struct Reader {Fixed fixed; Window window;};
u8 fixed(Frame* frame,usize i){return (*frame)[i];}
u8 window(slice<u8> bytes,usize i){return bytes[i];}
Reader reader(){return Reader{fixed:fixed,window:window};}
"""

WIDE_PROGRAM = WIDE_READERS + """
i32 main() {
    auto codec=reader();
    u8[3] bytes=[0,41,42];
    return cast<i32>(codec.window(view(bytes,1,3),1));
}
"""


COPY = """module copy;
type Pair = i32[2];
type Count = i32;
type Flag = bool;
type Bits = bool[3];
type Word = u64;

Pair transform(Pair a, Pair b, Flag right)
    #requires(a.len == 2 && b.len == 2)
    #ensures(result.len == a.len) {
    a[1]=a[1]+1;
    #check(b[1]==41);
    if(right){b=a;b[0]=42;return b;}
    return a;
}
Pair identity(Pair a){return a;}
void forget(Pair a){a=[-1,-2];}
Bits negate(Bits bits){
    bits=[!bits[0],!bits[1],!bits[2]];
    return bits;
}
Count main(){
    Pair original=[40,41];
    Pair edited=transform(original,original,false);
    #check(edited[1]==42 && original[1]==41);
    edited[0]=39;
    #check(original[0]==40 && transform(original,original,true)[0]==42);
    Pair copy=original;
    original=[original[1],original[0]];
    #check(original[0]==41 && original[1]==40 && copy[1]==41);
    forget(copy);
    copy=copy;
    #check(identity([17,18])[1]==18 && copy[1]==41);
    #check([3,5,7][2]==7 && [3,4].len==2);
    const Bits bits=[false,true,false];
    auto flipped=negate(bits);
    flipped[1]=true;
    #check(!bits[0] && bits[1] && flipped[0] && flipped[1] && flipped[2]);
    Word hi=18446744073709551615;
    auto words=[hi,hi-1];
    #check(words[0]==hi && words[1]==hi-1);
    return edited[1];
}
"""

LOOPS = """module loops;
i32[3] step(i32[3] values){
    values[2]=values[2]+1;
    return values;
}
i32 main(){
    i32[3] state=[0,1,0];
    usize i=0;
    while(i<10000){
        auto current=step(state);
        i=i+1;
        usize j=0;
        while(j<current.len){
            auto scratch=[current[j],current[j]];
            auto peeked=view(scratch,0,scratch.len);
            j=j+1;
            if(j==1){continue;}
            if(j==3){break;}
            current[j-1]=peeked[0];
        }
        state=current;
        if(i%2==0){continue;}
    }
    return state[2];
}
"""

GUARDS = """module guards;
i32[2] pick(bool good) #requires(good){return [40,42];}
usize index(){return 2;}
usize trouble(){return 1/0;}
i32 main(){
    i32[2] cells=[40,42];
    // The trap position counts UTF-8 bytes, including λ.
    BODY
}
"""


SLICES = """module slices;
type Bytes = slice<u8>;
type Writer = slice_mut<u8>;
usize bump(Writer x) #requires(x.len>0) #ensures(result==x.len){
    x[0]=x[0]+1;
    return x.len;
}
void forward(slice_mut<u8> v) {
    auto child=view_mut(v,1,v.len);
    #check(bump(child)==1);
    v[0]=v[1];
}
#pure #terminates u8 read(Bytes x) #requires(x.len > 0){return x[0];}
i32 main(){
    u8[4] bytes=[7,39,41,5];
    forward(view_mut(bytes,1,3));
    #check(bytes[0]==7 && bytes[1]==42 && bytes[2]==42 && bytes[3]==5);
    Bytes r=view(bytes,1,bytes.len);
    auto s=r;
    #check(s.len==3 && view(r,3,3).len==0);
    #check(read(view(s,0,1))==42 && view(r,0,r.len)[2]==5);
    view_mut(bytes,2,bytes.len)[1]=42;
    return cast<i32>(bytes[3]);
}
"""

def limbs():
    # Compile the seed's actual arithmetic bodies, including its 171-word
    # local arrays, sliced limb updates, backward comparisons and borrows.
    source = (ROOT / "compiler/seed.c100").read_text()
    start = source.index("const u64 FP_RADIX")
    end = source.index("u64 decimalBits(", start)
    return "module limbs;\n" + source[start:end] + """
i32 main(){
    DecimalLimbs a=decimalBlank();
    DecimalLimbs b=decimalBlank();
    a[0]=FP_RADIX-1;
    b[0]=1;
    auto n=decimalMul(view_mut(a,0,a.len),1,2,3);
    #check(n==2 && a[0]==1 && a[1]==2);
    #check(decimalCompare(view(a,0,n),view(b,0,1))==1);
    n=decimalSub(view_mut(a,0,a.len),n,view(b,0,1));
    #check(n==2 && a[0]==0 && a[1]==2);
    n=decimalSub(view_mut(a,0,a.len),n,view(b,0,1));
    #check(n==2 && a[0]==FP_RADIX-1 && a[1]==1);
    b[0]=FP_RADIX-1;
    b[1]=1;
    #check(decimalCompare(view(a,0,n),view(b,0,2))==0);
    #check(decimalSub(view_mut(a,0,a.len),n,view(b,0,2))==0);
    return 42;
}
"""


def widths():
    checks = []
    for name in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize"):
        size = 64 if name.endswith("size") else int(name[1:])
        low = -(1 << (size-1)) if name[0] == "i" else 0
        high = low + (1 << size) - 1
        checks.append(f"""
    {name}[2] a{name}=[{low},{high}];
    auto b{name}=a{name};
    b{name}[0]=a{name}[1];
    #check(a{name}[0]=={low} && b{name}[0]=={high});
    #check(b{name}[0]==b{name}[1]);
""")
    return "module widths; i32 main(){" + "".join(checks) + "return 42;}"


def table(n):
    return "[" + ",".join(str(i) for i in range(n)) + "]"


def tables():
    # The compiler source itself uses 171-limb words and a three-entry
    # operation table. Keep a complete table of byte values too.
    return f"""module tables;
type Limbs = u64[171];
Limbs bump(Limbs x){{x[170]=x[170]+1;return x;}}
i32 main(){{
    const i32[3] ops = [43,45,42];
    const Limbs limbs = {table(171)};
    auto changed = bump(limbs);
    #check(changed[170]==171 && limbs[170]==170);
    u8[256] bytes = {table(256)};
    #check(bytes[bytes.len-1]==255 && bytes[0]==0);
    return ops[2];
}}
"""


MATRIX = """module matrix;
type Row=i32[3];
type Table=Row[2];
type Cube=Table[2];
Table change(Table a, Row b){
    a[0]=a[1];
    a[1]=b;
    return a;
}
void update(slice_mut<Row> rows){
    rows[1]=rows[0];
    rows[1][1]=42;
}
i32 main(){
    Table a=[[10,11,12],[20,21,22]];
    auto copy=a[1];
    Cube cube=[a,change(a,a[0])];
    #check(cube[1][1][1]==11 && cube[0][1][1]==21);
    #check(change(a,copy)[0][2]==22);
    update(view_mut(a,0,2));
    #check(copy[1]==21 && a[1][1]==42 && a[0][1]==11);
    auto v=view_mut(a[1],0,3);
    #check(v.len==3);
    v[2]=42;
    #check(a[1].len==3 && a[0][2]==12);
    return a[1][2];
}
"""

PACKED = """module bytes;
type Row=u8[3];
type Table=Row[2];
struct Box{Table table;};
i32 main(){
    Box b=Box{table:[[10,11,12],[20,21,22]]};
    auto first=b.table[0];
    b.table[0]=b.table[1];
    auto bytes=view_mut(b.table[1],1,3);
    bytes[0]=42;
    #check(first[1]==11 && b.table[0][1]==21 && b.table[1][2]==22);
    return cast<i32>(b.table[1][1]);
}
"""


def nested_arrays():
    yield "matrix", MATRIX, 42
    yield "packed", PACKED, 42
    for i, (body, span) in enumerate([
        ("a[2][1/0]=1/0;", "a[2]"),
        ("a[1][3]=1/0;", "a[1][3]"),
        ("auto v=view(a[0],0,4);", "view(a[0],0,4)"),
    ]):
        text = "module grid;i32 main(){auto a=[[1,2,3],[4,5,6]];" + body + "return 0;}"
        yield f"matrix_guard{i}", text, ("T0006", span)


def wide_arrays():
    # New lengths preserve the low byte of the old representation. Check
    # distinct lengths with that same byte, and all three pointer modes.
    yield "wide_owner", f"""module owner;
type Row=u16[257];
type Alias=Row;
type Small=u16[1];
i32 read(Row* p,Small* small){{
    #check((*p).len==257 && (*small).len==1 && (*p)[0]==0);
    return cast<i32>((*p)[256]+(*small)[0]);
}}
void edit(mut Alias* p){{(*p)[256]=40;}}
i32 main(){{
    own Alias* p=alloc({table(257)});
    Small small=[2];
    #check((*p)[256]==256);
    edit(&mut *p);
    i32 answer=read(&*p,&small);
    free(p);
    return answer;
}}
""", 42
    # An element can be an interned row in either length band.
    rows = ",".join(f"[{i}]" for i in range(257))
    yield "wide_rows", f"""module rows;
type Row=i32[1];
type Grid=Row[257];
void change(mut Grid* p){{
    auto tail=view_mut(*p,255,257);
    #check(tail[1][0]==256);
    tail[1][0]=42;
}}
i32 main(){{Grid a=[{rows}];change(&mut a);return a[256][0];}}
""", 42
    # Negative callback type IDs must hash into the row buckets without
    # touching adjacent scratch. Nominal record and enum IDs stay distinct.
    def repeat(item):
        return "[" + ",".join([item] * 257) + "]"

    yield "wide_elements", f"""module elements;
type Op=fn(i32)->i32;
struct Cell{{i32 value;}};
enum Flag{{Off,On}};
i32 plus(i32 x){{return x+1;}}
i32 call(){{Op[257] fs={repeat("plus")};return fs[256](41);}}
i32 data(){{
    auto c=Cell{{value:42}};
    Cell[257] a={repeat("c")};
    auto p=&mut a;
    (*p)[0].value=0;
    return a[256].value;
}}
i32 main(){{
    Flag[257] f={repeat("Flag.On")};
    auto p=&f;
    #check((*p)[256]==Flag.On && call()==42);
    return data();
}}
""", 42
    numbers = table(512)
    text = f"""module limit;
type Wide=u16[512];
i32 main(){{
    Wide a={numbers};
    auto p=&mut a;
    auto tail=view_mut(*p,510,512);
    #check(tail[0]==510 && tail[1]==511);
    tail[1]=42;
    return cast<i32>(a[511]);
}}
"""
    yield "wide_limit", text, 42
    yield "wide_guard", text.replace("tail[1]=42;", "a[512]=1/0;"), ("T0006", "a[512]")

    # Retain the first four lengths with the same low byte. Keep the
    # aliases in one module, then borrow, mutate and release a
    # fourth-band value. No access mode can lose the upper length bits.
    yield "upper_owner", f"""module upper;
type Small=u16[1];
type First=u16[257];
type Second=u16[513];
type Last=u16[769];
usize size1(First* p){{return (*p).len;}}
usize size2(Second* p){{return (*p).len;}}
void setLast(mut Last* p){{
    auto tail=view_mut(*p,767,769);
    #check(tail[0]==767 && tail[1]==768);
    tail[1]=40;
}}
i32 read(Last* p,Small* q){{
    #check((*p).len==769 && (*q).len==1);
    return cast<i32>((*p)[768]+(*q)[0]);
}}
i32 main(){{
    own Last* p=alloc({table(769)});
    Small q=[2];
    setLast(&mut *p);
    i32 n=read(&*p,&q);
    free(p);
    return n;
}}
""", 42
    # Place the two signature tokens 521 apart. With respective high
    # length bits 2 and 1 these keys select one bucket. The second
    # lookup of F[513] must follow the low bits of the chain, without
    # interpreting its predecessor's length bits as a link.
    padding = "".join(f"type Pad{i}=i32;" for i in range(99)) + "type Single=i32[1];"
    yield "upper_chain", f"""module collide;
type F=fn(i32)->i32;
type First=F[513];
{padding}
type G=fn(i32)->i32;
type Second=G[257];
i32 plus(i32 x){{return x+1;}}
i32 main(){{
    F[513] a=[{','.join(['plus'] * 513)}];
    Second b=[{','.join(['plus'] * 257)}];
    #check(a.len==513 && b.len==257);
    return a[512](b[256](40));
}}
""", 42
    yield "upper_rows", f"""module rows;
type Row=i32[1];
type Grid=Row[769];
void change(mut Grid* p){{
    auto rows=view_mut(*p,767,769);
    #check(rows.len==2 && rows[1][0]==768);
    rows[1][0]=42;
}}
i32 main(){{
    Grid a=[{','.join(f'[{i}]' for i in range(769))}];
    change(&mut a);
    return a[768][0];
}}
""", 42
    # The inactive wide payload determines the size of an error
    # variant. Mutating the active tag cannot clobber its neighbor.
    yield "upper_tag", """module tags;
type Wide=u16[769];
type Maybe=Result<Wide,i32>;
void setCode(mut Maybe* ptr){*ptr=Err(42);}
i32 inspect(Maybe* ptr){
    match(*ptr){Ok(a)=>{return cast<i32>(a[768]);}Err(n)=>{return n;}}
}
i32 main(){
    Maybe tagged=Err(0);
    i32 neighbor=17;
    setCode(&mut tagged);
    #check(neighbor==17);
    return inspect(&tagged);
}
""", 42
    yield "upper_former", f"module former;i32 main(){{u16[513] a={table(513)};return 42;}}", 42
    # An array-returning function may spend all 1,024 temporary slots
    # on a single literal including the identifier. Pass the value to
    # a separate function to inspect its final element.
    yield "upper_slots", f"""module budget;
type End=u16[1023];
End make(){{return {table(1023)};}}
void inspect(End a){{#check(a.len==1023 && a[1022]==1022);}}
void exercise(){{inspect(make());}}
i32 main(){{exercise();return 42;}}
""", 42
    text = f"""module bound;
i32 main(){{
    u16[768] a={table(768)};
    #check(a.len==768 && a[767]==767);
    a[767]=42;
    return cast<i32>(a[767]);
}}
"""
    yield "upper_value", text, 42
    yield "upper_guard", text.replace("a[767]=42;", "a[768]=1/0;"), ("T0006", "a[768]")


def scoped_arrays():
    # The output lives across the whole literal. Its element temporaries
    # do not, including borrowed arguments and blocks that emit typedefs.
    def repeat(value, n=512):
        return ",".join([value] * n)

    text = f"""module order;
type Wide=i32[512];
type Read=fn_ref()->i32;
i32 invoke(Read f){{return f();}}
i32 tick(mut i32* n){{*n=*n+1;return *n;}}
i32 main(){{
    i32 n=39;
    i32 bias=41;
    auto f=fn[&bias]()->i32{{return bias;}};
    auto row=[42];
    Wide a=[tick(&mut n),invoke(borrow_fn(f)),tick(&mut n),
            view(row,0,1)[0],{repeat('0', 507)},tick(&mut n)];
    auto again=view(row,0,1);
    #check(a[0]==40 && a[1]==41 && a[2]==41 && a[3]==again[0] && n==42);
    return a[511];
}}
"""
    yield "wide_order", text, 42
    yield "wide_early_trap", text.replace("tick(&mut n),invoke(borrow_fn(f))", "1/0,2/0"), ("T0002", "1/0")
    yield "wide_nonnumeric", f"""module fields;
struct Cell{{i32 n;}};
type Fn=fn(i32)->i32;
enum State{{Off,On}};
i32 inc(i32 n){{return n+1;}}
i32 run(){{Fn[512] ops=[{repeat('inc')}];return ops[511](41);}}
bool yes(){{State[512] states=[{repeat('State.On')}];return states[511]==State.On;}}
bool flags(){{bool[512] f=[{repeat('true')}];return f[511];}}
i32 real(){{f64[512] v=[{repeat('42.0')}];return cast<i32>(v[511]);}}
i32 main(){{
    Cell c=Cell{{n:42}};
    Cell[512] a=[{repeat('c')}];
    c.n=0;
    #check(run()==42 && yes() && flags() && real()==42);
    return a[511].n;
}}
""", 42
    # A narrow outer dimension can still have a large logical result.
    # Reversing rows must read the old destination until both are ready.
    yield "wide_matrix", f"""module matrix;
type Row=u16[256];
type Table=Row[2];
Table make(){{return [{table(256)},{table(256)}];}}
void flip(mut Table* a){{*a=[(*a)[1],(*a)[0]];}}
i32 main(){{
    Table a=make();a[1][255]=42;
    flip(&mut a);
    #check(a[1][255]==255);
    return cast<i32>(a[0][255]);
}}
""", 42


def packed_grids():
    # Each 681-byte row needs 86 words, including a short final word.
    # The assignment must read all three rows before updating the grid.
    rows = [",".join(str((i+j) % 256) for i in range(681)) for j in range(3)]
    source = f"""module grids;
type Row=u8[681];
type Grid=Row[3];
Grid make(){{return [[{rows[0]}],[{rows[1]}],[{rows[2]}]];}}
i32 run(Grid a){{
    auto original=a;
    a=[a[2],a[0],a[1]];
    #check(a[0][680]==170 && a[1][680]==168 && a[2][680]==169);
    auto v=view_mut(a[1],679,681);
    v[1]=42;
    #check(original[1][680]==169 && a[2][0]==1);
    return cast<i32>(a[1][680]);
}}
i32 main(){{return run(make());}}
"""
    yield "packed_grid", source, 42
    yield "packed_grid_bounds", source.replace("v[1]=42", "v[2]=1/0"), ("T0006", "v[2]")

    # Two records fill the 2,048 logical cells. An index steps over
    # 128 words of packed bytes and one full trailing scalar.
    values = ",".join(str(i % 256) for i in range(1023))
    yield "packed_record_array", f"""module records;
struct Packet{{u8[1023] bytes;u64 tail;}};
type Pair=Packet[2];
Packet packet(u64 n){{return Packet{{bytes:[{values}],tail:n}};}}
Pair make(){{return [packet(3),packet(7)];}}
i32 main(){{
    own Pair* p=alloc(make());
    auto copy=*p;
    (*p)[1].bytes[1022]=35;
    #check(copy[1].bytes[1022]==254 && (*p)[0].tail==3);
    i32 value=cast<i32>((*p)[1].bytes[1022])+cast<i32>((*p)[1].tail);
    free(p);
    return value;
}}
""", 42


def packed_arrays():
    yield from packed_grids()
    # All eight lengths have the same low byte. Keep the high three
    # bits across by-value copies, pointer ranks and a final partial word.
    yield "packed_copies", f"module copies;i32 main(){{u8[256] a={table(256)};auto b=a;auto c=b;auto d=c;return 42;}}", 42
    ranks = "".join(f"type R{i}=u8[{1+i*256}];usize n{i}(R{i}* p){{return (*p).len;}}" for i in range(8))
    values = ",".join(str(i % 256) for i in range(1793))
    yield "packed_owner", f"""module owned;
{ranks}
void change(mut R7* p){{
    auto tail=view_mut(*p,1791,1793);
    #check(tail[0]==255 && tail[1]==0);
    tail[1]=42;
}}
i32 main(){{
    own R7* p=alloc([{values}]);
    #check(n7(&*p)==1793);
    change(&mut *p);
    auto code=cast<i32>((*p)[1792]);
    free(p);
    return code;
}}
""", 42
    # Equal widths in the tag cache and the old declaration-only marker
    # must not cause a cycle. Keep distinct adjacent layouts in one unit.
    values = ",".join(str(i % 256) for i in range(2048))
    source = f"""module packed;
type A=u8[2048];
type Tag=Result<A,u8>;
void accept(Option<Tag> value){{}}
A copy(A x){{x[2047]=42;return x;}}
i32 main(){{
    A a=[{values}];
    A b=copy(a);
    #check(a[2047]==255 && b.len==2048);
    return cast<i32>(b[2047]);
}}
"""
    yield "packed_value", source, 42
    yield "packed_guard", source.replace("x[2047]=42", "x[2048]=1/0"), ("T0006", "x[2048]")

    # All four upper length bits set. One byte vector costs 513 slots.
    # The callee mutates its own parameter and the caller retains its copy.
    values = ",".join(str(i % 256) for i in range(4096))
    source = f"""module full_width;
type A=u8[4096];
type Tag=Result<A,u8>;
void accept(Option<Tag> value){{}}
u8 last(A x){{x[4095]=42;return x[4095];}}
i32 run(A a){{
    auto v=last(a);
    #check(a[4095]==255 && a.len==4096);
    return cast<i32>(v);
}}
i32 main(){{return run([{values}]);}}
"""
    yield "full_width_value", source, 42
    yield "full_width_guard", source.replace("x[4095]=42", "x[4096]=1/0"), ("T0006", "x[4096]")

    # Keep all eight high bits distinct when the low byte is identical.
    # The last partial group still consumes one whole storage word.
    ranks = "".join(f"type R{i}=u8[{1+i*256}];usize n{i}(R{i}* p){{return (*p).len;}}" for i in range(256))
    values = ",".join(str(i % 256) for i in range(7937))
    source = f"""module upper;
{ranks}
type Full=u8[65536];
type Limit=Option<Full>;
void accept(Result<Limit,Full> value){{}}
i32 run(R31 a){{
    #check(n31(&a)==7937 && a[7935]==255 && a[7936]==0);
    auto v=view_mut(a,7935,7937);
    v[1]=42;
    return cast<i32>(v[1]);
}}
i32 main(){{return run([{values}]);}}
"""
    yield "packed_upper_value", source, 42
    yield "packed_upper_guard", source.replace("v[1]=42", "v[2]=1/0"), ("T0006", "v[2]")


def cases():
    yield "frame_reader", WIDE_PROGRAM, 42
    yield "frame_reader_32k", WIDE_PROGRAM.replace("16384", "32768"), 42
    yield "frame_reader_64k", WIDE_PROGRAM.replace("16384", "65536"), 42
    yield "frame_trap", WIDE_PROGRAM.replace("1,3),1", "1,3),2"), ("T0006", "bytes[i]")
    yield from scoped_arrays()
    yield from wide_arrays()
    yield "dispatch", "module example;i32 f(){return 42;} i32 main(){auto a=[f];return a[0]();}", 42
    # Pointer loans are available in the interpreter and static backends.
    yield "matrix_pointer", MATRIX.replace("auto v=view_mut(a[1]", "auto p=&mut a;auto v=view_mut((*p)[1]"), 42
    yield from array_fixtures()


def array_fixtures():
    yield from nested_arrays()
    yield from packed_arrays()
    yield "copy", COPY, 42
    yield "widths", widths(), 42
    yield "tables", tables(), 42
    yield "loops", LOOPS, 10000
    yield "slices", SLICES, 42
    yield "limbs", limbs(), 42
    yield "require", SLICES.replace("read(view(s,0,1))", "read(view(s,0,0))"), (
        "T0004", "#requires(x.len > 0)")
    for i, (body, code, span) in enumerate((
        ("return cells[18446744073709551615];", "T0006", "cells[18446744073709551615]"),
        ("cells[index()]=1/0; return 0;", "T0006", "cells[index()]"),
        ("return pick(true)[2];", "T0006", "pick(true)[2]"),
        ("cells[trouble()]=cells[2]; return 0;", "T0002", "1/0"),
        ("return pick(false)[trouble()];", "T0004", "#requires(good)"),
        ("auto n=pick(false).len; return 0;", "T0004", "#requires(good)"),
        ("auto n=[2/0,cells[index()]].len; return 0;", "T0002", "2/0"),
        ("cells[0]=cells[cells.len]; return 0;", "T0006", "cells[cells.len]"),
        ("return view(cells,2,2)[0];", "T0006", "view(cells,2,2)[0]"),
        ("auto x=view(cells,0,1);return view(x,0,2)[0];", "T0006", "view(x,0,2)"),
        ("auto n=view(cells,2,1).len;return 0;", "T0006", "view(cells,2,1)"),
        ("view_mut(cells,0,1)[1]=1/0;return 0;", "T0006", "view_mut(cells,0,1)[1]"),
        ("view_mut(cells,0,3)[trouble()]=0;return 0;", "T0006", "view_mut(cells,0,3)"),
        ("return view(cells,18446744073709551615,trouble())[0];", "T0002", "1/0"),
        ("return view(cells,0,18446744073709551615)[0];", "T0006", "view(cells,0,18446744073709551615)"),
    )):
        yield f"guard{i}", GUARDS.replace("BODY", body), (code, span)


def layout_widths(module):
    # --print-result links a separate checked decimal formatter. Verify
    # its two scratch cells separately so an extra user alloca of the
    # same size still fails the aggregate layout assertion.
    helper = rb"^define internal i64 @print156\([^\n]*\{\n.*?^}\n"
    matches = re.findall(helper, module, re.M | re.S)
    assert len(matches) == 1, "expected one result formatter"
    slot = rb"alloca i64, i64 (\d+)"
    assert re.findall(slot, matches[0]) == [b"2"]
    return set(re.findall(slot, module.replace(matches[0], b"", 1)))


def small_stack():
    _, hard = resource.getrlimit(resource.RLIMIT_STACK)
    resource.setrlimit(resource.RLIMIT_STACK, (512 * 1024, hard))


def compare(folder, env):
    out = folder / "program"
    for i, (name, text, expected) in enumerate(cases()):
        src = folder / (name + ".c100")
        src.write_text(text)
        status, streams = oracle(src, text, expected)
        modules = {run(cc, "emit-llvm", src, "--print-result", env=env) for cc in SEEDS}
        assert len(modules) == 1, name
        module, errors = modules.pop()
        assert not errors and b"#include" not in module and b"_start" in module
        if name in ("packed_grid", "packed_record_array"):
            # The outer copy and each element must use exactly the
            # charged physical widths, including per-row padding.
            widths = {b"258", b"86" if name == "packed_grid" else b"129"}
            assert layout_widths(module) == widths
            assert set(re.findall(rb"call void @copy_cells\(.*?, i64 (\d+)\)", module)) == widths
        for level in ("0", "2"):
            cc = SEEDS[(i + int(level)) % len(SEEDS)]
            args = (cc, "build", src, "--opt", level, "--print-result", "-o", out)
            if isinstance(expected, int):
                run(*args)
                assert run(out, status=status) == streams, (cc, level, name, "legacy")
                out.unlink()
            run(*args, "--native", env=env)
            result = subprocess.run([out], capture_output=True, timeout=30, env=env,
                                    preexec_fn=small_stack if name == "loops" else None)
            assert (result.returncode, result.stdout, result.stderr) == (status, *streams), (
                cc, level, name, result, streams)
            out.unlink()


def rejection(folder, env):
    src, out = folder / "bad.c100", folder / "app"
    out.write_bytes(b"before")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for i, (code, decl) in enumerate((
        ("E0400", "i32 main(){i32[2] a=[1];return 0;}"),
        ("E0400", "i32 main(){const auto a=[1];a[0]=2;return 0;}"),
        ("E0400", "i32 main(){i32[1] a=[1];bool b=false;return a[b];}"),
        ("E0401", "i32 main(){u8[1] bytes=[256];return 0;}"),
        ("E0400", "i32 f(){return 0;} i32 main(){auto a=[f];a[0]=42;return 0;}"),
        ("E0600", "#pure void bad(slice_mut<u8> x){x[0]=1;}i32 main(){return 42;}"),
        ("E0500", "slice<u8> bad(slice<u8> x){return x;}i32 main(){return 42;}"),
        ("E0500", "i32 main(){f64[1] a=[1];auto v=view(a,0,1);a[0]=2;return cast<i32>(v[0]);}"),
        ("E0400", "i32 main(){f32[1] a=[true];return 0;}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view(a,0,1);auto p=&mut v[0];return *p;}"),
        ("E0400", "i32 main(){auto a=[1];auto v=view(a,0,1);v[0]=1;return 0;}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view(a,0,1);a[0]=2;return v[0];}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view(a,0,1);auto w=view_mut(v,0,1);return w[0];}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view_mut(a,0,1);auto w=v;return w[0];}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view_mut(a,0,1);auto w=view_mut(v,0,1);"
                  "v[0]=1;return w[0];}"),
        ("E0500", "i32 main(){auto a=[1];auto v=view(a,0,1);auto w=[v];return 0;}"),
        ("E0500", "i32 main(){auto v=view([1],0,1);return v[0];}"),
        ("E0500", "i32 two(slice_mut<i32> a,slice_mut<i32> b){return 0;}"
                  "i32 main(){auto a=[1];auto v=view_mut(a,0,1);return two(v,v);}"),
        ("E0200", f"i32 main(){{u16[1025] a={table(1025)};return 42;}}"),
        ("E0200", f"type T=u16[1024];T make(){{return {table(1024)};}}i32 main(){{return 42;}}"),
        ("E0400", "u16[513] bad(u16[769] a){return a;}i32 main(){return 42;}"),
        ("E0400", "type A=u16[513];type B=u16[769];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "void f(Option<u16[513]> p){}void g(Option<u16[769]> p){f(p);}i32 main(){return 42;}"),
        # Two wide simultaneous values still exceed the independent
        # 1024 temporary slots, even with scoped literal elements.
        ("E0200", f"i32 main(){{i32 n=0;i32[512] a=[{','.join(['n']*512)}];auto b=a;return 42;}}"),
        ("E0400", f"i32 main(){{u16[257] a={table(257)};u16[1] b=a;return 42;}}"),
        ("E0500", f"i32 main(){{u16[512] a={table(512)};auto p=&a;a[511]=1;return cast<i32>((*p)[0]);}}"),
        ("E0200", f"i32 main(){{u16[256] a={table(256)};auto b=a;auto c=b;auto d=c;return 42;}}"),
        ("E0200", "void f(u8[2041] x){auto a=x;auto b=x;auto c=x;auto d=x;}i32 main(){return 42;}"),
        ("E0400", "type A=u8[769];type B=u8[1793];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "type A=u8[257];type B=u8[4353];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "type A=u8[257];type B=u8[2305];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "type A=u8[257];type B=u8[8449];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "type A=u8[8192];type B=u8[16384];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0400", "type A=u8[16384];type B=u8[32768];void f(A* p){}void g(B* p){f(p);}i32 main(){return 42;}"),
        ("E0200", "void f(u8[65537] x){} i32 main(){return 42;}"),
        # Include every discriminant and the wider alternative. A large
        # declaration may still be checked without materializing a row.
        ("E0200", "void f(Option<i32>[32769] x){}i32 main(){return 42;}"),
        ("E0200", "type T=Result<u8,Option<u8>>;void f(T[21846] x){}i32 main(){return 42;}"),
        ("E0400", "type T=Option<i32>[576460752303423488];i32 main(){return 42;}"),
        ("E0400", "type T=Option<i32>[0];i32 main(){return 42;}"),
        ("E0400", "type T=Option<i32>[2];type U=Option<u32>[2];void f(T t){U u=t;}i32 main(){return 42;}"),
        ("E0400", "type T=Option<u8[3]>[2];type U=Option<u16[3]>[2];void f(T t){U u=t;}i32 main(){return 42;}"),
        ("E0400", "i32 main(){Option<u8[3]>[2] a=[None,Some([1,2,true])];return 42;}"),
        ("E0500", "void f(Option<u8[3]>[2] a){auto v=view_mut(a,0,2);a[1]=None;v[0]=None;}i32 main(){return 42;}"),
        ("E0500", "void f(Option<u8[3]>[2] a){auto p=&a[0];a[0]=None;auto b=*p;}i32 main(){return 42;}"),
        ("E0400", "struct R{u8 a;};struct S{u8 a;};void f(Option<R>[2] a){Option<S>[2] b=a;}i32 main(){return 42;}"),
        ("E0500", "struct R{u8 a;};void f(Option<R>[2] a){auto v=view_mut(a,0,2);a[1]=None;v[0]=None;}i32 main(){return 42;}"),
        ("E0200", "type A=Option<R>[1];struct R{u64[1024] x;};void f(A a){}i32 main(){return 42;}"),
        ("E0200", "type A=Option<R>[1];struct R{u64[1024] x;};void f(A* a){}i32 main(){return 42;}"),
        ("E0200", "type A=Option<R>[1];struct R{u64[1024] x;};void f(slice<A> a){}i32 main(){return 42;}"),
        ("E0200", "type A=Option<R>[1];struct R{u64[1024] x;};i32 main(){A a=[None];return 42;}"),
        ("E0200", "type A=R[1];struct R{u64[1024] x;};void f(A a){}i32 main(){return 42;}"),
        ("E0400", "type R=Option<i32>[2];type S=Option<u32>[2];void f(Result<R,bool>[2] a){"
                  "Result<S,bool>[2] b=a;}i32 main(){return 42;}"),
        ("E0500", "type R=Option<i32>[2];void f(Result<R,bool>[2] a){"
                  "auto v=view_mut(a,0,2);a[1]=Err(true);v[0]=Err(false);}i32 main(){return 42;}"),
        ("E0200", "type T=Option<u8[65537]>[2];void f(T value){}i32 main(){return 42;}"),
        ("E0200", "type T=Option<u8[65537]>[2];void f(T* p){}i32 main(){return 42;}"),
        ("E0200", "type T=Option<u8[65537]>[2];void f(slice<T> v){}i32 main(){return 42;}"),
        ("E0400", "type R=Option<i32>[2];i32 main(){own R* p=alloc([None]);free(p);return 42;}"),
        ("E0400", "type Op=fn(i32)->i32;type R=Option<Op>[2];i32 main(){i32 n=42;"
                  "own R* p=alloc([None,Some(fn[n](i32 v)->i32{return n+v;})]);free(p);return 42;}"),
        ("E0500", "type R=Option<i32>[2];i32 main(){own R* p=alloc([None,Some(42)]);"
                  "auto v=&*p;free(p);auto row=*v;return 42;}"),
        ("E0200", "type A=Result<R,u8[65537]>[2];struct R{i32 x;};void f(A a){}i32 main(){return 42;}"),
        ("E0200", "type A=Result<R,u8[65537]>[2];struct R{i32 x;};i32 main(){Option<A> x=None;return 42;}"),
        ("E0400", "i32 main(){auto a=[None,Some(1)];return 42;}"),
        ("E0400", "i32 main(){Option<i32>[2] a=[None,Some(true)];return 42;}"),
        ("E0500", "type T=Option<own i32*>[2];i32 main(){return 42;}"),
        ("E0500", "type T=Option<fn_ref(i32)->i32>[2];i32 main(){return 42;}"),
        ("E0500", "i32 main(){Option<i32>[2] a=[None,Some(1)];auto b=view_mut(a,0,2);a[1]=None;b[0]=None;return 42;}"),
        ("E0500", "type Row=u8[512];type Grid=Row[2];void f(Grid x){auto y=x;"
                  "auto v=view_mut(y[0],0,1);y[1][0]=7;v[0]=9;}i32 main(){return 0;}"),
        ("E0200", "type Row=u8[1017];void f(Row[2] x){auto a=x;auto b=x;auto c=x;auto d=x;}"
                  "i32 main(){return 42;}"),
    )):
        src.write_text("module unsupported; " + decl)
        run(ZERO, "check", src, status=int(code in ("E0400", "E0401", "E0500", "E0600")))
        for cc in SEEDS:
            for args in [("emit-llvm", src), ("build", src, "--native", "-o", out)]:
                text, errors = run(cc, *args, "--json", status=1, env=blocked)
                reply = json.loads(text)
                assert not errors and not reply["ok"] and reply["diagnostics"][0]["code"] == code, (
                    cc, i, reply, errors)
                assert out.read_bytes() == b"before"


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="array values ") as tmp:
        compare(Path(tmp), env)
        rejection(Path(tmp), env)
    print("Seed LLVM arrays, slices, copies, bounds, loop storage and refusals passed")


if __name__ == "__main__":
    main()
