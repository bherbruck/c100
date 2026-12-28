#define _GNU_SOURCE
#include "tool.h"
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

/* The C100 handler owns request validation, method dispatch and reference
 * selection. This adapter supplies framing, document storage, the checked
 * compiler index and JSON serialization. No client program is evaluated. */
enum { MAX_DOCUMENT=4*1024*1024, MAX_OPEN=64, MAX_TEXT=16*1024*1024, MAX_SYMBOLS=200000 };
enum { MAX_CHANGES=1024, MAX_EDIT_WORK=64*1024*1024, MAX_RETAINED=64*1024*1024 };
enum { CLEAR=1, BYTE, SYMBOL, SAVE, NUMBER, GET, SYM, SAME, SEND, RESET_TEXT,
       BEGIN_CHANGES, OFFSET, UNITS, SPLICE, COPY_RUN, CACHE };
enum { INIT=1, SHUTDOWN, EXIT, OPEN, CHANGE, CLOSE, SYMBOLS, HOVER, DEFINITION,
       REFERENCES, SEARCH, DESCRIBE, EXAMPLES, CAPS, RPC, VERSION, METHOD, ID,
       PARAMS, DOCUMENT, URI, TEXT, REVISION, CHANGES, POSITION, LINE, CHARACTER,
       CONTEXT, INCLUDE, QUERY, TARGET, RANGE, START, END, RANGE_LENGTH, DIAGNOSTIC, LIMIT };
enum { PARSE_ERROR=40, INVALID, UNKNOWN, BAD_PARAMS };
static const char *const words[LIMIT] = {
    NULL,"initialize","shutdown","exit","textDocument/didOpen","textDocument/didChange",
    "textDocument/didClose","textDocument/documentSymbol","textDocument/hover",
    "textDocument/definition","textDocument/references","c100/search","c100/describe",
    "c100/examples","c100/capabilities","jsonrpc","2.0","method","id","params",
    "textDocument","uri","text","version","contentChanges","position","line",
    "character","context","includeDeclaration","query","target","range","start","end","rangeLength",
    "textDocument/diagnostic"
};
typedef struct {
    char *uri, *text;
    size_t size;
    int version;
} Document;
typedef struct { Node *node, *decl; } Symbol;
typedef struct Server Server;
typedef struct {
    char *raw, *buffer, *strings[LIMIT], *cached;
    size_t cached_at, cached_size;
    size_t length, used, text_size, begin, end;
    int number[LIMIT];
    bool has[LIMIT], failed;
    unsigned method, count, capacity, sent;
    Symbol *symbols;
    unsigned *selected;
    Server *server;
    const Document *base;
    char *staged;
    size_t size, available, work;
    unsigned edits;
} Request;

struct Server {
    char *root;
    const char *locks;
    char entry[PATH_MAX];
    Document docs[MAX_OPEN];
    /* One bounded, successful baseline shared by consecutive edits and
     * queries of the same URI. Never cache an unchecked document. */
    Document *recent;
    Context previous;
    ArenaPool pool;
    Program *program;
    size_t bytes;
    bool shutdown;
    ToolIO io;
    Node *prefetch, *process, *select;
};

static unsigned declaration(Symbol *s) {
    if (s->decl!=s->node) return 0;
    switch (s->decl->kind) {
    case N_FUNC: return 12;
    case N_STRUCT: return 23;
    case N_ENUM: return 10;
    case N_ALIAS: return 26;
    case N_CONST: return 14;
    default: return 1;
    }
}

static uint32_t save_number(Request *r, unsigned key, size_t a, size_t b) {
    if (key>=LIMIT || r->has[key] || a>=b || b>r->length) return 1;
    char *text = r->raw+a;
    if (key==ID) {
        if (*text!='"') {
            for (size_t i=a+(*text=='-'); i<b; ++i)
                if (!isdigit((unsigned char)r->raw[i])) return 1;
        }
        r->begin = a;
        r->end = b;
    } else if (key==INCLUDE) r->number[key] = *text=='t';
    else {
        char *tail;
        errno = 0;
        long n = strtol(text,&tail,10);
        if (errno || tail!=r->raw+b || n>INT_MAX || n<(key==REVISION ? INT_MIN : 0)) return 1;
        r->number[key] = (int)n;
    }
    r->has[key] = true;
    return 0;
}

