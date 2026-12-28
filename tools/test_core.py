"""Link and run a freestanding object with real and incrementally delivered bytes."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv)>1 else ROOT/"build/c100").resolve()
CLANG = os.environ.get("C100_CLANG","clang")
HARNESS = r"""
#include "runtime/core.h"
#include <assert.h>
#include <stdio.h>
#define LENGTH(a) (sizeof(a)/sizeof((a)[0]))
static uint64_t scratch[4096];

static void check(const uint8_t *p, size_t n, int32_t expected) {
    int32_t value = -99;
    assert(c100_run(scratch, LENGTH(scratch), p, n, &value) == 0);
    assert(value == expected);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    FILE *f = fopen(argv[1],"rb");
    assert(f);
    uint8_t message[80];
    size_t n = fread(message,1,sizeof message,f);
    assert(fclose(f) == 0 && n == 5);
    check(message,n,4);
    /* Simulated ready events deliver one more byte each time. No parser
       state is retained between calls, and there is no executor in core. */
    for (size_t i=0; i<n; ++i) check(message,i,-1);
    check(NULL,0,-1);
    for (unsigned k=0; k<=255; ++k) {
        message[0] = (uint8_t)k;
        for (size_t len=1; len<=sizeof message; ++len) {
            for (size_t i=1; i<len; ++i) message[i] = (uint8_t)i;
            check(message,len,k>64 ? -2 : len<=k ? -1 : (int)k);
        }
    }
    int32_t value=42;
    assert(c100_run(scratch,6,message,5,&value)==7 && value==42);
    assert(c100_run(scratch,1,message,5,&value)==7 && value==42);
    assert(c100_run(scratch,LENGTH(scratch),NULL,1,&value)==7 && value==42);
}
"""
TRAP = r"""
#include "runtime/core.h"
#include <assert.h>
int main(void) {
    uint64_t scratch[4096];
    int32_t out=21;
    assert(c100_run(scratch,4096,0,0,&out)==3 && out==21);
    return 0;
}
"""


def run(*cmd, status=0):
    p = subprocess.run(cmd,cwd=ROOT,text=True,capture_output=True,timeout=20)
    assert p.returncode == status, (cmd,p.returncode,p.stdout,p.stderr)
    return p


def main():
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        obj = tmp / "portable core.o"
        binary = tmp / "runner"
        src = tmp / "user.c100"
        host = tmp / "host.c"
        message = tmp / "file.bin"
        message.write_bytes(b"\x04C100")
        for opt in ["0", "2"]:
            src.write_text("module guard; i32 main(){#check(false);return 42;}")
            for unit, harness in [(ROOT/"examples/packet.c100",HARNESS), (src,TRAP)]:
                run(CC,"build",unit,"--freestanding","--opt",opt,"-o",obj)
                assert not run("nm","-u",obj).stdout.strip()
                host.write_text(harness)
                run(CLANG,"-std=c99","-Wall","-Werror","-I",ROOT,host,obj,"-o",binary)
                run(binary,*([message] if harness == HARNESS else []))
        before = obj.read_bytes()
        for body in ("i32 bytes_main(slice<i32> x){return 0;}",
                     "i32 bytes_main(slice_mut<u8> x){return 0;}",
                     "i32 main(){auto p=alloc(0);free(p);return 0;}",
                     "i32 main(){arena r{} return 0;}",
                     "i32 bytes_main(slice<u8> x){return 0;} i32 main(){return 0;}", ""):
            src.write_text("module x;" + body)
            run(CC,"build",src,"--freestanding","-o",obj,status=1)
            assert obj.read_bytes() == before
        for option in (["--shared"], ["--host",str(host)]):
            run(CC,"build",src,"--freestanding",*option,"-o",obj,status=2)
            assert obj.read_bytes() == before
    print("Freestanding linkage, hosted file, every byte prefix, partial delivery and traps passed")


if __name__ == "__main__":
    main()
