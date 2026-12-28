/* Guarded versioning of a counted, read-only byte reduction. Only entered
 * for a private or compact frame with checked packed accesses. Each read in
 * the iteration is invariant except the two explicit updates. Other cells
 * are single-definition temporaries, read only after their definition.
 * Clone the full block, including temporary writes and final loop test. */
typedef enum {
    R_NONE, R_LOCAL, R_LITERAL, R_OFFSET, R_TEST, R_POINTER, R_BYTE,
    R_TERM, R_SUM
} RangeKind;

typedef struct Range {
    RangeKind kind;
    unsigned slot;
    uint64_t value;
} Range;

typedef struct {
    unsigned first, branch, end, counter, total, term;
    uint64_t maximum;
    Range limit, *data;
    bool *local;
} Reduction;

static bool offset_range(Range r) {
    return r.kind==R_LOCAL || r.kind==R_LITERAL || r.kind==R_OFFSET;
}

static bool reduction_plan(Reduction *r, const Leaf *leaf, const Function *f, unsigned first, unsigned end) {
    Range *v=r->data;
    unsigned writes=0;
    bool added=false;
    for (unsigned pc=first; pc<end; ++pc) {
        Ins x=f->code[pc];
        Range out={0};
        if (x.op==K_ADDR) continue;
        if (x.op==K_STORE) {
            if (!leaf->address[x.dst] || x.imm!=1 || !r->branch) return false;
            unsigned at=leaf->address[x.dst]-1;
            if (!writes) {
                if (v[x.a].kind!=R_SUM || v[x.a].slot!=at || at==r->counter) return false;
                r->total=at;
            } else {
                if (writes!=1 || at!=r->counter || v[x.a].kind!=R_OFFSET) return false;
                Ins step=f->code[v[x.a].slot];
                if (step.imm!=64 || v[step.a].kind!=R_LOCAL || v[step.a].slot!=at ||
                    v[step.b].kind!=R_LITERAL || v[step.b].value!=1) return false;
            }
            ++writes;
            continue;
        }
        if (x.op==K_BRANCH) {
            if (r->branch || x.b || x.imm!=end+1 || v[x.a].kind!=R_TEST) return false;
            r->branch=pc;
            continue;
        }
        if (v[x.dst].kind || r->local[x.dst]) return false;
        switch (x.op) {
        case K_CONST: out=(Range){R_LITERAL,0,x.imm}; break;
        case K_COPY:
            if (x.imm!=1 || !v[x.a].kind || v[x.a].kind==R_POINTER) return false;
            out=v[x.a];
            break;
        case K_LOAD:
            if (leaf->address[x.a]) {
                unsigned at=leaf->address[x.a]-1;
                if (writes>1 || (writes && (at==r->total || x.imm>1)) || !x.imm || x.imm>2) return false;
                for (unsigned i=0; i<x.imm; ++i) {
                    if (v[at+i].kind || v[x.dst+i].kind || r->local[x.dst+i]) return false;
                    r->local[at+i]=true;
                    v[x.dst+i]=(Range){R_LOCAL,at+i,0};
                }
                continue;
            }
            if (x.imm!=1 || v[x.a].kind!=R_POINTER) return false;
            out.kind=R_BYTE;
            break;
        case K_INDEX:
            if (!r->branch || x.imm!=1 || v[x.a].kind!=R_LOCAL ||
                v[x.a+1].kind!=R_LOCAL || !offset_range(v[x.b])) return false;
            out.kind=R_POINTER;
            break;
        case K_CAST:
            if (v[x.a].kind!=R_BYTE || x.b!=8 || (x.imm!=32 && x.imm!=(SIGNED|32))) return false;
            out=(Range){R_TERM,0,255};
            break;
        case K_OP: {
            Range a=v[x.a], b=v[x.b];
            if (x.imm==((LT<<16)|64)) {
                if (r->limit.kind || a.kind!=R_LOCAL ||
                    (b.kind!=R_LOCAL && b.kind!=R_LITERAL)) return false;
                r->counter=a.slot;
                r->limit=b;
                out.kind=R_TEST;
            } else if (!r->branch) return false;
            else if (x.imm==64 || x.imm==((MUL<<16)|64)) {
                if (!offset_range(a) || !offset_range(b)) return false;
                out=(Range){R_OFFSET,pc,0};
            } else if (x.imm==((MUL<<16)|32) || x.imm==((MUL<<16)|SIGNED|32)) {
                if (a.kind!=R_TERM || b.kind!=R_TERM || a.value!=255 || b.value!=255) return false;
                out=(Range){R_TERM,0,255*255};
            } else if (x.imm==32 || x.imm==(SIGNED|32)) {
                if (added || a.kind!=R_LOCAL || b.kind!=R_TERM) return false;
                added=true;
                r->maximum=(x.imm&SIGNED) ? INT32_MAX : UINT32_MAX;
                r->term=(unsigned)b.value;
                out=(Range){R_SUM,a.slot,0};
            } else return false;
            break;
        }
        default: return false;
        }
        v[x.dst]=out;
    }
    if (writes!=2 || (r->limit.kind==R_LOCAL &&
        (r->limit.slot==r->total || r->limit.slot==r->counter))) return false;
    /* Neither modified local may occur in a slice descriptor. The total
     * may not feed an index, even through intermediate arithmetic. */
    for (unsigned pc=first; pc<end; ++pc) {
        Ins x=f->code[pc];
        if (x.op==K_INDEX) {
            for (unsigned j=0; j<2; ++j)
                if (v[x.a+j].slot==r->total || v[x.a+j].slot==r->counter) return false;
            if (v[x.b].kind==R_LOCAL && v[x.b].slot==r->total) return false;
        } else if (x.op==K_OP && v[x.dst].kind==R_OFFSET) {
            if ((v[x.a].kind==R_LOCAL && v[x.a].slot==r->total) ||
                (v[x.b].kind==R_LOCAL && v[x.b].slot==r->total)) return false;
        }
    }
    return true;
}

