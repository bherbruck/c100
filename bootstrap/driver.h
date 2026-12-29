#ifndef C100_DRIVER_H
#define C100_DRIVER_H
#define C100_VERSION "0.188"
#define C100_AARCH64 "aarch64-linux-gnu"
#include "ir.h"
enum { REQUIRED_LIMIT = 16 };
typedef struct {
    unsigned count;
    /* Only --derive-cert requests have a null artifact path. */
    const char *function[REQUIRED_LIMIT], *artifact[REQUIRED_LIMIT];
    /* Optional exact root rule, including its version. */
    const char *rule[REQUIRED_LIMIT];
} RequiredProofs;
typedef struct {
    const char *file, *root, *output, *opt, *host, *cache_dir, *llvm_lib, *locked, *target;
    const RequiredProofs *required;
    const char *c_imports, *c_object;
    bool inspect_c;
    bool json, strict, shared, executable, core, extend;
    long timeout;
    Source *overlay; /* optional unsaved editor root */
    Context *previous;
    Program *cache;
    struct ProjectEntry *entry;
    /* Non-null only inside one measured bench trial. Three monotonic
     * boundaries after parsing, type/loan checking and verification. */
    struct timespec *phase;
    char *live_project; /* resolve a fresh entry for every watch or session attempt */
} Options;
bool same_file(const char *, const char *);
bool set_script(Context *, Program *, const char *);
int drive_entry(Context *, Program *, bool trace, uint64_t seed, unsigned budget);
int trace_entry(Context *, Program *, FILE *, uint64_t, unsigned, Outcome *, unsigned *);
void index_module(Context *);
Program *compile(Context *, Options *, FILE *report);
Program *compile_update(Context *, Options *, bool *same_interface);
bool core_ops(Program *p);
bool core_profile(Context *, Program *, const char *target);
bool project_entry_current(Context *, const Options *);
int native(Context *, Program *, Options *);
int live(Options *);
int watch(Options *, const char *action);
bool compatible(Context *a, Context *b);
bool structural_edit(Context *prior, Context *next, EditKind kind);
bool scalar(Type *, const char *, uint64_t *);
Node *find_function(Context *, const char *);
int invoke(Context *, Node *, int argc, char **argv, bool run);
char *sibling(Context *, const char *);
int bootstrap_tool(bool verify);
int live_object(Context *, Options *, const char *, char *, char *, char *, char *);
int spawn_tool(char **argv);
int format_source(Context *, const char *);

#endif