/* The same walk maps byte spans for replies and locates edit boundaries
 * on the staged document. Never stop on a UTF-8 continuation or inside a
 * surrogate pair. CRLF has no addressable position between its two bytes. */
typedef struct { unsigned line, column; } Point;
static void advance(Point *p, const char *text, size_t size, size_t i) {
    unsigned char c=(unsigned char)text[i];
    if (c==13 && i+1<size && text[i+1]==10) return;
    if (c==10 || c==13) { p->line++; p->column=0; }
    else if ((c & 192)!=128) p->column += c>=240 ? 2 : 1;
}

static uint32_t walk(const char *text, size_t size, Point *map, Point target) {
    Point p = {0};
    for (size_t i=0; i<size; ++i) {
        unsigned char c = (unsigned char)text[i];
        if (map) map[i] = p;
        else if (p.line==target.line && (c & 192)!=128) {
            if (p.column==target.column || c==10 || c==13) return (uint32_t)i;
            if (c>=240 && p.column+1==target.column) return UINT32_MAX;
        }
        advance(&p,text,size,i);
    }
    if (map) map[size] = p;
    return (uint32_t)size;
}

static Point *positions(Context *ctx, const char *text, size_t size) {
    Point *map = arena_alloc(ctx,(size+1)*sizeof *map);
    walk(text,size,map,(Point){0});
    return map;
}

static Document *lookup(Server *s, const char *uri, bool create) {
    Document *empty=NULL;
    for (unsigned i=0; i<(s->root ? 1u : MAX_OPEN); ++i) {
        Document *d=&s->docs[i];
        if (!d->uri) empty=d;
        else if (!strcmp(d->uri,uri)) return d;
    }
    return create ? empty : NULL;
}

static const char *current(Request *r) {
    return r->staged ? r->staged : r->base->text;
}

/* No mutation of the server's document is allowed while interpreting a
 * request. A failed parse, exhausted budget or compile failure discards
 * the private buffer. Size limits apply even to intermediate snapshots. */
static uint32_t splice_text(Request *r, size_t start, size_t end) {
    if (!r->base || !r->strings[TEXT] || start>end || end>r->size) return 1;
    size_t size=r->size-(end-start)+r->text_size;
    if (size>MAX_DOCUMENT || size>r->available) return 1;
    char *next=malloc(size+1);
    if (!next) return 1;
    const char *text=current(r);
    memcpy(next,text,start);
    memcpy(next+start,r->strings[TEXT],r->text_size);
    memcpy(next+start+r->text_size,text+end,r->size-end);
    next[size]=0;
    free(r->staged);
    r->staged=next;
    r->size=size;
    return 0;
}

