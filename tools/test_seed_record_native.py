"""Checked record and tagged-value layout and by-value semantics in the seed LLVM backend."""
import json
import re
from pathlib import Path
import subprocess
import tempfile

from test_seed_array_native import small_stack
from test_seed_native import BUILD, ROOT, SEEDS, ZERO, oracle, run, tool_env


COPY = """module records;
struct Outer { Marker tag; Pair left; Marker gap; Pair right; bool flag; i32 tail; };
struct Marker {};
struct Pair { i16 first; i32 last; };
Marker pass(Marker tag) { return tag; }
Pair bump(Pair x, Pair y) {
    x.last = x.last + 1;
    #check(y.last == 41);
    return x;
}
Outer update(Outer box) {
    auto copy = box.left;
    copy.last = 1;
    box.right = bump(box.left,box.left);
    #check(box.left.last == 41 && copy.last == 1);
    box.left.first = -1;
    return box;
}
Pair take(Outer box) { return box.right; }
i32 main() {
    Pair seed = Pair{first:3,last:41};
    Outer one = Outer{tag:Marker{},left:seed,gap:pass(Marker{}),right:seed,flag:true,tail:7};
    auto two = update(one);
    #check(two.right.first == 3 && one.left.first == 3 && two.left.first == -1);
    #check(two.flag && two.tail == 7 && one.right.last == 41);
    auto three = two;
    three.left = three.right;
    three.right.last = 9;
    three.left = three.left;
    three.gap = three.tag;
    #check(three.left.last == 42 && two.right.last == 42);
    one = three;
    one.right.first = 5;
    #check(three.right.first == 3 && take(update(Outer{tag:Marker{},left:seed,
        gap:Marker{},right:seed,flag:false,tail:8})).last == 42);
    return take(two).last;
}
"""

FIELDS = """module fields;
enum Color { White, Black };
struct Sheet { bool valid; Row[2] rows; u64 tail; };
struct Row { Color[2] ink; i32[3] x; bool[2] flags; i8 id; };
Row replace(Row a, Row b) {
    a.x[2]=a.x[2]+1;
    #check(b.x[2]==41);
    return a;
}
i32[3] edit(i32[3] col) {
    col[1]=col[1]+1;
    return col;
}
Row[2] pair(Row r) { return [r,r]; }
Sheet make(Row r) { return Sheet{valid:true,rows:pair(r),tail:18446744073709551615}; }
i32 main() {
    Row r=Row{ink:[Color.White,Color.Black],x:[20,40,41],flags:[true,false],id:-1};
    Sheet a=make(r);
    auto matrix=a.rows;
    matrix[0].x[1]=0;
    #check(a.rows[0].x[1]==40 && matrix[1].x[1]==40);
    auto cp=a.rows[1];
    cp.x[1]=3;
    auto data=a.rows[0].x;
    data[0]=11;
    #check(a.rows[0].x[0]==20 && a.rows[1].x[1]==40);
    a.rows[1]=replace(a.rows[0],a.rows[0]);
    a.rows[1].x=edit(a.rows[0].x);
    #check(a.rows[1].x[1]==41 && a.rows[0].x[1]==40 && a.rows[0].x[2]==41);
    auto v=view_mut(a.rows[1].x,1,3);
    v[1]=v[0]+1;
    #check(view(a.rows[1].x,2,3)[0]==42);
    #check(view(a.rows[0].x,3,3).len==0);
    a.rows[1].flags=[false,true];
    a.rows[1].ink[1]=Color.White;
    #check(a.valid && a.tail==18446744073709551615 && a.rows[1].id==-1);
    #check(a.rows[1].ink[1]==Color.White && a.rows[0].ink[1]==Color.Black);
    #check(a.rows[1].flags[1] && !a.rows[0].flags[1] && a.rows[0].flags[0]);
    #check(make(r).rows[1].x.len==3 && pair(r)[0].x[2]==41);
    return a.rows[1].x[2];
}
"""

FIELD_GUARDS = """module trap;
struct Box { i32[2] cells; };
struct Rows { Box[2] table; };
Rows sample(bool pass) #requires(pass) {
    Box b=Box{cells:[0,1]};
    return Rows{table:[b,b]};
}
usize i(){ return 2; }
usize boom(){ return 1/0; }
i32 main(){
    Rows r=sample(true);
    BODY
}
"""

LOOPS = """module loops;
struct State { bool skip; i32 count; };
State next(State current) {
    current.count = current.count + 1;
    current.skip = !current.skip;
    return current;
}
i32 main() {
    State state = State{skip:false,count:0};
    while(state.count < 50001) {
        State before = state;
        state = next(state);
        #check(state.count == before.count + 1);
        if(state.skip){continue;}
        if(state.count == 50000){break;}
    }
    return state.count;
}
"""

GUARDS = """module order;
struct Pair { i32 first; i32 last; };
Pair make(i32 x) #requires(x > 0) { return Pair{first:x,last:x}; }
i32 main() {
    // λ counts as two bytes in the source span.
    BODY
}
"""


CALLBACK_ROW_TYPES = """module dispatch_rows;
type Op=fn(i32 x)->i32 #requires(x>0);
type Step=fn(i32 y)->i32 #requires(y>0);
type Left=Option<Op>[2];
type Right=Option<Step>[2];
type Relay=fn(Right)->Right;
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
Left echo(Left row){return row;}
void fill(slice_mut<Option<Step>> slots){slots[1]=Some(inc);}
i32 apply(Option<fn(i32 v)->i32 #requires(v>0)> entry,i32 n) {
    match(entry){Some(f)=>{return f(n);}None=>{return -1;}}
}
"""

CALLBACK_ROWS = CALLBACK_ROW_TYPES + """
T id<T>(T v){return v;}
i32 main() {
    Left row=[Some(dec),None];
    auto p=&mut row;
    Right before=*p;
    fill(view_mut(*p,0,2));
    Relay send=echo;
    auto saved=fn[row]()->i32{return apply(row[1],41);};
    auto table=id::<Left>(row);
    auto ptr=alloc(id::<Right>(table));
    Right copy=send(*ptr);
    free(ptr);
    row[1]=None;
    #check(apply(before[1],1)== -1 && apply(copy[0],43)==42);
    #check(apply(copy[1],41)==42);
    return saved();
}
"""

MIXED_DECLARATIONS = """
struct Archive {Result<A,B>[2] entries; A[1] copies;};
type A=Result<Large,Header>[2];
type B=Result<Header,Large>[2];
type Large=u8[65537];
struct Header {u8[65537] bytes;};
"""


OPAQUE_RECORD_ROWS = """
struct Archive {u8 header; Payload segments; Triple plain; u8 tail;};
type Payload=Result<Option<Entry>[2],Entry>[2];
type Triple=Entry[3];
struct Entry {u64[1024] data;};
"""


WIDE_DECLARATIONS = """
type Op=fn(i32)->i32;
type Huge=Option<u8[65537]>[2];
type Payload=Result<Huge,Huge>[3];
type Ops=Result<Op[65537],u32>[2];
struct Archive {u8 header; Payload segments; Ops handlers; u8 tail;};
"""


ALLOCATED_LITERALS = """module initialized;
type Maybe=Option<i32>;
type Pair=Maybe[2];
type Grid=Pair[2];
type Wrapped=Option<Pair>;
i32 read(Maybe slot){match(slot){Some(v)=>{return v;}None=>{return -1;}}}
own Pair* make(){return alloc([None,Some(40)]);}
i32 consume(own Pair* p){Pair row=*p;free(p);return read(row[1]);}
i32 main() {
    #check(consume(make())==40);
    #check(consume(alloc([None,Some(41)]))==41);
    arena r {
        mut Grid* g=(alloc)((r),[[None,None],[Some(1),Some(3)]]);
        #check(read((*g)[1][1])==3);
    }
    own Wrapped* w=alloc(Some([None,Some(7)]));
    auto saved=*w;
    free(w);
    match(saved){None=>{return 1;}Some(row)=>{#check(read(row[1])==7);}}
    own Pair* p=((alloc))(([None,Some(42)]));
    Pair copy=*p;
    free(p);
    return read(copy[1]);
}
"""