/* Guard failure always enters the ordinary checked loop. Guard evaluation
 * reads only private cells and uses defined, wrapping integer operations. */
static void slow_if(Emitter *e, unsigned test, const Reduction *r) {
    line("  br i1 %%v%u, label %%slow%u, label %%bound%u\nbound%u:\n",test,r->first,test,test);
}

static unsigned upper_value(Emitter *e, const Reduction *r, const unsigned *upper, Range a) {
    if (a.kind==R_LOCAL)
        return a.slot==r->counter ? upper[r->end] : load(e,a.slot);
    if (a.kind==R_OFFSET) return upper[a.slot];
    unsigned id=++e->id;
    line("  %%v%u = add i64 0, %" PRIu64 "\n",id,a.value);
    return id;
}

static void reduction_guards(Emitter *e, const Function *f, const Reduction *r) {
    unsigned *upper=e->work->upper;
    const Range *v=r->data;
    unsigned start=load(e,r->counter), stop=upper_value(e,r,upper,r->limit);
    unsigned total=load(e,r->total);
    slow_if(e,compare(e,"uge",64,start,stop),r);
    /* Nonnegative terms make the final sum an upper bound on every
     * partial sum. Check the trip count before multiplying. */
    unsigned n=++e->id, many=++e->id, growth=++e->id, room=++e->id;
    line("  %%v%u = sub i64 %%v%u, %%v%u\n",n,stop,start);
    line("  %%v%u = icmp ugt i64 %%v%u, %" PRIu64 "\n",many,n,r->maximum/r->term);
    slow_if(e,many,r);
    line("  %%v%u = mul i64 %%v%u, %u\n",growth,n,r->term);
    line("  %%v%u = sub i64 %" PRIu64 ", %%v%u\n",room,r->maximum,growth);
    slow_if(e,compare(e,"ugt",64,total,room),r);
    /* Evaluate unsigned + and * at the final index. Both are monotone
     * up to overflow. Prove every intermediate before using its value. */
    upper[r->end]=++e->id;
    line("  %%v%u = sub i64 %%v%u, 1\n",upper[r->end],stop);
    for (unsigned i=r->branch+1; i<r->end; ++i) {
        Ins x=f->code[i];
        if (x.op==K_OP && v[x.dst].kind==R_OFFSET) {
            unsigned a=upper_value(e,r,upper,v[x.a]), b=upper_value(e,r,upper,v[x.b]);
            unsigned pair=++e->id, bad=++e->id;
            upper[i]=++e->id;
            line("  %%v%u = call {i64,i1} @llvm.u%s.with.overflow.i64(i64 %%v%u, i64 %%v%u)\n",
                 pair,x.imm==64 ? "add":"mul",a,b);
            line("  %%v%u = extractvalue {i64,i1} %%v%u, 1\n",bad,pair);
            slow_if(e,bad,r);
            line("  %%v%u = extractvalue {i64,i1} %%v%u, 0\n",upper[i],pair);
        } else if (x.op==K_INDEX) {
            unsigned high=upper_value(e,r,upper,v[x.b]), len=load(e,v[x.a+1].slot);
            slow_if(e,compare(e,"uge",64,high,len),r);
        }
    }
    /* A single contiguous byte term can consume whole vectors. Leave
     * at least one scalar iteration to reconstruct all temporary cells.
     * The preceding range proof covers the entire reduction. */
    unsigned base=f->slots;
    if (r->term!=255) return;
    for (unsigned i=r->branch+1; i<r->end; ++i) {
        Ins x=f->code[i];
        if (x.op!=K_INDEX) continue;
        if (base!=f->slots || v[x.b].kind!=R_LOCAL || v[x.b].slot!=r->counter) return;
        base=v[x.a].slot;
    }
    if (base==f->slots) return;
    unsigned data=load(e,base);
    line("  br label %%chunk%u\nchunk%u:\n",r->first,r->first);
    unsigned at=load(e,r->counter), left=++e->id, tail=++e->id;
    line("  %%v%u = sub i64 %%v%u, %%v%u\n",left,stop,at);
    line("  %%v%u = icmp ule i64 %%v%u, 16\n",tail,left);
    line("  br i1 %%v%u, label %%tail%u, label %%bytes%u\nbytes%u:\n",tail,tail,tail,tail);
    unsigned addr=++e->id, p=++e->id, bytes=++e->id, wide=++e->id, sum=++e->id;
    line("  %%v%u = add i64 %%v%u, %%v%u\n",addr,data,at);
    line("  %%v%u = inttoptr i64 %%v%u to ptr\n",p,addr);
    line("  %%v%u = load <16 x i8>, ptr %%v%u, align 1\n",bytes,p);
    line("  %%v%u = zext <16 x i8> %%v%u to <16 x i32>\n",wide,bytes);
    line("  %%v%u = call i32 @llvm.vector.reduce.add.v16i32(<16 x i32> %%v%u)\n",sum,wide);
    unsigned acc=load(e,r->total), delta=++e->id, updated=++e->id, next=++e->id;
    line("  %%v%u = zext i32 %%v%u to i64\n",delta,sum);
    line("  %%v%u = add i64 %%v%u, %%v%u\n",updated,acc,delta);
    line("  %%v%u = add i64 %%v%u, 16\n",next,at);
    store(e,r->total,updated);
    store(e,r->counter,next);
    line("  br label %%chunk%u\ntail%u:\n",r->first,tail);
}

