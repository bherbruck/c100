#include "driver.h"
#include <string.h>

/* Emit compiler-resolved symbols rather than rescanning source in each client. */
static const char *kind(Node *n) {
    switch (n->kind) {
    case N_FUNC: return "function";
    case N_ENUM: return "enum";
    case N_MEMBER: return "member";
    case N_STRUCT: return "struct";
    case N_ALIAS: return "alias";
    case N_FIELD: return "field";
    case N_CONST: return "constant";
    case N_PARAM: return "parameter";
    case N_LOCAL: return "local";
    case N_CAPTURE: return "capture";
    default: return NULL;
    }
}

static void visit(Node *n, bool *first) {
    for (; n; n=n->next) {
        Node *d = kind(n) ? n : n->binding;
        if (d && d->name && kind(d)) {
            if (!*first) putchar(',');
            *first = false;
            fputs("{\"name\":",stdout);
            json_string(stdout,d->name);
            printf(",\"kind\":\"%s\",\"start\":%zu,\"end\":%zu,\"declaration\":%s,"
                   "\"definition\":%zu,\"definitionEnd\":%zu,\"file\":",
                   kind(d),n->span.start,n->span.end,n==d?"true":"false",d->span.start,d->span.end);
            json_string(stdout,d->span.source->path);
            printf(",\"effects\":%u,\"type\":",d->effects);
            json_string(stdout,d->type && d->type->name ? d->type->name : "");
            if (d->kind == N_FUNC) {
                size_t len = d->body->span.start - d->span.start;
                char *text = d->span.source->data + d->span.start;
                char end = text[len];
                text[len] = 0;
                fputs(",\"signature\":",stdout);
                json_string(stdout,text);
                text[len] = end;
            }
            putchar('}');
        }
        visit(n->type_ref,first);
        visit(n->params,first);
        visit(n->captures,first);
        visit(n->clauses,first);
        visit(n->body,first);
        visit(n->other,first);
        visit(n->left,first);
        visit(n->right,first);
        visit(n->args,first);
    }
}

void index_module(Context *ctx) {
    bool first = true;
    printf("{\"schema\":1,\"ok\":true,\"revision\":\"r%016llx\",\"module\":",
           (unsigned long long)ctx->revision);
    json_string(stdout,ctx->modules->name);
    fputs(",\"symbols\":[",stdout);
    visit(ctx->modules->decls,&first);
    puts("],\"diagnostics\":[]}");
}
