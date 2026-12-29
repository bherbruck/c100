#include "ir.h"
#include "../runtime/map.h"
#include "../runtime/task.h"
#include <stdlib.h>
#include <string.h>

typedef struct {
    Machine m;
    Outcome out;
    /* The program outlives a dispatch and its trap boundary. Entry can
     * fail before the callee reaches its first instruction. */
    const Function *owner;
    const Ins *last;
    uint64_t fuel;
    Function **table;
    ToolIO *tool;
} VM;

static void poll_frame(Machine *, uint64_t *, uint64_t *);

static uint64_t create(VM *vm, Function *fn, const uint64_t *in) {
    vm->owner=fn;
    vm->last=NULL;
    return rt_create(&vm->m,poll_frame,fn->id,in,fn->input,fn->slots,fn->result,
                     fn->origin.start,fn->origin.end);
}

/* Use a fixed-size move for common single-cell traffic. Both branches
 * allow overlapping operands and byte-aligned addresses. */
static inline void move_cells(void *dst, const void *src, size_t count) {
    if (count == 1) memmove(dst,src,sizeof(uint64_t));
    else memmove(dst,src,count*sizeof(uint64_t));
}

static void execute(VM *vm, Function *fn, uint64_t *result, const uint64_t *args,
                    uint64_t *persistent) {
    Machine *m = &vm->m;
    Span origin = fn->origin;
    uint64_t *v = persistent;
    if (!v) {
        /* Entry can trap before the first instruction. Report the callee
         * that failed to obtain a frame, as in the native backend. */
        vm->owner=fn;
        vm->last=NULL;
        v = rt_enter(m,fn->slots,origin.start,origin.end);
        memcpy(v,args,fn->input*sizeof(*v));
    }
    unsigned pc = persistent ? rt_pc(m) : 0;
    for (;;) {
        const Ins *x = &fn->code[pc++];
        uint64_t *d = v+x->dst, *a = v+x->a;
        size_t s = x->span.start, e = x->span.end;
        vm->owner=fn;
        vm->last=x;
        if (!vm->fuel--) rt_fail(m, FUEL, s, e);
        switch (x->op) {
        case K_PACK:
            memcpy((unsigned char *)d+x->b, (void *)(uintptr_t)*a, x->imm);
            break;
        case K_UNPACK:
            memcpy(d, (unsigned char *)(uintptr_t)*a+x->b, x->imm);
            break;
        case K_CONST: *d = x->imm; break;
        case K_COPY: move_cells(d, a, x->imm); break;
        case K_ADDR: *d = (uintptr_t)a; break;
        case K_LOAD: move_cells(d, (void *)(uintptr_t)*a, x->imm); break;
        case K_STORE: move_cells((void *)(uintptr_t)*d, a, x->imm); break;
        case K_OFFSET: *d = *a + x->imm*8; break;
        case K_VIEW: case K_INDEX: {
            uint64_t lo = v[x->b];
            if (x->op == K_VIEW) {
                uint64_t hi = v[x->b+1];
                if (lo > hi || hi > a[1]) rt_fail(m, BOUNDS, s, e);
                d[1] = hi-lo;
            } else if (lo >= a[1]) rt_fail(m, BOUNDS, s, e);
            *d = *a + lo*x->imm*8;
            break;
        }
        case K_OP: *d = rt_number(m, x->imm >> 16, x->imm & 65535, *a, v[x->b], s, e); break;
        case K_FLOAT:
            *d = rt_float(m,(x->imm>>16)&65535,x->imm&65535,*a,v[x->b],v[x->imm>>32],s,e);
            break;
        case K_FLOAT_CAST: *d = rt_float_cast(m,x->b,x->imm,*a,s,e); break;
        case K_CAST: *d = rt_cast(m, x->b, x->imm, *a, s, e); break;
        case K_GUARD: if (!*a) rt_fail(m, x->imm, s, e); break;
        case K_BRANCH:
            /* Replaying in the same revision checks the order of branches
             * as well as the small bitmap used for mutation selection. */
            vm->out.path ^= ((uint64_t)fn->id << 32) ^ ((uint64_t)pc << 1) ^ *a;
            vm->out.path *= UINT64_C(1099511628211);
            vm->out.coverage |= UINT64_C(1) << ((pc*17 + fn->id*7 + *a) % 64);
            if (*a == x->b) pc = x->imm;
            break;
        case K_JUMP: pc = x->imm; break;
        case K_PARALLEL: {
            /* Deterministic reference execution. Keep the whole result
             * private until the last worker has completed. */
            uint64_t *params=v+x->b, count=params[1];
            if (!map_arguments(params)) rt_fail(m,BOUNDS,s,e);
            bool cancellable=x->imm==BATCH_TRY, pair=x->imm==BATCH_PAIR;
            if (pair && (count!=2 || params[4]!=2)) rt_fail(m,BOUNDS,s,e);
            if (cancellable) *d=count;
            if (!count) break;
            uint64_t *input=(uint64_t *)(uintptr_t)params[0];
            uint64_t *output=(uint64_t *)(uintptr_t)params[2];
            uint64_t *temp=(uint64_t *)(uintptr_t)rt_alloc(m,NULL,(unsigned)count,0,s,e);
            for (uint64_t i=0;i<count;++i) {
                uint64_t arg[2]={0,input[i]};
                uint64_t option[2]={0};
                execute(vm,vm->table[pair && i ? *d : *a],cancellable ? option : temp+i,arg,NULL);
                if (cancellable) {
                    if (!option[0]) { *d=i; break; }
                    temp[i]=option[1];
                }
            }
            if (!cancellable || *d==count) move_cells(output,temp,count);
            rt_free(m,(uintptr_t)temp,s,e);
            break;
        }
        case K_CALL: {
            Function *callee = vm->table[*a];
            if (vm->tool && vm->tool->services[callee->id])
                *d = vm->tool->invoke(vm->tool->data,vm->tool->services[callee->id],v+x->b+1);
            else if (callee->decl->flags & F_ASYNC) *d = create(vm,callee,v+x->b);
            else execute(vm,callee,d,v+x->b,NULL);
            break;
        }
        case K_COLD: rt_cold(m,pc); return;
        case K_CANCEL: rt_cancel(m,*a); break;
        case K_CANCELLED: *d = rt_cancelled(m); break;
        case K_NOW_TICKS: *d = rt_now_ticks(m); break;
        case K_READ_BYTE: rt_read_byte(m,pc,d,s,e); return;
        case K_PAUSE: rt_pause(m,pc,*a); return;
        case K_SPAWN: *d = rt_spawn(m,*a); break;
        case K_AWAIT:
            if (!rt_await(m,*a,pc,d)) return;
            break;
        case K_RET:
            if (!x->imm) rt_fail(m, STACK, s, e);
            move_cells(result, a, x->imm);
            if (!persistent) rt_leave(m);
            return;
        case K_ALLOC: *d = rt_alloc(m, a, x->imm, x->b, s, e); break;
        case K_FREE: rt_free(m, *a, s, e); break;
        case K_MARK: *d = rt_mark(m); break;
        case K_RELEASE: rt_release(m, *a); break;
        }
    }
}

