/* Linker wrappers pause real generated thunks at a known position inside
 * their lifetime, and simulate publication racing the loader. */
#define _GNU_SOURCE
#define C100_CALLBACKS
#include "c100.h"
#include <assert.h>
#include <dirent.h>
#include <dlfcn.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <unistd.h>

static c100cb_type_plugin_transform callback;
static pthread_barrier_t barrier;
static __thread int pause_call;
static const char *candidate, *current, *swap_from;
static uint64_t requested;
static int writing_replacement;

static void meet(void) {
    int rc = pthread_barrier_wait(&barrier);
    assert(!rc || rc == PTHREAD_BARRIER_SERIAL_THREAD);
}

static int invoke(int x) {
    int32_t y = -1;
    assert(!callback.invoke(callback.context, x, &y));
    return y;
}

static void nested(void) {
    C100Callback *c = callback.context;
    int32_t y = 55;
    assert(callback.invoke(c, 1, &y) == C100_CB_RECURSIVE && y == 55);
    assert(c100cb_invoke_at_plugin_transform(c, 1, 1, &y) == C100_CB_RECURSIVE && y == 55);
    assert(c100cb_unregister(c, 1) == C100_CB_RECURSIVE);
    assert(c100cb_replace(c, 1, candidate) == C100_CB_RECURSIVE);
    assert(c100cb_retain(c) == C100_CB_RECURSIVE);
    assert(c100cb_release(c) == C100_CB_RECURSIVE);
}

static int admitted(int status) {
    if (!status && pause_call) {
        pause_call = 0;
        nested();
        meet();
        meet();
    }
    return status;
}

int __real_c100cb_enter(C100Callback *, const char *, C100CallbackCall *);
int __wrap_c100cb_enter(C100Callback *c, const char *name, C100CallbackCall *call) {
    return admitted(__real_c100cb_enter(c, name, call));
}

int __real_c100cb_enter_at(C100Callback *, uint64_t, const char *, C100CallbackCall *);
int __wrap_c100cb_enter_at(C100Callback *c, uint64_t expected, const char *name, C100CallbackCall *call) {
    return admitted(__real_c100cb_enter_at(c, expected, name, call));
}

void *__real_dlopen(const char *path, int mode);
void *__wrap_dlopen(const char *path, int mode) {
    void *image = __real_dlopen(path, mode);
    if (swap_from) {
        assert(image);
        nested();
        assert(!rename(swap_from, current));
        swap_from = NULL;
    }
    return image;
}

static void *held(void *arg) {
    pause_call = 1;
    assert(invoke(41) == *(int *)arg);
    assert(!c100cb_release(callback.context));
    return NULL;
}

static void *held_at(void *arg) {
    pause_call = 1;
    int32_t y = 0;
    assert(!c100cb_invoke_at_plugin_transform(callback.context, requested, 41, &y));
    assert(y == *(int *)arg);
    assert(!c100cb_release(callback.context));
    return NULL;
}

static void *writer(void *unused) {
    (void)unused;
    if (writing_replacement) assert(!c100cb_replace(callback.context, requested, current));
    else assert(!c100cb_unregister(callback.context, requested));
    assert(!c100cb_release(callback.context));
    return NULL;
}

