/* One exact postcondition over stored IEEE operands. The checker consumes
 * words and integer ratios only. No host floating operation decides a claim. */
#include "numerical.h"
#include "semantic_cache.h"
#include <inttypes.h>
#include <string.h>
#include <time.h>

static bool binary(Node *n,const char *op) {
    return n && n->kind==N_BINARY && !strcmp(n->name,op);
}

static bool ident(Node *n,const char *name) {
    return n && n->kind==N_ID && !strcmp(n->name,name);
}

static bool raw_call(Node *n,const char *name,bool pair) {
    return n && n->kind==N_CALL && !n->type_args && ident(n->left,name) &&
           n->args && (pair ? n->args->next && !n->args->next->next : !n->args->next);
}

static bool exact(Node *n,const char *param) {
    return raw_call(n,"real",false) && ident(n->args,param);
}

static bool ratio_term(Node *n,uint64_t *value) {
    if (n->kind!=N_INT || !*n->name) return false;
    uint64_t x=0;
    for (const char *p=n->name; *p; ++p) {
        unsigned digit=(unsigned)(*p-'0');
        if (digit>9 || x>(UINT64_MAX-digit)/10) return false;
        x=10*x+digit;
    }
    *value=x;
    return true;
}

static Node *word(Context *c,Node *token,Type *type,uint64_t value) {
    Node *n=arena_alloc(c,sizeof *n);
    *n=*token;
    n->next=NULL;
    n->value=value;
    n->type=type;
    return n;
}

static bool signature(Node *fn,bool pair) {
    if (!fn || fn->kind!=N_FUNC || fn->type_params || fn->generic_origin ||
        (fn->flags & F_ASYNC) || !fn->type || !fn->params) return false;
    Type *result=fn->type->elem;
    Node *x=fn->params, *y=x->next;
    return result->kind==TY_FLOAT && (result->bits==32 || result->bits==64) &&
        same_type(x->type,result) && (pair ? y && !y->next && same_type(y->type,result) : !y);
}

/* This deliberately small grammar has no executable interpretation.
 * Recognize the whole scoped formula or leave it to ordinary checking.
 * The original syntax remains available for cloning after an edit. */
bool numerical_clause(Context *c,Node *fn,Node *q,Type *boolean,Type *u64) {
    if (q->kind!=N_ENSURES || !signature(fn,true) || !binary(q->left,"<=")) return false;
    Node *x=fn->params, *y=x->next;
    Node *abs=q->left->left, *ratio=q->left->right;
    if (!raw_call(abs,"abs",false) || !raw_call(ratio,"rational",true)) return false;
    const char *reserved[]={"abs","real","rational"};
    for (unsigned i=0; i<3; ++i)
        if (semantic_global(fn->module,reserved[i]) || !strcmp(x->name,reserved[i]) ||
            !strcmp(y->name,reserved[i])) return false;
    Node *diff=abs->args;
    if (!binary(diff,"-") || !exact(diff->left,"result") || !binary(diff->right,"*") ||
        !exact(diff->right->left,x->name) || !exact(diff->right->right,y->name)) return false;
    uint64_t num,den;
    if (!ratio_term(ratio->args,&num) || !ratio_term(ratio->args->next,&den) || !den) {
        diagnose(c,ratio->span,"E0400","Expected rational(u64 literal, positive u64 literal)");
        return true;
    }
    q->variant_callee=q->left;
    q->kind=N_ACCURACY;
    q->type=boolean;
    q->left=word(c,ratio->args,u64,num);
    q->right=word(c,ratio->args->next,u64,den);
    return true;
}

static bool reference(Node *n,Node *parameter) {
    return n && n->kind==N_ID && n->binding==parameter &&
           (parameter || ident(n,"result"));
}

static bool unary(Node *n,const char *name,Node *param) {
    return n && n->kind==N_FLOAT_BUILTIN && !strcmp(n->name,name) &&
           n->args && !n->args->next && reference(n->args,param);
}

static bool literal(Node *n,unsigned width,uint64_t bits) {
    return n && (n->kind==N_FLOAT || n->kind==N_INT) && n->type->kind==TY_FLOAT &&
           n->type->bits==width && n->value==bits;
}

static bool limited(Node *n,Node *param,unsigned width) {
    return binary(n,"<=") && unary(n->left,"abs",param) &&
           literal(n->right,width,width==64 ? UINT64_C(0x408f400000000000) : 0x447a0000);
}

static Node *returned(Node *fn) {
    Node *stmt=fn->body ? fn->body->body : NULL;
    return stmt && !stmt->next && stmt->kind==N_RETURN ? stmt->left : NULL;
}

