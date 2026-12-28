#include "syntax.h"
#include <setjmp.h>
#include <string.h>

/* Token text excludes trivia. Keeping byte offsets independent of text is
 * important for paths separated by comments and folded signed literals. */
typedef enum { END, ID, WORD, PRIMITIVE, INT, OP, DIRECTIVE } TokenKind;
typedef struct Token {
    TokenKind kind;
    Span span;
    char *text;
    struct Token *next;
    Node *cached;
} Token;

/* Semantic specialization may move a template out of its module's decls
 * and append generated functions. Retain only the original syntax order. */
typedef struct ParsedDecl {
    Node *decl;
    struct ParsedDecl *next;
} ParsedDecl;

static bool digit(char c) { return '0' <= c && c <= '9'; }

static bool letter(char c) {
    return c == '_' || ('a' <= c && c <= 'z') || ('A' <= c && c <= 'Z');
}

static TokenKind classify(const char *s) {
    static const char *const names[] = {
        "i8", "i16", "i32", "i64", "isize", "u8", "u16", "u32", "u64", "usize", "bool", "void"
    };
    static const char *const words[] = {
        "module", "import", "pub", "type", "struct", "enum", "const",
        "mut", "own", "slice", "slice_mut", "fn", "return", "break",
        "continue", "if", "else", "while", "arena", "auto", "move",
        "true", "false", "cast"
    };
    for (size_t i = 0; i < sizeof names / sizeof *names; ++i)
        if (!strcmp(s, names[i])) return PRIMITIVE;
    for (size_t i = 0; i < sizeof words / sizeof *words; ++i)
        if (!strcmp(s, words[i])) return WORD;
    return ID;
}

static Token *lex(Context *ctx, Source *src) {
    if (!src) return NULL;
    const char *s = src->data;
    size_t i = 0, count = 0;
    Token *head = NULL, **tail = &head;
    /* Jump over unchanged declarations only at a neutral lexical boundary.
       Relex all intervening trivia, so unbalanced comment edits invalidate
       every declaration they cover. Each declaration ends in } or ;. */
    Module *prior = ctx->baseline;
    while (prior && strcmp(prior->source->path,src->path)) prior = prior->next;
    ParsedDecl *source_decl = prior ? prior->source->syntax : NULL;
    Token *old = prior ? prior->source->tokens : NULL;
    size_t prefix = 0, suffix = 0;
    if (prior) {
        Source *prev = prior->source;
        size_t n = src->length < prev->length ? src->length : prev->length;
        while (prefix < n && s[prefix] == prev->data[prefix]) prefix++;
        while (suffix < n-prefix && s[src->length-1-suffix] == prev->data[prev->length-1-suffix]) suffix++;
    }
    for (;;) {
        while (source_decl) {
            Node *decl = source_decl->decl;
            Span span = decl->span;
            if (span.end <= prefix) { /* same offset */ }
            else if (span.start >= prior->source->length-suffix) {
                span.start = src->length - (prior->source->length-span.start);
                span.end = src->length - (prior->source->length-span.end);
            } else { source_decl = source_decl->next; continue; }
            if (i < span.start) break;
            if (i == span.start) {
                while (old->span.start < decl->span.start) old = old->next;
                bool first = true;
                while (old->span.start < decl->span.end) {
                    Token *t = arena_alloc(ctx, sizeof *t);
                    *tail = t;
                    tail = &t->next;
                    t->kind = old->kind;
                    t->text = arena_str(ctx,old->text);
                    t->cached = first ? decl : NULL;
                    first = false;
                    t->span = (Span){src, i + (old->span.start-decl->span.start),
                                         i + (old->span.end-decl->span.start)};
                    if (++count > 1000000) {
                        diagnose(ctx,t->span,"E0100","Token limit exceeded");
                        return NULL;
                    }
                    old = old->next;
                }
                i = span.end;
            }
            source_decl = source_decl->next;
        }
        size_t start = i;
        TokenKind kind;
        char c = s[i];
        if (!c) kind = END;
        else if (strchr(" \t\r\n", c)) { ++i; continue; }
        else if (c == '/' && s[i + 1] == '/') {
            i += 2;
            while (s[i] && s[i] != '\n') ++i;
            continue;
        } else if (c == '/' && s[i + 1] == '*') {
            i += 2;
            while (s[i] && !(s[i] == '*' && s[i + 1] == '/')) ++i;
            if (!s[i]) {
                diagnose(ctx, (Span){src, start, i}, "E0001", "Unterminated block comment");
                return NULL;
            }
            i += 2;
            continue;
        } else if (letter(c) || (c == '#' && letter(s[i + 1]))) {
            kind = c == '#' ? DIRECTIVE : ID;
            ++i;
            while (letter(s[i]) || digit(s[i])) ++i;
        } else if (digit(c)) {
            kind = INT;
            do ++i; while (digit(s[i]));
            if (letter(s[i])) {
                while (letter(s[i]) || digit(s[i])) ++i;
                diagnose(ctx, (Span){src, start, i}, "E0001", "Suffix on decimal literal");
                return NULL;
            }
        } else if (strchr("()[]{}+-*/%&!=<>.;,:?", c) || (c == '|' && s[i + 1] == '|')) {
            kind = OP;
            ++i;
            if ((s[i] == '=' && strchr("!=<>", c)) ||
                (s[i] == c && (c == '&' || c == '|' || c == ':')) || ((c == '-' || c == '=') && s[i] == '>')) ++i;
        } else {
            ++i;
            while (((unsigned char)s[i] & 0xc0) == 0x80) ++i;
            diagnose(ctx, (Span){src, start, i}, "E0001", "Unexpected source character");
            return NULL;
        }
        if (++count > 1000000) {
            diagnose(ctx, (Span){src, start, i}, "E0100", "Token limit exceeded");
            return NULL;
        }
        Token *t = arena_alloc(ctx, sizeof *t);
        *tail = t;
        tail = &t->next;
        t->span = (Span){src, start, i};
        t->text = arena_alloc(ctx, i - start + 1);
        memcpy(t->text, s + start, i - start);
        t->kind = kind == ID ? classify(t->text) : kind;
        if (kind == END) {
            t->next = t; /* lookahead past EOF stays at EOF */
            src->tokens = head;
            return head;
        }
    }
}

