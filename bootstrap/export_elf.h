#ifndef C100_EXPORT_ELF_H
#define C100_EXPORT_ELF_H
#include <elf.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

/* Do not dlopen newly built code in the compiler. Read the ELF export
 * table to catch stale or misconfigured linker output before publication. */
static bool export_symbols(FILE *in, size_t size, const char *const *expected, unsigned n) {
    Elf64_Ehdr h;
    if (fread(&h,sizeof h,1,in)!=1 || memcmp(h.e_ident,ELFMAG,SELFMAG) ||
        h.e_ident[EI_CLASS]!=ELFCLASS64 || h.e_ident[EI_DATA]!=ELFDATA2LSB ||
        h.e_machine!=EM_X86_64 || h.e_type!=ET_DYN || h.e_shentsize!=sizeof(Elf64_Shdr) ||
        h.e_shoff>size || h.e_shnum>(size-h.e_shoff)/sizeof(Elf64_Shdr) ||
        fseeko(in,(off_t)h.e_shoff,SEEK_SET)) return false;
    Elf64_Shdr table={0}, strings;
    for (unsigned i=0; i<h.e_shnum; ++i) {
        Elf64_Shdr s;
        if (fread(&s,sizeof s,1,in)!=1) return false;
        if (s.sh_type==SHT_DYNSYM) {
            if (table.sh_type) return false;
            table=s;
        }
    }
    if (table.sh_entsize!=sizeof(Elf64_Sym) || table.sh_size%sizeof(Elf64_Sym) ||
        table.sh_size>4096*sizeof(Elf64_Sym) || table.sh_offset>size ||
        table.sh_size>size-table.sh_offset || table.sh_link>=h.e_shnum ||
        fseeko(in,(off_t)(h.e_shoff+sizeof(Elf64_Shdr)*table.sh_link),SEEK_SET) ||
        fread(&strings,sizeof strings,1,in)!=1 || strings.sh_type!=SHT_STRTAB ||
        strings.sh_size>1024*1024 || strings.sh_offset>size ||
        strings.sh_size>size-strings.sh_offset ||
        fseeko(in,(off_t)strings.sh_offset,SEEK_SET)) return false;
    char *names=malloc(strings.sh_size);
    if (!names) return false;
    bool valid=fread(names,strings.sh_size,1,in)==1 && !fseeko(in,(off_t)table.sh_offset,SEEK_SET);
    bool found[64]={false};
    unsigned count=0;
    for (size_t i=0; valid && i<table.sh_size/sizeof(Elf64_Sym); ++i) {
        Elf64_Sym s;
        if (fread(&s,sizeof s,1,in)!=1) { valid=false; break; }
        if (s.st_shndx==SHN_UNDEF || ELF64_ST_BIND(s.st_info)==STB_LOCAL) continue;
        if (ELF64_ST_TYPE(s.st_info)!=STT_FUNC || s.st_shndx>=h.e_shnum ||
            ELF64_ST_VISIBILITY(s.st_other)!=STV_DEFAULT || s.st_name>=strings.sh_size ||
            !memchr(names+s.st_name,0,strings.sh_size-s.st_name)) {
            valid=false;
            break;
        }
        unsigned j=0;
        while (j<n && strcmp(names+s.st_name,expected[j])) ++j;
        if (j==n || found[j]) { valid=false; break; }
        found[j]=true;
        ++count;
    }
    free(names);
    return valid && count==n;
}

static bool export_library(const char *path, const char *const *expected, unsigned n) {
    struct stat st;
    if (lstat(path,&st) || !S_ISREG(st.st_mode) || st.st_size<=0) return false;
    FILE *in=fopen(path,"rb");
    if (!in) return false;
    bool ok=n && n<=64 && export_symbols(in,(size_t)st.st_size,expected,n);
    return !fclose(in) && ok;
}

#endif
