/* Private part of check.c. Keep templates in the global symbol table but
 * publish only checked monomorphic declarations to the downstream passes.
 * A queue separates discovery from checking, so type expansion never grows
 * the C stack and recursive calls see their registered signature. */
#ifndef C100_GENERIC_H
#define C100_GENERIC_H

static Node *qualified_expr(Checker *c, Node *n);

static void collect_templates(Checker *c, Module *m) {
    Node **at = &m->decls, **tail = &m->templates;
    while (*at) {
        Node *fn = *at;
        if (!fn->type_params) { at=&fn->next; continue; }
        if (fn->kind != N_FUNC || IS(fn->name,"main"))
            BAD(fn,"Only ordinary named functions may be generic");
        unsigned count = 0;
        EACH(t,fn->type_params) {
            if (++count > 32) BAD(t,"At most 32 type parameters are supported");
            if (lookup(c,m,t->name) || intrinsic(t->name) || IS(t->name,"result"))
                FAIL(t,"E0302","Type parameter '%s' shadows a visible name",t->name);
            for (Node *p=fn->type_params; p!=t; p=p->next)
                if (IS(p->name,t->name)) FAIL(t,"E0302","Duplicate type parameter '%s'",t->name);
        }
        *at = fn->next;
        *tail = fn;
        tail = &fn->next;
        *tail = NULL;
    }
}

/* Concrete type references retain their definition spans. Type identities
 * are taken from the call site, including private nominal types in another
 * module. Never splice caller spelling into a different lexical scope. */
static void specialize_tree(Checker *c, Node *list, Node *fn) {
    EACH(n,list) {
        if (++c->expanded > 250000) BAD(fn->generic_use,"Generic expansion exceeds syntax budget");
        if (n->kind == N_TYPE || n->kind == N_RECORD) {
            Node *arg=fn->type_args;
            EACH(p,fn->generic_origin->type_params) {
                if (IS(n->name,p->name)) {
                    if (n->type_args) BAD(n,"A type parameter does not take type arguments");
                    if (n->kind == N_TYPE) n->type = arg->type;
                    else {
                        if (arg->type->kind != TY_STRUCT) BAD(n,"Expected a record type argument");
                        n->binding = arg->type->decl;
                    }
                    break;
                }
                arg=arg->next;
            }
        }
#define DESCEND(field) specialize_tree(c,n->field,fn)
        DESCEND(type_ref); DESCEND(params); DESCEND(clauses); DESCEND(body);
        DESCEND(other); DESCEND(left); DESCEND(right); DESCEND(args);
        if (n != fn) DESCEND(type_args);
#undef DESCEND
    }
}

static bool same_arguments(Node *a, Node *b) {
    while (a && b) {
        if (!same_type(a->type,b->type)) return false;
        a=a->next;
        b=b->next;
    }
    return !a && !b;
}

static Type *instantiate(Checker *c, Node *use) {
    Node *callee = use->left;
    Node *source = callee->kind == N_ID ? named(c,callee) :
                   callee->kind == N_DOT ? qualified_expr(c,callee) : NULL;
    if (!source || !source->type_params) BAD(use,"Expected a named generic function");
    Node *param = source->type_params;
    EACH(a,use->type_args) {
        if (!param) BAD(a,"Too many type arguments for '%s'",source->name);
        storable(c,a,resolve(c,a));
        param = param->next;
    }
    if (param) BAD(use,"Missing type argument for '%s'",source->name);
    Node **slot = &source->module->instances;
    while (*slot) {
        Node *prev = *slot;
        if (prev->generic_origin == source && same_arguments(prev->type_args,use->type_args)) {
            callee->binding = prev;
            return callee->type = prev->type;
        }
        slot = &prev->next;
    }
    unsigned depth = 0;
    for (Node *p=c->instance; p; p=p->generic_parent)
        if (++depth >= 48) BAD(use,"Expanding generic recursion at '%s' exceeds depth 48",source->name);
    if (++c->specializations > 1024) BAD(use,"Specialization limit exceeded at '%s'",source->name);
    Node *fn = clone_syntax(c->ctx,source);
    fn->generic_origin = source;
    fn->generic_parent = c->instance;
    fn->generic_use = use;
    fn->type_params = NULL;
    fn->type_args = use->type_args;
    size_t size = strlen(fn->name)+16;
    fn->name = arena_alloc(c->ctx,size);
    snprintf(fn->name,size,"%s$%u",source->name,c->specializations);
    c->instance = fn;
    specialize_tree(c,fn,fn);
    Symbol *scope = c->locals;
    c->locals = NULL;
    Type *signature = resolve(c,fn);
    c->locals = scope;
    c->instance = fn->generic_parent;
    *slot = fn;
    Symbol *item = arena_alloc(c->ctx,sizeof *item);
    item->decl = fn;
    if (c->queue_tail) c->queue_tail->next = item;
    else c->queue = item;
    c->queue_tail = item;
    callee->binding = fn;
    return callee->type = signature;
}

static void check_instances(Checker *c) {
    for (Symbol *s=c->queue; s; s=s->next) {
        c->instance = s->decl;
        function(c,s->decl);
    }
    c->instance = NULL;
    for (Module *m=c->ctx->modules; m; m=m->next) {
        if (!m->instances) continue;
        Node **last=&m->decls;
        while (*last) last=&(*last)->next;
        *last=m->instances;
    }
}
#endif
