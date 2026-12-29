#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include "numerical.h"
#include <inttypes.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <time.h>

/* Only the elaborated program supplies the goal. No name lookup, type,
 * axiom, source offset or verdict in the artifact can establish a premise. */
enum { GOAL=1, STEP, CAP=8192, FUNCTIONS=16, CALLS=8, TOKENS=31, BISECT_ROWS=13, COMPARE_ROWS=20, MAX_ROWS=29 };
/* Numeric tags are shared with the constructor and replay kernel. Each
 * family fixes the row count from its rule and typed goal. */
typedef enum {
    UNKNOWN, QUOTIENT, CLAMP, MINIMUM, MAXIMUM, SELECT, SCAN, PARTITION, COMPOSE,
    BISECT, FILL, COMPARE, EQUAL, BYTE_READ, BYTE_WRITE, FIRST, LOWER_BOUND, AFFINE, PREDICATE,
    BYTE_MAP, RESULT_MAP, PREFIX, FOLD, MAPPED_FOLD, LITERAL_WINDOW, ALL_BYTES, IEEE_PRODUCT,
    IEEE_FMA, IEEE_MUL_ADD, IEEE_PRODUCT_ADD, STATUS_SELECTION, GUARDED_SHARE, UNSIGNED_FIELD, UNSIGNED_SUM, UNSIGNED_PACK
} Rule;
typedef struct {
    const char *name, *profile, *row;
    unsigned rows, fields;
    const char *goals, *premise, *inference;
} RuleInfo;
/* The conditional result theorem must never enter this array. */
static const char bisection_bounds[]=
    "[\"invariant-entry\",\"variant-bounds\",\"divisor-nonzero\",\"midpoint-safe\","
    "\"index-safe\",\"increment-safe\",\"both-invariant-steps\",\"both-strict-decreases\","
    "\"exit-bound\",\"termination\"]";
static const RuleInfo rules[]={
    [UNKNOWN]={"unsupported","unsupported","",0,0,"[]",NULL,NULL},
    [QUOTIENT]={"ordered-quotient-v1","checked-unsigned-v1","lin",5,0,
        "[\"sub-safe\",\"divisor-nonzero\",\"add-safe\",\"range\"]",
        "natural-division-v1","nonnegative-linear-v1"},
    [UNSIGNED_PACK]={"unsigned-pack-v1","checked-unsigned-v1","pck",0,9,
        "[\"exact-widening\",\"products-safe\",\"fields-disjoint\",\"sums-safe\","
        "\"exact-bits\",\"unused-zero\",\"termination\"]",
        "radix-expansion-v1","disjoint-binary-sum-v1"},
    [UNSIGNED_SUM]={"unsigned-sum-v1","checked-unsigned-v1","sum",7,9,
        "[\"sub-safe\",\"overflow-iff-none\",\"add-safe\",\"some-exact\",\"termination\"]",
        "integer-total-order-v1","nonnegative-linear-v1"},
    [UNSIGNED_FIELD]={"unsigned-field-v1","checked-unsigned-v1","bit",0,9,
        "[\"division-safe\",\"remainder-safe\",\"exact-cast\",\"field-in-bounds\","
        "\"exact-bits\",\"full-range\",\"termination\"]",
        "natural-division-v1","radix-expansion-v1"},
    [GUARDED_SHARE]={"guarded-share-v1","checked-unsigned-v1","shr",7,9,
        "[\"divisor-nonzero\",\"quotient-safe\",\"zero-fallback\",\"positive\","
        "\"upper-bound\",\"exact-share\",\"termination\"]",
        "natural-division-v1","integer-total-order-v1"},
    [STATUS_SELECTION]={"status-selection-v1","checked-order-v1","sts",9,7,
        "[\"sign-partition\",\"primary-error\",\"close-fallback\",\"positive-to-eio\","
        "\"nonpositive\",\"termination\"]",
        "integer-total-order-v1","binder-substitution-v1"},
    [CLAMP]={"branch-selection-v1","checked-order-v1","ord",8,9,
        "[\"first\",\"second\",\"fallthrough\",\"range\"]",
        "integer-total-order-v1","rank-substitution-v1"},
    [MINIMUM]={"integer-minimum-v1","checked-order-v1","ext",3,5,
        "[\"less\",\"equal\",\"greater\",\"minimum\"]",
        "integer-total-order-v1","rank-substitution-v1"},
    [MAXIMUM]={"integer-maximum-v1","checked-order-v1","ext",3,5,
        "[\"less\",\"equal\",\"greater\",\"maximum\"]",
        "integer-total-order-v1","rank-substitution-v1"},
    [SELECT]={"boolean-selection-v1","checked-boolean-v1","sel",2,3,
        "[\"false\",\"true\",\"selected-binder\"]",
        "boolean-cases-v1","binder-substitution-v1"},
    [SCAN]={"slice-scan-v1","checked-slice-v1","ind",8,6,
        "[\"invariant-entry\",\"variant-bounds\",\"index-safe\",\"invariant-step\","
        "\"add-safe\",\"strict-decrease\",\"early-bound\",\"exit-bound\",\"termination\"]",
        "shared-slice-usize-v1","linear-induction-v1"},
    [PARTITION]={"byte-partition-v1","checked-byte-v1","cut",0,26,
        "[\"byte-coverage\",\"first-exit\",\"range\"]",
        "unsigned-byte-v1","finite-partition-v1"},
    [COMPOSE]={"ordered-calls-v1","checked-unsigned-v1","use",0,25,
        "[\"callee-ranges\",\"call-preconditions\",\"range\"]",
        "ordered-quotient-v1","bound-substitution-v1"},
    [BISECT]={"slice-bisect-v1","checked-slice-v1","bis",BISECT_ROWS,7,
        bisection_bounds,
        "shared-slice-usize-v1","integer-bisection-v1"},
    [FILL]={"slice-fill-v1","checked-slice-v1","fil",12,8,
        "[\"invariant-entry\",\"variant-bounds\",\"index-safe\",\"invariant-step\","
        "\"add-safe\",\"strict-decrease\",\"exit-equality\",\"termination\","
        "\"prefix-preservation\",\"written-value\",\"exact-coverage\"]",
        "exclusive-slice-usize-v1","prefix-induction-v1"},
    [COMPARE]={"slice-compare-v1","checked-slice-v1","lex",COMPARE_ROWS,24,
        "[\"both-invariant-entries\",\"variant-bounds\",\"both-indices-safe\","
        "\"both-invariant-steps\",\"add-safe\",\"strict-decrease\",\"termination\","
        "\"equal-prefix\",\"first-difference\",\"exhaustion\",\"lexicographic-order\","
        "\"result-range\",\"zero-implies-equal-lengths\"]",
        "shared-slice-usize-v1","lexicographic-induction-v1"},
    [EQUAL]={"slice-equal-v1","checked-slice-v1","equ",6,9,
        "[\"comparison-replayed\",\"argument-binding\",\"unequal-length-exit\","
        "\"equal-length-call\",\"termination\",\"true-implies-equal-lengths\","
        "\"slice-equality\"]",
        "slice-compare-v1","equality-substitution-v1"},
    [BYTE_READ]={"byte-read-v1","checked-slice-v1","byt",0,20,
        "[\"invalid-offset\",\"sub-safe\",\"truncated\",\"positions-safe\","
        "\"indices-safe\",\"byte-casts\",\"multiply-safe\",\"add-safe\","
        "\"byte-order\",\"decoded-value\",\"termination\"]",
        "shared-slice-usize-v1","typed-byte-fold-v1"},
    [BYTE_WRITE]={"byte-write-v1","checked-slice-v1","wrt",0,23,
        "[\"invalid-offset\",\"sub-safe\",\"truncated\",\"no-writes-on-error\","
        "\"positions-safe\",\"indices-safe\",\"division-safe\",\"remainder-safe\","
        "\"byte-casts\",\"byte-order\",\"encoded-value\",\"exact-coverage\","
        "\"outside-unchanged\",\"next-offset\",\"termination\"]",
        "exclusive-slice-usize-v1","typed-byte-store-v1"},
    [FIRST]={"slice-scan-v2","checked-slice-v1","ind",15,6,
        "[\"invariant-entry\",\"variant-bounds\",\"index-safe\",\"invariant-step\","
        "\"add-safe\",\"strict-decrease\",\"early-bound\",\"exit-bound\",\"termination\","
        "\"prefix-exclusion\",\"first-match\",\"absence\"]",
        "shared-slice-usize-v1","first-match-induction-v1"},
    [AFFINE]={"checked-affine-v1","checked-integer-v1","aff",0,0,
        "[\"entry-witness\",\"checked-intermediates\",\"result-bounds\"]",
        "integer-differences-v1","nonnegative-linear-v1"},
    [LOWER_BOUND]={"slice-bisect-v2","checked-slice-v1","bis",29,7,
        bisection_bounds,
        "shared-slice-usize-v1","sorted-interval-induction-v1"},
    [PREDICATE]={"byte-predicate-v1","checked-byte-v1","set",4,0,
        "[\"byte-coverage\",\"exact-accepted-set\",\"termination\"]",
        "unsigned-byte-v1","boolean-table-substitution-v1"},
    [BYTE_MAP]={"byte-map-v1","checked-byte-v1","map",22,0,
        "[\"byte-coverage\",\"first-exit\",\"arithmetic-safe\",\"exact-values\",\"termination\"]",
        "unsigned-byte-v1","ordered-byte-map-v1"},
    [RESULT_MAP]={"byte-result-map-v1","checked-byte-v1","tag",22,0,
        "[\"byte-coverage\",\"first-exit\",\"arithmetic-safe\",\"exact-ok-values\","
        "\"exact-errors\",\"termination\"]","unsigned-byte-v1","ordered-result-map-v1"},
    [PREFIX]={"byte-prefix-v1","checked-slice-v1","pfx",20,7,
        "[\"predicate-replayed\",\"exact-accepted-set\",\"start-bound\","
        "\"index-safe\",\"add-safe\",\"invariant-step\",\"strict-decrease\","
        "\"result-bounds\",\"first-rejected\",\"exhaustion\",\"termination\"]",
        "shared-slice-usize-v1","byte-prefix-induction-v1"},
    [FOLD]={"byte-fold-v1","checked-byte-v1","fld",0,10,
        "[\"widening-safe\",\"multiply-safe\",\"add-safe\",\"argument-permutation\","
        "\"positional-value\",\"tight-bounds\",\"termination\"]",
        "unsigned-byte-v1","radix-expansion-v1"},
    [MAPPED_FOLD]={"mapped-byte-fold-v1","checked-slice-v1","win",0,13,
        "[\"map-replayed\",\"fold-replayed\",\"entry-witness\",\"offset-safe\","
        "\"index-safe\",\"mapped-positional-value\",\"tight-bounds\",\"termination\"]",
        "shared-slice-usize-v1","mapped-window-v1"},
    [LITERAL_WINDOW]={"byte-literal-v1","checked-slice-v1","lit",0,0,
        "[\"invalid-range-false\",\"sub-safe\",\"offset-safe\",\"index-safe\","
        "\"exact-length\",\"exact-literal\",\"termination\"]",
        "shared-slice-usize-v1","literal-window-v1"},
    [ALL_BYTES]={"byte-range-v1","checked-slice-v1","rng",24,9,
        "[\"invalid-range-false\",\"empty-range-true\",\"index-safe\",\"add-safe\","
        "\"invariant-step\",\"strict-decrease\",\"exact-accepted-set\","
        "\"all-members\",\"termination\"]","shared-slice-usize-v1","byte-range-induction-v1"},
    [IEEE_PRODUCT]={"ieee-product-v1","strict-ieee-v1","prd",2,0,
        "[\"finite-inputs\",\"exact-product-range\",\"finite-result\",\"absolute-error\"]",
        "nearest-even-gradual-v1","dyadic-grid-v1"},
    [IEEE_FMA]={"ieee-fma-v1","strict-ieee-v1","fma",3,0,
        "[\"finite-inputs\",\"exact-product-range\",\"exact-sum-range\","
        "\"single-rounding\",\"finite-result\",\"absolute-error\"]",
        "nearest-even-gradual-v1","dyadic-fused-grid-v1"},
    [IEEE_MUL_ADD]={"ieee-mul-add-v1","strict-ieee-v1","mad",3,0,
        "[\"finite-inputs\",\"exact-product-range\",\"rounded-product-range\","
        "\"sum-range\",\"two-roundings\",\"finite-result\",\"absolute-error\"]",
        "nearest-even-gradual-v1","dyadic-two-grids-v1"},
    [IEEE_PRODUCT_ADD]={"ieee-product-add-v1","strict-ieee-v1","pad",4,0,
        "[\"product-replayed\",\"argument-binding\",\"callee-preconditions\","
        "\"finite-inputs\",\"exact-product-range\",\"rounded-product-range\","
        "\"sum-range\",\"two-roundings\",\"finite-result\",\"absolute-error\"]",
        "nearest-even-gradual-v1","dyadic-product-link-v1"}
};

static bool numerical_rule(Rule rule) {
    return rule==IEEE_PRODUCT || rule==IEEE_FMA || rule==IEEE_MUL_ADD || rule==IEEE_PRODUCT_ADD;
}
typedef struct {
    char bytes[CAP+1];
    size_t size;
} Evidence;

struct ProofInputs {
    Source *checker, *constructor;
    Evidence artifacts[REQUIRED_LIMIT];
};

/* One immutable checker program per requirement set. Its arena and
 * service bindings never outlive the single publication attempt. */
typedef struct {
    Context context;
    Source *source;
    const Evidence *evidence;
    Program *program;
    unsigned *services;
} ReplayKernel;
enum { PRE=8, OPS=12, POST=4 }; /* 1 + 2 * OPS + POST == MAX_ROWS */
typedef struct {
    unsigned arity,pres,ops,posts,bounds,result,clauses;
    unsigned lines[PRE+OPS+POST][7],shapes[PRE+POST];
    Node *local[OPS];
} Affine;
typedef struct ProofData ProofData;
struct ProofData {
    ReplayKernel *kernel, *constructor;
    unsigned width, divisor, offered;
    ProductGoal product;
    const char *cache;
    long long derive_ns, replay_ns, cache_ns;
    bool hit;
    unsigned steps[MAX_ROWS][4]; /* largest rule */
    /* Per-rule source fields, including comparison and return binders. */
    unsigned branch[26];
    unsigned map[3+8*7];
    unsigned literal[7+16*3];
    Rule rule;
    bool signed_type, explicit_else;
    Node *subject;
    Affine *affine;
    unsigned tokens,uses,token[TOKENS][2];
    ProofData *callee[CALLS];
    bool verified;
};

typedef struct {
    ProofData entries[FUNCTIONS];
    Affine affine;
    Node *active[FUNCTIONS];
    unsigned count;
    bool oversized;
} ProofGraph;

static bool op(Node *n, const char *name) {
    return n && n->kind==N_BINARY && !strcmp(n->name,name);
}

static bool ref(Node *n, Node *param) {
    return n && n->kind==N_ID && n->binding==param &&
        (param || !strcmp(n->name,"result"));
}

/* Recognize the entire function, including the order and number of
 * clauses and statements. x and y denote binders, not textual names. */
static bool ordered_signature(Node *fn) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags & F_ASYNC) ||
        !node_extra(fn)->params || !node_extra(fn)->params->next || node_extra(fn)->params->next->next) return false;
    Node *x=node_extra(fn)->params,*y=x->next;
    Type *t=fn->type->elem;
    if (t->kind!=TY_INT || t->is_signed || (t->bits!=8 && t->bits!=16 && t->bits!=32) ||
        !same_type(t,x->type) || !same_type(t,y->type)) return false;
    Node *req=node_extra(fn)->clauses;
    if (!req || req->kind!=N_REQUIRES || !op(req->left,"<=") ||
        !ref(req->left->left,x) || !ref(req->left->right,y)) return false;
    Node *post=req->next;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"&&")) return false;
    Node *lower=post->left->left, *upper=post->left->right;
    if (!op(lower,"<=") || !ref(lower->left,x) || !ref(lower->right,NULL) ||
        !op(upper,"<=") || !ref(upper->left,NULL) || !ref(upper->right,y)) return false;
    return true;
}

static bool quotient(Node *fn, ProofData *d) {
    Node *x=node_extra(fn)->params,*y=x->next;
    Type *t=fn->type->elem;
    Node *stmt=fn->body ? fn->body->body : NULL;
    if (!stmt || stmt->next || stmt->kind!=N_RETURN || !op(stmt->left,"+") ||
        !ref(stmt->left->left,x)) return false;
    Node *div=stmt->left->right;
    if (!op(div,"/") || !op(div->left,"-") || !ref(div->left->left,y) ||
        !ref(div->left->right,x) || div->right->kind!=N_INT ||
        !same_type(t,div->right->type) || !same_type(t,div->type) ||
        !same_type(t,div->left->type) || !same_type(t,stmt->left->type) ||
        !div->right->value || div->right->value>INT32_MAX) return false;
    d->width=t->bits;
    d->divisor=(unsigned)div->right->value;
    d->rule=QUOTIENT;
    return true;
}

/* Extract all four returns separately. The kernel decides which binder
 * or literal is required for each pair of input signs. */
static bool select_status(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        node_extra(fn)->clauses || fn->type->effects.inferred) return false;
    Type *t=fn->type->elem;
    Node *x=node_extra(fn)->params,*y=x ? x->next : NULL;
    if (!y || y->next || t->kind!=TY_INT || strcmp(t->name,"i64") ||
        !same_type(t,x->type) || !same_type(t,y->type)) return false;
    Node *stmt=fn->body ? fn->body->body : NULL;
    unsigned fields[7];
    for (unsigned i=0;i<4;i++,stmt=stmt->next) {
        Node *ret=stmt;
        if (i<3) {
            if (!stmt || stmt->kind!=N_IF || node_extra(stmt)->other || !stmt->body) return false;
            Node *test=stmt->left;
            if ((!op(test,"<") && !op(test,">")) || !ref(test->left,i<2 ? x : y) ||
                test->right->kind!=N_INT || test->right->value || test->right->name[0]=='-' ||
                !same_type(t,test->right->type)) return false;
            fields[i]=op(test,"<") ? 0 : 2;
            ret=stmt->body->body;
        }
        if (!ret || ret->kind!=N_RETURN || ret->next || !ret->left) return false;
        Node *value=ret->left;
        if (ref(value,x)) fields[3+i]=0;
        else if (ref(value,y)) fields[3+i]=1;
        else if (value->kind==N_INT && same_type(value->type,t) && value->value==UINT64_MAX-4)
            fields[3+i]=2;
        else return false;
    }
    memcpy(d->branch,fields,sizeof fields);
    d->width=64;
    d->signed_type=true;
    d->rule=STATUS_SELECTION;
    return true;
}

/* Conditional selection preserves any weak order on the three inputs.
 * No arithmetic, literal, local, call or side effect can occur in this
 * rule. Both branches have one return and the final return is mandatory. */
static const char *const comparisons[]={"<","<=",">",">=","==","!="};

/* Keep the two complete constants and three input widths. Each term
 * must widen its own parameter to the result type before arithmetic.
 * Replaying the bit layout proves both products and both sums fit. */
static bool unsigned_pack(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || !(fn->flags&F_PURE) || node_extra(fn)->clauses ||
        fn->type->effects.inferred || !fn->body) return false;
    Type *word=fn->type->elem;
    Node *ret=fn->body->body;
    if (word->kind!=TY_INT || word->is_signed || (word->bits!=32 && word->bits!=64) ||
        !strcmp(word->name,"usize") || !ret || ret->kind!=N_RETURN || ret->next ||
        !op(ret->left,"+") || !same_type(ret->left->type,word) ||
        !op(ret->left->left,"+") || !same_type(ret->left->left->type,word)) return false;
    Node *parts[]={ret->left->left->left,ret->left->left->right,ret->left->right};
    Node *arg=node_extra(fn)->params;
    unsigned fields[9]={0};
    for (unsigned i=0;i<3;i++) {
        Node *value=parts[i];
        if (!arg || arg->type->kind!=TY_INT || arg->type->is_signed || arg->type->bits>=word->bits ||
            !strcmp(arg->type->name,"usize")) return false;
        fields[0]=100*fields[0]+arg->type->bits;
        if (i<2) {
            if (!op(value,"*") || !same_type(value->type,word)) return false;
            Node *factor=value->right;
            if (factor->kind!=N_INT || !same_type(factor->type,word) ||
                !factor->value || factor->name[0]=='-') return false;
            for (unsigned j=0;j<4;j++)
                fields[1+4*i+j]=(factor->value>>(16*j))&65535;
            value=value->left;
        }
        if (!value || value->kind!=N_CAST || !same_type(value->type,word) ||
            !ref(value->left,arg)) return false;
        arg=arg->next;
    }
    if (arg) return false;
    memcpy(d->branch,fields,sizeof fields);
    d->width=word->bits;
    d->rule=UNSIGNED_PACK;
    return true;
}

/* Match both Option constructors and the precise unsigned word type.
 * The checker separately verifies the bound, both binder permutations
 * and the direction of the comparison on all three order classes. */
