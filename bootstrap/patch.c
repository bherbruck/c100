#define _XOPEN_SOURCE 700
#include "patch.h"
#include <dlfcn.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

/* A generation owns its table and the IR used to resolve trap locations.
 * Each shared object has at most one reference from each generation keeping
 * any of its slots alive. Objects never retain older generations. */
enum { MAX_IMAGES = 32 };
typedef struct {
    void *handle;
    NativeEntry **binding;
    unsigned references;
} Image;

struct NativePatch {
    Program *program;
    NativeEntry *entries;
    unsigned char *owner;
    Image *images[MAX_IMAGES];
    unsigned count, emitted, compacted;
};

static void release(Image *image) {
    if (--image->references) return;
    dlclose(image->handle);
    free(image);
}

void patch_discard(NativePatch *patch) {
    if (!patch) return;
    for (unsigned i=0; i<patch->count; ++i) release(patch->images[i]);
}

unsigned patch_compacted(NativePatch *patch) { return patch ? patch->compacted : 0; }
unsigned patch_images(NativePatch *patch) { return patch ? patch->count : 0; }
unsigned patch_emitted(NativePatch *patch) { return patch ? patch->emitted : 0; }

static Image *load(Context *ctx, Program *p, Options opts, const bool *selected) {
    char tmp[] = "/tmp/c100-live-XXXXXX";
    if (!mkdtemp(tmp)) return NULL;
    char path[128];
    snprintf(path,sizeof(path),"%s/image.so",tmp);
    opts.output = path;
    void *handle = NULL;
    if (!native_selected(ctx,p,&opts,selected)) {
        handle = dlopen(path,RTLD_NOW|RTLD_LOCAL);
        if (!handle) fprintf(stderr,"c100: %s\n",dlerror());
    }
    unlink(path);
    rmdir(tmp);
    if (!handle) return NULL;
    Image *image = calloc(1,sizeof *image);
    if (!image) { dlclose(handle); return NULL; }
    image->handle = handle;
    image->references = 1;
    if (selected) {
        image->binding = dlsym(handle,"c100_live_slots");
        if (!image->binding) {
            release(image);
            return NULL;
        }
    }
    return image;
}

/* Match the complete inputs consumed by the live emitter.
 * Call sites refer to stable slot IDs, never the body of an inlined callee.
 * Byte offsets are resolved from the active generation on trap. */
static bool same_code(Function *a, Function *b) {
    if (a->id != b->id || a->decl->kind != b->decl->kind ||
        ((a->decl->flags ^ b->decl->flags) & F_ASYNC) || a->slots != b->slots ||
        a->input != b->input || a->result != b->result || a->count != b->count)
        return false;
    for (unsigned i=0; i<a->count; ++i) {
        Ins *x=&a->code[i], *y=&b->code[i];
        if (x->op != y->op || x->dst != y->dst || x->a != y->a ||
            x->b != y->b || x->imm != y->imm) return false;
    }
    return true;
}