unsigned char *brace_tokens(Context *ctx, Source *src) {
    Token *head = lex(ctx,src);
    if (!head) return NULL;
    unsigned char *map = arena_alloc(ctx,src->length);
    for (Token *t=head; t->kind!=END; t=t->next)
        if (t->kind==OP && (*t->text=='{' || *t->text=='}'))
            map[t->span.start] = (unsigned char)*t->text;
    return map;
}

void dump_tokens(Context *ctx, Source *src, FILE *out) {
    for (Token *t = lex(ctx, src); t && t->kind != END; t = t->next)
        fprintf(out, "%zu %zu\n", t->span.start, t->span.end);
}

typedef struct {
    Context *ctx;
    Module *module;
    Token *token;
    size_t end;
    unsigned depth;
    bool async_body;
    jmp_buf recovery;
} Parser;

static Node *expr(Parser *p, int precedence);
static Node *type(Parser *p);
static Node *block(Parser *p);

static bool is(Token *t, const char *s) { return !strcmp(t->text, s); }

static char *advance(Parser *p) {
    Token *t = p->token;
    p->end = t->span.end;
    p->token = t->next;
    return t->text;
}

static bool eat(Parser *p, const char *s) {
    if (!is(p->token, s)) return false;
    advance(p);
    return true;
}

static void error(Parser *p, const char *message) {
    if (p->token->kind == DIRECTIVE)
        diagnose(p->ctx, p->token->span, "E0200", "Unsupported or misplaced directive %s", p->token->text);
    else diagnose(p->ctx, p->token->span, "E0100", "%s", message);
    longjmp(p->recovery, 1);
}

static void expect(Parser *p, const char *s) {
    if (!eat(p, s)) {
        diagnose(p->ctx, p->token->span, "E0100", "Expected '%s'", s);
        longjmp(p->recovery, 1);
    }
}

