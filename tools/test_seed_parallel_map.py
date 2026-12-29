"""Checked parallel jobs, exact trap order, loans and installation on stages 1–3."""
from itertools import product
from pathlib import Path
import os
import shutil
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, run

ZERO, *SEEDS = STAGES
BATCH = (ROOT / "examples/parallel/batch.c100").read_text()
ORDERED = BATCH.replace("#requires(x <= 4294967290)",
                        "#requires(x != 1) #requires(x != 4) #requires(x <= 4294967290)")
TRY = (ROOT / "examples/parallel/try_map.c100").read_text()
TRY_CALL = "parallel_try_map(view(input, 0, 4), view_mut(output, 0, 4), normalize, 3)"
# Each failed precondition yields a different source interval. A lower
# cancellation index must suppress either failure, a later one cannot.
TRY_ORDER = TRY.replace("#requires(x < 1000)",
                        "#requires(x != 98) #requires(x != 99) #requires(x < 1000)")
TRY_WORKER = """module worker;
pub #pure #terminates Option<i8> signed_copy(i8 x){return Some(x);}
"""
TRY_WORDS = """module optional;
import worker;
#pure #terminates Option<bool> nonzero(u64 x){return Some(x!=0);}
#pure #terminates Option<f32> raw(f32 x){return Some(x);}
#pure #terminates Option<u64> bits(f64 x){return Some(f64_bits(x));}
#pure #terminates Option<u8> filter(u8 x) #requires(x!=255) {
    if(x==0){return None;}
    return Some(x);
}
usize width(mut usize* n){*n=*n+1;return *n;}
Result<usize,usize> collect(slice<u8> src,slice_mut<u8> dst,usize w){
    usize n=parallel_try_map(src,dst,filter,w)?;
    dst[0]=42;
    return Ok(n);
}
i32 main(){
    i8[3] input=[-128,0,127];
    i8[4] copied=[1,1,1,1];
    usize count=0;
    auto batch=(parallel_try_map)(view(input,0,3),view_mut(copied,1,4),worker.signed_copy,width(&mut count));
    match(batch){Ok(n)=>{#check(n==3 && count==1);}Err(i)=>{return 1;}}
    #check(copied[0]==1 && copied[1]==-128 && copied[2]==0 && copied[3]==127);
    f64[2] dbl=[0.0,-0.0];
    u64[2] encoded=[7,7];
    match(parallel_try_map(view(dbl,0,2),view_mut(encoded,0,2),bits,16)){
        Ok(n)=>{#check(n==2 && encoded[0]==0 && encoded[1]==9223372036854775808);}
        Err(i)=>{return 2;}
    }
    bool[2] flags=[true,false];
    match(parallel_try_map(view(encoded,0,2),view_mut(flags,0,2),nonzero,2)){
        Ok(n)=>{#check(n==2 && !flags[0] && flags[1]);}
        Err(i)=>{return 3;}
    }
    f32[2] words=[-0.0,f32_from_bits(2143289357)];
    f32[2] updated=[0,0];
    match(parallel_try_map(view(words,0,2),view_mut(updated,0,2),raw,1)){
        Ok(n)=>{#check(n==2 && f32_bits(updated[0])==2147483648 && f32_bits(updated[1])==2143289357);}
        Err(i)=>{return 4;}
    }
    u8[4] data=[255,3,0,255];
    u8[3] dst=[1,2,3];
    match(collect(view(data,1,4),view_mut(dst,0,3),16)){
        Err(i)=>{#check(i==1 && dst[0]==1 && dst[1]==2 && dst[2]==3);}
        Ok(n)=>{return 5;}
    }
    data[2]=4;
    data[3]=5;
    match(collect(view(data,1,4),view_mut(dst,0,3),2)){
        Err(i)=>{return 6;}
        Ok(n)=>{#check(n==3 && dst[0]==42 && dst[1]==4 && dst[2]==5);}
    }
    match(parallel_try_map(view(data,0,0),view_mut(dst,0,0),filter,1)){
        Err(i)=>{return 7;}
        Ok(n)=>{#check(n==0 && dst[0]==42);}
    }
    return 0;
}
"""
RAW_BITS = """module raw;
#pure #terminates u64 identity(f64 x){return f64_bits(x)+0;}
#pure #terminates Option<u32> copy(f32 x){return Some(1*f32_bits(x));}
i32 main(){
    f64[2] a=[-0.0,f64_from_bits(18446744073709551615)];
    u64[2] b=[0,0];
    parallel_map(view(a,0,2),view_mut(b,0,2),identity,2);
    #check(b[0]==9223372036854775808 && b[1]==18446744073709551615);
    f32[2] c=[-0.0,f32_from_bits(4294967295)];
    u32[2] d=[0,0];
    match(parallel_try_map(view(c,0,2),view_mut(d,0,2),copy,2)) {
        Ok(count)=>{#check(count==2);}
        Err(index)=>{return 1;}
    }
    #check(d[0]==2147483648 && d[1]==4294967295);
    return 0;
}
"""
SCALARS = """module words;
#pure #terminates bool is_finite(f64 x){return finite(x);}
#pure #terminates u32 bits(f32 x){return f32_bits(x);}
#pure #terminates f32 affine(f32 x){return fma(x,2.0,1.0);}
#pure #terminates i8 signed_copy(i8 x){return x;}
#pure #terminates bool flip(bool x){return !x;}
usize width(mut usize* count){*count=*count+1;return *count;}
i32 main(){
    f64[4] data=[-0.0,1.0/0.0,0.0/0.0,1.0];
    bool[4] out=[false,false,false,false];
    auto src=view(data,0,4);
    auto dst=view_mut(out,0,4);
    parallel_map(src,dst,is_finite,2);
    #check(out[0] && !out[1] && !out[2] && out[3]);
    bool[4] flipped=[false,false,false,false];
    parallel_map(view(out,0,4),view_mut(flipped,0,4),flip,16);
    #check(!flipped[0] && flipped[1] && flipped[2] && !flipped[3]);
    f32[2] words=[-0.0,f32_from_bits(2143289357)];
    u32[2] enc=[0,0];
    parallel_map(view(words,0,2),view_mut(enc,0,2),bits,1);
    #check(enc[0]==2147483648 && enc[1]==2143289357);
    f32[2] updated=[0,0];
    parallel_map(view(words,0,2),view_mut(updated,0,2),affine,2);
    #check(updated[0]==1.0 && !finite(updated[1]));
    i8[3] input=[-128,0,127];
    i8[4] copied=[1,1,1,1];
    usize count=0;
    (parallel_map)(view(input,0,3),view_mut(copied,1,4),signed_copy,width(&mut count));
    #check(count==1 && copied[0]==1 && copied[1]==-128 && copied[2]==0 && copied[3]==127);
    return 0;
}
"""