bool numerical_product(Node *fn,ProductGoal *goal) {
    if (!signature(fn,true)) return false;
    Node *x=fn->params,*y=x->next, *r=returned(fn);
    unsigned width=fn->type->elem->bits;
    if (!binary(r,"*") || !reference(r->left,x) || !reference(r->right,y)) return false;
    Node *p=fn->clauses;
    if (!p || p->kind!=N_REQUIRES || !binary(p->left,"&&") ||
        !unary(p->left->left,"finite",x) || !unary(p->left->right,"finite",y)) return false;
    p=p->next;
    if (!p || p->kind!=N_REQUIRES || !binary(p->left,"&&") ||
        !limited(p->left->left,x,width) || !limited(p->left->right,y,width)) return false;
    p=p->next;
    if (!p || p->kind!=N_ENSURES || !unary(p->left,"finite",NULL)) return false;
    p=p->next;
    if (!p || p->kind!=N_ACCURACY || p->next || !p->right->value) return false;
    *goal=(ProductGoal){width,p->left->value,p->right->value};
    return true;
}

bool numerical_increment(Node *fn) {
    if (!signature(fn,false)) return false;
    Node *x=fn->params,*r=returned(fn),*p=fn->clauses;
    unsigned width=fn->type->elem->bits;
    uint64_t one=width==64 ? UINT64_C(0x3ff0000000000000) : 0x3f800000;
    if (!p || p->kind!=N_REQUIRES || !unary(p->left,"finite",x)) return false;
    p=p->next;
    return p && p->kind==N_ENSURES && !p->next && binary(p->left,"==") &&
           reference(p->left->left,NULL) && literal(p->left->right,width,one) &&
           binary(r,"-") && reference(r->right,x) && binary(r->left,"+") &&
           reference(r->left->left,x) && literal(r->left->right,width,one);
}

/* Resolve the integer replay program and its dependencies exclusively from
 * the installation. An installed checker cannot recursively check itself.
 * The command driver and each forked verifier are single-threaded. */
static int query(Context *kernel,const char *name,const uint64_t *args,unsigned count) {
    static bool loading;
    if (!kernel->modules) {
        if (loading) return -1;
        Options o={.file=sibling(kernel,"../tools/rounding.c100"),
                   .root=sibling(kernel,".."),.timeout=-1};
        if (!o.file || !o.root) return -1;
        loading=true;
        Program *p=compile(kernel,&o,NULL);
        loading=false;
        if (!p || p->tasks || kernel->failed || kernel->errors) return -1;
    }
    Node *fn=find_function(kernel,name);
    if (!fn || fn->effects || strcmp(fn->type->elem->name,"i32")) return -1;
    unsigned i=0;
    for (Node *a=fn->params; a; a=a->next,++i) {
        const char *type=!i ? "u32" : !strcmp(name,"product_bound") && i>=3 ? "i32" : "u64";
        if (strcmp(a->type->name,type)) return -1;
    }
    if (i!=count) return -1;
    Outcome out=evaluate(kernel,fn,args,UINT64_C(10000000));
    return out.trap || out.value>1 ? -1 : (int)out.value;
}

/* Proposed exponents are untrusted. product_bound derives the endpoint
 * binade and checks every gap through that field on the integer grid. */
static int bound(Context *kernel,const ProductGoal *g,unsigned top,unsigned spacing) {
    if (top>30 || spacing>127) return -1;
    uint64_t args[]={g->width,g->numerator,g->denominator,top,0u-spacing};
    int checked=query(kernel,"product_bound",args,5);
    /* Independently compare n/d >= 1/2^34 (or 1/32) without n*2^34
     * overflow. Disagreement with the integer replay is a tool failure. */
    uint64_t scale=g->width==64 ? UINT64_C(17179869184) : 32;
    uint64_t least=g->denominator/scale+(g->denominator%scale!=0);
    return checked==(g->numerator>=least) ? checked : -1;
}

/* First row: operand limits, endpoint, top binade. Second: precision
 * without the hidden bit, exponent bias and negative gap/half-gap powers. */
int numerical_replay(const ProductGoal *g,unsigned steps[][4],bool generate) {
    unsigned *range=steps[0],*grid=steps[1];
    if (generate) {
        range[0]=range[1]=1000;
        range[2]=range[0]*range[1];
        range[3]=0;
        for (unsigned x=range[2]; x>1; x/=2) range[3]++;
        grid[0]=g->width==64 ? 52 : 23;
        grid[1]=g->width==64 ? 1023 : 127;
        grid[2]=grid[0]-range[3];
        grid[3]=grid[2]+1;
        return 0;
    }
    if (range[0]!=1000 || range[1]!=1000 || range[2]!=1000000 || range[3]!=19 ||
        grid[0]!=(g->width==64 ? 52u : 23u) || grid[1]!=(g->width==64 ? 1023u : 127u) ||
        grid[2]+range[3]!=grid[0] || grid[3]!=grid[2]+1) return 1;
    Context kernel={0};
    int status=bound(&kernel,g,range[3],grid[2]);
    context_free(&kernel);
    return status<0 ? 2 : status ? 0 : 1;
}

