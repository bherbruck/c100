#ifndef C100_BUILD_CACHE_H
#define C100_BUILD_CACHE_H
#include "driver.h"

typedef struct BuildCache BuildCache;

/* Lookup returns 1 with a private staged executable, 0 for a backend miss
 * or -1 for tool failure. Close the handle on every path, including errors. */
int build_cache_lookup(Context *, BuildCache **, Options *, const char *parent, char **cmd);
bool build_cache_prepare(BuildCache *, bool hit);
void build_cache_close(BuildCache *, bool published);
#endif
