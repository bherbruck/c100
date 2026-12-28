#include "tool.h"

/* Only the installed formatter gets this interface. User code cannot
 * request host calls. Stage zero supplies bytes and its exact token map.
 * Accumulate output privately so a rejected file never emits a prefix. */
enum { READ_BYTE=1, TOKEN_AT, WRITE_BYTE };
typedef struct {
    Source *source;
    unsigned char *braces;
    ToolOutput out;
} Format;

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Format *f = data;
    uint64_t offset = args[0];
    if (id==READ_BYTE)
        return offset<f->source->length ? (unsigned char)f->source->data[offset] : UINT32_MAX;
    if (id==TOKEN_AT)
        return !offset && args[1]<f->source->length ? f->braces[args[1]] : 0;
    return tool_write(&f->out,offset);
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
    status = tool_finish(&f.out,status);
    if (status==2) fputs("c100: formatter failed or exceeded its resource limit\n",stderr);
    if (status==1) fputs("c100: indentation limit exceeded\n",stderr);
    return status;
}
