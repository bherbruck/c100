#define _XOPEN_SOURCE 700
#include "tool.h"
#include "../runtime/core.h"
#include <limits.h>
#include <dirent.h>
#include <errno.h>
#include <inttypes.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

/* Read the installation, never the caller's project. Keep one compiler
 * context live at a time, copying only checked metadata and sample text. */
enum { SEARCH, DESCRIBE, EXAMPLES, CAPABILITIES, TEST_EXAMPLES };
enum { MAX_FILES=1024, MAX_ROWS=4096, MAX_BYTES=64*1024*1024 };
typedef struct {
    const char *id, *module, *signature, *prose, *fields, *errors;
    size_t sizes[4];
    bool selected;
} Row;
typedef struct {
    const char *path, *source, *entry;
    uint64_t revision;
    bool *used, selected, async, unavailable;
} Sample;
typedef struct {
    Context *ctx;
    const char *root, *query, *target, *compiler;
    unsigned mode, count, samples, caps, modules, tested, failures, missing;
    bool json, status, core;
    uint64_t revision;
    size_t bytes, query_len, target_len;
    Row rows[MAX_ROWS];
    Sample examples[MAX_FILES];
    const char *names[MAX_ROWS];
} Catalogue;

static char *join(Context *ctx, const char *left, char sep, const char *right) {
    size_t size = strlen(left)+strlen(right)+2;
    char *s = arena_alloc(ctx,size);
    snprintf(s,size,"%s%c%s",left,sep,right);
    return s;
}

static char *slice(Context *ctx, const char *data, size_t start, size_t end) {
    return memcpy(arena_alloc(ctx,end-start+1),data+start,end-start);
}

static bool space(char c) { return c==' ' || (c>=9 && c<=13); }

/* Only adjacent whole-line comments contribute prose. */
static char *comments(Context *ctx, Node *fn) {
    const char *s = fn->span.source->data;
    size_t end = fn->span.start;
    while (end && (s[end-1]==' ' || s[end-1]=='\t')) --end;
    size_t start = end;
    while (start) {
        size_t pos = start;
        if (s[pos-1]=='\n') --pos;
        while (pos && s[pos-1]!='\n') --pos;
        size_t slash = pos;
        while (slash<start && space(s[slash])) ++slash;
        if (slash+1>=start || s[slash]!='/' || s[slash+1]!='/') break;
        start = pos;
    }
    char *result = arena_alloc(ctx,end-start+1);
    size_t len = 0;
    for (size_t pos=start; pos<end;) {
        size_t next = pos;
        while (next<end && s[next]!='\n') ++next;
        size_t first = pos, last = next;
        while (first<next && space(s[first])) ++first;
        first += 2;
        while (first<next && space(s[first])) ++first;
        while (last>first && space(s[last-1])) --last;
        if (pos!=start) result[len++] = '\n';
        memcpy(result+len,s+first,last-first);
        len += last-first;
        pos = next+1;
    }
    return result;
}

/* A reproducible presentation revision only. Never a cache key or proof. */
static void mix(Catalogue *c, const char *s) {
    do {
        c->revision ^= (unsigned char)*s;
        c->revision *= UINT64_C(1099511628211);
    } while (*s++);
}

static const char *render(Catalogue *c, Context *ctx, Node *fn, bool errors) {
    char *data = NULL;
    size_t len = 0;
    FILE *stream = open_memstream(&data,&len);
    if (!stream) return NULL;
    if (errors) error_names(stream,fn->type->elem,false);
    else index_fields(stream,ctx,fn,c->core ? C100_AARCH64 : C100_TARGET);
    bool failed = ferror(stream);
    if (fclose(stream) || failed || len>MAX_BYTES-c->bytes) { free(data); return NULL; }
    c->bytes += len;
    char *text = arena_str(c->ctx,data);
    free(data);
    return text;
}