static char *id(Parser *p) {
    if (p->token->kind != ID) error(p, "Expected identifier");
    return advance(p);
}

static void enter(Parser *p) {
    if (++p->depth > 128) error(p, "Parser nesting limit exceeded");
}

static Node *node(Parser *p, NodeKind kind) {
    Node *n = arena_alloc(p->ctx, sizeof *n);
    n->span = p->token->span;
    n->kind = kind;
    n->module = p->module;
    return n;
}

/* Check the constructed tree too. A long left-associated chain can grow
 * much deeper than the recursive descent stack that built it. */
static Node *finish(Parser *p, Node *n) {
    Node *children[] = {n->type_ref, n->params, n->clauses, n->body, n->other,
                        n->captures, n->left, n->right, n->args, n->type_args,
                        n->type_params, n->effect_names};
    unsigned height = 1;
    for (size_t i = 0; i < sizeof children / sizeof *children; ++i)
        for (Node *c = children[i]; c; c = c->next)
            if (height <= c->height) height = c->height + 1;
    if (height > 512) error(p, "Tree depth limit exceeded");
    n->height = height;
    n->span.end = p->end;
    return n;
}

/* Accept a full module path, or at most one qualifier on a type. */
static char *path(Parser *p, bool full) {
    Token *first = p->token;
    char *name = id(p);
    if (!is(p->token, ".")) return name;
    do {
        advance(p);
        /* The portable module std.slice uses the existing type keyword
           contextually, without reserving any additional identifier. */
        if (full && is(first,"std") && is(p->token,"slice") && p->token == first->next->next)
            advance(p);
        else id(p);
    } while (full && is(p->token, "."));
    char *s = arena_alloc(p->ctx, p->end - first->span.start + 1);
    size_t i = 0;
    for (Token *t = first; t != p->token; t = t->next) {
        size_t n = t->span.end - t->span.start;
        memcpy(s + i, t->text, n);
        i += n;
    }
    return s;
}

/* Empty lists are handled by the caller for #effects() only. */
static Node *names(Parser *p, NodeKind kind) {
    Node *head = NULL, **tail = &head;
    do {
        Node *n = node(p,kind);
        n->name = id(p);
        *tail = finish(p,n);
        tail = &n->next;
    } while (eat(p,","));
    return head;
}

static unsigned flags(Parser *p, Node *decl) {
    unsigned set = 0;
    for (;;) {
        unsigned f = is(p->token, "#pure") ? F_PURE :
                     is(p->token, "#noalloc") ? F_NOALLOC :
                     is(p->token, "#noblock") ? F_NOBLOCK :
                     is(p->token, "#effects") ? F_EFFECTS :
                     is(p->token, "#terminates") ? F_TERMINATES : 0;
        if (!f) return set;
        if (set & f) {
            diagnose(p->ctx, p->token->span, "E0100", "Duplicate function flag");
            longjmp(p->recovery, 1);
        }
        advance(p);
        set |= f;
        if (f == F_EFFECTS) {
            expect(p, "(");
            if (!eat(p, ")")) {
                decl->effect_names = names(p, N_ID);
                expect(p, ")");
            }
        }
    }
}

static Node *parenthesized(Parser *p) {
    expect(p, "(");
    Node *n = expr(p, 1);
    expect(p, ")");
    return n;
}

static Node *clauses(Parser *p, bool loop) {
    Node *head = NULL, **tail = &head;
    for (;;) {
        NodeKind k;
        if (loop && is(p->token, "#invariant")) k = N_INVARIANT;
        else if (loop && is(p->token, "#decreases")) k = N_DECREASES;
        else if (!loop && is(p->token, "#requires")) k = N_REQUIRES;
        else if (!loop && is(p->token, "#ensures")) k = N_ENSURES;
        else break;
        Node *n = node(p, k);
        advance(p);
        n->clause_offset = p->token->span.end - n->span.start;
        n->left = parenthesized(p);
        *tail = finish(p, n);
        tail = &n->next;
        if (k == N_DECREASES) break;
    }
    return head;
}

