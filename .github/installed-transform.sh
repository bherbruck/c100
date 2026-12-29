#!/bin/sh
# Called by installed-package-ir.sh with its private directory and offline image.
set -eu
root=$1
image=$2
fixtures=$root/transforms
mkdir "$fixtures"
cp bench/combined.c100 "$fixtures/combined.c100"
# The independent caller is a CI input, never a package member.
cat >"$fixtures/caller.ll" <<'LLVM'
; Trusted, libc-free Linux x86-64 caller for the installed ABI 2 objects.
; Only the selected entry runs. The limits come from the checked source
; layouts, independently of the installed compiler's reported frame size.
target triple = "x86_64-unknown-linux-gnu"
declare i32 @c100_transform(ptr, i64, ptr, i64, ptr, i64, ptr)

@scratch = internal global [1101 x i64] zeroinitializer, align 8
@input = internal constant [17 x i8] c"\04\01\02\03\04\05\06\07\08\09\0A\0B\0C\0D\0E\0F\10"
@sort = internal constant i8 3
@output = internal global [4 x i8] zeroinitializer, align 4
@answer = internal global i32 0

define internal void @finish(i64 %status) noreturn {
  call void asm sideeffect "syscall", "{rax},{rdi},~{rcx},~{r11},~{memory}"(i64 60, i64 %status)
  unreachable
}

define internal void @trial(i64 %cells, ptr %src, i64 %n, i64 %m, i32 %trap, i32 %value, i64 %failure) {
  ; Only the first three bytes can be sorted. Include the canary in every check.
  store <4 x i8> <i8 3, i8 1, i8 2, i8 42>, ptr @output, align 4
  store i32 -1, ptr @answer
  %limit = getelementptr i64, ptr @scratch, i64 %cells
  store i64 12345, ptr %limit
  %code = call i32 @c100_transform(ptr @scratch, i64 %cells, ptr %src, i64 %n, ptr @output, i64 %m, ptr @answer)
  %got = load i32, ptr @answer
  %bytes = load i32, ptr @output
  %sentinel = load i64, ptr %limit
  %writes = icmp ne i64 %m, 0
  %success = icmp eq i32 %trap, 0
  %sorted = and i1 %writes, %success
  %expected = select i1 %sorted, <4 x i8> <i8 1, i8 2, i8 3, i8 42>, <4 x i8> <i8 3, i8 1, i8 2, i8 42>
  %word = bitcast <4 x i8> %expected to i32
  %a = icmp eq i32 %code, %trap
  %b = icmp eq i32 %got, %value
  %c = icmp eq i32 %bytes, %word
  %d = icmp eq i64 %sentinel, 12345
  %ab = and i1 %a, %b
  %cd = and i1 %c, %d
  %ok = and i1 %ab, %cd
  br i1 %ok, label %done, label %bad
bad:
  call void @finish(i64 %failure)
  unreachable
done:
  ret void
}

define internal void @run(i64 %exact, i1 %late) noreturn {
  %short = sub i64 %exact, 1
  call void @trial(i64 %short, ptr @input, i64 17, i64 0, i32 7, i32 -1, i64 11)
  call void @trial(i64 1100, ptr @output, i64 1, i64 3, i32 7, i32 -1, i64 12)
  ; In the fault variant a false check follows the first staged write.
  %code = select i1 %late, i32 3, i32 0
  %value = select i1 %late, i32 -1, i32 2
  call void @trial(i64 1100, ptr @sort, i64 1, i64 3, i32 %code, i32 %value, i64 13)
  ; Reuse scratch after failures. The sum includes the operation byte.
  call void @trial(i64 %exact, ptr @input, i64 17, i64 0, i32 0, i32 140, i64 14)
  call void @finish(i64 0)
  unreachable
}

; 17 staged bytes plus slots and one link per active frame.
; Combined has 353 slots, split has 94 + 33 and fault has 361.
define void @combined() noreturn alignstack(16) { call void @run(i64 371, i1 false) unreachable }
define void @split() noreturn alignstack(16)    { call void @run(i64 146, i1 false) unreachable }
define void @below() noreturn alignstack(16)    { call void @run(i64 1041, i1 false) unreachable }
define void @equal() noreturn alignstack(16)    { call void @run(i64 1042, i1 false) unreachable }
define void @above() noreturn alignstack(16)    { call void @run(i64 1043, i1 false) unreachable }
define void @fault() noreturn alignstack(16)    { call void @run(i64 379, i1 true) unreachable }
LLVM
# The trusted host prepares source files only. Pin both issue layouts
# independently so that the split must match bench/combined.py byte for byte.
awk '
    /^i32 transform_main/ { dispatch=1 }
    /^    if \(op == [2-6]\) \{$/ {
        op=substr($4,1,1)
        buf=op==2 || op==3
        body=1
        tasks=tasks "i32 task" op "(" (buf?"slice_mut<u8> buf":"slice<u8> data") ") {\n    i32 total = 0;\n    usize i = 0;\n"
        entry=entry $0 " return task" op "(" (buf?"buf":"data") "); }\n"
        next
    }
    body && /^    }$/ {
        if (op!=3) tasks=tasks "    return total;\n"
        tasks=tasks "}\n"
        body=0
        next
    }
    body { tasks=tasks $0 "\n"; next }
    dispatch { entry=entry $0 "\n"; next }
    { print }
    END { printf "%s%s",tasks,entry }