static bool add_row(Catalogue *c, Context *ctx, Node *fn) {
    if (c->count==MAX_ROWS) return false;
    Row *r = c->rows+c->count++;
    r->fields = render(c,ctx,fn,false);
    r->errors = render(c,ctx,fn,true);
    if (!r->fields || !r->errors) return false;
    r->module = arena_str(c->ctx,node_module(fn)->name);
    r->id = join(c->ctx,r->module,'.',index_name(fn));
    r->prose = comments(c->ctx,fn);
    r->signature = slice(c->ctx,fn->span.source->data,fn->span.start,
                         fn->body ? fn->body->span.start : fn->span.end);
    r->sizes[0] = strlen(r->id);
    r->sizes[1] = strlen(r->module);
    r->sizes[2] = strlen(r->signature);
    r->sizes[3] = strlen(r->prose);
    mix(c,r->fields);
    mix(c,r->prose);
    unsigned caps = index_capabilities(fn);
    if (caps>c->caps) c->caps = caps;
    return true;
}

static int by_name(const void *a, const void *b) {
    return strcmp(*(const char *const *)a,*(const char *const *)b);
}
static int by_id(const void *a, const void *b) {
    return strcmp(((const Row *)a)->id,((const Row *)b)->id);
}

static void record_ref(void *data, Node *fn) {
    Catalogue *c = data;
    if (!(fn->flags & F_PUB)) return;
    const char *name = index_name(fn);
    for (unsigned i=0; i<c->count; ++i) {
        Row *r = c->rows+i;
        if (!strcmp(node_module(fn)->name,r->module) && !strcmp(name,r->id+r->sizes[1]+1)) {
            c->examples[c->samples].used[i] = true;
            return;
        }
    }
    /* A sample using an omitted library export would suggest support for
     * that export, even if the same sample also uses a portable function. */
    if (c->core && !strncmp(node_module(fn)->name,"std.",4))
        c->examples[c->samples].unavailable = true;
}

static bool entry_point(Context *unit, Program *program, Sample *s, const char *core_target) {
    if (core_target) {
        if (!core_profile(unit,program,core_target)) return false;
        Node *arg = node_extra(program->entry->decl)->params;
        s->entry = !arg ? "main" : arg->next ? "transform_main" : "bytes_main";
        return true;
    }
    s->async = !find_function(unit,"main");
    Node *entry = find_function(unit,s->async ? "example" : "main");
    return entry && !node_extra(entry)->params && !!(entry->flags & F_ASYNC)==s->async &&
           !strcmp(entry->type->elem->name,"i32");
}

static bool collect(Catalogue *c, const char *name, bool library) {
    Context unit = {0};
    Options options = {.file=join(c->ctx,c->root,'/',name),.root=c->root,.timeout=-1};
    struct stat info;
    if (lstat(options.file,&info) || !S_ISREG(info.st_mode) ||
        (uintmax_t)info.st_size>MAX_BYTES-c->bytes) return false;
    c->bytes += info.st_size;
    Program *program = compile(&unit,&options,NULL);
    bool ok = program!=NULL;
    if (!ok) print_diagnostics(&unit,false);
    else if (c->core && (unit.uses_float || (library && !core_ops(program)))) {
        /* Native freestanding builds check the entire lowered unit, including
         * unused functions and imports. No export can bypass that gate. */
        context_free(&unit);
        return true;
    } else if (library) {
        for (Node *fn=unit.modules->decls; fn && ok; fn=fn->next)
            if (fn->kind==N_FUNC && (fn->flags & F_PUB) &&
                (!c->core || index_capabilities(fn)==1)) ok = add_row(c,&unit,fn);
    } else {
        Sample *s = c->examples+c->samples;
        *s = (Sample){0};
        if (!entry_point(&unit,program,s,c->core ? c->target : NULL)) {
            context_free(&unit);
            return true;
        }
        s->used = arena_alloc(c->ctx,c->count*sizeof(bool));
        index_references(unit.modules,record_ref,c);
        for (unsigned i=0; !s->unavailable && i<c->count; ++i) if (s->used[i]) {
            s->source = arena_str(c->ctx,unit.modules->source->data);
            s->path = name;
            s->revision = unit.revision;
            char revision[24];
            snprintf(revision,sizeof revision,"%016" PRIx64,s->revision);
            mix(c,s->path);
            mix(c,revision);
            mix(c,s->source);
            for (unsigned j=i; j<c->count; ++j) if (s->used[j]) mix(c,c->rows[j].id);
            ++c->samples;
            break;
        }
    }
    context_free(&unit);
    return ok;
}

