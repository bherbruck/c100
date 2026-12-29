/* Exact postconditions over stored IEEE operands. The checker consumes
 * words and integer ratios only. No host floating operation decides a claim. */
#define _POSIX_C_SOURCE 200809L
#include "numerical.h"
#include "tool.h"
#include "semantic_cache.h"
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static bool binary(Node *n,const char *op) {
    return n && n->kind==N_BINARY && !strcmp(n->name,op);
}

static bool ident(Node *n,const char *name) {
    return n && n->kind==N_ID && !strcmp(n->name,name);
}

static bool raw_call(Node *n,const char *name,bool pair) {
    return n && n->kind==N_CALL && !node_extra(n)->type_args && ident(n->left,name) &&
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

static bool signature(Node *fn,unsigned count) {
    if (!fn || fn->kind!=N_FUNC || node_extra(fn)->type_params || node_extra(fn)->generic_origin ||
        (fn->flags & F_ASYNC) || !fn->type || !node_extra(fn)->params) return false;
    Type *result=fn->type->elem;
    if (result->kind!=TY_FLOAT || (result->bits!=32 && result->bits!=64)) return false;
    for (Node *param=node_extra(fn)->params;param;param=param->next) {
        if (!count || !same_type(param->type,result)) return false;
        --count;
    }
    return count==0;
}

/* This deliberately small grammar has no executable interpretation.
 * Recognize the whole scoped formula or leave it to ordinary checking.
 * The original syntax remains available for cloning after an edit. */
bool numerical_clause(Context *c,Node *fn,Node *q,Type *boolean,Type *u64) {
    if (q->kind!=N_ENSURES || !binary(q->left,"<=") ||
        (!signature(fn,2) && !signature(fn,3))) return false;
    Node *x=node_extra(fn)->params, *y=x->next, *z=y->next;
    Node *abs=q->left->left, *ratio=q->left->right;
    if (!raw_call(abs,"abs",false) || !raw_call(ratio,"rational",true)) return false;
    const char *reserved[]={"abs","real","rational"};
    for (unsigned i=0; i<3; ++i)
        if (semantic_global(node_module(fn),reserved[i]) || !strcmp(x->name,reserved[i]) ||
            !strcmp(y->name,reserved[i]) || (z && !strcmp(z->name,reserved[i]))) return false;
    Node *diff=abs->args;
    if (!binary(diff,"-") || !exact(diff->left,"result")) return false;
    Node *product=diff->right;
    if (z) {
        if (!binary(product,"+") || !exact(product->right,z->name)) return false;
        product=product->left;
    }
    if (!binary(product,"*") || !exact(product->left,x->name) ||
        !exact(product->right,y->name)) return false;
    uint64_t num,den;
    if (!ratio_term(ratio->args,&num) || !ratio_term(ratio->args->next,&den) || !den) {
        diagnose(c,ratio->span,"E0400","Expected rational(u64 literal, positive u64 literal)");
        return true;
    }
    extend_node(c,q)->detail.variant_callee=q->left;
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

/* Decode the typed literal in integer arithmetic. Only exact stored
 * integer endpoints in [1,1000] enter a certificate. */
static unsigned limit(Node *n,Node *param,unsigned width) {
    if (!binary(n,"<=") || !unary(n->left,"abs",param)) return 0;
    Node *bound=n->right;
    if ((bound->kind!=N_FLOAT && bound->kind!=N_INT) ||
        bound->type->kind!=TY_FLOAT || bound->type->bits!=width) return 0;
    unsigned bits=width==64 ? 52 : 23, bias=width==64 ? 1023 : 127;
    uint64_t field=bound->value>>bits, unit=UINT64_C(1)<<bits;
    if (field<bias || field>bias+9) return 0;
    uint64_t scale=unit>>(field-bias), significand=unit+bound->value%unit;
    if (significand%scale || significand/scale>1000) return 0;
    return (unsigned)(significand/scale);
}

static Node *returned(Node *fn) {
    Node *stmt=fn->body ? fn->body->body : NULL;
    return stmt && !stmt->next && stmt->kind==N_RETURN ? stmt->left : NULL;
}

bool numerical_product(Node *fn,ProductGoal *goal) {
    if (!signature(fn,2) && !signature(fn,3)) return false;
    Node *x=node_extra(fn)->params,*y=x->next,*z=y->next,*r=returned(fn);
    ProductGoal g={.width=fn->type->elem->bits,.operation=NUM_PRODUCT};
    if (z && r && r->kind==N_FLOAT_BUILTIN && !strcmp(r->name,"fma")) {
        Node *a=r->args;
        if (!reference(a,x) || !reference(a->next,y) || !reference(a->next->next,z) ||
            a->next->next->next) return false;
        g.operation=NUM_FUSED;
    } else {
        if (z) {
            if (!binary(r,"+") || !reference(r->right,z)) return false;
            g.operation=NUM_SEPARATE;
            r=r->left;
        }
        if (z && r && r->kind==N_CALL) {
            /* The only accepted child has exactly two operands and a
             * direct multiplication body. Thus recursion stops here. */
            Node *callee=r->left,*a=r->args;
            if (!callee || (callee->kind!=N_ID && callee->kind!=N_DOT) || node_extra(r)->type_args ||
                !reference(a,x) || !reference(a->next,y) || a->next->next) return false;
            Node *target=callee->binding;
            ProductGoal child;
            if (!signature(target,2) || !node_module(target) || target->effects ||
                !same_type(target->type->elem,fn->type->elem) ||
                !numerical_product(target,&child) || child.operation!=NUM_PRODUCT) return false;
            g.operation=NUM_PRODUCT_ADD;
            g.call=r;
        } else if (!binary(r,"*") || !reference(r->left,x) || !reference(r->right,y)) return false;
    }
    Node *p=node_extra(fn)->clauses;
    if (!p || p->kind!=N_REQUIRES || !binary(p->left,"&&")) return false;
    Node *test=p->left;
    if (z) {
        if (!unary(test->right,"finite",z) || !binary(test->left,"&&")) return false;
        test=test->left;
    }
    if (!unary(test->left,"finite",x) || !unary(test->right,"finite",y)) return false;
    p=p->next;
    if (!p || p->kind!=N_REQUIRES || !binary(p->left,"&&")) return false;
    test=p->left;
    if (z) {
        g.limit[2]=limit(test->right,z,g.width);
        if (!g.limit[2] || !binary(test->left,"&&")) return false;
        test=test->left;
    }
    g.limit[0]=limit(test->left,x,g.width);
    g.limit[1]=limit(test->right,y,g.width);
    if (!g.limit[0] || !g.limit[1] ||
        (!z && (g.limit[0]!=1000 || g.limit[1]!=1000))) return false;
    p=p->next;
    if (!p || p->kind!=N_ENSURES || !unary(p->left,"finite",NULL)) return false;
    p=p->next;
    if (!p || p->kind!=N_ACCURACY || p->next || !p->right->value) return false;
    g.clause=p;
    g.numerator=p->left->value;
    g.denominator=p->right->value;
    *goal=g;
    return true;
}

bool numerical_increment(Node *fn) {
    if (!signature(fn,1)) return false;
    Node *x=node_extra(fn)->params,*r=returned(fn),*p=node_extra(fn)->clauses;
    unsigned width=fn->type->elem->bits;
    uint64_t one=width==64 ? UINT64_C(0x3ff0000000000000) : 0x3f800000;
    if (!p || p->kind!=N_REQUIRES || !unary(p->left,"finite",x)) return false;
    p=p->next;
    return p && p->kind==N_ENSURES && !p->next && binary(p->left,"==") &&
           reference(p->left->left,NULL) && literal(p->left->right,width,one) &&
           binary(r,"-") && reference(r->right,x) && binary(r->left,"+") &&
           reference(r->left->left,x) && literal(r->left->right,width,one);
}

/* Optional installed tools can be missing in a partial installation.
 * An explicit lock or proof, when requested, must remain readable. */
static bool aliases(const struct stat *target,const char *path,bool optional) {
    struct stat input;
    if (stat(path,&input)) return !optional || errno!=ENOENT;
    return input.st_dev==target->st_dev && input.st_ino==target->st_ino;
}

/* Reject output and cache replacements of installed proof/lock tools,
 * including aliases through hard links, symlinks or directory spellings.
 * This check uses no candidate storage and needs no module to be loaded. */
bool proof_input(const struct stat *target,const Options *o) {
    if (o && o->locked && aliases(target,o->locked,false)) return true;
    if (o && o->required) {
        for (unsigned i=0;i<o->required->count;i++) {
            const char *path=o->required->artifact[i];
            if (path && aliases(target,path,false)) return true;
        }
    }
    static const char *files[]={"../tools/rounding.c100","../tools/ieee.c100",
        "../std/proof.c100","../tools/cert.c100","../tools/derive.c100","../tools/lock.c100"};
    char path[PATH_MAX];
    ssize_t n=readlink("/proc/self/exe",path,sizeof path);
    if (n<0 || (size_t)n>=sizeof path) return true;
    path[n]=0;
    char *end=strrchr(path,'/');
    if (!end) return true;
    ++end;
    for (unsigned i=0;i<sizeof files/sizeof *files;i++) {
        if (strlen(files[i])>=sizeof path-(size_t)(end-path)) return true;
        strcpy(end,files[i]);
        if (aliases(target,path,true)) return true;
    }
    return false;
}

static bool current(const Module *kernel) {
    for (const Module *m=kernel;m;m=m->next)
        if (!source_current(m->source)) return false;
    return true;
}

bool numerical_current(const Context *c) {
    return !c->modules || current(c->modules->numerical);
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
        if (!p || p->tasks || kernel->failed || kernel->errors || kernel->uses_float) return -1;
        /* Only this closed integer program is part of the trusted profile. */
        Module *m=kernel->modules;
        const char *names[]={"tools.rounding","tools.ieee","std.proof"};
        for (unsigned i=0;i<sizeof names/sizeof *names;i++,m=m->next)
            if (!m || strcmp(m->name,names[i])) return -1;
        if (m) return -1;
    }
    Node *fn=find_function(kernel,name);
    if (!fn || fn->effects || fn->type->elem->kind!=TY_INT || strcmp(fn->type->elem->name,"i32")) return -1;
    unsigned i=0;
    for (Node *a=node_extra(fn)->params; a; a=a->next,++i) {
        const char *type=!i ? "u32" : !strcmp(name,"product_bound") && i>=3 ? "i32" : "u64";
        if (a->type->kind!=TY_INT || strcmp(a->type->name,type)) return -1;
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

/* A candidate contains the three input caps and number of roundings,
 * product and final radii and binades, then two half-gap exponents and
 * their combined bound in units of 2^-e. Only checked caps reach here. */
static unsigned binade(unsigned radius) {
    unsigned top=0;
    while (radius>1) { radius/=2; ++top; }
    return top;
}

/* Compare n/d with one half-gap or their sum by splitting the
 * denominator before scaling. 2^54 * 1025 would overflow u64. Each
 * aligned remainder is smaller than scale <= 2^54. The integral
 * terms together are at most d/16. All exponents come from the
 * checked source box or a byte-for-byte match with its derivation. */
static bool allows(const ProductGoal *g,const unsigned *e) {
    uint64_t d=g->denominator,scale=UINT64_C(1)<<e[3];
    uint64_t least=d/scale,tail=d%scale;
    if (e[2]>1) {
        uint64_t weight=e[2]-1,other=scale/weight;
        least+=d/other;
        tail+=(d%other)*weight;
    }
    least+=tail/scale+(tail%scale!=0);
    return g->numerator>=least;
}

static void align_gaps(unsigned *error,unsigned rounds,unsigned p,unsigned s) {
    error[0]=p;
    error[1]=s;
    error[2]=rounds==1 ? 1 : 1+(1u<<(p-s));
    error[3]=rounds==1 ? s : p;
}

static void enclose(const ProductGoal *g,unsigned steps[][4]) {
    unsigned *box=steps[0],*bounds=steps[1],*error=steps[2];
    for (unsigned i=0;i<3;i++) box[i]=g->limit[i];
    box[3]=g->operation==NUM_FUSED ? 1 : 2;
    bounds[0]=box[0]*box[1];
    bounds[1]=bounds[0]+box[2];
    bounds[2]=binade(bounds[0]);
    bounds[3]=binade(bounds[1]);
    unsigned precision=g->width==64 ? 53 : 24;
    unsigned p=precision-bounds[2],s=precision-bounds[3];
    align_gaps(error,box[3],p,s);
    /* Preserve every successful v1 artifact. At an exactly represented
     * power of two the preceding field already covers the closed box.
     * The following field has no interior point in the box. */
    if (!allows(g,error)) {
        if (bounds[0]==(1u<<bounds[2])) ++p;
        if (bounds[1]==(1u<<bounds[3])) ++s;
        align_gaps(error,box[3],p,s);
    }
    if (g->call) {
        /* One child, ordered arguments and addend. */
        steps[3][0]=1;
        for (unsigned i=0;i<3;i++) steps[3][i+1]=i;
    }
}

static bool link_product(Context *kernel,const ProductGoal *caller,const ProductGoal *child,
                         unsigned half,unsigned steps[][4]) {
    if (!child || child->operation!=NUM_PRODUCT || child->clause->value!=NUM_PRODUCT) return false;
    unsigned *box=steps[0],*link=steps[3];
    uint64_t args[]={caller->width,child->width,child->limit[0],child->limit[1],half,
                     child->numerator,child->denominator,box[0],box[1],box[2],box[3],
                     link[0],link[1],link[2],link[3]};
    return query(kernel,"product_add_link",args,15)==1;
}

static int multiply_add(Context *kernel,const ProductGoal *g,unsigned steps[][4]) {
    unsigned *box=steps[0],*r=steps[1],*e=steps[2];
    uint64_t args[]={g->width,box[3],box[0],box[1],box[2],g->numerator,g->denominator,
                     r[0],r[1],r[2],r[3],e[0],e[1],e[2],e[3]};
    int checked=query(kernel,"multiply_add_bound",args,15);
    return checked==allows(g,e) ? checked : -1;
}

/* Workers borrow the exact checked kernel selected by the candidate. */
int numerical_replay(const Context *c,const ProductGoal *g,unsigned steps[][4],bool generate,
                     const ProductGoal *helper,unsigned helper_half) {
    if (!c->modules || !c->modules->numerical) return 2;
    Context kernel={.modules=c->modules->numerical};
    if (g->operation!=NUM_PRODUCT) {
        if (generate) { enclose(g,steps); return 0; }
        /* Bind all fields to the typed operation before using any
         * proposed exponents. The C100 program rederives every bound. */
        unsigned expected[4][4];
        enclose(g,expected);
        if (memcmp(expected,steps,(g->call ? 4u : 3u)*sizeof *steps)) return 1;
        if (g->call && !link_product(&kernel,g,helper,helper_half,steps)) return 2;
        int result=multiply_add(&kernel,g,steps);
        return result<0 ? 2 : result ? 0 : 1;
    }
    /* The original product rule retains its two-row encoding. */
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
    int status=bound(&kernel,g,range[3],grid[2]);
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
static void witness(Context *c,Node *fn,const char *rule,const char *action,
                    const uint64_t *args,unsigned count) {
    size_t capacity=1024+strlen(fn->name)+count*24;
    char *fields=arena_alloc(c,capacity);
    size_t used=snprintf(fields,capacity,",\"certificate\":\"refuted\",\"scope\":\"typed-ast\","
             "\"profile\":\"strict-ieee-v1\",\"rule\":\"%s\",\"function\":\"%s\","
             "\"whole_program\":false,\"native_code\":false,\"checked\":[],"
             "\"witness\":{\"file\":\"tools/rounding.c100\",\"function\":\"%s\",\"args\":[",
             rule,fn->name,action);
    for (unsigned i=0;i<count;i++)
        used+=snprintf(fields+used,capacity-used,"%s\"%" PRIu64 "\"",i?",":"",args[i]);
    strcpy(fields+used,"]}");
    c->json_fields=fields;
    char words[128];
    used=0;
    for (unsigned i=count==12 ? 7 : count-3;i<count;i++)
        used+=snprintf(words+used,sizeof words-used,"%s%" PRIu64,used?", ":"",args[i]);
    diagnose(c,fn->span,"E0701","Refuted by %s on binary%u words %s",
             action,fn->type->elem->bits,words);
}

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
    const uint64_t *args=g ? product : increment;
    unsigned count=g ? 6 : 4;
    int rc=query(kernel,action,args,count);
    if (expired(start,timeout)) return false;
    if (rc!=1 || !current(kernel->modules)) { c->failed=true; return false; }
    witness(c,fn,g ? "ieee-product-v1" : "ieee-increment-v1",action,args,count);
    return true;
}

/* Encode a positive coefficient times 2^-scale. Only bounded normal
 * numbers occur here. Never discard a nonzero bit by conversion. */
static uint64_t dyadic(unsigned precision,uint64_t coefficient,unsigned scale) {
    uint64_t unit=UINT64_C(1)<<(precision-1);
    unsigned field=(precision==53 ? 1023 : 127)+precision-1-scale;
    if (!coefficient) return 0;
    while (coefficient<unit) { coefficient*=2; --field; }
    while (coefficient>=unit*2) {
        if (coefficient%2) return 0;
        coefficient/=2;
        ++field;
    }
    return field*unit+(coefficient-unit);
}

/* Last interior binade of [0,radius] has half-gap 2^-scale. */
static unsigned half_scale(unsigned precision,unsigned radius) {
    return radius==1 ? precision+1 : precision-binade(radius-1);
}

/* Propose a lower-even tie at or above the first point of the largest
 * sum binade. With two roundings, try to make the first error point
 * the same way. If this cannot be done, the exact endpoint product
 * still supplies a final tie. Every word and the strict violation are
 * checked by the independent integer evaluator before publication. */
static bool sum_tie(const ProductGoal *g,uint64_t *words) {
    unsigned t=g->width==64 ? 53 : 24;
    unsigned a=g->limit[0],b=g->limit[1],c=g->limit[2];
    unsigned p=half_scale(t,a*b),s=half_scale(t,a*b+c);
    uint64_t first=UINT64_C(1)<<t;
    uint64_t x=a,y=b,product=(uint64_t)(a*b)<<s;
    unsigned u=0,v=0;
    if (g->operation!=NUM_FUSED) {
        /* (A*2^u-1)(B*2^v-1) fits in 54 bits since u+v=p and
         * A*B*2^p <= 2^(t+1). Each scale is in [2,28]. */
        unsigned left=t/2-binade(a),right=p-left;
        uint64_t l=((uint64_t)a<<left)-1,r=((uint64_t)b<<right)-1;
        uint64_t lower=l*r-1,alignment=UINT64_C(1)<<(p-s);
        if (lower>=first && lower%(4*alignment)==0 &&
            lower/alignment+((uint64_t)c<<s)>first) {
            x=l;
            y=r;
            u=left;
            v=right;
            product=lower/alignment;
        }
    }
    uint64_t result=product>first ? product : first;
    words[0]=dyadic(t,x,u);
    words[1]=dyadic(t,y,v);
    words[2]=dyadic(t,result-product+1,s);
    words[3]=g->operation==NUM_FUSED ? 0 : dyadic(t,product,s);
    words[4]=dyadic(t,result,s);
    return words[0] && words[1] && words[2] && words[4] &&
           (g->operation==NUM_FUSED || words[3]);
}

static int refute_sum(Context *c,Context *kernel,Node *fn,const ProductGoal *g,
                      clock_t start,long timeout) {
    bool wide=g->width==64, separate=g->operation!=NUM_FUSED;
    uint64_t args[]={g->width,separate?2:1,g->limit[0],g->limit[1],g->limit[2],
                     g->numerator,g->denominator,0,0,0,0,0};
    if (g->limit[0]>=768 && g->limit[1]>=769) {
        /* Preserve the original upward tie at 768 and its second
         * successor, with a negative half-gap for a second rounding. */
        args[7]=wide ? UINT64_C(4649966615260037120) : 1145044992;
        args[8]=args[7]+2;
        args[11]=wide ? UINT64_C(4693313761673478146) : 1225785346;
        if (separate) {
            args[9]=wide ? UINT64_C(13677432068324196352) : 3170893824u;
            args[10]=args[11];
        }
    } else if (!sum_tie(g,args+7)) return 0;
    int rc=query(kernel,"replay_multiply_add",args,12);
    if (expired(start,timeout) || rc<0 || !current(kernel->modules)) return -1;
    if (rc==1) witness(c,fn,g->call ? "ieee-product-add-v1" :
                       separate ? "ieee-mul-add-v1" : "ieee-fma-v1","replay_multiply_add",args,12);
    return rc;
}

static void unavailable(Context *c,Span where) {
    c->failed=true;
    c->json_fields=",\"certificate\":\"unknown\",\"failure\":\"numerical-checker-unavailable\","
                   "\"checked\":[],\"whole_program\":false,\"native_code\":false";
    diagnose(c,where,"E0700","Independent numerical replay unavailable");
}

int numerical_counterexample(Context *c,Node *fn,bool json) {
    /* A graph with an exact product already has a frozen checker. The
     * temporary context borrows its modules and owns no parent slabs. */
    Context kernel={.modules=c->modules->numerical};
    if (!refute(c,&kernel,fn,NULL,0,-1)) unavailable(c,fn->span);
    context_free(&kernel);
    print_diagnostics(c,json);
    return c->failed ? 2 : 1;
}

static bool discharge(Context *c,Context *kernel,Node *fn,ProductGoal *goal,
                      clock_t start,long timeout) {
    Node *q=goal->clause;
    int rc=-1;
    if (expired(start,timeout)) goto timed_out;
    if (goal->operation==NUM_PRODUCT)
        rc=bound(kernel,goal,19,goal->width==64 ? 33 : 4);
    else {
        unsigned steps[4][4];
        enclose(goal,steps);
        ProductGoal child;
        if (!goal->call || (numerical_product(goal->call->left->binding,&child) &&
            link_product(kernel,goal,&child,child.width==64 ? 34 : 5,steps)))
            rc=multiply_add(kernel,goal,steps);
    }
    if (expired(start,timeout)) goto timed_out;
    if (rc==1) { q->value=goal->operation; return true; }
    if (!rc && goal->operation!=NUM_PRODUCT) {
        int result=refute_sum(c,kernel,fn,goal,start,timeout);
        if (result==1) return false;
        if (result==0) {
            c->json_fields=",\"certificate\":\"unknown\",\"checked\":[]";
            diagnose(c,q->span,"E0700","Multiply-add enclosure insufficient and no checked counterexample");
            return false;
        }
    } else if (!rc && refute(c,kernel,fn,goal,start,timeout)) return false;
    if (expired(start,timeout)) goto timed_out;
    unavailable(c,q->span);
    return false;
timed_out:
    c->json_fields=",\"timeout\":true,\"certificate\":\"unknown\"";
    diagnose(c,q->span,"E0700","Exact arithmetic proof unknown (timeout)");
    return false;
}

bool numerical_check(Context *c,long timeout) {
    Context kernel={.pool=c->pool,.watch=c->watch};
    clock_t start=timeout<0 ? 0 : clock();
    unsigned count=0;
    /* Imports follow the root in source order. Delay callers until every
     * leaf in this exact graph passed. No prior snapshot lends its marker. */
    typedef struct Caller {
        ProductGoal goal;
        Node *fn;
        struct Caller *next;
    } Caller;
    Caller *head=NULL,**tail=&head;
    for (Module *m=c->modules; m; m=m->next) {
        for (Node *fn=m->decls; fn; fn=fn->next) {
            if (fn->kind!=N_FUNC) continue;
            for (Node *q=node_extra(fn)->clauses; q; q=q->next) {
                if (q->kind!=N_ACCURACY) continue;
                ProductGoal goal;
                if (++count>64 || !numerical_product(fn,&goal) || goal.clause!=q) {
                    diagnose(c,q->span,"E0700","Unsupported exact arithmetic goal or more than 64 goals");
                    goto done;
                }
                q->value=0;
                if (goal.call) {
                    Caller *entry=arena_alloc(c,sizeof *entry);
                    *entry=(Caller){goal,fn,NULL};
                    *tail=entry;
                    tail=&entry->next;
                } else if (!discharge(c,&kernel,fn,&goal,start,timeout)) goto done;
            }
        }
    }
    for (Caller *job=head;job;job=job->next)
        if (!discharge(c,&kernel,job->fn,&job->goal,start,timeout)) goto done;
    if (kernel.modules) {
        if (!current(kernel.modules)) unavailable(c,(Span){c->modules->source,0,0});
        else {
            /* Coverage may select an imported module as its own root.
             * Each view borrows the same program. Never attach caller
             * diagnostics, baseline, watch state or a previous snapshot. */
            for (Module *m=c->modules;m;m=m->next) m->numerical=kernel.modules;
            arena_adopt(c,&kernel);
        }
    }
done:
    context_free(&kernel);
    return !c->failed && !c->errors;
}
