#include "linear.h"
#include <limits.h>
#include <string.h>

/* Exact signed magnitude covers every source integer, including u64.
 * If an intermediate cannot be represented we discard that derivation.
 * No overflow, saturation or wraparound can establish a theorem. */
typedef struct { uint64_t n; int sign; } Z;
static const Z invalid = {0, 0}, zero = {0, 1}, one = {1, 1};
static Z pos(uint64_t n) { return (Z){n, 1}; }
static Z neg(Z a) { return (Z){a.n, a.n ? -a.sign : a.sign}; }
static bool smaller(Z a, Z b) {
    return a.sign != b.sign ? a.sign < b.sign : (a.sign > 0 ? a.n < b.n : a.n > b.n);
}
static Z add(Z a, Z b) {
    if (!a.sign || !b.sign) return invalid;
    if (a.sign == b.sign) {
        if (a.n > UINT64_MAX - b.n) return invalid;
        return (Z){a.n + b.n, a.sign};
    }
    if (a.n == b.n) return zero;
    return a.n > b.n ? (Z){a.n - b.n, a.sign} : (Z){b.n - a.n, b.sign};
}
static Z mul(Z a, Z b) {
    if (!a.sign || !b.sign || (a.n && b.n > UINT64_MAX / a.n)) return invalid;
    return a.n && b.n ? (Z){a.n * b.n, a.sign * b.sign} : zero;
}
static Z bound(const Type *t, bool upper) {
    /* The symbolic value of a slice is its length in elements (usize). */
    if (t && t->kind == TY_SLICE) return upper ? pos(UINT64_MAX) : zero;
    if (!t || !t->bits || t->bits > 64) return invalid;
    if (!upper) return t->is_signed ? neg(pos(UINT64_C(1) << (t->bits - 1))) : zero;
    return pos(UINT64_MAX >> (64 - t->bits + (t->is_signed ? 1 : 0)));
}

struct Term {
    SymbolOp op;
    bool range_bound; /* Component of a compiler-generated fits predicate. */
    Term *a, *b;
    Type *type;
    Z z;
};
struct Fact {
    Term *test;
    bool positive;
    Fact *next;
};

TermView inspect_term(const Term *t) {
    return (TermView){t->op,t->a,t->b,t->type,t->z.n,t->z.sign<0};
}
FactView inspect_fact(const Fact *f) {
    return (FactView){f->test,f->positive,f->next};
}

Term *fresh(Context *c, Type *t) {
    Term *x = arena_alloc(c, sizeof *x);
    x->op = S_VAR;
    x->range_bound = false;
    x->type = t;
    return x;
}
static Term *constant(Context *c, Z z) {
    Term *x = fresh(c, NULL);
    x->op = z.sign ? S_NUM : S_BIG;
    x->z = z;
    return x;
}
Term *number(Context *c, uint64_t n) { return constant(c, pos(n)); }
Term *minimum(Context *c, Type *t) { return constant(c, bound(t, false)); }
Term *literal(Context *c, Type *t, uint64_t bits) {
    if (!t || !t->bits || t->bits > 64) return fresh(c, t);
    uint64_t mask = UINT64_MAX >> (64 - t->bits);
    bits &= mask;
    if (t->is_signed && bits > (mask >> 1))
        return constant(c, neg(pos((mask ^ bits) + 1)));
    return number(c, bits);
}
Term *combine(Context *c, SymbolOp op, Term *a, Term *b) {
    if (op == S_NOT && a->op == S_NUM) return number(c, !a->z.n);
    if (a->op == S_NUM && b && b->op == S_NUM) {
        Z l = a->z, r = b->z;
        bool eq = l.n == r.n && l.sign == r.sign;
        bool lt = smaller(l,r);
        switch (op) {
        case S_ADD: return constant(c, add(l, r));
        case S_SUB: return constant(c, add(l, neg(r)));
        case S_MUL: return constant(c, mul(l, r));
        case S_DIV: case S_REM:
            if (r.n) {
                uint64_t n = op == S_DIV ? l.n / r.n : l.n % r.n;
                int sign = op == S_DIV ? l.sign * r.sign : l.sign;
                return constant(c, (Z){n, n ? sign : 1});
            }
            break;
        case S_LT: return number(c, lt);
        case S_LE: return number(c, lt || eq);
        case S_EQ: return number(c, eq);
        case S_AND: return number(c, l.n && r.n);
        case S_OR: return number(c, l.n || r.n);
        default: break;
        }
    }
    Term *x = fresh(c, NULL);
    x->op = op;
    x->a = a;
    x->b = b;
    return x;
}
Term *fits(Context *c, Type *t, Term *x) {
    if (x->op == S_BIG) return number(c, 0);
    Term *lo = combine(c, S_LE, minimum(c, t), x);
    Term *hi = combine(c, S_LE, x, constant(c, bound(t, true)));
    if (lo->op == S_LE && hi->op == S_LE && lo->a->op == S_NUM && hi->b->op == S_NUM)
        lo->range_bound = hi->range_bound = true;
    return combine(c, S_AND, lo, hi);
}

