#include "ir.h"
#include "semantic_cache.h"
#include <string.h>
#include <stdlib.h>
#include <inttypes.h>

typedef struct Region {
    unsigned mark;
    struct Region *parent;
} Region;
typedef struct Loop {
    unsigned top, breaks;
    Region *outer;
    struct Loop *parent;
} Loop;
typedef struct SlotUse {
    Function *caller, *target;
    unsigned pc;
    struct SlotUse *next;
} SlotUse;
typedef struct {
    bool relocating;
    SlotUse *uses;
    Context *ctx;
    Program *program;
    Context *temporary;
    Ins *scratch;
    unsigned capacity;
    Function *fn;
    Region *region;
    Loop *loop;
    unsigned result;
    bool post;
    jmp_buf stop;
} Builder;
typedef struct { unsigned slot, entry; } Local;

static unsigned expr(Builder *, Node *);
static void statement(Builder *, Node *);
static void finish(Builder *, Node *);

static void limit(Builder *b) {
    diagnose(b->ctx, b->fn->decl->span, "E0401", "Function exceeds seed storage limit");
    longjmp(b->stop, 1);
}

unsigned capture_offset(Node *p) { return p->extra->detail.capture_byte_offset; }

unsigned capture_alignment(Node *p) {
    if (p->flags & F_REF) return 8;
    Type *t = p->type;
    if (t->kind == TY_BOOL) return 1;
    if (t->kind == TY_INT || t->kind == TY_FLOAT || t->kind == TY_ENUM) return t->bits/8;
    return 8;
}

unsigned capture_size(Node *p) {
    if ((p->flags & F_REF) || p->type->bits) return capture_alignment(p);
    return 8*storage_cells(p->type);
}

static unsigned aligned(unsigned n, unsigned align) {
    return (n+align-1) & ~(align-1);
}

unsigned closure_size(Type *t) {
    if (t->representation == CALL_THIN) return 8;
    if (t->representation == CALL_BORROWED) return 16;
    Node *decl = t->decl;
    if (decl->extra->detail.closure.bytes) return decl->extra->detail.closure.bytes;
    unsigned n = 0, max_align = 1;
    for (Node *p = node_extra(decl)->captures; p; p = p->next) {
        unsigned align = capture_alignment(p);
        if (max_align < align) max_align = align;
        n = aligned(n,align);
        p->extra->detail.capture_byte_offset = n;
        unsigned size = capture_size(p);
        if (!size || size > 8*FRAME_LIMIT-n) return 0;
        n += size;
    }
    decl->extra->detail.closure.align = max_align;
    return decl->extra->detail.closure.bytes = aligned(n,max_align);
}

unsigned closure_alignment(Type *t) {
    if (t->representation != CALL_CLOSURE) return 8;
    return closure_size(t) ? t->decl->extra->detail.closure.align : 0;
}

unsigned storage_cells(Type *t) {
    switch (t->kind) {
    case TY_ARRAY: {
        unsigned elem = storage_cells(t->elem);
        if (!elem || t->length > FRAME_LIMIT / elem) return 0;
        return (unsigned)(t->length*elem);
    }
    case TY_STRUCT: {
        /* Sema checked and memoized the record's padded size. */
        uint64_t size = t->decl->value;
        return size > 8*FRAME_LIMIT ? 0 : (unsigned)((size+7)/8);
    }
    case TY_OPTION: case TY_RESULT:
        return t->size_bytes > 8*FRAME_LIMIT ? 0 : (unsigned)(t->size_bytes/8);
    case TY_FN: return (closure_size(t)+7)/8;
    case TY_SLICE: return 2;
    default: return 1;
    }
}

static unsigned width(Builder *b, Type *t) {
    unsigned w = storage_cells(t);
    if (!w) limit(b);
    return w;
}

static unsigned slots(Builder *b, unsigned count) {
    unsigned i = b->fn->slots;
    if (count > FRAME_LIMIT - i) limit(b);
    b->fn->slots += count;
    return i;
}

static unsigned emit(Builder *b, Node *n, Op op, unsigned dst, unsigned a, unsigned v, uint64_t imm) {
    Function *f = b->fn;
    if (f->count == f->capacity) {
        if (f->capacity >= FRAME_LIMIT) limit(b);
        f->capacity = f->capacity ? 2*f->capacity : 16;
        Ins *code = arena_alloc(b->temporary, sizeof(Ins) * f->capacity);
        if (f->count) memcpy(code, f->code, sizeof(Ins) * f->count);
        f->code = b->scratch = code;
        b->capacity = f->capacity;
    }
    /* Check provenance before dropping the redundant source pointer. */
    if (!n->span.source || n->span.source!=f->origin.source) {
        b->ctx->failed=true;
        fprintf(stderr,"c100: invalid IR source in function %u at instruction %u\n",f->id,f->count);
        longjmp(b->stop,1);
    }
    f->code[f->count] = (Ins){op, dst, a, v, imm, {n->span.start,n->span.end}};
    return f->count++;
}

