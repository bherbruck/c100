#include "syntax.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

enum { MAX_SPARE = 24*1024*1024, MAX_RETAINED = 64*1024*1024 };
int main(void) {
    ArenaPool pool = {0}, other = {0};
    Context a={.pool=&pool}, b={.pool=&pool};
    unsigned char *marker=arena_alloc(&a,65536);
    memset(marker,0xAB,65536);
    for (int i=0;i<512;++i) memset(arena_alloc(&b,65536),0xF5,65536);
    assert(b.arena_bytes>MAX_SPARE);
    context_free(&b);
    assert(pool.bytes>MAX_SPARE-66000 && pool.bytes<=MAX_SPARE);
    size_t stable=pool.bytes;
    Context big={.pool=&pool};
    unsigned char *p=arena_alloc(&big,3500000);
    assert(!p[0] && !p[3499999]);
    context_free(&big);
    assert(pool.bytes==stable);
    assert(!other.bytes);
    unsigned char blank[65536]={0};
    srand(0xC100);
    for (int round=0;round<96;++round) {
        ArenaPool *cur=(round%5) ? &pool : &other;
        Context c={.pool=cur};
        for (int i=0;i<150;++i) {
            size_t n=(size_t)rand()%sizeof blank;
            p=arena_alloc(&c,n);
            assert(p && !memcmp(p,blank,n));
            memset(p,1+round,n);
        }
        assert(c.arena_bytes>0 && c.arena_bytes<MAX_RETAINED);
        assert(marker[0]==0xAB && marker[65535]==0xAB);
        context_free(&c);
        assert(cur->bytes<=MAX_SPARE && !c.arena && !c.arena_bytes);
        size_t limit=(unsigned)rand()%MAX_SPARE;
        arena_pool_trim(cur,limit);
        assert(cur->bytes<=limit);
    }
    context_free(&a);
    arena_pool_trim(&pool,0);
    arena_pool_trim(&other,0);
    assert(!pool.spare && !pool.bytes && !other.spare && !other.bytes);
    puts("Arena zeroing, isolation, oversize, trim and 24 MiB cap passed");
    return 0;
}
