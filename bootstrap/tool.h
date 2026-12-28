#ifndef C100_TOOL_H
#define C100_TOOL_H
#include "driver.h"

typedef struct { const char *name; unsigned arity; } ToolService;
/* Index zero is reserved for ordinary C100 calls. The last entry is null. */
int run_tool(Context *, const char *relative, const ToolService *, ToolIO *);
int acceptance(Context *, int stage, bool lint);
#endif
