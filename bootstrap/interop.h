#ifndef C100_INTEROP_H
#define C100_INTEROP_H
#include "driver.h"

enum { C_API_EXPORTS = 64 };
typedef struct {
    const char *names[C_API_EXPORTS];
    unsigned count;
} CExports;

int c_api(Context *, Program *, const Options *, const CExports *);
#endif