ALLOCATED_ROWS = CALLBACK_ROW_TYPES + """
type Table=Right[2];
type Functions=Step[2];
own Table* save(Left[2] rows){return alloc(rows);}
i32 invoke(own Functions* p){
    auto ops=*p;
    free(p);
    return ops[1](41);
}
i32 main() {
    Left row=[Some(dec),Some(inc)];
    Left[2] grid=[row,row];
    Op[2] ops=[dec,inc];
    auto p=save(grid);
    grid[1][1]=None;
    auto copy=*p;
    free(p);
    #check(apply(copy[1][1],41)==42 && invoke(alloc(ops))==42);
    arena r{
        mut Right* q=alloc(r,row);
        mut Functions* ops2=alloc(r,ops);
        (*q)[1]=None;
        (*ops2)[1]=dec;
        #check(apply((*q)[1],1)== -1 && (*ops2)[1](43)==42);
    }
    #check(ops[1](41)==42);
    own Right* saved=alloc(row);
    Right stored=*saved;
    free(saved);
    return apply(stored[1],41);
}
"""


CALLBACK_GRID = CALLBACK_ROW_TYPES + """
i32 main() {
    Left row=[None,Some(inc)];
    Result<Left,u8>[2] rows=[Err(17),Ok(row)];
    Result<Right,u8>[2] copy=rows;
    Option<Op[2]>[2] slots=[None,Some([dec,inc])];
    Option<Step[2]>[2] saved=slots;
    slots[1]=None;
    match(saved[1]) {
        Some(pair)=>{#check(pair[0](43)==42 && pair[1](41)==42);}
        None=>{return 1;}
    }
    match(copy[1]){Ok(q)=>{return apply(q[1],41);}Err(e)=>{return -1;}}
}
"""


INBOX_TYPES = """module inbox;
struct Inbox {u8 head; Grid grid; u8 tail;};
type Grid=Row[2];
type Row=Result<Pair,u8>;
type Pair=Slot[2];
type Slot=Option<Item>;
struct Item {u8[9] data; bool valid;};
Item make(u8 n){return Item{data:[255,1,2,3,4,5,6,7,n],valid:true};}
i32 read(Row row) {
    match(row) {
        Err(code)=>{return -cast<i32>(code);}
        Ok(slots)=>{match(slots[1]) {
            None=>{return 1;}
            Some(item)=>{#check(item.valid && item.data[0]==255);return cast<i32>(item.data[8]);}
        }}
    }
}
void fill(slice_mut<Row> g){g[1]=Ok([None,Some(make(42))]);}
"""

INBOX_ROWS = INBOX_TYPES + """
i32 main() {
    Inbox box=Inbox{head:7,grid:[Ok([Some(make(9)),None]),Err(17)],tail:19};
    auto p=&mut box.grid;
    Grid before=*p;
    fill(view_mut(*p,0,2));
    auto snapshot=fn[box]()->i32{return read(box.grid[1]);};
    box.grid[1]=Err(8);
    auto ptr=alloc(box.grid);
    Grid copy=*ptr;
    free(ptr);
    #check(read(before[0])==1 && read(before[1])== -17);
    #check(box.head==7 && box.tail==19 && read(copy[1])== -8);
    return snapshot();
}
"""


RECORD_MATRIX = """module lookup;
struct Op {fn(i32)->i32 apply;};
i32 add(i32 n){return n+1;}
i32 sub(i32 n){return n-1;}
i32 main() {
    Op[2] ops=[Op{apply:sub},Op{apply:add}];
    Option<Op[2]>[2] table=[None,Some(ops)];
    ops[1]=ops[0];
    match(table[1]) {
        None=>{return 0;}
        Some(row)=>{return row[1].apply(41);}
    }
}
"""


READING_TYPES = """module readings;
struct Batch {u8 head; Log entries; u8 tail;};
type Log=Entry[2];
type Entry=Result<Option<Reading>,Reading>;
struct Reading {u8[9] sample; bool valid;};
Reading make(u8 n){return Reading{sample:[255,1,2,3,4,5,6,7,n],valid:true};}
i32 read(Entry entry) {
    match(entry) {
        Ok(value)=>{match(value) {
            None=>{return 1;}
            Some(row)=>{#check(row.valid && row.sample[0]==255);return cast<i32>(row.sample[8]);}
        }}
        Err(row)=>{return -cast<i32>(row.sample[8]);}
    }
}
void fill(slice_mut<Result<Option<Reading>,Reading>> slots){slots[1]=Ok(Some(make(42)));}
"""

READING_ROWS = READING_TYPES + """
i32 main() {
    Batch b=Batch{head:7,entries:[Err(make(17)),Ok(None)],tail:19};
    auto root=&mut b.entries;
    Log before=*root;
    fill(view_mut(*root,0,2));
    auto snapshot=fn[b]()->i32{return read(b.entries[1]);};
    b.entries[1]=Err(make(8));
    auto p=alloc(b.entries);
    Log copy=*p;
    free(p);
    #check(read(before[0])== -17 && read(before[1])==1);
    #check(b.head==7 && b.tail==19 && read(copy[1])== -8);
    return snapshot();
}
"""


PACKET_TYPES = """module packed_rows;
type Entry=Result<Option<u8[9]>,u16[2]>;
type Table=Entry[2];
struct Batch {u8 head; Table entries; u8 tail;};
i32 value(Entry x) {
    match(x) {
        Ok(q)=>{match(q){Some(v)=>{return cast<i32>(v[8]);} None=>{return 1;}}}
        Err(e)=>{return cast<i32>(e[1]);}
    }
}
void fill(slice_mut<Result<Option<u8[9]>,u16[2]>> slots) {
    slots[1]=Ok(Some([255,1,2,3,4,5,6,7,42]));
}
"""

PACKET_ROWS = PACKET_TYPES + """
Option<T>[2] pair<T>(T x){return [None,Some(x)];}
i32 main() {
    Batch b=Batch{head:7,entries:[Err([2,17]),Ok(None)],tail:19};
    auto p=&mut b.entries;
    Table before=*p;
    fill(view_mut(*p,0,2));
    auto q=&mut (*p)[0];
    *q=Ok(Some([8,7,6,5,4,3,2,1,3]));
    #check(value(before[0])==17 && value(before[1])==1);
    #check(b.head==7 && b.tail==19 && value(b.entries[0])==3);
    auto rows=[before,b.entries];
    auto read=fn[rows]()->i32{return value(rows[1][1]);};
    rows[1][1]=Err([7,8]);
    auto copy=alloc(pair::<i32[2]>([17,read()]));
    auto table=*copy;
    free(copy);
    match(table[1]) {Some(v)=>{return v[1];} None=>{return 0;}}
}
"""


PROPAGATED_ROWS = """module outcomes;
type Row=i32[2];
struct Box{Row row;};
type Step=fn(i32 y)->i32 #requires(y>0);
i32 inc(i32 n) #requires(n>0){return n+1;}
Step danger(){#check(false);return inc;}
Result<i32,u8> evaluate(bool stop){
    if(stop){
        Step[2] unused=[Err(7)?,danger()];
        return Ok(0);
    }
    Row[1] rows=[Ok([2,41])?];
    Box[1] boxes=[Ok(Box{row:rows[0]})?];
    Step[1] steps=[Ok(inc)?];
    rows[0][1]=1;
    auto saved=alloc(boxes[0]);
    Box src=*saved;
    free(saved);
    return Ok(steps[0](src.row[1]));
}
i32 main(){
    match(evaluate(true)){Ok(n)=>{return 1;}Err(e)=>{#check(e==7);}}
    match(evaluate(false)){Ok(n)=>{return n;}Err(e)=>{return 2;}}
}
"""