static Node *params(Parser *p, bool optional_names) {
    Node *head = NULL, **tail = &head;
    expect(p, "(");
    if (eat(p, ")")) return NULL;
    do {
        Node *n = node(p, N_PARAM);
        n->type_ref = type(p);
        if (!optional_names || p->token->kind == ID) n->name = id(p);
        *tail = finish(p, n);
        tail = &n->next;
    } while (eat(p, ","));
    expect(p, ")");
    return head;
}

static Node *type_args(Parser *p) {
    Node *head = NULL, **tail = &head;
    expect(p, "<");
    do {
        *tail = type(p);
        tail = &(*tail)->next;
    } while (eat(p, ","));
    expect(p, ">");
    return head;
}

static Node *base(Parser *p) {
    Node *n = node(p, N_TYPE);
    if (p->token->kind == PRIMITIVE) n->name = advance(p);
    else {
        n->name = path(p, false);
        if (is(p->token, "<")) n->type_args = type_args(p);
    }
    return finish(p, n);
}

static Node *type(Parser *p) {
    enter(p);
    Node *n = node(p, N_PTR);
    if (is(p->token, "async") && is(p->token->next, "fn")) {
        n->flags |= F_ASYNC;
        advance(p);
    }
    bool ref = is(p->token, "fn_ref") && is(p->token->next, "(");
    if (ref || is(p->token, "fn")) {
        advance(p);
        n->kind = N_FN_TYPE;
        if (ref) n->flags |= F_FN_REF;
        n->params = params(p, true);
        expect(p, "->");
        n->type_ref = base(p);
        n->flags |= flags(p,n);
        n->clauses = clauses(p, false);
    } else if (is(p->token, "slice_mut") || is(p->token, "slice")) {
        n->kind = N_SLICE;
        if (is(p->token, "slice_mut")) n->flags |= F_MUT;
        advance(p);
        expect(p, "<");
        n->type_ref = base(p);
        expect(p, ">");
    } else {
        if (eat(p, "mut")) n->flags |= F_MUT;
        else if (eat(p, "own")) n->flags |= F_OWN;
        n->type_ref = base(p);
        if (n->flags) expect(p, "*");
        else if (eat(p, "[")) {
            n->kind = N_ARRAY_TYPE;
            if (p->token->kind != INT) error(p, "Expected positive array length");
            n->name = advance(p);
            expect(p, "]");
        } else if (!eat(p, "*")) n = n->type_ref;
    }
    --p->depth;
    return finish(p, n);
}

static Node *args(Parser *p, const char *close, bool named) {
    Node *head = NULL, **tail = &head;
    do {
        Node *n;
        if (named) {
            n = node(p, N_INIT);
            n->name = id(p);
            expect(p, ":");
            n->left = expr(p, 1);
            finish(p, n);
        } else n = expr(p, 1);
        *tail = n;
        tail = &n->next;
    } while (eat(p, ","));
    expect(p, close);
    return head;
}

static Node *lambda(Parser *p) {
    Node *n = node(p, N_LAMBDA);
    advance(p);
    if (eat(p, "[")) {
        Node **tail = &n->captures;
        do {
            Node *capture = node(p, N_CAPTURE);
            if (eat(p, "&")) capture->flags |= F_REF;
            capture->name = id(p);
            *tail = finish(p, capture);
            tail = &capture->next;
        } while (eat(p, ","));
        expect(p, "]");
    }
    n->params = params(p, false);
    expect(p, "->");
    n->type_ref = type(p);
    bool outer = p->async_body;
    p->async_body = false;
    n->body = block(p);
    p->async_body = outer;
    return finish(p, n);
}