static void patch(Builder *b, unsigned at) { b->fn->code[at].imm = b->fn->count; }

static unsigned constant(Builder *b, Node *n, uint64_t x) {
    unsigned r = slots(b, 1);
    emit(b, n, K_CONST, r, 0, 0, x);
    return r;
}

/* Lambda slots only become known during lowering. When a helper edit
 * needs a later permutation, remember just the function constants.
 * Code arrays can grow, so retain instruction indices, never pointers. */
static void entry_constant(Builder *b, Node *n, unsigned dst, Function *target) {
    unsigned pc=emit(b,n,K_CONST,dst,0,0,target->id);
    if (b->relocating) {
        SlotUse *use=arena_alloc(b->ctx,sizeof *use);
        *use=(SlotUse){b->fn,target,pc,b->uses};
        b->uses=use;
    }
}

static unsigned encoding(Type *t) {
    unsigned bits = t->kind == TY_BOOL ? 1 : t->kind == TY_ENUM ? 32 : t->bits;
    return (t->kind == TY_FLOAT ? FLOATING : t->is_signed ? SIGNED : 0) | bits;
}

static Function *declare(Builder *b, Node *decl) {
    Program *p = b->program;
    Function *f = arena_alloc(b->ctx, sizeof(*f));
    f->decl = decl;
    f->origin = decl->span;
    f->name = decl->name;
    extend_node(b->ctx,decl)->codegen = f;
    if (decl->flags & F_ASYNC) p->tasks = true;
    f->id = ++p->count;
    if (p->last) p->last->next = f;
    else p->first = f;
    p->last = f;
    return f;
}

static Local *bind(Builder *b, Node *n, unsigned at) {
    Local *local = arena_alloc(b->ctx, sizeof(*local));
    local->slot = local->entry = at;
    extend_node(b->ctx,n)->codegen = local;
    return local;
}

static unsigned address(Builder *b, Node *n, unsigned slot) {
    unsigned r = slots(b, 1);
    emit(b, n, K_ADDR, r, slot, 0, 0);
    return r;
}

static unsigned variable(Builder *b, Node *n, Node *decl) {
    Local *local = node_extra(decl)->codegen;
    unsigned slot = b->post ? local->entry : local->slot;
    if (decl->kind == N_CAPTURE && (decl->flags & F_REF)) return slot;
    return address(b, n, slot);
}

/* Compute an address exactly once. Index and view ops carry an element
   stride. Their base slot pair holds a data pointer and an element count. */
static unsigned place(Builder *b, Node *n);
static unsigned view(Builder *b, Node *base) {
    if (base->type->kind == TY_SLICE) return expr(b, base);
    unsigned ptr = place(b, base);
    unsigned r = slots(b, 2);
    emit(b, base, K_COPY, r, ptr, 0, 1);
    emit(b, base, K_CONST, r+1, 0, 0, base->type->length);
    return r;
}

static unsigned place(Builder *b, Node *n) {
    if (n->kind == N_ID && n->binding) return variable(b, n, n->binding);
    if (n->kind == N_UNARY && !strcmp(n->name, "*")) return expr(b, n->left);
    if (n->kind == N_INDEX) {
        unsigned base = view(b, n->left);
        unsigned i = expr(b, n->right);
        unsigned r = slots(b, 1);
        emit(b, n, K_INDEX, r, base, i, width(b, n->type));
        return r;
    }
    if (n->kind == N_DOT && n->binding && n->binding->kind == N_FIELD) {
        Type *t = n->left->type;
        unsigned ptr = t->kind == TY_PTR ? expr(b, n->left) : place(b, n->left);
        if (t->kind == TY_PTR) t = t->elem;
        unsigned off = 0;
        for (Node *f = node_extra(t->decl)->params; f && f != n->binding; f = f->next)
            off += width(b, f->type);
        unsigned r = slots(b, 1);
        emit(b, n, K_OFFSET, r, ptr, 0, off);
        return r;
    }
    return address(b, n, expr(b, n));
}

