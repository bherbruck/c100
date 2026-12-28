"""One explicit trusted ELF dependency for a checked C import adapter."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
COMPILER = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()


def run(*args, status=0):
    p = subprocess.run(args, cwd=folder, text=True, capture_output=True, timeout=90)
    assert p.returncode == status, (p.returncode, args, p.stderr[:500])


with tempfile.TemporaryDirectory(prefix="object import ") as folder:
    base = Path(folder)
    src = base / "index.c100"
    src.write_text("""module demo;
#extern_c f64 triple(f64 a);
i32 main(){#check(triple(2.0)==6.0);return 0;}
""")
    adapter = base/"bridge.c"
    adapter.write_text("""extern double mul3(double);
double c100_import_triple(double a){return mul3(a);}
""")
    provider = base/"provider.c"
    provider.write_text("double mul3(double a){return 3.0*a;}")
    exe = base/"app"
    cmd = [COMPILER,"build",src,"--c-imports",adapter]
    for name, flags in [("-strange name.o",["-c"]), ("object.c",["-c"]), ("@strange name.so",["-shared","-fPIC"])]:
        obj = base/name
        run(os.getenv("CC","cc"),provider,*flags,"-o",obj)
        before = obj.read_bytes()
        for opt in ("0","2"):
            run(*cmd,"--c-object",name,"--opt",opt,"-o",exe)
            run(exe)
        hardlink, symlink = base/"hard", base/"soft"
        os.link(obj,hardlink)
        symlink.symlink_to(obj)
        for alias in (obj,hardlink,symlink):
            run(*cmd,"--c-object",obj,"-o",alias,status=2)
            assert alias.read_bytes() == before and obj.read_bytes() == before
        hardlink.unlink()
        symlink.unlink()
    previous = exe.read_bytes()
    foreign = base/"wrong.o"
    foreign.write_bytes(before[:18]+b"\xb7\x00"+before[20:])
    fifo = base/"pipe"
    os.mkfifo(fifo)
    for item in ("", base/"missing", base, provider, foreign, fifo):
        run(*cmd,"--c-object",item,"-o",exe,status=2)
        assert exe.read_bytes() == previous
    run(*cmd,"--c-object",obj,"--c-object",obj,"-o",exe,status=2)
    run(COMPILER,"build",src,"--c-object",obj,"-o",exe,status=2)
    run(*cmd,"-o",exe,status=2)
    assert exe.read_bytes() == previous
print("C object imports passed static and dynamic links, aliases and rejected inputs")
