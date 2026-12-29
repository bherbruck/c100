# Run in addition to each lane's exact command/argument and stage checks.
# With strace -ff each file describes one task. Require each invocation
# to open its own inputs and output, including the two-input ABI probe.
BEGIN {
    FS="\""
    while ((getline line < libraries)>0) {
        if (split(line, item, " ")!=2) exit 1
        shared[item[1],item[2]]=1
        entries++
    }
    if (!entries) exit 1
}
function reject() { print "Unexpected backend operation in", FILENAME, $0; bad=1 }
# A two-sample compiler edit forks one reader and one evaluator per
# generation. Child traces can sort before the parent. Read by fork PID.
function worker(pid, expected,    file, line, fields, status, reads) {
    file=FILENAME
    if (!sub(/[.][0-9]+$/, "." pid, file) || workers[file]++) { reject(); return }
    while ((status=getline line < file)>0) {
        if (line !~ /^(open|creat|execve|fork|vfork|clone)/) continue
        if (split(line,fields,FS)!=3 || fields[1]!="open(" ||
            fields[3] !~ /^, O_RDONLY[|]O_NONBLOCK[|]O_NOFOLLOW[|]O_CLOEXEC[)] += [0-9]+$/ ||
            expected=="" || fields[2]!=expected || reads++) {
            print "Unexpected benchmark operation in", file, line
            bad=1
        }
    }
    if (status<0 || reads!=(expected!="")) reject()
    close(file)
}
function finish() {
    if (bench && forks!=8) {
        print "Incorrect benchmark workers or edit reads in", trace
        bad=1
    }
    if (tool && (seenIn!=(object!="") || seenExtra!=(extra!="") || seenOut!=(output!=""))) {
        print "Incorrect file counts in", trace, tool, object, extra, output
        bad=1
    }
}
FNR==1 {
    finish()
    trace=FILENAME
    tool=object=extra=output=""
    bench=forks=seenIn=seenExtra=seenOut=0
}
/^execve/ {
    if (bench || tool || $0 !~ / = 0$/) reject()
    if ($2=="/install/bin/c100-ir" && $6=="--bench") {
        bench=1; original=$8; candidate=$10
        next
    }
    if ($2!="/bin/ld" && $2!="/bin/llc" && $2!="/bin/opt") next
    tool=$2
    if ($1!="execve(" || $4!=tool) reject()
    if (tool=="/bin/ld") {
        # GNU ld, either one static object, two static objects or an
        # API object and version script. The parent audit checks paths.
        if (NF==29 && $20=="--version-script") { output=$26; object=$28; extra=$22 }
        else if (NF==21 || NF==23) { output=$18; object=$20; if (NF==23) extra=$22 }
        else reject()
    } else if (tool=="/bin/llc" && $6!="--version") {
        if ($(NF-5)!="-o" || $(NF-1)!="-") reject()
        output=$(NF-3)
    }
    next
}
bench && /^fork[(][)] += [0-9]+$/ {
    pid=$0; sub(/^.*= /,"",pid)
    # Each sample loads the candidate, evaluates, then reverses the edit.
    worker(pid, forks%2 ? "" : (forks%4 ? original : candidate))
    forks++
    next
}
bench && /^(open|creat)/ { reject() }
# The approved backend commands run in a single process. Do not
# silently leave an extra task outside the per-invocation checks.
(bench || tool) && /^(fork|vfork|clone)/ { reject() }
tool && /^(open|creat)/ {
    path=$2
    if (NF!=3 || $1!="openat(AT_FDCWD, ") { reject(); next }
    readOnly=($3 ~ /^, O_RDONLY([|]O_CLOEXEC)?[)]/)
    # The image contains only the flat, host-resolved library files.
    # The glibc loader may first look in absent hardware subdirectories.
    if (sub(/^\/lib\/glibc-hwcaps\/x86-64-v[234]\//, "/lib/", path)) {
        if (!readOnly || !((tool,path) in shared) || $0 !~ / = -1 ENOENT /) reject()
        next
    }
    if ($0 !~ / = [0-9]+$/) { reject(); next }
    if (readOnly && ((tool,path) in shared)) next
    if (readOnly && object!="" && path==object) { seenIn++; next }
    if (readOnly && extra!="" && path==extra) { seenExtra++; next }
    if (output!="" && path==output && $3 ~ /^, O_(WRONLY|RDWR)[|]O_CREAT[|]O_TRUNC([|]O_CLOEXEC)?, /) { seenOut++; next }
    reject()
}
END { finish(); if (bad) exit 1 }