TAG_ROWS = """module tagged_rows;
type Step=Result<Option<i32>,i32>;
type Pair=Step[2];
struct Block {u8 head; Pair slots; u8 tail;};
i32 value(Step item) {
    match(item) {
        Ok(q)=>{match(q){Some(x)=>{return x;} None=>{return 1;}}}
        Err(e)=>{return e;}
    }
}
void replace(slice_mut<Result<Option<i32>,i32>> slots) { slots[1]=Ok(Some(42)); }
Option<i32>[2] unpack(Option<Option<i32>[2]> q) {
    match(q){Some(row)=>{return row;} None=>{return [None,None];}}
}
i32 main() {
    Block b=Block{head:7,slots:[Err(17),Ok(None)],tail:19};
    auto p=&mut b.slots;
    Pair before=*p;
    replace(view_mut(*p,0,2));
    auto r=&mut (*p)[0];
    *r=Ok(Some(3));
    #check(value(before[0])==17 && value(before[1])==1);
    #check(b.head==7 && b.tail==19 && value(b.slots[0])==3);
    auto rows=[before,b.slots];
    auto read=fn[rows]()->i32{return value(rows[1][1]);};
    rows[1][1]=Err(-1);
    Option<i32>[2] a=unpack(Some([None,Some(read())]));
    auto copy=[a[1],None];
    a[1]=None;
    match(copy[0]) { Some(x)=>{return x;} None=>{return -1;} }
}
"""


TAGS = """module tags;
struct Pair { i32[2] nums; };
type Data = Result<Option<Pair>, i32[3]>;
struct Record { i32 head; Data item; bool tail; };

Result<i32, i32[3]> sum(Data input) {
    auto copy=input?;
    auto saved=copy;
    copy=None;
    match(input) {
        Ok(o)=>{match(o){Some(p)=>{#check(p.nums[0]==40);} None=>{return Ok(-1);}}}
        Err(e)=>{return Ok(-2);}
    }
    match(saved) {
        None=>{return Ok(-1);}
        Some(p)=>{p.nums[0]=p.nums[0]+1;return Ok(p.nums[0]+p.nums[1]);}
    }
}
Result<i32[5], i32[3]> checked(Record r) {
    auto value=sum(r.item)?;
    return Ok([value,0,0,0,0]);
}
i32 main() {
    Record r=Record{head:7,item:Ok(Some(Pair{nums:[40,1]})),tail:true};
    auto original=r;
    r.item=Err([7,15,20]);
    #check(r.head==7 && r.tail);
    match(checked(r)) {
        Ok(ignored)=>{return -1;}
        Err(e)=>{#check(e[0]+e[1]+e[2]==42);}
    }
    r.item=Ok(None);
    match(sum(r.item)) {Err(e)=>{return -2;} Ok(n)=>{#check(n==-1);}}
    match(original.item) {
        Ok(o)=>{o=None;}
        Err(e)=>{return -3;}
    }
    match(checked(original)) {Err(e)=>{return -4;} Ok(p)=>{return p[0];}}
}
"""

GROUPED_TAGS = """module grouped;
type R=Result<Option<i32>,u8>;
Option<T> box<T>(T n){return ((Some))(n);}
R read(bool good){
    if(!good){return (Err)(8);}
    return ((Ok))(box::<i32>(42));
}
R relay(bool good){
    Option<i32> item=read(good)?;
    return ((Ok)(item));
}
i32 extract(Option<i32> arg){
    match(arg){Some(n)=>{return n;}None=>{return -3;}}
}
i32 shadow(fn(i32)->i32 Some){return (Some)(41);}
i32 inc(i32 n){return n+1;}
i32 main(){
    #check(shadow(inc)==42 && extract((Some)(1))==1);
    match(relay(false)){Err(e)=>{#check(e==8);}Ok(v)=>{return -1;}}
    match(relay(true)){Ok(v)=>{return extract(v);}Err(e)=>{return -2;}}
}
"""

TAG_FLOW = """module flow;
type R=Result<i32, u8>;
R add(i32 x,i32 y){return Ok(x+y);}
R step(slice_mut<i32> count) {
    count[0]=count[0]+1;
    if(count[0]>2){return Err(7);}
    return Ok(21);
}
R run(slice_mut<i32> count) {
    i32 total=0;
    while(true){
        match(step(count)){
            Err(e)=>{break;}
            Ok(n)=>{total=total+n;continue;}
        }
    }
    if(true || Err(9)?){return Ok(total);}
    return Err(1);
}
R bad(){return add(Err(8)?,1/0);}
i32 main(){
    i32[1] count=[0];
    match(bad()){Err(e)=>{#check(e==8);} Ok(n)=>{return -1;}}
    auto value=run(view_mut(count,0,1));
    #check(count[0]==3);
    match(value){Err(e)=>{return -2;} Ok(n)=>{return n;}}
}
"""

TAG_BITS = """module bits;
type T=Result<f64,f32>;
T pass(T x){return Ok(x?);}
i32 main(){
    match(pass(Err(f32_from_bits(2143289345)))){
        Ok(y)=>{return -1;}
        Err(x)=>{#check(f32_bits(x)==2143289345);}
    }
    match(pass(Ok(-0.0))){
        Ok(y)=>{#check(f64_bits(y)==9223372036854775808);return 42;}
        Err(x)=>{return -2;}
    }
}
"""

# The table precedes its callback alias. The owned source is overwritten
# and freed before either copy is called. Both outcomes of choose carry
# code pointers, including the error repacked by the early return.
TAG_CALLBACKS = """module callbacks;
struct Table { Option<Op> entry; };
type Choice=Result<Op,Op>;
type Op=fn(i32 x)->i32 #requires(x>0);
i32 inc(i32 n) #requires(n>0){return n+1;}
i32 dec(i32 n) #requires(n>0){return n-1;}
Option<T> wrap<T>(T x){return Some(x);}
Option<Op> select(bool enabled){
    if(!enabled){Op missing=None?;return Some(missing);}
    Op f=Some(inc)?;
    return wrap::<Op>(f);
}
Choice choose(Table t){
    match(t.entry){
        Some(f)=>{return Ok(f);}
        None=>{return Err(dec);}
    }
}
Result<i32,Op> apply(Table t,i32 n){
    return Ok(choose(t)?(n));
}
i32 main(){
    own Option<Op>* saved=alloc(select(true));
    Table t=Table{entry:*saved};
    *saved=select(false);
    Table empty=Table{entry:*saved};
    free(saved);
    match(apply(t,41)){
        Ok(n)=>{#check(n==42);}
        Err(f)=>{return -1;}
    }
    match(apply(empty,0)){
        Ok(n)=>{return -2;}
        Err(f)=>{return f(43);}
    }
}
"""
TAG_CALLBACK_TRAP = TAG_CALLBACKS.replace("apply(t,41)", "apply(t,0)")

# Moving between equivalent declarations copies only the active member
# of each C wrapper. The same signature retains its guard across '?'.
TAG_INLINE = """module inline_tags;
type First=fn(i32 a)->i32 #requires(a>0);
type Second=fn(i32 b)->i32 #requires(b>0);
type Alias=Option<fn(i32 a)->i32 #requires(a>0)>;
struct Box { Option<fn(i32 x)->i32 #requires(x>0)> op; };
i32 inc(i32 n) #requires(n>0){return n+1;}
Option<T> wrap<T>(T item){return Some(item);}
Alias one(){return wrap::<First>(inc);}
Result<First,Second> select(Box box){
    match(box.op){
        Some(f)=>{return Ok(f);}
        None=>{return Err(inc);}
    }
}
Result<i32,First> apply(Result<fn(i32 x)->i32 #requires(x>0),Second> r){
    return Ok(r?(41));
}
i32 main(){
    own Option<Second>* p=alloc(one());
    Box full=Box{op:*p};
    *p=None;
    Option<fn(i32 arg)->i32 #requires(arg>0)> none=*p;
    free(p);
    match(apply(select(full))){
        Ok(n)=>{#check(n==42);}
        Err(f)=>{return -1;}
    }
    Result<Second,fn(i32 v)->i32 #requires(v>0)> err=select(Box{op:none});
    match(apply(err)){
        Ok(n)=>{return -2;}
        Err(f)=>{return f(41);}
    }
}
"""
TAG_INLINE_TRAP = TAG_INLINE.replace("return f(41)", "return f(0)")

