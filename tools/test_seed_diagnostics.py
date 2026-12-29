"""Differential checks for the installed checker's structured diagnostics."""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(*argv, status=0):
    plain = argv[1] == "check" and "--require-cert" not in argv
    p = subprocess.run(argv, cwd=ROOT, env={"PATH": "" if plain else "/usr/bin:/bin", "LC_ALL": "C"},
                       capture_output=True, timeout=30)
    assert p.returncode == status and not p.stderr, (argv, p.returncode, p.stdout[:300], p.stderr[:300])
    return p.stdout


def parallel_conflicts(cli, zero):
    """Pin both byte spans and the half-open element range of a fixed-array conflict."""
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        src = root / "main.c100"
        dep = root / "jobs.c100"
        for name, result, expr in (("parallel_map", "u8", "x"),
                                   ("parallel_try_map", "Option<u8>", "Some(x)")):
            for count in ("", ",1", ",3"):
                for imported in (False, True):
                    assign = "auto outcome=" if name == "parallel_try_map" else ""
                    body = (f"module jobs;/* λ */ #pure #terminates {result} work(u8 x){{return {expr};}}"
                            "pub i32 test(){u8[3] input=[1,2,3];u8[3] output=[0,0,0];"
                            f"{assign}{name}(input, /* dst */ input, work{count});return 0;}}")
                    file = dep if imported else src
                    if imported:
                        src.write_text("module main;import jobs;i32 main(){return jobs.test();}")
                    file.write_text(body)
                    data = file.read_bytes()
                    a = data.index(b"(input,") + 1
                    b = data.index(b"input, work")
                    pair = dict(kind="parallel-map", input=dict(start=a, end=a+5),
                                output=dict(start=b, end=b+5), elements=dict(start=0, end=3),
                                suggestion="Use a separate output array of the same length.")
                    reports = [json.loads(run(exe, "check", src, "--json", status=1)) for exe in (cli, zero)]
                    assert reports[0] == reports[1], reports
                    row, = reports[0]["diagnostics"]
                    assert row["code"] == "E0500" and row["file"] == str(file), row
                    assert (row["start"], row["end"]) == (b, b+5) and row["conflict"] == pair, row
                    file.write_bytes(data[:b] + b"output" + data[b+5:])
                    for exe in (cli, zero):
                        assert json.loads(run(exe, "check", src, "--json"))["ok"]
                    for pair_args in ("view(input,0,1),view_mut(input,1,2)",
                                      "view(input,2,3),view_mut(input,0,1)"):
                        file.write_text(body.replace("input, /* dst */ input", pair_args))
                        for exe in (cli, zero):
                            assert json.loads(run(exe, "check", src, "--json"))["ok"]
                    variants = (
                        ("view(input,0,2),view_mut(input,1,3)", (1, 2)),
                        ("view(input,1,3),view_mut(input,0,2)", (1, 2)),
                        ("view(input,1,2),view_mut(input,0,3)", (1, 2)),
                        ("input,view_mut(input,0,2)", (0, 2)),
                        ("view(input,1,3),input", (1, 3)),
                        ("view(input,(0),3), (view_mut(input,1,(3)))", (1, 3)),
                        # Empty, invalid or nonliteral views still conflict.
                        ("view(input,0,1),view_mut(input,1+0,3)", None),
                        ("view(input,2,2),view_mut(input,0,3)", None),
                        ("view(input,0,3),view_mut(input,1,4)", None),
                        ("view(input,1,3),view_mut(input,2,1)", None),
                        ("view(input,0,2),view_mut(input,0,1+1)", None),
                        ("view(input,0,1+1),view_mut(input,0,2)", None),
                    )
                    for args, overlap in variants:
                        file.write_text(body.replace("input, /* dst */ input", args))
                        data = file.read_bytes()
                        first = data.index(b"input", data.index(name.encode()))
                        last = data.index(b"input", first+5)
                        reports = [json.loads(run(exe, "check", src, "--json", status=1)) for exe in (cli, zero)]
                        assert reports[0] == reports[1], (args, reports)
                        row, = reports[0]["diagnostics"]
                        assert row["code"] == "E0500" and row["file"] == str(file), row
                        if overlap is None:
                            assert "conflict" not in row, row
                            continue
                        witness = dict(pair, input=dict(start=first, end=first+5),
                                       output=dict(start=last, end=last+5),
                                       elements=dict(start=overlap[0], end=overlap[1]))
                        assert row["conflict"] == witness, row
                        file.write_bytes(data[:last]+b"output"+data[last+5:])
                        for exe in (cli, zero):
                            assert json.loads(run(exe, "check", src, "--json"))["ok"]


def array_syntax(cli, zero):
    """Parse errors precede array materialization, including in imported bodies."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        entry, dep = root / "main.c100", root / "arrayorder.c100"
        for body in ("module arrayorder;void f(){/* λ */ i32[16385] a;}",
                     "module arrayorder;void f(){/* λ */ i32[16385] a=;}",
                     "module arrayorder;void f(){/* λ */ const u8[16385] a;}",
                     "module arrayorder;void f(){/* λ */ i32[16385] a=[1,];}",
                     "module arrayorder;void f(){/* λ */ u8[32768] bytes=;}",
                     "module arrayorder;void f(){/* λ */ i32[16385] a=[1];return +;}"):
            for imported in (False, True):
                entry.write_text("module app;import arrayorder;" if imported else body)
                dep.write_text(body)
                source = dep if imported else entry
                a, b = (json.loads(run(exe, "check", entry, "--json", "--root", root, status=1))
                        for exe in (zero, cli))
                assert a == b, (body, a, b)
                diag, = b["diagnostics"]
                assert diag["file"] == str(source) and diag["code"] == "E0100", diag
                if not imported:
                    p = subprocess.run([cli.with_name("c100-ir"), "--check"], input=entry.read_bytes(),
                                       capture_output=True, timeout=10)
                    assert p.returncode == 1 and not p.stdout
                    assert p.stderr == f'E0100 at [{diag["start"]},{diag["end"]})\n'.encode(), p
    print("Array syntax and imported failure ordering matched the bootstrap")


def resources(cli, zero):
    """Keep the original span and refusal while identifying exhausted storage."""
    stream = cli.with_name("c100-ir")
    module = "module fixture; "
    slots = "temporary-slots-per-function"
    values = "f64[140] b=[" + ",".join(["0.0"] * 140) + "];"
    checks = [f"\n#check(f64_bits(b[{i % 140}])==0);" for i in range(192)]
    inline = "i32 main(){" + values + "".join(checks) + "return 42;}"
    unknown = "i32 main(){#bogus(true);return 0;}"

    def capacity(d, resource=slots, limit=1024, requested=1025):
        assert d["code"] == "E0200", d
        assert (d["resource"], d["limit"], d["requested"]) == (resource, limit, requested), d
        assert d["message"] == f"Exceeded {resource.replace('-', ' ')} (limit {limit}, requested {requested})", d

    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/"fixture.c100"

        def check(body, status=1):
            src.write_text(module + body)
            doc = json.loads(run(cli, "check", src, "--json", status=status))
            assert doc["ok"] == (status == 0)
            if status:
                d, = doc["diagnostics"]
                assert d["file"] == str(src) and d["severity"] == "error"
                return d

        # The same generated checks and data work in groups of sixteen.
        parts = range(0, len(checks), 16)
        helpers = "".join(f"void part{i}(slice<f64> b){{" + "".join(checks[i:i+16]) + "}" for i in parts)
        calls = "".join(f"part{i}(view(b,0,b.len));" for i in parts)
        check(helpers + "i32 main(){" + values + calls + "return 42;}", status=0)
        # A completed synchronous check consumes its Boolean. Keep the
        # same 192 computations, first as checks, then as retained locals.
        check(inline, status=0)
        assert run(cli, "interpret", src) == b"42\n"
        retained = "".join(c.replace("#check", f"bool q{i}=") for i, c in enumerate(checks))
        d = check("i32 main(){" + values + retained + "return 42;}")
        capacity(d)
        assert src.read_bytes()[:d["start"]].count(b"bool q") == 186 and d["end"] == d["start"] + 1
        expected = f'E0200 at [{d["start"]},{d["end"]})\n{d["message"]}\n'.encode()
        for mode in ("--check", "--print-result", "--interpret"):
            p = subprocess.run([stream, mode], input=src.read_bytes(), capture_output=True, timeout=10)
            assert p.returncode == 1 and not p.stdout and p.stderr == expected, (mode, p)
        p = subprocess.run([cli, "prove", src, "--certificate-coverage", "--json"],
                           capture_output=True, timeout=10)
        assert p.returncode == 1 and p.stderr == expected
        report = json.loads(p.stdout)
        assert not report["ok"]
        capacity(report["diagnostics"][0])
        proof = json.loads(run(cli, "prove", src, "--json", status=1))
        assert proof["diagnostics"] == [d] and "inventory" not in proof

        # Project diagnostics must retain module-relative locations.
        entry = src.with_name("entry.c100")
        entry.write_text("module entry; import fixture; i32 main(){return 0;}")
        project = json.loads(run(cli, "check", entry, "--root", src.parent, "--json", status=1))
        assert project["diagnostics"] == [d], project
        at_limit = "void f(){" + "".join(f"bool v{i}=true;" for i in range(1024))
        check(at_limit + "}", status=0)
        capacity(check(at_limit + "#check(true);}"))
        late = "i32 main(){" + "#check(true);" * 2400 + "#check(false);return 0;}"
        check(late, status=0)
        start = src.read_bytes().index(b"#check(false)")
        failed = subprocess.run([stream, "--interpret"], input=src.read_bytes(),
                                capture_output=True, timeout=10)
        assert failed.returncode == 101 and not failed.stdout
        assert failed.stderr == f"T0003 at [{start},{start+14})\n".encode(), failed.stderr
        async_limit = "async void f(){" + "#check(true);" * 1024
        check(async_limit + "}", status=0)
        capacity(check(async_limit + "#check(true);}"))

        def arrays_ok(body):
            src.write_text(module + body)
            reference = json.loads(run(zero, "check", src, "--json"))
            assert reference["ok"] and not reference["diagnostics"]
            assert json.loads(run(cli, "check", src, "--json")) == reference

        def arrays_refused(body, token, cells):
            d = check(body)
            capacity(d, "cells-per-array", 65536, cells)
            raw = src.read_bytes()
            lo = raw.rindex(token)
            hi = lo+len(token)
            assert d == dict(code="E0200", severity="error", file=str(src), start=lo, end=hi,
                             resource="cells-per-array", limit=65536, requested=cells,
                             message=f"Exceeded cells per array (limit 65536, requested {cells})")
            proof = json.loads(run(cli, "prove", src, "--json", status=1))
            assert proof["diagnostics"] == [d] and "inventory" not in proof
            graph = json.loads(run(cli, "check", entry, "--root", src.parent, "--json", status=1))
            assert graph["diagnostics"] == [d]
            expected = f'E0200 at [{lo},{hi})\n{d["message"]}\n'.encode()
            for mode in ("--check", "--print-result", "--interpret"):
                p = subprocess.run([stream, mode], input=raw, capture_output=True, timeout=10)
                assert (p.returncode, p.stdout, p.stderr) == (1, b"", expected), (mode, p)
            # Known capacity gap beyond 65536 cells. Keep the independent
            # C99 acceptance visible even when the standalone limit fires.
            if cells <= 131072:
                assert json.loads(run(zero, "check", src, "--json"))["ok"]

        arrays_ok("void f(u8[257] a){}")
        arrays_ok("struct Pair{u8 a;u8 b;}; void f(Pair[129] a){}")
        for count in (256, 511, 512, 513, 768, 769, 1023, 1024, 1025, 1280, 1536, 1793, 2048, 2049, 2304, 3072, 3841, 4095, 4096, 4097, 4608, 6144, 7937, 8191, 8192, 8193, 9216, 12288, 16129, 16383, 16384, 16385, 18432, 24576, 32513, 32767, 32768, 32769, 49152, 65281, 65535, 65536):
            arrays_ok(f"void f(u8[{count}] a){{}}")
        arrays_ok("struct Pair{u8 a;u8 b;}; void f(Pair[256] a){}")
        for count in (65537, 98304, 131072, 2**60 - 1):
            arrays_refused(f"void f(u8[{count}] a){{}}", b"u8", count)
        for count in (257, 512, 513, 768, 1024, 1025, 1536, 2048, 2049, 3072, 4096, 4097, 6144, 8191, 8192, 8193, 12288, 16383, 16384, 16385, 24576, 32768):
            arrays_ok(f"struct Pair{{u8 a;u8 b;}}; void f(Pair[{count}] a){{}}")
        for count in (32769, 49152):
            arrays_refused(f"struct Pair{{u8 a;u8 b;}}; void f(Pair[{count}] a){{}}", b"Pair", count*2)
        # Count the complete inactive row of an Option. Byte packing
        # never reduces the logical width under a discriminant.
        arrays_ok("void f(Option<u8[1024]>[16] a){}")
        arrays_ok("void f(Option<u8[16384]>[1] a){}")
        arrays_ok("type Row=u8[3];type R=Result<Row[2],u32>;void f(R[2341] a){}")
        arrays_ok("struct B{Option<R>[8193] slots;};struct R{i32 data;};")
        arrays_ok("struct B{Option<R[2]>[5462] slots;};struct R{i32 data;};")
        arrays_ok("type Read=fn(Option<R>[8193])->i32;struct R{i32 data;};")
        arrays_ok("struct B{Option<Option<R>[2]>[3277] slots;};struct R{i32 data;};")
        arrays_ok("type T=Option<i32>[2];void f(Result<T,T>[3277] rows){}")
        arrays_ok("type Op=fn(i32)->i32;void f(Option<Op>[8193] rows){}")
        arrays_ok("type Op=fn(i32)->i32;void f(Option<Op[2]>[5462] rows){}")
        arrays_ok("void f(Option<u8[1023]>[32] a){}")
        arrays_ok("void f(Option<u8[1023]>[64] a){}")
        arrays_refused("void f(Option<u8[1024]>[64] a){}", b"Option", 65600)
        arrays_refused("void f(Option<u8[65536]>[1] a){}", b"Option", 65537)
        arrays_ok("type Row=u8[3];type R=Result<Row[2],u32>;void f(R[9362] a){}")
        arrays_refused("type Row=u8[3];type R=Result<Row[2],u32>;void f(R[9363] a){}", b"R", 65541)
        # Forward references inside tagged rows must be costed after
        # their record layouts resolve, even for unused callback aliases.
        arrays_ok("struct B{Option<R>[32768] slots;};struct R{i32 data;};")
        arrays_refused("struct B{Option<R>[32769] slots;};struct R{i32 data;};", b"slots", 65538)
        arrays_refused("struct B{Option<R[2]>[21846] slots;};struct R{i32 data;};", b"slots", 65538)
        arrays_ok("type Read=fn(Option<R>[32768])->i32;struct R{i32 data;};")
        arrays_refused("type Read=fn(Option<R>[32769])->i32;struct R{i32 data;};", b"Read", 65538)
        aliases = "type X0=Option<R>;" + "".join(
            f"type X{i}=Result<X{i-1},X{i-1}>;" for i in range(1, 12))
        arrays_ok(aliases + "type Both=X11[1261];struct R{i32 data;};")
        arrays_ok(aliases + "type Both=X11[5041];struct R{i32 data;};")
        arrays_refused(aliases + "type Both=X11[5042];struct R{i32 data;};", b"X11", 65546)
        arrays_ok("struct B{Option<Option<R>[2]>[13107] slots;};struct R{i32 data;};")
        arrays_refused("struct B{Option<Option<R>[2]>[13108] slots;};struct R{i32 data;};",
                       b"slots", 65540)
        arrays_ok("type T=Option<i32>[2];type Both=Result<T,T>[13107];")
        arrays_refused("type T=Option<i32>[2];void f(Result<T,T>[13108] rows){}", b"Result", 65540)
        arrays_ok("type Op=fn(i32)->i32;void f(Option<Op>[32768] rows){}")
        arrays_refused("type Op=fn(i32)->i32;void f(Option<Op>[32769] rows){}", b"Option", 65538)
        arrays_refused("type Op=fn(i32)->i32;void f(Option<Op[2]>[21846] rows){}", b"Option", 65538)
        # A forward tag has provisional stride one. Its resolved width
        # can exceed UINT32_MAX even with only 65536 elements. Report
        # the inner overflow first when it also exceeds INT32_MAX.
        for example, token, count in (
                ("struct B{Result<R,u8[65536]>[65536] slots;};", b"slots", 65536),
                ("type Read=fn(Result<R,u8[65536]>[65536])->i32;", b"Read", 65536),
                ("type T=Result<R,u8[65536]>;type Row=T[32768];struct B{Row[2] slots;};",
                 b"slots", 32768)):
            example += "struct R{i32 data;};"
            arrays_refused(example, token, count * 65537)
            assert json.loads(run(zero, "check", src, "--json"))["ok"]
        # A nested tagged declaration can exceed the storage budget
        # without materializing a value. Keep extents at target width.
        prefix = "type Large=u8[65537];type Pair=Option<Large>[2];"
        arrays_ok(prefix + "type Grid=Result<Pair,Pair>[3];struct B{Grid archive;};")
        arrays_ok("type Fn=fn(i32)->i32;type Row=Result<Fn[16385],u8>[2];")
        arrays_refused(prefix + "void f(Pair rows){}", b"Pair", 131076)
        arrays_refused(prefix + "type Grid=Result<Pair,Pair>[3];void f(Grid rows){}", b"Grid", 393231)
        largest = 2**60 - 1
        full = f"Option<u8[{largest-1}]>"
        arrays_ok(f"type Max={full}[1];")
        arrays_ok(f"struct Full{{Result<u8[{largest//3-1}],u8>[3] archive;}};")
        for body in ("type Empty=u8[0];", "void f(i32[0] p){}", "type T=void[0];",
                     "type Fn=fn()->void;type F=Fn[0];", "type T=u8[18446744073709551615];",
                     f"void f(u8[{largest+1}] p){{}}", f"type T=Result<u8[{largest}],u8>;",
                     f"pub struct Full{{u8[{largest}] archive;u8 extra;}};",
                     f"type Max={full}[2];", f"struct Full{{{full}[2] archive;}};",
                     f"type Top={full}[1];type More=Option<Top>;",
                     f"struct Full{{{full}[1] archive;u8 extra;}};"):
            d = check(body)
            ref, = json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"]
            assert d == ref and d["code"] == "E0400", (body, d, ref)
        # A record may fit in logical cells but exceed 1023 words.
        # Its enclosing row never becomes a stored or callable slot.
        entry_record = "struct Entry{u64[1024] data;};"
        arrays_ok("type Table=Entry[16];" + entry_record)
        arrays_ok("type Rows=Option<Entry>[1];" + entry_record)
        arrays_ok("type Table=Option<Entry>[8];struct Entry{u64[1023] head;u64[1024] tail;};")
        arrays_ok("struct Box{Option<Entry[2]>[3] rows;};" + entry_record)
        for decl in ("type Table=Entry[65];", "type Table=Option<Entry>[64];",
                     "type Table=Option<Entry>[2];type Use=fn(Table)->i32;"):
            assert check(entry_record + decl)["code"] == "E0200"
        # An oversized branch excludes runtime storage before a
        # forward record has resolved. Either branch can be larger.
        mixed = "type Big=u8[65537];type Row=Result<Big,Header>[2];"
        larger = "struct Header{u8[131073] bytes;};"
        smaller = "struct Header{i32 item;};"
        arrays_ok(mixed + larger + "struct Archive{Row[2] rows;};")
        arrays_refused(mixed + larger + "void f(Row entries){}", b"Row", 262148)
        arrays_refused(mixed + smaller + "void f(Row entries){}", b"Row", 131076)
        dag = mixed + "type X0=Row;" + "".join(
            f"type X{i}=Result<X{i-1},X{i-1}>[1];" for i in range(1, 11))
        arrays_ok(dag + larger)
        arrays_refused(dag + larger + "void f(X10 rows){}", b"X10", 262158)
        limit = f"struct Header{{u8[{largest-1}] bytes;}};"
        exact = "Result<Header,u8[65537]>"
        arrays_ok(f"type T={exact}[1];" + limit)
        for body in (f"type T={exact}[2];" + limit, f"struct Box{{{exact}[2] row;}};" + limit,
                     f"type T={exact}[1];type More=T[2];" + limit,
                     f"type T={exact}[1];type More=Option<T>;" + limit,
                     f"type T={exact}[1];struct Header{{u8[{largest}] bytes;}};"):
            d = check(body)
            ref, = json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"]
            assert d == ref and d["code"] == "E0400", (body, d, ref)
        # The row itself fits. A literal containing 2^17 such rows
        # crosses INT32_MAX without requiring any backing storage.
        for items in (131071, 131072):
            array = "[" + ",".join(["x"] * items) + "]"
            issue = check("void f(u8[16384] x){auto a=" + array + ";}")
            capacity(issue, "cells-per-array", 65536, items * 16384)
            assert src.read_bytes()[issue["start"]:issue["end"]] == array.encode()

        # Parameters require no temporary. Synchronous byte arrays
        # pack eight elements per slot, including a final partial group.
        arrays_ok("u8 f(u8[1024] a){return a[1023];}")
        arrays_ok("type Row=u8[512];type Grid=Row[2];void f(Option<Grid> a){}")
        values = ",".join(["42"] * 1023)
        arrays_ok("type A=u8[1023]; A f(){return [" + values + "];}")
        arrays_ok("type A=u8[1024]; A f(){return [" + values + ",42];}")
        capacity(check("type A=u16[1024]; A f(){return [" + values + ",42];}"))
        arrays_ok("type A=u8[2048]; A f(){return [" + values + ",42," + values + ",42];}")
        arrays_ok("type A=u8[2048];type B=Option<A>;type C=Result<u16,B>;void use(C x){}")
        for cells in (2049, 4095, 4096, 4097, 4608, 6144, 7937, 8191, 8192, 8193, 9216, 12288, 16129, 16383, 16384, 16385, 18432, 24576, 32513, 32767, 32768, 32769, 49152, 65281, 65535, 65536):
            arrays_ok(f"type A=u8[{cells}];type B=Option<A>;type C=Result<u16,B>;void use(C x){{}}")
        # Wide lengths preserve element identity and the original
        # transfer, reborrow and conflict rules. A callback row uses a
        # negative declaration ID, unlike a row of tagged values.
        arrays_ok("type T=u8[16384];void f(T* x){auto q=&*x;#check((*q).len==16384);}")
        arrays_ok("void f(u8[16384] x){auto v=view_mut(x,8192,16384);v[8191]=42;#check(x[16383]==42);}")
        for body, code in (
                ("type F=fn(i32)->i32;type A=F[8192];type B=F[16384];void f(A* p){}void g(B* p){f(p);}", "E0400"),
                ("type A=Option<i32>[8192];type B=Result<i32,u32>[8192];void f(A* p){}void g(B* p){f(p);}", "E0400"),
                ("void f(u8[16384] x){auto v=view_mut(x,8192,16384);x[16383]=0;v[8191]=1;}", "E0500"),
                ("void f(u8[16384] x){auto a=&mut x[8192];auto b=&mut x[8192];*a=2;*b=3;}", "E0500")):
            error = check(body)
            assert error["code"] == code, error
            assert json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"] == [error]
        capacity(check("async void f(u8[8193] x){await yield_now();}"), "async-frame-words", 8192, 8193)
        capacity(check("type T=u8[16384];void f(T x){auto p=alloc(x);free(p);}"), slots, 1024, 2049)
        assert check("void f(u8[16384] x){auto g=fn[x]()->u8{return x[8192];};}")["code"] == "E0200"
        # The array type fits at 16384. A value copy needs an extra slot.
        arrays_ok("void f(u8[8184] x){auto a=x;}")
        for cells in (8185, 8192):
            capacity(check(f"void f(u8[{cells}] x){{auto a=x;}}"), slots, 1024, 1025)
        for cells in (8193, 16383, 16384, 16385, 32767, 32768, 32769, 49152, 65281, 65535, 65536):
            capacity(check(f"void f(u8[{cells}] x){{auto a=x;}}"), slots, 1024, 1 + (cells + 7) // 8)
        arrays_ok("void f(u8[4088] x){auto a=x;auto b=x;}")
        capacity(check("void f(u8[4089] x){auto a=x;auto b=x;}"), slots, 1024, 1026)
        # Each of four unaligned copies is rounded independently.
        arrays_ok("void f(u8[2040] x){auto a=x;auto b=x;auto c=x;auto d=x;}")
        capacity(check("void f(u8[2041] x){auto a=x;auto b=x;auto c=x;auto d=x;}"),
                 slots, 1024, 1028)
        arrays_ok("async void f(u8[1024] x){auto a=x;}")
        capacity(check("async void f(u16[1024] x){auto a=x;}"))
        # Round each row before multiplying. With two 1017-byte rows
        # four copies use 4 * (2 * 128 + 1) slots, even inside a record.
        copies = "type Row=u8[1017];struct R{Row[2] x;};void f(R x){auto a=x;auto b=x;auto c=x;auto d=x;}"
        arrays_ok(copies.replace("1017", "1016"))
        capacity(check(copies), slots, 1024, 1028)
        # A packed copy still occupies all 1024 logical words at an
        # await. The constructor and parameter each reserve one copy.
        header = "struct R{u8[1024] x;};async void f(R x){"
        copies_in_poll = "".join(f"auto a{i}=x;" for i in range(6))
        arrays_ok(header + copies_in_poll + "await yield_now();}")
        overflow = header + copies_in_poll + "auto b=x;"
        arrays_ok(overflow + "}")
        capacity(check(overflow + "await yield_now();}"), "async-frame-words", 8192, 9216)
        capacity(check(overflow + "auto c=x;}"), slots, 1024, 1032)
        # The same partial rows need independent padding as standalone
        # arrays and through each enclosing dimension.
        copies = copies.replace("struct R{Row[2] x;};", "type R=Row[2];")
        arrays_ok(copies.replace("1017", "1016"))
        capacity(check(copies), slots, 1024, 1028)
        cube = copies.replace("1017", "505").replace("type R=Row[2];", "type Grid=Row[2];type R=Grid[2];")
        arrays_ok(cube.replace("505", "504"))
        capacity(check(cube), slots, 1024, 1028)
        capacity(check("type Row=u8[1];void f(Row[1024] x){auto y=x;}"))
        capacity(check("type Row=u16[512];void f(Row[2] x){auto y=x;}"))
        grid = "type Row=u8[512];type Grid=Row[2];"
        arrays_ok(grid + "void f(Grid x){auto y=x;}")
        arrays_ok(grid + "async void f(Grid x){auto y=x;await yield_now();}")
        capacity(check(grid + "void f(Option<Grid> x){auto y=x;}"), slots, 1024, 1026)
        assert check(f"void f(u8[{2**60}] a){{}}")["code"] == "E0400"
        capacity(check("void f(" + ",".join(f"u8 v{i}" for i in range(65)) + "){}"),
                 "parameters-per-function", 64, 65)
        capacity(check("struct Wide{" + "".join(f"u8 v{i};" for i in range(65)) + "};"),
                 "fields-per-record", 64, 65)
        for depth in (32, 33, 48):
            arrays_ok("void f(" + "Option<"*depth + "u8" + ">"*depth + " x){}")
        capacity(check("void f(" + "Option<"*49 + "u8" + ">"*49 + " x){}"), "tagged-type-depth", 48, 49)
        capacity(check("void f(" + "Option<"*33 + "u8[1]" + ">"*33 + " x){}"), "tagged-type-depth", 32, 33)
        arrays_ok("void f(" + "Option<"*32 + "u8[1]" + ">"*32 + "[2] x){}")
        capacity(check("void f(" + "Option<"*33 + "u8[1]" + ">"*33 + "[2] x){}"), "tagged-type-depth", 32, 33)
        # A fixed row must not reset aggregate tag depth. A scalar tag
        # chain still admits up to 48 consecutive discriminants.
        levels = "type X0=i32;" + "".join(
            f"type X{i}=Option<X{i-1}[1]>;" for i in range(1, 33))
        arrays_ok(levels + "type Table=X32[1];")
        levels += "type X33=Option<X32[1]>;"
        for suffix, token in (("type Table=X33[1];", b"X33"), ("void f(slice<X33> rows){}", b"slice")):
            issue = check(levels + suffix)
            capacity(issue, "tagged-type-depth", 32, 33)
            assert src.read_bytes()[issue["start"]:issue["end"]] == token
        scalar = "type Leaf=" + "Option<"*48 + "u8" + ">"*48 + ";type Row=Leaf[1];"
        arrays_ok(scalar + "type Box=Option<Row>;")
        capacity(check(scalar + "type Box=Option<Row>[1];"), "tagged-type-depth", 32, 49)
        grid = "type A0=u8;" + "".join(f"type A{i+1}=A{i}[1];" for i in range(32))
        check(grid, status=0)
        grid += "type A33=A32[1];"
        check(grid, status=0)
        arrays_ok(grid + "void use(A33 x){}")
        grid += "".join(f"type A{i+1}=A{i}[1];" for i in range(33, 128))
        arrays_ok(grid + "void use(A128 x){}")
        grid += "type A129=A128[1];"
        arrays_ok(grid + "void use(A129 x){}")
        grid += "".join(f"type A{i+1}=A{i}[1];" for i in range(129, 256))
        check(grid, status=0)
        d = check(grid + "type A257=A256[1];")
        assert d["code"] == "E0400" and src.read_bytes()[d["start"]:d["end"]] == b"A256[1]"
        # Chains that fit individually can exceed the language's resolved
        # depth through a field, alias or callback. Compare the failing
        # declaration span as well as the status against stage zero.
        def too_deep(body):
            d = check(body)
            expected, = json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"]
            assert d == expected and d["message"] == "Resolved type nesting limit exceeded", (d, expected)

        arrays_ok(grid + "void use(A255 x){}")
        arrays_ok(grid + "struct Box{A129 v;};type T=Option<Box>;void use(T x){}")
        callbacks = grid.replace("A0=u8", "A0=fn(i32)->i32")
        arrays_ok(callbacks.split("type A256=")[0])
        too_deep(callbacks)
        # The enclosing signature consumes one edge even if the deepest
        # array has only one cell. A pointer adds another independently.
        maximal = callbacks.split("type A256=")[0]
        arrays_ok(maximal + "void use(A254 x){}")
        for rows, depth in ((grid, 256), (maximal, 255)):
            for form in ("void take(A@ x){}", "type F=fn(A@ x)->i32;",
                         "A@ bad(){#check(false);}", "type Loan=A@*;",
                         "type V=slice<A@>;", "struct Box{A@ x;};", "type T=Option<A@>;"):
                too_deep(rows + form.replace("@", str(depth)))
        inner = callbacks.split("type A129=")[0] + "struct Mid{A128 v;};type B0=Mid;"
        outer = inner + "".join(f"type B{i+1}=B{i}[1];" for i in range(126))
        for form, last in (("struct End{B@ v;};", 125), ("type F=fn(B@)->i32;", 125),
                           ("type F=fn()->B@;", 125), ("void take(B@ p){}", 125),
                           ("type F=fn(mut B@*)->i32;", 124), ("void take(B@* p){}", 124),
                           ("type F=fn(slice<B@>)->i32;", 124), ("type Loan=B@*;", 125),
                           ("type T=Option<B@>;", 125), ("type T=Result<B@,B@>;", 125)):
            arrays_ok(outer + form.replace("@", str(last)))
            too_deep(outer + form.replace("@", str(last+1)))
        # A forward alias has unresolved syntax nodes in addition to
        # the eventual type height. Reversing these rows hits that
        # separate limit at 85, well before the resolved type limit.
        for leaf in ("i32", "fn(i32)->i32"):
            tail = f"type A0={leaf};"
            chain = "".join(f"type A{i}=A{i-1}[1];" for i in range(84, 0, -1))
            arrays_ok(chain + tail + "void use(A84 x){}")
            d = check("type A85=A84[1];" + chain + tail + "void use(A85 x){}")
            expected, = json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"]
            assert d == expected and d["message"] == "Recursive or excessively nested type"
        # Keep all eight high length bits separate from cached row rank.
        for rank in (127, 254):
            for length in (2048, 2049, 4096, 4097, 8192, 8193, 16129, 16384, 16385, 32513, 32768, 32769, 49152, 65281, 65535, 65536):
                arrays_ok(grid + f"void use(A{rank}[{length}] x){{}}")
            capacity(check(grid + f"void use(A{rank}[65537] x){{}}"), "cells-per-array", 65536, 65537)
        rows = "type Row=u8[129];type Grid=Row[2];"
        check(rows, status=0)
        arrays_ok(rows + "void use(Grid x){}")
        arrays_ok(rows.replace("129", "256") + "void use(Grid x){}")
        for count in (257, 512, 513, 768, 1024, 1025, 1536, 2048, 2049, 3072, 4096, 4097, 6144, 8191, 8192, 8193, 12288, 16383, 16384, 16385, 24576, 32768):
            arrays_ok(rows.replace("129", str(count)) + "void use(Grid x){}")
        for count in (32769, 49152):
            wider = rows.replace("129", str(count))
            check(wider, status=0)  # Declaring an alias does not materialize it.
            arrays_refused(wider + "void use(Grid x){}", b"Grid", count*2)
        aliases = "type Op=fn(i32)->i32;type Big=Op[1152921504606846975];type Alias=Big;"
        check(aliases, status=0)
        symbols = json.loads(run(cli, "index", src, "--bindings"))["symbols"]
        assert any(item["name"] == "Alias" and item["type"] == "fn(i32)->i32[1152921504606846975]"
                   for item in symbols)
        arrays_ok(aliases + "struct Box{Big v;};")
        for use in ("void take(Alias v){}", "type Take=fn(Big)->void;"):
            capacity(check(aliases + use), "cells-per-array", 65536, 2**60 - 1)
        # Enclosing layouts must retain the full width and rank. In
        # particular, no truncated payload may reach either runtime.
        declarations = (
            "pub type L=u8[1048576];pub type T=Option<L>;type P=T*;",
            "type T=Result<i32,u8[1152921504606846974]>;struct Box{T v;};",
            "struct Box{u8[1152921504606846975] v;};",
            grid + "struct Box{A129[65537] v;};type T=Option<Box>;",
        )
        for prefix in declarations:
            arrays_ok(prefix + "i32 main(){return 42;}")
            assert run(cli, "interpret", src) == b"42\n"
            assert run(cli, "emit-llvm", src)
        arrays_ok(declarations[0])
        entry.write_text("module entry; import fixture; type Outer=Result<fixture.T,i32>;i32 main(){return 42;}")
        assert json.loads(run(cli, "check", entry, "--root", src.parent, "--json"))["ok"]
        entry.write_text("module entry; import fixture; i32 main(){return 0;}")
        for prefix in (declarations[0], declarations[-1]):
            d = check(prefix + "void f(T x){}")
            assert d["code"] == "E0200" and src.read_bytes()[d["start"]:d["end"]] == b"T"
        for extra in ("type U=Option<T>;", "struct X{T a;u8 b;};"):
            d = check(declarations[1] + extra)
            expected, = json.loads(run(zero, "check", src, "--json", status=1))["diagnostics"]
            assert d == expected and d["code"] == "E0400", (extra, d, expected)
        generic = check(unknown)
        assert generic["code"] == "E0200" and not {"resource", "requested", "limit"}.intersection(generic)
        for mode in ("interpret", "emit-llvm"):
            proc = subprocess.run([cli, mode, src], capture_output=True, timeout=10)
            expected = f'E0200 at [{generic["start"]},{generic["end"]})\n'.encode()
            assert (proc.returncode, proc.stdout, proc.stderr) == (1, b"", expected), (mode, proc)

        # Keep the last valid program live after each failed edit.
        for edit, resource, limit, requested, token in (
                (at_limit.replace("void f", "i32 main") + "return 0;}", slots, 1024, 1025, None),
                (levels + "type Table=X33[1];i32 main(){return 0;}", "tagged-type-depth", 32, 33, b"X33"),
                ("type Pair=Option<u8[65537]>[2];void f(Pair rows){}i32 main(){return 0;}",
                 "cells-per-array", 65536, 131076, b"Pair"),
                ("void f(u8[65537] a){} i32 main(){return 0;}", "cells-per-array", 65536, 65537, b"u8")):
            check("i32 main(){return 42;}", status=0)
            with subprocess.Popen([stream, "--live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env={"PATH": ""}) as child:
                try:
                    assert json.loads(child.stdout.readline())["ok"]
                    src.write_text(module + edit)
                    out, _ = child.communicate("reload 1\ncall main\nquit\n", timeout=10)
                    failed, called = map(json.loads, out.splitlines())
                    assert child.returncode == 0 and not failed["ok"] and failed["revision"] == 1
                    issue, = failed["diagnostics"]
                    capacity(issue, resource, limit, requested)
                    if token is not None:
                        assert src.read_bytes()[issue["start"]:issue["end"]] == token
                    assert called["ok"] and called["revision"] == 1 and called["value"] == 42
                finally:
                    if child.poll() is None:
                        child.kill()
    print("Verified E0200 capacities, spans, output suppression and live rollback")


def local_declarations(cli, zero):
    """A named declaration needs the complete prefix, including '='."""
    stream = cli.with_name("c100-ir")
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / "main.c100"
        (root / "types.c100").write_text("module types;pub type Count=i32;pub type V=void;pub void flush(){}")

        def compare(body, code=None, spelling=None):
            header = "module app; // λ\r\n"
            imported = "types." in body
            if imported:
                header += "import types;"
            header += "type Count=i32;"
            decl = "T f<T>(T x)" if generic else "i32 f(i32 x)"
            call = "f::<i32>(42)" if generic else "f(42)"
            text = (header + decl + "{" + body + "return x;}i32 main(){return " + call + ";}").encode()
            source.write_bytes(text)
            reports = []
            expected = b""
            status = int(code is not None)
            for tool in (zero, cli):
                result = json.loads(run(tool, "check", source, "--json", status=status))
                assert result["ok"] == (not code), (tool, body, result)
                errors = result["diagnostics"]
                if code:
                    bad = errors[0]
                    assert bad["code"] == code and bad.pop("message"), (tool, body, result)
                    lo, hi = bad["start"], bad["end"]
                    assert text[lo:hi] == spelling.encode(), (tool, body, bad)
                    expected = f"{code} at [{lo},{hi})\n".encode()
                    if code == "E0100":
                        assert len(errors) == 1, errors
                reports.append(result)
            assert reports[0] == reports[1], (body, reports)
            if imported:
                return
            # Cold emission, checking and interpretation agree on the
            # cause. Rejected inputs must publish no partial LLVM output.
            for args in ((), ("--check",), ("--interpret",)):
                p = subprocess.run([stream, *args], input=text, capture_output=True,
                                   env={"PATH": ""}, timeout=10)
                assert (p.returncode, p.stderr) == (status, expected), (body, p)
                if not args and not code:
                    assert b"target triple" in p.stdout
                else:
                    assert p.stdout == (b"42\n" if not code and args == ("--interpret",) else b"")

        for generic in (False, True):
            for ty in ["Count", "types.Count"] + (["T"] if generic else []):
                compare(f"{ty} a=x;{ty}* p=&a;{ty}[2] b=[*p,a];x=b[0];")
                compare(f"{ty} y;", "E0100", "y")
                compare(f"{ty}[2] y;", "E0100", "y")
                compare(f"{ty}* y;", "E0400", f"{ty}* y;")
                compare(f"{ty} x=x;", "E0302", f"{ty} x=x;")
            compare("x y;", "E0100", "y")
            compare("unknown y;", "E0100", "y")
            compare("auto a=[1];a[0] y;", "E0100", "y")
            compare("auto a=fn()->i32{Count y;return 0;};", "E0100", "y")
            compare("auto f=fn(i32 n)->i32{n y;return n;};", "E0100", "y")
            compare("x*y;", "E0400", "x*y;")
            compare("x*y();", "E0400", "x*y();")
            compare("auto y=2;x*y+1;", "E0400", "x*y+1;")
            compare("x*y=z;", "E0400", "x")
            compare("x y=1;", "E0400", "x")
            compare("const Count y;", "E0100", ";")
            compare("void y=x;", "E0400", "x")
            compare("void y;", "E0100", ";")
            compare("const void y=1;", "E0400", "1")
            compare("types.V y=types.flush();", "E0400", "types.flush()")
            compare("types.flush();")
            compare("Count y=x;Count y=x;", "E0302", "Count y=x;")
            compare("Count y=x;auto a=[y];a[0]=x;x=a[0]*1;")
            compare("i32 Option=x;#check(Option<43);Option=x;")
            compare("Option<i32> y=Some(x);match(y){Some(n)=>{x=n;}None=>{x=0;}}")
    print("Named local declarations matched ordinary, generic and lifted body parsing")


def pointer_aliases(cli, zero):
    """An indirect parameter can own a pointer. A second star is not a type suffix."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "pointers.c100"
        for spelling in ("own i32**", "fn()->i32*", "fn(i32*)->i32*", "mut i32**"):
            src.write_text(f"module types; /* λ */ type Bad={spelling};")
            expected, actual = [json.loads(run(exe, "check", src, "--json", status=1))
                                for exe in (zero, cli)]
            assert actual == expected, (spelling, actual, expected)
            error, = actual["diagnostics"]
            assert error["code"] == "E0100" and error["message"] == "Expected ';'"
            assert src.read_bytes()[error["start"]:error["end"]] == b"*"
        # Both payloads resolve before either is tested for storage.
        # The first non-storable arm wins, even before adding the tag.
        huge = "u8[1152921504606846975]"
        for body, site, code in (
                ("type A=fn(void)->i32;", "void", "E0400"),
                ("type V=void;type A=async fn(V item)->void;", "V item", "E0400"),
                ("void f(fn_ref(void x)->void h){}", "void x", "E0400"),
                ("struct R{fn(fn(void x)->void)->i32 f;};", "void x", "E0400"),
                ("type A=fn(void x,i32 x)->i32;", "i32 x", "E0302"),
                ("type A=fn(i32 x,void x)->i32;", "void x", "E0302"),
                ("type A=fn(void x,fn(i32)->void x)->i32;", "fn(i32)->void x", "E0302"),
                ("type A=fn(void x,void y)->i32;", "void x", "E0400"),
                ("void f(void x,i32 x){}", "i32 x", "E0302"),
                ("void f(i32 x,void x){}", "void x", "E0302"),
                ("#extern_c void use(void x);", "void x", "E0400"),
                ("void f(){auto h=fn(void x,i32 x)->i32{return 0;};}", "i32 x", "E0302"),
                ("void f(){auto h=fn(void x)->i32{return 4;};}", "void x", "E0400"),
                ("T id<T>(T x){return x;}void f(){id::<void>(4);}", "void", "E0400"),
                ("type A=void*;", "void*", "E0400"),
                ("struct Box{void item;};", "void item;", "E0400"),
                ("type A=void;type B=own A*;", "own A*", "E0400"),
                ("type A=Option<mut void*>;", "mut void*", "E0400"),
                ("type A=fn(slice<void>)->i32;", "slice<void>", "E0400"),
                ("type A=void;type B=slice_mut<A>;", "slice_mut<A>", "E0400"),
                ("void f(Option<void> x){}", "Option<void>", "E0400"),
                ("type A=Result<void,u8*>;", "Result<void,u8*>", "E0400"),
                ("type A=Result<u8*,void>;", "Result<u8*,void>", "E0500"),
                ("type A=Result<void,Missing>;", "Missing", "E0301"),
                (f"type A=Result<{huge},void>;", f"Result<{huge},void>", "E0400"),
                (f"type A=Result<u8*,{huge}>;", f"Result<u8*,{huge}>", "E0500")):
            src.write_text("module pointers; /* λ */ " + body)
            expected, actual = [json.loads(run(exe, "check", src, "--json", status=1))
                                for exe in (zero, cli)]
            assert actual == expected, (body, actual, expected)
            error, = actual["diagnostics"]
            assert error["code"] == code and src.read_bytes()[error["start"]:error["end"]] == site.encode()
        src.write_text("module pointers;type V=void;type A=fn(i32)->V;void run(){}")
        assert run(cli, "check", src, "--json") == run(zero, "check", src, "--json")
        for kind in ("fn", "fn_ref"):
            for access in ("own ", "mut ", ""):
                src.write_text(f"module types; type Op={kind}({access}i32*)->i32;")
                assert run(cli, "check", src, "--json") == run(zero, "check", src, "--json")
    print("Callback pointer parameter aliases and invalid pointer suffixes matched stage zero")


