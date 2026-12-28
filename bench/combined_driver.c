#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
static uint8_t data[100000],buf[100000],init[100000];
#ifdef C100
static uint64_t scratch[1000000];
extern int c100_transform(uint64_t*,size_t,const uint8_t*,size_t,uint8_t*,size_t,int32_t*);
static int run(const uint8_t*d,size_t l,uint8_t*b,size_t m){
    int32_t r;int trap=c100_transform(scratch,1000000,d,l,b,m,&r);
    if(trap){fprintf(stderr,"trap %d\n",trap);exit(1);}
    return r;
}
#else
extern int run(const uint8_t*,size_t,uint8_t*,size_t);
#endif
static long ns(void){struct timespec t;clock_gettime(CLOCK_MONOTONIC,&t);return t.tv_sec*1000000000L+t.tv_nsec;}
#ifdef REPORT_THREAD_TIME
static long thread_ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t)) abort();
    return t.tv_sec*1000000000L+t.tv_nsec;
}
#endif
int main(int argc,char**argv){
    int op=atoi(argv[1]),reps=atoi(argv[2]);
    size_t l=op==4||op==0?100000:op==6?2+96*96:2;
    size_t m=op==2?100000:op==3?2048:0;
    uint32_t s=42;
    for(size_t i=0;i<l;i++){s=s*1664525+1013904223;data[i]=s>>24;}
    data[0]=op;data[1]=op==1?28:op==6?96:100;
    if(op==3)for(size_t i=0;i<m;i++){s=s*1664525+1013904223;init[i]=s>>24;}
    int r=0;long sum=0;
#ifdef REPORT_THREAD_TIME
    long cpu=0;
#endif
    for(int k=-3;k<reps;k++){
        memcpy(buf,init,m);
#ifdef REPORT_THREAD_TIME
        long begin=thread_ns();
#endif
        long start=ns();r=run(data,l,buf,m);long stop=ns();
#ifdef REPORT_THREAD_TIME
        long end=thread_ns();
        if(k>=0)cpu+=end-begin;
#endif
        if(k>=0)sum+=stop-start;
    }
#ifdef REPORT_THREAD_TIME
    printf("%d %.3f %.3f\n",r,(double)sum/reps,(double)cpu/reps);
#else
    printf("%d %.3f\n",r,(double)sum/reps);
#endif
    fwrite(buf,1,m,stdout);
}
void rust_eh_personality(void){abort();}