static bool unsigned_sum(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || !(fn->flags&F_PURE) || node_extra(fn)->clauses ||
        fn->type->effects.inferred || !fn->body) return false;
    Type *result=fn->type->elem;
    Node *x=node_extra(fn)->params,*y=x ? x->next : NULL;
    if (!y || y->next || result->kind!=TY_OPTION) return false;
    Type *t=result->elem;
    if (t->kind!=TY_INT || t->is_signed || !same_type(x->type,t) || !same_type(y->type,t))
        return false;
    Node *guard=fn->body->body;
    if (!guard || guard->kind!=N_IF || !guard->body || node_extra(guard)->other) return false;
    Node *early=guard->body->body,*last=guard->next;
    if (!early || early->kind!=N_RETURN || early->next || !early->left ||
        early->left->kind!=N_VARIANT || early->left->value || early->left->args ||
        !same_type(early->left->type,result) ||
        !last || last->kind!=N_RETURN || last->next || !last->left ||
        last->left->kind!=N_VARIANT || !last->left->value || !same_type(last->left->type,result))
        return false;
    Node *test=guard->left,*sum=last->left->args;
    unsigned cmp=0;
    while (cmp<6 && !op(test,comparisons[cmp])) cmp++;
    if (cmp==6 || !op(sum,"+") || sum->next || !same_type(sum->type,t) ||
        !op(test->right,"-") || !same_type(test->right->type,t)) return false;
    Node *limit=test->right->left;
    if (limit->kind!=N_INT || !same_type(limit->type,t) || limit->name[0]=='-' || !limit->value)
        return false;
    Node *arg[]={test->left,test->right->right,sum->left,sum->right};
    unsigned fields[9]={cmp};
    for (unsigned i=0;i<4;i++) {
        if (ref(arg[i],y)) fields[1+i]=1;
        else if (!ref(arg[i],x)) return false;
        fields[5+i]=(limit->value>>(16*i))&65535;
    }
    memcpy(d->branch,fields,sizeof fields);
    d->width=t->bits;
    d->rule=UNSIGNED_SUM;
    return true;
}

/* Bind the complete unsigned literals as little-endian limbs. Only
 * absent division uses the all-zero sentinel. Power-of-two tests and
 * the relationship to the cast width belong to the replay kernel. */
static bool unsigned_field(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || !(fn->flags&F_PURE) || node_extra(fn)->clauses ||
        fn->type->effects.inferred || !fn->body) return false;
    Node *x=node_extra(fn)->params,*ret=fn->body->body;
    if (!x || x->next || !ret || ret->kind!=N_RETURN || ret->next ||
        !ret->left || ret->left->kind!=N_CAST) return false;
    Type *word=x->type,*field=fn->type->elem;
    if (word->kind!=TY_INT || word->is_signed || !strcmp(word->name,"usize") ||
        (word->bits!=16 && word->bits!=32 && word->bits!=64) ||
        field->kind!=TY_INT || field->is_signed || !strcmp(field->name,"usize") || field->bits>=word->bits ||
        (field->bits!=8 && field->bits!=16 && field->bits!=32) ||
        !same_type(ret->left->type,field)) return false;
    Node *mod=ret->left->left;
    if (!op(mod,"%") || !same_type(mod->type,word) || mod->right->kind!=N_INT ||
        !same_type(mod->right->type,word) || !mod->right->value) return false;
    Node *input=mod->left;
    uint64_t divisor=0;
    if (op(input,"/")) {
        if (!same_type(input->type,word) || input->right->kind!=N_INT ||
            !same_type(input->right->type,word) || !input->right->value) return false;
        divisor=input->right->value;
        input=input->left;
    }
    if (!ref(input,x)) return false;
    d->branch[0]=word->bits;
    for (unsigned i=0;i<4;i++) {
        d->branch[1+i]=(divisor>>(16*i))&65535;
        d->branch[5+i]=(mod->right->value>>(16*i))&65535;
    }
    d->width=field->bits;
    d->rule=UNSIGNED_FIELD;
    return true;
}

static uint64_t field_literal(const unsigned *parts) {
    uint64_t value=0;
    for (unsigned i=4;i;i--) value=value*65536+parts[i-1];
    return value;
}

/* A share guard compares a checked binding with 0 or 1 and returns
 * one of those literals. Keep both constants and the exact operator. */
static bool share_guard(Node *stmt,Node *binding,unsigned *g) {
    if (!stmt || stmt->kind!=N_IF || node_extra(stmt)->other || !stmt->body) return false;
    unsigned op_id=0;
    while (op_id<6 && !op(stmt->left,comparisons[op_id])) op_id++;
    if (op_id==6 || !ref(stmt->left->left,binding)) return false;
    Node *ret=stmt->body->body;
    if (!ret || ret->kind!=N_RETURN || ret->next) return false;
    Node *atoms[]={stmt->left->right,ret->left};
    g[0]=op_id;
    for (unsigned i=0;i<2;i++) {
        Node *v=atoms[i];
        if (!v || v->kind!=N_INT || !same_type(v->type,binding->type) ||
            v->value>1 || v->name[0]=='-') return false;
        g[i+1]=(unsigned)v->value;
    }
    return true;
}

static bool guarded_share(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || !(fn->flags&F_PURE) || node_extra(fn)->clauses ||
        fn->type->effects.inferred || !fn->body) return false;
    Type *t=fn->type->elem;
    Node *n=node_extra(fn)->params,*p=n ? n->next : NULL;
    if (!p || p->next || t->kind!=TY_INT || strcmp(t->name,"usize") || t->bits!=64 ||
        !same_type(t,n->type) || !same_type(t,p->type)) return false;
    Node *first=fn->body->body;
    unsigned fields[9];
    if (!share_guard(first,p,fields)) return false;
    Node *q=first->next;
    if (!q || q->kind!=N_LOCAL || !same_type(q->type,t) || !op(q->left,"/") ||
        !same_type(q->left->type,t) || !share_guard(q->next,q,fields+5)) return false;
    Node *args[]={q->left->left,q->left->right};
    for (unsigned i=0;i<2;i++) {
        if (ref(args[i],n)) fields[3+i]=0;
        else if (ref(args[i],p)) fields[3+i]=1;
        else return false;
    }
    Node *last=q->next->next;
    if (!last || last->kind!=N_RETURN || last->next) return false;
    if (ref(last->left,q)) fields[8]=2;
    else if (ref(last->left,n)) fields[8]=3;
    else if (ref(last->left,p)) fields[8]=4;
    else return false;
    memcpy(d->branch,fields,sizeof fields);
    d->width=64;
    d->rule=GUARDED_SHARE;
    return true;
}

static unsigned binder(Node *fn,Node *expr) {
    unsigned i=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next,++i)
        if (ref(expr,p)) return i;
    return 3;
}

static bool integer_width(Type *t) {
    return t->kind==TY_INT && strcmp(t->name,"usize") &&
        (t->bits==8 || t->bits==16 || t->bits==32 || t->bits==64);
}

static bool comparison(Node *fn,Node *test,unsigned count,unsigned *out) {
    unsigned k=0;
    while (k<6 && !op(test,comparisons[k])) k++;
    if (k==6) return false;
    unsigned l=binder(fn,test->left),r=binder(fn,test->right);
    if (l>=count || r>=count) return false;
    out[0]=l;
    out[1]=k;
    out[2]=r;
    return true;
}

static bool select_range(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC)) return false;
    Type *t=fn->type->elem;
    if (!integer_width(t)) return false;
    unsigned count=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next) {
        if (!same_type(t,p->type)) return false;
        count++;
    }
    if (count!=3) return false;
    Node *a=node_extra(fn)->params->next,*b=a->next,*req=node_extra(fn)->clauses;
    if (!req || req->kind!=N_REQUIRES || !op(req->left,"<=") ||
        !ref(req->left->left,a) || !ref(req->left->right,b)) return false;
    Node *post=req->next;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"&&")) return false;
    Node *lo=post->left->left,*hi=post->left->right;
    if (!op(lo,"<=") || !ref(lo->left,a) || !ref(lo->right,NULL) ||
        !op(hi,"<=") || !ref(hi->left,NULL) || !ref(hi->right,b)) return false;
    Node *stmt=fn->body ? fn->body->body : NULL;
    for (unsigned i=0;i<3;i++) {
        Node *ret=stmt;
        if (i<2) {
            if (!stmt || stmt->kind!=N_IF || node_extra(stmt)->other || !stmt->body) return false;
            if (!comparison(fn,stmt->left,3,d->branch+i*3)) return false;
            ret=stmt->body->body;
            stmt=stmt->next;
        }
        if (!ret || ret->next || ret->kind!=N_RETURN) return false;
        d->branch[6+i]=binder(fn,ret->left);
        if (d->branch[6+i]==3) return false;
    }
    d->rule=CLAMP;
    d->signed_type=t->is_signed;
    d->width=t->bits;
    return true;
}

static bool result_test(Node *test,const char *name,Node *arg) {
    return op(test,name) && ref(test->left,NULL) && ref(test->right,arg);
}

static bool negation(Node *expr,Node *flag) {
    return expr && expr->kind==N_UNARY && !strcmp(expr->name,"!") && ref(expr->left,flag);
}

/* For a pair of integer inputs, require both the extremal bounds and
 * membership in the input pair. For a leading Boolean, require the exact
 * conditional equality on each exit. No restriction on the entry domain.
 * Body and claim are extracted separately: the kernel checks agreement. */
static bool select_pair(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC)) return false;
    Type *t=fn->type->elem;
    Node *first=node_extra(fn)->params;
    if (!integer_width(t) || !first) return false;
    Node *flag=first->type->kind==TY_BOOL ? first : NULL;
    Node *x=flag ? flag->next : first;
    Node *y=x ? x->next : NULL;
    if (!y || y->next || !same_type(t,x->type) || !same_type(t,y->type)) return false;
    Node *post=node_extra(fn)->clauses;
    if (!post || post->kind!=N_ENSURES || post->next) return false;
    Node *claim=post->left;
    Node *stmt=fn->body ? fn->body->body : NULL;
    if (!stmt || stmt->kind!=N_IF || !stmt->body || (node_extra(stmt)->other && stmt->next)) return false;
    Node *yes=stmt->body->body,*no=node_extra(stmt)->other ? node_extra(stmt)->other->body : stmt->next;
    if (!yes || yes->kind!=N_RETURN || yes->next || !no || no->kind!=N_RETURN || no->next)
        return false;
    Rule rule;
    unsigned *exits;
    if (flag) {
        if (!op(claim,"||") || !op(claim->left,"&&") || !op(claim->right,"&&") ||
            !ref(claim->left->left,flag) || !result_test(claim->left->right,"==",x) ||
            !negation(claim->right->left,flag) || !result_test(claim->right->right,"==",y))
            return false;
        if (!ref(stmt->left,flag) && !negation(stmt->left,flag)) return false;
        d->branch[0]=negation(stmt->left,flag);
        exits=d->branch+1;
        rule=SELECT;
    } else {
        if (!op(claim,"&&") || !op(claim->left,"&&") || !op(claim->right,"||") ||
            !result_test(claim->right->left,"==",x) || !result_test(claim->right->right,"==",y))
            return false;
        Node *bounds=claim->left;
        if (result_test(bounds->left,"<=",x) && result_test(bounds->right,"<=",y)) rule=MINIMUM;
        else if (result_test(bounds->left,">=",x) && result_test(bounds->right,">=",y)) rule=MAXIMUM;
        else return false;
        if (!comparison(fn,stmt->left,2,d->branch)) return false;
        exits=d->branch+3;
    }
    Node *returns[]={yes->left,no->left};
    for (unsigned i=0;i<2;i++) {
        if (ref(returns[i],x)) exits[i]=0;
        else if (ref(returns[i],y)) exits[i]=1;
        else return false;
    }
    d->rule=rule;
    d->explicit_else=node_extra(stmt)->other!=NULL;
    d->width=t->bits;
    d->signed_type=t->is_signed;
    return true;
}

static bool length_of(Node *expr,Node *slice,Type *cursor) {
    return expr && expr->kind==N_DOT && !expr->binding && !strcmp(expr->name,"len") &&
           ref(expr->left,slice) && same_type(expr->type,cursor);
}

static bool scan_literal(Node *n,Type *cursor,unsigned *field) {
    if (!n || n->kind!=N_INT || !same_type(n->type,cursor) || n->value>INT32_MAX)
        return false;
    *field=(unsigned)n->value;
    return true;
}

static bool slice_test(Node *branch,Node *slice,Node *index,unsigned *test) {
    if (!branch || branch->kind!=N_IF || node_extra(branch)->other || !branch->body) return false;
    Node *value=slice->next;
    unsigned k=0;
    while (k<6 && !op(branch->left,comparisons[k])) k++;
    if (k==6 || !ref(branch->left->right,value)) return false;
    Node *read=branch->left->left;
    if (read->kind!=N_INDEX || !ref(read->left,slice) || !ref(read->right,index) ||
        !same_type(read->type,value->type)) return false;
    *test=k;
    return true;
}

/* Match the complete two-way narrowing loop, including both backedges.
 * The kernel must independently establish the initial value, strict
 * guard, divisor bound and stride from these typed operands. */
static bool bisect(Node *fn, ProofData *d) {
    Node *slice=node_extra(fn)->params;
    Type *t=fn->type->elem;
    Node *lo=fn->body->body, *hi=lo->next, *loop=hi->next;
    unsigned *r=d->branch;
    if (!same_type(hi->type,t) || !length_of(hi->left,slice,t) ||
        !loop || loop->kind!=N_WHILE || !loop->body ||
        (!op(loop->left,"<") && !op(loop->left,"<=")) ||
        !ref(loop->left->left,lo) || !ref(loop->left->right,hi)) return false;
    r[1]=op(loop->left,"<=");
    Node *inv=node_extra(loop)->clauses, *variant=inv ? inv->next : NULL;
    if (!variant || variant->next || inv->kind!=N_INVARIANT || variant->kind!=N_DECREASES ||
        !op(inv->left,"&&") || !op(variant->left,"-") ||
        !ref(variant->left->left,hi) || !ref(variant->left->right,lo) ||
        !same_type(variant->left->type,t)) return false;
    Node *order=inv->left->left, *bound=inv->left->right;
    if (!op(order,"<=") || !ref(order->left,lo) || !ref(order->right,hi) ||
        !op(bound,"<=") || !ref(bound->left,hi) || !length_of(bound->right,slice,t)) return false;

    Node *mid=loop->body->body;
    if (!mid || mid->kind!=N_LOCAL || !same_type(mid->type,t) ||
        !op(mid->left,"+") || !ref(mid->left->left,lo) || !same_type(mid->left->type,t))
        return false;
    Node *div=mid->left->right;
    if (!op(div,"/") || !op(div->left,"-") || !same_type(div->type,t) ||
        !same_type(div->left->type,t) || !ref(div->left->left,hi) || !ref(div->left->right,lo) ||
        !scan_literal(div->right,t,&r[6])) return false;
    Node *branch=mid->next;
    if (!slice_test(branch,slice,mid,&r[2])) return false;
    Node *take=branch->body->body, *skip=branch->next;
    if (!take || take->kind!=N_ASSIGN || !ref(take->left,lo) || !op(take->right,"+") ||
        !ref(take->right->left,mid) || !same_type(take->right->type,t) ||
        !scan_literal(take->right->right,t,&r[3]) || !take->next ||
        take->next->kind!=N_CONTINUE || take->next->next || !skip || skip->next ||
        skip->kind!=N_ASSIGN || !ref(skip->left,hi) || !ref(skip->right,mid)) return false;
    Node *last=loop->next;
    if (!last || last->kind!=N_RETURN || last->next) return false;
    r[4]=ref(last->left,lo);
    return r[4] || ref(last->left,hi);
}

/* The scan and fill rules use the same invariant and variant. */
static bool cursor_clauses(Node *loop,Node *slice,Node *i) {
    Type *cursor=i->type;
    Node *inv=node_extra(loop)->clauses,*variant=inv ? inv->next : NULL;
    return variant && !variant->next && inv->kind==N_INVARIANT && variant->kind==N_DECREASES &&
        op(inv->left,"<=") && ref(inv->left->left,i) &&
        length_of(inv->left->right,slice,cursor) && op(variant->left,"-") &&
        length_of(variant->left->left,slice,cursor) && ref(variant->left->right,i) &&
        same_type(variant->left->type,cursor);
}

/* A single indexed store of the unmodified value parameter, before
 * the increment. No other statement, escape, call or slice origin.
 * The kernel must derive the entry, stride and guard strictness. */
static bool fill_loop(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || node_extra(fn)->clauses || fn->type->elem->kind!=TY_VOID ||
        fn->type->effects.inferred!=EFFECT_EXTERNAL) return false;
    Node *first=node_extra(fn)->params,*second=first ? first->next : NULL;
    if (!second || second->next) return false;
    bool reversed=first->type->kind!=TY_SLICE;
    Node *slice=reversed ? second : first,*value=reversed ? first : second;
    if (slice->type->kind!=TY_SLICE || slice->type->flags!=F_MUT ||
        !integer_width(value->type) || !strcmp(value->type->name,"isize") ||
        !same_type(slice->type->elem,value->type)) return false;
    unsigned *r=d->branch;
    Node *i=fn->body ? fn->body->body : NULL;
    if (!i || i->kind!=N_LOCAL) return false;
    Type *cursor=i->type;
    if (cursor->kind!=TY_INT || strcmp(cursor->name,"usize") ||
        cursor->bits!=64 || cursor->is_signed || !scan_literal(i->left,cursor,&r[0]))
        return false;
    Node *loop=i->next;
    if (!loop || loop->kind!=N_WHILE || !loop->body || !cursor_clauses(loop,slice,i))
        return false;
    Node *test=loop->left;
    r[2]=op(test,">") || op(test,">=");
    r[1]=op(test,"<=") || op(test,">=");
    if ((!r[2] && !r[1] && !op(test,"<")) ||
        !ref(r[2] ? test->right : test->left,i) ||
        !length_of(r[2] ? test->left : test->right,slice,cursor)) return false;
    Node *store=loop->body->body;
    if (!store || store->kind!=N_ASSIGN || store->left->kind!=N_INDEX ||
        !ref(store->left->left,slice) || !ref(store->left->right,i) ||
        !same_type(store->left->type,value->type) || !ref(store->right,value)) return false;
    Node *step=store->next;
    if (!step || step->next || step->kind!=N_ASSIGN || !ref(step->left,i) ||
        !op(step->right,"+") || !same_type(step->right->type,cursor)) return false;
    r[4]=ref(step->right->right,i);
    if (!ref(r[4] ? step->right->right : step->right->left,i) ||
        !scan_literal(r[4] ? step->right->left : step->right->right,cursor,&r[3]))
        return false;
    Node *last=loop->next;
    if (last && (last->kind!=N_RETURN || last->left || last->next)) return false;
    r[5]=cursor->bits;
    r[6]=reversed;
    r[7]=last!=NULL;
    d->width=value->type->bits;
    d->signed_type=value->type->is_signed;
    d->rule=FILL;
    return true;
}

static bool scan(Node *fn,ProofData *d) {
    Node *slice=node_extra(fn)->params, *i=fn->body->body;
    Type *cursor=fn->type->elem;
    unsigned *r=d->branch;
    Node *loop=i->next;
    if (!loop || loop->kind!=N_WHILE || !loop->body ||
        (!op(loop->left,"<") && !op(loop->left,"<=")) || !ref(loop->left->left,i) ||
        !length_of(loop->left->right,slice,cursor)) return false;
    r[1]=op(loop->left,"<=");
    if (!cursor_clauses(loop,slice,i)) return false;

    Node *branch=loop->body->body;
    if (!slice_test(branch,slice,i,&r[2])) return false;
    Node *early=branch->body->body;
    if (!early || early->kind!=N_RETURN || early->next || !ref(early->left,i)) return false;
    Node *step=branch->next;
    if (!step || step->next || step->kind!=N_ASSIGN || !ref(step->left,i) ||
        !op(step->right,"+") || !ref(step->right->left,i) ||
        !same_type(step->right->type,cursor) || !scan_literal(step->right->right,cursor,&r[3]))
        return false;
    Node *last=loop->next;
    if (!last || last->kind!=N_RETURN || last->next) return false;
    r[4]=length_of(last->left,slice,cursor);
    if (!r[4] && !ref(last->left,i)) return false;
    return true;
}

/* The input is a shared slice with a stable length. Accept only one
 * bounded loop and one read. Leave the entry, guard strictness, stride
 * and both exits to the kernel, independently of symbolic verification. */
static bool slice_loop(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_PURE) || !(fn->flags&F_TERMINATES)) return false;
    Node *slice=node_extra(fn)->params,*value=slice ? slice->next : NULL;
    Type *cursor=fn->type->elem;
    if (!value || value->next || slice->type->kind!=TY_SLICE || (slice->type->flags&F_MUT) ||
        !integer_width(value->type) || !strcmp(value->type->name,"isize") ||
        !same_type(slice->type->elem,value->type) || cursor->kind!=TY_INT ||
        strcmp(cursor->name,"usize") || cursor->bits!=64 || cursor->is_signed) return false;
    Node *post=node_extra(fn)->clauses;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"<=") ||
        !ref(post->left->left,NULL) || !length_of(post->left->right,slice,cursor)) return false;

    unsigned *r=d->branch;
    Node *i=fn->body ? fn->body->body : NULL;
    if (!i || i->kind!=N_LOCAL || !same_type(i->type,cursor) ||
        !scan_literal(i->left,cursor,&r[0])) return false;
    bool two=i->next && i->next->kind==N_LOCAL;
    if (!(two ? bisect(fn,d) : scan(fn,d))) return false;
    r[5]=cursor->bits;
    d->width=value->type->bits;
    d->signed_type=value->type->is_signed;
    /* Only a[mid] < v has the nondecreasing lower-bound theorem.
     * Every other bisection predicate still gets the v1 safety proof. */
    d->rule=!two ? FIRST : r[2]==0 ? LOWER_BOUND : BISECT;
    return true;
}

/* Lexicographic order. Encode a literal i32 result -1, 0, 1 as 0, 1, 2.
 * Any different value falls outside the rule. The checker decides which
 * of these literals is correct on each reachable path. */
static unsigned order_literal(Node *expr,Type *result) {
    if (!expr || expr->kind!=N_INT || !same_type(expr->type,result)) return 3;
    return expr->value==UINT32_MAX ? 0 : expr->value<=1 ? (unsigned)expr->value+1 : 3;
}

/* Two ordered if-return statements. Bind both operands independently.
 * In the loop they name the two loaded elements. At exhaustion they
 * must be lengths of the original parameters. */