def generic_contexts(cli, zero):
    """Compare all caller frames, including order around the underlying error."""
    with tempfile.TemporaryDirectory(prefix='generic "λ" ') as directory:
        root = Path(directory)
        source = root / "@entry.c100"

        def compare(body, code, frames, span=None):
            source.write_bytes(("module test; // λ\r\n" + body).encode())
            reports = []
            for tool in (zero, cli):
                data = json.loads(run(tool, "check", source, "--json", status=1))
                assert not data["ok"], data
                errors = []
                notes = []
                for row in data["diagnostics"]:
                    assert row["severity"] == "error"
                    if row["message"].startswith("While specializing '"):
                        assert row["code"] == "E0400"
                        notes.append(row)
                    else:
                        errors.append(row)
                error, = errors
                assert error["code"] == code and error.pop("message"), (tool, body, data)
                if span is not None:
                    text = Path(error["file"]).read_bytes()
                    assert text[error["start"]:error["end"]] == span.encode(), (tool, error)
                assert [n["message"] for n in notes] == [
                    f"While specializing '{name}'" for name in frames], (tool, body, notes)
                reports.append(data)
            # Retain exact file, byte coordinates, revision, frame position
            # and caller wording. Only the underlying prose can differ.
            assert reports[0] == reports[1], (body, reports)
            return reports[0]["diagnostics"]

        # Deferred comparison of function payloads runs after the
        # specializing caller has left the current checker frame.
        compare("type A=Result<u8,fn(i32)->i32>;type B=Result<u8,fn(u64)->u64>;"
                "B convert<T>(A item,T x){return item;}B f(A a){return convert::<i32>(a,1);}",
                "E0400", ["convert"], "item")

        # The first root call precedes the cause. A second use of the same
        # instance must neither replace that span nor add another frame.
        call = "wrap::<bool>(true)"
        main = f"bool bad(){{return ({call}) && {call};}}"
        wrap = "T wrap<T>(T x){return ((leaf))::<T>(x);}"
        for statement, code, span in (
            ("return x+1;", "E0400", "1"),
            ("return missing;", "E0301", "missing"),
            ("T y=x;T y=x;return y;", "E0302", "T y=x;"),
            ("return leaf::<T,T>(x);", "E0400", "T"),
            ("return leaf::<Unknown>(x);", "E0301", "Unknown"),
            ("return leaf::<T*>(x);", "E0500", "T*"),
            ("return (fn()->T{return (fn()->T{return missing;})();})();", "E0301", "missing"),
        ):
            rows = compare(main + "T leaf<T>(T x){" + statement + "}" + wrap,
                           code, ["wrap", "leaf"], span)
            assert rows[0]["start"] == source.read_bytes().index(call.encode())
        compare("T leaf<T>(T x){return 300;}" + wrap + "u8 entry(){return wrap::<u8>(1);}",
                "E0401", ["leaf", "wrap"], "300")
        compare("Unknown leaf<T>(T x){return x;}" + wrap + main,
                "E0301", ["leaf", "wrap"], "Unknown")

        # The first use in a lifted closure still belongs to the concrete
        # enclosing function. Check path sorting and UTF-8 offsets too.
        dep = root / "math.c100"
        dep.write_bytes("module math; // Ω\r\npub T leaf<T>(T x){return missing;}".encode())
        compare("import math;" + main +
                "T wrap<T>(T x){auto f=fn[x]()->T{return math.leaf::<T>(x);};return f();}",
                "E0301", ["wrap", "leaf"], "missing")

        # Also compare a project entry, including the unknown-name prose.
        entry = root / "main.c100"
        entry.write_text("module app;import math;" + wrap.replace("((leaf))", "math.leaf") +
                         "i32 main(){return wrap::<i32>(42);}")
        args = ("check", "--project", root, "--entry", "--json")
        reports = [json.loads(run(tool, *args, status=1)) for tool in (zero, cli)]
        assert reports[0] == reports[1], reports
        assert [r["code"] for r in reports[0]["diagnostics"]] == ["E0400", "E0400", "E0301"]

        # Retain the eight innermost applications. Consecutive identical
        # sites in a recursive expansion produce a single caller frame.
        chain = "".join(f"T f{i}<T>(T x){{return f{i+1}::<T>(x);}}" for i in range(9))
        compare(chain + "T f9<T>(T x){return missing;}i32 go(){return f0::<i32>(0);}",
                "E0301", [f"f{i}" for i in range(2, 10)], "missing")
        compare("void grow<T>(){grow::<Option<T>>();}void go(){grow::<u8>();}",
                "E0400", ["grow", "grow"], "grow::<Option<T>>()")

        # A caller argument failure, an unrelated closure and a loan
        # conflict from the separate ownership pass have no use notes.
        identity = "T id<T>(T x){return x;}"
        compare(identity + "i32 bad(){return id::<i32>(true);}", "E0400", [], "true")
        compare(identity + "i32 ok(){return id::<i32>(1);}"
                "i32 bad(){auto f=fn()->i32{return missing;};return f();}", "E0301", [], "missing")
        compare("T leaf<T>(T x){auto a=[x];auto s=view(a,0,1);a[0]=x;return s[0];}" +
                wrap + main, "E0500", [], "a[0]")
    print("Installed generic caller diagnostics matched grouped, lifted, nested and bounded cases")


def async_contexts(cli, zero):
    """The enclosing body determines task legality before operand lookup."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "main.c100"

        def compare(body, site=None, code="E0400"):
            src.write_text("module demo; /* λ */\r\n" + body)
            a, b = (json.loads(run(tool, "check", src, "--json", status=int(bool(site))))
                    for tool in (zero, cli))
            assert a == b, (body, a, b)
            if site:
                d = b["diagnostics"][0]
                assert d["code"] == code and Path(d["file"]).read_bytes()[d["start"]:d["end"]] == site.encode(), d

        task = "async T work<T>(T x){return x;}"
        for operand in ("work::<i32>(42)", "await work::<i32>(42)", "await missing()[0]",
                        "await lib.work()", "spawn unknown", "await !true", "await x?",
                        "cancelled()", "now_ticks(x)"):
            compare(task + "i32 f(){return " + operand + ";}", operand)
        for keyword in ("await", "spawn"):
            call = keyword + " work::<fn(i32)->i32>(f)"
            compare(task + "i32 f(i32 x){return x;}i32 run(){return " + call + ";}", call)
        compare("async i32 run(){scope {auto h=spawn run();auto j=spawn h;return await j;}}", "h")
        compare("async i32 run(){return await value();}i32 value(){return 42;}", "value()")
        compare("async i32 run(){scope {auto h=work();auto j=spawn h;return await j;}}"
                "async i32 work(){return 42;}")
        compare("type Task=async fn()->i32;i32 run(Task f){return f();}", "f()")
        compare("void f(){request_cancel(missing);}", "request_cancel(missing)")
        compare("i32 f(){scope {return 42;}}", "scope {return 42;}")
        compare("async i32 f(){return (fn()->i32{return await missing();})();}", "await missing()")
        compare("async i32 f(){return spawn missing();}", "spawn missing()")
        compare("async i32 f(){return await 42;}", "42")
        compare("T f<T>(T x){return await x;}i32 main(){return f::<i32>(42);}", "await x")
        compare("i32 f(){return await missing(1+);}", ")", "E0100")
        compare("async i32 f(){scope {return spawn missing();}}", "missing", "E0301")
        # Discovery must keep a failed application subordinate to
        # the enclosing task context, including a lifted or copied body.
        for op in ("spawn", "await"):
            for operand in ("missing::<i32>(5)", "x.foo::<i32>(5)", "other(missing::<i32>(5))"):
                prefix = op + " " + operand
                compare("i32 f(){return " + prefix + ";}", prefix)
        compare("async i32 f(){return spawn missing::<i32>(5);}", "spawn missing::<i32>(5)")
        compare("i32 f(){return await (missing)::<i32>(5);}", "await (missing)::<i32>(5)")
        compare("async i32 f(){return await x.foo::<i32>(5);}", "x.foo::<i32>(5)")
        compare("async i32 f(){scope {return spawn missing::<i32>(5);}}", "missing", "E0301")
        compare("async i32 f(){return (fn()->i32{return await missing::<i32>(5);})();}",
                "await missing::<i32>(5)")
        compare("T run<T>(T x){return await unknown::<T>(x);}i32 main(){return run::<i32>(42);}",
                "await unknown::<T>(x)")
        compare("i32 f(){return await missing::<i32>(5+);}", ")", "E0100")
        # Discovery sees neither local targets nor parameters. The body
        # checks the outer call first and retains copied-template frames.
        compare("async i32 run(i32 f){return await f::<i32>(5);}", "f::<i32>(5)")
        for op in ("await", "spawn"):
            compare("async i32 run(i32 f){scope{return " + op + " f::<i32>(5);}}", "f::<i32>(5)")
        compare("i32 run(){i32 f=1;return ((f))::<i32>(5);}", "f))::<i32>(5)")
        compare("i32 run(){i32 f=1;return (fn[f]()->i32{return f::<i32>(42);})();}", "f::<i32>(42)")
        compare("T run<T>(T x){return x::<T>(x);}i32 main(){return run::<i32>(42);}", "x::<T>(x)")
        compare("i32 run(){{i32 f=1;}return f::<i32>(5);}", "f", "E0301")
        compare("async i32 run(){return (fn()->i32{return await(missing::<i32>(5));})();}",
                "await", "E0301")
        compare("i32 await(i32 n){return n;}i32 run(){return await(missing::<i32>(5));}",
                "missing", "E0301")
        compare(task + "async i32 run(){scope{return spawn work::<i32>(5);}}", "spawn work::<i32>(5)")
        compare(task + "async i32 run(){return work::<i32>(5);}", "work::<i32>(5)")
        compare(task + "async i32 run(){scope{auto h=spawn work::<i32>(5);return h;}}", "h")
        compare(task + "async i32 run(){i32 h=work::<i32>(5);return h;}", "work::<i32>(5)")
        # Inferred task values have no spelling in a signature. The
        # destination's outer type determines the conversion message.
        work = "async i32 work(){return 5;}"
        for ty in ("Option<i32>", "Result<i32,bool>", "i32[2]"):
            prefix = work + "async " + ty + " run(){scope{"
            compare(prefix + "return work();}}", "work()")
            compare(prefix + "return spawn work();}}", "spawn work()")
            compare(prefix + "auto h=spawn work();return h;}}", "h")
        compare(work + "async i32 run(){return work()+1;}", "work()")
        compare(work + "async f32 run(){return 1+work();}", "work()")
        compare(work + "async i32 run(){scope{return spawn work()+1;}}", "spawn work()")
        compare(work + "async i32 run(){scope{auto h=spawn work();return h+1;}}", "h")
        # The outer numeric result constrains a whole arithmetic chain.
        # For comparisons a typed task instead sets its peer's type.
        for ty in ("i32", "u64", "f32"):
            compare(work + "async " + ty + " run(){return work()+1+2;}", "work()")
            compare(work + "async " + ty + " run(){return 1+work()*2;}", "work()")
            compare(work + "async " + ty + " run(){return work()+1+2<5;}", "1")
        for expr, site in (("work()==1", "1"), ("1==work()", "1"), ("work()<n", "n"),
                           ("work()+1.0", "1.0"), ("work()+1*n", "1*n"), ("work()+true", "true"),
                           ("work()+work()", "work()"), ("n+work()", "work()")):
            compare(work + "async bool run(i32 n){return " + expr + ";}", site)
        compare(work + "async bool run(){scope{auto h=spawn work();return h==h;}}", "h==h")
        compare(work + "async bool run(){scope{auto h=spawn work();return h==work();}}", "work()")
        compare(work + "async i32 run(){scope{auto h=spawn work();return (await h)+1+2;}}")
        row = "struct Row{i32 x;};type Item=Row;"
        compare(row + work + "async Item run(){return work();}", "work()")
        compare(row + work + "async Item run(){scope{return spawn work();}}", "spawn work()")
        compare(row + work + "async bool run(Item x){return work()==x;}", "x")
        compare(work + "async i32 run(){return (await work())+1;}")
        compare("async i32 f(){return await missing::<i32>(5);}", "missing", "E0301")

        library = src.with_name("lib.c100")
        library.write_text("module lib;async T hidden<T>(T x){return x;}")
        compare("import lib;i32 run(){return await lib.hidden::<i32>(5);}", "await lib.hidden::<i32>(5)")
        library.write_text("module lib;pub T run<T>(T x){return await unknown::<T>(x);}")
        compare("import lib;i32 main(){return lib.run::<i32>(42);}", "await unknown::<T>(x)")

        # A question mark on the operand precedes suspension. Preserve
        # the root of the operand across groups and subsequent suffixes.
        for operand, site in (("42?", "42?"), ("read_byte()?", "read_byte()?"),
                              ("((yield_now()))?", "yield_now()))?"), ("(x?)", "x?"),
                              ("(read_byte()?)", "read_byte()?"), ("spawn work()?", "spawn work()?"),
                              ("(unknown()? + 1)", "unknown()? + 1"), ("!x?", "!x?"),
                              ("x?[0]", "x?[0]"), ("missing::<i32>(42)?", "missing::<i32>(42)?")):
            compare("async i32 f(i32 x){return await " + operand + ";}", site)
        compare("async i32 f(){return await missing(1+)?;}", ")", "E0100")
        compare("async Option<u8> f(){auto n=(await read_byte())?;return Some(n);}")
        compare("i32 await(i32 x){return x;}i32 cancelled(){return 42;}i32 f(){return await(cancelled());}")


def mixed_intrinsic_errors(compare):
    """Compare literal ranges and nested call order with the independent checker."""
    base = "const f32 A=1.0;const f64 B=1.0;const i32 I=1;"
    for expr in ("abs(abs(-I))", "fma(1,abs(-I),0.5)", "fma(A,abs(-I),1.0)",
                 "fma(abs(-I),A,0.0)", "fma(abs(-I),B,0.0)"):
        compare(base + f"void f(){{f32 x={expr};}}", "I")
        compare(base + f"void f(){{f64 x={expr};}}", "A" if expr.startswith("fma(A,") else "I")
        compare(base + f"void f(){{#check(A=={expr});}}", "I")
    compare(base + "void f(){auto x=fma(A,abs(-I),1.0);}", "I")
    compare(base + "void f(){#check(fma(A,abs(-I),1.0)==A);}", "I")
    for expr in ("abs(-B)", "fma(1,2,B)"):
        compare(base + f"void f(){{#check(fma({expr},A,0.0)==A);}}", "A")
    compare(base + "Option<i32> f(){f64 x=abs(A+abs(B)+Some(true)?);return Some(1);}", "A")

    # An unhinted call checks its first typed operand before selecting
    # a width. A visible local declaration still shadows the intrinsic.
    for expr in ("abs(-I)", "fma(1,I,1)", "finite(false)"):
        compare(base + "void f(){auto v=" + expr + ";}", expr)
    compare(base + "void f(){f32 x=abs(-I);}", "I")
    compare(base + "void f(){auto a=(abs(1)*I)+abs(1.0);}", "I")
    compare(base + "void f(){auto a=fma(1,2,3)==I;}", "I")
    compare(base + "i32 abs(i32 n){return n;}i32 main(){return abs(I);}")

    # A later malformed operand can hide an earlier disagreement with
    # a destination or a typed peer. Keep the first scalar's exact span.
    for body, site in (
        ("void f(){f64 x=I*cast<f32>(I*A);}", "I"),
        ("void f(){auto x=abs(-1)+(I+A);}", "I"),
        ("void f(){auto x=A+fma(abs(0),B,(I+A));}", "B"),
        ("void f(){f32 x=abs(abs((I+-0.0)-cast<f64>(1)));}", "I"),
        ("void f(){f32 x=-(cast<i32>(A))+(A-B);}", "cast<i32>(A)"),
        ("void f(){#check(A==fma(A,I,I)*(B-I));}", "I"),
        ("void f(){#check(A==(fma(1,2,abs(-0.0))+B)*(A-cast<i32>(1)));}", "B"),
        ("void f(){f64 x=cast<f64>(A+(1.0e50*I));}", "I"),
        ("void f(){f64 x=(abs(-0)+A)*(B+I);}", "A"),
        ("const bool F=false&&(A==((A+I)*fma(A,A,A)));", "I"),
        ("const bool F=false&&(A==(A*fma(A,A,A)));", "fma(A,A,A)"),
        ("const bool F=false&&(A==(I*abs(missing)));", "I"),
    ):
        compare(base + body, site)
    compare(base + "const bool F=false&&(A==(I*abs(1+)));", ")", "E0100")
    compare(base + "void f(){f32 x=(abs(0.0)+A)*cast<f32>(B+1.0);"
            "i32 y=cast<i32>(f32_bits(abs(0.0)+A));}")

    # A cast's untyped integer input is checked before a mismatched
    # destination in a call, an array initializer or a comparison.
    for body in ("f32 g(f32 x){return x;}void f(){auto v=g((((cast<i32>(2147483648)/"
                 "(-0-2147483648))/abs(-(1)))*I));}",
                 "void f(){f32[2] a=[(cast<i32>(2147483648)-(cast<i32>(1.0e50)*I)),A];}",
                 "void f(){#check(A==(-1-(A+cast<i32>(2147483648))));}",
                 "void f(){f32 x=cast<u64>(2147483648);}", "void f(){f32 x=cast<i32>(1+2147483648);}",
                 "void f(){f32 x=cast<i32>(-(2147483648));}", "void f(){i32 x=cast<f32>(1+2147483648);}"):
        compare(base + body, "2147483648", "E0401")
    compare(base + "void f(){f32 x=cast<i32>(-2147483649);}", "-2147483649", "E0401")
    # Direct float literals and decimal peers must retain their precision.
    for expr in ("cast<f32>(2147483648)", "cast<f64>(-2147483649)"):
        compare(base + f"void f(){{i32 x={expr};}}", expr)
    compare(base + "void f(){f32 x=cast<i32>(0.0+2147483648);}", "cast<i32>(0.0+2147483648)")
    compare(base + "void f(){f32 x=cast<f32>(2147483648);f64 y=cast<f64>(-2147483649);"
            "f32 z=fma(A,abs(-1),1.0);#check(A==abs(fma(1,1,0)));}")


def numeric_contexts(cli, zero):
    """A destination refines a rejection without changing the checked program."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "main.c100"
        task = "async i32 work(){return 7;}"

        def compare(body, site=None, code="E0400", free=False):
            src.write_text("module demo; /* λ */\r\n" + body)
            args = ("check", src, "--json") + (("--freestanding",) if free else ())
            a, b = (json.loads(run(tool, *args, status=int(bool(site)))) for tool in (zero, cli))
            assert a == b, (body, a, b)
            if site:
                d, = b["diagnostics"]
                assert d["code"] == code and src.read_bytes()[d["start"]:d["end"]] == site.encode(), d

        mixed_intrinsic_errors(compare)
        # Resolve names and types on both sides. The constant evaluator
        # can skip a floating operation only after these checks succeed.
        decl = "type Real=f32;const Real X=1.0;const Real N=-X;const i32 I=1;const bool K="
        for expr, visited in (("1.0<=2", None), ("1<2.0", None), ("-1.0==N", None),
                              ("N+1.0<X", None), ("X-1.0<N", None), ("1.0/0.0>0.0", None),
                              ("cast<i32>(X)==1", "cast<i32>(X)"), ("cast<Real>(18446744073709551616)==X", None)):
            for skip in ("false&&", "true||"):
                compare(decl + skip + "(" + expr + ");")
            for take in ("true&&", "false||"):
                compare(decl + take + "(" + expr + ");", visited or expr)
        for op in ("false&&", "true||"):
            prefix = decl + op
            compare(prefix + "(missing<X);", "missing", "E0301")
            compare(prefix + "(1.0==I);", "1.0")
            compare(prefix + "(1.0%X==N);", "1.0%X")
            compare(prefix + "(cast<Real>(true)==N);", "cast<Real>(true)")
        for body, site in (("const Real Y=1.0-2.0;", "1.0-2.0"),
                           ("const Real Y=cast<Real>(1);", "cast<Real>(1)"),
                           ("const i32 Y=cast<i32>(1.0);", "cast<i32>(1.0)"),
                           ("i32 f(){return cast<bool>(missing);}", "cast<bool>(missing)")):
            compare("type Real=f32;" + body, site)
        compare("i32 f(){return cast<bool>(1+);}", ")", "E0100")
        for decl in ("const i32[2] a=[1,2];", "pub const fn(i32)->i32 value=id;"):
            compare(decl + "i32 id(i32 n){return n;}", decl)
        # A later argument cannot type an earlier unhinted constructor.
        # Report the constructor even through a cast or nested arithmetic.
        for expr, site in (("abs(Some(1)?)", "Some(1)"), ("fma(1,Some(2)?,x)", "Some(2)"),
                           ("finite(abs(None?))", "None"), ("cast<f32>(-Some(1)?)", "Some(1)"),
                           ("[Some(1)?,x]", "Some(1)"), ("abs(Some(1)?+1.0)", "Some(1)"),
                           ("fma(1,None?,0)==x", "None")):
            compare("Option<i32> f(){f32 x=1;auto a=" + expr + ";return Some(1);}", site)
        compare("i32 use(own i32* p,f32 x){free(p);return 0;}"
                "Option<i32> f(){auto y=use(alloc(1),abs(None?));return Some(y);}", "None?", "E0500")
        # Record obligations at the propagation edge. Later arguments,
        # stores and scope cleanup must not erase or reorder them.
        for body, site in (
                ("auto t=work();f32 a=abs(None?);auto n=await t;return Some(n);", "None?"),
                ("scope{auto t=spawn work();f32[1] a=[Some(1)?];auto n=await t;return Some(n);}", "Some(1)?"),
                ("auto x=alloc(1);auto t=work();f32 a=abs(None?);free(x);auto n=await t;return Some(n);", "None?"),
                ("auto t=work();auto x=alloc(1);f32 a=abs(None?);free(x);auto n=await t;return Some(n);", "None?")):
            compare("async i32 work(){return 42;}async Option<i32> f(){" + body + "}", site, "E0500")
        # Resolve the intrinsic's operands before its outer conversion.
        # A numeric destination that is not floating gives no width.
        floats = "const f32 A=1;const f64 B=1;"
        opt = floats + "Option<i32> g(){"
        for arg in ("Some(-2.0)?", "None?", "Some(1)?", "Some(A)?", "Some(B)?", "Some(true)?"):
            compare(opt + f"f64 v=abs(A+{arg});return Some(1);}}", "A")
        for item in ("B", "true"):
            compare(opt + f"i32 v=fma(A,Some({item})?,0.0);return Some(1);}}", item)
            compare(opt + f"i32 v=abs(A+Some({item})?);return Some(1);}}", item)
        for item in ("A", "true"):
            compare(opt + f"i32 v=fma(abs(1.0),Some({item})?,0.0);return Some(1);}}", item)
        for expr, site in (("fma(A,Ok(B)?,1.0)", "B"), ("abs(A+Ok(true)?)", "true"),
                           ("fma(A,Err(B)?,1.0)", "fma(A,Err(B)?,1.0)")):
            compare(floats + "Result<i32,f64> g(){i32 v=" + expr + ";return Ok(1);}", site)
        compare(opt + "f64 v=abs(A" + "+1.0"*120 + "+Some(true)?);return Some(1);}", "A")
        compare(opt + "i32 v=fma(A,abs(A+Some(B)?),A);return Some(1);}", "B")
        compare(opt + "i32 v=fma(A,Some(true)?,Some(B)?);return Some(1);}", "true")
        compare(opt + "f32 v=abs(cast<f64>(A));return Some(1);}", "cast<f64>(A)")
        # A void initializer must fail before any slot or store is
        # emitted, after resolving the expression and its own errors.
        for free in (True, False):
            compare("type V=void;type End=V;type F=fn()->End;V flush(){}i32 main(){F f=flush;f();return 42;}",
                    free=free)
            if not free:
                assert run(cli, "interpret", src) == b"42\n"
                assert b"target triple" in run(cli, "emit-llvm", src)
            for body, site in (("type P=V*;", "V*"), ("struct S{V x;};", "V x;"),
                               ("type F=fn(V x)->i32;", "V x"), ("type A=V[1];", "V[1]")):
                compare("type V=void;" + body + "i32 main(){return 42;}", site, free=free)
            compare("type V=void;V main(){}", "V main(){}", free=free)
            for ty in ("void", "const V"):
                for rhs, site, code in (
                        ("(flush())", "flush()", "E0400"), ("1", "1", "E0400"),
                        ("missing()", "missing", "E0301"), ("2147483648", "2147483648", "E0401"),
                        ("-2147483649", "-2147483649", "E0401"), ("-2147483648", "-2147483648", "E0400"),
                        ("1+2147483648", "2147483648", "E0401"), ("-2147483649+1", "-2147483649", "E0401"),
                        ("Row{n:1}", "Row{n:1}", "E0400"),
                        ("[1,2]", "[1,2]", "E0400"), ("Some(1)", "Some(1)", "E0400")):
                    compare("struct Row{i32 n;};type V=void;void flush(){}i32 main(){" +
                            ty + " value=" + rhs + ";return 1;}",
                            site, code, free)
        # Reject decimal magnitudes beyond u64 before applying a
        # destination limit. Preserve the sign and the entire array type.
        for free in (True, False):
            compare("u64 f(){return 18446744073709551615;}i32 main(){return 0;}", free=free)
            compare("i64 f(){return -9223372036854775808;}i32 main(){return 0;}", free=free)
            compare("i32 f(){return 2147483648;}", "2147483648", "E0401", free)
            for digits in ("18446744073709551616", "00018446744073709551616", "9"*40):
                compare(f"u64 f(){{return {digits};}}", digits, "E0401", free)
                compare(f"i64 f(){{return -{digits};}}", "-"+digits, "E0401", free)
                compare(f"type A=u8[{digits}];", f"u8[{digits}]", "E0401", free)
        compare("const u64 K=18446744073709551616;", "18446744073709551616", "E0401")
        compare("void f(){u8[1] a=[1];auto k=a[18446744073709551616];}", "18446744073709551616", "E0401")
        for ty in ("i32", "u64", "f32"):
            sig = f"{ty} take({ty} x){{return x;}}"
            run_body = task + sig + "async " + ty + " run(){"
            compare(run_body + "return take(((work()+1)));}", "work()")
            compare(run_body + "return take(1+(work()*2));}", "work()")
            compare(run_body + "return take(work()+1)==2;}", "work()")
            compare(run_body + "return take((work()+1)==2);}", "1")
            compare(run_body + ty + " x=-(work()+1);return x;}", "work()")
            compare(run_body + ty + " x=1;x=work()+1;return x;}", "work()")
            compare(run_body + "return take(false+(work()+1));}", "false")
        for body in (
                "u64 g(i32 n,u64 x){return x;}async u64 run(){return g(1,work()+1);}",
                "async u64 g(u64 x){return x;}async u64 run(){return await g(work()+1);}",
                "T id<T>(T x){return x;}async u64 run(){return id::<u64>(id::<i32>(work()+1));}",
                "type F=fn(u64)->u64;async u64 run(F f){return f(work()+1);}",
                "struct R{u64 n;};async u64 run(){R r=R{n:work()+1};return r.n;}",
                "async u64 run(){u64[2] x=[1,work()+1];return x[1];}",
                "async u64 run(){u64[2] x=[1,2];x[0]=work()+1;return x[0];}",
                "async Option<u64> run(){return ((Some))(work()+1);}",
                "async Result<i32,u64> run(){return Err(work()+1);}",
                "async Result<i32,Option<u64>> run(){return Err(Some(work()+1));}",
                "async Result<u64,i32> run(){return Ok((Ok(work()+1))?);}",
                "async Result<i32,u64> run(){return Ok(Err(work()+1)?);}",
                "u64 g(Result<i32,u64> x){return 1;}async u64 run(){return g(Err(work()+1));}"):
            compare(task + body, "work()")
        compare(task + "async u64 run(){scope{auto h=spawn work();u64 x=h+1;return x;}}", "h")
        compare(task + "async i32 run(){auto x=work()+1;return 0;}", "1")
        compare(task + "async u64 run(){return cast<u64>(work()+1);}", "1")
        compare(task + "async Result<i32,u64> run(){return Some(work()+1);}", "Some")
        compare(task + "async Option<u64> run(){return Some(work()+1,2);}", "Some(work()+1,2)")
        compare(task + "async Option<u64> run(){return Some(work()+);}", ")", "E0100")
        compare(task + "async Result<i32,u64> run(){return Ok((await work())+1);}")
        compare(task + "async i32 run(){scope{auto h=spawn work();i32 x=(await h)+1;return x;}}")
        for free in (False, True):
            compare("i32 main(){u64 x=1+true;return 0;}", "true", free=free)
            compare("Result<u64,i32> f(){return Err(1+true);}i32 main(){return 0;}", "true", free=free)
            compare("u64 f(u64 x){return x;}i32 main(){auto y=f((1+2));return 0;}", free=free)


