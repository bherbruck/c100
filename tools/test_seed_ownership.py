"""Differential tests for the seed's scalar ownership and loan profile."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, ROOT, STAGES, check, compare, run
from test_sema import OWNER, PAIR, body


# Pointer parameters belong to the callee signature. The stored value
# is still just a code pointer, or a borrowed code/context pair.
POINTER_PREFIX = """module indirect;
type Take=fn(own i32*)->i32;
type Read=fn(i32*)->i32;
type Write=fn(mut i32*)->void;
type Apply=fn_ref(own i32* p)->i32;
type Peek=fn_ref(i32*)->i32;
i32 take(own i32* p){i32 n=*p;free(p);return n;}
i32 read(i32* p){return *p;}
void inc(mut i32* p){*p=*p+1;}
i32 invoke(Apply f,own i32* p){return f(move p);}
i32 use(Peek f,i32* p){return f(p);}
"""

POINTER_CALLS = POINTER_PREFIX + """
i32 inlineCall(fn(own i32*)->i32 f){return f(alloc(42));}
i32 main(){
    i32 x=41; Read peek=read; Write bump=inc; Take eat=take;
    bump(&mut x);
    auto ptr=alloc(peek(&x));
    #check(peek(ptr)==42 && inlineCall(take)==42);
    i32 bias=1;
    auto add=fn[bias](i32* p)->i32{return *p+bias;};
    #check(use(borrow_fn(add),ptr)==43);
    #check(invoke(borrow_fn(eat),move ptr)==42);
    return eat(alloc(x));
}
"""

# A synchronous callback transfers one owner to the caller. Borrowing a
# callable changes only its dispatch context, never the result lifetime.
OWNER_CALLBACKS = """module factories;
type Owned=own i32*;
type Make=fn(i32)->Owned;
type Relay=fn(own i32*)->Owned;
type Borrowed=fn_ref(i32)->Owned;
struct Table{Make[2] callbacks;};
own i32* create(i32 n){return alloc(n);}
Owned forward(Owned p){return move p;}
Owned invoke(Borrowed f,i32 x){return f(x);}
Owned inlineCall(fn(i32)->Owned f,i32 x){return f(x);}
i32 consume(Owned p){i32 n=*p;free(p);return n;}
i32 main(){
    Relay relay=forward;
    Table ops=Table{callbacks:[create,create]};
    auto get=ops.callbacks[1];
    auto p=relay(get(42));
    auto saved=&*p;
    #check(*saved==42);
    #check(consume(move p)==42);
    p=inlineCall(create,42);
    #check(consume(move p)==42);
    #check(consume(invoke(borrow_fn(get),42))==42);
    i32 bias=1;
    auto add=fn[bias](i32 x)->Owned{return alloc(x+bias);};
    return consume(invoke(borrow_fn(add),41));
}
"""


OWNER_GUARD = """module guarded;
type Owned=own i32*;
type Guard=fn(i32 n)->Owned #requires(n>0);
own i32* create(i32 x)#requires(x>0){return alloc(x);}
i32 main(){
    Guard f=create;
    auto p=f(42);
    i32 value=*p;
    free(p);
    return value;
}
"""
OWNER_TRAP = OWNER_GUARD.replace("f(42)", "f(0)")


OWNER_AGGREGATE = """module family;
struct Row{i32 n;};
type Saved=own Option<Row>*;
type Factory=fn(i32)->Saved;
Saved make(i32 n){Option<Row> x=Some(Row{n:n});return alloc(x);}
i32 main(){
    Factory f=make;
    auto p=f(42);
    auto copy=*p;
    free(p);
    match(copy){Some(v)=>{return v.n;} None=>{return 0;}}
}
"""


POINTER_LAYOUTS = """module callback_layouts;
type Run=fn(mut Row*)->i32;
type Pick=fn(Adder*)->i32;
type Read=fn(Option<i32>*)->i32;
struct Row{i32 x;};
type Adder=fn(i32)->i32;
i32 inc(i32 x){return x+1;}
i32 call(Adder* p){return (*p)(41);}
i32 bump(mut Row* row){row.x=row.x+1;return row.x;}
i32 get(Option<i32>* p){
    auto v=*p;
    match(v){Some(x)=>{return x;}None=>{return 0;}}
}
i32 main(){
    Row r=Row{x:41};Run f=bump;
    #check(f(&mut r)==42);
    Adder plus=inc;Pick k=call;#check(k(&plus)==42);
    Read read=get;Option<i32> val=Some(r.x);return read(&val);
}
"""

# All outer slots use A, while their implementations refer to B.
# Shared pointers preserve the read contract, owners transfer once, and
# editing through a borrowed callback writes to the original binding.
POINTER_ALIASES = """module nested;
type A=fn(i32 n)->i32 #requires(n>0);
type B=fn(i32 x)->i32 #requires(x>0);
type Inspect=fn(A*)->i32;
type Consume=fn(own A*)->i32;
type Edit=fn(mut Option<A>*)->i32;
type Other=fn(mut Option<B>*)->i32;
type Borrow=fn_ref(mut A*)->i32;
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
i32 read(B* p){return (*p)(41);}
i32 take(own B* p){auto saved=*p;free(p);return saved(41);}
i32 replace(mut B* p){*p=dec;return (*p)(43);}
i32 apply(Borrow f,mut A* p){return f(p);}
i32 clear(mut Option<B>* p){
    match(*p){
        Some(f)=>{*p=None;return f(41);}
        None=>{return 0;}
    }
}
T id<T>(T f){return f;}
i32 main(){
    A op=inc;
    Inspect peek=read;
    #check(peek(&op)==42);
    Consume consume=id::<Consume>(take);
    auto heap=alloc(op);
    #check(consume(move heap)==42);
    Option<Other> saved=Some(clear);
    Option<Edit> active=id::<Option<Edit>>(saved);
    auto again=id::<Option<Other>>(active);
    Option<A> slot=Some(op);
    match(active){
        Some(f)=>{#check(f(&mut slot)==42 && f(&mut slot)==0);}
        None=>{return -1;}
    }
    match(again){
        Some(f)=>{#check(f(&mut slot)==0);}
        None=>{return -2;}
    }
    auto update=replace;
    #check(apply(borrow_fn(update),&mut op)==42);
    return op(43);
}
"""
POINTER_ALIAS_TRAP = POINTER_ALIASES.replace("saved(41)", "saved(0)")


# A and B are equivalent. Strict has a different guard. Exercise
# value copies, thin and borrowed dispatch, a mutable slot and an owner
# whose saved array remains callable after free.
CALLBACK_ROWS = """module slots;
type A=fn(i32 n)->i32 #requires(n>0);
type B=fn(i32 x)->i32 #requires(x>0);
type Strict=fn(i32 x)->i32 #requires(x>1);
type Table=A[2];
type Pair=B[2];
type Map=fn(A[2])->Table;
type Inspect=fn(slice<A>)->i32;
type Write=fn_ref(slice_mut<A>)->i32;
type Edit=fn(mut Table*)->i32;
type Take=fn(own Table*)->i32;
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
i32 strict(i32 n) #requires(n>1){return n+2;}
Pair reverse(B[2] row){return [row[1],row[0]];}
i32 read(slice<B> row){return row[0](43);}
i32 write(slice_mut<B> row){row[0]=inc;return row[1](41);}
i32 apply(Write w,slice_mut<A> row){return w(row);}
i32 edit(mut Pair* p){
    auto old=*p;
    auto slot=&mut (*p)[0];
    *slot=dec;
    return old[0](41);
}
i32 consume(own Pair* p){
    Pair row=*p;
    free(p);
    return row[0](43);
}
T id<T>(T value){return value;}
i32 main(){
    Table original=[inc,dec];
    auto first=id::<Table>(original);
    auto second=id::<Pair>(first);
    auto extra=id::<Strict[2]>([strict,strict]);
    #check(extra[0](40)==42);
    Map turn=reverse;
    auto reversed=turn(second);
    Inspect inspect=read;
    #check(inspect(view(reversed,0,2))==42);
    auto set=write;
    #check(apply(borrow_fn(set),view_mut(reversed,0,2))==42);
    #check(reversed[0](41)==42 && original[0](41)==42);
    Edit change=edit;
    #check(change(&mut reversed)==42 && reversed[0](43)==42);
    auto heap=alloc(reversed);
    Take take=consume;
    return take(move heap);
}
"""
CALLBACK_ROWS_TRAP = CALLBACK_ROWS.replace("free(p);\n    return row[0](43);",
                                           "free(p);\n    return row[0](0);")
CALLBACK_TAG_ROWS = """module dispatch;
type A=fn(i32)->i32;
type B=fn(i32)->i32;
type Table=A[2];
type Other=B[2];
type Read=fn(Table*)->i32;
type Choice=Option<A[2]>;
type Pick=Option<B[2]>;
i32 inc(i32 n){return n+1;}
i32 dec(i32 n){return n-1;}
i32 consult(Other* p){return (*p)[0](41);}
Choice wrap(Pick input){return input;}
Result<i32,Table> pass(Result<i32,Other> answer){return Ok(answer?);}
i32 main(){
    Table data=[inc,dec];
    Read read=consult;
    #check(read(&data)==42);
    Choice saved=Some(data);
    auto copy=wrap(saved);
    auto p=&mut data;
    (*p)[0]=dec;
    match(copy){
        Some(row)=>{#check(row[0](41)==42);}
        None=>{return 0;}
    }
    match(pass(Err(data))){
        Ok(n)=>{return -1;}
        Err(row)=>{return row[0](43);}
    }
}
"""
# An inferred callback row typedef must precede the matrix that uses it.
CALLBACK_MATRIX = """module local_rows;
type A=fn(i32)->i32;
type B=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
i32 dec(i32 n){return n-1;}
type Table=A[2];
type Pair=B[2];
type Matrix=Table[2];
i32 main(){
    Matrix grid=[[inc,inc],[inc,inc]];
    auto p=&mut grid;
    auto row=&mut (*p)[1];
    (*row)[0]=dec;
    return grid[1][0](43);
}
"""
# Row types have different declaration IDs at every level. Copies
# and matches retain the old cells after writes through a pointer or view.
MATRIX_ALIASES = """module matrices;
type A=fn(i32 n)->i32 #requires(n>0);
type B=fn(i32 x)->i32 #requires(x>0);
type Row=A[2];
type Pair=B[2];
type Grid=Row[2];
type Table=Pair[2];
type Copy=fn(Grid)->Grid;
type Edit=fn(mut Grid*)->i32;
type Read=fn(slice<Row>)->i32;
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
Table copy(Table t){return t;}
i32 read(slice<Pair> rows){return rows[1][1](41);}
i32 edit(mut Table* p){
    auto before=*p;
    auto row=&mut (*p)[1];
    (*row)[1]=dec;
    return before[1][1](41);
}
void patch(slice_mut<Pair> rows){rows[1][0]=inc;}
T id<T>(T t){return t;}
i32 run(u8 mode){
    Grid data=[[inc,dec],[dec,inc]];
    Copy clone=copy;
    Table saved=clone(data);
    auto first=id::<Grid>(saved);
    auto second=id::<Table>(first);
    Option<Grid> full=Some(first);
    Option<Table> tagged=full;
    Edit update=edit;
    #check(update(&mut data)==42);
    #check(data[1][1](43)==42 && second[1][1](41)==42);
    patch(view_mut(data,0,2));
    #check(data[1][0](41)==42 && data[0][1](43)==42);
    Read inspect=read;
    #check(inspect(view(saved,0,2))==42);
    if (mode==1){return data[2][1/0](0);}
    if (mode==2){return data[0][2](1/0);}
    if (mode==3){#check(false);}
    if (mode==4){return data[1][1](0);}
    match(tagged){
        Some(t)=>{return t[1][1](41);}
        None=>{return -1;}
    }
}
i32 main(){return run(0);}
"""
MATRIX_ALIAS_TRAP = MATRIX_ALIASES.replace("return run(0);", "return run(4);")


def deep_rows(depth, *, local=False, scalar=False):
    """Keep each literal and postfix walk within the expression budget."""
    leaf = "i32" if scalar else "fn(i32)->i32"
    text = ["module deep;", f"type A0={leaf};type B0={leaf};"]
    text.extend(f"type A{i+1}=A{i}[1];type B{i+1}=B{i}[1];" for i in range(depth))
    if not scalar:
        text.append("i32 inc(i32 n){return n+1;}")
    if not local:
        text.append(f"B{depth} copy(A{depth} x){{return x;}}")
    text.append("i32 main(){")
    value = "42" if scalar else "inc"
    for i in range(0, depth, 64):
        chunk = min(64, depth-i)
        text.append(f"A{i+chunk} x{i}=" + "["*chunk + value + "]"*chunk + ";")
        value = f"x{i}"
    text.append(f"B{depth} b=" + (value if local else f"copy({value})") + ";")
    value = "b"
    for i in range(0, depth, 64):
        text.append(f"auto y{i}=" + value + "[0]"*min(64, depth-i) + ";")
        value = f"y{i}"
    text.append("return " + value + (";}" if scalar else "(41);}"))
    return "".join(text)


CALLBACK_WIDE = """module large;
type A=fn(i32)->i32;
type B=fn(i32)->i32;
i32 inc(i32 n){return n+1;}
i32 dec(i32 n){return n-1;}
type Wide=A[257];type Alt=B[257];
void update(mut Alt* x){(*x)[256]=inc;}
i32 main(){Wide a=[""" + ",".join(["dec"]*257) + """];update(&mut a);return a[256](41);}
"""


POINTER_TRAP = """module callback_trap;
type Read=fn(i32* p,i32 n)->i32 #requires(n>0);
i32 get(i32* p,i32 n)#requires(n>0){return *p;}
i32 main(){i32 x=42;Read f=get;return f(&x,0);}
"""

MATRIX_TYPES = "type A=fn(i32)->i32;type B=fn(i32)->i32;type Row=A[2];type Grid=Row[2];"

POINTER_ERRORS = {
    "E0400": [
        MATRIX_TYPES + "type Pair=B[3];"
        "type F=fn(Row[3])->i32;i32 receive(Pair[2] t){return 0;}i32 main(){F f=receive;return 0;}",
        MATRIX_TYPES + "Grid flat(B[4] r){return r;}i32 main(){return 0;}",
        MATRIX_TYPES + "type Pair=B[3];"
        "type Table=Pair[2];void edit(mut Grid* p){mut Table* q=p;}i32 main(){return 0;}",
        MATRIX_TYPES + "type Pair=B[3];"
        "type F=fn(slice<Row>)->i32;i32 receive(slice<Pair> s){return 0;}i32 main(){F f=receive;return 0;}",
        MATRIX_TYPES + "type Pair=B[2];"
        "type Table=Pair[2];type F=fn(slice<Row>)->i32;i32 receive(slice_mut<Pair> s){return 0;}"
        "i32 main(){F f=receive;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;type Row=A[2];type Grid=Row[2];"
        "type Pair=B[2];type Table=Pair[2];Option<Grid> castTag(Option<Table> t){return t;}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32 x)->i32 #requires(x>0);type Row=A[2];"
        "type Grid=Row[2];type Pair=B[2];type Table=Pair[2];type F=fn(mut Grid*)->i32;"
        "i32 receive(mut Table* p){return 0;}i32 main(){F f=receive;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;type F=fn(A[2])->i32;"
        "i32 g(B[3] v){return 0;}i32 main(){F f=g;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;type F=fn(slice<A>)->i32;"
        "i32 g(slice_mut<B> v){return 0;}i32 main(){F f=g;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;type F=fn(slice<A>)->i32;"
        "i32 g(slice<B> v){return 0;}i32 main(){F f=g;return 0;}",
        "type A=fn(i32 n)->i32 #requires(n>0);type B=fn(i32 x)->i32 #requires(x>1);"
        "type F=fn(A[2])->i32;i32 g(B[2] v){return 0;}i32 main(){F f=g;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;type Row=A[2];type Pair=B[2];"
        "i32 g(Row* v){Pair* p=v;return 0;}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;Option<A[2]> g(Option<B[2]> x){return x;}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;type Row=A[2];type Pair=B[2];"
        "i32 g(Row* v){mut Pair* p=v;return 0;}"
        "i32 main(){return 0;}",
        "type A=fn(i32 n)->i32 #requires(n>0);type B=fn(i32 x)->i32 #requires(x>1);"
        "type F=fn(mut Option<A>*)->i32;i32 sink(mut Option<B>* p){return 0;}"
        "i32 main(){F f=sink;return 0;}",
        "type A=fn(i32)->i32 #pure;type B=fn(i32)->i32;"
        "type F=fn(mut A*)->i32;i32 sink(mut B* p){return 0;}i32 main(){F f=sink;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32 #terminates;"
        "type F=fn(A*)->i32;i32 sink(B* p){return 0;}i32 main(){F f=sink;return 0;}",
        "type A=fn(i32)->i32;type B=async fn(i32)->i32;"
        "type F=fn(A*)->i32;i32 sink(B* p){return 0;}i32 main(){F f=sink;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;"
        "type F=fn(A*)->i32;i32 sink(mut B* p){return 0;}i32 main(){F f=sink;return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;type F=fn(mut A*)->i32;"
        "i32 sink(own B* p){free(p);return 0;}i32 main(){F f=sink;return 0;}",
        "type Box=own i64*;type Make=fn(i32)->Box;"
        "own i32* make(i32 n){return alloc(n);}i32 main(){Make f=make;return 0;}",
        "type F=fn()->Box;type Box=own F*;",
        "type F=fn(F*)->void;",
        "type F=fn(G*)->void;type G=fn(F*)->void;",
        "i32 main(){Read f=take;return 0;}",
        "i32 main(){Take f=read;return 0;}",
        "void put(i32* x){}i32 main(){Write f=put;return 0;}",
    ],
    "E0500": [
        MATRIX_TYPES + "type Pair=B[2];"
        "type Table=Pair[2];void edit(mut Grid* p){mut Table* q=&mut *p;auto first=(*p)[0];"
        "(*q)[1]=first;}i32 main(){return 0;}",
        MATRIX_TYPES + "type Pair=B[2];"
        "type Table=Pair[2];void edit(own Grid* p){Table* q=&*p;free(p);auto old=*q;}i32 main(){return 0;}",
        "type A=fn(i32)->i32;type Row=A[2];void bad(mut Row* p){auto q=&mut (*p)[0];auto f=(*p)[1];*q=f;}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type Row=A[2];void bad(own Row* p){auto q=&(*p)[0];free(p);auto v=*q;}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type Row=A[2];void bad(Row* p){auto q=&mut (*p)[0];}"
        "i32 main(){return 0;}",
        "type A=fn(i32)->i32;type B=fn(i32)->i32;type F=fn(own A*)->i32;"
        "i32 sink(own B* p){free(p);return 0;}i32 add(i32 n){return n+1;}"
        "i32 main(){F f=sink;own A* p=alloc(add);auto loan=&*p;auto n=f(move p);return (*loan)(n);}",
        "type F=async fn(own i32*)->i32;",
        "type Box=own i32*;type Make=async fn(i32)->Box;",
        "type Box=own i32*;type Make=fn(i32)->Box;"
        "void bad(Make f){auto p=f(1);free(p);free(p);}i32 main(){return 0;}",
        "type Box=own i32*;type Make=fn_ref(i32)->Box;"
        "i32 bad(Make f){auto p=f(1);auto q=&*p;free(p);return *q;}i32 main(){return 0;}",
        "type Ref=i32*;type F=fn()->Ref;",
        "type F=fn(Peek*)->i32;",
        "i32 main(){Take f=take;auto p=alloc(42);return f(p);}",
        "i32 main(){Take f=take;auto p=alloc(42);auto n=f(move p);free(p);return n;}",
        "i32 main(){Take f=take;auto p=alloc(42);auto q=&*p;auto n=f(move p);return n+*q;}",
        "type Both=fn(i32*,mut i32*)->void;void both(i32* a,mut i32* b){}"
        "i32 main(){Both f=both;i32 x=0;f(&x,&mut x);return 0;}",
        "type Both=fn(own i32*,own i32*)->void;void both(own i32* a,own i32* b){free(a);free(b);}"
        "i32 main(){Both f=both;auto p=alloc(42);f(move p,move p);return 0;}",
    ],
    "E0600": [
        "type Pure=fn(mut i32*)->void #pure;i32 main(){Pure f=inc;return 0;}",
        "type Box=own i32*;type Make=fn(i32)->Box #pure;"
        "own i32* make(i32 n){return alloc(n);}i32 main(){Make f=make;return 0;}",
    ],
}


THIN_PREFIX = """module callbacks;
type Op=fn(i32)->i32 #noalloc;
type Also=fn(i32)->i32 #noalloc;
type Wide=fn(i32)->i32;
type Unary=fn_ref(i32)->i32;
type Guard=fn(i32 n)->i32 #requires(n>0);
type Different=fn(i32 n)->i32 #requires(n>1);
type Total=fn(i32)->i32 #noalloc #terminates;
i32 inc(i32 n){return n+1;}
i32 dec(i32 n){return n-1;}
i32 positive(i32 m)#requires(m>0){return m+1;}
i32 dirty(i32 n){auto p=alloc(n);free(p);return 0;}
i32 use(Unary f,i32 n){return f(n);}
i32 switchToDec(mut Op* slot){*slot=dec;return 41;}
void swapA(Unary f, mut Op* slot){*slot=dec;auto t=f(1);}
void swapB(mut Op* slot, Unary f){swapA(f,&mut *slot);}
"""

THIN_HEAP = """module heap;
type Op=fn(i32)->i32 #noalloc;
i32 inc(i32 n){return n+1;}
i32 main(){
    own Op* p=alloc(inc);
    #check((*p)(41)==42);
    auto saved=*p;
    free(p);
    return saved(41);
}
"""

THIN_SLOTS = """module slots;
type Op = fn(i32)->i32 #noalloc;
type Other = fn(i32)->i32 #noalloc;
struct Dispatch { i32 key; Op call; };
i32 inc(i32 n) { return n+1; }
i32 dec(i32 n) { return n-1; }
i32 swap(mut Other* slot) { *slot = dec; return 41; }
Op save(Op* slot) { return *slot; }
i32 main() {
    Op local = inc;
    auto target = &mut local;
    auto saved = save(&*target);
    #check((*target)(swap(&mut *target)) == 42);
    #check((*target)(43) == 42 && saved(41) == 42);
    Op[2] ops = [inc,dec];
    auto ref = &mut ops[1];
    *ref = saved;
    auto shared = &*ref;
    auto get = fn[shared](i32 n)->i32 { return (*shared)(n); };
    #check(get(41) == 42 && ops[0](41) == 42);
    auto driver = Dispatch{key:7,call:inc};
    auto entry = &mut driver.call;
    *entry = dec;
    #check(driver.key == 7 && driver.call(43) == 42);
    auto viewSlot = &mut view_mut(ops,0,1)[0];
    *viewSlot = dec;
    #check(ops[0](43) == 42);
    return (*(&local))(43);
}
"""


THIN_LOANS = THIN_PREFIX + """
struct Table{Op entry;};
own Op* create(){return alloc(inc);}
own Also* relay(own Op* p){return move p;}
Op snapshot(Also* p){return *p;}
i32 main(){
    auto first=create();
    auto q=relay(move first);
    auto previous=snapshot(q);
    auto x=(*q)(switchToDec(&mut *q));
    #check(x==42 && (*q)(43)==42);
    free(q);
    #check(previous(41)==42);
    Op f=inc;
    auto p=&mut f;
    *p=dec;
    #check(use(borrow_fn(f),43)==42);
    auto shared=&f;
    auto call=fn[shared]()->i32{return (*shared)(43);};
    #check(call()==42);
    Op[2] row=[inc,dec];
    auto element=&mut row[0];
    *element=dec;
    #check(row[0](43)==42);
    auto table=Table{entry:inc};
    auto field=&mut table.entry;
    *field=dec;
    #check(table.entry(43)==42);
    auto c=alloc(fn(i32 y)->i32{return y+1;});
    auto copied=*c;
    free(c);
    arena r{
        mut Op* local=alloc(r,inc);
        const Also* a=&*local;
        #check((*a)(41)==42);
        *local=dec;
        #check((*local)(43)==42);
    }
    return copied(41);
}
"""

THIN_TRAP = THIN_PREFIX + """i32 main(){
    own Guard* p=alloc(positive);
    auto n=(*p)(0);
    free(p);
    return n;
}
"""

THIN_BAD = {
    "E0400": (
        "own Guard* p=alloc(positive);own Different* q=move p;free(q);",
        "own Op* p=alloc(inc);own Total* q=move p;free(q);",
        "own Op* p=alloc(inc);i32 x=2;*p=fn[x](i32 n)->i32{return n+x;};free(p);",
        "own Op* p=alloc(inc);own Wide* q=move p;free(q);",
        "own Wide* p=alloc(inc);own Op* q=move p;free(q);",
        "own Guard* p=alloc(inc);free(p);",
        "own Guard* p=alloc(positive);*p=inc;free(p);",
        "own Op* p=alloc(fn(i64 n)->i32{return 1;});free(p);",
        "Op f=inc;auto p=&f;*p=dec;",
    ),
    "E0500": (
        "auto p=&inc;",
        "auto p=alloc(inc);auto q=p;free(q);",
        "Op f=inc;Op* p=&f;mut Op* q=&mut *p;*q=dec;",
        "i32 n=1;auto p=alloc(fn[n](i32 x)->i32{return x+n;});free(p);",
        "own Op* p=alloc(inc); auto r=&*p;free(p);auto n=(*r)(1);",
        "auto p=alloc(inc);auto q=move p;auto n=(*p)(1);free(q);",
        "auto p=alloc(inc);free(p);free(p);",
        "Op f=inc;auto p=&mut f;auto n=f(1);*p=dec;",
        "Op f=inc;auto p=&mut f;auto c=fn[f]()->i32{return f(0);};*p=dec;",
        "Op f=inc;auto p=&f;f=dec;auto n=(*p)(0);",
        "Op f=inc;auto p=&f;auto c=fn[p]()->i32{return (*p)(0);};f=dec;auto n=c();",
        "Op f=inc;auto p=&mut f;auto n=use(borrow_fn(f),41);*p=dec;",
        "Op f=inc;swapA(borrow_fn(f),&mut f);",
        "Op f=inc;swapB(&mut f,borrow_fn(f));",
        "Op f=inc;auto n=use(borrow_fn(f),switchToDec(&mut f));",
    ),
    "E0600": (
        "own Op* p=alloc(dirty);free(p);",
        "own Op* p=alloc(inc);*p=dirty;free(p);",
    ),
}


IMMEDIATE = """module immediate;
enum State { Idle, Ready };
struct Box { i32 value; };
#pure i32 load(i32 x) { return *(&x); }
i32 reset(i32 old, mut i32* p) { *p = 0; return old; }
usize next(mut i32* calls) { *calls = *calls + 1; return 0; }
i32 main() {
    i32 value = 41;
    auto named = &mut value;
    #check(*named + *(&value) == 82);
    auto shared = &value;
    #check(*shared + *(&mut value) == 82);
    #check(reset(*(&((value))), &mut value) == 41 && value == 0);
    value = 42;
    #check(reset(*(&mut value), &mut value) == 42 && value == 0);
    bool ok = true;
    State state = State.Ready;
    #check(*(&ok) && *(&mut state) == State.Ready);
    u64 top = 18446744073709551615;
    #check(*(&top) == 18446744073709551615);
    f32 f = 21.0;
    f64 g = 21.0;
    #check(cast<i32>(*(&f)) + cast<i32>(*(&mut g)) == 42);
    i32 calls = 0;
    auto rows = [Box{value: 41}];
    #check(*(&mut rows[next(&mut calls)].value) == 41 && calls == 1);
    i32 x = load(41);
    auto p = &mut x;
    #check(*(&*p) == 41 && *(&mut *p) == 41);
    auto read = fn[&x]() -> i32 { return *(&x); };
    return read() + 1;
}
"""

IMMEDIATE_TRAP = """module trap;
i32 main() {
    auto row = [42];
    return *(&row[1]);
}
"""


TRANSFERS = """module transfers;
#pure i32 read(i32* p){ return *p; }
own i32* take(own i32* item){ return move item; }
#effects(alloc) own i32* create(i32 x){return alloc(x);}
void add(mut i32* dest, i32* delta){*dest=*dest+*delta;}
i32 main(){
    own i32* first=create(10);
    auto second=take(move first);
    first=alloc(32);
    add(&mut *second, first);
    auto shared=&*second;
    auto copy=shared;
    auto get=fn[copy]()->i32{return *copy;};
    auto also=get;
    i32 n=also();
    *second=0;
    free(first);
    free(move second);
    free(create(1));
    free(alloc(1));
    return n;
}
"""
FLOW = """module flow;
i32 consume(own i32* p, bool early){
    i32 value=*p;
    if(early){free(p);return value;}
    auto q=move p;
    free(q);
    return value;
}
i32 main(){
    auto p=alloc(1);
    while(*p<42){
        i32 n=*p+1;
        free(p);
        p=alloc(n);
        auto tmp=alloc(*p);
        if(n<10){free(tmp);continue;}
        free(tmp);
        if(n==42){break;}
    }
    auto q=alloc(0);
    if(*p==42){free(q);}else{free(q);}
    q=alloc(42);
    #check(consume(move q,true)==42);
    return consume(move p,false);
}
"""
LOANS = """module loans;
i32 read(i32* x){return *x;}
void swap(mut i32* a, mut i32* b){
    auto held=*a;
    *a=*b;
    *b=held;
}
i32 main(){
    i32 x=0;
    i32 y=1;
    mut i32* outer=&mut x;
    auto inner=&mut *outer;
    *inner=20;
    *outer=*outer+22;
    swap(&mut x,&mut y);
    i32* q=&y;
    auto z=q;
    auto n=read(z);
    y=1;
    return n;
}
"""
ARENAS = """module arenas;
i32 get(i32* x){return *x;}
i32 main(){
    i32 n=0;
    arena a {
        auto x=alloc(a,40);
        while(n<3){
            arena b {
                auto y=alloc(b,n);
                n=n+1;
                if(*y==0){continue;}
                *x=*x+*y;
                break;
            }
        }
        auto ref=&*x;
        auto read=fn[ref]()->i32{return *ref;};
        #check(read()==41);
        *x=42;
        return get(&*x);
    }
}
"""
TAKE = "i32 take(own i32* q){free(q);return 2;}"
SET = "i32 set(mut i32* p){*p=2;return *p;}"
CAPTURE = OWNER + "auto r=&*p;auto f=fn[r]()->i32{return *r;};"
REJECTIONS = [
    body(OWNER),
    body(OWNER+"free(p);free(p);"),
    body(OWNER+"free(p);auto q=move p;free(q);"),
    body(OWNER+"auto q=move p;auto n=*p;free(q);"),
    body(OWNER+"auto q=move p;auto r=move p;free(q);free(r);"),
    body(OWNER+"auto q=p;free(p);free(q);"),
    body(OWNER+"p=alloc(2);free(p);"),
    body(OWNER+"auto q=&*p;free(p);auto n=*q;"),
    body(OWNER+"auto q=&*p;auto r=q;free(p);auto n=*r;"),
    body(OWNER+"auto r=&*p;auto q=move p;auto n=*r;free(q);"),
    body(OWNER+"auto r=&mut *p;auto n=*p;*r=n;free(p);"),
    body(OWNER+"auto q=alloc(move p);"),
    body(OWNER+"auto q=[move p];"),
    body(OWNER+"auto q=fn[p]()->i32{return *p;};free(p);"),
    body(OWNER+"auto n=take(p);",TAKE),
    body(OWNER+"*p=take(move p);",TAKE),
    body(OWNER+"pair(p,move p);","void pair(i32* a,own i32* b){free(b);}"),
    body(OWNER+"pair(move p,p);","void pair(own i32* a,i32* b){free(a);}"),
    body(OWNER+"pair(&mut *p,p);",PAIR),
    body(OWNER+"if(true){free(p);}"),
    body(OWNER+"while(false){free(p);}free(p);"),
    body("while(false){auto p=alloc(1);break;}"),
    body("while(false){auto p=alloc(1);continue;}"),
    body("if(true){auto p=alloc(1);}"),
    body("", "void bad(own i32* p){}"),
    body("", "own i32* bad(){auto p=alloc(42);return p;}"),
    body("", "i32* leak(){i32 x=1;return &x;}"),
    body("", "struct Bad{own i32* p;};"),
    body("", "struct Bad{i32* p;};"),
    body("i32 x=1;auto p=&mut x;auto q=p;"),
    body("i32 x=1;auto p=&mut x;auto q=&mut *p;*p=1;*q=2;"),
    body("i32 x=1;auto p=&mut x;auto y=x;*p=2;"),
    body("i32 x=1;auto p=&x;auto q=&mut *p;"),
    body("i32 x=1;auto p=&x;x=3;auto n=*p;"),
    body("i32 x=1;auto p=&mut x;while(*p==x){}"),
    body("i32 x=1;auto p=&x;auto f=fn[p]()->i32{return *p;};while(f()==set(&mut x)){}", SET),
    body("i32 x=1;pair(&mut x,&x);", PAIR),
    body("i32 x=1;x=set(&mut x);", SET),
    body("i32 x=1;auto p=&mut x;auto f=fn[&x]()->i32{return x;};*p=2;"),
    body("i32 x=1;auto f=fn[&x](i32 a)->i32{return x;};auto y=f(set(&mut x));", SET),
    body("i32 x=1;auto y=fn[&x](mut i32* q)->i32{return x;}(&mut x);"),
    body(CAPTURE+"auto copy=f;*p=42;auto y=copy();free(p);"),
    body(CAPTURE+"auto copy=f;free(p);auto y=copy();"),
    body(OWNER+"auto r=&*p;free(p);auto f=fn[r]()->i32{return *r;};"),
    body(OWNER+"auto r=&*p;auto f=fn[r](i32 n)->i32{return *r;};auto y=f(take(move p));",TAKE),
    body("arena a{auto p=alloc(a,1);free(p);}"),
    body("arena a{auto p=alloc(a,1);auto q=move p;}"),
    body("arena a{arena b{auto x=alloc(a,1);}}"),
    body("", "i32* leak(){arena r{auto x=alloc(r,1);return &*x;}}"),
]


# The two address-width types deliberately have the same C representation
# as a 64-bit integer. They still have distinct C100 identities.
SCALARS = [
    ("i8", "-128", "127"), ("u8", "0", "255"),
    ("i16", "-32768", "32767"), ("u16", "0", "65535"),
    ("i32", "-2147483648", "2147483647"), ("u32", "0", "4294967295"),
    ("i64", "-9223372036854775808", "9223372036854775807"),
    ("u64", "0", "18446744073709551615"),
    ("isize", "-9223372036854775808", "9223372036854775807"),
    ("usize", "0", "18446744073709551615"),
    ("bool", "false", "true"),
    ("State", "State.Low", "State.High"),
]


def scalar_program():
    parts = ["module scalars;enum State{Low,High};"]
    calls = []
    for i, (ty, low, high) in enumerate(SCALARS):
        # An expected pointer slot supplies literal width on allocation.
        # auto takes the actual initializer type, including enum identity.
        parts.append(f"""
type Item{i}={ty};
type Holder{i}=own Item{i}*;
type Loan{i}=Item{i}*;
type Write{i}=mut Item{i}*;
type Getter{i}=fn_ref()->{ty};
#pure {ty} read{i}(Loan{i} p){{return *p;}}
#effects(external) void set{i}(Write{i} p,{ty} n){{*p=n;}}
{ty} invoke{i}(Getter{i} cb){{return cb();}}
Holder{i} create{i}(){{return alloc({low});}}
own {ty}* pass{i}(Holder{i} src){{return move src;}}
void test{i}(){{
    own {ty}* p=alloc({high});
    #check(read{i}(p)=={high});
    auto q=pass{i}(move p);
    set{i}(&mut *q,{low});
    {ty}* shared=&*q;
    auto getter=fn[shared]()->{ty}{{return *shared;}};
    #check(invoke{i}(borrow_fn(getter))=={low});
    *q={high};
    #check(*q=={high});
    free(move q);
    p=create{i}();
    #check(*p=={low});
    free(p);
    free(pass{i}(alloc({high})));
    {ty} local={low};
    mut {ty}* alias=&mut local;
    auto again=&mut *alias;
    *again={high};
    #check(*alias=={high});
    auto inferred=alloc(local);
    #check(*inferred=={high});
    free(inferred);
    arena r {{
        Write{i} a=alloc(r,{low});
        #check(*a=={low});
        *a={high};
        #check(read{i}(&*a)=={high});
        set{i}(alloc(r,local),{low});
    }}
}}
""")
        calls.append(f"test{i}();")
    parts.append("i32 main(){" + "".join(calls) + "return 42;}")
    return "\n".join(parts)


TYPED = scalar_program()
QUALIFIED = """module qualified;
import prim;
type Ptr=own prim.Word*;
#pure prim.Word read(prim.Word* arg){return *arg;}
void modify(mut prim.Word* arg){*arg=18446744073709551615;}
own T* relay<T>(own T* x){return move x;}
i32 main(){
    Ptr p=prim.make();
    #check(read(p)==0);
    modify(&mut *p);
    auto q=relay::<u64>(move p);
    #check(read(q)==18446744073709551615);
    free(q);
    prim.State local=prim.State.One;
    mut prim.State* m=&mut local;
    *m=prim.State.Two;
    #check(local==prim.State.Two);
    return 42;
}
"""

TYPED_BAD = {
    "E0400": [
        "own u8* p=alloc(cast<i8>(42));free(p);",
        "own bool* p=alloc(1);free(p);",
        "own u32* p=alloc(false);free(p);",
        "own i64* p=alloc(0);own isize* q=move p;free(q);",
        "own usize* p=alloc(0);own u64* q=move p;free(q);",
        "own bool* p=alloc(true);*p=0;free(p);",
        "u8 n=42;u16* p=&n;",
        "arena r{auto n=otherMut(alloc(r,42));}",
        "u8 n=42;auto p=&n;*p=3;",
        "i32 x=1;*(&x)=0;",
        "i32 x=1;*(&mut x)=0;",
        "own u16* p=alloc(3);u32 a=*p;free(p);",
        "own bool* p=alloc(false);bool b=p;free(p);",
        "u8 n=42;auto p=&n;auto z=*n;",
        "u32 n=1;auto p=&n;bool b=p==p;",
        "u32 n=1;auto p=&n;u32 z=cast<u32>(p);",
        "own u64* p=alloc(42);auto n=other(p);free(p);",
        "own Left* p=alloc(Right.X);free(p);",
        "own Left* p=alloc(Left.X);*p=Right.X;free(p);",
        "own Left* p=alloc(0);free(p);",
    ],
    "E0401": [
        "own u8* p=alloc(256);free(p);",
        "own i8* p=alloc(-129);free(p);",
        "own u64* p=alloc(18446744073709551616);free(p);",
        "own i64* p=alloc(0);*p=-9223372036854775809;free(p);",
    ],
    "E0500": [
        "own u64* p=alloc(42);auto q=p;free(q);",
        "own i8* p=alloc(-1);free(p);free(p);",
        "own u16* p=alloc(1);auto q=move p;auto n=*p;free(q);",
        "own bool* p=alloc(true);auto r=&*p;free(p);auto b=*r;",
        "own i64* p=alloc(1);auto r=&*p;auto q=move p;auto x=*r;free(q);",
        "own usize* p=alloc(0);auto r=&mut *p;auto n=*p;*r=n;free(p);",
        "own i16* p=alloc(9);auto r=&*p;auto f=fn[r]()->i16{return *r;};"
        "free(p);auto n=f();",
        "bool flag=false;auto p=&mut flag;bool n=flag;*p=n;",
        "u16 n=1;auto p=&mut n;while(*p==n){}",
        "i32 x=1;auto p=&mut x;auto n=*(&x)+*p;",
        "i32 x=1;auto p=&x;auto n=*(&mut x)+*p;",
        "i32 x=1;x=*(&x)+1;",
        "i32 x=1;auto n=held(&mut x,*(&x));",
        "i32 x=1;auto n=held(&mut x,*(&mut x));",
        "i32 x=1;auto n=readOnly(&x,*(&mut x));",
        "i32 x=1;auto g=fn[&x]()->i32{return x;};auto n=*(&mut x)+g();",
        "const i32 x=1;auto n=*(&mut x);",
        "Left a=Left.X;auto p=&a;a=Left.X;auto n=*p;",
        "u8 n=1;auto p=&mut n;auto f=fn[n]()->u8{return n;};*p=f();",
        "own u8* p=alloc(1);auto q=alloc(move p);",
        "own u16* p=alloc(1);auto q=&p;free(p);",
        "own bool* p=alloc(true);auto q=[move p];",
        "own u32* p=alloc(1);if(true){free(p);}",
        "arena r{mut i64* p=alloc(r,0);free(p);}",
        "arena r{mut u16* p=alloc(r,0);auto q=move p;}",
        "arena r{arena b{mut i8* p=alloc(r,-1);}}",
    ],
}
TYPED_PREFIX = ("module demo;enum Left{X};enum Right{X};"
                "i32 held(mut i32* p,i32 x){return x;}i32 readOnly(i32* p,i32 x){return x;}"
                "usize other(usize* n){return *n;}i8 otherMut(mut i8* p){return *p;}")


def thin_checks(src, out):
    compare(src, out, POINTER_CALLS)
    compare(src, out, OWNER_CALLBACKS)
    compare(src, out, OWNER_AGGREGATE)
    compare(src, out, OWNER_GUARD)
    compare(src, out, OWNER_TRAP, b"T0004")
    compare(src, out, POINTER_LAYOUTS)
    compare(src, out, CALLBACK_ROWS)
    # Ten functions and one borrowed adapter. Table and Pair share id,
    # while the stricter predicate requires a separate instance.
    assert run(STAGES[-1], "emit-c", src)[0].count(b"{p(") == 13
    compare(src, out, CALLBACK_ROWS_TRAP, b"T0004")
    compare(src, out, CALLBACK_TAG_ROWS)
    compare(src, out, CALLBACK_WIDE)
    compare(src, out, CALLBACK_MATRIX)
    compare(src, out, MATRIX_ALIASES)
    # Eight ordinary functions and one id body shared by Grid and Table.
    assert run(STAGES[-1], "emit-c", src)[0].count(b"{p(") == 9
    compare(src, out, MATRIX_ALIAS_TRAP, b"T0004")
    for depth in (33, 129, 254):
        compare(src, out, deep_rows(depth))
    compare(src, out, deep_rows(255, local=True))
    compare(src, out, deep_rows(256, local=True, scalar=True))
    compare(src, out, POINTER_ALIASES)
    compare(src, out, POINTER_ALIAS_TRAP, b"T0004")
    compare(src, out, POINTER_TRAP, b"T0004")
    for code, cases in POINTER_ERRORS.items():
        for text in cases:
            src.write_text(POINTER_PREFIX + text)
            check(src, code)
    compare(src, out, THIN_HEAP)
    compare(src, out, THIN_SLOTS)
    compare(src, out, THIN_LOANS)
    compare(src, out, THIN_TRAP, b"T0004")
    for code, cases in THIN_BAD.items():
        for text in cases:
            src.write_text(THIN_PREFIX + body(text))
            check(src, code)
    for decl in (
        "void bad(Unary f){auto p=alloc(f);free(p);}",
        "void bad(Unary f){auto p=&f;}",
        "void bad(Unary f){own Unary* p=alloc(f);free(p);}",
        "Op* bad(){Op f=inc;return &f;}",
    ):
        src.write_text(THIN_PREFIX + body("", decl))
        check(src, "E0500")
    async_prefix = THIN_PREFIX + ("type Later=async fn(i32)->i32;"
                                  "async i32 asyncInc(i32 n){return n+1;}")
    for text in (
        "own Wide* p=alloc(inc);own Later* q=move p;free(q);",
        "own Later* p=alloc(inc);free(p);",
        "own Wide* p=alloc(asyncInc);free(p);",
    ):
        src.write_text(async_prefix + body(text))
        check(src, "E0400")
    src.write_text(THIN_PREFIX + body("own Op* p=alloc(inc);*p=dirty;free(p);"))
    out.write_bytes(b"old")
    for cc in STAGES:
        _, error = run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
        assert b"E0600" in error and out.read_bytes() == b"old"


def typed_checks(src, out):
    compare(src, out, TYPED)
    compare(src, out, IMMEDIATE)
    compare(src, out, IMMEDIATE_TRAP, b"T0006")
    src.with_name("prim.c100").write_text("module prim;pub type Word=u64;pub enum State{One,Two};"
                                          "pub own Word* make(){return alloc(0);}")
    compare(src, out, QUALIFIED)
    for code, cases in TYPED_BAD.items():
        for text in cases:
            src.write_text(TYPED_PREFIX + "i32 main(){" + text + "return 0;}")
            check(src, code)
    for ty, expression in [
        ("i8", "127+1"), ("u8", "0-1"),
        ("i64", "-9223372036854775808/-1"), ("u64", "18446744073709551615+1"),
    ]:
        compare(src, out, f"module trap;i32 main(){{own {ty}* p=alloc(0);"
                f"*p={expression};free(p);return 0;}}", b"T0001")
    for code, text in [
        ("E0500", "type N=u16;N* escape(){N n=1;return &n;}"),
        ("E0500", "type P=own u32*;struct Bad{P item;};"),
        ("E0500", "type P=own bool*;async void bad(P p){free(p);}"),
        ("E0500", "async void bad(){own i64* p=alloc(1);await yield_now();free(p);}"),
        ("E0600", "#pure u64 impure(mut u64* n){return *n;}"),
        ("E0600", "#pure i32 bad(i32 n){return *(&mut n);}"),
        ("E0600", "#noalloc void bad(){auto p=alloc(false);free(p);}"),
    ]:
        src.write_text("module demo;" + text)
        check(src, code)


def main():
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="seed owners ") as tmp:
        src, out = Path(tmp) / "owner.c100", Path(tmp) / "app"
        typed_checks(src, out)
        thin_checks(src, out)
        for example in ("ownership", "regions"):
            compare(src, out, (ROOT / f"examples/{example}.c100").read_text(), status=0)
        for text in (TRANSFERS, FLOW, LOANS, ARENAS):
            compare(src, out, text)
        compare(src, out, "module overflow;i32 main(){auto p=alloc(2147483647);"
                "*p=*p+1;free(p);return 0;}", b"T0001")
        for snippet in REJECTIONS:
            src.write_text("module demo;"+snippet)
            check(src, "E0500")
        for code, snippet in [
            ("E0400", body("auto x=1;auto p=&x;*p=42;")),
            ("E0400", body(OWNER+"auto b=p==p;free(p);")),
            ("E0600", body("", "#pure void bad(mut i32* p){*p=1;}")),
            ("E0600", body("", "#noalloc void bad(){free(alloc(1));}")),
            ("E0600", body("", "#pure void f(){g();}void g(){free(alloc(1));}")),
            ("E0600", body("", "#noalloc void f(){arena a{auto p=alloc(a,1);}}")),
        ]:
            src.write_text("module demo;"+snippet)
            check(src, code)
        for snippet in [
            body("auto p=alloc([42]);free(p);"),
            body("auto p=alloc(Box{x:1});free(p);", "struct Box{i32 x;};"),
            body(OWNER+"Option<i32> o=Some(42);match(o){Some(n)=>{free(p);}None=>{free(p);}}"),
        ]:
            src.write_text("module objects;"+snippet)
            check(src)
        # A propagation site after the last free leaves no live owner.
        src.write_text("module released;"+body("",
            "Option<i32> get(Option<i32> o){auto x=alloc(1);free(x);return Some(o?);}"))
        check(src)
        # The skipped path reaches the leaking exit before the move
        # finishes transferring its argument at the join.
        src.write_text("module short;"+body(OWNER+"bool b=true&&take(move p);",
                       "bool take(own i32* p){free(p);return true;}"))
        check(src, "E0500")
        # At most 30 simultaneous declarations. Sequential blocks recycle slots.
        for n in (30,31):
            names = [f"v{i}" for i in range(n)]
            scope = "{"+"".join(f"auto {x}=alloc(1);" for x in names)
            scope += "".join(f"free({x});" for x in names)+"}"
            src.write_text("module limit;"+body(scope*2))
            check(src, stages=STAGES[:1])
            check(src, "E0200" if n > 30 else None, STAGES[1:])
        src.write_text("module bad;"+body(CAPTURE+"free(p);auto n=f();"))
        out.write_bytes(b"old")
        for cc in STAGES:
            _, error = run(cc, "build", src, "-o", out, env=NO_TOOLS, status=1)
            assert b"E0500" in error and out.read_bytes() == b"old"
    print("Seed owner transfers, mutable loans, captured pointers, arenas and joins passed")


if __name__ == "__main__":
    main()