static uint32_t invoke_service(void *data, unsigned op, const uint64_t *args) {
    Request *r = data;
    unsigned i = op==CLEAR || op==SYMBOL || op==RESET_TEXT || op==BEGIN_CHANGES ? 0 : (unsigned)args[0];
    switch (op) {
    case BEGIN_CHANGES:
        if (!r->strings[URI] || !r->has[REVISION] || r->base) return 0;
        r->base=lookup(r->server,r->strings[URI],false);
        if (!r->base) return 0;
        if (r->base->version>=r->number[REVISION]) return 2;
        r->size=r->base->size;
        r->available=MAX_TEXT-r->server->bytes+r->size;
        return 1;
    case OFFSET:
        if (!r->base) return UINT32_MAX;
        return walk(current(r),r->size,NULL,(Point){i,(unsigned)args[1]});
    case UNITS: {
        if (!r->base || i>args[1] || args[1]>r->size) return UINT32_MAX;
        const char *text=current(r);
        unsigned units=0;
        for (; i<args[1]; ++i) {
            unsigned char c=(unsigned char)text[i];
            if ((c & 192)!=128) units += c>=240 ? 2 : 1;
        }
        return units;
    }
    case SPLICE: return splice_text(r,i,args[1]);
    case RESET_TEXT:
        if (!r->base || ++r->edits>MAX_CHANGES || r->size>MAX_EDIT_WORK-r->work) return 1;
        r->work+=r->size;
        free(r->strings[TEXT]);
        r->strings[TEXT]=NULL;
        r->has[TEXT]=false;
        return 0;
    case CLEAR: r->used=0; r->buffer[0]=0; return 0;
    case BYTE:
        if (i>255 || r->used>=r->length) return 1;
        r->buffer[r->used++] = (char)i;
        r->buffer[r->used] = 0;
        return 0;
    case COPY_RUN: {
        /* Append an interval of raw bytes with two caller-selected stops.
         * Return the first offset not copied. */
        size_t end=i;
        if (i>r->length) return UINT32_MAX;
        while (end<r->length) {
            unsigned c=(unsigned char)r->raw[end];
            if (c<args[1] || c>args[2] || c==args[3] || c==args[4]) break;
            end++;
        }
        if (end-i>r->length-r->used) return UINT32_MAX;
        memcpy(r->buffer+r->used,r->raw+i,end-i);
        r->used+=end-i;
        r->buffer[r->used]=0;
        return (uint32_t)end;
    }
    case CACHE: {
        /* C100 has decoded the string between these two quotes. Retain the
         * quotes and shift the suffix, including the final NUL. Later raw
         * spans (numbers and IDs) refer to this same compacted frame. */
        size_t last=args[1];
        if (r->cached || last>=r->length || i>=last || r->raw[i]!='"' || r->raw[last]!='"' ||
            r->used>last-i-1) return 1;
        size_t n=r->length-(last-i-1);
        /* didOpen can retain this value. Charge only its decoded bytes,
         * never a full frame with unrelated fields. */
        r->cached=malloc(r->used+1);
        if (!r->cached) return 1;
        memcpy(r->cached,r->buffer,r->used+1);
        r->cached_at=i;
        r->cached_size=r->used;
        r->used=0;
        r->buffer[0]=0;
        memmove(r->raw+i+1,r->raw+last,r->length-last+1);
        r->length=n;
        return 0;
    }
    case SYMBOL:
        if (memchr(r->buffer,0,r->used)) return 0;
        for (i=1; i<LIMIT; ++i)
            if ((i!=DIAGNOSTIC || r->server->root) && !strcmp(words[i],r->buffer)) return i;
        return 0;
    case SAVE:
        if (i>=LIMIT || r->has[i]) return 1;
        if (i==TEXT && r->cached && args[1]==r->cached_at) {
            r->strings[TEXT]=r->cached;
            r->cached=NULL;
            r->text_size=r->cached_size;
            r->has[TEXT]=true;
            return 0;
        }
        if (i!=TEXT && (r->used>4096 || memchr(r->buffer,0,r->used) ||
            !fixture_text((unsigned char *)r->buffer,r->used))) return 1;
        r->strings[i] = malloc(r->used+1);
        if (!r->strings[i]) return 1;
        memcpy(r->strings[i],r->buffer,r->used+1);
        if (i==TEXT) r->text_size = r->used;
        r->has[i] = true;
        return 0;
    case NUMBER: return save_number(r,i,args[1],args[2]);
    case GET:
        if (i==0) return r->method;
        if (i==1) return r->count;
        if (i==2) return r->number[LINE];
        if (i==3) return r->number[CHARACTER];
        if (i==4) return r->number[INCLUDE];
        if (i==5) return (uint32_t)r->size;
        return i<LIMIT && r->has[i];
    case SYM:
        if (i>=r->count) return 0;
        if (args[1]==0) return r->symbols[i].node->span.start;
        if (args[1]==1) return r->symbols[i].node->span.end;
        return declaration(&r->symbols[i]);
    case SAME: {
        if (i>=r->count || args[1]>=r->count) return 0;
        Span a=r->symbols[i].decl->span, b=r->symbols[args[1]].decl->span;
        return a.source==b.source && a.start==b.start;
    }
    case SEND:
        if (i>=r->count || r->sent>=r->count) return 1;
        r->selected[r->sent++] = i;
        return 0;
    }
    return 1;
}

static void collect(void *data, Node *n, Node *decl) {
    Request *r = data;
    if (r->failed || r->count==MAX_SYMBOLS) { r->failed=true; return; }
    if (r->count==r->capacity) {
        unsigned cap = r->capacity ? r->capacity*2 : 128;
        Symbol *p = realloc(r->symbols,cap*sizeof *p);
        if (!p) { r->failed=true; return; }
        r->capacity = cap;
        r->symbols = p;
    }
    r->symbols[r->count++] = (Symbol){n,decl};
}