def async_templates(cli, zero):
    """Parse unused async bodies without enabling tasks or certifying them."""
    from test_seed_generics import UNUSED_ASYNC

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "demo.c100"

        def compare(body, codes=(), flags=()):
            src.write_text("module demo; /* λ */\r\n" + body + "i32 main(){return 42;}")
            a, b = (json.loads(run(tool, "check", src, "--root", root, *flags, "--json",
                                   status=int(bool(codes)))) for tool in (zero, cli))
            assert a == b, (body, a, b)
            assert tuple(d["code"] for d in b["diagnostics"]) == codes, (body, b)

        prefix = "pub async T work<T>(T x)"
        dormant = prefix + "{scope {auto job=spawn missing(x);return await job;}}"
        broken = prefix + "{return await();}"
        entry = "async i32 answer(){return await work::<i32>(42);}"
        for flags in ((), ("--freestanding", "--target", "x86_64-pc-linux-gnu"),
                      ("--freestanding", "--target", "aarch64-linux-gnu")):
            compare(dormant, flags=flags)
            compare(broken, ("E0100",), flags)
            if flags:
                compare(prefix + "{return x;}" + entry, ("E0600",), flags)
        compare(prefix + "{return missing;}" + entry, ("E0301", "E0400"))
        compare(prefix.replace("T x", "T* x") + "{return *x;}" + entry, ("E0500", "E0400"))
        compare(prefix + "{await yield_now();return x;}" + entry)
        assert run(zero, "run", src, "--async", "answer", "--print-result") == run(
            cli, "eval", src, "answer") == b"42\n"

        # Brackets and parentheses are ambiguous only within async
        # bodies. Synchronous lambdas, contracts and siblings retain
        # their own grammar, even during a diagnostic retry.
        compare(prefix + " #requires(await()){return (fn(T n)->T{return spawn(n,n);})(x);}")
        compare(prefix + "{return await [x,x];}T next<T>(T x){return await();}")
        compare("type async=i32;async spawn<T>(T x){return await(x,x);}")
        compare(prefix + "{auto f=fn()->T{return await();};return await();}", ("E0100",))
        compare("pub #effects(alloc) async T walk<T>(T x){return await [x,x];}"
                "i32 bad(){return missing;}", ("E0301",))
        compare(broken + "i32 bad(){return unknown;}", ("E0100",))
        malformed = broken + "async T other<T>(T x){return spawn(x,x);}"
        compare(malformed, ("E0100", "E0100"))
        dependency = root / "library.c100"
        dependency.write_text("module library;" + malformed)
        compare("import library;", ("E0100", "E0100"))

        src.write_text(UNUSED_ASYNC)
        checked = json.loads(run(cli, "index", src, "--bindings"))
        reference = json.loads(run(zero, "index", src))
        assert checked["templates"] == reference["templates"]
        template, = checked["templates"]
        assert template["kind"] == "async" and template["verification"] == "unknown"
        assert [row["id"] for row in checked["api"]] == ["pending.main"]


def callback_syntax(cli, zero):
    """Callback results are base types. Diagnose against the enclosing grammar."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "main.c100"

        def compare(marked, *messages):
            parts = ("module demo; /* λ */\r\n" + marked).split("|")
            assert len(parts) == 2 * len(messages) + 1
            src.write_text("".join(parts))
            reports = [json.loads(run(tool, "check", src, "--json", "--root", root,
                                      status=int(bool(messages)))) for tool in (zero, cli)]
            assert reports[0] == reports[1], (marked, reports)
            issues = reports[0]["diagnostics"]
            assert len(issues) == len(messages), (marked, issues)
            start = len(parts[0].encode())
            for i, (issue, message) in enumerate(zip(issues, messages)):
                end = start + len(parts[i*2+1].encode())
                assert (issue["code"], issue["start"], issue["end"], issue["message"]) == (
                    "E0100", start, end, message), (marked, issue)
                start = end + len(parts[i*2+2].encode())

        for spelling in ("fn", "fn_ref", "async fn"):
            compare("void f(" + spelling + "(void |mut|)->i32 h){}", "Expected ')'")
            compare("struct R{" + spelling + "(void |123|)->i32 op;};", "Expected ')'")
        name = "Expected identifier"
        for result in ("|fn|(i32)->i32", "fn_ref|(|i32)->i32", "async |fn|(i32)->i32"):
            cb = "fn(i32)->" + result
            compare("void f(" + cb + " x){}", name)
            compare("struct R{" + cb + " field;};", name)
            compare(cb + " f<T>(){return missing;}", name)
            compare("void f<T>(" + cb + " x){}void g(" + cb + " x){f::<i32>(x);}", name, name)
            compare("void f(){auto g=fn(" + cb + " x)->i32{return 1;};}", name)
            compare("import absent; void f(" + cb + " x){}", name)
            raw = result.startswith("|fn|")
            compare("type A=" + cb + ";", name if raw else "Expected ';'")
            compare("void f(fn(" + cb + ")->i32 x){}", name if raw else "Expected ')'")
            compare("void f(Option<" + cb + "> x){}", name if raw else "Expected '>'")
            compare("void f<T>(){}void g(){f::<" + cb + ">();}", name if raw else "Expected '>'")
        compare("void f(){auto g=fn(i32|)|->fn_ref(i32)->i32{return missing;};}", name)
        compare("void f<T>(){fn(T|)|->T[2] x=missing;}", name)
        compare("void f<T>(){fn_ref(T)|->|T[2] x=missing;}", "Expected ';'")
        compare("void f<T>(){}void g(){f::<fn(i32)->i32|[|2]>();}", "Expected '>'")
        compare("slice<|fn|(T)->T> f<T>(){return missing;}", name)
        compare("void f<T>(){}void g(){f::<slice<fn_ref|(|i32)->i32>>();}", "Expected '>'")
        for alias in ("async", "fn_ref"):
            compare("type " + alias + "=i32;type A=fn(i32)->" + alias + ";")
            compare("type " + alias + "=i32;struct R{fn(i32)->" + alias + " f;};")
        compare("type Step=fn(i32)->i32;type Pick=fn(bool)->Step;void f(Pick p){}")
        compare("void f(){auto pair=fn(i32 n)->i32[2]{return [n,n];};}")

        # Force incremental lexing. An arrow can survive in the reused
        # prefix or appear only in changed tokens. Neither failed edit
        # may disturb the callable result of the previous generation.
        prefix = "module demo; /*" + "x" * 17000 + "*/ "
        main = "i32 main(){return 42;}"
        stream = cli.with_name("c100-ir")
        good = "void f(fn(i32)->" + " " * 24 + "i32 x){}"
        for old in (good, "void f(i32 x){}"):
            src.write_text(prefix + old + main)
            with subprocess.Popen([stream, "--live", src], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, env={"PATH": ""}) as child:
                try:
                    assert json.loads(child.stdout.readline())["ok"]
                    edit = prefix + "void f(fn(void n,i32 n)->i32 x){}" + main
                    src.write_text(edit)
                    child.stdin.write("reload 1\n")
                    child.stdin.flush()
                    rejected = json.loads(child.stdout.readline())
                    assert not rejected["ok"] and rejected["revision"] == 1, rejected
                    issue, = rejected["diagnostics"]
                    assert issue["code"] == "E0302" and edit[issue["start"]:issue["end"]] == "i32 n", rejected
                    edit = prefix + good.replace("i32 x", "fn_ref(i32)->i32 x") + main
                    src.write_text(edit)
                    start = edit.index("fn_ref") + len("fn_ref")
                    out, _ = child.communicate("reload 1\ncall main\nquit\n", timeout=10)
                    failed, called = map(json.loads, out.splitlines())
                    assert child.returncode == 0 and not failed["ok"] and failed["revision"] == 1
                    issue, = failed["diagnostics"]
                    assert (issue["code"], issue["start"], issue["end"]) == (
                        "E0100", start, start + 1), failed
                    assert called["ok"] and called["revision"] == 1 and called["value"] == 42
                finally:
                    if child.poll() is None:
                        child.kill()


def layout_cycles(cli, zero):
    """Retain the declaration that closes the first source-level cycle."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "main.c100"
        dep = root / "dep.c100"
        p = "type P=own F*;"
        f = "type F=fn()->P;"
        for body, site in (
                (p + f, p), (f + p, f),
                ("pub " + p + "pub " + f, "pub " + p),
                ("type H=fn(P)->i32;" + p + f, p),
                ("type H=fn(F)->i32;" + p + f, f),
                (p + "type F=fn(F)->P;", p),
                (p + "type F=fn(P)->F;", "type F=fn(P)->F;"),
                ("type P=F[2];type F=fn(P)->void;", "type P=F[2];"),
                ("type P=Option<F>;type F=fn(P)->void;", "type P=Option<F>;"),
                ("type P=own R*;" + f + "struct R{F f;};", "type P=own R*;"),
                ("type L=u8[16385];type A=Result<L,R>[2];struct R{A table;};", "type A=Result<L,R>[2];"),
                ("type L=u8[16385];type A=Result<L,R>[2];struct R{Q q;};struct Q{A table;};",
                 "type A=Result<L,R>[2];"),
                ("type Op=fn(U)->i32;type U=Option<Op>[2];", "type Op=fn(U)->i32;"),
                ("type Op=fn()->U;type U=Option<Op>[2];", "type Op=fn()->U;"),
                ("type A=Option<Option<R>[1]>[2];struct R{A a;};", "type A=Option<Option<R>[1]>[2];"),
                ("struct R{Option<Option<T>[1]>[2] x;};struct T{Option<Option<R>[2]>[1] y;};",
                 "struct R{Option<Option<T>[1]>[2] x;};"),
                ("type A=Option<R>[2];struct R{A a;};", "type A=Option<R>[2];"),
                ("struct R{A a;};type A=Option<R>[2];", "struct R{A a;};"),
                ("struct R{Option<T>[2] x;};struct T{Option<R>[1] y;};", "struct R{Option<T>[2] x;};"),
                ("type P=R;struct R{P self;};", "type P=R;")):
            for imported in (True, False):
                src.write_text("module demo; /* λ */\r\n" + ("import dep;" if imported else body))
                dep.write_text("module dep; /* λ */\r\n" + body)
                a, b = (json.loads(run(tool, "check", src, "--root", root, "--json", status=1))
                        for tool in (zero, cli))
                assert a == b, (body, a, b)
                error = b["diagnostics"][0]
                assert error["code"] == "E0400", (body, error)
                raw = (dep if imported else src).read_bytes()
                assert raw[error["start"]:error["end"]] == site.encode(), (body, error)
        dep.write_text("module dep;pub type P=own i32*;")
        src.write_text("module demo;import dep;type P=dep.P;type F=fn()->P;")
        for tool in (zero, cli):
            assert json.loads(run(tool, "check", src, "--root", root, "--json"))["ok"]


def inline_results(cli, zero):
    """Bind concrete callback results in their declaration's scope."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "main.c100"

        def compare(body, code=None, site=None, frames=()):
            src.write_text("module demo; /* λ */\r\n" + body)
            a, b = (json.loads(run(tool, "check", src, "--root", root, "--json", status=int(bool(code))))
                    for tool in (zero, cli))
            assert a == b, (body, a, b)
            if code:
                error, *notes = b["diagnostics"]
                assert error["code"] == code, (body, error)
                assert src.read_bytes()[error["start"]:error["end"]] == site.encode(), (body, error)
                assert [note["message"] for note in notes] == [
                    f"While specializing '{name}'" for name in frames], (body, notes)

        plain = "fn(T)->T pass<T>(fn(T)->T f){return f;}"
        step = "i32 step(i32 x){return x+1;}"
        call = "i32 main(){return pass::<i32>(step)(41);}"
        compare(plain + step + call)
        compare(plain.replace("return f;", "return missing;"))
        compare(plain.replace("return f;", "return f+;"), "E0100", ";")
        compare("fn(i32)->i32[2] list(){return [step,step];}" + step, "E0100", "[")
        compare(plain.replace("fn(", "fn_ref(", 1) + step + call,
                "E0500", plain.replace("fn(", "fn_ref(", 1), ("pass",))
        capture = "fn[n](i32 x)->i32{return x+n;}"
        compare(plain + call.replace("return", "i32 n=1;return").replace("step", capture), "E0400", capture)
        stronger = plain.replace(" pass", " #pure pass")
        compare(stronger + step + call, "E0400", "f", ("pass",))
        outer = "fn(T)->T forward<T>(fn(T)->T f){return pass::<T>(f);}"
        compare(stronger + outer + step + call.replace("pass", "forward"), "E0400", "f", ("pass", "forward"))
        impure = "i32 step(i32 x){auto p=alloc(x);free(p);return x;}"
        compare(stronger.replace(" f)", " #pure f)") + impure + call, "E0600", "step")
        guarded = "fn(T n)->T #requires(n>1) pass<T>(fn(T n)->T #requires(n>0) f){return f;}"
        compare(guarded + step.replace("{", " #requires(x>0){") + call, "E0400", "f", ("pass",))
        compare(guarded.replace(">1", ">missing").replace(">0", ">missing") + step + call,
                "E0301", "missing", ("pass",))
        apply = "i32 apply(fn(i32 x)->i32 #requires(x>limit) f){return f(42);}"
        compare(apply + "const i32 limit=0;")
        compare(apply + "const i32 limit=0;const i32 x=0;", "E0302", "i32 x")
        compare("async fn(i32)->i32 relay(fn(i32)->i32 f){return f;}" + step +
                "async i32 go(){auto f=await relay(step);return f(41);}")
        assert run(zero, "run", src, "--async", "go", "--print-result") == run(
            cli, "eval", src, "go") == b"42\n"

        # Lambda prototypes keep the visible type scope, without
        # importing the caller's locals or relaxing ownership checks.
        thin = "fn(i32)->i32"
        for name in ("async", "fn_ref", "Maybe"):
            for literal in ("fn(fn(i32)->A op)->i32{return op(41);}",
                            "fn()->fn(i32)->A{return step;}"):
                body = step + "void f(){auto g=" + literal.replace("A", name) + ";}"
                compare(body, "E0301", name)
                compare("type " + name + "=i32;" + body)
        compare("void f(){auto g=fn(fn(i32)->Missing op)->fn(i32)->Other{return op;};}",
                "E0301", "Other")
        result = "fn(Unknown op)->fn_ref(i32)->i32{return op;}"
        compare("void f(){auto g=" + result + ";}", "E0500", result)
        result = "fn()->fn_ref(i32)->i32{return step;}"
        compare(step + "void f(){auto g=" + result + ";}", "E0500", result)
        capture = "fn[n](i32 x)->i32{return x+n;}"
        invoke = ("i32 main(){i32 n=1;auto use=fn(" + thin +
                  " op)->i32{return op(41);};return use(TARGET);}")
        compare(invoke.replace("TARGET", capture), "E0400", capture)
        compare(step + invoke.replace(thin, "fn_ref(i32)->i32").replace("TARGET", "step"),
                "E0400", "step")
        compare(invoke.replace(thin, "fn_ref(i32)->i32").replace("TARGET", "1"), "E0400", "1")
        compare(impure + invoke.replace(thin, thin + " #pure").replace("TARGET", "step"),
                "E0600", "step")
        compare(step + invoke.replace(thin, "fn(i32 a)->i32 #requires(a>0)").replace("TARGET", "step"),
                "E0400", "step")
        compare(step + invoke.replace(thin, "fn(i32 a)->i32 #requires(a>n)").replace("TARGET", "step"),
                "E0301", "n")
        compare(step + "i32 main(){auto f=fn(fn_ref(i32)->i32 a)->i32{"
                "auto g=fn[a]()->i32{return a(41);};return g();};"
                "auto op=step;return f(borrow_fn(op));}", "E0500", "a")
        compare("void f(){auto g=fn(async fn(i32* x)->i32 a)->i32{return 1;};}",
                "E0500", "i32* x")
        compare("void f(){auto g=fn(fn(i32 x,i32 x)->i32 a)->i32{return 1;};}",
                "E0302", "i32 x")
        loan = step + invoke.replace("TARGET", "step").replace(
            "return op(41);", "auto p=&op;return (*p)(41);")
        compare(loan)
        compare(loan.replace("&op;", "&op;op=step;"), "E0500", "op")

        # The caller's private type survives specialization. A same-named
        # constant in the caller cannot change the provider's guards.
        (root / "provider.c100").write_text("module provider;pub " + plain)
        (root / "guard.c100").write_text("module guard;const i32 limit=1;pub " +
            guarded.replace(">1", ">limit").replace(">0", ">limit") + "pub " +
            step.replace("{", " #requires(x>limit){"))
        compare("import provider;import guard;const i32 limit=150;struct Secret{i32 n;};"
                "Secret inc(Secret s){s.n=s.n+1;return s;}"
                "i32 main(){auto v=provider.pass::<Secret>(inc)(Secret{n:40});"
                "return guard.pass::<i32>(guard.step)(v.n);}")
        assert run(zero, "run", src, "--root", root, "--print-result") == run(
            cli, "eval", src, "main", "--root", root) == b"42\n"


def inline_fields(cli, zero):
    """Inline record signatures have the same layout and scope checks as aliases."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "main.c100"

        def compare(body, code=None):
            src.write_text("module demo; /* λ */\r\n" + body)
            a, b = (json.loads(run(tool, "check", src, "--root", root, "--json", status=int(bool(code))))
                    for tool in (zero, cli))
            assert a == b, (body, a, b)
            if code:
                d, = b["diagnostics"]
                assert d["code"] == code, (body, d)
                return d

        def reject(body, code, site):
            d = compare(body, code)
            assert src.read_bytes()[d["start"]:d["end"]] == site.encode(), (body, d)

        plain = "struct R{fn(i32)->i32 f;};"
        pure = "struct R{fn(i32)->i32 #pure f;};"
        inc = "i32 inc(i32 n){return n+1;}"
        effect = "i32 effect(i32 n){auto p=alloc(n);i32 v=*p;free(p);return v;}"
        call = "i32 main(){R r=R{f:inc};return r.f(41);}"
        compare(pure + inc + call)
        compare(plain + inc + "i32 main(){R r=R{f:inc};auto p=&r.f;return (*p)(41);}")
        compare("struct R{fn(fn(i32)->i32)->i32 apply;};" + inc +
                "i32 route(fn(i32)->i32 f){return f(41);}i32 main(){R r=R{apply:route};return r.apply(inc);}")
        compare("struct R{async fn(i32)->i32 f;};async " + inc +
                "async i32 go(){R r=R{f:inc};return await r.f(41);}")
        for body, code, site in (
                (pure + effect + call.replace(":inc", ":effect"), "E0600", "effect"),
                (pure + inc + effect + call.replace("return r.f", "r.f=effect;return r.f"), "E0600", "effect"),
                (plain + inc + "struct Trusted{fn(i32)->i32 #pure f;};"
                 "void test(){auto r=R{f:inc};auto t=Trusted{f:r.f};}", "E0400", "r.f"),
                (plain + "async " + inc + call, "E0400", "inc"),
                ("struct R{async fn(i32)->i32 f;};" + inc + call, "E0400", "inc"),
                ("struct R{async fn(i32*)->i32 f;};", "E0500", "i32*"),
                (plain + inc + "void test(){auto r=R{f:inc};i32 z=1;r.f=fn[z](i32 n)->i32{return n+z;};}",
                 "E0400", "fn[z](i32 n)->i32{return n+z;}"),
                (plain + "void test(fn_ref(i32)->i32 f){auto r=R{f:f};}", "E0400", "f"),
                ("struct R{fn_ref(i32 n)->i32 f;};", "E0500", "fn_ref(i32 n)->i32 f;"),
                (plain + inc + "void test(){auto r=R{f:inc};auto a=&r.f;r.f=inc;auto n=(*a)(41);}", "E0500", "r.f"),
                ("struct R{fn(mut i32*,i32*)->i32 f;};i32 test(R r){i32 a=0;return r.f(&mut a,&a);}", "E0500", "a"),
                ("struct R{fn(own i32*)->void release;};void drop(own i32* x){free(x);}"
                 "i32 main(){R r=R{release:drop};auto p=alloc(1);r.release(move p);return *p;}", "E0500", "p"),
                ("struct R{fn(i32 x)->i32 #requires(x>0) f;};i32 guard(i32 m) #requires(m>1){return m;}"
                 "void bad(){auto r=R{f:guard};}", "E0400", "guard"),
                ("struct R{fn(i32 x,i32 x)->i32 f;};", "E0302", "i32 x")):
            reject(body, code, site)
        for arg in ("R", "R*", "R[1]", "Option<R>", "fn(R)->i32"):
            cycle = f"struct R{{fn({arg})->i32 f;}};"
            reject(cycle, "E0400", cycle)

        # Each record and callback contributes one level to the layout
        # walk. One more pair must be refused in either declaration order.
        chain = ["struct R0{fn(i32)->i32 f;};"] + [
            f"struct R{i}{{fn(R{i-1})->i32 f;}};" for i in range(1, 17)]
        for count in (16, 17):
            for order in (chain[:count], reversed(chain[:count])):
                src.write_text("module levels;" + "".join(order))
                assert json.loads(run(zero, "check", src, "--json"))["ok"]
                report = json.loads(run(cli, "check", src, "--json", status=int(count > 16)))
                if count > 16:
                    assert report["diagnostics"][0]["code"] == "E0200", report
                else:
                    assert report["ok"]
        # A one-word thin field still charges the full callback input.
        # Keep the old 4,096-cell boundary as positive coverage as well.
        for size in (1365, 1366, 2730, 2731, 5461, 5462, 10922, 10923, 21845, 21846):
            signature = f"struct R{{fn(S[{size}])->i32 f;}};"
            row = "struct S{u8 a;u8 b;bool c;};"
            cells = size * 3
            for order in (signature + row, row + signature):
                src.write_text("module slots;" + order)
                assert json.loads(run(zero, "check", src, "--json"))["ok"]
                report = json.loads(run(cli, "check", src, "--json", status=int(cells > 65536)))
                if cells > 65536:
                    d, = report["diagnostics"]
                    assert d["code"] == "E0200" and d["resource"] == "cells-per-array", d
                    assert (d["requested"], d["limit"]) == (cells, 65536), d
                else:
                    assert report["ok"]

        # Do not evaluate predicates during layout. Bind every signature
        # in the declaring module after its globals, including later names.
        guarded = "struct R{fn(i32 x)->i32 #requires(x>bound) f;};"
        for declaration in ("const i32 bound=42;", "i32 bound(){return 42;}"):
            for template in ("", "T id<T>(T x){return x;}"):
                for text in (declaration + guarded, guarded + declaration):
                    if declaration.startswith("const"):
                        compare(template + text)
                    reject(template + text.replace("i32 x)", "i32 bound)"), "E0302", "i32 bound")
        for field in ("fn(fn(i32 n)->i32 #requires(n>limit))->i32",
                      "Option<fn(i32 n)->i32 #requires(n>limit)>"):
            declaration = f"struct R{{{field} f;}};const i32 limit=0;"
            compare(declaration)
            reject(declaration.replace("n>limit", "n>missing"), "E0301", "missing")

        leaf = root / "leaf.c100"
        (root / "mid.c100").write_text("module mid;import leaf;pub i32 run(){return leaf.make().f(41);}")
        entry = "import mid;const i32 bound=100;i32 main(){return mid.run();}"
        library = ("module leaf; /* λ */\r\npub " + guarded + "const i32 bound=0;"
                   "i32 inc(i32 n) #requires(n>bound){return n+1;}pub R make(){return R{f:inc};}")
        leaf.write_text(library)
        compare(entry)
        leaf.write_text(library.replace("x>bound", "x>missing"))
        error = compare(entry, "E0301")
        assert Path(error["file"]) == leaf
        assert leaf.read_bytes()[error["start"]:error["end"]] == b"missing", error

        # The consumer's record can force the first resolution of a tagged
        # alias from another module. Never bind private names in the consumer.
        (root / "mid.c100").write_text("module mid;import leaf;pub type Item=leaf.Handler;")
        outer = "import mid;struct R{mid.Item f;};const i32 outer=1;i32 main(){return 0;}"
        for wrapper in ("Option", "Result"):
            payload = "fn(i32 a)->i32 #requires(a>local)"
            if wrapper == "Result":
                payload = "i32," + payload
            library = f"module leaf; /* λ */ pub type Handler={wrapper}<{payload}>;const i32 local=0;"
            leaf.write_text(library)
            compare(outer)
            leaf.write_text(library.replace("a>local", "a>outer"))
            error = compare(outer, "E0301")
            assert Path(error["file"]) == leaf and leaf.read_bytes()[error["start"]:error["end"]] == b"outer"


def grouped_intrinsics(cli, zero):
    """Grouping only the callee must not change loans, owner consumption or effects."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "grouped.c100"

        def compare(body, code=None, token=None, *, flags=()):
            src.write_text("module demo; /* λ */\r\n" + body)
            expected, actual = [json.loads(run(cc, "check", src, "--json", *flags, status=int(bool(code))))
                                for cc in (zero, cli)]
            assert actual == expected, (body, actual, expected)
            if code:
                diagnostic, = actual["diagnostics"]
                assert diagnostic["code"] == code, (body, diagnostic)
                span = src.read_bytes()[diagnostic["start"]:diagnostic["end"]]
                assert span == token.encode(), (body, diagnostic)

        # C99 reserves the names for ordinary bindings and permits the
        # same spellings in a record's independent field namespace.
        for name in ("view", "view_mut", "alloc", "free"):
            fn = f"i32 {name}(i32 x){{return x;}}"
            compare(fn + f"i32 f(){{return ({name})(1);}}", "E0302", fn)
            compare(f"void f(i32 {name}){{}}", "E0302", "i32 " + name)
            compare(f"void f(){{i32 {name}=1;}}", "E0302", "i32 " + name + "=1;")
            compare(f"const i32 {name}=1;", "E0302", f"const i32 {name}=1;")
            compare(f"void f(){{auto g={name};}}", "E0301", name)
            compare(f"struct R{{i32 {name};}};i32 f(R x){{return x.{name};}}")
            compare(f"enum E{{{name}}};E pick(){{return (E).{name};}}")
            compare(f"enum E{{A}};E pick(){{return E.{name};}}", "E0301", "E." + name)
            compare(f"enum E{{{name},{name}}};", "E0302", name)
            compare(f"struct R{{i32 {name};u8 {name};}};", "E0302", f"u8 {name};")
            for declaration in (f"type {name}=i32;", f"enum {name}{{A}};", f"struct {name}{{i32 x;}};",
                                f"#extern_c i32 {name}(i32 n);"):
                compare(declaration, "E0302", declaration)
            region = f"arena {name}{{auto p=alloc({name},42);return *p;}}"
            compare("i32 main(){" + region + "}", "E0302", region)
            compare(f"i32 main(){{auto f=fn(i32 {name})->i32{{return 42;}};return f(0);}}",
                    "E0302", "i32 " + name)
            # A signature without a contract merely labels the parameter.
            # A contract would bind it in the expression namespace.
            compare(f"type F=fn(i32 {name},i32 m)->i32;")
            compare(f"i32 apply(fn(i32 {name})->i32 f){{return f(42);}}")
            compare(f"type F=fn(i32 {name},u8 {name})->i32;", "E0302", "u8 " + name)
            for clause in ("#requires(m>0)", "#ensures(result>0)"):
                compare(f"type F=fn(i32 {name},i32 m)->i32 {clause};", "E0302", "i32 " + name)

        # A reserved spelling must not truncate the API's error list.
        src.write_text("module sample;pub enum E{A,view,alloc,free,view_mut};"
                       "pub Result<i32,E> parse(bool b){if(b){return Ok(42);}return Err(E.view);}")
        expected, actual = [json.loads(run(cc, "index", src, *flags))["api"]
                            for cc, flags in ((zero, ()), (cli, ("--bindings",)))]
        assert expected == actual and len(actual[0]["errors"]) == 5, (expected, actual)

        # Grouping a heap or arena call keeps the destination row's
        # constructor context. An inferred owner still needs a typed peer.
        row = "type Row=Option<i32>[2];"
        for alloc in ("alloc", "(alloc)", "((alloc))"):
            create = row + "void f(){own Row* p=" + alloc + "([None,Some(42)]);free(p);}"
            compare(create)
            compare(create.replace("own Row*", "auto"), "E0400", "None")
            compare(create.replace("Some(42)", "Ok(42)"), "E0400", "Ok")
            compare(create.replace("Some(42)", "Some(false)"), "E0400", "false")
            compare(create.replace("free(p);", "free(p);auto a=*p;"), "E0500", "p")
            compare(row + "void f(){arena r{mut Row* p=" + alloc + "((r),[None,Some(1)]);}}")
        prefix = "i32 main(){i32[2] a=[41,1];"
        for body in (
                "auto p=(view)(a,0,2);return p[0]+p[1];",
                "((view_mut))(a,0,2)[0]=42;return a[0];",
                "auto p=(view_mut)(a,0,2);auto q=(((view))(p,0,2));return q[0];",
                "auto p=(view_mut)(a,0,2);auto q=((view_mut))(p,0,2);q[0]=42;return p[0];",
                "auto p=&mut (view_mut)(a,0,2)[0];*p=42;return a[0];",
                "auto p=(((alloc))(42));i32 n=*p;((free))(p);return n;",
                "(free)((alloc)(42));return 42;",
                "arena s{auto p=(alloc)(s,42);return *p;}",
                "arena s{auto p=((alloc))(((s)),42);return *p;}"):
            compare(prefix + body + "}")
        for body, token in (
                ("auto p=(view)(a,0,2);a[0]=1;return p[0];", "a[0]"),
                ("auto p=(view_mut)(a,0,2);auto q=(view)(p,0,2);p[0]=1;return q[0];", "p[0]"),
                ("auto p=(view)(a,0,2);auto q=(view_mut)(p,0,2);return q[0];", "p"),
                ("auto p=&mut (view)(a,0,2)[0];return *p;", "view)(a,0,2)[0]"),
                ("auto p=(alloc)(42);(free)(p);return *p;", "p"),
                ("auto p=(alloc)(42);(free)(p);(free)(p);return 0;", "p"),
                ("auto p=(alloc)(42);return 0;", "return 0;"),
                ("auto p=alloc(42);auto r=&*p;(free)(p);return *r;", "p"),
                ("auto p=((alloc))(42);auto q=move p;((free))(p);(free)(q);return 42;", "p"),
                ("arena s{arena t{auto p=((alloc))(s,42);return *p;}}", "s"),
                ("arena s{arena t{auto p=(alloc)((s),42);return *p;}}", "s"),
                ("arena s{auto p=(alloc)((s),42);(free)(p);return 0;}", "free)(p)"),
                ("auto p=((view_mut))(a,0,2);auto q=(view)(a,0,2);p[0]=1;return 0;", "a"),
                ("auto p=(view_mut)(a,0,2);auto q=((view))(p,0,2);auto r=&mut p[0];return q[0];", "p[0]")):
            compare(prefix + body + "}", "E0500", token)
        # Reserve the entire source before evaluating either bound.
        compare("usize change(mut i32* p){*p=0;return 0;}"
                "void f(){i32[2] a=[41,1];auto p=(view)(a,change(&mut a[0]),2);}", "E0500", "a[0]")
        compare("void f(){auto p=(alloc)(42);((free))(p,p);}", "E0500", "free))(p,p)")
        compare("void f(){arena s{auto p=(alloc)((s,42);}}", "E0100", ",")
        compare("void f(){arena s{auto p=(alloc)((missing),42);}}", "E0301", "missing")
        for body, token in (
                ("void f(){(free)();}", "free)()"),
                ("void f(){auto p=(alloc)();}", "alloc)()"),
                ("void f(){auto p=(alloc)(1,2);}", "alloc)(1,2)"),
                ("void f(){arena s{auto p=(alloc)((s+0),42);}}", "alloc)((s+0),42)"),
                ("void f(){i32[2] a=[1,2];auto v=((view))(a,0,2);v[1]=42;}", "v[1]"),
                ("void f(){auto p=(view)(x,0);}", "view)(x,0)"),
                ("void f(){auto p=((view_mut))(x,0,2,3);}", "view_mut))(x,0,2,3)"),
                ("void f() #requires((alloc)(1)==1){}", "alloc)(1)"),
                ("const i32 x=((view))(missing,1,2)[0];", "view))(missing,1,2)[0]"),
                ("const i32 x=((free))(missing);", "free))(missing)")):
            compare(body, "E0400", token)
        for body in ("#pure void f(){(free)((alloc)(42));}",
                     "#noalloc void f(){auto p=(alloc)(42);(free)(p);}"):
            compare(body, "E0600", body)
        for target in ("x86_64-pc-linux-gnu", "aarch64-linux-gnu"):
            flags = ("--freestanding", "--target", target)
            compare(prefix + "((view_mut))(a,0,2)[0]=42;return a[0];}", flags=flags)
            compare("i32 main(){auto p=(((alloc))(42));i32 n=*p;((free))(p);return n;}",
                    "E0600", "alloc))(42)", flags=flags)


def worker_float_proofs(cli, zero):
    """The entire unsigned bit range is possible, including NaN payloads."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "app.c100"
        for width in (32, 64):
            bits = f"f{width}_bits(x)"
            cases = [(x, f"u{width}", None) for x in (
                bits+"+0", bits+"-0", "0+"+bits, bits+"*1", bits+"*0", "1*"+bits, "0*"+bits)]
            cases += [(x, f"u{width}", "overflow unknown") for x in (
                bits+"+1", bits+"-1", bits+"*2", "1+"+bits, "0-"+bits)]
            cases += [(f"cast<{ty}>({v})", ty, "floating conversion unknown")
                      for ty, v in (("i32", "x"), ("u32", "x"), ("i32", "abs(x)"))]
            for expr, typ, reason in cases:
                for result, val in ((typ, expr), (f"Option<{typ}>", f"Some({expr})")):
                    src.write_text(f"module app; /* λ */ #pure #terminates {result} f(f{width} x)"
                                   f"{{return {val};}}")
                    expected, actual = [json.loads(run(cc, "check", src, "--json", status=int(bool(reason))))
                                        for cc in (zero, cli)]
                    assert actual == expected, (expr, actual, expected)
                    if reason:
                        primary, detail = actual["diagnostics"]
                        assert primary["message"] == "termination unknown"
                        assert detail["message"] == reason
                        assert src.read_bytes()[detail["start"]:detail["end"]] == expr.encode()

            # A zero factor does not hide an earlier failing conversion or addition.
            src.write_text(f"module app; #pure #terminates u{width} f(f{width} x)"
                           f"{{return f{width}_bits(f{width}_from_bits({bits}+1))*0;}}")
            for cc in (zero, cli):
                rows = json.loads(run(cc, "check", src, "--json", status=1))["diagnostics"]
                assert rows[0]["code"] == "E0700", rows


def rejected_map_reports(cli, zero):
    """Include all secondary reports and the revision for the stage fixtures."""
    from test_seed_parallel_map import each_invalid_map

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "job.c100"
        count = 0

        def compare(text, code=None):
            nonlocal count
            path.write_text(text)
            expected, actual = [json.loads(run(cc, "check", path, "--json", status=1))
                                for cc in (zero, cli)]
            assert expected == actual, (text, expected, actual)
            if code:
                assert actual["diagnostics"][0]["code"] == code, (text, actual)
            count += 1

        each_invalid_map(compare)
        assert count >= 54, count
        print(f"Matched full JSON for {count} rejected map and worker programs")


