/* Trusted host for compiler/build.c100. Stage numbers select fixed artifacts.
 * No project strings become shell commands or arbitrary output paths. */
#define _XOPEN_SOURCE 700
#include "../runtime/host.h"
#include <errno.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static char *paths[4];
static char names[3][128];
static int ready[4], verified;

void c100_host_init(int argc, char **argv) {
    if (argc!=3 || strlen(argv[2])>90 ||
        setenv("LC_ALL","C",1) || setenv("TZ","UTC",1) || setenv("SOURCE_DATE_EPOCH","0",1))
        exit(2);
    paths[0] = argv[1];
    ready[0] = 1;
    for (int i=1; i<=3; ++i) {
        paths[i] = names[i-1];
        snprintf(paths[i],128,"%s/stage%d",argv[2],i);
    }
}

int io_build_stage(int from, int to) {
    if (from<0 || from>=3 || to!=from+1 || !ready[from] || ready[to]) return 2;
    char *cmd[] = {paths[from],"build","compiler/seed.c100","-o",paths[to],
                   "--opt","2","--host","bootstrap/host.c",NULL};
    pid_t pid;
    int err = posix_spawn(&pid,cmd[0],NULL,NULL,cmd,environ);
    if (err) { fprintf(stderr,"c100: launch stage %d: %s\n",from,strerror(err)); return 2; }
    int status;
    while (waitpid(pid,&status,0)<0) if (errno!=EINTR) return 2;
    if (!WIFEXITED(status) || WEXITSTATUS(status))
        return WIFEXITED(status) && WEXITSTATUS(status)==1 ? 1 : 2;
    struct stat st;
    if (lstat(paths[to],&st) || !S_ISREG(st.st_mode) || !st.st_size || access(paths[to],X_OK))
        return 2;
    ready[to] = 1;
    printf("Built stage %d using stage %d\n",to,from);
    return 0;
}

int io_compare_stages(int a, int b) {
    if (a!=2 || b!=3 || !ready[a] || !ready[b]) return 2;
    FILE *left = fopen(paths[a],"rb");
    if (!left) return 2;
    FILE *right = fopen(paths[b],"rb");
    if (!right) { fclose(left); return 2; }
    unsigned char x[16384], y[16384];
    int equal = 0;
    for (;;) {
        size_t n = fread(x,1,sizeof x,left), m = fread(y,1,sizeof y,right);
        if (ferror(left) || ferror(right) || n!=m || memcmp(x,y,n)) break;
        if (!n) { equal = feof(left) && feof(right); break; }
    }
    if (fclose(left)) equal = 0;
    if (fclose(right)) equal = 0;
    if (!equal) { fputs("c100: bootstrap fixed point failed\n",stderr); return 2; }
    puts("Stage 2 and stage 3 executables match");
    verified = 1;
    return 0;
}

int io_publish_stage(int i) {
    if (!verified || i<1 || i>3 || !ready[i]) return 2;
    char out[32];
    snprintf(out,sizeof out,"build/stage%d",i);
    if (rename(paths[i],out)) { perror("c100: publish stage"); return 2; }
    ready[i] = 0;
    return 0;
}