# At caller depth 511 the worker can enter, but a nested helper traps.
# Reverse the failure race and verify that input order still wins.
DEPTH_RACE = """module budget;
#pure #terminates i32 keep(i32 x){return x;}
#pure #terminates Option<i32> maybe(i32 x){
    if(x==0){return None;}if(x==1){return Some(x);}
    return Some(keep(x));
}
i32 descend(i32 n){
    if(n>0){return descend(n-1);}
    auto src=[1,SOURCE];
    auto dst=[0,8,9];
    auto status=parallel_try_map(view(src,0,3),view_mut(dst,0,3),maybe,3);
    match(status){Ok(nItems)=>{return 1;} Err(i)=>{#check(i==1);}}
    #check(dst[0]==0 && dst[1]==8);
    return 42;
}
i32 main(){return descend(509);}
"""


def depth_cases():
    # Count main, descend and its n recursive entries. Width two starts
    # forked workers. Each must see the same budget as the serial path.
    for optional in (False, True):
        if optional:
            worker = "Option<i32> keep(i32 x){return Some(x);}"
            invoke = ("auto status=parallel_try_map(ARGS);"
                      "match(status){Ok(nItems)=>{#check(nItems==NITEMS);}Err(i)=>{return 1;}}")
        else:
            worker = "i32 keep(i32 x){return x;}"
            invoke = "parallel_map(ARGS);"
        source = ("module depth;#pure #terminates " + worker +
                  "i32 descend(i32 n){if(n>0){return descend(n-1);}"
                  "auto src=[42,7];auto dst=[1,2];" + invoke +
                  "return dst[0];}i32 main(){return descend(RECUR);}")
        for width in (1, 2):
            for depth, count, expected in (
                (511, 2, 42), (512, 2, "T0011"), (512, 0, 1),
            ):
                args = f"view(src,0,{count}),view_mut(dst,0,{count}),keep,{width}"
                text = source.replace("ARGS", args).replace("NITEMS", str(count))
                yield f"depth_{depth}_{optional}_{width}_{count}", text.replace("RECUR", str(depth-2)), expected


    yield "depth-cancel", DEPTH_RACE.replace("SOURCE", "0,2"), 42
    yield "depth-trap", DEPTH_RACE.replace("SOURCE", "2,0"), "T0011"


def execute(src, out, text, trap=None, entry=None, expected=0):
    src.write_text(text)
    check(src)
    args = ["--async", entry] if entry else []
    status = 101 if trap else expected
    reference = run(ZERO, "run", src, *args, status=status)
    if trap:
        assert reference[1].startswith(trap + b" at ["), reference
    generated = {run(cc, "emit-c", src, *args, env=NO_TOOLS)[0] for cc in SEEDS}
    assert len(generated) == 1
    for cc in SEEDS:
        for opt in ("0", "2"):
            run(cc, "build", src, *args, "--opt", opt, "-o", out)
            for _ in range(5 if trap == b"T0004" else 1):
                assert run(out, status=status, env=NO_TOOLS) == reference, (cc, opt, text)


WHOLE_MIXED = """module mixed;
#pure #terminates u32 widen(u8 a) { return cast<u32>(a); }
#pure #terminates u8 keep(u8 a) { return a; }
#pure #terminates Option<u32> maybe(u8 a) {
    if(a==2){return None;}
    return Some(cast<u32>(a));
}
usize width(mut usize* seen){*seen=*seen+1;return 2;}
void views(slice<u8> src,slice_mut<u32> dst){parallel_map(src,dst,widen);}
i32 main(){
    u8[3] a=[3,2,5];
    u8[3] b=[0,0,0];
    u32[3] out=[7,8,9];
    match(parallel_try_map(a,out,maybe)) {
        Ok(n)=>{return 1;}
        Err(i)=>{#check(i==1);}
    }
    #check(out[0]==7 && out[1]==8 && out[2]==9);
    (parallel_map)((a),(b),keep);
    #check(b[0]==3 && b[1]==2 && b[2]==5);
    usize count=0;
    parallel_map(view(b,0,3),out,widen,width(&mut count));
    #check(count==1 && out[0]==3 && out[1]==2 && out[2]==5);
    b[1]=6;
    parallel_map(b,view_mut(out,0,3),widen);
    #check(out[1]==6);
    views(view(a,0,3),view_mut(out,0,3));
    #check(out[1]==2);
    a[1]=0;
    match(parallel_try_map(a,out,maybe,2)) {
        Ok(n)=>{#check(n==3);}
        Err(i)=>{return 2;}
    }
    #check(out[0]==3 && out[1]==0 && out[2]==5);
    return 0;
}
"""


RETURNED = """module returned;

#pure #terminates
u32 widen(u8 x) {
    return cast<u32>(x);
}

#pure #terminates
u8 keep(u8 x) {
    return x;
}

#pure #terminates
bool small(u32 x) {
    return x < 5;
}

i32 main() {
    u8[5] input = [5, 4, 1, 2, 3];
    auto output = parallel_map(input, widen);
    u32[5] expected = [0, 0, 0, 0, 0];
    parallel_map(input, expected, widen);
    auto flags = parallel_map(output, small);
    auto packed = parallel_map(input, keep);
    usize i = 0;
    while (i < 5) {
        #check(output[i] == expected[i]);
        #check(flags[i] == (output[i] < 5));
        #check(packed[i] == input[i]);
        i = i + 1;
    }
    output[0] = 10;
    #check(input[0] == 5 && expected[0] == 5);
    return 0;
}
"""
RETURN_CALL = "parallel_map(input, add_five)"
RETURN_BATCH = BATCH.replace("    u32[5] output = [0, 0, 0, 0, 0];\n", "").replace(
    "parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3)",
    "auto output = " + RETURN_CALL)


SIBLINGS = """module siblings;

#pure #terminates
u8 bump(u8 x) #requires(x < 255) {
    return x + 1;
}

#pure #terminates
Option<u8> keep(u8 x) {
    if (x == 0) {
        return None;
    }
    return Some(x);
}

#pure #terminates
u32 word(u32 x) {
    return x;
}

usize width(mut usize* n) {
    *n = *n + 1;
    return *n;
}

i32 main() {
    u8[8] a = [2, 0, 4, 55, 66, 77, 88, 99];
    usize calls = 1;
    parallel_map(view(a, 0, 3), view_mut(a, 3, 6), bump, width(&mut calls));
    #check(calls == 2 && a[0] == 2 && a[1] == 0 && a[2] == 4);
    #check(a[3] == 3 && a[4] == 1 && a[5] == 5 && a[6] == 88);
    match (parallel_try_map(view(a, 0, 3), view_mut(a, 5, 8), keep, 3)) {
        Ok(n) => { return 1; }
        Err(i) => { #check(i == 1); }
    }
    #check(a[5] == 5 && a[6] == 88 && a[7] == 99);
    match (parallel_try_map((view)(a, 3, 6), ((view_mut)((a), (0), 3)), keep)) {
        Ok(n) => { #check(n == 3); }
        Err(i) => { return 2; }
    }
    #check(a[0] == 3 && a[1] == 1 && a[2] == 5 && a[3] == 3);
    u32[6] b = [1, 2, 3, 4, 5, 6];
    parallel_map(view(b, 4, 6), view_mut(b, 1, 3), word, 2);
    #check(b[0] == 1 && b[1] == 5 && b[2] == 6);
    #check(b[3] == 4 && b[4] == 5 && b[5] == 6);
    return 0;
}
"""


