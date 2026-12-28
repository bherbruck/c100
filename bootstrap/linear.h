#ifndef C100_LINEAR_H
#define C100_LINEAR_H
#include "sema.h"

/* Mathematical expressions for abstract execution. A fresh atom denotes
 * an arbitrary value, never a guess about the result of a computation. */
typedef struct Term Term;
typedef struct Fact Fact;
typedef enum {
    S_VAR, S_NUM, S_BIG, S_ADD, S_SUB, S_MUL, S_DIV, S_REM,
    S_LT, S_LE, S_EQ, S_NOT, S_AND, S_OR
} SymbolOp;
typedef enum { UNKNOWN, PROVED, REFUTED } Verdict;

/* Read-only views of immutable symbolic inputs. Reporting never
 * invokes the solver or changes the representation used for decisions. */
typedef struct {
    SymbolOp op;
    const Term *left, *right;
    const Type *type;
    uint64_t magnitude;
    bool negative;
} TermView;
typedef struct {
    const Term *test;
    bool positive;
    const Fact *next;
} FactView;
TermView inspect_term(const Term *term);
FactView inspect_fact(const Fact *fact);

Term *fresh(Context *c, Type *type);
Term *number(Context *c, uint64_t n);
Term *literal(Context *c, Type *type, uint64_t bits);
Term *minimum(Context *c, Type *type);
Term *combine(Context *c, SymbolOp op, Term *a, Term *b);
Term *fits(Context *c, Type *type, Term *x);
Fact *assume(Context *c, Fact *facts, Term *condition, bool positive);
Verdict decide(Fact *facts, Term *condition);
bool infeasible(Fact *facts);
#endif
