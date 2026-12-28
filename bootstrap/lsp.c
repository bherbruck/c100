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
enum { MAX_FRAME=2000000, MAX_OPEN=64, MAX_TEXT=16*1024*1024, MAX_SYMBOLS=200000 };
enum { CLEAR=1, BYTE, SYMBOL, SAVE, NUMBER, GET, SYM, SAME, SEND, RESET_TEXT };
enum { INIT=1, SHUTDOWN, EXIT, OPEN, CHANGE, CLOSE, SYMBOLS, HOVER, DEFINITION,
       REFERENCES, SEARCH, DESCRIBE, EXAMPLES, CAPS, RPC, VERSION, METHOD, ID,
       PARAMS, DOCUMENT, URI, TEXT, REVISION, CHANGES, POSITION, LINE, CHARACTER,
       CONTEXT, INCLUDE, QUERY, TARGET, RANGE, LIMIT };
enum { PARSE_ERROR=40, INVALID, UNKNOWN, BAD_PARAMS };
static const char *const words[LIMIT] = {
    NULL,"initialize","shutdown","exit","textDocument/didOpen","textDocument/didChange",
    "textDocument/didClose","textDocument/documentSymbol","textDocument/hover",
    "textDocument/definition","textDocument/references","c100/search","c100/describe",
    "c100/examples","c100/capabilities","jsonrpc","2.0","method","id","params",
    "textDocument","uri","text","version","contentChanges","position","line",
    "character","context","includeDeclaration","query","target","range"
};
typedef struct {
    char *uri, *text;
    size_t size;
    int version;
} Document;
typedef struct { Node *node, *decl; } Symbol;
typedef struct {
    char *raw, *buffer, *strings[LIMIT];
    size_t length, used, text_size, begin, end;
    int number[LIMIT];
    bool has[LIMIT], failed;
    unsigned method, count, capacity, sent;
    Symbol *symbols;
    unsigned *selected;
} Request;

typedef struct {
    Document docs[MAX_OPEN];
    size_t bytes;
    bool shutdown;
    ToolIO io;
    Node *process, *select;
} Server;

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