INDEXED_BODY = "output[position] = add_five(input[position]);"
INDEXED_CALL = "parallel for (position in input, 3) { " + INDEXED_BODY + " }"
INDEXED = BATCH.replace("parallel_map(view(input, 0, 5), view_mut(output, 0, 5), add_five, 3);", INDEXED_CALL)


IN_PLACE = INDEXED.replace("    u32[5] output = [0, 0, 0, 0, 0];\n", "").replace("output", "input")
IN_PLACE_CALL = INDEXED_CALL.replace("output", "input")
IN_PLACE_PACKED = """module packed;
#pure #terminates u8 flip(u8 x){return 255-x;}
#pure #terminates f64 keep(f64 x){return x;}
i32 main(){
    u8[9] a=[0,1,2,3,4,5,6,7,255];
    usize lanes=3;
    usize turn=0;
    while(turn<2){
        parallel for (i in a, lanes) { a[i]=flip(a[i]); }
        if(turn==0){#check(a[0]==255 && a[1]==254 && a[7]==248 && a[8]==0);}
        turn=turn+1;
    }
    #check(a[0]==0 && a[1]==1 && a[7]==7 && a[8]==255);
    f64[2] b=[-0.0,f64_from_bits(18446744073709551615)];
    parallel for (i in b) { b[i]=keep(b[i]); }
    #check(f64_bits(b[0])==9223372036854775808 && f64_bits(b[1])==18446744073709551615);
    return 0;
}
"""


# Single-module native profiles must exercise the same checked policy as
# the installed, imported example. Its dispatcher calls two distinct jobs.
JOBS = (ROOT / "std/workers.c100").read_text().replace("module std.workers;", "module jobs;")
JOBS += (ROOT / "examples/lanes.c100").read_text().split("import std.workers;")[1].split(
    "i32 main()")[0].replace("workers.", "")
JOBS += """
u64 capture(mut u32* order,u16 slot,u8 op,u32 word){
    *order=*order*10+cast<u32>(slot)+1;
    return make_job(slot,op,word);
}
usize choose(mut u32* order){*order=*order*10+3;return 2;}
void invalid_pair(u64 a,u64 b,u64 x,u64 y,usize expected){
    u64[2] req=[a,b];
    u64[2] resp=[x,y];
    u32[2] out=[97,98];
    match(join_jobs(view(req,0,2),view_mut(resp,0,2),view_mut(out,0,2))){
        Ok(n)=>{#check(false);}
        Err(k)=>{#check(k==expected);}
    }
    #check(out[0]==97 && out[1]==98 && resp[0]==x && resp[1]==y);
}
#pure #terminates
Option<u64> cancel_first(u64 ticket) #requires(ticket != 281479271677970) {
    if(job_kind(ticket)==0){return None;}
    return Some(ticket);
}
i32 main(){
    u32 order=0;
    u64[2] req=[capture(&mut order,0,0,84),capture(&mut order,1,1,18)];
    u64[2] resp=[0,0];
    u32[2] out=[97,98];
    #check(order==12 && req[0]==84 && req[1]==281479271677970);
    parallel_map(req,resp,dispatch,choose(&mut order));
    #check(order==123);
    u64 first=resp[0];
    u64 last=resp[1];
    invalid_pair(req[0],req[1],first,0,1);
    invalid_pair(req[0],req[1],first,first,1);
    invalid_pair(req[0],req[1],last,first,0);
    invalid_pair(req[0],req[1],first,finish_job(make_job(1,2,18),1),1);
    invalid_pair(req[0],req[0],first,first,1);
    invalid_pair(req[0],last,first,last,1);
    #check(finish_job(first,42)==0 && finish_job(18446744073709551615,0)==0);
    u64 maximum=make_job(65535,255,4294967295);
    #check(job_data(maximum)==4294967295 && job_kind(maximum)==255);
    match(join_jobs(view(req,0,2),view_mut(resp,0,1),view_mut(out,0,2))){
        Ok(n)=>{return 1;}Err(k)=>{#check(k==65536 && resp[0]==first && out[0]==97);}
    }
    match(join_jobs(view(req,0,2),view_mut(resp,0,2),view_mut(out,0,2))){
        Err(k)=>{return 2;}Ok(n)=>{#check(n==2 && resp[0]==0 && resp[1]==0);}
    }
    match(join_jobs(view(req,0,2),view_mut(resp,0,2),view_mut(out,0,2))){
        Ok(n)=>{return 3;}Err(k)=>{#check(k==0);}
    }
    match(join_jobs(view(req,0,0),view_mut(resp,0,0),view_mut(out,0,0))){
        Err(k)=>{return 4;}Ok(n)=>{#check(n==0);}
    }
    match(parallel_try_map(req,resp,cancel_first,2)){
        Ok(n)=>{return 5;}Err(k)=>{#check(k==0 && resp[0]==0 && resp[1]==0);}
    }
    #check(out[0]==42 && out[1]==1);
    return 0;
}
"""


PAIR_CALL = "parallel { left = job(a); right = job(b); }"
PAIR = """module pair;
#pure #terminates i32 job(i32 n) #requires(n<100) {return n+1;}
i32 main(){
    const i32 a=31;
    i32 b=9;
    i32 left=0;
    i32 right=0;
    parallel { left = job(a); right = job(b); }
    #check(left==32 && right==10);
    return 0;
}
"""
PAIR_DISTINCT = PAIR.replace("i32 main()", """#pure #terminates i32 other(i32 n) #requires(n<99) {return n+2;}
i32 main()""").replace("job(b)", "other(b)").replace("right==10", "right==11")
PAIR_PACKED = """module packed;
#pure #terminates u8 scale(bool b){if(b){return 255;}return 42;}
#pure #terminates bool flip(u8 b){return b==42;}
void run(bool a,bool b){
    u8 x=0;
    u8 y=0;
    parallel { x=scale(a); y=scale(b); }
    #check(x==255 && y==42);
    parallel { a=flip(x); b=flip(y); }
    #check(!a && b);
}
i32 main(){
    i32 parallel=2;
    while(parallel>0){run(true,false);parallel=parallel-1;}
    return 0;
}
"""


