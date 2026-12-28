#include "ir.h"
#include <stdlib.h>
#include <string.h>

typedef struct {
    Machine m;
    Outcome out;
    uint64_t fuel;
    Function **table;
} VM;

static void execute(VM *vm, Function *fn, uint64_t *result, const uint64_t *args) {
    Machine *m = &vm->m;
    Span origin = fn->origin;
    uint64_t *v = rt_enter(m, fn->slots, origin.start, origin.end);
    memcpy(v, args, fn->input * sizeof(*v));
    unsigned pc = 0;
    for (;;) {
        Ins x = fn->code[pc++];
        uint64_t *d = v+x.dst, *a = v+x.a;
        size_t s = x.span.start, e = x.span.end;
        vm->out.span = x.span;
        if (!vm->fuel--) rt_fail(m, FUEL, s, e);
        switch (x.op) {
        case K_PACK:
            memcpy((unsigned char *)d+x.b, (void *)(uintptr_t)*a, x.imm);
            break;
        case K_UNPACK:
            memcpy(d, (unsigned char *)(uintptr_t)*a+x.b, x.imm);
            break;
        case K_CONST: *d = x.imm; break;
        case K_COPY: memmove(d, a, x.imm*8); break;
        case K_ADDR: *d = (uintptr_t)a; break;
        case K_LOAD: memmove(d, (void *)(uintptr_t)*a, x.imm*8); break;
        case K_STORE: memmove((void *)(uintptr_t)*d, a, x.imm*8); break;
        case K_OFFSET: *d = *a + x.imm*8; break;
        case K_VIEW: case K_INDEX: {
            uint64_t lo = v[x.b];
            if (x.op == K_VIEW) {
                uint64_t hi = v[x.b+1];
                if (lo > hi || hi > a[1]) rt_fail(m, BOUNDS, s, e);
                d[1] = hi-lo;
            } else if (lo >= a[1]) rt_fail(m, BOUNDS, s, e);
            *d = *a + lo*x.imm*8;
            break;
        }
        case K_OP: *d = rt_number(m, x.imm >> 16, x.imm & 65535, *a, v[x.b], s, e); break;
        case K_CAST: *d = rt_cast(m, x.b, x.imm, *a, s, e); break;
        case K_GUARD: if (!*a) rt_fail(m, x.imm, s, e); break;
        case K_BRANCH:
            /* Replaying in the same revision checks the order of branches
             * as well as the small bitmap used for mutation selection. */
            vm->out.path ^= ((uint64_t)fn->id << 32) ^ ((uint64_t)pc << 1) ^ *a;
            vm->out.path *= UINT64_C(1099511628211);
            vm->out.coverage |= UINT64_C(1) << ((pc*17 + fn->id*7 + *a) % 64);
            if (*a == x.b) pc = x.imm;
            break;
        case K_JUMP: pc = x.imm; break;
        case K_CALL: execute(vm, vm->table[*a], d, v+x.b); break;
        case K_RET:
            if (!x.imm) rt_fail(m, STACK, s, e);
            memcpy(result, a, x.imm*8);
            rt_leave(m);
            return;
        case K_ALLOC: *d = rt_alloc(m, a, x.imm, x.b, s, e); break;
        case K_FREE: rt_free(m, *a, s, e); break;
        case K_MARK: *d = rt_mark(m); break;
        case K_RELEASE: rt_release(m, *a); break;
        }
    }
}

static void run_vm(VM *vm, Function *fn, const uint64_t *in) {
    if (!setjmp(vm->m.unwind)) execute(vm, fn, &vm->out.value, in);
}

Outcome evaluate(Context *c, Node *function, const uint64_t *args, uint64_t fuel) {
    Function *fn = function->codegen;
    if (!c || !fn || fn->result != 1) return (Outcome){.trap=-1};
    unsigned count = 0;
    for (Node *p = function->params; p; p = p->next) {
        TypeKind k = p->type->kind;
        if (k != TY_INT && k != TY_BOOL && k != TY_ENUM) return (Outcome){.trap=-1};
        count++;
    }
    if (count+1 != fn->input || (count && !args)) return (Outcome){.trap=-1};
    VM *vm = calloc(1, sizeof(*vm));
    uint64_t *in = calloc(fn->input, sizeof(*in));
    if (!vm || !in) {
        free(vm); free(in);
        return (Outcome){.trap=-1};
    }
    vm->table = fn->table;
    vm->fuel = fuel;
    if (count) memcpy(in+1, args, count*8);
    run_vm(vm, fn, in);
    vm->out.trap = vm->m.trap;
    vm->out.depth = vm->m.depth;
    Outcome out = vm->out;
    rt_clear(&vm->m);
    free(vm); free(in);
    return out;
}
