#!/bin/sh
# Run from an empty writable directory with the direct install root as $1.
set -eu
export TMPDIR=.
cli=$1/bin/c100
PATH='' "$cli" --help > answer
case $(cat answer) in *'c100 --help | --version'*'self-rebuild --verify'*) ;; *) exit 1 ;; esac
PATH='' "$cli" --version > answer
read -r magic schema release target rest < "$1/examples/modules.lock"
printf 'c100 %s (self-hosted, %s)\n' "$release" "$target" | cmp - answer
# All three invocations must find the installed corpus without a checkout.
"$cli" test > answer
printf '26 cases, 0 failures\n' | cmp - answer
for level in 0 2; do
    "$cli" test --opt "$level" > answer
    printf '26 cases, 0 failures\n' | cmp - answer
done
# Time one compiler edit and its reversal. No optimizer or linker is involved.
"$cli" bench "$1/compiler/seed.c100" --replace '48 <= c' '49 <= c' \
    --samples 2 --warmup 0 --call digit 48 > answer
case $(cat answer) in *'"results":[1,0]'*) ;; *) exit 1 ;; esac
mkdir 'local $src'
src='entry
with space $name.c100'
helper='local $src/answer.c100'
pin='my lock'
out='@response file'
printf 'module answer; import std.math; pub i32 get(){return math.clamp(60,0,42);}\n' > "$helper"
printf 'module demo; import answer; i32 main(){return answer.get();}\n' > "$src"
"$cli" check "$src" --root 'local $src'
"$cli" lock "$src" -o "$pin" --root 'local $src'
"$cli" check "$src" --root 'local $src' --locked "$pin"
for status in miss hit; do
    C100_REPORT_CACHE=1 "$cli" build "$src" -o "$out" --root 'local $src' --locked "$pin" \
        --print-result --opt 2 --cache 'compiled code' 2>cache-report
    printf '{"schema":1,"nativeCache":"%s"}\n' "$status" | cmp - cache-report
done
"./$out" > answer
printf '42\n' | cmp - answer
cp "$out" saved
cp "$pin" saved.lock
PATH='' "$cli" status "$src" --locked "$pin" --root 'local $src' > answer
case $(cat answer) in *'"scope":"bindings"'*'"name":"get"'*'"file":"answer.c100"'*) ;; *) exit 1 ;; esac
C100_OPT=false "$cli" run "$src" --root 'local $src' --opt 0 --print-result --locked "$pin" > answer
printf '42\n' | cmp - answer
"$cli" run "$1/examples/modules.c100" --locked "$1/examples/modules.lock" --print-result > answer
printf '0\n' | cmp - answer

printf 'module sample;\ni32 main() {\nreturn 0; // }\n}' > messy.c100
"$cli" fmt messy.c100 > clean.c100
printf 'module sample;\ni32 main() {\n    return 0; // }\n}\n' | cmp - clean.c100
"$cli" fmt clean.c100 --check

# Installed catalogue paths stay usable without a backend or external utilities.
PATH='' "$cli" status > answer
case $(cat answer) in *'"compiler":"'"$cli"'","queries":["check","prove","index"'*) ;; *) exit 1 ;; esac
PATH='' "$cli" search "unsigned midpoint" > answer
case $(cat answer) in *'std.math.midpoint '*) ;; *) exit 1 ;; esac
PATH='' "$cli" examples std.compress --target=aarch64-linux-gnu --json > answer
case $(cat answer) in *'"entry":"transform_main"'*) ;; *) exit 1 ;; esac

PATH='' "$cli" test --examples > answer
case $(cat answer) in
    *'PASS examples/channels.c100'*'PASS examples/partial.c100'*'PASS examples/radical.c100'*'PASS examples/wire.c100'*'0 failures') ;;
    *) exit 1 ;;
esac

# Exercise project planning, test discovery and a pinned offline run.
mkdir demo demo/tests
cp "$1/examples/midpoint.c100" demo/main.c100
cp demo/main.c100 'demo/tests/.first case.c100'
"$cli" lock --project demo --entry -o entry-pins
PATH='' "$cli" check --project demo --entry --locked entry-pins
PATH='' "$cli" interpret --project demo --locked entry-pins > answer
printf '0\n' | cmp - answer
"$cli" lock --project demo -o suite-pins
PATH='' "$cli" test --project demo --locked suite-pins > answer
printf '1 passed, 0 failed, 0 errors\n' | cmp - answer

