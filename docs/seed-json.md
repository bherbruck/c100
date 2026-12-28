# Self-hosted JSON checks

The seed compiler accepts [std.json](../std/json.c100) unchanged. The
[tokenizer](../examples/json_tokens.c100), [member reader](../examples/json_members.c100),
[string encoder](../examples/json_encode.c100) and [pointer lookup](../examples/json_pointer.c100)
all use the ordinary module loader and checked C backend. See the
[JSON API](json.md) for the supported inputs and errors.

From the repository root, with a C99 compiler and Clang available, run

~~~sh
sh bootstrap/stage0.sh
build/c100 bootstrap
python3 tools/test_seed_json.py
build/stage3 build examples/json_pointer.c100 --opt 2 -o build/seed-json
build/seed-json
~~~

## Proof rules exercised by JSON

* In a loop-free function, an unsigned copy keeps the value read at
  initialization. A later write to its source cannot change the copy.
  A write to the copy can invalidate that fact. A sibling write can
  be excluded only when its path and the current path require opposite
  outcomes of the same condition occurrence. Repeating the condition
  in another statement does not suffice. Unsigned narrowing can use a
  literal upper bound that still holds at the cast.
* A checked remaining length can justify a helper call at an advanced
  offset. Reading four bytes at `i + 2` requires six bytes at `i` in
  the same slice. The verifier checks the step, suffix and addition.
  The precondition witness search also tries length 256 for all slices
  with scalar parameters zero and allows a single nonnegative unsigned
  subtraction between witness atoms. A witness shows that the guards can
  hold together. Safety still has to hold for all admitted inputs.
* During loop checking, each `match` arm starts from the same incoming
  bounds. A continuing join forgets bounds for unsigned variables written
  in any arm. Whole enum and record assignments can update parser state
  without inferring numeric bounds from the new fields. Creating a view
  requires ordered endpoints within its immediate base. A shorter view
  does not inherit the base length.

The [tests](../tools/test_seed_json.py) compare stage revisions, emitted C
across the three self-hosted compilers and native results against the
stage-zero interpreter. Temporary negative fixtures change guards,
mutate cursors and remove progress. All four checkers must reject them
with `E0700` at matching source spans. The
[seed proof limits](../compiler/README.md#restricted-termination-proofs)
still apply, including refusal when the bounded proof search is exhausted.