# Echo and Relay use differently declared nested tags in both their
# parameters and results. A second contract must stay a distinct instance.
TAG_NESTED = """module nested;
type Add=fn(i32 first)->i32 #requires(first>0);
type Next=fn(i32 next)->i32 #requires(next>0);
type Strict=fn(i32 arg)->i32 #requires(arg>1);
type A=Option<Add>;
type B=Option<Next>;
type Left=Result<A,A>;
type Right=Result<B,B>;
type Extra=Result<Option<Strict>,Option<Strict>>;
type Relay=fn(Right)->Right;
i32 inc(i32 n) #requires(n>0){return n+1;}
Left echo(Left x){return x;}
T id<T>(T value){return value;}
i32 read<T>(T* x){
    match(*x){Some(step)=>{return step(41);}None=>{return -1;}}
}
Result<i32,B> apply(Left x){
    A op=x?;
    match(op){Some(step)=>{return Ok(step(41));}None=>{return Ok(0);}}
}
i32 main(){
    Relay send=echo;
    A first=Some(inc);
    B second=first;
    #check(read::<A>(&first)==42);
    #check(read::<B>(&second)==42);
    auto good=id::<Left>(Ok(first));
    auto failed=id::<Right>(Err(second));
    auto extra=id::<Extra>(Err(None));
    match(apply(send(good))){
        Ok(n)=>{#check(n==42);}
        Err(e)=>{return -2;}
    }
    match(apply(failed)){
        Ok(n)=>{return -3;}
        Err(e)=>{match(e){Some(step)=>{return step(41);}None=>{return -4;}}}
    }
}
"""
TAG_NESTED_TRAP = TAG_NESTED.replace("return step(41);}None=>{return -4;", "return step(0);}None=>{return -4;")

TAG_NESTED_ERRORS = [
    ("E0400", "type A=fn(i32 x)->i32 #requires(x>0);type B=fn(i32 y)->i32 #requires(y>1);"
              "type T=Option<B>[2];void bad(Option<A>[2] a){own T* p=alloc(a);free(p);}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;type T=B[2];"
              "void bad(A[2] a){arena r{mut T* p=alloc(r,a);}}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(i32)->i32;type T=B[1];"
              "void bad(A[2] a){own T* p=alloc(a);free(p);}"),
    ("E0500", "type A=fn(i32)->i32;type B=fn(i32)->i32;type T=Option<B>[2];"
              "void bad(Option<A>[2] a){own T* p=alloc(a);auto v=&*p;free(p);auto c=*v;}"),
    ("E0500", "type A=fn(i32)->i32;type B=fn(i32)->i32;type T=Option<B>[2];"
              "void bad(Option<A>[2] a){own T* p=alloc(a);free(p);auto v=*p;}"),
    # All conversions remain invariant through a tagged array or view.
    ("E0400", "type A=fn(i32 x)->i32 #requires(x>0);type B=fn(i32 y)->i32 #requires(y>1);"
              "void invoke(slice_mut<Option<B>> b){}void bad(Option<A>[2] a){invoke(view_mut(a,0,2));}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(i32)->i32 #pure;"
              "Option<B>[2] take(Option<A>[2] a){return a;}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(i32)->i32 #terminates;"
              "Option<B[2]>[1] take(Option<A[2]>[1] a){return a;}"),
    ("E0400", "type A=fn(i32)->i32;type B=async fn(i32)->i32;"
              "type L=Option<A>[2];type R=Option<B>[2];Result<R,u8>[1] take(Result<L,u8>[1] a){return a;}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(u32)->i32;type F=fn(Option<A>[1])->i32;"
              "i32 run(Option<B>[1] v){return 0;}void bad(){F f=run;}"),
    ("E0400", "type A=fn(i32)->i32;void bad(i32 n){Option<A>[1] a=[Some(fn[n](i32 v)->i32{return n+v;})];}"),
    ("E0500", "type A=fn(i32)->i32;void bad(Option<A>[2] a){auto b=view_mut(a,0,2);a[1]=None;b[0]=None;}"),
    ("E0400", "type A=fn(i32 x)->i32 #requires(x>0);type B=fn(i32 y)->i32 #requires(y>1);"
              "Option<Option<A>> change(Option<Option<B>> z){return z;}"),
    ("E0400", "type A=fn()->i32;type B=fn()->i32 #pure;"
              "Result<i32,Option<B>> change(Result<i32,Option<A>> z){return Ok(z?);}"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(u32)->i32;"
              "type F=fn(Option<A>)->i32;i32 run(Option<B> v){return 0;}void bad(){F f=run;}"),
    ("E0400", "type A=fn()->i32;type B=async fn()->i32;"
              "type F=fn()->Option<A>;Option<B> run(){return None;}void bad(){F f=run;}"),
    ("E0400", "type F=fn()->i32;Option<Option<F>> capture(i32 n){return Some(Some(fn[n]()->i32{return n;}));}"),
    ("E0500", "type F=fn_ref()->i32;type Bad=Result<u8,Option<F>>;"),
    ("E0400", "type A=fn(i32)->i32;type B=fn(i32)->i32;"
              "Result<Option<A>,u8> change(Result<Option<B>,i8> z){return z;}"),
]

TAG_CALLBACK_ERRORS = [
    ("E0500", "type Bad=Option<fn_ref(i32)->i32>;"),
    ("E0500", "type Bad=Result<fn()->i32,fn_ref()->i32>;"),
    ("E0400", "Option<fn(i32)->i32> f(fn_ref(i32)->i32 r){return Some(r);}"),
    ("E0400", "Option<fn(i32)->i32> f(i32 n){return Some(fn[n](i32 x)->i32{return x+n;});}"),
    ("E0400", "Option<fn(i32)->i32> f(i32 n){return Some(fn[&n](i32 x)->i32{return x+n;});}"),
    ("E0400", "type Bad=Option<fn(Bad)->i32>;"),
    ("E0400", "struct Bad{Option<fn(Bad)->i32> next;};"),
    ("E0400", "type A=fn(u32)->i32;Option<fn(i32)->i32> f(Option<A> x){return x;}"),
    ("E0400", "type A=fn()->i32 #pure;Option<fn()->i32> f(Option<A> x){return x;}"),
    ("E0400", "type A=fn()->i32;Option<async fn()->i32> f(Option<A> x){return x;}"),
    ("E0400", "type F=fn(i32 n)->i32 #requires(n>0);Option<fn(i32 x)->i32 #requires(x>1)> f(Option<F> g){return g;}"),
    ("E0400", "type A=fn()->i32 #pure;Result<i32,fn()->i32> f(Result<i32,A> r){return Ok(r?);}"),
    ("E0400", "void f(){Option<fn(i32 x)->i32 #requires(x>0)> saved=Some(0);}"),
    ("E0400", "type A=fn()->i32;Option<fn()->i32 #pure> f(Option<A> x){return x;}"),
    ("E0400", "type A=fn()->i32 #terminates;Option<fn()->i32> f(Option<A> x){return x;}"),
    ("E0600", "#pure Option<fn(i32 x)->i32 #requires(x>0)> f(){auto x=alloc(0);free(x);return None;}"),
    ("E0500", "type Ref=fn_ref(i32)->i32;type Bad=Result<u8,Ref>;"),
    ("E0400", "type F=fn(i32)->i32;type R=fn_ref(i32)->i32;Option<F> f(R r){return Some(r);}"),
    ("E0400", "type F=fn(i32)->i32;Option<F> f(i32 x){return Some(fn[x](i32 n)->i32{return n+x;});}"),
    ("E0400", "type F=fn(i32)->i32;Option<F> f(i32 x){return Some(fn[&x](i32 n)->i32{return n+x;});}"),
    ("E0400", "type Loop=fn(Option<Loop>)->i32;"),
    ("E0400", "type Loop=fn()->Result<u8,Loop>;"),
    ("E0400", "type F=fn(i32)->i32;i32 wrong(u32 n){return 0;}Option<F> f(){F x=Some(wrong)?;return Some(x);}"),
    ("E0400", "type F=fn(i32)->i32;i32 g(i32 n) #requires(n>0){return n;}Result<u8,F> f(){return Err(g);}"),
    ("E0400", "type F=fn(i32)->i32;type G=fn(i32 n)->i32 #requires(n>0);Result<i32,F> f(Result<i32,G> x){return Ok(x?);}"),
    ("E0500", "type F=fn()->i32;Option<F> f(Option<F> x){auto p=alloc(1);auto op=x?;free(p);return Some(op);}"),
    ("E0600", "type F=fn(i32)->i32 #pure;i32 g(i32 n){auto p=alloc(n);free(p);return n;}Option<F> f(){return Some(g);}"),
    ("E0400", "type F=fn(i32)->i32;async i32 g(i32 n){return n;}Option<F> f(){return Some(g);}"),
]

