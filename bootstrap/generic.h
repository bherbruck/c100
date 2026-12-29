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
        if (!node_extra(fn)->type_params) { at=&fn->next; continue; }
        if (fn->kind != N_FUNC || IS(fn->name,"main"))
            BAD(fn,"Only ordinary named functions may be generic");
        unsigned count = 0;
        EACH(t,node_extra(fn)->type_params) {
            if (++count > 32) BAD(t,"At most 32 type parameters are supported");
            if (IS(t->name,"f32") || IS(t->name,"f64") ||
                lookup(c,m,t->name) || intrinsic(t->name) || IS(t->name,"result"))
                FAIL(t,"E0302","Type parameter '%s' shadows a visible name",t->name);
            for (Node *p=node_extra(fn)->type_params; p!=t; p=p->next)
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
        if (++c->expanded > 250000) BAD(node_extra(fn)->generic_use,"Generic expansion exceeds syntax budget");
        if (n->kind == N_TYPE || n->kind == N_RECORD) {
            Node *arg=node_extra(fn)->type_args;
            EACH(p,node_extra(node_extra(fn)->generic_origin)->type_params) {
                if (IS(n->name,p->name)) {
                    if (node_extra(n)->type_args) BAD(n,"A type parameter does not take type arguments");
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
        if (n->extra) DESCEND(extra->type_ref);
        specialize_tree(c,node_extra(n)->params,fn); specialize_tree(c,node_extra(n)->clauses,fn); DESCEND(body);
        if (n->extra) DESCEND(extra->other);
        DESCEND(left); DESCEND(right); DESCEND(args);
        if (n != fn && n->extra) DESCEND(extra->type_args);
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
    if (!source || !node_extra(source)->type_params) BAD(use,"Expected a named generic function");
    Node *param = node_extra(source)->type_params;
    EACH(a,node_extra(use)->type_args) {
        if (!param) BAD(a,"Too many type arguments for '%s'",source->name);
        storable(c,a,resolve(c,a));
        param = param->next;
    }
    if (param) BAD(use,"Missing type argument for '%s'",source->name);
    /* Keep discovery order for lowering, but compare arguments only
     * with instances in this template's bucket. Each generation owns
     * its index, used read-only during subsequent edits. */
    Symbols *table=node_module(source)->symbols;
    if (!table->by_template) table->by_template=arena_alloc(c->ctx,sizeof(Symbols));
    Symbol **index=slot(table->by_template,source->name);
    for (Symbol *s=*index; s; s=s->next) {
        Node *prev = s->decl;
        if (node_extra(prev)->generic_origin == source && same_arguments(node_extra(prev)->type_args,node_extra(use)->type_args)) {
            callee->binding = prev;
            return callee->type = prev->type;
        }
    }
    unsigned depth = 0;
    for (Node *p=c->instance; p; p=node_extra(p)->generic_parent)
        if (++depth >= 48) BAD(use,"Expanding generic recursion at '%s' exceeds depth 48",source->name);
    if (++c->specializations > 1024) BAD(use,"Specialization limit exceeded at '%s'",source->name);
    Node *fn = clone_syntax(c->ctx,source);
    NodeExtra *instance = extend_node(c->ctx,fn);
    instance->generic_origin = source;
    instance->generic_parent = c->instance;
    instance->generic_use = use;
    instance->type_params = NULL;
    instance->type_args = node_extra(use)->type_args;
    size_t size = strlen(fn->name)+16;
    fn->name = arena_alloc(c->ctx,size);
    snprintf(fn->name,size,"%s$%u",source->name,c->specializations);
    c->instance = fn;
    specialize_tree(c,fn,fn);
    Symbol *scope = c->locals;
    c->locals = NULL;
    Type *signature = resolve(c,fn);
    c->locals = scope;
    c->instance = node_extra(fn)->generic_parent;
    push(c->ctx,index,fn);
    if (table->last_instance) table->last_instance->next=fn;
    else node_module(source)->instances=fn;
    table->last_instance=fn;
    Symbol *item = arena_alloc(&c->temporary,sizeof *item);
    item->decl = fn;
    if (c->queue_tail) c->queue_tail->next = item;
    else c->queue = item;
    c->queue_tail = item;
    callee->binding = fn;
    return callee->type = signature;
}

/* Discovery order can change, so neither the generated name nor the
 * queue index identifies a prior instance. On the ordered-header path
 * the complete template signature and every value declaration match.
 * Only interned primitive arguments have cross-arena pointer identity. */
static const Node *prior_instance(const Module *prior, const Node *fn) {
    if (!prior) return NULL;
    for (const Node *a=node_extra(fn)->type_args; a; a=a->next)
        if (a->type->kind!=TY_INT && a->type->kind!=TY_BOOL) return NULL;
    for (; prior; prior=prior->next) {
        if (!IS(prior->name,node_module(fn)->name)) continue;
        const Symbols *table=prior->symbols;
        if (!table->by_template) return NULL;
        for (const Symbol *s=*slot(table->by_template,node_extra(fn)->generic_origin->name); s; s=s->next) {
            const Node *old=s->decl;
            if (!IS(node_extra(old)->generic_origin->name,node_extra(fn)->generic_origin->name)) continue;
            const Node *a=node_extra(fn)->type_args,*b=node_extra(old)->type_args;
            while (a && b && a->type==b->type) { a=a->next; b=b->next; }
            if (!a && !b) return old;
        }
        break;
    }
    return NULL;
}

static void check_instances(Checker *c, const Module *prior) {
    for (Symbol *s=c->queue; s; s=s->next) {
        c->instance = s->decl;
        checked_body(c,s->decl,prior_instance(prior,s->decl),NULL);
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