static int compare(const void *a, const void *b) {
    const Symbol *x=a, *y=b;
    Span u=x->node->span, v=y->node->span;
    if (u.start!=v.start) return u.start<v.start ? -1 : 1;
    if (u.end!=v.end) return u.end<v.end ? -1 : 1;
    if (x->decl->kind!=y->decl->kind) return x->decl->kind-y->decl->kind;
    return strcmp(index_name(x->decl),index_name(y->decl));
}

static void range(FILE *out, Point *map, Span span) {
    Point a={0}, b;
    if (map) { a=map[span.start]; b=map[span.end]; }
    else {
        /* Imported locations are sparse. Avoid a position table for
         * every byte in every dependency referenced by diagnostics. */
        Source *src=span.source;
        size_t i=0;
        for (; i<span.start; ++i) advance(&a,src->data,src->length,i);
        b=a;
        for (; i<span.end; ++i) advance(&b,src->data,src->length,i);
    }
    fprintf(out,"{\"start\":{\"line\":%u,\"character\":%u},\"end\":{\"line\":%u,\"character\":%u}}",
            a.line,a.column,b.line,b.column);
}

static void file_uri(FILE *out, const char *path) {
    fputs("\"file://",out);
    for (const unsigned char *p=(const unsigned char *)path; *p; ++p) {
        if (isalnum(*p) || strchr("-_./~",*p)) fputc(*p,out);
        else fprintf(out,"%%%02X",*p);
    }
    fputc('"',out);
}

static bool filepath(const char *uri, char *path) {
    if (strncmp(uri,"file:///",8)) return false;
    size_t size = 0;
    for (const char *p=uri+7; *p; ++p) {
        if (size+1>=PATH_MAX || *p=='?' || *p=='#') return false;
        if (*p!='%') path[size++] = *p;
        else {
            if (!isxdigit((unsigned char)p[1]) || !isxdigit((unsigned char)p[2])) return false;
            char hex[3] = {p[1],p[2],0};
            char ch = (char)strtol(hex,NULL,16);
            if (!ch) return false;
            path[size++] = ch;
            p += 2;
        }
    }
    path[size]=0;
    return size && path[size-1]!='/';
}

static void hover(FILE *out, Symbol *s) {
    Node *d = s->decl;
    Span span = d->span;
    char *text = span.source->data;
    if (d->kind!=N_FUNC) {
        if (d->type && d->type->name) fprintf(out,"%s ",d->type->name);
        fputs(index_name(d),out);
        return;
    }
    if (d->body) span.end = d->body->span.start;
    while (span.end>span.start && isspace((unsigned char)text[span.end-1])) --span.end;
    fwrite(text+span.start,1,span.end-span.start,out);
    if (node_extra(d)->type_args) {
        fputs("\n\nType arguments ",out);
        for (Node *p=node_extra(d)->type_args; p; p=p->next) {
            if (p!=node_extra(d)->type_args) fputs(", ",out);
            index_type(out,p->type);
        }
    }
    size_t end=span.start;
    while (end && (text[end-1]==' ' || text[end-1]=='\t')) --end;
    size_t first=end;
    while (first && text[first-1]=='\n') {
        size_t start=first-1;
        while (start && text[start-1]!='\n') --start;
        size_t at=start;
        while (at<first && (text[at]==' ' || text[at]=='\t')) ++at;
        if (at+1>=first || text[at]!='/' || text[at+1]!='/') break;
        first=start;
    }
    if (first!=end) fputs("\n\n",out);
    while (first<end) {
        size_t next=first;
        while (next<end && text[next]!='\n') ++next;
        while (first<next && isspace((unsigned char)text[first])) ++first;
        first+=2;
        while (first<next && isspace((unsigned char)text[first])) ++first;
        size_t stop=next;
        while (stop>first && isspace((unsigned char)text[stop-1])) --stop;
        fwrite(text+first,1,stop-first,out);
        first=next+1;
        if (first<end) fputc('\n',out);
    }
}

