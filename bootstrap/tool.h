#ifndef C100_TOOL_H
#define C100_TOOL_H
#include "driver.h"

typedef struct { const char *name; unsigned arity; } ToolService;
/* Index zero is reserved for ordinary C100 calls. The last entry is null. */
Program *load_tool_source(Context *, const char *, const ToolService *, ToolIO *, Source *);
Program *load_tool(Context *, const char *relative, const ToolService *, ToolIO *);
int lsp_server(Context *, char *root, const char *locks);
char *compiler_query(char **, bool *);
typedef void (*IndexSymbol)(void *, Node *, Node *);
void index_symbols(Module *, IndexSymbol, void *);
void index_type(FILE *, Type *);
int mcp_server(Context *, const char *root);
int run_tool(Context *, const char *relative, const ToolService *, ToolIO *);
typedef struct {
    unsigned char *data;
    size_t size, capacity;
    bool failed;
} ToolOutput;
uint32_t tool_write(ToolOutput *, uint64_t byte);
FILE *tool_stream(ToolOutput *);
int tool_finish(ToolOutput *, int status);
int document_module(Module *);
int document_section(Module *, char *relative, ToolOutput *);
int project_docs(Context *, char *root, char *locks);
int discovery_tool(Context *, int argc, char **argv);
int explore_tool(Context *, int argc, char **argv);
const char *index_name(Node *);
void index_fields(FILE *, Context *, Node *, const char *target);
unsigned index_capabilities(Node *);
extern const char *const capabilities[];
extern const char executor_json[];
typedef void (*IndexRef)(void *, Node *);
void index_references(Module *, IndexRef, void *);
void error_names(FILE *, Type *, bool json);
void effect_names_list(FILE *, unsigned mask, bool json);
bool check_lock(Context *, const char *path, const char *target);
int write_lock(Context *, const char *path, const char *target);
bool write_lock_fd(Context *, int fd, const char *target);
struct stat;
typedef struct SourcePlan SourcePlan;
int project_format(Context *, char *root, char *locks);
int check_file_format(Context *, const char *path);
SourcePlan *source_plan(Context *, const char *command);
bool retain_source(SourcePlan *, Source *);
unsigned source_count(SourcePlan *);
int format_index(SourcePlan *, unsigned);
bool plan_current(SourcePlan *);
Source *read_regular_source(Context *, int dir, const char *name, const char *path,
                            const struct stat *inventory);
bool project_inventory_current(const char *root, int tests, unsigned count);
bool project_file_current(const char *, const struct stat *);
typedef struct LockPlan LockPlan;
int project_checks(Context *, char *root, char *locks);
int check_project_root(Context *, Options *, int tests, const struct stat *inventory);
int project_entry(Context *, Context *inputs, Options *, char *root, const char *locks);
bool project_rejection_current(Context *, const Options *);
int project_replay(Context *, const Options *, unsigned *checked);
int project_locks(Context *, char *root, char *destination, bool verify, bool entry);
bool project_shadow(Context *, const char *root, const char *parent, const char *leaf);
LockPlan *lock_plan(Context *, char *root, char *destination, bool verify, int tests, unsigned count, bool entry);
bool register_lock(LockPlan *, unsigned index, char *path, const struct stat *);
int lock_step(LockPlan *, unsigned index, unsigned step);
int finish_locks(LockPlan *, int status);
typedef struct ProofInputs ProofInputs;
int project_freeze(const Options *, ProofInputs **snapshot, unsigned *failed);
int freeze_proofs(Context *, const RequiredProofs *, ProofInputs **, unsigned *);
bool proofs_current(const ProofInputs *, const RequiredProofs *);
bool sources_current(Context *, const Options *);
bool sources_match(Context *, const Options *, const Source *disk_entry);
bool add_requirement(Context *, RequiredProofs *, const char *function, const char *artifact);
Program *compile_verified_update(Context *, Options *, bool *same_interface);
bool source_current(const Source *);
int replay_frozen(Context *, const RequiredProofs *, const ProofInputs *, unsigned *);
int replay_required(Context *, const RequiredProofs *, unsigned *checked);
bool certificate_rule(const char *);
typedef struct {
    uint64_t total, checked, unsupported, rejected, failed;
} CoverageTotals;
int write_coverage(FILE *, Module *, CoverageTotals *);
int project_coverage(Context *, char *root, char *locks);
int certificate_coverage(Context *);
int certificate(Context *, const char *, const char *, bool, bool, const char *);
typedef struct FuzzPlan FuzzPlan;
FuzzPlan *fuzz_plan(Context *, Options *, bool replay, int argc, char **argv);
int fuzz_command(Context *, const Options *, const FuzzPlan *);
int project_new_parent(const Options *, const char **leaf);
int bench_tool(Context *, int argc, char **argv);
int rebuild_tool(Context *, bool sanitize);
typedef enum { PACKAGE_TAR, PACKAGE_GZIP, PACKAGE_VERIFY } PackageMode;
FILE *package_input(const char *, struct stat *);
int dist_tool(Context *, bool);
int package_tool(Context *, PackageMode);
int manifest_tool(Context *, bool check);
enum { ACCEPT_ALL = 4 };
int acceptance(Context *, int stage, bool lint);
int project_tests(Context *, char *root, const char *locks, int stage, char *task, char *script);
#endif
