# Reusing a checked product across a call

[The blend example](../examples/numerical/product_add.c100) calls an
[imported product function](../examples/numerical/accuracy.c100), then
adds a third operand. Its proof has two parts. The compiler first checks
the imported product. It then checks that the caller satisfies both
preconditions and that the rounded intermediate gives a valid bound
for the final addition.

## Issue and replay

From the checkout root, start with a new private cache directory.

```sh
dir=$(mktemp -d)
src=examples/numerical/product_add.c100
build/c100 prove examples/numerical/accuracy.c100 --certify product \
  --proof-cache "$dir/library" -o "$dir/product.cert" --json
build/c100 prove "$src" --strict --certify blend \
  --proof-cache "$dir/library" -o "$dir/blend.cert" --json
build/c100 replay-proof "$src" blend "$dir/blend.cert" --json
build/c100 check "$src" \
  --require-cert blend@ieee-product-add-v1=64:800:800:12:1:8589934592:1:1000000000 \
  "$dir/blend.cert"
```

The first command that issues a certificate populates one slot with the
product lemma. The next can reuse that lemma while deriving the caller.
The blend artifact carries both proofs. Independent replay takes the
source graph and the blend artifact and runs the installed checker.
It needs neither the separate product artifact nor the library directory.

The exact policy pin specifies width, the three caller input radii in
parameter order, the caller numerator and denominator, then the helper
numerator and denominator. Every field is a canonical unsigned decimal
integer. A bare rule name admits any successfully checked instance.
Each issued artifact binds the concrete caller and helper identities
as well as their propositions, even without a policy pin.

## Checked rule

The caller uses the [separate multiply-add clauses](multiply-add-proofs.md)
and one return statement of this form.

```c
return accuracy.product(x, y) + z;
```

An unqualified local function is also allowed. Binding must resolve
directly to a synchronous, effect-free, nongeneric
[product declaration](float-proofs.md) with the same floating type for
both parameters and result. Its body must multiply its first and second
parameters in that order. The caller passes its own first and second
parameters unchanged and adds its third. Substitutions, swapped arguments,
indirect calls, additional operations and recursive assumptions fall
outside the rule.

The helper permits finite stored inputs of magnitude at most 1000.
Each positive integer caller radius is at most 1000. The caller therefore
establishes the two preconditions, and its domain includes all three zero
operands. The proof applies only at this exact call site. Calls in other
functions retain their own obligations, and all executable guards remain
present.

The product certificate checks the single nearest-even multiplication
itself. This matters because the helper in the example promises an error
of at most 1/1000000000, which is larger than the bound required by the
caller. The verified operation on the caller’s narrower box gives the
stronger half-gap guarantee. With radii 800, 800 and 12, the rounded
product has magnitude at most 640000. The exact product interval has
representable endpoints, so rounding stays within the interval. The
sum before the second rounding has magnitude at most 640012. Each
binary64 rounding contributes at most 1/17179869184 absolute error.
Their combined bound is 1/8589934592.

The `ieee-product-add-v1` header identifies the actual callee, argument
order, addition, signature flags, effect summaries, format, target,
premises and conclusion. A `C100-DEPENDENCY 1` section records the
reconstructed `ieee-product-v1` proposition and signature. The evidence
rows in the example are

```text
prd 1000 1000 1000000 19
prd 52 1023 33 34
pad 800 800 12 2
pad 640000 640012 19 19
pad 34 34 2 34
pad 1 0 1 2
```

The first two rows must replay successfully before the caller may use
the dependency. The next three describe the two-round enclosure. The
last names dependency 1 and parameters 0, 1 and 2 in order. The
[checked link](../tools/rounding.c100) verifies those indices, the
matching widths, helper input caps, half-gap exponent, helper allowance
and containment of the caller’s input box. The same rounding checker
independently rederives the enclosure. The driver trusts checked source
binding, matching and the [installed numerical kernel](float-proofs.md).
The claim covers this typed function under its entry conditions.
Backend correctness and unrelated functions require separate evidence.

## Reuse and invalidation

A lookup compares the full versioned proposition before replaying any
candidate. Each parent key includes the imported lemma’s identity and
complete goal. Both rows of the imported proof must pass even if a
matching parent slot is already available. The bounded
[lemma library](proof-cache.md) can evict a slot. A collision may cost a
hit but cannot grant a theorem.

| Change to the example | Product lemma | Caller lemma |
| --- | --- | --- |
| Comment in the helper | Reuse and replay | Reuse and replay |
| Caller radius changes from 800 to 801 | Reuse and replay | Reconstruct and replay |
| Helper denominator changes to 999999999 | Reconstruct and replay | Reconstruct and replay |
| Helper multiplication changes to addition | Unsupported | Publication blocked |
| Damaged helper proof rows | Require checked replacement | Replay after child repair |

A fresh compile can reuse evidence after a comment edit. A prepared live
job still requires exact source bytes at commit, including all imports
and the installed checker files. Post-preparation changes reject that
job and leave the active generation available. Live derivation works
in memory. It does not read or write this disk library.

## Measuring costs

```sh
python3 bench/numerical_proofs.py --samples 10 --warmup 1 \
  --compiler build/c100 --json build/numerical-timings.json
python3 tools/test_float_dependencies.py build/c100
```

The [benchmark](../bench/numerical_proofs.py) runs an independent process
per request. An optional `--cpu N` selects a logical CPU. Each sample
begins with an empty library, repeats the request, edits a helper comment,
changes one caller radius, changes the helper rational and repeats the
updated request. It checks the hit pattern 0, 2, 2, 1, 0, 2 and independently
replays each artifact in a new process. The table prints median and p95
milliseconds. The optional JSON preserves raw nanoseconds per sample.

| Timing | Interpretation |
| --- | --- |
| `wall` | Full issuance command, including startup, elaboration, mandatory numerical checks and JSON |
| `issue_ns` | Reconstruction of the proof graph through publication of the selected artifact |
| `derive_ns` | Construction of missing candidate rows |
| `replay_ns` | Checking candidate rows, including cache hits and attempted repairs |
| `cache_ns` | Library header generation, lookup, parsing and optional replacement, excluding construction and replay |
| `graph+publish` | Issuance time left after subtracting construction, replay and library time |
| `standalone` | Full independent replay command without the library |

The three component timers are included in `issue_ns`. The dependency
record reports its own share of each component. A warm hit can reduce
construction to zero. The mandatory numerical pass and replay still run.
Wall times also include scheduling and filesystem delays, so a hit count
alone does not predict speedup.
