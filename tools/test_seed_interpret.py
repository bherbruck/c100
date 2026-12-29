"""Compare the standalone C100 interpreter with the stage-zero oracle."""
import json
import subprocess
from pathlib import Path
import tempfile

from test_seed_array_native import cases as array_fixtures
from test_seed_borrowed import CONTEXTUAL, FORWARD, REJECT, SIDE_EFFECTS, STORED
from test_seed_float_native import BAD, fixtures as float_fixtures, proof_example
from test_seed_generics import AGGREGATES, RECURSION, INLINE_RESULTS, INLINE_GUARDS, UNUSED_ASYNC, chain, count, params
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, fixtures as native_fixtures, oracle, run, tool_env
from test_seed_record_native import (DISPATCH, FIELDS, PACKED_LOAN, TAG_BITS, TAGS, TAG_FLOW, TAG_POST, deep,
                                     initialized_layout, large_record, layout_errors, packet_layout,
                                     record_arrays, record_fixtures, record_limits, wide)
from test_seed_ownership_native import fixtures as ownership_fixtures, objects, scalar, tagged
from test_seed_parallel_map import BATCH, SCALARS, TRY, TRY_WORDS, TRY_WORKER
from test_seed_parallel_native import cases as batch_cases
from test_seed_stream import command, compile_module
from test_seed_task_native import callbacks, expressions, fixtures as task_fixtures, tasks