def whole_cases():
    yield "pair-distinct", PAIR_DISTINCT, 0
    # Equal inputs still select the arm by claim index. Repeated batches
    # must not retain the preceding table when the worker order changes.
    yield "pair-switch", PAIR_DISTINCT.replace("    return 0;", """
    parallel { left=other(b); right=job(b); }
    #check(left==11 && right==10);
    parallel { left=job(b); right=job(b); }
    #check(left==10 && right==10);
    return 0;"""), 0
    yield "pair-bytes", PAIR_PACKED.replace("void run", """
#pure #terminates u8 lower(bool b){if(b){return 1;}return 42;}
void run""").replace("y=scale(b)", "y=lower(a)").replace("y==42", "y==1").replace(
        "!a && b", "!a && !b"), 0
    yield "pair-ordered", PAIR_DISTINCT.replace("#requires(n<100)", "#requires(n<31)").replace(
        "#requires(n<99)", "#requires(n<9)"), "T0004"
    yield "pair-second", PAIR_DISTINCT.replace("#requires(n<99)", "#requires(n<9)"), "T0004"
    yield "pair", PAIR, 0
    yield "pair-packed", PAIR_PACKED, 0
    yield "pair-trap", PAIR.replace("#requires(n<100)",
        "#requires(n!=9) #requires(n!=31) #requires(n<100)"), "T0004"
    yield "pair-late", PAIR.replace("#requires(n<100)", "#requires(n!=9) #requires(n<100)"), "T0004"
    yield "pair-scope", PAIR.replace("i32 main()", "void parallel_map(){} i32 main()").replace(
        PAIR_CALL, "if(false){" + PAIR_CALL + "} #check(left==0 && right==0);" +
        PAIR_CALL.replace("job(b)", "job(a)") + " #check(right==32);" + PAIR_CALL), 0
    yield "jobs", JOBS, 0
    yield "jobs-trap", JOBS.replace("dispatch(u64 ticket) {",
        "dispatch(u64 ticket) #requires(ticket!=281479271677970) #requires(ticket!=84) {"), "T0004"
    yield "inplace", IN_PLACE, 0
    yield "inplace-packed", IN_PLACE_PACKED, 0
    # Item zero would change from zero to five. Later jobs fail with
    # distinct spans. Keep the complete pre-call destination on failure.
    yield "inplace-trap", IN_PLACE.replace("[5, 4, 1", "[0, 4, 1").replace(
        "#requires(x <= 4294967290)", "#requires(x != 1) #requires(x != 4) #requires(x <= 4294967290)"), "T0004"
    yield "inplace-width", IN_PLACE.replace("input, 3", "input, 0"), "T0006"
    yield "indexed", INDEXED, 0
    yield "indexed-trap", INDEXED.replace("#requires(x <= 4294967290)",
        "#requires(x != 1) #requires(x != 4) #requires(x <= 4294967290)"), "T0004"
    yield "indexed-width", INDEXED.replace("input, 3", "input, 17"), "T0006"
    # No global keyword or implicit call through a shadowable name.
    # An untaken loop with zero width must not launch or trap.
    yield "indexed-scope", INDEXED.replace("i32 main()",
        "usize parallel_map(usize n){return n;}i32 main()").replace(INDEXED_CALL,
        "usize parallel=2; usize for=parallel_map(parallel); usize in=for; "
        "if(false){" + INDEXED_CALL.replace(", 3", ", 0") + "}" +
        INDEXED_CALL.replace(", 3", "") + INDEXED_CALL.replace(", 3", ", in") +
        "usize position=1; #check(position==1);"), 0
    yield "siblings", SIBLINGS, 0
    # Item zero succeeds but must never publish its nonzero byte when
    # item one traps. The direct LLVM test watches that destination.
    yield "siblings-trap", SIBLINGS.replace("[2, 0, 4, 55,", "[2, 255, 4, 0,"), "T0004"
    yield "siblings-length", SIBLINGS.replace("view_mut(a, 3, 6)", "view_mut(a, 3, 7)"), "T0006"
    yield "siblings-width", SIBLINGS.replace("width(&mut calls)", "0"), "T0006"
    yield "returned", RETURN_BATCH, 0
    yield "returned-widths", RETURNED, 0
    yield "returned-parentheses", RETURN_BATCH.replace(RETURN_CALL, "((parallel_map)(input,add_five))"), 0
    yield "returned-trap", RETURN_BATCH.replace("x <= 4294967290", "x <= 4"), "T0004"
    # A three-argument call requests one worker. The four-argument form
    # selects exactly the same limits, checks and publication policy as views.
    pair = "view(input, 0, 5), view_mut(output, 0, 5)"
    whole = BATCH.replace(pair, "(input), (output)")
    yield "whole", whole, 0
    yield "mixed-width", WHOLE_MIXED, 0
    yield "one", whole.replace("add_five, 3", "add_five"), 0
    yield "short-cancel", TRY.replace("view(input, 0, 4), view_mut(output, 0, 4)", "input, output").replace(
        "normalize, 3", "normalize"), 0
    yield "mixed", BATCH.replace("view(input, 0, 5)", "input").replace("add_five, 3", "add_five"), 0
    yield "whole-width", whole.replace("add_five, 3", "add_five, 0"), "T0006"
    mismatch = whole.replace("u32[5] output = [0, ", "u32[4] output = [").split("#check")[0]
    yield "whole-mismatch", mismatch + "return 0;}", "T0006"
    yield "short-trap", ORDERED.replace(pair + ", add_five, 3", "input, output, add_five"), "T0004"


def sibling_intervals(src):
    # Enumerate all 256 pairs of endpoints on a three-element array.
    # The oracle builds index sets independently of the interval proof.
    for op, result, value, assign in (
        ("parallel_map", "u8", "x", ""),
        ("parallel_try_map", "Option<u8>", "Some(x)", "auto status="),
    ):
        header = (f"module matrix;#pure #terminates {result} job(u8 x){{return {value};}}"
                  f"void run(u8[3] x){{{assign}{op}(")
        for a, b, c, d in product(range(4), repeat=4):
            reads, writes = set(range(a,b)), set(range(c,d))
            allowed = reads and writes and reads.isdisjoint(writes)
            src.write_text(header + f"view(x,{a},{b}),view_mut(x,{c},{d}),job,3);}}")
            check(src, None if allowed else "E0500", stages=(ZERO, SEEDS[-1]))


