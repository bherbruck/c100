/* Optional trusted helper for c100_net_resolve. One invocation per lookup. */
#define _POSIX_C_SOURCE 200809L
#include "network.h"
#include <arpa/inet.h>
#include <netdb.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc!=3 || (strcmp(argv[1],"4") && strcmp(argv[1],"6"))) return 2;
    struct addrinfo hints={0}, *list=NULL;
    hints.ai_family=argv[1][0]=='4' ? AF_INET : AF_INET6;
    hints.ai_socktype=SOCK_STREAM;
    const char *name=argv[2];
    if (!strcmp(name,"localhost")) {
        /* The reserved loopback spelling cannot invoke an external lookup. */
        name=hints.ai_family==AF_INET ? "127.0.0.1" : "::1";
        hints.ai_flags=AI_NUMERICHOST;
    }
    int err=getaddrinfo(name,NULL,&hints,&list);
    if (err) return err==EAI_NONAME ? 3 : err==EAI_AGAIN ? 4 : 2;
    char answers[C100_NET_ANSWERS][INET6_ADDRSTRLEN];
    size_t used=0;
    for (const struct addrinfo *p=list; p; p=p->ai_next) {
        char text[INET6_ADDRSTRLEN];
        if (p->ai_family!=hints.ai_family) continue;
        const void *ip=p->ai_family==AF_INET ?
            (const void *)&((struct sockaddr_in *)p->ai_addr)->sin_addr :
            (const void *)&((struct sockaddr_in6 *)p->ai_addr)->sin6_addr;
        if (!inet_ntop(p->ai_family,ip,text,sizeof text)) { err=2; break; }
        size_t i=0;
        while (i<used && strcmp(text,answers[i])) ++i;
        if (i<used) continue;
        if (used==C100_NET_ANSWERS) { err=5; break; }
        memcpy(answers[used++],text,strlen(text)+1);
    }
    freeaddrinfo(list);
    if (err) return err;
    if (!used) return 3;
    if (puts("C100-DNS-1")<0) return 2;
    for (size_t i=0; i<used; ++i) if (puts(answers[i])<0) return 2;
    return fflush(stdout) ? 2 : 0;
}
