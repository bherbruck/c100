#define _GNU_SOURCE
#include "tool.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

/* The C100 tool validates each request, identifies its method and checks
 * the arguments. Only these interned names and read-only commands exist at
 * the host boundary. No user argument ever selects a subprocess or option. */
enum { LINE_LIMIT=65536, FIELD_LIMIT=4096, RESULT_LIMIT=16*1024*1024 };
enum { CLEAR=1, BYTE, SYMBOL, STORE, ID };
enum { PARSE_ERROR=1, INVALID, NO_METHOD, BAD_PARAMS, INIT=11, PING, LIST,
       CHECK_TOOL=15, PROVE_TOOL, INDEX_TOOL, SEARCH, DESCRIBE, EXAMPLES, CAPABILITIES };
static const char *const words[] = {
    NULL,"jsonrpc","2.0","method","id","params","name","arguments","file",
    "query","target","initialize","ping","tools/list","tools/call",
    "c100_check","c100_prove","c100_index","c100_search","c100_describe",
    "c100_examples","c100_capabilities",NULL
};
static const char *const fields[] = {
    [CHECK_TOOL]="file",[PROVE_TOOL]="file",[INDEX_TOOL]="file",
    [SEARCH]="query",[DESCRIBE]="id",[EXAMPLES]="id",[CAPABILITIES]=NULL
};

typedef struct {
    size_t size, length, begin, end;
    char text[FIELD_LIMIT+1], argument[FIELD_LIMIT+1], target[FIELD_LIMIT+1];
} Request;

static uint32_t service(void *data, unsigned op, const uint64_t *args) {
    Request *r = data;
    switch (op) {
    case CLEAR: r->length=0; r->text[0]=0; return 0;
    case BYTE:
        if (!args[0] || args[0]>255 || r->length==FIELD_LIMIT) return 1;
        r->text[r->length++] = (char)args[0];
        r->text[r->length] = 0;
        return 0;
    case SYMBOL:
        for (unsigned i=1; words[i]; ++i) if (!strcmp(words[i],r->text)) return i;
        return 0;
    case STORE: {
        char *out = args[0]==1 ? r->argument : args[0]==2 ? r->target : NULL;
        if (!out || *out || !fixture_text((const unsigned char *)r->text,r->length)) return 1;
        memcpy(out,r->text,r->length+1);
        return 0;
    }
    case ID:
        if (r->end || args[0]>=args[1] || args[1]>r->size) return 1;
        r->begin = args[0];
        r->end = args[1];
        return 0;
    }
    return 1;
}

static void list_tools(void) {
    fputs("{\"tools\":[",stdout);
    for (unsigned i=CHECK_TOOL; i<=CAPABILITIES; ++i) {
        if (i!=CHECK_TOOL) putchar(',');
        printf("{\"name\":\"%s\",\"description\":\"C100 %s query\","
               "\"inputSchema\":{\"type\":\"object\",\"properties\":{",words[i],words[i]+5);
        if (fields[i]) printf("\"%s\":{\"type\":\"string\"}",fields[i]);
        if (i>=SEARCH) printf("%s\"target\":{\"type\":\"string\"}",fields[i] ? "," : "");
        fputs("},\"required\":[",stdout);
        if (fields[i]) json_string(stdout,fields[i]);
        fputs("],\"additionalProperties\":false},\"annotations\":{\"readOnlyHint\":true}}",stdout);
    }
    fputs("]}",stdout);
}

static bool project_file(const char *root, const char *name, char *path) {
    char joined[PATH_MAX];
    if (name[0]!='/') {
        int n = snprintf(joined,sizeof joined,"%s/%s",root,name);
        if (n<0 || (size_t)n>=sizeof joined) return false;
        name = joined;
    }
    if (!realpath(name,path)) return false;
    size_t len = strlen(path), n = strlen(root);
    struct stat st;
    return len>5 && !strcmp(path+len-5,".c100") && !strncmp(path,root,n) &&
           (n==1 || path[n]=='/') && !stat(path,&st) && S_ISREG(st.st_mode);
}

/* A fresh copy of the same compiler isolates project checks from the
 * server's installed tool services. Cap wall time and buffer the complete
 * one-line reply before publishing any part of the result. */
char *compiler_query(char **argv, bool *error) {
    int pipefd[2];
    if (pipe2(pipefd,O_CLOEXEC)) return NULL;
    pid_t child = fork();
    if (child==0) {
        int null = open("/dev/null",O_RDONLY);
        if (null<0 || dup2(null,STDIN_FILENO)<0 || dup2(pipefd[1],STDOUT_FILENO)<0) _exit(2);
        if (null!=STDIN_FILENO) close(null);
        alarm(20);
        execv(argv[0],argv);
        _exit(2);
    }
    close(pipefd[1]);
    if (child<0) { close(pipefd[0]); return NULL; }
    char *data = NULL;
    size_t cap = 0, used = 0;
    bool ok = false;
    while (used<=RESULT_LIMIT) {
        if (cap==used) {
            cap = cap ? cap*2 : 8192;
            if (cap>RESULT_LIMIT+1) cap = RESULT_LIMIT+1;
            char *next = realloc(data,cap);
            if (!next) break;
            data = next;
        }
        ssize_t got = read(pipefd[0],data+used,cap-used);
        if (got<0 && errno==EINTR) continue;
        if (got<0) break;
        if (got==0) { ok=true; break; }
        used += (size_t)got;
    }
    close(pipefd[0]);
    if (!ok) kill(child,SIGKILL);
    int status;
    pid_t done;
    do { done = waitpid(child,&status,0); } while (done<0 && errno==EINTR);
    if (!ok || done!=child || !WIFEXITED(status) || WEXITSTATUS(status)>1 || used<3 ||
        data[0]!='{' || data[used-2]!='}' || data[used-1]!='\n' ||
        memchr(data,'\n',used-1) || memchr(data,0,used)) {
        free(data);
        return NULL;
    }
    *error = WEXITSTATUS(status)!=0;
    data[used-1] = 0;
    return data;
}

