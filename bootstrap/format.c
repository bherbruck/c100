#include "driver.h"
#include <stdlib.h>
#include <string.h>

/* Only the installed formatter gets this interface. User code cannot
 * request host calls. Stage zero supplies bytes and its exact token map.
 * Accumulate output privately so a rejected file never emits a prefix. */
enum { READ_BYTE=1, TOKEN_AT, WRITE_BYTE, LIMIT=64*1024*1024 };
typedef struct {
    Source *source;
    unsigned char *braces, *output;
    size_t length, capacity;
    bool failed;
} Format;

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Format *f = data;
    uint64_t offset = args[0];
    if (id==READ_BYTE)
        return offset<f->source->length ? (unsigned char)f->source->data[offset] : UINT32_MAX;
    if (id==TOKEN_AT)
        return !offset && args[1]<f->source->length ? f->braces[args[1]] : 0;
    if (id!=WRITE_BYTE || offset>255 || f->length>=LIMIT) f->failed = true;
    if (f->failed) return 2;
    if (f->length==f->capacity) {
        size_t capacity = f->capacity ? f->capacity*2 : 4096;
        unsigned char *output = realloc(f->output,capacity);
        if (!output) { f->failed=true; return 2; }
        f->output = output;
        f->capacity = capacity;
    }
    f->output[f->length++] = (unsigned char)offset;
    return 0;
}

static bool bind_tool(Context *ctx, Program *p, ToolIO *io) {
    static const char *names[] = {NULL,"io_read","io_get","io_write"};
    io->services = arena_alloc(ctx,((size_t)p->count+1)*sizeof(unsigned));
    for (unsigned i=READ_BYTE; i<=WRITE_BYTE; ++i) {
        Node *n = find_function(ctx,names[i]);
        if (!n || n->flags || n->clauses || strcmp(n->type->elem->name,"i32")) return false;
        unsigned count = 0;
        for (Node *a=n->params; a; a=a->next) {
            if (strcmp(a->type->name,"i32")) return false;
            count++;
        }
        Function *fn = n->codegen;
        if (!fn || count!=(i==TOKEN_AT ? 2u : 1u) || fn->input!=count+1 || fn->result!=1)
            return false;
        io->services[fn->id] = i;
    }
    return true;
}

int format_source(Context *ctx, const char *path) {
    Format f = {.source=load_source(ctx,path)};
    f.braces = brace_tokens(ctx,f.source);
    if (!f.braces || ctx->errors || ctx->failed) {
        print_diagnostics(ctx,false);
        return ctx->failed ? 2 : 1;
    }
    Options opts = {.file=sibling(ctx,"../tools/format.c100"),.executable=true,
                    .host="formatter",.timeout=-1};
    if (!opts.file) return 2;
    Program *program = compile(ctx,&opts,NULL);
    ToolIO io = {.data=&f,.invoke=service};
    if (!program || !program->entry || !bind_tool(ctx,program,&io)) {
        print_diagnostics(ctx,false);
        fputs("c100: invalid installed formatter\n",stderr);
        return 2;
    }
    Outcome out = evaluate_tool(ctx,program->entry->decl,NULL,UINT64_C(4000000000),&io);
    int status = 0;
    if (out.trap || f.failed || out.value>1) {
        fputs("c100: formatter failed or exceeded its resource limit\n",stderr);
        status = 2;
    } else if (out.value) {
        fputs("c100: indentation limit exceeded\n",stderr);
        status = 1;
    } else if ((f.length && fwrite(f.output,1,f.length,stdout)!=f.length) || fflush(stdout))
        status = 2;
    free(f.output);
    return status;
}