static bool order_exits(Node *stmt,Node *a,Node *b,Type *cursor,Type *result,unsigned *r) {
    for (unsigned j=0;j<2;j++,stmt=stmt->next) {
        if (!stmt || stmt->kind!=N_IF || node_extra(stmt)->other || !stmt->body) return false;
        Node *ret=stmt->body->body;
        if (!ret || ret->kind!=N_RETURN || ret->next ||
            (r[6+j]=order_literal(ret->left,result))>2) return false;
        Node *test=stmt->left;
        unsigned k=0;
        while (k<6 && !op(test,comparisons[k])) k++;
        if (k==6) return false;
        r[j*3+1]=k;
        for (unsigned side=0;side<2;side++) {
            Node *arg=side ? test->right : test->left;
            bool first=cursor ? length_of(arg,a,cursor) : ref(arg,a);
            if (!first && !(cursor ? length_of(arg,b,cursor) : ref(arg,b))) return false;
            r[j*3+side*2]=!first;
        }
    }
    return true;
}

static bool compare_loop(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_PURE) || !(fn->flags&F_TERMINATES)) return false;
    Node *a=node_extra(fn)->params,*b=a ? a->next : NULL,*i=fn->body ? fn->body->body : NULL;
    Type *result=fn->type->elem;
    if (!b || b->next || a->type->kind!=TY_SLICE || a->type->flags ||
        !same_type(a->type,b->type) || result->kind!=TY_INT || strcmp(result->name,"i32") ||
        !i || i->kind!=N_LOCAL) return false;
    unsigned *r=d->branch;
    Type *elem=a->type->elem,*cursor=i->type;
    if (!integer_width(elem) || !strcmp(elem->name,"isize") || cursor->kind!=TY_INT ||
        strcmp(cursor->name,"usize") || cursor->bits!=64 || cursor->is_signed ||
        !scan_literal(i->left,cursor,r)) return false;

    Node *range=node_extra(fn)->clauses,*zero=range ? range->next : NULL;
    if (!zero || zero->next || range->kind!=N_ENSURES || zero->kind!=N_ENSURES ||
        !op(range->left,"&&") || !op(zero->left,"||")) return false;
    Node *lo=range->left->left,*hi=range->left->right;
    Node *nz=zero->left->left,*eq=zero->left->right;
    if (!op(lo,"<=") || order_literal(lo->left,result)!=0 || !ref(lo->right,NULL) ||
        !op(hi,"<=") || !ref(hi->left,NULL) || order_literal(hi->right,result)!=2 ||
        !op(nz,"!=") || !ref(nz->left,NULL) || order_literal(nz->right,result)!=1 ||
        !op(eq,"==") || !length_of(eq->left,a,cursor) || !length_of(eq->right,b,cursor))
        return false;

    Node *loop=i->next;
    if (!loop || loop->kind!=N_WHILE || !loop->body || !op(loop->left,"&&")) return false;
    Node *inv=node_extra(loop)->clauses,*dec=inv ? inv->next : NULL;
    if (!dec || dec->next || inv->kind!=N_INVARIANT || !op(inv->left,"&&") ||
        dec->kind!=N_DECREASES || !op(dec->left,"-") || !ref(dec->left->right,i) ||
        !same_type(dec->left->type,cursor)) return false;
    r[4]=length_of(dec->left->left,b,cursor);
    if (!r[4] && !length_of(dec->left->left,a,cursor)) return false;
    r[5]=cursor->bits;
    Node *x=loop->body->body,*y=x ? x->next : NULL;
    for (unsigned j=0;j<2;j++) {
        Node *slice=j ? b : a,*load=j ? y : x;
        Node *test=j ? loop->left->right : loop->left->left;
        Node *bound=j ? inv->left->right : inv->left->left;
        r[1+j]=op(test,"<=");
        if ((!r[1+j] && !op(test,"<")) || !ref(test->left,i) ||
            !length_of(test->right,slice,cursor) || !op(bound,"<=") ||
            !ref(bound->left,i) || !length_of(bound->right,slice,cursor) ||
            !load || load->kind!=N_LOCAL || !same_type(load->type,elem) ||
            !load->left || load->left->kind!=N_INDEX || !ref(load->left->left,slice) ||
            !ref(load->left->right,i) || !same_type(load->left->type,elem)) return false;
    }
    if (!order_exits(y->next,x,y,NULL,result,r+6) ||
        !order_exits(loop->next,a,b,cursor,result,r+14)) return false;
    Node *step=y->next->next->next,*last=loop->next->next->next;
    if (!step || step->next || step->kind!=N_ASSIGN || !ref(step->left,i) ||
        !op(step->right,"+") || !same_type(step->right->type,cursor)) return false;
    r[23]=ref(step->right->right,i);
    if (!ref(r[23] ? step->right->right : step->right->left,i) ||
        !scan_literal(r[23] ? step->right->left : step->right->right,cursor,&r[3]) ||
        !last || last->next || last->kind!=N_RETURN ||
        (r[22]=order_literal(last->left,result))>2) return false;
    d->width=elem->bits;
    d->signed_type=elem->is_signed;
    d->rule=COMPARE;
    return true;
}

/* Bind the checked Result constructor, including its nominal error type.
 * A return of another expression of the same type is outside this rule. */
static Node *result_payload(Node *stmt,Type *result,bool ok) {
    if (!stmt || stmt->kind!=N_RETURN || stmt->next) return NULL;
    Node *tag=stmt->left;
    if (!tag || tag->kind!=N_VARIANT || !same_type(tag->type,result) ||
        tag->value!=ok || strcmp(tag->name,ok ? "Ok" : "Err") ||
        !tag->args || tag->args->next ||
        !same_type(tag->args->type,ok ? result->elem : result->error)) return NULL;
    return tag->args;
}

static bool byte_index(Node *index,Node *bytes,Node *offset,unsigned j,unsigned *r) {
    if (!index || index->kind!=N_INDEX || !ref(index->left,bytes) ||
        !same_type(index->type,bytes->type->elem)) return false;
    Node *at=index->right;
    if (!j) return ref(at,offset);
    return op(at,"+") && same_type(at->type,offset->type) && ref(at->left,offset) &&
        scan_literal(at->right,offset->type,r+9+j);
}

/* Bind every store, in order, before accepting a final Ok. Fields
 * 13..16 are divisors, 17..20 moduli, 21 the returned displacement.
 * Field 22 distinguishes a missing division from an explicit /1.
 * Neither a claimed endian order nor a safe interval is assumed here. */
static bool byte_stores(Node *s,Node *fn,ProofData *d) {
    Node *bytes=node_extra(fn)->params,*offset=bytes->next,*value=offset->next;
    Type *word=value->type,*pos=offset->type;
    unsigned *r=d->branch,n=word->bits/8;
    for (unsigned j=0;j<n;j++,s=s->next) {
        if (!s || s->kind!=N_ASSIGN || !byte_index(s->left,bytes,offset,j,r) ||
            !s->right || s->right->kind!=N_CAST ||
            !same_type(s->right->type,bytes->type->elem)) return false;
        Node *digit=s->right->left;
        if (!op(digit,"%") || !same_type(digit->type,word) ||
            !scan_literal(digit->right,word,r+17+j)) return false;
        Node *term=digit->left;
        if (ref(term,value)) r[13+j]=1;
        else {
            if (!op(term,"/") || !same_type(term->type,word) || !ref(term->left,value) ||
                !scan_literal(term->right,word,r+13+j)) return false;
            r[22]|=1u<<j;
        }
    }
    Node *next=result_payload(s,fn->type->elem,true);
    if (!op(next,"+") || !same_type(next->type,pos) || !ref(next->left,offset) ||
        !scan_literal(next->right,pos,r+21)) return false;
    r[8]=r[13]==1;
    d->width=word->bits;
    d->rule=BYTE_WRITE;
    return true;
}

static bool byte_codec(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_TERMINATES) || node_extra(fn)->clauses) return false;
    Type *result=fn->type->elem;
    Node *bytes=node_extra(fn)->params,*offset=bytes ? bytes->next : NULL;
    if (result->kind!=TY_RESULT || result->error->kind!=TY_ENUM ||
        !offset || bytes->type->kind!=TY_SLICE ||
        bytes->type->elem->kind!=TY_INT || strcmp(bytes->type->elem->name,"u8")) return false;
    bool writing=bytes->type->flags==F_MUT;
    Node *value=offset->next;
    Type *word=result->elem,*pos=offset->type;
    if (writing) {
        if (!value || value->next || !same_type(result->elem,pos) ||
            fn->type->effects.inferred!=EFFECT_EXTERNAL) return false;
        word=value->type;
    } else if (value || bytes->type->flags || !(fn->flags&F_PURE)) return false;
    if (word->kind!=TY_INT || word->is_signed || (word->bits!=16 && word->bits!=32) ||
        pos->kind!=TY_INT || strcmp(pos->name,"usize") || pos->bits!=64 || pos->is_signed)
        return false;
    Node *error=result->error->decl;
    if (!error || error->kind!=N_ENUM || !node_module(error) || !node_extra(error)->params) return false;
    Node *invalid=node_extra(error)->params,*short_read=invalid->next;
    if (!short_read || short_read->next || invalid->value || short_read->value!=1 ||
        strcmp(invalid->name,"InvalidOffset") || strcmp(short_read->name,"Truncated")) return false;

    /* Each guard records the operator, operand order and actual Err member.
     * Require the subtraction to be inside the second guard only. */
    unsigned *r=d->branch;
    Node *s=fn->body ? fn->body->body : NULL;
    for (unsigned j=0;j<2;j++,s=s->next) {
        if (!s || s->kind!=N_IF || node_extra(s)->other || !s->body) return false;
        Node *payload=result_payload(s->body->body,result,false);
        if (!payload || payload->kind!=N_DOT ||
            (payload->binding!=invalid && payload->binding!=short_read)) return false;
        Node *test=s->left;
        unsigned *g=r+3*j;
        while (g[0]<6 && !op(test,comparisons[g[0]])) g[0]++;
        if (g[0]==6) return false;
        g[1]=j ? test->left->kind==N_INT : length_of(test->left,bytes,pos);
        g[2]=payload->binding==short_read;
        Node *lhs=g[1] ? test->right : test->left,*rhs=g[1] ? test->left : test->right;
        if (j==0) {
            if (!ref(lhs,offset) || !length_of(rhs,bytes,pos)) return false;
        } else if (!op(lhs,"-") || !same_type(lhs->type,pos) ||
                   !length_of(lhs->left,bytes,pos) || !ref(lhs->right,offset) ||
                   !scan_literal(rhs,pos,r+6)) return false;
    }
    r[7]=pos->bits;
    unsigned n=word->bits/8;
    if (writing) return byte_stores(s,fn,d);
    Node *loads[4];
    for (unsigned j=0;j<n;j++,s=s->next) {
        if (!s || s->kind!=N_LOCAL || !same_type(s->type,word) ||
            !s->left || s->left->kind!=N_CAST || !same_type(s->left->type,word)) return false;
        if (!byte_index(s->left->left,bytes,offset,j,r)) return false;
        loads[j]=s;
    }
    /* Unroll the left-associated Horner expression in reverse, binding
     * every digit to a load and recording the literal of each product. */
    Node *fold=result_payload(s,result,true);
    if (!fold) return false;
    for (unsigned k=n;k>0;k--) {
        Node *digit=fold;
        if (k>1) {
            if (!op(fold,"+") || !same_type(fold->type,word) ||
                !op(fold->left,"*") || !same_type(fold->left->type,word) ||
                !scan_literal(fold->left->right,word,r+17+k-2)) return false;
            digit=fold->right;
            fold=fold->left->left;
        }
        unsigned index=0;
        while (index<n && !ref(digit,loads[index])) index++;
        if (index==n) return false;
        r[13+k-1]=index;
    }
    /* Propose significance from the top digit. Replay must account for
     * every position and exact weight, independent of the function name. */
    r[8]=r[13]==n-1;
    d->width=word->bits;
    d->rule=BYTE_READ;
    return true;
}

/* Up to seven literal cuts followed by a default return. Store each
 * operator separately so even equivalent < and <= edits rebind the goal.
 * Unused fields are zero in a fresh ProofData. No source claim or cut
 * ordering is assumed merely because the program type-checks. */
static bool byte_partition(Node *fn,ProofData *d) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_PURE) || !(fn->flags&F_TERMINATES) ||
        !node_extra(fn)->params || node_extra(fn)->params->next || node_extra(fn)->params->type->kind!=TY_INT ||
        strcmp(node_extra(fn)->params->type->name,"u8")) return false;
    Type *t=fn->type->elem;
    if (t->kind!=TY_INT || t->is_signed || (!integer_width(t) && strcmp(t->name,"usize")))
        return false;
    Node *post=node_extra(fn)->clauses;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"&&")) return false;
    Node *lo=post->left->left,*hi=post->left->right;
    unsigned *r=d->branch;
    if (!op(lo,"<=") || !ref(lo->right,NULL) || !scan_literal(lo->left,t,&r[1]) ||
        !op(hi,"<=") || !ref(hi->left,NULL) || !scan_literal(hi->right,t,&r[2])) return false;
    r[3]=!strcmp(t->name,"usize");
    Node *n=fn->body ? fn->body->body : NULL;
    unsigned at=4;
    while (n && n->kind==N_IF) {
        if (at>=25 || node_extra(n)->other || !n->body ||
            (!op(n->left,"<") && !op(n->left,"<=")) || !ref(n->left->left,node_extra(fn)->params) ||
            !scan_literal(n->left->right,node_extra(fn)->params->type,&r[at+1])) return false;
        Node *ret=n->body->body;
        if (!ret || ret->next || ret->kind!=N_RETURN ||
            !scan_literal(ret->left,t,&r[at+2])) return false;
        r[at]=op(n->left,"<=");
        at+=3;
        n=n->next;
    }
    if (at==4 || !n || n->next || n->kind!=N_RETURN || !scan_literal(n->left,t,&r[at]))
        return false;
    r[0]=(at-4)/3;
    d->width=t->bits;
    d->rule=PARTITION;
    return true;
}

/* Only the checked binding can identify the referenced declaration.
 * Each term is an input (0,1) or a previous call result (2..9).
 * Collect every argument in evaluation order before its enclosing call. */
static ProofData *ordered_function(ProofGraph *,Node *,unsigned);

static bool ordered_term(ProofGraph *g,ProofData *d,Node *term,unsigned depth,
                         unsigned nesting,unsigned *result) {
    Node *x=node_extra(d->subject)->params;
    if (ref(term,x)) { *result=0; return true; }
    if (ref(term,x->next)) { *result=1; return true; }
    if (nesting>=CALLS || !term || term->kind!=N_CALL || node_extra(term)->type_args ||
        !term->left || (term->left->kind!=N_ID && term->left->kind!=N_DOT) ||
        !term->args || !term->args->next || term->args->next->next) return false;
    Node *fn=term->left->binding;
    if (!fn || fn->kind!=N_FUNC || !node_module(fn) || !same_type(d->subject->type->elem,term->type) ||
        !same_type(fn->type->elem,term->type)) return false;
    unsigned lo,hi;
    if (!ordered_term(g,d,term->args,depth,nesting+1,&lo) ||
        !ordered_term(g,d,term->args->next,depth,nesting+1,&hi)) return false;
    unsigned row=d->branch[0];
    if (row>=CALLS) return false;
    ProofData *callee=ordered_function(g,fn,depth+1);
    if (!callee) return false;
    d->callee[row]=callee;
    unsigned first=0;
    while (d->callee[first]!=callee) ++first;
    d->branch[1+3*row]=first+1;
    d->branch[2+3*row]=lo;
    d->branch[3+3*row]=hi;
    ++d->branch[0];
    *result=row+2;
    return true;
}

/* Intern by declaration, not by name. Acyclic postorder makes every
 * premise available strictly before its first consumer, even in a diamond. */
static ProofData *ordered_function(ProofGraph *g,Node *fn,unsigned depth) {
    for (unsigned i=0;i<g->count;i++)
        if (g->entries[i].subject==fn) return &g->entries[i];
    if (depth>=FUNCTIONS || g->count>=FUNCTIONS || !ordered_signature(fn)) return NULL;
    for (unsigned i=0;i<depth;i++) if (g->active[i]==fn) return NULL;
    g->active[depth]=fn;
    ProofData d={.subject=fn};
    if (!quotient(fn,&d)) {
        Node *stmt=fn->body ? fn->body->body : NULL;
        unsigned result;
        if (!stmt || stmt->next || stmt->kind!=N_RETURN ||
            !ordered_term(g,&d,stmt->left,depth,0,&result) ||
            !d.branch[0] || result!=d.branch[0]+1) return NULL;
        d.width=fn->type->elem->bits;
        d.rule=COMPOSE;
    }
    if (g->count>=FUNCTIONS) return NULL;
    g->entries[g->count]=d;
    return &g->entries[g->count++];
}

/* Equality uses the stronger conclusion of a replayed comparison, not
 * the callee's declared (one-way) postcondition. Extract both functions
 * and the actual argument bindings even for a qualified imported call. */
static ProofData *slice_equality(ProofGraph *g,Node *fn) {
    if (!fn || node_extra(fn)->type_params || node_extra(fn)->generic_origin || (fn->flags&F_ASYNC) ||
        !(fn->flags&F_PURE) || !(fn->flags&F_TERMINATES) ||
        fn->type->elem->kind!=TY_BOOL) return NULL;
    Node *a=node_extra(fn)->params,*b=a ? a->next : NULL;
    Node *guard=fn->body ? fn->body->body : NULL,*last=guard ? guard->next : NULL;
    if (!b || b->next || !last || last->next || last->kind!=N_RETURN ||
        guard->kind!=N_IF || node_extra(guard)->other || !guard->body) return NULL;
    Node *early=guard->body->body,*test=last->left;
    if (!early || early->next || early->kind!=N_RETURN || !early->left ||
        early->left->kind!=N_BOOL || (!op(test,"==") && !op(test,"!="))) return NULL;
    ProofData *child=&g->entries[0],*d=&g->entries[1];
    unsigned *r=d->branch;
    r[8]=test->right->kind==N_CALL;
    Node *call=r[8] ? test->right : test->left;
    if (call->kind!=N_CALL || node_extra(call)->type_args || !call->left ||
        (call->left->kind!=N_ID && call->left->kind!=N_DOT) ||
        !call->args || !call->args->next || call->args->next->next) return NULL;
    Node *target=call->left->binding;
    if (!target || target->kind!=N_FUNC || !node_module(target) || target==fn ||
        !compare_loop(target,child) || !same_type(call->type,target->type->elem) ||
        !same_type(a->type,node_extra(target)->params->type) || !same_type(b->type,a->type)) return NULL;
    Type *cursor=target->body->body->type;
    Node *post=node_extra(fn)->clauses;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"||") ||
        !negation(post->left->left,NULL) || !op(post->left->right,"==") ||
        !length_of(post->left->right->left,a,cursor) ||
        !length_of(post->left->right->right,b,cursor)) return NULL;

    while (r[1]<6 && !op(guard->left,comparisons[r[1]])) r[1]++;
    if (r[1]==6) return NULL;
    for (unsigned j=0;j<2;j++) {
        Node *len=j ? guard->left->right : guard->left->left;
        r[2*j]=length_of(len,b,cursor);
        if (!r[2*j] && !length_of(len,a,cursor)) return NULL;
        r[4+j]=binder(fn,j ? call->args->next : call->args);
        if (r[4+j]>1) return NULL;
    }
    r[3]=(unsigned)early->left->value;
    r[6]=op(test,"!=") ? 5 : 4;
    r[7]=order_literal(r[8] ? test->left : test->right,call->type);
    if (r[7]>2) return NULL;
    child->subject=target;
    d->callee[0]=child;
    d->subject=fn;
    d->rule=EQUAL;
    d->width=child->width;
    d->signed_type=child->signed_type;
    g->count=2;
    return d;
}

/* Typed, straight-line arithmetic. The host exports the expression graph,
 * not any simplified value, proposed bound or symbolic verdict. Operand 0
 * carries two raw literal limbs, 1/2 name inputs, 3 denotes the result in
 * postconditions and 4+i denotes the ith checked operation in postorder. */
static bool affine_atom(ProofData *d,Node *n,bool post,unsigned *out) {
    Node *fn=d->subject;
    if (!n || !same_type(n->type,fn->type->elem)) return false;
    if (n->kind==N_INT) {
        uint64_t bits=n->value&((UINT64_C(1)<<d->width)-1);
        out[1]=(unsigned)(bits>>16);
        out[2]=(unsigned)(bits&65535);
    } else if (ref(n,node_extra(fn)->params)) out[0]=1;
    else if (node_extra(fn)->params->next && ref(n,node_extra(fn)->params->next)) out[0]=2;
    else if (post && ref(n,NULL)) out[0]=3;
    else return false;
    return true;
}

/* Preserve both comparison order and conjunction/contract boundaries.
 * One shape bit in prefix order per node, after a leading sentinel. */
static bool affine_clause(ProofData *d,Node *test,bool post,unsigned *shape) {
    Affine *a=d->affine;
    unsigned *count=post ? &a->posts : &a->pres;
    unsigned limit=post ? POST : PRE;
    if (*count>=limit || *shape>=(1u<<(2*limit-1))) return false;
    *shape*=2;
    if (op(test,"&&")) {
        ++*shape;
        return affine_clause(d,test->left,post,shape) && affine_clause(d,test->right,post,shape);
    }
    unsigned *line=a->lines[(post ? PRE+OPS : 0)+*count];
    unsigned k=0;
    while (k<5 && !op(test,comparisons[k])) ++k;
    if (k>=5 || (!post && k==4) || !affine_atom(d,test->left,post,line+1) ||
        !affine_atom(d,test->right,post,line+4)) return false;
    if (post) {
        if ((line[1]==3)==(line[4]==3)) return false;
        a->bounds+=1+(k==4);
        if (a->bounds>POST) return false;
    } else if (!line[1] && !line[4]) return false;
    line[0]=k;
    ++*count;
    return true;
}

