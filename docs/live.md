# Live development and tools

Start the session from the repository root.

```sh
build/c100 live examples/midpoint.c100
```

The first line reports checked revision 1. Send one command per line. Each command except `quit` yields a single JSON response.

```text
handle midpoint
call @1 40 44
call midpoint 44 40
status
reload 1
quit
```

The handle names a stable slot. The first call returns 42. The second traps at the entry guard. Edit the file on disk before the reload to publish new code. A reload carries the last accepted revision. A stale base, source error, failed mandatory proof or failed native build leaves every slot at its prior revision. Incompatible signatures, effects, contracts, module structure, constants, data layouts and closure environments require a restart. Interface comparison is conservative and includes declaration order and parameter spelling.

A session also owns one signed 32-bit state value, initially zero. For a function `i32 tick(i32 x) { return x + 1; }`, each `step tick` passes the current value and saves a successful result. A trapping call leaves this value unchanged. There is no migration, pointer retention, rollback of foreign effects or persistent heap. A normal `call` accepts up to 256 scalar arguments and returns an integer or boolean.

## Publication and reuse

The default engine uses checked IR. Adding `--native` compiles each generation as a private shared object and loads it before publication. Both engines limit each live call to ten million instructions. Calls and reloads run serially. There are no in-flight callbacks at publication, so the previous image can be closed immediately. Handles resolve against the active table on every invocation. Never retain an internal function address.

The lexer reuses token ranges of byte-identical declarations in unchanged prefixes and suffixes. It scans the intervening trivia and enters a cached range only in neutral lexical state. The parser copies just the syntax into a fresh arena. All declarations still receive semantic and ownership checking. After checking interfaces, the compiler can copy unchanged IR and rebase spans. Lambda-bearing generations conservatively rebuild IR. Unchanged call-free functions can reuse mandatory proofs. The response counters `syntax_reused`, `reused` and `proof_reused` report the active generation. No cached proof is read from disk. [The benchmark](../bench/results.md) measures whole-session latency, including communication overhead.

## Editor and agent protocols

Run `build/c100 lsp` as a stdio language server. It accepts full document synchronization, reports UTF-16 positions, discards stale document versions and supports document symbols, hover, local definitions and references. Open documents are checked from their supplied text. Imported sources come from disk beside the opened file. Current-document features do not search other unsaved buffers. Invalid syntax can prevent the symbol index from being produced.

Run `build/c100 mcp DIRECTORY` for a newline-delimited JSON-RPC MCP server. The default directory is the working directory. Use a trusted project root. The tools `c100_check`, `c100_index` and `c100_prove` accept a single string argument named `file` pointing to a C100 source under that directory. They read source and return structured compiler results. No tool edits files, compiles native code or runs a program. Both adapters use the same CLI queries as a fresh process and require Python 3.

Tests in [test_live.py](../tools/test_live.py), [test_service.py](../tools/test_service.py) and [test_proof.py](../tools/test_proof.py) exercise these boundaries.
