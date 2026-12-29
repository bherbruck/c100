#!/bin/sh
# Exercise proof caching with the same read-only installation as self-rebuild.
set -eu
root=$1
image=$2
out=$root/proof-cache
mkdir "$out"
cat > "$root/prove.sh" <<'PROBE'
set -eu
export TMPDIR=.
trace() {
    label=$1
    shift
    /bin/strace -ff -qq -s 1024 -o "trace-$label" \
        -e trace=execve,execveat,open,openat,openat2,creat,fork,vfork,clone,clone3,clock_gettime \
        /install/bin/c100 "$@"
}
issue() {
    trace "$1" prove source.c100 --certify midpoint --json --proof-cache rows -o art > "$1.json"
}
slot=rows/c100-proof-34
if [ "$1" = first ]; then
printf 'module other;\n' > other.c100
{ IFS= read -r header; printf '%s\nimport other;\n' "$header"; cat; } < /install/examples/midpoint.c100 > source.c100
issue cold
cp art reference
cp "$slot" lemma
issue hit
cmp art reference
cmp "$slot" lemma
trace replay replay-proof source.c100 midpoint art --json > replay.json
exit 0
fi
# A recognized record with a forged coefficient must fail replay.
cp forged "$slot"
issue damaged
cmp art reference
cmp "$slot" lemma
# Change the graph after pinning it. Leave both artifacts untouched.
trace pin lock source.c100 -o pin > receipt
printf '\n' >> other.c100
status=0
trace stale prove source.c100 --certify midpoint --json --proof-cache rows --locked pin -o art > stale.json || status=$?
test "$status" = 1
cmp art reference
cmp "$slot" lemma
PROBE
exercise() {
    docker run --rm --pull=never --read-only --network=none --cap-drop=ALL \
        --security-opt=no-new-privileges --user "$(id -u):$(id -g)" \
        --tmpfs /tmp:mode=1777 -e LC_ALL=C -e PATH=/bin -e LD_LIBRARY_PATH=/lib \
        -v "$out:/work" -w /work -v "$root/prove.sh:/prove.sh:ro" "$image" \
        /bin/sh /prove.sh "$1"
}
exercise first
sed 's/lin 4 1 1 1/lin 4 1 1 0/' "$out/lemma" > "$out/forged"
if cmp -s "$out/lemma" "$out/forged"; then exit 1; fi
exercise second

for label in cold hit damaged replay; do
    grep -q '"ok":true,"certificate":"checked"' "$out/$label.json"
    grep -q '"native_code":false' "$out/$label.json"
done
grep -q '"ok":false,.*"code":"E0304"' "$out/stale.json"
grep -Eq '"cacheHit":true,"lemmaHits":1,"lemmas":1,"derive_ns":0,"replay_ns":[1-9][0-9]*,"cache_ns":[1-9][0-9]*}' "$out/hit.json"
for label in cold damaged; do
    grep -Eq '"cacheHit":false,"lemmaHits":0,"lemmas":1,"derive_ns":[1-9][0-9]*,"replay_ns":[1-9][0-9]*,"cache_ns":[1-9][0-9]*}' "$out/$label.json"
done

# Only the compiler reads the import. It must reopen it exactly once
# per check. Only a planner in compiler mode may read the clock.
awk -F'"' '
function reject() { print FILENAME ": " $0 > "/dev/stderr"; bad=1 }
function expect(label,program,args,n) { left[label,program,args]=n }
function start(label,action,plans,checks,clocks) {
    expect(label,"c100",action,1)
    expect(label,"c100-plan","",1)
    expect(label,"c100-plan","--interpret",checks)
    expect(label,"c100-plan","--compiler",plans)
    times[label]=clocks
}
function cached(label,plans,clocks,issued,replayed) {
    start(label,prove " -o art",plans,4,clocks)
    expect(label,"c100-ir","--lock-project",1)
    expect(label,"c100-ir","--proof-goals-project-locked midpoint",1)
    expect(label,"c100-ir","--certify-project-locked midpoint",issued)
    expect(label,"c100-ir","--replay-proof-project-locked midpoint",replayed)
    expect(label,"c100-ir","--check-project-locked",3)
}
BEGIN {
    prove="prove source.c100 --certify midpoint --json --proof-cache rows"
    cached("cold",14,5,1,1)
    cached("hit",13,4,0,1)
    cached("damaged",18,7,1,2)
    start("pin","lock source.c100 -o pin",0,2,0)
    expect("pin","c100-ir","--lock-project",1)
    expect("pin","c100-ir","--check-json 1 entry . .",1)
    start("replay","replay-proof source.c100 midpoint art --json",0,1,0)
    expect("replay","c100-plan","--scan-graph P",2)
    expect("replay","c100-ir","--replay-proof-project midpoint",2)
    expect("replay","c100-ir","--check-json 0 source.c100 . /install/bin/..",2)
    start("stale",prove " --locked pin -o art",1,2,1)
    expect("stale","c100-ir","--proof-goals-project-locked midpoint",1)
    expect("stale","c100-ir","--check-json 9 source.c100 . /install/bin/.. midpoint",1)
}
FNR==1 {
    label=FILENAME
    sub(/^.*\/trace-/,"",label)
    sub(/[.][0-9]+$/,"",label)
    program=""
    timed=0
}
program ~ /^c100-(plan|ir)$/ && /^(clone|fork|vfork|exec)/ { reject() }
/^execveat/ { reject() }
/^execve\(/ {
    if (!/ = 0$/) reject()
    if ($2 ~ /^\/bin\/(cat|cmp|cp|dd|flock|id|mkdir|mktemp|mv|rm|stat)$/) { program=""; next }
    if ($2 !~ /^\/install\/bin\/c100(-ir|-plan)?$/ || $4!=$2) reject()
    program=substr($2,14)
    args=""
    for (i=6;i<NF;i+=2) {
        if ($i=="" || $i ~ /[[:space:]]/) reject()
        args=args (i==6 ? "" : " ") $i
    }
    if (--left[label,program,args]<0) reject()
    if (program=="c100-ir") reads[FILENAME]++
    next
}
/^clock_gettime/ {
    if (program!="c100-plan" || args!="--compiler" || timed++ ||
        !/^clock_gettime\(CLOCK_MONOTONIC, .* = 0$/) reject()
    times[label]--
}
program ~ /^c100-(plan|ir)$/ && /^(open|creat)/ {
    if (program!="c100-ir" || $1!="openat2(3, " || $2!="other.c100" ||
        !/O_RDONLY/ || !/RESOLVE_NO_SYMLINKS/ || !/RESOLVE_BENEATH/ || !/ = [0-9]+$/) reject()
    reads[FILENAME]--
}
END {
    for (k in left) if (left[k]) { print "Unexpected count", k, left[k] > "/dev/stderr"; bad=1 }
    for (k in times) if (times[k]) bad=1
    for (k in reads) if (reads[k]) bad=1
    if (bad) exit 1
}
' "$out"/trace-*.*
echo 'Offline proof caching passed monotonic timing, independent replay, damaged lemma recovery and stale import refusal.'