static bool affine_expr(ProofData *d,Node *n,unsigned depth,unsigned *out) {
    Affine *a=d->affine;
    if (!n || !same_type(n->type,d->subject->type->elem)) return false;
    if (affine_atom(d,n,false,out)) return true;
    if (n->kind==N_ID) {
        for (unsigned i=0;i<a->ops;i++)
            if (a->local[i] && ref(n,a->local[i])) { out[0]=4+i; return true; }
        return false;
    }
    if (depth>=OPS || (!op(n,"+") && !op(n,"-"))) return false;
    unsigned line[7]={op(n,"+") ? 5 : 6};
    if (!affine_expr(d,n->left,depth+1,line+1) || !affine_expr(d,n->right,depth+1,line+4) ||
        a->ops>=OPS) return false;
    memcpy(a->lines[PRE+a->ops],line,sizeof line);
    out[0]=4+a->ops++;
    return true;
}

static bool affine_function(ProofGraph *g,Node *fn) {
    if (!fn || node_extra(fn)->generic_origin || node_extra(fn)->type_params || (fn->flags&F_ASYNC) ||
        !node_extra(fn)->params || (node_extra(fn)->params->next && node_extra(fn)->params->next->next)) return false;
    Type *t=fn->type->elem;
    if (!integer_width(t) || t->bits>32 || !same_type(node_extra(fn)->params->type,t) ||
        (node_extra(fn)->params->next && !same_type(node_extra(fn)->params->next->type,t))) return false;
    /* Discard any partial dependency walk from older rule recognition. */
    memset(g,0,sizeof *g);
    ProofData *d=g->entries;
    Affine *a=d->affine=&g->affine;
    d->subject=fn;
    d->rule=AFFINE;
    d->width=t->bits;
    d->signed_type=t->is_signed;
    a->arity=node_extra(fn)->params->next ? 2 : 1;
    for (Node *q=node_extra(fn)->clauses;q;q=q->next) {
        bool post=q->kind==N_ENSURES;
        if ((!post && (q->kind!=N_REQUIRES || a->posts)) || a->clauses>=PRE+POST) return false;
        unsigned *shape=&a->shapes[a->clauses++];
        *shape=1;
        if (!affine_clause(d,q->left,post,shape)) return false;
    }
    if (!a->posts) return false;
    Node *s=fn->body ? fn->body->body : NULL;
    while (s && s->kind==N_LOCAL) {
        unsigned out[3]={0},before=a->ops;
        if (!same_type(s->type,t) || !affine_expr(d,s->left,0,out) || a->ops==before)
            return false;
        a->local[a->ops-1]=s;
        s=s->next;
    }
    unsigned result[3]={0};
    if (!s || s->kind!=N_RETURN || s->next || !affine_expr(d,s->left,0,result) ||
        result[0]<4) return false;
    a->result=result[0];
    return true;
}

/* Pure total predicates on a single byte. The goal carries the expression
 * in postfix order. Leaf comparisons retain their literal and operator.
 * Both operands of && and || must be total, even on a skipped path.
 * No predicate may invoke a callee with any other argument binding. */
enum { P_AND=6, P_OR, P_NOT, P_CALL };
static bool predicate_expr(ProofData *d,Node *x,Node *n,Node **targets,unsigned depth) {
    if (depth>=TOKENS || !n || !n->type || n->type->kind!=TY_BOOL) return false;
    unsigned k=0,value=0;
    if (op(n,"&&") || op(n,"||")) {
        k=op(n,"&&") ? P_AND : P_OR;
        if (!predicate_expr(d,x,n->left,targets,depth+1) ||
            !predicate_expr(d,x,n->right,targets,depth+1)) return false;
    } else if (n->kind==N_UNARY && !strcmp(n->name,"!")) {
        k=P_NOT;
        if (!predicate_expr(d,x,n->left,targets,depth+1)) return false;
    } else if (n->kind==N_CALL) {
        if (d->uses>=CALLS || node_extra(n)->type_args || !n->left ||
            (n->left->kind!=N_ID && n->left->kind!=N_DOT) ||
            !n->left->binding || n->left->binding->kind!=N_FUNC ||
            !ref(n->args,x) || n->args->next) return false;
        k=P_CALL;
        value=d->uses++;
        targets[value]=n->left->binding;
    } else {
        while (k<6 && !op(n,comparisons[k])) ++k;
        if (k==6 || !ref(n->left,x) || n->right->kind!=N_INT ||
            !same_type(n->right->type,x->type) || n->right->value>255) return false;
        value=(unsigned)n->right->value;
    }
    if (d->tokens>=TOKENS) return false;
    d->token[d->tokens][0]=k;
    d->token[d->tokens++][1]=value;
    return true;
}

/* Intern completed definitions by resolved identity. Only previous
 * vertices can be premises. A cycle or an unsupported child excludes
 * the whole candidate, even if Boolean simplification could hide it. */
static ProofData *predicate(ProofGraph *g,Node *fn,unsigned depth) {
    if (!fn || !node_module(fn) || !fn->name || !fn->body || node_extra(fn)->type_params ||
        node_extra(fn)->generic_origin || node_extra(fn)->clauses || (fn->flags&F_ASYNC) ||
        fn->type->elem->kind!=TY_BOOL || fn->type->effects.inferred ||
        !node_extra(fn)->params || node_extra(fn)->params->next) return NULL;
    Type *t=node_extra(fn)->params->type;
    if (t->kind!=TY_INT || t->bits!=8 || t->is_signed) return NULL;
    for (unsigned i=0;i<g->count;i++)
        if (g->entries[i].subject==fn) return &g->entries[i];
    if (depth>=FUNCTIONS || g->count>=FUNCTIONS) return NULL;
    for (unsigned i=0;i<depth;i++) if (g->active[i]==fn) return NULL;
    g->active[depth]=fn;
    Node *stmt=fn->body->body,*targets[CALLS];
    ProofData d={.subject=fn,.rule=PREDICATE,.width=8};
    if (!stmt || stmt->kind!=N_RETURN || stmt->next ||
        !predicate_expr(&d,node_extra(fn)->params,stmt->left,targets,0)) return NULL;
    for (unsigned i=0;i<d.uses;i++) {
        d.callee[i]=predicate(g,targets[i],depth+1);
        if (!d.callee[i]) return NULL;
    }
    if (g->count>=FUNCTIONS) return NULL;
    g->entries[g->count]=d;
    return &g->entries[g->count++];
}

/* Goal fields 3..5 hold the guard count, modulus (256 = no reduction)
 * and error enum size (0 = plain u8). Each exit carries seven fields:
 * join, left test and constant, right test and constant, value op and
 * constant. All references must resolve to the same immutable byte. */
static bool map_test(Node *test,Node *x,unsigned *r) {
    unsigned k=0;
    while (k<6 && !op(test,comparisons[k])) k++;
    r[0]=k;
    return k<6 && ref(test->left,x) && scan_literal(test->right,x->type,r+1);
}

static bool map_exit(Node *stmt,Type *result,Node *x,unsigned *r) {
    if (!stmt || stmt->kind!=N_RETURN || stmt->next) return false;
    Node *n=stmt->left;
    if (result->kind==TY_RESULT) {
        Node *err=result_payload(stmt,result,false);
        if (err) {
            if (err->kind!=N_DOT) return false;
            for (Node *m=node_extra(result->error->decl)->params;m;m=m->next)
                if (err->binding==m) { r[0]=6; r[1]=(unsigned)m->value; return true; }
            return false;
        }
        n=result_payload(stmt,result,true);
    }
    if (!n || !same_type(n->type,x->type)) return false;
    if (ref(n,x)) return true;
    if (scan_literal(n,x->type,r+1)) { r[0]=1; return true; }
    if (!op(n,"+") && !op(n,"-")) return false;
    bool reverse=ref(n->right,x);
    r[0]=(op(n,"+") ? 2 : 4)+reverse;
    return (reverse || ref(n->left,x)) &&
           scan_literal(reverse ? n->left : n->right,x->type,r+1);
}

static bool byte_map(Node *fn,ProofData *d) {
    if (!fn || !fn->body || node_extra(fn)->type_params || node_extra(fn)->generic_origin ||
        node_extra(fn)->clauses || (fn->flags&F_ASYNC) || fn->type->effects.inferred ||
        !node_extra(fn)->params || node_extra(fn)->params->next) return false;
    Node *x=node_extra(fn)->params,*s=fn->body->body;
    Type *byte=x->type,*result=fn->type->elem;
    if (byte->kind!=TY_INT || byte->is_signed || byte->bits!=8) return false;
    ProofData goal={.subject=fn,.width=8,.rule=BYTE_MAP};
    unsigned *r=goal.map;
    if (result->kind==TY_RESULT) {
        if (!same_type(result->elem,byte) || result->error->kind!=TY_ENUM) return false;
        Node *error=result->error->decl;
        if (!error || !node_module(error) || error->kind!=N_ENUM || !node_extra(error)->params) return false;
        for (Node *m=node_extra(error)->params;m;m=m->next) {
            if (r[2]>=256 || m->value!=r[2]) return false;
            r[2]++;
        }
        goal.rule=RESULT_MAP;
    } else if (!same_type(result,byte)) return false;
    r[1]=256;
    if (s && s->kind==N_LOCAL) {
        if (!same_type(s->type,byte) || !op(s->left,"%") ||
            !same_type(s->left->type,byte) || !ref(s->left->left,x) ||
            !scan_literal(s->left->right,byte,r+1) || r[1]>=256) return false;
        x=s;
        s=s->next;
    }
    unsigned *exit=r+3;
    for (;s && s->kind==N_IF;s=s->next,exit+=7) {
        if (r[0]>=7 || node_extra(s)->other || !s->body || !map_exit(s->body->body,result,x,exit+5))
            return false;
        Node *test=s->left;
        if (op(test,"&&") || op(test,"||")) {
            exit[0]=op(test,"&&") ? 1 : 2;
            if (!map_test(test->right,x,exit+3)) return false;
            test=test->left;
        }
        if (!map_test(test,x,exit+1)) return false;
        r[0]++;
    }
    if (!r[0] || !map_exit(s,result,x,exit+5)) return false;
    exit[0]=3;
    *d=goal;
    return true;
}

/* First rejected byte, starting at an argument. A bounded start has
 * an explicit precondition and an unchanged entry binder. A clamped
 * start is the cursor itself and must return length on overflow. */
static bool prefix_range(Node *range,Node *slice,Node *start,Node *i) {
    if (!op(range,"&&")) return false;
    Node *lo=range->left,*hi=range->right;
    return op(lo,"<=") && ref(lo->left,start) && ref(lo->right,i) &&
           op(hi,"<=") && ref(hi->left,i) && length_of(hi->right,slice,start->type);
}

static ProofData *prefix_scan(ProofGraph *g,Node *fn) {
    if (!fn || !fn->body || node_extra(fn)->type_params || node_extra(fn)->generic_origin ||
        (fn->flags&F_ASYNC) || fn->type->effects.inferred) return NULL;
    Node *slice=node_extra(fn)->params,*start=slice ? slice->next : NULL;
    Type *pos=fn->type->elem;
    if (!start || start->next || slice->type->kind!=TY_SLICE || slice->type->flags ||
        pos->kind!=TY_INT || strcmp(pos->name,"usize") || pos->bits!=64 || pos->is_signed ||
        !same_type(pos,start->type)) return NULL;
    Type *byte=slice->type->elem;
    if (byte->kind!=TY_INT || byte->is_signed || byte->bits!=8) return NULL;
    ProofData d={.rule=PREFIX,.width=8,.uses=1,.subject=fn};
    unsigned *r=d.branch;
    Node *first=fn->body->body,*i=start;
    if (!first) return NULL;
    Node *pre=node_extra(fn)->clauses;
    if (pre) {
        Node *post=pre->next;
        if (pre->kind!=N_REQUIRES || !op(pre->left,"<=") || !ref(pre->left->left,start) ||
            !length_of(pre->left->right,slice,pos) || !post || post->next ||
            post->kind!=N_ENSURES || !prefix_range(post->left,slice,start,NULL) ||
            first->kind!=N_LOCAL || !same_type(first->type,pos) || !ref(first->left,start))
            return NULL;
        i=first;
        r[2]=1; /* requires S<=L */
    } else {
        if (first->kind!=N_IF || node_extra(first)->other || !first->body) return NULL;
        Node *early=first->body->body,*test=first->left;
        while (r[2]<6 && !op(test,comparisons[r[2]])) r[2]++;
        if (r[2]>=6 || !ref(test->left,start) || !length_of(test->right,slice,pos) ||
            !early || early->next || early->kind!=N_RETURN ||
            !length_of(early->left,slice,pos)) return NULL;
        r[0]=1;
    }
    Node *loop=first->next;
    if (!loop || loop->kind!=N_WHILE || !loop->body || !op(loop->left,"&&")) return NULL;
    Node *guard=loop->left->left,*call=loop->left->right;
    if ((!op(guard,"<") && !op(guard,"<=")) || !ref(guard->left,i) ||
        !length_of(guard->right,slice,pos)) return NULL;
    r[1]=op(guard,"<=");
    if (call->kind==N_UNARY && !strcmp(call->name,"!")) {
        r[6]=1;
        call=call->left;
    }
    if (!call || call->kind!=N_CALL || node_extra(call)->type_args || !call->left ||
        (call->left->kind!=N_ID && call->left->kind!=N_DOT) ||
        !call->left->binding || call->left->binding->kind!=N_FUNC ||
        !call->args || call->args->next || call->args->kind!=N_INDEX ||
        !ref(call->args->left,slice) || !ref(call->args->right,i) ||
        !same_type(call->args->type,byte)) return NULL;
    if (pre) {
        Node *inv=node_extra(loop)->clauses,*variant=inv ? inv->next : NULL;
        if (!variant || variant->next || inv->kind!=N_INVARIANT ||
            !prefix_range(inv->left,slice,start,i) || variant->kind!=N_DECREASES ||
            !op(variant->left,"-") || !length_of(variant->left->left,slice,pos) ||
            !ref(variant->left->right,i) || !same_type(variant->left->type,pos)) return NULL;
    } else if (!cursor_clauses(loop,slice,i)) return NULL;
    Node *step=loop->body->body,*last=loop->next;
    if (!step || step->next || step->kind!=N_ASSIGN || !ref(step->left,i) ||
        !op(step->right,"+") || !ref(step->right->left,i) ||
        !same_type(step->right->type,pos) || !scan_literal(step->right->right,pos,r+3) ||
        !last || last->next || last->kind!=N_RETURN || !ref(last->left,i)) return NULL;
    r[5]=pos->bits;
    d.callee[0]=predicate(g,call->left->binding,0);
    if (!d.callee[0] || g->count>=FUNCTIONS) return NULL;
    g->entries[g->count]=d;
    return &g->entries[g->count++];
}

/* Flatten only a left-associated chain of checked u32 operations.
 * Field 3 is arity, 4 the optional local split, 5..8 the resolved
 * argument positions and 9..12 the source radix at each step (0 at
 * the initial cast). Keep repeated binders and mixed radices visible
 * for independent rejection in replay. */
static bool fold_word(Node *fn) {
    if (!fn || !fn->body || node_extra(fn)->type_params || node_extra(fn)->generic_origin ||
        (fn->flags&F_ASYNC) || fn->type->effects.inferred) return false;
    Type *word=fn->type->elem;
    return word->kind==TY_INT && word->bits==32 && !word->is_signed;
}

static bool byte_fold(Node *fn,ProofData *out) {
    if (!fold_word(fn) || node_extra(fn)->clauses) return false;
    unsigned count=0;
    for (Node *p=node_extra(fn)->params;p;p=p->next) {
        Type *t=p->type;
        if (++count>4 || t->kind!=TY_INT || t->bits!=8 || t->is_signed) return false;
    }
    if (count<2) return false;
    Type *word=fn->type->elem;
    Node *ret=fn->body->body,*local=NULL;
    if (ret && ret->kind==N_LOCAL) {
        if (!same_type(ret->type,word)) return false;
        local=ret;
        ret=ret->next;
    }
    if (!ret || ret->kind!=N_RETURN || ret->next) return false;
    ProofData d={.subject=fn,.rule=FOLD,.width=32};
    unsigned *r=d.branch;
    r[0]=count;
    Node *value=ret->left;
    for (unsigned i=count;i>0;) {
        if (local && ref(value,local)) {
            if (i==count) return false;
            r[1]=i;
            value=local->left;
            local=NULL;
        }
        i--;
        if (!value || !same_type(value->type,word)) return false;
        Node *digit=value;
        if (i) {
            if (!op(value,"+") || !op(value->left,"*") ||
                !same_type(value->left->type,word) ||
                !scan_literal(value->left->right,word,r+6+i)) return false;
            digit=value->right;
            value=value->left->left;
        }
        if (!digit || digit->kind!=N_CAST || !same_type(digit->type,word)) return false;
        unsigned pos=0;
        Node *param=node_extra(fn)->params;
        while (param && !ref(digit->left,param)) { pos++; param=param->next; }
        if (!param) return false;
        r[2+i]=pos;
    }
    if (local) return false; /* never drop an unreferenced initializer */
    *out=d;
    return true;
}

static Node *fold_target(Node *call) {
    if (!call || call->kind!=N_CALL || node_extra(call)->type_args || !call->left ||
        (call->left->kind!=N_ID && call->left->kind!=N_DOT) ||
        !call->left->binding || call->left->binding->kind!=N_FUNC) return NULL;
    return call->left->binding;
}

/* Compose two independently replayed dependencies. The precondition
 * bounds exactly the mapped input window, with subtraction protected
 * by short-circuit order. Argument zero may use a fresh local. */
static ProofData *mapped_fold(ProofGraph *g,Node *fn) {
    if (!fold_word(fn)) return NULL;
    Node *bytes=node_extra(fn)->params,*offset=bytes ? bytes->next : NULL;
    if (!offset || offset->next || bytes->type->kind!=TY_SLICE || bytes->type->flags)
        return NULL;
    Type *byte=bytes->type->elem,*pos=offset->type;
    if (byte->kind!=TY_INT || byte->bits!=8 || byte->is_signed ||
        pos->kind!=TY_INT || strcmp(pos->name,"usize") || pos->bits!=64 || pos->is_signed)
        return NULL;
    Node *pre=node_extra(fn)->clauses;
    if (!pre || pre->next || pre->kind!=N_REQUIRES || !op(pre->left,"&&")) return NULL;
    ProofData d={.subject=fn,.rule=MAPPED_FOLD,.width=32};
    unsigned *r=d.branch;
    r[3]=pos->bits;
    Node *first=pre->left->left,*second=pre->left->right;
    if (!op(first,"<=") || !ref(first->left,offset) || !length_of(first->right,bytes,pos) ||
        !op(second,">=") || !op(second->left,"-") || !same_type(second->left->type,pos) ||
        !length_of(second->left->left,bytes,pos) || !ref(second->left->right,offset) ||
        !scan_literal(second->right,pos,r+2)) return NULL;
    Node *ret=fn->body->body,*local=NULL;
    if (ret && ret->kind==N_LOCAL) {
        if (!same_type(ret->type,byte)) return NULL;
        local=ret;
        r[1]=1;
        ret=ret->next;
    }
    if (!ret || ret->next || ret->kind!=N_RETURN) return NULL;
    Node *fold=fold_target(ret->left),*map=NULL;
    if (!fold || !byte_fold(fold,&g->entries[1])) return NULL;
    for (Node *arg=ret->left->args;arg;arg=arg->next) {
        unsigned j=r[0]++;
        if (j>=4) return NULL;
        Node *value=arg;
        if (!j && local) {
            if (!ref(arg,local)) return NULL;
            value=local->left;
        }
        Node *target=fold_target(value);
        if (!target || (map && target!=map) || !value->args || value->args->next ||
            !byte_index(value->args,bytes,offset,j,r)) return NULL;
        map=target;
    }
    if (!byte_map(map,&g->entries[0]) || g->entries[0].rule!=BYTE_MAP) return NULL;
    d.callee[0]=&g->entries[0];
    d.callee[1]=&g->entries[1];
    g->entries[2]=d;
    g->count=3;
    return &g->entries[2];
}

/* Windows use an immutable byte slice and distinct start/end binders.
 * Keep every comparison and Boolean exit as a premise of replay. */
static bool window_op(Node *test,unsigned *out) {
    for (unsigned i=0;i<6;i++)
        if (op(test,comparisons[i])) { *out=i; return true; }
    return false;
}

static bool window_return(Node *stmt,unsigned *out) {
    if (!stmt || stmt->kind!=N_RETURN || stmt->next ||
        !stmt->left || stmt->left->kind!=N_BOOL) return false;
    *out=(unsigned)stmt->left->value;
    return true;
}

static bool window_guards(Node *test,Node *bytes,unsigned *limit,unsigned *order) {
    Node *start=bytes->next,*end=start->next;
    if (!op(test,"||")) return false;
    Node *a=test->left,*b=test->right;
    return window_op(a,limit) && ref(a->left,end) &&
        length_of(a->right,bytes,start->type) && window_op(b,order) &&
        ref(b->left,start) && ref(b->right,end);
}

/* Match a left-associated conjunction in evaluation order. The count
 * is independent of the stated length. Field triples carry the actual
 * displacement, comparison and expected byte. */
static bool literal_window(ProofData *d,Node *bytes,Node *guard) {
    Node *start=bytes->next,*end=start->next,*test=guard->left;
    unsigned *r=d->literal;
    r[5]=start->type->bits;
    if (!op(test,"||") || !window_guards(test->left,bytes,r,r+1) ||
        !window_op(test->right,r+2) || !op(test->right->left,"-") ||
        !same_type(test->right->left->type,start->type) ||
        !ref(test->right->left->left,end) || !ref(test->right->left->right,start) ||
        !scan_literal(test->right->right,start->type,r+3) ||
        !window_return(guard->body->body,r+4)) return false;
    Node *expr=guard->next->left,*terms[16];
    while (op(expr,"&&")) {
        if (r[6]>=15) return false;
        terms[r[6]++]=expr->right;
        expr=expr->left;
    }
    terms[r[6]++]=expr;
    for (unsigned j=0;j<r[6];j++) {
        unsigned *t=r+7+3*j;
        Node *term=terms[r[6]-1-j];
        if (!window_op(term,t+1) || !scan_literal(term->right,bytes->type->elem,t+2))
            return false;
        Node *read=term->left;
        if (!read || read->kind!=N_INDEX || !ref(read->left,bytes) ||
            !same_type(read->type,bytes->type->elem)) return false;
        Node *at=read->right;
        if (!j) {
            if (!ref(at,start)) return false;
        } else if (!op(at,"+") || !ref(at->left,start) || !same_type(at->type,start->type) ||
                   !scan_literal(at->right,start->type,t)) return false;
    }
    d->rule=LITERAL_WINDOW;
    return true;
}

