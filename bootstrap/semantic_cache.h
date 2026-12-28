#ifndef C100_SEMANTIC_CACHE_H
#define C100_SEMANTIC_CACHE_H
#include "sema.h"

/* Pair modules in order and value declarations by name. Only borrow these
 * pointers during candidate checking, after both symbol tables are complete. */
const Node *semantic_global(const Module *, const char *name);
typedef struct SemanticChanges SemanticChanges;
const Module *semantic_baseline(Context *, SemanticChanges **, bool *ordered);
bool reusable_body(const Node *current, const Node *prior, const SemanticChanges *changes);

/* State of the function's root block. The proof scanner records only
 * absence of mandatory body directives and nested functions. */
enum { BODY_REUSED = 1, BODY_LOANS = 2, BODY_NO_DIRECTIVES = 4 };
#endif