static unsigned call(Builder *b, Node *n, unsigned r) {
    Node *a = n->args;
    if (n->left->kind == N_ID && !n->left->binding) {
        const char *name = n->left->name;
        if (!strcmp(name, "alloc")) {
            Node *payload = a->next ? a->next : a;
            unsigned v = expr(b, payload);
            emit(b, n, K_ALLOC, r, v, a != payload, width(b, payload->type));
        } else if (!strcmp(name, "free")) {
            unsigned v = expr(b, a);
            emit(b, n, K_FREE, 0, v, 0, 0);
        } else {
            unsigned base = view(b, a);
            unsigned range = slots(b, 2);
            unsigned lo = expr(b, a->next);
            emit(b, n, K_COPY, range, lo, 0, 1);
            unsigned hi = expr(b, a->next->next);
            emit(b, n, K_COPY, range+1, hi, 0, 1);
            emit(b, n, K_VIEW, r, base, range, width(b, n->type->elem));
        }
        return r;
    }
    /* Evaluate the callee before any argument. Only a concrete closure
       needs an environment. Its implementation is known from its type. */
    unsigned callee = expr(b, n->left), fn = callee;
    Type *type = n->left->type;
    if (type->representation == CALL_CLOSURE) {
        fn=slots(b,1);
        entry_constant(b,n,fn,node_extra(type->decl)->codegen);
    }
    unsigned input = slots(b, 1);
    if (type->representation == CALL_CLOSURE) emit(b,n,K_ADDR,input,callee,0,0);
    else if (type->representation == CALL_BORROWED) emit(b,n,K_COPY,input,callee+1,0,1);
    else emit(b,n,K_CONST,input,0,0,0);
    for (Node *p = a; p; p = p->next) slots(b, width(b, p->type));
    unsigned dest = input+1;
    for (; a; a = a->next) {
        unsigned src = expr(b, a), size = width(b, a->type);
        emit(b, a, K_COPY, dest, src, 0, size);
        dest += size;
    }
    emit(b, n, K_CALL, r, fn, input, dest-input);
    return r;
}