def cases():
    yield from native_fixtures()
    yield from array_fixtures()
    yield from record_fixtures()
    for name in ("ownership", "regions"):
        yield name, (ROOT / f"examples/{name}.c100").read_text(), 0
    yield "heap_alias", """module alias;
struct Item {i32 n; f64 value;};
type Block=Item[2];
void set(mut i32* p){*p=42;}
i32 main(){
    auto item=Item{n:10,value:-0.0};
    auto p=alloc([item,item]);
    auto q=&mut (*p)[1];
    q.value=f64_from_bits(9221120237041090561);
    set(&mut q.n);
    auto copy=*p;
    free(p);
    #check(copy[0].n==10 && f64_bits(copy[0].value)==9223372036854775808);
    #check(f64_bits(copy[1].value)==9221120237041090561);
    return copy[1].n;
}
""", 42
    yield "heap_reuse", """module reuse;
i32 main(){
    auto live=alloc([40,2,0]);
    i32 n=0;
    while(n<5000){
        auto a=alloc([n,n,n,n,n,n,n,n,n]);
        auto b=alloc(n);
        free(a);
        auto c=alloc([n,n,n,n,n,n,n]);
        #check(*b==n && (*c)[6]==n);
        free(b);
        free(c);
        arena temporary{auto d=alloc(temporary,n);#check(*d==n);}
        n=n+1;
    }
    i32 resultValue=(*live)[0]+(*live)[1];
    free(live);
    return resultValue;
}
""", 42
    yield "nested_dispatch", DISPATCH, 42
    yield "invalid_index", DISPATCH.replace("ops[1](x)", "ops[2](1/0)"), ("T0006", "ops[2]")
    yield "tag_bits", TAG_BITS, 42
    yield "callback", (ROOT / "examples/callback.c100").read_text(), 42
    yield "forward", FORWARD, 42
    yield "contextual", CONTEXTUAL, 42
    yield "stored", STORED, 42
    yield "side_effects", SIDE_EFFECTS, 42
    values = ",".join(["42"]*256)
    for mode, capture in (("copy", "a"), ("shared", "&a")):
        text = ("module max_capture;type V=u8[256];"
                f"i32 main(){{V a=[{values}];"
                f"auto f=fn[{capture}]()->i32{{return cast<i32>(a[255]);}};"
                "return f();}")
        yield "capture_" + mode, text, 42
    # Each recursion adds invoke, the closure and down. Two extra
    # callers shift the first over-budget call to the lambda span.
    literal = "fn[&n]()->i32{return down(n-1);}"
    recurse = ("module depth;type Read=fn_ref()->i32;"
               "i32 invoke(Read f){return f();}"
               "i32 down(i32 n){if(n==0){return 42;}"
               "auto step=" + literal + ";return invoke(borrow_fn(step));}")
    yield "nested_depth", recurse + "i32 main(){return down(170);}", 42
    yield "closure_depth", (recurse + "i32 a(){return down(170);}i32 b(){return a();}"
                            "i32 main(){return b();}"), ("T0011", literal)
    yield "snapshots", """module snapshots;
type Op=fn(i32)->i32;
i32 inc(i32 x){return x+1;}
i32 same(i32 x){return x;}
T retain<T>(T value){return fn[value]()->T{return value;}();}
i32 main(){
    auto ops=[inc,same];
    auto saved=fn[ops](i32 x)->i32{return ops[0](x);};
    ops[0]=same;
    #check(saved(41)==42 && ops[0](41)==41);
    #check(retain::<f64>(-0.0)==0 && f64_bits(retain::<f64>(-0.0))==9223372036854775808);
    auto call=fn()->Op{return fn(i32 x)->i32{return x+1;};};
    i32 sum=0;
    while(sum<42){
        auto next=fn[sum]()->i32{return fn[&sum]()->i32{return sum+1;}();};
        sum=next();
    }
    return call()(sum-1);
}
""", 42
    yield "callee_once", """module order;
type Op=fn(i32)->i32;
i32 inc(i32 x){return x+1;}
Op select(slice_mut<i32> a){a[0]=a[0]+1;return inc;}
i32 main(){
    auto a=[40];
    return select(view_mut(a,0,1))(a[0]);
}
""", 42
    yield "float_bits", """module bitcopy;
const f64 minus=-0.0;
T id<T>(T x){return x;}
type Tagged=Option<Result<f32,f64>>;
i32 main(){
    #check(minus==0 && !(minus<0) && !(minus>0));
    #check(f64_bits(id::<f64>(minus))==9223372036854775808);
    f64 tiny=f64_from_bits(1);
    f64 large=f64_from_bits(9218868437227405311);
    #check(fma(tiny,tiny,large)==large);
    #check(!finite(fma(large,large,tiny)));
    #check(f64_bits(fma(-tiny,tiny,minus))==9223372036854775808);
    Tagged value=Some(Ok(f32_from_bits(2143289345)));
    match(value){
        None=>{return 1;}
        Some(resultValue)=>{
            match(resultValue){
                Err(n)=>{return 2;}
                Ok(x)=>{
                    #check(f32_bits(x)==2143289345);
                    #check(f32_bits(-x)==4290772993);
                    #check(f32_bits(x+0)==2143289344);
                }
            }
        }
    }
    return 42;
}
""", 42
    yield "generic_aggregates", AGGREGATES, 42
    yield "generic_results", INLINE_RESULTS, 42
    yield "generic_unused_async", UNUSED_ASYNC, 42
    yield "generic_guards", INLINE_GUARDS, 42
    yield "generic_guard_trap", INLINE_GUARDS.replace("(step)(41)", "(step)(0)"), ("T0004", "#requires(n>limit)")
    yield "generic_recursion", RECURSION, 42
    yield "generic_alias", """module identity;
type Small=u8;
T id<T>(T x){return x;}
i32 main(){
    auto x=id::<Small>(id::<u8>(42));
    auto y=id::<Option<Small>>(Some(x));
    match(y){Some(v)=>{return cast<i32>(v);}None=>{return -1;}}
}
""", 42
    for i, (contract, arg, code, span) in enumerate([
        ("#requires(x>0)", 0, "T0004", "#requires(x>0)"),
        ("#ensures(result==x)", 1, "T0005", "#ensures(result==x)"),
        ("", 255, "T0001", "x+1"),
    ]):
        text = ("module trap; T inc<T>(T x) " + contract + "{return x+1;}"
                f"i32 main(){{return cast<i32>(inc::<u8>({arg}));}}")
        yield f"generic_trap{i}", text, (code, span)
    for generator, limit in [(params, 32), (chain, 48), (count, 1024)]:
        yield f"generic_{limit}", generator(limit), 0
    yield "tags", TAGS, 42
    yield "tag_flow", TAG_FLOW, 42
    yield "tag_post", TAG_POST, ("T0005", "#ensures(n>0)")
    yield "tag_cleanup", """module partial;
type Large=Result<i32[5],u8[3]>;
type Small=Result<i32,u8[3]>;
Small update(slice_mut<i32> dst, Large item) #ensures(dst.len==1) {
    dst[0]=5+item?[1];
    return Ok(dst[0]);
}
i32 main(){
    auto a=[12];
    match(update(view_mut(a,0,1),Err([1,2,3]))){
        Ok(x)=>{return -1;}
        Err(e)=>{#check(e[2]==3 && a[0]==12);}
    }
    match(update(view_mut(a,0,1),Ok([0,37,0,0,0]))){
        Err(e)=>{return -2;}
        Ok(x)=>{#check(a[0]==42);return x;}
    }
}
""", 42
    yield "tag_once", """module reads;
Option<i32> next(slice_mut<i32> count) {
    count[0]=count[0]+1;
    if(count[0]>1){return None;}
    return Some(42);
}
Option<u8> read(slice_mut<i32> count){return Some(cast<u8>(next(count)?));}
i32 main(){
    auto data=[0];
    auto first=read(view_mut(data,0,1));
    #check(data[0]==1);
    match(read(view_mut(data,0,1))){
        Some(v)=>{return -1;}
        None=>{#check(data[0]==2);}
    }
    match(first){Some(v)=>{return cast<i32>(v);} None=>{return -2;}}
}
""", 42
    for name in ("count", "finite", "seed_arrays", "seed_slices", "seed_mutable",
                 "seed_nested", "ledger", "generics", "seed_dispatch", "seed_enums", "seed_structs", "callables"):
        yield name, (ROOT / f"examples/{name}.c100").read_text(), 0
    yield "record_stride", """module stride;
enum State {Idle,Ready};
type Phase=State;
const Phase DONE=Phase.Ready;
struct Entry {i32[2] cells; Phase phase;};
type Row=Entry;
void edit(slice_mut<Row> rows) {
    auto tail=view_mut(rows,1,rows.len);
    tail[0].cells[1]=tail[0].cells[1]+1;
    tail[0].phase=DONE;
    rows[0]=rows[1];
}
i32 main(){
    Row x=Row{cells:[1,41],phase:State.Idle};
    auto a=[x,x,x];
    edit(view_mut(a,1,3));
    a[1].cells[1]=2;
    #check(a[0].phase==State.Idle && a[0].cells[1]==41);
    #check(a[1].phase==DONE && a[2].phase==State.Ready);
    return a[2].cells[1];
}
""", 42
    yield "recursive_loan", """module recursive_loan;
void fill(slice_mut<i32> p) #requires(p.len>0) #ensures(p.len>0) {
    p[0]=42;
    if(p.len>1){fill(view_mut(p,1,p.len));}
}
i32 main(){
    auto a=[1,2,3,4];
    auto b=a;
    auto p=view_mut(a,1,4);
    auto shared=view(p,0,1);
    #check(shared[0]==2);
    fill(p);
    #check(a[0]==1 && a[1]==42 && a[2]==42 && b[3]==4);
    return a[3];
}
""", 42
    yield "mixed_slots", """module mixed_slots;
type Bytes=u8[3];
i32 transfer(Bytes a, i32 n, slice_mut<i32> dst, bool add)
    #ensures(result==n && a.len==3 && dst.len==1) {
    if(add){dst[0]=dst[0]+cast<i32>(a[1]);}
    a[1]=0;
    i32 keep=n;
    n=0;
    return keep;
}
i32 main(){
    Bytes b=[0,12,0];
    auto x=[20];
    auto n=transfer(b,10,view_mut(x,0,1),true);
    #check(b[1]==12);
    return n+x[0];
}
""", 42
    yield "wide_return", """module wide_return;
i32[5] make(i32 n){return [n,n+1,n+2,n+3,n+4];}
i32 bump(i32 n){return n+1;}
i32 main(){
    auto a=make(37);
    a[4]=bump(a[4]);
    #check(make(4)[4]==8 && a[2]==39);
    return a[4];
}
""", 42
    yield "mutual", """module calls;
bool odd(u8 n){if(n==0){return false;}return even(n-1);}
bool even(u8 n){if(n==0){return true;}return odd(n-1);}
i32 sum(i32 x,i32 y){return x+y;}
i32 main(){
    #check(odd(21) && !even(21));
    return sum(sum(8,9), sum(12,13));
}
""", 42
    yield "short", """module short;
bool bad(){#check(false);return true;}
i32 main(){
    #check((true || bad()) && !(false && bad()));
    if(false){return 1/0;}else{if(true){return -42;}}
    return 0;
}
""", -42
    yield "void_post", """module void_post;
void update(i8 n) #ensures(n == 2) {n=n+1;}
i32 main(){update(1);return 0;}
""", ("T0005", "#ensures(n == 2)")
    yield "final_test", """module final_test;
i32 main(){i32 n=0;while(n<2) #invariant(n<2){n=n+1;}return 0;}
""", ("T0008", "#invariant(n<2)")
    for index, expr in enumerate(("cast<u8>(-1)", "cast<i8>(128)", "cast<i64>(top)")):
        yield f"cast{index}", f"module narrowing; const u64 top=18446744073709551615; i32 main(){{auto x={expr};return 0;}}", ("T0009", expr)


