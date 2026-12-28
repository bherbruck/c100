/* Host services for the explicitly selected self-host profile. No scanner,
 * parser, symbol lookup, language checks or code generation live here. */
#define _XOPEN_SOURCE 700
#include "../runtime/host.h"
#include "../runtime/host.h"
#include <errno.h>
#include <spawn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

enum { BUILD, CHECK, TOKENS, EMIT_C };
enum { MAX_BYTES = 2 * 1024 * 1024, MAX_ITEMS = 262144, BANKS = 9 };
static unsigned char data[MAX_BYTES + 1];
static size_t length;
static int cells[BANKS][MAX_ITEMS];
static char *input, *output, *bridge, *opt = "-O0";
static int mode, json;
static FILE *stream;
extern char **environ;

static void fail(const char *msg) {
    fprintf(stderr, "c100 seed: %s\n", msg);
    exit(2);
}

void c100_host_init(int argc, char **argv) {
    if (argc < 3) fail("expected check, build, tokens or emit-c followed by a file");
    if (!strcmp(argv[1], "check")) mode = CHECK;
    else if (!strcmp(argv[1], "tokens")) mode = TOKENS;
    else if (!strcmp(argv[1], "emit-c")) mode = EMIT_C;
    else if (strcmp(argv[1], "build")) fail("unrecognized command");
    input = argv[2];
    for (int i = 3; i < argc; ++i) {
        if (!strcmp(argv[i], "--json") && mode == CHECK) json = 1;
        else if (!strcmp(argv[i], "-o") && mode == BUILD && !output && i + 1 < argc) output = argv[++i];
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
    if (mode == BUILD && (!output || !*output)) fail("build requires -o PATH");
    if (output) {
        struct stat src, dest;
        const char *sources[] = {input, "compiler/seed_rt.h", "runtime/host.h", bridge, NULL};
        if (!stat(output, &dest)) {
            for (size_t i = 0; sources[i]; ++i)
                if (!stat(sources[i], &src) && src.st_ino == dest.st_ino && src.st_dev == dest.st_dev)
                    fail("output would overwrite source");
        }
    }
    FILE *src = fopen(input, "rb");
    if (!src) fail(strerror(errno));
    length = fread(data, 1, sizeof data, src);
    int bad = ferror(src);
    if (fclose(src) || bad) fail("read failed");
    if (length > MAX_BYTES) fail("source exceeds 2 MiB");
    if (mode == BUILD || mode == EMIT_C) {
        stream = tmpfile();
        if (!stream) fail(strerror(errno));
    } else if (mode == TOKENS) stream = stdout;
}

int io_mode(void) { return mode; }
int io_host(void) { return bridge != NULL; }
int io_read(int i) { return i >= 0 && (size_t)i < length ? data[i] : -1; }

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
    if (json) {
        uint64_t revision = UINT64_C(14695981039346656037);
        for (size_t i = 0; i < length; i++)
            revision = (revision ^ data[i]) * UINT64_C(1099511628211);
        revision = (revision ^ UINT64_C(255)) * UINT64_C(1099511628211);
        printf("{\"schema\":1,\"revision\":\"r%016llx\",\"ok\":%s,\"diagnostics\":[",
               (unsigned long long)revision, code ? "false" : "true");
        if (code) {
            printf("{\"code\":\"E%04d\",\"severity\":\"error\",\"file\":\"", code);
            for (const unsigned char *s = (const unsigned char *)input; *s; ++s) {
                if (*s < 32) printf("\\u%04x", *s);
                else {
                    if (*s == '"' || *s == '\\') putchar('\\');
                    putchar(*s);
                }
            }
            printf("\",\"start\":%d,\"end\":%d,\"message\":\"Seed profile error E%04d\"}",
                   start, end, code);
        }
        puts("]}");
    } else if (code) fprintf(stderr, "%s:%d-%d: E%04d\n", input, start, end, code);
}

int io_error(int code, int start, int end) {
    report(code, start, end);
    exit(1);
}

/* stdin is the unpublished translation unit. An absolute temporary output
 * in the destination directory avoids Clang option or response-file parsing. */
static int compile(void) {
    char *cc = getenv("C100_CLANG");
    if (!cc || !*cc) cc = "clang";
    char *parent = strdup(output);
    if (!parent) fail("out of memory");
    char *slash = strrchr(parent, '/');
    if (slash) slash[1] = 0;
    char *dir = realpath(slash ? parent : ".", NULL);
    if (!dir) fail("invalid output directory");
    free(parent);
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
                   "-include", "compiler/seed_rt.h", "-x", "c", "-", "-o", dest,
                   bridge ? "-DC100_HOST" : NULL, bridge, NULL};
    posix_spawn_file_actions_t actions;
    pid_t pid;
    int err = posix_spawn_file_actions_init(&actions);
    if (!err) {
        err = posix_spawn_file_actions_adddup2(&actions, fileno(stream), STDIN_FILENO);
        if (!err) err = posix_spawnp(&pid, cc, &actions, NULL, cmd, environ);
        posix_spawn_file_actions_destroy(&actions);
    }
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
    if (mode == CHECK) report(0, 0, 0);
    if (stream && fflush(stream)) fail("write failed");
    if (mode == BUILD || mode == EMIT_C) {
        if (fseek(stream, 0, SEEK_SET)) fail("seek failed");
        if (mode == BUILD) return compile();
        int c;
        while ((c = getc(stream)) != EOF) putchar(c);
        if (ferror(stream)) fail("read failed");
    }
    return fflush(stdout) ? 2 : 0;
}