static Node *atom(Parser *p) {
    Token *t = p->token;
    if (is(t, "(")) return parenthesized(p);
    if (is(t, "fn")) return lambda(p);
    Node *n = node(p, N_ID);
    if (t->kind == INT) {
        n->kind = N_INT;
        n->name = advance(p);
    } else if (is(t, "true") || is(t, "false")) {
        n->kind = N_BOOL;
        n->name = advance(p);
    } else if (eat(p, "[")) {
        n->kind = N_ARRAY;
        n->args = args(p, "]", false);
    } else if (eat(p, "cast")) {
        n->kind = N_CAST;
        expect(p, "<");
        n->type_ref = base(p);
        expect(p, ">");
        n->left = parenthesized(p);
    } else if (is(t,"slice") && is(t->next,".")) {
        n->name = advance(p);
    } else if (t->kind == ID) {
        if (is(t->next, "{") || (is(t->next, ".") && is(t->next->next->next, "{"))) {
            n->kind = N_RECORD;
            n->name = path(p, false);
            expect(p, "{");
            if (!eat(p, "}")) n->args = args(p, "}", true);
        } else n->name = id(p);
    } else error(p, "Expected expression");
    return finish(p, n);
}

static Node *combine(Parser *p, NodeKind kind, Node *left) {
    Node *n = node(p, kind);
    n->left = left;
    n->span.start = left->span.start;
    return n;
}

static Node *prefix(Parser *p) {
    Token *t = p->token;
    if (is(t, "await") || is(t, "spawn")) {
        Token *u = t->next;
        /* Keep ordinary calls, subscripts and arithmetic on existing
         * identifiers in synchronous code. Unambiguous uses outside async
         * still reach the checker for a targeted diagnostic. */
        if (u->kind == ID || u->kind == INT || is(u, "fn") || is(u, "cast") ||
            is(u, "true") || is(u, "false") || is(u, "!") || is(u, "&") ||
            is(u, "move") || is(u, "slice") ||
            (p->async_body && (is(u, "(") || is(u, "[") || is(u, "-") || is(u, "*")))) {
            Node *n = node(p, is(t, "await") ? N_AWAIT : N_SPAWN);
            advance(p);
            n->left = expr(p, 7);
            return finish(p, n);
        }
    }
    if (is(t, "!") || is(t, "-") || is(t, "*") || is(t, "&") || is(t, "move")) {
        Node *n = node(p, N_UNARY);
        n->name = advance(p);
        if (is(t, "&") && eat(p, "mut")) n->name = "&mut";
        bool negate_literal = is(t, "-") && p->token->kind == INT;
        n->left = expr(p, 7);
        if (negate_literal && n->left->kind == N_INT) {
            char *digits = n->left->name;
            n->name = arena_alloc(p->ctx, strlen(digits) + 2);
            n->name[0] = '-';
            strcpy(n->name + 1, digits);
            n->kind = N_INT;
            n->left = NULL;
        }
        return finish(p, n);
    }
    Node *n = atom(p);
    for (;;) {
        if (is(p->token, "(") || is(p->token, "::")) {
            n = combine(p, N_CALL, n);
            if (eat(p, "::")) n->type_args = type_args(p);
            expect(p, "(");
            if (!eat(p, ")")) n->args = args(p, ")", false);
        } else if (is(p->token, "[")) {
            n = combine(p, N_INDEX, n);
            advance(p);
            n->right = expr(p, 1);
            expect(p, "]");
        } else if (is(p->token, ".")) {
            n = combine(p, N_DOT, n);
            advance(p);
            n->name = id(p);
        } else if (is(p->token, "?")) {
            n = combine(p, N_TRY, n);
            advance(p);
        } else break;
        finish(p, n);
    }
    return n;
}

static int precedence(Token *t) {
    if (is(t, "||")) return 1;
    if (is(t, "&&")) return 2;
    if (is(t, "==") || is(t, "!=")) return 3;
    if (is(t, "<") || is(t, "<=") || is(t, ">") || is(t, ">=")) return 4;
    if (is(t, "+") || is(t, "-")) return 5;
    if (is(t, "*") || is(t, "/") || is(t, "%")) return 6;
    return 0;
}

static Node *expr(Parser *p, int min) {
    enter(p);
    Node *n = prefix(p);
    int level;
    while ((level = precedence(p->token)) >= min) {
        n = combine(p, N_BINARY, n);
        n->name = advance(p);
        n->right = expr(p, level + 1);
        finish(p, n);
        if ((level == 3 || level == 4) && precedence(p->token) == level)
            error(p, "Comparison operators cannot be chained");
    }
    --p->depth;
    return n;
}

