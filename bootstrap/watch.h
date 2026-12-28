#ifndef C100_WATCH_H
#define C100_WATCH_H
#include "syntax.h"

typedef struct Watch Watch;
Watch *watch_open(void);
void watch_file(Watch *, const char *path);
void watch_child(Watch *, const char *dir, const char *name);
int watch_arm(Watch *); /* retire old interests and return the pollable descriptor */
int watch_receive(Watch *); /* -1 read failure, 0 unrelated, 1 changed */
bool watch_wait(Watch *);
void watch_close(Watch *);
#endif