def parallel_batches(cli, zero):
    """Both map forms keep the same diagnostic priority, even at width one."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "app.c100"
        (root / "worker.c100").write_text(
            "module worker; type V=u32; pub #pure #terminates V run(V x){return x;}"
            "pub #pure #terminates Option<V> attempt(V x){return Some(x);}")

        def compare(body, code=None, token=None):
            src.write_text("module app; /* λ */\r\n" + body)
            expected, actual = [json.loads(run(cc, "check", src, "--json", "--root", root,
                                               status=int(bool(code)))) for cc in (zero, cli)]
            assert actual == expected, (body, actual, expected)
            if code:
                first = actual["diagnostics"][0]
                assert first["code"] == code, (body, first)
                span = src.read_bytes()[first["start"]:first["end"]]
                assert span == token.encode(), (body, first)
            return actual["diagnostics"]

        # The full examples include checks on match payloads, grouped
        # array equalities, and a second try_map after array writes.
        for file, events in (("batch", "BCC"), ("try_map", "BCCBCC")):
            body = (ROOT / "examples/parallel" / (file + ".c100")).read_text().split(";", 1)[1]
            body = body.replace("i32 main()", "#terminates i32 main()").rstrip()
            main = body[body.index("#terminates i32 main()"):]
            summary, *sites = compare(body, "E0700", main)
            assert summary["message"] == "termination unknown"
            assert [d["message"] for d in sites] == [
                "parallel batch unknown" if kind == "B" else "check unknown" for kind in events], sites

        views = "view(a,0,2),view_mut(b,0,2)"
        for name, result, value, imported in (("parallel_map", "u32", "n", "run"),
                                             ("parallel_try_map", "Option<u32>", "Some(n)", "attempt")):
            worker = "#pure #terminates " + result + " go(u32 n){return " + value + ";}"
            assignment = "auto status=" if name == "parallel_try_map" else ""

            def case(args=views + ",go,1", code=None, site=None, *, setup="", decl=worker, flags=""):
                call = name + "(" + args + ")"
                caller = flags + "void f(){u32[2] a=[5,7];u32[2] b=[0,0];" + setup + assignment + call + ";}"
                diagnostics = compare(decl + caller, code, caller if flags else site or call)
                if flags == "#terminates ":
                    _, batch = diagnostics
                    assert batch["message"] == "parallel batch unknown", batch
                    assert src.read_bytes()[batch["start"]:batch["end"]] == call.encode(), batch

            case("src,dst,go,1", setup="auto src=view(a,0,2);auto dst=view_mut(b,0,2);")
            case(views + ",worker." + imported + ",1", decl="import worker; type V=u16;")
            # Arity precedes lookup, view shape precedes worker, and worker
            # precedes width. A later syntax error still wins over all three.
            case("a,missing", "E0400")
            case(views + ",missing", "E0301", "missing")
            case("a,b,go")
            case("a,b,go,1")
            case("a,b,missing", "E0301", "missing")
            case(views + ",go,1,missing", "E0400")
            case("view_mut(a,0,2),view_mut(b,0,2),missing,1", "E0500")
            case("dst,dst,go,1", "E0500", setup="auto dst=view_mut(b,0,2);")
            case(views + ",false,missing", "E0400", "false")
            case("1,2,3,+", "E0100", "+")
            enum_call = name + "(view(a,0,1),view_mut(a,0,1),a,1)"
            compare("enum E{A};void f(){E[1] a=[E.A];" + assignment + enum_call + ";}", "E0400", enum_call)

            # Only this pair can share a root. Its exclusive loan still
            # covers the whole allocation while checking the final argument.
            case("view(a,0,1),view_mut(a,1,2),go,1")
            case("view(a,0,1),view_mut(a,1,2),go,cast<usize>(a[0])", "E0500", "a")
            case(views + ",go,cast<usize>(b[0])", "E0500", "b")
            case("view(a,0,2),dst,go,1", "E0500", "dst", setup="const auto dst=view_mut(b,0,2);")
            case("view(a,0,2),dst,go,cast<usize>(dst[0])", "E0500", "dst", setup="auto dst=view_mut(b,0,2);")

            # An apparently pure function pointer or captured callback
            # cannot substitute for a named worker with both promises.
            case(views + ",job,1", "E0400", "job", setup="auto job=go;")
            callback = "fn[c](u32 n)->" + result + "{return " + value.replace("n", "c") + ";}"
            case(views + "," + callback + ",1", "E0400", callback, setup="u32 c=1;")
            for decl in (worker.replace("#pure", "#effects()"), worker.replace("#terminates", ""),
                         worker.replace("u32 n", "u32 n,u32 m"),
                         "#pure #terminates bool go(u32 n){return true;}"):
                case(code="E0400", site="go", decl=decl)
            asynchronous = worker.replace("#terminates ", "#terminates async ")
            case(code="E0400", site=asynchronous, decl=asynchronous)
            case(code="E0600", flags="#pure ")
            case(code="E0700", flags="#terminates ")

            start = ("#terminates void f(){u32[2] a=[5,7];u32[2] b=[0,0];" + assignment +
                     name + "(" + views + ",go,1);")
            # A proven check contributes no site. At 100 sites the
            # summary itself no longer fits in stage zero's diagnostic cap.
            for n in (98, 102):
                caller = start + "#check(true);" + "".join(f"#check(b[0]=={i});" for i in range(n)) + "}"
                call = name + "(" + views + ",go,1)"
                rows = compare(worker + caller, "E0700", caller if n == 98 else call)
                assert len(rows) == 100 and rows[int(n == 98)]["message"] == "parallel batch unknown"
                last = src.read_bytes()[rows[-1]["start"]:rows[-1]["end"]]
                assert last == (b"#check(b[0]==97);" if n == 98 else b"#check(b[0]==98);")

            # A known non-batch tag payload and a dead branch do not
            # contribute unknowns just because a batch preceded them.
            caller = (start + "Result<usize,u32> sure=Ok(1);"
                      "match(sure){Ok(i)=>{#check(i==1);}Err(e)=>{}}"
                      "if(false){#check(b[0]==3);}#check(b[1]==4);}")
            _, batch, check = compare(worker + caller, "E0700", caller)
            assert batch["message"] == "parallel batch unknown" and check["message"] == "check unknown"
            assert src.read_bytes()[check["start"]:check["end"]] == b"#check(b[1]==4);"

            # The unsupported store rejects this function immediately
            # outside plain JSON. Failed diagnostic collection must
            # preserve that refusal even if a later expression is bad.
            for tail in ("u32 x=false;", "missing();", "return +;"):
                caller = start + "#check(b[0]==1);a[0]=2;" + tail + "}"
                src.write_text("module app; /* λ */\r\n" + worker + caller)
                issue, = json.loads(run(cli, "check", src, "--json", status=1))["diagnostics"]
                assert (issue["code"], issue["message"]) == ("E0700", "termination unknown"), issue
                assert src.read_bytes()[issue["start"]:issue["end"]] == caller.encode(), issue
                header = f'E0700 at [{issue["start"]},{issue["end"]})\n'.encode()
                raw = subprocess.run([cli.with_name("c100-ir"), "--check"], input=src.read_bytes(),
                                     capture_output=True, timeout=10)
                assert (raw.returncode, raw.stdout, raw.stderr) == (1, b"", header), raw


def grouped_constructors(cli, zero):
    """Grouping a callee preserves ordinary shadowing and the surrounding slot hint."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "grouped.c100"

        def compare(body, code=None, token=None, *, editor_note=None):
            src.write_text("module demo; /* λ */\r\n" + body)
            expected, actual = [json.loads(run(cc, "check", src, "--json", status=int(bool(code))))
                                for cc in (zero, cli)]
            if code:
                for report in (expected, actual):
                    d, = report["diagnostics"]
                    assert d["code"] == code, (body, d)
                    assert src.read_bytes()[d["start"]:d["end"]] == token.encode(), (body, d)
            assert actual == expected, (body, actual, expected)
            if editor_note is not None:
                d, = expected["diagnostics"]
                header = f'{code} at [{d["start"]},{d["end"]})\n'.encode()
                for mode, note in (("--check", b""), ("--editor-buffer", editor_note)):
                    p = subprocess.run([cli.with_name("c100-ir"), mode], input=src.read_bytes(),
                                       capture_output=True, timeout=10)
                    assert p.returncode == 1 and not p.stdout and p.stderr == header + note, (body, p)

        # Distinguish a wrong alternative family from a payload mismatch.
        # Both immediate and deferred callback failures point at the
        # complete value. Compatible, differently named slots still work.
        batch = "parallel_try_map(view(a,0,1),view_mut(b,0,1),go,1)"
        prefix = ("#pure #terminates Option<i32> go(i32 n){return Some(n);}"
                  "void f(){i32[1] a=[1];i32[1] b=[2];")
        compare(prefix + "Result<usize,u32> r=" + batch + ";}", "E0400", batch, editor_note=b"R93\n")
        compare(prefix + "Result<usize,usize> r=" + batch + ";}")
        for family, reason in (("Option<{}>", b"R94\n"), ("Result<{},u8>", b"R93\n"),
                               ("Result<u8,{}>", b"R93\n")):
            for left, right in (("i32", "u32"), ("i32[2]", "i32[3]"), ("Result<u8,i32>", "Result<u8,u32>"),
                                ("fn(i32)->i32", "fn(u32)->u32")):
                body = family.format(left) + " f(" + family.format(right) + " x){return x;}"
                compare(body, "E0400", "x", editor_note=reason)
            compare("type F=fn(u32)->u32;type G=fn(u32)->u32;"
                    + family.format("F") + " f(" + family.format("G") + " x){return x;}")
        compare("void f(Option<u32> x){Result<u32,u8> y=x;}", "E0400", "x", editor_note=b"R95\n")
        compare("void f(Result<u32,u8> x){Option<u32> y=x;}", "E0400", "x", editor_note=b"R96\n")

        # Header commas must not obscure outer arity. Resolve no names
        # until the builtin or constructor has the right argument count.
        for arg in ("cast<i32>(bad)", "cast<Result<i32,u32>>(bad)",
                    "id::<i32,u32>(bad)", "id::<Result<i32,u32>,u8>(bad)",
                    "fn[left,right](i32 a,i32 b)->i32{return bad;}",
                    "fn()->Result<i32,u32>{return Ok(bad);}"):
            for call, code in ((f"view({arg})", "E0400"), (f"view_mut(bad,{arg})", "E0400"),
                               (f"alloc({arg},bad)", "E0400"), (f"free({arg},bad)", "E0500"),
                               (f"Some({arg},bad)", "E0400")):
                compare("Option<i32> f(){return " + call + ";}", code, call)
        compare("Option<i32> f(){return Some(cast<i32>(bad));}", "E0301", "bad")
        compare("Option<i32> f(){return Some(cast<i32>(42));}")
        compare("T first<T,U>(T x,U y){return x;}Option<i32> f(){return Some(first::<i32,u8>(42,1));}")
        compare("Option<fn(i32,i32)->i32> f(){return Some(fn(i32 x,i32 y)->i32{return x+y;});}")
        compare("Option<i32> f(){return Some(cast<i32>(bad+),bad);}", "E0100", ")")

        # These lambdas are queued for later checking. A consumer
        # error must not hide a missing name in a simple return.
        for literal in ("fn()->i32{return absent;}",
                        "fn(i32 x,i32 y)->i32{return ((absent));}",
                        "fn()->Option<i32>{return Some(absent);}",
                        "fn()->Result<i32,u32>{return Ok(absent);}",
                        "fn()->Result<i32,u32>{return Err(absent);}"):
            for use in ("Some({})", "view({},0,1)", "alloc({})"):
                compare("Option<i32> f(){return " + use.format(literal) + ";}", "E0301", "absent")
        compare("Option<i32> f(){i32 x=1;return Some(fn[x]()->i32{return absent;});}",
                "E0301", "absent")
        for bound in ("x", "known"):
            literal = "fn(i32 x)->i32{return " + bound + ";}"
            compare("const i32 known=4;Option<i32> f(){return Some(" + literal + ");}", "E0400", literal)
        compare("Option<i32> f(){return Some(fn()->i32{return absent;});return +;}", "E0100", "+")

        # A pending literal is checked after its consumer. Recover the
        # earlier return error even when a captured function or a nested
        # tagged payload would otherwise be blamed for the conversion.
        for term, code, token in (("bad+1", "E0301", "bad"),
                                  ("Some", "E0301", "Some"),
                                  ("(None)", "E0400", "None"),
                                  ("result", "E0400", "result"),
                                  ("true", "E0400", "true")):
            for literal in ("fn(i32 x)->i32{return " + term + ";}",
                            "fn[x]()->i32{return " + term + ";}",
                            "fn()->Result<i32,u32>{return Ok(" + term + ");}"):
                prefix = "i32 x=1;" if "[x]" in literal else ""
                # A new primary error must clear both types of the stale
                # enclosing conversion in the editor's private transport.
                note = {"true": b"Expected i32, got bool\n", "bad+1": b""}.get(term)
                compare("Option<i32> f(){" + prefix + "return Some(" + literal + ");}", code, token,
                        editor_note=note)
        compare("Option<i32> f(){return Some(fn()->i32{return absent;return 4;});}", "E0301", "absent")
        compare("i32 Ok(i32 x){return x;} Option<i32> f(){return Some("
                "fn()->Result<i32,u32>{return Ok(absent);});}", "E0301", "absent")
        compare("Option<i32> f(){return Some(fn()->Result<i32,u32>{return Some(absent);});}",
                "E0400", "Some")
        compare("Option<i32> f(){return Some(fn()->i32{return Ok(absent);});}",
                "E0400", "Ok(absent)")
        for name in ("Some", "None", "x"):
            literal = "fn[" + name + "]()->i32{return " + name + ";}"
            compare("i32 f(){i32 " + name + "=1;return " + literal + ";}",
                    "E0400", literal)
        compare("Option<i32> f(){return Some(fn()->i32{return true;});return +;}", "E0100", "+")

        # Keep the complete cross-product of the remaining failures in
        # the generated 288-case probe. Each primary diagnostic must
        # match the independent C99 JSON report down to the UTF-8 span.
        for use in ("Some({})", "view({},0,1)", "alloc({})"):
            for result, label in (("Option<i32>", "Option"), ("Result<i32,u32>", "Result")):
                for term, actual in (("x", "i32"), ("y", "i32"), ("true", "bool"), ("false", "bool")):
                    literal = "fn[x](i32 y)->" + result + "{return " + term + ";}"
                    note = f"Expected {label}, got {actual}\n".encode() if use == "Some({})" else None
                    compare("Option<i32> f(){i32 x=1;return " + use.format(literal) + ";}",
                            "E0400", term, editor_note=note)
            literal = "fn[x](i32 y)->Result<i32,u32>{return Ok(bad,z);}"
            compare("Option<i32> f(){i32 x=1;return " + use.format(literal) + ";}", "E0400", "Ok(bad,z)")

        # Syntax precedes arity, arity precedes lookup, and a comma
        # inside a type application does not introduce a new payload.
        compare("i32 f(){return fn()->Option<i32>{return Some(x,);};}", "E0100", ")")
        compare("i32 f(){return fn()->Option<i32>{return Some();};}", "E0400", "Some()")
        compare("i32 f(){return fn()->Result<i32,u8>{return Err();};}", "E0400", "Err()")
        literal = "fn(i32 y)->Option<i32>{return Some(id::<i32,u8>(y));}"
        compare("T id<T,U>(T y){return y;} i32 f(){return " + literal + ";}", "E0400", literal)
        compare("Option<fn(i32)->Option<i32>> f(){return Some(fn(i32 y)->Option<i32>{return Some(y);});}")

        # The checked initializer precedes the ownership restriction
        # on storing a capture. A valid return still fails at the literal.
        for wrapper in ("alloc({})", "[{}]"):
            for term, code, note in (("bad", "E0301", b""), ("true", "E0400", b"Expected i32, got bool\n"),
                                     ("x", "E0500", None)):
                literal = "fn[x]()->i32{return " + term + ";}"
                compare("void f(){i32 x=1;auto a=" + wrapper.format(literal) + ";}",
                        code, literal if term == "x" else term, editor_note=note)
        call = "free(fn[x]()->i32{return bad;},other)"
        compare("void f(){i32 x=1;" + call + ";}", "E0500", call)

        for body in (
                "Option<i32> f(){return (((Some)))(42);}",
                "Option<i32> f(){Option<i32> x=(((Some))(42));return x;}",
                "Option<i32> f(){return (Some)((Some)(42)?);}",
                "Result<i32,u8> f(){return (Ok)(1+(Err)(8)?);}",
                "i32 Some(i32 a){return a;}i32 f(){return (Some)(42);}",
                "i32 Err(i32 a){return a;}i32 f(){return (Err)(42);}",
                "i32 f(){auto Ok=fn(i32 x)->i32{return x;};return (Ok)(42);}"):
            compare(body)
        for body, code, token in (
                ("Option<i32> f(){return (Some);}", "E0301", "Some"),
                ("Option<i32> f(){return (Some)(missing);}", "E0301", "missing"),
                ("Option<i32> f(){return (Some)(1+);}", "E0100", ")"),
                ("Option<i32> f(){return (Some)();}", "E0400", "Some)()"),
                ("Option<i32> f(){return (Some)(true);}", "E0400", "true"),
                ("Option<i32> f(){return ((Some))(missing,0);}", "E0400", "Some))(missing,0)"),
                ("Result<i32,bool> f(){return (Some)(missing);}", "E0400", "Some"),
                ("Option<i32> f(){return ((Err))(missing);}", "E0400", "Err"),
                ("Option<i32> f(){return (None)();}", "E0400", "None"),
                ("Option<i32> f(){return None();}", "E0400", "None"),
                ("Option<i32> f(){return (Some)(42)();}", "E0400", "Some)(42)"),
                ("Result<i32,bool> f(){return (Err)();}", "E0400", "Err)()"),
                ("void f(){return (Some)(missing);}", "E0400", "Some)(missing)"),
                ("void f(){auto a=(((Some))(missing));}", "E0400", "Some))(missing)"),
                ("Option<i32> f(){i32 Some=1;return (Some)(42);}", "E0400", "Some)(42)"),
                ("Option<u8> f(){return (Some)(256);}", "E0401", "256"),
                ("Result<i32,u8> f(){return (Ok)(1+(Err)(256)?);}", "E0401", "256"),
                ("Option<i32> f(){return ((Some))(&(42));}", "E0500", "42")):
            compare(body, code, token)

        # The fast path still charges each pair against parser depth.
        prefix = "Option<i32> f(){return "
        compare(prefix + "(" * 126 + "Some" + ")" * 126 + "(42);}")

        compare(prefix + "(" * 127 + "Some" + ")" * 127 + "(42);}", "E0100", "Some")
        compare("Option<i32> f(){i32 a=1;return (Some)(&a);}", "E0400", "&a")
        compare("Option<fn(i32)->i32> f(i32 y){return (Some)(fn[y](i32 x)->i32{return x+y;});}",
                "E0400", "fn[y](i32 x)->i32{return x+y;}")
        compare("Option<i32> f(){auto p=alloc(42);i32 x=(Some)(*p)?;free(p);return (Some)(x);}",
                "E0500", "Some)(*p)?")


def tag_theorems(cli, zero):
    """Revalidate straight-line tag changes and helper exits on every edit."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "flow.c100"
        flow = ("Option<i32> take(Option<i32> r){ i32 saved=r?; %s match(r){"
                " Some(n)=>{return Some(n);} None=>{#prove(false);return None;}}}")
        result = (flow.replace("Option<i32>", "Result<i32,bool>").replace("Some(", "Ok(")
                  .replace("None=>", "Err(e)=>").replace("return None;", "return Err(e);"))
        wrapper = ("Option<i32> read(Option<i32> r){return Some(r?);} "
                   "i32 main(){auto x=read(None);#prove(false);return 0;}")
        branch = wrapper.replace("#prove(false);", "match(x){Some(i)=>{#prove(false);}None=>{}}")
        grouped = wrapper.replace("Some(r?)", "((Some))(r?)")
        grouped_branch = branch.replace("Some(r?)", "(((Some))(r?))")

        def write(body):
            src.write_text("module flow; // λ\n" + body)

        def inspect(cc, command, status):
            extra = ("--strict",) if command == "prove" else ()
            return json.loads(run(cc, command, src, "--json", *extra, status=status))

        for body in [flow % "r=None;", flow % "r=Some(4);r=None;", result % "r=Err(false);",
                     wrapper, grouped,
                     grouped.replace("Option<i32>", "Result<i32,bool>").replace("(Some)", "(Ok)")
                            .replace("read(None)", "read(Err(false))"),
                     grouped_branch.replace("read(None)", "read((Some)(2))"),
                     wrapper.replace("read(None)", "read(Some(2))"),
                     wrapper.replace("Option<i32>", "Result<i32,bool>").replace("Some(", "Ok(")
                            .replace("read(None)", "read(Err(false))"),
                     branch.replace("read(None)", "read(Some(2))")]:
            write(body)
            reference = inspect(zero, "check", 1)
            d, = reference["diagnostics"]
            assert d["code"] == "E0701" and src.read_bytes()[d["start"]:d["end"]] == b"#prove(false);", d
            assert inspect(cli, "check", 1) == reference
            assert inspect(cli, "prove", 1)["diagnostics"] == inspect(zero, "prove", 1)["diagnostics"]

        for body in [flow % "", flow % "r=None;r=Some(1);", result % "r=Ok(3);", branch, grouped_branch]:
            write(body)
            assert inspect(cli, "check", 0) == inspect(zero, "check", 0)
            for cc in (cli, zero):
                report = inspect(cc, "prove", 0)
                assert not any(o["kind"] == "prove" for o in report["obligations"]), report

        # Independently cross-check both continuations with the actual VM.
        for program, value, status in ((branch, "None", 0), (branch, "Some(2)", 101),
                                       (grouped_branch, "None", 0), (grouped_branch, "(Some)(2)", 101)):
            write(program.replace("read(None)", f"read({value})").replace("#prove", "#check"))
            p = subprocess.run([cli.with_name("c100-ir"), "--interpret"], input=src.read_bytes(),
                               capture_output=True, timeout=10)
            assert p.returncode == status, p
            if status:
                assert p.stderr.startswith(b"T0003 at [") and not p.stdout, p
            else:
                assert p.stdout == b"0\n" and not p.stderr, p

        # Each gap blocks replay. Never turn an unsupported prefix or an
        # earlier return in the caller into a concrete counterexample.
        for body in [flow % "r=None;i32 lost=r?;", flow % "if(saved>0){r=None;}",
                     flow % "r=None;#check(false);", flow % "r=Some(1/0);",
                     (flow % "r=None;#check(false);").replace("#prove(false)", "#prove(1/0==0)"),
                     wrapper.replace("Some(r?)", "Some(r?+1)"),
                     grouped.replace("(r?)", "(r?+1)"),
                     grouped.replace("{return ((Some))", "{#check(false);return ((Some))"),
                     grouped.replace("){return ((Some))", ")#requires(false){return ((Some))"),
                     "Option<i32> Some(i32 x){return None;}" + grouped,
                     wrapper.replace("){return Some", ")#requires(false){return Some"),
                     wrapper.replace("read(None)", "read(Some(1/0))")]:
            write(body)
            for command in ("check", "prove"):
                assert inspect(cli, command, 1)["diagnostics"][0]["code"] == "E0700", body
    print("Verified Option and Result mutation, propagation, dead arms and proof diagnostics")


def index_reborrows(cli, zero):
    """Temporary element addresses expire before the cancelled child is joined."""
    from test_seed_live_native import loan_session

    base = """module indexes;
usize slot(i32* p){return cast<usize>(*p);}
usize bump(slice_mut<i32> s){s[0]=s[0]+1;return 0;}
async usize delay(){await yield_now();if(cancelled()){return 0;}return 1;}
async i32 answer(){
    i32 sum=0;
    i32 n=0;
    while(n<2){
        auto a=[19,0];
        Option<i32> flag=Some(n);
        match(flag){
            Some(k)=>{
                auto p=&mut view_mut(a,0,2)[slot(&a[1])];
                *p=*p+1;
                auto value=view(a,0,1)[bump(view_mut(a,0,2))];
                sum=sum+value;
            }
            None=>{await yield_now();return 0;}
        }
        n=n+1;
        scope{
            auto job=spawn delay();
            request_cancel(job);
            auto resumed=await job;
            #check(resumed==0);
        }
        continue;
    }
    return sum;
}
"""
    # An index call may reborrow the array, but a suspension, an
    # unfinished bound or a second path to a live slice still conflicts.
    errors = (
        ("slot(&a[1])", "await delay()", "await delay()"),
        ("view(a,0,1)", "view(a,0,bump(view_mut(a,0,2)))", "a"),
        ("auto p=&mut view_mut(a,", "auto s=view_mut(a,0,2);auto p=&mut view(s,", "view(s,0,2)[slot(&a[1])]"),
        ("auto p=&mut view_mut(a,", "auto s=view_mut(a,0,2);auto p=&mut view_mut(s,", "a"),
        ("auto resumed=await job;", "auto p=&a[0];auto resumed=await job;#check(*p==21);", "await job"),
    )
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/"indexes.c100"
        # Resolve the entire indexed place before reporting its flow
        # conflicts. A later use of q or p proves an earlier conflict
        # only if the failing control path reaches that read.
        prefix = base.split("async i32 answer")[0] + (
            "async i32 test(bool b){auto a=[7];auto p=view_mut(a,0,1);")
        borrowed = "auto r=&mut view(a,0,1)[slot(&p[0])"
        for body, code, span in (
            (borrowed + "];return *r;}", "E0500", "view(a,0,1)[slot(&p[0])]"),
            (borrowed + "x];return *r;}", "E0100", "x"),
            (borrowed + "+missing];return *r;}", "E0301", "missing"),
            (borrowed + "==0];return *r;}", "E0400", "slot(&p[0])==0"),
            ("auto q=&mut p[0];return view(p,0,1)[slot(&a[0])]+*q;}", "E0500", "p"),
            ("auto q=&p[0];return view_mut(p,0,1)[slot(&a[0])]+*q;}", "E0500", "p"),
            ("auto r=&view(a,0,1)[await delay()];p[0]=0;return *r;}", "E0500", "a"),
            ("auto q=&mut p[0];if(b){return view(p,0,1)[slot(&a[0])];}return *q;}", "E0500", "a"),
            ("if(b){return view(a,0,1)[await delay()];}return p[0];}", "E0500", "await delay()"),
        ):
            src.write_text(prefix + body)
            expected = None
            for cc in (zero, cli):
                d = json.loads(run(cc, "check", src, "--json", status=1))["diagnostics"][0]
                actual = (d["start"], d["end"])
                assert d["code"] == code and src.read_text()[slice(*actual)] == span, d
                assert expected is None or expected == actual, d
                expected = actual

        for launch in ([zero, "live", src], [cli.with_name("c100-ir"), "--live", src]):
            src.write_text(base)
            with loan_session(launch) as ask:
                # Fail inside the place expression. The next check must
                # still enforce a live loan in the same function.
                src.write_text(base.replace("view_mut(a,0,2)[slot(&a[1])]",
                                            "view(a,0,2)[missing]"))
                row = ask("reload 1")
                assert not row["ok"] and row["revision"] == 1, row
                assert row["diagnostics"][0]["code"] == "E0301", row
                for old, new, span in errors:
                    assert ask("start answer")["pending"]
                    assert ask("poll")["pending"]
                    src.write_text(base.replace(old, new))
                    assert ask("reload 1")["error"] == "busy"
                    assert ask("drain")["value"] == 42
                    row = ask("reload 1")
                    assert not row["ok"] and row["revision"] == 1, row
                    d = row["diagnostics"][0]
                    assert d["code"] == "E0500" and src.read_text()[d["start"]:d["end"]] == span, d
                # The previous revision still runs after each refusal.
                assert ask("start answer")["pending"]
                assert ask("drain")["value"] == 42
                src.write_text(base.replace("[19,0]", "[20,0]"))
                row = ask("reload 1")
                assert row["ok"] and row["revision"] == 2, row
                assert ask("start answer")["pending"]
                assert ask("drain")["value"] == 44


def loop_ownership(cli, zero):
    """A consumed guard joins breaks after the test and backedges before it."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/"guard.c100"
        def check(text, *, reject=False):
            src.write_text("module guard;" + text)
            outcomes = []
            for cc in (zero, cli):
                doc = json.loads(run(cc, "check", src, "--json", status=int(reject)))
                assert doc["ok"] == (not reject), doc
                if reject:
                    d = doc["diagnostics"][0]
                    assert (d["code"], d["file"]) == ("E0500", str(src)), d
                    outcomes.append((doc["revision"], d["start"], d["end"]))
                else:
                    outcomes.append(doc["revision"])
            assert outcomes[0] == outcomes[1], (text, outcomes)

        take = "bool take(own i32* p){bool yes=*p>0;free(p);return yes;}"
        entry = "i32 main(){auto p=alloc(1);"
        body = entry + """
            i32 n=0;
            while(take(move p) && n<5){
                n=n+1;
                if(n<3){p=alloc(1);continue;}
                p=alloc(0);
            }
            #check(n==3);
            p=alloc(1);
            while(take(move p)){
                auto q=alloc(1);
                while(take(move q)){break;}
                break;
            }
            p=alloc(1);
            while(take(move p)){return 42;}
            return 0;
        }"""
        src.with_name("items.c100").write_text("module items;pub " + take)
        for text in (take+body, "import items;"+body.replace("take(", "items.take(")):
            check(text)
            for cc in (zero, cli):
                assert run(cc, "eval", src, "main") == b"42\n"

        for statement in (
            "while(take(move p)){}",
            "while(take(move p)){continue;}",
            "while(take(move p)){p=alloc(1);break;}",
            "while(take(move p)){p=alloc(1);return 42;}",
            "while(take(move p)){auto q=alloc(1);break;}",
            "while(take(move p)){free(p);break;}",
            "while(take(move p)){break;}free(p);",
            "auto b=&*p;while(take(move p)){break;}auto n=*b;",
            "auto q=alloc(7);while(take(move p)){free(q);break;}free(q);",
            "while(take(move p)){auto q=alloc(1);while(take(move q)){q=alloc(0);break;}break;}",
            "while(true && take(move p)){break;}",
        ):
            check(take + entry + statement + "return 0;}", reject=True)

        # Reading a loan before moving the owner is safe if no later
        # use or backedge can reach that loan. A local created each
        # trip is distinct, but a nested loop may revisit its use.
        prefix = "bool drop(i32 n,own i32* p){free(p);return n>0;}" + entry
        guard = "auto viewp=&*p;while(drop(*viewp,move p)){"
        for action in ("break;", "return 42;", "if(true){break;}return 1;"):
            check(prefix + guard + action + "}return 0;}")
        for action in ("p=alloc(1);", "p=alloc(2);continue;",
                       "p=alloc(3);if(true){continue;}free(p);break;"):
            check(prefix + guard + action + "}return 0;}", reject=True)
        check(prefix + guard + "break;}return *viewp;}", reject=True)

        loan = "auto viewp=&*p;"
        read = "i32 n=*viewp;"
        loop = "while(true){"
        for action, reject in (
            (loan + loop + read + "*p=2;break;}", False),
            (loan + loop + read + "*p=2;continue;}", True),
            (loan + loop + read + "*p=2;break;}auto y=*viewp;", True),
            (loop + loan + read + "*p=2;continue;}", False),
            (loop + loan + loop + read + "*p=2;break;}break;}", False),
            (loop + loan + loop + read + "*p=2;continue;}break;}", True),
            (loan + loop + read + loop + "*p=2;break;}continue;}", True),
            (loan + loop + read + loop + "*p=2;break;}}", True),
            (loan + loop + loop + read + "*p=2;break;}continue;}", True),
        ):
            check(entry + action + "free(p);return 0;}", reject=reject)

        # Passing the loan itself keeps it live through evaluation of
        # subsequent arguments, even without a backedge.
        check("bool borrowed(i32* first,own i32* p){free(p);return *first>0;}" +
              entry + loan + "while(borrowed(viewp,move p)){break;}return 42;}", reject=True)
        for action in ("break;", "continue;"):
            for view in ("view", "view_mut"):
                check("i32 main(){auto a=[1];auto s=" + view +
                      "(a,0,a.len);while(true){i32 n=s[0];a[0]=2;" + action +
                      "}return 42;}", reject=action == "continue;")

        # The two arms start with the same pending conflicts. Only
        # paths that reach a backedge must preserve the earlier use.
        scalar = "i32 branch(bool flag){i32 x=1;auto p=&x;"
        start_loop = "while(true){i32 n=*p;"
        end_loop = "}return x;}"
        for first in (True, False):
            def arms(write, other):
                left, right = (write, other) if first else (other, write)
                return "if(flag){" + left + "}else{" + right + "}"

            for finish in ("break;", "return 42;"):
                for other in ("continue;", ""):
                    check(scalar + start_loop + arms("x=2;" + finish, other) + end_loop)
            # A write that falls through still reaches a later continue,
            # except when the join unconditionally leaves the loop.
            joined = scalar + start_loop + arms("x=2;", "continue;")
            check(joined + end_loop, reject=True)
            check(joined + "break;" + end_loop)
            check(scalar + start_loop + arms("x=2;continue;", "break;") +
                  end_loop, reject=True)
            # A break can reach uses after the loop.
            check(scalar + start_loop + arms("x=2;break;", "continue;") +
                  "}return *p;}", reject=True)
            # An inner break can reach a different loop's backedge.
            outer = scalar + start_loop + "while(n>0){"
            check(outer + arms("x=2;break;", "continue;") +
                  "}continue;" + end_loop, reject=True)
            check(outer + arms("x=2;return 3;", "continue;") +
                  "}continue;" + end_loop)
            # Every path back to the inner guard can later exit it.
            check(outer + arms("x=2;continue;", "return 1;") +
                  "}continue;" + end_loop, reject=True)
            # A conflict before the fork is inherited by both arms.
            check(scalar + start_loop + "x=2;" + arms("break;", "continue;") +
                  end_loop, reject=True)
            for action, reject in (("break;", False), ("", True)):
                changed = "Some(v)=>{x=2;" + action + "}"
                other_arm = "None=>{continue;}"
                branches = changed + other_arm if first else other_arm + changed
                check(scalar + "Option<i32> o=Some(1);" + start_loop +
                      "match(o){" + branches + "}" + end_loop, reject=reject)

        # All 128 combinations of read location, terminal edge, sibling
        # behavior, branch order, nesting and a post-loop read. An inner
        # break reaches the outer continue and can revisit either read.
        for nested in (False, True):
            for guard_read in (False, True):
                head = "i32 n=*p;" if guard_read else "i32 n=0;"
                for terminal in ("break;", "return 2;"):
                    write = ("" if guard_read else "auto y=*p;") + "x=2;" + terminal
                    for sibling in ("", "continue;", "auto k=*p;continue;",
                                    "if(*p==1){continue;}"):
                        for left, right in ((write, sibling), (sibling, write)):
                            fork = "if(n>0){" + left + "}else{" + right + "}"
                            branch = loop + fork + "}continue;" if nested else fork
                            for after in ("", "auto m=*p;"):
                                text = scalar + loop + head + branch + "}" + after + "return x;}"
                                reject = terminal == "break;" and (nested or bool(after))
                                check(text, reject=reject)

        # A tainted path that reaches a join must not disappear when
        # another arm returns. A nested break carries outer loans only.
        for first in (True, False):
            for exit_arm in ("", "return 3;"):
                write, other = "x=2;", exit_arm
                left, right = (write, other) if first else (other, write)
                fork = "if(flag){" + left + "}else{" + right + "}"
                check(scalar + fork + "return *p;}", reject=True)
                check(scalar + loop + fork + "break;}return *p;}", reject=True)
                check(scalar + loop + fork + "continue;}return *p;}", reject=True)
        check(scalar + "if(flag){x=2;return x;}return *p;}")
        check(scalar + "if(flag){x=2;}auto f=fn[p]()->i32{return *p;};return f();}", reject=True)
        check(scalar + "if(flag){x=2;return x;}auto f=fn[p]()->i32{return *p;};return f();}")
        check(scalar + "while(flag){if(flag){x=2;continue;}else{return *p;}}return x;}", reject=True)
        check(scalar + "while(flag){i32 y=0;auto q=&y;x=2;break;}return *p;}", reject=True)
        check(scalar + "while(flag){i32 y=0;auto q=&y;y=2;break;}return *p;}")
        for view in ("view", "view_mut"):
            array = "i32 f(bool flag){auto a=[1];auto s=" + view + "(a,0,a.len);"
            check(array + "if(flag){a[0]=2;return 3;}return s[0];}")
            check(array + "if(flag){a[0]=2;}return s[0];}", reject=True)
        # Shared captures are read on invocation, copy and borrow_fn.
        # A write in a returning arm cannot reach the sibling's read.
        invoke = "i32 use(fn_ref()->i32 cb){return cb();}"
        for binding, write in (
            ("i32 x=42;auto f=fn[&x]()->i32{return x;};", "x=3;"),
            ("i32 x=42;auto p=&x;auto f=fn[p]()->i32{return *p;};", "x=3;"),
            ("auto a=[42];auto s=view(a,0,1);auto f=fn[s]()->i32{return s[0];};", "a[0]=3;"),
        ):
            header = invoke + "i32 get(bool flag){" + binding + "auto g=f;"
            for closure_use in ("return f();", "auto h=g;return h();", "return use(borrow_fn((g)));"):
                check(header + "if(flag){" + write + "return 3;}" + closure_use + "}")
                check(header + "if(flag){" + write + "}" + closure_use + "}", reject=True)
            loop_body = header + "while(flag){i32 n=g();" + write
            check(loop_body + "break;}return 0;}")
            check(loop_body + "continue;}return 0;}", reject=True)
            choice = header + "Option<i32> o=Some(2);match(o){Some(n)=>{" + write
            check(choice + "return n;}None=>{return g();}}}")
            check(choice + "}None=>{return 0;}}return g();}", reject=True)
        heap = (invoke + "i32 get(bool flag){auto p=alloc(42);auto r=&*p;"
                "auto f=fn[r]()->i32{return *r;};auto g=f;")
        check(heap + "if(flag){free(p);return 0;}i32 n=use(borrow_fn(g));free(p);return n;}"
              "i32 main(){return get(true)+get(false);}")
        for cc in (zero, cli):
            assert run(cc, "eval", src, "main") == b"42\n"
        check(heap + "free(p);return use(borrow_fn(g));}", reject=True)
        check(heap + "if(flag){*p=0;}i32 n=g();free(p);return n;}", reject=True)
        check(heap + "if(flag){free(p);return g();}free(p);return 0;}", reject=True)

        # p and q0..q63 share one root. The 65th loan used to fall
        # back to lexical order, so even a returning write failed.
        names = "".join(f"auto q{i}=&x;" for i in range(64))
        wide = scalar + names
        check(wide + "if(flag){x=41;return x;}return *q63;}"
              "i32 main(){return branch(true)+branch(false);}")
        for cc in (zero, cli):
            assert run(cc, "eval", src, "main") == b"42\n"
        check(wide + "if(flag){x=2;}return *q63;}", reject=True)
        check(wide + "x=2;return *q63;}", reject=True)
        # Snapshot rows near the parser depth limit must preserve
        # exactly the same conflicts as a top-level branch.
        deep = wide + "{" * 121 + "if(flag){x=2;"
        tail = "}" * 122 + "return *q63;}"
        check(deep + "return 2;" + tail)
        check(deep + tail, reject=True)
        check(scalar + "{" + names + "}if(flag){x=2;return 2;}return *p;}")
        for view in ("view", "view_mut"):
            slices = wide + "auto a=[42];auto s=" + view + "(a,0,a.len);"
            check(slices + "if(flag){a[0]=2;return 2;}return s[0];}")
            check(slices + "if(flag){a[0]=2;}return s[0];}", reject=True)
        choice = wide + "Option<i32> o=Some(2);match(o){Some(n)=>{x=n;"
        check(choice + "return x;}None=>{return *q63;}}}")
        check(choice + "}None=>{return 0;}}return *q63;}", reject=True)
        # A break inside a deeper scope uses the loan count saved at
        # loop entry. A continue can revisit an earlier use instead.
        inner = wide + "while(flag){i32 y=0;auto r=&y;if(flag){x=2;"
        check(inner + "return 5;}break;}return *q63;}")
        check(inner + "break;}break;}return *q63;}", reject=True)
        back = wide + "while(flag){i32 n=*q63;if(flag){x=2;"
        check(back + "break;}continue;}return x;}")
        check(back + "continue;}break;}return x;}", reject=True)
        # This shape fills all 1,024 temporary slots. Further bindings
        # still hit the existing resource diagnostic.
        def many(count):
            refs = "".join(f"auto q{i}=&x;" for i in range(count))
            return "i32 f(bool b){i32 x=42;" + refs + f"if(b){{x=42;return x;}}return *q{count-1};}}"
        check(many(1019))
        src.write_text("module guard;" + many(1020))
        error = json.loads(run(cli, "check", src, "--json", status=1))["diagnostics"][0]
        assert (error["code"], error["resource"], error["limit"], error["requested"]) == (
            "E0200", "temporary-slots-per-function", 1024, 1025), error

        # Exercise a fresh loan each trip through both interpreters.
        check(entry + "while(*p<42){" + loan + read +
              "*p=n+1;continue;}auto resultp=*p;free(p);return resultp;}")
        for cc in (zero, cli):
            assert run(cc, "eval", src, "main") == b"42\n"

        # Reuse exactly the same loop and access token slots after a
        # failed edit. A later safe backedge must not inherit a conflict.
        from test_seed_live_native import loan_session
        def edit(ref, edge, value):
            src.write_text("module guard;" + entry + loan + "while(*p<2){" +
                           f"i32 n=*{ref};if(n==1){{*p={value};{edge};" +
                           "}else{continue;}}auto y=*p;free(p);return y;}")
        for launch in ([zero, "live", src], [cli.with_name("c100-ir"), "--live", src]):
            edit("viewp", "break", 2)
            with loan_session(launch) as ask:
                for rev, ref, edge in ((1, "p", "continue"), (2, "viewp", "break")):
                    edit("viewp", "continue", 2*rev + 1)
                    row = ask(f"reload {rev}")
                    assert not row["ok"] and row["revision"] == rev, row
                    d = row["diagnostics"][0]
                    assert d["code"] == "E0500" and src.read_bytes()[d["start"]:d["end"]] == b"*p", d
                    assert ask("call main")["value"] == 2*rev
                    edit(ref, edge, 2*rev + 2)
                    row = ask(f"reload {rev}")
                    assert row["ok"] and row["revision"] == rev+1, row
                    assert ask("call main")["value"] == 2*rev + 2

        # A poll never stores a borrowed address. Only reads reachable
        # after resumption keep a local loan live at the wait.
        for binding, access in (
            ("i32 x=42;auto p=&x;", "*p"),
            ("i32 x=42;auto p=&mut x;", "*p"),
            ("auto a=[42];auto s=view_mut(a,0,1);", "s[0]"),
            ("i32 x=42;auto f=fn[&x]()->i32{return x;};auto g=f;", "g()"),
        ):
            header = "async i32 id(i32 n){return n;}async i32 task(bool b){" + binding
            for wait in ("await yield_now();", "auto input=await read_byte();",
                         "scope{auto j=spawn id(1);request_cancel(j);i32 k=await j;}"):
                fork = header + "if(b){" + wait
                check(fork + "return 0;}return " + access + ";}")
                check(fork + "}return " + access + ";}", reject=True)
            repeated = header + "while(" + access + ">0){await sleep_ticks(2);"
            check(repeated + "break;}return 0;}")
            check(repeated + "continue;}return 0;}", reject=True)
            # The expression is fully parsed before the emitter spills
            # its operands. Preserve left-to-right evaluation order.
            check(header + "return " + access + "+await id(1);}")
            check(header + "return await id(1)+" + access + ";}", reject=True)
        from test_seed_async import RESUME_LOANS
        src.write_text(RESUME_LOANS)
        assert run(zero, "run", src, "--async", "answer", "--input-hex", "2a",
                   "--print-result") == run(cli, "eval", src, "answer", "--input-hex", "2a") == b"42\n"

        # A read in a sibling after the loop is unreachable from a
        # backedge in the returning arm. A sibling *inside* the loop
        # can run next time, independent of source order.
        for access, conflict in (("*p", "x=3;"), ("*p", "await yield_now();"),
                                 ("g()", "await yield_now();")):
            prefix = "async i32 task(bool b){i32 x=1;auto p=&x;"
            if access == "g()":
                prefix += "auto f=fn[p]()->i32{return *p;};auto g=f;"
            read_arm = "return " + access + ";"
            for edge in ("", "continue;", "break;", "return 0;"):
                body = conflict + edge
                inner = "while(b){" + body + "}"
                check(prefix + "if(b){" + inner + "return 0;}" + read_arm + "}")
                check(prefix + inner + read_arm + "}", reject=edge != "return 0;")
                for left, right in ((body, read_arm), (read_arm, body)):
                    fork = "if(b){" + left + "}else{" + right + "}"
                    check(prefix + "while(b){" + fork + "}return 1;}",
                          reject=edge in ("", "continue;"))
                # An inner continue ends at the inner loop. The outer
                # backedge can still revisit its own sibling's read.
                outer = prefix + "while(b){if(b){" + inner
                check(outer + "return 0;}" + read_arm + "}return 1;}")
                check(outer + "continue;}" + read_arm + "}return 1;}", reject=edge != "return 0;")
        src.write_text("""module guard;
async i32 choose(bool work) {
    i32 x=41;
    auto p=&x;
    if(work) {
        i32 n=2;
        while(n>0) {
            await yield_now();
            n=n-1;
            continue;
        }
        return 1;
    }
    return *p;
}
async i32 answer(){
    auto a=await choose(true);
    return a+await choose(false);
}
""")
        assert run(zero, "run", src, "--async", "answer", "--print-result") == run(
            cli, "eval", src, "answer") == b"42\n"

        # Both branches of a loop are checked, even for while(true).
        # A return leaking the handle on the false edge can be visited
        # before the jump reaches its incompatible join. A read in the
        # return expression costs another event, so a tie blames the loop.
        worker = "async i32 id(){return 1;}"
        pending = "auto t=id();while(true){"
        for jump in ("continue;", "break;", ""):
            for pause in ("", "await yield_now();"):
                body = pending + pause + "auto n=await t;" + jump + "}"
                for after in ("return 0;", "return x;", "return await t;", "i32 y=0;return 0;"):
                    check(worker + "async i32 task(i32 x){" + body + after + "}", reject=True)
                for after in ("return;", ""):
                    check(worker + "async void task(){" + body + after + "}", reject=True)

            for after in ("return 0;", "return x;"):
                check(worker + "async i32 task(i32 x){scope{" + pending +
                      "auto g=spawn t;" + jump + "}" + after + "}}", reject=True)

        # Task handles use the same linear state. The awaited handle
        # cannot be consumed a second time by a continue or fallthrough.
        start = "async bool yes(){return true;}async i32 go(){auto t=yes();while(await t){"
        for action in ("break;", "return 42;", "continue;", ""):
            check(start + action + "}return 42;}", reject=action in ("continue;", ""))
    print("Matched owner and task transfers in loop guards, nested exits and rejected backedges")


