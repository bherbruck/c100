#define _GNU_SOURCE
#include "tool.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* The installed C100 coordinator chooses roots and orders the three passes.
 * Keep only source snapshots and the fields needed by the C100 lock writer,
 * never a suite's worth of compiler trees or executable code. */
enum { FREEZE, WRITE, CHECK_SET, COMPLETE };
enum { BUCKETS=4096, PLAN_LIMIT=128*1024*1024, SET_LIMIT=256*1024*1024 };
enum { DIRECTORY=O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC };

typedef struct Input {
    Source source;
    struct Input *next;
} Input;

typedef struct {
    char *path, *name, *file;
    struct stat root, lock;
    Module *graph;
    bool created;
} Item;

struct LockPlan {
    Context pool;
    Input *inputs[BUCKETS];
    Item *items;
    char *project, *parent, *leaf;
    char stage[80];
    int tests, dir, base, error;
    unsigned count, registered, next, phase;
    size_t bytes;
    bool verify, entry;
};

static bool same(const struct stat *a, const struct stat *b) {
    return a->st_dev==b->st_dev && a->st_ino==b->st_ino;
}

static bool unchanged(const struct stat *a, const struct stat *b) {
    return S_ISREG(b->st_mode) && same(a,b) && a->st_size==b->st_size &&
           a->st_ctim.tv_sec==b->st_ctim.tv_sec && a->st_ctim.tv_nsec==b->st_ctim.tv_nsec;
}

static bool bound(LockPlan *p) {
    if (p->pool.arena_bytes<=PLAN_LIMIT) return true;
    fputs("c100 lock: project snapshot exceeds 128 MiB\n",stderr);
    return false;
}

LockPlan *lock_plan(Context *ctx, char *root, char *dest, bool verify, int tests, unsigned count, bool entry) {
    LockPlan *p=arena_alloc(ctx,sizeof *p);
    p->project=root;
    p->count=count;
    p->tests=tests;
    p->dir=-1;
    p->verify=verify;
    p->entry=entry;
    char *path=arena_str(ctx,dest);
    size_t n=strlen(path);
    while (n>1 && path[n-1]=='/') path[--n]=0;
    char *slash=strrchr(path,'/');
    p->leaf=slash ? slash+1 : path;
    if (!*p->leaf || !strcmp(p->leaf,".") || !strcmp(p->leaf,"..") || strlen(p->leaf)>NAME_MAX)
        return NULL;
    if (slash) *slash=0;
    p->parent=slash ? (*path ? path : "/") : ".";
    p->base=open(p->parent,DIRECTORY);
    if (p->base<0) return NULL;
    struct stat a,b;
    if (verify) {
        p->dir=openat(p->base,p->leaf,DIRECTORY);
        if (p->dir<0) goto bad;
    } else {
        if (!fstatat(p->base,p->leaf,&a,AT_SYMLINK_NOFOLLOW) || errno!=ENOENT) {
            fputs("c100 lock: output must be a new directory\n",stderr);
            goto bad;
        }
        if (!entry && (fstat(tests,&a) || fstat(p->base,&b) || same(&a,&b))) {
            fputs("c100 lock: choose a destination outside tests/\n",stderr);
            goto bad;
        }
    }
    p->items=arena_alloc(&p->pool,count*sizeof *p->items);
    return p;
bad:
    close(p->base);
    return NULL;
}

bool register_lock(LockPlan *p, unsigned i, char *path, const struct stat *st) {
    if (i!=p->registered || i>=p->count) return false;
    Item *item=&p->items[i];
    item->path=path;
    item->name=strrchr(path,'/')+1;
    if (strlen(item->name)>NAME_MAX-5) {
        fprintf(stderr,"c100 lock: filename too long for a lock: %s\n",path);
        return false;
    }
    item->root=*st;
    item->file=arena_alloc(&p->pool,strlen(item->name)+6);
    strcat(strcpy(item->file,item->name),".lock");
    ++p->registered;
    return true;
}

/* One path cannot contribute two different revisions to a set, even if
 * it changes back before publication. The hash selects a bucket only. */
static Source *remember(LockPlan *p, Source *src) {
    unsigned h=0;
    for (const unsigned char *c=(unsigned char *)src->path; *c; ++c) h=h*31+*c;
    Input **head=&p->inputs[h%BUCKETS];
    for (Input *i=*head; i; i=i->next) {
        Source *old=&i->source;
        if (strcmp(old->path,src->path)) continue;
        if (old->length==src->length && !memcmp(old->data,src->data,src->length)) return old;
        fprintf(stderr,"c100 lock: dependency changed during planning: %s\n",src->path);
        return NULL;
    }
    Input *i=arena_alloc(&p->pool,sizeof *i);
    i->source.path=arena_str(&p->pool,src->path);
    i->source.length=src->length;
    i->source.data=arena_alloc(&p->pool,src->length+1);
    memcpy(i->source.data,src->data,src->length);
    i->next=*head;
    *head=i;
    return &i->source;
}