static void failure(int code, const char *message) {
    printf("\"error\":{\"code\":%d,\"message\":",code);
    json_string(stdout,message);
    putchar('}');
}

static void dispatch(Request *r, unsigned code, char *root) {
    char *argv[9] = {"/proc/self/exe",(char *)words[code]+5};
    char path[PATH_MAX], target[FIELD_LIMIT+10];
    unsigned n = 2;
    if (code<SEARCH) {
        if (!project_file(root,r->argument,path)) {
            failure(-32602,"Expected a C100 file inside the project");
            return;
        }
        argv[n++] = path;
        argv[n++] = "--root";
        argv[n++] = root;
        if (code!=INDEX_TOOL) argv[n++] = "--json";
    } else {
        argv[n++] = "--json";
        if (*r->target) {
            snprintf(target,sizeof target,"--target=%s",r->target);
            argv[n++] = target;
        }
        if (fields[code]) {
            argv[n++] = "--";
            argv[n++] = r->argument;
        }
    }
    bool error = false;
    char *report = compiler_query(argv,&error);
    if (!report) { failure(-32603,"Compiler query failed or exceeded its limit"); return; }
    fputs("\"result\":{\"content\":[{\"type\":\"text\",\"text\":",stdout);
    json_string(stdout,report);
    printf("}],\"structuredContent\":%s,\"isError\":%s}",report,error?"true":"false");
    free(report);
}

static bool respond(Request *r, const unsigned char *line, unsigned code, char *root) {
    if (!code) return true;
    fputs("{\"jsonrpc\":\"2.0\",\"id\":",stdout);
    if (code<=INVALID || !r->end) fputs("null",stdout);
    else fwrite(line+r->begin,1,r->end-r->begin,stdout);
    putchar(',');
    switch (code) {
    case PARSE_ERROR: failure(-32700,"Parse error"); break;
    case INVALID: failure(-32600,"Invalid request"); break;
    case NO_METHOD: failure(-32601,"Method not found"); break;
    case BAD_PARAMS: failure(-32602,"Invalid tool or arguments"); break;
    case INIT:
        fputs("\"result\":{\"protocolVersion\":\"2025-06-18\",\"capabilities\":{\"tools\":{}},"
              "\"serverInfo\":{\"name\":\"c100\",\"version\":\"" C100_VERSION "\"}}",stdout);
        break;
    case PING: fputs("\"result\":{}",stdout); break;
    case LIST: fputs("\"result\":",stdout); list_tools(); break;
    default:
        if (code>=CHECK_TOOL && code<=CAPABILITIES) dispatch(r,code,root);
        else failure(-32603,"Internal error");
    }
    puts("}");
    return !fflush(stdout) && !ferror(stdout);
}

int mcp_server(Context *ctx, const char *directory) {
    static const ToolService api[] = {
        [CLEAR]={"io_clear",0}, [BYTE]={"io_byte",1}, [SYMBOL]={"io_symbol",0},
        [STORE]={"io_store",1}, [ID]={"io_id",2}, {0}
    };
    char root[PATH_MAX];
    struct stat st;
    if (!realpath(directory,root) || stat(root,&st) || !S_ISDIR(st.st_mode)) {
        fputs("c100 mcp: expected a project directory\n",stderr);
        return 2;
    }
    Request request = {0};
    ToolIO io = {.data=&request,.invoke=service};
    if (!load_tool(ctx,"../tools/mcp.c100",api,&io)) return 2;
    Node *process = find_function(ctx,"process");
    if (!process) return 2;
    unsigned char line[LINE_LIMIT];
    for (;;) {
        request = (Request){0};
        bool overflow = false;
        int c;
        while ((c=fgetc(stdin))!=EOF && c!='\n') {
            if (request.size<sizeof line) line[request.size++] = (unsigned char)c;
            else overflow = true;
        }
        if (ferror(stdin)) return 2;
        if (!request.size && c==EOF) return 0;
        unsigned code = INVALID;
        if (!overflow) {
            Outcome out = evaluate_tool_buffer(process,line,request.size,FIELD_LIMIT,
                                                UINT64_C(200000000),&io);
            if (!out.trap && out.value<=CAPABILITIES) code = (unsigned)out.value;
        }
        if (!respond(&request,line,code,root)) return 2;
    }
}
