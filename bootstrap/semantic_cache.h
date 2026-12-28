#ifndef C100_SEMANTIC_CACHE_H
#define C100_SEMANTIC_CACHE_H
#include "sema.h"

/* A non-NULL result pairs prior and current source declarations in order.
 * Only borrow these pointers during candidate checking. */
typedef struct SemanticChanges SemanticChanges;
const Module *semantic_baseline(Context *, SemanticChanges **);
bool reusable_body(const Node *current, const Node *prior, const SemanticChanges *changes);

/* Only the root N_BLOCK of a replayed body carries this checker state. */
enum { BODY_REUSED = 1 };
#endif
