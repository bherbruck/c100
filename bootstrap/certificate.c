#define _POSIX_C_SOURCE 200809L
#include "tool.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* Only the elaborated program supplies the goal. No name lookup, type,
 * axiom, source offset or verdict in the artifact can establish a premise. */
enum { GOAL=1, STEP, CAP=8192 };
typedef struct {
    unsigned width, divisor;
    unsigned steps[5][4];
} ProofData;

static bool op(Node *n, const char *name) {
    return n && n->kind==N_BINARY && !strcmp(n->name,name);
}

static bool ref(Node *n, Node *param) {
    return n && n->kind==N_ID && n->binding==param &&
        (param || !strcmp(n->name,"result"));
}

/* Recognize the entire function, including the order and number of
 * clauses and statements. x and y denote binders, not textual names. */
static bool reconstruct(Node *fn, ProofData *d) {
    if (!fn || fn->type_params || fn->generic_origin || (fn->flags & F_ASYNC) ||
        !fn->params || !fn->params->next || fn->params->next->next) return false;
    Node *x=fn->params,*y=x->next;
    Type *t=fn->type->elem;
    if (t->kind!=TY_INT || t->is_signed || (t->bits!=8 && t->bits!=16 && t->bits!=32) ||
        !same_type(t,x->type) || !same_type(t,y->type)) return false;
    Node *req=fn->clauses;
    if (!req || req->kind!=N_REQUIRES || !op(req->left,"<=") ||
        !ref(req->left->left,x) || !ref(req->left->right,y)) return false;
    Node *post=req->next;
    if (!post || post->kind!=N_ENSURES || post->next || !op(post->left,"&&")) return false;
    Node *lower=post->left->left, *upper=post->left->right;
    if (!op(lower,"<=") || !ref(lower->left,x) || !ref(lower->right,NULL) ||
        !op(upper,"<=") || !ref(upper->left,NULL) || !ref(upper->right,y)) return false;
    Node *stmt=fn->body ? fn->body->body : NULL;
    if (!stmt || stmt->next || stmt->kind!=N_RETURN || !op(stmt->left,"+") ||
        !ref(stmt->left->left,x)) return false;
    Node *div=stmt->left->right;
    if (!op(div,"/") || !op(div->left,"-") || !ref(div->left->left,y) ||
        !ref(div->left->right,x) || div->right->kind!=N_INT ||
        !same_type(t,div->right->type) || !same_type(t,div->type) ||
        !same_type(t,div->left->type) || !same_type(t,stmt->left->type) ||
        !div->right->value || div->right->value>INT32_MAX) return false;
    d->width=t->bits;
    d->divisor=(unsigned)div->right->value;
    return true;
}

static uint32_t read_fact(void *data, unsigned id, const uint64_t *args) {
    ProofData *d=data;
    if (id==GOAL) {
        if (args[0]==0) return d->width;
        if (args[0]==1) return d->divisor;
        if (args[0]==2) return 1;
    }
    if (id==STEP && args[0]<5 && args[1]<4) return d->steps[args[0]][args[1]];
    return UINT32_MAX;
}

static int check(ProofData *d) {
    static const ToolService api[]={
        [GOAL]={"io_goal",1},[STEP]={"io_step",2},{0}
    };
    Context tool={0};
    ToolIO io={.invoke=read_fact,.data=d};
    Program *p=load_tool(&tool,"../tools/cert.c100",api,&io);
    int rc=2;
    if (p) {
        Outcome out=evaluate_tool(&tool,p->entry->decl,NULL,1000000,&io);
        if (!out.trap && out.value<=1) rc=(int)out.value;
    }
    context_free(&tool);
    return rc;
}

/* v1 has exactly five rows. Enforce canonical decimal encodings, checked
 * integer conversion, exact field separators and complete consumption. */
static bool parse(ProofData *d, const char *data, size_t size) {
    size_t at=0;
    for (unsigned i=0;i<5;i++) {
        if (size-at<4 || memcmp(data+at,"lin ",4)) return false;
        at+=4;
        for (unsigned j=0;j<4;j++) {
            unsigned n=0;
            size_t start=at;
            while (at<size && data[at]>='0' && data[at]<='9') {
                unsigned v=(unsigned)(data[at++]-'0');
                if (n>((unsigned)INT32_MAX-v)/10) return false;
                n=n*10+v;
            }
            if (at==start || at==size || (at-start>1 && data[start]=='0') ||
                data[at++]!=(j==3 ? '\n' : ' ')) return false;
            d->steps[i][j]=n;
        }
    }
    return at==size;
}

