#define _XOPEN_SOURCE 700
#include "tool.h"
#include <errno.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* A trusted checkout supplies the policy in tools/ci.c100. Keep the host
 * surface finite. Validate prerequisites and coverage before dispatch. */
typedef struct {
    const char *name;
    unsigned required;
    bool offline;
    char *argv[12];
} Step;

enum { STEPS=17 };
typedef struct { unsigned count, seen, order[STEPS]; bool invalid; Step *table; } Plan;

static uint32_t enqueue(void *data, unsigned op, const uint64_t *args) {
    Plan *p=data;
    uint64_t n=args[0];
    if (op!=1 || n>=STEPS || p->invalid || (p->seen & (1u<<n)) ||
        (p->table[n].required & ~p->seen)) {
        p->invalid=true;
        return 2;
    }
    p->order[p->count++]=(unsigned)n;
    p->seen|=1u<<n;
    return 0;
}

#define BIN "build/c100"
#define NEED(n) (1u<<(n))
#define ROUND(stage) {"rounding-" stage,NEED(5),true,{"build/" stage,"check","tools/rounding.c100","--root",".","--json"}}

int ci_tool(Context *ctx, bool list) {
    char proof[96]="<private>/midpoint.cert";
    Step table[STEPS]={
        {"manifest",0,true,{BIN,"package","--check-manifest"}},
        {"rebuild",NEED(0),false,{BIN,"rebuild"}},
        {"incremental",NEED(1),false,{BIN,"rebuild"}},
        {"instrument",NEED(2),false,{BIN,"rebuild","--sanitize"}},
        {"sanitize",NEED(3),false,{BIN "-sanitize","test"}},
        {"bootstrap",NEED(2),false,{BIN,"bootstrap","--verify"}},
        ROUND("c100"), ROUND("stage1"), ROUND("stage2"), ROUND("stage3"),
        {"acceptance",NEED(5),false,{BIN,"test","--stage","all"}},
        {"examples",NEED(2),true,{BIN,"test","--examples"}},
        {"fuzz",NEED(2),true,{BIN,"fuzz","examples/midpoint.c100","midpoint","--runs","1000"}},
        {"issue",NEED(2),true,{BIN,"prove","examples/midpoint.c100","--strict","--certify","midpoint","-o",proof}},
        {"replay",NEED(13),true,{BIN,"replay-proof","examples/midpoint.c100","midpoint",proof}},
        {"distribution",NEED(15)-1,false,{BIN,"dist"}},
        {"reproduce",NEED(15),false,{BIN,"dist","--check"}}
    };
    static const ToolService api[]={{0},{"io_enqueue",1},{0}};
    Plan plan={.table=table};
    ToolIO io={.data=&plan,.invoke=enqueue};
    char exe[PATH_MAX],local[PATH_MAX];
    struct stat st;
    if (!realpath("/proc/self/exe",exe) || !realpath(BIN,local) ||
        strcmp(exe,local) || lstat("build",&st) || !S_ISDIR(st.st_mode) ||
        lstat(BIN,&st) || !S_ISREG(st.st_mode)) {
        fputs("c100 ci: run build/c100 ci from its trusted source root\n",stderr);
        return 2;
    }
    if (run_tool(ctx,"../tools/ci.c100",api,&io) || plan.invalid || plan.count!=STEPS) {
        fputs("c100 ci: invalid or incomplete plan\n",stderr);
        return 2;
    }
    if (list) {
        for (unsigned i=0;i<plan.count;i++) puts(table[plan.order[i]].name);
        return fflush(stdout) || ferror(stdout) ? 2 : 0;
    }
    const char *path=getenv("PATH");
    char *saved=path ? arena_str(ctx,path) : NULL;
    char dir[]="build/.ci-XXXXXX";
    if (setenv("LC_ALL","C",1) || !mkdtemp(dir)) return 2;
    snprintf(proof,sizeof proof,"%s/midpoint.cert",dir);
    int status=0;
    for (unsigned i=0;i<plan.count;i++) {
        unsigned id=plan.order[i];
        Step *s=&table[id];
        fprintf(stderr,"c100 ci [%u/%u] %s\n",i+1,plan.count,s->name);
        if ((s->offline ? setenv("PATH","",1) :
             saved ? setenv("PATH",saved,1) : unsetenv("PATH")) ||
            (id==4 && setenv("ASAN_OPTIONS","detect_leaks=1",0))) {
            status=2;
            break;
        }
        status=spawn_tool(s->argv);
        if (status) break;
    }
    if (unlink(proof) && errno!=ENOENT) status=2;
    if (rmdir(dir)) status=2;
    if (status) fputs("c100 ci: checks failed\n",stderr);
    return status ? (status==1 ? 1 : 2) : 0;
}