static Token *after_group(Token *t) {
    unsigned depth = 0;
    do {
        if (t->kind == END) return t;
        if (is(t, "(")) ++depth;
        if (is(t, ")")) --depth;
        t = t->next;
    } while (depth);
    return t;
}

/* Declaration lookahead only. The type parser validates the contents.
 * Skip parenthesized contracts so comparisons in them do not change the
 * angle-bracket depth. A comparison in an ordinary expression is left
 * untouched when the complete declaration prefix does not match. */
static Token *after_type_args(Token *t) {
    if (!is(t, "<")) return t;
    unsigned depth = 0;
    do {
        if (t->kind == END || is(t, ";") || is(t, "{") || is(t, "}")) return t;
        if (is(t, "(")) {
            t = after_group(t);
            continue;
        }
        if (is(t, "<")) ++depth;
        if (is(t, ">")) --depth;
        t = t->next;
    } while (depth);
    return t;
}

/* A function type can also be the start of a captureless lambda. Look
 * past the parameter list and result type before picking a production. */
static bool function_local(Token *t) {
    t = t->next;
    if (!is(t, "(")) return false;
    t = after_group(t);
    if (!is(t, "->")) return false;
    t = t->next;
    if (t->kind != ID && t->kind != PRIMITIVE) return false;
    t = t->next;
    if (is(t, ".")) t = t->next->next;
    t = after_type_args(t);
    while (t->kind == DIRECTIVE) {
        t = t->next;
        if (is(t, "(")) t = after_group(t);
    }
    return t->kind == ID && is(t->next, "=");
}

/* T * p = ... and T[N] p = ... are declarations only when the full
 * prefix matches. Otherwise parse the multiplication or subscript. */
static bool local(Token *t) {
    if (is(t,"slice") && is(t->next,".")) return false;
    if (is(t, "async") && is(t->next, "fn")) return function_local(t->next);
    if (is(t, "fn") || (is(t, "fn_ref") && is(t->next, "(")))
        return function_local(t);
    if (t->kind != ID)
        return t->kind == PRIMITIVE || is(t, "auto") || is(t, "const") ||
               is(t, "own") || is(t, "mut") || is(t, "slice") || is(t, "slice_mut");
    t = t->next;
    if (is(t, ".") && t->next->kind == ID) t = t->next->next;
    t = after_type_args(t);
    if (is(t, "*")) t = t->next;
    else if (is(t, "[") && t->next->kind == INT && is(t->next->next, "]"))
        t = t->next->next->next;
    return t->kind == ID && is(t->next, "=");
}

static Node *arm(Parser *p) {
    Node *n = node(p, N_ARM);
    n->name = id(p);
    if (eat(p, "(")) {
        Node *binding = node(p, N_LOCAL);
        binding->name = id(p);
        n->params = finish(p, binding);
        expect(p, ")");
    }
    expect(p, "=>");
    n->body = block(p);
    return finish(p, n);
}

