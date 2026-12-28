#define _XOPEN_SOURCE 700
#include "driver.h"
#include <dlfcn.h>
#include <inttypes.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* Revisions publish at the boundary between requests. No pointers into a
   discarded arena or shared object are retained by a host handle. */
typedef struct {
    Context ctx;
    Program *p;
    void *image;
    unsigned rev;
} Snapshot;

static bool shape(Node *a, Node *b, bool top) {
    for (; a && b; a=a->next, b=b->next) {
        if (a->kind != b->kind || a->flags != b->flags || a->effects != b->effects ||
            !!a->name != !!b->name || (a->name && strcmp(a->name,b->name))) return false;
        if (!shape(a->params,b->params,false) || !shape(a->type_ref,b->type_ref,false) ||
            !shape(a->clauses,b->clauses,false) || !shape(a->left,b->left,false) ||
            !shape(a->right,b->right,false) || !shape(a->args,b->args,false) ||
            !shape(a->captures,b->captures,false)) return false;
        if (!top && (!shape(a->body,b->body,false) || !shape(a->other,b->other,false))) return false;
    }
    return a == b;
}

bool compatible(Context *a, Context *b) {
    Module *x=a->modules, *y=b->modules;
    for (; x && y; x=x->next, y=y->next)
        if (strcmp(x->name,y->name) || !shape(x->imports,y->imports,true) ||
            !shape(x->decls,y->decls,true)) return false;
    return x == y;
}

static bool environments(Program *a, Program *b) {
    Function *x=a->first,*y=b->first;
    for (; x && y; x=x->next,y=y->next) {
        if (x->decl->kind != N_LAMBDA) continue;
        Node *p=x->decl, *q=y->decl;
        if (!shape(p->captures,q->captures,false) || !shape(p->params,q->params,false) ||
            !shape(p->type_ref,q->type_ref,false) || p->effects != q->effects) return false;
        for (Node *i=p->captures,*j=q->captures; i; i=i->next,j=j->next)
            if (i->type->kind != j->type->kind || strcmp(i->type->name,j->type->name) ||
                i->type->length != j->type->length) return false;
    }
    return x == y;
}

static bool load_image(Snapshot *s, Options opt) {
    char tmp[] = "/tmp/c100-live-XXXXXX";
    if (!mkdtemp(tmp)) return false;
    char path[128];
    snprintf(path,sizeof(path),"%s/image.so",tmp);
    opt.output = path;
    if (!native(&s->ctx,s->p,&opt)) {
        s->image = dlopen(path,RTLD_LOCAL|RTLD_NOW);
        if (!s->image) fprintf(stderr,"c100: %s\n",dlerror());
    }
    unlink(path);
    rmdir(tmp);
    return s->image != NULL;
}

static void discard(Snapshot *s) {
    if (s->image) dlclose(s->image);
    context_free(&s->ctx);
}

static void respond(Snapshot *s, const char *err, Context *candidate) {
    printf("{\"schema\":1,\"revision\":%u,\"ok\":%s,\"reused\":%u,\"proof_reused\":%u,\"syntax_reused\":%u,\"diagnostics\":",
           s->rev,err?"false":"true",s->p?s->p->reused:0,s->ctx.proof_reused,s->ctx.parsed_reused);
    if (candidate) write_diagnostics(candidate,stdout); else fputs("[]",stdout);
    if (err) { fputs(",\"error\":",stdout); json_string(stdout,err); }
    puts("}");
}

static bool publish(Snapshot *current, Options o) {
    Snapshot next = {.rev=current->rev+1};
    o.previous = current->p ? &current->ctx : NULL;
    o.cache = current->p;
    next.ctx.baseline = current->ctx.modules;
    next.p = compile(&next.ctx,&o,NULL);
    next.ctx.baseline = NULL;
    const char *err = NULL;
    if (!next.p) err = next.ctx.failed ? "tool failure" : "rejected";
    else if (current->p && (!compatible(&current->ctx,&next.ctx) || !environments(current->p,next.p)))
        err = "incompatible interface, restart required";
    else if (o.shared && !load_image(&next,o)) err = "native build failed";
    if (err) {
        respond(current,err,&next.ctx);
        discard(&next);
        return false;
    }
    discard(current);
    *current = next;
    respond(current,NULL,NULL);
    return true;
}