def manifest(exe):
    entries = json.loads((ROOT / "tests/manifest.json").read_bytes())
    for item in entries:
        path = ROOT / "tests" / item["file"]
        wanted = item["expect"]
        if isinstance(wanted, int):
            status = 0
            expected = f"{wanted}\n".encode()
        elif wanted.startswith("T"):
            status = 101
            expected = command([ZERO, "run", path, "--print-result"], status=status)
            assert expected.startswith(wanted.encode() + b" at [")
        else:
            status = 1
            raw, errors = run(ZERO, "check", path, "--json", status=1)
            error, = json.loads(raw)["diagnostics"]
            assert not errors and error["code"] == wanted
            expected = f"{wanted} at [{error['start']},{error['end']})\n".encode()
        assert command([exe, "--interpret"], path.read_bytes(), status) == expected, item
    return len(entries)


def rejection(exe):
    # The entry would trap. A later error must always prevent execution.
    prefix = b"module late; i32 main(){return 1/0;} "
    for suffix, code in [
        (b"i32 broken(){return false;}", b"E0400"),
        (b"const u8 x=255+1;", b"E0401"),
        (b"#terminates i32 spin(){return spin();}", b"E0700"),
        (b"i32 unknown(u32 n){#prove(n>0);return 0;}", b"E0700"),
        (b"\x00", b"E0001"),
    ]:
        expected = command([exe, "--check"], prefix + suffix, 1)
        assert expected.startswith(code + b" at [")
        assert command([exe, "--interpret"], prefix + suffix, 1) == expected
    # Even a synchronous entry must not run before the async bodies
    # pass checking. A valid unused task is never implicitly scheduled.
    assert command([exe, "--interpret"], prefix + b"async i32 f(){return 0;}", 101).startswith(b"T0002")
    assert command([exe, "--interpret"], b"module library; i32 f(){return 1;}", 1) == b"E0301 at [0,0)\n"
    loop = b"module busy; i32 main(){while(true){}return 1;}"
    start = loop.index(b"true")
    expected = f"T0010 at [{start},{start+4})\n".encode()
    assert command([exe, "--interpret"], loop, 101) == expected

    # Each recursive call reserves 513 slots. A full value stack must
    # trap before either the next store or the 513th active call.
    locals_ = "".join(f"i32 v{i}=0;" for i in range(512))
    stress = f"module stack; i32 f(){{{locals_}return f();}}i32 main(){{return f();}}".encode()
    start = stress.index(b"=0") + 1
    expected = f"T0010 at [{start},{start+1})\n".encode()
    assert command([exe, "--interpret"], stress, 101) == expected

    # An array load must reserve all 256 slots before copying the first
    # one. The last frame leaves eight free slots, too few for xs.
    values = ",".join(["0"]*256)
    stress = ("module stack; type Big=u8[256]; i32 f(Big xs,bool yes){return f(xs,yes);}"
              f"i32 main(){{return f([{values}],true);}}").encode()
    start = stress.index(b"xs,yes")
    expected = f"T0010 at [{start},{start+2})\n".encode()
    assert command([exe, "--interpret"], stress, 101) == expected

    # Each frame owns the 256-element array and its captured copy,
    # plus its result, function descriptor and 16 slots of padding.
    # The next call exhausts the stack before the 512-frame limit.
    pad = ",".join(["1"]*16)
    stress = (f"module stack;i32 f(){{auto a=[{values}];"
              "auto g=fn[a]()->i32{return a[0];};"
              f"auto pad=[{pad}];return f();}}i32 main(){{return f();}}").encode()
    start = stress.index(b"return f()") + 7
    expected = f"T0010 at [{start},{start+3})\n".encode()
    assert command([exe, "--interpret"], stress, 101) == expected


