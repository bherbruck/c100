"""Check each projected array bound independently of the borrowing path."""
from pathlib import Path
import tempfile

from test_seed_borrowed import BUILD, NO_TOOLS, STAGES, check, compare, run


TYPES = """module projected;
struct Row { u8[4] data; };
struct Doc { Row[2] rows; };
"""

PROGRAM = TYPES + """
#pure #terminates u8 tail(Doc d,usize i){
    if(i>=d.rows.len){return 0;}
    auto x=view(d.rows[i].data,1,d.rows[i].data.len);
    return x[2];
}
#terminates u8 select(slice<Row> cells,usize i,usize end){
    if(i<cells.len && end<=4){
        auto x=view(cells[i].data,0,end);
        if(x.len>0){return x[0];}
    }
    return 0;
}
#terminates u8 read(Doc d){
    return view(view(d.rows,0,2)[1].data,1,4)[1];
}
#terminates u8 sub(Doc d){
    auto x=view(d.rows[0].data,0,4);
    auto y=view(x,0,2);
    auto copy=y;
    auto z=view(x,1,copy.len);
    return z[0];
}
#terminates void direct(slice<Row> cells,usize end){
    if(end<=cells.len){
        auto child=view(cells,0,end);
        auto copy=child;
        auto again=view(cells,0,copy.len);
    }
}
#terminates void set(slice_mut<Row> cells,usize i){
    if(i<cells.len){
        view_mut(cells[i].data,1,4)[2]=42;
    }
}
#terminates void clear(slice_mut<Row> cells){
    usize i=0;
    while(i<cells.len) #invariant(i<=cells.len) #decreases(cells.len-i) {
        auto x=view_mut(cells[i].data,0,cells[i].data.len);
        usize j=0;
        while(j<x.len) #invariant(j<=x.len) #decreases(x.len-j) {
            x[j]=0;
            j=j+1;
        }
        i=i+1;
    }
}
#terminates void prefixes(Doc d){
    usize i=0;
    while(i<2) #invariant(i<=2) #decreases(2-i) {
        auto x=view(d.rows[i].data,0,i);
        i=i+1;
    }
}
i32 main(){
    auto d=Doc{rows:[Row{data:[1,2,3,4]},Row{data:[5,6,7,8]}]};
    #check(tail(d,1)==8 && tail(d,2)==0 && sub(d)==2 && read(d)==7);
    #check(select(view(d.rows,0,2),1,1)==5);
    #check(select(view(d.rows,0,2),2,1)==0);
    #check(select(view(d.rows,0,2),1,5)==0);
    prefixes(d);
    direct(view(d.rows,0,2),1);
    clear(view_mut(d.rows,0,2));
    #check(tail(d,1)==0 && sub(d)==0 && read(d)==0);
    set(view_mut(d.rows,1,2),0);
    return cast<i32>(tail(d,1));
}
"""

WINDOWS = TYPES + """
#terminates void f(Doc d,usize i){
    if(i<4){auto x=view(d.rows[1].data,i,i+1);}
}
#terminates void g(Doc d,usize i){
    if(i<=2){auto x=view_mut(d.rows[1].data,i,2+i);}
}
#terminates void empty(Doc d,usize i){
    if(i<=4){auto x=view(d.rows[1].data,i,i+0);}
}
i32 main(){
    auto d=Doc{rows:[Row{data:[1,2,3,4]},Row{data:[5,6,7,8]}]};
    f(d,3);f(d,4);g(d,2);g(d,3);empty(d,4);
    return 42;
}
"""