/* Validate the entire loop, including its range guard and local load.
 * The postfix predicate describes rejection, not the accepted set.
 * Its free byte variable is the just-loaded local, never a parameter. */
static bool all_bytes(ProofGraph *g,ProofData *d,Node *bytes,Node *guard) {
    Node *start=bytes->next,*end=start->next,*i=guard->next;
    unsigned *r=d->branch;
    r[5]=start->type->bits;
    if (!window_guards(guard->left,bytes,r,r+2) || !window_return(guard->body->body,r+6) ||
        i->kind!=N_LOCAL || !same_type(i->type,start->type) || !ref(i->left,start)) return false;
    Node *loop=i->next;
    if (!loop || loop->kind!=N_WHILE || !loop->body ||
        (!op(loop->left,"<") && !op(loop->left,"<=")) ||
        !ref(loop->left->left,i) || !ref(loop->left->right,end) ||
        !window_return(loop->next,r+8)) return false;
    r[1]=op(loop->left,"<=");
    Node *inv=node_extra(loop)->clauses,*variant=inv ? inv->next : NULL;
    if (!variant || variant->next || inv->kind!=N_INVARIANT || variant->kind!=N_DECREASES ||
        !op(inv->left,"&&") || !op(variant->left,"-") ||
        !ref(variant->left->left,end) || !ref(variant->left->right,i) ||
        !same_type(variant->left->type,start->type)) return false;
    Node *lo=inv->left->left,*hi=inv->left->right;
    if (!op(lo,"<=") || !ref(lo->left,i) || !ref(lo->right,end) ||
        !op(hi,"<=") || !ref(hi->left,end) || !length_of(hi->right,bytes,start->type))
        return false;
    Node *x=loop->body->body;
    if (!x || x->kind!=N_LOCAL || !same_type(x->type,bytes->type->elem) || !x->left ||
        x->left->kind!=N_INDEX || !ref(x->left->left,bytes) || !ref(x->left->right,i) ||
        !same_type(x->left->type,x->type)) return false;
    Node *branch=x->next,*targets[CALLS];
    if (!branch || branch->kind!=N_IF || node_extra(branch)->other || !branch->body ||
        !window_return(branch->body->body,r+7) ||
        !predicate_expr(d,x,branch->left,targets,0)) return false;
    Node *step=branch->next;
    if (!step || step->next || step->kind!=N_ASSIGN || !ref(step->left,i) ||
        !op(step->right,"+") || !same_type(step->right->type,start->type) ||
        !ref(step->right->left,i) || !scan_literal(step->right->right,start->type,r+3))
        return false;
    for (unsigned j=0;j<d->uses;j++) {
        d->callee[j]=predicate(g,targets[j],0);
        if (!d->callee[j]) return false;
    }
    d->rule=ALL_BYTES;
    return true;
}

static ProofData *window_match(ProofGraph *g,Node *fn) {
    if (!fn || !fn->body || node_extra(fn)->generic_origin || node_extra(fn)->type_params || node_extra(fn)->clauses ||
        (fn->flags&F_ASYNC) || fn->type->effects.inferred || fn->type->elem->kind!=TY_BOOL)
        return NULL;
    Node *bytes=node_extra(fn)->params,*start=bytes ? bytes->next : NULL,*end=start ? start->next : NULL;
    if (!end || end->next || bytes->type->kind!=TY_SLICE || bytes->type->flags) return NULL;
    Type *byte=bytes->type->elem,*pos=start->type;
    if (byte->kind!=TY_INT || byte->is_signed || byte->bits!=8 ||
        pos->kind!=TY_INT || pos->bits!=64 || pos->is_signed || strcmp(pos->name,"usize") ||
        !same_type(end->type,pos)) return NULL;
    Node *guard=fn->body->body;
    if (!guard || guard->kind!=N_IF || node_extra(guard)->other || !guard->body || !guard->next)
        return NULL;
    ProofData d={.subject=fn,.width=8};
    if (guard->next->kind==N_RETURN) {
        if (guard->next->next || !literal_window(&d,bytes,guard)) return NULL;
    } else if (!all_bytes(g,&d,bytes,guard)) return NULL;
    if (g->count>=FUNCTIONS) return NULL;
    g->entries[g->count]=d;
    return &g->entries[g->count++];
}

static ProofData *reconstruct(ProofGraph *g,Node *fn) {
    if (fn && fn->type->elem->kind==TY_FLOAT) {
        ProductGoal goal;
        if (!numerical_product(fn,&goal)) return NULL;
        ProofData *child=NULL;
        if (goal.call) {
            child=&g->entries[g->count++];
            child->subject=goal.call->left->binding;
            if (!numerical_product(child->subject,&child->product) ||
                child->product.operation!=NUM_PRODUCT) return NULL;
            child->rule=IEEE_PRODUCT;
            child->width=child->product.width;
        }
        ProofData *root=&g->entries[g->count++];
        root->subject=fn;
        root->product=goal;
        root->callee[0]=child;
        root->rule=child ? IEEE_PRODUCT_ADD : goal.operation==NUM_PRODUCT ? IEEE_PRODUCT :
                   goal.operation==NUM_FUSED ? IEEE_FMA : IEEE_MUL_ADD;
        root->width=goal.width;
        return root;
    }
    if (fn && fn->type->elem->kind==TY_BOOL) {
        ProofData *equal=slice_equality(g,fn);
        if (equal) return equal;
        memset(g,0,sizeof *g);
        if (node_extra(fn)->params && node_extra(fn)->params->next) return window_match(g,fn);
        return predicate(g,fn,0);
    }
    if (ordered_signature(fn)) {
        ProofData *ordered=ordered_function(g,fn,0);
        if (ordered) return ordered;
        memset(g,0,sizeof *g);
    }
    ProofData *d=g->entries;
    if (!(unsigned_pack(fn,d) || unsigned_sum(fn,d) || unsigned_field(fn,d) ||
          guarded_share(fn,d) || select_status(fn,d) ||
          select_range(fn,d) || select_pair(fn,d) || slice_loop(fn,d) ||
          fill_loop(fn,d) || compare_loop(fn,d) || byte_codec(fn,d) || byte_partition(fn,d) ||
          affine_function(g,fn) || byte_map(fn,d) || byte_fold(fn,d))) {
        memset(g,0,sizeof *g);
        if (fn && fn->type->elem->kind==TY_INT && fn->type->elem->bits==32)
            return mapped_fold(g,fn);
        return prefix_scan(g,fn);
    }
    d->subject=fn;
    g->count=1;
    return d;
}

static unsigned rows(ProofData *d) {
    if (d->rule==UNSIGNED_PACK) return 3+d->width/4;
    if (d->rule==UNSIGNED_FIELD) return 2+d->width/2;
    if (d->rule==LITERAL_WINDOW) return 13+d->literal[6];
    if (d->rule==FOLD) return 2*d->branch[0];
    if (d->rule==MAPPED_FOLD) return 18+d->branch[0];
    if (d->rule==AFFINE) return 1+2*d->affine->ops+d->affine->bounds;
    if (d->rule==BYTE_WRITE) return 13+4*(d->width/8);
    if (d->rule==BYTE_READ) return 7+3*(d->width/8);
    if (d->rule==COMPOSE) return d->branch[0];
    return d->rule==PARTITION ? d->branch[0]+1 : rules[d->rule].rows;
}

/* Unlike ordered calls, the equality proof has multiple rows per call. */
static unsigned calls(ProofData *d) {
    if (d->rule==MAPPED_FOLD) return 2;
    if (d->rule==EQUAL || d->rule==IEEE_PRODUCT_ADD) return 1;
    if (d->rule==PREDICATE || d->rule==PREFIX || d->rule==ALL_BYTES) return d->uses;
    return d->rule==COMPOSE ? rows(d) : 0;
}

static unsigned *affine_line(Affine *a,unsigned i) {
    if (i<a->pres) return a->lines[i];
    i-=a->pres;
    if (i<a->ops) return a->lines[PRE+i];
    return a->lines[PRE+OPS+i-a->ops];
}

static uint32_t read_fact(void *data, unsigned id, const uint64_t *args) {
    ProofData *d=data;
    if (id==GOAL) {
        if (args[0]==0) return d->width;
        if (args[0]==1) return d->divisor;
        if (args[0]==2) return d->rule;
        /* Only previously replayed declarations can supply positional
         * weights or mapped payloads to a caller. No evidence field can
         * redirect the map or fold binding. */
        if (d->rule==MAPPED_FOLD && args[0]>=32) {
            ProofData *map=d->callee[0],*fold=d->callee[1];
            if (!map->verified || map->rule!=BYTE_MAP || !fold->verified || fold->rule!=FOLD)
                return UINT32_MAX;
            if (args[0]==32) return fold->branch[0];
            if (args[0]==33) return fold->branch[7];
            if (args[0]>=34 && args[0]<34+fold->branch[0]) return fold->branch[args[0]-32];
            if (args[0]>=38 && args[0]<38+fold->branch[0]) return fold->steps[args[0]-38][3];
            if (args[0]>=100 && args[0]<188) {
                unsigned index=(unsigned)args[0]-100;
                return map->steps[index/4][index%4];
            }
            return UINT32_MAX;
        }
        if (d->rule==BYTE_MAP || d->rule==RESULT_MAP)
            return args[0]<6+7*(d->map[0]+1) ? d->map[args[0]-3] : UINT32_MAX;
        if (d->rule==LITERAL_WINDOW)
            return args[0]<10+3*d->literal[6] ? d->literal[args[0]-3] : UINT32_MAX;
        if (d->rule==PREDICATE || (d->rule==ALL_BYTES && args[0]>=20)) {
            unsigned base=d->rule==ALL_BYTES ? 20 : 3;
            if (args[0]==base) return d->tokens;
            if (args[0]==base+1) return d->uses;
            if (args[0]<base+2+2*d->tokens) {
                unsigned index=(unsigned)args[0]-base-2;
                return d->token[index/2][index%2];
            }
        }
        if (d->rule==PREDICATE || ((d->rule==PREFIX || d->rule==ALL_BYTES) && args[0]>=100)) {
            /* A dependency supplies its checked 16-bit limbs for the
             * same input. Never read a candidate or stale theorem. */
            if (args[0]>=100 && args[0]<100+16*d->uses) {
                unsigned index=(unsigned)args[0]-100;
                ProofData *child=d->callee[index/16];
                if (child->verified && child->rule==PREDICATE && child->width==8)
                    return child->steps[(index/4)%4][index%4];
            }
            return UINT32_MAX;
        }
        if (d->rule==AFFINE) {
            Affine *a=d->affine;
            const unsigned info[]={d->signed_type,a->arity,a->pres,a->ops,a->posts,a->result,rows(d)};
            if (args[0]<10) return info[args[0]-3];
            if (args[0]<10+7*(a->pres+a->ops+a->posts)) {
                unsigned at=(unsigned)args[0]-10;
                return affine_line(a,at/7)[at%7];
            }
            return UINT32_MAX;
        }
        if ((d->rule==FIRST && args[0]==9) || (d->rule==LOWER_BOUND && args[0]==10))
            return d->signed_type;
        /* A constructor, artifact or cache entry cannot assert this fact.
         * Supply only a theorem already replayed for this very program. */
        if (d->rule==EQUAL && (args[0]==28 || args[0]==29)) {
            ProofData *child=d->callee[0];
            if (!child->verified || child->rule!=COMPARE || child->width!=d->width ||
                child->signed_type!=d->signed_type) return UINT32_MAX;
            return args[0]==28 ? child->width : child->rule;
        }
        if (d->rule==COMPOSE && args[0]>=28 && args[0]<28+rows(d)) {
            ProofData *child=d->callee[args[0]-28];
            return child->verified ? child->width : UINT32_MAX;
        }
        if (args[0]>=3 && args[0]<3+rules[d->rule].fields) return d->branch[args[0]-3];
    }
    if (id==STEP && args[0]<rows(d) && args[1]<4) return d->steps[args[0]][args[1]];
    return UINT32_MAX;
}

static uint32_t offer(void *data, unsigned id, const uint64_t *args) {
    ProofData *d=data;
    if (id==GOAL) return read_fact(data,id,args);
    if (id!=STEP || d->offered>=rows(d)) return 2;
    for (unsigned j=0;j<4;j++) {
        if (args[j]>INT32_MAX) return 2;
        d->steps[d->offered][j]=(unsigned)args[j];
    }
    ++d->offered;
    return 0;
}

/* Time the two independent installed programs including their startup.
 * Ordinary replay never reads or executes the candidate constructor. */
static int solve(Context *c,ProofData *d,bool generate) {
    static const ToolService maker[]={
        [GOAL]={"io_goal",1},[STEP]={"io_offer",4},{0}
    };

    static const ToolService api[]={
        [GOAL]={"io_goal",1},[STEP]={"io_step",2},{0}
    };
    ReplayKernel *tool=generate ? d->constructor : d->kernel;
    ToolIO io={.invoke=generate ? offer : read_fact,.data=d,.services=tool->services};
    struct timespec begin,end;
    if (clock_gettime(CLOCK_MONOTONIC,&begin)) return 2;
    /* Numerical candidates use a different checked C100 program.
     * Recheck the selected profile even on a matching cache entry. */
    if (numerical_rule(d->rule)) {
        ProofData *child=d->callee[0];
        if (d->rule==IEEE_PRODUCT_ADD && (!child || !child->verified || child->rule!=IEEE_PRODUCT ||
            child->subject!=d->product.call->left->binding)) return 2;
        int result=numerical_replay(c,&d->product,d->steps,generate,
            child ? &child->product : NULL,child ? child->steps[1][3] : 0);
        if (clock_gettime(CLOCK_MONOTONIC,&end)) return 2;
        long long elapsed=(end.tv_sec-begin.tv_sec)*1000000000LL+end.tv_nsec-begin.tv_nsec;
        if (generate) d->derive_ns+=elapsed;
        else d->replay_ns+=elapsed;
        return result;
    }
    if (!tool->program) {
        tool->program=generate ? load_tool_source(&tool->context,"../tools/derive.c100",maker,&io,tool->source)
                               : load_tool_source(&tool->context,"../tools/cert.c100",api,&io,tool->source);
        tool->services=io.services;
    }
    int rc=2;
    if (tool->program) {
        /* Each invocation has its own fact buffer, interpreter and fuel. */
        Outcome out=evaluate_tool(&tool->context,tool->program->entry->decl,NULL,1000000,&io);
        if (!out.trap && out.value<=1) rc=(int)out.value;
    }
    if (clock_gettime(CLOCK_MONOTONIC,&end)) return 2;
    long long ns=(end.tv_sec-begin.tv_sec)*1000000000LL+end.tv_nsec-begin.tv_nsec;
    if (generate) d->derive_ns+=ns;
    else d->replay_ns+=ns;
    if (generate && !rc && d->offered!=rows(d)) return 2;
    return rc;
}

/* The rule fixes the row count. Enforce canonical decimal encodings, checked
 * integer conversion, exact field separators and complete consumption. */
static bool parse(ProofData *d, const char *data, size_t size,size_t *offset) {
    size_t at=*offset;
    for (unsigned i=0;i<rows(d);i++) {
        if (size-at<4 || memcmp(data+at,rules[d->rule].row,3) || data[at+3]!=' ') return false;
        at+=4;
        for (unsigned j=0;j<4;j++) {
            unsigned n=0;
            size_t start=at;
            while (at<size && data[at]>='0' && data[at]<='9') {
                unsigned v=(unsigned)(data[at++]-'0');
                if (n>((unsigned)INT32_MAX-v)/10) return false;
                n=n*10+v;
            }
            if (at==start || at==size || (at-start>1 && data[start]=='0') ||
                data[at++]!=(j==3 ? '\n' : ' ')) return false;
            d->steps[i][j]=n;
        }
    }
    *offset=at;
    return true;
}

static int read_artifact(const char *path, char *buffer, size_t *size) {
    int fd=open(path,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if (fd<0) return 2;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode)) { close(fd); return 2; }
    FILE *f=fdopen(fd,"rb");
    if (!f) { close(fd); return 2; }
    *size=fread(buffer,1,CAP+1,f);
    bool ok=!ferror(f);
    if (fclose(f) || !ok) return 2;
    return *size<=CAP ? 0 : 1;
}

/* Explicit background jobs own their input bytes. The worker cannot
 * accidentally replay a replacement artifact against an older candidate. */
int freeze_proofs(Context *pool,const RequiredProofs *set,ProofInputs **out,unsigned *failed) {
    ProofInputs *inputs=arena_alloc(pool,sizeof *inputs);
    *failed=0;
    const char *path=sibling(pool,"../tools/cert.c100");
    if (!path || !(inputs->checker=load_source(pool,path))) return 2;
    for (unsigned i=0;i<set->count;i++) {
        if (!set->artifact[i]) {
            if (!inputs->constructor) {
                path=sibling(pool,"../tools/derive.c100");
                if (!path || !(inputs->constructor=load_source(pool,path))) {
                    *failed=i;
                    return 2;
                }
            }
            continue;
        }
        Evidence *file=&inputs->artifacts[i];
        int rc=read_artifact(set->artifact[i],file->bytes,&file->size);
        if (rc) { *failed=i; return rc; }
    }
    *out=inputs;
    return 0;
}

bool proofs_current(const ProofInputs *inputs,const RequiredProofs *set) {
    if (!source_current(inputs->checker) ||
        (inputs->constructor && !source_current(inputs->constructor))) return false;
    for (unsigned i=0;i<set->count;i++) {
        if (!set->artifact[i]) continue;
        const Evidence *old=&inputs->artifacts[i];
        Evidence file;
        if (read_artifact(set->artifact[i],file.bytes,&file.size) ||
            file.size!=old->size || memcmp(file.bytes,old->bytes,file.size)) return false;
    }
    return true;
}

static int publish(Context *c,const char *path,const char *buffer,size_t size) {
    const char suffix[]=".tmp.XXXXXX";
    char *staging=arena_alloc(c,strlen(path)+sizeof suffix);
    strcat(strcpy(staging,path),suffix);
    int fd=mkstemp(staging);
    if (fd<0) return 2;
    bool ok=write(fd,buffer,size)==(ssize_t)size && !fsync(fd);
    if (close(fd)) ok=false;
    struct stat dest,src;
    if (lstat(path,&dest)==0) {
        if (!S_ISREG(dest.st_mode) || dest.st_nlink!=1 || proof_input(&dest,NULL) ||
            same_file(path,"/proc/self/exe")) ok=false;
        for (Module *m=c->modules;ok && m;m=m->next)
            if (stat(m->source->path,&src) ||
                (dest.st_dev==src.st_dev && dest.st_ino==src.st_ino)) ok=false;
    } else if (errno!=ENOENT) ok=false;
    if (ok && numerical_current(c) && !rename(staging,path)) return 0;
    unlink(staging);
    return 2;
}

static const char *byte_order(ProofData *d) {
    return d->branch[8] ? "little" : "big";
}

static int write_body(char *body,size_t space,ProofData *d,int at) {
    unsigned *r=d->branch,count=d->width/8;
    for (unsigned j=0;j<count;j++) {
        if (at<0 || (size_t)at>=space) return -1;
        char displacement[16]="",division[24]="value";
        if (j) snprintf(displacement,sizeof displacement,"+%u",r[9+j]);
        if (r[22]&(1u<<j)) snprintf(division,sizeof division,"(value/%u)",r[13+j]);
        int n=snprintf(body+at,space-at,"bytes[offset%s]=cast<u8>(%s%%%u)\n",
                       displacement,division,r[17+j]);
        if (n<0) return -1;
        at+=n;
    }
    if (at<0 || (size_t)at>=space) return -1;
    int n=snprintf(body+at,space-at,
        "return Ok(offset+%u)\nensures %s-endian u%u in [offset,offset+%u) only, "
        "Ok(offset+%u) or exact offset error with no writes\n"
        "goals invalid-offset sub-safe truncated no-writes-on-error positions-safe indices-safe "
        "division-safe remainder-safe byte-casts byte-order encoded-value exact-coverage "
        "outside-unchanged next-offset termination\n",r[21],byte_order(d),d->width,count,count);
    return n<0 ? -1 : at+n;
}

