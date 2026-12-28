#ifndef C100_ENGINE_H
#define C100_ENGINE_H
#include "syntax.h"

typedef struct { uint64_t value, coverage, path; int trap; Span span; unsigned depth; } Outcome;
Outcome evaluate(Context *, Node *function, const uint64_t *args, uint64_t fuel);
#endif