static void drain(int replace, int old_result) {
    C100Callback *c = callback.context;
    writing_replacement = replace;
    requested = c100cb_generation(c);
    assert(requested);
    pthread_t a, b, checked;
    assert(!pthread_barrier_init(&barrier, NULL, 3));
    assert(!c100cb_retain(c));
    assert(!pthread_create(&a, NULL, held, &old_result));
    assert(!c100cb_retain(c));
    assert(!pthread_create(&checked, NULL, held_at, &old_result));
    meet(); /* Both call forms have pinned the old image before executing. */
    assert(!c100cb_retain(c));
    assert(!pthread_create(&b, NULL, writer, NULL));
    while (c100cb_generation(c) == requested) sched_yield();
    int32_t y = 127;
    if (replace) {
        assert(c100cb_generation(c) == requested + 1);
        assert(c100cb_invoke_at_plugin_transform(c, requested, 41, &y) == C100_CB_STALE && y == 127);
        assert(!c100cb_invoke_at_plugin_transform(c, requested + 1, 41, &y) && y == 84);
        assert(invoke(41) == 84);
        assert(c100cb_unregister(c, requested + 1) == C100_CB_BUSY);
        assert(c100cb_replace(c, requested + 1, candidate) == C100_CB_BUSY);
    } else {
        assert(!c100cb_generation(c));
        assert(c100cb_invoke_at_plugin_transform(c, requested, 41, &y) == C100_CB_CLOSED && y == 127);
        assert(callback.invoke(c, 1, &y) == C100_CB_CLOSED && y == 127);
        assert(c100cb_retain(c) == C100_CB_CLOSED);
    }
    meet(); /* Writer may now finish retiring the old image. */
    assert(!pthread_join(a, NULL));
    assert(!pthread_join(checked, NULL));
    assert(!pthread_join(b, NULL));
    assert(!pthread_barrier_destroy(&barrier));
}

static void borrowed(void) {
    c100cb_type_plugin_transform ref = c100cb_borrow_plugin_transform();
    int32_t y = 41;
    assert(!ref.context);
    assert(!ref.invoke(ref.context, 41, &y) && y == 42);
    assert(ref.invoke(ref.context, INT32_MAX, &y) == 1 && y == 42);
    assert(c100cb_retain(ref.context) == C100_CB_INVALID);
    assert(c100cb_invoke_at_plugin_transform(ref.context, 1, 41, &y) == C100_CB_INVALID && y == 42);
    c100cb_type_plugin_noop noargs = c100cb_borrow_plugin_noop();
    assert(!noargs.invoke(noargs.context));
}

static void records(const char *path, const char *incompatible) {
    c100cb_type_plugin_update ref;
    assert(!c100cb_register_plugin_update(path, &ref));
    c100_record_Sample a = {1.5, 42}, result = {2.5, 43};
    assert(c100cb_invoke_at_plugin_update(ref.context, 2, &a, 1, true, &result) == C100_CB_STALE);
    assert(a.field_value == 1.5 && result.field_value == 2.5);
    assert(c100cb_invoke_at_plugin_update(ref.context, 1, &a, 1, false, &result) == 3);
    assert(a.field_value == 1.5 && result.field_value == 2.5);
    assert(c100cb_invoke_at_plugin_update(ref.context, 1, &a, 1, true, &a) == C100_CALL_ALIAS);
    assert(ref.invoke(ref.context, &a, 1, false, &result) == 3);
    assert(a.field_value == 1.5 && result.field_value == 2.5);
    assert(ref.invoke(ref.context, &a, 1, true, &a) == C100_CALL_ALIAS);
    assert(!ref.invoke(ref.context, &a, 1, true, &result));
    assert(a.field_value == 3 && result.field_value == 3 && result.field_tag == 42);
    assert(c100cb_replace(ref.context, 1, incompatible) == C100_CB_SIGNATURE);
    int32_t y = 100;
    assert(callback.invoke(ref.context, 1, &y) == C100_CB_SIGNATURE && y == 100);
    assert(c100cb_invoke_at_plugin_transform(ref.context, 1, 1, &y) == C100_CB_SIGNATURE && y == 100);
    assert(!c100cb_release(ref.context)); /* Final reference also closes. */
}

static unsigned descriptors(void) {
    DIR *d = opendir("/proc/self/fd");
    assert(d);
    unsigned count = 0;
    while (readdir(d)) ++count;
    closedir(d);
    return count;
}

static void *reader(void *unused) {
    (void)unused;
    for (int i = 0; i < 2000; ++i) {
        int result = invoke(41);
        assert(result == 42 || result == 84);
        uint64_t generation = c100cb_generation(callback.context);
        int32_t y = -1;
        int status = c100cb_invoke_at_plugin_transform(callback.context, generation, 41, &y);
        if (status == C100_CB_STALE) assert(y == -1);
        else assert(!status && y == (generation % 2 ? 42 : 84));
        if (!(i % 25)) sched_yield();
    }
    assert(!c100cb_release(callback.context));
    return NULL;
}

