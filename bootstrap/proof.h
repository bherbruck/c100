#ifndef C100_PROOF_H
#define C100_PROOF_H
#include "syntax.h"

/* Call after semantic analysis, before executing or publishing any code.
 * A NULL report enforces mandatory obligations silently. With json=true
 * print_diagnostics will include the proof report in its envelope. */
/* previous must be an accepted, interface-compatible in-memory snapshot. */
void verify(Context *c, Context *previous, bool strict, long timeout_ms, FILE *report, bool json);
int exhaustive(Context *ctx, Node *fn, bool strict, long timeout_ms, bool json);
int fuzz_command(Context *c, int argc, char **argv);
#endif