def sibling_rejections(reject):
    for op, result, value, assign in (
        ("parallel_map", "u8", "x", ""),
        ("parallel_try_map", "Option<u8>", "Some(x)", "auto status="),
    ):
        header = ("module sibling;#pure #terminates " + result + " job(u8 x){return " + value + ";}"
                  "usize write(slice_mut<u8> a){a[0]=7;return 1;}"
                  "usize bound(){return 2;}void f(usize i){u8[4] a=[1,2,3,4];")
        pair = "view(a,0,2),view_mut(a,2,4)"
        call = assign + op + "(" + pair + ",job,1);"
        for old, new in (
            ("0,2", "0,3"), ("2,4", "1,3"), ("0,2", "2,2"),
            ("2,4", "3,3"), ("2,4", "3,2"), ("2,4", "2,5"),
            ("2,4", "2,18446744073709551615"),
            ("2,4", "2,18446744073709551615+5"),
            ("0,2", "0,1+1"), ("0,2", "0,bound()"),
            ("2,4", "i,4"), ("2,4", "cast<usize>(2),4"),
            ("2,4", "write(view_mut(a,0,1)),4"),
            ("job,1", "job,cast<usize>(a[0])"),
            ("job,1", "job,write(view_mut(a,0,1))"),
        ):
            reject(header + call.replace(old, new) + "}", "E0500")
        for old, new in (("0,2", "0,18446744073709551616"),
                         ("2,4", "2,18446744073709551616")):
            reject(header + call.replace(old, new) + "}", "E0401")
        for view in ("view", "view_mut"):
            alias = "auto active=" + view + "(a,0,1);"
            reject(header + alias + call + "auto later=active[0];}", "E0500")
        reject(header + "auto p=&mut a[0];" + call + "*p=7;}", "E0500")
        reject(header + "auto read=fn[&a]()->u8{return a[0];};" + call + "auto use=read();}", "E0500")
        reject(header + "auto s=view(a,0,1);auto read=fn[s]()->u8{return s[0];};"
               + call + "auto use=read();}", "E0500")
        record = header.split("void f(")[0] + "struct R{u8[4] data;};void f(R a){"
        reject(record + call.replace("(a,", "(a.data,") + "}", "E0500")
        reject(header + "auto src=view(a,0,2);" + call.replace("view(a,0,2)", "src") + "}", "E0500")
        reject(header + "auto dst=view_mut(a,2,4);" + call.replace("view_mut(a,2,4)", "dst") + "}", "E0500")
        reject(header + "auto dst=view_mut(a,0,4);" + call.replace("(a,", "(dst,") + "}", "E0500")
        reject(header.replace("u8[4] a=", "const u8[4] a=") + call + "}", "E0500")
    # The same descriptors are still forbidden for an ordinary function.
    reject("module outside;void use(slice<u8> a,slice_mut<u8> b){}"
           "void run(u8[4] a){use(view(a,0,2),view_mut(a,2,4));}", "E0500")


def indexed_rejections(reject):
    reject("module storage;#pure #terminates i32 keep(i32 x){return x;}"
           "void run(i32[65537] a){parallel for(i in a){a[i]=keep(a[i]);}}", "E0200")
    for old, new, code in (
        ("u32[5] input", "const u32[5] input", "E0500"),
        ("input[position] =", "input[position+1] =", "E0100"),
        ("add_five(input[position])", "add_five(input[position-1])", "E0100"),
        ("input[position] =", "input[other] =", "E0400"),
        ("i32 main()", "#noalloc i32 main()", "E0600"),
        (IN_PLACE_CALL, "parallel_map(input,input,add_five,3);", "E0500"),
        (IN_PLACE_CALL, "auto s=view_mut(input,0,5);" + IN_PLACE_CALL.replace("input", "s"), "E0400"),
    ):
        reject(IN_PLACE.replace(old, new), code)
    for borrow in ("view", "view_mut"):
        reject(IN_PLACE.replace(IN_PLACE_CALL, f"auto alias={borrow}(input,1,2);" +
                               IN_PLACE_CALL + "#check(alias[0]==4);"), "E0500")
    for old, new, code in (
        ("position in", "position of", "E0100"),
        ("input, 3", "input, 2+1", "E0100"),
        ("input, 3", "input, 18446744073709551616", "E0401"),
        ("input, 3", "input, unknown", "E0301"),
        ("input, 3", "input, None", "E0400"),
        ("add_five(input", "result(input", "E0400"),
        ("input, 3", "input, output", "E0400"),
        ("output[position]", "output[position+1]", "E0100"),
        ("input[position]", "input[position-1]", "E0100"),
        ("input[position]", "input[other]", "E0400"),
        ("output[position]", "output[other]", "E0400"),
        ("input[position]", "output[position]", "E0400"),
        ("input[position]", "&input[position]", "E0100"),
        (INDEXED_BODY, "continue;", "E0100"),
        (INDEXED_BODY, "return 1;", "E0100"),
        (INDEXED_BODY, INDEXED_BODY + "output[position]=0;", "E0100"),
        (INDEXED_BODY, "count = count + 1;", "E0100"),
        ("parallel for", "usize position=2;parallel for", "E0302"),
        ("return 0;", "return cast<i32>(position);", "E0301"),
        ("u32[5] output", "const u32[5] output", "E0500"),
        ("u32[5] output = [0, ", "u32[4] output = [", "E0400"),
        ("#pure ", "", "E0400"),
        ("#terminates", "", "E0400"),
        ("i32 main()", "#noalloc i32 main()", "E0600"),
    ):
        reject(INDEXED.replace(old, new), code)
    for borrow in ("view_mut(input,0,5)", "view(output,0,5)"):
        reject(INDEXED.replace(INDEXED_CALL, "auto alias=" + borrow + ";" + INDEXED_CALL +
                               "#check(alias[0]==0);"), "E0500")
    reject(INDEXED.replace(INDEXED_CALL, "auto s=view(input,0,5);" + INDEXED_CALL.replace(
        "input", "s")), "E0400")
    reject(INDEXED.replace(INDEXED_CALL, "auto f=add_five;" + INDEXED_CALL.replace(
        "add_five", "f")), "E0400")


