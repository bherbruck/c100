#ifndef C100_PATCH_H
#define C100_PATCH_H
#include "driver.h"

typedef struct NativePatch NativePatch;
typedef void (*NativeEntry)(Machine *, uint64_t *, uint64_t *);

/* The caller validates generation compatibility before prepare, and ensures
 * no live invocation can overlap activate or discard. A failed prepare leaves
 * all previous entry points and their dispatch tables untouched. */
NativePatch *patch_prepare(Context *, Program *, Options, NativePatch *previous);
void patch_activate(NativePatch *);
void patch_discard(NativePatch *);
unsigned patch_emitted(NativePatch *);
unsigned patch_compacted(NativePatch *);
unsigned patch_images(NativePatch *);
NativeEntry patch_entry(NativePatch *, unsigned slot);
Outcome patch_resolve(NativePatch *, Outcome);
Outcome patch_call(NativePatch *, unsigned slot, uint64_t *input);

/* Internal shared-image backend. A NULL selection requests ordinary output. */
int native_selected(Context *, Program *, Options *, const bool *selected);
void emit_selected(Program *, FILE *, const bool *selected);
#endif