static int read_artifact(const char *path, char *buffer, size_t *size) {
    int fd=open(path,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    struct stat st;
    if (fd<0) return 2;
    if (fstat(fd,&st) || !S_ISREG(st.st_mode)) { close(fd); return 2; }
    FILE *f=fdopen(fd,"rb");
    if (!f) { close(fd); return 2; }
    *size=fread(buffer,1,CAP+1,f);
    bool ok=!ferror(f);
    if (fclose(f) || !ok) return 2;
    return *size<=CAP ? 0 : 1;
}

static int publish(Context *c,const char *path,const char *buffer,size_t size) {
    const char suffix[]=".tmp.XXXXXX";
    char *staging=arena_alloc(c,strlen(path)+sizeof suffix);
    strcat(strcpy(staging,path),suffix);
    int fd=mkstemp(staging);
    if (fd<0) return 2;
    bool ok=write(fd,buffer,size)==(ssize_t)size && !fsync(fd);
    if (close(fd)) ok=false;
    struct stat dest,src;
    if (lstat(path,&dest)==0) {
        const char *kernel=sibling(c,"../tools/cert.c100");
        if (!S_ISREG(dest.st_mode) || dest.st_nlink!=1 || !kernel ||
            same_file(path,kernel) || same_file(path,"/proc/self/exe")) ok=false;
        for (Module *m=c->modules;ok && m;m=m->next)
            if (stat(m->source->path,&src) ||
                (dest.st_dev==src.st_dev && dest.st_ino==src.st_ino)) ok=false;
    } else if (errno!=ENOENT) ok=false;
    if (ok && !rename(staging,path)) return 0;
    unlink(staging);
    return 2;
}

static int execute(Context *c,Node *fn,ProofData *d,const char *path,bool replay) {
    char header[CAP],bytes[CAP+1];
    int n=snprintf(header,sizeof header,
        "C100-CERT 1\nprofile checked-unsigned-v1 " C100_TARGET "\n"
        "rule ordered-quotient-v1\nmodule %s\nfunction %s\n"
        "forall x y u%u\nrequires x<=y\nreturn x+(y-x)/%u\n"
        "ensures x<=result<=y\n"
        "goals sub-safe divisor-nonzero add-safe range\n"
        "dependencies natural-division-v1 nonnegative-linear-v1\n",
        c->modules->name,fn->name,d->width,d->divisor);
    if (n<0 || (size_t)n>=sizeof header) return 2;
    size_t size=(size_t)n;
    if (replay) {
        int status=read_artifact(path,bytes,&size);
        if (status) return status;
        if (size<(size_t)n || memcmp(bytes,header,n)) return 1;
    } else {
        memcpy(bytes,header,size);
        int written=snprintf(bytes+size,sizeof bytes-size,
            "lin 4 1 1 1\nlin 7 1 6 %u\nlin 8 1 9 1\nlin 1 1 6 1\nlin 4 1 9 1\n",
            d->divisor-1);
        if (written<0 || (size_t)written>CAP-size) return 2;
        size+=(size_t)written;
    }
    if (!parse(d,bytes+n,size-(size_t)n)) return 1;
    int status=check(d);
    if (replay || status) return status;
    return publish(c,path,bytes,size);
}

int certificate(Context *c,const char *name,const char *path,bool replay,bool json) {
    ProofData d={0};
    Node *fn=find_function(c,name);
    bool supported=reconstruct(fn,&d);
    int status=supported ? execute(c,fn,&d,path,replay) : 1;
    const char *result=!supported ? "unsupported" : status==2 ? "tool failure" :
                       status ? "rejected" : "checked";
    if (json) {
        printf("{\"schema\":1,\"ok\":%s,\"certificate\":\"%s\","
               "\"scope\":\"typed-ast\",\"profile\":\"checked-unsigned-v1\","
               "\"rule\":\"ordered-quotient-v1\",\"function\":",status?"false":"true",result);
        if (fn) json_string(stdout,fn->name); else fputs("null",stdout);
        if (supported) printf(",\"start\":%zu,\"end\":%zu,\"width\":%u,\"divisor\":%u",
                              fn->span.start,fn->span.end,d.width,d.divisor);
        printf(",\"checked\":%s,\"trusted\":[\"frontend\",\"goal reconstruction\","
               "\"C100 checker and interpreter\",\"natural-division-v1\",\"nonnegative-linear-v1\"],"
               "\"whole_program\":false,\"native_code\":false}\n",
               status?"[]":"[\"sub-safe\",\"divisor-nonzero\",\"add-safe\",\"range\"]");
    } else fprintf(status?stderr:stdout,"C100 certificate %s for %s (typed function only)\n",result,name);
    return ferror(stdout)?2:status;
}