static bool scan(Catalogue *c, const char *dir, bool library) {
    const char *files[MAX_FILES];
    unsigned n = 0;
    DIR *d = opendir(join(c->ctx,c->root,'/',dir));
    if (!d) return false;
    for (;;) {
        errno = 0;
        struct dirent *item = readdir(d);
        if (!item) break;
        const char *name = item->d_name;
        size_t len = strlen(name);
        if (len<5 || strcmp(name+len-5,".c100")) continue;
        if (n==MAX_FILES) { closedir(d); return false; }
        files[n++] = join(c->ctx,dir,'/',name);
    }
    bool failed = errno!=0;
    if (closedir(d) || failed) return false;
    qsort(files,n,sizeof *files,by_name);
    for (unsigned i=0; i<n; ++i) if (!collect(c,files[i],library)) return false;
    return true;
}

static bool catalogue(Catalogue *c) {
    c->revision = UINT64_C(14695981039346656037);
    mix(c,C100_TARGET);
    mix(c,c->target);
    mix(c,c->core ? "freestanding" : executor_json);
    c->revision ^= C100_RUNTIME_ABI;
    if (c->core) c->revision ^= (uint64_t)C100_CORE_ABI << 32;
    if (!scan(c,"std",true) || !c->count) return false;
    qsort(c->rows,c->count,sizeof(Row),by_id);
    for (unsigned i=0; i<c->count; ++i) {
        Row *r = c->rows+i;
        if (i && !strcmp(r->id,r[-1].id)) return false;
        if (!i || strcmp(r->module,r[-1].module)) c->names[c->modules++] = r->module;
    }
    qsort(c->names,c->modules,sizeof *c->names,by_name);
    return scan(c,"examples",false);
}

/* No subprocess, stdin, file input or native code. Discard all state,
 * including an unfinished task tree, at the end of each bounded run. */
static Outcome exercise(Context *unit, Node *fn) {
    const uint64_t fuel=UINT64_C(10000000);
    if (!(fn->flags&F_ASYNC)) return evaluate(unit,fn,NULL,fuel);
    AsyncRun *run=async_open(fn,fuel,NULL);
    if (!run) return (Outcome){.trap=-1};
    Outcome result={0};
    uint64_t task,clock;
    unsigned slot;
    int ready=0;
    for (unsigned i=0;i<10000 && !ready;i++)
        ready=async_step(run,&result,&task,&clock,&slot);
    async_close(run);
    if (!ready || (ready<0 && !result.trap)) result.trap=-1;
    return result;
}

static int test_sample(Catalogue *c, Sample *s) {
    Context unit={0};
    Options o={.file=join(c->ctx,c->root,'/',s->path),.root=c->root,.timeout=-1};
    Program *p=compile(&unit,&o,NULL);
    int status=2;
    Sample verified={0};
    if (!p || !entry_point(&unit,p,&verified,NULL) || verified.async!=s->async ||
        unit.revision!=s->revision || strcmp(unit.modules->source->data,s->source)) {
        print_diagnostics(&unit,false);
        fprintf(stderr,"c100 test: invalid or changed example %s\n",s->path);
    } else {
        Node *fn=find_function(&unit,s->async ? "example" : "main");
        Outcome out=exercise(&unit,fn);
        if (out.trap<0 || out.trap==FUEL)
            fprintf(stderr,"c100 test: could not complete %s within the execution limits\n",s->path);
        else if (out.trap) {
            fprintf(stderr,"FAIL %s T%04d at [%zu,%zu)\n",s->path,out.trap,(size_t)out.span.start,(size_t)out.span.end);
            status=1;
        } else if ((uint32_t)out.value) {
            fprintf(stderr,"FAIL %s returned %" PRId32 "\n",s->path,(int32_t)out.value);
            status=1;
        } else {
            printf("PASS %s\n",s->path);
            status=0;
        }
    }
    context_free(&unit);
    return status;
}