TAG_POST = """module post;
Option<i32> missing(){return None;}
Option<u8> test(i32 n) #ensures(n>0){return Some(cast<u8>(missing()?));}
i32 main(){auto ignored=test(0);return 0;}
"""


def widths():
    names = ("i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize")
    fields, values, checks = [], [], []
    for name in names:
        width = 64 if name.endswith("size") else int(name[1:])
        low = -(1 << (width - 1)) if name.startswith("i") else 0
        high = low + (1 << width) - 1
        key = "v" + name
        fields.append(f"{name} {key};")
        values.append(f"{key}:{low}")
        checks.append(f"b.{key}={high}; #check(a.{key}=={low} && b.{key}=={high});")
    return ("module widths; struct Row{" + "".join(fields) + "}; i32 main(){"
            "const Row a=Row{" + ",".join(values) + "}; auto b=a;" + "".join(checks) + "return 42;}")


def wide(extra=""):
    fields = "".join(f"u8 x{i};" for i in range(64))
    values = ",".join(f"x{i}:{i}" for i in range(64))
    return f"""module wide;
struct Row {{ {fields} }};
struct Four {{ Row a; Row b; Row c; Row d; }};
i32 main(){{
    Row r=Row{{{values}}};
    Four block=Four{{a:r,b:r,c:r,d:r}};
    auto copy=block;
    copy.d.x63=42;
    {extra}
    #check(block.d.x63==63 && copy.c.x63==63 && copy.a.x0==0);
    return cast<i32>(copy.d.x63);
}}
"""


def packet():
    data = ",".join(map(str, range(255)))
    return f"""module packet;
struct Packet {{ u8[255] data; i8 tail; }};
i32 main() {{
    Packet block=Packet{{data:[{data}],tail:-1}};
    #check(block.data[254]==254 && block.tail==-1);
    block.data[254]=42;
    #check(block.tail==-1);
    return cast<i32>(block.data[254]);
}}
"""


# A full array plus metadata used to fail during record layout. Keep
# scalar span, copy and loan checks on both sides of the old boundary.
LARGE = "module big;struct Packet{u8[256] data;bool valid;};i32 main(){return 0;}"


def full_packet():
    values = ",".join(map(str, range(256)))
    return f"""module full;
struct Packet {{ u8[256] data; bool valid; }};
Packet make() {{ return Packet{{data:[{values}],valid:true}}; }}
i32 read(Packet p) {{
    Packet copy=p;
    auto last=view_mut(copy.data,255,256);
    last[0]=42;
    copy.valid=false;
    #check(p.data[255]==255 && p.valid && !copy.valid);
    return cast<i32>(copy.data[255]);
}}
i32 main() {{ return read(make()); }}
"""


def large_record(n=254):
    # Independent logical and physical boundaries. Each u64 occupies
    # a full cell, so the second field begins at offset 256 in both.
    values = ",".join(map(str, range(256)))
    tail = ",".join(map(str, range(n)))
    return f"""module split;
struct Split {{ u64[256] first; u64[{n}] second; }};
Split make() {{ return Split{{first:[{values}],second:[{tail}]}}; }}
i32 check_copy(Split p) {{
    auto copy=p;
    copy.second[253]=42;
    #check(p.second[253]==253 && copy.first[255]==255 && copy.second[0]==0);
    return cast<i32>(copy.second[253]);
}}
i32 main() {{ return check_copy(make()); }}
"""


def record_layout(n):
    assert n in (513, 1023, 1024)
    middle = "u64[256] middle;" if n > 513 else ""
    end = 0 if n == 513 else n - 769
    return f"""module layout;
struct Wide {{ u64[256] first; u64[256] second; {middle} u64[{end+1}] tail; }};
Wide identity(Wide value) {{ return value; }}
void inspect(Wide value) {{
    #check(value.first[0]==0 && value.first[255]==255 && value.second[254]==254);
    #check(value.tail[{end}]==42);
}}
void forward(Wide value) {{ inspect(value); }}
"""


def initialized_layout(n, packed=False):
    # An initializer and a forwarding call each use their entire own
    # 1024-slot budget at the upper boundary. An extra copy cannot fit.
    assert n in (513, 1023)
    table = ",".join(map(str, range(256)))
    tail = ["0"]*(n-769 if n == 1023 else 0) + ["00042"]
    prefix = record_layout(n)
    if packed:
        prefix = prefix.replace("u64[", "u8[")
    middle = f"middle:[{table}]," if n == 1023 else ""
    return prefix + f"""
Wide make() {{ return Wide{{first:[{table}],second:[{table}],{middle}tail:[{','.join(tail)}]}}; }}
void exercise() {{ forward(make()); }}
i32 main() {{ exercise();return 42; }}
"""


PACKED_LOAN = ("module loans;struct Packet{u8[2047] body;u64 tail;};"
               "void f(Packet p){auto q=view_mut(p.body,2046,2047);p.tail=99;q[0]=0;}"
               "i32 main(){return 0;}")


def packet_layout():
    values = ",".join(str(i % 256) for i in range(2047))
    return f"""module packets;
struct Packet {{ u8[2047] body; u64 tail; }};
Packet make() {{ return Packet{{body:[{values}],tail:7}}; }}
"""


def packed_packets():
    # The odd field ends in the last partial word. Mutating its last
    # byte must leave the trailing scalar and the original copy intact.
    source = packet_layout() + """i32 main(){
    Packet first=make();
    auto p=first;
    p.body[2046]=35;
    #check(first.body[2046]==254 && p.tail==7);
    i32 n=cast<i32>(p.body[2046])+cast<i32>(p.tail);
    return n;
}
"""
    yield "packed_2048", source, 42
    yield "packed_bounds", source.replace("2046]=35", "2047]=1/0"), ("T0006", "p.body[2047]")
    yield "packed_owner", source.replace("auto p=first;", "own Packet* p=alloc(first);").replace(
        "return n;", "free(p);return n;"), 42

    # Retain the earlier widths and exercise all 1,023 storage words.
    # Each mixed record needs 1,023 words. Replacing one more byte
    # with a full word makes storage fail at the same logical width.
    for cells, words in ((2048, 876), (4096, 584), (8177, 1)):
        length = cells - words
        assert words + (length + 7) // 8 == 1023
        a = ",".join(map(str, range(words)))
        b = ",".join(str(i % 256) for i in range(length))
        yield f"mixed_{cells}", f"""module mixed;
struct Mixed {{ u64[{words}] a; u8[{length}] b; }};
Mixed make() {{ return Mixed{{a:[{a}],b:[{b}]}}; }}
void inspect(Mixed x) {{ #check(x.a[{words-1}]=={words-1} && x.b[{length-1}]=={(length-1)%256}); }}
void exercise() {{ inspect(make()); }}
i32 main() {{ exercise(); return 42; }}
""", 42