static unsigned version_reduction(Emitter *e, const Leaf *leaf, const Function *f, unsigned first) {
    unsigned end=e->work->end[first];
    Reduction r={.first=first,.end=end,.data=e->work->ranges,.local=e->work->local};
    bool accepted=reduction_plan(&r,leaf,f,first,end);
    if (accepted) reduction_guards(e,f,&r);
    /* Clear every possible write, including partial plans rejected midway.
     * Only direct loads touch local flags or define a second cell. */
    for (unsigned pc=first; pc<end; ++pc) {
        Ins x=f->code[pc];
        r.data[x.dst]=(Range){0};
        if (x.op==K_LOAD && leaf->address[x.a]) {
            unsigned at=leaf->address[x.a]-1;
            r.local[at]=false;
            if (x.imm==2) {
                r.local[at+1]=false;
                r.data[x.dst+1]=(Range){0};
            }
        }
    }
    if (!accepted) return 0;
    /* Only the clone can use the proven ranges. All incoming edges to
     * the original body keep the ordinary checks, even interior jumps. */
    line("  br label %%i%u\n",first+f->count);
    for (unsigned pc=first; pc<=end; ++pc) {
        Ins x=f->code[pc];
        line("i%u:\n",pc+f->count);
        if (pc==end) x.imm+=f->count;
        if (x.op==K_OP && (x.imm>>16)<=MUL) {
            /* All terms, products and partial sums fit their declared
             * widths. Keep the zero-extended cell representation. */
            unsigned a=load(e,x.a), b=load(e,x.b), z=++e->id;
            line("  %%v%u = %s i64 %%v%u, %%v%u\n",z,(x.imm>>16)==ADD?"add":"mul",a,b);
            store(e,x.dst,z);
        } else if (x.op==K_INDEX) {
            unsigned base=load(e,x.a), offset=load(e,x.b), z=++e->id;
            unsigned ptrbase=++e->id, addr=++e->id;
            line("  %%v%u = inttoptr i64 %%v%u to ptr\n",ptrbase,base);
            line("  %%v%u = getelementptr i8, ptr %%v%u, i64 %%v%u\n",addr,ptrbase,offset);
            line("  %%v%u = ptrtoint ptr %%v%u to i64\n",z,addr);
            store(e,x.dst,z);
        } else {
            local_instruction(e,leaf,x,pc+f->count);
            continue;
        }
        line("  br label %%i%u\n",pc+f->count+1);
    }
    line("slow%u:\n",first);
    return end;
}
