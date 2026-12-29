# Concrete grammar · draft 0.1

UTF-8 without BOM. Identifiers use ASCII letters or underscore followed by zero or more letters, digits or underscores. Case-sensitive. Decimal integers use one or more ASCII digits, always base ten. Reject adjacent identifier suffixes. Ignore spaces, tabs, LF, CRLF, // line comments and non-nesting /* ... */ comments. Unterminated comments are errors. Match longest operator. Quoted words, primitive names and directive spellings are reserved in their syntactic roles. NUL and invalid UTF-8 are errors.

EBNF uses { } for repetition and [ ] for optional syntax. Uppercase ID and INT are lexical tokens. Quoted punctuation is literal.

```ebnf
file       = "module" path ";" { "import" path ";" } { decl } EOF ;
path       = ID { "." ID } ;
decl       = [ "pub" ] ( function | alias | record | enumeration | constant ) ;
function   = flags type ID "(" [ params ] ")" clauses block ;
flags      = { "#pure" | "#noalloc" | "#terminates" } ;
params     = type ID { "," type ID } ;
clauses    = { ( "#requires" | "#ensures" ) "(" expr ")" } ;
alias      = "type" ID "=" type ";" ;
record     = "struct" ID "{" { type ID ";" } "}" ";" ;
enumeration= "enum" ID "{" ID { "," ID } "}" ";" ;
constant   = "const" type ID "=" expr ";" ;
type       = base [ "*" | "[" INT "]" ]
           | ( "mut" | "own" ) base "*"
           | ( "slice" | "slice_mut" ) "<" base ">"
           | "fn" "(" [ slot { "," slot } ] ")" "->" base flags clauses ;
slot       = type [ ID ] ;
base       = primitive | ID [ "." ID ] ;
primitive  = "i8" | "i16" | "i32" | "i64" | "isize" | "u8" | "u16"
           | "u32" | "u64" | "usize" | "bool" | "void" ;
block      = "{" { stmt } "}" ;
stmt       = block | "return" [ expr ] ";" | ( "break" | "continue" ) ";"
           | "if" "(" expr ")" block [ "else" block ]
           | "while" "(" expr ")" { "#invariant" "(" expr ")" }
             [ "#decreases" "(" expr ")" ] block
           | "arena" ID block | ( "#check" | "#prove" ) "(" expr ")" ";"
           | [ "const" ] ( type | "auto" ) ID "=" expr ";"
           | expr [ "=" expr ] ";" ;
expr       = and { "||" and } ;
and        = equality { "&&" equality } ;
equality   = relation [ ( "==" | "!=" ) relation ] ;
relation   = sum [ ( "<" | "<=" | ">" | ">=" ) sum ] ;
sum        = product { ( "+" | "-" ) product } ;
product    = prefix { ( "*" | "/" | "%" ) prefix } ;
prefix     = ( "-" | "!" | "*" | "&" [ "mut" ] | "move" ) prefix | postfix ;
postfix    = atom { "(" [ args ] ")" | "[" expr "]" | "." ID } ;
args       = expr { "," expr } ;
atom       = INT | "true" | "false" | ID | "(" expr ")" | "[" args "]"
           | "cast" "<" base ">" "(" expr ")" | lambda
           | ID [ "." ID ] "{" [ field { "," field } ] "}" ;
field      = ID ":" expr ;
lambda     = "fn" [ "[" capture { "," capture } "]" ]
             "(" [ params ] ")" "->" type block ;
capture    = [ "&" ] ID ;
```

Repeated binary operations associate left. Prefix operators nest right. No assignment expressions. An expression statement must be a call returning void. alloc, free, view and view_mut are reserved intrinsic names parsed as calls. In statement position prefer a full declaration prefix ending in ID = over expression syntax when both match. A product is never an assignable place. Use aliases for complex function results or nested declarators. Reject recursive aliases, infinitely sized records, duplicate flags and void in stored positions. Resolve qualified names after parsing. Synchronize diagnostics at balanced delimiters, semicolons and top-level declaration starts. Bound parser nesting and report resource exhaustion cleanly.

## Synchronous parallel block

```ebnf
stmt       = pair | ... ;
pair       = "parallel" "{" arm arm "}" ;
arm        = ID "=" ID "(" ID ")" ";" ;
```

Only the prefix `parallel { ID =` in statement position selects this
form. Both arms resolve to named unary workers, which may be different
functions with matching scalar input and output types. Sources are
scalar locals or parameters, and the two distinct destinations
must be writable and disjoint from both sources. The closing brace
joins the batch. See [parallel blocks](../docs/parallel-map.md#parallel-blocks)
for type, effect, trap and publication rules.

## Suspending pair extension

```ebnf
stmt        = awaitedPair | ... ;
awaitedPair = "await" pair ;
```

The experimental statement requires the installed Linux x86-64
[threaded async profile](../docs/direct-dist.md#run-a-suspending-cpu-pair).
Use `--threads --async NAME [--stdin]` on a file or project build or run,
or on a single module with `c100-ir`. The closing brace ends the statement. In the
installed checker it requires an async body (E0400) and the selected
profile (E0600). It adds suspension to the ordinary pair checks and
effects. The two jobs always join. Cancellation suppresses publication.
See [shared-memory pair continuations](../docs/seed-async.md#shared-memory-pair-continuations)
for the failure, admission and storage rules. The cold compiler and
other execution modes have no suspending pair lowering.

## Indexed loop extension

Both compilers also implement this contextual statement form.

```ebnf
stmt       = indexed | ... ;
indexed    = "parallel" "for" "(" ID "in" ID [ "," ( INT | ID ) ] ")"
             "{" ID "[" ID "]" "=" ID "(" ID "[" ID "]" ")" ";" "}" ;
```

Only the `parallel for (` prefix in statement position selects this form.
`parallel`, `for` and `in` remain valid identifiers elsewhere. Both
subscripts must repeat the index name and the worker argument must
index the header's array. The destination can name that same fixed array
for a checked [in-place update](../docs/parallel-map.md#in-place-indexed-updates).
See [indexed parallel loops](../docs/parallel-map.md#indexed-parallel-loops)
for the remaining static requirements and execution rules.
