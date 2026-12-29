#!/bin/sh
# The caller supplies the trusted offline image and both checked releases.
set -eu
root=$1
image=$2
project=$root/upgrade-cache
mkdir "$project"
cat > "$root/cache.sh" <<'PROBE'
set -eu
export TMPDIR=. C100_REPORT_CACHE=1
trace() {
    label=$1
    shift
    /bin/strace -ff -qq -s 1024 -o "trace-$label" \
        -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3 "$@"
}
# Keep argv, working directory, launcher and backends unchanged. Both
# installations stay read-only. Only private links change targets.
mkdir bin
for tool in c100 c100-ir c100-plan; do ln -s "/install/bin/$tool" "bin/$tool"; done
printf 'module demo; import number; i32 main(){return number.value();}\n' > main.c100
printf 'module number; pub i32 value(){return 42;}\n' > number.c100
cli=$PWD/bin/c100
trace lock "$cli" lock main.c100 -o pin
cp pin expected.pin
build() {
    trace "$1" "$cli" build main.c100 --locked pin --print-result --cache cache --opt 0 -o result > stdout 2> report
}
for stage in original compiler planner; do
    case $stage in
        compiler) ln -sfT /next/bin/c100-ir bin/c100-ir ;;
        planner) ln -sfT /next/bin/c100-plan bin/c100-plan ;;
    esac
    trace "$stage-ir" "$cli" emit-llvm main.c100 --locked pin --print-result > module.ll
    if [ "$stage" = original ]; then cp module.ll expected.ll; fi
    cmp expected.ll module.ll
    for state in miss hit; do
        build "$stage-$state"
        [ ! -s stdout ]
        printf '{"schema":1,"nativeCache":"%s"}\n' "$state" | cmp - report
        trace "$stage-$state-run" ./result > answer
        printf '42\n' | cmp - answer
        if [ "$stage-$state" = original-miss ]; then cp result expected; fi
        cmp expected result
    done