def loans(folder, exe):
    # A conflicting loan in a dead helper must still prevent entry.
    prefix = "module loans; i32 main(){return 1/0;} "
    prologue = "void f(){auto a=[1,2];auto p=view_mut(a,0,2);"
    conflicts = [
        "auto copy=p;",
        "auto x=a[0];p[0]=x;",
        "auto q=view_mut(p,1,2);p[0]=7;q[0]=1;",
        "auto q=view(p,0,1);auto r=view_mut(q,0,1);",
        "view_mut(a,0,2)[0]=view(a,0,2)[1];",
        "p[0]=view_mut(p,0,p.len)[1];",
        "while(false){p[0]=1;a[0]=1;}",
    ]
    helpers = [prologue + body + "}" for body in conflicts]
    helpers.append("slice<i32> f(slice<i32> p){return p;}")
    path = folder / "loans.c100"
    for suffix in helpers:
        path.write_text(prefix + suffix)
        raw, errors = run(ZERO, "check", path, "--json", status=1)
        error, = json.loads(raw)["diagnostics"]
        assert not errors and error["code"] == "E0500", suffix
        expected = f"E0500 at [{error['start']},{error['end']})\n".encode()
        for mode in ("--check", "--interpret"):
            actual = command([exe, mode], path.read_bytes(), 1)
            assert actual == expected, (suffix, mode, expected, actual)


def evaluate(folder, exe):
    # A library without main. Interpreted calls keep the original spans,
    # including evaluation of guards and unrelated declarations.
    path = folder / "library.c100"
    source = """module library;
type Index = usize;
Index inc(Index i){return i+1;}
bool sign(i64 x, bool y){return (x < 0) == y;}
void guard(i32 n) #requires(n > 0){#check(n != 1);}
i32[1] out(){return [1];}
i32 first(i32[1] a){return a[0];}
own i32* box(i32 n){return alloc(n);}
i32 read(i32* p){return *p;}
void drop(own i32* p){free(p);}
i32 scalar(i32 n){auto p=box(n);auto x=read(p);drop(move p);return x;}
"""
    cases = [("scalar", ["42"], 0), ("guard", ["2"], 0), ("guard", ["0"], 101), ("guard", ["1"], 101),
             ("sign", ["-9223372036854775808", "true"], 0),
             ("sign", ["0", "true"], 0), ("inc", ["42"], 0),
             ("inc", ["18446744073709551615"], 101)]
    for kind in ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize"):
        bits = 64 if kind.endswith("size") else int(kind[1:])
        signed = kind.startswith("i")
        name = "eval_" + kind
        source += f"{kind} {name}({kind} x){{return x;}}\n"
        lo, hi = -(1 << (bits-1)) if signed else 0, (1 << (bits-signed))-1
        cases.extend((name, [str(x)], 0) for x in (lo, hi))
        cases.extend((name, [str(x)], 2) for x in (lo-1, hi+1))
    path.write_text(source)
    data = path.read_bytes()
    for name, args, status in cases:
        out, err = run(ZERO, "eval", path, name, *args, status=status)
        actual = command([exe, "--eval", name, *args], data, status)
        if status == 2:
            assert actual == b"c100: invalid scalar invocation\n"
        else:
            assert actual == (err if status else out), (name, args, actual, out, err)
    for args in ([], [""], ["guard"], ["guard", ""], ["guard", "+"], ["guard", "-"],
                 ["guard", " 2"], ["guard", "2 "], ["guard", "2", "3"], ["missing"],
                 ["box", "1"], ["read", "1"], ["drop", "1"],
                 ["out"], ["first", "1"], ["sign", "2", "1"], ["guard", "0"*32762],
                 ["guard", "2"] + ["0"]*64):
        command([exe, "--eval", *args], data, 2)
    assert command([exe, "--eval", "guard", "0"*32760+"2"], data) == b"void\n"
    # Account for all three terminators, including that of the last
    # word. A one-byte overflow must reject before evaluating source.
    assert command([exe, "--eval", "sign", "0"*32756+"1", "true"], data) == b"false\n"
    command([exe, "--eval", "sign", "0"*32757+"1", "true"], b"invalid", 2)
    assert command([exe, "--eval", "guard", "2"], data+b"i32 invalid(){return false;}", 1)
    params = ",".join(f"i32 a{i}" for i in range(64))
    many = f"module many; i32 last({params}){{return a63;}}".encode()
    assert command([exe, "--eval", "last", *map(str, range(64))], many) == b"63\n"
    assert command([exe, "--eval", "last", *map(str, range(64)), "--fuel", "100000000"], many) == b"63\n"
    for bad in ([], ["0"], ["01"], ["+1"], ["-1"], ["1 "], ["100000001"],
                ["18446744073709551616"], ["2", "0"], ["1", "--fuel", "1"]):
        command([exe, "--eval", "guard", "2", "--fuel", *bad], data, 2)
    guard = [exe, "--eval", "guard", "0"]
    assert command(guard + ["--fuel", "100"], data, 101) == command(guard, data, 101)
    assert command(guard + ["--fuel", "1"], data, 101).startswith(b"T0010 at [")
    private = b"module e;T id<T>(T x){return x;} i32 main(){return id::<i32>(42);}"
    assert command([exe,"--eval","main"], private) == b"42\n"
    command([exe,"--eval","id","1"], private, 2)


def floating(folder, exe):
    # These fixtures include exact rational arithmetic oracles, conversion
    # boundaries, fused cancellation and storage in fields and views.
    path = folder / "float.c100"
    total = 0
    for name, text, trap in float_fixtures():
        path.write_text(text)
        status = 101 if trap else 0
        expected = command([ZERO, "run", path, "--print-result"], status=status)
        if trap:
            assert expected.startswith(trap.encode() + b" at ["), name
        else:
            assert expected == b"42\n", name
        actual = command([exe, "--interpret"], text.encode(), status)
        assert actual == expected, (name, expected, actual)
        total += 1
    rejected = ["module invalid;i32 main(){" + bad + "return 0;}" for bad in BAD]
    rejected.append(proof_example().replace("17179869184", "17179869185"))
    for text in rejected:
        expected = command([exe, "--check"], text.encode(), 1)
        if text == rejected[-1]:
            assert expected.startswith(b"E0701 at ["), expected
        assert command([exe, "--interpret"], text.encode(), 1) == expected
    return total


