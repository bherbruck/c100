#define _GNU_SOURCE
#include "tool.h"
#include <stdlib.h>
#include <string.h>

/* Give the installed renderer a read-only view of the checked root module.
 * Only the selected declaration's metadata is materialized. */
enum { GET=1, COUNT, INFO, WRITE };
enum { SOURCE, MODULE, NAME, PARAMS, ERRORS, EFFECTS, CREATION, PATH, FIELDS, HAS_OUTPUT=FIELDS };
typedef struct {
    Node **functions, *selected;
    unsigned count, seen;
    ToolOutput fields[FIELDS], *output;
} Document;

static ToolOutput borrowed(char *text) {
    return (ToolOutput){.data=(unsigned char *)text,.size=strlen(text)};
}

static int source_order(const void *a, const void *b) {
    const Node *x = *(Node *const *)a, *y = *(Node *const *)b;
    return (x->span.start>y->span.start)-(x->span.start<y->span.start);
}

static ssize_t field_bytes(void *data, const char *bytes, size_t n) {
    ToolOutput *out = data;
    for (size_t i=0; i<n; ++i)
        if (tool_write(out,(unsigned char)bytes[i])) return -1;
    return (ssize_t)n;
}

static bool select_function(Document *doc, Node *fn) {
    if (doc->selected==fn) return true;
    doc->fields[NAME] = borrowed(fn->name);
    for (unsigned i=PARAMS; i<=CREATION; ++i) {
        ToolOutput *field = &doc->fields[i];
        field->size = 0;
        if (fn->type_params && i!=PARAMS) continue;
        if (i==PARAMS && !fn->type_params) continue;
        if (i==CREATION && !(fn->flags & F_ASYNC)) continue;
        FILE *out = fopencookie(field,"w",(cookie_io_functions_t){.write=field_bytes});
        if (!out) return false;
        if (i==PARAMS) {
            for (Node *p=fn->type_params; p; p=p->next) {
                if (p!=fn->type_params) fputs(", ",out);
                fputs(p->name,out);
            }
        } else if (i==ERRORS) error_names(out,fn->type->elem,false);
        else effect_names_list(out,i==CREATION ? EFFECT_ALLOC : fn->type->effects.inferred,false);
        if (fclose(out) || field->failed) return false;
    }
    doc->selected = fn;
    return true;
}

static uint32_t service(void *data, unsigned id, const uint64_t *args) {
    Document *doc = data;
    if (id==COUNT) return doc->count;
    if (id==WRITE) return tool_write(doc->output,args[0]);
    unsigned i = (unsigned)args[0];
    if (id==GET) {
        if (i==HAS_OUTPUT && !args[1]) return doc->output->size!=0;
        if (i>=FIELDS || args[1]>=doc->fields[i].size) return UINT32_MAX;
        return doc->fields[i].data[args[1]];
    }
    if (i>=doc->count || (args[1]==0 && i!=doc->seen) ||
        !select_function(doc,doc->functions[i])) {
        doc->output->failed = true;
        return UINT32_MAX;
    }
    Node *fn = doc->selected;
    if (args[1]==0) {
        ++doc->seen;
        return (uint32_t)fn->span.start;
    }
    if (args[1]==1) return (uint32_t)fn->body->span.start;
    if (args[1]==2) return (fn->flags & F_ASYNC)!=0;
    return UINT32_MAX;
}

/* Render while the checked graph is alive. No function or source pointer
 * outlives the caller's isolated compiler context. The output buffer is
 * shared across project modules so the byte cap applies to the entire API. */
int document_section(Module *root, char *relative, ToolOutput *output) {
    static const ToolService api[] = {
        [GET]={"io_get",2}, [COUNT]={"io_count",0}, [INFO]={"io_info",2},
        [WRITE]={"io_write",1}, {0}
    };
    Context tool = {0};
    size_t before = output->size;
    Document doc = {.output=output};
    if (relative) doc.fields[PATH] = borrowed(relative);
    doc.fields[SOURCE] = borrowed(root->source->data);
    doc.fields[MODULE] = borrowed(root->name);
    Node *lists[] = {root->decls,root->templates};
    unsigned capacity = 0;
    for (int i=0; i<2; ++i)
        for (Node *n=lists[i]; n; n=n->next) ++capacity;
    doc.functions = arena_alloc(&tool,capacity*sizeof(Node *));
    for (int i=0; i<2; ++i)
        for (Node *n=lists[i]; n; n=n->next)
            if (n->kind==N_FUNC && !n->generic_origin && (!relative || (n->flags & F_PUB)))
                doc.functions[doc.count++] = n;
    qsort(doc.functions,doc.count,sizeof(Node *),source_order);
    ToolIO io = {.data=&doc,.invoke=service};
    int status = run_tool(&tool,"../tools/doc.c100",api,&io);
    for (int i=PARAMS; i<=CREATION; ++i) free(doc.fields[i].data);
    context_free(&tool);
    if (status || output->failed || doc.seen!=doc.count || output->size<=before) return 2;
    return 0;
}

int document_module(Module *root) {
    ToolOutput output = {0};
    int status = document_section(root,NULL,&output);
    status = tool_finish(&output,status);
    if (status) fputs("c100: documentation generation failed\n",stderr);
    return status;
}