def record_frame(n):
    # A yield saves both the entry and current copies of each parameter.
    args = ",".join(f"Pair v{i}" for i in range(n))
    return ("module frames;struct Pair{u64[256] a;u64[256] b;};"
            f"async void f({args}){{await yield_now();}}i32 main(){{return 42;}}")


UNUSED_TAG = ("module over;struct S{Option<T> x;};"
              "struct T{u8[256] a;u8[256] b;u8[256] c;u8[255] d;};")


def max_layout():
    # P_i = 16^i. M_i = M_(i-1) + 15 * P_i = 16^(i+1)-1.
    # At i=14 the record fills every complete eight-byte target slot.
    types = ["module edge;struct P0{};"]
    for i in range(15):
        if i:
            types.append(f"struct P{i}{{" + "".join(f"P{i-1} p{j};" for j in range(16)) + "};")
        prefix = f"M{i-1} saved;" if i else ""
        types.append(f"struct M{i}{{" + prefix + "".join(f"P{i} p{j};" for j in range(15)) + "};")
    return "".join(types)


def layout_errors():
    for extra in ("struct Bad{M14 value;bool extra;};", "type Over=Option<M14>;",
                  "struct Bad{Result<u8,M14> data;};", "type Over=Result<M14,u8>;"):
        yield "E0400", max_layout() + extra + "i32 main(){return 0;}"


def storage_errors():
    # Stage zero supports these values. Each seed backend must reject
    # before it could use a partial width or a missing field offset.
    for extra in (
        "void take(S x){}", "void take(S* x){}", "void take(slice<S> x){}",
        "async void take(S x){await yield_now();}",
        "void local(){auto value=S{x:None};}",
        "void local(){Result<i32,S> x=Ok(42);}",
        "void local(){own Option<S>* p=alloc(None);free(p);}",
        "void local(){auto f=fn(S arg)->void{};}",
        "type Fn=fn()->S;void project(Fn f){auto x=f().x;}",
        "type Rows=S[1];void take(Rows x){}",
        "type Rows=Option<S[1]>;void take(Rows x){}",
    ):
        yield UNUSED_TAG + extra + "i32 main(){return 0;}"


def record_arrays():
    # Exercise the old and new limits through forward declarations,
    # aliases and inactive alternatives in both native and VM tests.
    for i, field in enumerate(("Rows items;", "Option<Rows> items;", "Result<u8,Rows> items;")):
        for n in (129, 257, 512, 513, 1024, 1025, 2048, 2049, 4096, 4097, 8192, 8193, 16384, 16385, 32768, 32769):
            text = (f"module forward;struct Outer{{{field}}};type Rows=Row[{n}];"
                    "struct Row{u8 x;u8 y;};i32 main(){return 0;}")
            yield f"rows_{i}_{n}", text, 2 * n
    for cells in (257, 512, 513, 1023, 1024, 2048, 2049, 4096):
        text = LARGE.replace("u8[256]", f"u8[{cells - 1}]") + "type List=Packet[1];"
        yield f"packet_array_{cells}", text, cells


def record_limits():
    for _, text, cells in record_arrays():
        if cells > 65536:
            yield text
    yield record_layout(1024) + "i32 main(){return 0;}"
    yield from storage_errors()
    # Both bounds matter, and a tag keeps its full union width.
    for fields in ("u64[877] a;u8[1171] b;", "u64[585] a;u8[3511] b;",
                   "u64[2] a;u8[8175] b;", "u8[8192] a;bool b;", "Option<u8[1023]> v;"):
        yield f"module limits;struct S{{{fields}}};void use(S value){{}}i32 main(){{return 0;}}"

    # Legal 1023-cell layout, two independent temporaries need 1025 slots.
    yield record_layout(1023) + "void extra(Wide x){auto y=x;auto z=1;}i32 main(){return 0;}"
    # This 257-cell packet fits in an array but still exceeds the
    # separate 256-cell closure environment budget.
    yield LARGE + "void use(Packet p){auto f=fn[p]()->bool{return p.valid;};}"
    yield record_frame(9)  # 9,216 cells exceed the 8,192-word task frame
    # Keep the 1025-slot case. With only one computed element the
    # entire first table still needs ordered evaluation and storage.
    yield (large_record(255).replace("first:[0,", "first:[id(),") +
           "u64 id(){return 0;}")


def deep(n):
    decl, init, field = "", "42", "value"
    for i in range(n):
        ty = "i32" if not i else f"V{i-1}"
        decl += f"struct V{i}{{{ty} item;}};"
        init = f"V{i}{{item:{init}}}"
        field += ".item"
    return f"module deep;{decl}i32 main(){{auto value={init};return {field};}}"


INLINE_FIELDS = """module dispatch;
struct Route {
    u8 marker;
    fn(Packet p,usize i)->Packet #pure #requires(i<2) select;
    fn(i32)->i32 step;
    fn(mut i32*)->void write;
    u64 tail;
};
struct Packet { u8[2] data; };
type Step=fn(i32)->i32;
#pure Packet pick(Packet value,usize index) #requires(index<2){
    value.data[0]=value.data[index];
    return value;
}
void bump(mut i32* value){*value=*value+1;}
i32 inc(i32 x){return x+1;}
i32 main(){
    Route r=Route{marker:255,select:pick,step:inc,write:bump,tail:18446744073709551615};
    Route[2] routes=[r,r];
    auto slots=view_mut(routes,0,2);
    slots[0].step=fn(i32 n)->i32{return n+2;};
    Step copy=slots[0].step;
    i32 v=39;
    slots[1].write(&mut v);
    #check(v==40 && copy(v)==42 && r.step(v)==41);
    #check(routes[1].marker==255 && routes[0].tail==18446744073709551615);
    Packet pair=Packet{data:[9,41]};
    auto chosen=routes[1].select(pair,1);
    #check(pair.data[0]==9);
    return routes[1].step(cast<i32>(chosen.data[0]));
}
"""

INLINE_GUARDS = """module guarded;
struct Box{ fn(i32 n)->i32 #requires(n>0) #ensures(result==n+1) step; };
i32 inc(i32 a) #requires(a>0) #ensures(result==a+1){return a+1;}
Box make(){return Box{step:inc};}
i32 main(){Box[1] items=[make()];return items[0].step(41);}
"""


DISPATCH = """module dispatch;
type Op=fn(i32)->i32;
type T=Option<Result<i32,Op[2]>>;
struct Table { Op x; Op[2] ops; };
i32 dec(i32 a){return a-1;}
i32 inc(i32 a){return a+1;}
T pack(Table t){return Some(Err(t.ops));}
i32 apply(slice<Op> ops, i32 x){return ops[1](x);}
i32 main(){
 Table table=Table{x:inc,ops:[inc,dec]};
 T result0=pack(table);
 Table other=table;
 other.x=dec;
 other.ops[1]=inc;
 #check(other.x(8)==7 && table.x(8)==9 && table.ops[1](8)==7);
 #check(apply(view(other.ops,0,2),8)==9);
 match(result0){
   Some(payload)=>{
     match(payload){
       Ok(code)=>{return code;}
       Err(funcs)=>{return funcs[1](43);}
     }
   }
   None=>{return 1;}
 }
}
"""


