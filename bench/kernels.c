/* Same fixed inputs and algorithms as kernels.c100. This comparison gives
 * optimized C direct access to caller buffers, with no C100 scratch costs. */
#include <stddef.h>
#include <stdint.h>

static int fib(int n) {
    if (n < 2) return n;
    return fib(n - 1) + fib(n - 2);
}

int reference(const uint8_t *input, size_t count, uint8_t *out, size_t size) {
    if (!count) return -1;
    switch (input[0]) {
    case 0:
        if (count == 2) return fib(input[1]);
        break;
    case 1: {
        if (size != 100000) break;
        for (size_t i=2; i<size; ++i) out[i] = 1;
        out[0] = out[1] = 0;
        for (size_t i=2; i*i<size; ++i)
            if (out[i]) for (size_t j=i*i; j<size; j+=i) out[j] = 0;
        int primes = 0;
        for (size_t i=0; i<size; ++i) primes += out[i];
        return primes;
    }
    case 2:
        if (size != 2048) break;
        for (size_t i=1; i<size; ++i) {
            uint8_t key = out[i];
            size_t j = i;
            while (j && out[j-1] > key) { out[j] = out[j-1]; --j; }
            out[j] = key;
        }
        return out[size/2];
    case 3: {
        if (count != 100001) break;
        int total = 0;
        for (size_t i=1; i<count; ++i) total += input[i];
        return total;
    }
    case 4: {
        unsigned total = 0;
        for (unsigned i=1; i<=100000; ++i) {
            unsigned a=100000, b=i;
            while (b) { unsigned r=a%b; a=b; b=r; }
            total += a;
        }
        return (int)total;
    }
    case 5: {
        if (count != 9217) break;
        const uint8_t *m = input+1;
        unsigned total = 0;
        for (size_t i=0; i<96; ++i) for (size_t j=0; j<96; ++j) {
            unsigned dot = 0;
            for (size_t k=0; k<96; ++k) dot += m[96*i+k]*m[96*k+j];
            total += dot % 65536;
        }
        return (int)total;
    }
    }
    return -1;
}