def wrong_environment(folder, module, tools):
    # Simulate flush-to-zero at compiler startup. A floating operation
    # must report the user's source span, not a site in the interpreter.
    mark = b"define void @c100_start(ptr %stack) noreturn {\n"
    patch = (b"%ctl = alloca i32\nstore i32 40832, ptr %ctl\n"
             b'call void asm sideeffect "ldmxcsr ($0)", "r,~{memory}"(ptr %ctl)\n')
    assert module.count(mark) == 1
    _, exe = compile_module(folder, "bad-env", module.replace(mark, mark+patch), 0, tools)
    source = b"module env;i32 main(){f64 x=1;return cast<i32>(x+1);}"
    start = source.index(b"x+1")
    trap = f"T0014 at [{start},{start+3})\n".encode()
    assert command([exe, "--interpret"], source, 101) == trap
    assert command([exe, "--interpret"], source.replace(b"f64", b"i32")) == b"2\n"


def maps(folder, exe):
    path = folder / "vm_map.c100"
    programs = [*batch_cases(), ("scalar", SCALARS, 0), ("imported", TRY_WORDS, 0)]
    (folder / "worker.c100").write_text(TRY_WORKER)
    for name, text, result in programs:
        path.write_text(text)
        status = 101 if isinstance(result, str) else 0
        out, err = run(ZERO, "run", path, "--print-result", status=status)
        if status:
            assert err.startswith(result.encode()+b" at ["), (name, err)
        else:
            assert out == f"{result}\n".encode(), (name, out)
        if name == "imported":
            actual = command(["/bin/sh", "-c",
                              'exec "$1" --interpret-project < "$2" 3< "$3" 4< "$4"',
                              "map", exe, path, folder, ROOT], status=status)
        else:
            actual = command([exe, "--interpret"], text.encode(), status)
        assert actual == (err if status else out), (name, actual, out, err)

    # A synchronous map in a task may use heap projections. Release
    # both owners before suspension and deliver the result at join.
    path.write_text("""module jobs;
#pure #terminates i32 keep(i32 n){return n;}
async i32 work(){
    auto a=[0,42];
    auto p=alloc(a);
    auto dst=alloc([7,9]);
    parallel_map(view(*p,0,2),view_mut(*dst,0,2),keep,2);
    i32 answer=(*dst)[1];
    free(p);
    free(dst);
    await yield_now();
    return answer;
}
async i32 main_job(){
    scope {
        auto job=spawn work();
        await yield_now();
        return await job;
    }
}
""")
    out, err = run(ZERO, "run", path, "--async", "main_job", "--print-result")
    assert not err and out == b"42\n"
    assert command([exe, "--eval", "main_job"], path.read_bytes()) == out

    for code, text in [
        ("E0500", BATCH.replace("view_mut(output", "view_mut(input")),
        ("E0500", BATCH.replace("add_five, 3", "add_five, cast<usize>(output[0])")),
        ("E0400", BATCH.replace("#pure ", "")),
        ("E0400", BATCH.replace("#terminates", "")),
        ("E0700", BATCH.replace("x + 5", "x + 6")),
        ("E0500", TRY.replace("view_mut(output", "view_mut(input")),
        ("E0400", TRY.replace("i32[4] output", "i64[4] output")),
        ("E0400", TRY.replace("auto batch", "Result<usize,u32> batch")),
        ("E0400", TRY.replace("parallel_try_map", "parallel_map")),
        ("E0600", TRY.replace("i32 main", "#pure i32 main")),
        ("E0700", TRY.replace("#requires(x < 1000)", "")),
    ]:
        expected = command([exe, "--check"], text.encode(), 1)
        assert expected.startswith(code.encode() + b" at ["), expected
        assert command([exe, "--interpret"], text.encode(), 1) == expected
    return len(programs)+1


def trace(exe, src, name, *options):
    # Reuse the public protocol, including byte ranges local to imported files.
    flags = ["--trace", *options]
    expected, err = run(ZERO, "run", src, "--async", name, *flags)
    actual = command(["/bin/sh", "-c",
                      'exec 3< "$3" 4< "$4" < "$2"; vm=$1; shift 4; exec "$vm" --eval-project "$@"',
                      "trace", exe, src, src.parent, ROOT, name, *flags])
    assert not err and expected == actual, (src, name, expected[-400:], actual[-400:])
    return actual