static int codec_goal(char *body,size_t space,ProofData *d) {
    Node *fn=d->subject,*error=fn->type->elem->error->decl;
    const char *members[]={node_extra(error)->params->name,node_extra(error)->params->next->name};
    unsigned *r=d->branch,count=d->width/8;
    char limit[16];
    snprintf(limit,sizeof limit,"%u",r[6]);
    int at;
    if (d->rule==BYTE_WRITE)
        at=snprintf(body,space,
            "forall bytes slice_mut<u8> offset usize%u value u%u returns Result<usize,%s.%s>\n",
            r[7],d->width,node_module(error)->name,error->name);
    else
        at=snprintf(body,space,"forall bytes slice<u8> offset usize%u returns Result<u%u,%s.%s>\n",
                    r[7],d->width,node_module(error)->name,error->name);
    if (at<0 || (size_t)at>=space) return -1;
    int guards=snprintf(body+at,space-at,
        "signature %u %u %u\nenum %u InvalidOffset=0 Truncated=1\nrequires true\n"
        "if %s%s%s return Err(%s)\nif %s%s%s return Err(%s)\n",
        fn->flags,fn->type->effects.declared,fn->type->effects.inferred,error->flags,
        r[1] ? "len" : "offset",comparisons[r[0]],r[1] ? "offset" : "len",members[r[2]],
        r[4] ? limit : "len-offset",comparisons[r[3]],r[4] ? "len-offset" : limit,members[r[5]]);
    if (guards<0 || (size_t)guards>=space-at) return -1;
    at+=guards;
    if (d->rule==BYTE_WRITE) return write_body(body,space,d,at);
    int first=snprintf(body+at,space-at,"b0=cast<u%u>(bytes[offset])\n",d->width);
    if (first<0) return -1;
    at+=first;
    for (unsigned j=1;j<count;j++) {
        if (at<0 || (size_t)at>=space) return -1;
        int n=snprintf(body+at,space-at,"b%u=cast<u%u>(bytes[offset+%u])\n",j,d->width,r[9+j]);
        if (n<0) return -1;
        at+=n;
    }
    if (at<0 || (size_t)at>=space) return -1;
    int n=snprintf(body+at,space-at,"fold b%u\n",r[13]);
    if (n<0) return -1;
    at+=n;
    for (unsigned j=1;j<count;j++) {
        if ((size_t)at>=space) return -1;
        n=snprintf(body+at,space-at,"fold fold*%u+b%u\n",r[16+j],r[13+j]);
        if (n<0) return -1;
        at+=n;
    }
    if ((size_t)at>=space) return -1;
    n=snprintf(body+at,space-at,
        "return Ok(fold)\nensures %s-endian u%u or exact offset error\n"
        "goals invalid-offset sub-safe truncated positions-safe indices-safe byte-casts "
        "multiply-safe add-safe byte-order decoded-value termination\n",byte_order(d),d->width);
    return n<0 ? -1 : at+n;
}

static void affine_operand(char *s,unsigned *v,ProofData *d) {
    if (v[0]) snprintf(s,24,"v%u",v[0]);
    else {
        long long value=65536LL*v[1]+v[2];
        if (d->signed_type && value>=(1LL<<(d->width-1))) value-=1LL<<d->width;
        snprintf(s,24,"%lld",value);
    }
}

static int affine_goal(char *body,size_t space,ProofData *d) {
    Affine *a=d->affine;
    Node *fn=d->subject;
    int n=snprintf(body,space,
        "forall v1%s %c%u\nsignature %u %u %u\nconjunctions",
        a->arity==2 ? " v2" : "",d->signed_type ? 'i' : 'u',d->width,fn->flags,
        fn->type->effects.declared,fn->type->effects.inferred);
    for (unsigned i=0;i<a->clauses;i++) {
        if (n<0 || (size_t)n>=space) return -1;
        int extra=snprintf(body+n,space-n," %u",a->shapes[i]);
        if (extra<0 || (size_t)extra>=space-n) return -1;
        n+=extra;
    }
    for (unsigned i=0;i<a->pres+a->ops+a->posts;i++) {
        if (n<0 || (size_t)n>=space) return -1;
        unsigned *line=affine_line(a,i);
        char left[24],right[24];
        affine_operand(left,line+1,d);
        affine_operand(right,line+4,d);
        int extra;
        if (line[0]<5)
            extra=snprintf(body+n,space-n,"\n%s %s%s%s",i<a->pres ? "requires" : "ensures",
                           left,comparisons[line[0]],right);
        else {
            unsigned j=i-a->pres;
            extra=snprintf(body+n,space-n,"\n%s v%u=%s%c%s",a->local[j] ? "local" : "temp",
                           j+4,left,line[0]==5 ? '+' : '-',right);
        }
        if (extra<0 || (size_t)extra>=space-n) return -1;
        n+=extra;
    }
    if (n<0 || (size_t)n>=space) return -1;
    int end=snprintf(body+n,space-n,"\nresult v3=v%u\ngoals entry-witness checked-intermediates "
                     "result-bounds\n",a->result);
    return end<0 || (size_t)end>=space-n ? -1 : n+end;
}

static int predicate_goal(char *body,size_t space,ProofData *d) {
    Node *fn=d->subject;
    unsigned *r=d->branch;
    int n;
    if (d->rule==ALL_BYTES) {
        n=snprintf(body,space,"forall a slice<u8> s e usize%u returns bool\n"
                   "signature %u %u %u\nif e%sa.len || s%se return %s\n"
                   "i=s\nwhile i%se\ninvariant i<=e && e<=a.len\ndecreases e-i\nx=a[i]\n",
                   r[5],fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
                   comparisons[r[0]],comparisons[r[2]],r[6] ? "true" : "false",comparisons[r[1]]);
    } else n=snprintf(body,space,"forall x u8\nsignature %u %u %u\n",
                      fn->flags,fn->type->effects.declared,fn->type->effects.inferred);
    for (unsigned i=0;i<d->uses;i++) {
        if (n<0 || (size_t)n>=space) return -1;
        Node *f=d->callee[i]->subject;
        int m=snprintf(body+n,space-n,"bind %u %s %s x\n",i,node_module(f)->name,f->name);
        if (m<0 || (size_t)m>=space-n) return -1;
        n+=m;
    }
    if (n<0 || (size_t)n>=space) return -1;
    int m=snprintf(body+n,space-n,"%s bool postfix",d->rule==ALL_BYTES ? "if" : "return");
    if (m<0 || (size_t)m>=space-n) return -1;
    n+=m;
    for (unsigned i=0;i<d->tokens;i++) {
        unsigned k=d->token[i][0],v=d->token[i][1];
        if (k<6) m=snprintf(body+n,space-n," x%s%u",comparisons[k],v);
        else if (k==P_CALL) m=snprintf(body+n,space-n," call%u",v);
        else m=snprintf(body+n,space-n," %s",k==P_AND ? "&&" : k==P_OR ? "||" : "!");
        if (m<0 || (size_t)m>=space-n) return -1;
        n+=m;
    }
    if (d->rule==ALL_BYTES)
        m=snprintf(body+n,space-n," return %s\ni=i+%u\nreturn %s\ngoals %s\n",
                   r[7] ? "true" : "false",r[3],r[8] ? "true" : "false",rules[d->rule].goals);
    else m=snprintf(body+n,space-n,"\ngoals byte-coverage exact-accepted-set termination\n");
    return m<0 || (size_t)m>=space-n ? -1 : n+m;
}

/* Canonical, lossless byte-map syntax. The enum identity and complete
 * declaration order bind even the error names not returned by this body. */
static bool map_text(char *body,size_t space,size_t *used,const char *fmt,...) {
    va_list args;
    va_start(args,fmt);
    int m=vsnprintf(body+*used,space-*used,fmt,args);
    va_end(args);
    if (m<0 || (size_t)m>=space-*used) return false;
    *used+=(size_t)m;
    return true;
}

static int map_goal(char *body,size_t space,ProofData *d) {
    size_t n=0;
    Node *fn=d->subject;
    unsigned *r=d->map;
    if (!map_text(body,space,&n,"forall x u8\nsignature %u %u %u\n",
                  fn->flags,fn->type->effects.declared,fn->type->effects.inferred)) return -1;
    if (d->rule==RESULT_MAP) {
        Node *e=fn->type->elem->error->decl;
        if (!map_text(body,space,&n,"result Result<u8,%s.%s>\nenum %u",
                      node_module(e)->name,e->name,e->flags))
            return -1;
        for (Node *m=node_extra(e)->params;m;m=m->next)
            if (!map_text(body,space,&n," %s",m->name)) return -1;
        if (!map_text(body,space,&n,"\n")) return -1;
    } else if (!map_text(body,space,&n,"result u8\n")) return -1;
    if (r[1]==256) {
        if (!map_text(body,space,&n,"v=x\n")) return -1;
    } else if (!map_text(body,space,&n,"v=x%%%u\n",r[1])) return -1;
    const char *const form[]={"v","%u","v+%u","%u+v","v-%u","%u-v","%u"};
    for (unsigned i=0;i<=r[0];i++) {
        unsigned *a=r+3+7*i;
        if (i<r[0] && !map_text(body,space,&n,"if v%s%u ",comparisons[a[1]],a[2])) return -1;
        if ((a[0]==1 || a[0]==2) && !map_text(body,space,&n,"%s v%s%u ",
            a[0]==1 ? "&&" : "||",comparisons[a[3]],a[4])) return -1;
        const char *tag=d->rule==BYTE_MAP ? "" : a[5]==6 ? "Err " : "Ok ";
        if (!map_text(body,space,&n,"return %s",tag) ||
            !map_text(body,space,&n,form[a[5]],a[6]) || !map_text(body,space,&n,"\n")) return -1;
    }
    return map_text(body,space,&n,"goals %s\n",rules[d->rule].goals) ? (int)n : -1;
}

/* Positions are zero-based, listed most significant first. Record
 * every radix and local boundary before any evidence is interpreted. */
static int fold_goal(char *body,size_t space,ProofData *d) {
    Node *fn=d->subject;
    unsigned *r=d->branch;
    size_t n=0;
    if (!map_text(body,space,&n,"signature %u %u %u\n",fn->flags,
                  fn->type->effects.declared,fn->type->effects.inferred)) return -1;
    if (d->rule==FOLD) {
        if (!map_text(body,space,&n,"forall %u u8 arguments returns u32\nlocal-prefix %u\n"
                      "acc=cast<u32>(arg%u)\n",r[0],r[1],r[2])) return -1;
        for (unsigned i=1;i<r[0];i++)
            if (!map_text(body,space,&n,"acc=acc*%u+cast<u32>(arg%u)\n",r[6+i],r[2+i]))
                return -1;
        if (!map_text(body,space,&n,"return acc\n")) return -1;
    } else {
        Node *map=d->callee[0]->subject,*fold=d->callee[1]->subject;
        if (!map_text(body,space,&n,"forall a slice<u8> i usize%u returns u32\n"
                      "requires i<=a.len && a.len-i>=%u\nbind M %s %s\nbind F %s %s\n"
                      "first-local %u\narg0=M(a[i])\n",r[3],r[2],node_module(map)->name,map->name,
                      node_module(fold)->name,fold->name,r[1])) return -1;
        for (unsigned i=1;i<r[0];i++)
            if (!map_text(body,space,&n,"arg%u=M(a[i+%u])\n",i,r[9+i])) return -1;
        if (!map_text(body,space,&n,"return F(%u arguments)\n",r[0])) return -1;
    }
    return map_text(body,space,&n,"goals %s\n",rules[d->rule].goals) ? (int)n : -1;
}

static int literal_goal(char *body,size_t space,ProofData *d) {
    Node *fn=d->subject;
    unsigned *r=d->literal;
    size_t n=0;
    if (!map_text(body,space,&n,"forall a slice<u8> s e usize%u returns bool\n"
        "signature %u %u %u\nif e%sa.len || s%se || e-s%s%u return %s\n",
        r[5],fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
        comparisons[r[0]],comparisons[r[1]],comparisons[r[2]],r[3],r[4] ? "true" : "false"))
        return -1;
    for (unsigned j=0;j<r[6];j++) {
        unsigned *t=r+7+3*j;
        if (!map_text(body,space,&n,"%sa[s",j ? " && " : "return ")) return -1;
        if (j && !map_text(body,space,&n,"+%u",t[0])) return -1;
        if (!map_text(body,space,&n,"]%s%u",comparisons[t[1]],t[2])) return -1;
    }
    return map_text(body,space,&n,"\ngoals %s\n",rules[d->rule].goals) ? (int)n : -1;
}

static int unit_goal(char *header,const char *format,const char *module,const char *name,ProofData *d) {
    const RuleInfo *info=&rules[d->rule];
    int prefix=snprintf(header,CAP,
        "%s 1\nprofile %s " C100_TARGET "\nrule %s\nmodule %s\nfunction %s\n",
        format,info->profile,info->name,module,name);
    if (prefix<0 || prefix>=CAP) return -1;
    unsigned *r=d->branch;
    char sign=d->signed_type ? 'i' : 'u';
    const char *otherwise=d->explicit_else ? "else " : "";
    const char *pair="xy";
    const char *ids="xab";
    const char *bound=d->rule==MINIMUM ? "<=" : ">=";
    char *body=header+prefix;
    size_t space=CAP-prefix;
    int n;
    switch (d->rule) {
    case IEEE_PRODUCT_ADD: {
        Node *fn=d->subject,*target=d->callee[0]->subject;
        n=snprintf(body,space,
            "forall x y z f%u result f%u\nsignature %u %u %u\n"
            "requires finite(x)&&finite(y)&&finite(z)\n"
            "requires abs(x)<=%u&&abs(y)<=%u&&abs(z)<=%u\n"
            "call p %s %s x y\nreturn add-rne(p,z)\nensures finite(result)\n"
            "ensures abs(real(result)-(real(x)*real(y)+real(z)))<=rational(%" PRIu64 ",%" PRIu64 ")\n"
            "goals product-replayed argument-binding callee-preconditions finite-inputs "
            "exact-product-range rounded-product-range sum-range two-roundings finite-result absolute-error\n",
            d->width,d->width,fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
            d->product.limit[0],d->product.limit[1],d->product.limit[2],
            node_module(target)->name,target->name,d->product.numerator,d->product.denominator);
        break;
    }
    case IEEE_FMA: case IEEE_MUL_ADD:
        n=snprintf(body,space,
            "forall x y z f%u result f%u\n"
            "requires finite(x)&&finite(y)&&finite(z)\n"
            "requires abs(x)<=%u&&abs(y)<=%u&&abs(z)<=%u\n"
            "return %s\nensures finite(result)\n"
            "ensures abs(real(result)-(real(x)*real(y)+real(z)))<=rational(%" PRIu64 ",%" PRIu64 ")\n"
            "goals finite-inputs exact-product-range %s finite-result absolute-error\n",
            d->width,d->width,d->product.limit[0],d->product.limit[1],d->product.limit[2],
            d->rule==IEEE_FMA ? "fma-rne(x,y,z)" : "add-rne(mul-rne(x,y),z)",
            d->product.numerator,d->product.denominator,
            d->rule==IEEE_FMA ? "exact-sum-range single-rounding" :
                                "rounded-product-range sum-range two-roundings");
        break;
    case IEEE_PRODUCT:
        n=snprintf(body,space,
            "forall x y f%u result f%u\n"
            "requires finite(x)&&finite(y)\n"
            "requires abs(x)<=1000&&abs(y)<=1000\n"
            "return mul-rne(x,y)\nensures finite(result)\n"
            "ensures abs(real(result)-real(x)*real(y))<=rational(%" PRIu64 ",%" PRIu64 ")\n"
            "goals finite-inputs exact-product-range finite-result absolute-error\n",
            d->width,d->width,d->product.numerator,d->product.denominator);
        break;
    case FOLD:
    case MAPPED_FOLD:
        n=fold_goal(body,space,d);
        break;
    case BYTE_MAP:
    case RESULT_MAP:
        n=map_goal(body,space,d);
        break;
    case LITERAL_WINDOW:
        n=literal_goal(body,space,d);
        break;
    case ALL_BYTES:
    case PREDICATE:
        n=predicate_goal(body,space,d);
        break;
    case AFFINE:
        n=affine_goal(body,space,d);
        break;
    case COMPOSE: {
        Node *caller=d->subject;
        n=snprintf(body,space,"forall x y u%u\nrequires x<=y\n"
            "signature %u %u %u\n",d->width,caller->flags,
            caller->type->effects.declared,caller->type->effects.inferred);
        for (unsigned i=0;i<r[0];i++) {
            if (n<0 || (size_t)n>=space) return -1;
            Node *fn=d->callee[i]->subject;
            int part=snprintf(body+n,space-n,"call %u %s %s %u %u\n",
                i+2,node_module(fn)->name,fn->name,r[2+3*i],r[3+3*i]);
            if (part<0 || (size_t)part>=space-n) return -1;
            n+=part;
        }
        if (n<0 || (size_t)n>=space) return -1;
        int last=snprintf(body+n,space-n,"return %u\nensures x<=result<=y\n"
            "goals callee-ranges call-preconditions range\n",r[0]+1);
        if (last<0 || (size_t)last>=space-n) return -1;
        n+=last;
        break;
    }
    case QUOTIENT:
        n=snprintf(body,space,
            "forall x y u%u\nrequires x<=y\nreturn x+(y-x)/%u\n"
            "ensures x<=result<=y\n"
            "goals sub-safe divisor-nonzero add-safe range\n",d->width,d->divisor);
        break;
    case UNSIGNED_PACK:
        n=snprintf(body,space,
            "forall x:u%u y:u%u z:u%u\nrequires true\n"
            "return cast<u%u>(x)*%" PRIu64 "+cast<u%u>(y)*%" PRIu64 "+cast<u%u>(z)\n"
            "ensures result=pack(x,y,z) && unused=0\n"
            "goals exact-widening products-safe fields-disjoint sums-safe exact-bits unused-zero termination\n",
            r[0]/10000,r[0]/100%100,r[0]%100,d->width,field_literal(r+1),
            d->width,field_literal(r+5),d->width);
        break;
    case UNSIGNED_SUM:
        n=snprintf(body,space,
            "forall x y %s%u\nrequires true\nif %c%s%" PRIu64 "-%c return None\n"
            "return Some(%c+%c)\nensures result=(x+y>U?None:Some(x+y))\n"
            "goals sub-safe overflow-iff-none add-safe some-exact termination\n",
            !strcmp(d->subject->type->elem->elem->name,"usize") ? "usize" : "u",
            d->width,"xy"[r[1]],comparisons[r[0]],field_literal(r+5),
            "xy"[r[2]],"xy"[r[3]],"xy"[r[4]]);
        break;
    case UNSIGNED_FIELD: {
        uint64_t divisor=field_literal(r+1),modulus=field_literal(r+5);
        char operand[32]="x";
        if (divisor) snprintf(operand,sizeof operand,"(x/%" PRIu64 ")",divisor);
        n=snprintf(body,space,
            "forall x u%u\nrequires true\nreturn cast<u%u>(%s%%%" PRIu64 ")\n"
            "ensures result=bits(x,log2(%" PRIu64 "),%u)\n"
            "goals division-safe remainder-safe exact-cast field-in-bounds exact-bits full-range termination\n",
            r[0],d->width,operand,modulus,divisor ? divisor : 1,d->width);
        break;
    }
    case GUARDED_SHARE:
        n=snprintf(body,space,
            "forall n p usize64\nrequires true\n"
            "if p%s%u return %u\nq=%c/%c\nif q%s%u return %u\nreturn %c\n"
            "ensures result=(p==0?1:max(1,floor(n/p))) && 1<=result<=max(1,n)\n"
            "goals divisor-nonzero quotient-safe zero-fallback positive upper-bound exact-share termination\n",
            comparisons[r[0]],r[1],r[2],"np"[r[3]],"np"[r[4]],
            comparisons[r[5]],r[6],r[7],"qnp"[r[8]-2]);
        break;
    case STATUS_SELECTION: {
        const char *outputs[]={"x","y","-5"};
        n=snprintf(body,space,
            "forall x y i64\nrequires true\n"
            "if x%c0 return %s\nif x%c0 return %s\nif y%c0 return %s\nreturn %s\n"
            "ensures result=normalize(first-nonzero(x,y)) positive=-5\n"
            "goals sign-partition primary-error close-fallback positive-to-eio nonpositive termination\n",
            r[0] ? '>' : '<',outputs[r[3]],r[1] ? '>' : '<',outputs[r[4]],
            r[2] ? '>' : '<',outputs[r[5]],outputs[r[6]]);
        break;
    }
    case CLAMP:
        n=snprintf(body,space,
            "forall x a b %c%u\nrequires a<=b\n"
            "if %c%s%c return %c\nif %c%s%c return %c\nreturn %c\n"
            "ensures a<=result<=b\ngoals first second fallthrough range\n",
            sign,d->width,ids[r[0]],comparisons[r[1]],ids[r[2]],ids[r[6]],
            ids[r[3]],comparisons[r[4]],ids[r[5]],ids[r[7]],ids[r[8]]);
        break;
    case MINIMUM: case MAXIMUM:
        n=snprintf(body,space,
            "forall x y %c%u\nrequires true\nif %c%s%c return %c\n%sreturn %c\n"
            "ensures result%sx && result%sy && (result==x || result==y)\n"
            "goals less equal greater %s\n",
            sign,d->width,pair[r[0]],comparisons[r[1]],pair[r[2]],pair[r[3]],otherwise,
            pair[r[4]],bound,bound,d->rule==MINIMUM ? "minimum" : "maximum");
        break;
    case SELECT:
        n=snprintf(body,space,
            "forall c bool x y %c%u\nrequires true\nif %sc return %c\n%sreturn %c\n"
            "ensures (c && result==x) || (!c && result==y)\n"
            "goals false true selected-binder\n",
            sign,d->width,r[0] ? "!" : "",pair[r[1]],otherwise,pair[r[2]]);
        break;
    case PREFIX: {
        Node *fn=d->subject,*target=d->callee[0]->subject;
        char entry[96]="requires s<=a.len\ni=s";
        if (r[0]) snprintf(entry,sizeof entry,"requires true\ni=s\nif i%sa.len return a.len",
                           comparisons[r[2]]);
        n=snprintf(body,space,
            "forall a slice<u8> s usize%u returns usize\nsignature %u %u %u\n%s\n"
            "bind P %s %s\nwhile i%sa.len && %sP(a[i])\n"
            "invariant %si<=a.len\ndecreases a.len-i\ni=i+%u\nreturn i\n%s"
            "ensures result=first j in [min(s,a.len),a.len) failing %sP(a[j]) or a.len\n"
            "goals %s\n",r[5],fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
            entry,node_module(target)->name,target->name,comparisons[r[1]],r[6] ? "!" : "",
            r[0] ? "" : "s<=i && ",r[3],r[0] ? "" : "ensures s<=result && result<=a.len\n",
            r[6] ? "!" : "",info->goals);
        break;
    }
    case SCAN: case FIRST: {
        /* Keep the legacy header byte-for-byte. V2 binds the actual
         * order test in both the body and the stronger conclusion. */
        char claims[192]="";
        if (d->rule==FIRST) {
            Node *fn=d->subject;
            int extra=snprintf(claims,sizeof claims,
                "signature %u %u %u\npredicate P(j)=a[j]%sv\n"
                "ensures result=first j in [0,a.len) with P(j) or a.len if none\n",
                fn->flags,fn->type->effects.declared,fn->type->effects.inferred,comparisons[r[2]]);
            if (extra<0 || (size_t)extra>=sizeof claims) return -1;
        }
        n=snprintf(body,space,
            "forall a slice<%c%u> v %c%u cursor usize%u\nrequires true\n"
            "i=%u\nwhile i%sa.len\ninvariant i<=a.len\ndecreases a.len-i\n"
            "if a[i]%sv return i\ni=i+%u\nreturn %s\nensures result<=a.len\n"
            "%sgoals invariant-entry variant-bounds index-safe invariant-step add-safe "
            "strict-decrease early-bound exit-bound termination%s\n",
            sign,d->width,sign,d->width,r[5],r[0],comparisons[r[1]],comparisons[r[2]],
            r[3],r[4] ? "a.len" : "i",claims,
            d->rule==FIRST ? " prefix-exclusion first-match absence" : "");
        break;
    }
    case EQUAL: {
        Node *fn=d->subject,*target=d->callee[0]->subject;
        const char *literal=r[7]==0 ? "-1" : r[7]==1 ? "0" : "1";
        n=snprintf(body,space,
            "forall a b slice<%c%u> returns bool\nsignature %u %u %u\nrequires true\n"
            "if %c.len%s%c.len return %s\ncall order %s %s %c %c\nreturn %s%s%s\n"
            "ensures !result||a.len==b.len\n"
            "goals comparison-replayed argument-binding unequal-length-exit equal-length-call "
            "termination true-implies-equal-lengths slice-equality\n",
            sign,d->width,fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
            "ab"[r[0]],comparisons[r[1]],"ab"[r[2]],r[3] ? "true" : "false",
            node_module(target)->name,target->name,"ab"[r[4]],"ab"[r[5]],
            r[8] ? literal : "order",comparisons[r[6]],r[8] ? "order" : literal);
        break;
    }
    case COMPARE: {
        Node *fn=d->subject;
        n=snprintf(body,space,
            "forall a b slice<%c%u> cursor usize%u returns i32\n"
            "signature %u %u %u\nrequires true\ni=%u\nwhile i%sa.len&&i%sb.len\n"
            "invariant i<=a.len&&i<=b.len\ndecreases %c.len-i\nx=a[i] y=b[i]\n"
            "if %c%s%c return %d\nif %c%s%c return %d\ni=%s%u%s\n"
            "if %c.len%s%c.len return %d\nif %c.len%s%c.len return %d\nreturn %d\n"
            "ensures -1<=result<=1\nensures result!=0||a.len==b.len\n"
            "goals both-invariant-entries variant-bounds both-indices-safe both-invariant-steps "
            "add-safe strict-decrease termination equal-prefix first-difference exhaustion "
            "lexicographic-order result-range zero-implies-equal-lengths\n",
            sign,d->width,r[5],fn->flags,fn->type->effects.declared,fn->type->effects.inferred,
            r[0],comparisons[r[1]],comparisons[r[2]],"ab"[r[4]],
            pair[r[6]],comparisons[r[7]],pair[r[8]],(int)r[12]-1,
            pair[r[9]],comparisons[r[10]],pair[r[11]],(int)r[13]-1,
            r[23] ? "" : "i+",r[3],r[23] ? "+i" : "",
            "ab"[r[14]],comparisons[r[15]],"ab"[r[16]],(int)r[20]-1,
            "ab"[r[17]],comparisons[r[18]],"ab"[r[19]],(int)r[21]-1,(int)r[22]-1);
        break;
    }
    case FILL: {
        Node *fn=d->subject;
        n=snprintf(body,space,
            "forall a slice_mut<%c%u> v %c%u cursor usize%u\nparameters %s returns void\n"
            "signature %u %u %u\nrequires true\ni=%u\nwhile %s%s%s\n"
            "invariant i<=a.len\ndecreases a.len-i\na[i]=v\ni=%s%u%s\n%s\n"
            "ensures each index in [0,a.len) written once with v\n"
            "goals invariant-entry variant-bounds index-safe invariant-step add-safe "
            "strict-decrease exit-equality termination prefix-preservation written-value exact-coverage\n",
            sign,d->width,sign,d->width,r[5],r[6] ? "v a" : "a v",
            fn->flags,fn->type->effects.declared,fn->type->effects.inferred,r[0],
            r[2] ? "a.len" : "i",comparisons[r[2]*2+r[1]],r[2] ? "i" : "a.len",
            r[4] ? "" : "i+",r[3],r[4] ? "+i" : "",r[7] ? "return" : "fallthrough");
        break;
    }
    case BISECT: case LOWER_BOUND:
        n=snprintf(body,space,
            "forall a slice<%c%u> v %c%u cursor usize%u\nrequires true\n"
            "lo=%u hi=a.len\nwhile lo%shi\ninvariant lo<=hi&&hi<=a.len\ndecreases hi-lo\n"
            "mid=lo+(hi-lo)/%u\nif a[mid]%sv set lo=mid+%u continue\nhi=mid\n"
            "return %s\nensures result<=a.len\n"
            "goals invariant-entry variant-bounds divisor-nonzero midpoint-safe index-safe "
            "increment-safe both-invariant-steps both-strict-decreases exit-bound termination\n",
            sign,d->width,sign,d->width,r[5],r[0],comparisons[r[1]],r[6],comparisons[r[2]],
            r[3],r[4] ? "lo" : "hi");
        if (d->rule==LOWER_BOUND) {
            if (n<0 || (size_t)n>=space) return -1;
            Node *fn=d->subject;
            int extra=snprintf(body+n,space-n,
                "signature %u %u %u\n"
                "conditional 1 nondecreasing(a)\n"
                "then a[j]<v on [0,result) and a[j]>=v on [result,a.len)\n"
                "then result=first i in [0,a.len) with a[i]>=v or a.len if none\n"
                "conditional-goals prefix-less suffix-at-least first-position absence\n",
                fn->flags,fn->type->effects.declared,fn->type->effects.inferred);
            if (extra<0 || (size_t)extra>=space-n) return -1;
            n+=extra;
        }
        break;
    case BYTE_WRITE:
    case BYTE_READ:
        n=codec_goal(body,space,d);
        break;
    case PARTITION:
        n=snprintf(body,space,"forall b u8 result %s%u\nrequires true\n",
                   r[3] ? "usize" : "u",d->width);
        for (unsigned i=0;i<r[0];i++) {
            if (n<0 || (size_t)n>=space) return -1;
            unsigned at=4+3*i;
            int part=snprintf(body+n,space-n,"if b%s%u return %u\n",
                              comparisons[r[at]],r[at+1],r[at+2]);
            if (part<0) return -1;
            n+=part;
        }
        if (n<0 || (size_t)n>=space) return -1;
        int last=snprintf(body+n,space-n,
            "return %u\nensures %u<=result<=%u\ngoals byte-coverage first-exit range\n",
            r[4+3*r[0]],r[1],r[2]);
        if (last<0) return -1;
        n+=last;
        break;
    default: return -1;
    }
    if (n<0 || (size_t)n>=space) return -1;
    int tail=snprintf(body+n,space-n,"dependencies %s %s\n",info->premise,info->inference);
    return tail<0 || (size_t)tail>=space-n ? -1 : prefix+n+tail;
}

