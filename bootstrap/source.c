#include "syntax.h"
#include <errno.h>
#include <inttypes.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>

/* Each snapshot owns all of its source bytes, trees, types and diagnostics.
 * A block's flexible array starts at a fundamental alignment for this host. */
typedef union { long double d; long long n; void *p; } Unit;
typedef struct ArenaBlock {
    struct ArenaBlock *next;
    size_t available, capacity;
    Unit units[];
} ArenaBlock;

enum { SLAB_UNITS=4096, SLAB_BYTES=sizeof(ArenaBlock)+SLAB_UNITS*sizeof(Unit),
       MAX_SPARE_BYTES=24*1024*1024 };

static void exhausted(void) {
    fputs("c100: out of memory\n", stderr);
    exit(2);
}

void *arena_alloc(Context *ctx, size_t size) {
    size_t units = size ? (size - 1) / sizeof(Unit) + 1 : 1;
    ArenaBlock *b = ctx->arena;
    /* Completed IR bodies leave differently sized tails in earlier slabs.
     * On a miss only, try a bounded number of blocks in this same arena
     * before growing it. Move a fit to the front without moving any data. */
    if (b && units>b->available && units<=SLAB_UNITS) {
        ArenaBlock **link=&b->next;
        for (unsigned i=0; i<8 && *link; ++i) {
            ArenaBlock *candidate=*link;
            if (units<=candidate->available) {
                *link=candidate->next;
                candidate->next=b;
                b=ctx->arena=candidate;
                break;
            }
            link=&candidate->next;
        }
    }
    if (!b || units > b->available) {
        size_t count = units < SLAB_UNITS ? SLAB_UNITS : units;
        if (count > (SIZE_MAX - sizeof *b) / sizeof(Unit)) exhausted();
        size_t bytes = sizeof *b + count * sizeof(Unit);
        if (bytes > SIZE_MAX-ctx->arena_bytes) exhausted();
        ctx->arena_bytes += bytes;
        if (count==SLAB_UNITS && ctx->pool && ctx->pool->spare) {
            b = ctx->pool->spare;
            ctx->pool->spare = b->next;
            ctx->pool->bytes -= bytes;
        } else {
            b = calloc(1, bytes);
            if (!b) exhausted();
            b->capacity = count;
        }
        b->available = count;
        b->next = ctx->arena;
        ctx->arena = b;
    }
    b->available -= units;
    return b->units + b->available;
}

/* Move a separately compiled kernel into its owning snapshot. Its module
 * pointers remain valid after the temporary compilation context goes away.
 * Include all slabs in the editor's retained-byte budget. */
void arena_adopt(Context *owner, Context *child) {
    if (!child->arena) return;
    if (child->arena_bytes > SIZE_MAX-owner->arena_bytes) exhausted();
    ArenaBlock *last=child->arena;
    while (last->next) last=last->next;
    last->next=owner->arena;
    owner->arena=child->arena;
    owner->arena_bytes+=child->arena_bytes;
    *child=(Context){0};
}

void context_free(Context *ctx) {
    while (ctx->arena) {
        ArenaBlock *b = ctx->arena;
        ctx->arena = b->next;
        /* A zeroing allocator is essential for syntax trees. Erase all
         * retired data before returning even one slab to the idle pool. */
        if (ctx->pool && b->capacity==SLAB_UNITS && ctx->pool->bytes<=MAX_SPARE_BYTES-SLAB_BYTES) {
            memset(b->units,0,SLAB_UNITS*sizeof(Unit));
            b->next = ctx->pool->spare;
            ctx->pool->spare = b;
            ctx->pool->bytes += SLAB_BYTES;
        } else free(b);
    }
    *ctx = (Context){0};
}

void arena_pool_trim(ArenaPool *pool, size_t limit) {
    while (pool->bytes>limit) {
        ArenaBlock *b = pool->spare;
        pool->spare = b->next;
        pool->bytes -= SLAB_BYTES;
        free(b);
    }
}

char *arena_str(Context *ctx, const char *s) {
    return strcpy(arena_alloc(ctx, strlen(s) + 1), s);
}

static const char *filename(Span s) {
    return s.source ? s.source->path : "<input>";
}