def asynchronous(folder, exe):
    # Includes three independent FIFO-model replays of 512 different
    # delay, cancellation, input and join order combinations.
    path = folder / "vm_task.c100"
    count = 0
    for src, name, script, result in task_fixtures(path):
        status = 101 if isinstance(result, str) else 0
        out, err = run(ZERO, "run", src, "--async", name, "--input-hex", script.hex(),
                       "--print-result", status=status)
        if status:
            assert err.startswith(result.encode() + b" at ["), (src, err)
        else:
            assert out == f"{result}\n".encode(), (src, out, err)
        data = src.read_bytes()
        args = [name, "--input-hex", script.hex()]
        if b"import " in data:
            actual = command(["/bin/sh", "-c",
                              'exec "$1" --eval-project "$2" "$3" "$4" < "$5" 3< "$6" 4< "$7"',
                              "test", exe, *args, src, src.parent, ROOT], status=status)
        else:
            actual = command([exe, "--eval", *args], data, status)
            assert command([exe, "--eval", *args], data, status) == actual
        assert actual == (err if status else out), (src, name, actual, out, err)
        for seed in ("0", "1", "18446744073709551615"):
            trace(exe, src, name, "--seed", seed, "--input-hex", script.hex())
        for flags in (["--runs", "3", "--seed", str(2**64-1)], ["--seed", "128", "--steps", "2"],
                      ["--seed", "33", "--shrink"]):
            if script:
                flags.extend(["--input-hex", script.hex()])
            ref = subprocess.run([ZERO, "schedule", src, name, *flags], capture_output=True, timeout=30)
            vm = subprocess.run(["/bin/sh", "-c",
                                 'exec 3< "$3" 4< "$4" < "$2"; vm=$1; shift 4; exec "$vm" --eval-project "$@"',
                                 "series", exe, src, src.parent, ROOT, name, "--schedule", *flags],
                                env={"PATH": "", "LC_ALL": "C"}, capture_output=True, timeout=30)
            assert vm.returncode == ref.returncode in (0, 1) and not vm.stderr and not ref.stderr
            assert json.loads(vm.stdout) == json.loads(ref.stdout), (src, name, flags[:2])
        count += 1

    for code, body in expressions.TRAPS:
        text = (expressions.PREFIX + "async i32 fail(){await yield_now();#check(false);return 0;}"
                "async i32 positive(i32 n) #requires(n>0){return n;}"
                "async i32 answer(){" + body + "}")
        path.write_text(text)
        _, err = run(ZERO, "run", path, "--async", "answer", status=101)
        assert err.startswith(code.encode())
        assert command([exe, "--eval", "answer"], text.encode(), 101) == err
        count += 1

    invalid = list(tasks.BAD)
    invalid.append(("E0200", tasks.callback_frame("auto another=read;")))
    invalid.extend((code, callbacks.BASE + body)
                   for code, cases in callbacks.INVALID.items() for body in cases)
    invalid.extend(("E0500", expressions.PREFIX.partition(";")[2] + "async i32 test(){" + body + "}")
                   for body in expressions.LIFETIMES)
    arguments = ",".join(f"u8[256] x{i}" for i in range(17))
    invalid.append(("E0200", f"async void f({arguments}){{await yield_now();}}"))
    invalid.append(("E0200", tasks.ID + "async void test(){" +
                    "".join(f"auto task{i}=id(0);" for i in range(31)) + "}"))
    for code, text in invalid:
        data = ("module invalid;i32 main(){return 1/0;}" + text).encode()
        expected = command([exe, "--check"], data, 1)
        assert expected.startswith(code.encode() + b" at ["), (text, expected)
        assert command([exe, "--interpret"], data, 1) == expected
        assert command([exe, "--eval", "main"], data, 1) == expected

    # A cancelled reader must not consume the replay byte. Exercise the
    # literal value 0xff as well as EOF and invalid invocation forms.
    data = (ROOT / "examples/cancel.c100").read_bytes()
    assert command([exe, "--eval", "race", "--input-hex", "Ff"], data) == b"255\n"
    assert command([exe, "--eval", "race"], data) == b"-1\n"
    race = ROOT / "examples/cancel.c100"
    witness = folder / "race.json"
    for options in ([], ["--steps", "1"], ["--seed", "3", "--input-hex", "Ff"]):
        raw = trace(exe, race, "race", *options)
        assert command([exe, "--eval", "race", "--trace", *options], data) == raw
        witness.write_bytes(raw)
        replay, err = run(ZERO, "schedule", race, "race", "--replay", witness)
        assert not err and json.loads(replay)["reproduced"]
    for bad in (["--seed"], ["--seed", "-1"], ["--seed", "18446744073709551616"],
                ["--steps", "0"], ["--steps", "10001"], ["--steps", "2", "--steps", "3"],
                ["--trace"], ["--seed", "1", "--seed", "2"], ["--input-hex", "ff0"]):
        command([exe, "--eval", "race", "--trace", *bad], data, 2)
    for bad in (["--input-hex"], ["--input-hex", "x0"], ["--input-hex", "a"],
                ["--input-hex", "00", "more"], ["--input-file"], ["--stdin"], ["1"]):
        command([exe, "--eval", "race", *bad], data, 2)
    for definition in ("async i32 bad(i32 n){return n;}", "async bool bad(){return true;}",
                       "async void bad(){}"):
        command([exe, "--eval", "bad"], ("module bad;" + definition).encode(), 2)

    # Two maximum sleeps exercise virtual time beyond u32.
    clock = (b"module time;async u32 run(){await sleep_ticks(4294967295);"
             b"await sleep_ticks(4294967295);#check(now_ticks()==8589934590);return 4294967295;}")
    assert command([exe, "--eval", "run"], clock) == b"4294967295\n"

    # A waiting chain consumes task slots, not synchronous call depth.
    chain = ("module chain;async i32 recur(i32 n){if(n==0){return 42;}return await recur(n-1);}"
             "async i32 run(){return await recur(4094);}")
    assert command([exe, "--eval", "run"], chain.encode()) == b"42\n"
    overflow = chain.replace("4094", "4095")
    start = overflow.index("async")
    end = overflow.index("async i32 run")
    expected = f"T0007 at [{start},{end})\n".encode()
    assert command([exe, "--eval", "run"], overflow.encode(), 101) == expected
    return count


