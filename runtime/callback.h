#ifndef C100_CALLBACK_H
#define C100_CALLBACK_H
/* Explicit Linux x86-64 C100 callback adapter. Link into the trusted caller
 * with -pthread -ldl. See docs/c-api.md for ownership and synchronization. */
#include <stdint.h>

typedef struct C100Callback C100Callback;
enum {
    C100_CB_NO_MEMORY = -2,
    C100_CB_INVALID = -5,
    C100_CB_CLOSED = -6,
    C100_CB_STALE = -7,
    C100_CB_BUSY = -8,
    C100_CB_IMAGE = -9,
    C100_CB_SIGNATURE = -10,
    C100_CB_LIMIT = -11,
    C100_CB_RECURSIVE = -12
};

/* A successful generated registration owns one reference, generation 1.
 * Take a reference before sharing an independent copy. A successful release
 * consumes exactly one reference. Last release drains and destroys the handle.
 * Keep a reference alive through every operation, including a control call. */
int c100cb_retain(C100Callback *);
int c100cb_release(C100Callback *);
uint64_t c100cb_generation(C100Callback *); /* 0 if closed or NULL */

/* Only trusted C100 libraries at absolute paths. A successful replacement
 * increments the generation and drains the prior image. Successful unregister
 * permanently closes admission, drains and unloads, keeping the references. */
int c100cb_replace(C100Callback *, uint64_t expected, const char *path);
int c100cb_unregister(C100Callback *, uint64_t expected);

/* Private interface between the generated typed thunks and this adapter.
 * Neither the address nor a call pin is a callback handle. */
typedef struct {
    C100Callback *owner;
    void *address;
    unsigned slot;
    int cancellation;
} C100CallbackCall;
typedef char C100CallbackPointerSize[sizeof(void *) == sizeof(void (*)(void)) ? 1 : -1];
int c100cb_open(const char *path, const char *symbol, C100Callback **);
int c100cb_enter(C100Callback *, const char *symbol, C100CallbackCall *);
int c100cb_enter_at(C100Callback *, uint64_t expected, const char *symbol, C100CallbackCall *);
int c100cb_borrow(C100CallbackCall *);
void c100cb_leave(C100CallbackCall *);
#endif
