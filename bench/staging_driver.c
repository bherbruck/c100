/* Time a batch of complete ABI calls. Verify every surrounding byte and
 * both slices outside the measured interval. Use disjoint unaligned data. */
#define _POSIX_C_SOURCE 200809L
#include "../runtime/core.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { LIMIT = 131072, CELLS = 2*LIMIT + 4096 };
static uint64_t cells[CELLS+2];
static uint8_t input[LIMIT+2], output[LIMIT+4];

static uint64_t now(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock,&t)) exit(2);
    return (uint64_t)t.tv_sec*1000000000+t.tv_nsec;
}

static unsigned number(const char *text, unsigned max) {
    char *end;
    unsigned long n=strtoul(text,&end,10);
    if (text==end || *end || n>max) exit(2);
    return (unsigned)n;
}

int main(int argc, char **argv) {
    if (argc!=4) return 2;
    unsigned n=number(argv[1],LIMIT), cap=number(argv[2],LIMIT), reps=number(argv[3],1000000);
    if (!reps) return 2;
    for (unsigned i=0; i<n+2; ++i) input[i]=(uint8_t)(i+22);
    memset(output,0x83,cap+4);
    cells[0]=41;
    cells[CELLS+1]=42;
    int32_t result=-1;
    uint64_t wall=0,cpu=0;
    for (unsigned i=0; i<reps+8; ++i) {
        if (i==8) {
            wall=now(CLOCK_MONOTONIC);
            cpu=now(CLOCK_THREAD_CPUTIME_ID);
        }
        if (c100_transform(cells+1,CELLS,input+1,n,output+3,cap,&result)) return 1;
    }
    cpu=now(CLOCK_THREAD_CPUTIME_ID)-cpu;
    wall=now(CLOCK_MONOTONIC)-wall;
    if (result!=(n ? 23 : 0) || cells[0]!=41 || cells[CELLS+1]!=42) return 1;
    for (unsigned i=0; i<n+2; ++i)
        if (input[i]!=(uint8_t)(i+22)) return 1;
    for (unsigned i=0; i<cap+4; ++i)
        if (output[i]!=(i==3 && n && cap ? input[n] : 0x83)) return 1;
    printf("%llu %llu\n",(unsigned long long)wall,(unsigned long long)cpu);
    return 0;
}
