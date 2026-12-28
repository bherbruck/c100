#define _GNU_SOURCE
#include "session.h"
#include <errno.h>
#include <signal.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

/* One atomic command packet per connection, one JSON reply in one or
 * more packets. Linux abstract sockets disappear when the process exits.
 * Both ends verify credentials before exchanging any program data. */
enum { LIMIT = 16384 };
static bool same_user(int fd) {
    struct ucred peer;
    socklen_t size = sizeof peer;
    return !getsockopt(fd,SOL_SOCKET,SO_PEERCRED,&peer,&size) &&
        size==sizeof peer && peer.uid==geteuid();
}

static int endpoint(const char *name, bool server) {
    struct sockaddr_un addr = {.sun_family=AF_UNIX};
    if (!*name || strlen(name)>64 ||
        name[strspn(name,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")]) {
        fputs("c100: expected 1 to 64 letters, digits, dots, underscores or hyphens\n",stderr);
        return -1;
    }
    int n = snprintf(addr.sun_path+1,sizeof addr.sun_path-1,"c100.1.%lu.%s",
                     (unsigned long)geteuid(),name);
    if (n<0 || (size_t)n>=sizeof addr.sun_path-1) return -1;
    socklen_t size = offsetof(struct sockaddr_un,sun_path)+1+n;
    int fd = socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0);
    struct sockaddr *a = (struct sockaddr *)&addr;
    if (fd<0 || (server ? (bind(fd,a,size) || listen(fd,32)) : connect(fd,a,size))) {
        perror("c100: session");
        if (fd>=0) close(fd);
        return -1;
    }
    if (!server && !same_user(fd)) {
        fputs("c100: unexpected session owner\n",stderr);
        close(fd);
        return -1;
    }
    return fd;
}

int session_listen(const char *name) {
    return endpoint(name,true);
}

int session_loop(int fd, SessionRequest request, void *data) {
    if (signal(SIGPIPE,SIG_IGN)==SIG_ERR) return 2;
    bool running = true;
    while (running) {
        int client = accept4(fd,NULL,NULL,SOCK_CLOEXEC);
        if (client<0 && errno==EINTR) continue;
        if (client<0) { perror("c100: accept"); return 2; }
        struct timeval timeout = {.tv_sec=2};
        if (!same_user(client) ||
            setsockopt(client,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof timeout) ||
            setsockopt(client,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout)) {
            close(client);
            continue;
        }
        char line[LIMIT+1];
        ssize_t n = recv(client,line,LIMIT,MSG_TRUNC);
        if (n<=0 || n>LIMIT || memchr(line,0,n) || memchr(line,'\n',n) || memchr(line,'\r',n)) {
            close(client);
            continue;
        }
        line[n] = 0;
        FILE *out = fdopen(client,"w");
        if (!out) { close(client); continue; }
        running = request(data,line,out);
        fclose(out);
    }
    return 0;
}

int session_client(const char *name, int argc, char **argv) {
    char line[LIMIT+1];
    size_t used = 0;
    for (int i=0; i<argc; i++) {
        size_t len = strlen(argv[i]);
        if (!len || len+(i!=0)>LIMIT-used || strpbrk(argv[i]," \t\r\n")) {
            fputs("c100: invalid session command\n",stderr);
            return 2;
        }
        if (i) line[used++] = ' ';
        memcpy(line+used,argv[i],len);
        used += len;
    }
    int fd = endpoint(name,false);
    if (fd<0) return 2;
    int rc = 2;
    if (send(fd,line,used,MSG_NOSIGNAL)!=(ssize_t)used) goto done;
    for (;;) {
        ssize_t n = recv(fd,line,LIMIT,MSG_TRUNC);
        if (n<0 && errno==EINTR) continue;
        if (n<=0 || n>LIMIT || fwrite(line,1,n,stdout)!=(size_t)n) break;
        if (line[n-1]=='\n') { rc=fflush(stdout) ? 2 : 0; break; }
    }
done:
    close(fd);
    if (rc) fputs("c100: incomplete session response\n",stderr);
    return rc;
}