# Use the same lock and independent byte scripts in every execution mode.
mkdir events events/tests
cat > events/tests/reader.c100 <<'C100'
module reader;
async u32 verify(){
    match(await read_byte()){Some(n)=>{#check(n==0);} None=>{return 256;}}
    match(await read_byte()){Some(n)=>{#check(n==255);} None=>{return 256;}}
    match(await read_byte()){Some(n)=>{return 256;} None=>{return 0;}}
}
C100
"$cli" lock --project events -o event-pins
PATH='' "$cli" test --project events --locked event-pins --async verify --input-hex 00ff > answer
printf '1 passed, 0 failed, 0 errors\n' | cmp - answer
for level in 0 2; do
    "$cli" test --project events --locked event-pins --async verify --input-hex 00ff --opt "$level" > answer
    printf '1 passed, 0 failed, 0 errors\n' | cmp - answer
done

# The application itself has only a task entry. Keep the CLI checks
# separate from the bounded test runner, including an explicit lock.
cp events/tests/reader.c100 events/main.c100
"$cli" lock --project events --entry --async verify -o task-pins
PATH='' "$cli" check --project events --entry --async verify --locked task-pins --json > answer
case $(cat answer) in '{"schema":1,"revision":"r'*'","ok":true,"diagnostics":[]}') ;; *) exit 1 ;; esac
PATH='' "$cli" interpret --project events --async verify --locked task-pins --input-hex 00ff > answer
printf '0\n' | cmp - answer
for level in 0 2; do
    "$cli" run --project events --async verify --locked task-pins --input-hex 00ff --print-result --opt "$level" > answer
    printf '0\n' | cmp - answer
done

# Execution by the checked interpreter needs no compiler or linker.
C100_LLC=/missing C100_LD=/missing C100_OPT=/missing "$cli" eval "$1/examples/midpoint.c100" midpoint 40 44 > answer
printf '42\n' | cmp - answer
C100_LLC=/missing C100_LD=/missing C100_OPT=/missing "$cli" interpret "$1/examples/midpoint.c100" > answer
printf '0\n' | cmp - answer

PATH='' "$cli" eval "$src" --root 'local $src' --locked "$pin" main --fuel 100000 > answer
printf '42\n' | cmp - answer
PATH='' "$cli" interpret "$src" --locked "$pin" --root 'local $src' > answer
printf '42\n' | cmp - answer

printf 'handle midpoint\ncall @1 40 44\nreload 1\nquit\n' | PATH='' "$cli" live "$1/examples/midpoint.c100" > answer
case $(cat answer) in *'"value":42'*'"revision":2,"ok":true'*) ;; *) exit 1 ;; esac

# A row copied before suspension keeps its value. A pending task pins
# the checked generation until drain releases it for the next reload.
cat > rows.c100 <<'C100'
module rows;
async i32 answer(){
    auto a=[[1,2,3],[4,5,42]];
    auto copy=a;
    auto cell=fn[copy]()->i32{return copy[1][2];};
    a[1][2]=9;
    await yield_now();
    return cell();
}
C100
printf 'start answer\npoll\nreload 1\ndrain\nreload 1\nquit\n' |
    PATH='' "$cli" live rows.c100 > answer
case $(cat answer) in
    *'"task":0'*'"task":1'*'"error":"busy"'*'"value":42,"pending":false'*'"revision":2,"ok":true'*) ;;
    *) exit 1 ;;
esac

# Check the network library graph without granting sockets or starting
# an external solver. A timeout must never promote a site to proved.
# Pin all 304 obligations (229 DNS and 75 transport) in the std.net and std.dns dependency graph.
printf 'module services; import std.net; import std.dns;\n' > services.c100
"$cli" prove services.c100 --strict --json > verified
case $(cat verified) in
    *'"strict":true,"timeout":false,"proved":304,"unknown":0,"refuted":0'*) ;;
    *) exit 1 ;;