static uint32_t query_io(void *data, unsigned service, const uint64_t *args) {
    Catalogue *c = data;
    uint64_t a = args[0];
    if (service==1) return a==0 ? c->mode : a==1 ? c->count : a==2 ? c->samples : UINT32_MAX;
    if (service==2) {
        uint64_t row = args[1], pos = args[2];
        const char *s;
        if (a==0 && pos<c->query_len) s = c->query;
        else if (a==5 && pos<sizeof(C100_TARGET)-1) s = C100_TARGET;
        else if (a==6 && pos<c->target_len) s = c->target;
        else if (a==7 && pos<sizeof(C100_AARCH64)-1) s = C100_AARCH64;
        else if (a>=1 && a<=4 && row<c->count && pos<c->rows[row].sizes[a-1]) {
            Row *r = c->rows+row;
            s = a==1 ? r->id : a==2 ? r->module : a==3 ? r->signature : r->prose;
        } else return UINT32_MAX;
        return (unsigned char)s[pos];
    }
    if (service==3 && a<c->samples && args[1]<c->count) return c->examples[a].used[args[1]];
    if (service==5 && c->mode==TEST_EXAMPLES && a<c->count && !c->tested) {
        fprintf(stderr,"c100 test: no published example for %s\n",c->rows[a].id);
        ++c->missing;
        return 0;
    }
    if (service==6 && c->mode==TEST_EXAMPLES && !c->missing && a==c->tested && a<c->samples) {
        int status=test_sample(c,c->examples+a);
        if (status==1) ++c->failures;
        if (status!=2) ++c->tested;
        return status;
    }
    if (service==4) {
        if (c->mode==EXAMPLES && a<c->samples) c->examples[a].selected = true;
        else if (c->mode!=EXAMPLES && a<c->count) c->rows[a].selected = true;
        else return 2;
        return 0;
    }
    return UINT32_MAX;
}

static void strings(const char **names, unsigned n) {
    putchar('[');
    for (unsigned i=0; i<n; ++i) {
        if (i) putchar(',');
        json_string(stdout,names[i]);
    }
    putchar(']');
}

static void row_fields(Catalogue *c, unsigned i) {
    Row *r = c->rows+i;
    printf("%s,\"documentation\":",r->fields);
    json_string(stdout,r->prose);
    fputs(",\"examples\":[",stdout);
    bool first = true;
    for (unsigned j=0; j<c->samples; ++j) if (c->examples[j].used[i]) {
        if (!first) putchar(',');
        json_string(stdout,c->examples[j].path);
        first = false;
    }
    putchar(']');
}

static void sample(Catalogue *c, Sample *s) {
    fputs("{\"id\":",stdout);
    json_string(stdout,s->path);
    fputs(",\"source\":",stdout);
    json_string(stdout,s->source);
    if (c->core) printf(",\"entry\":\"%s\"",s->entry);
    if (s->async) fputs(",\"asyncEntry\":\"example\"",stdout);
    fputs(",\"symbols\":[",stdout);
    bool first = true;
    for (unsigned i=0; i<c->count; ++i) if (s->used[i]) {
        if (!first) putchar(',');
        json_string(stdout,c->rows[i].id);
        first = false;
    }
    printf("],\"revision\":\"r%016" PRIx64 "\",\"target\":\"%s\"}",s->revision,c->target);
}