def pair_rejections(reject):
    for old, new, code in (
        ("right = job(b);", "", "E0100"),
        ("right = job(b);", "right = job(b); b = job(a);", "E0100"),
        ("job(b)", "job(b+1)", "E0100"),
        ("job(b)", "job(job(b))", "E0100"),
        ("job(b)", "job(9)", "E0100"),
        ("job(b)", "job(unknown)", "E0301"),
        ("job(b)", "job(left)", "E0400"),
        ("job(a)", "job(right)", "E0400"),
        ("job(a)", "job(left)", "E0400"),
        ("right = job", "left = job", "E0400"),
        ("i32 left", "const i32 left", "E0400"),
        ("i32 b", "u8 b", "E0400"),
        ("i32 right", "u32 right", "E0400"),
        ("#pure ", "", "E0400"),
        ("#terminates ", "", "E0400"),
        ("i32 main()", "#noalloc i32 main()", "E0600"),
        ("i32 main()", "#noblock i32 main()", "E0600"),
    ):
        reject(PAIR.replace(old,new), code)
    for worker in ("#pure i32 other(i32 n){return n;}",
                   "#terminates i32 other(i32 n){return n;}",
                   "#pure #terminates i32 other(u32 n){return 1;}",
                   "#pure #terminates i32 other(i32 n,i32 m){return n;}",
                   "#pure #terminates u8 other(i32 n){return 1;}"):
        reject(PAIR.replace("i32 main()", worker + " i32 main()").replace("job(b)", "other(b)"), "E0400")
    reject(PAIR.replace(PAIR_CALL, "auto f=job;" + PAIR_CALL.replace("job(b)", "f(b)")), "E0400")
    reject(PAIR_DISTINCT.replace("other(b)", "other(left)"), "E0400")
    reject(PAIR.replace("i32 main()", "const i32 c=9; i32 main()").replace("job(b)", "job(c)"), "E0400")
    captured = PAIR_CALL.replace("left", "x").replace("right", "y")
    reject(PAIR.replace(PAIR_CALL, "auto f=fn[a,b](i32 x,i32 y)->i32{" +
                        captured + "return x;};"), "E0400")
    reject(PAIR.replace(PAIR_CALL, "auto f=fn[&left]()->i32{return left;};" +
                        PAIR_CALL + "#check(f()==32);"), "E0500")
    for target in ("left", "right"):
        # The old constant value is no longer available as a proof.
        reject(PAIR.replace(PAIR_CALL, PAIR_CALL + f"#prove({target}==0);"), "E0700")
        for mut in ("", "mut "):
            reject(PAIR.replace(PAIR_CALL, f"auto p=&{mut}{target};" + PAIR_CALL + "#check(*p==0);"), "E0500")
    reject(PAIR.replace(PAIR_CALL, "auto p=&mut b;" + PAIR_CALL + "#check(*p==9);"), "E0500")


def each_invalid_map(reject):
    """Exercise the same failures in stage builds and installed diagnostics."""
    reject(JOBS.replace("view_mut(resp,0,1)", "view_mut(req,0,1)"), "E0500")
    pair_rejections(reject)
    indexed_rejections(reject)
    sibling_rejections(reject)
    for old, new, code in (
        ("auto output =", "u32[5] output =", "E0400"),
        (RETURN_CALL, "parallel_try_map(input, add_five)", "E0400"),
        (RETURN_CALL, "parallel_map(view(input,0,5), add_five)", "E0400"),
        (RETURN_CALL, "parallel_map([1,2,3], add_five)", "E0400"),
        (RETURN_CALL, "parallel_map(input, add_five)[0]", "E0400"),
        ("#pure ", "", "E0400"),
        ("#terminates", "", "E0400"),
        ("i32 main()", "#noalloc i32 main()", "E0600"),
    ):
        reject(RETURN_BATCH.replace(old, new), code)
    reject(RETURN_BATCH.replace("auto output", "auto job=add_five; auto output").replace(
        RETURN_CALL,"parallel_map(input,job)"), "E0400")
    reject(RETURN_BATCH.replace("u32 add_five","Option<u32> add_five").replace(
        "return x + 5;", "return Some(x + 5);"), "E0400")
    reject(RETURN_BATCH.replace("auto output", "auto alias=view_mut(input,0,5); auto output").replace(
        "return 0;","alias[0]=1;return 0;"), "E0500")
    whole = BATCH.replace("view(input, 0, 5), view_mut(output, 0, 5), add_five, 3", "input, output, add_five")
    for old, new, code in [
        ("input, output", "input, input", "E0500"),
        ("input, output", "view(input, 0, 5), input", "E0500"),
        ("u32[5] output", "const u32[5] output", "E0500"),
        ("output, add_five", "output, add_five, cast<usize>(output[0])", "E0500"),
        ("#pure ", "", "E0400"),
        ("#terminates", "", "E0400"),
    ]:
        reject(whole.replace(old, new), code)
    reject(TRY.replace(TRY_CALL, "parallel_try_map(input, input, normalize)"), "E0500")
    for old, new, code in [
        ("view_mut(output", "view_mut(input", "E0500"),
        ("view_mut(output", "view(output", "E0500"),
        ("view(input", "view_mut(input", "E0500"),
        ("add_five, 3", "add_five, true", "E0400"),
        (", add_five, 3", "", "E0400"),
        ("#pure ", "", "E0400"), ("#terminates", "", "E0400"),
        ("u32[5] output", "u64[5] output", "E0400"),
        ("x + 5", "x + 6", "E0700"),
        ("x + 5", "add_five(x)", "E0700"),
        ("add_five, 3", "fn(u32 a)->u32{return a;}, 3", "E0400"),
        ("add_five, 3", "add_five, cast<usize>(output[0])", "E0500"),
    ]:
        assert old in BATCH
        reject(BATCH.replace(old, new), code)
    for flags in ["#pure", "#noalloc", "#noblock", "#effects(alloc,external,block)"]:
        reject(BATCH.replace("i32 main", flags+" i32 main"), "E0600")
    reject(BATCH.replace("i32 main", "#terminates i32 main"), "E0700")
    # The final operand is still inside the input and output loans.
    for ty, base in [("slice_mut", "input"), ("slice", "output"), ("slice_mut", "output")]:
        view = "view_mut" if ty == "slice_mut" else "view"
        text = BATCH.replace("i32 main", f"usize w({ty}<u32> d){{return 2;}} i32 main")
        reject(text.replace("add_five, 3", f"add_five, w({view}({base},0,1))"), "E0500")
    reject(BATCH.replace("parallel_map(", "auto job=add_five; parallel_map(")
           .replace("add_five, 3", "job, 3"), "E0400")
    reject(BATCH.replace("parallel_map(", "u32 z=0;auto job=fn[z](u32 a)->u32{return z;};parallel_map(")
           .replace("add_five, 3", "job, 3"), "E0400")
    reject(BATCH.replace("return x + 5;", "return helper(x);")
           .replace("i32 main", "#pure #terminates u32 helper(u32 x){return add_five(x);} i32 main"))
    reject(BATCH.replace("return x + 5;", "u32[1] a=[x];u32[1] b=[0];"
                         "parallel_map(view(a,0,1),view_mut(b,0,1),add_five,1);return b[0];"))
    for ty, expr in [("i32", "cast<i32>(x)"), ("u64", "f64_bits(x)+1")]:
        reject(f"module trap; #pure #terminates {ty} f(f64 x){{return {expr};}}i32 main(){{return 0;}}",
               "E0700")
    # No async suspension may occur while the mapped views are held.
    reject(BATCH.replace("i32 main", "async usize width(){return 2;}async i32 go")
           .replace("add_five, 3", "add_five, await width()") + "i32 main(){return 0;}")
    # A mutable view bound to a const name is read-only in both modes.
    reject(BATCH.replace("parallel_map(", "const auto dst=view_mut(output,0,5); parallel_map(")
           .replace("view_mut(output, 0, 5)", "dst"), "E0500")
    reject(TRY.replace("auto batch", "const auto dst=view_mut(output,0,4);auto batch")
           .replace("view_mut(output, 0, 4)", "dst", 1), "E0500")
    for old, new, code in [
        ("view_mut(output", "view_mut(input", "E0500"),
        ("view_mut(output", "view(output", "E0500"),
        ("normalize, 3", "normalize, cast<usize>(output[0])", "E0500"),
        ("normalize, 3", "normalize, true", "E0400"),
        (", normalize, 3", "", "E0400"),
        ("#pure ", "", "E0400"), ("#terminates", "", "E0400"),
        ("i32[4] output", "i64[4] output", "E0400"),
        ("i32[4] input", "i16[4] input", "E0400"),
        ("parallel_try_map", "parallel_map", "E0400"),
    ]:
        assert old in TRY
        reject(TRY.replace(old, new), code)
    for worker in ["i32 normalize(i32 x){return x;}",
                   "Result<i32,i32> normalize(i32 x){return Ok(x);}",
                   "Option<Option<i32>> normalize(i32 x){return Some(Some(x));}"]:
        reject("module bad; #pure #terminates " + worker + " i32 main()" + TRY.split("i32 main()")[1],
               "E0400")
    reject(TRY.replace("auto batch", "auto fnvalue=normalize;auto batch")
           .replace("normalize, 3", "fnvalue, 3"), "E0400")
    reject(TRY.replace("auto batch", "Result<usize,u32> batch"), "E0400")
    reject(TRY.split("auto batch")[0]+TRY_CALL+";return 0;}", "E0400")
    reject(TRY.replace("#requires(x < 1000)", ""), "E0700")
    reject(TRY.replace("i32 main", "#terminates i32 main"), "E0700")
    reject(TRY.replace("i32 main", "async usize width(){return 2;}async i32 go")
           .replace("normalize, 3", "normalize, await width()") + "i32 main(){return 0;}")
    for flags in ["#pure", "#noalloc", "#noblock", "#effects(alloc,external,block)"]:
        reject(TRY.replace("i32 main", flags+" i32 main"), "E0600")
    for ty, expr in [("i32", "cast<i32>(x)"), ("u64", "f64_bits(x)+1")]:
        reject(f"module trap; #pure #terminates Option<{ty}> f(f64 x)"
               f"{{return Some({expr});}}i32 main(){{return 0;}}", "E0700")


