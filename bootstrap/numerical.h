#ifndef C100_NUMERICAL_H
#define C100_NUMERICAL_H
#include "driver.h"

/* The proof-only syntax is contextual. Every recognized clause becomes
 * a mandatory goal during elaboration, before any comparison or lowering. */
bool numerical_clause(Context *, Node *fn, Node *clause, Type *boolean, Type *u64);
bool numerical_check(Context *, long timeout_ms);

typedef struct {
    unsigned width;
    uint64_t numerator, denominator;
} ProductGoal;

bool numerical_product(Node *, ProductGoal *);
bool numerical_current(const Context *);
struct stat;
bool proof_input(const struct stat *, const Options *);
int numerical_replay(const Context *, const ProductGoal *, unsigned steps[][4], bool generate);
bool numerical_increment(Node *);
int numerical_counterexample(Context *, Node *, bool json);
#endif