static Node *statement(Parser *p) {
    Token *t = p->token;
    if (is(t, "{")) return block(p);
    Node *n = node(p, N_EXPR);
    if (is(t, "scope") && is(t->next, "{") &&
        !(t->next->next->kind == ID && is(t->next->next->next, ":")) &&
        !(is(t->next->next, "}") && is(t->next->next->next, ";"))) {
        advance(p);
        n->kind = N_SCOPE;
        n->body = block(p);
    } else if (is(t, "match") && is(t->next, "(") && is(after_group(t->next), "{")) {
        advance(p);
        n->kind = N_MATCH;
        n->left = parenthesized(p);
        expect(p, "{");
        n->args = arm(p);
        n->args->next = arm(p);
        expect(p, "}");
    } else if (eat(p, "if")) {
        n->kind = N_IF;
        n->left = parenthesized(p);
        n->body = block(p);
        if (eat(p, "else")) n->other = block(p);
    } else if (eat(p, "while")) {
        n->kind = N_WHILE;
        n->left = parenthesized(p);
        n->clauses = clauses(p, true);
        n->body = block(p);
    } else if (eat(p, "arena")) {
        n->kind = N_ARENA;
        n->name = id(p);
        n->body = block(p);
    } else {
        if (eat(p, "return")) {
            n->kind = N_RETURN;
            if (!is(p->token, ";")) n->left = expr(p, 1);
        } else if (eat(p, "break")) n->kind = N_BREAK;
        else if (eat(p, "continue")) n->kind = N_CONTINUE;
        else if (eat(p, "#check") || eat(p, "#prove")) {
            n->kind = is(t, "#check") ? N_CHECK : N_PROVE;
            n->left = parenthesized(p);
        } else if (local(t)) {
            n->kind = N_LOCAL;
            if (eat(p, "const")) n->flags |= F_CONST;
            if (!eat(p, "auto")) n->type_ref = type(p);
            n->name = id(p);
            expect(p, "=");
            n->left = expr(p, 1);
        } else {
            n->left = expr(p, 1);
            if (eat(p, "=")) {
                n->kind = N_ASSIGN;
                n->right = expr(p, 1);
            }
        }
        expect(p, ";");
    }
    return finish(p, n);
}

static Node *block(Parser *p) {
    enter(p);
    Node *n = node(p, N_BLOCK);
    Node **tail = &n->body;
    expect(p, "{");
    while (!eat(p, "}")) {
        if (p->token->kind == END) error(p, "Unclosed block");
        *tail = statement(p);
        tail = &(*tail)->next;
    }
    --p->depth;
    return finish(p, n);
}

/* A result type named async can still precede an ordinary or generic
 * function name. Consume the modifier only when another type follows. */
static bool async_modifier(Token *t) {
    if (!is(t, "async")) return false;
    t = t->next;
    if (t->kind == ID) return !is(after_type_args(t->next), "(");
    return t->kind == PRIMITIVE || is(t, "fn") || is(t, "mut") || is(t, "own") ||
           is(t, "slice") || is(t, "slice_mut");
}

static Node *decl(Parser *p) {
    Node *n = node(p, N_FUNC);
    if (eat(p, "pub")) n->flags |= F_PUB;
    if (eat(p, "type")) {
        n->kind = N_ALIAS;
        n->name = id(p);
        expect(p, "=");
        n->type_ref = type(p);
    } else if (eat(p, "struct")) {
        n->kind = N_STRUCT;
        n->name = id(p);
        expect(p, "{");
        Node **tail = &n->params;
        while (!eat(p, "}")) {
            Node *field = node(p, N_FIELD);
            field->type_ref = type(p);
            field->name = id(p);
            expect(p, ";");
            *tail = finish(p, field);
            tail = &field->next;
        }
    } else if (eat(p, "enum")) {
        n->kind = N_ENUM;
        n->name = id(p);
        expect(p, "{");
        Node **tail = &n->params;
        do {
            Node *member = node(p, N_MEMBER);
            member->name = id(p);
            *tail = finish(p, member);
            tail = &member->next;
        } while (eat(p, ","));
        expect(p, "}");
    } else if (eat(p, "const")) {
        n->kind = N_CONST;
        n->flags |= F_CONST;
        n->type_ref = type(p);
        n->name = id(p);
        expect(p, "=");
        n->left = expr(p, 1);
    } else {
        n->flags |= flags(p,n);
        if (async_modifier(p->token)) {
            advance(p);
            n->flags |= F_ASYNC;
        }
        n->type_ref = type(p);
        n->name = id(p);
        if (eat(p, "<")) {
            n->type_params = names(p, N_PARAM);
            expect(p, ">");
        }
        n->params = params(p, false);
        n->clauses = clauses(p, false);
        p->async_body = (n->flags & F_ASYNC) != 0;
        n->body = block(p);
        p->async_body = false;
        return finish(p, n);
    }
    expect(p, ";");
    return finish(p, n);
}

/* Copy syntax alone. Bindings, inferred types, ownership facts and compiled
   slots must never point into the generation we are about to retire. */