static void publish(FILE *out, Request *r, Context *ctx, Point *map, const char *path, Program *p) {
    if (r->method==DIAGNOSTIC) fputs("\"result\":{\"kind\":\"full\",\"items\":[",out);
    else {
        fputs("\"method\":\"textDocument/publishDiagnostics\",\"params\":{\"uri\":",out);
        json_string(out,r->strings[URI]);
        if (r->has[REVISION]) fprintf(out,",\"version\":%d",r->number[REVISION]);
        if (p) fprintf(out,",\"c100\":{\"syntax_reused\":%u,\"semantic_reused\":%u,"
                          "\"semantic_checked\":%u,\"proof_reused\":%u,\"reused\":%u}",
                       ctx->parsed_reused,ctx->semantic_reused,ctx->semantic_checked,
                       ctx->proof_reused,p->reused);
        fputs(",\"diagnostics\":[",out);
    }
    bool first=true;
    for (Diagnostic *d=ctx->diagnostics; d; d=d->next) {
        if (!d->span.source) continue;
        bool imported=ctx->modules ? d->span.source!=ctx->modules->source :
                                    strcmp(d->span.source->path,path)!=0;
        if (imported && !r->server->root) continue;
        if (!first) fputc(',',out);
        first=false;
        fputs("{\"range\":",out);
        range(out,map,imported ? (Span){0} : d->span);
        fputs(",\"severity\":1,\"source\":\"c100\",\"code\":",out);
        json_string(out,d->code);
        fputs(",\"message\":",out);
        json_string(out,d->message);
        if (imported) {
            char resolved[PATH_MAX];
            const char *file=d->span.source->path;
            fputs(",\"relatedInformation\":[{\"location\":{\"uri\":",out);
            file_uri(out,realpath(file,resolved) ? resolved : file);
            fputs(",\"range\":",out);
            range(out,NULL,d->span);
            fputs("},\"message\":",out);
            json_string(out,d->message);
            fputs("}]",out);
        }
        fputc('}',out);
    }
    fputs("]}",out);
}

static bool symbols(FILE *out, Server *s, Request *r, Context *ctx, Document *doc, Point *map) {
    if (!ctx->errors && ctx->modules) index_symbols(ctx->modules,collect,r);
    if (r->failed) return false;
    if (r->count) {
        qsort(r->symbols,r->count,sizeof *r->symbols,compare);
        unsigned n=1;
        for (unsigned i=1; i<r->count; ++i) {
            if (compare(r->symbols+n-1,r->symbols+i)) r->symbols[n++]=r->symbols[i];
        }
        r->count=n;
        r->selected=arena_alloc(ctx,n*sizeof *r->selected);
    }
    Outcome result=evaluate_lsp_buffer(s->select,(unsigned char *)doc->text,doc->size,false,
                                      UINT64_C(3000000000),&s->io);
    if (result.trap || result.value) return false;
    if (r->method==HOVER) {
        if (!r->sent) { fputs("\"result\":null",out); return true; }
        Symbol *chosen = &r->symbols[r->selected[0]];
        char *value=NULL;
        size_t len=0;
        FILE *tmp=open_memstream(&value,&len);
        if (!tmp) return false;
        hover(tmp,chosen);
        if (fclose(tmp)) { free(value); return false; }
        fputs("\"result\":{\"contents\":{\"kind\":\"plaintext\",\"value\":",out);
        json_string(out,value);
        free(value);
        fputs("},\"range\":",out);
        range(out,map,chosen->node->span);
        fputc('}',out);
        return true;
    }
    fputs("\"result\":[",out);
    bool first=true;
    for (unsigned i=0; i<r->sent; ++i) {
        Symbol *item=&r->symbols[r->selected[i]];
        unsigned code=declaration(item);
        if (r->method==SYMBOLS && code<2) continue;
        if (!first) fputc(',',out);
        first=false;
        if (r->method==SYMBOLS) {
            fputs("{\"name\":",out);
            json_string(out,index_name(item->decl));
            fprintf(out,",\"kind\":%u,\"selectionRange\":",code);
            range(out,map,item->node->span);
            fputs(",\"range\":",out);
            range(out,map,item->node->span);
        } else {
            Span span=(r->method==DEFINITION ? item->decl : item->node)->span;
            fputs("{\"uri\":",out);
            Point *points=map;
            if (span.source==ctx->modules->source) json_string(out,doc->uri);
            else {
                char path[PATH_MAX];
                file_uri(out,realpath(span.source->path,path) ? path : span.source->path);
                points=positions(ctx,span.source->data,span.source->length);
            }
            fputs(",\"range\":",out);
            range(out,points,span);
        }
        fputc('}',out);
    }
    fputc(']',out);
    return true;
}

static void drop(Server *s, Document *doc) {
    s->bytes-=doc->size;
    free(doc->uri);
    free(doc->text);
    *doc=(Document){0};
}

static void failure(FILE *, int code, const char *message);