static unsigned expr(Builder *b, Node *n) {
    unsigned size = width(b, n->type), r = slots(b, size);
    unsigned a, v;
    Node *d = n->binding;
    switch (n->kind) {
    case N_BOOL: case N_INT: case N_FLOAT:
        emit(b, n, K_CONST, r, 0, 0, n->value);
        break;
    case N_DOT: case N_ID:
        if (!d && n->kind == N_ID) return b->result;
        if (!d) {
            a = expr(b, n->left);
            if (n->left->type->kind == TY_ARRAY)
                emit(b, n, K_CONST, r, 0, 0, n->left->type->length);
            else emit(b, n, K_COPY, r, a+1, 0, 1);
        } else if (d->kind == N_CONST || d->kind == N_MEMBER) {
            emit(b, n, K_CONST, r, 0, 0, d->value);
        } else if (d->kind == N_FUNC) {
            entry_constant(b,n,r,node_extra(d)->codegen);
        } else {
            a = place(b, n);
            emit(b, n, K_LOAD, r, a, 0, size);
        }
        break;
    case N_INDEX:
        a = place(b, n);
        emit(b, n, K_LOAD, r, a, 0, size);
        break;
    case N_UNARY:
        if (n->name[0] == '&') return place(b, n->left);
        a = expr(b, n->left);
        if (!strcmp(n->name, "move")) return a;
        if (!strcmp(n->name, "*")) emit(b, n, K_LOAD, r, a, 0, size);
        else if (!strcmp(n->name, "!")) emit(b, n, K_OP, r, a, a, (NOT<<16)|1);
        else if (n->type->kind == TY_FLOAT)
            emit(b,n,K_FLOAT,r,a,0,(FP_NEG<<16)|n->type->bits);
        else emit(b, n, K_OP, r, constant(b, n, 0), a, (SUB<<16)|encoding(n->type));
        break;
    case N_BINARY: {
        static const char *const ops[] = {"+","-","*","/","%","==","!=","<","<=",">",">="};
        a = expr(b, n->left);
        if (!strcmp(n->name, "&&") || !strcmp(n->name, "||")) {
            emit(b, n, K_COPY, r, a, 0, 1);
            unsigned j = emit(b, n, K_BRANCH, 0, a, n->name[0]=='|', 0);
            v = expr(b, n->right);
            emit(b, n, K_COPY, r, v, 0, 1);
            patch(b, j);
            break;
        }
        v = expr(b, n->right);
        unsigned i = 0;
        while (i < sizeof(ops)/sizeof(*ops) && strcmp(n->name, ops[i])) i++;
        if (i > GE) abort();
        if (n->left->type->kind == TY_FLOAT)
            emit(b,n,K_FLOAT,r,a,v,(i<<16)|n->left->type->bits);
        else emit(b, n, K_OP, r, a, v, (i<<16)|encoding(n->left->type));
        break;
    }
    case N_CAST:
        a = expr(b, n->left);
        emit(b,n,n->type->kind == TY_FLOAT || n->left->type->kind == TY_FLOAT ?
             K_FLOAT_CAST : K_CAST,r,a,encoding(n->left->type),encoding(n->type));
        break;
    case N_PARALLEL: {
        unsigned params=slots(b,5);
        bool fresh=n->type->kind==TY_ARRAY;
        Node *in=n->args, *out=in->next, *job=fresh ? in->next : out->next;
        /* Keep ordinary slice arguments and the explicit count in
         * source order. Distinct arrays need only addresses and extents. */
        bool pair=n->flags & F_PARALLEL_BLOCK;
        unsigned results=0;
        if (indexed_update(n) || pair) {
            /* The ordinary value load charges a full fixed-array copy.
             * Use its private address through the mandatory join. */
            a=expr(b,in);
            emit(b,in,K_ADDR,params,a,0,0);
            emit(b,in,K_CONST,params+1,0,0,in->type->length);
        } else {
            a=view(b,in);
            emit(b,in,K_COPY,params,a,0,2);
        }
        if (pair) {
            results=slots(b,2);
            emit(b,n,K_ADDR,params+2,results,0,0);
            emit(b,n,K_CONST,params+3,0,0,2);
        } else if (fresh) {
            /* The map commits directly to the new local's frame slots. */
            emit(b,n,K_ADDR,params+2,r,0,0);
            emit(b,n,K_CONST,params+3,0,0,n->type->length);
        } else {
            a=view(b,out);
            emit(b,out,K_COPY,params+2,a,0,2);
        }
        unsigned fn=expr(b,job);
        if (job->next) {
            a=expr(b,job->next);
            emit(b,job->next,K_COPY,params+4,a,0,1);
        } else emit(b,n,K_CONST,params+4,0,0,pair ? 2 : 1);
        if (n->type->kind==TY_RESULT) {
            /* Return the first cancelled index, or count if committed.
             * Form the Result tag in ordinary checked IR for both engines. */
            emit(b,n,K_PARALLEL,r+1,fn,params,BATCH_TRY);
            emit(b,n,K_OP,r,r+1,params+1,(EQ<<16)|encoding(n->type->elem));
        } else if (pair && node_extra(n)->detail.loop_names->binding!=job->binding) {
            unsigned second=expr(b,node_extra(n)->detail.loop_names);
            emit(b,n,K_PARALLEL,second,fn,params,BATCH_PAIR);
        } else emit(b,n,K_PARALLEL,0,fn,params,BATCH_MAP);
        /* These two stores cannot fail or invoke user code. */
        if (pair)
            for (Node *a=out->args;a;a=a->next)
                emit(b,a,K_STORE,place(b,a),results++,0,1);
        break;
    }
    case N_FLOAT_BUILTIN:
        a = expr(b,n->args);
        if (!strcmp(n->name,"fma")) {
            v = expr(b,n->args->next);
            uint64_t third = expr(b,n->args->next->next);
            emit(b,n,K_FLOAT,r,a,v,(third<<32)|(FP_FUSED<<16)|n->type->bits);
        } else if (!strcmp(n->name,"finite") || !strcmp(n->name,"abs")) {
            unsigned op = !strcmp(n->name,"finite") ? FP_FINITE : FP_ABS;
            emit(b,n,K_FLOAT,r,a,0,(op<<16)|n->args->type->bits);
        } else return a; /* Bit conversions preserve the entire cell. */
        break;
    case N_AWAIT: case N_SPAWN:
        a = expr(b,n->left);
        emit(b,n,n->kind == N_AWAIT ? K_AWAIT : K_SPAWN,r,a,0,size);
        break;
    case N_CANCEL:
        a = expr(b,n->args);
        emit(b,n,K_CANCEL,r,a,0,0);
        break;
    case N_CANCELLED: emit(b,n,K_CANCELLED,r,0,0,0); break;
    case N_NOW_TICKS: emit(b,n,K_NOW_TICKS,r,0,0,0); break;
    case N_READ_BYTE: emit(b,n,K_READ_BYTE,r,0,0,0); break;
    case N_PAUSE:
        a = n->left ? expr(b,n->left) : constant(b,n,0);
        emit(b,n,K_PAUSE,r,a,0,0);
        break;
    case N_BORROW_FN: {
        /* A concrete lambda already takes its environment in input[0].
         * A thin binding needs an adapter to read its current entry. */
        Type *target = n->args->type;
        Function *entry = target->representation == CALL_CLOSURE ?
            node_extra(target->decl)->codegen : declare(b,n);
        unsigned context = place(b,n->args);
        entry_constant(b,n,r,entry);
        emit(b,n,K_COPY,r+1,context,0,1);
        break;
    }
    case N_VARIANT:
        emit(b,n,K_CONST,r,0,0,n->value);
        if (n->args) {
            unsigned src = expr(b,n->args);
            emit(b,n,K_COPY,r+1,src,0,width(b,n->args->type));
        }
        break;
    case N_TRY: {
        /* Evaluate exactly once. The two success widths can differ, so
         * transfer just the tag and failure payload on the return edge. */
        unsigned source = expr(b,n->left);
        unsigned success = emit(b,n,K_BRANCH,0,source,1,0);
        unsigned saved = b->result;
        b->result = slots(b,b->fn->result);
        Type *error = n->left->type->error;
        emit(b,n,K_COPY,b->result,source,0,1+(error ? width(b,error) : 0));
        finish(b,n);
        b->result = saved;
        patch(b,success);
        emit(b,n,K_COPY,r,source+1,0,size);
        break;
    }
    case N_CALL: return call(b, n, r);
    case N_RECORD: case N_ARRAY:
        v = r;
        for (Node *p = n->args; p; p = p->next) {
            Node *item = n->kind == N_RECORD ? p->left : p;
            a = expr(b, item);
            unsigned w = width(b, item->type);
            emit(b, item, K_COPY, v, a, 0, w);
            v += w;
        }
        break;
    case N_LAMBDA: {
        Function *fn = declare(b, n);
        if (!node_extra(n)->captures) {
            entry_constant(b,n,r,fn);
            break;
        }
        /* Only the inline payload is stored. No per-instance code word,
           allocation, or indirection through another closure value. */
        for (Node *p = node_extra(n)->captures; p; p = p->next) {
            unsigned ptr = variable(b, p, p->binding);
            if (p->flags & F_REF) ptr = address(b,p,ptr);
            emit(b,p,K_PACK,r,ptr,capture_offset(p),capture_size(p));
        }
        break;
    }
    default: abort();
    }
    return r;
}