static Node *clone_tree(Parser *p, Node *n, size_t base, size_t offset, bool list) {
    Node *head = NULL, **tail = &head;
    for (; n; n=n->next) {
        Node *copy = arena_alloc(p->ctx,sizeof(*copy));
        copy->kind = n->kind;
        copy->height = n->height;
        copy->clause_offset = n->clause_offset;
        copy->flags = n->flags;
        copy->module = p->module;
        copy->span = (Span){p->module->source, offset+(n->span.start-base), offset+(n->span.end-base)};
        if (n->name) copy->name = arena_str(p->ctx,n->name);
#define CHILD(field) copy->field = clone_tree(p,n->field,base,offset,true)
        CHILD(params); CHILD(type_ref); CHILD(clauses); CHILD(body);
        CHILD(type_params); CHILD(type_args); CHILD(effect_names);
        CHILD(other); CHILD(captures); CHILD(right); CHILD(args);
        if (n->kind == N_PAUSE || n->kind == N_READ_BYTE) {
            copy->kind = N_AWAIT;
            copy->left = clone_tree(p,n->pause_call,base,offset,false);
        } else CHILD(left);
        /* Intrinsic and constructor names are contextual. Re-resolve after edits. */
        if (n->kind == N_BORROW_FN || n->kind == N_CANCEL || n->kind == N_CANCELLED) {
            copy->kind = N_CALL;
            copy->name = NULL;
        }
        if (n->kind == N_VARIANT) {
            if (n->variant_callee) {
                copy->kind = N_CALL;
                copy->name = NULL;
                copy->left = clone_tree(p,n->variant_callee,base,offset,false);
            } else copy->kind = N_ID;
        }
#undef CHILD
        *tail = copy;
        tail = &copy->next;
        if (!list) break;
    }
    return head;
}

Node *clone_syntax(Context *ctx, Node *n) {
    if (!n) return NULL;
    Parser p = {.ctx=ctx, .module=n->module};
    return clone_tree(&p,n,0,0,false);
}

/* Recover at a full declaration boundary. Never publish a partial module. */
static Node *try_decl(Parser *p) {
    if (p->token->cached) {
        Node *old = p->token->cached;
        p->token->cached = NULL;
        Node *copy = clone_tree(p,old,old->span.start,p->token->span.start,false);
        while (p->token->span.start < copy->span.end) advance(p);
        p->ctx->parsed_reused++;
        return copy;
    }
    Token *volatile start = p->token;
    if (!setjmp(p->recovery)) return decl(p);
    unsigned braces = 0;
    p->depth = 0;
    p->async_body = false;
    p->token = start;
    while (p->token->kind != END) {
        if (eat(p, "{")) ++braces;
        else if (eat(p, "}")) {
            if (!braces || !--braces) {
                eat(p, ";");
                break;
            }
        } else if (!braces && eat(p, ";")) break;
        else advance(p);
    }
    return NULL;
}

Module *parse_module(Context *ctx, Source *source) {
    Token *head = lex(ctx, source);
    if (!head) return NULL;
    unsigned initial = ctx->errors;
    Module *m = arena_alloc(ctx, sizeof *m);
    m->source = source;
    Parser *p = arena_alloc(ctx, sizeof *p);
    p->ctx = ctx;
    p->module = m;
    p->token = head;
    if (setjmp(p->recovery)) return NULL;
    expect(p, "module");
    m->name = path(p, true);
    expect(p, ";");
    Node **tail = &m->imports;
    while (is(p->token, "import")) {
        Node *n = node(p, N_IMPORT);
        advance(p);
        n->name = path(p, true);
        expect(p, ";");
        *tail = finish(p, n);
        tail = &n->next;
    }
    tail = &m->decls;
    ParsedDecl **syntax = &source->syntax;
    while (p->token->kind != END && ctx->errors < 100) {
        Node *n = try_decl(p);
        if (n) {
            *tail = n;
            tail = &n->next;
            *syntax = arena_alloc(ctx,sizeof **syntax);
            (*syntax)->decl = n;
            syntax = &(*syntax)->next;
        }
    }
    return initial == ctx->errors && !ctx->failed ? m : NULL;
}