typedef void (*Entry)(Machine *,uint64_t *,uint64_t *);
static Outcome native_call(void *image, Function *fn, uint64_t *input) {
    char name[32];
    snprintf(name,sizeof(name),"f%u",fn->id);
    void *symbol = dlsym(image,name);
    Entry entry;
    memcpy(&entry,&symbol,sizeof(entry));
    if (!entry) return (Outcome){.trap=-1};
    Machine *m = calloc(1,sizeof(*m));
    if (!m) return (Outcome){.trap=-1};
    m->fuel = 10000000;
    uint64_t value = 0;
    if (!setjmp(m->unwind)) entry(m,&value,input);
    Outcome out = {.trap=m->trap,.value=m->trap?0:value,.span={NULL,m->start,m->end}};
    rt_clear(m);
    free(m);
    return out;
}

static Function *lookup(Snapshot *s, const char *name) {
    if (!name) return NULL;
    if (name[0]=='@') {
        char *end;
        unsigned long id = strtoul(name+1,&end,10);
        if (*end) return NULL;
        for (Function *f=s->p->first; f; f=f->next)
            if (f->id == id && f->decl->kind == N_FUNC && f->decl->module == s->ctx.modules) return f;
        return NULL;
    }
    Node *fn = find_function(&s->ctx,name);
    return fn ? fn->codegen : NULL;
}

static void request(Snapshot *s, Options *o, char *line, uint64_t *state) {
    const char *ws = " \r\n\t";
    char *cmd = strtok(line,ws), *arg = strtok(NULL,ws);
    if (!cmd) { respond(s,"empty command",NULL); return; }
    if (!strcmp(cmd,"status")) { respond(s,NULL,NULL); return; }
    if (!strcmp(cmd,"reload")) {
        char rev[32];
        snprintf(rev,sizeof(rev),"%u",s->rev);
        if (!arg || strcmp(arg,rev)) respond(s,"stale revision",NULL);
        else publish(s,*o);
        return;
    }
    Function *f = lookup(s,arg);
    if (!f) { respond(s,"unknown function",NULL); return; }
    if (!strcmp(cmd,"handle")) {
        printf("{\"schema\":1,\"revision\":%u,\"ok\":true,\"handle\":\"@%u\"}\n",s->rev,f->id);
        return;
    }
    bool step = !strcmp(cmd,"step");
    if (!step && strcmp(cmd,"call")) { respond(s,"unknown command",NULL); return; }
    uint64_t input[257] = {0};
    Node *param = f->decl->params;
    Type *t = f->decl->type->elem;
    if (t->kind != TY_INT && t->kind != TY_BOOL) { respond(s,"expected scalar result",NULL); return; }
    if (step && (!param || param->next || strcmp(t->name,"i32") || param->type!=t)) {
        respond(s,"step expects i32(i32)",NULL);
        return;
    }
    unsigned i = 0;
    for (; param; param=param->next) {
        if (step) input[++i] = *state;
        else if (++i>256 || !(arg=strtok(NULL,ws)) || !scalar(param->type,arg,&input[i])) {
            respond(s,"invalid scalar arguments",NULL);
            return;
        }
    }
    if (strtok(NULL,ws)) { respond(s,"extra arguments",NULL); return; }
    Outcome out = s->image ? native_call(s->image,f,input) :
                  evaluate(&s->ctx,f->decl,input+1,10000000);
    if (out.trap < 0) { respond(s,"execution failed",NULL); return; }
    printf("{\"schema\":1,\"revision\":%u,\"ok\":%s",s->rev,out.trap?"false":"true");
    if (out.trap) printf(",\"trap\":\"T%04d\",\"start\":%zu,\"end\":%zu",out.trap,out.span.start,out.span.end);
    else {
        uint64_t x = out.value;
        if (step) *state = x;
        fputs(",\"value\":",stdout);
        if (t->kind == TY_BOOL) fputs(x?"true":"false",stdout);
        else if (t->is_signed && x>>(t->bits-1)) printf("-%" PRIu64,-x & (UINT64_MAX>>(64-t->bits)));
        else printf("%" PRIu64,x);
    }
    puts("}");
}

int live(Options *o) {
    Snapshot current = {0};
    uint64_t state = 0;
    if (!publish(&current,*o)) return 1;
    char *line = NULL;
    size_t cap = 0;
    while (!fflush(stdout) && getline(&line,&cap,stdin) >= 0) {
        if (!strcmp(line,"quit\n")) break;
        request(&current,o,line,&state);
    }
    free(line);
    discard(&current);
    return ferror(stdin) || ferror(stdout) ? 2 : 0;
}