esac
"$cli" prove services.c100 --timeout 0 --json > expired
case $(cat expired) in
    *'"timeout":true,"proved":0,"unknown":304,"refuted":0'*) ;;
    *) exit 1 ;;
esac

"$cli" prove "$1/examples/midpoint.c100" --certify midpoint -o mid.cert --json > issued
"$cli" replay-proof "$1/examples/midpoint.c100" midpoint mid.cert --json > replayed
cmp issued replayed
case $(cat replayed) in *'"certificate":"checked"'*) ;; *) exit 1 ;; esac

"$cli" check "$1/examples/midpoint.c100" --require-cert midpoint mid.cert
rule=midpoint@ordered-quotient-v1
"$cli" check "$1/examples/midpoint.c100" --require-cert "$rule" mid.cert --json > answer
case $(cat answer) in
    *'"ok":true,"diagnostics":[],"certificate":"checked"'*'"requiredRule":"ordered-quotient-v1"'*) ;;
    *) exit 1 ;;
esac
cp mid.cert bad.cert
printf x >> bad.cert
rc=0
"$cli" check "$1/examples/midpoint.c100" --require-cert "$rule" bad.cert --json > answer || rc=$?
[ "$rc" = 1 ]
case $(cat answer) in
    *'"ok":false'*'"code":"E0700"'*'"start":14,"end":141'*'"certificate":"rejected"'*) ;;
    *) exit 1 ;;
esac
printf 'reload 1\ncall midpoint 40 44\nquit\n' |
    PATH='' "$cli" live "$1/examples/midpoint.c100" --require-cert midpoint mid.cert > answer
case $(cat answer) in *'"revision":2,"ok":true'*'"value":42'*) ;; *) exit 1 ;; esac

PATH='' "$cli" fuzz "$1/examples/midpoint.c100" midpoint --seed 84 --runs 1000 > answer
case $(cat answer) in *'"accepted":492,"rejected":508'*'"status":"passed"'*) ;; *) exit 1 ;; esac

printf 'module finite; #pure u8 next(u8 x) #requires(x<255){return x+1;}\n' > finite.c100
PATH='' "$cli" exhaustive finite.c100 next > answer
case $(cat answer) in *'"domain":256'*'"accepted":255,"rejected":1'*'"status":"proved"'*) ;; *) exit 1 ;; esac

printf 'module sample; #pure i32 divide(i32 x){return 1/x;} i32 main(){return 0;}\n' > main.c100
rc=0
"$cli" fuzz --project . divide --save case.json > answer || rc=$?
[ "$rc" = 1 ] && [ -s case.json ] || exit 1
case $(cat answer) in *'"trap":"T0002"'*) ;; *) exit 1 ;; esac
"$cli" replay --project . case.json > answer
case $(cat answer) in *'"reproduced":true'*) ;; *) exit 1 ;; esac
rc=0
"$cli" fuzz main.c100 divide --from case.json --runs 1 > answer || rc=$?
[ "$rc" = 1 ] || exit 1
case $(cat answer) in *'"trap":"T0002"'*) ;; *) exit 1 ;; esac

# An in-memory buffer need not have a backing file. The pinned checker
# accepts no project flags, environment or executable chosen by the client.
payload='{"jsonrpc":"2.0","method":"textDocument/didOpen","params":{"textDocument":{"uri":"file:///bad.c100","version":1,"text":"module bad; i32 main(){return missing;}"}}}'
query='{"jsonrpc":"2.0","id":1,"method":"c100/describe","params":{"id":"std.math.midpoint"}}'
printf 'Content-Length: %s\r\n\r\n%s' "${#payload}" "$payload" "${#query}" "$query" | PATH='' "$cli" lsp > answer
case $(cat answer) in
    *'"character":30'*'"character":37'*'"code":"E0301"'*'"id":1,"result":'*'"id":"std.math.midpoint"'*) ;;
    *) exit 1 ;;
esac

printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize"}' \
    '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"c100_index","arguments":{"file":"examples/midpoint.c100"}}}' \
    '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"c100_describe","arguments":{"scope":"library","id":"std.math.clamp"}}}' |
    PATH='' "$cli" mcp "$1" > answer