Fact *assume(Context *c, Fact *facts, Term *test, bool positive) {
    Fact *f = arena_alloc(c, sizeof *f);
    *f = (Fact){test, positive, facts};
    return f;
}

/* Each row means sum(coeff[i] * value[i]) + k <= 0. Combine rows
 * with opposite coefficients to cancel a variable. Unlike a full linear
 * solver this only tries equal magnitudes and bounded width/depth.
 * Missing facts make the outcome unknown, never stronger. */
enum { WIDTH = 10, ROWS = 80, COEFF_LIMIT = 16000, VISITS = 256 };
typedef struct {
    Z k;
    Term *value[WIDTH];
    int coeff[WIDTH], count;
    bool strict;
} Row;
typedef struct {
    Row rows[ROWS];
    int n;
    bool inconsistent;
} System;

static int index_of(const Row *r, const Term *x) {
    for (int i = 0; i < r->count; i++) if (r->value[i] == x) return i;
    return -1;
}
static bool term(Row *r, Term *x, int k) {
    int i = index_of(r, x);
    if (i < 0) {
        if (r->count == WIDTH) return false;
        i = r->count++;
        r->value[i] = x;
        r->coeff[i] = 0;
    }
    k += r->coeff[i];
    if (k > COEFF_LIMIT || k < -COEFF_LIMIT) return false;
    if (k) r->coeff[i] = k;
    else {
        int last = --r->count;
        r->coeff[i] = r->coeff[last];
        r->value[i] = r->value[last];
    }
    return true;
}
static bool expand(Row *r, Term *x, int k, int *budget) {
    if (--*budget < 0) return false;
    if (x->op == S_NUM) {
        Z z = k < 0 ? neg(pos((uint64_t)-k)) : pos((uint64_t)k);
        r->k = add(r->k, mul(x->z, z));
        return r->k.sign != 0;
    }
    if (x->op == S_ADD || x->op == S_SUB)
        return expand(r, x->a, k, budget) &&
               expand(r, x->b, x->op == S_ADD ? k : -k, budget);
    if (x->op == S_MUL && (x->a->op == S_NUM || x->b->op == S_NUM)) {
        Term *f = x->a->op == S_NUM ? x->a : x->b;
        if (!f->z.n) return true;
        if (f->z.n <= (uint64_t)COEFF_LIMIT / (uint64_t)(k < 0 ? -k : k))
            return expand(r, f == x->a ? x->b : x->a, k * (int)f->z.n * f->z.sign, budget);
    }
    return term(r, x, k);
}
static void insert(System *s, const Row *r) {
    if (!r->k.sign) return;
    if (!r->count) {
        if (r->k.sign == 1 && (r->k.n || r->strict)) s->inconsistent = true;
        return;
    }
    if (s->n == ROWS) return;
    /* Keep only distinct constraints. */
    for (int i = 0; i < s->n; i++) {
        Row *p = &s->rows[i];
        if (p->count != r->count || p->strict != r->strict ||
            p->k.n != r->k.n || p->k.sign != r->k.sign) continue;
        int j;
        for (j = 0; j < p->count; j++) {
            int at = index_of(r, p->value[j]);
            if (at < 0 || r->coeff[at] != p->coeff[j]) break;
        }
        if (j == p->count) return;
    }
    s->rows[s->n++] = *r;
}
static void constrain(System *s, Term *a, Term *b, bool strict) {
    Row r = {.k = zero};
    int budget = VISITS;
    if (!expand(&r, a, 1, &budget) || !expand(&r, b, -1, &budget)) return;
    /* For integers k < 0 means k + 1 <= 0. Keep strictness separately
     * when that translation would exceed the supported magnitude. */
    if (strict) {
        Z adjusted = add(r.k, one);
        if (adjusted.sign) r.k = adjusted;
        else r.strict = true;
    }
    insert(s, &r);
}
static void import_fact(System *s, Term *x, bool positive, int *budget) {
    if (--*budget < 0 || s->inconsistent || s->n == ROWS) return;
    if (x->op == S_NOT) import_fact(s, x->a, !positive, budget);
    else if ((positive && x->op == S_AND) || (!positive && x->op == S_OR)) {
        import_fact(s, x->a, positive, budget);
        import_fact(s, x->b, positive, budget);
    } else if (x->op == S_NUM) {
        if ((x->z.n != 0) != positive) s->inconsistent = true;
    } else if (x->op == S_LT || x->op == S_LE) {
        if (positive) constrain(s, x->a, x->b, x->op == S_LT);
        else constrain(s, x->b, x->a, x->op == S_LE);
    } else if (positive && x->op == S_EQ) {
        constrain(s, x->a, x->b, false);
        constrain(s, x->b, x->a, false);
    } else if (x->op == S_EQ) {
        /* Excluding an endpoint leaves a single interval. Interior
         * disequalities still need two cases and supply no linear row. */
        Term *v = x->a->op == S_VAR ? x->a : x->b;
        Term *k = v == x->a ? x->b : x->a;
        if (v->op != S_VAR || !v->type || v->type->kind != TY_INT || k->op != S_NUM)
            return;
        Z lo = bound(v->type, false), hi = bound(v->type, true);
        if (lo.sign == k->z.sign && lo.n == k->z.n) constrain(s, k, v, true);
        if (hi.sign == k->z.sign && hi.n == k->z.n) constrain(s, v, k, true);
    } else if (x->op == S_VAR) {
        Row r = {.k = positive ? one : zero};
        term(&r, x, positive ? -1 : 1);
        insert(s, &r);
    }
}
static void eliminate(System *s) {
    int initial = s->n;
    for (int i = 0; i < initial && s->n < ROWS; i++) {
        Row *r = &s->rows[i];
        for (int j = 0; j < r->count; j++) {
            Term *v = r->value[j];
            if (v->op != S_VAR || !v->type) continue;
            Row lo = {.k = bound(v->type, false)}, hi = {.k = neg(bound(v->type, true))};
            term(&lo, v, -1);
            term(&hi, v, 1);
            insert(s, &lo);
            insert(s, &hi);
        }
    }
    for (int i = 0; i < s->n && !s->inconsistent; i++) {
        Row *a = &s->rows[i];
        for (int j = 0; j < i; j++) {
            Row *b = &s->rows[j];
            int k;
            for (k = 0; k < a->count; k++) {
                int l = index_of(b, a->value[k]);
                if (l >= 0 && a->coeff[k] == -b->coeff[l]) break;
            }
            if (k == a->count) continue;
            Row sum = *a;
            sum.k = add(sum.k, b->k);
            sum.strict |= b->strict;
            for (k = 0; k < b->count; k++)
                if (!term(&sum, b->value[k], b->coeff[k])) break;
            if (k == b->count) insert(s, &sum);
        }
    }
}
/* Show a <= b (or a < b) by contradicting its negation. */
static bool contradict(Fact *facts, Term *a, Term *b, bool strict) {
    System s;
    s.n = 0;
    s.inconsistent = false;
    int budget = VISITS;
    if (a) constrain(&s, b, a, !strict);
    for (Fact *f = facts; f && budget > 0 && !s.inconsistent; f = f->next)
        import_fact(&s, f->test, f->positive, &budget);
    if (!s.inconsistent) eliminate(&s);
    return s.inconsistent;
}
bool infeasible(Fact *facts) { return contradict(facts, NULL, NULL, false); }