def short_ownership(cli, zero):
    """Compare the first skipped-path conflict with the taken edge's join."""
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory)/"guard.c100"
        take = "bool take(own i32* p){bool yes=*p>0;free(p);return yes;}"
        pair = "bool pair(i32 n,own i32* p){free(p);return n>0;}"
        entry = "i32 main(){auto p=alloc(1);i32 n=3;"
        src.with_name("items.c100").write_text("module items;pub " + take)

        def check(text, site=None):
            src.write_text("module guard;" + text)
            results = []
            for cc in (zero, cli):
                doc = json.loads(run(cc, "check", src, "--json", status=int(site is not None)))
                assert doc["ok"] == (site is None), (text, doc)
                results.append(doc["revision"])
                if site is not None:
                    d = doc["diagnostics"][0]
                    start = src.read_bytes().index(site.encode())
                    assert (d["code"], d["file"], d["start"], d["end"]) == (
                        "E0500", str(src), start, start + len(site.encode())), (text, site, d)
            assert results[0] == results[1], (text, results)

        for expr in ("false||take(move p)", "true && !take(move p)"):
            for body, site in (
                ("p=alloc(0);", "p=alloc(0);"),
                ("p=alloc(0);continue;", "p=alloc(0);"),
                ("return 4;", "return 4;"),
                ("{i32 y=7;return 8;}", "return 8;"),
                # A read costs an extra event. A tie goes to the join.
                ("return n;", expr),
                ("i32 y=n;return 4;", expr),
                ("break;", expr),
                ("if(n>0){return 4;}", expr),
            ):
                check(take + entry + f"while({expr}){{{body}}}return 0;}}", site)
            check(take + entry + f"if(({expr})){{return 7;}}return 0;}}", "return 7;")
            check(take + entry + f"bool b={expr};return n;}}", "return n;")
            check(take + entry + f"bool b=false;b={expr};return n;}}", expr)
            check(take + entry + f"#check({expr});return n;}}", "return n;")
            # Only an already live destination fails its empty-slot check.
            for prior, expected in (("", "q=alloc(2);"), ("free(q);", expr)):
                check(take + entry + "auto q=alloc(1);" + prior +
                      f"while({expr}){{q=alloc(2);}}return 0;}}", expected)

        for arg in ("n", "1"):
            expr = f"false||pair({arg},move p)"
            check(pair + entry + f"while({expr}){{return n;}}return 0;}}",
                  "return n;" if arg == "n" else expr)
        # A qualified module member lacks the named callee's local read.
        for expr in ("false||items.take(move p)", "false||(items).take(move p)",
                     "false||((items).take)(move p)"):
            check("import items;" + entry + f"while({expr}){{return 3;}}return 0;}}", expr)
        expr = "false||await t"
        check("async bool yes(){return true;}async i32 go(){auto t=yes();" +
              f"while({expr}){{return 3;}}return 0;}}", expr)
        check(take + "bool gate(own i32* p){return false||take(move p);}",
              "return false||take(move p);")
        # The same refusal applies before execution or publication.
        store = "p=alloc(9);"
        check(take + entry + "while(false||take(move p)){" + store + "}return n;}", store)
        begin = src.read_bytes().index(store.encode())
        expected = f"E0500 at [{begin},{begin+len(store)})\n".encode()
        out = src.with_name("keep")
        out.write_bytes(b"previous")
        for args in ([cli, "interpret", src], [cli, "build", src, "-o", out]):
            proc = subprocess.run(args, capture_output=True, timeout=10,
                                  env={"PATH": "/usr/bin:/bin", "C100_LLC": "/missing"})
            assert (proc.returncode, proc.stdout, proc.stderr) == (1, b"", expected), proc
            assert out.read_bytes() == b"previous"

        check(take + entry + "while(take(move p)||false){break;}return n;}")
        check("bool read(i32* x){return *x>0;}" + entry +
              "while(true&&read(p)){break;}free(p);return n;}")
    print("Matched conditional-transfer diagnostics and skipped-path event ordering")


def stalled_backedge(cli, zero):
    """Refute a reachable unchanged counter, keeping uncertain paths unknown."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        src, dep = root / "entry.c100", root / "stalled.c100"
        clause = "#decreases(n)"
        for condition, assignment in (("n>0", ""), ("n>=4", "n=n;"), ("n>0", "n=n-0;"),
                                      ("n==0", "n=n-0;"), ("n<2", "n=n-0;"),
                                      ("n==42", "n=n-0;"), ("42==n", "n=n-0;"),
                                      ("n>0", "n=n+0;"), ("n>0", "n=n*1;"),
                                      ("n>0", "n=0+n;"), ("n>0", "n=1*n;"),
                                      ("n>1", "n=n-0;continue;")):
            code = ("module stalled;/* λ */#terminates void f(u8 n){while(" +
                    condition + ")" + clause + "{" + assignment + "}}")
            for imported in (False, True):
                src.write_text("module entry;import stalled;" if imported else code)
                dep.write_text(code)
                args = ("check", src, "--root", root, "--json")
                a, b = (json.loads(run(exe, *args, status=1)) for exe in (zero, cli))
                assert a == b, (code, a, b)
                summary, detail = a["diagnostics"]
                assert summary["code"] == "E0700" and detail["code"] == "E0701"
                assert detail["message"] == "decreases refuted"
                assert code.encode()[detail["start"]:detail["end"]] == clause.encode()
        for body in ("#requires(n==0){while(n>0)#decreases(n){n=n-0;}}",
                     "{n=0;while(n>0)#decreases(n){n=n-0;}}",
                     "{while(n==42&&n!=42)#decreases(n){n=n-0;}}",
                     "{while(n>0)#decreases(n){if(n>1){n=n-1;continue;}n=n-0;}}",
                     "{while(n>0)#decreases(n){n=n/1;}}",
                     "{while(n==42&&n!=42)#decreases(n){n=0*n;n=n-1;}}",
                     "{n=0;while(n>0)#decreases(n){n=n*0;n=n-1;}}",
                     "{while(n>0)#decreases(n){if(n>0){break;}n=n*0;n=n-1;}}",
                     "#requires(n==0){while(n>0)#decreases(n){n=0*n;n=n-1;}}",
                     "{while(n>0)#decreases(n){n=n-0;n=n-1;}}"):
            src.write_text("module stalled;#terminates void f(u8 n)" + body)
            p = subprocess.run([cli, "check", src, "--json"], capture_output=True, timeout=10)
            data = json.loads(p.stdout)
            assert p.returncode in (0, 1) and data["ok"] == (p.returncode == 0)
            assert not any(d["code"] == "E0701" for d in data["diagnostics"]), (body, data)
    print("Stalled first backedges matched stage zero and excluded unverified paths")


def divisor_trials(cli, zero):
    """Use one consistent first iteration for each zero divisor witness."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "divide.c100"
        for ty in ("u8", "u16", "u32", "u64", "usize"):
            for op in ("/", "%"):
                for action in ("return ", "n="):
                    for guard in ("n>0", "n==0", "n==42", "42==n"):
                        body = f"{action}n{op}0;"
                        path.write_text(f"module divide;/* λ */#terminates {ty} f({ty} n){{"
                                        f"while({guard})#decreases(n){{{body}}}return n;}}")
                        a, b = (json.loads(run(exe, "check", path, "--json", status=1))
                                for exe in (zero, cli))
                        assert a == b, (ty, guard, body, a, b)
                        summary, detail = b["diagnostics"]
                        assert summary["code"] == "E0700" and detail["code"] == "E0701"
                        assert detail["message"] == "nonzero divisor refuted"
                        assert path.read_bytes()[detail["start"]:detail["end"]] == f"n{op}0".encode()
        # No endpoint reaches the division on these paths. A high guard
        # and a low branch must never be combined into a single witness.
        for body in ("{while(n>0)#decreases(n){if(n>0){break;}n=n/0;}}",
                     "{while(n==0)#decreases(n){if(n==0){break;}n=n%0;}}",
                     "{while(n==42)#decreases(n){if(n==42){break;}n=n/0;}}",
                     "{while(n==42&&n!=42)#decreases(n){n=n/0;}}",
                     "{n=0;while(n>0)#decreases(n){n=n/0;}}",
                     "#requires(n==0){while(n>0)#decreases(n){n=n%0;}}"):
            path.write_text("module divide;#terminates void f(u8 n)" + body)
            result = subprocess.run([cli, "check", path, "--json"], capture_output=True, timeout=10)
            data = json.loads(result.stdout)
            assert result.returncode in (0, 1) and data["ok"] == (result.returncode == 0)
            assert not any(d["code"] == "E0701" for d in data["diagnostics"]), (body, data)
    print("Replayed first-iteration division and remainder witnesses")


def empty_guards(cli, zero):
    """Compare exact unsigned endpoints and their reachable neighbours."""
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "empty.c100"
        for ty, maximum in (("u8", 255), ("u16", 65535), ("u32", 2**32-1),
                            ("u64", 2**64-1), ("usize", 2**64-1)):
            for guard in (f"n>{maximum}", f"{maximum}<n", "n<0", "0>n"):
                for test, empty in ((guard, True), (guard.replace(">", ">=").replace("<", "<="), False)):
                    for body in ("n=n/0;", "n=n%0;continue;", "n=n-0;", "n=n*2;",
                                 "n=n+1;", "return n/0;", "n=true;", "n=unknown;"):
                        valid = empty and body not in ("n=true;", "n=unknown;")
                        source.write_text(f"module loops;#terminates {ty} f({ty} n){{while({test})"
                                          f"#decreases(n){{{body}}}return n;}}")
                        status = int(not valid)
                        a, b = (json.loads(run(exe, "check", source, "--json", status=status))
                                for exe in (zero, cli))
                        assert a["ok"] == b["ok"] == valid, (test, body, a, b)
                        if empty:
                            assert a == b, (test, body, a, b)

        # Independently enumerate both byte arguments. The only way
        # to hit the divisor in these bodies involves taking the loop
        # test and missing the break. Keep control-flow joins and
        # writes in the rejected cases.
        for guard, test, prefix, write in (
                ("n==42", "42==n", "", lambda n, m: n),
                ("n>0", "n>0", "", lambda n, m: n),
                ("n>=4", "n>=4", "", lambda n, m: n),
                ("n<8", "n<8", "", lambda n, m: n),
                ("n>m", "n>m", "", lambda n, m: n),
                ("n==m", "m==n", "", lambda n, m: n),
                ("n>=4", "n>4", "", lambda n, m: n),
                ("n>0", "n>0", "n=0;", lambda n, m: 0),
                ("n==42", "n==42", "if(m==1){n=0;}", lambda n, m: 0 if m==1 else n)):
            def holds(expr, n, m):
                return {"n==42": n == 42, "42==n": 42 == n, "n>0": n > 0,
                        "n>=4": n >= 4, "n>4": n > 4, "n<8": n < 8,
                        "n>m": n > m, "n==m": n == m, "m==n": m == n}[expr]

            valid = all(not holds(guard, n, m) or holds(test, write(n, m), m)
                        for n in range(256) for m in range(256))
            for tail in ("n=n/0;", "return n/0;", "n=n%0;continue;"):
                source.write_text("module loops;#terminates u8 f(u8 n,u8 m){"
                                  f"while({guard})#decreases(n){{{prefix}if({test}){{break;}}{tail}}}"
                                  "return n;}")
                for exe in (zero, cli):
                    data = json.loads(run(exe, "check", source, "--json", status=int(not valid)))
                    assert data["ok"] == valid, (guard, test, prefix, tail, data)
        for unreachable in ("n=unknown;", "n=true;", "n=256;"):
            source.write_text("module loops;#terminates u8 f(u8 n){while(n>0)#decreases(n)"
                              "{if(n>0){break;}" + unreachable + "}return n;}")
            a, b = (json.loads(run(exe, "check", source, "--json", status=1))
                    for exe in (zero, cli))
            assert a == b and a["diagnostics"][0]["code"] != "E0700", (unreachable, a, b)

        # An empty inner loop cannot discharge the outer backedge. The
        # marker must also expire at a break and before a later return.
        for body in ("while(n>255)#decreases(n){break;}return n/0;",
                     "while(n>255)#decreases(n){n=n/0;}return n/0;",
                     "while(n>0)#decreases(n){while(n>255)#decreases(n){break;}}return n;",
                     "while(n>255)#decreases(n){}while(n>0)#decreases(n){continue;}return n;",
                     "while(n>254)#decreases(n){n=n/0;}return n;"):
            source.write_text("module loops;#terminates u8 f(u8 n){" + body + "}")
            for exe in (zero, cli):
                data = json.loads(run(exe, "check", source, "--json", status=1))
                assert data["diagnostics"][0]["code"] == "E0700", (body, data)
        source.write_text("module loops;#terminates u8 f(u8 n){while(n>255)#decreases(n)"
                          "{n=n/0;continue;}return n;}i32 main(){#check(f(255)==255);return 42;}")
        for exe in (zero, cli):
            run(exe, "check", source)
        assert run(cli, "interpret", source) == b"42\n"
    print("Checked unsigned guard endpoints, type errors, nested scopes and exits")


