/* Host services for the explicitly selected self-host profile. No scanner,
 * parser, symbol lookup, language checks or code generation live here. */
#define _XOPEN_SOURCE 700
#include "../runtime/host.h"
#include "lock_stream.h"
#include "export_elf.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

enum { BUILD, CHECK_ONLY, TOKENS, EMIT_C, WRITE_LOCK, C_HEADER, IMPORT_BUILD, EXPORT_BUILD,
       EMIT_LLVM, LLVM_BUILD, LLVM_API = 30 };
enum { MAX_BYTES = 4 * 1024 * 1024, MAX_ITEMS = 524288, BANKS = 13,
       PATH_BANK = 9, MAX_PATH = 4096, MAX_SOURCES = 1024 };
typedef struct {
    const char *path;
    size_t base, size;
    dev_t device;
    ino_t inode;
} SeedSource;
static SeedSource files[MAX_SOURCES];
static size_t count, length;
static char *root, *lock;
static int root_fd = -1, install_fd = -1;
static char install[MAX_PATH], header[MAX_PATH];
/* An unaddressable separator after each file gives even an empty source
 * an unambiguous EOF position. All offsets remain signed 32-bit values. */
static unsigned char data[MAX_BYTES + 1];
static int cells[BANKS][MAX_ITEMS];
static char *input, *output, *bridge, *adapter, *c_object, *opt = "-O0";
static int compiler_stream;
static int mode, json, print_result, has_tasks, has_float, has_map;
static const char *async_name;
static size_t async_length;
/* As in stage zero, a script is at most 65536 hexadecimal digits.
 * Negative lengths select a hosted reader configured at program startup. */
static int script_length;
static unsigned char script[32768];
static FILE *stream, *prototypes, *suffix;
static int writing_suffix;
static int writing_header, api, writing_symbol;
enum { MAX_EXPORTS = 64, MAX_SIGNATURE = 8192 };
static const char *requested[MAX_EXPORTS], *expected[MAX_EXPORTS];
static char signatures[MAX_EXPORTS][MAX_SIGNATURE];
static unsigned nrequested, nexpected, siglen;
static LockStream pin;
static int lock_started, lock_complete_ok;
extern char **environ;

static void fail(const char *msg) {
    fprintf(stderr, "c100 seed: %s\n", msg);
    exit(2);
}

static int nibble(unsigned char ch) {
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    fail("invalid hexadecimal script");
    return 0;
}

static void decode(const char *hex) {
    size_t n = strlen(hex);
    if (n % 2 || n > 2 * sizeof script) fail("invalid hexadecimal script length");
    script_length = (int)(n / 2);
    for (size_t i = 0; i < n; i += 2)
        script[i/2] = (unsigned char)(16 * nibble(hex[i]) + nibble(hex[i+1]));
}