static Verdict invert(Verdict v) {
    return v == PROVED ? REFUTED : v == REFUTED ? PROVED : UNKNOWN;
}
static bool same(Term *a, Term *b, int *budget) {
    if (a == b) return true;
    if (!a || !b || --*budget < 0 || a->op != b->op) return false;
    if (a->op == S_VAR || a->op == S_BIG) return false;
    if (a->op == S_NUM) return a->z.sign == b->z.sign && a->z.n == b->z.n;
    return same(a->a, b->a, budget) && same(a->b, b->b, budget);
}
/* Disequalities cannot generally be converted into a single linear row.
 * Keep them available through dominating conjunctions and negations. */
static Verdict known(Term *premise, bool positive, Term *want, int *budget) {
    if (--*budget < 0) return UNKNOWN;
    if (same(premise, want, budget)) return positive ? PROVED : REFUTED;
    if (premise->op == S_NOT) return known(premise->a, !positive, want, budget);
    if ((positive && premise->op == S_AND) || (!positive && premise->op == S_OR)) {
        Verdict left = known(premise->a, positive, want, budget);
        return left != UNKNOWN ? left : known(premise->b, positive, want, budget);
    }
    if (premise->op == S_EQ && want->op == S_EQ &&
        same(premise->a, want->b, budget) && same(premise->b, want->a, budget))
        return positive ? PROVED : REFUTED;
    return UNKNOWN;
}

