#ifndef C100_IMPORTS_H
#define C100_IMPORTS_H
#include "driver.h"
bool validate_imports(Context *, const Options *);
bool emit_imports(Context *, FILE *, bool);
#endif
