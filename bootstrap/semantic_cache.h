#ifndef C100_SEMANTIC_CACHE_H
#define C100_SEMANTIC_CACHE_H
#include "sema.h"

/* A non-NULL result pairs prior and current modules and declarations in
 * source order. Only borrow these pointers during candidate checking. */
const Module *semantic_baseline(const Context *ctx);
bool reusable_body(const Node *current, const Node *prior);

/* Only the root N_BLOCK of a replayed body carries this checker state. */
enum { BODY_REUSED = 1 };
#endif
