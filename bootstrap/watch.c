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
    const char *name, *dir;
    struct Interest *next;
} Interest;
typedef struct Anchor {
    const char *dir;
    dev_t device;
    ino_t inode;
    struct Anchor *next;
} Anchor;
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
    Anchor *anchors;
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

/* True only when the immediate parent is subscribed. */
static bool directory(Watch *w, const char *path) {
    bool direct=true;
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
                if (!d) { w->failed=true; return false; }
                *d = (Directory){wd,true,w->dirs};
                w->dirs = d;
            }
            d->used = true;
            size_t n=strlen(dir);
            while (n>1 && dir[n-1]=='/') file[--n]=0;
            for (Interest *it=w->files; it; it=it->next)
                if (wd==it->directory && !strcmp(name,it->name) && !strcmp(dir,it->dir)) return direct;
            Interest *it = arena_alloc(&w->pool,sizeof *it);
            *it = (Interest){wd,name,dir,w->files};
            w->files = it;
            return direct;
        }
        if ((errno!=ENOENT && errno!=ENOTDIR) || !slash || !*file) {
            perror("c100: watch");
            w->failed=true;
            return false;
        }
        direct=false;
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
    bool direct=directory(w,path);
    struct stat st;
    if (lstat(path,&st) || !S_ISDIR(st.st_mode)) return;
    const char *leaf=strrchr(path,'/');
    leaf=leaf ? leaf+1 : path;
    if (direct && *leaf && strcmp(leaf,".") && strcmp(leaf,"..")) {
        Anchor *a=arena_alloc(&w->pool,sizeof *a);
        *a=(Anchor){arena_str(&w->pool,path),st.st_dev,st.st_ino,w->anchors};
        w->anchors=a;
    }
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

/* A rename can deliver MOVED_TO to the parent, let the client rearm,
 * then deliver MOVE_SELF to the newly selected directory. Ignore that
 * trailing event only if every spelling is independently watched in
 * its parent and still names the inode observed before the read. */
static bool anchored(Watch *w, int wd) {
    bool found=false;
    for (Interest *it=w->files; it; it=it->next) {
        if (wd!=it->directory) continue;
        Anchor *a=w->anchors;
        while (a && strcmp(a->dir,it->dir)) a=a->next;
        struct stat st;
        if (!a || lstat(a->dir,&st) || !S_ISDIR(st.st_mode) ||
            st.st_dev!=a->device || st.st_ino!=a->inode) return false;
        found=true;
    }
    return found;
}

static bool changed(Watch *w, const struct inotify_event *event) {
    if (event->mask & IN_Q_OVERFLOW) return true;
    if (event->mask==IN_MOVE_SELF && anchored(w,event->wd)) return false;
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
            w->anchors = NULL;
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