/* The disk plan has its own arena. Only the editor's root bytes and the
 * imports read by the compiler contribute to the checked revision. */
static bool analyze(FILE *out, Server *s, Request *r, Context *ctx, Document *doc,
                    const char *path, const char *text, size_t size, bool update, Program **accepted) {
    Context plan={0};
    Options opts={.file=path,.timeout=-1,.live_project=s->root,.executable=s->root!=NULL};
    bool valid=true;
    if (s->root) valid=!project_entry(&plan,&plan,&opts,s->root,s->locks);
    char *data=NULL;
    size_t length=0;
    FILE *reply=s->root ? open_memstream(&data,&length) : out;
    if (!reply) { context_free(&plan); return false; }
    bool ok=true;
    Program *program=NULL;
    if (valid) {
        opts.overlay=source_text(ctx,path,text,size);
        /* Always reread imports. Only the last accepted snapshot can
         * serve as a baseline, never as the answer to a new request. */
        if (s->recent==doc) {
            opts.previous=&s->previous;
            opts.cache=s->program;
            ctx->baseline=s->previous.modules;
        }
        if (opts.overlay) program=compile(ctx,&opts,NULL);
        ctx->baseline=NULL;
        valid=!ctx->failed;
        if (valid) {
            /* A clean diagnostics response contains no ranges. Avoid
             * retaining a UTF-16 position table in every such snapshot. */
            Point *map=(!update && r->method!=DIAGNOSTIC) || ctx->diagnostics ?
                positions(ctx,text,size) : NULL;
            if (update || r->method==DIAGNOSTIC) publish(reply,r,ctx,map,path,program);
            else ok=symbols(reply,s,r,ctx,doc,map);
        }
    }
    if (s->root) {
        /* Recheck after rendering, before any reply or baseline escapes.
         * Invalid UTF-8 and parse failures can occur before an imported
         * source is attached to the module list. Check those bytes too. */
        if (fclose(reply)) ok=false;
        char actual[PATH_MAX];
        valid=valid && realpath(opts.file,actual) && !strcmp(actual,path) &&
              (program ? project_entry_current(ctx,&opts) : project_rejection_current(ctx,&opts));
        if (valid && !program) {
            Source *last=NULL;
            for (Diagnostic *d=ctx->diagnostics; d; d=d->next) {
                Source *src=d->span.source;
                if (!src || src==last || src==opts.overlay ||
                    (!opts.overlay && !strcmp(src->path,path))) continue;
                if (!source_current(src)) { valid=false; break; }
                last=src;
            }
        }
        context_free(&plan);
        if (ok && valid && fwrite(data,1,length,out)!=length) ok=false;
        free(data);
        if (!valid) {
            if (!update) failure(out,-32801,"Project inputs unavailable or changed");
            else {
                /* Keep a valid edit batch in sync even during an atomic
                 * file replacement. Never mark this version checked. */
                fputs("\"method\":\"textDocument/publishDiagnostics\",\"params\":{\"uri\":",out);
                json_string(out,r->strings[URI]);
                fprintf(out,",\"version\":%d,\"diagnostics\":[{\"range\":",r->number[REVISION]);
                Point start={0};
                range(out,&start,(Span){0});
                fputs(",\"severity\":1,\"source\":\"c100\",\"message\":"
                      "\"Project inputs unavailable or changed\"}]}",out);
            }
            return true;
        }
    }
    *accepted=program;
    return ok && valid;
}