/* Only use facts selected on the continuing path. For i < end, a
 * direct bound on end may narrow i. Do not chase a second link, read
 * a different variable version, or split a positive disjunction.
 * Empty intersections give no bound. */
typedef struct { Z lo, hi; } Interval;
static Interval variable_interval(Term *v, Fact *facts, bool link, int *budget);
static void narrow(Interval *range, Term *v, Term *test, bool positive,
                   Fact *facts, bool link, int *budget) {
    if (--*budget < 0) return;
    if (test->op == S_NOT) {
        narrow(range, v, test->a, !positive, facts, link, budget);
        return;
    }
    if ((positive && test->op == S_AND) || (!positive && test->op == S_OR)) {
        narrow(range, v, test->a, positive, facts, link, budget);
        narrow(range, v, test->b, positive, facts, link, budget);
        return;
    }
    bool eq = positive && test->op == S_EQ;
    if (!eq && test->op != S_LT && test->op != S_LE) return;
    Term *a = positive ? test->a : test->b, *b = positive ? test->b : test->a;
    if ((a != v && b != v) || a == b) return;
    Term *other = a == v ? b : a;
    Interval cap;
    if (other->op == S_NUM) cap = (Interval){other->z, other->z};
    else if (link && other->op == S_VAR && other->type && other->type->kind == TY_INT)
        cap = variable_interval(other, facts, false, budget);
    else return;
    bool strict = positive ? test->op == S_LT : test->op == S_LE;
    Z lo = strict ? add(cap.lo, one) : cap.lo;
    Z hi = strict ? add(cap.hi, neg(one)) : cap.hi;
    if ((eq || b == v) && lo.sign && smaller(range->lo, lo)) range->lo = lo;
    if ((eq || a == v) && hi.sign && smaller(hi, range->hi)) range->hi = hi;
}
static Interval variable_interval(Term *v, Fact *facts, bool link, int *budget) {
    Interval r = {bound(v->type, false), bound(v->type, true)};
    if (!r.lo.sign || !r.hi.sign) return (Interval){invalid,invalid};
    for (Fact *f = facts; f && *budget > 0; f = f->next)
        narrow(&r, v, f->test, f->positive, facts, link, budget);
    return smaller(r.hi, r.lo) ? (Interval){invalid,invalid} : r;
}

/* Endpoint arithmetic can prove bounds when the linear eliminator would
 * have to scale a row by a large coefficient (e.g. packing four bytes).
 * The first query uses only declared ranges. A retry for a generated
 * range check may also intersect selected facts. When the budget runs
 * out ignore unseen facts and reject unfinished arithmetic. */
