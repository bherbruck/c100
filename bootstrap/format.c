#include "tool.h"
#include <stdlib.h>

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

int format_source(Context *ctx, const char *path) {
    Format f = {.source=load_source(ctx,path)};
    f.braces = brace_tokens(ctx,f.source);
    if (!f.braces || ctx->errors || ctx->failed) {
        print_diagnostics(ctx,false);
        return ctx->failed ? 2 : 1;
    }
    static const ToolService api[] = {
        [READ_BYTE]={"io_read",1}, [TOKEN_AT]={"io_get",2}, [WRITE_BYTE]={"io_write",1}, {0}
    };
    ToolIO io = {.data=&f,.invoke=service};
    int status = run_tool(ctx,"../tools/format.c100",api,&io);
    if (status==2 || f.failed) {
        fputs("c100: formatter failed or exceeded its resource limit\n",stderr);
        status = 2;
    } else if (status==1) {
        fputs("c100: indentation limit exceeded\n",stderr);
        status = 1;
    } else if ((f.length && fwrite(f.output,1,f.length,stdout)!=f.length) || fflush(stdout))
        status = 2;
    free(f.output);
    return status;
}