static void poll_frame(Machine *m, uint64_t *out, uint64_t *cells) {
    VM *vm = (VM *)m; /* Machine is the first member. */
    execute(vm,vm->table[rt_task_id(m)],out,NULL,cells);
}

static void run_vm(VM *vm, Function *fn, const uint64_t *in) {
    if (!setjmp(vm->m.unwind)) {
        if (fn->decl->flags & F_ASYNC) rt_drive(&vm->m,create(vm,fn,in),&vm->out.value);
        else execute(vm,fn,&vm->out.value,in,NULL);
    }
}

Outcome evaluate_tool_bytes(Node *function, const unsigned char *data, size_t size,
                            uint64_t fuel, ToolIO *tool) {
    return evaluate_tool_buffer(function,data,size,0,fuel,tool);
}

Outcome evaluate(Context *c, Node *function, const uint64_t *args, uint64_t fuel) {
    return evaluate_tool(c,function,args,fuel,NULL);
}

static Outcome evaluate_cells(Function *fn, const uint64_t *args, unsigned count,
                              uint64_t fuel, ToolIO *tool) {
    VM *vm = calloc(1, sizeof(*vm));
    uint64_t *in = calloc(fn->input, sizeof(*in));
    if (!vm || !in) {
        free(vm); free(in);
        return (Outcome){.trap=-1};
    }
    vm->tool = tool;
    vm->table = fn->table;
    vm->fuel = fuel;
    if (count) memcpy(in+1, args, count*8);
    run_vm(vm, fn, in);
    vm->out.trap = vm->m.trap;
    vm->out.depth = vm->m.depth;
    if (vm->owner) vm->out.span = vm->last ? instruction_span(vm->owner,vm->last) : vm->owner->origin;
    Outcome out = vm->out;
    rt_clear(&vm->m);
    free(vm); free(in);
    return out;
}

Outcome evaluate_tool(Context *c, Node *function, const uint64_t *args, uint64_t fuel, ToolIO *tool) {
    Function *fn = node_extra(function)->codegen;
    if (!c || !fn || fn->result != 1) return (Outcome){.trap=-1};
    unsigned count = 0;
    for (Node *p = node_extra(function)->params; p; p = p->next) {
        TypeKind k = p->type->kind;
        if (k != TY_INT && k != TY_BOOL && k != TY_ENUM) return (Outcome){.trap=-1};
        count++;
    }
    if (count+1 != fn->input || (count && !args)) return (Outcome){.trap=-1};
    return evaluate_cells(fn,args,count,fuel,tool);
}