void c100_host_init(int argc, char **argv) {
    if (argc < 3) fail("expected check, build, lock, tokens, c-header, emit-c or emit-llvm followed by a file");
    if (!strcmp(argv[1], "check")) mode = CHECK_ONLY;
    else if (!strcmp(argv[1], "lock")) mode = WRITE_LOCK;
    else if (!strcmp(argv[1], "tokens")) mode = TOKENS;
    else if (!strcmp(argv[1], "emit-c")) mode = EMIT_C;
    else if (!strcmp(argv[1], "emit-llvm")) mode = EMIT_LLVM;
    else if (!strcmp(argv[1], "c-header")) mode = C_HEADER;
    else if (strcmp(argv[1], "build")) fail("unrecognized command");
    input = argv[2];
    int byte_source = 0, native = 0, opts = 0;
    for (int i = 3; i < argc; ++i) {
        if (!strcmp(argv[i], "--root") && i + 1 < argc && !root && *argv[i+1]) root = argv[++i];
        else if (!strcmp(argv[i], "--compiler") && !compiler_stream && mode == EMIT_LLVM) compiler_stream = 1;
        else if (!strcmp(argv[i], "--native") && !native && mode == BUILD) native = 1;
        else if (!strcmp(argv[i], "--json") && (mode == CHECK_ONLY ||
                 (!json && (mode == BUILD || mode == EMIT_LLVM)))) json = 1;
        else if (!strcmp(argv[i], "--print-result") && !print_result &&
                 (mode == BUILD || mode == EMIT_LLVM)) print_result = 1;
        else if (!strcmp(argv[i], "--async") && !async_name && i + 1 < argc) {
            async_name = argv[++i];
            async_length = strlen(async_name);
        } else if (!strcmp(argv[i], "--input-hex") && !byte_source && i + 1 < argc) {
            byte_source = 1;
            decode(argv[++i]);
        } else if (!strcmp(argv[i], "--stdin") && !byte_source) {
            byte_source = 1;
            script_length = -1;
        } else if (!strcmp(argv[i], "--input-file") && !byte_source) {
            byte_source = 1;
            script_length = -2;
        } else if (!strcmp(argv[i], "--input-tcp") && !byte_source) {
            byte_source = 1;
            script_length = -3;
        } else if (!strcmp(argv[i], "--locked") && !lock && mode != TOKENS && mode != WRITE_LOCK &&
                 i + 1 < argc && *argv[i+1]) lock = argv[++i];
        else if (!strcmp(argv[i], "-o") && (mode == BUILD || mode == WRITE_LOCK) &&
                 !output && i + 1 < argc) output = argv[++i];
        else if (!strcmp(argv[i], "--c-imports") && mode == BUILD && !adapter &&
                 i + 1 < argc && *argv[i+1]) adapter = argv[++i];
        else if (!strcmp(argv[i], "--c-api") && (mode == BUILD || mode == EMIT_LLVM) && !api) api = 1;
        else if (!strcmp(argv[i], "--export") && (mode == BUILD || mode == EMIT_LLVM) && nrequested < MAX_EXPORTS &&
                 i + 1 < argc && *argv[i+1]) {
            const char *name = argv[++i];
            for (unsigned j = 0; j < nrequested; ++j)
                if (!strcmp(name, requested[j])) fail("duplicate --export");
            requested[nrequested++] = name;
        }
        else if (!strcmp(argv[i], "--c-object") && mode == BUILD && !c_object &&
                 i + 1 < argc && *argv[i+1]) c_object = argv[++i];
        else if (!strcmp(argv[i], "--host") && i + 1 < argc && !bridge && mode != TOKENS) {
            bridge = argv[++i];
            if (strcmp(bridge, "bootstrap/host.c")) fail("expected --host bootstrap/host.c");
        } else if (!strcmp(argv[i], "--opt") && i + 1 < argc && mode == BUILD) {
            ++opts;
            ++i;
            if (!strcmp(argv[i], "2")) opt = "-O2";
            else if (!strcmp(argv[i], "0")) opt = "-O0";
            else fail("expected --opt 0 or --opt 2");
        } else fail("invalid option");
    }
    if (native) mode = LLVM_BUILD;
    if (compiler_stream && print_result) fail("--compiler cannot print a program result");
    if (json && mode == BUILD) fail("--json needs check, emit-llvm or build --native");
    if ((mode == EMIT_LLVM || mode == LLVM_BUILD) &&
        (opts > 1 || bridge || adapter || c_object || (compiler_stream && async_name)))
        fail("invalid native options");
    if ((byte_source && !async_name) ||
        (print_result && script_length < 0) ||
        (async_name && (bridge || (mode != BUILD && mode != EMIT_C && mode != EMIT_LLVM && mode != LLVM_BUILD))))
        fail("invalid async options");
    if ((nrequested && !api) || (api && (bridge || adapter || async_name || print_result || compiler_stream)))
        fail("invalid C export options");
    if ((c_object && !adapter) || (adapter && (bridge || async_name || lock)))
        fail("invalid C import options");
    if (bridge && (print_result || lock || mode == WRITE_LOCK || mode == C_HEADER)) fail("invalid host options");
    if (mode == WRITE_LOCK && (!output || !*output)) fail("lock requires -o PATH");
    if ((mode == BUILD || mode == LLVM_BUILD) && (!output || !*output)) fail("build requires -o PATH");
    /* Linux /proc resolves the running image, including symlink launches.
     * Bootstrap's explicit host build runs from the trusted checkout while
     * assembling temporary stages outside the final installation layout. */
    ssize_t n = readlink("/proc/self/exe", install, sizeof install);
    if (n < 0 || n >= (ssize_t)sizeof install) fail("cannot locate executable");
    install[n] = 0;
    char *last = strrchr(install, '/');
    if (!last || (size_t)(last-install)+4 > sizeof install) fail("invalid installation path");
    strcpy(last, "/..");
    if (mode == LLVM_BUILD) {
        struct stat src, dest;
        if (lstat(output, &dest)) {
            if (errno != ENOENT) fail("invalid native output path");
        } else {
            const char *sources[] = {input, "/proc/self/exe", lock, NULL};
            if (!S_ISREG(dest.st_mode)) fail("expected regular native output");
            for (size_t i = 0; sources[i]; ++i)
                if (!stat(sources[i], &src) && src.st_ino == dest.st_ino && src.st_dev == dest.st_dev)
                    fail("output would overwrite native input");
        }
    } else if (output) {
        if (snprintf(header, sizeof header, "%s/compiler/seed_rt.h", bridge ? "." : install)
            >= (int)sizeof header) fail("installation path too long");
        struct stat src, dest;
        const char *sources[] = {input, header, "runtime/host.h", bridge ? bridge : adapter ? adapter : lock,
                                 bridge ? "bootstrap/lock_stream.h" : c_object,
                                 bridge ? "bootstrap/export_elf.h" : NULL, NULL};
        if (!stat(output, &dest)) {
            for (size_t i = 0; sources[i]; ++i)
                if (!stat(sources[i], &src) && src.st_ino == dest.st_ino && src.st_dev == dest.st_dev)
                    fail("output would overwrite source");
        }
    }
    if (!root) {
        const char *slash = strrchr(input, '/');
        root = slash ? strndup(input, (size_t)(slash-input)+1) : ".";
        if (!root) fail("out of memory");
    }
    FILE *src = fopen(input, "rb");
    if (!src) fail(strerror(errno));
    struct stat meta;
    if (fstat(fileno(src), &meta)) fail(strerror(errno));
    length = fread(data, 1, MAX_BYTES + 1, src);
    int bad = ferror(src);
    if (fclose(src) || bad) fail("read failed");
    if (length > MAX_BYTES) fail("source exceeds 4 MiB");
    files[count++] = (SeedSource){input, 0, length, meta.st_dev, meta.st_ino};
    if (mode == C_HEADER || adapter || api) {
        prototypes = tmpfile();
        if (!prototypes) fail(strerror(errno));
    }
    if (mode == BUILD || mode == EMIT_C || mode == EMIT_LLVM || mode == LLVM_BUILD) {
        stream = tmpfile();
        if (!stream) fail(strerror(errno));
    } else if (mode == TOKENS) stream = stdout;
}

int io_mode(void) {
    if (api) return mode == BUILD ? EXPORT_BUILD : LLVM_API;
    return adapter ? IMPORT_BUILD : mode;
}

/* Match a checked declaration's source bytes to an explicit CLI selector.
 * The compiler never copies raw option values into the output. */
