#ifndef C100_TOOL_H
#define C100_TOOL_H
#include "driver.h"

typedef struct { const char *name; unsigned arity; } ToolService;
/* Index zero is reserved for ordinary C100 calls. The last entry is null. */
int run_tool(Context *, const char *relative, const ToolService *, ToolIO *);
typedef struct {
    unsigned char *data;
    size_t size, capacity;
    bool failed;
} ToolOutput;
uint32_t tool_write(ToolOutput *, uint64_t byte);
int tool_finish(ToolOutput *, int status);
int document_module(Module *);
void error_names(FILE *, Type *, bool json);
void effect_names_list(FILE *, unsigned mask, bool json);
int rebuild_tool(Context *);
int package_tool(Context *);
int acceptance(Context *, int stage, bool lint);
#endif