static bool expired(clock_t start,long timeout) {
    if (timeout<0) return false;
    clock_t now=clock();
    return !timeout || now==(clock_t)-1 || start==(clock_t)-1 || now<start ||
           (double)(now-start)*1000.0/CLOCKS_PER_SEC>=(double)timeout;
}

/* Report a refutation only after the independent checker verifies the
 * complete word trace, including its entry premises. The replay arguments
 * are decimal strings so JSON clients never lose a low bit. */
static bool refute(Context *c,Context *kernel,Node *fn,const ProductGoal *g,
                   clock_t start,long timeout) {
    unsigned width=fn->type->elem->bits;
    uint64_t x=g ? (width==64 ? UINT64_C(4649966615260037120) : 1145044992)
                 : (width==64 ? UINT64_C(4845873199050653696) : 1266679808);
    uint64_t second=g ? x+2 : x;
    uint64_t y=g ? (width==64 ? UINT64_C(4693313761673478146) : 1225785346) : 0;
    const char *action=g ? "replay_product" : "replay_increment";
    uint64_t product[]={width,g ? g->numerator : 0,g ? g->denominator : 0,x,second,y};
    uint64_t increment[]={width,x,second,y};
    int rc=query(kernel,action,g ? product : increment,g ? 6 : 4);
    if (expired(start,timeout)) return false;
    if (rc!=1) { c->failed=true; return false; }
    char premise[96]="";
    if (g) snprintf(premise,sizeof premise,"\"%" PRIu64 "\",\"%" PRIu64 "\",",
                    g->numerator,g->denominator);
    size_t capacity=1024+strlen(fn->name);
    char *fields=arena_alloc(c,capacity);
    snprintf(fields,capacity,",\"certificate\":\"refuted\",\"scope\":\"typed-ast\","
             "\"profile\":\"strict-ieee-v1\",\"rule\":\"%s\",\"function\":\"%s\","
             "\"whole_program\":false,\"native_code\":false,\"checked\":[],"
             "\"witness\":{\"file\":\"tools/rounding.c100\",\"function\":\"%s\","
             "\"args\":[\"%u\",%s\"%" PRIu64 "\",\"%" PRIu64 "\",\"%" PRIu64 "\"]}",
             g ? "ieee-product-v1" : "ieee-increment-v1",fn->name,action,width,premise,x,second,y);
    c->json_fields=fields;
    diagnose(c,fn->span,"E0701","Refuted by %s on binary%u words %" PRIu64 ", %" PRIu64 ", %" PRIu64,
             action,width,x,second,y);
    return true;
}

static void unavailable(Context *c,Span where) {
    c->failed=true;
    c->json_fields=",\"certificate\":\"unknown\",\"failure\":\"numerical-checker-unavailable\","
                   "\"checked\":[],\"whole_program\":false,\"native_code\":false";
    diagnose(c,where,"E0700","Independent numerical replay unavailable");
}

int numerical_counterexample(Context *c,Node *fn,bool json) {
    Context kernel={0};
    if (!refute(c,&kernel,fn,NULL,0,-1)) unavailable(c,fn->span);
    context_free(&kernel);
    print_diagnostics(c,json);
    return c->failed ? 2 : 1;
}

bool numerical_check(Context *c,long timeout) {
    Context kernel={0};
    clock_t start=clock();
    unsigned count=0;
    for (Module *m=c->modules; m; m=m->next) {
        for (Node *fn=m->decls; fn; fn=fn->next) {
            if (fn->kind!=N_FUNC) continue;
            for (Node *q=fn->clauses; q; q=q->next) {
                if (q->kind!=N_ACCURACY) continue;
                ProductGoal goal;
                if (++count>64 || !numerical_product(fn,&goal)) {
                    diagnose(c,q->span,"E0700","Unsupported exact product goal or more than 64 goals");
                    goto done;
                }
                if (expired(start,timeout)) goto timed_out;
                int rc=bound(&kernel,&goal,19,goal.width==64 ? 33 : 4);
                if (expired(start,timeout)) goto timed_out;
                if (rc==1) { q->value=1; continue; }
                if (!rc && refute(c,&kernel,fn,&goal,start,timeout)) goto done;
                if (expired(start,timeout)) goto timed_out;
                unavailable(c,q->span);
                goto done;
timed_out:
                c->json_fields=",\"timeout\":true,\"certificate\":\"unknown\"";
                diagnose(c,q->span,"E0700","Exact product proof unknown (timeout)");
                goto done;
            }
        }
    }
done:
    context_free(&kernel);
    return !c->failed && !c->errors;
}