/* Repeat the postorder walk from the selected root. A preceding sibling
 * could otherwise change the order of shared dependencies in a cache key.
 * The reconstructed graph is acyclic with at most FUNCTIONS vertices. */
static void collect(ProofData *d,ProofData **list,unsigned *count) {
    for (unsigned i=0;i<*count;i++) if (list[i]==d) return;
    for (unsigned i=0;i<calls(d);i++) collect(d->callee[i],list,count);
    list[(*count)++]=d;
}

/* Include every reachable declaration once, in dependency order. Neither
 * an unrelated sibling nor the particular graph index is part of a lemma.
 * Exact headers, not hashes, bind the signatures, operations and targets. */
static int goal(char *header,const char *format,const char *module,const char *name,ProofData *d) {
    int n=unit_goal(header,format,module,name,d);
    if (n<0 || !calls(d)) return n;
    char part[CAP];
    ProofData *list[FUNCTIONS];
    unsigned count=0;
    collect(d,list,&count);
    for (unsigned i=0;i+1<count;i++) {
        ProofData *child=list[i];
        Node *fn=child->subject;
        int len=unit_goal(part,"C100-DEPENDENCY",node_module(fn)->name,fn->name,child);
        if (len<0 || len>=CAP-n) return -1;
        memcpy(header+n,part,len);
        n+=len;
        if (child->rule==COMPOSE || child->rule==COMPARE || child->rule==PREDICATE ||
            child->rule==BYTE_MAP || child->rule==FOLD) continue; /* signature already recorded */
        int extra=snprintf(header+n,CAP-n,"signature %u %u %u\n",
            fn->flags,fn->type->effects.declared,fn->type->effects.inferred);
        if (extra<0 || extra>=CAP-n) return -1;
        n+=extra;
    }
    return n;
}

/* A bounded direct-mapped library of 64 proofs. The filename is only a
 * slot. A hit requires the complete typed, versioned proposition and a
 * fresh replay of every evidence row. Replace source names with
 * non-identifier placeholders only in the universal lemma, never in a
 * certificate returned to a caller. */