static Z endpoint(Term *x, bool upper, int *budget, Fact *facts) {
    if (--*budget < 0) return invalid;
    switch (x->op) {
    case S_NUM: return x->z;
    case S_VAR:
        if (facts && x->type && x->type->kind == TY_INT) {
            Interval v = variable_interval(x, facts, true, budget);
            return upper ? v.hi : v.lo;
        }
        return bound(x->type,upper);
    case S_ADD: case S_SUB: {
        Z a = endpoint(x->a,upper,budget,facts);
        Z b = endpoint(x->b,x->op == S_SUB ? !upper : upper,budget,facts);
        return add(a,x->op == S_SUB ? neg(b) : b);
    }
    case S_MUL:
        if (x->a->op == S_NUM || x->b->op == S_NUM) {
            Term *f = x->a->op == S_NUM ? x->a : x->b;
            Term *v = f == x->a ? x->b : x->a;
            return mul(f->z,endpoint(v,f->z.sign > 0 ? upper : !upper,budget,facts));
        }
        /* A bilinear product takes its extrema at rectangle corners.
         * Both dimensions can refer to the same value. Treating them as
         * independent only widens the enclosure. */
        {
            Z a[2], b[2], best = invalid;
            for (int i=0; i<2; ++i) {
                a[i] = endpoint(x->a,i!=0,budget,facts);
                b[i] = endpoint(x->b,i!=0,budget,facts);
            }
            for (int i=0; i<2; ++i) for (int j=0; j<2; ++j) {
                Z product = mul(a[i],b[j]);
                if (!product.sign) return invalid;
                if (!best.sign || (upper ? smaller(best,product) : smaller(product,best)))
                    best = product;
            }
            return best;
        }
    case S_DIV: case S_REM: {
        /* Zero divisors and MIN/-1 have their own mandatory obligations.
         * Truncation toward zero is monotone for a positive divisor.
         * A negative divisor reverses the quotient order, but leaves
         * the sign of the remainder determined by the dividend. */
        if (x->b->op != S_NUM || !x->b->z.n) return invalid;
        Z d = x->b->z;
        Z a = endpoint(x->a,x->op==S_DIV && d.sign<0 ? !upper : upper,budget,facts);
        /* A defined remainder has magnitude below |d| even if its
         * dividend has no usable bound (e.g. an opaque quotient). */
        if (!a.sign && facts && x->op == S_REM)
            return upper ? pos(d.n-1) : neg(pos(d.n-1));
        if (!a.sign) return invalid;
        if (x->op == S_DIV) {
            uint64_t q = a.n / d.n;
            return q ? (Z){q,a.sign*d.sign} : zero;
        }
        if (upper ? a.sign<0 : a.sign>0) return zero;
        Z limit = pos(a.n < d.n ? a.n : d.n-1);
        return upper ? limit : neg(limit);
    }
    default: return invalid;
    }
}

/* A checked unsigned conversion establishes zero as a lower bound
 * on its exact integer operand. This suffices for the lower half of
 * an unsigned product guard even when coefficients exceed the row
 * budget. The product's upper limit remains a separate query. */
static bool nonnegative_factor(Fact *facts, Term *v) {
    if (v->op == S_NUM) return v->z.sign > 0;
    if (v->op != S_VAR || !v->type || v->type->kind != TY_INT) return false;
    if (!v->type->is_signed) return true;
    int remaining = 32;
    for (Fact *f = facts; f && remaining-- > 0; f = f->next) {
        Term *test = f->test;
        if (!f->positive || test->op != S_AND) continue;
        Term *lo = test->a;
        if (lo->range_bound && lo->b == v && !lo->a->z.n) return true;
    }
    return false;
}

/* After a checked v, the bound on v+d can be tighter than bound(v)+d.
 * For a row sum(k[i]*x[i])+b, round the applicable endpoint of its
 * earlier guard inward to a value congruent to b modulo gcd(|k[i]|).
 * Use the actual bound, even for a guard of a different integer width.
 * An unrepresentable intermediate simply loses this derivation. */