def fixtures():
    # A typedef first introduced by a synchronous check has block scope.
    # Test both the next assertion and the binding after that assertion.
    yield "scoped_views", """module views;
i32 main(){
    i32[2] a=[20,22];
    #check(view(a,0,1)[0]==20);
    #check(view(a,1,2)[0]==22);
    auto both=view(a,0,2);
    return both[0]+both[1];
}
""", 42
    yield "nested_dispatch", DISPATCH, 42
    yield "invalid_index", DISPATCH.replace("ops[1](x)", "ops[2](1/0)"), ("T0006", "ops[2]")
    yield "mixed_declarations", "module archive;" + MIXED_DECLARATIONS + "i32 main(){return 42;}", 42
    yield "opaque_record_rows", "module archive;" + OPAQUE_RECORD_ROWS + "i32 main(){return 42;}", 42
    yield "opaque_tag_rows", "module tables;" + WIDE_DECLARATIONS + "i32 main(){return 42;}", 42
    yield "allocated_literals", ALLOCATED_LITERALS, 42
    yield "allocated_literals_trap", ALLOCATED_LITERALS.replace("read(copy[1])", "read(copy[2])"), (
        "T0006", "copy[2]")
    yield "allocated_callbacks", ALLOCATED_ROWS, 42
    yield "allocated_callbacks_trap", ALLOCATED_ROWS.replace("apply(stored[1],41)", "apply(stored[2],1/0)"), (
        "T0006", "stored[2]")
    yield "tag_rows_callback", CALLBACK_ROWS, 42
    yield "tag_rows_callback_grid", CALLBACK_GRID, 42
    yield "tag_rows_callback_trap", CALLBACK_ROWS.replace("apply(row[1],41)", "apply(row[1],0)"), (
        "T0004", "#requires(n>0)")
    yield "tag_rows_inbox", INBOX_ROWS, 42
    yield "tag_rows_inbox_trap", INBOX_ROWS.replace("box.grid[1]=Err(8)", "box.grid[2]=Err(1/0)"), (
        "T0006", "box.grid[2]")
    yield "tag_rows_record_matrix", RECORD_MATRIX, 42
    yield "tag_rows_record", READING_ROWS, 42
    yield "tag_rows_record_trap", READING_ROWS.replace("b.entries[1]=Err(make(8))", "b.entries[2]=Err(make(1/0))"), (
        "T0006", "b.entries[2]")
    yield "tag_rows_packed", PACKET_ROWS, 42
    yield "tag_rows_packed_trap", PACKET_ROWS.replace("rows[1][1]=Err([7,8])", "rows[1][2]=Err([7,1/0])"), (
        "T0006", "rows[1][2]")
    yield "propagated_rows", PROPAGATED_ROWS, 42
    yield "propagated_rows_guard", PROPAGATED_ROWS.replace("steps[0](src.row[1])", "steps[0](0)"), (
        "T0004", "#requires(n>0)")
    yield "propagated_rows_bounds", PROPAGATED_ROWS.replace("steps[0](src.row[1])", "steps[1](1/0)"), (
        "T0006", "steps[1]")
    yield "tag_rows", TAG_ROWS, 42
    yield "tag_rows_trap", TAG_ROWS.replace("rows[1][1]=Err(-1)", "rows[1][2]=Err(1/0)"), (
        "T0006", "rows[1][2]")
    yield "tags", TAGS, 42
    yield "tag_flow", TAG_FLOW, 42
    yield "tag_bits", TAG_BITS, 42
    yield "tag_nested", TAG_NESTED, 42
    yield "tag_nested_trap", TAG_NESTED_TRAP, ("T0004", "#requires(n>0)")
    yield "tag_inline", TAG_INLINE, 42
    yield "tag_inline_trap", TAG_INLINE_TRAP, ("T0004", "#requires(n>0)")
    yield "tag_callbacks", TAG_CALLBACKS, 42
    yield "tag_callbacks_trap", TAG_CALLBACK_TRAP, ("T0004", "#requires(n>0)")
    yield "tag_post", TAG_POST, ("T0005", "#ensures(n>0)")
    yield "seed_tags", (ROOT / "examples/seed_tags.c100").read_text(), 0
    yield from record_fixtures()


def record_fixtures():
    from test_semantic_cache import TAGGED

    yield "inline_fields", INLINE_FIELDS, 42
    yield "inline_pre", INLINE_FIELDS.replace("select(pair,1)", "select(pair,2)"), ("T0004", "#requires(index<2)")
    yield "inline_post", INLINE_GUARDS.replace("return a+1", "return a+2"), ("T0005", "#ensures(result==a+1)")
    yield "grouped_tags", GROUPED_TAGS, 42
    yield "grouped_trap", GROUPED_TAGS.replace("(Some)(1)", "(Some)(1/0)"), ("T0002", "1/0")

    yield "unused_tag_1024", UNUSED_TAG + "i32 main(){return 0;}", 0
    yield "unused_tag_1024_array", UNUSED_TAG + "type Rows=S[1];i32 main(){return 0;}", 0
    yield "unused_tag_1024_option", UNUSED_TAG + "type Rows=Option<S[1]>;i32 main(){return 0;}", 0
    # Full address range with repeated children, aliases and a callback
    # signature. No value of any wide type is needed by the executable.
    yield "max_layout", (max_layout() + "type View=slice<M14>;type Fn=fn(M14)->M14;"
                         "type Wide=Result<M13,P14>;struct Root{Wide a;Wide b;};"
                         "i32 main(){return 42;}"), 42
    yield "guarded_tag", TAGGED + """
i32 main(){
    #check(answer(-2147483648)==-2147483647);
    auto v=[42];
    match(convert(view(v,0,0))){
        Some(n)=>{return 1;}
        None=>{return update();}
    }
}
""", 42
    # Removing the proof requirement and weakening the branch must
    # still produce a checked trap inside the record constructor.
    unchecked = TAGGED.replace("#terminates ", "").replace("input.len>0", "input.len>=0")
    yield "guarded_tag_trap", unchecked + """
i32 main(){auto v=[42];auto ignored=head(view(v,0,0));return 1;}
""", ("T0006", "input[0]")
    yield "copy", COPY, 42
    yield "fields", FIELDS, 42
    for i, (body, code, span) in enumerate([
        ("r.table[i()].cells[boom()]=1/0;return 0;", "T0006", "r.table[i()]"),
        ("r.table[1].cells[i()]=1/0;return 0;", "T0006", "r.table[1].cells[i()]"),
        ("return view(r.table[i()].cells,boom(),1)[0];", "T0006", "r.table[i()]"),
        ("return view(r.table[0].cells,0,3)[0];", "T0006", "view(r.table[0].cells,0,3)"),
        ("return cast<i32>(sample(false).table[0].cells.len);", "T0004", "#requires(pass)"),
    ]):
        yield f"field_guard{i}", FIELD_GUARDS.replace("BODY", body), (code, span)
    yield "widths", widths(), 42
    yield "wide", wide(), 42
    yield "packet", packet(), 42
    # Both 513-cell declarations were refused at the former layout boundary.
    yield "plain_513", "module over;struct S{u64[256] a;u64[256] b;bool c;};i32 main(){return 0;}", 0
    yield "tagged_513", "module over;struct S{Option<T> x;};struct T{u8[256] a;u8[256] b;};i32 main(){return 0;}", 0
    for n in (513, 1023):
        yield f"layout_{n}", initialized_layout(n), 42
    yield from packed_packets()
    yield "packed_1023", initialized_layout(1023, packed=True), 42
    yield "literal_copy", large_record(255), 42
    yield "table_order", """module tables;
struct T{u64[2] limits; i32[2] first; i32[2] second;};
i32 fail(){#check(false);return 0;}
i32 main(){
    auto t=T{limits:[00042,18446744073709551615],first:[fail(),0],second:[1/0,1]};
    return 1;
}
""", ("T0003", "#check(false);")
    # The discriminant and the complete inactive union payload must be
    # reserved across both calls, including on the VM operand stack.
    yield "tagged_forward", """module tagged;
struct Big{u64[256] a;u64[256] b;u64[256] c;u64[254] d;};
void unexpected(){#check(false);}
void consume(Option<Big> value){
    match(value){Some(v)=>{unexpected();}None=>{return;}}
}
void forward(Option<Big> value){consume(value);}
void invoke(){forward(None);}
i32 main(){invoke();return 42;}
""", 42
    yield "full_layout", LARGE, 0
    for name, text, cells in record_arrays():
        if cells <= 65536:
            yield name, text, 0
    yield "poll_copy", "module limits;struct S{u8[1024] a;};async void use(S x){auto copy=x;}i32 main(){return 0;}", 0
    yield "record_frame", record_frame(8), 42
    # Store a complete 257-cell record and check that indexing its final
    # byte leaves the adjacent flag intact. The outer bound precedes RHS.
    packets = full_packet().replace("return read(make());",
        "Packet[1] list=[make()];list[0].data[255]=42;#check(list[0].valid);return cast<i32>(list[0].data[255]);")
    yield "packet_store", packets, 42
    yield "packet_guard", packets.replace("list[0].data[255]=42", "list[1].data[255]=1/0"), ("T0006", "list[1]")
    yield "full_packet", full_packet(), 42
    yield "full_trap", full_packet().replace("last[0]=42", "last[1]=1/0"), ("T0006", "last[1]")
    yield "large_copy", large_record(), 42
    yield "large_owner", large_record().replace("return check_copy(make());",
        "own Split* p=alloc(make());p.second[253]=42;i32 x=cast<i32>(p.second[253]);free(p);return x;"), 42
    yield "inactive_layout", ("module limits;struct S{u64[256] a;u64[256] b;};"
                         "Option<S> empty(){return None;}i32 main(){match(empty()){"
                         "Some(v)=>{return 1;}None=>{return 42;}}}"), 42
    yield "deep", deep(32), 42
    yield "loops", LOOPS, 50000
    for i, (body, code, span) in enumerate([
        ("return Pair{first:1/0,last:2147483647+1}.last;", "T0002", "1/0"),
        ("return Pair{first:42,last:2147483647+1}.first;", "T0001", "2147483647+1"),
        ("return make(0).last;", "T0004", "#requires(x > 0)"),
        ("auto p=make(1);p.first=1/0;return p.last;", "T0002", "1/0"),
    ]):
        yield f"guard{i}", GUARDS.replace("BODY", body), (code, span)


