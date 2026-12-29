#ifndef C100_SYNTAX_H
#define C100_SYNTAX_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>

typedef struct Module Module;
typedef struct Node Node;
typedef struct Type Type; /* Defined by sema. */
typedef struct Source {
    char *path, *data;
    Module *owner; /* This snapshot owns one module per parsed source. */
    size_t length;
    struct ParsedDecl *syntax; /* source order, unaffected by specialization */
} Source;
typedef struct {
    Source *source;
    /* Source offsets are file-local. source_text rejects files over 16 MiB. */
    uint32_t start, end;
} Span;

typedef enum {
    N_IMPORT, N_FUNC, N_ALIAS, N_STRUCT, N_ENUM, N_CONST,
    N_PARAM, N_FIELD, N_MEMBER, N_CAPTURE,
    N_TYPE, N_PTR, N_ARRAY_TYPE, N_SLICE, N_FN_TYPE,
    N_REQUIRES, N_ENSURES, N_INVARIANT, N_DECREASES,
    N_BLOCK, N_RETURN, N_BREAK, N_CONTINUE, N_IF, N_WHILE, N_ARENA,
    N_CHECK, N_PROVE, N_LOCAL, N_ASSIGN, N_EXPR,
    N_INT, N_BOOL, N_ID, N_BINARY, N_UNARY, N_CALL, N_INDEX, N_DOT,
    N_ARRAY, N_RECORD, N_INIT, N_CAST, N_LAMBDA,
    N_TRY, N_MATCH, N_ARM, N_VARIANT, N_BORROW_FN,
    N_SCOPE, N_AWAIT, N_SPAWN, N_PAUSE, N_CANCEL, N_CANCELLED, N_READ_BYTE, N_NOW_TICKS,
    N_FLOAT, N_FLOAT_BUILTIN, N_ACCURACY, N_PARALLEL
} NodeKind;

enum {
    F_PUB = 1, F_PURE = 2, F_NOALLOC = 4, F_TERMINATES = 8,
    F_MUT = 16, F_OWN = 32, F_CONST = 64, F_REF = 128,
    F_NOBLOCK = 256, F_EFFECTS = 512, F_FN_REF = 1024, F_ASYNC = 2048, F_C_IMPORT = 4096,
    F_PARALLEL_FOR = 8192, F_PARALLEL_BLOCK = 16384, F_PAIR_WAIT = 32768
};

/* Rare syntax and specialization links share the owning node's arena.
 * Keep the common case (literals, names and operators) allocation-free
 * beyond the node itself. */
typedef struct {
    Node *type_ref; /* declared type, function result, element or cast type. NULL for auto */
    Node *params; /* parameters, record fields, enum members or match binding */
    void *codegen; /* lowered function or local, never copied by clone_tree */
    Node *type_params; /* N_FUNC template names (N_PARAM) */
    Node *type_args; /* type application or explicit generic call */
    Node *effect_names; /* N_ID list, empty #effects() distinguished by F_EFFECTS */
    Node *generic_origin, *generic_parent, *generic_use; /* specialization provenance */
    Node *clauses; /* requires, ensures, invariant, decreases (each predicate in left) */
    Node *other; /* else N_BLOCK or NULL */
    Node *captures; /* lambda captures (F_REF if by reference) */
    size_t clause_offset; /* byte after the opening parenthesis, relative to the clause */
    /* These fields belong to disjoint node kinds. Keep clause_offset
     * separate: N_ACCURACY also retains its original call for cloning. */
    union {
        Node *variant_callee; /* N_VARIANT or N_ACCURACY */
        Node *loop_names; /* parallel for index, write index, read base, read index or second block worker */
        Node *pause_call; /* N_PAUSE or N_READ_BYTE */
        Module *imported; /* N_IMPORT */
        unsigned capture_byte_offset; /* N_CAPTURE */
        struct { unsigned bytes, align; } closure; /* N_LAMBDA */
    } detail;
} NodeExtra;

