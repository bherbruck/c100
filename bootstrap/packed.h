#ifndef C100_PACKED_H
#define C100_PACKED_H

#include <stdlib.h>

static bool byte_slice_type(const Type *t) {
    return t && t->kind==TY_SLICE && t->elem && t->elem->kind==TY_INT &&
           t->elem->bits==8 && !t->elem->is_signed;
}

static bool packed_scalar(const Type *t) {
    return t && (t->kind==TY_INT || t->kind==TY_BOOL || t->kind==TY_VOID);
}

/* In the checked AST, only byte slice parameters, copies and subviews
 * can introduce slices. No user pointers, array storage, captures or
 * indirect callees, even inside a clause or a conditional branch. */
static bool packed_tree(const Node *n) {
    for (; n; n=n->next) {
        if (n->type && !packed_scalar(n->type) && !byte_slice_type(n->type)) return false;
        switch (n->kind) {
        case N_CALL: {
            const Node *callee = n->left;
            if (!callee) return false;
            if (callee->binding) {
                if (callee->binding->kind!=N_FUNC) return false;
            } else if (callee->kind!=N_ID || !callee->name ||
                       (strcmp(callee->name,"view") && strcmp(callee->name,"view_mut"))) return false;
            if (!packed_tree(n->args)) return false;
            continue;
        }
        case N_INDEX:
            if (!n->left || !byte_slice_type(n->left->type)) return false;
            break;
        case N_UNARY:
            if (!n->name || !strcmp(n->name,"*") || !strcmp(n->name,"&")) return false;
            break;
        case N_BLOCK: case N_LOCAL: case N_RETURN: case N_ASSIGN: case N_EXPR:
        case N_IF: case N_WHILE: case N_BREAK: case N_CONTINUE:
        case N_CHECK: case N_PROVE: case N_REQUIRES: case N_ENSURES:
        case N_INVARIANT: case N_DECREASES: case N_INT: case N_BOOL:
        case N_ID: case N_BINARY: case N_DOT: case N_CAST:
            break;
        default: return false;
        }
        if (!packed_tree(n->left) || !packed_tree(n->right) || !packed_tree(n->body) ||
            !packed_tree(node_extra(n)->other) || !packed_tree(node_extra(n)->clauses)) return false;
    }
    return true;
}

typedef enum { P_NONE, P_SCALAR, P_CONST, P_SLICE, P_LENGTH, P_LOCAL, P_BYTE } PackedKind;
static bool packed_number(PackedKind k) {
    return k==P_SCALAR || k==P_CONST || k==P_LENGTH;
}

/* Validate a function's signature against either its entry cells or the
 * actual cells of a direct call. Slice descriptors always occupy two cells. */
static bool packed_signature(const Function *f, PackedKind *cells, unsigned count, bool init) {
    if (!f || count!=f->input || !count || !f->decl || f->decl->kind!=N_FUNC ||
        !f->decl->type || f->decl->type->kind!=TY_FN ||
        node_extra(f->decl)->captures || !packed_scalar(f->decl->type->elem) || f->result!=1) return false;
    unsigned at=1; /* zero environment */
    for (Node *n=node_extra(f->decl)->params; n; n=n->next) {
        bool slice = byte_slice_type(n->type);
        if (count-at < (slice ? 2u : 1u)) return false;
        if (slice) {
            if (init) {
                cells[at]=P_SLICE;
                cells[at+1]=P_LENGTH;
            } else if (cells[at]!=P_SLICE || cells[at+1]!=P_LENGTH) return false;
            at+=2;
        } else {
            if (!packed_scalar(n->type)) return false;
            if (init) cells[at]=P_SCALAR;
            else if (!packed_number(cells[at])) return false;
            ++at;
        }
    }
    return at==count;
}

/* A freestanding transform has one entry and a fixed private slot table.
 * Enqueue a callee only after checking its immutable slot ID, environment
 * and signature. Mark on enqueue, so recursion requires no special case. */
typedef struct {
    bool *seen;
    unsigned *queue;
    unsigned count;
} PackedCalls;

static void packed_visit(PackedCalls *calls, unsigned id) {
    if (calls->seen[id]) return;
    calls->seen[id]=true;
    calls->queue[calls->count++]=id;
}

/* The builder allocates fresh expression slots in source order. Track
 * complete slice descriptors and prohibit any conversion between values
 * and addresses. Index addresses are unique temporaries consumed only by
 * single-cell loads/stores in the same block. K_ADDR continues to address
 * ordinary frame cells, never the contents of a packed slice. */