static void unwind(Builder *b, Node *n, Region *until) {
    for (Region *p = b->region; p != until; p = p->parent)
        emit(b, n, K_RELEASE, 0, p->mark, 0, 0);
}

static void guard(Builder *b, Node *n, unsigned code) {
    unsigned v = expr(b, n->left);
    emit(b, n, K_GUARD, 0, v, 0, code);
}

static void finish(Builder *b, Node *n) {
    b->post = true;
    for (Node *p = node_extra(b->fn->decl)->clauses; p; p = p->next)
        if (p->kind == N_ENSURES) guard(b, p, ENSURE);
    b->post = false;
    unwind(b, n, NULL);
    emit(b, n, K_RET, 0, b->result, 0, b->fn->result);
}

static void statement(Builder *b, Node *n) {
    switch (n->kind) {
    case N_SCOPE: statement(b,n->body); break;
    case N_BLOCK:
        for (Node *s = n->body; s; s = s->next) statement(b, s);
        break;
    case N_LOCAL: {
        unsigned src = expr(b, n->left);
        if (n->left->kind==N_PARALLEL && n->type->kind==TY_ARRAY) {
            bind(b,n,src);
            break;
        }
        unsigned w = width(b, n->type), dst = slots(b, w);
        bind(b, n, dst);
        emit(b, n, K_COPY, dst, src, 0, w);
        break;
    }
    case N_ASSIGN: {
        unsigned dst = place(b, n->left);
        unsigned src = expr(b, n->right);
        emit(b, n, K_STORE, dst, src, 0, width(b, n->left->type));
        break;
    }
    case N_EXPR: expr(b, n->left); break;
    case N_CHECK: guard(b, n, CHECK); break;
    case N_PROVE: break; /* discharged before lowering */
    case N_RETURN:
        b->result = n->left ? expr(b, n->left) : constant(b, n, 0);
        finish(b, n);
        break;
    case N_MATCH: {
        unsigned tagged = expr(b,n->left), end = 0;
        for (Node *arm = n->args; arm; arm=arm->next) {
            unsigned skip = 0;
            if (arm->next) skip = emit(b,arm,K_BRANCH,0,tagged,!arm->value,0);
            if (node_extra(arm)->params) {
                unsigned w = width(b,node_extra(arm)->params->type);
                unsigned local = slots(b,w);
                bind(b,node_extra(arm)->params,local);
                emit(b,arm,K_COPY,local,tagged+1,0,w);
            }
            statement(b,arm->body);
            if (arm->next) {
                end = emit(b,arm,K_JUMP,0,0,0,0);
                patch(b,skip);
            }
        }
        patch(b,end);
        break;
    }
    case N_IF: {
        unsigned cond = expr(b, n->left);
        unsigned skip = emit(b, n, K_BRANCH, 0, cond, 0, 0);
        statement(b, n->body);
        if (node_extra(n)->other) {
            unsigned end = emit(b, n, K_JUMP, 0, 0, 0, 0);
            patch(b, skip);
            statement(b, node_extra(n)->other);
            patch(b, end);
        } else patch(b, skip);
        break;
    }
    case N_WHILE: {
        Loop loop = {b->fn->count, 0, b->region, b->loop};
        b->loop = &loop;
        for (Node *p = node_extra(n)->clauses; p; p = p->next)
            if (p->kind == N_INVARIANT) guard(b, p, INVARIANT);
        unsigned cond = expr(b, n->left);
        unsigned end = emit(b, n, K_BRANCH, 0, cond, 0, 0);
        statement(b, n->body);
        emit(b, n, K_JUMP, 0, 0, 0, loop.top);
        patch(b, end);
        while (loop.breaks) {
            unsigned at = loop.breaks;
            loop.breaks = b->fn->code[at].imm;
            patch(b, at);
        }
        b->loop = loop.parent;
        break;
    }
    case N_BREAK: case N_CONTINUE:
        unwind(b, n, b->loop->outer);
        if (n->kind == N_BREAK)
            b->loop->breaks = emit(b, n, K_JUMP, 0, 0, 0, b->loop->breaks);
        else emit(b, n, K_JUMP, 0, 0, 0, b->loop->top);
        break;
    case N_ARENA: {
        Region region = {slots(b, 1), b->region};
        b->region = &region;
        emit(b, n, K_MARK, region.mark, 0, 0, 0);
        statement(b, n->body);
        unwind(b, n, region.parent);
        b->region = region.parent;
        break;
    }
    default: abort();
    }
}

