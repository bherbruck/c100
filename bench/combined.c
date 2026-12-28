#include <stdint.h>
#include <stddef.h>
static int fib(int n){return n<2?n:fib(n-1)+fib(n-2);}
#ifdef __cplusplus
extern "C"
#endif
int run(const uint8_t *d,size_t len,uint8_t *buf,size_t m){
    int total=0;
    switch(d[0]){
    case 1: return fib(d[1]);
    case 2:
        for(size_t i=2;i<m;i++) if(!buf[i]){
            total++;
            for(size_t j=i*i;j<m;j+=i)buf[j]=1;
        }
        break;
    case 3:
        for(size_t i=1;i<m;i++){
            uint8_t key=buf[i]; size_t pos=i;
            while(pos>0 && buf[pos-1]>key){buf[pos]=buf[pos-1];pos--;}
            buf[pos]=key;
        }
        return buf[m/2];
    case 4:
        for(size_t i=0;i<len;i++)total+=d[i];
        break;
    case 5:{
        int n=d[1]*1000;
        for(int k=1;k<=n;k++){
            int a=k,b=n;
            while(b){int r=a%b;a=b;b=r;}
            total+=a;
        }
        break;
    }
    case 6:{
        size_t n=d[1];
        for(size_t i=0;i<n;i++)for(size_t j=0;j<n;j++){
            int dot=0;
            for(size_t t=0;t<n;t++)dot+=d[2+i*n+t]*d[2+t*n+j];
            total+=dot/100;
        }
    }}
    return total;
}