static bool document(FILE *out, Server *s, Request *r, Context *ctx, bool *silent) {
    char path[PATH_MAX];
    if (!filepath(r->strings[URI],path) || (s->root && strcmp(path,s->entry))) return false;
    Document *doc=lookup(s,r->strings[URI],r->method==OPEN);
    if (r->method==CLOSE) {
        if (s->root && !doc) return false;
        if (doc) drop(s,doc);
        if (doc && s->recent==doc) {
            s->previous.pool=NULL;
            context_free(&s->previous);
            s->recent=NULL;
            s->program=NULL;
        }
        arena_pool_trim(&s->pool,0);
        publish(out,r,ctx,NULL,path,NULL);
        return true;
    }
    bool update=r->method==OPEN || r->method==CHANGE;
    if (!doc) return false;
    if (update && doc->uri && doc->version>=r->number[REVISION]) {
        *silent=true;
        return true;
    }
    if (r->method==CHANGE) {
        if (doc!=r->base || !r->staged) return false;
        free(r->strings[TEXT]);
        r->strings[TEXT]=r->staged;
        r->text_size=r->size;
        r->staged=NULL;
    }
    if (update && (r->text_size>MAX_DOCUMENT || s->bytes-doc->size+r->text_size>MAX_TEXT)) return false;
    char *text=update ? r->strings[TEXT] : doc->text;
    size_t size=update ? r->text_size : doc->size;
    if (s->root && !update && r->has[REVISION] && r->number[REVISION]!=doc->version) {
        failure(out,-32801,"Document version changed");
        return true;
    }
    Program *program=NULL;
    if (!analyze(out,s,r,ctx,doc,path,text,size,update,&program)) return false;
    if (!update) return true;
    if (program && ctx->arena_bytes<=MAX_RETAINED) {
        context_free(&s->previous);
        s->previous=*ctx;
        *ctx=(Context){0};
        s->program=program;
        s->recent=doc;
    }
    drop(s,doc);
    *doc=(Document){r->strings[URI],text,size,r->number[REVISION]};
    r->strings[URI]=r->strings[TEXT]=NULL;
    s->bytes+=size;
    return true;
}

static bool discover(FILE *out, Request *r) {
    char *argv[8]={"/proc/self/exe",(char *)words[r->method]+5,"--json"};
    char target[4110];
    int n=3;
    if (r->has[TARGET]) {
        snprintf(target,sizeof target,"--target=%s",r->strings[TARGET]);
        argv[n++]=target;
    }
    if (r->has[QUERY]) { argv[n++]="--"; argv[n++]=r->strings[QUERY]; }
    bool rejected;
    char *data=compiler_query(argv,&rejected);
    if (!data) return false;
    fprintf(out,"\"result\":%s",data);
    free(data);
    return true;
}

static void failure(FILE *out, int code, const char *message) {
    fprintf(out,"\"error\":{\"code\":%d,\"message\":\"%s\"}",code,message);
}

static int respond(Server *s, Request *r) {
    s->io.data=r;
    if (r->length>=4096) {
        Outcome pre=evaluate_lsp_buffer(s->prefetch,(unsigned char *)r->raw,r->length,false,
                                        UINT64_C(4000000000),&s->io);
        if (pre.trap && r->cached) return 2;
    }
    Outcome status=evaluate_lsp_buffer(s->process,(unsigned char *)r->raw,r->length,true,
                                       UINT64_C(4000000000),&s->io);
    r->method=status.trap ? INVALID : (unsigned)status.value;
    if (!r->method) return -1;
    if (r->method==EXIT) return s->shutdown ? 0 : 1;
    if (s->shutdown) {
        if (!r->has[ID]) return -1;
        r->method=INVALID;
    }
    char *data=NULL;
    size_t length=0;
    FILE *out=open_memstream(&data,&length);
    if (!out) return 2;
    bool silent=false;
    fputs("{\"jsonrpc\":\"2.0\",",out);
    if (r->method==PARSE_ERROR || r->method==INVALID) fputs("\"id\":null,",out);
    else if (r->has[ID]) {
        fputs("\"id\":",out);
        fwrite(r->raw+r->begin,1,r->end-r->begin,out);
        fputc(',',out);
    }
    switch (r->method) {
    case INIT:
        fputs("\"result\":{\"capabilities\":{\"textDocumentSync\":2,\"positionEncoding\":\"utf-16\","
              "\"documentSymbolProvider\":true,\"hoverProvider\":true,\"referencesProvider\":true,"
              "\"definitionProvider\":true,",out);
        if (s->root) fputs("\"diagnosticProvider\":{\"interFileDependencies\":true,"
                           "\"workspaceDiagnostics\":false},",out);
        fputs("\"experimental\":{\"c100\":{\"schema\":1,\"methods\":["
              "\"c100/search\",\"c100/describe\",\"c100/examples\",\"c100/capabilities\"]}}}}",out);
        break;
    case SHUTDOWN: fputs("\"result\":null",out); s->shutdown=true; break;
    case PARSE_ERROR: failure(out,-32700,"Parse error"); break;
    case INVALID: failure(out,-32600,"Invalid request"); break;
    case UNKNOWN: failure(out,-32601,"Method not found"); break;
    case SEARCH: case DESCRIBE: case EXAMPLES: case CAPS:
        if (!discover(out,r)) failure(out,-32603,"Library query failed");
        break;
    default: {
        Context ctx={.pool=&s->pool};
        if (r->method==BAD_PARAMS || !document(out,s,r,&ctx,&silent)) {
            if (r->has[ID]) failure(out,-32602,"Invalid document, position or parameters");
            else fputs("\"method\":\"window/logMessage\",\"params\":{\"type\":1,\"message\":\"Invalid document update\"}",out);
        }
        context_free(&ctx);
        /* Spare slabs count against the same cap as the active snapshot. */
        arena_pool_trim(&s->pool,MAX_RETAINED-s->previous.arena_bytes);
        break;
    }
    }
    fputc('}',out);
    bool ok=!ferror(out);
    if (fclose(out)) ok=false;
    if (ok && !silent) ok=printf("Content-Length: %zu\r\n\r\n",length)>0 &&
        fwrite(data,1,length,stdout)==length && !fflush(stdout);
    free(data);
    return ok ? -1 : 2;
}

