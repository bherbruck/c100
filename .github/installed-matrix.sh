#!/bin/sh
# Audit all three passes of one installed project request in the offline image.
set -eu
root=$1
image=$2
project=$root/matrix
mkdir "$project"
cat > "$root/matrix.sh" <<'PROBE'
set -eu
export TMPDIR=.
trace() {
    label=$1
    shift
    /bin/strace -ff -qq -s 1024 -o "trace-$label" \
        -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 \
        /install/bin/c100 "$@"
}
mkdir demo demo/tests
printf 'module helper; pub i32 value(){return 42;}\n' > demo/helper.c100
printf 'module a; import helper; i32 main(){return helper.value()-42;}\n' > 'demo/tests/a first.c100'
printf 'module z; import helper; i32 main(){#check(helper.value()==42); return 0;}\n' > demo/tests/z.c100
trace lock lock --project demo -o pins
run() {
    trace "$1" test --project demo --locked pins --all-backends > answer 2> report
}
run valid
printf '6 passed, 0 failed, 0 errors\n' | cmp - answer
for mode in VM O0 O2; do
    for entry in 'a first' z; do
        printf 'TEST [%s] demo/tests/%s.c100\nPASS [%s] demo/tests/%s.c100\n' "$mode" "$entry" "$mode" "$entry"
    done
done | cmp - report
printf '\n' >> demo/helper.c100
rc=0
run stale || rc=$?
[ "$rc" = 1 ] && [ ! -s answer ] || exit 1
printf 'E0304 at [0,0)\n' | cmp - report
PROBE
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -e C100_OPT=off \
    -v "$project:/project" -v "$root/matrix.sh:/matrix.sh:ro" \
    -w /project "$image" /bin/sh /matrix.sh
awk -v libraries="$root/backend-libraries" -f .github/backend-inputs.awk "$project"/trace-*.*
# Match products by path across per-process traces. Trace files can sort
# out of execution order, and a total count can hide a reused executable.
awk -F'"' '
function reject() { print "Unexpected matrix operation", FILENAME, $0; bad=1 }
FNR==1 {
    role=FILENAME
    sub(/^.*\/trace-/, "", role)
    sub(/[.][0-9]+$/, "", role)
}
/^execve/ {
    if ($1!="execve(" || $0 !~ / = 0$/) reject()
    if ($2 ~ /^\/bin\/(mktemp|mkdir|mv|cp|cmp|rm|dd)$/) next
    if ($2=="/bin/stat") {
        if (NF!=17 || $4!="stat" || $6!="--dereference" ||
            $8!="--printf=%n\\\\0%d %i %f %h %s %.9Y %.9Z\\\\n" ||
            $10!="--" || $12!="/install/bin/c100" || $14!="/install/bin/c100-ir" ||
            $16!="/install/bin/c100-plan") reject()
        observations[role]++
        next
    }
    if ($2=="/install/bin/c100") { commands[role]++; next }
    if ($2=="/install/bin/c100-plan") {
        if (NF==5) plans[role]++
        else if (NF==9 && $6=="--scan-graph" && $8=="K") scans[role]++
        else if (NF!=7 || $6 !~ /^--(check|interpret|editor-check)$/) reject()
        next
    }
    if ($2=="/install/bin/c100-ir") {
        if (NF==7 && $6=="--check-project-locked") checks[role]++
        else if (role=="lock" && NF==7 && $6=="--lock-project") locks++
        else if (role!="stale" && NF==15 && $6=="--check-json") imports[role]++
        else if (role=="valid" && NF==9 && $6=="--test-case") {
            if ($8=="--interpret-project-locked") vm++
            else if ($8=="--project-locked-print-result") native++
            else reject()
        } else reject()
        next
    }
    if (role!="valid" || $2!=$4) { reject(); next }
    if ($2=="/bin/llc") {
        if (NF==7 && $6=="--version") next
        if (NF!=15 || $6!="-filetype=obj" || $8 !~ /^-O=[02]$/ ||
            $10!="-o" || $12 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/module[.]o$/ ||
            $14!="-" || objects[$12]++) reject()
        compiles[$8]++
    } else if ($2=="/bin/ld") {
        path=$18
        if (NF!=21 || $6!="-static" || $8!="-e" || $10!="_start" ||
            $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
            !sub(/\/product$/, "/module.o", path) || path!=$20 ||
            inputs[$20]++ || outputs[$18]++) reject()
        links++
    } else if (NF==5 && $2 ~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) {
        if (runs[$2]++) reject()
        executed++
    } else reject()
}
END {
    split("lock valid stale", roles, " ")
    for (i in roles) {
        r=roles[i]
        if (commands[r]!=1 || plans[r]!=1 || checks[r]!=(r=="stale" ? 1 : 2)) bad=1
    }
    for (p in objects) if (inputs[p]!=1) bad=1
    for (p in outputs) if (runs[p]!=1) bad=1
    if (observations["valid"]!=5 || observations["stale"]!=1 || observations["lock"] ||
        locks!=2 || imports["lock"]!=2 || imports["valid"]!=2 ||
        scans["lock"]!=2 || scans["valid"]!=3 || scans["stale"] ||
        vm!=2 || native!=4 || compiles["-O=0"]!=2 || compiles["-O=2"]!=2 ||
        links!=4 || executed!=4) bad=1
    if (bad) { print "Incomplete offline matrix evidence"; exit 1 }
}
' "$project"/trace-*.*
echo 'Offline matrix verified two VM tests and four distinct native links and executions. Stale imports stopped before execution.'