case $(cat answer) in *'"protocolVersion"'*'"structuredContent"'*'"name":"midpoint"'*'"start":14,"end":141'*'"id":3'*'"structuredContent"'*'"id":"std.math.clamp"'*) ;; *) exit 1 ;; esac
PATH='' "$cli" index "$1/examples/midpoint.c100" > answer
case $(cat answer) in *'"scope":"functions"'*'"name":"midpoint"'*'"name":"main"'*) ;; *) exit 1 ;; esac

# Propagate ordinary process status and distinguish source and tool failures.
expect() {
    want=$1
    shift
    status=0
    "$cli" "$@" >stdout 2>stderr || status=$?
    if [ "$want" != "$status" ] || [ -s stdout ]; then cat stderr; exit 1; fi
    cmp saved "$out"
    cmp saved.lock "$pin"
}
expect 42 run "$src" --root 'local $src'
expect 2 build "$src" -o "$out" --print-result --print-result
expect 2 build "$src" -o "$out" --opt 1
expect 2 build "$src" -o "$out" --opt 0 --opt 2
expect 2 build "$src" -o "$pin" --locked "$pin"
expect 2 build "$src" -o "$src"
expect 2 run "$src" -o "$out"
expect 2 check "$src" --opt 0
expect 2 lock "$src" -o "$pin" --locked "$pin"
expect 2 build "$src" --root 'local $src'
expect 2 run "$src" --root ''
expect 2 run "$src" --other
# Shell builtins cannot stand in for a trusted LLVM executable.
# The host tests also cover failure and empty output after version checks.
C100_OPT=false expect 2 build "$src" --root 'local $src' --opt 2 -o "$out"
C100_OPT=true expect 2 build "$src" --root 'local $src' --opt 2 -o "$out"
C100_LLC=false expect 2 build "$src" --root 'local $src' -o "$out"
C100_LD=false expect 2 build "$src" --root 'local $src' -o "$out"
printf '\n' >> "$helper"
expect 1 eval "$src" --root 'local $src' --locked "$pin" main
case $(cat stderr) in 'E0304 at '*) ;; *) exit 1 ;; esac
expect 1 interpret "$src" --root 'local $src' --locked "$pin"
case $(cat stderr) in 'E0304 at '*) ;; *) exit 1 ;; esac
expect 1 build "$src" --root 'local $src' --locked "$pin" -o "$out"
case $(cat stderr) in 'E0304 at '*) ;; *) exit 1 ;; esac
printf 'module demo; i32 main(){return false;}\n' > "$src"
expect 1 build "$src" -o "$out"
case $(cat stderr) in 'E0400 at '*) ;; *) exit 1 ;; esac
expect 1 lock "$src" -o "$pin"
printf 'module demo; i32 main(){#check(false);return 0;}\n' > "$src"
expect 101 run "$src" --opt 2 --print-result
case $(cat stderr) in 'T0003 at '*) ;; *) exit 1 ;; esac
# The producer has no C frontend, C headers or runtime objects.
printf 'module numbers; import answer; pub i32 value(){return answer.get();} pub i32 first(slice<i32> xs){return xs[0];}\n' > "$src"
cp "$src" 'local $src/main.c100'
"$cli" lock --project 'local $src' --c-api --entry --export value -o 'ABI pins'
"$cli" build "$src" --root 'local $src' --c-api --export value -o 'ABI debug'
"$cli" build --project 'local $src' --locked 'ABI pins' --opt 2 --export value --c-api -o 'ABI optimized'
cmp 'ABI debug/c100.h' 'ABI optimized/c100.h'
[ -s 'ABI debug/libc100.so' ] && [ -s 'ABI optimized/libc100.so' ] || exit 1
expect 2 build "$src" --c-api --export value -o 'ABI debug'
expect 1 build "$src" --root 'local $src' --c-api --export value --locked "$pin" -o api
case $(cat stderr) in 'E0304 at '*) ;; *) exit 1 ;; esac
printf 'module numbers; pub i32 bad(){return false;}\n' > "$src"
expect 1 build "$src" --c-api -o api
[ ! -e api ] || exit 1
for file in .c100.*; do [ ! -e "$file" ] || exit 1; done
echo 'Direct CLI passed locked projects, optimized and unoptimized execution, status, traps and rollback.'
