#ifndef C100_DRIVER_H
#define C100_DRIVER_H
#define C100_VERSION "0.5"
#include "ir.h"
typedef struct {
    const char *file, *root, *output, *opt, *host;
    bool json, strict, shared, executable, core;
    long timeout;
    Context *previous;
    Program *cache;
} Options;
bool set_script(Context *, Program *, const char *);
int drive_entry(Context *, Program *, bool trace, uint64_t seed, unsigned budget);
void index_module(Context *);
Program *compile(Context *, Options *, FILE *report);
int native(Context *, Program *, Options *);
int live(Options *);
int watch(Options *, const char *action);
bool compatible(Context *a, Context *b);
bool scalar(Type *, const char *, uint64_t *);
Node *find_function(Context *, const char *);
int invoke(Context *, Node *, int argc, char **argv, bool run);
char *sibling(Context *, const char *);
int bootstrap_tool(void);
int format_source(Context *, const char *);
int adapter(const char *name, int argc, char **argv);
#endif
