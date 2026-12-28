#ifndef C100_SESSION_H
#define C100_SESSION_H
#include "driver.h"

enum { SESSION_REPLY = 1024 * 1024 };
typedef struct {
    int files, completion;
    bool (*advance)(void *data, bool changed, bool completed);
} SessionEvents;

typedef bool (*SessionRequest)(void *data, char *line, FILE *out);
int session_listen(const char *name);
int session_loop(int fd, SessionRequest request, void *data, const SessionEvents *);
int session_client(const char *name, int argc, char **argv);
int serve(Options *, const char *name, bool automatic);
#endif