def ownership(folder, exe):
    # Exercise the same scalar, aggregate, tagged and imported owner
    # cases as native lowering, including the complete trap byte range.
    path = folder / "owner.c100"
    (folder / "prim.c100").write_text("module prim;pub type Word=u64;pub enum State{One,Two};"
                                     "pub own Word* make(){return alloc(0);}")
    (folder / "objects.c100").write_text(objects.LIB)
    (folder / "packets.c100").write_text(tagged.LIB)
    count = 0
    for text, expected in ownership_fixtures():
        path.write_text(text)
        status = 101 if isinstance(expected, bytes) else 0
        out, err = run(ZERO, "run", path, "--print-result", status=status)
        if status:
            assert err.startswith(expected + b" at ["), err
        else:
            assert out == f"{expected}\n".encode(), out
        if "import " in text:
            actual = command(["/bin/sh", "-c",
                              'exec "$1" --interpret-project < "$2" 3< "$3" 4< "$4"',
                              "test", exe, path, folder, ROOT], status=status)
        else:
            actual = command([exe, "--interpret"], text.encode(), status)
        assert actual == (err if status else out), (text, actual, out, err)
        count += 1

    # 255 cells round to 256. Exactly 128 such blocks fit. Fill the
    # heap with smaller objects first so the second run must coalesce.
    small = ",".join(["0"]*128)
    values = ",".join(["42"]*255)
    allocation = f"alloc([{values}])"
    source = ("module pressure;type Big=i32[255];"
              "void fill(i32 n){auto p=alloc([" + small + "]);if(n>0){fill(n-1);}free(p);}"
              "i32 stack(i32 n){own Big* p=" + allocation + ";"
              "if(n>0){#check(stack(n-1)==42);}auto x=(*p)[254];free(p);return x;}"
              "i32 main(){fill(255);#check(stack(127)==42);return stack(127);}")
    assert command([exe, "--interpret"], source.encode()) == b"42\n"
    full = source.replace("return stack(127)", "return stack(128)")
    start = full.index(allocation)
    expected = f"T0007 at [{start},{start+len(allocation)})\n".encode()
    assert command([exe, "--interpret"], full.encode(), 101) == expected

    # Each recursive frame leaves two array copies in its locals.
    # The descriptor still fits in the last frame, the payload does not.
    array = ",".join(["0"]*256)
    stack = ("module pressure;type Big=i32[256];"
             "void touch(Big* p){auto a=*p;auto b=*p;touch(p);}"
             "i32 main(){auto data=alloc([" + array + "]);touch(data);free(data);return 0;}")
    start = stack.index("*p;")
    expected = f"T0010 at [{start},{start+2})\n".encode()
    assert command([exe, "--interpret"], stack.encode(), 101) == expected

    # Diagnostics must match checking even for nonexecuted code. In
    # particular an invalid consume cannot be masked by an earlier trap.
    invalid = [("E0500", "module demo;" + body) for body in scalar.REJECTIONS]
    for prefix, suite in [(scalar.TYPED_PREFIX, scalar.TYPED_BAD), (objects.PREFIX, objects.BAD),
                          (objects.P_PREFIX, objects.P_BAD), (tagged.PREFIX, tagged.BAD)]:
        for code, bodies in suite.items():
            for body in bodies:
                invalid.append((code, prefix + "i32 main(){" + body + "return 0;}"))
    invalid.extend([
        ("E0600", "module bad;i32 main(){return 1/0;}#noalloc void bad(){free(alloc(1));}"),
        ("E0500", "module bad;i32 main(){return 1/0;}void bad(){auto p=alloc(42);free(p);free(p);}"),
    ])
    for code, text in invalid:
        expected = command([exe, "--check"], text.encode(), 1)
        assert expected.startswith(code.encode() + b" at ["), (text, expected)
        assert command([exe, "--interpret"], text.encode(), 1) == expected
    return count


def callback_rejections(exe):
    # Failed lifetime, signature and effect checks prevent any execution,
    # including an earlier entry that would trap.
    for code, text in REJECT:
        if "main()" not in text:
            text += "i32 main(){return 1/0;}"
        expected = command([exe, "--check"], text.encode(), 1)
        assert expected.startswith(code.encode() + b" at ["), (text, expected)
        assert command([exe, "--interpret"], text.encode(), 1) == expected
    prefix = "module late;i32 main(){return 1/0;}void test(){i32 x=1;"
    values = ",".join(["x"] * 256)
    for code, body in [
        ("E0200", "auto a=[" + values + "];auto f=fn[a,x]()->i32{return x;};"),
        ("E0301", "auto f=fn()->i32{return x;};"),
        ("E0302", "auto f=fn[x,&x]()->i32{return x;};"),
        ("E0400", "auto f=fn[&x]()->void{x=2;};"),
        ("E0500", "auto f=fn[x]()->i32{return x;};auto saved=[f];"),
        ("E0500", "auto f=fn[&x]()->i32{return x;};auto copy=f;x=2;#check(copy()==1);"),
        ("E0500", "auto a=[x];auto v=view_mut(a,0,1);auto f=fn[v]()->i32{return v[0];};"),
        ("E0701", "auto f=fn()->void{#prove(false);};"),
    ]:
        text = (prefix + body + "}").encode()
        expected = command([exe, "--check"], text, 1)
        assert expected.startswith(code.encode() + b" at ["), (text, expected)
        assert command([exe, "--interpret"], text, 1) == expected


def generic_rejections(exe):
    source = "module late;i32 main(){return 1/0;}"
    for code, text in [
        ("E0400", params(33)), ("E0400", chain(49)), ("E0400", count(1025)),
        ("E0100", source + "void unused<T>(){return a<b<c;}"),
        ("E0400", source + "T inc<T>(T x){return x+1;}void g(){auto a=inc::<u8>(1);auto b=inc::<bool>(true);}"),
        ("E0401", source + "void f<T>(T x){}void g(){f::<u8>(256);}"),
        ("E0500", source + "void f<T>(){}void g(){f::<slice_mut<u8>>();}"),
        ("E0600", source + "#pure void put<T>(slice_mut<T> x){x[0]=1;}"
                          "void g(){auto a=[0];put::<i32>(view_mut(a,0,1));}"),
        ("E0700", source + "#terminates T f<T>(T v){return f::<T>(v);}void g(){auto x=f::<i32>(0);}"),
    ]:
        expected = command([exe, "--check"], text.encode(), 1)
        assert expected.startswith(code.encode() + b" at ["), expected
        assert command([exe, "--interpret"], text.encode(), 1) == expected