static bool packed_body(const Program *p, const Function *f, PackedKind *cells,
                        unsigned *definition, bool *leader, PackedCalls *calls) {
    if (!packed_signature(f,cells,f->input,true)) return false;
    for (unsigned pc=0; pc<f->count; ++pc) {
        Ins x=f->code[pc];
        if (x.op==K_BRANCH || x.op==K_JUMP) {
            if (x.imm>=f->count) return false;
            leader[x.imm]=true;
        }
        if ((x.op==K_BRANCH || x.op==K_JUMP || x.op==K_RET) && pc+1<f->count)
            leader[pc+1]=true;
    }
    unsigned first=0;
    for (unsigned pc=0; pc<f->count; ++pc) {
        if (leader[pc]) first=pc;
        Ins x=f->code[pc];
        if (x.a>=f->slots || x.dst>=f->slots) return false;
        PackedKind result=P_SCALAR;
        switch (x.op) {
        case K_CONST: result=P_CONST; break;
        case K_ADDR:
            if (cells[x.a]!=P_SCALAR && cells[x.a]!=P_SLICE) return false;
            result=P_LOCAL;
            break;
        case K_INDEX: case K_VIEW:
            if (cells[x.a]!=P_SLICE || x.imm!=1 || x.b>=f->slots || !packed_number(cells[x.b]))
                return false;
            if (x.op==K_VIEW && (x.b+1>=f->slots || !packed_number(cells[x.b+1]))) return false;
            result=x.op==K_VIEW ? P_SLICE : P_BYTE;
            break;
        case K_COPY:
            if (cells[x.a]==P_SLICE && x.imm==2) result=P_SLICE;
            else if (x.imm!=1 || !packed_number(cells[x.a])) return false;
            break;
        case K_LOAD: case K_STORE: {
            unsigned ptr=x.op==K_LOAD ? x.a : x.dst;
            if ((cells[ptr]!=P_LOCAL && cells[ptr]!=P_BYTE) || definition[ptr]<first)
                return false;
            if (cells[ptr]==P_LOCAL) result=cells[f->code[definition[ptr]].a];
            if (x.imm!=(result==P_SLICE ? 2u : 1u)) return false;
            if (x.op==K_STORE) {
                if (result!=P_SCALAR || !packed_number(cells[x.a])) return false;
                continue;
            }
            break;
        }
        case K_CALL: {
            if (!f->table || x.b>=f->slots || x.imm>f->slots-x.b ||
                cells[x.a]!=P_CONST || definition[x.a]<first || cells[x.b]!=P_CONST ||
                definition[x.b]<first || f->code[definition[x.b]].imm) return false;
            uint64_t id=f->code[definition[x.a]].imm;
            if (!id || id>p->count || !packed_signature(f->table[id],cells+x.b,x.imm,false))
                return false;
            packed_visit(calls,(unsigned)id);
            break;
        }
        case K_OP:
            if (x.b>=f->slots || !packed_number(cells[x.a]) || !packed_number(cells[x.b]))
                return false;
            break;
        case K_CAST:
            if (!packed_number(cells[x.a])) return false;
            break;
        case K_JUMP: continue;
        case K_RET:
            if (!x.imm) continue;
            if (x.imm!=1) return false;
            /* fall through */
        case K_BRANCH: case K_GUARD:
            if (!packed_number(cells[x.a])) return false;
            continue;
        default: return false;
        }
        /* Short-circuit expressions may copy twice into one scalar. */
        if (x.dst<f->input) return false;
        if (cells[x.dst]!=P_NONE &&
            !(x.op==K_COPY && cells[x.dst]==P_SCALAR && result==P_SCALAR)) return false;
        if (result==P_SLICE) {
            if (x.dst+1>=f->slots || cells[x.dst+1]!=P_NONE) return false;
            cells[x.dst+1]=P_LENGTH;
        }
        cells[x.dst]=result;
        definition[x.dst]=pc;
    }
    return true;
}

/* Use the checked IR bounds, independent of the native stack budget.
 * Complete the layout decision before emitting any part of the module. */
static bool packed_ir(const Program *p, const Function *f, PackedCalls *calls) {
    if (!f->slots || f->slots>FRAME_LIMIT || !f->count || !f->code ||
        f->count>FRAME_LIMIT || f->input>f->slots) return false;
    PackedKind *cells=calloc(f->slots,sizeof *cells);
    unsigned *definition=calloc(f->slots,sizeof *definition);
    bool *leader=calloc(f->count,sizeof *leader);
    bool ok=cells && definition && leader && packed_body(p,f,cells,definition,leader,calls);
    free(leader);
    free(definition);
    free(cells);
    return ok;
}

/* Return the complete set of callable slots or NULL for ordinary staging.
 * No reachability assumption feeds back into checking or IR validation.
 * Walk every instruction, including both sides of all conditionals. */
static bool *packed_program(const Program *p) {
    if (!p->entry || !p->entry->name || strcmp(p->entry->name,"transform_main") ||
        !p->entry->decl || !p->first || p->tasks || !p->count) return NULL;
    const Node *param=node_extra(p->entry->decl)->params;
    if (!param || !param->next || param->next->next ||
        !byte_slice_type(param->type) || !byte_slice_type(param->next->type)) return NULL;

    /* The emitted slot table follows list order. Require exact identity
     * with the table used to validate direct call targets. */
    Function **table=p->entry->table;
    if (!table || !p->entry->id || p->entry->id>p->count || table[p->entry->id]!=p->entry)
        return NULL;
    unsigned found=0;
    for (const Function *f=p->first; f; f=f->next) {
        if (found>=p->count || f->id!=found+1 || f->table!=table || table[f->id]!=f)
            return NULL;
        found++;
    }
    if (found!=p->count) return NULL;
    PackedCalls calls={0};
    calls.seen=calloc((size_t)p->count+1,sizeof *calls.seen);
    calls.queue=calloc(p->count,sizeof *calls.queue);
    if (!calls.seen || !calls.queue) goto fallback;
    packed_visit(&calls,p->entry->id);
    for (unsigned i=0; i<calls.count; ++i) {
        const Function *f=table[calls.queue[i]];
        if (!packed_ir(p,f,&calls) || !packed_tree(node_extra(f->decl)->clauses) ||
            !packed_tree(f->decl->body)) goto fallback;
    }
    free(calls.queue);
    return calls.seen;
fallback:
    free(calls.queue);
    free(calls.seen);
    return NULL;
}
#endif
