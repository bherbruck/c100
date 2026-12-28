#ifndef C100_TCP_H
#define C100_TCP_H

/* Linux only. The launcher supplies an existing connection. This adapter
 * cannot open a socket, establish a connection or send application data. */
#include <fcntl.h>
#include <limits.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

static int tcp_input_fd(const char *text) {
    if (!text || *text<'1' || *text>'9') return -1;
    int source=0;
    for (const char *p=text; *p; ++p) {
        if (*p<'0' || *p>'9' || source>(INT_MAX-(*p-'0'))/10) return -1;
        source=source*10+(*p-'0');
    }
    if (source<3) return -1;

    /* Validate and use the same private descriptor. Do not change the
     * caller's status flags or socket options, shared across dup(). */
    int fd=fcntl(source,F_DUPFD_CLOEXEC,3);
    if (fd<0) return -1;
    struct sockaddr_storage peer;
    socklen_t size=sizeof peer;
    int value;
    socklen_t n=sizeof value;
    if (getsockopt(fd,SOL_SOCKET,SO_TYPE,&value,&n) || n!=sizeof value || value!=SOCK_STREAM ||
        getsockopt(fd,SOL_SOCKET,SO_PROTOCOL,&value,&n) || n!=sizeof value || value!=IPPROTO_TCP ||
        /* poll must report a single available byte without waiting for more. */
        getsockopt(fd,SOL_SOCKET,SO_RCVLOWAT,&value,&n) || n!=sizeof value || value!=1 ||
        getpeername(fd,(struct sockaddr *)&peer,&size) ||
        (peer.ss_family!=AF_INET && peer.ss_family!=AF_INET6)) {
        close(fd);
        return -1;
    }
    return fd;
}

static ssize_t tcp_input_byte(int fd, unsigned char *byte) {
    /* A readiness indication may be stale by the time a task runs. */
    return recv(fd,byte,1,MSG_DONTWAIT);
}
#endif
