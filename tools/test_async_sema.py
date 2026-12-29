"""Type, effect and lifetime checks for cold calls and structured tasks."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def body(code, declarations="", flags="", result="void"):
    return (f"{declarations} async i32 id(i32 x){{return x;}} "
            f"{flags} async {result} run(bool b){{{code}}}")


def scope(code):
    return body("scope { " + code + " }")


JOB = "auto task=id(1); "
CHILD = "auto child=spawn id(2); "
JOIN = "auto n=await child; "
YIELD = "await yield_now(); "
DELAY = "await sleep_ticks(3); "
READ = "void read(i32* p,i32 n){}"
FUN = "auto x=1; auto f=fn[&x](i32 k)->i32 {return x+k;}; "
ASYNC = "type Step = async fn(i32)->i32; "
ERROR = "async Option<i32> fail(){return None;} "
PAIR = "await parallel { x=f(a); y=g(b); }"
CASES = [
    ("E0600", "async void run(){" + PAIR + "}"),
    ("E0400", "void run(){" + PAIR + "}"),
    ("E0100", "async void run(){" + PAIR.replace("g(b)", "g(b+1)") + "}"),
    # Handles can move into spawn or be awaited once on each path. Other
    # cold handles and joins may cross suspension.
    ("", body(JOB + YIELD + "auto n=await task;")),
    ("", body("async fn(i32)->i32 step=id; auto x=await step(42);")),
    ("", body("Step f=id; auto x=await f(42);", ASYNC)),
    ("", body("auto x=await identity::<i32>(42);", "async T identity<T>(T x){return x;}")),
    ("", body("auto x=await recurse(3);", """
        async i32 recurse(i32 x) {
            if(x==0){return 0;}
            return await recurse(x-1);
        }""")),
    ("", body("scope { auto left=spawn id(20); auto right=spawn id(22);"
              "auto a=await left; auto c=await right; return a+c; }", result="i32")),
    ("", scope(JOB + CHILD + "auto other=spawn task; auto x=await other;" + JOIN)),
    ("", scope(CHILD + "if(b){" + JOIN + "}else{auto m=await child;}")),
    ("", body(JOB + "if(b){auto a=await task; return;} scope {auto c=spawn task; auto z=await c;}")),
    ("", scope("while(b){" + CHILD + JOIN + "if(b){break;} continue;}")),
    ("", body("scope {auto child=spawn fail(); auto n=(await child)?; return Some(n);}",
              ERROR, result="Option<i32>")),
    ("", body("auto x=1; auto p=&x; auto n=*p;" + YIELD + "x=n;")),
    ("", body("auto p=alloc(7); auto n=*p; free(p);" + DELAY + "auto m=n+1;")),
    ("", body("arena a {auto p=alloc(a,1);}" + YIELD)),
    ("", body("auto a=[1,2];" + DELAY + "auto n=a[0];")),
    ("", body("auto x=1; auto n=await id(x); read(&x,n);", READ)),
    ("", body("await yield_now();", "async void yield_now(){}", "#effects(alloc,suspend)")),
    ("", body(YIELD, flags="#effects(suspend) #noalloc #noblock")),
    ("", body(DELAY, flags="#effects(clock,suspend) #noalloc")),
    ("", body("scope {" + CHILD + JOIN + "}", flags="#effects(alloc,spawn,suspend)")),
    ("", body("Step f=id; auto n=await f(42);",
              "type Step=async fn(i32)->i32 #pure;", "#effects(alloc,suspend)")),
    ("", body("auto x=await id(await id(1));", flags="#noblock")),
    ("", body("await done();", "async void done(){}")),
    ("", body("scope {auto child=spawn done(); await child;}", "async void done(){}")),

    # Contextual operators and callable signatures.
    ("E0400", "async i32 main(){return 0;}"),
    ("E0400", "async void f(){} void g(){auto t=f();}"),
    ("E0400", "void g(){scope {}}"),
    ("E0400", "void g(){await yield_now();}"),
    ("E0400", "#terminates async void f(){}"),
    ("E0400", "type Step=async fn()->void #terminates;"),
    ("E0400", body("Step f=sync;", ASYNC+"i32 sync(i32 n){return n;}")),
    ("E0400", body("fn(i32)->i32 f=id;")),
    ("E0400", body("auto n=await sync(3);", "i32 sync(i32 n){return n;}")),
    ("E0400", body("auto n=await id(3)?;")),
    ("E0400", body("auto n=await fail()?; return Some(n);", ERROR, result="Option<i32>")),
    ("E0400", body("await id(3);")),
    ("E0400", body("auto x=await yield_now();")),
    ("E0400", body("await yield_now(1);")),
    ("E0400", body("await sleep_ticks();")),
    ("E0400", body("i32 x=1; await sleep_ticks(x);")),
    ("E0400", body(CHILD)),
    ("E0400", scope("auto x=await spawn id(1);")),
    ("E0400", scope("auto x=spawn spawn id(1);")),
    ("E0400", scope(CHILD + "auto x=spawn child;")),
    ("E0400", scope("auto x=spawn sync();") + "i32 sync(){return 1;}"),
    ("E0400", body("return id(2);", result="i32")),
    ("E0400", body("auto t=id(2); auto n=id(t);")),

    # A job cannot escape, be copied or be consumed twice.
    ("E0500", "async i32 read(i32* p){return *p;}"),
    ("E0500", "async void update(mut i32* p){}"),
    ("E0500", "async void read(slice<i32> p){}"),
    ("E0500", "async void take(own i32* p){free(p);}"),
    ("E0500", "async void take(fn_ref()->void f){}"),
    ("E0500", "async own i32* give(){return alloc(1);}"),
    ("E0500", "type Step=async fn(i32*)->void;"),
    ("E0500", body(JOB)),
    ("E0500", body(JOB + "auto x=task;")),
    ("E0500", body(JOB + "auto x=&task;")),
    ("E0500", body(JOB + "task=id(3);")),
    ("E0500", body("auto x=[id(1)];")),
    ("E0500", body("auto x=alloc(id(1));")),
    ("E0500", body(JOB + "auto f=fn[&task]()->void{};")),
    ("E0500", scope(CHILD + "auto f=fn[child]()->void{};")),
    ("E0500", scope(CHILD + "auto second=child;")),
    ("E0500", scope(CHILD + JOIN + "auto m=await child;")),
    ("E0500", scope(JOB + "auto first=spawn task; auto second=spawn task;")),
    ("E0500", body(JOB + "auto a=await task; auto z=await task;")),
    ("E0500", body(JOB + "if(b){auto a=await task;}")),
    ("E0500", scope(CHILD + "if(b){return;}" + JOIN)),
    ("E0500", scope(CHILD + "if(b){" + JOIN + "}")),
    ("E0500", scope("while(b){" + CHILD + "break;}")),
    ("E0500", scope("while(b){" + CHILD + "continue;}")),
    ("E0500", scope(CHILD + "while(b){" + JOIN + "}")),
    ("E0500", body("scope {" + CHILD + "auto z=(await fail())?;" + JOIN + "return Some(z);}",
                   ERROR, result="Option<i32>")),
    ("E0500", body("auto t=test(); auto z=b && await t;", "async bool test(){return false;}")),

    # Temporary loans and owners matter just as much as named locals.
    ("E0500", body("arena a {" + YIELD + "}")),
    ("E0500", body("auto p=alloc(1);" + YIELD + "free(p);")),
    ("E0500", body("auto x=1; auto p=&x;" + DELAY + "auto y=*p;")),
    ("E0500", body("auto x=1; auto p=&mut x; auto y=await id(1); *p=y;")),
    ("E0500", body("auto a=[1,2]; auto s=view(a,0,2);" + YIELD + "auto y=s[0];")),
    ("E0500", body("auto x=1; auto p=&x; while(b){auto y=*p;" + YIELD + "}")),
    ("E0500", body(FUN + YIELD + "auto y=f(1);")),
    ("E0500", body("auto x=1; read(&x,await id(2));", READ)),
    ("E0500", body("take(alloc(1),await id(2));", "void take(own i32* p,i32 x){free(p);}")),
    ("E0500", body("auto x=1; x=await id(2);")),
    ("E0500", body("auto p=alloc(1); free(p); p=alloc(await id(2)); free(p);")),
    ("E0500", body("auto a=[1]; auto n=view(a,0,1)[await idx()];", "async usize idx(){return 0;}")),
    ("E0500", body("auto a=[1]; auto n=view(a,0,await idx());", "async usize idx(){return 1;}")),
    ("E0500", body("auto x=1; auto f=fn[x](i32 n)->i32{return n;}; auto y=f(await id(2));")),

    # Requesting cancellation observes a join without discharging it.
    ("", scope(CHILD + "request_cancel(child); request_cancel(child);" + JOIN)),
    ("", body("if(cancelled()){return Err(E.Cancelled);} return Ok(1);",
              "enum E {Cancelled};", "#effects(external)", "Result<i32,E>")),
    ("", body("return await read_byte();", flags="#effects(io,suspend)", result="Option<u8>")),
    ("", body("auto x=(await read_byte())?; return Some(x);", result="Option<u8>")),
    ("", body("auto y=await read_byte();",
              "async i32 read_byte(){return 1;}", "#effects(alloc,suspend)")),
    ("", body("auto x=cancelled(); request_cancel(x);",
              "i32 cancelled(){return 1;} void request_cancel(i32 n){}", "#pure")),
    ("E0400", body(JOB + "request_cancel(task);")),
    ("E0400", scope("request_cancel(spawn id(1));")),
    ("E0400", scope(CHILD + "request_cancel(child,child);")),
    ("E0400", body("auto n=cancelled(1);")),
    ("E0400", body("auto n=await read_byte(1);")),
    ("E0400", body("await read_byte();")),
    ("E0400", "bool test(){return cancelled();}"),
    ("E0400", "void test(){request_cancel();}"),
    ("E0500", scope(CHILD + "request_cancel(child);")),
    ("E0500", scope(CHILD + JOIN + "request_cancel(child);")),
    ("E0500", body("auto p=alloc(2); auto x=await read_byte(); free(p);")),
    ("E0500", body("auto x=1; auto p=&x; auto y=await read_byte(); auto z=*p;")),
    ("E0600", body("auto x=await read_byte();", flags="#effects(suspend)")),
    ("E0600", body("auto x=cancelled();", flags="#pure")),
    ("E0600", body("scope {" + CHILD + "request_cancel(child);" + JOIN + "}",
                   flags="#effects(alloc,suspend,spawn)")),

    # Creation charges storage. Execution through a handle preserves direct
    # summaries and uses the bound (or top) for indirect calls.
    ("E0600", body(YIELD, flags="#pure")),
    ("E0600", body(DELAY, flags="#effects(suspend)")),
    ("E0600", body(JOB + "auto n=await task;", flags="#noalloc")),
    ("E0600", body("scope {" + CHILD + JOIN + "}", flags="#effects(alloc,suspend)")),
    ("E0600", body("Step f=id; auto n=await f(42);", ASYNC, "#noblock")),
    ("E0600", body("auto t=touch(); await t;", "async void touch(){free(alloc(1));}",
                   "#effects(alloc,suspend)")),
    ("E0600", body("scope {auto j=spawn touch(); await j;}", "async void touch(){free(alloc(1));}",
                   "#effects(alloc,suspend,spawn)")),
    ("E0600", body("auto t=first(false); await t;", """
        async void first(bool x){if(x){await second(x);}}
        async void second(bool x){await first(x); await sleep_ticks(1);}
        """, "#effects(alloc,suspend)")),
]


def main():
    cc = Path(sys.argv[1] if len(sys.argv) > 1 else "build/c100").resolve()
    failed = 0
    with tempfile.TemporaryDirectory(prefix="c100-tasks-") as tmp:
        src = Path(tmp) / "case.c100"
        for expected, code in CASES:
            src.write_text("module demo;\n" + code + "\n", encoding="utf-8")
            p = subprocess.run([cc, "check", src, "--json"], text=True,
                               capture_output=True, timeout=10)
            try:
                diagnostics = json.loads(p.stdout)["diagnostics"]
                errors = [d["code"] for d in diagnostics if d["severity"] == "error"]
                if p.returncode == int(bool(expected)) and (
                        expected in errors if expected else not errors):
                    continue
            except (KeyError, ValueError, TypeError):
                pass
            print("FAIL", expected or "accept", code, p.stdout, p.stderr)
            failed += 1
    print("Checked", len(CASES), "async semantics cases,", failed, "failures")
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
