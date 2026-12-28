# Freestanding objects

Stage zero can turn a synchronous C100 program into a relocatable Linux
x86-64 or AArch64 object with no external symbols to resolve. The [packet example](../examples/packet.c100)
calls the same parser as the [in-memory example](../examples/message.c100).
The embedding application controls where bytes come from and owns all
working memory.

```sh
make
build/c100 build examples/packet.c100 --freestanding --opt 2 -o build/packet.o
nm -u build/packet.o
python3 tools/test_core.py build/c100
```

The `nm` command should print nothing. The test links a C harness, reads a
hosted file, and supplies successively longer prefixes to simulate partial
delivery. It checks lengths 0 through 255 and buffers of 1 through 80 bytes
at both optimization levels. This tests incremental delivery to a stateless
parser. It does not run an async executor.

## Embedding contract

Choose one root entry, either `i32 main()` or
`i32 bytes_main(slice<u8> input)`. Programs containing allocation, free
or arena instructions are rejected in this profile, including unused
functions that emit those operations. Host replacement and live shared
libraries cannot be combined with this build mode. The matching
[header](../runtime/core.h) declares the C entry.

```c
#include "runtime/core.h"

int main(void) {
    uint64_t scratch[4096];
    const uint8_t bytes[] = {3, 65, 66, 67};
    int32_t result;
    int trap = c100_run(scratch, 4096, bytes, sizeof bytes, &result);
    if (trap) return trap;
    return result == 3 ? 0 : 1;
}
```

Save the example as `build/embed.c` and link with
`cc -I. build/embed.c build/packet.o -o build/embed`. A successful call
returns zero and writes the signed C100 result. This example expects 3.
The packet program reports truncated input as −1 and oversize input as −2.
A [runtime trap](../runtime/README.md) returns its positive code and leaves
the output untouched. A trap never turns into a typed error.

Provide valid, disjoint buffers for input, scratch and output. The input may
be null when the byte count is zero. Pass a cell count for scratch and a
byte count for input. Reserve one cell per byte, plus each active function's
`slots` from `c100 ir` and one bookkeeping cell per frame. Insufficient space
returns 7. The runtime also uses the native call stack and caps depth at 512.
Each invocation needs its own scratch. The API does not retain pointers or
clear scratch on exit.

Link one generated program per final image. The profile provides no time
budget or isolation against nonterminating code.

## Linux AArch64 objects

The development driver runs on Linux x86-64. Use `--freestanding` on
`check` to validate the core profile without invoking the backend.
The default object target is `x86_64-pc-linux-gnu`. To emit an AArch64
ELF object use a Clang distribution with AArch64 code generation and
the LLD linker (`ld.lld`) on PATH. A target libc or sysroot is unnecessary.

```sh
build/c100 check examples/packet.c100 --freestanding --target aarch64-linux-gnu --json
build/c100 build examples/packet.c100 --freestanding --target aarch64-linux-gnu --opt 2 -o build/arm.o
nm -u build/arm.o
python3 tools/test_aarch64.py build/c100
```

The backend emits and links target-specific objects. The driver checks
the ELF header for a little-endian 64-bit relocatable object of the
requested machine type before publication. A target flag on a hosted
build is an error. Use a [separate dependency lock](lock.md) per target.

The [runtime](../runtime/core.c) uses Clang's setjmp builtins on x86-64.
On little-endian AArch64 Linux, a synchronous AAPCS64 call frame saves
the stack pointer, x19–x30 and the low halves of v8–v15. A trap restores
that frame directly and returns the positive trap number. The saved
stack pointer belongs to one invocation. Its lifetime ends on return.
This profile assumes the ordinary Linux LP64 calling convention, without
mandatory return-address signing, an alternate shadow stack or external
unwinding through C100 frames.

The [execution suite](../tools/test_aarch64.py) links static test images
without libc and runs them on Linux x86-64 and under `qemu-aarch64`.
Set `QEMU_AARCH64` to an alternate emulator path. The tests cover
packet prefixes, scratch exhaustion, traps, repeated invocations, ABI
preservation, callable values and byte decoding at both optimization
levels. The QEMU job is separate from the source bootstrap and host
validation jobs. The AArch64 tests do not cover a physical device,
an OS loader for hosted programs or asynchronous execution.
