/* Host services for the explicitly selected self-host profile. No scanner,
 * parser, symbol lookup, language checks or code generation live here. */
#define _XOPEN_SOURCE 700
#include "../runtime/host.h"
#include "lock_stream.h"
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

enum { BUILD, CHECK_ONLY, TOKENS, EMIT_C, WRITE_LOCK };
enum { MAX_BYTES = 2 * 1024 * 1024, MAX_ITEMS = 262144, BANKS = 12,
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
static unsigned char data[MAX_BYTES + MAX_SOURCES + 1];
static int cells[BANKS][MAX_ITEMS];
static char *input, *output, *bridge, *opt = "-O0";
static int mode, json, print_result;
static FILE *stream;
static LockStream pin;
static int lock_started, lock_complete_ok;
extern char **environ;

static void fail(const char *msg) {
    fprintf(stderr, "c100 seed: %s\n", msg);
    exit(2);
}

void c100_host_init(int argc, char **argv) {
    if (argc < 3) fail("expected check, build, lock, tokens or emit-c followed by a file");
    if (!strcmp(argv[1], "check")) mode = CHECK_ONLY;
    else if (!strcmp(argv[1], "lock")) mode = WRITE_LOCK;
    else if (!strcmp(argv[1], "tokens")) mode = TOKENS;
    else if (!strcmp(argv[1], "emit-c")) mode = EMIT_C;
    else if (strcmp(argv[1], "build")) fail("unrecognized command");
    input = argv[2];
    for (int i = 3; i < argc; ++i) {
        if (!strcmp(argv[i], "--root") && i + 1 < argc && !root && *argv[i+1]) root = argv[++i];
        else if (!strcmp(argv[i], "--json") && mode == CHECK_ONLY) json = 1;
        else if (!strcmp(argv[i], "--print-result") && !print_result && mode == BUILD) print_result = 1;
        else if (!strcmp(argv[i], "--locked") && !lock && mode != TOKENS && mode != WRITE_LOCK &&
                 i + 1 < argc && *argv[i+1]) lock = argv[++i];
        else if (!strcmp(argv[i], "-o") && (mode == BUILD || mode == WRITE_LOCK) &&
                 !output && i + 1 < argc) output = argv[++i];
        else if (!strcmp(argv[i], "--host") && i + 1 < argc && !bridge && mode != TOKENS) {
            bridge = argv[++i];
            if (strcmp(bridge, "bootstrap/host.c")) fail("expected --host bootstrap/host.c");
        } else if (!strcmp(argv[i], "--opt") && i + 1 < argc && mode == BUILD) {
            ++i;
            if (!strcmp(argv[i], "2")) opt = "-O2";
            else if (!strcmp(argv[i], "0")) opt = "-O0";
            else fail("expected --opt 0 or --opt 2");
        } else fail("invalid option");
    }
    if (bridge && (print_result || lock || mode == WRITE_LOCK)) fail("invalid host options");
    if (mode == WRITE_LOCK && (!output || !*output)) fail("lock requires -o PATH");
    if (mode == BUILD && (!output || !*output)) fail("build requires -o PATH");
    /* Linux /proc resolves the running image, including symlink launches.
     * Bootstrap's explicit host build runs from the trusted checkout while
     * assembling temporary stages outside the final installation layout. */
    ssize_t n = readlink("/proc/self/exe", install, sizeof install);
    if (n < 0 || n >= (ssize_t)sizeof install) fail("cannot locate executable");
    install[n] = 0;
    char *last = strrchr(install, '/');
    if (!last || (size_t)(last-install)+4 > sizeof install) fail("invalid installation path");
    strcpy(last, "/..");
    if (output) {
        if (snprintf(header, sizeof header, "%s/compiler/seed_rt.h", bridge ? "." : install)
            >= (int)sizeof header) fail("installation path too long");
        struct stat src, dest;
        const char *sources[] = {input, header, "runtime/host.h", bridge ? bridge : lock,
                                 bridge ? "bootstrap/lock_stream.h" : NULL, NULL};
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
    if (length > MAX_BYTES) fail("source exceeds 2 MiB");
    files[count++] = (SeedSource){input, 0, length, meta.st_dev, meta.st_ino};
    if (mode == BUILD || mode == EMIT_C) {
        stream = tmpfile();
        if (!stream) fail(strerror(errno));
    } else if (mode == TOKENS) stream = stdout;
}

int io_mode(void) { return mode; }
int io_host(void) { return bridge != NULL; }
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
    size_t base = length + 1, remaining = MAX_BYTES - (base - count);
    size_t size = fread(data + base, 1, remaining + 1, src);
    int bad = ferror(src);
    if (fclose(src) || bad || size > remaining) {
        free(display);
        fail(size > remaining ? "combined sources exceed 2 MiB" : "import read failed");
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
    if (stream && fputc(ch, stream) == EOF) fail("write failed");
    return 0;
}

int io_number(int value) {
    if (stream && fprintf(stream, "%d", value) < 0) fail("write failed");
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

/* stdin is the unpublished translation unit. An absolute temporary output
 * in the destination directory avoids Clang option or response-file parsing. */
static int compile_native(void) {
    char *cc = getenv("C100_CLANG");
    if (!cc || !*cc) cc = "clang";
    /* Clang turns -include into a quoted directive. Pass a pinned descriptor
     * so quotes or line breaks in the installation path never enter C text.
     * The bootstrap bridge instead uses a fixed checkout-relative name
     * because its header includes ../runtime/host.h. */
    int include_fd = -1;
    if (!bridge) {
        char relative[] = "compiler/seed_rt.h";
        struct stat meta;
        int fd = open_input(relative, 1, 0);
        if (fd < 0 || fstat(fd, &meta) || !S_ISREG(meta.st_mode))
            fail("missing installed compiler/seed_rt.h");
        include_fd = fcntl(fd, F_DUPFD, 3);
        close(fd);
        if (include_fd < 0) fail("cannot pass installed compiler header");
        snprintf(header, sizeof header, "/proc/self/fd/%d", include_fd);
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
    char *dest = malloc(capacity);
    if (!dest) {
        rmdir(tmp);
        fail("out of memory");
    }
    snprintf(dest, capacity, "%s/program", tmp);
    char *cmd[] = {cc, "-std=c99", "-D_XOPEN_SOURCE=700", opt, "-Wl,--build-id=none",
                   "-include", header, "-x", "c", "-", "-o", dest,
                   bridge ? "-DC100_HOST" : print_result ? "-DC100_TEST_RESULT" : NULL, bridge, NULL};
    posix_spawn_file_actions_t actions;
    pid_t pid;
    int err = posix_spawn_file_actions_init(&actions);
    if (!err) {
        err = posix_spawn_file_actions_adddup2(&actions, fileno(stream), STDIN_FILENO);
        if (!err) err = posix_spawnp(&pid, cc, &actions, NULL, cmd, environ);
        posix_spawn_file_actions_destroy(&actions);
    }
    if (include_fd >= 0) close(include_fd);
    if (err) fprintf(stderr, "%s: %s\n", cc, strerror(err));
    int status = 0;
    pid_t done = -1;
    if (!err) do done = waitpid(pid, &status, 0); while (done < 0 && errno == EINTR);
    struct stat st;
    int ok = done > 0 && WIFEXITED(status) && !WEXITSTATUS(status) &&
             !lstat(dest, &st) && S_ISREG(st.st_mode) && st.st_size > 0 &&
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

int io_finish(void) {
    if ((lock || mode == WRITE_LOCK) && !lock_complete_ok) lock_failure();
    if (mode == WRITE_LOCK) publish_lock();
    if (mode == CHECK_ONLY) report(0, 0, 0);
    if (stream && fflush(stream)) fail("write failed");
    if (mode == BUILD || mode == EMIT_C) {
        if (fseek(stream, 0, SEEK_SET)) fail("seek failed");
        if (mode == BUILD) return compile_native();
        int c;
        while ((c = getc(stream)) != EOF) putchar(c);
        if (ferror(stream)) fail("read failed");
    }
    return fflush(stdout) ? 2 : 0;
}