def invalid(src, out):
    def reject(text, code=None):
        src.write_text(text)
        if code:
            check(src, code)
        else:
            for cc in STAGES:
                run(cc, "check", src, env=NO_TOOLS, status=1)
        for cc in SEEDS:
            run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes() == b"prior"

    out.write_bytes(b"prior")
    each_invalid_map(reject)
    for program in (BATCH, TRY):
        src.write_text(program)
        for cc in SEEDS:
            run(cc, "build", src, "--host", "bootstrap/host.c", "-o", out, env=NO_TOOLS, status=1)
            assert out.read_bytes() == b"prior"
            ir, errors = run(cc, "emit-llvm", src, env=NO_TOOLS)
            assert b"@batchWork" in ir and not errors
            # A missing backend still leaves the previous product intact.
            env = dict(NO_TOOLS, C100_LD="/missing/ld", C100_LLC="/missing/llc")
            run(cc, "build", src, "--native", "-o", out, env=env, status=2)
            assert out.read_bytes() == b"prior"


def installed(src, out):
    # No driver, source checkout, symlinks or compiler bridge required.
    root = out.parent / 'isolated "map" install'
    files = ["build/stage3", "build/shared.o", "compiler/seed_rt.h", "runtime/map.h",
             "runtime/runtime.h", "runtime/codes.h", "runtime/map.c"]
    for file in files:
        dest = root / file
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(ROOT / file, dest)
    cc = root / files[0]
    for program in (BATCH, TRY, SIBLINGS):
        src.write_text(program)
        run(cc, "build", src, "-o", out)
        run(out, env=NO_TOOLS)
    for file in files[1:]:
        alias = root / "alias"
        os.link(root / file, alias)
        run(cc, "build", src, "-o", alias, status=2, env=NO_TOOLS)
        alias.unlink()
    (root / "runtime/map.c").unlink()
    run(cc, "build", src, "-o", out, status=2)
    run(out, env=NO_TOOLS)


def standalone_replay(cc, folder, sample, log, opt):
    """Replay the hosted fixture's external events on the fiber scheduler."""
    import struct
    from test_worker_limits import bind_pair
    from test_seed_native import tool_env
    from test_seed_stream import compile_module
    data = log.read_bytes()
    count = struct.unpack_from("<Q", data, 24)[0]
    entries = list(struct.iter_unpack("<19Q", data[40:]))
    assert len(entries) == count and entries[-1][0] == 5 and entries[-1][-1] == 42
    records = [f"[4 x i64] [i64 {e[2]}, i64 {e[3]}, i64 {e[13]}, i64 {e[-1]}]"
               for e in entries if e[0] in (2, 3)]
    unit, _ = run(cc, "emit-llvm", sample, "--async", "observed", "--stdin")
    unit = bind_pair(unit, 416, 464)
    # Preserve cpuBatch admission, cancellation, suspension and the actual
    # checked batch. No launch handshakes in the single-worker replay.
    poll = b"define internal i1 @task_poll(i32 %depth, i64 %item) {"
    drive = b"%result = call i32 @drive(ptr %root)"
    batch, = [line for line in unit.splitlines() if line.startswith(b"  %done = call i64 @batch(")]
    for old, new in (
        (poll, poll + b"\n  %lastTurn = load i64, ptr @turn\n  %nextTurn = add i64 %lastTurn, 1"
                      b"\n  store i64 %nextTurn, ptr @turn"),
        (drive, drive + b"\n  call void @scriptDone()"),
        (batch, b"  call void @cpuWait(i32 0)\n" + batch.replace(b"i64 2, i32 %a", b"i64 1, i32 %a")),
        (b"ptr @input_poll,", b"ptr @scriptInput,"),
        (b"ptr @input_receive,", b"ptr @scriptReceive,"),
        (b"ptr @cpuProbe,", b"ptr @scriptJobs,"),
    ):
        assert unit.count(old) == 1
        unit = unit.replace(old, new)
    unit += (sample.parent / "cpu_replay.ll").read_bytes().replace(
        b"COUNT", str(len(records)).encode()).replace(b"STEPS", str(entries[-1][2]).encode())
    events = f"@events = private constant [{len(records)} x [4 x i64]] [{', '.join(records)}]\n"
    _, exe = compile_module(folder, "offline", unit + events.encode(), int(opt[-1]), tool_env())
    run(exe, status=42)
    # These are the only host adapters used for physical readiness.
    if shutil.which("strace"):
        _, calls = run("strace", "-qq", "-e", "trace=poll,read,clone,clone3,fork,socketpair", exe, status=42)
        assert not calls, calls
    # An impossible readiness bit cannot unpark or feed the reader.
    bad = events.replace("i64 2, i64 0]", "i64 2, i64 4]", 1)
    assert bad != events
    _, exe = compile_module(folder, "bad-event", unit + bad.encode(), int(opt[-1]), tool_env())
    assert run(exe, status=101)[1] == b"T0012 at [0,0)\n"


