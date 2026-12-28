#ifndef C100_SESSION_H
#define C100_SESSION_H
#include "driver.h"

typedef bool (*SessionRequest)(void *data, char *line, FILE *out);
int session_listen(const char *name);
int session_loop(int fd, SessionRequest request, void *data);
int session_client(const char *name, int argc, char **argv);
int serve(Options *, const char *name);
#endif
