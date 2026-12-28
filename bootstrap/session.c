#define _GNU_SOURCE
#include "session.h"
#include <errno.h>
#include <poll.h>
#include <stdlib.h>
#include <time.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

/* One atomic command packet per connection, one JSON reply in one or
 * more packets. Linux abstract sockets disappear when the process exits.
 * Both ends verify credentials before exchanging any program data. */
enum { LIMIT = 16384, PEERS = 32, REPLY = SESSION_REPLY, IO_MS = 2000,
       CLIENT_MS = 120000 };

static int64_t now_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC,&now)) return -1;
    return (int64_t)now.tv_sec*1000 + now.tv_nsec/1000000;
}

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
    int fd = socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|(server ? SOCK_NONBLOCK : 0),0);
    struct sockaddr *a = (struct sockaddr *)&addr;
    struct timeval timeout = {.tv_sec=IO_MS/1000};
    if (fd<0 || (server ? (bind(fd,a,size) || listen(fd,PEERS)) :
        (setsockopt(fd,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof timeout) || connect(fd,a,size)))) {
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

typedef struct {
    int64_t deadline;
    char *reply;
    size_t size, sent;
} Peer;

/* The callback runs to completion before dispatching any other request.
 * Retain only bytes for a slow reader, never a pointer into an active or
 * retired snapshot. A failed write cannot retract a completed command. */
static bool dispatch(int fd, Peer *peer, SessionRequest request, void *data, bool *running) {
    char line[LIMIT+1];
    ssize_t n = recv(fd,line,LIMIT,MSG_TRUNC);
    if (n<0 && (errno==EINTR || errno==EAGAIN)) return true;
    if (n<=0 || n>LIMIT || memchr(line,0,n) || memchr(line,'\n',n) || memchr(line,'\r',n))
        return false;
    line[n]=0;
    peer->reply=malloc(REPLY+1);
    if (!peer->reply) return false;
    FILE *out=fmemopen(peer->reply,REPLY+1,"w");
    if (!out) return false;
    *running=request(data,line,out);
    long len=fflush(out) || ferror(out) ? -1 : ftell(out);
    if (fclose(out) || len<=0 || len>REPLY || peer->reply[len-1]!='\n') return false;
    peer->size=(size_t)len;
    int64_t now=now_ms();
    if (now<0) return false;
    peer->deadline=now+IO_MS;
    return true;
}

/* True only when the socket needs another poll for write readiness. */
static bool pending(int fd, Peer *peer) {
    while (peer->sent<peer->size) {
        size_t n=peer->size-peer->sent;
        if (n>LIMIT) n=LIMIT;
        ssize_t sent=send(fd,peer->reply+peer->sent,n,MSG_NOSIGNAL);
        if (sent<0 && (errno==EAGAIN || errno==EINTR)) return true;
        if (sent!=(ssize_t)n) return false;
        peer->sent+=n;
    }
    return false;
}

int session_loop(int fd, SessionRequest request, void *data, const SessionEvents *watch) {
    struct pollfd sockets[PEERS+3];
    Peer peers[PEERS+1];
    size_t count=1;  /* slot zero is the listener */
    bool running=true;
    while (running || count>1) {
        int64_t now=now_ms();
        if (now<0) break;
        int timeout=-1;
        sockets[0]=(struct pollfd){running && count<=PEERS ? fd : -1,POLLIN,0};
        for (size_t i=1; i<count; ++i) {
            if (!running && !peers[i].reply) { timeout=0; break; }
            int64_t left=peers[i].deadline-now;
            if (left<=0) { timeout=0; break; }
            if (timeout<0 || left<timeout) timeout=(int)left;
        }
        size_t total=count;
        if (running && watch) {
            sockets[total++]=(struct pollfd){watch->files,POLLIN,0};
            sockets[total++]=(struct pollfd){watch->completion,POLLIN,0};
        }
        if (poll(sockets,total,timeout)<0) {
            if (errno==EINTR) continue;
            break;
        }
        now=now_ms();
        if (now<0) break;
        /* Preserve accept order among ready commands. Waiters without
         * a packet cannot delay later clients. After stop, finish only
         * already-dispatched replies, within their original deadlines. */
        size_t next=1;
        for (size_t i=1; i<count; ++i) {
            int client=sockets[i].fd;
            short events=sockets[i].revents;
            Peer *peer=&peers[i];
            bool keep=true;
            if (!peer->reply && !running) keep=false;
            else if (!peer->reply && (events&POLLIN))
                keep=dispatch(client,peer,request,data,&running);
            if (keep && peer->reply && (events&(POLLIN|POLLOUT)))
                keep=pending(client,peer);
            if (!keep || (events&(POLLHUP|POLLERR|POLLNVAL)) || now>=peer->deadline) {
                close(client);
                free(peer->reply);
            } else {
                sockets[next]=(struct pollfd){client,peer->reply ? POLLOUT : POLLIN,0};
                peers[next++]=*peer;
            }
        }
        /* Dispatch ready clients first. Advancing after a drain also
         * releases a queued edit when there is no more file activity. */
        if (running && watch) {
            short files=sockets[count].revents, done=sockets[count+1].revents;
            if (((files|done)&(POLLERR|POLLHUP|POLLNVAL)) ||
                !watch->advance(data,files&POLLIN,done&POLLIN)) {
                count=next;
                errno=EIO;
                break;
            }
        }
        count=next;
        if (running && (sockets[0].revents&(POLLERR|POLLHUP|POLLNVAL))) {
            errno=EIO;
            break;
        }
        if (running && (sockets[0].revents&POLLIN)) {
            int client=accept4(fd,NULL,NULL,SOCK_CLOEXEC|SOCK_NONBLOCK);
            if (client<0) {
                if (errno==EINTR || errno==EAGAIN || errno==ECONNABORTED) continue;
                break;
            }
            if (!same_user(client)) { close(client); continue; }
            now=now_ms();
            if (now<0) { close(client); break; }
            sockets[count]=(struct pollfd){client,POLLIN,0};
            peers[count++]=(Peer){.deadline=now+IO_MS};
        }
    }
    if (running || count>1) {
        perror("c100: session");
        for (size_t i=1; i<count; ++i) {
            close(sockets[i].fd);
            free(peers[i].reply);
        }
        return 2;
    }
    return 0;
}

/* Wait longer for execution than for idle connections. A peer sending a
 * trickle of packets must not indefinitely extend this deadline. Publish
 * to stdout only after the complete, bounded line has arrived. */
static int receive_reply(int fd) {
    int64_t start=now_ms();
    if (start<0) return 2;
    char *reply=malloc(REPLY);
    if (!reply) return 2;
    size_t size=0;
    int rc=2;
    while (size<REPLY) {
        int64_t now=now_ms();
        if (now<0 || now-start>=CLIENT_MS) break;
        struct pollfd in={fd,POLLIN,0};
        int ready=poll(&in,1,CLIENT_MS-(int)(now-start));
        if (ready<0 && errno==EINTR) continue;
        if (ready<=0 || !(in.revents&POLLIN)) break;
        size_t room=REPLY-size;
        if (room>LIMIT) room=LIMIT;
        char *p=reply+size;
        ssize_t n=recv(fd,p,room,MSG_TRUNC|MSG_DONTWAIT);
        if (n<0 && (errno==EINTR || errno==EAGAIN)) continue;
        if (n<=0 || (size_t)n>room || memchr(p,0,n) || memchr(p,'\r',n) || memchr(p,'\n',n-1)) break;
        size+=(size_t)n;
        if (p[n-1]=='\n') {
            if (fwrite(reply,1,size,stdout)==size && !fflush(stdout)) rc=0;
            break;
        }
    }
    free(reply);
    return rc;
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
    int rc=send(fd,line,used,MSG_NOSIGNAL)==(ssize_t)used ? receive_reply(fd) : 2;
    close(fd);
    if (rc) fputs("c100: incomplete session response\n",stderr);
    return rc;
}
