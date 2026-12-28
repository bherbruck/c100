#define _XOPEN_SOURCE 700
#include "watch.h"
#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>

/* Editors commonly replace a file by renaming a temporary file over it.
 * Watch its containing directory and filter for the exact component. If
 * a directory is missing, watch the nearest ancestor for its creation. */
typedef struct Interest {
    int directory;
    const char *name;
    struct Interest *next;
} Interest;
typedef struct Directory {
    int wd;
    bool used;
    struct Directory *next;
} Directory;
struct Watch {
    Directory *dirs;
    int fd;
    Context pool;
    Interest *files;
    bool failed;
};

Watch *watch_open(void) {
    Watch *w = calloc(1,sizeof *w);
    if (!w) return NULL;
    w->fd = inotify_init1(IN_CLOEXEC);
    if (w->fd < 0) {
        perror("c100: inotify");
        free(w);
        return NULL;
    }
    return w;
}

static void directory(Watch *w, const char *path) {
    char *file = arena_str(&w->pool,path);
    for (;;) {
        char *slash = strrchr(file,'/');
        char *name = slash ? slash+1 : file;
        if (slash) *slash = 0;
        const char *dir = slash ? (*file ? file : "/") : ".";
        int wd = inotify_add_watch(w->fd,dir,IN_ONLYDIR | IN_CLOSE_WRITE |
            IN_MOVED_TO | IN_MOVED_FROM | IN_CREATE | IN_DELETE | IN_MOVE_SELF | IN_DELETE_SELF);
        if (wd >= 0) {
            Directory *d = w->dirs;
            while (d && d->wd!=wd) d = d->next;
            if (!d) {
                d = malloc(sizeof *d);
                if (!d) { w->failed=true; return; }
                *d = (Directory){wd,true,w->dirs};
                w->dirs = d;
            }
            d->used = true;
            for (Interest *it=w->files; it; it=it->next)
                if (wd==it->directory && !strcmp(name,it->name)) return;
            Interest *it = arena_alloc(&w->pool,sizeof *it);
            *it = (Interest){wd,name,w->files};
            w->files = it;
            return;
        }
        if ((errno!=ENOENT && errno!=ENOTDIR) || !slash || !*file) {
            perror("c100: watch");
            w->failed=true;
            return;
        }
    }
}

/* Pin the spelling of each project directory as well as the child.
 * A missing or unsafe final directory must remain replaceable without
 * following a symlink into an unrelated tree. */
void watch_child(Watch *w, const char *dir, const char *name) {
    if (!w || w->failed) return;
    size_t n=strlen(dir);
    char *path=arena_alloc(&w->pool,n+strlen(name)+2);
    strcpy(path,dir);
    while (n>1 && path[n-1]=='/') path[--n]=0;
    directory(w,path);
    struct stat st;
    if (lstat(path,&st) || !S_ISDIR(st.st_mode)) return;
    if (n && path[n-1]!='/') path[n++]='/';
    strcpy(path+n,name);
    directory(w,path);
}

void watch_file(Watch *w, const char *path) {
    if (!w || w->failed) return;
    directory(w,path);
    char real[PATH_MAX];
    if (realpath(path,real) && strcmp(real,path)) directory(w,real);
}

static bool changed(Watch *w, const struct inotify_event *event) {
    if (event->mask & IN_Q_OVERFLOW) return true;
    if (event->mask & (IN_MOVE_SELF | IN_DELETE_SELF | IN_IGNORED)) {
        for (Directory *d=w->dirs; d; d=d->next)
            if (d->wd==event->wd) return true;
        return false;
    }
    /* A new regular file can be empty until the writer closes it. */
    if ((event->mask & IN_CREATE) && !(event->mask & IN_ISDIR)) return false;
    for (Interest *it=w->files; it; it=it->next)
        if (it->directory == event->wd && event->len && !strcmp(event->name,it->name))
            return true;
    return false;
}

int watch_arm(Watch *w) {
    if (!w->files || w->failed) return -1;
    /* Keep the queue open across builds. Retire subscriptions absent from
     * this candidate only after all of its inputs have been registered. */
    for (Directory **slot=&w->dirs; *slot;) {
        Directory *d = *slot;
        if (d->used) {
            d->used = false;
            slot = &d->next;
        } else {
            *slot = d->next;
            inotify_rm_watch(w->fd,d->wd);
            free(d);
        }
    }
    return w->fd;
}

/* Read at most one buffer so unrelated writes cannot starve clients. */
int watch_receive(Watch *w) {
    union { struct inotify_event event; char bytes[16384]; } buffer;
    ssize_t n;
    do n=read(w->fd,buffer.bytes,sizeof buffer.bytes); while (n<0 && errno==EINTR);
    if (n<=0) { perror("c100: watch read"); return -1; }
    for (size_t pos=0; pos<(size_t)n;) {
        struct inotify_event *ev = (void *)(buffer.bytes+pos);
        if (changed(w,ev)) {
            context_free(&w->pool);
            w->files = NULL;
            return 1;
        }
        pos += sizeof *ev + ev->len;
    }
    return 0;
}

bool watch_wait(Watch *w) {
    if (fflush(stdout) || watch_arm(w)<0) return false;
    int change;
    do change=watch_receive(w); while (!change);
    return change>0;
}

void watch_close(Watch *w) {
    close(w->fd);
    while (w->dirs) {
        Directory *d = w->dirs;
        w->dirs = d->next;
        free(d);
    }
    context_free(&w->pool);
    free(w);
}