/* Private entry for an installed tool reading one bounded, borrowed input.
 * The ordinary scalar evaluate APIs never accept pointers from callers. */
static Outcome tool_buffer(Node *function, const unsigned char *data, size_t size,
                           size_t scratch, uint64_t fuel, ToolIO *tool, size_t limit) {
    Outcome failed = {.trap=-1};
    if (!function || !data || !tool || size>limit || function->flags || node_extra(function)->clauses ||
        !node_extra(function)->params || scratch>limit || !node_extra(function)->codegen ||
        strcmp(function->type->elem->name,"i32")) return failed;
    Type *t = node_extra(function)->params->type;
    Function *fn = node_extra(function)->codegen;
    Node *second = node_extra(function)->params->next;
    if (t->kind!=TY_SLICE || (t->flags & F_MUT) || strcmp(t->elem->name,"u8") ||
        fn->input!=(scratch ? 5u : 3u) || fn->result!=1 || !!second!=!!scratch) return failed;
    if (second && (second->next || second->type->kind!=TY_SLICE || !(second->type->flags & F_MUT) ||
                   strcmp(second->type->elem->name,"u8"))) return failed;
    /* Only the installed protocol tool gets this fresh, disjoint work area. */
    uint64_t *cells = calloc(size+scratch+1,sizeof *cells);
    if (!cells) return failed;
    for (size_t i=0; i<size; ++i) cells[i] = data[i];
    uint64_t args[] = {(uintptr_t)cells,size,(uintptr_t)(cells+size+1),scratch};
    Outcome out = evaluate_cells(fn,args,scratch ? 4 : 2,fuel,tool);
    free(cells);
    return out;
}

Outcome evaluate_tool_buffer(Node *function, const unsigned char *data, size_t size,
                             size_t scratch, uint64_t fuel, ToolIO *tool) {
    return tool_buffer(function,data,size,scratch,fuel,tool,2000000);
}

Outcome evaluate_lsp_buffer(Node *function, const unsigned char *data, size_t size,
                            bool scratch, uint64_t fuel, ToolIO *tool) {
    size_t work = scratch ? (size ? size : 1) : 0;
    return tool_buffer(function,data,size,work,fuel,tool,LSP_MAX_FRAME);
}

struct AsyncRun {
    VM vm;
    Function *fn;
    Poll entry;
    bool finished;
};

AsyncRun *async_open(Node *fn, uint64_t fuel, Poll entry) {
    if (!fn || !(fn->flags & F_ASYNC) || node_extra(fn)->params || !node_extra(fn)->codegen) return NULL;
    Function *f = node_extra(fn)->codegen;
    if (f->input != 1 || f->result != 1) return NULL;
    AsyncRun *run = calloc(1,sizeof *run);
    if (run) {
        run->fn = f;
        run->vm.table = f->table;
        run->vm.m.fuel = run->vm.fuel = fuel;
        run->entry = entry;
    }
    return run;
}

int async_step(AsyncRun *run, Outcome *out, uint64_t *task, uint64_t *clock, unsigned *slot) {
    if (!run || run->finished) { *out=(Outcome){.trap=-1}; return -1; }
    VM *vm = &run->vm;
    Machine *m = &vm->m;
    /* Each dispatch establishes a fresh trap boundary. No C activation
     * record or jump buffer from an earlier poll may be resumed. */
    int status;
    if (setjmp(m->unwind)) {
        status = -1;
        vm->out.trap = m->trap;
        if (vm->owner) vm->out.span.source = vm->owner->origin.source;
        vm->out.span.start = m->start;
        vm->out.span.end = m->end;
    } else {
        if (!m->root) {
            uint64_t input=0, handle=0;
            if (run->entry) run->entry(m,&handle,&input);
            else handle = create(vm,run->fn,&input);
            rt_start(m,handle);
        }
        status = rt_step(m,&vm->out.value);
        if (vm->owner) vm->out.span = vm->last ? instruction_span(vm->owner,vm->last) : vm->owner->origin;
    }
    vm->owner = NULL;
    vm->last = NULL;
    if (status) run->finished = true;
    *out = vm->out;
    *task = m->last_task;
    *clock = m->now;
    *slot = m->last_fn;
    return status;
}

void async_close(AsyncRun *run) {
    if (!run) return;
    rt_clear(&run->vm.m);
    free(run);
}

Machine *async_machine(AsyncRun *run) { return &run->vm.m; }