static int frame(Request *r) {
    char line[4096];
    bool length=false;
    for (unsigned n=0; ; ++n) {
        if (n>=32) return 2;
        if (!fgets(line,sizeof line,stdin)) return !n && feof(stdin) ? 0 : 2;
        if (!strchr(line,'\n')) return 2;
        if (!strcmp(line,"\r\n") || !strcmp(line,"\n")) break;
        char *colon=strchr(line,':');
        if (!colon) return 2;
        *colon++=0;
        if (strcasecmp(line,"Content-Length")) continue;
        while (*colon==' ' || *colon=='\t') ++colon;
        if (length || !isdigit((unsigned char)*colon)) return 2;
        char *end;
        errno=0;
        unsigned long size=strtoul(colon,&end,10);
        if (errno || size>LSP_MAX_FRAME || end[strspn(end," \t\r\n")]) return 2;
        length=true;
        r->length=size;
    }
    if (!length) return 2;
    r->raw=calloc(r->length+1,1);
    r->buffer=malloc(r->length+1);
    if (!r->raw || !r->buffer || fread(r->raw,1,r->length,stdin)!=r->length) return 2;
    return -1;
}

int lsp_server(Context *ctx, char *root, const char *locks) {
    static const ToolService api[]={
        [CLEAR]={"io_clear",0}, [BYTE]={"io_byte",1}, [SYMBOL]={"io_symbol",0},
        [SAVE]={"io_save",2}, [NUMBER]={"io_number",3}, [GET]={"io_get",1},
        [SYM]={"io_sym",2}, [SAME]={"io_same",2}, [SEND]={"io_send",1},
        [RESET_TEXT]={"io_clear_change",0}, [BEGIN_CHANGES]={"io_begin_changes",0},
        [OFFSET]={"io_offset",2}, [UNITS]={"io_units",2}, [SPLICE]={"io_splice",2},
        [COPY_RUN]={"io_copy_run",5}, [CACHE]={"io_cache",2}, {0}
    };
    Server s={.root=root,.locks=locks,.io={.invoke=invoke_service}};
    if (root) {
        Context plan={0};
        Options opts={.live_project=root};
        bool ready=!project_entry(&plan,&plan,&opts,root,locks) && realpath(opts.file,s.entry);
        context_free(&plan);
        if (!ready) { fputs("c100 lsp: project entry unavailable\n",stderr); return 2; }
    }
    if (!load_tool(ctx,"../tools/lsp.c100",api,&s.io)) return 2;
    s.prefetch=find_function(ctx,"prefetch");
    s.process=find_function(ctx,"process");
    s.select=find_function(ctx,"select_symbols");
    if (!s.prefetch || !s.process || !s.select) return 2;
    int rc=-1;
    while (rc<0) {
        Request r={.server=&s};
        rc=frame(&r);
        if (rc<0) rc=respond(&s,&r);
        for (unsigned i=0; i<LIMIT; ++i) free(r.strings[i]);
        free(r.staged);
        free(r.raw);
        free(r.buffer);
        free(r.cached);
        free(r.symbols);
    }
    s.previous.pool=NULL;
    context_free(&s.previous);
    arena_pool_trim(&s.pool,0);
    for (unsigned i=0; i<MAX_OPEN; ++i) drop(&s,&s.docs[i]);
    return rc;
}