static void output(Catalogue *c, int status) {
    const char *caps[4];
    for (unsigned i=0; i<c->caps; ++i) caps[i] = capabilities[i];
    qsort(caps,c->caps,sizeof *caps,by_name);
    bool supported = c->core || !strcmp(c->target,C100_TARGET);
    if (c->json) {
        printf("{\"schema\":1,\"ok\":%s,\"diagnostics\":[],\"target\":",status ? "false" : "true");
        json_string(stdout,c->target);
        printf(",\"runtimeABI\":%d,\"indexRevision\":\"i%016" PRIx64 "\",\"executor\":%s",
               C100_RUNTIME_ABI,c->revision,supported && !c->core ? executor_json : "null");
        if (c->core) printf(",\"profile\":\"freestanding\",\"coreABI\":%d",C100_CORE_ABI);
        if (status || c->mode!=DESCRIBE) {
            printf(",\"revision\":\"i%016" PRIx64 "\",\"availability\":\"%s\",\"targets\":",
                   c->revision,status ? "unavailable" : "available");
            if (supported) strings(&c->target,1);
            else strings((const char *[]){C100_TARGET,C100_AARCH64},2);
        }
        if (c->status) {
            fputs(",\"compiler\":",stdout);
            json_string(stdout,c->compiler);
            fputs(",\"queries\":[\"check\",\"prove\",\"index\",\"search\",\"describe\",\"examples\",\"capabilities\"]",stdout);
        }
        if (status || c->mode==CAPABILITIES) {
            fputs(",\"modules\":",stdout);
            strings(c->names,supported ? c->modules : 0);
        }
        if (!supported || (!status && c->mode==CAPABILITIES)) {
            fputs(",\"capabilities\":",stdout);
            strings(caps,supported ? c->caps : 0);
        }
    }
    if (status) {
        size_t len = c->query_len+c->target_len+sizeof(C100_TARGET)+128;
        for (unsigned i=0; i<c->modules; ++i) len += strlen(c->names[i])+2;
        char *reason = arena_alloc(c->ctx,len);
        if (!supported) snprintf(reason,len,"Unsupported target %s. This toolchain supports %s and %s (freestanding only).",
                                 c->target,C100_TARGET,C100_AARCH64);
        else {
            size_t pos = snprintf(reason,len,"%s is unavailable for %s. Installed modules: ",c->query,c->target);
            for (unsigned i=0; i<c->modules; ++i)
                pos += snprintf(reason+pos,len-pos,"%s%s",i ? ", " : "",c->names[i]);
            reason[pos] = '.';
        }
        if (c->json) { fputs(",\"reason\":",stdout); json_string(stdout,reason); }
        else fprintf(stderr,"%s\n",reason);
    } else if (c->mode==CAPABILITIES) {
        if (!c->json) {
            puts(c->target);
            for (unsigned i=0; i<c->caps; ++i) puts(caps[i]);
            for (unsigned i=0; i<c->modules; ++i) puts(c->names[i]);
            if (c->core) printf("Profile freestanding, core ABI %d\n",C100_CORE_ABI);
            else puts("Executor cooperative fifo virtual clock");
        }
    } else if (c->mode==EXAMPLES) {
        if (c->json) fputs(",\"examples\":[",stdout);
        bool first = true;
        for (unsigned i=0; i<c->samples; ++i) if (c->examples[i].selected) {
            Sample *s = c->examples+i;
            if (c->json) {
                if (!first) putchar(',');
                sample(c,s);
            } else {
                puts(s->path);
                if (c->core) printf("Freestanding entry %s\n",s->entry);
                puts(s->source);
            }
            first = false;
        }
        if (c->json) putchar(']');
    } else {
        bool search = c->mode==SEARCH, first = true;
        if (c->json && search) fputs(",\"matches\":[",stdout);
        for (unsigned i=0; i<c->count; ++i) if (c->rows[i].selected) {
            Row *r = c->rows+i;
            if (c->json) {
                if (!first || !search) putchar(',');
                if (search) fputs("{\"schema\":1,",stdout);
                row_fields(c,i);
                if (search) putchar('}');
            } else if (search) printf("%s %.*s\n",r->id,(int)strcspn(r->prose,"\n"),r->prose);
            else {
                size_t end = r->sizes[2];
                while (end && space(r->signature[end-1])) --end;
                printf("%s\n%.*s\n%s\n",r->id,(int)end,r->signature,r->prose);
                if (*r->errors) printf("Error alternatives %s\n",r->errors);
            }
            first = false;
        }
        if (c->json && search) putchar(']');
    }
    if (c->json) puts("}");
}