static Z guarded_offset(Fact *facts, Term *sum, bool upper) {
    if (sum->op != S_ADD && sum->op != S_SUB) return invalid;
    Term *v = sum->a, *d = sum->b;
    if (sum->op == S_ADD && v->op == S_NUM) { v = sum->b; d = sum->a; }
    if (d->op != S_NUM) return invalid;
    Row row = {.k = zero};
    int visits = 16;
    if (!expand(&row, v, 1, &visits)) return invalid;
    uint64_t m = 0;
    for (int i = 0; i < row.count; ++i) {
        int k = row.coeff[i];
        uint64_t b = (uint64_t)(k < 0 ? -k : k);
        while (b) {
            uint64_t r = m % b;
            m = b;
            b = r;
        }
    }
    if (m < 2) return invalid;
    int remaining = 32;
    for (Fact *f = facts; f && remaining-- > 0; f = f->next) {
        Term *test = f->test;
        if (!f->positive || test->op != S_AND) continue;
        Term *lo = test->a, *hi = test->b;
        if (!lo->range_bound || !hi->range_bound || lo->b != v || hi->a != v ||
            lo->a->op != S_NUM || hi->b->op != S_NUM) continue;
        Z edge = upper ? hi->b->z : lo->a->z;
        Z delta = add(edge, neg(row.k));
        if (!delta.sign) return invalid;
        uint64_t r = delta.n % m;
        if (r && (upper ? delta.sign < 0 : delta.sign > 0)) r = m - r;
        Z adjusted = add(edge, upper ? neg(pos(r)) : pos(r));
        if (!adjusted.sign || smaller(adjusted, lo->a->z) || smaller(hi->b->z, adjusted))
            return invalid;
        return add(adjusted, sum->op == S_ADD ? d->z : neg(d->z));
    }
    return invalid;
}

static Verdict query(Fact *facts, Term *x, int *budget) {
    if (--*budget < 0) return UNKNOWN;
    if (x->op == S_NUM) return x->z.n ? PROVED : REFUTED;
    int matches = VISITS;
    for (Fact *f = facts; f && matches > 0; f = f->next) {
        Verdict v = known(f->test, f->positive, x, &matches);
        if (v != UNKNOWN) return v;
    }
    if (x->op == S_NOT) return invert(query(facts, x->a, budget));
    if (x->op == S_AND || x->op == S_OR) {
        bool and_op = x->op == S_AND;
        Verdict l = query(facts, x->a, budget);
        Verdict decisive = and_op ? REFUTED : PROVED;
        if (l == decisive) return l;
        Fact branch = {x->a, and_op, facts};
        Verdict r = query(&branch, x->b, budget);
        if (l == UNKNOWN && r != decisive) return UNKNOWN;
        return r;
    }
    if (x->op == S_VAR) {
        Term literal_zero = {.op = S_NUM, .z = zero};
        if (contradict(facts, &literal_zero, x, true)) return PROVED;
        if (contradict(facts, x, &literal_zero, false)) return REFUTED;
    }
    if (x->op == S_LE || x->op == S_LT || x->op == S_EQ) {
        Term *a = x->a, *b = x->b;
        if (x->op == S_EQ) {
            int limit = VISITS;
            if (same(a, b, &limit)) return PROVED;
            if (contradict(facts, a, b, false) && contradict(facts, b, a, false)) return PROVED;
            if (contradict(facts, a, b, true) || contradict(facts, b, a, true)) return REFUTED;
        } else {
            int visits = VISITS;
            Z hi = endpoint(a,true,&visits,NULL), lo = endpoint(b,false,&visits,NULL);
            if (hi.sign && lo.sign && (x->op == S_LT ? smaller(hi,lo) : !smaller(lo,hi)))
                return PROVED;
            if (contradict(facts, a, b, x->op == S_LT)) return PROVED;
            if (contradict(facts, b, a, x->op == S_LE)) return REFUTED;
            if (x->range_bound) {
                bool upper = b->op == S_NUM;
                if (!upper && !a->z.n && b->op == S_MUL &&
                    nonnegative_factor(facts, b->a) && nonnegative_factor(facts, b->b)) return PROVED;
                Z edge = guarded_offset(facts, upper ? a : b, upper);
                if (!edge.sign || (upper ? smaller(b->z,edge) : smaller(edge,a->z))) {
                    visits = VISITS;
                    edge = endpoint(upper ? a : b,upper,&visits,facts);
                }
                if (edge.sign && !(upper ? smaller(b->z,edge) : smaller(edge,a->z))) return PROVED;
            }
        }
    }
    return UNKNOWN;
}
Verdict decide(Fact *facts, Term *x) {
    int budget = VISITS;
    return query(facts, x, &budget);
}