NativePatch *patch_prepare(Context *ctx, Program *p, Options opts, NativePatch *old) {
    NativePatch *patch = arena_alloc(ctx,sizeof *patch);
    patch->program = p;
    size_t n = (size_t)p->count + 1;
    patch->entries = arena_alloc(ctx,n * sizeof(*patch->entries));
    patch->owner = arena_alloc(ctx,n * sizeof(*patch->owner));
    bool *selected = arena_alloc(ctx,n * sizeof(*selected));
    bool needed[MAX_IMAGES] = {false};
    uint64_t cost[MAX_IMAGES] = {0};
    unsigned kept = 0;
    /* Each coroutine slot owns its constructor and private poll body
     * together. The live loop pins the table until the root drains. */
    if (old && old->program->tasks != p->tasks) old = NULL;
    if (old && p->count < old->program->count) return NULL;
    for (Function *f=p->first; f; f=f->next) {
        unsigned id = f->id;
        if (!old || id>old->program->count || !same_code(f,old->program->first->table[id])) {
            selected[id] = true;
            ++patch->emitted;
        } else {
            unsigned index = old->owner[id];
            if (!needed[index]) ++kept;
            needed[index] = true;
            cost[index] += f->count;
        }
    }
    /* If every previous image still owns code, free two slots by folding
     * their surviving functions into this patch. Pick the two with the
     * least IR. Even for a large initial program a small edit need not
     * compile the entire table. Retained entries still call through the
     * common slot table, which changes only on successful publication. */
    if (kept == MAX_IMAGES && patch->emitted) {
        unsigned first = cost[0] <= cost[1] ? 0 : 1;
        unsigned second = 1 - first;
        for (unsigned j=2; j<MAX_IMAGES; ++j) {
            if (cost[j] < cost[first]) {
                second = first;
                first = j;
            } else if (cost[j] < cost[second]) second = j;
        }
        needed[first] = needed[second] = false;
        for (unsigned i=1; i<=old->program->count; ++i)
            if (!selected[i] && !needed[old->owner[i]]) {
                selected[i] = true;
                ++patch->emitted;
                ++patch->compacted;
            }
    }
    if (patch->emitted) {
        Image *image = load(ctx,p,opts,selected);
        if (!image) return NULL;
        patch->images[patch->count++] = image;
        for (unsigned i=1; i<=p->count; ++i) if (selected[i]) {
            char name[32];
            snprintf(name,sizeof(name),"f%u",i);
            void *symbol = dlsym(image->handle,name);
            if (!symbol) {
                patch_discard(patch);
                return NULL;
            }
            memcpy(&patch->entries[i],&symbol,sizeof(patch->entries[i]));
            /* Selected slots belong to the new image, index zero. */
        }
    }
    if (old) {
        unsigned char remap[MAX_IMAGES] = {0};
        for (unsigned j=0; j<old->count; ++j) if (needed[j]) {
            remap[j] = (unsigned char)patch->count;
            patch->images[patch->count++] = old->images[j];
            ++old->images[j]->references;
        }
        for (unsigned i=1; i<=p->count; ++i) if (!selected[i]) {
            patch->entries[i] = old->entries[i];
            patch->owner[i] = remap[old->owner[i]];
        }
    }
    return patch;
}

/* No operation from here to the snapshot switch can fail. The live loop is
 * serialized and refuses publication while a suspended root pins its code. */
void patch_activate(NativePatch *patch) {
    if (!patch) return;
    for (unsigned i=0; i<patch->count; ++i) {
        Image *image = patch->images[i];
        if (image->binding) *image->binding = patch->entries;
    }
}

NativeEntry patch_entry(NativePatch *patch, unsigned id) {
    return patch && id && id <= patch->program->count ? patch->entries[id] : NULL;
}

/* Both ordinary calls and suspended polls use (slot, instruction)
 * coordinates. The trap may come from a nested callee in any retained
 * image. Locationless scheduler failures still use the sentinel (0,0). */
Outcome patch_resolve(NativePatch *patch, Outcome out) {
    if (!patch || out.trap<=0) return out;
    if (patch->program->tasks && out.trap==EXECUTOR && !out.span.start && !out.span.end) return out;
    size_t id=out.span.start, pc=out.span.end;
    Function *f=id && id<=patch->program->count ? patch->program->first->table[id] : NULL;
    if (!f || pc>f->count) out.trap=-1;
    else out.span=pc ? instruction_span(f,&f->code[pc-1]) : f->origin;
    return out;
}

Outcome patch_call(NativePatch *patch, unsigned id, uint64_t *input) {
    NativeEntry entry = patch_entry(patch,id);
    if (!entry) return (Outcome){.trap=-1};
    Machine *m = calloc(1,sizeof *m);
    if (!m) return (Outcome){.trap=-1};
    m->fuel = 10000000;
    uint64_t value = 0;
    if (!setjmp(m->unwind)) entry(m,&value,input);
    Outcome out = {.trap=m->trap,.value=m->trap?0:value,.span={NULL,m->start,m->end}};
    rt_clear(m);
    free(m);
    return patch_resolve(patch,out);
}
