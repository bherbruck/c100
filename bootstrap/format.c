#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

/* Only the installed formatter gets this interface. User code cannot
 * request host calls. Stage zero supplies bytes and its exact token map.
 * Accumulate output privately so a rejected file never emits a prefix. */
enum { READ_BYTE=1, TOKEN_AT, WRITE_BYTE };
typedef struct {
    Source *source;
    unsigned char *braces;
    ToolOutput out;
} Format;

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Format *f = data;
    uint64_t offset = args[0];
    if (id==READ_BYTE)
        return offset<f->source->length ? (unsigned char)f->source->data[offset] : UINT32_MAX;
    if (id==TOKEN_AT)
        return !offset && args[1]<f->source->length ? f->braces[args[1]] : 0;
    return tool_write(&f->out,offset);
}

static int render(Context *ctx, Source *source, bool check) {
    Format f = {.source=source};
    f.braces = brace_tokens(ctx,f.source);
    if (!f.braces || ctx->errors || ctx->failed) {
        print_diagnostics(ctx,false);
        return ctx->failed ? 2 : 1;
    }
    static const ToolService api[] = {
        [READ_BYTE]={"io_read",1}, [TOKEN_AT]={"io_get",2}, [WRITE_BYTE]={"io_write",1}, {0}
    };
    ToolIO io = {.data=&f,.invoke=service};
    int status = run_tool(ctx,"../tools/format.c100",api,&io);
    if (check) {
        if (f.out.failed) status=2;
        bool differs=!status && (f.out.size!=source->length ||
            (source->length && memcmp(f.out.data,source->data,source->length)));
        free(f.out.data);
        if (differs) {
            fprintf(stderr,"c100 fmt: would reformat %s\n",source->path);
            return 1;
        }
    } else status=tool_finish(&f.out,status);
    if (status==2) fputs("c100: formatter failed or exceeded its resource limit\n",stderr);
    if (status==1) fputs("c100: indentation limit exceeded\n",stderr);
    return status;
}

int format_source(Context *ctx, const char *path) {
    return render(ctx,load_source(ctx,path),false);
}

int check_file_format(Context *ctx, const char *path) {
    Source *src=read_regular_source(ctx,AT_FDCWD,path,path,NULL);
    if (!src) {
        if (ctx->errors) print_diagnostics(ctx,false);
        else fprintf(stderr,"c100 fmt: cannot read regular file %s\n",path);
        return !ctx->failed && ctx->errors ? 1 : 2;
    }
    return render(ctx,src,true);
}

/* Preserve first-seen source order independently of hash buckets. The
 * source bytes, never just a hash or filesystem identity, must agree. */
enum { BUCKETS=4096, FILES=16384, SOURCE_BYTES=128*1024*1024 };
typedef struct File {
    dev_t device;
    ino_t inode;
    Source source;
    struct File *next;
} File;

struct FormatPlan {
    Context *ctx;
    File *buckets[BUCKETS], *rows[FILES];
    unsigned count;
    size_t bytes;
};

FormatPlan *format_plan(Context *ctx) {
    FormatPlan *p=arena_alloc(ctx,sizeof *p);
    p->ctx=ctx;
    return p;
}

static bool remember(FormatPlan *p, Source *src) {
    struct stat st;
    if (stat(src->path,&st) || !S_ISREG(st.st_mode)) return false;
    File **bucket=&p->buckets[(st.st_dev ^ st.st_ino)%BUCKETS];
    for (File *file=*bucket; file; file=file->next) {
        if (file->device!=st.st_dev || file->inode!=st.st_ino) continue;
        return file->source.length==src->length &&
               !memcmp(file->source.data,src->data,src->length);
    }
    if (p->count==FILES || src->length>SOURCE_BYTES-p->bytes) {
        fputs("c100 fmt: project exceeds 16384 files or 128 MiB of source\n",stderr);
        return false;
    }
    File *file=arena_alloc(p->ctx,sizeof *file);
    file->device=st.st_dev;
    file->inode=st.st_ino;
    file->source.path=arena_str(p->ctx,src->path);
    file->source.length=src->length;
    file->source.data=arena_alloc(p->ctx,src->length+1);
    memcpy(file->source.data,src->data,src->length);
    file->next=*bucket;
    *bucket=file;
    p->rows[p->count++]=file;
    p->bytes+=src->length;
    return true;
}

bool collect_formats(FormatPlan *p, Module *root) {
    for (Module *m=root; m; m=m->next) {
        /* std.* imports always resolve to the toolchain. */
        if (m!=root && !strncmp(m->name,"std.",4)) continue;
        if (!remember(p,m->source)) {
            fprintf(stderr,"c100 fmt: cannot retain stable source %s\n",m->source->path);
            return false;
        }
    }
    return true;
}

unsigned format_count(FormatPlan *p) {
    return p->count;
}

int format_index(FormatPlan *p, unsigned i) {
    if (i>=p->count) return 2;
    Context fmt={0};
    int status=render(&fmt,&p->rows[i]->source,true);
    context_free(&fmt);
    return status;
}

bool formats_current(FormatPlan *p) {
    for (unsigned i=0; i<p->count; ++i) {
        File *file=p->rows[i];
        struct stat st;
        if (stat(file->source.path,&st) || st.st_dev!=file->device || st.st_ino!=file->inode ||
            !source_current(&file->source)) {
            fprintf(stderr,"c100 fmt: source changed during check: %s\n",file->source.path);
            return false;
        }
    }
    return true;
}