def hosted_pair(cc, folder, staged):
    """Run the private scheduler against the actual generated worker ABI."""
    import hashlib
    fixture = ROOT / "tests/parallel"
    sample = fixture / "cpu_pair.c100"
    revision = hashlib.sha256(sample.read_bytes()).hexdigest()[:16]
    compiler = os.environ.get("C100_CLANG") or "clang"
    obj, exe = folder / "workers.o", folder / "pair-wait"
    if staged:
        unit = folder / "workers.c"
        code, _ = run(cc, "emit-c", sample, "--async", "pair")
        assert code.count(b"C100_MAP_JOB(") == 2 and b"C100_PAIR_CALL(77,88," in code
        assert b"uint32_t f353(uint32_t " in code
        unit.write_bytes(code + b"\nC100_MAP_JOB(0,f353,uint32_t,uint32_t)\n"
                         b"unsigned swap_depth(unsigned d) { unsigned n=depth; depth=d; return n; }\n")
        flags = ["-DC100_ASYNC", "-Dc100_job_0=checked_event", "-DC100_MAP", "-Iruntime", "-include", "compiler/seed_rt.h",
                 "-Dc100_job_77=checked_first", "-Dc100_job_88=checked_second"]
    else:
        unit, src = folder / "workers.ll", folder / "workers.c100"
        src.write_bytes(sample.read_bytes() + b"\ni32 main(){return 0;}\n")
        code, _ = run(cc, "llvm", src)
        assert code.count(b"call void @rt_parallel_pair(") == 1
        unit.write_bytes(code + b"\n@checked_first = alias void (ptr,ptr,ptr), ptr @f1\n"
                        b"@checked_second = alias void (ptr,ptr,ptr), ptr @f2\n"
                        b"@checked_event = alias void (ptr,ptr,ptr), ptr @f9\n")
        flags = []
    for opt in ("-O0", "-O2"):
        run(compiler, opt, *flags, "-c", unit, "-o", obj)
        run(compiler, opt, "-std=c99", "-pthread", "-Iruntime", "-DC100_SHARED",
            "-Wl,--wrap=pthread_create,--wrap=pthread_join,--wrap=poll,--wrap=read",
            "-DREVISION=0x" + revision + "ULL", *(["-DSTAGED_PAIR"] if staged else []),
            "runtime/map.c", "runtime/trap.c", "runtime/task.c", "tools/test_pair_wait.c",
            obj, "-lm", "-o", exe)
        log = folder / ("staged.events" if staged else "cold.events")
        assert b"timer, cancellation and drain passed" in run(exe, log)[0]
        run(exe, "replay", log)
        if staged:
            cold = folder / "cold.events"
            assert cold.read_bytes() == log.read_bytes()
            run(exe, "replay", cold)
            standalone_replay(cc, folder, sample, cold, opt)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed map ") as tmp:
        src, out = Path(tmp) / "job.c100", Path(tmp) / "exe"
        hosted_pair(ZERO, Path(tmp), False)
        hosted_pair(SEEDS[-1], Path(tmp), True)
        sibling_intervals(src)
        for _, text, expected in depth_cases():
            if isinstance(expected, int):
                execute(src, out, text, expected=expected)
            else:
                execute(src, out, text, expected.encode())
        for _, text, expected in whole_cases():
            execute(src, out, text, expected.encode() if expected else None)
        src.write_text(RETURN_BATCH)
        for cc in SEEDS:
            c = run(cc, "emit-c", src, env=NO_TOOLS)[0]
            assert c.count(b"C100_MAP_CALL(")==1
            ir = run(cc, "emit-llvm", src, env=NO_TOOLS)[0]
            # Only the literal input and the bound output occupy five
            # cells each. The mandatory scheduler staging is separate.
            assert ir.count(b"alloca i64, i64 5\n")==2
            assert ir.count(b"call i64 @batch(")==1
            assert b"call void @copy_cells(" not in ir.split(b"call i64 @batch(",1)[1].split(b"}",1)[0]
        execute(src, out, RETURN_BATCH.replace("i32 main()", "async i32 go()")
                .replace("    #check(output[0]", "    await yield_now(); #check(output[0]"), entry="go")
        execute(src, out, BATCH)
        execute(src, out, SCALARS)
        execute(src, out, RAW_BITS)
        execute(src, out, ORDERED, b"T0004")
        # A worker trap under the event loop must reach the caller thread.
        execute(src, out, ORDERED.replace("i32 main()", "async i32 go()")
                .replace("[5, 4, 1", "[5, 1, 4"), b"T0004", "go")
        for old, new in [("add_five, 3", "add_five, 0"), ("add_five, 3", "add_five, 17"),
                         ("view_mut(output, 0, 5)", "view_mut(output, 1, 5)")]:
            execute(src, out, BATCH.replace(old, new), b"T0006")
        execute(src, out, BATCH.replace("0, 5)", "0, 0)").split("#check")[0]+"return 0;}")
        execute(src, out, "module shadow;void parallel_map(i32 x){#check(x==7);}"
                "i32 main(){parallel_map(7);return 0;}")
        execute(src, out, TRY)
        (src.parent / "worker.c100").write_text(TRY_WORKER)
        execute(src, out, TRY_WORDS)
        # No publication even if later workers trap before the earlier None.
        cancel = TRY_ORDER.replace("[2, -1, 0, -2]", "[2, -1, 0, 99]")
        execute(src, out, cancel)
        execute(src, out, cancel.replace("normalize, 3", "normalize, 1"))
        ordered = TRY_ORDER.replace("[2, -1, 0, -2]", "[2, 99, -1, 98]")
        execute(src, out, ordered, b"T0004")
        execute(src, out, ordered.replace("[2, 99, -1, 98]", "[2, 98, 99, -1]")
                .replace("i32 main()", "async i32 go()"), b"T0004", "go")
        execute(src, out, TRY.replace("normalize, 3", "normalize, 0")
                .replace("0, 4)", "0, 0)"), b"T0006")
        execute(src, out, TRY.replace("view_mut(output, 0", "view_mut(output, 1"), b"T0006")
        execute(src, out, "module shadow;i32 parallel_try_map(i32 x){return x;}"
                "i32 main(){return parallel_try_map(0);}")
        invalid(src, out)
        installed(src, out)
    print("Seed parallel_map and parallel_try_map loans, workers, ordered traps and installed runtime passed")


if __name__ == "__main__":
    main()
