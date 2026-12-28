"""Type, effect and ownership regression cases for the C100 seed."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

# Every case has a complete main. Nonempty expectations require that specific
# error, so parser failures never count as evidence of a semantic rejection.
def body(source, declarations=""):
    return declarations + " i32 main() { " + source + " return 0; }"


OWNER = "auto p = alloc(1); "
READ = "i32 read(i32* p) { return *p; } "
PAIR = "void pair(mut i32* a, i32* b) { *a = *b; } "
CLOSURE = "i32 x = 3; auto f = fn[&x](i32 k) -> i32 { return x * k; }; "
ARRAY = "auto a = [1,2]; auto v = view(a,0,2); "
CASES = [
    ("", body("", "type A0=i32; type B0=i32;" + "".join(
        f"type {p}{i+1}=fn({p}{i},{p}{i})->i32;" for p in "AB" for i in range(30))
        + "void invoke(A30 a){ B30 b=a; }")),
    ("", body("auto pair=P{a:E{},b:E{},n:42}; #check(pair.n==42);",
              "struct E {}; struct P { E a; E b; i32 n; };")),
    ("", body("i8 n = -128; #check(-127 - 1 == n);")),
    ("", body("u64 v = 18446744073709551615; #check(v > 0);")),
    ("", body("u16 n = 42; auto m = 1 + 2 * n;")),
    ("", body("u8 n = 255; #check(n == max);", "const u8 max = two * 127 + 1; const u8 two = 2;")),
    ("", body("#check(ok);", "const bool ok = true || 1 / 0 == 5;")),
    ("", body("auto r = R{x:3, y:E.B}; r.x = 2; #check(r.y != E.A);",
              "enum E {A,B}; struct R { i32 x; E y; };")),
    ("", body("#check(even(4));", """
        bool even(i32 n) { return n == 0 || odd(n-1); }
        bool odd(i32 n) { return n != 0 && even(n-1); }""")),
    ("", body("Op f = inc; #check(f(1) == 2);", """
        type Op = fn(i32 x) -> i32 #pure #requires(x > 0);
        i32 inc(i32 n) #requires(n > 0) { return n + 1; }""")),
    ("", body("own Op* p=alloc(inc); #check((*p)(41)==42); free(p);",
              "type Op=fn(i32)->i32 #noalloc; i32 inc(i32 n){return n+1;}")),
    ("", body("Op f=pass(inc); #check(f(41)==inc(41));", """
        type Op=fn(i32)->i32;
        Op pass(Op op){return op;}
        i32 inc(i32 n){return n+1;}""")),
    ("", body("Op f=fn(i32 n)->i32{return n+1;}; #check(f(41)==42);",
              "type Op=fn(i32)->i32 #noalloc;")),
    ("", body("""
        i32 k=6;
        auto first=fn[k](i32 n)->i32{return n*k;};
        k=7;
        auto second=fn[k](i32 n)->i32{return n*k;};
        #check(first(7)==42 && second(6)==42);""")),
    ("", body("", "type Op=fn()->void; type Fits=Op[1152921504606846975];")),
    ("E0400", body("", "type Op=fn()->void; type TooBig=Op[1152921504606846976];")),
    ("", body("i32 async=1; i32 await=2; i32 spawn=3; i32 scope=4; i32 fn_ref=5; i32 borrow_fn=6;")),
    ("", body("", """
        type Safe=fn()->void #noalloc;
        #noalloc void invoke(Safe callback){callback();}""")),
    ("", body("auto f = fn(i32 n) -> i32 { return n + 1; }; #check(f(1)==2);")),
    ("", body("i32 k=3; auto f=fn[k](i32 n)->i32{return k*n;}; k=0; #check(f(2)==6);")),
    ("", body(CLOSURE + "auto g=f; #check(g(2)==6); x=1;")),
    ("", body(OWNER + "auto n=read(p); free(p);", READ)),
    ("", body(OWNER + "auto q=move p; free(q); p=alloc(2); free(p);")),
    ("", body(OWNER + "auto x=&*p; auto y=x; #check(*y==1); free(p);")),
    ("", body(OWNER + "if (true) { free(p); } else { free(p); }")),
    ("", body("i32 x=0; auto p=&mut x; auto q=&mut *p; *q=3; *p=1; x=5;")),
    ("", body("auto x=0; auto y=7; pair(&mut x,&y);", PAIR)),
    ("", body(ARRAY + "#check(v[1]==2); a[1]=0;")),
    ("", body("auto a=[1]; auto s=view_mut(a,0,a.len); s[0]=s[0]+1; a[0]=0;")),
    ("", body("while(false){arena r { auto x=alloc(r,2); *x=3; continue; }}")),
    ("", body("arena r { auto x=alloc(r,2); if(*x==2){return *x;} }")),
    ("", body("while(false){ auto p=alloc(2); free(p); break; }")),
    ("E0301", body("auto x=x;")),
    ("E0302", body("auto x=1; { auto x=2; }")),
    ("E0400", body("const i32 x=1; x=2;")),
    ("E0400", body("i8 x=1; i32 n=x;")),
    ("E0400", body("usize x=1; u64 n=x;")),
    ("E0400", body("u8 n=-1;")),
    ("E0401", body("i8 n=-129;")),
    ("E0401", body("u64 n=18446744073709551616;")),
    ("E0401", body("", "const u64 n = 18446744073709551615 + 1;")),
    ("E0401", body("", "const i64 n = -9223372036854775808 % -1;")),
    ("E0400", body("", "const i32 a=b; const i32 b=a;")),
    ("E0400", body("", "type A=B; type B=A;")),
    ("E0400", body("", "struct A { A x; };")),
    ("E0400", body("", "type T0=i32;" + "".join(
        f"type T{i+1}=T{i}[1];" for i in range(257)))),
    ("E0400", body("", "".join(
        f"const i32 k{i}=k{i+1}" + "+1"*65 + ";" for i in range(9)) + "const i32 k9=0;")),
    ("E0400", body("", "type Huge=i32[18446744073709551615];")),
    ("E0400", body("auto r=R{b:1,a:2};", "struct R { i32 a; i32 b; };")),
    ("E0400", body("", "i32 f(bool b) { if(b){return 1;} }")),
    ("E0400", body("return 1;")),
    ("E0400", body("break;")),
    ("E0400", body("auto a=[1]; i32 i=0; auto x=a[i];")),
    ("E0400", body("auto a=[1]; auto v=view(a,0,1); v[0]=0;")),
    ("E0400", body("auto a=[1]; auto v=view(a,0,1); v.len=2;")),
    ("E0400", body("", "i32 f() #requires(result==1) { return 1; }")),
    ("E0400", body("", "i32 f() #requires(f()==1) { return 1; }")),
    ("E0400", body("Op f=inc;", "type Op=fn(i32)->i32; i32 inc(i32 n) #requires(n>0){return n+1;}")),
    ("E0600", body("Safe callback=allocate;", """
        type Safe=fn()->void #noalloc;
        void allocate(){free(alloc(5));}""")),
    ("E0600", body("Safe callback=invoke;", """
        type Safe=fn(fn()->void)->void #noalloc;
        void invoke(fn()->void f){f();}""")),
    ("E0600", body("", """
        #noalloc void first(fn()->void f){second(f);}
        void second(fn()->void f){if(false){first(f);} f();}""")),
    ("E0600", body("", """
        type Safe=fn()->void #noalloc;
        #pure void invoke(Safe callback){callback();}""")),
    ("E0600", body("", "#pure void f(){ g(); } void g(){ free(alloc(0)); }")),
    ("E0600", body("", """
        void harmless() {}
        void harmful() { free(alloc(0)); }
        #pure void f(){ auto g=harmless; g=harmful; g(); }""")),
    ("E0600", body("", "#noalloc void f(fn()->void g){g();}")),
    ("E0600", body("", "#pure void f(mut i32* p){ *p=1; }")),
    ("E0600", body("Op g=f;", "type Op=fn()->void #pure; void f(){free(alloc(1));}")),
    ("E0500", body(OWNER)),
    ("E0500", body(OWNER + "free(p); free(p);")),
    ("E0500", body(OWNER + "auto q=move p; auto x=*p; free(q);")),
    ("E0500", body(OWNER + "auto q=p; free(p); free(q);")),
    ("E0500", body(OWNER + "p=alloc(2); free(p);")),
    ("E0500", body(OWNER + "auto q=&*p; free(p); auto n=*q;")),
    ("E0500", body(OWNER + "auto q=&*p; auto s=q; free(p); auto n=*s;")),
    ("E0500", body(OWNER + "if(true){free(p);}")),
    ("E0500", body(OWNER + "while(false){free(p);} free(p);")),
    ("E0500", body("while(false){auto p=alloc(1); break;}")),
    ("E0500", body("while(false){auto p=alloc(1); continue;}")),
    ("E0500", body(OWNER + "auto q=alloc(move p);")),
    ("E0500", body("auto x=1; auto q=&mut x; auto r=&mut *q; *q=1; *r=2;")),
    ("E0500", body("auto x=1; auto q=&mut x; auto r=q;")),
    ("E0500", body("auto x=1; auto q=&mut x; auto y=x; *q=2;")),
    ("E0500", body("auto x=1; auto q=&x; x=3; auto n=*q;")),
    ("E0500", body("auto x=1; auto q=&x; while(true){auto n=*q; x=1;}")),
    ("E0500", body("auto x=1; pair(&mut x,&x);", PAIR)),
    ("E0500", body("auto x=1; x=inc(&mut x);", "i32 inc(mut i32* p){*p=2; return *p;}")),
    ("E0500", body(ARRAY + "a[0]=1; auto n=v[1];")),
    ("E0500", body(ARRAY + "auto s=view_mut(a,0,2); auto n=v[1];")),
    ("E0500", body("arena a { auto p=alloc(a,1); free(p); }")),
    ("E0500", body("arena a { arena b { auto x=alloc(a,1); } }")),
    ("E0500", body("", "i32* leak(){arena r {auto x=alloc(r,1); return &*x;}}")),
    ("E0500", body("", "slice<i32> leak(){arena r { auto a=[1]; return view(a,0,1); }}")),
    ("E0500", body("", "struct Bad { own i32* p; };")),
    ("E0500", body("", "struct Bad { i32* p; };")),
    ("E0500", body(CLOSURE + "x=1; auto n=f(1);")),
    ("E0500", body(CLOSURE + "auto g=f; x=1; auto n=g(1);")),
    ("E0400", body(CLOSURE + "fn(i32)->i32 g=f;")),
]


def main():
    cc = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
    failures = 0
    with tempfile.TemporaryDirectory(prefix="c100-semantic-") as tmp:
        src = Path(tmp) / "case.c100"
        for want, code in CASES:
            src.write_text("module demo;\n" + code + "\n", encoding="utf-8")
            p = subprocess.run([cc, "check", src, "--json"], timeout=10,
                               text=True, capture_output=True)
            try:
                diagnostics = json.loads(p.stdout)["diagnostics"]
                errors = [d["code"] for d in diagnostics if d["severity"] == "error"]
                if p.returncode == int(bool(want)) and (want in errors if want else not errors):
                    continue
            except (KeyError, ValueError, TypeError):
                pass
            print("FAIL", want or "accept", code, p.stdout, p.stderr)
            failures += 1
    print("Checked", len(CASES), "semantic cases,", failures, "failures")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