static int compare(const Diagnostic *a, const Diagnostic *b) {
    int order = strcmp(filename(a->span), filename(b->span));
    if (order) return order;
    if (a->span.start != b->span.start) return a->span.start < b->span.start ? -1 : 1;
    if (a->span.end != b->span.end) return a->span.end < b->span.end ? -1 : 1;
    return strcmp(a->code, b->code);
}

Diagnostic *diagnose(Context *ctx, Span span, const char *code, const char *format, ...) {
    if (ctx->errors >= 100) return NULL;
    if (!format) format = "Invalid diagnostic";
    va_list args;
    va_start(args, format);
    int n = vsnprintf(NULL, 0, format, args);
    va_end(args);
    if (n < 0) {
        ctx->failed = true;
        return NULL;
    }
    char *message = arena_alloc(ctx, (size_t)n + 1);
    va_start(args, format);
    vsnprintf(message, (size_t)n + 1, format, args);
    va_end(args);
    Diagnostic *d = arena_alloc(ctx, sizeof *d);
    *d = (Diagnostic){.span=span, .code=code, .message=message};
    Diagnostic **slot = &ctx->diagnostics;
    while (*slot && compare(*slot, d) <= 0) slot = &(*slot)->next;
    d->next = *slot;
    *slot = d;
    ++ctx->errors;
    return d;
}

/* Return the width of one Unicode scalar, rejecting truncated sequences,
 * overlong encodings, surrogates and values above U+10FFFF. */
static size_t utf8_width(const unsigned char *s, size_t n) {
    unsigned a = s[0];
    if (a < 128) return 1;
    if (a < 0xc2 || a > 0xf4) return 0;
    size_t width = a < 0xe0 ? 2 : a < 0xf0 ? 3 : 4;
    if (width > n) return 0;
    for (size_t i = 1; i < width; ++i) if ((s[i] & 0xc0) != 0x80) return 0;
    if ((a == 0xe0 && s[1] < 0xa0) || (a == 0xed && s[1] >= 0xa0) ||
        (a == 0xf0 && s[1] < 0x90) || (a == 0xf4 && s[1] >= 0x90)) return 0;
    return width;
}

/* Fixtures may deliberately exercise a lexical error, so validate
 * encoding and nonblank text independently of the C100 scanner. */
bool fixture_text(const unsigned char *s, size_t n) {
    bool content = false;
    for (size_t i=0; i<n;) {
        size_t width = utf8_width(s+i,n-i);
        if (!width) return false;
        if (!strchr(" \t\r\n\v\f",s[i]) || !s[i]) content = true;
        i += width;
    }
    return content;
}

void json_string(FILE *out, const char *str) {
    const unsigned char *s = (const unsigned char *)str;
    size_t n = strlen(str);
    fputc('"', out);
    for (size_t i = 0; i < n;) {
        size_t width = utf8_width(s + i, n - i);
        if (!width) {
            /* Host paths can contain bytes that are not valid UTF-8. */
            fputs("\\ufffd", out);
            ++i;
            continue;
        }
        if (s[i] < 32) fprintf(out, "\\u%04x", (unsigned)s[i]);
        else {
            if (s[i] == '"' || s[i] == '\\') fputc('\\', out);
            fwrite(s + i, 1, width, out);
        }
        i += width;
    }
    fputc('"', out);
}

static void diagnostic_rows(Context *ctx, FILE *out, bool details) {
    fputc('[', out);
    for (Diagnostic *d = ctx->diagnostics; d; d = d->next) {
        if (d != ctx->diagnostics) fputc(',', out);
        fputs("{\"code\":", out);
        json_string(out, d->code);
        fputs(",\"severity\":\"error\",\"file\":", out);
        json_string(out, filename(d->span));
        fprintf(out, ",\"start\":%zu,\"end\":%zu,\"message\":", (size_t)d->span.start, (size_t)d->span.end);
        json_string(out, d->message);
        if (details && d->array_cells) {
            fprintf(out,",\"resource\":\"cells-per-array\",\"limit\":65536,\"requested\":%" PRIu64,d->array_cells);
        }
        if (details && d->map_input.source) {
            fprintf(out,",\"conflict\":{\"kind\":\"parallel-map\",\"input\":{\"start\":%zu,\"end\":%zu},"
                        "\"output\":{\"start\":%zu,\"end\":%zu},\"elements\":{\"start\":%" PRIu64 ",\"end\":%" PRIu64 "},"
                        "\"suggestion\":\"Use a separate output array of the same length.\"}",
                    (size_t)d->map_input.start,(size_t)d->map_input.end,
                    (size_t)d->span.start,(size_t)d->span.end,d->map_start,d->map_end);
        }
        fputc('}', out);
    }
    fputc(']', out);
}