static uint32_t invoke_service(void *data, unsigned op, const uint64_t *args) {
    Request *r = data;
    unsigned i = op==CLEAR || op==SYMBOL || op==RESET_TEXT ? 0 : (unsigned)args[0];
    switch (op) {
    case RESET_TEXT:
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
    case SYMBOL:
        if (memchr(r->buffer,0,r->used)) return 0;
        for (i=1; i<LIMIT; ++i) if (!strcmp(words[i],r->buffer)) return i;
        return 0;
    case SAVE:
        if (i>=LIMIT || r->has[i]) return 1;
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

/* One position per source byte permits constant-time range rendering,
 * including large symbol lists on the same line. */
typedef struct { unsigned line, column; } Point;
static Point *positions(Context *ctx, const char *text, size_t size) {
    Point *map = arena_alloc(ctx,(size+1)*sizeof *map);
    Point p = {0};
    for (size_t i=0; i<size; ++i) {
        unsigned char c = (unsigned char)text[i];
        map[i] = p;
        if (c==13 && i+1<size && text[i+1]==10) continue;
        if (c==10 || c==13) { p.line++; p.column=0; }
        else if ((c & 192)!=128) p.column += c>=240 ? 2 : 1;
    }
    map[size] = p;
    return map;
}

static void range(FILE *out, Point *map, Span span) {
    Point a = map[span.start], b = map[span.end];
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
    if (d->type_args) {
        fputs("\n\nType arguments ",out);
        for (Node *p=d->type_args; p; p=p->next) {
            if (p!=d->type_args) fputs(", ",out);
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

static void publish(FILE *out, Request *r, Context *ctx, Point *map, const char *path) {
    fputs("\"method\":\"textDocument/publishDiagnostics\",\"params\":{\"uri\":",out);
    json_string(out,r->strings[URI]);
    if (r->has[REVISION]) fprintf(out,",\"version\":%d",r->number[REVISION]);
    fputs(",\"diagnostics\":[",out);
    bool first=true;
    for (Diagnostic *d=ctx->diagnostics; d; d=d->next) {
        if (!d->span.source || strcmp(d->span.source->path,path)) continue;
        if (!first) fputc(',',out);
        first=false;
        fputs("{\"range\":",out);
        range(out,map,d->span);
        fputs(",\"severity\":1,\"source\":\"c100\",\"code\":",out);
        json_string(out,d->code);
        fputs(",\"message\":",out);
        json_string(out,d->message);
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
    Outcome result=evaluate_tool_bytes(s->select,(unsigned char *)doc->text,doc->size,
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

static bool document(FILE *out, Server *s, Request *r, Context *ctx, bool *silent) {
    char path[PATH_MAX];
    if (!filepath(r->strings[URI],path)) return false;
    Document *doc=NULL, *empty=NULL;
    for (unsigned i=0; i<MAX_OPEN; ++i) {
        Document *d=&s->docs[i];
        if (!d->uri) empty=d;
        else if (!strcmp(d->uri,r->strings[URI])) doc=d;
    }
    if (r->method==CLOSE) {
        if (doc) drop(s,doc);
        publish(out,r,ctx,NULL,path);
        return true;
    }
    bool update=r->method==OPEN || r->method==CHANGE;
    if (!doc && r->method!=OPEN) return false;
    if (update && doc && doc->version>=r->number[REVISION]) {
        *silent=true;
        return true;
    }
    if (!doc) doc=empty;
    if (!doc || (update && s->bytes-doc->size+r->text_size>MAX_TEXT)) return false;
    char *text=update ? r->strings[TEXT] : doc->text;
    size_t size=update ? r->text_size : doc->size;
    Point *map=positions(ctx,text,size);
    Source *src=source_text(ctx,path,text,size);
    Options opts={.file=path,.overlay=src,.timeout=-1};
    if (src) compile(ctx,&opts,NULL);
    if (ctx->failed) return false;
    if (!update) return symbols(out,s,r,ctx,doc,map);
    publish(out,r,ctx,map,path);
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
    Outcome status=evaluate_tool_buffer(s->process,(unsigned char *)r->raw,r->length,
                                       r->length ? r->length : 1,UINT64_C(4000000000),&s->io);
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
        fputs("\"result\":{\"capabilities\":{\"textDocumentSync\":1,\"positionEncoding\":\"utf-16\","
              "\"documentSymbolProvider\":true,\"hoverProvider\":true,\"referencesProvider\":true,"
              "\"definitionProvider\":true,\"experimental\":{\"c100\":{\"schema\":1,\"methods\":["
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
        Context ctx={0};
        if (r->method==BAD_PARAMS || !document(out,s,r,&ctx,&silent)) {
            if (r->has[ID]) failure(out,-32602,"Invalid document, position or parameters");
            else fputs("\"method\":\"window/logMessage\",\"params\":{\"type\":1,\"message\":\"Invalid document update\"}",out);
        }
        context_free(&ctx);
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
        if (errno || size>MAX_FRAME || end[strspn(end," \t\r\n")]) return 2;
        length=true;
        r->length=size;
    }
    if (!length) return 2;
    r->raw=calloc(r->length+1,1);
    r->buffer=malloc(r->length+1);
    if (!r->raw || !r->buffer || fread(r->raw,1,r->length,stdin)!=r->length) return 2;
    return -1;
}

int lsp_server(Context *ctx) {
    static const ToolService api[]={
        [CLEAR]={"io_clear",0}, [BYTE]={"io_byte",1}, [SYMBOL]={"io_symbol",0},
        [SAVE]={"io_save",1}, [NUMBER]={"io_number",3}, [GET]={"io_get",1},
        [SYM]={"io_sym",2}, [SAME]={"io_same",2}, [SEND]={"io_send",1},
        [RESET_TEXT]={"io_clear_change",0}, {0}
    };
    Server s={.io={.invoke=invoke_service}};
    if (!load_tool(ctx,"../tools/lsp.c100",api,&s.io)) return 2;
    s.process=find_function(ctx,"process");
    s.select=find_function(ctx,"select_symbols");
    if (!s.process || !s.select) return 2;
    int rc=-1;
    while (rc<0) {
        Request r={0};
        rc=frame(&r);
        if (rc<0) rc=respond(&s,&r);
        for (unsigned i=0; i<LIMIT; ++i) free(r.strings[i]);
        free(r.raw);
        free(r.buffer);
        free(r.symbols);
    }
    for (unsigned i=0; i<MAX_OPEN; ++i) drop(&s,&s.docs[i]);
    return rc;
}
