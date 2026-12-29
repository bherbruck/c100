#define _GNU_SOURCE
#include "tool.h"
#include <string.h>
#include <stdlib.h>

/* Installed tools get only their own named, signed-i32 host calls. Ordinary
 * user programs, including the files being checked, never see this table. */
static bool bind_tool(Context *ctx, Program *p, const ToolService *api, ToolIO *io) {
    io->services = arena_alloc(ctx,((size_t)p->count+1)*sizeof(unsigned));
    for (unsigned i=1; api[i].name; ++i) {
        Node *n = find_function(ctx,api[i].name);
        if (!n || n->flags || node_extra(n)->clauses || strcmp(n->type->elem->name,"i32")) return false;
        unsigned count = 0;
        for (Node *a=node_extra(n)->params; a; a=a->next) {
            if (strcmp(a->type->name,"i32")) return false;
            count++;
        }
        Function *fn = node_extra(n)->codegen;
        if (!fn || count!=api[i].arity || fn->input!=count+1 || fn->result!=1)
            return false;
        io->services[fn->id] = i;
    }
    return true;
}

Program *load_tool(Context *ctx, const char *relative, const ToolService *api, ToolIO *io) {
    return load_tool_source(ctx,relative,api,io,NULL);
}

Program *load_tool_source(Context *ctx, const char *relative, const ToolService *api,
                          ToolIO *io, Source *source) {
    Options opts = {.file=sibling(ctx,relative),.executable=true,.host=relative,.timeout=-1};
    if (!opts.file) return NULL;
    opts.overlay = source;
    Program *program = compile(ctx,&opts,NULL);
    if (!program || !program->entry || program->tasks ||
        (source && ctx->modules->next) || !bind_tool(ctx,program,api,io)) {
        print_diagnostics(ctx,false);
        fprintf(stderr,"c100: invalid installed tool %s\n",relative);
        return NULL;
    }
    return program;
}

int run_tool(Context *ctx, const char *relative, const ToolService *api, ToolIO *io) {
    Program *program = load_tool(ctx,relative,api,io);
    if (!program) return 2;
    Outcome out = evaluate_tool(ctx,program->entry->decl,NULL,UINT64_C(4000000000),io);
    if (out.trap || out.value>2) {
        fprintf(stderr,"c100: %s failed or exceeded its resource limit\n",relative);
        return 2;
    }
    return (int)out.value;
}

/* Keep generated text private until the entire tool succeeds. */
uint32_t tool_write(ToolOutput *out, uint64_t byte) {
    if (byte>255 || out->size>=64*1024*1024) out->failed = true;
    if (out->failed) return 2;
    if (out->size==out->capacity) {
        size_t capacity = out->capacity ? out->capacity*2 : 4096;
        unsigned char *data = realloc(out->data,capacity);
        if (!data) { out->failed=true; return 2; }
        out->data = data;
        out->capacity = capacity;
    }
    out->data[out->size++] = (unsigned char)byte;
    return 0;
}

static ssize_t field_bytes(void *data, const char *bytes, size_t n) {
    ToolOutput *out = data;
    for (size_t i=0; i<n; ++i)
        if (tool_write(out,(unsigned char)bytes[i])) return -1;
    return (ssize_t)n;
}

/* Adapt the existing FILE-based renderers to a bounded, private
 * output buffer. Closing this stream never publishes its contents. */
FILE *tool_stream(ToolOutput *out) {
    return fopencookie(out,"w",(cookie_io_functions_t){.write=field_bytes});
}

int tool_finish(ToolOutput *out, int status) {
    if (out->failed) status = 2;
    if (!status && ((out->size && fwrite(out->data,1,out->size,stdout)!=out->size) ||
                    fflush(stdout))) status = 2;
    free(out->data);
    return status;
}