static void stress(const char *first) {
    pthread_t readers[3];
    C100Callback *c = callback.context;
    for (unsigned i = 0; i < 3; ++i) {
        assert(!c100cb_retain(c));
        assert(!pthread_create(&readers[i], NULL, reader, NULL));
    }
    for (unsigned i = 0; i < 32; ++i) {
        uint64_t old = c100cb_generation(c);
        assert(!c100cb_replace(c, old, i % 2 ? current : first));
        assert(c100cb_generation(c) == old + 1);
        assert(invoke(41) == (i % 2 ? 84 : 42));
    }
    for (unsigned i = 0; i < 3; ++i) assert(!pthread_join(readers[i], NULL));
}

int main(int argc, char **argv) {
    alarm(60);
    assert(argc == 11);
    unsigned before = descriptors();
    const char *first = argv[1], *second = argv[2], *bad = argv[3];
    current = argv[4];
    candidate = argv[5];
    borrowed();
    assert(c100cb_register_plugin_transform("libc100.so", &callback) == C100_CB_INVALID);
    assert(c100cb_register_plugin_transform(first, NULL) == C100_CB_INVALID);
    assert(c100cb_register_plugin_transform(bad, &callback) == C100_CB_SIGNATURE);
    assert(c100cb_register_plugin_transform(argv[6], &callback) == C100_CB_SIGNATURE);
    assert(c100cb_register_plugin_transform(argv[7], &callback) == C100_CB_SIGNATURE);
    for (int i = 8; i < argc; ++i)
        assert(c100cb_register_plugin_transform(argv[i], &callback) == C100_CB_IMAGE);
    assert(!callback.invoke && !callback.context);
    assert(!c100cb_register_plugin_transform(current, &callback));
    C100Callback *c = callback.context;
    assert(c100cb_generation(c) == 1 && invoke(41) == 42);
    records(first, bad);
    assert(c100cb_replace(c, 0, second) == C100_CB_STALE);
    assert(c100cb_replace(c, 1, NULL) == C100_CB_INVALID);
    assert(c100cb_replace(c, 1, bad) == C100_CB_SIGNATURE);
    assert(c100cb_replace(c, 1, argv[8]) == C100_CB_IMAGE);
    int32_t y = 99;
    assert(callback.invoke(c, INT32_MAX, &y) == 1 && y == 99);
    assert(c100cb_invoke_at_plugin_transform(c, 0, 1, &y) == C100_CB_STALE && y == 99);
    assert(c100cb_invoke_at_plugin_transform(c, UINT64_MAX, 1, &y) == C100_CB_STALE && y == 99);
    assert(c100cb_invoke_at_plugin_transform(c, 1, INT32_MAX, &y) == 1 && y == 99);
    swap_from = candidate;
    assert(c100cb_replace(c, 1, current) == C100_CB_STALE);
    assert(!swap_from && c100cb_generation(c) == 1 && invoke(41) == 42);
    /* The same absolute pathname now identifies the second image. */
    drain(1, 42);
    assert(c100cb_unregister(c, 1) == C100_CB_STALE);
    assert(c100cb_replace(c, 1, first) == C100_CB_STALE);
    assert(invoke(41) == 84);
    stress(first);
    drain(0, 84);
    assert(c100cb_unregister(c, requested) == C100_CB_CLOSED);
    assert(c100cb_replace(c, requested, first) == C100_CB_CLOSED);
    assert(callback.invoke(c, 1, &y) == C100_CB_CLOSED && y == 99);
    assert(c100cb_invoke_at_plugin_transform(c, 1, 1, &y) == C100_CB_CLOSED && y == 99);
    assert(!c100cb_release(c));
    borrowed();
    assert(descriptors() == before);
    puts("C100 callback lifetime, stale rejection and replacement passed");
    return 0;
}