struct Node {
    NodeKind kind;
    /* Parser height is capped at 512. Flags occupy all 16 bits. */
    uint16_t flags, height;
    Span span;
    char *name; /* identifier, dotted path, operator, literal spelling or array length */
    Node *next; /* sibling list, NULL-terminated, always in source order */
    Node *body; /* N_BLOCK for functions/if/while/arena. First statement for N_BLOCK */
    Node *left; /* first operand, callee, base, initializer, condition or statement expression */
    Node *right; /* second operand, index, assignment RHS */
    Node *args; /* call arguments, array elements, record fields (N_INIT with value in left) */
    Type *type;
    Node *binding;
    uint64_t value;
    unsigned index;
    uint16_t effects, state; /* EFFECT_UNKNOWN and BODY_* fit independently */
    NodeExtra *extra;
};

/* Cloning rebases the span to the new module's source. The same
 * reference supplies both the spelling and its lookup scope. */
static inline Module *node_module(const Node *n) {
    return n->span.source ? n->span.source->owner : NULL;
}

static inline const NodeExtra *node_extra(const Node *n) {
    static const NodeExtra empty = {0};
    return n->extra ? n->extra : &empty;
}

/* Only checked indexed assignments can lend one array exclusively.
 * Ordinary maps and every view still require disjoint ranges. */
static inline bool indexed_update(const Node *n) {
    if (n->kind!=N_PARALLEL || !(n->flags & F_PARALLEL_FOR)) return false;
    Node *in=n->args, *out=in->next;
    return in->kind==N_ID && out->kind==N_ID && in->binding && in->binding==out->binding;
}

struct Module {
    Source *source;
    char *name;
    Node *imports, *decls;
    Node *templates, *instances;
    Module *next;
    Module *numerical; /* optional checked replay program owned by this snapshot */
    void *symbols;
};

typedef struct Diagnostic {
    Span span;
    const char *code, *message;
    struct Diagnostic *next;
    Span map_input;
    uint64_t map_start, map_end;
    uint64_t array_cells; /* requested cells for an oversized map buffer */
} Diagnostic;

/* A long-running client may retain a bounded number of retired, cleared
 * slabs. A pool never shares storage with a live snapshot. */
typedef struct {
    struct ArenaBlock *spare;
    size_t bytes;
} ArenaPool;

typedef struct {
    struct ArenaBlock *arena;
    ArenaPool *pool; /* optional, borrowed for this context's lifetime */
    size_t arena_bytes; /* allocated block capacity, including headers */
    Module *modules;
    Diagnostic *diagnostics;
    unsigned errors, proof_reused, parsed_reused;
    unsigned semantic_reused, semantic_checked;
    struct Watch *watch; /* borrowed only during one watch compilation */
    Module *baseline; /* borrowed during live parsing and semantic checks */
    bool host; /* native build replaces bootstrap host stubs */
    bool has_c_imports;
    bool uses_parallel;
    bool uses_float;
    bool failed; /* tool failure */
    uint64_t revision;
    const char *json_fields; /* trusted extra fields in diagnostics envelope */
} Context;

/* Initialize Context with {0}. Pointers stay valid until context_free. */
void *arena_alloc(Context *ctx, size_t size); /* zero-filled */
static inline NodeExtra *extend_node(Context *ctx, Node *n) {
    if (!n->extra) n->extra = arena_alloc(ctx, sizeof *n->extra);
    return n->extra;
}
char *arena_str(Context *ctx, const char *s);
void context_free(Context *ctx);
void arena_adopt(Context *owner, Context *child);
void arena_pool_trim(ArenaPool *pool, size_t limit);
Diagnostic *diagnose(Context *ctx, Span span, const char *code, const char *format, ...);
bool fixture_text(const unsigned char *, size_t);
void json_string(FILE *out, const char *str);
void write_diagnostics(Context *ctx, FILE *out);
void print_diagnostics(Context *ctx, bool json);
Source *load_source(Context *ctx, const char *path);
Source *source_text(Context *ctx, const char *path, const char *data, size_t length);
Module *parse_module(Context *ctx, Source *source); /* caller links into ctx->modules */
Node *clone_syntax(Context *ctx, Node *node); /* one subtree in the same module */
unsigned char *brace_tokens(Context *, Source *);
void dump_tokens(Context *ctx, Source *source, FILE *out);
#endif