int io_export(int begin, int end) {
    if (!api) fail("unexpected export request");
    if (!begin && !end) return (int)nrequested;
    if (begin < 0 || begin >= end || (size_t)end > files[0].size) fail("invalid export span");
    size_t n = (size_t)(end - begin);
    for (unsigned i = 0; i < nrequested; ++i)
        if (strlen(requested[i]) == n && !memcmp(requested[i], data + begin, n)) return 1;
    return 0;
}
int io_host(void) { return bridge != NULL || compiler_stream; }

/* Only a validated source span is compared with the requested entry.
 * Arguments never enter the generated C as identifiers or source text. */
int io_async(int begin, int end) {
    if (begin == -9 && end == -9 && (mode == EMIT_LLVM || mode == LLVM_BUILD))
        return print_result;
    /* Seed-selected runtime dependencies. Only static compiler flags
     * and the installed headers can be requested through these tags. */
    if (begin == -4 && end == -4) {
        has_map = 1;
        return 0;
    }
    if (begin == -3 && end == -3) {
        has_float = 1;
        return 0;
    }
    if (begin == -1 && end == -1) {
        has_tasks = 1;
        return 0;
    }
    if (begin == -2) {
        if (end == -2) return script_length;
        if (end < 0 || end >= script_length) fail("invalid script offset");
        return script[end];
    }
    if (!begin && !end) return async_name != NULL;
    if (begin < 0 || end <= begin || (size_t)end > length) fail("invalid async entry span");
    return async_name && (size_t)(end - begin) == async_length &&
           !memcmp(data + begin, async_name, async_length);
}

int io_read(int i) {
    if (i < 0 || (size_t)i >= length) return -1;
    if (!data[i]) {
        for (size_t k = 0; k < count; ++k)
            if ((size_t)i == files[k].base + files[k].size) return -1;
    }
    return data[i];
}

/* The seed supplies a relative path, never a host pointer. Enforce the
 * filesystem boundary again here. Directory descriptors pin each parent,
 * and no imported component may follow a symlink. */