def wide_frames(folder, exe):
    # A by-value argument and its entry copy must both fit before
    # entering a function. The stack fills before the recursion limit.
    source = large_record()
    recursive = source.replace("i32 main() { return check_copy(make()); }",
        "i32 dive(Split value){return dive(value);}i32 main(){return dive(make());}").encode()
    call = b"dive(value)"
    start = recursive.index(call)
    expected = f"T0010 at [{start},{start+len(call)})\n".encode()
    assert command([exe, "--interpret"], recursive, 101) == expected

    # Even a 257-word packed packet needs two 2,048-cell VM copies
    # per frame. The 64th frame overflows the 262,144-cell stack.
    recursive = (packet_layout() +
        "i32 dive(Packet p,i32 n){if(n==0){return 42;}return dive(p,n-1);}"
        "i32 main(){return dive(make(),63);}").encode()
    assert command([exe, "--interpret"], recursive.replace(b",63)", b",62)")) == b"42\n"
    call = b"dive(p,n-1)"
    start = recursive.index(call)
    expected = f"T0010 at [{start},{start+len(call)})\n".encode()
    assert command([exe, "--interpret"], recursive, 101) == expected

    # A complete next argument no longer fits. Check the whole width
    # before copying the first word, in both physical representations.
    for n, packed in ((513, False), (1023, False), (1023, True)):
        src = initialized_layout(n, packed).replace("inspect(value);", "forward(value);").encode()
        start = src.index(b"forward(value)") + len(b"forward(")
        expected = f"T0010 at [{start},{start+5})\n".encode()
        assert command([exe, "--interpret"], src, 101) == expected

    # An edit past cell 256 must use the right field after publication.
    # A later oversize layout must preserve the previous checked revision.
    path = folder / "wide-live.c100"
    path.write_text(source)
    with subprocess.Popen([exe, "--live", path], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, env={"PATH": ""}) as child:
        def request(cmd):
            print(cmd, file=child.stdin, flush=True)
            return json.loads(child.stdout.readline())

        try:
            assert json.loads(child.stdout.readline())["ok"]
            assert request("call main")["value"] == 42
            path.write_text(source.replace("second[253]=42", "second[253]=43"))
            assert request("reload 1")["revision"] == 2
            assert request("call main")["value"] == 43
            path.write_text(source.replace("second;", "second;u32[256] a;u32[256] b;u32[2] c;"))
            failure = request("reload 2")
            assert not failure["ok"] and failure["diagnostics"][0]["code"] == "E0200"
            assert request("call main")["value"] == 43
            print("quit", file=child.stdin, flush=True)
            assert child.wait(timeout=5) == 0
        finally:
            if child.poll() is None:
                child.kill()


def layouts(exe):
    # Preserve the self-hosted layout budgets and whole-record loans.
    array_requests = {text: cells for _, text, cells in record_arrays() if cells > 16384}
    for code, text in [
        ("E0200", deep(33)),
        ("E0400", TAG_FLOW.replace("Err(8)?", "None?")),
        ("E0401", TAG_FLOW.replace("Err(8)?", "Err(256)?")),
        ("E0400", TAG_FLOW.replace("Err(e)=>{break;}", "Ok(e)=>{break;}")),
        ("E0400", TAGS.replace("Result<i32[5], i32[3]>", "Result<i32[5], i32[2]>")),
        ("E0500", "module bad;type T=Option<slice<u8>>;i32 main(){return 0;}"),
        *layout_errors(),
        *(("E0200", bad) for bad in record_limits()),
        ("E0500", PACKED_LOAN),
        ("E0400", wide().replace("Row d;", "Row d;bool tail;")),
        ("E0200", wide().replace("u8 x63;", "u8 x63;u8 extra;")),
        ("E0400", "module bad;struct A{B b;};struct B{A a;};i32 main(){return 0;}"),
        ("E0400", FIELDS.replace("Sheet a=make(r)", "const Sheet a=make(r)")),
        ("E0500", FIELDS.replace("v[1]=v[0]+1;", "a.tail=0;v[1]=v[0]+1;")),
    ]:
        expected = command([exe, "--check"], text.encode(), 1)
        assert expected.startswith(code.encode() + b" at ["), expected
        if text in array_requests:
            cells = array_requests[text]
            assert expected.endswith(f"Exceeded cells per array (limit 16384, requested {cells})\n".encode()), expected
        assert command([exe, "--interpret"], text.encode(), 1) == expected


def check(folder, exe):
    evaluate(folder, exe)
    count = manifest(exe) + floating(folder, exe)
    for name, text, result in cases():
        path = folder / (name + ".c100")
        path.write_text(text)
        status, (out, err) = oracle(path, text, result)
        actual = command([exe, "--interpret"], text.encode(), status)
        assert actual == (err if status else out), (name, actual, out, err)
        count += 1
    count += ownership(folder, exe) + asynchronous(folder, exe) + maps(folder, exe)
    rejection(exe)
    loans(folder, exe)
    layouts(exe)
    wide_frames(folder, exe)
    generic_rejections(exe)
    callback_rejections(exe)
    print(f"{exe.name} interpreted {count} cases and passed rejection, loan and fuel checks")


def main():
    # Only the compiler itself needs to be built. Every invocation of the
    # interpreter below gets an empty PATH and no compiler or linker hints.
    tools = tool_env()
    module = command([SEEDS[-1], "emit-llvm", ROOT / "compiler/seed.c100", "--compiler"])
    with tempfile.TemporaryDirectory(prefix="interpret ", dir=BUILD) as tmp:
        folder = Path(tmp)
        wrong_environment(folder, module, tools)
        for level in (0, 2):
            _, exe = compile_module(folder, f"interpreter-O{level}", module, level, tools)
            check(folder, exe)


if __name__ == "__main__":
    main()