static bool retain(LockPlan *p, Item *item, Module *root) {
    Module **to=&item->graph;
    for (Module *m=root; m; m=m->next) {
        Module *copy=arena_alloc(&p->pool,sizeof *copy);
        copy->name=arena_str(&p->pool,m->name);
        copy->source=remember(p,m->source);
        if (!copy->source || !bound(p)) return false;
        Node **edge=&copy->imports;
        for (Node *n=m->imports; n; n=n->next) {
            *edge=arena_alloc(&p->pool,sizeof **edge);
            (*edge)->name=arena_str(&p->pool,n->name);
            edge=&(*edge)->next;
            if (!bound(p)) return false;
        }
        *to=copy;
        to=&copy->next;
    }
    return true;
}

/* Project roots are relative to the enumerated directory. Single-file
 * checks use AT_FDCWD and validate the identity of the opened file. */
Source *read_regular_source(Context *ctx, int dir, const char *name, const char *path,
                            const struct stat *inventory) {
    int fd=openat(dir,name,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if (fd<0) return NULL;
    struct stat st;
    bool ok=!fstat(fd,&st) && S_ISREG(st.st_mode) && (!inventory || unchanged(inventory,&st));
    if (ok && (uint64_t)st.st_size>16*1024*1024) {
        fprintf(stderr,"c100: %s: source exceeds 16 MiB\n",path);
        ok=false;
    }
    size_t size=ok ? (size_t)st.st_size : 0, used=0;
    char *bytes=arena_alloc(ctx,size+1);
    while (ok && used<=size) {
        ssize_t n=read(fd,bytes+used,size+1-used);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) { ok=n==0; break; }
        used+=(size_t)n;
    }
    struct stat after;
    if (close(fd) || used!=size || !ok || fstatat(dir,name,&after,AT_SYMLINK_NOFOLLOW) ||
        !unchanged(&st,&after)) return NULL;
    return source_text(ctx,path,bytes,size);
}

int check_project_root(Context *ctx, Options *opts, int tests, const struct stat *inventory) {
    const char *slash=strrchr(opts->file,'/');
    if (!slash) return 2;
    opts->overlay=read_regular_source(ctx,tests,slash+1,opts->file,inventory);
    if (opts->overlay && compile(ctx,opts,NULL)) return 0;
    print_diagnostics(ctx,false);
    return !ctx->failed && ctx->errors ? 1 : 2;
}

static int freeze(LockPlan *p, Item *item) {
    Context check={0};
    Options opts={.file=item->path,.root=p->project,.timeout=-1,.executable=p->entry};
    int result=check_project_root(&check,&opts,p->tests,&item->root);
    if (!result && !retain(p,item,check.modules)) result=2;
    context_free(&check);
    return result;
}

static bool record_size(LockPlan *p, Item *item) {
    if (fstatat(p->dir,item->file,&item->lock,AT_SYMLINK_NOFOLLOW) ||
        !S_ISREG(item->lock.st_mode)) {
        fprintf(stderr,"c100 lock: missing or unsafe lock %s\n",item->file);
        return false;
    }
    if ((uint64_t)item->lock.st_size>SET_LIMIT-p->bytes) {
        fputs("c100 lock: lock set exceeds 256 MiB\n",stderr);
        return false;
    }
    p->bytes+=(size_t)item->lock.st_size;
    return true;
}