def compare(folder, env):
    out = folder / "program"
    for i, (name, text, expected) in enumerate(fixtures()):
        src = folder / (name + ".c100")
        src.write_text(text)
        status, streams = oracle(src, text, expected)
        modules = {run(cc, "emit-llvm", src, "--print-result", env=env) for cc in SEEDS}
        assert len(modules) == 1, name
        ir, errors = modules.pop()
        assert not errors and b"#include" not in ir and b"_start" in ir, name
        if name in ("layout_1023", "packed_1023", "packed_2048", "mixed_2048", "mixed_4096", "mixed_8177"):
            # No separate alloca for a field. Copies of the record use
            # its full physical width, including the final partial byte group.
            width = {"packed_1023": b"128", "packed_2048": b"257"}.get(name, b"1023")
            assert set(re.findall(rb"alloca i64, i64 (\d+)", ir)) == {width}
            assert set(re.findall(rb"call void @copy_cells\(.*?, i64 (\d+)\)", ir)) == {width}
        for level in ("0", "2"):
            cc = SEEDS[(i + int(level)) % len(SEEDS)]
            args = (cc, "build", src, "--opt", level, "--print-result", "-o", out)
            run(*args)
            assert run(out, status=status) == streams, (cc, level, name, "legacy")
            out.unlink()
            run(*args, "--native", env=env)
            result = subprocess.run([out], capture_output=True, timeout=30, env=env,
                                    preexec_fn=small_stack if name == "loops" else None)
            assert (result.returncode, result.stdout, result.stderr) == (status, *streams), (
                cc, level, name, result, streams)
            out.unlink()


def reject(folder, env):
    src, out = folder / "bad.c100", folder / "installed"
    out.write_bytes(b"saved")
    blocked = dict(env, C100_LLC="/missing/llc", C100_LD="/missing/ld")
    for text in storage_errors():
        src.write_text(text)
        run(ZERO, "check", src)
    for _, text in layout_errors():
        src.write_text(text)
        spans = set()
        for cc in (ZERO, *SEEDS):
            raw, _ = run(cc, "check", src, "--json", status=1)
            diagnostic = json.loads(raw)["diagnostics"][0]
            assert diagnostic["code"] == "E0400", diagnostic
            spans.add((diagnostic["start"], diagnostic["end"]))
        assert len(spans) == 1, spans
    for code, text in [
        *layout_errors(),
        ("E0400", TAG_FLOW.replace("Err(8)?", "None?")),
        ("E0401", TAG_FLOW.replace("Err(8)?", "Err(256)?")),
        ("E0401", initialized_layout(1023, packed=True).replace("00042", "256")),
        ("E0400", initialized_layout(513).replace("tail:[00042]", "tail:[42,42]")),
        ("E0400", TAG_FLOW.replace("Err(e)=>{break;}", "Ok(e)=>{break;}")),
        ("E0400", TAGS.replace("Result<i32[5], i32[3]>", "Result<i32[5], i32[2]>")),
        ("E0500", "module bad;type T=Option<slice<u8>>;i32 main(){return 0;}"),
        ("E0400", DISPATCH.replace("Some(Err(t.ops))", "Some(Err([1,2]))")),
        ("E0400", "module wrong;struct R{f32 x;};i32 main(){R r=R{x:true};return 0;}"),
        ("E0400", DISPATCH.replace("ops:[inc,dec]", "ops:[1,2]")),
        *(("E0200", bad) for bad in record_limits()),
        ("E0500", PACKED_LOAN),
        ("E0400", FIELDS.replace("x:[20,40,41]", "x:[20,40]")),
        ("E0400", FIELDS.replace("Sheet a=make(r)", "const Sheet a=make(r)")),
        ("E0500", FIELDS.replace("v[1]=v[0]+1;", "a.tail=0;v[1]=v[0]+1;")),
        ("E0400", INLINE_GUARDS.replace("a>0", "a>=0")),
        ("E0500", INLINE_FIELDS.replace("slots[1].write(&mut v);",
                                      "auto p=&v;slots[1].write(&mut v);#check(*p==39);")),
        ("E0400", DISPATCH.replace("x:inc,ops:", "x:true,ops:")),
        ("E0200", wide("auto another=block;")),
        ("E0400", wide().replace("Row d;", "Row d;bool tail;")),
        ("E0200", deep(33)),
        ("E0400", COPY.replace("copy.last = 1", "copy.last = false")),
        ("E0400", COPY.replace("auto copy", "const auto copy")),
        ("E0301", COPY.replace("copy.last = 1", "copy.absent = 1")),
    ]:
        src.write_text(text)
        for cc in SEEDS:
            run(cc, "check", src, env=blocked, status=int(code != "E0700"))
            for args in [("emit-llvm", src), ("build", src, "--native", "-o", out)]:
                raw, errors = run(cc, *args, "--json", status=1, env=blocked)
                report = json.loads(raw)
                assert not errors and not report["ok"] and report["diagnostics"][0]["code"] == code, (
                    cc, text[:150], report)
                assert out.read_bytes() == b"saved"


def main():
    env = tool_env()
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="record values ") as tmp:
        compare(Path(tmp), env)
        reject(Path(tmp), env)
    print("Seed LLVM record copies, nested array fields, bounded layouts, traps and typed dispatch passed")


if __name__ == "__main__":
    main()