' "$fixtures/combined.c100" > "$fixtures/split.c100"
(
    cd "$fixtures"
    sha256sum -c - <<'SUM'
7effb4bda7c85cb93ddd369d51d010aebe952d74c2789eb09837c2b4bcaca57b  combined.c100
384ab90583b1980b92c27a2d7c6f477db0ade4dbe89fdb7ac51fa05138d858a0  split.c100
SUM
)
# Match the independently counted frame sizes in test_seed_transform_native.
slots=1023
for shape in below equal above; do
    awk -v n="$slots" '/^    i32 op =/ { for (i=353;i<n;i++) print "    #check(true);" } { print }' \
        "$fixtures/combined.c100" > "$fixtures/$shape.c100"
    slots=$((slots + 1))
done
awk '{ print } /buf\[pos\] = key;/ { print "            #check(buf[0] != 1);" }' \
    "$fixtures/combined.c100" > "$fixtures/fault.c100"
cat >"$fixtures/run.sh" <<'RUN'
set -eu
export TMPDIR=.
"$C100_LLC" -filetype=obj -O=0 -o caller.o - < /fixtures/caller.ll
for shape in combined split below equal above fault; do
    /install/bin/c100 build "/fixtures/$shape.c100" --freestanding --opt 2 -o "$shape.o"
    "$C100_LD" -static -e "$shape" --build-id=none --fatal-warnings -o "./$shape" caller.o "$shape.o"
    "./$shape"
done
RUN

exercise_transforms() {
    requested=$1
    shift
    project=$root/abi-$requested
    mkdir "$project"
    docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
        -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -v "$project:/project" \
        -v "$fixtures:/fixtures:ro" -w /project "$@" "$image" \
        /bin/strace -ff -qq -s 1024 -o trace -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
        /bin/sh /fixtures/run.sh
    awk -v libraries="$root/backend-libraries" -f .github/backend-inputs.awk "$project"/trace.*
    awk -F'"' -v requested="$requested" '
    function reject() { print "Unexpected transform operation", $0; bad=1 }
    function shape(s) { return s ~ /^(combined|split|below|equal|above|fault)$/ }
    FNR==1 { link=""; closed=0 }
    /^execve/ {
        if ($1!="execve(" || $0 !~ / = 0$/) reject()
        if ($2=="/bin/sh" && NF==7 && $4==$2 && $6=="/fixtures/run.sh") { scripts++; next }
        if ($2 ~ /^\/bin\/(mktemp|cat|mv|rm)$/) next
        if ($4!=$2) reject()
        if ($2=="/install/bin/c100") {
            name=$18
            if (NF!=19 || !sub(/[.]o$/, "", name) || !shape(name) || built[name]++ ||
                $6!="build" || $8!="/fixtures/" name ".c100" || $10!="--freestanding" ||
                $12!="--opt" || $14!="2" || $16!="-o") reject()
            builds++
            next
        }
        if ($2=="/install/bin/c100-plan") {
            closed=1
            if (NF==5) plans++
            else if (NF==7 && $6=="--editor-check") banners++
            else if (NF==7 && $6=="--symbols") inspections++
            else reject()
            next
        }
        if ($2=="/install/bin/c100-ir" && NF==7 && $6=="--transform-project") {
            closed=1; compiles++; next
        }
        if ($2=="/bin/llc") {
            if (NF==7 && $6=="--version") versions++
            else if (NF==15 && $6=="-filetype=obj" && $8=="-O=0" && $10=="-o" &&
                     $12=="caller.o" && $14=="-") callers++
            else if (NF==17 && $6=="-relocation-model=pic" && $8=="-filetype=obj" &&
                     $10=="-O=2" && $12=="-o" && $14 ~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/ &&
                     $16=="-") objects++
            else reject()
            next
        }
        if (requested && $2=="/bin/opt") {
            if (NF==7 && $6=="--version") optVersions++
            else if (NF==15 && $6=="-passes=default<O2>" && $8=="-S" && $10=="-o" &&
                     $12=="-" && $14=="-") passes++
            else reject()
            next
        }
        if ($2=="/bin/ld") {
            link=$10
            if (NF!=23 || !shape(link) || linked[link]++ || $6!="-static" || $8!="-e" ||
                $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
                $18!="./" link || $20!="caller.o" || $22!=link ".o") reject()
            links++
            next
        }
        name=$2
        if (NF==5 && sub(/^[.]\//,"",name) && shape(name) && !ran[name]++) {
            closed=1; runs++; next
        }
        reject()
    }
    closed && /^(open|creat)/ { reject() }
    link && /^(open|creat)/ && / = [0-9]+$/ {
        if ($2=="caller.o" && /O_RDONLY/ && !caller[link]++) { harnessReads++; next }
        if ($2==link ".o" && /O_RDONLY/ && !object[link]++) { reads++; next }
        if ($2=="./" link || $2 ~ /^\/lib\// || $2=="/dev/null") next
        reject()
    }
    END {
        print builds, "freestanding builds,", runs, "ABI checks,", passes+0, "optimizer calls"
        if (bad || scripts!=1 || callers!=1 || builds!=6 || plans!=6 || compiles!=6 ||
            versions!=6 || objects!=6 || inspections!=6 || banners!=6+optVersions ||
            optVersions!=requested*6 || passes!=requested*6 || links!=6 ||
            harnessReads!=6 || reads!=6 || runs!=6) exit 1
    }
    ' "$project"/trace.*
}
exercise_transforms 0 -e C100_OPT=off
if [ -n "${C100_OPT:-}" ]; then exercise_transforms 1 -v "$root/opt:/bin/opt:ro"; fi