static const char *slot(Context *c,ProofData *d,const char *path,const char *header,int length) {
    struct stat dir,entry;
    if (mkdir(d->cache,0700) && errno!=EEXIST) return NULL;
    if (lstat(d->cache,&dir) || !S_ISDIR(dir.st_mode) ||
        dir.st_uid!=geteuid() || (dir.st_mode&077)) return NULL;
    size_t n=strlen(d->cache)+40;
    char *file=arena_alloc(c,n);
    unsigned key=d->width*7+d->divisor;
    if (calls(d) || numerical_rule(d->rule) || d->rule==STATUS_SELECTION ||
        d->rule==UNSIGNED_PACK || d->rule==UNSIGNED_SUM || d->rule==GUARDED_SHARE || d->rule==UNSIGNED_FIELD ||
        d->rule==AFFINE || d->rule==PREDICATE || d->rule==FOLD ||
        d->rule==BYTE_MAP || d->rule==RESULT_MAP ||
        d->rule==LITERAL_WINDOW || d->rule==ALL_BYTES) {
        for (int i=0;i<length;i++) key=key*31+(unsigned char)header[i];
    } else if (d->rule!=QUOTIENT) {
        key+=d->signed_type;
        if (d->rule!=CLAMP) key=key*31+d->rule*2+d->explicit_else;
        for (unsigned j=0;j<rules[d->rule].fields;j++) key=key*31+d->branch[j];
    }
    snprintf(file,n,"%s/c100-proof-%02u",d->cache,key%64);
    /* Even a nonexistent destination must not alias this slot. */
    const char *tail=strrchr(path,'/');
    if (!strncmp(tail ? tail+1 : path,"c100-proof-",11)) {
        char *parent=arena_str(c,path);
        if (tail) parent[tail-path+1]=0;
        if (same_file(tail ? parent : ".",d->cache)) return NULL;
    }
    if (lstat(file,&entry)) return errno==ENOENT ? file : NULL;
    if (!S_ISREG(entry.st_mode) || entry.st_nlink!=1 || entry.st_uid!=geteuid()) return NULL;
    /* Never replace a source, lock, or unrelated file occupying a slot. */
    int fd=open(file,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
    if (fd<0) return NULL;
    char prefix[12];
    ssize_t got=read(fd,prefix,sizeof prefix);
    if (close(fd) || got!=(ssize_t)sizeof prefix || memcmp(prefix,"C100-LEMMA 1",12))
        return NULL;
    return file;
}

static int encode(ProofData *d,char *buffer,size_t *len) {
    for (unsigned i=0;i<rows(d);i++) {
        unsigned *r=d->steps[i];
        int n=snprintf(buffer+*len,CAP+1-*len,"%s %u %u %u %u\n",
                       rules[d->rule].row,r[0],r[1],r[2],r[3]);
        if (n<0 || (size_t)n>CAP-*len) return 2;
        *len+=(size_t)n;
    }
    return 0;
}

/* The artifact cap belongs to this root. Unlike failure of a shared
 * tool, exceeding it cannot invalidate another coverage candidate. */
static int artifact_limit(ProofGraph *g) {
    g->oversized=true;
    return 2;
}

static int lookup(Context *c,ProofGraph *g,ProofData *d,const char *path) {
    char header[CAP],bytes[CAP+1];
    int n=goal(header,"C100-LEMMA","*","*",d);
    if (n<0 || n>=CAP) return artifact_limit(g);
    const char *file=slot(c,d,path,header,n);
    if (!file) return 2;
    size_t size=0,at=(size_t)n;
    if (!read_artifact(file,bytes,&size) && size>=(size_t)n &&
        !memcmp(bytes,header,n) && parse(d,bytes,size,&at) && at==size) {
        int status=solve(c,d,false);
        if (status==2) return 2;
        if (!status) { d->hit=true; return 0; }
    }
    int status=solve(c,d,true);
    if (status) return status;
    status=solve(c,d,false);
    if (status) return status;
    memcpy(bytes,header,n);
    size=(size_t)n;
    if (encode(d,bytes,&size)) return artifact_limit(g);
    return publish(c,file,bytes,size);
}

/* Replay the entire postorder bundle even when a caller lemma hits. Never
 * consult a lemma cache or the constructor while checking a bound artifact. */
static int execute(Context *c,ProofGraph *g,const char *path,bool replay,
                   const char *cache,ReplayKernel *kernel,ReplayKernel *constructor) {
    ProofData *root=&g->entries[g->count-1];
    char header[CAP],bytes[CAP+1];
    int n=goal(header,"C100-CERT",c->modules->name,root->subject->name,root);
    Rule current=root->rule;
    Rule legacy=current==FIRST ? SCAN : current==LOWER_BOUND ? BISECT : UNKNOWN;
    if ((n<0 || n>=CAP) && !(replay && legacy!=UNKNOWN)) return artifact_limit(g);
    size_t size=0;
    if (replay) {
        const Evidence *file=kernel->evidence;
        if (file) size=file->size;
        else {
            int status=read_artifact(path,bytes,&size);
            if (status) return status;
        }
        const char *data=file ? file->bytes : bytes;
        /* Legacy artifacts may discharge exactly the old theorem.
         * This is a single-root rule. Rebuild its complete header and
         * switch both the kernel tag and the reported goals together.
         * Neither cache lookup nor new issuance can take this path. */
        if (legacy!=UNKNOWN && (n<0 || n>=CAP || size<(size_t)n || memcmp(data,header,n))) {
            root->rule=legacy;
            n=goal(header,"C100-CERT",c->modules->name,root->subject->name,root);
            if (n<0 || n>=CAP) return artifact_limit(g);
            if (size<(size_t)n || memcmp(data,header,n)) {
                root->rule=current;
                return 1;
            }
        }
        if (size<(size_t)n || memcmp(data,header,n)) return 1;
        size_t at=(size_t)n;
        for (unsigned i=0;i<g->count;i++)
            if (!parse(&g->entries[i],data,size,&at)) return 1;
        if (at!=size) return 1;
    } else {
        size=(size_t)n;
        memcpy(bytes,header,size);
    }
    for (unsigned i=0;i<g->count;i++) {
        ProofData *d=&g->entries[i];
        d->kernel=kernel;
        d->constructor=constructor;
        d->cache=cache;
        int status;
        if (replay) status=solve(c,d,false);
        else if (cache && numerical_rule(d->rule)) {
            /* Exclude nested construction and checking time. This leaves
             * canonicalization, slot access, parsing and optional repair. */
            struct timespec begin,end;
            if (clock_gettime(CLOCK_MONOTONIC,&begin)) return 2;
            status=lookup(c,g,d,path);
            if (clock_gettime(CLOCK_MONOTONIC,&end)) return 2;
            d->cache_ns=(end.tv_sec-begin.tv_sec)*1000000000LL+end.tv_nsec-begin.tv_nsec
                        -d->derive_ns-d->replay_ns;
        } else if (cache) status=lookup(c,g,d,path);
        else {
            status=solve(c,d,true);
            if (!status) status=solve(c,d,false);
        }
        if (status) return status;
        d->verified=true;
        if (!replay && encode(d,bytes,&size)) return artifact_limit(g);
    }
    /* Live derivation keeps the same size bound and independent replay.
     * It cannot write a file or replace a required artifact. */
    return replay || !path ? 0 : publish(c,path,bytes,size);
}

typedef struct {
    ReplayKernel kernel, constructor;
    unsigned checked, unsupported, rejected, failed;
    bool unavailable;
} CertificateBatch;

/* A fixed-size exact set is also a publication policy. Bit x, counting
 * from the least significant end, is one iff the function accepts x.
 * Only expose this value after successful replay of the entire graph. */
static void predicate_mask(ProofData *d,char out[65]) {
    unsigned start=d->rule==PREFIX ? 16 : d->rule==ALL_BYTES ? 20 : 0;
    for (unsigned i=0;i<16;i++)
        snprintf(out+4*i,5,"%04x",d->steps[start+3-i/4][3-i%4]);
}

static void predicate_report(FILE *out,ProofData *d) {
    char mask[65];
    unsigned start=d->rule==PREFIX ? 16 : d->rule==ALL_BYTES ? 20 : 0;
    if (d->rule==PREFIX) {
        Node *fn=d->callee[0]->subject;
        fprintf(out,",\"startPolicy\":\"%s\",\"predicate\":\"%s.%s\",\"predicateNegated\":%s",
                d->branch[0] ? "clamped" : "bounded",node_module(fn)->name,fn->name,
                d->branch[6] ? "true" : "false");
    }
    predicate_mask(d,mask);
    fprintf(out,",\"acceptedMask\":\"%s\",\"acceptedBytes\":[",mask);
    unsigned count=0;
    for (unsigned x=0;x<256;x++)
        if (d->steps[start+x/64][(x/16)%4]&(1u<<(x%16)))
            fprintf(out,"%s%u",count++ ? "," : "",x);
    fputc(']',out);
}

/* Three nine-bit results per field. Hex digits run in increasing input
 * order. Error ordinals receive a disjoint prefix from every possible Ok. */
static void map_values(ProofData *d,char out[769]) {
    unsigned width=d->rule==BYTE_MAP ? 2 : 3;
    for (unsigned x=0;x<256;x++) {
        unsigned word=d->steps[x/12][x/3%4];
        unsigned code=(word>>(9*(x%3)))&511;
        snprintf(out+width*x,width+1,"%0*x",(int)width,code);
    }
}

static void map_report(FILE *out,ProofData *d) {
    char values[769];
    map_values(d,values);
    fprintf(out,",\"outputMap\":\"%s\"",values);
    if (d->rule==RESULT_MAP) {
        Node *e=d->subject->type->elem->error->decl;
        fprintf(out,",\"errorType\":\"%s.%s\",\"errorMembers\":[",node_module(e)->name,e->name);
        for (Node *m=node_extra(e)->params;m;m=m->next) {
            if (m!=node_extra(e)->params) fputc(',',out);
            json_string(out,m->name);
        }
        fputc(']',out);
    }
}

static void fold_report(FILE *out,ProofData *d) {
    ProofData *fold=d->rule==FOLD ? d : d->callee[1];
    unsigned count=fold->branch[0];
    fprintf(out,",\"radix\":%u,\"parameterOrder\":[",fold->branch[7]);
    for (unsigned i=0;i<count;i++) fprintf(out,"%s%u",i ? "," : "",fold->branch[2+i]);
    fputs("],\"weights\":[",out);
    for (unsigned i=0;i<count;i++) fprintf(out,"%s%u",i ? "," : "",fold->steps[i][3]);
    unsigned *last=d->steps[rows(d)-1];
    unsigned lo=d->rule==FOLD ? 0 : last[0]+65536u*last[1];
    unsigned hi=last[2]+65536u*last[3];
    fprintf(out,"],\"minimumValue\":%u,\"maximumValue\":%u",lo,hi);
    if (d->rule==MAPPED_FOLD) {
        char values[769];
        map_values(d->callee[0],values);
        fprintf(out,",\"windowLength\":%u,\"byteMap\":\"%s\"",count,values);
    }
}

/* Read the literal from checked equality rows in source byte order. */
static void literal_hex(ProofData *d,char text[33]) {
    for (unsigned i=0;i<d->literal[6];i++)
        snprintf(text+2*i,3,"%02x",d->steps[13+i][3]);
}

/* Each root has an independent proof graph. The only shared state is
 * immutable tool code, a tool failure latch and reporting counters. */
static int report_one(FILE *out,Context *c,CertificateBatch *batch,Node *fn,const char *name,
                      const char *path,bool replay,bool json,const char *cache) {
    struct timespec begin,end;
    bool timed=cache && json && !clock_gettime(CLOCK_MONOTONIC,&begin);
    ProofGraph graph={0};
    ProofData *root=fn && node_extra(fn)->type_params ? NULL : reconstruct(&graph,fn);
    bool supported=root!=NULL;
    int status=!supported ? 1 : batch->unavailable ? 2 :
        execute(c,&graph,path,replay,cache,&batch->kernel,&batch->constructor);
    if (timed && clock_gettime(CLOCK_MONOTONIC,&end)) timed=false;
    if (!supported) batch->unsupported++;
    else if (status==2) {
        batch->failed++;
        if (!graph.oversized) batch->unavailable=true;
    } else if (status) batch->rejected++;
    else batch->checked++;
    ProofData d=root ? *root : (ProofData){0};
    const char *result=!supported ? "unsupported" : status==2 ? "tool failure" :
                       status ? "rejected" : "checked";
    if (json) {
        const RuleInfo *info=&rules[d.rule];
        fprintf(out,"{\"schema\":1,\"ok\":%s,\"certificate\":\"%s\","
               "\"scope\":\"typed-ast\",\"profile\":\"%s\",\"rule\":\"%s\",\"function\":",
               status?"false":"true",result,info->profile,info->name);
        if (fn) json_string(out,fn->name); else fputs("null",out);
        if (graph.oversized)
            fprintf(out,",\"failure\":\"artifact-size-limit\",\"limitBytes\":%u",CAP);
        if (cache) {
            long long derive=0,replay_time=0,cache_time=0;
            unsigned hits=0;
            for (unsigned i=0;i<graph.count;i++) {
                derive+=graph.entries[i].derive_ns;
                replay_time+=graph.entries[i].replay_ns;
                cache_time+=graph.entries[i].cache_ns;
                hits+=graph.entries[i].hit;
            }
            fprintf(out,",\"cacheHit\":%s,\"derive_ns\":%lld,\"replay_ns\":%lld",
                !status && hits==graph.count?"true":"false",derive,replay_time);
            if (numerical_rule(d.rule)) {
                fprintf(out,",\"cache_ns\":%lld",cache_time);
                if (timed) {
                    long long issue=(end.tv_sec-begin.tv_sec)*1000000000LL+end.tv_nsec-begin.tv_nsec;
                    fprintf(out,",\"issue_ns\":%lld",issue);
                }
            }
            if (calls(&d)) fprintf(out,",\"lemmaHits\":%u,\"lemmas\":%u",hits,graph.count);
        }
        if (calls(&d)) {
            fprintf(out,",\"dependencies\":[");
            for (unsigned i=0;i+1<graph.count;i++) {
                ProofData *child=&graph.entries[i];
                fprintf(out,"%s{\"module\":",i?",":"");
                json_string(out,node_module(child->subject)->name);
                fprintf(out,",\"function\":");
                json_string(out,child->subject->name);
                fprintf(out,",\"rule\":\"%s\"",rules[child->rule].name);
                if (cache) fprintf(out,",\"cacheHit\":%s",child->hit?"true":"false");
                if (numerical_rule(child->rule)) {
                    fprintf(out,",\"absoluteError\":{\"numerator\":\"%" PRIu64
                            "\",\"denominator\":\"%" PRIu64 "\"}",
                            child->product.numerator,child->product.denominator);
                    if (cache) fprintf(out,",\"derive_ns\":%lld,\"replay_ns\":%lld,\"cache_ns\":%lld",
                                       child->derive_ns,child->replay_ns,child->cache_ns);
                }
                fprintf(out,"}");
            }
            fprintf(out,"]");
        }
        if (supported) {
            fprintf(out,",\"start\":%zu,\"end\":%zu,\"width\":%u",(size_t)fn->span.start,(size_t)fn->span.end,d.width);
            if (numerical_rule(d.rule)) {
                fprintf(out,",\"absoluteError\":{\"numerator\":\"%" PRIu64
                        "\",\"denominator\":\"%" PRIu64 "\"}",d.product.numerator,d.product.denominator);
                if (!status && d.rule==IEEE_PRODUCT)
                    fprintf(out,",\"halfGap\":\"1/%s\"",d.width==64 ? "17179869184" : "32");
                if (!status && d.rule!=IEEE_PRODUCT) {
                    unsigned *box=d.steps[0],*r=d.steps[1],*error=d.steps[2];
                    fprintf(out,",\"inputRadii\":[%u,%u,%u],\"roundings\":%u,"
                                "\"productRadius\":%u,\"sumRadius\":%u,"
                                "\"errorEnclosure\":\"%u/%" PRIu64 "\"",
                            box[0],box[1],box[2],box[3],r[0],r[1],error[2],UINT64_C(1)<<error[3]);
                }
            } else if (d.rule!=QUOTIENT) fprintf(out,",\"signed\":%s",d.signed_type?"true":"false");
            else fprintf(out,",\"divisor\":%u",d.divisor);
        }
        if (!supported && fn && !path)
            fprintf(out,",\"start\":%zu,\"end\":%zu",(size_t)fn->span.start,(size_t)fn->span.end);
        if (d.rule==UNSIGNED_PACK && !status)
            fprintf(out,",\"inputWidths\":[%u,%u,%u],\"bitOffsets\":[%u,%u,0]",
                    d.steps[0][0],d.steps[0][2],d.steps[1][0],d.steps[0][1],d.steps[0][3]);
        if (d.rule==UNSIGNED_FIELD && !status)
            fprintf(out,",\"inputWidth\":%u,\"bitOffset\":%u",d.branch[0],d.steps[0][0]);
        if (d.rule==LITERAL_WINDOW && !status) {
            char text[33];
            literal_hex(&d,text);
            fprintf(out,",\"literalHex\":\"%s\",\"windowLength\":%u",text,d.literal[6]);
        }
        if ((d.rule==PREDICATE || d.rule==PREFIX || d.rule==ALL_BYTES) && !status)
            predicate_report(out,&d);
        if ((d.rule==FOLD || d.rule==MAPPED_FOLD) && !status) fold_report(out,&d);
        if ((d.rule==BYTE_MAP || d.rule==RESULT_MAP) && !status) map_report(out,&d);
        if (d.rule==AFFINE && !status)
            fprintf(out,",\"operations\":%u,\"preconditions\":%u,\"postconditions\":%u",
                    d.affine->ops,d.affine->pres,d.affine->posts);
        if (d.rule==LOWER_BOUND && !status)
            fprintf(out,",\"conditional\":{\"assumption\":\"nondecreasing(a)\","
                   "\"predicate\":\"a[i]>=v\",\"checked\":[\"prefix-less\",\"suffix-at-least\","
                   "\"first-position\",\"absence\"]}");
        if (d.rule==FIRST && !status)
            fprintf(out,",\"predicate\":\"a[i]%sv\"",comparisons[d.branch[2]]);
        if ((d.rule==BYTE_READ || d.rule==BYTE_WRITE) && !status) {
            Node *error=d.subject->type->elem->error->decl;
            fprintf(out,",\"byteOrder\":\"%s\",\"errorType\":\"%s.%s\"",
                   byte_order(&d),node_module(error)->name,error->name);
        }
        fprintf(out,",\"checked\":%s,\"trusted\":[\"frontend\",\"goal reconstruction\","
               "\"C100 checker and interpreter\"",status?"[]":info->goals);
        if (supported) fprintf(out,",\"%s\",\"%s\"",info->premise,info->inference);
        if (d.rule==MAPPED_FOLD)
            fprintf(out,",\"unsigned-byte-v1\",\"ordered-byte-map-v1\",\"radix-expansion-v1\"");
        if (d.rule==ALL_BYTES || d.rule==LITERAL_WINDOW)
            fprintf(out,",\"integer-total-order-v1\"");
        if (d.rule==PREFIX || d.rule==ALL_BYTES)
            fprintf(out,",\"linear-induction-v1\",\"unsigned-byte-v1\",\"boolean-table-substitution-v1\"");
        if (d.rule==FIRST) fprintf(out,",\"linear-induction-v1\",\"integer-total-order-v1\"");
        if (d.rule==BYTE_WRITE) fprintf(out,",\"natural-division-v1\",\"euclidean-remainder-v1\"");
        if (d.rule==BYTE_READ || d.rule==BYTE_WRITE)
            fprintf(out,",\"integer-total-order-v1\",\"nonnegative-linear-v1\"");
        if (d.rule==EQUAL) fprintf(out,",\"shared-slice-usize-v1\",\"lexicographic-induction-v1\"");
        if (d.rule==COMPARE || d.rule==EQUAL) fprintf(out,",\"integer-total-order-v1\",\"nonnegative-linear-v1\"");
        if (d.rule==LOWER_BOUND) fprintf(out,",\"integer-bisection-v1\",\"integer-total-order-v1\"");
        if (d.rule==COMPOSE || d.rule==BISECT || d.rule==LOWER_BOUND)
            fprintf(out,",\"natural-division-v1\",\"nonnegative-linear-v1\"");
        fprintf(out,"],\"whole_program\":false,\"native_code\":false}");
        if (path) fputc('\n',out);
    } else if (graph.oversized)
        fprintf(stderr,"C100 certificate for %s exceeds the %u-byte artifact limit\n",name,CAP);
    else fprintf(status?stderr:out,"C100 certificate %s for %s (typed function only)\n",result,name);
    return ferror(out)?2:status;
}

static void release_batch(CertificateBatch *batch) {
    context_free(&batch->kernel.context);
    context_free(&batch->constructor.context);
}

int certificate(Context *c,const char *name,const char *path,bool replay,bool json,const char *cache) {
    CertificateBatch batch={0};
    Node *fn=find_function(c,name);
    if (!replay && numerical_increment(fn)) return numerical_counterexample(c,fn,json);
    int rc=report_one(stdout,c,&batch,fn,name,path,replay,json,cache);
    release_batch(&batch);
    return rc;
}

/* Merge the two source-ordered lists. A generic template has no single
 * concrete theorem. Report it once and never count its specializations
 * or declarations from imports as additional source functions. */
int write_coverage(FILE *out,Module *m,CoverageTotals *sum) {
    /* The selected module owns the certificate identity even when the
     * caller reached it through another module's checked import graph. */
    Context module={.modules=m};
    CertificateBatch batch={0};
    Node *ordinary=m->decls,*generic=m->templates;
    unsigned total=0;
    fprintf(out,"{\"schema\":1,\"scope\":\"root-source-functions\",\"module\":");
    json_string(out,m->name);
    fprintf(out,",\"whole_program\":false,\"native_code\":false,\"functions\":[");
    for (;;) {
        while (ordinary && (ordinary->kind!=N_FUNC || node_extra(ordinary)->generic_origin))
            ordinary=ordinary->next;
        if (!ordinary && !generic) break;
        Node **at=generic && (!ordinary || generic->span.start<ordinary->span.start) ?
                  &generic : &ordinary;
        Node *fn=*at;
        *at=fn->next;
        if (total++) fputc(',',out);
        report_one(out,&module,&batch,fn,fn->name,NULL,false,true,NULL);
        if (ferror(out)) break;
    }
    release_batch(&batch);
    context_free(&module);
    if (sum) {
        sum->total+=total;
        sum->checked+=batch.checked;
        sum->unsupported+=batch.unsupported;
        sum->rejected+=batch.rejected;
        sum->failed+=batch.failed;
    }
    int rc=batch.failed ? 2 : batch.rejected ? 1 : 0;
    fprintf(out,"],\"summary\":{\"total\":%u,\"checked\":%u,\"unsupported\":%u,"
           "\"rejected\":%u,\"failed\":%u},\"ok\":%s}",
           total,batch.checked,batch.unsupported,batch.rejected,batch.failed,rc?"false":"true");
    return ferror(out) ? 2 : rc;
}

int certificate_coverage(Context *c) {
    int rc=write_coverage(stdout,c->modules,NULL);
    fputc('\n',stdout);
    return fflush(stdout) || ferror(stdout) ? 2 : rc;
}

/* An exact prefix policy also binds the caller's input domain. Never
 * let a new precondition silently replace clamping for the same mask. */
static const char *pinned_set(const char *name,Rule rule,unsigned clamped) {
    const char *base=rules[rule].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return NULL;
    const char *mask=name+n+1;
    if (rule==PREFIX) {
        const char *mode=clamped ? "clamped:" : "bounded:";
        if (strncmp(mask,mode,strlen(mode))) return NULL;
        mask+=strlen(mode);
    }
    return strlen(mask)==64 && strspn(mask,"0123456789abcdef")==64 ? mask : NULL;
}

/* Exact tagged policies bind module.Enum:First,Second,...: before the
 * 256 codes. Restrict syntax even for a rule that will never be replayed. */
static const char *pin_ident(const char *p) {
    const char *letters="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_";
    if (!*p || !strchr(letters,*p)) return NULL;
    do ++p; while (*p && (strchr(letters,*p) || (*p>='0' && *p<='9')));
    return p;
}

static bool pinned_map(const char *name,Rule rule,ProofData *d) {
    const char *base=rules[rule].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return false;
    const char *p=name+n+1;
    unsigned width=2;
    if (rule==RESULT_MAP) {
        if (strlen(p)>CAP) return false;
        const char *type=p;
        p=pin_ident(p);
        if (!p || *p!='.') return false;
        do p=pin_ident(p+1); while (p && *p=='.');
        if (!p || *p!=':') return false;
        Node *member=NULL;
        if (d) {
            Node *e=d->subject->type->elem->error->decl;
            size_t m=strlen(node_module(e)->name);
            if ((size_t)(p-type)!=m+1+strlen(e->name) || strncmp(type,node_module(e)->name,m) ||
                type[m]!='.' || strncmp(type+m+1,e->name,strlen(e->name))) return false;
            member=node_extra(e)->params;
        }
        unsigned count=0;
        do {
            const char *start=p+1;
            p=pin_ident(start);
            if (!p || ++count>256) return false;
            if (d) {
                if (!member || strlen(member->name)!=(size_t)(p-start) ||
                    strncmp(start,member->name,p-start)) return false;
                member=member->next;
            }
        } while (*p==',');
        if (*p!=':' || member) return false;
        p++;
        width=3;
    }
    if (strlen(p)!=256*width || strspn(p,"0123456789abcdef")!=256*width) return false;
    if (width==3)
        for (unsigned i=0;i<256;i++) if (p[3*i]>'1') return false;
    if (!d) return true;
    char values[769];
    map_values(d,values);
    return !strcmp(p,values);
}

/* An exact fold policy fixes the arity, radix and permutation. A mapped
 * fold additionally fixes the result for every possible input byte. */
static bool pinned_fold(const char *name,Rule rule,ProofData *d) {
    const char *base=rules[rule].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return false;
    const char *p=name+n+1;
    unsigned radix=0,count=0,mask=0;
    if (*p=='0') return false;
    while (*p>='0' && *p<='9') {
        radix=radix*10+(*p++-'0');
        if (radix>256) return false;
    }
    if (radix<2 || *p!=':') return false;
    ++p;
    ProofData *fold=d && rule==MAPPED_FOLD ? d->callee[1] : d;
    while (*p>='0' && *p<='3') {
        unsigned index=*p++-'0';
        if (count==4 || (fold && fold->branch[2+count]!=index)) return false;
        mask|=1u<<index;
        count++;
    }
    if (count<2 || mask!=(1u<<count)-1 ||
        (fold && (fold->branch[0]!=count || fold->branch[7]!=radix))) return false;
    if (rule==FOLD) return !*p;
    if (*p!=':' || strlen(p+1)!=512 || strspn(p+1,"0123456789abcdef")!=512) return false;
    if (!d) return true;
    char values[769];
    map_values(d->callee[0],values);
    return !strcmp(p+1,values);
}

/* Bind layouts to the actual widths and kernel-checked offsets. */
static bool layout_values(const char *name,Rule rule,unsigned *values,unsigned count) {
    const char *base=rules[rule].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return false;
    const char *p=name+n+1;
    for (unsigned i=0;i<count;i++) {
        values[i]=0;
        const char *start=p;
        while (*p>='0' && *p<='9') {
            values[i]=10*values[i]+(unsigned)(*p++-'0');
            if (values[i]>64) return false;
        }
        if (p==start || (*start=='0' && p!=start+1)) return false;
        if (i+1<count && *p++!=':') return false;
    }
    return !*p;
}

static bool pinned_pack(const char *name,ProofData *d) {
    unsigned v[6];
    if (!layout_values(name,UNSIGNED_PACK,v,6) || (v[0]!=32 && v[0]!=64)) return false;
    for (unsigned i=1;i<6;i+=2) if (v[i]!=8 && v[i]!=16 && v[i]!=32) return false;
    if (v[1]+v[2]>v[0] || v[3]+v[4]>v[2] || v[5]>v[4]) return false;
    return !d || (v[0]==d->width && v[1]==d->steps[0][0] && v[2]==d->steps[0][1] &&
                  v[3]==d->steps[0][2] && v[4]==d->steps[0][3] && v[5]==d->steps[1][0]);
}

static bool pinned_field(const char *name,ProofData *d) {
    unsigned values[3];
    if (!layout_values(name,UNSIGNED_FIELD,values,3)) return false;
    unsigned input=values[0],offset=values[1],width=values[2];
    if ((input!=16 && input!=32 && input!=64) ||
        (width!=8 && width!=16 && width!=32) || width>=input || offset+width>input) return false;
    return !d || (input==d->branch[0] && offset==d->steps[0][0] && width==d->width);
}

static bool pinned_literal(const char *name,ProofData *d) {
    const char *base=rules[LITERAL_WINDOW].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return false;
    const char *text=name+n+1;
    size_t length=strlen(text);
    if (!length || length>32 || length%2 || strspn(text,"0123456789abcdef")!=length) return false;
    if (!d) return true;
    char actual[33];
    literal_hex(d,actual);
    return !strcmp(text,actual);
}

/* Pin the exact width and source rational. A different, weaker
 * postcondition can still have a perfectly valid certificate. */
static bool pinned_product(const char *name,Rule rule,ProofData *root) {
    const char *base=rules[rule].name;
    size_t n=strlen(base);
    if (strncmp(name,base,n) || name[n]!='=') return false;
    const char *p=name+n+1;
    unsigned root_fields=rule==IEEE_PRODUCT ? 3 : 6;
    unsigned count=root_fields+(rule==IEEE_PRODUCT_ADD ? 2 : 0);
    uint64_t values[8]={0};
    for (unsigned i=0;i<count;++i) {
        const char *start=p;
        while (*p>='0' && *p<='9') {
            unsigned digit=(unsigned)(*p++-'0');
            if (values[i]>(UINT64_MAX-digit)/10) return false;
            values[i]=values[i]*10+digit;
        }
        if (p==start || (*start=='0' && p!=start+1)) return false;
        if (i+1<count && *p++!=':') return false;
    }
    if (*p || (values[0]!=32 && values[0]!=64) || !values[root_fields-1] || !values[count-1])
        return false;
    ProductGoal *goal=root ? &root->product : NULL;
    for (unsigned i=1;i<root_fields-2;i++)
        if (!values[i] || values[i]>1000 || (goal && goal->limit[i-1]!=values[i])) return false;
    if (root && rule==IEEE_PRODUCT_ADD) {
        ProductGoal *child=&root->callee[0]->product;
        if (child->numerator!=values[6] || child->denominator!=values[7]) return false;
    }
    return !goal || (goal->width==values[0] && goal->numerator==values[root_fields-2] &&
                     goal->denominator==values[root_fields-1]);
}

bool certificate_rule(const char *name) {
    if (pinned_product(name,IEEE_PRODUCT,NULL) || pinned_product(name,IEEE_FMA,NULL) ||
        pinned_product(name,IEEE_MUL_ADD,NULL) || pinned_product(name,IEEE_PRODUCT_ADD,NULL)) return true;
    if (pinned_pack(name,NULL) || pinned_field(name,NULL) || pinned_literal(name,NULL) ||
        pinned_set(name,ALL_BYTES,0)) return true;
    if (pinned_fold(name,FOLD,NULL) || pinned_fold(name,MAPPED_FOLD,NULL)) return true;
    if (pinned_set(name,PREDICATE,0) || pinned_set(name,PREFIX,0) ||
        pinned_set(name,PREFIX,1) || pinned_map(name,BYTE_MAP,NULL) ||
        pinned_map(name,RESULT_MAP,NULL)) return true;
    for (size_t i=1;i<sizeof rules/sizeof *rules;++i)
        if (rules[i].name && !strcmp(name,rules[i].name)) return true;
    return false;
}

static int check_one(Context *c,const char *name,const char *path,const char *rule,
                     ReplayKernel *kernel,ReplayKernel *constructor) {
    if (!path && !constructor->source) return 2;
    ProofGraph graph={0};
    Node *fn=find_function(c,name);
    ProofData *root=reconstruct(&graph,fn);
    if (!root) return 1;
    int rc=execute(c,&graph,path,path!=NULL,NULL,kernel,constructor);
    /* Only replay knows which rule was actually discharged. A legacy
     * artifact can establish less than a newly reconstructed goal. */
    if (!rc && rule && strcmp(rule,rules[root->rule].name)) {
        if (numerical_rule(root->rule)) return pinned_product(rule,root->rule,root) ? 0 : 1;
        if (root->rule==UNSIGNED_PACK) return pinned_pack(rule,root) ? 0 : 1;
        if (root->rule==UNSIGNED_FIELD) return pinned_field(rule,root) ? 0 : 1;
        if (root->rule==LITERAL_WINDOW) return pinned_literal(rule,root) ? 0 : 1;
        if (root->rule==FOLD || root->rule==MAPPED_FOLD)
            return pinned_fold(rule,root->rule,root) ? 0 : 1;
        if (root->rule==BYTE_MAP || root->rule==RESULT_MAP)
            return pinned_map(rule,root->rule,root) ? 0 : 1;
        if (root->rule!=PREDICATE && root->rule!=PREFIX && root->rule!=ALL_BYTES) return 1;
        const char *wanted=pinned_set(rule,root->rule,root->branch[0]);
        if (!wanted) return 1;
        char actual[65];
        predicate_mask(root,actual);
        if (strcmp(actual,wanted)) return 1;
    }
    return rc;
}

/* Separate bundles never share assumptions. A failure in any bundle
 * stops the whole publication. */
int replay_required(Context *c,const RequiredProofs *set,unsigned *checked) {
    return replay_frozen(c,set,NULL,checked);
}

int replay_frozen(Context *c,const RequiredProofs *set,const ProofInputs *inputs,unsigned *checked) {
    ReplayKernel kernel={.source=inputs ? inputs->checker : NULL};
    ReplayKernel constructor={.source=inputs ? inputs->constructor : NULL};
    int rc=0;
    *checked=0;
    for (unsigned i=0; i<set->count; ++i) {
        kernel.evidence=inputs && set->artifact[i] ? &inputs->artifacts[i] : NULL;
        rc=check_one(c,set->function[i],set->artifact[i],set->rule[i],&kernel,&constructor);
        if (rc) break;
        ++*checked;
    }
    context_free(&kernel.context);
    context_free(&constructor.context);
    return rc;
}
