// Shared C17 and C++20 control. Callers own disjoint, correctly sized buffers.
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const uint8_t *p, *end;
} Reader;

static int peek(Reader *r) {
    return r->p == r->end ? -1 : *r->p;
}

static bool take(Reader *r, int c) {
    if (peek(r) != c) return false;
    ++r->p;
    return true;
}

static int scalar(Reader *r) {
    if (r->p == r->end) return -1;
    unsigned a = *r->p++;
    if (a < 128) return (int)a;
    if (a < 194 || a > 244) return -1;
    unsigned n = a < 224 ? 1 : a < 240 ? 2 : 3;
    unsigned x = a & (63u >> n);
    for (unsigned i = 0; i < n; ++i) {
        if (r->p == r->end) return -1;
        unsigned b = *r->p++;
        if ((b & 192) != 128) return -1;
        x = x * 64 + (b & 63);
    }
    if ((n == 2 && x < 2048) || (n == 3 && x < 65536) ||
        (x >= 0xd800 && x <= 0xdfff) || x > 0x10ffff) return -1;
    return (int)x;
}

int scan(const uint8_t *src, size_t n, uint32_t *dst, size_t len) {
    Reader r = {src, src + n};
    size_t i = 0;
    while (r.p < r.end) {
        if (i >= len) return -1;
        int c = scalar(&r);
        dst[i++] = c < 0 ? 0x110000u : (unsigned)c;
        if (c < 0) break;
    }
    return i == len ? 0 : -1;
}

static int hex4(Reader *r) {
    int v = 0;
    for (int i = 0; i < 4; ++i) {
        int c = peek(r);
        if (c >= '0' && c <= '9') c -= '0';
        else if (c >= 'a' && c <= 'f') c -= 'a' - 10;
        else if (c >= 'A' && c <= 'F') c -= 'A' - 10;
        else return -1;
        v = v * 16 + c;
        ++r->p;
    }
    return v;
}

static bool string_value(Reader *r) {
    if (!take(r, '"')) return false;
    while (!take(r, '"')) {
        if (!take(r, '\\')) {
            if (scalar(r) < 32) return false;
            continue;
        }
        if (take(r, 'u')) {
            int code = hex4(r);
            if (code < 0 || (code >= 0xdc00 && code <= 0xdfff)) return false;
            if (code >= 0xd800 && code <= 0xdbff) {
                if (!take(r, '\\') || !take(r, 'u')) return false;
                int low = hex4(r);
                if (low < 0xdc00 || low > 0xdfff) return false;
            }
        } else {
            switch (peek(r)) {
                case '"': case '\\': case '/': case 'b': case 'f':
                case 'n': case 'r': case 't': ++r->p; break;
                default: return false;
            }
        }
    }
    return true;
}

static bool digits(Reader *r) {
    const uint8_t *p = r->p;
    while (peek(r) >= '0' && peek(r) <= '9') ++r->p;
    return p != r->p;
}

static bool number(Reader *r) {
    take(r, '-');
    if (!take(r, '0') && !digits(r)) return false;
    if (take(r, '.') && !digits(r)) return false;
    if (take(r, 'e') || take(r, 'E')) {
        if (!take(r, '+')) take(r, '-');
        return digits(r);
    }
    return true;
}

static bool literal(Reader *r, const char *s) {
    while (*s) if (!take(r, *s++)) return false;
    return true;
}

static void spaces(Reader *r) {
    while (take(r, ' ') || take(r, '\t') || take(r, '\r') || take(r, '\n')) {}
}

// Bounded recursive descent. 0 is invalid, 1..7 match text.c100.
static unsigned value(Reader *r, unsigned depth) {
    spaces(r);
    int first = peek(r);
    if (first == '"') return string_value(r) ? 3 : 0;
    if (first == 't') return literal(r, "true") ? 5 : 0;
    if (first == 'f') return literal(r, "false") ? 6 : 0;
    if (first == 'n') return literal(r, "null") ? 7 : 0;
    if (first != '[' && first != '{') return number(r) ? 4 : 0;
    if (depth >= 64) return 0;
    ++r->p;
    bool object = first == '{';
    int close = object ? '}' : ']';
    spaces(r);
    if (!take(r, close)) {
        do {
            if (object) {
                spaces(r);
                if (!string_value(r)) return 0;
                spaces(r);
                if (!take(r, ':')) return 0;
            }
            if (!value(r, depth + 1)) return 0;
            spaces(r);
        } while (take(r, ','));
        if (!take(r, close)) return 0;
    }
    return object ? 1 : 2;
}

int parse(const uint8_t *src, size_t n, uint32_t *dst, size_t len) {
    size_t start = 0, count = 0;
    for (size_t i = 0; i < n; ++i) {
        if (src[i] != '\n') continue;
        if (count >= len) return -1;
        Reader r = {src + start, src + i};
        unsigned kind = value(&r, 0);
        spaces(&r);
        dst[count++] = r.p == r.end ? kind : 0;
        start = i + 1;
    }
    return count == len && start == n ? 0 : -1;
}
#ifdef __cplusplus
}
#endif