static int open_input(char *path, int installed, int probe) {
    int *base = installed ? &install_fd : &root_fd;
    if (*base < 0) *base = open(installed ? install : root, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (*base < 0) return -1;
    int dir = *base;
    for (;;) {
        char *slash = strchr(path, '/');
        if (slash) *slash = 0;
        int flags = O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK;
        int next;
        if (probe && !slash) {
            struct stat meta;
            next = fstatat(dir, path, &meta, AT_SYMLINK_NOFOLLOW);
        } else next = openat(dir, path, flags | (slash ? O_DIRECTORY : 0));
        int error = errno;
        if (slash) *slash = '/';
        if (dir != *base) close(dir);
        errno = error;
        if (!slash || next < 0) return next;
        path = slash + 1;
        dir = next;
    }
}

static int same_path(const char *a, const char *b) {
    char left[MAX_PATH], right[MAX_PATH];
    return realpath(a, left) && realpath(b, right) && !strcmp(left, right);
}

int io_load(int offset, int bytes) {
    if (lock_started) fail("cannot import after locking");
    /* A negative-one offset checks that an explicit std.* root names its
     * actual installed file. Never append a second copy to the revision. */
    int verify_root = offset == -1;
    if (verify_root) offset = 0;
    if (bytes <= 5 || bytes >= MAX_PATH || offset < 0 || offset > MAX_ITEMS - bytes)
        return -301;
    char path[MAX_PATH];
    for (int i = 0; i < bytes; ++i) {
        int c = cells[PATH_BANK][offset+i];
        if (i < bytes - 5) {
            if (c == '/') {
                if (!i || path[i-1] == '/' || i == bytes - 6) return -301;
            } else if (c != '_' && !(c >= 'a' && c <= 'z') && !(c >= 'A' && c <= 'Z') &&
                       !(c >= '0' && c <= '9')) return -301;
        } else if (c != ".c100"[i - (bytes - 5)]) return -301;
        path[i] = (char)c;
    }
    path[bytes] = 0;
    int installed = !strncmp(path, "std/", 4);
    if (verify_root && !installed) return -301;
    if (count >= MAX_SOURCES) return -303;
    /* Reject project shadows, including a symlink in any component. The
     * installation itself can also be the project root for its examples. */
    if (installed && !verify_root && !same_path(root, install) &&
        (open_input(path, 0, 1) == 0 || errno != ENOENT)) return -302;
    const char *base_dir = installed ? install : root;
    size_t n = strlen(base_dir);
    char *display = malloc(n + (size_t)bytes + 2);
    if (!display) fail("out of memory");
    sprintf(display, "%s%s%s", base_dir, n && base_dir[n-1] == '/' ? "" : "/", path);
    if (verify_root && !same_path(input, display)) { free(display); return -302; }
    int fd = open_input(path, installed, 0);
    struct stat meta, out;
    if (fd < 0 || fstat(fd, &meta) || !S_ISREG(meta.st_mode)) {
        if (fd >= 0) close(fd);
        free(display);
        return installed ? -200 : -301;
    }
    if (verify_root) {
        close(fd);
        free(display);
        return files[0].device == meta.st_dev && files[0].inode == meta.st_ino ? 0 : -302;
    }
    if (output && !stat(output, &out) && meta.st_dev == out.st_dev && meta.st_ino == out.st_ino) {
        close(fd);
        free(display);
        fail("output would overwrite imported source");
    }
    for (size_t i = 0; i < count; ++i) {
        if (files[i].device == meta.st_dev && files[i].inode == meta.st_ino) {
            close(fd);
            free(display);
            return -303;
        }
    }
    FILE *src = fdopen(fd, "rb");
    if (!src) { close(fd); free(display); fail("cannot open import"); }
    /* Match the direct graph's one-byte separator between sources.
     * The final byte is reserved for the oversize read probe. */
    if (length >= MAX_BYTES) {
        fclose(src);
        free(display);
        fail("combined sources exceed 4 MiB");
    }
    size_t base = length + 1, remaining = MAX_BYTES - base;
    size_t size = fread(data + base, 1, remaining + 1, src);
    int bad = ferror(src);
    if (fclose(src) || bad || size > remaining) {
        free(display);
        fail(size > remaining ? "combined sources exceed 4 MiB" : "import read failed");
    }
    files[count++] = (SeedSource){display, base, size, meta.st_dev, meta.st_ino};
    length = base + size;
    return (int)base;
}

static int *cell(int bank, int index) {
    if ((unsigned)bank >= BANKS || (unsigned)index >= MAX_ITEMS) fail("buffer limit exceeded");
    return &cells[bank][index];
}

int io_get(int bank, int index) { return *cell(bank, index); }
int io_set(int bank, int index, int value) {
    *cell(bank, index) = value;
    return 0;
}

int io_write(int ch) {
    /* Keep a bounded list of exact identifiers for linker visibility
     * and the same post-link ELF validation used in stage zero. */
    if (ch == 258 && api && !writing_symbol && nexpected < MAX_EXPORTS) {
        writing_symbol = 1;
        siglen = 0;
        return 0;
    }
    if (writing_symbol && ch == 259 && siglen) {
        expected[nexpected] = signatures[nexpected];
        ++nexpected;
        writing_symbol = 0;
        return 0;
    }
    if (writing_symbol) {
        if (siglen + 1 >= MAX_SIGNATURE ||
            !((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') ||
              (ch >= '0' && ch <= '9' && siglen) || ch == '_')) fail("invalid export symbol");
        signatures[nexpected][siglen++] = (char)ch;
        return 0;
    }
    /* Let C100 append declarations discovered while emitting a body
     * before that body. The host only concatenates two private streams. */
    if (ch == 260 || ch == 261) {
        if ((mode != EMIT_C && mode != BUILD) || writing_header ||
            writing_suffix != (ch == 261)) fail("invalid output channel");
        if (!suffix && !(suffix = tmpfile())) fail(strerror(errno));
        writing_suffix = ch == 260;
        return 0;
    }
    if (ch < 0 || ch > 257) fail("invalid output channel");
    /* Two byte streams, both private until semantic checking succeeds. */
    if (ch == 256 || ch == 257) {
        if (!prototypes || writing_header != (ch == 257)) fail("invalid output channel");
        writing_header = ch == 256;
        return 0;
    }
    FILE *dest = writing_header ? prototypes : writing_suffix ? suffix : stream;
    if (dest && fputc(ch, dest) == EOF) fail("write failed");
    return 0;
}

int io_number(int value) {
    if (writing_symbol) fail("expected symbol byte");
    FILE *dest = writing_header ? prototypes : writing_suffix ? suffix : stream;
    if (dest && fprintf(dest, "%d", value) < 0) fail("write failed");
    return 0;
}

static void report(int code, int start, int end) {
    const char *path = input;
    for (size_t i = 0; i < count; ++i) {
        const SeedSource *f = &files[i];
        if (start >= (int)f->base && end >= start && end <= (int)(f->base + f->size)) {
            path = f->path;
            start -= (int)f->base;
            end -= (int)f->base;
            break;
        }
    }
    if (json) {
        uint64_t revision = UINT64_C(14695981039346656037);
        for (size_t k = 0; k < count; ++k) {
            const SeedSource *f = &files[k];
            for (size_t i = 0; i < f->size; ++i)
                revision = (revision ^ data[f->base + i]) * UINT64_C(1099511628211);
            revision = (revision ^ UINT64_C(255)) * UINT64_C(1099511628211);
        }
        printf("{\"schema\":1,\"revision\":\"r%016llx\",\"ok\":%s,\"diagnostics\":[",
               (unsigned long long)revision, code ? "false" : "true");
        if (code > 0) {
            printf("{\"code\":\"E%04d\",\"severity\":\"error\",\"file\":\"", code);
            for (const unsigned char *s = (const unsigned char *)path; *s; ++s) {
                if (*s < 32) printf("\\u%04x", *s);
                else {
                    if (*s == '"' || *s == '\\') putchar('\\');
                    putchar(*s);
                }
            }
            printf("\",\"start\":%d,\"end\":%d,\"message\":\"", start, end);
            if (code == 304) fputs(LOCK_DIAGNOSTIC, stdout);
            else printf("Seed profile error E%04d", code);
            fputs("\"}", stdout);
        }
        puts("]}");
    } else if (code == 304) fprintf(stderr, "%s:0-0: E0304 %s\n", path, LOCK_DIAGNOSTIC);
    else if (code == 400 && async_name && !start && !end)
        fprintf(stderr, "%s:0-0: E0400 Expected async i32 or u32 entry with no parameters\n", path);
    else if (code == 600 && bridge && has_float && !start && !end)
        fprintf(stderr, "%s:0-0: E0600 Floating arithmetic unavailable in compiler bridge\n", path);
    else if (code == 600 && bridge && has_tasks && !start && !end)
        fprintf(stderr, "%s:0-0: E0600 Async functions require the hosted task runtime\n", path);
    else if (code) fprintf(stderr, "%s:%d-%d: E%04d\n", path, start, end, code);
}

int io_error(int code, int start, int end) {
    report(code, start, end);
    exit(1);
}

static void lock_failure(void) {
    /* The check JSON envelope distinguishes tool failure (no source
     * diagnostic) from a stale graph (E0304). */
    if (json) report(-1, 0, 0);
    fprintf(stderr, "c100: cannot %s dependency lock %s\n",
            lock ? "verify" : "publish", lock ? lock : output);
    exit(2);
}

/* The seed supplies the record order, names, edges, lengths and raw source
 * spans from this revision. Never reopen a module or interpret lock bytes. */
int io_lock(int action, int begin, int end) {
    if (action == 0 && !lock_started) {
        if (!lock && mode != WRITE_LOCK) return 0;
        lock_started = 1;
        if (lock) {
            if (!lock_open(&pin, lock)) lock_failure();
        } else {
            pin.writing = true;
            pin.file = tmpfile();
            if (!pin.file) lock_failure();
        }
        if (!lock_header(&pin, NULL)) lock_failure();
        return 1;
    }
    if (!pin.file || lock_complete_ok) fail("invalid lock state");
    if (action == 1 && begin >= 0 && begin <= end && (size_t)end <= length) {
        if (!lock_transfer(&pin, (const char *)data + begin, (size_t)(end - begin))) lock_failure();
    } else if (action == 2 && (unsigned)begin <= 255 && end == 0) {
        char byte = (char)begin;
        if (!lock_transfer(&pin, &byte, 1)) lock_failure();
    } else if (action == 3) {
        if (lock) {
            int status = lock_complete(&pin);
            if (status == 2) lock_failure();
            if (status) return 1;
        } else if (fflush(pin.file) || fseek(pin.file, 0, SEEK_SET)) lock_failure();
        lock_complete_ok = 1;
    } else fail("invalid lock operation");
    return 0;
}

/* Publish only after the complete program has passed semantic checks. */
static void publish_lock(void) {
    static const char suffix[] = ".tmp.XXXXXX";
    char *tmp = malloc(strlen(output) + sizeof suffix);
    if (!tmp) fail("out of memory");
    strcat(strcpy(tmp, output), suffix);
    int fd = mkstemp(tmp);
    if (fd < 0) { free(tmp); lock_failure(); }
    FILE *out = fdopen(fd, "wb");
    int ok = 0;
    if (out) {
        char bytes[8192];
        size_t n;
        while ((n = fread(bytes, 1, sizeof bytes, pin.file)))
            if (fwrite(bytes, 1, n, out) != n) break;
        ok = !n && !ferror(pin.file) && !fflush(out) && !fsync(fd);
        if (fclose(out)) ok = 0;
    } else close(fd);
    if (fclose(pin.file)) ok = 0;
    struct stat dest, src;
    if (lstat(output, &dest)) {
        if (errno != ENOENT) ok = 0;
    } else if (ok) {
        ok = S_ISREG(dest.st_mode);
        for (size_t i = 0; ok && i < count; ++i)
            if (stat(files[i].path, &src) ||
                (src.st_dev == dest.st_dev && src.st_ino == dest.st_ino)) ok = 0;
    }
    if (!ok || rename(tmp, output)) {
        unlink(tmp);
        free(tmp);
        lock_failure();
    }
    free(tmp);
}

/* Pass installed inputs by inherited descriptor. This keeps installation
 * paths (including quotes and newlines) out of generated directives and
 * compiler options. The runtime directory is only a quoted-include root. */
static int installed_input(char *file, int directory, char *name) {
    struct stat src, dest;
    int fd = open_input(file, 1, 0);
    if (fd < 0 || fstat(fd, &src) || !(directory ? S_ISDIR(src.st_mode) : S_ISREG(src.st_mode))) {
        fprintf(stderr, "c100 seed: missing installed %s\n", file);
        exit(2);
    }
    if (!stat(output, &dest) && src.st_ino == dest.st_ino && src.st_dev == dest.st_dev)
        fail("output would overwrite installed input");
    int pass = fcntl(fd, F_DUPFD, 3);
    close(fd);
    if (pass < 0) fail("cannot pass installed input");
    snprintf(name, MAX_PATH, "/proc/self/fd/%d", pass);
    return pass;
}

static int seed_tool(char **cmd, FILE *diagnostics) {
    posix_spawn_file_actions_t actions;
    pid_t pid;
    int err = posix_spawn_file_actions_init(&actions);
    if (!err) {
        err = posix_spawn_file_actions_adddup2(&actions, fileno(stream), STDIN_FILENO);
        if (!err && diagnostics)
            err = posix_spawn_file_actions_adddup2(&actions, fileno(diagnostics), STDERR_FILENO);
        if (!err) err = posix_spawnp(&pid, cmd[0], &actions, NULL, cmd, environ);
        posix_spawn_file_actions_destroy(&actions);
    }
    if (err) fprintf(stderr, "%s: %s\n", cmd[0], strerror(err));
    int status = 0;
    pid_t done = -1;
    if (!err) do done = waitpid(pid, &status, 0); while (done < 0 && errno == EINTR);
    return done > 0 && WIFEXITED(status) && !WEXITSTATUS(status);
}

static int seed_cc(char **cmd) { return seed_tool(cmd, NULL); }

/* Match the driver's trusted ELF input profile. Reject named pipes and
 * scripts before launch. The linker checks sections and relocations. */
static int native_dependency(const char *path, char *resolved) {
    struct stat st;
    if (!realpath(path, resolved) || stat(resolved, &st) || !S_ISREG(st.st_mode)) return 0;
    FILE *f = fopen(resolved, "rb");
    if (!f) return 0;
    Elf64_Ehdr h;
    int ok = fread(&h, sizeof h, 1, f) == 1 &&
             !memcmp(h.e_ident, ELFMAG, SELFMAG) &&
             h.e_ident[EI_CLASS] == ELFCLASS64 && h.e_ident[EI_DATA] == ELFDATA2LSB &&
             h.e_machine == EM_X86_64 && (h.e_type == ET_REL || h.e_type == ET_DYN);
    return !fclose(f) && ok;
}

/* The self-hosting translation unit may pre-include the C99 seed runtime
 * before GNU feature macros can take effect. Use the Linux libc declaration. */
#ifndef RENAME_NOREPLACE
extern int renameat2(int, const char *, int, const char *, unsigned);
#define RENAME_NOREPLACE 1u
#endif

static int write_exports(const char *decl, const char *map) {
    FILE *f = fopen(decl, "wb");
    if (!f) return 0;
    int ch;
    while ((ch = getc(prototypes)) != EOF)
        if (putc(ch, f) == EOF) break;
    if (fclose(f) || ch != EOF || ferror(prototypes)) return 0;
    f = fopen(map, "w");
    if (!f) return 0;
    fputs("{ global:\n", f);
    for (unsigned i = 0; i < nexpected; ++i) fprintf(f, "  %s;\n", expected[i]);
    fputs("local: *; };\n", f);
    int bad = ferror(f);
    return !fclose(f) && !bad;
}

static int llvm_file(const char *path, unsigned type);

/* The same allow-list and atomic publication apply to both implementations.
 * llc reports stack-size violations as warnings even with --fatal-warnings.
 * Require a clean diagnostic stream before handing the object to ld. */
static int llvm_api(char *tmp, char *lib, char *map) {
    char *llc = getenv("C100_LLC"), *ld = getenv("C100_LD");
    if (!llc || !*llc) llc = "llc";
    if (!ld || !*ld) ld = "ld";
    char obj[MAX_PATH];
    if (snprintf(obj, sizeof obj, "%s/module.o", tmp) >= (int)sizeof obj) return 0;
    char *lower[] = {llc, "-filetype=obj", opt[2] == '2' ? "-O=2" : "-O=0",
                     "-relocation-model=pic", "-mtriple=x86_64-unknown-linux-gnu",
                     "-o", obj, "-", NULL};
    char *linker[] = {ld, "-m", "elf_x86_64", "-shared", "-z", "defs",
                      "--fatal-warnings", "--build-id=none", "--version-script", map,
                      "-o", lib, obj, NULL};
    FILE *diag = tmpfile();
    if (!diag) return 0;
    int ok = seed_tool(lower, diag);
    if (fseek(diag, 0, SEEK_SET)) ok = 0;
    int c;
    while ((c = getc(diag)) != EOF) {
        ok = 0;
        putc(c, stderr);
    }
    if (ferror(diag)) ok = 0;
    if (fclose(diag)) ok = 0;
    ok = ok && llvm_file(obj, ET_REL) && seed_cc(linker);
    if (unlink(obj)) ok = 0;
    return ok;
}

static int compile_api(char *cc, char *include_dir) {
    if (writing_symbol || !nexpected) fail("expected C exports");
    struct stat st;
    if (output[strlen(output)-1] == '/' || !lstat(output, &st) || errno != ENOENT)
        fail("--c-api requires a new output directory");
    char *base = strdup(output);
    if (!base) fail("out of memory");
    char *slash = strrchr(base, '/');
    if (slash) slash[1] = 0;
    char parent[MAX_PATH], tmp[MAX_PATH], lib[MAX_PATH], decl[MAX_PATH], map[MAX_PATH];
    if (!realpath(slash ? base : ".", parent)) fail("invalid output directory");
    free(base);
    if (snprintf(tmp, sizeof tmp, "%s/.c100-api-XXXXXX", parent) >= (int)sizeof tmp ||
        snprintf(lib, sizeof lib, "%s/libc100.so", tmp) >= (int)sizeof lib)
        fail("output path too long");
    if (!mkdtemp(tmp)) fail(strerror(errno));
    /* All basenames, including the slash and NUL, fit the checked suffix. */
    strcat(strcpy(lib, tmp), "/libc100.so");
    strcat(strcpy(decl, tmp), "/c100.h");
    strcat(strcpy(map, tmp), "/map");
    char *cmd[] = {cc, "-std=c11", opt, "-fPIC", "-shared", "-Wl,-z,defs",
        "-Wframe-larger-than=8192", "-Werror", "-o", lib, "-Xlinker", "--version-script",
        "-Xlinker", map, "-DC100_EXPORTS", "-include", header, "-include", decl,
        "-x", "c", "-", has_float ? "-DC100_STRICT" : NULL, "-iquote", include_dir, "-lm", NULL};
    if (write_exports(decl, map) &&
        (mode == LLVM_BUILD ? llvm_api(tmp, lib, map) : seed_cc(cmd)) &&
        export_library(lib, expected, nexpected) &&
        !unlink(map) && !renameat2(AT_FDCWD, tmp, AT_FDCWD, output, RENAME_NOREPLACE)) return 0;
    unlink(map);
    unlink(decl);
    unlink(lib);
    rmdir(tmp);
    fputs("c100 seed: C API build or publication failed\n", stderr);
    return 2;
}

/* stdin is the unpublished translation unit. An absolute temporary output
 * in the destination directory avoids Clang option or response-file parsing. */
static int compile_native(void) {
    char *cc = getenv("C100_CLANG");
    if (!cc || !*cc) cc = "clang";
    int fd[5], used = 0;
    char declarations[MAX_PATH], source[MAX_PATH], object[MAX_PATH];
    if (c_object && !native_dependency(c_object, object))
        fail("expected a separate Linux x86-64 C object or shared library");
    if (adapter) {
        struct stat meta;
        if (!realpath(adapter, source) || stat(source, &meta) || !S_ISREG(meta.st_mode))
            fail("invalid C import adapter");
        int pass = fcntl(fileno(prototypes), F_DUPFD, 3);
        if (pass < 0) fail("cannot pass C import header");
        fd[used++] = pass;
        snprintf(declarations, sizeof declarations, "/proc/self/fd/%d", pass);
    }
    char include_dir[MAX_PATH], tasks[MAX_PATH], runtime[MAX_PATH], map[MAX_PATH];
    if (!bridge) {
        char relative[] = "compiler/seed_rt.h";
        fd[used++] = installed_input(relative, 0, header);
    }
    if (has_tasks || has_float || has_map) {
        char dir[] = "runtime", task[] = "build/task.o", entry[] = "build/runtime.o", shared[] = "build/shared.o";
        int headers_fd = installed_input(dir, 1, include_dir);
        fd[used++] = headers_fd;
        if (has_tasks) fd[used++] = installed_input(task, 0, tasks);
        if (has_tasks || has_map)
            fd[used++] = installed_input(async_name ? entry : shared, 0, runtime);
        if (has_map) {
            char workers[] = "runtime/map.c";
            fd[used++] = installed_input(workers, 0, map);
        }
        const char *headers[] = {"codes.h", "runtime.h", "task.h", "strict.h", "map.h"};
        const int required[] = {1, has_map || has_tasks, has_tasks, has_float, has_map};
        for (size_t i = 0; i < sizeof headers / sizeof headers[0]; ++i) {
            if (!required[i]) continue;
            struct stat src, dest;
            if (fstatat(headers_fd, headers[i], &src, AT_SYMLINK_NOFOLLOW) || !S_ISREG(src.st_mode))
                fail("missing installed runtime header");
            if (!stat(output, &dest) && src.st_ino == dest.st_ino && src.st_dev == dest.st_dev)
                fail("output would overwrite installed input");
        }
    }
    if (api) {
        int status = compile_api(cc, include_dir);
        while (used) close(fd[--used]);
        return status;
    }
    char *parent = strdup(output);
    if (!parent) fail("out of memory");
    char *slash = strrchr(parent, '/');
    if (slash) slash[1] = 0;
    char *dir = realpath(slash ? parent : ".", NULL);
    free(parent);
    if (!dir) fail("invalid output directory");
    size_t capacity = strlen(dir) + 40;
    char *tmp = malloc(capacity);
    if (!tmp) fail("out of memory");
    snprintf(tmp, capacity, "%s/.c100-seed-XXXXXX", dir);
    free(dir);
    if (!mkdtemp(tmp)) fail(strerror(errno));
    char *dest = malloc(capacity), *obj = adapter ? malloc(capacity) : NULL;
    if (!dest || (adapter && !obj)) {
        rmdir(tmp);
        fail("out of memory");
    }
    snprintf(dest, capacity, "%s/program", tmp);
    char *cmd[32] = {cc, "-std=c99", "-D_XOPEN_SOURCE=700", opt, "-Wl,--build-id=none",
                     "-include", header, "-x", "c", "-", "-o", dest};
    int argc = 0;
    while (cmd[argc]) ++argc;
    if (bridge) {
        cmd[argc++] = "-DC100_HOST";
        cmd[argc++] = bridge;
    }
    if (adapter) {
        cmd[1] = "-std=c11";
        cmd[argc++] = "-DC100_IMPORTS";
        cmd[argc++] = "-include";
        cmd[argc++] = declarations;
        cmd[argc++] = "-x";
        cmd[argc++] = "none";
        cmd[argc++] = obj;
        if (c_object) {
            /* Keep the ELF out of the driver's suffix-based source detection. */
            cmd[argc++] = "-Xlinker";
            cmd[argc++] = object;
        }
    }
    if (print_result) cmd[argc++] = "-DC100_TEST_RESULT";
    if (has_tasks || has_float || has_map) {
        cmd[argc++] = "-iquote";
        cmd[argc++] = include_dir;
    }
    if (has_float) {
        cmd[argc++] = "-DC100_STRICT";
        cmd[argc++] = "-lm";
    }
    if (has_map) {
        cmd[1] = "-std=c11";
        cmd[argc++] = "-DC100_MAP";
        cmd[argc++] = "-pthread";
        cmd[argc++] = map;
    }
    if (has_tasks || has_map) {
        if (has_tasks) cmd[argc++] = "-DC100_ASYNC";
        cmd[argc++] = "-x";
        cmd[argc++] = "none";
        if (has_tasks) cmd[argc++] = tasks;
        cmd[argc++] = runtime;
    }
    cmd[argc] = NULL;
    int ok = 1;
    if (adapter) {
        /* Only the matching C declarations are visible to the adapter.
         * It never receives the private seed runtime or its macros. */
        snprintf(obj, capacity, "%s/adapter.o", tmp);
        char *args[] = {cc, "-std=c11", opt, "-include", declarations,
                        "-x", "c", "-c", source, "-o", obj, NULL};
        ok = seed_cc(args);
        if (ok && fseek(prototypes, 0, SEEK_SET)) ok = 0;
    }
    if (ok) ok = seed_cc(cmd);
    if (adapter) unlink(obj);
    free(obj);
    while (used) close(fd[--used]);
    struct stat st;
    ok = ok && !lstat(dest, &st) && S_ISREG(st.st_mode) && st.st_size > 0 &&
         !access(dest, X_OK) && !rename(dest, output);
    if (!ok) {
        unlink(dest);
        fputs("c100 seed: native build failed\n", stderr);
    }
    rmdir(tmp);
    free(dest);
    free(tmp);
    return ok ? 0 : 2;
}

/* Both tools are trusted. Before publication check that they produced
 * the expected Linux ELF file kinds and a static executable entry. */
static int llvm_file(const char *path, unsigned type) {
    struct stat st;
    if (lstat(path, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0) return 0;
    FILE *f = fopen(path, "rb");
    if (!f) return 0;
    Elf64_Ehdr h;
    int ok = fread(&h, sizeof h, 1, f) == 1 &&
             !memcmp(h.e_ident, ELFMAG, SELFMAG) &&
             h.e_ident[EI_CLASS] == ELFCLASS64 && h.e_ident[EI_DATA] == ELFDATA2LSB &&
             h.e_machine == EM_X86_64 && h.e_type == type;
    if (ok && type == ET_EXEC) {
        int entry = 0;
        ok = !access(path, X_OK) && h.e_phnum <= 128 && h.e_phentsize == sizeof(Elf64_Phdr) &&
             h.e_phoff < (uint64_t)st.st_size && !fseek(f, (long)h.e_phoff, SEEK_SET);
        for (unsigned i = 0; ok && i < h.e_phnum; ++i) {
            Elf64_Phdr p;
            ok = fread(&p, sizeof p, 1, f) == 1 && p.p_type != PT_INTERP && p.p_type != PT_DYNAMIC;
            if (ok && p.p_type == PT_LOAD && (p.p_flags & PF_X) &&
                p.p_offset <= (uint64_t)st.st_size && p.p_filesz <= (uint64_t)st.st_size - p.p_offset &&
                h.e_entry >= p.p_vaddr && h.e_entry - p.p_vaddr < p.p_filesz) entry = 1;
        }
        ok = ok && entry;
    }
    return !fclose(f) && ok;
}

/* The seed supplies the entire IR module, including _start. Feed only
 * that module to llc, then only its object to ld. No driver or sysroot. */
static int compile_llvm(void) {
    char *llc = getenv("C100_LLC"), *ld = getenv("C100_LD");
    if (!llc || !*llc) llc = "llc";
    if (!ld || !*ld) ld = "ld";
    char *base = strdup(output);
    if (!base) fail("out of memory");
    char *slash = strrchr(base, '/');
    if (slash) slash[1] = 0;
    char parent[MAX_PATH], tmp[MAX_PATH], obj[MAX_PATH], exe[MAX_PATH];
    if (!realpath(slash ? base : ".", parent)) fail("invalid output directory");
    free(base);
    if (snprintf(tmp, sizeof tmp, "%s/.c100-llvm-XXXXXX", parent) >= (int)sizeof tmp ||
        strlen(tmp) + sizeof "/module.o" > sizeof obj) fail("output path too long");
    if (!mkdtemp(tmp)) fail(strerror(errno));
    strcat(strcpy(obj, tmp), "/module.o");
    strcat(strcpy(exe, tmp), "/program");
    char *lower[] = {llc, "-filetype=obj", opt[2] == '2' ? "-O=2" : "-O=0",
                     "-mtriple=x86_64-unknown-linux-gnu", "-o", obj, "-", NULL};
    char *linker[] = {ld, "-m", "elf_x86_64", "-static", "-e", "_start",
                      "--fatal-warnings", "--build-id=none", "-o", exe, obj, NULL};
    int ok = seed_cc(lower) && llvm_file(obj, ET_REL) &&
             seed_cc(linker) && llvm_file(exe, ET_EXEC) && !rename(exe, output);
    if (!ok) {
        unlink(exe);
        fputs("c100 seed: LLVM build or publication failed\n", stderr);
    }
    unlink(obj);
    rmdir(tmp);
    if (json) report(ok ? 0 : -1, 0, 0);
    return ok ? 0 : 2;
}

int io_finish(void) {
    if ((lock || mode == WRITE_LOCK) && !lock_complete_ok) lock_failure();
    if (async_name && !has_tasks) return io_error(400, 0, 0);
    if (api && (has_tasks || has_map)) return io_error(600, 0, 0);
    if (has_map && (bridge || adapter)) return io_error(200, 0, 0);
    if (adapter && has_tasks) return io_error(600, 0, 0);
    if (writing_header || (prototypes && (fflush(prototypes) || fseek(prototypes, 0, SEEK_SET))))
        fail("header write failed");
    if (mode == C_HEADER) stream = prototypes;
    if (bridge && (has_tasks || has_float)) return io_error(600, 0, 0);
    if (mode == WRITE_LOCK) publish_lock();
    if (mode == CHECK_ONLY) report(0, 0, 0);
    if (suffix) {
        unsigned char block[16384];
        if (writing_suffix || fseek(suffix, 0, SEEK_SET)) fail("unfinished output");
        size_t n;
        while ((n = fread(block, 1, sizeof block, suffix)) != 0)
            if (fwrite(block, 1, n, stream) != n) fail("write failed");
        if (ferror(suffix) || fclose(suffix)) fail("read failed");
    }
    if (stream && fflush(stream)) fail("write failed");
    if (mode == BUILD || mode == EMIT_C || mode == C_HEADER ||
        mode == EMIT_LLVM || mode == LLVM_BUILD) {
        if (fseek(stream, 0, SEEK_SET)) fail("seek failed");
        if (mode == BUILD) return compile_native();
        if (mode == LLVM_BUILD && api) {
            int result = compile_api(NULL, NULL);
            if (json) report(result ? -1 : 0, 0, 0);
            return result;
        }
        if (mode == LLVM_BUILD) return compile_llvm();
        int c;
        while ((c = getc(stream)) != EOF) if (putchar(c) == EOF) fail("write failed");
        if (ferror(stream)) fail("read failed");
    }
    return fflush(stdout) ? 2 : 0;
}