static bool stage(LockPlan *p, Item *item) {
    if (p->dir<0) {
        /* Relative to the pinned destination parent, on the same filesystem. */
        char dir[128];
        snprintf(dir,sizeof dir,"/proc/self/fd/%d/.c100-locks-XXXXXX",p->base);
        if (!mkdtemp(dir)) return false;
        strcpy(p->stage,strrchr(dir,'/')+1);
        p->dir=openat(p->base,p->stage,DIRECTORY);
        if (p->dir<0) return false;
    }
    int fd=openat(p->dir,item->file,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
    if (fd<0) return false;
    item->created=true;
    Context graph={.modules=item->graph};
    return write_lock_fd(&graph,fd,NULL) && record_size(p,item);
}

static int compare(LockPlan *p, Item *item) {
    if (p->verify && !record_size(p,item)) return 2;
    char path[NAME_MAX+64];
    snprintf(path,sizeof path,"/proc/self/fd/%d/%s",p->dir,item->file);
    Context graph={.modules=item->graph};
    int result=0;
    if (!check_lock(&graph,path,NULL)) {
        print_diagnostics(&graph,false);
        result=graph.failed ? 2 : 1;
    }
    context_free(&graph);
    return result;
}

int lock_step(LockPlan *p, unsigned i, unsigned step) {
    if (p->error || p->registered!=p->count || i>=p->count || i!=p->next ||
        step!=p->phase || step>=COMPLETE) return p->error=2;
    Item *item=&p->items[i];
    int status=step==FREEZE ? freeze(p,item) :
        step==WRITE ? (stage(p,item) ? 0 : 2) : compare(p,item);
    if (status) {
        if (status==2) fprintf(stderr,"c100 lock: failed processing %s\n",item->path);
        return p->error=status;
    }
    if (++p->next==p->count) {
        p->next=0;
        ++p->phase;
        if (p->verify && p->phase==WRITE) ++p->phase;
    }
    return 0;
}

static bool exact_count(int dir, bool tests, unsigned expected) {
    int fd=openat(dir,".",DIRECTORY);
    if (fd<0) return false;
    DIR *entries=fdopendir(fd);
    if (!entries) { close(fd); return false; }
    unsigned count=0;
    for (;;) {
        errno=0;
        struct dirent *e=readdir(entries);
        if (!e) break;
        const char *name=e->d_name;
        if (!strcmp(name,".") || !strcmp(name,"..")) continue;
        size_t n=strlen(name);
        if (!tests || (n>=5 && !strcmp(name+n-5,".c100"))) ++count;
    }
    bool ok=!errno && count==expected;
    return !closedir(entries) && ok;
}

bool project_inventory_current(const char *project, int tests, unsigned count) {
    struct stat a,b;
    int root=open(project,DIRECTORY);
    if (root<0) return false;
    bool ok=!fstatat(root,"tests",&a,AT_SYMLINK_NOFOLLOW) && !fstat(tests,&b) && same(&a,&b);
    return !close(root) && ok && exact_count(tests,true,count);
}

bool project_file_current(const char *path, const struct stat *before) {
    struct stat st;
    return !lstat(path,&st) && unchanged(before,&st);
}

/* Installing a directory named math.c100 in a project's std/ would
 * invalidate its std.math imports immediately after the last check. */
bool project_shadow(Context *graph, const char *project, const char *parent, const char *leaf) {
    for (Module *m=graph->modules->next; m; m=m->next) {
        if (strncmp(m->name,"std.",4)) continue;
        const char *dot=strrchr(m->name,'.');
        size_t base=strlen(dot+1);
        if (strncmp(leaf,dot+1,base) || strcmp(leaf+base,".c100")) continue;
        size_t root=strlen(project);
        char *dir=arena_alloc(graph,root+2+(size_t)(dot-m->name));
        strcpy(dir,project);
        dir[root++]='/';
        for (const char *s=m->name; s<dot; ++s) dir[root++]=*s=='.' ? '/' : *s;
        if (same_file(dir,parent)) {
            fprintf(stderr,"c100: destination would shadow %s\n",m->name);
            return true;
        }
    }
    return false;
}

/* Check all source bytes again after the last canonical comparison. This
 * also rechecks installed std.* resolution and detects a new shadow. */
static bool current(LockPlan *p) {
    for (unsigned i=0; i<p->count; ++i) {
        Item *item=&p->items[i];
        Context graph={.modules=item->graph};
        Options opts={.root=p->project,.file=item->path};
        bool ok=sources_current(&graph,&opts) &&
                (p->verify || !project_shadow(&graph,p->project,p->parent,p->leaf));
        context_free(&graph);
        if (!ok) return false;
    }
    struct stat a,b;
    if (lstat(p->parent,&a) || fstat(p->base,&b) || !same(&a,&b) ||
        fstatat(p->base,p->verify ? p->leaf : p->stage,&a,AT_SYMLINK_NOFOLLOW) ||
        fstat(p->dir,&b) || !same(&a,&b)) return false;
    for (unsigned i=0; i<p->count; ++i) {
        Item *item=&p->items[i];
        if (fstatat(p->tests,item->name,&a,AT_SYMLINK_NOFOLLOW) || !unchanged(&item->root,&a) ||
            fstatat(p->dir,item->file,&a,AT_SYMLINK_NOFOLLOW) || !unchanged(&item->lock,&a))
            return false;
    }
    if (p->entry) {
        if (stat(p->project,&a) || fstat(p->tests,&b) || !same(&a,&b)) return false;
    } else if (!project_inventory_current(p->project,p->tests,p->count)) return false;
    return exact_count(p->dir,false,p->count);
}

int finish_locks(LockPlan *p, int status) {
    if (p->error!=status || (!status && p->phase!=COMPLETE)) status=2;
    if (!status && !current(p)) {
        fputs("c100 lock: project or lock inventory changed or contains unexpected files\n",stderr);
        status=2;
    }
    if (!status && !p->verify && (fsync(p->dir) ||
        renameat2(p->base,p->stage,p->base,p->leaf,RENAME_NOREPLACE))) {
        perror("c100 lock: cannot install new lock directory");
        status=2;
    }
    if (status && *p->stage) {
        struct stat a,b;
        for (unsigned i=0; i<p->count; ++i)
            if (p->items[i].created) unlinkat(p->dir,p->items[i].file,0);
        if (fstatat(p->base,p->stage,&a,AT_SYMLINK_NOFOLLOW) || fstat(p->dir,&b) ||
            !same(&a,&b) || unlinkat(p->base,p->stage,AT_REMOVEDIR)) {
            fprintf(stderr,"c100 lock: cannot remove private staging directory %s\n",p->stage);
            status=2;
        }
    }
    if (p->dir>=0) close(p->dir);
    close(p->base);
    context_free(&p->pool);
    return status;
}
