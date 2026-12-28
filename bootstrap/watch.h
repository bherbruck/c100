#ifndef C100_WATCH_H
#define C100_WATCH_H
#include "syntax.h"

typedef struct Watch Watch;
Watch *watch_open(void);
void watch_file(Watch *, const char *path);
bool watch_wait(Watch *);
void watch_close(Watch *);
#endif
