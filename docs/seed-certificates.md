# Ordered quotient certificates with the standalone compiler

The Linux x86-64 stream compiler can issue and replay the
[ordered quotient rule](certificates.md#checked-unsigned-quotient-proposition)
using only its own executable. It accepts the same `C100-CERT 1`
artifact bytes as stage zero. Run from the direct package directory.

```sh
set -eu
mkdir -p build
bin/c100-ir --certify midpoint <examples/midpoint.c100 >build/midpoint.cert
{
    cat examples/midpoint.c100
    printf '\000'
    cat build/midpoint.cert
} | bin/c100-ir --replay-proof midpoint
```

The first command reads a single source file and writes a certificate to
standard output. The second reads source bytes, one NUL separator and
the exact artifact through EOF, including its final newline. Extra bytes
invalidate the artifact. Use a file or pipe that preserves the final newline.
Both commands take exactly one function name. The total input limit is
2 MiB, including the separator and evidence. The artifact limit is 8 KiB.

A successful replay writes JSON naming the checked function, its
half-open source byte span, unsigned width, divisor, trust assumptions
and four checked claims. For `midpoint`, the divisor is two. The proof
establishes safe subtraction, a nonzero divisor, safe addition and the
declared range at the typed syntax tree. Neither the whole program nor
the generated machine code is certified. No runtime guards are removed.

## Reading a refusal

Both commands run the ordinary seed checker, including mandatory
theorems in unselected functions. Any source error stops the command.
Proof refusals return 1 with `E0700` on standard error. The span helps
identify what failed.

| Span | Interpretation |
| --- | --- |
| `[0,0)` | No matching ordinary function was selected. |
| Selected declaration | The function does not match the supported proposition. |
| Function name | Evidence is missing, malformed, stale, oversized or failed replay. |

No failed proof writes a certificate or success report. The shell
opens redirected files before the compiler starts. To keep an existing
certificate on failure, direct output to a fresh file and rename it
only on success. A usage error or stream I/O failure exits with 2.

## What the checker trusts

The [C100 compiler](../compiler/seed.c100) reconstructs the exact two
clauses, one return expression, operand types and binder identities
from the checked declaration. A renamed parameter can preserve a proof.
Changing the module, function, width or divisor requires new evidence.
The rule accepts only `u8`, `u16` and `u32` with a positive literal
divisor at most 2,147,483,647 that fits the selected type. It excludes
generic instances, asynchronous functions, additional statements and
additional contracts. Inputs cannot import other modules or claim the
reserved standard library namespace.

Generation and replay use a shared verifier. The generator offers five
linear combinations. Replay reads the five rows from the supplied
artifact and skips generation. Both paths check the entry witness,
permitted earlier facts, nonnegative weights, fixed edge order and exact
integer coefficients. The embedded quotient rules mirror the
[C100 replay kernel](../tools/cert.c100). Natural division and
nonnegative linear combination are the mathematical rules of trust.
See [required evidence](direct-dist.md#require-evidence-before-using-a-program)\nfor checked publication. Other certificate families and proof cache operations
remain in the [stage-zero driver](certificates.md).

From the repository, the [interchange test](../tools/test_seed_certificates.py)
checks both issuers against both replay paths and tests mutations of
source, header, numeric fields and row dependencies.

```sh
python3 tools/test_seed_certificates.py --stream bin/c100-ir --zero build/c100
```
