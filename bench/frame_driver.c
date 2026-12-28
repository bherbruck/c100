/* Vary matrix size on the unmodified issue 4 dispatch objects. Time whole
 * batches so the clock does not dominate the smallest cases. */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static uint8_t data[2+128*128];

#ifdef C100
#include "../runtime/core.h"
static uint64_t scratch[65536];
static int square(size_t length) {
    int32_t result;
    int code=c100_transform(scratch,65536,data,length,NULL,0,&result);
    if (code) {
        fprintf(stderr,"unexpected trap %d\n",code);
        exit(1);
    }
    return result;
}
#else
extern int run(const uint8_t *,size_t,uint8_t *,size_t);
static int square(size_t length) {
    return run(data,length,NULL,0);
}
#endif

static uint64_t now(clockid_t clock) {
    struct timespec t;
    if (clock_gettime(clock,&t)) exit(2);
    return (uint64_t)t.tv_sec*1000000000+t.tv_nsec;
}

static unsigned number(const char *s, unsigned max) {
    char *end;
    unsigned long n=strtoul(s,&end,10);
    if (s==end || *end || n>max) exit(2);
    return (unsigned)n;
}

int main(int argc,char **argv) {
    if (argc!=4) return 2;
    unsigned n=number(argv[1],128), reps=number(argv[2],100000);
    int expected=(int)number(argv[3],INT32_MAX);
    if (!reps) return 2;
    size_t length=2+n*n;
    uint32_t seed=42;
    for (size_t i=0;i<length;++i) {
        seed=seed*1664525u+1013904223u;
        data[i]=(uint8_t)(seed>>24);
    }
    data[0]=6;
    data[1]=(uint8_t)n;
#ifdef C100
    memset(scratch,0xa5,sizeof scratch);
#endif
    for (int i=0;i<3;++i) if (square(length)!=expected) return 1;
    uint64_t cpu=now(CLOCK_THREAD_CPUTIME_ID);
    uint64_t begin=now(CLOCK_MONOTONIC);
    for (unsigned i=0;i<reps;++i) if (square(length)!=expected) return 1;
    uint64_t elapsed=now(CLOCK_MONOTONIC)-begin;
    cpu=now(CLOCK_THREAD_CPUTIME_ID)-cpu;
    printf("%.6f %.6f\n",(double)elapsed/reps,(double)cpu/reps);
    return 0;
}