done
# A whitespace-only dependency edit preserves LLVM bytes. The stale
# lock must still stop the build before lookup or publication.
published() { stat -Lc '%n:%d:%i:%s:%y:%z' -- result pin cache/*; }
published > before
printf '\n' >> number.c100
trace stale-ir "$cli" emit-llvm main.c100 --root . --print-result > module.ll
cmp expected.ll module.ll
rc=0
build stale || rc=$?
[ "$rc" = 1 ] && [ ! -s stdout ] || exit 1
case $(cat report) in 'E0304 at '*) ;; *) exit 1 ;; esac
cmp expected result
cmp expected.pin pin
published > after
cmp before after
PROBE
docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
    --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
    --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
    -e C100_LLC=/bin/llc -e C100_LD=/bin/ld -e C100_OPT=off \
    -v "$root/unpack/c100-ir-linux-x86_64:/next:ro" -v "$project:/project" \
    -v "$root/cache.sh:/cache.sh:ro" -w /project "$image" /bin/sh /cache.sh
awk -v libraries="$root/backend-libraries" -f .github/backend-inputs.awk "$project"/trace-*.*
# Attribute work to individual requests. The same aggregate backend count
# could conceal rebuilding a hit while reusing stale code on a miss.
awk -F'"' '
function reject() { print "Unexpected cache operation", FILENAME, $0; bad=1 }
function checked(request, mode) {
    if (commands[request]!=1 || plans[request]!=1 || calls[request,mode]!=1 || imports[request,mode]!=1) {
        print "Incomplete cache checks", request, mode
        bad=1
    }
}
FNR==1 {
    role=FILENAME
    sub(/^.*\/trace-/, "", role)
    sub(/[.][0-9]+$/, "", role)
    compiler=closed=0
}
/^execve/ {
    if ($1!="execve(" || $0 !~ / = 0$/) reject()
    if ($2=="/bin/stat" && $8=="%s") reject()
    if ($2 ~ /^\/bin\/(mktemp|mkdir|mv|cp|cmp|rm|chmod|stat|id)$/) next
    if ($2=="/bin/flock" && NF==9 && $4=="flock" && $6=="-x" && $8=="7") { locks[role]++; next }
    if ($2=="/bin/dd") {
        if ($4!="dd" || role !~ /-(hit|miss)$/) reject()
        if (NF==19 && $6 ~ /^if=\/proc\/self\/fd\/7\/c100-native-[0-9]+$/ &&
            $8 ~ /^of=([.]\/)+[.]c100[.][A-Za-z0-9]+\/observed$/ &&
            $10=="iflag=nofollow,nonblock,fullblock" && $12=="conv=excl" &&
            $14=="bs=1536011" && $16=="count=1" && $18=="status=none") {
            cacheReads[role]++
            next
        }
        if (NF!=15 || $8!="iflag=nofollow,nonblock,fullblock" ||
            $12!="count=1" || $14!="status=none") reject()
        if ($10=="bs=1536011" && $6 ~ /^if=\/proc\/self\/fd\/7\/[.]c100[.][A-Za-z0-9]+\/record$/) staged[role]++
        else if ($10=="bs=1536011" && $6 ~ /^if=([.]\/)+[.]c100[.][A-Za-z0-9]+\/observed$/) observed[role]++
        else if ($10=="bs=512001" && $6 ~ /^if=([.]\/)+[.]c100[.][A-Za-z0-9]+\/product$/) products[role]++
        else if ($10=="bs=512001" && $6=="if=result") committed[role]++
        else reject()
        next
    }
    if ($4!=$2) reject()
    if ($2=="/project/bin/c100") { commands[role]++; next }
    if ($2=="/project/bin/c100-plan") {
        closed=1
        if (NF==5) plans[role]++
        else if (NF==7 && $6=="--interpret" && role=="lock") pinPlans++
        else if (NF==7 && $6=="--compiler" && role ~ /-(miss|hit)$/) cachePlans[role]++
        else if (NF==7 && $6=="--lock-project" && role ~ /-(miss|hit)$/) records[role]++
        else if (NF==9 && $6=="--check-json" && $8=="K" && role ~ /-(miss|hit)$/) keySizes[role]++
        else if (NF==9 && $6=="--check-json" && $8=="W" && role ~ /-miss$/) productSizes[role]++
        else reject()
        next
    }
    if ($2=="/project/bin/c100-ir") {
        if ($6=="--check-json") {
            if (NF!=15 || $8!="1" || $12!="." || $14!=".") reject()
            if (role=="lock") {
                if ($10!="entry") reject()
            } else if (role !~ /-(hit|miss)$/ || $10!="native") reject()
        } else if (NF!=7 || $6 !~ /^--(lock-project|project(-locked)?-print-result|check-project-locked)$/) reject()
        compiler=$6
        calls[role,compiler]++
        next
    }
    if ($2=="/bin/llc") {
        if (role !~ /-miss$/ || NF!=15 || $6!="-filetype=obj" || $8!="-O=0" || $10!="-o" ||
            $12 !~ /^([.]\/)+[.]c100[.][A-Za-z0-9]+\/module[.]o$/ || $14!="-") reject()
        objects[role]=$12
        generations++
        next
    }
    if ($2=="/bin/ld") {
        product=$20
        if (role !~ /-miss$/ || NF!=21 || $6!="-static" || $8!="-e" || $10!="_start" ||
            $12!="--build-id=none" || $14!="--fatal-warnings" || $16!="-o" ||
            !sub(/module[.]o$/, "product", product) || $18!=product) reject()
        inputs[role]=$20
        links++
        next
    }
    if ($2=="./result" && NF==5 && role ~ /-(miss|hit)-run$/) { runs[role]++; closed=1; next }
    reject()
}
closed && /^(open|creat)/ { reject() }
compiler && /^(open|creat)/ {
    if ($1!="openat2(3, " || $2!="number.c100" || !/O_RDONLY/ ||
        !/RESOLVE_NO_SYMLINKS/ || !/RESOLVE_BENEATH/ || !/ = [0-9]+$/) reject()
    imports[role,compiler]++
}
END {
    checked("lock", "--lock-project")
    checked("lock", "--check-json")
    if (pinPlans!=2) bad=1
    checked("stale-ir", "--project-print-result")
    checked("stale", "--project-locked-print-result")
    split("original compiler planner", stages, " ")
    for (i in stages) {
        checked(stages[i] "-ir", "--project-locked-print-result")
        miss=stages[i] "-miss"
        if (!objects[miss] || objects[miss]!=inputs[miss]) bad=1
        for (j=0;j<=1;j++) {
            key=stages[i] (j ? "-hit" : "-miss")
            checked(key, "--project-locked-print-result")
            checked(key, "--check-project-locked")
            checked(key, "--check-json")
            if (locks[key]!=1 || runs[key "-run"]!=1) bad=1
            if (keySizes[key]!=1 || productSizes[key]!=1-j) bad=1
            if (j) {
                if (cacheReads[key]!=1 || observed[key]!=1 || products[key]!=1 ||
                    staged[key] || committed[key] || cachePlans[key]!=5 || records[key]!=5) bad=1
            } else {
                # A hash collision on upgrade can require reading the
                # previous entry and rejecting its different tool key.
                if (cacheReads[key]>1 || observed[key] || products[key]!=1 ||
                    staged[key]!=2 || committed[key]!=1 ||
                    cachePlans[key]!=5+cacheReads[key] || records[key]!=6+cacheReads[key]) bad=1
            }
        }
    }
    if (bad || links!=3 || generations!=3 || locks["stale"]) exit 1
}
' "$project"/trace-*.*
echo 'Offline compiler and planner upgrades each forced a fresh link. Cache hits rechecked imports and a stale lock stopped before lookup.'