def byte_progress(stream):
    """Exhaust the admitted byte values, checking traps before strict progress."""
    updates = []
    for c in (0, 1, 2, 3, 4, 254, 255):
        updates.append((f"n-{c}", lambda n, c=c: n-c))
    for c in (2, 4, 255):
        for d in sorted({1, c-1, c, c+1} - {256}):
            # The intermediate must be representable before the add.
            updates.append((f"(n-{c})+{d}", lambda n, c=c, d=d: n-c+d if n >= c else -1))
    for c in (0, 1, 2, 4, 255):
        updates.append((f"n/{c}", lambda n, c=c: n//c if c else -1))
        updates.append((f"n%{c}", lambda n, c=c: n%c if c else -1))
    # An identity can precede a real decrement. The two zero products
    # instead reach zero immediately and cannot justify subtraction.
    for neutral in ("n-0", "n+0", "0+n", "1*n", "n*1"):
        updates.append((f"({neutral})-1", lambda n: n-1))
    updates.extend([("n*0", lambda n: 0), ("0*n", lambda n: 0),
                    ("(n*0)-1", lambda n: -1), ("(0*n)-1", lambda n: -1)])
    passed = failed = 0
    for op in (">", ">="):
        for c in (0, 1, 2, 3, 4, 253, 254, 255):
            first = c + int(op == ">")
            if first == 256:
                continue
            for expr, update in updates:
                valid = all(0 <= update(n) < n for n in range(first, 256))
                program = (f"module steps;#terminates void f(u8 n){{while(n{op}{c})"
                           f"#decreases(n){{n={expr};}}}}").encode()
                p = subprocess.run([stream, "--check"], input=program, capture_output=True, timeout=10)
                assert p.returncode == int(not valid) and not p.stdout, (program, valid, p)
                if valid:
                    assert not p.stderr, (program, p)
                    passed += 1
                else:
                    assert p.stderr.startswith(b"E0700 at ["), (program, p)
                    failed += 1
    assert (passed, failed) == (258, 282), (passed, failed)


def decreasing_strides(cli, zero):
    """Distinguish safe arithmetic from strict progress using current values."""
    program = """module strides;
#terminates u8 step(u8 n){while(n>3)#decreases(n){n=n-4;}return n;}
#terminates u32 half(u32 n){while(n>0)#decreases(n){n=n/2;}return n;}
#terminates usize rem(usize n){while(n>=4)#decreases(n){n=(n-4)+1;}return n;}
i32 main(){
    #check(step(255)==3);
    #check(half(4294967295)==0);
    #check(rem(127)==1);
    return 42;
}"""
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "strides.c100"

        def compare(source, valid):
            src.write_text(source)
            args = ("check", src, "--json")
            a, b = (json.loads(run(exe, *args, status=int(not valid))) for exe in (zero, cli))
            assert a == b and a["ok"] == valid, (source, a, b)

        compare(program, True)
        assert run(cli, "interpret", src) == b"42\n"
        for ty, maximum in (("u8", 255), ("u16", 65535), ("u32", 2**32-1),
                            ("u64", 2**64-1), ("usize", 2**64-1)):
            for condition, update, valid in (
                    ("n>=2", "n-2", True), ("n>1", "n-2", True),
                    ("n>=5", "n-4", True), ("n>0", "n-n", True),
                    ("n>0", "n/2", True), ("n>=2", "n%2", True),
                    (f"n>{maximum-1}", f"n-{maximum}", True),
                    ("n>0", "n-2", False), ("n>=1", "n-2", False),
                    ("n>=0", "n/2", False), ("n>0", "n/1", False),
                    ("n>0", "n%2", False)):
                compare(f"module strides;#terminates {ty} f({ty} n){{while({condition})"
                        f"#decreases(n){{n={update};}}return n;}}", valid)
            for condition, body, valid in (
                    ("n==42", "return n+1;", True), ("42==n", "return n+1;", True),
                    (f"n<={maximum-1}", "return n+1;", True),
                    ("n==42", "n=0*n;n=n-1;", False), ("n==42", "n=n-43;", False),
                    ("n>0", "n=0-n;", False), ("n>0", "return 0-n;", False),
                    ("n>0", "n=0;n=n-1;", False), ("n==42", "n=1;n=n-2;", False),
                    ("n==42", "n=0;return n-1;", False), ("n==42", "n=0;n=n-2;", False),
                    ("n==42", "n=0;return n%0;", False), ("n==42", "n=0;return 1/n;", False),
                    ("n==42", "n=0;n=n/0;", False), ("n==42", "n=0;return n-n;", True),
                    ("n>=0", "n=n-1;", False)):
                compare(f"module strides;#terminates {ty} f({ty} n){{while({condition})"
                        f"#decreases(n){{{body}}}return n;}}", valid)
            for rhs in ("n-0", "0+n", "n+0", "1*n", "n*1", "0*n", "n*0"):
                reset = rhs in ("0*n", "n*0")
                for tail in ("", "n=n-1;"):
                    compare(f"module strides;#terminates void f({ty} n){{while(n>0)"
                            f"#decreases(n){{n={rhs};{tail}}}}}", reset != bool(tail))
            for guard, expr in (("n<m", "1+n"), (f"n<{maximum}", "1+n"),
                                ("m>=n", "n+(m-n)"), ("m>=n", "(m-n)+n"),
                                ("n==m", "n+(m-n)"), ("n==0", "n+m"),
                                ("n<=0", "m+n"), ("n==0", "(n+m)-m")):
                compare(f"module strides;#terminates {ty} f({ty} n,{ty} m){{"
                        f"while({guard})#decreases(n){{return {expr};}}return n;}}", True)
        # An apparently cancelling expression must still check its
        # intermediate results and use the very same offset snapshot.
        for guard, body in (("n>m", "return n+(m-n);"),
                            ("n<=m", "return m+(m-n);"),
                            ("n>=m", "return n+(m-n);"),
                            ("n==0", "n=1;return n+m;"),
                            ("n<=0", "n=m;return m+n;"),
                            ("n<m", "n=255;return 1+n;"),
                            ("n<255", "if(m>0){n=255;}return 1+n;"),
                            ("n>=0", "return (n+m)-m;")):
            src.write_text(f"module strides;#terminates u8 f(u8 n,u8 m){{"
                           f"while({guard})#decreases(n){{{body}}}return n;}}")
            for exe in (zero, cli):
                report = json.loads(run(exe, "check", src, "--json", status=1))
                assert report["diagnostics"][0]["code"] == "E0700", (guard, body, report)
        # A write to another binding cannot reset n. Do not splice
        # together the two sides of a branch or skip an intervening write.
        for body in ("m=0;return 1/n;", "n=0;n=1;return 1/n;",
                     "if(m==1){n=0;return 1;}return 1/n;",
                     "n=0;return n-n;", "n=1;return n-1;"):
            src.write_text("module strides;#terminates u8 f(u8 n,u8 m){"
                           "while(n==42)#decreases(n){" + body + "}return n;}")
            result = subprocess.run([cli, "check", src, "--json"], capture_output=True, timeout=10)
            assert result.returncode in (0, 1)
            assert all(d["code"] != "E0701" for d in json.loads(result.stdout)["diagnostics"]), body
        # Even a zero product evaluates both operands. Rebinding a factor
        # or offset must lose the previous identity.
        for body in ("n=(n+1)*0;", "n=0*(n/0);", "n=(n-2)*0;", "n=0*(n-2);",
                     "u8 z=0;z=1;n=n+z;n=n-1;", "u8 d=1;d=0;n=n*d;n=n-1;"):
            src.write_text("module strides;#terminates void f(u8 n){while(n>0)"
                           "#decreases(n){" + body + "}}")
            for exe in (zero, cli):
                report = json.loads(run(exe, "check", src, "--json", status=1))
                assert report["diagnostics"][0]["code"] == "E0700", (body, report)
        # Reassigning the divisor or decrement invalidates the old snapshot.
        for update in ("n=n-0;", "n=n/0;", "u32 d=2;d=0;n=n-d;", "u32 d=2;d=1;n=n/d;",
                       "u32 d=2;d=3;n=n-d;", "n=n-2;n=n+2;"):
            src.write_text("module strides;#terminates void f(u32 n){while(n>=2)"
                           "#decreases(n){" + update + "}}")
            for exe in (zero, cli):
                report = json.loads(run(exe, "check", src, "--json", status=1))
                assert report["diagnostics"][0]["code"] == "E0700", (update, report)
    byte_progress(cli.with_name("c100-ir"))
    print("Checked strict subtraction and halving across all unsigned widths")


def termination_cycles(cli, zero):
    """Report all blocked promises, in source order, up to 100 rows."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "app.c100"

        def compare(body, count):
            path.write_text("module app; /* λ */\r\n" + body)
            expected, actual = [json.loads(run(cc, "check", path, "--json", status=int(count>0)))
                                for cc in (zero, cli)]
            assert expected == actual, (body[:150], expected["diagnostics"][:6], actual["diagnostics"][:6])
            rows = actual["diagnostics"]
            assert len(rows) == min(count * 2, 100)
            for graph, term in zip(rows[::2], rows[1::2]):
                assert graph["message"] == "acyclic call graph unknown"
                assert term["message"] == "termination unknown"
                assert (graph["start"], graph["end"]) == (term["start"], term["end"])

        def worker(name, expr, promised=True):
            flags = "#pure #terminates " if promised else "#pure "
            return f"{flags}u32 {name}(u32 x){{return {expr};}}\n"

        a, b = worker("a", "b(x)"), worker("b", "a(x)")
        compare(a + b, 2)
        compare(b + worker("id", "x") + a, 2)
        compare(worker("caller", "a(x)") + a + b, 3)
        compare(a + worker("b", "a(x)", False), 1)
        compare(a + worker("b", "x"), 0)

        # The same call can require two different obligations. Reversing
        # declarations also reverses the traversal order at that span.
        guarded = a.replace("{", "#requires(x <= 4294967290){")
        inferred = worker("b", "a(x)", False)
        for graph, count in [(guarded + b, 6), (b + guarded, 6),
                             (guarded + inferred, 3), (inferred + guarded, 3),
                             (guarded + b.replace("{", "#requires(x <= 2){"), 7),
                             (guarded + b + worker("c", "b(x)"), 9)]:
            path.write_text("module app; /* λ */\r\n" + graph)
            expected, actual = [json.loads(run(cc, "check", path, "--json", status=1))
                                for cc in (zero, cli)]
            assert actual == expected, (graph, expected, actual)
            assert len(actual["diagnostics"]) == count, actual
        for n in (49, 50, 51):
            compare("".join(worker(f"f{i}", f"f{i}(x)") for i in range(n)), n)
        # A cycle in a dependency and another in its importer retain
        # independent file-relative spans and the graph's report order.
        path.with_name("graph.c100").write_text("module graph; " + a + b)
        path.write_text("module app; import graph; " + worker("local", "local(x)"))
        expected, actual = [json.loads(run(cc, "check", path, "--json", "--root", path.parent, status=1))
                            for cc in (zero, cli)]
        assert actual == expected and len(actual["diagnostics"]) == 6


def secondary_proof_messages(cli, zero):
    """The unproved summary and the underlying obligation are independent."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        src = root / "app.c100"
        dep = root / "dep.c100"
        for body, site, message in (
            ("i32 f(i32 n){return n + 1;}", "n + 1", "overflow unknown"),
            ("u8 f(u8 n){return n*2;}", "n*2", "overflow unknown"),
            ("u8 f(u8 n){return n-1;}", "n-1", "overflow unknown"),
            ("u8 f(){return 255+1;}", "255+1", "overflow refuted"),
            ("i32 f(){return 1/0;}", "1/0", "nonzero divisor refuted"),
            ("i32 f() #ensures(result==1){return 0;}", "#ensures(result==1)", "ensures refuted"),
            ("void f(u8 n){#check(n==0);}", "#check(n==0);", "check unknown"),
            ("void f(u32 n){while(n>0)#decreases(n){break;}#check(n==0);}",
             "#check(n==0);", "check unknown"),
            ("i32 f(i32 n){return f(n);}", "#terminates i32 f(i32 n){return f(n);}", "termination unknown"),
        ):
            for imported in (False, True):
                target = dep if imported else src
                if imported:
                    src.write_text("module app; import dep;")
                target.write_text(f"module {target.stem}; #terminates {body}")
                args = ("check", src, "--root", root, "--json")
                data = json.loads(run(cli, *args, status=1))
                ref = json.loads(run(zero, *args, status=1))
                assert data == ref, (body, data, ref)
                summary, detail = data["diagnostics"]
                assert summary["code"] == "E0700" and detail["message"] == message
                assert detail["file"] == str(target)
                assert target.read_bytes()[detail["start"]:detail["end"]] == site.encode(), detail
        for body in ("u8 f(u8 n){if(n<255){return n+1;}return n;}",
                     "i32 f() #ensures(result==1){return 1;}"):
            src.write_text("module app; #terminates " + body)
            assert run(cli, "check", src, "--json") == run(zero, "check", src, "--json")
        # A conditional, a parameter and an earlier call do not establish
        # a reachable counterexample to a postcondition or an arithmetic guard.
        for body in ("i32 f(i32 n) #ensures(result==1){return n;}",
                     "i32 f(bool b){if(b){return 1/0;}return 0;}",
                     "i32 f(){u8 x=0;return 1/0;}"):
            src.write_text("module app; #terminates " + body)
            data = json.loads(run(cli, "check", src, "--json", status=1))
            assert all(d["code"] != "E0701" for d in data["diagnostics"]), data
        # Replay a first-loop overflow only after evaluating the actual
        # loop test and the short-circuit guard at a concrete argument.
        loop = ("module app; #terminates u8 f(u32 cap) {u8 i=1;u8 a=254;u8 b=2;"
                "while (i>0) #decreases(i) {if(cap<254||2>cap-254){return 0;}"
                "return a+b;}return 0;}")
        for op in ("a+b", "b+a", "a*b", "a+2"):
            src.write_text(loop.replace("a+b", op))
            args = ("check", src, "--json")
            data = json.loads(run(cli, *args, status=1))
            assert data == json.loads(run(zero, *args, status=1)), data
            summary, detail = data["diagnostics"]
            assert summary["code"] == "E0700" and detail["code"] == "E0701"
            assert detail["message"] == "overflow refuted"
            assert src.read_bytes()[detail["start"]:detail["end"]] == op.encode()
        for changed in (loop.replace("i=1", "i=0"), loop.replace("i>0", "false"),
                        loop.replace("cap<254", "cap>=254"),
                        loop.replace("while", "a=0;while"),
                        loop.replace("return a+b", "b=0;return a+b"),
                        loop.replace("u32 cap", "u8 cap").replace("cap<254", "cap>=254"),
                        loop.replace("u32 cap)", "u32 cap) #requires(cap<254)"),
                        loop.replace("return a+b", "if(false){return a+b;}return 0")):
            src.write_text(changed)
            result = subprocess.run([cli, "check", src, "--json"], capture_output=True, timeout=15,
                                    env={"PATH": "", "LC_ALL": "C"})
            assert result.returncode in (0, 1) and not result.stderr, result
            assert all(d["code"] != "E0701" for d in json.loads(result.stdout)["diagnostics"]), changed
        # Only exact, current snapshots justify arithmetic. A narrow
        # destination, a write or a joined branch can invalidate the bound.
        for ty, left, right, expr, expected in (
            ("u8", 254, 1, "a+1", True),
            ("u8", 255, 1, "a+1", False),
            ("u8", 254, 1, "a+b", True),
            ("u8", 254, 2, "a+b", False),
            ("u8", 127, 2, "b*a", True),
            ("u8", 128, 2, "b*a", False),
            ("u16", 254, 2, "a+b", True),
            ("u32", 65536, 65535, "a*b", True),
            ("u32", 65536, 65536, "a*b", False),
            ("u64", 18446744073709551614, 1, "a+b", True),
            ("u64", 18446744073709551615, 1, "a+b", False),
            ("u64", 18446744073709551615, 0, "a*b", True),
        ):
            src.write_text(f"module app; #terminates {ty} f() {{u8 i=1;{ty} a={left};{ty} b={right};"
                           f"while(i>0)#decreases(i){{return {expr};}}return 0;}}")
            for exe in (zero, cli):
                run(exe, "check", src, "--json", status=int(not expected))
        for mutation in ("a=255;", "if(change){a=255;}", "if(change){b=2;}"):
            src.write_text("module app; #terminates u8 f(bool change){u8 i=1;u8 a=254;u8 b=1;"
                           + mutation + "while(i>0)#decreases(i){return a+b;}return 0;}")
            for exe in (zero, cli):
                run(exe, "check", src, "--json", status=1)
        # The previous iteration writes a, so its initial value cannot
        # establish a bound on the second trip through the loop.
        src.write_text("module app; #terminates u8 f(){u8 i=2;u8 a=254;"
                       "while(i>0)#decreases(i){a=a+1;i=i-1;}return a;}")
        args = ("check", src, "--json")
        data = json.loads(run(cli, *args, status=1))
        assert data == json.loads(run(zero, *args, status=1)), data
        summary, detail = data["diagnostics"]
        assert detail["code"] == "E0700" and detail["message"] == "overflow unknown"
        assert src.read_bytes()[detail["start"]:detail["end"]] == b"a+1"
        # A literal comparison after loop framing can exclude a return.
        # Try both arms, all three orderings and every unsigned comparison.
        for op in ("<", "<=", ">", ">=", "==", "!="):
            for value in (0, 1, 2):
                truth = {"<": value < 1, "<=": value <= 1, ">": value > 1,
                         ">=": value >= 1, "==": value == 1, "!=": value != 1}[op]
                for first in (False, True):
                    yes, no = ("a+1", "0") if first else ("0", "a+1")
                    src.write_text("module app; #terminates u8 f(){u8 i=1;u8 a=255;"
                                   f"u8 v={value};while(i>0)#decreases(i){{if(v{op}1){{"
                                   f"return {yes};}}return {no};}}return 0;}}")
                    for exe in (zero, cli):
                        run(exe, "check", src, "--json", status=int(truth == first))
        for body in (
            "while(false)#decreases(i){return a+1;}return 0;",
            "i=0;while(i>0)#decreases(i){return a+1;}return 0;",
            "while(i>0)#decreases(i){if(true){return 0;}return a+1;}return 0;",
        ):
            src.write_text("module app; #terminates u8 f(){u8 a=255;u8 i=1;" + body + "}")
            for exe in (zero, cli):
                run(exe, "check", src, "--json")
        # The excluded path must not survive an alternate branch, join,
        # break, enclosing loop exit, write or backedge.
        for body in (
            "while(i>0)#decreases(i){if(false){return 0;}return a+1;}return 0;",
            "while(i>0)#decreases(i){if(false){a=0;}return a+1;}return 0;",
            "while(i>0)#decreases(i){if(true){break;}return 0;}return a+1;",
            "while(false)#decreases(i){return 0;}return a+1;",
            "if(change){i=0;}while(i>0)#decreases(i){return a+1;}return 0;",
            "while(i>0)#decreases(i){if(i==1){return a+1;}i=i-1;}return 0;",
            "while(i>0)#decreases(i){if(false){return 0;}#check(false);return 0;}return 0;",
        ):
            src.write_text("module app; #terminates u8 f(bool change){u8 a=255;u8 i=2;" + body + "}")
            for exe in (zero, cli):
                run(exe, "check", src, "--json", status=1)
    print("Matched ordered termination summaries, checked sites and eager counterexamples")


def effect_obligation_messages(cli, zero):
    """The primary message must identify the obligation at the existing span."""
    stalled_backedge(cli, zero)
    empty_guards(cli, zero)
    divisor_trials(cli, zero)
    decreasing_strides(cli, zero)
    termination_cycles(cli, zero)
    secondary_proof_messages(cli, zero)
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "case.c100"

        def diagnostic(body, code, message, compare=True):
            src.write_text("module sample; " + body)
            def check(exe):
                return json.loads(run(exe, "check", src, "--json", status=1))
            data = check(cli)
            first = data["diagnostics"][0]
            assert (first["code"], first["message"]) == (code, message), (body[:120], first)
            if compare:
                reference = check(zero)
                assert data["revision"] == reference["revision"]
                assert first == reference["diagnostics"][0], (first, reference)
            return src.read_bytes()[first["start"]:first["end"]]

        for flags, promise in (("#pure", "#pure"), ("#effects()", "#effects"),
                               ("#effects(io)", "#effects"), ("#noalloc #noblock", "#noalloc"),
                               ("#noblock", "#noblock")):
            diagnostic(flags + " i32 bad(fn()->i32 op){return op();}", "E0600",
                       f"Function violates its {promise} promise")
        diagnostic("type Op=fn()->i32 #pure; i32 k(){free(alloc(1));return 0;}"
                   "i32 f(){Op a=k;return a();}", "E0600", "Incompatible function effects")
        diagnostic("#effects(bad) void f(){}", "E0600", "Unknown effect 'bad'")
        diagnostic("#effects(clock,clock) void f(){}", "E0600", "Duplicate effect 'clock'")
        diagnostic("void f(bool x){#prove(x);}", "E0700", "prove unknown")
        diagnostic("void f(f64 x){#prove(x==x);}", "E0700", "prove unknown")
        diagnostic("async i32 f(bool x){#prove(x);return 1;}", "E0700", "prove unknown")
        diagnostic("#pure #terminates u8 f(u8 n){return n+1;}", "E0700", "termination unknown")
        diagnostic("#pure #terminates i32 f(i32 n){return f(n);}", "E0700", "acyclic call graph unknown")
        diagnostic("void f(Option<u32> x,u32 n){while(n>0)#decreases(n){"
                   "match(x){Some(k)=>{n=n-1;}None=>{}}}}", "E0700", "decreases unknown")
        diagnostic("void f(u32 n){while(n>0)#decreases(n){}}", "E0701", "decreases refuted")
        for op in ("/", "%"):
            diagnostic(f"void f(u32 n){{#prove(n{op}0>0);}}", "E0701", "nonzero divisor refuted")
        diagnostic("void f(){#prove(false);}", "E0701", "prove refuted")
        # Preserve fallback wording when a token is too long to quote or
        # the failure concerns a subexpression rather than the whole claim.
        token = "z" * 4097
        assert diagnostic("#effects(" + token + ") void f(){}", "E0600",
                          "Effect restriction violated", False) == token.encode()
        assert diagnostic("void f(u32 n,u32 x){#prove(n+x>0);}", "E0700",
                          "Required proof not established", False) == b"n+x"
    print("Standalone effect promises and proof obligation messages matched their source spans")


def proof_errors(cli, zero):
    """Exercise both the temporary-lock and supplied-lock rejection paths."""
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        root = folder/'Dép "X"\n\\'
        (root/"sub").mkdir(parents=True)
        src = folder/'source \t"A" 🔎.c100'
        dep = root/"sub/value.c100"
        pin = folder/"pin"
        entry = "module entry; import sub.value; // λ\r\ni32 main(){return value.answer();}\n"
        helper = "module sub.value; // λ\r\npub i32 answer(){return 42;}\n"
        args = (src, "--root", root)
        src.write_text(entry)
        dep.write_text(helper)
        run(cli, "lock", *args, "-o", pin)
        original = pin.read_bytes()

        def rejected(path, code, token, *, pinned):
            options = ("--locked", pin) if pinned else ()
            for switches in ((), ("--strict",), ("--timeout", "0")):
                cmd = ("prove", *args, "--json", *switches, *options)
                direct, ref = [json.loads(run(cc, *cmd, status=1)) for cc in (cli, zero)]
                for report in (direct, ref):
                    assert report["schema"] == 1 and not report["ok"] and "inventory" not in report
                    first = report["diagnostics"][0]
                    assert first["severity"] == "error" and first["message"]
                    assert (first["file"], first["code"]) == (str(path), code), first
                    assert path.read_bytes()[first["start"]:first["end"]] == token, first
                assert direct["revision"] == ref["revision"]
                for key in ("start", "end"):
                    assert direct["diagnostics"][0][key] == ref["diagnostics"][0][key]
                if code == "E0600":
                    assert direct == ref
                if not switches:
                    out = folder/"unpublished"
                    named = run(cli,*cmd,"--certify","main","-o",out,status=1)
                    assert json.loads(named)==direct and not out.exists(), (named,direct,pinned)

        # Locks cover the root's module/import names and complete imported
        # bytes. A valid dependency pin cannot authorize a foreign call.
        foreign = "#extern_c i32 step(i32 x);"
        for pinned in (False, True):
            src.write_text(entry.replace("i32 main", foreign+" i32 main"))
            run(cli, "check", *args, "--json")
            rejected(src, "E0600", foreign.encode(), pinned=pinned)
            src.write_text(entry.replace("value.answer()", "false"))
            rejected(src, "E0400", b"false", pinned=pinned)
            src.write_text(entry.replace("return value.answer();", "#prove(false);return 0;"))
            # The standalone mandatory pass runs before optional inventory
            # limits, including a zero budget. A refusal has no partial graph.
            mandatory = json.loads(run(cli, "check", *args, "--json", status=1))
            assert mandatory["diagnostics"][0]["code"] == "E0701"
            options = ("--locked", pin) if pinned else ()
            for switches in ((), ("--strict",), ("--timeout", "0")):
                failure = run(cli, "prove", *args, "--json", *switches, *options, status=1)
                assert json.loads(failure) == dict(mandatory, partial=True, refuted=1)
            src.write_text(entry)
            dep.write_text(helper.replace("42", "@"))
            rejected(dep, "E0001", b"@", pinned=pinned)
            dep.write_text(helper)

        dep.write_text(helper.replace("42", "false"))
        rejected(dep, "E0400", b"false", pinned=False)
        rejected(src, "E0304", b"", pinned=True)
        assert pin.read_bytes() == original
        # Supply the canonical bytes for the type-invalid dependency to
        # reach semantic validation even in the pinned inventory pass.
        before, after = helper.encode(), dep.read_bytes()
        def record(data):
            return str(len(data)).encode()+b"\n"+data
        assert original.count(record(before)) == 1
        pin.write_bytes(original.replace(record(before), record(after)))
        rejected(dep, "E0400", b"false", pinned=True)

        dep.write_text(helper)
        pin.write_bytes(original)
        src.write_text(entry+"void guarded(bool x){#check(x);}")
        # A completed strict inventory with an unresolved check is a
        # status-1 report, not a source error. Keep all obligations.
        for options in ((), ("--locked", pin)):
            report = json.loads(run(cli, "prove", *args, "--json", "--strict", *options, status=1))
            assert report["inventory"]["enforcement"]["blocked"] == 1 and not report["ok"]

        # Force a change between the failed lock attempt and diagnostic
        # replay. A different error, a new span and a passing recheck
        # must all preserve rejection without reporting the changed input.
        proxy = folder/"bin"
        proxy.mkdir()
        shutil.copy2(cli, proxy/"c100")
        (proxy/"c100-plan").symlink_to(cli.with_name("c100-plan"))
        ir = proxy/"c100-ir"
        ir.write_text("#!/bin/sh\n"
                      'if [ "$1" = --check-json ]; then\n'
                      f"  cp {shlex.quote(str(folder/'edit'))} {shlex.quote(str(dep))}\n"
                      "fi\n"
                      f'exec {shlex.quote(str(cli.with_name("c100-ir")))} "$@"\n')
        ir.chmod(0o700)
        for replacement in ("@", " false", "42"):
            dep.write_text(helper.replace("42", "false"))
            (folder/"edit").write_text(helper.replace("42", replacement))
            failure = json.loads(run(proxy/"c100", "prove", *args, "--json", status=1))
            assert failure == {"schema": 1, "revision": None, "ok": False, "diagnostics": []}
            dep.write_text(helper.replace("42", "false"))
            out = folder/"kept"
            out.write_bytes(b"old proof")
            named = run(proxy/"c100","prove",*args,"--certify","main","-o",out,"--json",status=1)
            assert json.loads(named)==failure and out.read_bytes()==b"old proof"
    print("Matched file proof errors, foreign import refusals, imported spans and pin precedence")


def strict_certificates(cli, zero):
    """Strict verification applies to the entire graph, including on a cache hit."""
    with tempfile.TemporaryDirectory(prefix='strict " ] λ ') as temp:
        folder = Path(temp)
        src, dep, pin = (folder/name for name in ("root.c100", "leaf.c100", "pin"))
        cert, cache = folder/"artifact", folder/"cache"
        root = (ROOT/"examples/midpoint.c100").read_text().replace("module demo;", "module demo;import leaf;")
        helper = "module leaf;pub i32 harmless(){return 1;}"
        src.write_text(root)
        dep.write_text(helper)
        run(cli, "lock", src, "-o", pin)
        locked, cached = ("--locked", pin), ("--proof-cache", cache)
        issue = ("--certify", "midpoint", "-o", cert)
        scan = ("--certificate-coverage",)
        for cc in (zero, cli):
            assert json.loads(run(cc, "prove", src, *issue, "--strict", "--json"))["certificate"]=="checked"
            if cc == zero:
                original = cert.read_bytes()
            assert original == cert.read_bytes()
            coverage = run(cc, "prove", src, *scan, "--json", *locked)
            assert json.loads(run(cc, "prove", src, "--strict", *scan, "--json", *locked)) == json.loads(coverage)
        args = ("prove", src, *issue, *cached, *locked, "--strict", "--json")
        for hit in (False, True):
            assert json.loads(run(cli, *args))["cacheHit"] is hit

        def state():
            return {p:(p.read_bytes(), p.stat().st_mtime_ns) for p in cache.iterdir()}
        saved = state()
        cert.write_bytes(b"previous")

        def refused(path, code, options):
            for extra in (scan, issue, (*issue, *cached)):
                args = ("prove", src, "--strict", "--json", *options, *extra)
                actual = json.loads(run(cli, *args, status=1))
                if extra == scan or extra == issue:
                    ref = json.loads(run(zero, *args, status=1))
                    if code == "E0304":
                        ref["diagnostics"][0]["message"] = "Dependency lock mismatch"
                    assert actual == ref, (actual, ref)
                d, = actual["diagnostics"]
                assert (d["file"], d["code"]) == (str(path), code)
                assert cert.read_bytes() == b"previous" and state() == saved

        bad = "void fail(bool x){#check(x);}"
        src.write_text(root + bad)
        refused(src, "E0700", locked)
        plain = subprocess.run([cli, "prove", src, *issue, "--strict"], capture_output=True, timeout=15)
        assert plain.returncode == 1 and not plain.stdout and plain.stderr and cert.read_bytes() == b"previous"
        src.write_text(root + bad.replace("check(x)", "check(false)"))
        refused(src, "E0701", ())
        src.write_text(root)
        dep.write_text(helper + bad)
        refused(src, "E0304", locked)
        refused(dep, "E0700", ())
        dep.write_text(helper)

        # A silent worker or a change after a successful pass must never
        # publish stale evidence, coverage or new proof-cache records.
        package = folder/"install/bin"
        package.mkdir(parents=True)
        for name in ("c100", "c100-plan"):
            shutil.copy2(cli.with_name(name), package/name)
        worker = package/"c100-ir"
        real = shlex.quote(str(cli.with_name("c100-ir")))
        for mode, target, option in (("--inventory-strict-locked", None, (*issue, *cached)),
                                     ("--certificate-coverage-project-locked", None, scan),
                                     ("--inventory-strict-locked", src, issue),
                                     ("--replay-proof-project-locked", dep, (*issue, *cached)),
                                     ("--certificate-coverage-project-locked", dep, scan)):
            alter = f'printf " " >> {shlex.quote(str(target))}' if target else "exit 0"
            action = f'if [ "$1" = {mode} ]; then {alter}; fi\n'
            body = f'{real} "$@"\n'+action if target else action+f'exec {real} "$@"\n'
            worker.write_text("#!/bin/sh\nset -e\n" + body)
            worker.chmod(0o700)
            result = subprocess.run([package/"c100", "prove", src, "--strict", "--json", *option],
                                    capture_output=True, timeout=15)
            assert result.returncode == 2 and not result.stdout and result.stderr, (mode, result)
            assert cert.read_bytes() == b"previous" and state() == saved
            src.write_text(root)
            dep.write_text(helper)

        # The private byte copy cannot stand in for an installed module.
        library = cli.parent.parent/"std/mem.c100"
        for extra in ((), ("--strict", *cached)):
            result = run(cli, "prove", library, "--certify", "equal", "-o", cert, "--json", *extra)
            assert json.loads(result)["certificate"] == "checked"
            run(cli, "replay-proof", library, "equal", cert)
        fake = folder/"mem.c100"
        fake.write_bytes(library.read_bytes())
        denied = run(cli, "prove", fake, "--strict", "--certify", "equal", "-o", cert, "--json", status=1)
        assert json.loads(denied)["diagnostics"][0]["code"] == "E0302"
    print("Standalone strict certificates and coverage retained diagnostics, graph identity and cache isolation")


def strict_receipts(cli):
    """Only a complete successful strict check can authorize later workers."""
    with tempfile.TemporaryDirectory(prefix="strict gate ") as temp:
        folder = Path(temp)
        package = folder / "bin"
        package.mkdir()
        for name in ("c100", "c100-plan"):
            shutil.copy2(cli.with_name(name), package / name)
        real = cli.with_name("c100-ir")
        src = folder / "main.c100"
        pin, cert, cache = folder / "pin", folder / "artifact", folder / "cache"
        source = (ROOT / "examples/midpoint.c100").read_text()
        src.write_text(source)
        run(cli, "lock", src, "-o", pin)
        issue = ("--certify", "midpoint", "-o", cert)
        strict = "--inventory-strict-locked"

        def inventory(option, mode=strict, status=0):
            return run("/bin/sh", "-c",
                       'exec 3<"$1" 4<"$2" 5<"$3" <"$4"; exec "$0" "$5" "$6" "$4" "$1" "$2"',
                       real, folder, cli.parent.parent, pin, src, mode, option, status=status)

        full = run(cli, "prove", src, "--strict", "--locked", pin, "--json")
        assert full == inventory("0")
        report = json.loads(full)
        receipt = inventory("1")
        summary = json.loads(receipt)
        assert summary["revision"] == report["revision"]
        assert summary["goals"] == len(report["obligations"]) > 0
        assert summary["symbolic"] == report["inventory"]["symbolic"]
        for mode in ("--inventory-locked", "--inventory-expired-locked"):
            assert not inventory("1", mode, 2)
        assert not inventory("2", status=2)
        src.write_text(source + "// different revision\n")
        old = inventory("1")
        assert old != receipt
        for assertion in ("x", "false"):
            src.write_text(source + "void blocked(bool x){#check(" + assertion + ");}")
            blocked = inventory("1", status=1)
            assert blocked == inventory("0", status=1)
            assert not json.loads(blocked)["ok"]
        src.write_text(source)

        # A worker returning a zero status with the wrong receipt used
        # to admit issuance and coverage. Stop before even opening a cache.
        worker = package / "c100-ir"
        response = folder / "response"
        called = folder / "called"
        worker.write_text(f'''#!/bin/sh
case "$1" in
    --inventory-strict-locked) exec cat {shlex.quote(str(response))} ;;
    --certify-*|--certificate-coverage-*|--proof-goals-*) : > {shlex.quote(str(called))} ;;
esac
exec {shlex.quote(str(real))} "$@"
''')
        worker.chmod(0o700)
        cert.write_bytes(b"original")
        edits = [(b'"ok":true', b'"ok":false'), (b'"strict":true', b'"strict":false'),
                 (b'"timeout":false', b'"timeout":true'), (b'"obligationVersion":1', b'"obligationVersion":2')]
        count = summary["goals"]
        for key in ("goals", "proved", "total"):
            edits.append((f'"{key}":{count}'.encode(), f'"{key}":{count - 1}'.encode()))
        for key in ("refuted", "unknown", "unsupported", "timeout", "inconclusive", "guarded", "blocked"):
            edits.append((f'"{key}":0'.encode(), f'"{key}":1'.encode()))
        choices = (issue, (*issue, "--proof-cache", cache), ("--certificate-coverage",))
        bad = [old, blocked, full, receipt[:-1], receipt + b"\0", receipt * 2]
        bad.extend(receipt.replace(old, new) for old, new in edits)
        for i, payload in enumerate(bad):
            assert payload != receipt
            response.write_bytes(payload)
            result = subprocess.run([package / "c100", "prove", src, "--strict", "--json",
                                     "--locked", pin, *choices[i % len(choices)]],
                                    capture_output=True, timeout=15)
            assert result.returncode == 2 and not result.stdout and result.stderr, (payload, result)
            assert cert.read_bytes() == b"original" and not cache.exists() and not called.exists()

        # A valid graph can have a formula report over the 4 MiB planner
        # input limit. The private receipt is independent of its size.
        src.write_text(source + "".join("void test%d(){" % i + "#check(true);" * 16 + "}\n"
                                        for i in range(400)))
        assert len(inventory("0")) > 4194304
        assert json.loads(inventory("1"))["goals"] == 6400 + summary["goals"]
        result = run(cli, "prove", src, "--strict", "--json", "--locked", pin, *issue)
        assert json.loads(result)["certificate"] == "checked" and cert.read_bytes() != b"original"
    print("Strict inventory receipts rejected stale, unproved and malformed approvals")


def certificate_refusals(cli,zero):
    """Keep diagnostics, claims and checked counterexamples distinct."""
    from test_numerical_profile import Binary

    with tempfile.TemporaryDirectory(prefix="certificate refusal ") as temp:
        folder = Path(temp)
        src = folder/'root "λ".c100'
        artifact, pin, cache = folder/"artifact", folder/"pin", folder/"cache"
        artifact.write_bytes(b"previous")
        frozen = b"previous"

        def issue(cc,name,extra=()):
            data = run(cc,"prove",src,"--certify",name,"-o",artifact,*extra,"--json",status=1)
            assert artifact.read_bytes()==frozen
            doc = json.loads(data)
            assert not doc["ok"] and not doc.get("native_code") and not doc.get("whole_program")
            return doc

        def same(name,extra=()):
            direct = issue(cli,name,extra)
            expected = issue(zero,name,extra)
            if "trusted" in expected:
                assert "C100 stream checker" in direct.pop("trusted")
                assert "C100 checker and interpreter" in expected.pop("trusted")
            assert direct==expected, (direct,expected)
            return direct

        src.write_text("module demo;i32 main(){return 0;}")
        assert same("main")["certificate"]=="unsupported"
        assert same("missing")["function"] is None
        cached = ("--proof-cache",cache)
        async_source = (ROOT/"examples/async.c100").read_text()
        src.write_text(async_source)
        assert same("answer")["function"]=="answer"
        # Do not let a valid dependency pin, or a warm cache hit,
        # authorize a source declaring a foreign call.
        good = (ROOT/"examples/midpoint.c100").read_text()
        src.write_text(good)
        run(cli,"lock",src,"-o",pin)
        success = ("prove",src,"--certify","midpoint","-o",artifact,"--json",*cached)
        assert not json.loads(run(cli,*success))["cacheHit"]
        frozen = artifact.read_bytes()
        saved = {p:p.read_bytes() for p in cache.iterdir()}
        src.write_text(good.replace("module demo;", "module demo; #extern_c i32 foreign(i32 x);"))
        for options in ((),("--locked",pin)):
            failure = same("midpoint",options)
            assert failure["diagnostics"][0]["code"]=="E0600"
            assert issue(cli,"midpoint",(*options,*cached))==failure
        assert saved=={p:p.read_bytes() for p in cache.iterdir()}
        # The 8 KiB failure is measured against the whole artifact.
        # Verify the original name, source span and explicit trust list.
        huge = "f"*8192
        src.write_text(good.replace("midpoint",huge))
        for extra in ((),cached):
            reports = []
            for cc in (cli,zero):
                opts = ("--proof-cache",folder/"oracle") if extra and cc==zero else extra
                data = run(cc,"prove",src,"--certify",huge,"-o",artifact,*opts,"--json",status=2)
                row = json.loads(data)
                assert row["certificate"]=="tool failure" and row["checked"]==[]
                assert row["failure"]=="artifact-size-limit" and row["limitBytes"]==8192
                if extra:
                    assert row["cacheHit"] is False
                assert row["whole_program"] is False and row["native_code"] is False
                assert row["trusted"] and artifact.read_bytes()==frozen
                reports.append((row["function"],row["start"],row["end"],row["rule"]))
            assert reports[0]==reports[1]
        claims = (ROOT/"examples/numerical/increment_delta.c100").read_text()
        install = cli.parent.parent
        if not (install/"tools/rounding.c100").exists():
            install = ROOT
        name = "increment_delta"
        for width,bits in ((32,23),(64,52)):
            text = claims.replace("f64",f"f{width}")
            src.write_text(text)
            run(cli,"lock",src,"-o",pin)
            locked = ("--locked",pin)
            result = same(name)
            for flags in (locked,cached,(*locked,*cached)):
                assert issue(cli,name,flags)==result
            assert result["certificate"]=="refuted" and result["rule"]=="ieee-increment-v1"
            assert result["checked"]==[] and result["diagnostics"][0]["code"]=="E0701"
            witness = result["witness"]
            assert (witness["file"],witness["function"])==("tools/rounding.c100","replay_increment")
            fmt = Binary(width,bits)
            x = fmt.rounded(1 << (bits+1))
            assert witness["args"]==[str(width),str(x),str(x),"0"]
            assert fmt.add(x,fmt.one)==x and fmt.add(x,x|fmt.sign)==0
            replay = ("eval",install/witness["file"],"--root",install,witness["function"])
            assert run(cli,*replay,*witness["args"])==b"1\n"
            for i in range(1,4):
                bad = witness["args"].copy()
                bad[i] = str(int(bad[i])^1)
                assert int(run(cli,*replay,*bad))!=1
            for old,new in (("(x + 1.0) - x","1.0"), ("x + 1.0","x + 2.0"),
                            ("finite(x)","true"), ("result == 1.0","result == 0.0"),
                            ("return (x","x = 0.0; return (x")):
                src.write_text(text.replace(old,new))
                unsupported = same(name)
                assert unsupported["certificate"]=="unsupported" and "witness" not in unsupported

        # A refuted dependency is reported by its own declaration span.
        # A stale pin must instead fail before semantic replay.
        src.write_bytes((ROOT/"examples/numerical/product_add.c100").read_bytes())
        helper = folder/"accuracy.c100"
        good = (ROOT/"examples/numerical/accuracy.c100").read_text()
        helper.write_text(good)
        run(cli,"lock",src,"-o",pin)
        success = ("prove",src,"--certify","blend","-o",artifact,"--json",*locked,*cached)
        assert not json.loads(run(cli,*success))["cacheHit"]
        frozen = artifact.read_bytes()
        saved = {p:p.read_bytes() for p in cache.iterdir()}
        helper.write_text(good.replace("1000000000","17179869185"))
        failure = same("blend")
        assert failure["certificate"]=="refuted" and failure["function"]=="product"
        assert failure["diagnostics"][0]["file"]==str(helper)
        assert issue(cli,"blend",cached)==failure
        stale = issue(cli,"blend",(*locked,*cached))
        assert stale["diagnostics"][0]["code"]=="E0304" and "witness" not in stale
        assert saved=={p:p.read_bytes() for p in cache.iterdir()}
        helper.write_text(good)
        assert json.loads(run(cli,*success))["cacheHit"] and artifact.read_bytes()==frozen
        src.write_text("module m;void bad(){#prove(false);}")
        denial = issue(cli,"bad")
        assert denial["diagnostics"][0]["code"]=="E0701"
        assert "witness" not in denial and "certificate" not in denial
    print("Standalone named proof failures matched numerical witnesses, imported spans and rollback")


def numerical_witnesses(cli, zero):
    """Refutations must survive exact replay with no host floating operations."""
    from fractions import Fraction
    from test_numerical_profile import Binary

    with tempfile.TemporaryDirectory(prefix="numerical proof ") as tmp:
        folder = Path(tmp)
        src = folder/'claim "λ".c100'
        helper = folder/"accuracy.c100"
        install = cli.parent.parent
        if not (install/"tools/rounding.c100").is_file():
            # Also allow development compilers in a source checkout.
            # The user search root cannot shadow the installed std/.
            install = folder/"kernel"
            (install/"tools").mkdir(parents=True)
            for name in ("ieee.c100","rounding.c100"):
                shutil.copyfile(ROOT/"tools"/name,install/"tools"/name)

        def compare_failure(text):
            src.write_text(text)
            direct = run(cli,"check",src,"--json",status=1)
            assert direct == run(zero,"check",src,"--json",status=1)
            assert direct == run(cli,"prove",src,"--json",status=1)
            target = "blend" if " blend(" in text else "product"
            artifact = folder/"blocked"
            assert direct == run(cli,"prove",src,"--json","--certify",target,"-o",artifact,status=1)
            assert not artifact.exists()
            data = json.loads(direct)
            scan = subprocess.run([cli,"prove",src,"--certificate-coverage","--json"],
                                  cwd=ROOT,capture_output=True,timeout=30)
            assert scan.returncode == 1
            coverage = json.loads(scan.stdout)
            for field in ("certificate","witness","rule","function","checked"):
                assert coverage.get(field) == data.get(field)
            return data

        def refuted(text,rule):
            data = compare_failure(text)
            assert data["certificate"] == "refuted" and data["rule"] == rule
            assert data["checked"] == [] and not data["native_code"] and not data["whole_program"]
            assert data["diagnostics"][0]["code"] == "E0701"
            witness = data["witness"]
            assert witness["file"] == "tools/rounding.c100"
            args = list(map(int,witness["args"]))
            assert witness["args"] == list(map(str,args))
            replay = ("eval",install/witness["file"],"--root",install,witness["function"])
            assert run(cli,*replay,*witness["args"]) == b"1\n"
            for field in ((-1,) if len(args)==6 else (-2,-1)):
                forged = args.copy()
                forged[field] ^= 1
                assert int(run(cli,*replay,*map(str,forged))) < 0
            return args

        product = (ROOT/"examples/numerical/accuracy.c100").read_text()
        # A malformed ratio is a source error, never a numerical
        # refutation. Keep the exact call span through named replay.
        for pair in ("1, 0", "-1, 1", "0, -1", "1+1, 2", "1, 2.0",
                     "18446744073709551616,1", "1,18446744073709551616"):
            text = product.replace("1, 1000000000", pair)
            invalid = compare_failure(text)
            error, = invalid["diagnostics"]
            assert error["code"] == "E0400" and "certificate" not in invalid and "witness" not in invalid
            assert text.encode()[error["start"]:error["end"]] == f"rational({pair})".encode()
        for width,bits in ((32,23),(64,52)):
            fmt = Binary(width,bits)
            ty = f"f{width}"
            den = 2**64-1
            n = den // (1 << (bits-18))
            template = product.replace("f64",ty)
            false_product = template.replace("1, 1000000000",f"{n}, {den}")
            args = refuted(false_product,"ieee-product-v1")
            assert args[:3] == [width,n,den]
            x,y,out = args[3:]
            assert fmt.mul(x,y) == out
            assert abs(fmt.real(out)-fmt.real(x)*fmt.real(y)) > Fraction(n,den)
            helper.write_text(template.replace("1, 1000000000","1, 1"))
            for operation,rule in (("fma(x,y,z)","ieee-fma-v1"),
                                   ("x*y+z","ieee-mul-add-v1"),
                                   ("accuracy.product(x,y)+z","ieee-product-add-v1")):
                imported = operation.startswith("accuracy.")
                rounds = 1 if operation.startswith("fma") else 2
                declaration = "import accuracy;" if imported else ""
                for a,b,c in ((768,769,1),(769,768,1000),(1,1,1),(1,1,1000),(3,683,1),(4,775,997)):
                    text = f"""module calc;{declaration}
pub #pure {ty} blend({ty} x,{ty} y,{ty} z)
    #requires(finite(x)&&finite(y)&&finite(z))
    #requires(abs(x)<={a}.0&&abs(y)<={b}.0&&abs(z)<={c}.0)
    #ensures(finite(result))
    #ensures(abs(real(result)-(real(x)*real(y)+real(z)))<=rational(0,{den}))
{{return {operation};}}"""
                    args = refuted(text,rule)
                    assert args[:7] == [width,rounds,a,b,c,0,den]
                    x,y,z,mid,out = args[7:]
                    assert (mid,out) == ((0,fmt.fma(x,y,z)) if rounds==1 else
                                         (fmt.mul(x,y),fmt.add(fmt.mul(x,y),z)))
                    actual = abs(fmt.real(out)-(fmt.real(x)*fmt.real(y)+fmt.real(z)))
                    assert actual > 0
                    gap = (a*b+c-1).bit_length() - bits - 2
                    limit = Fraction(1, 1 << -gap)
                    fallback = width==32 and rounds==2 and b in (683,775)
                    if rounds==2 and not fallback:
                        limit += Fraction(1, 1 << (bits+2-(a*b-1).bit_length()))
                    assert actual==limit
                    threshold=(actual*den)//1
                    tight = text.replace(f"0,{den}",f"{threshold},{den}")
                    checked = refuted(tight,rule)
                    assert checked[5]==threshold and checked[7:]==args[7:]
                    if fallback:
                        # This point ties the proposed bound. An insufficient
                        # enclosure without a strict violation proves nothing.
                        ratio = f"{actual.numerator},{actual.denominator}"
                        unknown = compare_failure(text.replace(f"0,{den}",ratio))
                        assert unknown["certificate"]=="unknown" and "witness" not in unknown
                        assert unknown["diagnostics"][0]["code"]=="E0700"
            # A refuted dependency is reported before its caller. Keep
            # the defining declaration's own name and local byte offsets.
            helper.write_text(false_product)
            failure = compare_failure(text)
            assert failure["function"] == "product" and failure["rule"]=="ieee-product-v1"
            assert failure["diagnostics"][0]["file"] == str(helper)

            # A caller must first describe a valid edge. A bad argument
            # binding or malformed child cannot borrow an unrelated
            # refutation from the imported declaration.
            def malformed(source):
                report = compare_failure(source)
                error, = report["diagnostics"]
                assert error["code"] == "E0700" and error["file"] == str(src)
                assert error["start"] == source.encode().index(b"#ensures(abs(real")
                assert "witness" not in report and "certificate" not in report

            malformed(text.replace("product(x,y)", "product(y,x)"))
            for bad in (false_product.replace("x * y;", "x + y;"),
                        false_product.replace("1000.0", "999.0")):
                helper.write_text(bad)
                malformed(text)

            # Within a module, declaration order decides which independent
            # failure is reported. A linked claim waits for all leaves.
            leaf = false_product[false_product.index("pub #pure"):]
            invalid = leaf.replace("product(", "other(").replace("x * y;", "y * x;")
            malformed("module mixed;" + invalid + leaf)
            early = compare_failure("module mixed;" + leaf + invalid)
            assert early["rule"] == "ieee-product-v1" and early["function"] == "product"
            local = text.replace("import accuracy;", "").replace("accuracy.product", "product")
            late = compare_failure(local + leaf)
            assert late["rule"] == "ieee-product-v1" and late["function"] == "product"
            malformed(local + leaf.replace("x * y;", "y * x;"))
            inline = local.replace("product(x,y)", "x*y")
            first = compare_failure(inline + leaf)
            assert first["rule"] == "ieee-mul-add-v1" and first["function"] == "blend"
        src.write_text("module m;void bad(){#prove(false);}")
        ordinary = json.loads(run(cli,"check",src,"--json",status=1))
        assert ordinary["diagnostics"][0]["code"]=="E0701"
        assert "witness" not in ordinary and "certificate" not in ordinary
    print("Standalone numerical witnesses matched both formats, replay and exact arithmetic")


def guarded_checks(cli, zero):
    """Compare every obligation, including unattempted checks and exact pins."""
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        root = folder/'Dép "X"\n\\'
        root.mkdir()
        source = root/"main.c100"
        lib = root/"helper.c100"
        lib.write_text("module helper; pub i32 answer(){return 42;}")
        program = ("module demo; import helper;\n"
                   "pub bool digit(u8 x){return x>=48&&x<=57;}\n"
                   "bool letter(u8 x){return x>=65&&x<=90;}\n"
                   "T ident<T>(T x){return x;}\n"
                   "async i32 task(){return 0;}\n"
                   "i32 main(){return helper.answer();}\n")
        source.write_text(program)
        digit, letter = folder/'proof $ "x"\n', folder/"letter.cert"
        missing = folder/"missing"
        pins = folder/"locks"
        pin = folder/"main.lock"
        run(cli, "lock", source, "-o", pin)
        run(cli, "lock", "--project", root, "--entry", "-o", pins)
        for name, cert in (("digit", digit), ("letter", letter)):
            run(cli, "prove", source, "--certify", name, "-o", cert)
        selector = "digit@byte-predicate-v1=" + f"{0x3ff<<48:064x}"
        exact = ("--require-cert", selector, digit)
        second = ("--require-cert", "letter", letter)
        third = ("--require-cert", "main", missing)

        def pair(*args, status=0):
            data = [json.loads(run(exe, "check", *args, "--json", status=status))
                    for exe in (cli, zero)]
            assert data[0] == data[1], (args, data)
            return data[0]

        entry = ("--project", root, "--entry")
        for args in ((source,), (source, "--root", root, "--locked", pin),
                     entry, (*entry, "--locked", pins)):
            result = pair(*args, *exact)
            assert result["requiredRule"] == selector.split("@")[1]
            pair(*args, *exact, *second)
            pair(*args, "--require-cert", selector[:-1]+"1", digit, status=1)
            for wrong, status, outcome in ((digit, 1, "rejected"), (missing, 2, "tool failure")):
                res = pair(*args, *exact, *second[:2], wrong, *third, status=status)
                assert [item["status"] for item in res["certificates"]] == ["checked", outcome, "skipped"]
                assert res["certificate"] == outcome and not res["ok"]

        for name in ("absent", "ident", "task", "main", "digit", "answer"):
            report = pair(source, "--require-cert", name, letter, status=1)
            assert report["diagnostics"][0]["code"] == "E0700"
        pair(source, *third, status=1)  # unsupported even before reading the artifact
        pair(source, *exact[:2], missing, status=2)
        saved = digit.read_bytes()
        for bad in (saved[:-1], saved+b"x", saved + b"0"*8192):
            digit.write_bytes(bad)
            pair(source, *exact, status=1)
        digit.write_bytes(saved)

        # Ordinary source errors take priority even over a missing proof.
        for body, code in (("return missing;", "E0301"), ("return false;", "E0400")):
            lib.write_text("module helper; pub i32 answer(){" + body + "}")
            result = json.loads(run(cli, "check", source, *third, "--json", status=1))
            assert result == json.loads(run(cli, "check", source, "--json", status=1))
            assert "certificate" not in result and result["diagnostics"][0]["code"] == code
        lib.write_text("module helper; pub i32 answer(){return 43;}")
        for args in ((source, "--locked", pin), (*entry, "--locked", pins)):
            locked = json.loads(run(cli, "check", *args, *third, "--json", status=1))
            assert "certificate" not in locked and locked["diagnostics"][0]["code"] == "E0304"
        source.write_text(program[:program.index("i32 main")])
        no_entry = json.loads(run(cli, "check", *entry, "--json", *third, status=1))
        assert "certificate" not in no_entry and no_entry["diagnostics"][0]["code"] == "E0301"
        pair(source, *exact)
        assert digit.read_bytes() == saved

    print("Guarded check JSON matched file and project replay, ordered sets and rejection spans")


def forbidden_expressions(cli, zero):
    """Choose the reason for the checked node, preserving syntax priority."""
    expression = "Forbidden expression in specification or constant"
    call = "Calls are forbidden in specifications and constants"
    propagation = "Propagation is forbidden in specifications and constants"
    unary = "Forbidden operation in a specification or constant"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "packet.c100"
        for body, span, reason in (
            # Initializer subscripts aren't array types. Diagnose the
            # outer operation before looking up the operand or index.
            ("const i32 K=x.bytes[1];", "x.bytes[1]", expression),
            ("const i32 K=(x.bytes)[1]?;", "x.bytes)[1]?", propagation),
            ("const i32 K=x.bytes[1].field;", "x.bytes[1]", expression),
            ("const i32 K=missing[other];", "missing[other]", expression),
            ("const i32 K=x.bytes?;", "x.bytes?", propagation),
            ("const i32 K=x.bytes?[1];", "x.bytes?[1]", expression),
            ("const i32 K=(missing)(1);", "missing)(1)", call),
            ("void f() #requires((missing)(1)==2){}", "missing)(1)", call),
            ("const i32 K=(x)();", "x)()", call),
            ("type I=i32;const I K=missing.foo(1)[2];", "missing.foo(1)[2]", expression),
            ("void f() #requires((missing.foo)(1)==2){}", "missing.foo)(1)", call),
            ("void f() #requires((1+missing)?){}", "1+missing)?", propagation),
            ("const i32 K=x[bad](0)?;", "x[bad](0)?", propagation),
            ("const i32 K=x()();", "x()()", call),
            ("const i32 K=missing::<i32>(42);", "missing::<i32>(42)", call),
            ("void f() #requires(missing::<i32>(true)){}", "missing::<i32>(true)", call),
            ("void f() #ensures((missing)::<i32>(false)){}", "missing)::<i32>(false)", call),
            ("const i32 K=alloc::<i32>(1);", "alloc::<i32>(1)", call),
            ("void f() #requires(view_mut::<i32>(x)){}", "view_mut::<i32>(x)", call),
            ("void f() #requires(Some::<i32>(1)?){}", "Some::<i32>(1)?", propagation),
            ("const i32 K=lib.member::<i32>(0)[1];", "lib.member::<i32>(0)[1]", expression),
            ("T id<T>(T x){return x;}void f() #requires(id::<fn(i32)->i32>(false)){}",
             "id::<fn(i32)->i32>(false)", call),
            ("const i32 K=missing(1);", "missing(1)", call),
            ("const i32 K=missing(1)?;", "missing(1)?", propagation),
            ("const i32 K=missing(1)?[bad];", "missing(1)?[bad]", expression),
            ("const i32 K=[missing,1][0];", "[missing,1][0]", expression),
            ("struct R{i32 n;};const i32 K=R{n:1}.n;", "R{n:1}", expression),
            ("struct R{i32 n;};void f() #requires(R{n:1}.n==1){}", "R{n:1}", expression),
            ("const bool K=finite(1.0);", "finite(1.0)", "Floating intrinsic in constant"),
            ("const bool K=finite(x.foo);", "finite(x.foo)", "Floating intrinsic in constant"),
            ("const f64 K=(fma)(x,x,x);", "fma)(x,x,x)", "Floating intrinsic in constant"),
            ("const i32 K=*p;", "*p", unary),
            ("void f(i32 n) #requires(&mut n==n){}", "&mut n", unary),
            ("void f(i32 n) #requires(cast<i32>(n)==2){}", "cast<i32>(n)", expression),
            ("void f() #requires(result){}", "result", "result requires a non-void postcondition"),
            ("void f() #requires(fn()->i32{return missing;}){}", "fn()->i32{return missing;}", expression),
            ("struct R{i32 n;};void f(R x) #requires(x.n>0){}", "x.n",
             "Only .len or enum members are permitted in specifications"),
            ("const i32 K=Some(1);", "Some(1)", "Expected an Option or Result type for 'Some'"),
            ("const i32 K=((Some))(x);", "Some))(x)", "Expected an Option or Result type for 'Some'"),
            ("const i32 K=(None)();", "None)()", call),
            ("const i32 K=None;", "None", "Expected an Option or Result type for 'None'"),
            ("const i32 K=Ok(1);", "Ok(1)", "Expected an Option or Result type for 'Ok'"),
            ("const i32 K=Err(1);", "Err(1)", "Expected an Option or Result type for 'Err'"),
            ("i32 Some(i32 x){return x;}const i32 K=Some(1);", "Some(1)", call),
            ("i32 Some(i32 x){return x;}const i32 K=(Some)(1);", "Some)(1)", call),
            ("void f() #requires(Some(1)?){}", "Some(1)?", propagation),
            ("void f(i32[2] a) #requires(a[bad]?){}", "a[bad]?", propagation),
            ("void f(i32[2] a) #requires(a[bad]? [0]){}", "a[bad]? [0]", expression),
            ("i32 g(){return 3;}void f() #requires((g)()==0){}", "g)()", call),
        ):
            source = "module packet; " + body
            path.write_text(source)
            args = ("check", path, "--json")
            expected = json.loads(run(zero, *args, status=1))
            actual = json.loads(run(cli, *args, status=1))
            assert actual == expected, (body, actual, expected)
            diag, = expected["diagnostics"]
            assert (diag["code"], source[diag["start"]:diag["end"]], diag["message"]) == (
                "E0400", span, reason), (body, diag)

        # A malformed operand or an earlier error still wins. Parentheses
        # around a float intrinsic leave its contract semantics intact.
        for body, code in (
            ("const i32 K=x::<i32>(1+);", "E0100"),
            ("void f() #requires(x::<i32>(1+)){}", "E0100"),
            ("i32 f(){return alloc::<i32>(42);}", "E0301"),
            ("i32 f(){return (free)::<i32>(42);}", "E0301"),
            ("i32 f(){return view::<i32>(42);}", "E0301"),
            ("i32 f(){return view_mut::<i32>(42);}", "E0301"),
            ("const i32 K=(x+)(1);", "E0100"),
            ("const i32 K=x[1+];", "E0100"),
            ("const i32 K=x?[1+];", "E0100"),
            ("const bool K=finite(x+);", "E0100"),
            ("const i32 K=(x)(1,);", "E0100"),
            ("void f() #requires((x)(1+)==2){}", "E0100"),
            ("const i32 K=missing + b[2];", "E0301"),
            ("const i32 K=missing + (b)(1);", "E0301"),
            ("type I=i32; const I K=(2+3)*4; i32 main(){return K;}", None),
            ("void f(f64 x) #requires(((finite))(x)){}", None),
        ):
            path.write_text("module packet; " + body)
            args = ("check", path, "--json")
            expected = json.loads(run(zero, *args, status=int(bool(code))))
            actual = json.loads(run(cli, *args, status=int(bool(code))))
            assert actual == expected, (body, actual, expected)
            if code:
                assert expected["diagnostics"][0]["code"] == code, expected


def aggregate_clauses(cli, zero):
    """A forbidden index covers its full operand, even inside a contract."""
    header = "module packet;struct Packet{u8[1024] bytes;};"
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "packet.c100"
        for expr, span in (
            ("x.bytes[1023]", "x.bytes[1023]"),
            ("x.bytes[other[2]]", "x.bytes[other[2]]"),
            ("x.inner.bytes[0][1]", "x.inner.bytes[0][1]"),
            ("(x.bytes)[0]?", "x.bytes)[0]?"),
            ("x.bytes[0].field", "x.bytes[0]"),
            ("x.bytes.len", "x.bytes"),
        ):
            source = header + f"async i32 carry(Packet x) #ensures({expr}==2){{return 0;}}"
            path.write_text(source)
            for compiler in (zero, cli):
                result = json.loads(run(compiler, "check", path, "--json", status=1))
                diag = result["diagnostics"][0]
                assert diag["code"] == "E0400" and source[diag["start"]:diag["end"]] == span, diag

        # The parser sees malformed operands before the checker visits
        # the contract. A well-formed forbidden index precedes lookup of
        # its operands, but must not hide a prior name or type error.
        for code, before, span, after in (
            ("E0100", "#ensures(x.bytes[0", ")", ""),
            ("E0100", "#ensures(x.bytes[0", ")", "]==2)"),
            ("E0100", "#ensures(a[0]", "]", "==2)"),
            ("E0100", "#ensures(a[", "]", "==2)"),
            ("E0100", "#ensures(a[", "{", "]==2)"),
            ("E0100", "#requires(a[1+", "]", "==2)"),
            ("E0100", "#requires(a[foo(", ",", "1)]==2)"),
            ("E0100", "#ensures(a[missing]==2 && ", ")", ""),
            ("E0400", "#requires(", "a[undefined]", "==2)"),
            ("E0400", "#ensures(", "a[foo()]", "==2)"),
            ("E0400", "#ensures(", "a[false+1]", "==2)"),
            ("E0400", "#ensures(", "missing.bytes[0]", "==2)"),
            ("E0400", "#ensures((", "missing.bytes)[0]", "==2)"),
            ("E0400", "#ensures((", "a.len+bad)[0]", "==2)"),
            ("E0400", "#ensures((", "a[bad]+2)[1]", "==2)"),
            ("E0301", "#requires(", "absent", "+a[missing]==2)"),
            ("E0400", "#requires(", "1", ") #ensures(a[missing]==2)"),
            ("E0400", "#ensures(!", "a", " && a[missing]==2)"),
        ):
            prefix = header + "i32 f(Packet x,u8[2] a) " + before
            source = prefix + span + after + "{return 0;}"
            path.write_text(source)
            expected = (code, len(prefix), len(prefix)+len(span))
            for compiler in (zero, cli):
                result = json.loads(run(compiler, "check", path, "--json", status=1))
                diag = result["diagnostics"][0]
                assert (diag["code"], diag["start"], diag["end"]) == expected, (source, diag)
        path.write_text(header + "u8 f(u8[2] a) #requires(!(a.len!=2)){return a[1];}")
        for compiler in (zero, cli):
            assert json.loads(run(compiler, "check", path, "--json"))["ok"]


def manifest_diagnostics(cli, zero):
    """Require the complete check report for every installed acceptance fixture."""
    def compare(src, status):
        args = ("check", src, "--json")
        expected = json.loads(run(zero, *args, status=status))
        actual = json.loads(run(cli, *args, status=status))
        assert actual == expected, (src, actual, expected)
        return actual["diagnostics"]

    manifest = json.loads((ROOT / "tests/manifest.json").read_text())
    for case in manifest:
        src = ROOT / "tests" / case["file"]
        code = str(case["expect"])
        rejected = code.startswith("E")
        rows = compare(src, int(rejected))
        if rejected:
            assert rows[0]["code"] == code

    with tempfile.TemporaryDirectory() as name:
        src = Path(name) / "sample.c100"
        for statement in ("u16 x=65536;", "i16 x=-32769;", "bool x=1.2;", "i16 x=true;",
                          "u64 x=0;bool b=x;", "f32 x=true;", "return 2", "return (false + 2;",
                          "return 12.1x;", "return 3e-;", "/*", "#check(1 && false);"):
            src.write_text("module sample; i32 main(){" + statement + "}")
            compare(src, 1)
        # Preserve the original expectation even when another declaration
        # fails during diagnostic recovery, including an earlier bad body.
        for body in ("i32 a(){return (42;} i32 b(){return 2}",
                     "i32 a(){return 1+;} i32 b(,){return 2;}",
                     "i32 a(){i32 x=;return x;} i32 b(){return 1+;}"):
            src.write_text("module sample; " + body)
            assert len(compare(src, 1)) == 2
        for params in (",", "i32 x,", ", i32 y", "i32 x,, i32 y", "42", "&", "void x"):
            src.write_text("module sample; i32 f(" + params + "){return 2;}")
            compare(src, 1)
        for character in ("@", "λ", "€", "🪶"):
            src.write_text("module sample; i32 main(){return " + character + ";}")
            d, = compare(src, 1)
            assert src.read_bytes()[d["start"]:d["end"]] == character.encode()
            raw = subprocess.run([cli, "tokens", src], capture_output=True, timeout=15, env={"PATH": ""})
            assert raw.returncode == 1 and not raw.stdout
            assert raw.stderr == f"E0001 at [{d['start']},{d['end']})\n".encode(), raw.stderr
    print("Acceptance manifest and scalar, lexical and syntax reports matched the bootstrap")


def mixed_operands(cli, zero):
    """Check the first failed rule in a direct initializer or return."""
    untyped = "Expected an Option or Result type for "
    problem = "View requires a source, lower and upper bounds"
    cases = [
        ("void f(){return 1+true;}", "Expected bool, got i32"),
        ("void f(){return true+1.5;}", "Expected bool, got f64"),
        ("void f(){return 1.5+true;}", "Expected bool, got f64"),
        ("void f(){return f()+1;}", "Expected void, got i32"),
        ("void f(){return 1+f();}", "Expected void, got i32"),
        ("void f(){return true+f();}", "Expected bool, got void"),
        ("i32 f(){return 1+true;}", "Expected i32, got bool"),
        ("u64 f(){return true+1;}", "Expected u64, got bool"),
        ("i32 f(){return true+true;}", "Expected i32, got bool"),
        ("i32 f(){return true>1;}", "Expected bool, got i32"),
        ("void f(){return [1,true];}", "Expected bool, got i32"),
        ("void f(){return [true,1+2];}", "Expected bool, got i32"),
        ("void f(){return [1,2,true];}", "Expected bool, got i32"),
        ("void f(){return [1,2.5];}", "Expected i32, got f64"),
        ("void f(){return [2.5,1];}", "Expected void, got array"),
        ("void f(){return [1,f()];}", "Expected a value"),
        ("void f(){auto a=[f()];}", "Expected a value"),
        ("void f(){return Some(missing);}", untyped + "'Some'"),
        ("void f(){return (Some(missing));}", untyped + "'Some'"),
        ("i32 f(){return Ok(missing);}", untyped + "'Ok'"),
        ("void f(){auto a=Err(1,missing);}", untyped + "'Err'"),
        ("Option<i32> f(){return Err(missing);}", "Invalid alternative 'Err' for Option"),
        ("Option<i32> f(){return Ok(1);}", "Invalid alternative 'Ok' for Option"),
        ("Result<i32,bool> f(){return Some(missing);}", "Invalid alternative 'Some' for Result"),
        ("Result<i32,bool> f(){return None;}", "Invalid alternative 'None' for Result"),
        ("Option<i32> f(){return Some(missing,1);}", "'Some' requires one payload"),
        ("Result<i32,bool> f(){return Ok();}", "'Ok' requires one payload"),
        ("Result<i32,bool> f(){return Err(1,true);}", "'Err' requires one payload"),
        ("void f(){i32[2] a=[1,2];return view(a);}", problem),
        ("void f(){i32[2] a=[1,2];auto p=view(a);p[0]=1;}", problem),
    ]
    for op in ("+", "-", "*", "/", "%", ">", "<", ">=", "<=", "==", "!="):
        cases.append(("void f(){return f()"+op+"f();}", f"Incompatible operands for '{op}'"))
    for name in ("view", "view_mut"):
        for args in ("a", "a,0", "missing", "1", "a,missing,1,2", "a,0,1,missing"):
            cases.append(("void f(){i32[2] a=[1,2];auto p="+name+"("+args+");}", problem))
        cases.append(("void f(){return "+name+"();}", "Missing argument to " + name))
        cases.append(("void f(){return "+name+"(1,2,3);}", "Expected an array or slice"))
    priority = [
        ("void f(){return Some(1+);}", "E0100", "Expected expression"),
        ("void f(){return view(missing,);}", "E0100", "Expected expression"),
        ("void f(){return view(missing,0,1);}", "E0301", "Unknown name 'missing'"),
        ("Option<i32> f(){return Some(missing);}", "E0301", "Unknown name 'missing'"),
        ("i32 Some(i32 x){return x;} void f(){return Some(missing);}", "E0301", "Unknown name 'missing'"),
    ]
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "mixed.c100"
        for body, code, message in [(b, "E0400", m) for b, m in cases] + priority:
            src.write_text("module demo; /* α */\r\n" + body)
            reports = [json.loads(run(tool, "check", src, "--json", status=1)) for tool in (zero, cli)]
            assert reports[0] == reports[1], (body, reports)
            d, = reports[0]["diagnostics"]
            assert (d["code"], d["message"]) == (code, message), (body, d)

        # Commas within nested calls and generic arguments don't separate
        # constructor payloads or view bounds. Preserve names that shadow tags.
        for body in (
                "T first<T,U>(T a,U b){return a;} Option<i32> read(){return (Some(first::<i32,bool>(42,true)));}"
                "i32 main(){match(read()){Some(x)=>{return x;}None=>{return 0;}}}",
                "usize lo(usize a,usize b){return a;} i32 main(){i32[2] a=[42,1];"
                "auto p=view(a,lo(0,1),2);return p[0];}",
                "i32 Some(i32 x,i32 y){return x+y;} i32 main(){return Some(40,2);}"):
            src.write_text("module demo; " + body)
            for tool in (zero, cli):
                assert json.loads(run(tool, "check", src, "--json"))["ok"]
            assert run(zero, "run", src, "--print-result") == run(cli, "interpret", src) == b"42\n"


def statement_errors(cli, zero):
    """Compare complete reports including syntax priority and dead statement ranges."""
    discard = "Expression statement must be a void call or void await"
    missing = "Return value required"
    dead = "Unreachable statement"
    loop = "Expected an enclosing loop"
    writable = "Expected a writable place"
    cases = [
        ("i32 f(){return;}", missing),
        ("async bool f(){return;}", missing),
        ("i32 f(bool c){if(c){return;}return 2;}", missing),
        ("void f(){auto g=fn()->i32{return;};}", missing),
        ("void f(){break;}", loop),
        ("void f(){if(true){continue;}}", loop),
        ("void f(){while(true){break;}continue;}", loop),
        ("void f(){while(true){auto g=fn()->void{break;};break;}}", loop),
        ("void f(){return;missing();}", dead),
        ("void f(){if(true){return;}else{return;}i32 x=1;}", dead),
        ("void f(){while(true){continue;i32 x=1;}}", dead),
        ("void f(){while(true){break;continue;}}", dead),
        ("void f(){return;while(true){break;}}", dead),
        ("void f(){return;{i32 x=1;}}", dead),
        ("void f(){return;#check(false);}", dead),
        ("void f(){i32 x=1;x+1;}", discard),
        ("void f(){missing+unknown;}", discard),
        ("void f(){missing;}", discard),
        ("void f(){None;}", discard),
        ("type Box=own i32*;void f(fn(i32)->Box create){create(42);}", discard),
        ("type Box=own i32*;void f(fn_ref(i32)->Box create){(create(42));}", discard),
        ("i32[2] pair(){return [1,2];}void f(){pair();}", discard),
        ("Option<i32> some(){return Some(1);}void f(){some();}", discard),
        ("type Op=fn()->i32;i32 one(){return 1;}Op get(){return one;}void f(){get();}", discard),
        ("void f(){1=2;}", writable),
        ("void f(){const i32 a=1;a=2;}", writable),
        ("void f(){i32 a=1;(a+1)=2;}", writable),
        ("void f(){i32 a=1;auto p=&a;*p=2;}", writable),
        ("void f(){i32 a=1;*(&mut a)=2;}", writable),
        ("void f(){return (1+2);}", "Expected void, got i32"),
        ("void f(){return true;}", "Expected void, got bool"),
        ("void f(){return 1.0;}", "Expected void, got f64"),
        ("void f(){return [1,2];}", "Expected void, got array"),
        ("void f(){i32 a=1;return &a;}", "Expected void, got pointer"),
        ("void f(){i32[2] a=[1,2];return view(a,0,1);}", "Expected void, got slice"),
        ("i32 g(){return 1;} void f(){return g();}", "Expected void, got i32"),
        ("void f(){return fn()->i32{return 2;};}", "Expected void, got function"),
        ("void g(){} i32 f(){return g();}", "Expected i32, got void"),
        ("void g(){} void f(){auto x=g();}", "Expected a value"),
        ("void g(){} void f(){return g();}", "Expected a value"),
        ("void f(){return Some(1);}", "Expected an Option or Result type for 'Some'"),
        ("void f(){auto x=None;}", "Expected an Option or Result type for 'None'"),
        ("i32 f(){return Err(1);}", "Expected an Option or Result type for 'Err'"),
        ("void f(){return f(1);}", "Too many arguments"),
    ]
    priority = [
        ("void f(){return missing;}", "E0301", "Unknown name 'missing'"),
        ("void f(){break x;}", "E0100", "Expected ';'"),
        ("i32 f(){return}", "E0100", "Expected expression"),
        ("void f(){return;return (1+;}", "E0100", "Expected expression"),
    ]
    with tempfile.TemporaryDirectory() as directory:
        src = Path(directory) / "statements.c100"
        for body, code, message in [(b, "E0400", m) for b, m in cases] + priority:
            src.write_text("module demo; /* α */\r\n" + body)
            reports = [json.loads(run(tool, "check", src, "--json", status=1)) for tool in (zero, cli)]
            assert reports[0] == reports[1], (body, reports)
            d, = reports[0]["diagnostics"]
            assert (d["code"], d["message"]) == (code, message), (body, d)

        src.write_text("module demo; void f(){return;} i32 main(){i32 n=0;"
                       "while(true){n=n+1;if(n<2){continue;}f();break;}return n+40;}")
        for tool in (zero, cli):
            assert json.loads(run(tool, "check", src, "--json"))["ok"]
        assert run(zero, "run", src, "--print-result") == run(cli, "interpret", src) == b"42\n"


def project_main_diagnostics(cli, zero):
    """Entry requirements follow syntax and declarations, preceding body checks."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        entry = root / "main.c100"
        lib = root / "hues.c100"

        def compare(src, code, message):
            entry.write_text("module demo; " + src)
            for action in ("check", "prove"):
                args = (action, "--project", root, "--entry", "--json")
                reports = [json.loads(run(tool, *args, status=1)) for tool in (zero, cli)]
                assert reports[0] == reports[1], (action, src, reports)
                d, = reports[0]["diagnostics"]
                assert (d["code"], d["message"]) == (code, message), d
                if message == "Missing i32 main()":
                    assert d["start"] == d["end"] == 0 and d["file"] == str(entry), d

        lib.write_text("module hues; pub i32 main(){return 0;} pub enum Color{Red};")
        for body in ("", "const bool X=42;", "i32 f(){return missing;}", "import hues;",
                     "import hues; void f() #requires(hues.Color==1){}",
                     "import hues; i32 f(){return hues.Color;}",
                     "void f(Option<fn(i32)->i32> cb){}"):
            compare(body, "E0301", "Missing i32 main()")
        for body in ("const i32 main=1;", "enum main{Red};", "struct main{i32 value;};",
                     "type main=i32;", "i32 main(i32 x){return x;}"):
            compare(body, "E0400", "Expected i32 main() with no arguments")
        compare("T main<T>(T x){return x;}", "E0400", "Only ordinary named functions may be generic")
        compare("Missing f(){return 1;}", "E0301", "Unknown name 'Missing'")
        compare("i32 f(){return 1+;}", "E0100", "Expected expression")
        lib.write_text("module hues; pub i32 g(){return 1+;}")
        compare("import hues; i32 f(){return missing;}", "E0100", "Expected expression")

        # File checking still permits a library with no entry point.
        entry.write_text("module demo; i32 f(){return 42;}")
        for tool in (zero, cli):
            assert json.loads(run(tool, "check", entry, "--json"))["ok"]


def qualified_value_errors(cli, zero):
    """Report declaration names separately from grouped, qualified use spans."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        path = root / "entry.c100"
        (root / "palette.c100").write_text(
            "module palette; pub type Num=i32; pub enum Color{Red,Green}; pub type Shade=Color;"
            "pub const Color GOOD=Color.Green; pub const Num K=40; pub struct Pair{Num x;Num y;};"
            "pub Num add(Num x) #requires(x>0) #ensures(result==x+K){return x+K;}")

        def check(body, message, code="E0400"):
            path.write_text("module entry; import palette; " + body)
            a, b = (json.loads(run(tool, "check", path, "--root", root, "--json", status=1))
                    for tool in (zero, cli))
            assert a == b, (body, a, b)
            d, = a["diagnostics"]
            assert (d["code"], d["message"]) == (code, message), (body, d)

        def uses(expr, constant, comparison=None, returned=None, code="E0400"):
            check(f"const i32 V={expr};", constant, code)
            check(f"void f() #requires({expr}==palette.K){{}}", comparison or constant, code)
            check(f"i32 main(){{return {expr};}}", returned or constant, code)

        uses("palette.add", "Expected a constant", "Expected function, got i32", "Expected i32, got function")
        for expr in ("palette", "palette.Num", "palette.Color", "palette.Pair"):
            uses(expr, f"Expected a value for '{expr.split('.')[-1]}'")
        for expr in ("palette.Color.Blue", "palette.Shade.Blue", '(palette).Shade /* "λ" */ .Blue'):
            uses(expr, "Unknown member 'Blue' of Color", code="E0301")
        for expr in ("palette.Color.Green", "palette.Shade.Green", "palette.GOOD", "(palette).Color.Green",
                     "(palette.Color).Green", "((palette).Shade).Green"):
            uses(expr, "Expected i32, got Color", "Expected Color, got i32")
        check("void f() #requires(1==palette.GOOD){}", "Expected Color, got i32")
        check("void f() #requires(1==palette.add){}", "Expected function, got i32")
        check("const bool V=1==palette.GOOD;", "Expected Color, got i32")
        for expr in ("palette.K?", "palette.GOOD?", "(palette.GOOD)?"):
            check(f"i32 main(){{return {expr};}}", "Propagation requires an Option or Result return type")

        # Syntax still wins on a malformed index. Resolve names in the
        # index only after the base has been established as a sequence.
        check("i32 main(){return palette.K[bad];}", "Expected array or slice")
        check("i32 main(){return (palette).K[bad];}", "Expected array or slice")
        check("i32 main(){return palette.K[1+];}", "Expected expression", "E0100")
        check("i32 main(){i32[2] a=[0,1];return a[bad];}", "Unknown name 'bad'", "E0301")


def imported_names(cli, zero):
    """Use original spans, but print only checked tokens, never intervening source."""
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        dep = root / "memberlib.c100"

        def compare(body, messages, entry="@entry.c100"):
            path = root / entry
            path.write_text(body)
            a, b = (json.loads(run(tool, "check", path, "--json", "--root", root, status=1))
                    for tool in (zero, cli))
            assert a == b, (body, a, b)
            assert [d["message"] for d in a["diagnostics"]] == messages, a

        dep.write_text("module memberlib; i32 value(){return 1;}")
        compare('module app; import memberlib; i32 main(){return memberlib /* "λ" */ .value();}',
                ["Unknown public name 'value'"])
        compare("module app; import memberlib; memberlib.Absent main(){return 0;}",
                ["Unknown public name 'Absent'"])
        compare("module app; import memberlib; i32 main(){return memberlib.id::<i32>(4);}",
                ["Unknown public name 'id'"])
        compare('module app; import unavailable /* "λ" */ . api;', ["Cannot find module unavailable.api"])
        compare("module app; import app;", ["Import cycle through app"])
        compare("module app; i32 dup(){return 1;} i32 dup(){return 2;}",
                ["Name 'dup' is reserved or already visible"])

        compare("module app; pub import late;", ["Expected identifier"])
        (root / "abitypes.c100").write_text(
            "module abitypes; pub T inc<T>(T x){return x+1;} pub i32 ordinary(){return 1;}")
        compare("module app; import abitypes; bool f(){return abitypes.inc::<bool>(true);}",
                ["While specializing 'inc'", "Expected bool, got i32"])
        compare("module app; import abitypes; i32 f(){return abitypes.inc(1);}",
                ["Generic function 'inc' requires explicit type arguments"])
        compare("module app; import abitypes; i32 f(){return abitypes.ordinary::<i32>();}",
                ["Expected a named generic function"])
        compare("module app; import absent; i32 f(){return 0;} import late;", ["Expected identifier"])
        dep.write_text("module memberlib; pub i32 partial( {")
        compare("module app; import memberlib;", ["Expected identifier"])

        # Target-specific advice must follow the actual compilation mode.
        entry = root / "probe.c100"
        for module in ("fs", "time", "process", "sync", "absent", "nested.fs"):
            entry.write_text(f'module probe; import std /* "λ" */ . {module};')
            for flags in ((), ("--freestanding",), ("--freestanding", "--target", "aarch64-linux-gnu")):
                args = ("check", entry, "--root", root, "--json", *flags)
                a, b = (json.loads(run(tool, *args, status=1)) for tool in (zero, cli))
                assert a == b and a["diagnostics"][0]["code"] == "E0200", (module, flags, a, b)

        (root / "frameleaf.c100").write_text("module frameleaf; pub T fail<T>(T x){return missing;}")
        (root / "framecaller.c100").write_text(
            "module framecaller; import frameleaf; pub T wrap<T>(T x){return frameleaf.fail::<T>(x);}")
        body = "module app; import framecaller; i32 main(){return framecaller.wrap::<i32>(1);}"
        frames = ["While specializing 'wrap'", "While specializing 'fail'", "Unknown name 'missing'"]
        compare(body, frames)
        compare(body, frames[1:] + frames[:1], "main.c100")
    print("Installed import names and specialization frames matched the bootstrap")


def declaration_modifiers(cli, zero):
    """Declaration syntax precedes lookup, effect resolution and graph discovery."""
    identifier = "Expected identifier"
    prototype = "Expected a private synchronous C import prototype"
    misplaced = "Unsupported or misplaced directive "
    cases = [
        ("#pure pub i32 f(){return 0;}", identifier),
        ("pub pub i32 f(){return 0;}", identifier),
        ("pub #noblock #noalloc pub i32 f(){return 0;}", identifier),
        ("#terminates pub type T=i32;", identifier),
        ("#pure struct Row{i32 n;};", identifier),
        ("#pure const i32 n=1;", identifier),
        ("#pure enum Color{Red};", identifier),
        ("#effects(pub) i32 f(){return 0;}", identifier),
        ("#effects(#pure) i32 f(){return 0;}", misplaced + "#pure"),
        ("#effects(unknown) pub i32 f(){return missing;}", identifier),
        ("#effects(io) #effects(clock) i32 f(){return 0;}", "Duplicate function flag"),
        ("pub #pure #pure i32 f(){return 0;}", "Duplicate function flag"),
        ("async pub i32 f(){return 0;}", identifier),
        ("#pure async pub i32 f(){return 0;}", identifier),
        ("i32 pub f(){return 0;}", identifier),
        ("i32 f(pub i32 n){return n;}", identifier),
        ("i32 f(i32 n pub){return n;}", "Expected ')'"),
        ("i32 f() #requires(true) pub {}", "Expected '{'"),
        ("i32 f(own pub* n){return 1;}", identifier),
        ("#pure #extern_c i32 f();", misplaced + "#extern_c"),
        ("#extern_c #extern_c i32 f();", misplaced + "#extern_c"),
        ("#extern_c pub i32 f();", identifier),
        ("pub #extern_c i32 f();", prototype),
        ("#extern_c #pure i32 f();", prototype),
        ("#extern_c async i32 f();", prototype),
        ("#extern_c i32 f<T>();", prototype),
        ("#extern_c i32 f() #ensures(result==0);", prototype),
        ("async #pure i32 f(){return 0;}", misplaced + "#pure"),
        ("i32 #noalloc f(){return 0;}", misplaced + "#noalloc"),
        ("pub #requires(true) i32 f(){return 0;}", misplaced + "#requires"),
        ("pub #pure", identifier),
    ]
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        entry, dep = root / "entry.c100", root / "dep.c100"

        def compare(body, message=None, source=entry):
            source.write_text(body)
            reports = [json.loads(run(tool, "check", entry, "--root", root, "--json",
                                      status=int(message is not None))) for tool in (zero, cli)]
            assert reports[0] == reports[1], (body, reports)
            if message:
                rows = reports[0]["diagnostics"]
                expected = message if isinstance(message, list) else [message]
                assert [row["message"] for row in rows] == expected, rows
                assert all(row["file"] == str(source) for row in rows), rows

        for body, message in cases:
            text = "/* 🌙 */ i32 ok(){return 1;} " + body
            for imports in ("", "import missing; "):
                compare("module entry; " + imports + text, message)
            entry.write_text("module entry; import dep;")
            compare("module dep; " + text, message, dep)
        # Recover earlier bad bodies in source order. A malformed importer
        # must not include the dependency bytes in its revision.
        dep.write_text("module dep; i32 bad( {")
        compare("module entry; import dep; i32 ", identifier)
        for imports in ("", "import dep; "):
            compare("module entry; " + imports + "i32 bad(){return 1+;} #pure pub i32 f(){return 2;}",
                    ["Expected expression", identifier])
        for body in ("pub #pure #noalloc i32 f(){return 1;}", "pub async i32 f(){return 1;}",
                     "type async=i32; async f(){return 1;}", "i32 async(){return 1;}",
                     "pub type Func=fn(i32)->i32 #pure;", "#extern_c i32 f(i32 x);"):
            compare("module entry; " + body)
    print("Declaration modifiers, reserved words and import precedence matched the bootstrap")


def body_directives(cli, zero):
    """Misplaced directives differ from missing delimiters at the same token."""
    prefix = "Unsupported or misplaced directive "
    malformed = [
        ("return #pure;", "#pure"),
        ("return #check(true);", "#check"),
        ("return #prove(false);", "#prove"),
        ("return #extern_c;", "#extern_c"),
        ("return #unknown;", "#unknown"),
        ("return nope + #effects(io);", "#effects"),
        ("return -#noblock;", "#noblock"),
        ("#requires(true);return 1;", "#requires"),
        ("#check(#pure);return 0;", "#pure"),
        ("#prove(#unknown());return 1;", "#unknown"),
        ("auto #bad=3;return 0;", "#bad"),
        ("i32 #pure=3;return 0;", "#pure"),
        ("auto n=#terminates;return 1;", "#terminates"),
        ("i32 n=1;return n.#pure;", "#pure"),
        ("i32[1] a=[#pure];return 0;", "#pure"),
        ("if(#pure){return 1;}return 0;", "#pure"),
        ("return f(1,#noblock);", "#noblock"),
        ("return fn(i32 #pure)->i32{return 1;}(1);", "#pure"),
    ]
    others = [
        ("return 1 #unknown;", ["Expected ';'"]),
        ("if(true) #pure {}return 0;", ["Expected '{'"]),
        ("while(false) #decreases(0) #invariant(true) {}return 1;", ["Expected '{'"]),
        ("pub i32 x=0;return x;", ["Expected expression"]),
        ("return 1+;} i32 other(){return #pure;", ["Expected expression", prefix + "#pure"]),
        ("return #bad;} i32 other(){return #pure;", [prefix + "#bad", prefix + "#pure"]),
    ]
    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        entry = root / "entry.c100"
        dep = root / "dep.c100"
        dep.write_text("module dep; i32 invalid(")

        def compare(text, messages, target=entry):
            target.write_text(text)
            a, b = (json.loads(run(exe, "check", entry, "--root", root, "--json",
                                   status=int(bool(messages)))) for exe in (zero, cli))
            assert a == b, (text, a, b)
            assert [d["message"] for d in a["diagnostics"]] == messages, a
            assert all(d["file"] == str(target) for d in a["diagnostics"]), a

        for body, messages in [(body, [prefix + token]) for body, token in malformed] + others:
            function = "/* 🌙 */ i32 f(){" + body + "}"
            # Changing the invalid dependency must not affect the root report.
            for imports in ("", "import dep; "):
                compare("module entry; " + imports + function, messages)
            entry.write_text("module entry; import dep;")
            compare("module dep; " + function, messages, dep)

        dep.write_text("module dep; pub i32 get(){return 1;}")
        for body in ("#pure i32 inc(i32 x){return x+1;} i32 f(){fn(i32)->i32 #pure g=inc;return g(2);}",
                     "void f(u32 n){u32 i=0;while(i<n)#invariant(i<=n)#decreases(n-i){i=i+1;}}",
                     "void f(){/* #unknown */ #check(true);#prove(true);}"):
            compare("module entry; import dep; " + body, [])
    print("Body directive errors, syntax recovery and import precedence matched the bootstrap")


def nested_error_priority(cli, zero):
    """Later syntax errors precede a bad name inside a deeply nested operand."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "entry.c100"
        simple = (("!", ""), ("(", ")"), ("f(", ")"), ("*", ""), ("[", "]"))
        mixed = (("!!!!(", ")"), ("!!f(", ")"), ("1+1*(", ")"))
        for head, tail in simple + mixed:
            depths = ((8, 10, 17, 23, 24, 25, 34, 125, 126)
                      if (head, tail) in simple else (5, 8, 10, 12))
            for depth in depths:
                expr = head * depth + "missing" + tail * depth
                first = "module entry;i32 f(i32 x){return x;} async i32 test(){return " + expr + ";}"
                for suffix in ("", " i32 g(){return ; +;}"):
                    source = first + suffix
                    path.write_text(source)
                    a, b = (json.loads(run(c, "check", path, "--json", status=1))
                            for c in (zero, cli))
                    assert a == b, (source, a, b)
                    first_error = a["diagnostics"][0]
                    assert first_error["code"] == ("E0100" if suffix else "E0301"), (source, a)

        dep = path.with_name("dep.c100")
        path.write_text("module entry;import dep;i32 main(){return dep.value();}")
        for n in (7, 24, 125):
            dep.write_text("module dep; /* λ */ pub i32 value(){return " + "(" * n
                           + "missing" + ")" * n + ";} i32 g(){return ; +;}")
            a, b = (json.loads(run(c, "check", path, "--root", tmp, "--json", status=1))
                    for c in (zero, cli))
            assert a == b, (n, a, b)
            row = a["diagnostics"][0]
            assert row["code"] == "E0100" and row["file"].endswith("dep.c100"), row
    print("Deep operand and later syntax priorities matched the bootstrap")


def incomplete_files(cli, zero):
    """The parser must retain the original error and its file while editing."""
    def compare(src, *args):
        command = ("check", src, "--json", *args)
        a, b = (json.loads(run(tool, *command, status=1)) for tool in (zero, cli))
        assert a == b, (src.read_bytes()[:128], a, b)
        row, = a["diagnostics"]
        return row

    with tempfile.TemporaryDirectory() as name:
        root = Path(name)
        src, dep = root / "entry.c100", root / "dep.c100"
        for prefix in (b"\xef\xbb\xbf", b"//\0", b"//\x80", b"//\xc0\x80",
                       b"//\xed\xa0\x80", b"//\xf4\x90\x80\x80", b"//\xe2\x82", b"//\rx"):
            src.write_bytes(prefix + b"\nmodule entry;")
            assert compare(src)["code"] == "E0001"

        for tail in ("pub ", "struct Row{", "pub enum Flag{", "struct Row{u8[",
                     "i32 f(){", "i32 f(){if(true){/* } */", "i32 f(){return ",
                     "i32 f(){return (1 + ", "i32 f(){auto v=[1,2,",
                     "i32 f(){i32 x=1;return x", "i32 f(){return call(1,",
                     "i32 f(){auto item=Item{n:", "i32 f(i32 ", "#extern_c i32 f("):
            src.write_text("module entry; /* λ */ i32 ok(){return 1;}" + tail)
            row = compare(src)
            assert row["start"] == row["end"] == len(src.read_bytes()), (tail, row)
        for flag in ("#pure", "#noblock", "#noalloc", "#terminates"):
            src.write_text(f"module entry; {flag} {flag} i32 f(){{return 1;}}")
            assert compare(src)["message"] == "Duplicate function flag"

        # Type resolution sees the array suffix before the declaration
        # cursor reaches its length. Preserve that token's own span.
        for suffix, message in (("[size] a", "Expected positive array length"), ("[2 a", "Expected ']'")):
            src.write_text("module entry; /* λ */ i32 f(){i32" + suffix + "=[1,2];return a[0];}")
            row = compare(src)
            assert row["code"] == "E0100" and row["message"] == message, row

        # No file lookup may supersede an incomplete importer's error.
        for tail in ("i32 ", "pub i32 ", "i32 f", "i32 f()", "i32 f(i32 n) ",
                     "bool k(", "i32 f(i32 n,", "pub i32 f<T>(T ", "i32 f(i32 n"):
            src.write_text("module entry; import dep; " + tail)
            before = compare(src, "--root", root)
            dep.write_text("module dep; pub i32 other(){return ")
            assert before == compare(src, "--root", root)
            assert before["file"] == str(src) and before["start"] == len(src.read_bytes())
            dep.unlink()
        src.write_text("module entry; import dep; i32 f(){return ")
        before = compare(src, "--root", root)
        dep.write_text("module dep; pub i32 f(){return 1;}")
        assert before == compare(src, "--root", root)
        src.write_text("module entry; import dep;")
        for header, expected in (("pub i32 f( {", "Expected identifier"),
                                 ("i32 f<T>( {", "Expected identifier"),
                                 ("i32 f(i32[ {", "Expected positive array length")):
            dep.write_text("module dep; /* λ */ " + header + "} i32 g(){return 2;}")
            row = compare(src, "--root", root)
            assert row["file"] == str(dep) and row["message"] == expected, row
            assert dep.read_bytes()[row["start"]:row["end"]] == b"{", row
        dep.write_text("module dep; /* λ */ pub struct R{")
        row = compare(src, "--root", root)
        assert row["file"] == str(dep) and row["start"] == len(dep.read_bytes()), row
        # Type collection can reach this alias before checking the imported
        # function. An incomplete leaf wins until the signature is repaired.
        src.write_text("module entry; import dep; type P=dep.P; type F=fn()->P;")
        for tail in ("i32 invalid(", "pub i32 f(i32 n,", "i32 g()", "bool h"):
            dep.write_text("module dep; /* λ */ " + tail)
            row = compare(src, "--root", root)
            assert row["file"] == str(dep) and row["code"] == "E0100", row
            assert row["start"] == row["end"] == len(dep.read_bytes()), row
        # The leaf has no semicolon, but an earlier invalid type token
        # still wins over the EOF and the importer's missing type.
        for prefix, token in (("", "false"), ("", "1"), ("i32[", "]"),
                              ("i32[", "x"), ("slice<", ">"), ("X[", "?"), ("i32 ", "i32")):
            tail = "/* λ */ pub type P=" + prefix + token
            for where in (src, dep):
                if where == src:
                    src.write_text("module entry;" + tail)
                else:
                    src.write_text("module entry; import dep; type T=dep.Missing;")
                    dep.write_text("module dep;" + tail)
                row = compare(src, "--root", root)
                assert row["file"] == str(where) and row["code"] == "E0100", row
                assert where.read_bytes()[row["start"]:row["end"]] == token.encode(), row
        src.write_text("module entry; import dep; type P=dep.P; type F=fn()->P;")
        dep.write_text("module dep; i32 invalid(){return 0;}")
        row = compare(src, "--root", root)
        assert row["file"] == str(src) and row["code"] == "E0301", row
    print("UTF-8 failures and incomplete local and imported declarations matched the bootstrap")


def ownership_messages(cli, zero):
    """One ownership code covers place, storage, flow and suspension errors."""
    shared = (
        "struct S{i32* field;};",
        "type Bad=Option<slice<u8>>;",
        "i32* leak(){i32 n=42;return &n;}",
        "void f(){i32 n=1;auto p=&n;auto q=&mut *p;}",
        "void f(){i32 n=1;auto p=&mut n;auto q=p;}",
        "void f(){i32 n=1;auto p=&n;p=&n;}",
        "void f(){i32 n=1;auto p=&mut n;auto y=n;*p=y;}",
        "void f(){i32 n=1;auto p=&n;while(true){auto x=*p;n=2;}}",
        "void f(){auto x=1;auto g=fn[&x]()->i32{return x;};x=0;auto n=g();}",
        "struct Row{u8[9] bytes;i32 tag;};void f(Row r){"
        "auto v=view_mut(r.bytes,1,3);r.tag=7;v[0]=0;}",
        "void f(){auto a=[1,2];auto v=view(a,0,2);auto q=view_mut(v,0,1);}",
        "void g(mut i32* p,i32 n){}void f(){i32 n=1;g(&mut n,n);}",
        "void g(mut i32* p){}void f(){i32 n=1;const auto p=&mut n;g(p);}",
    )
    hosted = (
        "void f<T>(){}void g(){f::<slice<u8>>();}",
        "void f<T>(){}void g(){(f)::<fn_ref(i32)->i32>();}",
        "void f(){auto p=alloc(1);free(p);free(p);}",
        "void f(){auto p=alloc(1);auto q=move p;auto n=*p;free(q);}",
        "void f(){auto p=alloc(1);auto q=p;free(q);}",
        "void f(){auto p=alloc(1);p=alloc(2);free(p);}",
        "void f(){auto p=alloc(1);if(true){free(p);}}",
        "void f(){auto p=alloc(1);auto g=fn[p]()->i32{return *p;};free(p);}",
        "void f(){auto p=alloc(1);auto q=[move p];}",
        "void f(){auto p=alloc(1);}",
        "void f(){auto p=alloc(1);return;}",
        "void f(){i32 n=1;free(n);}",
        "void f(){i32 n=1;auto p=move n;}",
        "void f(){auto x=*alloc(1);}",
        "void f(){arena a{arena b{auto p=alloc(a,1);}}}",
        "async void f(){arena a{auto p=alloc(a,1);await yield_now();*p=2;}}",
        "async void f(){auto p=alloc(1);await yield_now();free(p);}",
        "async i32 f(){i32 n=1;auto p=&n;await sleep_ticks(2);return *p;}",
        "async i32 f(){i32 n=1;auto p=&n;auto c=await read_byte();return *p;}",
        "async own i32* f(){return alloc(1);}",
        "type Box=own i32*;type Make=async fn(i32)->Box;",
        "type P=i32*;type Make=fn(i32)->P;",
        "type P=mut i32*;type Make=fn_ref(i32)->P;",
        "type Box=own i32*;void f(fn(i32)->Box g){auto p=g(42);free(p);free(p);}",
        "type Box=own i32*;void f(fn_ref(i32)->Box g){auto p=g(42);return;}",
        "type Box=own i32*;i32 f(fn(i32)->Box g){return *g(42);}",
        "type Box=own i32*;i32 f(fn_ref(i32)->Box g){auto p=g(42);auto q=&*p;free(p);return *q;}",
        "type Box=own i32*;async void f(fn(i32)->Box g){auto p=g(1);await yield_now();free(p);}",
        "async void f(i32* p){}",
    )
    task = "async i32 child(){return 1;}"
    handles = (
        "auto j=child();",
        "auto j=child();return;",
        "auto j=child();j=child();",
        "scope{auto j=spawn child();auto x=await j;auto y=await j;}",
        "i32 n=1;auto p=&n;auto x=await child();auto y=*p;",
    )
    with tempfile.TemporaryDirectory() as name:
        src = Path(name) / "loans.c100"

        def check(body, *flags):
            src.write_text("module loans;" + body + "i32 main(){return 0;}")
            args = ("check", src, "--json", *flags)
            expected, actual = (json.loads(run(tool, *args, status=1)) for tool in (zero, cli))
            assert expected == actual, (body, flags, expected, actual)
            row, = actual["diagnostics"]
            assert row["code"] == "E0500", (body, row)

        for body in shared:
            check(body)
            check(body, "--freestanding")
        for body in hosted:
            check(body)
        for body in handles:
            check(task + "async void f(){" + body + "}")
    print("Ownership, loan and suspension reports matched stage zero")


def borrowed_operands(cli, zero):
    """An immediate address still requires a place with storage."""
    targets = [(), ("--freestanding", "--target", "x86_64-pc-linux-gnu"),
               ("--freestanding", "--target", "aarch64-linux-gnu")]
    with tempfile.TemporaryDirectory() as name:
        src = Path(name) / "borrow.c100"
        for operand in ("1", "mut 1", "true", "mut false", "-1", "(1)", "(1+1)",
                        "1.0", "mut 1.0", "cast<i32>(1)"):
            src.write_text(f"module borrow; i32 main(){{auto n=*(&{operand});return 0;}}")
            for flags in targets:
                args = ("check", src, "--json", *flags)
                expected = json.loads(run(zero, *args, status=1))
                actual = json.loads(run(cli, *args, status=1))
                assert actual == expected, (operand, flags, actual, expected)
                d, = actual["diagnostics"]
                assert d["code"] == "E0500" and d["message"] == "Borrow requires a compatible place"
    print("Invalid scalar borrow diagnostics matched hosted and freestanding checks")


def freestanding(cli, zero):
    """Exercise the transform checker with JSON as its only output."""
    def compare(*args, code=None):
        reports = [json.loads(run(exe, "check", *args, status=int(code is not None)))
                   for exe in (cli, zero)]
        for report in reports:
            assert report["ok"] == (code is None)
            if code:
                first, = report["diagnostics"]
                assert first["code"] == code and first.pop("message")
        assert reports[0] == reports[1], (args, reports)
        return reports[0]

    targets = ("x86_64-pc-linux-gnu", "aarch64-linux-gnu")
    sources = sorted((ROOT / "examples").rglob("*.c100"))
    for target in targets:
        accepted = 0
        for source in sources:
            root = ("--root", source.parent.parent) if source.parent.name in ("support", "tests") else ()
            args = ("check", source, *root, "--target", target, "--json", "--freestanding")
            # Derive the expected exit status independently. Compare the
            # entire report including the graph revision and imported paths.
            ref = subprocess.run((zero, *args), cwd=ROOT, capture_output=True,
                                 timeout=30, env={"PATH": "", "LC_ALL": "C"})
            assert ref.returncode in (0, 1) and not ref.stderr, (source, ref.stderr[:240])
            expected = json.loads(ref.stdout)
            actual = json.loads(run(cli, *args, status=ref.returncode))
            assert expected["ok"] == (ref.returncode == 0), (source, expected)
            accepted += expected["ok"]
            assert expected == actual, (source, target, expected, actual)
        rejected = len(sources) - accepted
        assert accepted >= 46 and rejected >= 29, (target, accepted, rejected)
        print(f"Freestanding {target} examples matched {accepted} accepted and {rejected} rejected")

    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        source = tmp / "unit.c100"
        root = tmp / 'different "root"'
        root.mkdir()
        dep = root / "helper.c100"
        valid = "module helper; pub i32 n(){return 1;}"
        dep.write_text(valid)
        source.write_text("module sample; import helper; "
                          "i32 transform_main(slice<u8> a,slice_mut<u8> b){return helper.n();}")
        for target, other in (targets, targets[::-1]):
            pin = tmp / target
            flags = ("--root", root, "--freestanding")
            run(zero, "lock", source, *flags, "--target", target, "-o", pin)
            unlocked = compare(source, "--target", target, "--json", *flags)
            locked = ("--locked", pin, *flags, "--json")
            assert compare(source, *locked, "--target", target) == unlocked
            compare(source, *locked, "--target", other, code="E0304")
            dep.write_text(valid.replace("return 1", "return 2"))
            compare(source, "--target", target, *locked, code="E0304")
            dep.write_text(valid.replace("return 1", "return missing"))
            report = compare(source, *flags, "--json", "--target", target, code="E0301")
            assert report["diagnostics"][0]["file"] == str(dep)
            dep.write_text(valid)

        flags = ("--freestanding", "--json")
        for body, code in (("i32 helper(){return 0;}", "E0301"),
                           ("i32 bytes_main(i32 x){return x;}", "E0400"),
                           ("i32 bytes_main(slice<u8> a){i32 x=;return 1;}", "E0100")):
            source.write_text("module sample; " + body)
            compare(source, *flags, code=code)

        # A program without an entry still needs body checking. Both
        # raw emitters must discard the earlier valid helper on failure.
        for target, mode in zip(targets, ("--transform", "--transform-aarch64")):
            for body, code in (
                ("i32 f(){return missing;}", "E0301"),
                ("i32 f(){return true;}", "E0400"),
                ("i32 f(){i32 value=;return 0;}", "E0100"),
                ("i32 f(){i32 value=9223372036854775807;return value;}", "E0401"),
                ("T id<T>(T x){return x;}i32 f(){return id::<i32>(false);}", "E0400"),
                ("i32 f(){return answer();}", "E0301"),
            ):
                source.write_text("module sample; i32 answer(){return 42;}" + body)
                report = compare(source, *flags, "--target", target, code=code)
                d, = report["diagnostics"]
                if "missing" in body:
                    assert source.read_bytes()[d["start"]:d["end"]] == b"missing"
                raw = subprocess.run([cli.with_name("c100-ir"), mode], input=source.read_bytes(),
                                     capture_output=True, timeout=15, env={"PATH": ""})
                assert raw.returncode == 1 and not raw.stdout, (mode, body, raw.stdout[:160])
                assert raw.stderr == f"{code} at [{d['start']},{d['end']})\n".encode(), raw.stderr
            dep.write_text("module helper; pub i32 n(){return undefined;}")
            source.write_text("module sample; import helper; i32 lib(){return helper.n();}")
            report = compare(source, *flags, "--root", root, "--target", target, code="E0301")
            d, = report["diagnostics"]
            assert d["file"] == str(dep) and dep.read_bytes()[d["start"]:d["end"]] == b"undefined"
            dep.write_text(valid)

        main = "i32 main(){return -17;}"
        reader = "pub i32 bytes_main(slice<u8> data){return 1;}"
        transform = "pub i32 transform_main(slice<u8> a,slice_mut<u8> b){return 2;}"
        source.write_text("module sample; " + main)
        for target in targets:
            compare(source, "--target", target, *flags)
        dep.write_text(valid + " i32 main(){return 0;}")
        source.write_text("module sample; import helper; i32 main(){return helper.n();}")
        compare(source, *flags, "--root", root)
        for target in targets:
            for name in ("main", "bytes_main", "transform_main"):
                for declaration in (f"pub i32 {name}<T>(T x){{return 42;}}",
                                    f"pub i32 {name}(i32 x){{return x;}}"):
                    source.write_text("module sample; " + declaration)
                    args = ("check", source, *flags, "--target", target)
                    reports = [json.loads(run(cc, *args, status=1)) for cc in (cli, zero)]
                    assert reports[0] == reports[1], (args, reports)
                dep.write_text(f"module helper; pub i32 {name}<T>(T x){{return 42;}}")
                source.write_text("module sample; import helper; "
                                  f"i32 main(){{return helper.{name}::<i32>(0);}}")
                compare(source, *flags, "--root", root, "--target", target,
                        code="E0400" if name == "main" else None)
            dep.write_text(valid)
        # Conflicting roots blame the same public declaration in either
        # order. Repeated names are ordinary duplicate declarations.
        for a, b in ((main, reader), (main, transform), (reader, transform)):
            for body in (a + b, b + a):
                source.write_text("module sample; " + body)
                compare(source, *flags, code="E0400")
        for body, code in ((reader * 2, "E0302"), (transform * 2, "E0302"),
                           ("pub i32 bytes_main(i32 n){return n;}", "E0400"),
                           ("pub async " + main, "E0400"),
                           ("async i32 job(){return 1;}" + main, "E0600")):
            source.write_text("module sample; " + body)
            compare(source, *flags, code=code)

        for target in targets:
            # The first hosted async import can occur in a dependency.
            dep.write_text("module helper; import std.async; pub i32 n(){return 1;}")
            source.write_text("module sample; import helper; async i32 job(){return helper.n();}" + main)
            report = compare(source, *flags, "--root", root, "--target", target, code="E0600")
            assert report["diagnostics"][0]["file"] == str(dep)
            dep.write_text(valid)
            for body in ("auto p=alloc((1+2));free(p);",
                         "arena local { if (true) { auto p=alloc(local,1); } }"):
                source.write_text("module sample; i32 main(){" + body + "return 42;}")
                compare(source, *flags, "--target", target, code="E0600")

        data = ("module sample; struct Pair { i32 n; }; struct Outer { Pair p; };"
                "i32 helper(slice<Outer> words){return 0;}"
                "i32 bytes_main(slice<u8> a){return 1;}")
        source.write_text(data)
        compare(source, *flags)
        data = data.replace("i32 n;", "Option<i32[2]> n;")
        source.write_text(data)
        for target in targets:
            compare(source, *flags, "--target", target)
        # Check nested arrays under a tag, record and slice on both targets.
        data = data.replace("struct Pair", "type Row=i32[2];struct Pair")
        data = data.replace("Option<i32[2]>", "Option<Row[2]>")
        source.write_text(data)
        assert json.loads(run(cli, "check", source, "--json"))["ok"]
        for target in targets:
            compare(source, *flags, "--target", target)
        for extra in (("--json",), ("--target", "invalid"), ("--require-cert", "helper", pin)):
            p = subprocess.run([cli, "check", source, *flags, *extra], capture_output=True, timeout=10)
            assert p.returncode == 2 and not p.stdout, (extra, p)
    print("Standalone freestanding reports checked both targets, pins, imports and lowering failures")


def compare(cli, zero):
    def check(*args, status=0):
        standalone, reference = [json.loads(run(exe, "check", *args, "--json", status=status))
                                 for exe in (cli, zero)]
        assert standalone["ok"] == (status == 0)
        if status:
            for obj in (standalone, reference):
                first = obj["diagnostics"][0]
                assert first.pop("message") and first["severity"] == "error"
                del obj["diagnostics"][1:]
        assert standalone == reference, (args, standalone, reference)
        return standalone["revision"]

    # These trusted test modules construct many bodies at runtime. Use
    # their exact declarations and whitespace so their first diagnostic
    # and byte range remain comparable, even on generated limit cases.
    from test_sema import CASES as semantic
    from test_async_sema import CASES as asynchronous
    from test_extension_sema import ERRORS, PROGRAMS
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "case.c100"
        for suite, cases, suffix in (
            ("semantic", semantic, "\n"),
            ("async", asynchronous, "\n"),
            ("extensions", ERRORS + [("", text) for _, text in PROGRAMS], ""),
        ):
            for index, (code, text) in enumerate(cases):
                source.write_text("module demo;\n" + text + suffix, encoding="utf-8")
                try:
                    check(source, status=int(bool(code)))
                except AssertionError as exc:
                    raise AssertionError((suite, index, text[:120], exc)) from exc
            print(f"Matched revisions, outcomes and first errors for {len(cases)} {suite} inputs")

    for row in json.loads((ROOT/"tests/manifest.json").read_bytes()):
        check(ROOT/"tests"/row["file"], status=int(str(row["expect"]).startswith("E")))
    # Check the actual compiler, tools and library graphs, not only
    # synthesized test strings. Preserve the project root for submodules.
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root/"tools").mkdir()
        shutil.copyfile(ROOT/"tools/ieee.c100", root/"tools/ieee.c100")
        modules = 0
        for group in ("examples", "tools", "compiler", "tests/replay"):
            for file in sorted((ROOT/group).rglob("*.c100")):
                args = []
                if file == ROOT/"tools/rounding.c100":
                    # The checkout also contains std/, which may never
                    # shadow the installed compiler's standard library.
                    args = ["--root", root]
                elif file.is_relative_to(ROOT/"examples/project"):
                    args = ["--root", ROOT/"examples/project"]
                check(file, *args)
                modules += 1
        standard = sorted((ROOT/"std").glob("*.c100"))
        entry = root/"main.c100"
        # Each compiler recognizes its own installed directory. Use a
        # separate project copy so this really is a shadow in both.
        shadow = root/"shadow"
        shadow.mkdir()
        for lib in standard:
            copy = shadow/lib.name
            shutil.copyfile(lib, copy)
            check(copy, status=1)
            entry.write_text(f"module probe; import std.{lib.stem}; i32 main(){{return 0;}}\n")
            check(entry)
        # Even when no installed module has this name, a project file
        # cannot claim it. Importing that missing name is a different
        # error, with a span covering the import rather than [0,0).
        entry.write_text("module std.uninstalled; import std.stream;")
        check(entry, status=1)
        entry.write_text("module probe; import std.uninstalled;")
        check(entry, status=1)
        assert modules >= 104 and len(standard) >= 26
        print(f"Matched {modules} shipped inputs and {len(standard)} standard imports and shadow checks")
    check("--project", "examples/project", "--entry")

    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        root = folder/'Dép "X"\n\\'
        (root/"sub").mkdir(parents=True)
        src = folder/'entry \t"A" 🔎.c100'
        lib = root/"sub/value.c100"
        args = (src, "--root", root)
        src.write_text("module entry; import sub.value; i32 main(){return value.answer();}\n")
        lib.write_text("module sub.value; pub i32 answer(){return 42;}\n")
        initial = check(*args)
        report = json.loads(run(cli, "prove", *args, "--json"))
        assert report["revision"] == initial
        pin = folder/"pin"
        run(cli, "lock", *args, "-o", pin)
        assert check(*args, "--locked", pin) == initial
        lib.write_text(lib.read_text() + "// Δ\r\n")
        assert check(*args) != initial
        stale = json.loads(run(cli, "check", *args, "--locked", pin, "--json", status=1))
        assert stale["diagnostics"][0]["code"] == "E0304"
        for body in ["return false;", "return missing();", "return @;"]:
            lib.write_text("module sub.value; pub i32 answer(){" + body + "}\n")
            check(*args, status=1)
        for body in ("i32[2] v=[0,1]; missing", "return ; +;", "return ;",
                     "missing(); return 0;", "1.23e-5;", "#prove(1.0==1.0);return 0;"):
            src.write_text("module entry; i32 main(){" + body + "}")
            check(*args, status=1)
        # Finish parsing the import list before loading its first file.
        # Its syntax error wins even over missing, cyclic or duplicate
        # imports. A later file must not contribute to the revision.
        for body in ("import absent; import broken. /* Δ */ ;",
                     "import entry; import std. /* gap */ slice",
                     "import sub.value; import sub.value; import a..b;",
                     "import absent; pub import sub.value;",
                     "i32 f(){return 0;} import sub.value;"):
            src.write_text("module entry; " + body)
            check(*args, status=1)
        src.write_text("module entry; import sub.value; import .broken;")
        malformed = check(*args, status=1)
        lib.write_text("module sub.value; pub i32 answer(){return 42;}")
        assert check(*args, status=1) == malformed
        # Resolve every dependency before binding qualifiers. A repeated
        # edge and two distinct modules with the same short name both
        # conflict. Missing files and cycles take precedence in either case.
        (root/"value.c100").write_text("module value;")
        (root/"branch.c100").write_text("module branch; import sub.value; import value;")
        (root/"cycle.c100").write_text("module cycle; import entry;")
        (root/"result.c100").write_text("module result;")
        (root/"main.c100").write_text("module main;")
        (root/"invalid.c100").write_text("module invalid; import incomplete.;")
        for imports in ("import sub.value; import sub.value;",
                        "import sub.value; import value;",
                        "import branch;", "import result;", "import main;"):
            for last in ("", " import absent;", " import cycle;", " import invalid;"):
                src.write_text("module entry; " + imports + last)
                check(*args, status=1)
        # Both files now contain collisions. The root binds first and
        # the revision includes all successfully loaded files.
        src.write_text("module entry; import branch; import sub.value; import value;")
        duplicate = check(*args, status=1)
        lib.write_text(lib.read_text() + "// changed")
        assert check(*args, status=1) != duplicate
        check(*args, "--locked", pin, status=1)
        # The same priority applies inside a dependency. The diagnostic
        # uses that file's own byte coordinates, including multibyte trivia.
        src.write_text("module entry; import sub.value;")
        lib.write_text("module sub.value; import absent; import a. /* Δ */ i32;")
        check(*args, status=1)
        # A truncated importer stops at its own EOF, before any
        # transitive reads, even if that import would itself fail.
        lib.write_text("module sub.value; import absent; pub")
        src.write_text("module entry; import sub.value; i32 main(){return")
        before = check(*args, status=1)
        lib.write_text("module sub.value; pub i32 f( {")
        assert check(*args, status=1) == before
        src.write_text("module entry; import sub.value;")
        check(*args, status=1)
        lib.write_text("module sub.value; import absent; pub")
        check(*args, status=1)
        lib.write_text("module sub.value; import absent; i32 f(){ /* } */ ")
        check(*args, status=1)
        # All signatures exist, but both bodies have an unresolved
        # name. The importer wins, then the dependency after repair.
        lib.write_text("module sub.value; pub i32 answer(){return absent();}")
        src.write_text("module entry; import sub.value; i32 main(){return value.unknown();}")
        check(*args, status=1)
        src.write_text("module entry; import sub.value; i32 main(){return value.answer();}")
        check(*args, status=1)
        lib.write_text("module sub.value; pub struct R{i32 x;}; pub R keep(R v){return v;}")
        src.write_text("module entry; import sub.value; i32 main(){i32[2] a=[1,2];"
                       "value.keep(view_mut(a,0,2));return 0;}")
        check(*args, status=1)
        # Parse failures identify the prefix through the failing file.
        # Changes to a later file affect a checked revision only.
        src.write_text("module entry; import sub.value; i32 main(){return %1;}")
        truncated = check(*args, status=1)
        lib.write_text(lib.read_text() + "// updated")
        assert check(*args, status=1) == truncated
        src.write_text("module entry; import sub.value; i32 main(){return 0;}")
        complete = check(*args)
        lib.write_text(lib.read_text() + " again")
        assert check(*args) != complete
        # A later structural error must not hide an earlier malformed
        # statement or import clause.
        src.write_text("module app; import std.math; i32 x(){return 0 }i32 z(){return +;}")
        check(*args, status=1)
        src.write_text("module app; import std.math i32 x(){return 0;} i32 z(){")
        check(*args, status=1)
        src.write_text("module app; import std.math; struct R{i32 n;};"
                       "i32 x(){return 1 2;} i32 z(){")
        check(*args, status=1)
        # Diagnose a bad slice argument before an unrelated result
        # mismatch. A compatible borrow leaves the result error intact.
        for mode in ("slice<u8>", "slice_mut<i32>", "slice<i32>"):
            for make in ("view", "view_mut"):
                src.write_text(f"module app; import std.math; bool k({mode} x){{return false;}}"
                               f"i32 main(){{i32[2] a=[1,2];return k({make}(a,0,2));}}")
                check(*args, status=1)
        # The 212th proof edge used to share storage with diagnostic
        # state. Check truth, refutation and subsequent error recovery.
        prefix = "module edges; i32 main(){" + "".join(
            f"u32 v{i}={i};" for i in range(212))
        for statement, status in (("#prove(v211==211);", 0), ("#prove(v211==212);", 1),
                                  ("#prove(true);missing ", 1)):
            src.write_text(prefix + statement + "return 0;}")
            check(*args, status=status)
        for program in (
            "T id<T>(T x){return x;} i32 main(){return id::<bool>(1);}",
            "void grow<T>(){grow::<Option<T>>();} i32 main(){grow::<u8>();return 0;}",
            "T f(T a){return a;} i32 main(){missing return 1;}",
        ):
            src.write_text("module entry;" + program)
            check(*args, status=1)
        src.write_text("module entry; i32 main(){return false;}")
        check(*args, status=1)
        src.write_text("module entry; i32 main(){return 42;}")
        check(*args)
        # The lock is not valid evidence. The guarded request now reaches
        # replay and reports the same rejection as the hosted checker.
        check(src, "--require-cert", "main", pin, status=1)
        for invalid in [("--json",), ("--project", root), (src, "--json"),
                        (src, "--require-cert", "main", "--locked")]:
            p = subprocess.run([cli, "check", *invalid, "--json"], capture_output=True, timeout=10)
            assert p.returncode == 2 and not p.stdout, (invalid, p)

    print("Standalone check JSON matched revision, code, path and span on corpus and imported modules")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("--zero", type=Path, required=True)
    args = parser.parse_args()
    parallel_conflicts(args.cli.resolve(), args.zero.resolve())
    array_syntax(args.cli.resolve(), args.zero.resolve())
    resources(args.cli.resolve(), args.zero.resolve())
    local_declarations(args.cli.resolve(), args.zero.resolve())
    pointer_aliases(args.cli.resolve(), args.zero.resolve())
    generic_contexts(args.cli.resolve(), args.zero.resolve())
    async_contexts(args.cli.resolve(), args.zero.resolve())
    numeric_contexts(args.cli.resolve(), args.zero.resolve())
    async_templates(args.cli.resolve(), args.zero.resolve())
    callback_syntax(args.cli.resolve(), args.zero.resolve())
    layout_cycles(args.cli.resolve(), args.zero.resolve())
    inline_results(args.cli.resolve(), args.zero.resolve())
    inline_fields(args.cli.resolve(), args.zero.resolve())
    grouped_intrinsics(args.cli.resolve(), args.zero.resolve())
    worker_float_proofs(args.cli.resolve(), args.zero.resolve())
    parallel_batches(args.cli.resolve(), args.zero.resolve())
    rejected_map_reports(args.cli.resolve(), args.zero.resolve())
    grouped_constructors(args.cli.resolve(), args.zero.resolve())
    tag_theorems(args.cli.resolve(), args.zero.resolve())
    index_reborrows(args.cli.resolve(), args.zero.resolve())
    loop_ownership(args.cli.resolve(), args.zero.resolve())
    short_ownership(args.cli.resolve(), args.zero.resolve())
    effect_obligation_messages(args.cli.resolve(), args.zero.resolve())
    proof_errors(args.cli.resolve(), args.zero.resolve())
    strict_certificates(args.cli.resolve(), args.zero.resolve())
    strict_receipts(args.cli.resolve())
    certificate_refusals(args.cli.resolve(), args.zero.resolve())
    numerical_witnesses(args.cli.resolve(), args.zero.resolve())
    guarded_checks(args.cli.resolve(), args.zero.resolve())
    forbidden_expressions(args.cli.resolve(), args.zero.resolve())
    aggregate_clauses(args.cli.resolve(), args.zero.resolve())
    manifest_diagnostics(args.cli.resolve(), args.zero.resolve())
    mixed_operands(args.cli.resolve(), args.zero.resolve())
    statement_errors(args.cli.resolve(), args.zero.resolve())
    project_main_diagnostics(args.cli.resolve(), args.zero.resolve())
    qualified_value_errors(args.cli.resolve(), args.zero.resolve())
    imported_names(args.cli.resolve(), args.zero.resolve())
    declaration_modifiers(args.cli.resolve(), args.zero.resolve())
    body_directives(args.cli.resolve(), args.zero.resolve())
    nested_error_priority(args.cli.resolve(), args.zero.resolve())
    incomplete_files(args.cli.resolve(), args.zero.resolve())
    ownership_messages(args.cli.resolve(), args.zero.resolve())
    borrowed_operands(args.cli.resolve(), args.zero.resolve())
    freestanding(args.cli.resolve(), args.zero.resolve())
    compare(args.cli.resolve(), args.zero.resolve())
