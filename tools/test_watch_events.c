#define _XOPEN_SOURCE 700
#include "watch.h"
#include <assert.h>
#include <fcntl.h>
#include <poll.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

static int receive(Watch *w,int fd) {
    struct pollfd p={fd,POLLIN,0};
    assert(poll(&p,1,1000)==1 && p.revents==POLLIN);
    return watch_receive(w);
}

int main(void) {
    char tmp[]="/tmp/c100-watch-XXXXXX";
    assert(mkdtemp(tmp) && !chdir(tmp));
    assert(!mkdir("stage",0700));
    Watch *w=watch_open();
    assert(w);
    watch_child(w,"stage","main.c100.lock");
    watch_child(w,"pins","main.c100.lock");
    int fd=watch_arm(w);
    assert(fd>=0);

    /* 510 alternating file events plus MOVED_FROM and MOVED_TO occupy
     * one 16384-byte read. Linux queues MOVE_SELF on the same inode
     * separately. It must not run a second action after rearming. */
    for (int i=0;i<170;i++) {
        int f=open("other",O_WRONLY|O_CREAT|O_EXCL,0600);
        assert(f>=0 && !close(f) && !unlink("other"));
    }
    assert(!rename("stage","pins"));
    assert(receive(w,fd)==1);
    watch_child(w,"pins//","main.c100.lock");
    watch_file(w,"pins//main.c100.lock");
    assert(watch_arm(w)==fd);
    assert(receive(w,fd)==0);

    int f=open("pins/main.c100.lock",O_WRONLY|O_CREAT|O_EXCL,0600);
    assert(f>=0 && !close(f));
    assert(receive(w,fd)==1);
    watch_child(w,"pins","main.c100.lock");
    assert(watch_arm(w)==fd);
    assert(!rename("pins","away"));
    assert(receive(w,fd)==1);
    watch_file(w,"away/main.c100.lock");
    assert(watch_arm(w)==fd);
    assert(!rename("away","pins"));
    assert(receive(w,fd)==1);
    watch_close(w);
    assert(!unlink("pins/main.c100.lock") && !rmdir("pins"));
    assert(!chdir("/") && !rmdir(tmp));
    puts("Split inotify rename, rearming, file edit and real directory moves passed");
    return 0;
}