static bool valid(const char *s) {
    return strlen(s)<=4096 && fixture_text((const unsigned char *)s,strlen(s));
}

int discovery_tool(Context *ctx, int argc, char **argv) {
    static const ToolService api[] = {{0},{"io_info",1},{"io_get",3},{"io_used",2},{"io_select",1},
        {"io_missing",1},{"io_example",1},{0}};
    Catalogue *c = arena_alloc(ctx,sizeof *c);
    c->ctx = ctx;
    c->root = sibling(ctx,"..");
    c->status = !strcmp(argv[1],"status");
    c->mode = !strcmp(argv[1],"search") ? SEARCH : !strcmp(argv[1],"describe") ? DESCRIBE :
              !strcmp(argv[1],"examples") ? EXAMPLES : CAPABILITIES;
    bool test = argc==3 && !strcmp(argv[1],"test") && !strcmp(argv[2],"--examples");
    if (test) c->mode=TEST_EXAMPLES;
    bool positional = false;
    for (int i=test ? 3 : 2; i<argc; ++i) {
        const char *arg = argv[i];
        if (!positional && !strcmp(arg,"--")) positional = true;
        else if (!positional && !strcmp(arg,"--json") && !c->json) c->json = true;
        else if (!positional && !strcmp(arg,"--target") && !c->target && i+1<argc &&
                 argv[i+1][0]!='-') c->target = argv[++i];
        else if (!positional && !strncmp(arg,"--target=",9) && !c->target) c->target = arg+9;
        else if (!c->query && (positional || arg[0]!='-')) c->query = arg;
        else goto invalid;
    }
    if ((c->mode==CAPABILITIES || test) != (c->query==NULL) || (c->query && !valid(c->query)) ||
        (c->target && (!valid(c->target) || c->status))) goto invalid;
    if (!c->target) c->target = C100_TARGET;
    c->core = !strcmp(c->target,C100_AARCH64);
    if (!c->query) c->query = "";
    c->target_len = strlen(c->target);
    c->query_len = strlen(c->query);
    char path[PATH_MAX];
    if (c->status) {
        c->json = true;
        c->compiler = realpath("/proc/self/exe",path);
        if (!c->compiler) return 2;
    }
    if (!c->root || !catalogue(c)) {
        fputs("c100: cannot read installed library and examples\n",stderr);
        return 2;
    }
    ToolIO io = {.data=c,.invoke=query_io};
    int status = run_tool(ctx,"../tools/discover.c100",api,&io);
    if (status==2) return 2;
    if (test) {
        if (c->missing) return status==1 && !c->tested && !ferror(stderr) ? 1 : 2;
        if (!c->samples || c->tested!=c->samples || status!=(c->failures ? 1 : 0)) return 2;
        printf("Ran %u example%s covering %u library function%s, %u failure%s\n",
               c->tested,c->tested==1?"":"s",c->count,c->count==1?"":"s",
               c->failures,c->failures==1?"":"s");
    } else output(c,status);
    return (fflush(stdout) || ferror(stdout)) ? 2 : status;
invalid:
    fputs("usage: c100 search TEXT | describe ID | examples ID | capabilities [--target TRIPLE] [--json]\n",stderr);
    return 2;
}