# Every index must be safe even for an empty view and for the
# independently evaluated array which supplies an endpoint.
BAD = [
    "void f(Doc d,usize i){if(i<4){i=4;auto x=view(d.rows[1].data,i,i+1);}}",
    "void f(Doc d,usize i){if(i<4){auto x=view(d.rows[2].data,i,i+1);}}",
    "void f(Doc d,usize i){if(i<4){auto x=view_mut(d.rows[1].data,i,2+i);}}",
    "void f(Doc d,usize i){if(i<4){auto x=view(d.rows[1].data,i,i+18446744073709551615);}}",
    "void f(Doc d,usize i,usize j){if(i<4){auto x=view(d.rows[1].data,j,i+1);}}",
    "void f(Doc d){auto x=view(d.rows[2].data,0,0);}",
    "void f(Doc d){auto x=view(d.rows[0].data,0,d.rows[2].data.len);}",
    "void f(Doc d){auto x=view_mut(d.rows[0].data,4,3);}",
    "void f(Doc d){auto x=view(d.rows[0].data,0,5);}",
    "void f(Doc d){auto x=view(d.rows[0].data,0,18446744073709551615);}",
    "u8 f(Doc d){return view(d.rows[0].data,1,4)[3];}",
    "u8 f(Doc d){auto x=view(d.rows[0].data,1,4);auto y=view(x,1,x.len);return y[2];}",
    "u8 f(Doc d){auto x=view(d.rows[0].data,18446744073709551615,4);"
    "auto y=view(x,1,x.len);return y[0];}",
    "void f(Doc d){auto x=view_mut(d.rows[0].data,4,4);x[0]=0;}",
    "void f(Doc d){view_mut(d.rows[2].data,0,4)[0]=1;}",
    "void f(Doc d){view_mut(d.rows[0].data,1,4)[3]=1;}",
    "void f(Doc d){view_mut(d.rows[0].data,1,5)[0]=1;}",
    "u8 f(Doc d){return view(view(d.rows,0,1)[1].data,0,4)[0];}",
    "void f(Doc d,usize i){if(i<=d.rows.len){auto x=view(d.rows[i].data,0,1);}}",
    "void f(Doc d,usize i){if(i<d.rows[0].data.len){auto x=view(d.rows[i].data,0,1);}}",
    "void f(Doc d,usize i){if(i<d.rows[2].data.len){auto x=view(d.rows[0].data,0,i);}}",
    "void f(Doc d,usize i){if(i<2){i=2;auto x=view(d.rows[i].data,0,4);}}",
    "void f(Doc d,usize i){if(i<=4){i=5;auto x=view(d.rows[0].data,0,i);}}",
    "void f(Doc d,usize i){if(i<=4){auto x=view(d.rows[0].data,0,i);auto y=view(x,0,1);}}",
    "void f(Doc d){auto x=view(d.rows[0].data,0,4);auto r=view(x,3,4);auto z=view(r,0,x.len);}",
    # A four-byte field does not prove that its parent has four records.
    "void f(slice<Row> cells){if(cells.len>0){auto x=view(cells[0].data,0,4);"
    "auto y=view(cells,0,x.len);}}",
    "void f(Doc d){auto c=view(d.rows,0,1);auto x=view(c[0].data,0,4);"
    "auto alias=x;auto y=view(c,0,alias.len);}",
    "void f(Doc d){auto x=view(d.rows,0,2);auto y=view(x,0,1);"
    "auto c=view(y[0].data,0,4);auto sub=view(c,0,3);auto copy=sub;auto z=view(x,0,copy.len);}",
    "void f(slice<Row> cells,usize i){if(cells.len>0){auto x=view(cells[0].data,0,4);"
    "if(i<x.len){auto bad=cells[i];}}}",
]
for bound, body in [
    (3, "auto x=view(d.rows[i].data,0,4);i=i+1;"),
    (2, "i=i+1;auto x=view(d.rows[i].data,0,4);"),
    (2, "auto x=view(d.rows[i].data,0,d.rows[2].data.len);i=i+1;"),
    (2, "auto x=view_mut(d.rows[i].data,0,5);i=i+1;"),
    (2, "auto x=view(d.rows[i].data,0,4);"),
]:
    BAD.append(f"void f(Doc d){{usize i=0;while(i<{bound}) #invariant(i<={bound}) "
               f"#decreases({bound}-i) {{{body}}}}}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD, prefix="proof paths ") as tmp:
        src, out = Path(tmp) / "main.c100", Path(tmp) / "program"
        compare(src, out, PROGRAM)
        for decl in BAD:
            src.write_text(TYPES + "#terminates " + decl + "\ni32 main(){return 42;}")
            check(src, "E0700")

        # None of the stages may publish a binary when a proof fails.
        for cc in STAGES:
            out.write_bytes(b"prior executable")
            run(cc, "build", src, "-o", out, status=1, env=NO_TOOLS)
            assert out.read_bytes() == b"prior executable"
        for cc in STAGES[1:]:
            assert not run(cc, "emit-c", src, status=1, env=NO_TOOLS)[0]

        compare(src, out, WINDOWS)

    print(f"Seed projected proofs passed for shared and mutable views, {len(BAD)} E0700 cases "
          "and guarded constant-width intervals")