void write_diagnostics(Context *ctx, FILE *out) {
    diagnostic_rows(ctx,out,false);
}

void print_diagnostics(Context *ctx, bool json) {
    if (json) {
        printf("{\"schema\":1,\"revision\":\"r%016" PRIx64 "\",\"ok\":%s,\"diagnostics\":",
               ctx->revision, ctx->errors || ctx->failed ? "false" : "true");
        diagnostic_rows(ctx, stdout, true);
        if (ctx->json_fields) fputs(ctx->json_fields, stdout);
        puts("}");
    } else {
        for (Diagnostic *d = ctx->diagnostics; d; d = d->next)
            fprintf(stderr, "%s:%zu-%zu: %s %s\n", filename(d->span), (size_t)d->span.start,
                    (size_t)d->span.end, d->code, d->message);
    }
}

enum { MAX_SOURCE = 16 * 1024 * 1024 };

static Source *load_error(Context *ctx, const char *path, const char *reason) {
    ctx->failed = true;
    fprintf(stderr, "c100: %s: %s\n", path, reason);
    return NULL;
}

Source *source_text(Context *ctx, const char *path, const char *data, size_t length) {
    if (length > MAX_SOURCE) return load_error(ctx, path, "source exceeds 16 MiB");
    Source *src = arena_alloc(ctx, sizeof *src);
    src->path = arena_str(ctx, path);
    src->data = arena_alloc(ctx, length + 1);
    if (length) memcpy(src->data, data, length);
    src->length = length;

    /* Revision is a presentation identifier, never a cache hit criterion. */
    uint64_t hash = ctx->revision ? ctx->revision : UINT64_C(14695981039346656037);
    const unsigned char *s = (const unsigned char *)src->data;
    /* Almost all compiler edits use plain ASCII with LF line endings.
     * Recognize that case in the mandatory revision pass. A zero, CR or
     * high bit anywhere still requires the full byte-accurate diagnostic. */
    bool simple = true;
    for (size_t i = 0; i < length; ++i) {
        hash = (hash ^ s[i]) * UINT64_C(1099511628211);
        if (!s[i] || s[i] >= 128 || s[i] == '\r') simple = false;
    }
    ctx->revision = (hash ^ UINT64_C(255)) * UINT64_C(1099511628211);
    if (simple) return src;

    for (size_t i = 0; i < length;) {
        size_t width = utf8_width(s + i, length - i);
        const char *problem = NULL;
        if (!width) problem = "Invalid UTF-8";
        else if (!s[i]) problem = "NUL in source";
        else if (!i && length >= 3 && !memcmp(s, "\xef\xbb\xbf", 3))
            problem = "UTF-8 byte order mark is not permitted";
        else if (s[i] == '\r' && s[i + 1] != '\n') problem = "Expected LF after CR";
        if (problem) {
            diagnose(ctx, (Span){src, i, i + (width ? width : 1)}, "E0001", "%s", problem);
            return NULL;
        }
        i += width;
    }
    return src;
}

Source *load_source(Context *ctx, const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) return load_error(ctx, path, strerror(errno));
    size_t used = 0, capacity = 8192;
    char *bytes = malloc(capacity);
    if (!bytes) exhausted();
    while (used <= MAX_SOURCE) {
        size_t n = fread(bytes + used, 1, capacity - used, f);
        if (!n) break;
        used += n;
        if (used == capacity && used <= MAX_SOURCE) {
            capacity = used == MAX_SOURCE ? MAX_SOURCE + 1 : capacity * 2;
            bytes = realloc(bytes, capacity);
            if (!bytes) exhausted();
        }
    }
    bool bad = ferror(f);
    if (fclose(f)) bad = true;
    Source *src = bad ? load_error(ctx, path, "read failed") :
                        source_text(ctx, path, bytes, used);
    free(bytes);
    return src;
}