static void function(Builder *b, Function *f) {
    Node *decl = f->decl;
    b->fn = f;
    f->result = width(b, decl->type->elem);
    slots(b, 1); /* hidden environment argument */
    if (decl->kind == N_BORROW_FN) {
        /* Typed adapter. Input cell zero points at a live thin slot.
         * Read the entry, then forward the arguments with an empty
         * environment. The real function still runs all its guards. */
        f->name = "<thin-adapter>";
        for (Node *p=node_extra(decl->type->decl)->params; p; p=p->next)
            slots(b,width(b,p->type));
        f->input = f->slots;
        unsigned entry = slots(b,1), out = slots(b,f->result);
        emit(b,decl,K_LOAD,entry,0,0,1);
        emit(b,decl,K_CONST,0,0,0,0);
        emit(b,decl,K_CALL,out,entry,0,f->input);
        emit(b,decl,K_RET,0,out,0,f->result);
        return;
    }
    for (Node *p = node_extra(decl)->params; p; p = p->next)
        bind(b, p, slots(b, width(b, p->type)));
    f->input = f->slots;
    if (node_extra(decl)->clauses) {
        for (Node *p = node_extra(decl)->params; p; p = p->next) {
            Local *local = node_extra(p)->codegen;
            unsigned w = width(b, p->type);
            local->entry = slots(b, w);
            emit(b, p, K_COPY, local->entry, local->slot, 0, w);
        }
    }
    for (Node *p = node_extra(decl)->captures; p; p = p->next) {
        unsigned w = p->flags & F_REF ? 1 : width(b, p->type);
        unsigned at = slots(b, w);
        bind(b, p, at);
        emit(b,p,K_UNPACK,at,0,capture_offset(p),capture_size(p));
    }
    for (Node *p = node_extra(decl)->clauses; p; p = p->next)
        if (p->kind == N_REQUIRES) guard(b, p, REQUIRE);
    if (decl->flags & F_ASYNC) emit(b,decl,K_COLD,0,0,0,0);
    statement(b, decl->body);
    /* A final terminator also gives unreachable merge edges a valid target. */
    if (decl->type->elem->kind == TY_VOID) {
        b->result = constant(b, decl, 0);
        finish(b, decl);
    } else emit(b, decl, K_RET, 0, 0, 0, 0);
}

/* The caller has established slot and dependency compatibility. Compare
   actual bytes instead of trusting a hash. Rebase origins into the new snapshot. */
static bool reuse(Context *ctx, Function *f, Function *old) {
    Span a = f->decl->span, b = old->decl->span;
    if (a.end-a.start != b.end-b.start ||
        memcmp(a.source->data+a.start, b.source->data+b.start, a.end-a.start)) return false;
    f->slots = old->slots;
    f->input = old->input;
    f->result = old->result;
    f->capacity = f->count = old->count;
    f->code = arena_alloc(ctx, f->count * sizeof(Ins));
    memcpy(f->code, old->code, f->count * sizeof(Ins));
    for (unsigned i=0; i<f->count; i++) {
        InsRange *s = &f->code[i].span;
        s->start = s->start - b.start + a.start;
        s->end = s->end - b.start + a.start;
    }
    return true;
}

static bool range(Function *f, unsigned start, uint64_t width) {
    return start < f->slots && width <= f->slots - start;
}

static bool numeric(uint64_t encoding) {
    unsigned bits = encoding & 255;
    return encoding < 512 && (bits==1 || bits==8 || bits==16 || bits==32 || bits==64);
}

/* Validate frame accesses and branch targets before handing a checked
   generation to either executor, including instructions copied on reload. */
