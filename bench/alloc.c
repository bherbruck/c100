/* C17 and C++20, with the same page sizes and growth policy as C100. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef __cplusplus
#include <new>
#endif

typedef struct {
    size_t values[64], digest, allocations, releases, bytes, peak;
} Output;
typedef struct { size_t key, value; } Pair;

static void charge(Output *out, size_t words, size_t previous) {
    ++out->allocations;
    out->bytes += 8*words;
    if (out->peak < 8*(previous+words)) out->peak = 8*(previous+words);
}

static void churn(Output *out, size_t seed, size_t count) {
    size_t previous = seed;
    for (size_t i = 0; i < count; ++i) {
        {
            Pair left = {seed + i*13, previous};
            charge(out, 2, 0);
            Pair right = {left.key, left.value * 33};
            charge(out, 2, 2);
            previous = (right.value + right.key) % 251;
            out->values[i] = previous;
        }
        out->releases += 2;
    }
}

static void release(Output *out, size_t *p) {
#ifdef __cplusplus
    delete[] p;
#else
    free(p);
#endif
    ++out->releases;
}

static void collect(Output *out, size_t seed, size_t count) {
    size_t *page = NULL;
    size_t capacity = 0;
    for (size_t i = 0; i < count; ++i) {
        if (i == capacity) {
            size_t next = capacity ? capacity*2 : 4;
#ifdef __cplusplus
            size_t *p = new (std::nothrow) size_t[next]();
#else
            size_t *p = calloc(next, sizeof *p);
#endif
            if (!p) abort();
            charge(out, next, capacity);
            if (capacity) {
                memcpy(p, page, capacity*sizeof *p);
                release(out, page);
            }
            page = p;
            capacity = next;
        }
        size_t previous = i ? page[i-1] : seed;
        page[i] = (previous*33 + seed + i*13) % 251;
    }
    memcpy(out->values, page, count*sizeof *page);
    release(out, page);
}

static void run_batch(Output *out, unsigned op, size_t rounds, size_t seed) {
    out->digest = out->allocations = out->releases = out->bytes = out->peak = 0;
    for (size_t round = 0; round < rounds; ++round) {
        size_t count = 1 + seed % 64;
        if (op == 1) churn(out, seed, count);
        else collect(out, seed, count);
        for (size_t i = 0; i < count; ++i)
            out->digest = (out->digest*31 + out->values[i] + i) % 65521;
        if (round+1 == rounds)
            for (size_t i = count; i < 64; ++i) out->values[i] = 255;
        seed = (seed + out->digest + 17) % 256;
    }
}

int main(void) {
    Output out;
    for (;;) {
        int op = getchar();
        if (op == EOF) return ferror(stdin) ? 3 : 0;
        if (op != 1 && op != 2) return 2;
        int seed = getchar(), lo = getchar(), hi = getchar();
        if (hi == EOF || lo == EOF || seed == EOF) return 3;
        unsigned rounds = (unsigned)lo + 256u*(unsigned)hi;
        if (!rounds) return 2;
        run_batch(&out, (unsigned)op, rounds, (unsigned)seed);
        size_t fields[5] = {out.digest, out.allocations, out.releases, out.bytes, out.peak};
        for (size_t i = 0; i < 84; ++i) {
            int byte = getchar();
            if (byte == EOF) return 3;
            size_t expected = i < 64 ? out.values[i] : (fields[(i-64)/4] >> (8*(i%4))) & 255;
            if ((size_t)byte != expected) return 4;
        }
    }
}