static bool valid(Function *f, Ins x) {
    if (x.dst >= f->slots || x.a >= f->slots || !f->origin.source ||
        x.span.start > x.span.end || x.span.end > f->origin.source->length) return false;
    switch (x.op) {
    case K_COPY: return range(f,x.a,x.imm) && range(f,x.dst,x.imm);
    case K_LOAD: return range(f,x.dst,x.imm);
    case K_ALLOC: case K_STORE: return range(f,x.a,x.imm);
    case K_INDEX: return range(f,x.a,2) && x.b < f->slots && x.imm;
    case K_VIEW: return range(f,x.a,2) && range(f,x.b,2) && range(f,x.dst,2) && x.imm;
    case K_OP: return x.b < f->slots && (x.imm>>16) <= NOT && numeric(x.imm & 65535);
    case K_FLOAT: {
        unsigned op=(x.imm>>16)&65535, bits=x.imm&65535;
        return (bits==32 || bits==64) && x.b < f->slots &&
               (op<=DIV || (op>=EQ && op<=GE) || (op>=FP_NEG && op<=FP_ABS)) &&
               (op==FP_FUSED ? (x.imm>>32)<f->slots : (x.imm>>32)==0);
    }
    case K_FLOAT_CAST: {
        bool a=x.b==(FLOATING|32) || x.b==(FLOATING|64);
        bool b=x.imm==(FLOATING|32) || x.imm==(FLOATING|64);
        return (a || b) && (a || (numeric(x.b) && (x.b&255)>1)) &&
               (b || (numeric(x.imm) && (x.imm&255)>1));
    }
    case K_CAST: return numeric(x.b) && numeric(x.imm);
    case K_GUARD: return x.imm >= CHECK && x.imm <= INVARIANT;
    case K_BRANCH: return x.b <= 1 && x.imm < f->count;
    case K_JUMP: return x.imm < f->count;
    case K_CALL: return range(f,x.b,x.imm);
    case K_PARALLEL: return range(f,x.b,5) && x.imm<=BATCH_PAIR;
    case K_AWAIT: return (f->decl->flags & F_ASYNC) && range(f,x.dst,x.imm);
    case K_READ_BYTE: return (f->decl->flags & F_ASYNC) && range(f,x.dst,2);
    case K_CANCEL: case K_CANCELLED: case K_NOW_TICKS:
    case K_COLD: case K_PAUSE: case K_SPAWN: return (f->decl->flags & F_ASYNC) != 0;
    case K_PACK: return x.imm && x.b+x.imm <= 8*(f->slots-x.dst);
    case K_UNPACK: return x.imm && x.b+x.imm <= closure_size(f->decl->type)
                          && range(f,x.dst,(x.imm+7)/8);
    case K_RET: return !x.imm || (x.imm == f->result && range(f,x.a,x.imm));
    case K_CONST: case K_ADDR: case K_OFFSET: case K_FREE: case K_MARK: case K_RELEASE: return true;
    }
    return false;
}

/* Pin named functions before copying any IR. Programs with anonymous
 * entries instead get fresh IR and explicit relocation after lowering.
 * New helpers occupy only the unassigned suffix. An editor may
 * also remove a suffix, but a hole forces a fresh program. No old arena
 * pointer survives this operation, including on a failed attempt. */
static bool pin_slots(Context *ctx, Program *p, Program *previous, const Module *prior) {
    if (p->tasks != previous->tasks) return false;
    Function **order=arena_alloc(ctx,((size_t)p->count+1)*sizeof *order);
    /* Keep the anonymous subsequence. This only proposes a slot for
     * each lambda. Live publication must still match its owning slot,
     * source anchor and entire environment. Adapters remain excluded. */
    Function *anon=p->first;
    for (Function *f=previous->first; f; f=f->next) {
        if (f->decl->kind==N_FUNC) continue;
        while (anon && anon->decl->kind==N_FUNC) anon=anon->next;
        if (f->decl->kind!=N_LAMBDA || !anon || anon->decl->kind!=N_LAMBDA ||
            f->id>p->count) return false;
        order[f->id]=anon;
        anon=anon->next;
    }
    unsigned next=previous->count;
    for (Module *m=ctx->modules; m; m=m->next, prior=prior->next) {
        if (!prior || strcmp(prior->name,m->name)) return false;
        const Node *instance=prior->instances;
        for (Node *d=m->decls; d; d=d->next) if (d->kind==N_FUNC) {
            const Node *was;
            if (node_extra(d)->generic_origin) {
                /* The interface comparison matched every concrete type
                 * argument and template header in order. Generated entries
                 * reside in the module tail, outside the symbol table. */
                if (!instance || !node_extra(instance)->generic_origin || strcmp(instance->name,d->name) ||
                    strcmp(node_extra(instance)->generic_origin->name,node_extra(d)->generic_origin->name)) return false;
                was=instance;
                instance=instance->next;
            } else was=semantic_global(prior,d->name);
            if (was && (was->kind!=N_FUNC || !node_extra(was)->codegen)) return false;
            unsigned id=was ? ((Function *)node_extra(was)->codegen)->id : ++next;
            if (!id || id>p->count || order[id]) return false;
            order[id]=node_extra(d)->codegen;
        }
        if (instance) return false;
    }
    if (prior) return false;
    for (unsigned i=1; i<=p->count; ++i) if (!order[i]) return false;
    for (unsigned i=1; i<=p->count; ++i) {
        order[i]->id=i;
        order[i]->next=i==p->count ? NULL : order[i+1];
    }
    p->first=p->count ? order[1] : NULL;
    p->last=order[p->count];
    p->pinned=true;
    return true;
}

Program *lower(Context *ctx, Program *previous, const Module *prior, EditKind edit) {
    Program *p = arena_alloc(ctx, sizeof(*p));
    /* The growable emission buffer is never part of a completed function.
     * Keep its descriptor outside the setjmp frame so limit() can discard
     * every allocation even after growing the buffer several times. */
    Context *temporary=arena_alloc(ctx,sizeof *temporary);
    Builder b = {.ctx=ctx, .program=p, .temporary=temporary};
    if (setjmp(b.stop)) { context_free(temporary); return NULL; }
    for (Module *m = ctx->modules; m; m = m->next)
        for (Node *d = m->decls; d; d = d->next)
            if (d->kind == N_FUNC) {
                Function *f = declare(&b, d);
                if (m == ctx->modules && !strcmp(d->name, "main")) p->entry = f;
            }
    Function *old=NULL;
    if (prior) {
        for (Function *f=previous->first; f; f=f->next)
            if (f->decl->kind!=N_FUNC) { b.relocating=true; break; }
        if (!b.relocating && pin_slots(ctx,p,previous,prior)) old=previous->first;
    } else if (previous && previous->count==p->count) old=previous->first;
    for (Function *f = p->first; f; f = f->next) {
        Node *d=f->decl;
        /* The semantic dependency walk covers the body. A constant used
         * only in a pre/postcondition can change its emitted guard too. */
        bool checked = edit==EDIT_BODY || (d->kind==N_FUNC && d->body &&
            (d->body->state & BODY_REUSED) && (edit!=EDIT_CONSTANTS || !node_extra(d)->clauses));
        if (old && checked && reuse(ctx, f, old)) p->reused++;
        else {
            /* Functions are lowered one at a time. Reuse a single growable
             * instruction buffer and keep only completed instructions in
             * each body. Slot relocation stores indices, not buffer pointers. */
            f->code=b.scratch;
            f->capacity=b.capacity;
            function(&b, f);
            f->code=arena_alloc(ctx,f->count*sizeof(Ins));
            memcpy(f->code,b.scratch,f->count*sizeof(Ins));
            f->capacity=f->count;
        }
        if (old) old = old->next;
    }
    context_free(temporary);
    if (b.relocating && pin_slots(ctx,p,previous,prior))
        for (SlotUse *u=b.uses; u; u=u->next)
            u->caller->code[u->pc].imm=u->target->id;
    Function **table = arena_alloc(ctx,(p->count+1u)*sizeof(*table));
    for (Function *f = p->first; f; f = f->next) {
        table[f->id] = f;
        f->table = table;
        for (unsigned i=0; i<f->count; ++i) {
            if (!valid(f,f->code[i]) || (i+1==f->count && f->code[i].op!=K_RET)) {
                ctx->failed = true;
                fprintf(stderr,"c100: invalid IR in function %u at instruction %u\n",f->id,i);
                return NULL;
            }
        }
    }
    return p;
}

void dump_ir(Program *p, FILE *out) {
    static const char *const ops[] = {"const","copy","addr","load","store","offset",
        "index","view","op","cast","guard","branch","jump","call","ret","alloc","free","mark","release","pack","unpack",
        "cold","await","spawn","pause","cancel","cancelled","read_byte","now_ticks","float","float_cast","parallel"};
    for (Function *f = p->first; f; f = f->next) {
        fprintf(out, "fn %u %s slots=%u input=%u result=%u callable_bytes=%u\n",
                f->id, f->name ? f->name : "<lambda>", f->slots, f->input,
                f->result, closure_size(f->decl->type));
        for (unsigned i = 0; i < f->count; ++i) {
            Ins x = f->code[i];
            fprintf(out, "%5u %-8s %u %u %u %" PRIu64 " [%zu,%zu)\n",
                    i, ops[x.op], x.dst, x.a, x.b, x.imm, (size_t)x.span.start, (size_t)x.span.end);
        }
    }
}
