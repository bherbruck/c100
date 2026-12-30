#!/bin/sh
# Installed as bin/c100. Keep paths in argv, lower the C100 plan with
# literal process arguments, and publish only completed artifacts.
set -efu
umask 077
fail() {
    printf 'c100: %s\n' "$*" >&2
    exit 2
}
help_text() {
    printf '%s\n' \
        'c100 --help | --version' \
        'c100 ci [--plan] [--opt 2]' \
        'c100 build --project DIR --linux-loopback-tls [--locked DIR] [--opt 0|2] -o FILE' \
        'c100 run --project DIR --linux-loopback-tls (--tls CA CHAIN KEY | --tls-peer CA HOST PIN | --tls-peer-crl BUNDLE HOST PIN | --mtls-peer CA HOST PIN CHAIN KEY | --tls-listen CHAIN KEY PIN | --mtls-listen CHAIN KEY CA PIN | --mtls-name CHAIN KEY CA NAME PIN | --mtls-serve CHAIN KEY CA NAME PIN COUNT | --tls-serve CHAIN KEY PIN COUNT) [--locked DIR] [--opt 0|2]' \
        'c100 build|run --project DIR --linux-loopback [--locked DIR] [--opt 0|2] (build requires -o FILE, run accepts --input-file PATH or --tcp-peer PIN or --udp-peer PIN or --tcp-listen PIN or --tcp-serve PIN COUNT or --dns-query PIN HOST A|AAAA)' \
        'c100 lock|build|run FILE --linux-loopback [--root DIR] (run also accepts --input-file PATH or --tcp-peer PIN or --udp-peer PIN or --tcp-listen PIN or --tcp-serve PIN COUNT or --dns-query PIN HOST A|AAAA)' \
        'c100 lock|build FILE --linux-loopback-tls [--root DIR] -o OUTPUT' \
        'c100 run FILE --linux-loopback-tls (--tls CA CHAIN KEY | --tls-peer CA HOST PIN | --tls-peer-crl BUNDLE HOST PIN | --mtls-peer CA HOST PIN CHAIN KEY | --tls-listen CHAIN KEY PIN | --mtls-listen CHAIN KEY CA PIN | --mtls-name CHAIN KEY CA NAME PIN | --mtls-serve CHAIN KEY CA NAME PIN COUNT | --tls-serve CHAIN KEY PIN COUNT) [--root DIR] [--locked PIN] [--opt 0|2]' \
        'c100 check --project DIR [--entry [--json] [--async NAME] [--require-cert NAME[@RULE] CERT]...] [--locked DIR]' \
        'c100 lock --project DIR [--entry [--c-api | --async NAME | --linux-loopback | --linux-loopback-tls]] (-o NEW_DIR | --verify DIR)' \
        'c100 interpret --project DIR [--locked DIR] [--async NAME [--input-hex HEX]]' \
        'c100 test --project DIR [--locked DIR] [--opt 0|2 [--threads | --serial] | --all-backends] [--async NAME [--input-hex HEX]]' \
        'c100 run|build --project DIR [--locked DIR] [--threads | --serial | --async NAME [--input-hex HEX | --stdin | --input-file | --input-tcp]] [--opt 0|2] [--print-result] (build requires -o FILE)' \
        'c100 doc FILE [--root DIR] [--locked PIN]' \
        'c100 doc --project DIR [--locked LOCKDIR]' \
        'c100 fmt --project DIR --check [--locked DIR]' \
        'c100 fmt FILE [--check | --json]' \
        'c100 mcp [ROOT] | mcp --project DIR [--locked PINS]' \
        'c100 search TEXT | describe ID | examples ID | capabilities [--target TRIPLE] [--json]' \
        'c100 status [--json] | index|status FILE [--bindings] [--root DIR] [--locked PIN]' \
        'c100 index|status --project DIR [--bindings] [--async NAME] [--locked PINS]' \
        'c100 dist [--from DIR] (-o NEW_ARCHIVE.tar.gz | --check ARCHIVE.tar.gz)' \
        'c100 bench --project DIR --replace FROM TO [--locked PINS] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]] [--native LLC LD] [--samples N] [--warmup N] --call NAME [ARG ...]' \
        'c100 bench FILE --replace FROM TO [--root DIR] [--locked PIN] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]] [--native LLC LD] [--samples N] [--warmup N] --call NAME [ARG ...]' \
        'c100 self-rebuild --verify | [--from CHECKOUT] -o NEW_DIR (insert --opt 2 before either option for full compiler optimization)' \
        'c100 lsp [ROOT] | lsp --project DIR [--locked PINS]' \
        'c100 test --examples' \
        'c100 test [--lint | --opt 0|2 | --all-backends]' \
        'c100 test --manifest FILE [--lint | --opt 0|2 | --all-backends]' \
        'c100 test [--root DIR] [--opt 0|2 [--threads | --serial]] [--async NAME [--input-hex HEX]] [--] FILE ...' \
        'c100 test FILE --locked PIN [--root DIR] [--opt 0|2 [--threads | --serial]] [--async NAME [--input-hex HEX]]' \
        'c100 fuzz --project DIR NAME [--runs N] [--seed N] [--fuel N] [--locked DIR]' \
        'c100 fuzz FILE NAME [--runs N] [--seed N] [--fuel N] [--root DIR] [--locked PIN]' \
        'c100 fuzz also accepts --save NEW_CASE and --from CASE' \
        'c100 toolchain (report the --opt 2 pipeline. C100_OPT=off selects codegen only)' \
        'c100 replay FILE CASE [--root DIR] [--locked PIN]' \
        'c100 replay --project DIR CASE [--locked DIR]' \
        'c100 exhaustive --project DIR NAME [--fuel N] [--locked DIR]' \
        'c100 exhaustive FILE NAME [--fuel N] [--root DIR] [--locked PIN]' \
        'c100 schedule (FILE [--root DIR] | --project DIR) [--locked PIN_OR_DIR] NAME [--seed N] [--steps N] [--runs N] [--input-hex HEX] [--shrink] [--save FILE]' \
        'c100 schedule (FILE [--root DIR] | --project DIR) [--locked PIN_OR_DIR] NAME --replay FILE' \
        'c100 eval --project DIR [--locked PINS] FUNCTION [ARG ...] [--fuel N]' \
        'c100 eval --project DIR FUNCTION [--locked PINS] [ARG ...] [--fuel N]' \
        'c100 eval FILE [--root DIR] [--locked PIN] FUNCTION [ARG ...] [--fuel N]' \
        'c100 eval FILE FUNCTION [--root DIR] [--locked PIN] [ARG ...] [--fuel N]' \
        'for async eval, pass [--trace] [--input-hex HEX] in place of scalar arguments and fuel' \
        'c100 prove --project DIR --entry [--async NAME] [--locked PINS] [--strict] [--timeout MS] [--json]' \
        'c100 prove --project DIR --entry [--async NAME] [--locked PINS] --certify NAME -o CERT [--strict] [--proof-cache DIR] [--json]' \
        'c100 replay-proof --project DIR --entry [--async NAME] [--locked PINS] NAME[@RULE] CERT [--json]' \
        'c100 prove --project DIR --certificate-coverage --json [--locked PINS]' \
        'c100 prove --project DIR --entry [--async NAME] --exhaustive NAME [--strict] [--timeout MS] [--json] [--locked PINS]' \
        'c100 prove FILE --exhaustive NAME [--strict] [--timeout MS] [--json] [--root DIR] [--locked PIN]' \
        'c100 prove FILE [--json] [--strict] [--timeout MS] [--root DIR] [--locked PIN]' \
        'c100 prove FILE --certificate-coverage --json [--strict] [--root DIR] [--locked PIN]' \
        'c100 prove FILE --certify NAME -o CERT [--strict] [--proof-cache DIR] [--root DIR] [--locked PIN] [--json]' \
        'c100 replay-proof FILE NAME[@RULE] CERT [--root DIR] [--locked PIN] [--json]' \
        'c100 serve FILE --session NAME [--root DIR] [--locked PIN] [--extend] [--watch] [--native /path/to/llc /path/to/ld [--allow-pool | --allow-threads]] [--require-cert FUNCTION[@RULE] CERT | --derive-cert FUNCTION[@RULE]]' \
        'c100 serve --project DIR --session NAME [--extend] [--watch] [--locked PINS] [--async NAME | --native /path/to/llc /path/to/ld [--allow-pool | --allow-threads]] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]]' \
        'c100 watch FILE [--extend] [--root DIR] [--locked PIN] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]] [--call FUNCTION [ARG ...] | --step FUNCTION]' \
        'c100 watch --project DIR [--extend] [--locked DIR] [--async NAME | --native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]] [--call FUNCTION [ARG ...] | --step FUNCTION]' \
        'c100 client NAME COMMAND [ARG ...]' \
        'c100 live --project DIR [--extend] [--locked PINS] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]]' \
        'c100 live FILE [--extend] [--root DIR] [--locked PIN] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT | --derive-cert NAME[@RULE]]' \
        'ordinary check, build, run, fuzz and exhaustive accept up to 32 --require-cert NAME[@RULE] CERT pairs' \
        'c100 interpret FILE [--root DIR] [--locked PIN]' \
        'c100 ir --project DIR [--locked PINS]' \
        'c100 ir FILE [--root DIR] [--locked PIN]' \
        'c100 tokens FILE [--root DIR]' \
        'c100 check (FILE [--root DIR] | --project DIR --entry) [--locked PIN_OR_DIR] (--c-imports | --c-api [--export NAME]... [--require-cert NAME[@RULE] CERT]...) [--c-declarations HEADER]' \
        'c100 c-header (FILE [--root DIR] | --project DIR) --c-api [--locked PIN_OR_DIR] [--export NAME]... [--require-cert NAME CERT]...' \
        'c100 c-header --project DIR [--locked DIR]' \
        'c100 lock --project DIR --entry --c-imports (-o NEWDIR | --verify DIR)' \
        'c100 build|run --project DIR (--c-imports ADAPTER.c [--c-object EXTRA.o] | --c-object ADAPTER.o) [--c-declarations HEADER] [--locked DIR] [--opt 0|2] (build requires -o FILE)' \
        'c100 c-header FILE [--root DIR] [--locked PIN]' \
        'c100 lock FILE --c-imports [--root DIR] -o PIN' \
        'c100 build|run FILE --c-imports ADAPTER.c [--c-object EXTRA.o] [--c-declarations HEADER] [--root DIR] [--locked PIN] [--opt 0|2] (build requires -o OUTPUT)' \
        'c100 build|run FILE --c-object ADAPTER.o [--c-declarations HEADER] [--root DIR] [--locked PIN] [--opt 0|2] (build requires -o OUTPUT)' \
        'c100 llvm accepts the same options as emit-llvm' \
        'c100 emit-llvm FILE [--root DIR] [--locked PIN] [--async NAME [--input-hex HEX]] [--print-result]' \
        'c100 emit-llvm --project DIR [--locked PINS] [--async NAME [--input-hex HEX]] [--print-result]' \
        'c100 emit-llvm (FILE [--root DIR] | --project DIR) [--locked PIN_OR_DIR] (--c-api [--export NAME]... [--require-cert NAME CERT]... | --c-imports)' \
        'c100 emit-llvm (FILE [--root DIR] | --project DIR) [--locked PIN_OR_DIR] (--freestanding [--target TRIPLE] | --transform | --transform-aarch64)' \
        'c100 check --project DIR --entry --freestanding [--target TRIPLE] [--locked PINS] [--json]' \
        'c100 lock --project DIR --entry --freestanding [--target TRIPLE] (-o NEWDIR | --verify PINS)' \
        'c100 build --project DIR --freestanding [--target TRIPLE] [--locked PINS] [--opt 0|2] -o OBJECT' \
        'c100 check|build|lock FILE --freestanding [--target x86_64-pc-linux-gnu|aarch64-linux-gnu] [--root DIR] [--locked PIN] (check accepts --json, lock and build require -o FILE, build accepts --opt 0|2)' \
        'c100 check FILE [--json] [--root DIR] [--locked PIN] [--require-cert NAME[@RULE] CERT]...' \
        'c100 lock FILE [--root DIR] -o PIN' \
        'c100 build --project DIR --c-api [--c-declarations HEADER] [--locked PINS] [--opt 0|2] -o NEW_DIR' \
        'c100 build FILE --c-api [--c-declarations HEADER] [--root DIR] [--locked PIN] [--opt 0|2] -o NEW_DIR' \
        'each --c-api command accepts repeated --export NAME selectors' \
        'C library builds accept up to 16 --require-cert NAME[@RULE] CERT pairs with distinct names' \
        'c100 build FILE [--root DIR] [--locked PIN] [--threads | --serial] [--opt 0|2] [--print-result] -o FILE' \
        'synchronous file and project builds also accept --cache DIR' \
        'c100 run FILE --async NAME --trace [--seed N] [--steps N] [--input-hex HEX] [--root DIR] [--locked PIN]' \
        'c100 run --project DIR --async NAME --trace [--seed N] [--steps N] [--input-hex HEX] [--locked PINS]' \
        'c100 run FILE [--root DIR] [--locked PIN] [--threads | --serial] [--opt 0|2] [--print-result]' \
        'c100 build FILE (--threads-record | --threads-replay) --async NAME [--root DIR] [--locked PIN] [--opt 0|2] -o FILE' \
        'build and run accept --threads --async NAME [--stdin] on files and projects' \
        'lock FILE and lock --project DIR --entry also accept --threads --async NAME' \
        'build and run also accept --async NAME [--input-hex HEX | --stdin | --input-file | --input-tcp]' \
        'run requires PATH after --input-file or FD after --input-tcp. Only scripts allow --print-result.'
}
usage() {
    help_text >&2
    exit 2
}
case $0 in */*) bin=${0%/*} ;; *) fail 'cannot locate installation' ;; esac
plan=$(printf '%s\000' "$@" '' | "$bin/c100-plan") || usage
read -r argc dirarg pinarg outarg actions <<EOF
$plan
EOF
[ "$argc" = "$#" ] && [ -n "$actions" ] || fail 'incomplete command plan'
# Installed CI uses fixed commands only. Check the complete schedule
# before touching the working directory or invoking a child command.
case $actions in
    '220 '*|'221 '*)
        request=${actions%% *}
        jobs=${actions#* }
        steps='check-lock examples fuzz issue replay acceptance-O0 acceptance-O2 async-O2 maps-VM maps-serial-O2 maps-pool-O2 maps-threads-O2 core-x86_64 core-aarch64 self-rebuild'
        case $jobs in
            "$steps"|"$steps-O2") ;;
            *) fail 'incomplete installed validation plan' ;;
        esac
        if [ "$request" = 221 ]; then printf '%s\n' $jobs; exit 0; fi
        work=$(mktemp -d "${TMPDIR:-.}/.c100.XXXXXXXX") || fail 'cannot create validation directory'
        trap 'rm -rf -- "$work"' EXIT
        trap 'exit 2' HUP INT TERM PIPE
        examples=$bin/../examples
        sample=$examples/midpoint.c100
        batch=$examples/parallel/batch.c100
        cancel=$examples/parallel/try_map.c100
        for job in $jobs; do
            printf 'CI %s\n' "$job" >&2
            case $job in
                check-lock) "$bin/c100" check "$bin/../examples/modules.c100" --locked "$bin/../examples/modules.lock" ;;
                examples) "$bin/c100" test --examples ;;
                fuzz) "$bin/c100" fuzz "$sample" midpoint --seed 84 --runs 1000 ;;
                issue)
                    "$bin/c100" prove "$sample" --strict --certify midpoint -o "$work/mid.cert" --json > "$work/issued" || {
                        status=$?
                        cat "$work/issued" >&2
                        exit "$status"
                    } ;;
                replay)
                    "$bin/c100" replay-proof "$sample" midpoint "$work/mid.cert" --json > "$work/replayed"
                    cmp -s -- "$work/issued" "$work/replayed" || fail 'certificate reports disagree'
                    "$bin/c100" check "$sample" --require-cert midpoint@ordered-quotient-v1 "$work/mid.cert" ;;
                acceptance-O0) "$bin/c100" test --opt 0 ;;
                acceptance-O2) "$bin/c100" test --opt 2 ;;
                async-O2)
                    "$bin/c100" test --async example --opt 2 "$examples/channels.c100" "$examples/clock.c100" ;;
                maps-VM)
                    printf '0\n' > "$work/expected"
                    for src in "$batch" "$cancel"; do
                        "$bin/c100" interpret "$src" > "$work/result"
                        cmp -s -- "$work/expected" "$work/result" || fail 'unexpected map result'
                    done ;;
                maps-serial-O2) "$bin/c100" test --opt 2 --serial "$batch" "$cancel" ;;
                maps-pool-O2) "$bin/c100" test --opt 2 "$batch" "$cancel" ;;
                maps-threads-O2) "$bin/c100" test --opt 2 --threads "$batch" "$cancel" ;;
                core-x86_64|core-aarch64)
                    target=x86_64-pc-linux-gnu
                    if [ "$job" = core-aarch64 ]; then target=aarch64-linux-gnu; fi
                    for entry in packet gunzip; do
                        src=$examples/$entry.c100
                        pin=$work/$entry.$target.lock
                        "$bin/c100" lock "$src" --freestanding --target "$target" -o "$pin"
                        "$bin/c100" check "$src" --freestanding --target "$target" --locked "$pin"
                        # A native-only LLVM installation can still lower
                        # and check AArch64 without a cross code generator.
                        if [ "$job" = core-x86_64 ]; then
                            "$bin/c100" build "$src" --freestanding --target "$target" --locked "$pin" \
                                --opt 2 -o "$work/$entry.o"
                        fi
                    done ;;
                self-rebuild) "$bin/c100" self-rebuild --verify ;;
                self-rebuild-O2) "$bin/c100" self-rebuild --opt 2 --verify ;;
            esac
        done
        exit 0 ;;
esac
case $actions in
    187) help_text; exit 0 ;;
    188) exec "$bin/c100-ir" --version ;;
esac
# Keep the scanner off the user's PATH and out of the working tree.
# A missing final marker invalidates the whole scan, including any
# successful compilation earlier in the pipeline.
if [ "${actions%% *}" = 51 ] || [ "${actions%% *}" = 57 ] || [ "$actions" = 190 ] || [ "$actions" = 191 ]; then
    home=$bin/..
    catalogue() (
        export LC_ALL=C
        set +f
        printf '%s\000' "$@" '' x86_64-pc-linux-gnu || exit 2
        if [ "$1" = lsp ] || [ "$1" = mcp ]; then printf '%s\000' aarch64-linux-gnu || exit 2; fi
        if [ "$1" = status ]; then
            # Resolve directory components without a PATH lookup. Putting
            # the filename last preserves even trailing newlines in PWD.
            launcher=$(CDPATH= cd -P -- "$bin" && printf '%s/c100' "${PWD%/}") || exit 2
            printf '%s\000' "$launcher" || exit 2
        fi
        for where in std examples; do
            dir=$home/$where
            [ -d "$dir" ] && [ ! -L "$dir" ] || exit 2
            for path in "$dir"/.*.c100 "$dir"/.c100; do
                if [ -e "$path" ] || [ -L "$path" ]; then exit 2; fi
            done
            for path in "$dir"/*.c100; do
                [ -f "$path" ] && [ ! -L "$path" ] || exit 2
                case ${path##*/} in *[!a-zA-Z0-9_.-]*) exit 2 ;; esac
                if [ "$where" = std ]; then
                    printf 'M\000' || exit 2
                    kind=C
                else
                    printf 'E\000examples/%s\000' "${path##*/}" || exit 2
                    kind=E
                fi
                "$bin/c100-ir" --document 0 "$kind" < "$path" 3< "$home" 4< "$home" || exit 2
            done
        done
        printf 'Z\000'
    )
fi
if [ "$actions" = 190 ] || [ "$actions" = 191 ]; then
    # JSON status reports go to stdout. A plain unavailable reason goes
    # to stderr. Preserve every newline in the returned example sources.
    status=0
    answer=$(
        code=0
        catalogue "$@" | "$bin/c100-plan" --document 0 || code=$?
        printf .
        exit "$code"
    ) || status=$?
    if [ "$actions" = 191 ]; then
        case $status/$answer in
            0/*' +.') ;;
            1/*) printf '%s' "${answer%.}" >&2; exit 1 ;;
            *) fail 'cannot read installed library and examples' ;;
        esac
        # Globbing is disabled and catalogue paths have a restricted
        # alphabet. Never evaluate a generated command or source text.
        set -- ${answer%+.}
        total=$1
        shift 3
        [ "$total" -gt 0 ] && [ "$#" -eq "$((total*3))" ] || fail 'invalid example inventory'
        outcomes=
        while [ "$#" -gt 0 ]; do
            sample=$1 entry=$2 revision=$3
            case $entry in main|example) ;; *) fail 'invalid example entry' ;; esac
            shift 3
            path=$home/$sample
            [ -f "$path" ] && [ ! -L "$path" ] || fail "invalid example $sample"
            verdict=0
            result=$(
                {
                    printf '\000X%s %s %s\000' "$sample" "$entry" "$revision"
                    code=0
                    "$bin/c100-ir" --test-case --eval-project "$entry" --example "$revision" \
                        < "$path" 3< "$home" 4< "$home" 2>&1 || code=$?
                    printf '\000%s\000' "$code"
                } | "$bin/c100-plan" --interpret
            ) || verdict=$?
            case $verdict/$result in
                0/?*) printf '%s\n' "$result" ;;
                1/?*) printf '%s\n' "$result" >&2 ;;
                *) fail "invalid example or execution limits exceeded for $sample ($result)" ;;
            esac
            outcomes=$outcomes$verdict
        done
        fresh=$(catalogue test --examples | "$bin/c100-plan" --document 0 && printf .) ||
            fail 'cannot recheck example inventory'
        status=0
        summary=$(printf '\000Y%s\000%s\000%s\000' "${answer%.}" "${fresh%.}" "$outcomes" |
            "$bin/c100-plan" --interpret) || status=$?
        case $status in 0|1) ;; *) fail 'incomplete results or changed example inputs' ;; esac
        [ -n "$summary" ] || fail 'missing example summary'
        printf '%s\n' "$summary"
        exit "$status"
    fi
    case $status/$dirarg in
        0/*|1/1) printf '%s' "${answer%.}" ;;
        1/0) printf '%s' "${answer%.}" >&2 ;;
        *) fail 'cannot read installed library and examples' ;;
    esac
    exit "$status"
fi
# The release backend is a matched pair. A second PATH search could
# silently pick up an unrelated optimizer. Resolve it beside llc unless
# the caller explicitly selects another trusted executable.
resolve_llvm() {
    case $1 in
        -*|'') fail 'expected an LLVM executable' ;;
        */*) resolved=$1 ;;
        *) resolved=$(command -v "$1") || fail "cannot locate $1" ;;
    esac
    case $resolved in */*) ;; *) fail 'expected a filesystem executable' ;; esac
    [ -f "$resolved" ] && [ -x "$resolved" ] || fail "cannot execute $resolved"
}
# Keep the raw bytes on a pipe. A shell variable would silently strip
# NULs and could turn a malformed version into a matching release.
llvm_banner() {
    if LC_ALL=C "$1" --version < /dev/null; then printf '\000+'
    else printf '\000-'; fi
}
pipeline() {
    resolve_llvm "${C100_LLC:-llc}"
    codegen=$resolved
    optimizer=
    selection=$(
        (printf 'L%s\000%s\000' "$codegen" "${C100_OPT:-}" && llvm_banner "$codegen") |
            "$bin/c100-plan" --editor-check
    ) || {
        if [ "$?" = 3 ]; then fail 'set C100_OPT to a matching opt executable or off for codegen only'; fi
        fail "cannot read LLVM version from $codegen"
    }
    case $selection in
        '{'*'}') pipeline_json=$selection; return 0 ;;
        S?*)
            pipeline_base=${codegen##*/}
            candidate=${codegen%/*}/opt${pipeline_base#llc}
            [ -x "$candidate" ] || fail 'missing matching opt beside llc. Set C100_OPT to its path or off for codegen only' ;;
        E?*) candidate=$C100_OPT ;;
        *) fail 'incomplete LLVM selection' ;;
    esac
    resolve_llvm "$candidate"
    optimizer=$resolved
    llc_version=${selection#?}
    pipeline_json=$(
        (printf 'O%s\000' "$llc_version" && llvm_banner "$optimizer") |
            "$bin/c100-plan" --editor-check
    ) || {
        if [ "$?" = 4 ]; then fail "LLVM version mismatch (llc $llc_version, opt $pipeline_json)"; fi
        fail "cannot read LLVM version from $optimizer"
    }
    case $pipeline_json in '{'*'}') ;; *) fail 'incomplete LLVM profile' ;; esac
}
if [ "$actions" = 181 ]; then
    pipeline
    printf '%s\n' "$pipeline_json"
    exit 0
fi
pick() {
    n=$1
    shift
    while [ "$n" -gt 1 ]; do shift; n=$((n-1)); done
    selected=$1
}
resolve_source() {
    [ -f "$source" ] && [ ! -L "$source" ] || fail 'expected a regular source'
    case $source in */*) root=${source%/*}; root=${root:-/} ;; *) root=. ;; esac
    if [ "$dirarg" != 0 ]; then pick "$dirarg" "$@"; root=$selected; fi
    [ -d "$root" ] && [ ! -L "$root" ] || fail 'invalid project root'
}
# The planner owns the failure report for an unavailable initial input.
# Pass only the command and fixed actions from the validated plan.
input_failure() {
    if [ -n "$1" ]; then
        printf '\000E%s\000%s\000%s\000' "$1" "$project" "$input_end" |
            "$bin/c100-plan" --interpret || fail 'invalid project input report'
    fi
    fail "$2"
}
directory() {
    path=$1
    while [ "${path%/}" != "$path" ] && [ "$path" != / ]; do path=${path%/}; done
    [ -d "$path" ] && [ -r "$path" ] && [ -x "$path" ] && [ ! -L "$path" ] ||
        input_failure "${2:-}" 'expected a readable directory'
}
# Pin the parent once. The watcher handles initial absence and every
# replacement beneath this grant, including changes to a separate pin.
watch_input() {
    leaf=${1##*/}
    case $leaf in ''|.|..) fail 'expected a file name' ;; esac
    if [ -L "$1" ] || { [ -e "$1" ] && [ ! -f "$1" ]; }; then
        fail 'unsafe watch input'
    fi
    case $1 in
        */*) parent=${1%/*}; directory "${parent:-/}" ;;
        *) directory . ;;
    esac
}
# Expand one level of names as data. The planner selects, validates and
# orders the suite before the first compiler invocation.
directory_names() {
    set +f
    for file in "$1"/* "$1"/.[!.]* "$1"/..?*; do
        if [ -e "$file" ] || [ -L "$file" ]; then
            printf '%s\000' "${file##*/}" || exit 2
        fi
    done
    printf '\000'
}
project= pins= entries= proof_task= proof_ms= manifest_route= lock_task= thread_task=
original_actions=$actions task_slot=
lock_writer=--lock-project project_lowering= core_receipt=
trace_seed=0 trace_steps=10000
task= inputmode=0 script= runtime_arg= grant= peer_slot= listen_slot= serve_slot= udp_slot= dns_slot= tls_peer_slot= tls_crl= tls_client= tls_listen_slot= tls_mutual= tls_named= tls_batch= tls_ca= tls_chain= tls_key=
adapter= foreign_source= declarations= strict_certificate=
native_cache= cache_result= cache_path= proof_target= certificate=
# C100 assigns each optional argument a role before executable actions.
# Resolve only original positions, even after appending exports or trial options.
while :; do
    field=${actions%% *}
    case $field in *:*) ;; *) break ;; esac
    [ "$field" != "$actions" ] || fail 'missing command action'
    actions=${actions#* }
    case $field in
        272:0) core_receipt=U; project_lowering=--transform-project-locked; continue ;;
        273:0) core_receipt=W; lock_writer=--transform-aarch64-lock-project
               project_lowering=--transform-aarch64-project-locked; continue ;;
        130:0) lock_writer=--c-imports-lock; project_lowering=--c-imports-project-locked; continue ;;
        36:0) lock_writer=--linux-loopback-lock; project_lowering=--linux-loopback-project-locked; continue ;;
        44:0) lock_writer=--linux-loopback-tls-lock; project_lowering=--linux-loopback-tls-project-locked; continue ;;
        236:0) strict_certificate=1; continue ;;
        298:0|324:0|325:0)
               [ -z "$thread_task" ] || fail 'duplicate thread task'
               thread_task=${field%%:*}; lock_writer=--threads-lock-project; continue ;;
        14:0|15:0|16:0) inputmode=${field%%:*}; continue ;;
    esac
    role=${field%%:*} slot=${field#*:}
    case $slot in ''|0*|*[!0-9]*) fail 'invalid argument slot' ;; esac
    [ "$slot" -le "$argc" ] || fail 'invalid argument slot'
    # Keep only the argument position until the final launch review.
    if [ "$role" = 317 ] || [ "$role" = 319 ] || [ "$role" = 320 ] || [ "$role" = 322 ] || [ "$role" = 323 ]; then
        if [ "$role" = 319 ]; then
            [ "$((slot+3))" -le "$argc" ] || fail 'incomplete TLS admission grant'
            tls_batch=1
        elif [ "$role" = 320 ] || [ "$role" = 322 ] || [ "$role" = 323 ]; then
            [ "$((slot+3))" -le "$argc" ] || fail 'incomplete mutual TLS grant'
            if [ "$role" = 322 ] || [ "$role" = 323 ]; then
                [ "$((slot+4))" -le "$argc" ] || fail 'incomplete named client grant'
                if [ "$role" = 323 ]; then
                    [ "$((slot+5))" -le "$argc" ] || fail 'incomplete named service grant'
                    tls_batch=1
                fi
                tls_named=1
            fi
            tls_mutual=1
        fi
        [ "$((slot+2))" -le "$argc" ] || fail 'incomplete TLS listener grant'
        tls_listen_slot=$slot
        lock_writer=--linux-loopback-tls-lock
        continue
    fi
    if [ "$role" = 313 ] || [ "$role" = 321 ] || [ "$role" = 326 ]; then
        if [ "$role" = 326 ]; then tls_crl=1; fi
        if [ "$role" = 321 ]; then
            [ "$((slot+4))" -le "$argc" ] || fail 'incomplete mutual TLS peer grant'
            tls_client=1
        fi
        [ "$((slot+2))" -le "$argc" ] || fail 'incomplete TLS peer grant'
        tls_peer_slot=$slot
        lock_writer=--linux-loopback-tls-lock
        continue
    fi
    if [ "$role" = 318 ]; then
        [ "$((slot+1))" -le "$argc" ] || fail 'incomplete TCP admission grant'
        serve_slot=$slot
        lock_writer=--linux-loopback-lock
        continue
    fi
    if [ "$role" = 316 ]; then
        udp_slot=$slot
        lock_writer=--linux-loopback-lock
        continue
    fi
    if [ "$role" = 315 ]; then
        [ "$((slot+2))" -le "$argc" ] || fail 'incomplete DNS grant'
        dns_slot=$slot
        lock_writer=--linux-loopback-lock
        continue
    fi
    if [ "$role" = 314 ]; then
        listen_slot=$slot
        lock_writer=--linux-loopback-lock
        continue
    fi
    if [ "$role" = 312 ]; then
        peer_slot=$slot
        lock_writer=--linux-loopback-lock
        continue
    fi
    pick "$slot" "$@"
    case $role in
        150|284) set -- "$@" "$selected" ;;
        268) declarations=$selected
             [ -f "$declarations" ] && [ ! -L "$declarations" ] || fail 'invalid C declarations' ;;
        68) lock_task=$selected ;;
        157) proof_task=$selected ;;
        306) proof_ms=$selected ;;
        23) task=$selected; task_slot=$slot ;;
        36) trace_seed=$selected ;;
        286) trace_steps=$selected ;;
        13) inputmode=$role; script=$selected ;;
        15|16) inputmode=$role; runtime_arg=$selected ;;
        37) grant=$selected ;;
        45) tls_ca=$selected ;;
        282) tls_chain=$selected ;;
        283) tls_key=$selected ;;
        127) adapter=$selected ;;
        128) case $selected in /*) foreign_source=$selected ;; *) foreign_source=./$selected ;; esac ;;
        182) cache_path=$selected; native_cache=1 ;;
        72) cache_path=$selected ;;
        39) proof_target=$selected ;;
        40) certificate=$selected ;;
        *) fail 'unknown argument role' ;;
    esac
done
# A threaded task must keep the exact lock, snapshot and receipt actions
# selected by the planner. A malformed reply cannot turn it into a raw run.
if [ -n "$thread_task" ]; then
    if [ "$thread_task" != 298 ]; then
        [ "$outarg" != 0 ] && [ "$original_actions" = "$thread_task:0 23:$task_slot $actions" ] ||
            fail 'invalid CPU trace selectors'
        case "$1/$inputmode/$actions" in
            'build/0/291 295 '[89]' 10 11') ;;
            *) fail 'invalid CPU trace build plan' ;;
        esac
    fi
    case $inputmode/$native_cache/$lock_writer in
        0//--threads-lock-project|14//--threads-lock-project) ;;
        *) fail 'invalid thread task options' ;;
    esac
    case "$1/$actions" in
        'lock/66 68 237'|'lock/68 237') [ -n "$lock_task" ] || fail 'missing lock task' ;;
        'lock/3 11'|'build/291 295 '[89]' 10 11'|'run/291 295 '[89]' 10 12'|\
        'build/61 290 295 '[89]' 10 11'|'run/61 290 295 '[89]' 10 12')
            [ -n "$task" ] || fail 'missing thread task' ;;
        *) fail 'invalid thread task plan' ;;
    esac
fi
# A project profile must accompany a complete lock plan or an entry.
# File import checks also use the C API snapshot without a project.
case $project_lowering/$actions in
    /*|*'/66 68 237'|*'/68 237'|*'/61 '*|'--c-imports-project-locked/15 '*) ;;
    *) fail 'invalid project profile' ;;
esac
case $actions in
    '61 '*|'62 '*|'66 68 237'|'67 69 237'|'68 237'|'69 237'|91|107|'143 144 237'|'144 237'|'157 '*|158)
        project=${actions%% *}
        case $project in 66|67|68|69|143|144) actions=${actions% 237} ;; esac
        actions=${actions#* }
        input_mode=$1
        input_end=${actions##* }
        directory "$3" "$input_mode"
        root=$path
        pins=
        if [ "$pinarg" != 0 ]; then
            pick "$pinarg" "$@"
            directory "$selected" "$input_mode"
            pins=$path
            pinarg=0
        fi
        case $project in
            61|66|68|143|144|157) base=$root; names=main.c100 ;;
            *)
                directory "$root/tests"
                base=$path
                names=$(directory_names "$base" | "$bin/c100-plan" --interpret) ||
                    fail 'no .c100 tests or invalid test inventory' ;;
        esac
        if [ "$project" = 157 ]; then
            proof_options=$input_end
            actions=157
        fi
        total=0
        while IFS= read -r name; do
            [ -f "$base/$name" ] && [ ! -L "$base/$name" ] && [ -r "$base/$name" ] ||
                input_failure "$input_mode" 'missing or unsafe project entry'
            if [ -n "$pins" ]; then
                [ -f "$pins/$name.lock" ] && [ ! -L "$pins/$name.lock" ] && [ -r "$pins/$name.lock" ] ||
                    input_failure "$input_mode" 'invalid project lock'
            fi
            total=$((total+1))
        done <<EOF
$names
EOF
        source=$base/main.c100
        if [ "$project" = 62 ]; then entries=project; fi ;;

    '281 '*)
        read -r marker manifest_arg actions manifest_route <<EOF
$actions
EOF
        case $manifest_route in 0|1|8|9|89) ;; *) fail 'invalid manifest schedule' ;; esac
        case $manifest_arg in
            0) source=$bin/../tests/manifest.json ;;
            3) source=$3 ;;
            *) fail 'invalid manifest location' ;;
        esac
        resolve_source "$@" ;;
    234) actions=70; source=$3; resolve_source "$@" ;;
    280|'280 '*) ;;
    54) shift; exec "$bin/c100-ir" --client "$@" ;;
    51|57|'51 '*|'57 '*)
        # The C100 grant chooses the launch protocol. Capture only its
        # argument slots and validate directory types before the scan.
        case $actions in
            '51 1'|'51 3'|'51 4'|'51 5') service=--lsp-library; format=lsp ;;
            '57 2'|'57 4'|'57 5') service=--mcp-library; format=mcp ;;
            *) fail 'incomplete editor plan' ;;
        esac
        root=.
        if [ "$dirarg" != 0 ]; then
            pick "$dirarg" "$@"; directory "$selected"; root=$path
        fi
        if [ "$pinarg" != 0 ]; then
            pick "$pinarg" "$@"; directory "$selected"; pins=$path
        fi
        # Only fixed installation inputs reach the scanner. Keep RPC
        # stdin separate and close the startup descriptor in the editor.
        library=$(catalogue "$format" | "$bin/c100-plan" --document 0) || fail 'cannot read installed library and examples'
        exec 9<<EOF
$library
EOF
        unset library
        set -- "$service" "$bin/c100-ir"
        case $actions in
            '51 1') exec "$bin/c100-lsp" "$@" ;;
            '57 2') exec "$bin/c100-lsp" "$@" "$root" "$home" ;;
        esac
        # Recheck the grants after scanning before resolving physical
        # paths for source URIs. The suffix retains trailing newlines.
        install=$(CDPATH= cd -P -- "$home" && printf '%s.' "$PWD") || fail 'invalid installation root'
        directory "$root"
        root=$(CDPATH= cd -P -- "$path" && printf '%s.' "$PWD") || fail 'invalid project root'
        set -- "$@" "${root%.}" "${install%.}"
        case $actions in
            '51 3') exec "$bin/c100-lsp" "$@" --graph ;;
            '51 4'|'57 4') exec "$bin/c100-lsp" "$@" --entry ;;
            '51 5'|'57 5')
                directory "$pins"
                pins=$(CDPATH= cd -P -- "$path" && printf '%s.' "$PWD") || fail 'invalid lock directory'
                exec "$bin/c100-lsp" "$@" --entry "${pins%.}" ;;
        esac ;;
    '13 '*)
        actions=${actions#13 }
        entries=${actions##* 0 }
        actions=${actions% 0 *}
        [ -n "$entries" ] || fail 'empty test plan' ;;
    '80 '*|'86 '*|'87 '*) source= ;;
    *) source=$2; resolve_source "$@" ;;
esac
# The checked service plan lists original argv positions in worker
# order. Retain every original word until all grants and slots resolve.
case $actions in
    280|'280 '*)
        read -r prefix op grow slots <<EOF
$actions
EOF
        pool= growth=
        case $grow in
            0) ;;
            1) growth=--extend ;;
            2) pool=--allow-pool ;;
            3) pool=--allow-pool; growth=--extend ;;
            4) pool=--allow-threads ;;
            5) pool=--allow-threads; growth=--extend ;;
            *) fail 'invalid service permissions' ;;
        esac
        case $slots in 0|*' 0') ;; *) fail 'incomplete service plan' ;; esac
        case $op in
            38) option=--live; scope=file ;;
            59) option=--live-native; scope=file ;;
            52) option=--serve; scope=file ;;
            55) option=--serve-watch; scope=file ;;
            287) option=--serve-file; scope=graph ;;
            288) option=--serve-file-watch; scope=graph ;;
            210) option=--live-file; scope=graph ;;
            135) option=--watch-file; scope=graph ;;
            136) option=--watch-project; scope=project ;;
            172) option=--serve-project; scope=project ;;
            173) option=--serve-project-watch; scope=project ;;
            96) option=--live-project; scope=entry ;;
            114) option=--live-project-native; scope=entry ;;
            *) fail 'unknown service' ;;
        esac
        case $scope in
            file) source=$2; resolve_source "$@" ;;
            graph)
                watch_input "$2"
                entry=$leaf
                base=$path
                root=$base
                if [ "$dirarg" != 0 ]; then
                    pick "$dirarg" "$@"; directory "$selected"; root=$path
                fi ;;
            project) directory "$3"; root=$path ;;
            entry) [ "$project" = 61 ] || fail 'missing live project grant' ;;
        esac
        if [ "$pinarg" != 0 ]; then
            pick "$pinarg" "$@"
            case $scope in
                graph) watch_input "$selected"; pin=$leaf ;;
                *) directory "$selected" ;;
            esac
            pins=$path
        fi
        while [ "$slots" != 0 ]; do
            slot=${slots%% *}
            slots=${slots#* }
            case $slot in
                119) selected=status ;;
                120) selected=call ;;
                121) selected=step ;;
                *) [ "$slot" -gt 0 ] && [ "$slot" -le "$argc" ] || fail 'invalid service slot'
                   pick "$slot" "$@" ;;
            esac
            set -- "$@" "$selected"
        done
        shift "$argc"
        if [ "$scope" != file ]; then
            case $op in 136|135|172|173|287|288) exec < /dev/null ;; esac
            exec 3< "$root" 4< "$bin/.."
            if [ -n "$pins" ]; then exec 5< "$pins"; option=$option-locked; fi
            if [ "$scope" = graph ]; then
                exec 6< "$base"
                if [ -n "$pins" ]; then set -- "$pin" "$@"; fi
                set -- "$entry" "$@"
            fi
        fi
        exec "$bin/c100-ir" ${pool:+"$pool"} ${growth:+"$growth"} "$option" "$@" ;;
esac
check_listener_files() {
    shift "$((tls_listen_slot-1))"
    if [ -n "$tls_mutual" ]; then set -- "$1" "$2" "$3"; else set -- "$1" "$2"; fi
    for credential in "$@"; do
        [ -f "$credential" ] && [ -r "$credential" ] || fail 'expected a readable TLS file'
    done
}
if [ -n "$tls_listen_slot" ]; then check_listener_files "$@"; fi
check_peer_ca() {
    shift "$((tls_peer_slot-1))"
    if [ -n "$tls_client" ]; then set -- "$1" "$4" "$5"; else set -- "$1"; fi
    for credential in "$@"; do
        [ -f "$credential" ] && [ -r "$credential" ] || fail 'expected a readable TLS file'
    done
}
if [ -n "$tls_peer_slot" ]; then check_peer_ca "$@"; fi
if [ -n "$tls_ca$tls_chain$tls_key" ]; then
    for credential in "$tls_ca" "$tls_chain" "$tls_key"; do
        [ -f "$credential" ] && [ -r "$credential" ] || fail 'expected a readable TLS file'
    done
fi
if [ -n "$adapter" ]; then
    [ -f "$adapter" ] && [ ! -L "$adapter" ] || fail 'invalid adapter object'
fi
if [ -n "$foreign_source" ]; then
    [ -f "$foreign_source" ] && [ ! -L "$foreign_source" ] || fail 'invalid adapter source'
fi
if [ "$actions" = 40 ]; then
    [ -f "$certificate" ] && [ ! -L "$certificate" ] || fail 'invalid certificate file'
fi
pin=
if [ "$project" = 61 ] && [ -n "$pins" ]; then pin=$pins/main.c100.lock; fi
if [ "$pinarg" != 0 ]; then
    pick "$pinarg" "$@"
    pin=$selected
    [ -f "$pin" ] && [ ! -L "$pin" ] || fail 'invalid lock file'
fi
out=
parent=${TMPDIR:-.}
if [ "$outarg" != 0 ]; then
    pick "$outarg" "$@"
    out=$selected
    case $out in
        */) fail 'invalid output path' ;;
        *.c100) fail 'output cannot shadow a source file' ;;
    esac
    [ ! -L "$out" ] || fail 'symlink output'
    if [ "$1" = fuzz ] || [ "$1" = schedule ]; then
        [ ! -e "$out" ] || fail 'case already exists'
    fi
    if [ -e "$out" ]; then
        case $actions in
            '15 '*) fail 'C API requires a new directory' ;;
            '86 '*) fail 'dist requires a new file' ;;
            '80 '*) fail 'self-rebuild requires a new directory' ;;
        esac
        [ -f "$out" ] || fail 'expected a regular output'
        for input in "$source" "$pin" "$adapter" "$foreign_source" "$declarations" "$bin/c100" "$bin/c100-plan" "$bin/c100-ir" "$bin/c100-fmt" "$bin/c100-lsp"; do
            if [ -n "$input" ] && [ "$out" -ef "$input" ]; then fail 'output aliases an input'; fi
        done
    fi
    case $out in */*) parent=${out%/*}; parent=${parent:-/} ;; *) parent=. ;; esac
    if { [ "$1" = fuzz ] || [ "$1" = schedule ]; } && [ "$project" = 61 ] && [ -n "$pins" ]; then
        [ ! "$parent" -ef "$pins" ] || fail 'cannot save a case in the lock directory'
    fi
fi
case $parent in /*) ;; *) parent=./$parent ;; esac
# Send raw utility output through a pipe. Append '+' only after every
# probe succeeds, so empty, partial or failed probes cannot authorize a
# rename. The C100 planner validates identity and decides whether the
# original file may be replaced.
entry_batch() {
    dereference=$1; shift
    printf '%s\000' "$@" &&
        LC_ALL=C stat ${dereference:+"$dereference"} --printf='%n\0%d %i %f %h %s %.9Y %.9Z\n' -- "$@"
}
entry_publication() {
    [ ! -L "$out" ] || return 2
    if [ -n "$entry_pin" ]; then printf 1; else printf 0; fi
    publish_out=
    if [ -e "$out" ]; then printf 1; publish_out=$out; else printf 0; fi
    entry_batch --dereference "$entry_parent" "$parent" "$bin/c100" "$bin/c100-plan" "$bin/c100-ir" || return 2
    # Probe original inputs, never their private copies or symlink targets.
    entry_batch '' "$root" ${pins:+"$pins"} "$entry_source" ${entry_pin:+"$entry_pin"} ${publish_out:+"$publish_out"} || return 2
    printf + || return 2
    if [ "$1" = D ] || [ "$1" = E ]; then
        for product in "$checked_product" "$work/product"; do
            [ -f "$product" ] && [ ! -L "$product" ] &&
                LC_ALL=C stat -c '%d %i %f %h %s %.9Y %.9Z' -- "$product" || return 2
            dd if="$product" iflag=nofollow,nonblock,fullblock bs=8193 count=1 status=none &&
                printf '\000' || return 2
        done
        printf +
    fi
}
# The candidate lock contains dependency bytes. Let the compiler read
# it through fd 5 and verify it against the current imports. Use fixed
# display names so no path need pass through a JSON argument.
file_lock_receipt() {
    pin=$work/product
    [ -f "$pin" ] && [ ! -L "$pin" ] &&
        LC_ALL=C stat --format '%d %i %f %h %s %.9Y %.9Z' -- "$pin" &&
        verify_locked_entry entry 2>&1 &&
        LC_ALL=C stat --format '%d %i %f %h %s %.9Y %.9Z' -- "$pin"
}
publication_decision() {
    disposition=$({
        printf '\000Z%s%s\000' "$entry_end" "$entry_before" || exit 2
        if [ "$entry_end" = L ]; then file_lock_receipt || exit 2; fi
        entry_publication "$entry_end"
    } |
        "$bin/c100-plan" --interpret) || fail 'project input, destination or compiler changed'
    case $disposition in N|R) ;; *) fail 'invalid publication decision' ;; esac
}
# A benchmark can end with argv index 11, the same number as the
# publish action. Match the command as well as its action suffix.
entry_begin=
entry_source=${source-}
entry_pin=$pin
case "$project/$1/$actions" in
    '/lock/3 11') entry_begin=C; entry_end=L; entry_pin= ;;
    '/build/291 295 '[89]' 10 11')
        case $thread_task in 324|325) entry_begin=C; entry_end=G ;; esac ;;
    '61/build/'*' 11') entry_begin=B; entry_end=F ;;
    '61/prove/39 11'|'61/prove/39 11 41') entry_begin=B; entry_end=E ;;
    '/prove/39 11'|'/prove/39 11 41')
        entry_begin=C; entry_end=D ;;
esac
if [ -n "$entry_begin" ]; then
    # Pin staging and cleanup to the same directory as publication.
    # Only child compiler invocations temporarily redirect fd 5.
    entry_parent=$parent
    [ -d "$entry_parent" ] || fail 'missing project output directory'
    exec 5< "$entry_parent"
    parent=/proc/self/fd/5
    out=$parent/${out##*/}
    entry_before=$({ printf '\000Z%s' "$entry_begin" && entry_publication "$entry_begin"; } |
        "$bin/c100-plan" --interpret) || fail 'invalid project publication inputs'
    case $entry_before in *+) ;; *) fail 'missing project publication snapshot' ;; esac
fi
# Keep original argv for guarded library builds until publication.
# Separate the planner's positional requirements between the lock and
# header actions. No caller-supplied word is parsed as shell text.
api_guards=
case $actions in
    '15 '*)
        read -r snapshot prepare actions <<EOF
$actions
EOF
        while [ "${actions%% *}" = 47 ]; do
            read -r prefix namearg certarg actions <<EOF
$actions
EOF
            api_guards="$api_guards $namearg $certarg"
        done
        actions="$snapshot $prepare $actions" ;;
    31|143|144) shift "$argc" ;;
esac
work=
scratch() {
    [ -z "$work" ] || return 0
    work=$(mktemp -d "$parent/.c100.XXXXXXXX") || fail 'cannot create temporary directory'
    trap 'rm -rf "$work"' EXIT
    trap 'exit 2' HUP INT TERM PIPE
}
bounded_case=0
compile() {
    # Keep worker selection separate from the graph descriptors. A
    # suspended pair also needs its selected task on static passes.
    case $1 in
        --threads-lock-project) set -- "$1" --async "${lock_task:-$task}" ;;
        --threads-project-locked)
            if [ -n "$thread_task" ] && [ -n "$task" ]; then
                case $thread_task in
                    324) set -- --threads-project-locked-record --async "$task" ;;
                    325) set -- --threads-project-locked-replay --async "$task" ;;
                    *) set -- "$1" --async "$task" ;;
                esac
                if [ "$inputmode" = 14 ]; then set -- "$@" --stdin; fi
            fi ;;
        --project|--project-locked|--project-print-result|--project-locked-print-result|\
        --interpret-project|--interpret-project-locked)
            if [ -n "$task" ]; then
                mode=$1
                set -- "${mode%-print-result}" --async "$task"
                case $mode in
                    --interpret-project*) set -- "--eval-project${mode#--interpret-project}" --async "$task" --input-hex "${script-}" ;;
                    *) case $inputmode in
                    0) ;;
                    13) set -- "$@" --input-hex "$script" ;;
                    14) set -- "$@" --stdin ;;
                    15) set -- "$@" --input-file ;;
                    16) set -- "$@" --input-tcp ;;
                    *) fail 'unknown task input' ;;
                    esac ;;
                esac
                case $mode in *-print-result) set -- "$@" --print-result ;; esac
            fi ;;
    esac
    if [ "$bounded_case" = 1 ]; then set -- --test-case "$@"; fi
    if [ -n "$pin" ]; then
        "$bin/c100-ir" "$@" < "$source" 3< "$root" 4< "$bin/.." 5< "$pin"
    else
        "$bin/c100-ir" "$@" < "$source" 3< "$root" 4< "$bin/.."
    fi
}
# Keep private report frames on an anonymous pipe. The join checks for
# two identical complete passes and the final success byte before writing.
format_report() {
    result=0
    (graph_pass --format-project && graph_pass --format-project && printf '\002') |
        "$bin/c100-ir" --format-project J |
        "$bin/c100-fmt" --format-project C || result=$?
    printf '\000%s\000+' "$result"
}
graph_pass() {
    while IFS= read -r name; do
        source=$base/$name
        [ -f "$source" ] && [ ! -L "$source" ] || exit 2
        locked=0
        if [ -n "$pins" ]; then
            pin=$pins/$name.lock
            [ -f "$pin" ] && [ ! -L "$pin" ] || exit 2
            locked=1
        fi
        # A producer that returns success without a report must leave
        # an empty root record, even when both passes skip the same file.
        printf '\004' || exit 2
        compile "$1" "$locked" "tests/$name" || {
            if [ "$?" = 1 ] && [ "${2:-}" != repeat ]; then printf '\003'; fi
            exit 2
        }
    done <<EOF
$names
EOF
    current=$({ printf '\000G%s\n\000' "$names" && directory_names "$base"; } |
        "$bin/c100-plan" --scan-graph G) || exit 2
    [ "$current" = 1 ] || exit 2
}
# The private join compares the complete checked inputs and the
# proof results from both passes. Only its JSON reaches the client.
entry_proof_pass() {
    [ -f "$source" ] && [ ! -L "$source" ] || exit 2
    locked=0
    if [ "$project" = 157 ] && [ -n "$pins" ]; then pin=$pins/main.c100.lock; fi
    if [ -n "$pin" ]; then
        [ -f "$pin" ] && [ ! -L "$pin" ] || exit 2
        locked=1
    fi
    compile --prove-entry "$locked" "$proof_options" "$source" "$root" "$bin/.." \
        ${proof_ms:+"$proof_ms"} ${proof_task:+"$proof_task"} || {
        if [ "$?" = 1 ]; then printf '\003'; fi
        exit 2
    }
}
proof_passes() {
    if [ -z "$proof_ms" ]; then
        entry_proof_pass && entry_proof_pass && printf '\002'
        return
    fi
    # Time only the first traversal. Replay its decision cutoff over a
    # fresh graph, retaining the byte-exact report and input comparison.
    (entry_proof_pass && printf '\005') | (
        IFS= read -r proof_ms || exit 2
        case $proof_ms in D|R[0-9]*) ;; *) exit 2 ;; esac
        "$bin/c100-ir" --prove-entry R || exit 2
        [ "$proof_ms" != D ] || exit 2
        entry_proof_pass && printf '\002'
    )
}
joined_proof() {
    proof_passes | "$bin/c100-ir" --prove-entry J ||
        { [ "$?" = 1 ] && exit 1; fail 'incomplete entry proof'; }
}
# Status 3 is a checked first-pass diagnostic. Never expose a partial
# first report when a second pass fails. The join enforces both rules.
text_proof() {
    status=0
    summary=$( proof_passes | "$bin/c100-ir" --prove-entry T) || status=$?
    case $status in
        0|1) printf '%s\n' "$summary"; exit "$status" ;;
        3) printf '%s\n' "$summary" >&2; exit 1 ;;
        *) fail 'incomplete text proof' ;;
    esac
}
case $actions in
    157)
        case ${proof_ms:+timed}${proof_task:+task}$proof_options in
            timed0) proof_options='('; joined_proof; exit 0 ;;
            timed1) proof_options=')'; joined_proof; exit 0 ;;
            timed4) proof_options=h ;;
            timed5) proof_options=i ;;
            timedtask0) proof_options=,; joined_proof; exit 0 ;;
            timedtask1) proof_options=-; joined_proof; exit 0 ;;
            timedtask4) proof_options=l ;;
            timedtask5) proof_options=m ;;
            task0) proof_options=@; joined_proof; exit 0 ;;
            task1) proof_options=A; joined_proof; exit 0 ;;
            task2) proof_options=B; joined_proof; exit 0 ;;
            task3) proof_options=C; joined_proof; exit 0 ;;
            task4) proof_options=P ;;
            task5) proof_options=Q ;;
            task6) proof_options=R ;;
            task7) proof_options=S ;;
            0|1|2|3) joined_proof; exit 0 ;;
            4) proof_options=D ;;
            5) proof_options=E ;;
            6) proof_options=F ;;
            7) proof_options=G ;;
            *) fail 'invalid proof options' ;;
        esac
        text_proof ;;
    231|232|233|304|305|306|307|308|309)
        if [ "$source" -ef "$bin/../std/${source##*/}" ]; then
            case $actions in
                231) proof_options=H ;; 232) proof_options=I ;; 233) proof_options=J ;;
                304) proof_options=7 ;; 305) proof_options=K ;;
                306) proof_options='<' ;; 307) proof_options='=' ;;
                308) proof_options=X ;; 309) proof_options=Y ;;
            esac
        else
            case $actions in
                231) proof_options=L ;; 232) proof_options=M ;; 233) proof_options=N ;;
                304) proof_options='?' ;; 305) proof_options=O ;;
                306) proof_options=8 ;; 307) proof_options=9 ;;
                308) proof_options=T ;; 309) proof_options=U ;;
            esac
        fi
        case $actions in 304|306|307) joined_proof; exit 0 ;; esac
        text_proof ;;
    158)
        (graph_pass --scan-graph && graph_pass --scan-graph repeat && printf '\002') | "$bin/c100-ir" --scan-graph J ||
            { [ "$?" = 1 ] && exit 1; fail 'incomplete certificate scan or tool failure'; }
        exit 0 ;;
    186)
        if [ "$project" = 61 ]; then
            # Use the editor worker's pinned entry and dependency checks.
            # Stream its checked report unchanged, keeping stderr separate.
            set -- --editor-bindings
            if [ -n "$task" ]; then set -- "$@" --async "$task"; fi
            exec 6>&1
            {
                printf '\000i' || exit 2
                status=0
                if [ -n "$pins" ]; then
                    "$bin/c100-ir" --mcp-locked "$@" </dev/null 3<"$root" 4<"$bin/.." 5<"$pins" 2>&1 >&6 6>&- || status=$?
                else
                    "$bin/c100-ir" --mcp-main "$@" </dev/null 3<"$root" 4<"$bin/.." 2>&1 >&6 6>&- || status=$?
                fi
                printf '\000%s\000' "$status"
            } | "$bin/c100-plan" --interpret >&2 || {
                [ "$?" = 1 ] && exit 1
                fail 'invalid project binding response'
            }
        elif [ -n "$pin" ]; then compile --bindings 1; else compile --bindings 0; fi
        exit 0 ;;
    90)
        if [ -n "$pin" ]; then compile --document 1; else compile --document 0; fi
        exit 0 ;;
    91)
        (graph_pass --document && graph_pass --document repeat && printf '\002') | "$bin/c100-ir" --document J ||
            { [ "$?" = 1 ] && exit 1; fail 'incomplete documentation snapshot or capacity failure'; }
        exit 0 ;;
    107)
        status=0
        report=$(format_report | "$bin/c100-plan" --format-project P) || status=$?
        case $status in
            0) ;;
            1) exit 1 ;;
            3) printf '%s\000%s' "${root%/}" "$report" |
                "$bin/c100-plan" --format-project D >&2 || fail 'invalid format diagnostics' ;;
            *) fail 'invalid or incomplete project format check' ;;
        esac
        # Diagnostics can block. Recheck after they reach the consumer.
        {
            printf '%s' "$report" || exit 2
            if [ "$status" = 3 ]; then printf '\000' && format_report; fi
        } | "$bin/c100-plan" --format-project S ||
            { [ "$?" = 1 ] && exit 1; fail 'project format report changed'; }
        exit 0 ;;
esac
# Multi-pass proof requests use one root snapshot and one private lock.
# An import can change between passes. Require the exact same bytes in
# every proof and in the final check, translation or VM campaign.
proof_snapshot() {
    scratch
    cp -P -- "$source" "$work/checked.c100" || fail 'cannot snapshot proof input'
    source=$work/checked.c100
    [ -f "$source" ] && [ ! -L "$source" ] || fail 'invalid proof input'
    if [ "${2:-}" = library ]; then source=/proc/self/fd/9; fi
    if [ -n "$pin" ]; then
        cp -P -- "$pin" "$work/proof.lock" || fail 'cannot snapshot proof lock'
        [ -f "$work/proof.lock" ] && [ ! -L "$work/proof.lock" ] || fail 'invalid proof lock'
    else
        if [ "${1-}" = diagnostics ]; then
            compile --lock-project > "$work/proof.lock" 2> "$work/proof.err" ||
                proof_failure "$?" 4
        else
            compile "$lock_writer" > "$work/proof.lock"
        fi
    fi
    pin=$work/proof.lock
}
# Only recheck a compiler rejection. The root and optional pin remain
# private copies. Imports may change while diagnosing an unlocked graph:
# never substitute a passing check or a different failure for the original.
proof_recheck() {
    detail_kind=$1
    detail_origin=$2
    detail_name=
    if [ "$1" = 7 ]; then
        if [ -n "$cache_path" ]; then detail_kind=9; fi
        detail_name=$proof_target
        set -- "$proof_target"
    else
        set --
    fi
    printf '\000O%s%s\000' "$detail_kind" "$detail_name" &&
        cat "$work/proof.err" && printf '\000' || return 2
    result=0
    compile --check-json "$detail_kind" "$proof_source" "$root" "$bin/.." "$@" || result=$?
    if [ "$result" = 0 ] && [ "$detail_origin" = inventory ]; then
        printf '\0000\000I' && cat "$work/inventory" && printf '\000+'
    else
        printf '\000%s\000+' "$result"
    fi
}
proof_failure() {
    if [ "$1" = 1 ] && [ -s "$work/proof.err" ]; then
        receipt=0
        proof_recheck "$2" "${3:-}" | "$bin/c100-plan" --interpret || receipt=$?
        case $receipt in
            0) exit 1 ;;
            3) exit 2 ;; # Matched artifact-size failure.
            *) fail 'cannot validate proof diagnostics' ;;
        esac
    fi
    if [ "$2" = 5 ] && [ -z "$strict_certificate" ]; then cat "$work/inventory"; fi
    if [ "$1" != 1 ]; then cat "$work/proof.err" >&2; fi
    exit "$1"
}
replay() {
    if [ -n "$pin" ]; then
        compile --replay-proof-project-locked "$1" 6< "$2"
    else
        compile --replay-proof-project "$1" 6< "$2"
    fi
}
# Send stdout directly to the report checker and stderr to C100 on
# a second pipe. Keep fd 6 free for the evidence reader. Only the
# diagnostic checker can issue the three-digit receipt 100/110/111.
trial_worker() {
    role=$1
    shift
    receipt=0
    exec 8>&1
    {
        printf '\000%s' "$role" || exit 2
        status=0
        "$@" 2>&1 >&8 8>&- || status=$?
        printf '\000%s\000' "$status"
    } | "$bin/c100-plan" --scan-graph "$role" >&2 8>&- || receipt=$?
    exec 8>&-
    # Always append a trailer, even if the diagnostic checker died.
    # Bytes from the worker alone must never complete the report.
    case $receipt in 100|110|111) ;; *) receipt=120 ;; esac
    printf '\000%s' "${receipt#1}" || exit 2
}
file_replay() {
    locked=0
    if [ -n "$pin" ]; then locked=1; fi
    {
        printf '\000h%s\000' "$proof_target" || exit 2
        checked=0
        compile --check-json "$locked" "$source" "$root" "$bin/.." 2>&1 || checked=$?
        printf '\000%s\000' "$checked" || exit 2
        for pass in 1 2; do
            [ -f "$certificate" ] && [ ! -L "$certificate" ] || exit 2
            trial_worker P replay "$proof_target" "$certificate"
            printf '\000' || exit 2
            if [ "$receipt" != 100 ] || [ "$checked" != 0 ]; then
                printf '%s' -
                exit 0
            fi
        done
        compile --check-json "$locked" "$source" "$root" "$bin/.." 2>&1 || checked=$?
        printf '\000%s\000+' "$checked"
    } | "$bin/c100-plan" --interpret || {
        [ "$?" = 1 ] && exit 1
        fail 'invalid or inconsistent replay report'
    }
}
optimize() {
    ir=$work/module.ll
    if [ -z "$native_cache" ]; then codegen=${C100_LLC:-llc}; fi
    if [ "$1" = -O=2 ]; then
        if [ -z "$native_cache" ]; then pipeline; fi
        if [ -n "$optimizer" ]; then
            "$optimizer" '-passes=default<O2>' -S -o - - < "$ir" > "$work/optimized.ll" ||
                fail 'LLVM optimization failed'
            ir=$work/optimized.ll
            [ -s "$ir" ] || fail 'missing optimized IR'
        fi
        if [ -z "$native_cache" ] && [ "${C100_REPORT_PIPELINE:-}" = 1 ]; then printf '%s\n' "$pipeline_json" >&2; fi
    fi
}
lower() {
    if [ -n "$native_cache" ]; then
        build_lookup "$1"
        if [ "$cache_result" = hit ]; then return 0; fi
    fi
    optimize "$1"
    "$codegen" -filetype=obj "$1" -o "$work/module.o" - < "$ir" ||
        fail 'LLVM code generation failed'
    [ -s "$work/module.o" ] || fail 'missing object'
}
# Hold a directory descriptor while walking one component at a time.
# Reject indirect parents, including links higher in the supplied path.
open_parent() {
    rest=$1/
    case $1 in /*) exec 6< / ;; *) exec 6< . ;; esac
    while [ -n "$rest" ]; do
        part=${rest%%/*}
        rest=${rest#*/}
        case $part in ''|.) continue ;; esac
        dir=/proc/self/fd/6/$part
        [ -d "$dir" ] && [ ! -L "$dir" ] || fail 'invalid directory component'
        exec 8< "$dir"
        [ ! -L "$dir" ] && [ "$dir" -ef /proc/self/fd/8 ] || fail 'directory changed'
        exec 6<&8 8<&-
    done
}
# Stream the original utility output to the planner. Command substitution
# would discard embedded NULs and strip newlines before validation.
cache_facts() {
    printf 'N%s' "$1" || return 2
    case $1 in
        D) id -u && printf '\000' && stat -Lc %u:%a -- "$2" ;;
        P) printf '%s\n\000' "$owner" && stat -c %u:%h -- "$2" ;;
        R) stat -c %h:%s -- "$2" ;;
        *) return 2 ;;
    esac
}
cache_admit() {
    if cache_facts "$@"; then printf '\000+'; else printf '\000-'; fi |
        "$bin/c100-plan" --compiler
}
# The manifest and each candidate live only in this command's private
# workspace. Open the cache once and retain its descriptor for all I/O.
cache_directory() {
    while [ "${cache_path%/}" != "$cache_path" ]; do cache_path=${cache_path%/}; done
    [ -n "$cache_path" ] || fail 'invalid cache directory'
    case $cache_path in */*) container=${cache_path%/*}; container=${container:-/} ;; *) container=. ;; esac
    open_parent "$container"
    directory=/proc/self/fd/6/${cache_path##*/}
    if [ ! -e "$directory" ]; then
        mkdir -m 700 -- "$directory" 2>/dev/null || [ -d "$directory" ] || fail 'cannot create cache'
    fi
    [ -d "$directory" ] && [ ! -L "$directory" ] || fail 'invalid cache'
    exec 7< "$directory"
    cache=/proc/self/fd/7
    [ ! -L "$directory" ] && [ "$directory" -ef "$cache" ] || fail 'cache replaced'
    exec 6<&-
    admission=$(cache_admit D "$cache") || fail 'expected a private cache'
    case $admission in D?*) owner=${admission#D} ;; *) fail 'missing cache owner' ;; esac
    [ ! "$parent" -ef "$cache" ] || fail 'write the output outside the cache'
    flock -x 7 || fail 'cannot lock cache'
    if [ -z "$native_cache" ]; then cache_staging; fi
}
cache_staging() {
    staging=$(mktemp -d "$cache/.c100.XXXXXXXX") || fail 'cannot stage cache record'
    trap 'rm -rf -- "$work" "$staging"' EXIT
}
# The C100 planner chooses a slot and checks the entire binary record.
# File operations stay under the opened directory. A hit is copied to
# private destination staging, never hard-linked to editable output.
# Supply only raw configuration, resolved paths and file metadata.
# Keep both snapshots on a binary stream all the way into the planner.
build_facts() {
    printf '%s\000' "$cache_level" "$pipeline_json" "$PWD" "$PATH" "${LD_LIBRARY_PATH-}" \
        "${C100_CACHE_TOOLCHAIN-}" "${SOURCE_DATE_EPOCH-}" "${C100_LLC-}" \
        "${C100_OPT-}" "${C100_LD-}" || return 2
    set -- "$bin/c100" "$bin/c100-ir" "$bin/c100-plan" "$codegen" "$cache_ld"
    if [ -n "$optimizer" ]; then set -- "$@" "$optimizer"; fi
    printf '%s\000' "$@" || return 2
    LC_ALL=C stat -L --printf='%n\0%d %i %f %h %s %.9Y %.9Z\n' -- "$@" || return 2
    printf +
}
# I joins the saved identity and the module. K, R and W keep that
# complete key separate from any candidate record or executable.
build_request() {
    printf '\000%s%s\n' "$1" "$key_size" > "$work/request" || return 2
    "$bin/c100-plan" --lock-project < "$work/request" 3< "${2:-$work/key}"
}
# Reopen the supplied path one component at a time, independently of
# the descriptor locked by this build. Only the C100 planner validates
# both directory identities and the original slot state.
cache_slot_facts() (
    case $cache_path in */*) container=${cache_path%/*}; container=${container:-/} ;; *) container=. ;; esac
    open_parent "$container"
    current=/proc/self/fd/6/${cache_path##*/}
    # Resolve the held descriptor as an intermediate component. GNU
    # stat must not follow a replacement link at either caller path.
    set -- "$current" "$cache/."
    exists=0
    if [ -e "$slot" ] || [ -L "$slot" ]; then exists=1; set -- "$@" "$slot"; fi
    printf '@%s%s\n%s\n' "$exists" "$number" "$owner" || exit 2
    printf '%s\000' "$@" || exit 2
    LC_ALL=C stat --printf='%n\0%u %d %i %f %h %s %.9Y %.9Z\n' -- "$@" || exit 2
    printf +
)
# Verify the staged bytes against the selected key and executable, even
# after the executable rename. An unsuccessful producer omits the '+'.
build_decision() {
    {
        case $cache_result in
            hit) printf '\000h' || exit 2 ;;
            miss) printf '\000m' || exit 2 ;;
            *) exit 2 ;;
        esac
        printf '%s\000' "$slot_before" && cache_slot_facts || exit 2
        printf '%s\n' "$key_size" || exit 2
        [ -f "$candidate" ] && [ ! -L "$candidate" ] && [ -f "$1" ] && [ ! -L "$1" ] || exit 2
        dd if="$candidate" iflag=nofollow,nonblock,fullblock bs=1536011 count=1 status=none || exit 2
        printf '\000' || exit 2
        dd if="$1" iflag=nofollow,nonblock,fullblock bs=512001 count=1 status=none || exit 2
        [ -f "$candidate" ] && [ ! -L "$candidate" ] &&
            admission=$(cache_admit P "$candidate") && [ "$admission" = P ] || exit 2
        printf +
    } | "$bin/c100-plan" --lock-project 3< "$work/key"
}
build_lookup() {
    cache_level=$1
    if [ "$cache_level" = -O=2 ]; then
        pipeline
        if [ "${C100_REPORT_PIPELINE:-}" = 1 ]; then printf '%s\n' "$pipeline_json" >&2; fi
    else
        resolve_llvm "${C100_LLC:-llc}"
        codegen=$resolved
        optimizer=
        pipeline_json=codegen-O0
    fi
    resolve_llvm "${C100_LD:-ld}"
    cache_ld=$resolved
    for tool in "$codegen" "$optimizer" "$cache_ld"; do
        if [ -n "$tool" ] && [ "$out" -ef "$tool" ]; then fail 'output aliases a build tool'; fi
    done
    cache_directory
    { printf IB && build_facts; } | "$bin/c100-plan" --compiler > "$work/identity" ||
        fail 'cannot identify build tools'
    [ -s "$work/identity" ] || fail 'missing native cache identity'
    admission=$("$bin/c100-plan" --check-json K </dev/null 3< "$work/identity" 4< "$work/module.ll") ||
        fail 'invalid native cache key'
    case $admission in
        B) cache_result=bypass; return 0 ;;
        K?*) key_size=${admission#K} ;;
        *) fail 'missing cache key plan' ;;
    esac
    build_request I "$work/identity" 4< "$work/module.ll" > "$work/key" || fail 'cannot read build inputs'
    number=$(build_request K 4<&-) || fail 'invalid native cache key'
    case $number in ''|*[!0-9]*) fail 'invalid native slot' ;; esac
    slot=$cache/c100-native-$number
    cache_result=miss
    slot_before=$({ printf UB && cache_slot_facts; } | "$bin/c100-plan" --compiler) ||
        fail 'unsafe native cache entry'
    case $slot_before in 0*+) return 0 ;; 1*+) ;; *) fail 'missing native slot snapshot' ;; esac
    for input in "$out" "$cache_source" "$cache_pin" "$codegen" "$optimizer" "$cache_ld" \
        "$bin/c100" "$bin/c100-plan" "$bin/c100-ir"; do
        if [ -n "$input" ] && [ "$slot" -ef "$input" ]; then fail 'cache slot aliases build input or output'; fi
    done
    admission=$(cache_admit R "$slot") || fail 'unsafe native cache entry'
    case $admission in M) return 0 ;; R) ;; *) fail 'missing cache record plan' ;; esac
    candidate=$work/observed
    dd if="$slot" of="$candidate" iflag=nofollow,nonblock,fullblock conv=excl bs=1536011 count=1 status=none ||
        fail 'cannot read native cache entry'
    if build_request R 4< "$candidate" > "$work/product"; then
        [ -s "$work/product" ] || fail 'empty native cache result'
        chmod 700 "$work/product" || fail 'cannot set product permissions'
        cache_result=hit
    else
        [ "$?" = 3 ] || fail 'native cache lookup failed'
        rm -f -- "$work/product" || fail 'cannot discard invalid product'
    fi
}
build_stage() {
    if [ "$cache_result" = miss ]; then
        admission=$("$bin/c100-plan" --check-json W </dev/null 3< "$work/product") ||
            fail 'cannot inspect executable'
        case $admission in
            B) cache_result=bypass ;;
            W) cache_staging
               candidate=$staging/record
               build_request W 4< "$work/product" > "$candidate" ||
                   fail 'invalid native executable' ;;
            *) fail 'missing cache publication plan' ;;
        esac
    fi
    if [ "$project" != 61 ]; then compile --check-project-locked; fi
}
verify_locked_entry() {
    if [ -n "$thread_task" ]; then
        compile --check-json y "$1" . . "$task"
    else
        compile --check-json 1 "$1" . .
    fi
}
# Always frame the status separately, even after a failed checker.
native_report() {
    status=0
    verify_locked_entry "$1" 2>&1 || status=$?
    printf '\000%s+' "$status"
}
locked_review() {
    verified=$({ printf '\000J' && native_report locked; } |
        "$bin/c100-plan" --lock-project) || fail 'invalid final locked graph check'
    [ "$verified" = ok ] || fail 'missing final locked graph check'
}
# Recheck after link and the last evidence read when the snapshot
# plan requires a launch receipt.
launch_review() {
    [ -n "$review_launch" ] || return 0
    locked_review
    [ -f "$campaign_source" ] && [ ! -L "$campaign_source" ] &&
        cmp -s -- "$campaign_source" "$source" || fail 'source changed'
    if [ -n "$campaign_pin" ]; then
        [ -f "$campaign_pin" ] && [ ! -L "$campaign_pin" ] &&
            cmp -s -- "$campaign_pin" "$pin" || fail 'lock changed'
    fi
}
# A cache hit, miss or bypass can spend time reviewing the record or
# replaying evidence. Check the private graph lock again after that work.
# Always frame the checker status separately from its untrusted report.
build_review() {
    verified=$({
        printf '\000G' && build_facts || exit 2
        native_report native
    } | "$bin/c100-plan" --lock-project 3< "$work/identity") ||
        fail 'build tools changed or invalid final native graph check'
    [ "$verified" = ok ] || fail 'missing native cache verification'
    if [ "$project" != 61 ]; then
        [ -f "$cache_source" ] && [ ! -L "$cache_source" ] &&
            cmp -s -- "$cache_source" "$source" || fail 'source changed'
        if [ -n "$cache_pin" ]; then
            [ -f "$cache_pin" ] && [ ! -L "$cache_pin" ] &&
                cmp -s -- "$cache_pin" "$pin" || fail 'lock changed'
        fi
    fi
    [ ! -L "$out" ] || fail 'symlink output'
    [ ! -e "$out" ] || [ -f "$out" ] || fail 'invalid destination'
}
build_commit() {
    current=$(build_decision "$out") && [ "$current" = "$slot_plan" ] || return 2
    case $current in
        N) mv -Tn -- "$candidate" "$slot" && [ ! -e "$candidate" ] && [ ! -L "$candidate" ] ;;
        R) mv -T -- "$candidate" "$slot" ;;
        *) return 2 ;;
    esac
}
build_save() {
    if [ "$cache_result" = miss ]; then
        build_commit || printf 'c100: cannot update native cache\n' >&2
    fi
    if [ "${C100_REPORT_CACHE:-}" = 1 ]; then
        printf '{"schema":1,"nativeCache":"%s"}\n' "$cache_result" >&2
    fi
}
# The planner bounds each read by the observed file size, checks the
# exact bytes and returns one complete binary row. A failed producer
# cannot supply its terminal marker.
cache_observe() {
    slot=$cache/c100-proof-$number
    [ ! -L "$slot" ] || fail 'symlink proof slot'
    available=0
    if [ -e "$slot" ]; then
        [ -f "$slot" ] && admission=$(cache_admit P "$slot") && [ "$admission" = P ] ||
            fail 'invalid proof slot'
        for input in "$cache_source" "$cache_pin" "$out"; do
            if [ -n "$input" ] && [ "$slot" -ef "$input" ]; then fail 'proof slot aliases an input or output'; fi
        done
        available=1
    fi
    {
        printf P && cache_slot_facts || exit 2
        if [ "$available" = 1 ]; then
            dd if="$slot" iflag=nofollow,nonblock,fullblock bs=8193 count=1 status=none || exit 2
        fi
        printf +
    } | "$bin/c100-plan" --compiler
}
# A private copy is not an installed module. Hold its original
# descriptor for every compiler invocation, including cached replay.
# Keep the copy to compare bytes and check identity before publication.
certificate_current() {
    if [ "$project" = 61 ] && [ "${1:-}" = publish ]; then
        project_current
        return 0
    fi
    if [ -z "$strict_certificate" ] && [ -z "$issue_library" ] && [ "$entry_begin" != C ] &&
        [ "${1:-}" != finite ]; then return 0; fi
    if [ "${1:-}" = publish ]; then
        compile --check-project-locked || fail 'certificate dependencies changed'
    fi
    [ -f "$proof_source" ] && [ ! -L "$proof_source" ] &&
        cmp -s -- "$proof_source" "$work/checked.c100" || fail 'certificate source changed'
    if [ -n "$issue_library" ]; then
        [ "$source" -ef "$proof_source" ] && [ "$source" -ef "$bin/../std/${proof_source##*/}" ] &&
            [ "$(LC_ALL=C stat -Lc '%d %i %s %y %z' -- "$source")" = "$issue_stamp" ] ||
            fail 'installed module changed'
    fi
    if [ -n "$proof_pin" ]; then
        [ -f "$proof_pin" ] && [ ! -L "$proof_pin" ] &&
            cmp -s -- "$pin" "$proof_pin" || fail 'certificate lock changed'
    fi
}
certificate_input() {
    proof_source=$source
    proof_pin=$pin
    issue_library=
    if [ "$source" -ef "$bin/../std/${source##*/}" ]; then
        issue_library=library
        exec 9< "$source"
        issue_stamp=$(LC_ALL=C stat -Lc '%d %i %s %y %z' -- /proc/self/fd/9) ||
            fail 'cannot identify installed module'
    fi
    proof_snapshot "$issue_json" "$issue_library"
    if [ "$project" = 61 ]; then check_proof_entry "$issue_json"; fi
    certificate_current
    [ -n "$strict_certificate" ] || return 0
    # Strict verification covers all obligations, including declarations
    # outside the certificate dependency graph. It precedes any cache use.
    # Mode 1 returns compact totals on success and full diagnostics on
    # refusal. Match a fresh locked check before allowing any consumer.
    result=0
    compile --inventory-strict-locked 1 "$proof_source" "$root" "$bin/.." \
        > "$work/inventory" 2> "$work/proof.err" || result=$?
    certificate_current
    if [ "$result" = 1 ] && [ ! -s "$work/proof.err" ]; then
        if [ -n "$issue_json" ]; then
            { printf '\000S'; cat "$work/inventory"; } | "$bin/c100-plan" --interpret ||
                fail 'incomplete strict diagnostics'
        else
            printf '%s\n' 'c100: strict verification blocked certificate issuance' >&2
        fi
        exit 1
    fi
    if [ "$result" != 0 ]; then
        if [ -n "$issue_json" ]; then proof_failure "$result" 5 inventory; fi
        cat "$work/proof.err" >&2
        exit "$result"
    fi
    [ -s "$work/inventory" ] && [ ! -s "$work/proof.err" ] || fail 'missing strict inventory'
    verified=$({
        printf '\000s' && compile --check-json 1 "$proof_source" "$root" "$bin/.." 2>&1 &&
            printf '\000' && cat "$work/inventory" && printf '\000+'
    } | "$bin/c100-plan" --interpret) || fail 'invalid strict inventory'
    [ "$verified" = ok ] || fail 'missing strict approval'
}
# Redirect only the compiler's candidate bytes. A failure report must
# reach the caller, never the candidate, cache, or published artifact.
issue_step() {
    step_output=$1
    shift
    if [ -n "$issue_json" ]; then
        "$@" > "$step_output" 2> "$work/proof.err" || proof_failure "$?" 7
    else
        "$@" > "$step_output"
    fi
}
cache_inputs() {
    issue_step "$work/goals" compile --proof-goals-project-locked "$proof_target"
    printf '\377' >> "$work/goals"
    { printf L; cat "$work/goals"; } > "$work/list"
    slots=$("$bin/c100-plan" --compiler < "$work/list") || fail 'invalid proof manifest'
    [ -n "$slots" ] || fail 'missing proof slots'
    cache_directory
    { printf B; cat "$work/goals"; } > "$work/lookup"
    lemmas=0
    for number in $slots; do
        case $number in [0-5][0-9]|6[0-3]) ;; *) fail 'invalid slot number' ;; esac
        lemmas=$((lemmas+1))
        cache_observe >> "$work/lookup" || fail 'unsafe proof slot'
    done
    printf + >> "$work/lookup"
}
# Keep raw observations until C100 has validated the whole transaction.
# A partial split must never publish an earlier row.
cache_event() {
    printf '%s' "$1" >> "$work/events"
    printf C | "$bin/c100-plan" --compiler >> "$work/events" || fail 'cannot read proof clock'
}
cache_stage() {
    split=$work/split
    if [ "$lemmas" = 1 ]; then split=$staging/1; fi
    { printf G && cat "$work/goals" "$work/product" && printf '\000+'; } |
        "$bin/c100-plan" --compiler > "$split" || fail 'cannot split checked evidence'
    if [ "$lemmas" = 1 ]; then return 0; fi
    # Read from one open file. Keep one extra byte on the final row
    # for the transaction checker to reject oversized or trailing data.
    index=0
    for number in $slots; do
        index=$((index+1))
        bytes=8193
        if [ "$index" -lt "$lemmas" ]; then
            IFS= read -r bytes || fail 'missing proof row length'
            case $bytes in ''|0*|*[!0-9]*|?????*) fail 'invalid proof row length' ;; esac
            [ "$bytes" -le 8192 ] || fail 'oversized proof row'
        fi
        dd iflag=fullblock bs="$bytes" count=1 status=none > "$staging/$index" ||
            fail 'cannot stage checked evidence'
    done < "$split"
}
cache_transaction() {
    printf T
    cat "$work/lookup"
    printf '%s\000' "$proof_target"
    cat "$work/report"
    printf '\000'
    cat "$work/events" "$work/product"
    printf '\000'
    if [ "$fresh" = 1 ]; then
        index=0
        for number in $slots; do
            index=$((index+1))
            cat "$staging/$index"
            printf '\000'
        done
    fi
    printf +
}
# Recheck every original slot, current destination and staged row
# against the validated transaction before moving even the first file.
cache_preflight() {
    printf Q && cat "$work/transaction" && printf '%s\000' "$updates" &&
        cat "$work/product" && printf '\000' || exit 2
    index=0
    for number in $slots; do
        index=$((index+1))
        cache_observe || exit 2
        if [ "$fresh" = 1 ]; then
            candidate=$staging/$index
            [ -f "$candidate" ] && [ ! -L "$candidate" ] &&
                admission=$(cache_admit P "$candidate") && [ "$admission" = P ] || exit 2
            dd if="$candidate" iflag=nofollow,nonblock,fullblock bs=8193 count=1 status=none &&
                printf '\000' || exit 2
        fi
    done
    printf +
}
# Some GNU mv versions report a skipped -n as failure, others as
# success. Check the source as well as the exit status. Accept a
# competing record only through the planner's ordinary slot checks.
cache_create_lemma() {
    moved=0
    mv -Tn -- "$staging/$index" "$slot" 2> "$work/move-error" || moved=$?
    if [ ! -e "$staging/$index" ] && [ ! -L "$staging/$index" ]; then
        [ "$moved" = 0 ] || fail 'cannot create checked lemma'
        return 0
    fi
    [ -f "$staging/$index" ] && [ ! -L "$staging/$index" ] ||
        fail 'invalid staged lemma'
    cache_observe > "$work/winner" || fail 'unsafe competing lemma'
    IFS= read -r winner < "$work/winner" || fail 'missing competing slot snapshot'
    [ "$winner" = "1$number" ] || fail 'cannot create checked lemma'
}
cache_save() {
    cache_transaction > "$work/transaction"
    "$bin/c100-plan" --compiler < "$work/transaction" > "$work/decision" ||
        fail 'invalid proof cache transaction'
    IFS= read -r updates < "$work/decision" || fail 'missing proof cache plan'
    certificate_current publish
    publication_decision
    cache_preflight | "$bin/c100-plan" --compiler > "$work/commit" ||
        fail 'invalid proof cache publication'
    {
        IFS= read -r updates || fail 'missing proof cache publication'
        cat > "$work/report"
    } < "$work/commit"
    [ -s "$work/report" ] && [ "${#updates}" = "$lemmas" ] || fail 'incomplete proof cache plan'
    case $updates in
        *[!NR-]*) fail 'invalid proof cache plan' ;;
        *[NR]*) [ "$fresh" = 1 ] || fail 'unexpected proof cache update' ;;
    esac
    # Slot review reads every record and checks the staged product.
    # A source, import, pin or destination may change during that work.
    # Repeat the existing compiler and planner gates before any rename.
    certificate_current publish
    publication_decision
    index=0
    for number in $slots; do
        index=$((index+1))
        slot=$cache/c100-proof-$number
        case $updates in
            N*) cache_create_lemma ;;
            R*) mv -T -- "$staging/$index" "$slot" || fail 'cannot replace checked lemma' ;;
        esac
        updates=${updates#?}
    done
}
# The planner appends the timed decision directly to the binary event
# stream. Never take a worker exit code alone as permission to derive.
cache_schedule() {
    phase=$1 reply=$2; shift 2
    status=0 produced=0 rejected=0 decision=0
    "$@" > "$reply" 2> "$work/rejected" || status=$?
    if [ -s "$reply" ]; then produced=1; fi
    if [ -s "$work/rejected" ]; then rejected=1; fi
    printf 'J%s%s%s%s\n' "$phase" "$produced" "$rejected" "$status" |
        "$bin/c100-plan" --compiler >> "$work/events" || decision=$?
    case $decision in
        0) fresh=0 ;;
        3) fresh=1 ;;
        4) [ "$phase" = A ] && [ "$status" -gt 1 ] || fail 'invalid proof cache decision'
           cat "$work/rejected" >&2; exit "$status" ;;
        *) if [ "$phase" = L ]; then cat "$work/rejected" >&2; fi
           fail 'invalid proof cache decision' ;;
    esac
}
cache_issue() {
    cache_source=$proof_source
    cache_pin=$proof_pin
    cache_event S
    cache_inputs
    cache_schedule L "$work/product" "$bin/c100-plan" --compiler < "$work/lookup"
    if [ "$fresh" = 0 ]; then
        checked_product=$work/reused
        guard_copy "$work/product" "$checked_product"
        cache_schedule A "$work/report" replay "$proof_target" "$checked_product"
        if [ "$fresh" = 1 ]; then cache_event D; fi
    fi
    if [ "$fresh" = 1 ]; then
        issue_step "$work/product" compile --certify-project-locked "$proof_target"
        cache_event P
        checked_product=$work/issued
        guard_copy "$work/product" "$checked_product"
        issue_step "$work/report" replay "$proof_target" "$checked_product"
        cache_event C
        cache_stage
    fi
    cache_event E
    cache_save
}
reserve_directory() {
    requested_parent=$parent
    open_parent "$parent"
    exec 7<&6
    parent=/proc/self/fd/7
    if [ -n "$out" ]; then
        out=$parent/${out##*/}
        [ ! -e "$out" ] && [ ! -L "$out" ] || fail 'requires a new directory'
    fi
    scratch
    staging=$work
    [ -d "$staging" ] && [ ! -L "$staging" ] || fail 'invalid staging path'
    exec 9< "$staging"
    work=/proc/self/fd/9
    trap 'if [ ! -L "$staging" ] && [ "$staging" -ef "$work" ]; then rm -rf "$staging"; fi' EXIT
    [ ! -L "$staging" ] && [ "$staging" -ef "$work" ] || fail 'staging path changed'
}
publish_directory() {
    open_parent "$requested_parent"
    [ /proc/self/fd/6 -ef "$parent" ] || fail 'parent replaced during build'
    [ ! -L "$staging" ] && [ "$staging" -ef "$work" ] || fail 'staging path changed'
    [ -d "$1" ] && [ ! -L "$1" ] || fail 'missing staged directory'
    # GNU mv -n leaves the source in place if another creator wins.
    mv -nT -- "$1" "$out" || fail 'cannot publish directory'
    [ ! -e "$1" ] || fail 'destination already exists'
}
# Freeze directory identities independently of user-supplied pathnames.
# Verification uses only shell builtins and the installed C100 tools.
lock_inventory() {
    directory "$root"
    directory "$base"
    directory "$pins"
    [ "$root" -ef /proc/self/fd/3 ] && [ "$base" -ef /proc/self/fd/8 ] &&
        [ "$pins" -ef /proc/self/fd/6 ] || fail 'project or lock directory replaced'
    # The planner compares both root catalogues and every lock name.
    current=$({
        printf '\000K%s\000%s\n\000' "$actions" "$names" || exit 2
        if [ "$actions" = 69 ] || [ "$actions" = 277 ]; then
            directory_names "$base" || exit 2
        else
            printf '\000' || exit 2
        fi
        directory_names "$pins" || exit 2
        if [ "$actions" = 277 ]; then matrix_tools "$matrix_before"; fi
    } | "$bin/c100-plan" --scan-graph K) || {
        if [ "$?" = 3 ]; then fail 'project test tools changed'; fi
        fail 'project or lock inventory changed'
    }
    [ "$current" = 1 ] || fail 'missing lock inventory check'
    while IFS= read -r name; do
        [ -f "$base/$name" ] && [ ! -L "$base/$name" ] && [ -r "$base/$name" ] &&
            [ -f "$pins/$name.lock" ] && [ ! -L "$pins/$name.lock" ] &&
            [ -r "$pins/$name.lock" ] || fail 'missing or unsafe project source or lock'
        if [ -n "$out" ]; then
            # The dependency lock deliberately excludes entry bytes.
            cmp -s -- "$work/inputs/$name" "$base/$name" ||
                fail 'project source changed while locking'
        fi
    done <<EOF
$names
EOF
}
lock_inputs() {
    source=$base/$name
    if [ -n "$out" ]; then source=$work/inputs/$name; fi
    pin=$pins/$name.lock
    [ -f "$source" ] && [ ! -L "$source" ] && [ -f "$pin" ] && [ ! -L "$pin" ] ||
        fail 'missing or unsafe lock input'
}
# Check the entire graph under its canonical lock, including roots
# checked before the final item. One missing or partial result makes
# the C100 planner reject the complete pass.
lock_receipts() {
    {
        kind=1
        if [ "$actions" = 68 ] && [ -z "$lock_task" ]; then kind=${core_receipt:-3}; fi
        if [ "$1" = V ]; then
            printf '\000V%s\000' "$total" || exit 2
        else
            printf '\000W%s\000%s\000%s\000' "$project" "$total" "$before" || exit 2
        fi
        while IFS= read -r name; do
            lock_inputs
            printf '\001' || exit 2
            if [ -n "$lock_task" ]; then
                if [ -n "$thread_task" ]; then kind=y; else kind=Y; fi
                compile --check-json "$kind" "$source" "$root" "$bin/.." "$lock_task" || exit 2
            else
                compile --check-json "$kind" "$source" "$root" "$bin/.." || exit 2
            fi
        done <<EOF
$names
EOF
        printf '\000'
    } | "$bin/c100-plan" --interpret
}
case $project in
    66|67|68|69|143|144)
        before=
        destination=$pins
        if [ -z "$pins" ]; then
            destination=$out
            [ ! "$parent" -ef "$root/tests" ] || fail 'cannot publish under tests'
            reserve_directory
            pins=$work/locks
            mkdir "$pins" "$work/inputs"
        fi
        exec 3< "$root" 8< "$base" 6< "$pins"
        if [ -n "$out" ]; then
            while IFS= read -r name; do
                source=$work/inputs/$name
                cp -P -- "$base/$name" "$source" || fail 'cannot snapshot project source'
                [ -f "$source" ] && [ ! -L "$source" ] || fail 'unsafe project snapshot'
                pin=
                compile "$lock_writer" > "$pins/$name.lock" || {
                    status=$?
                    printf 'c100 lock: failed to lock %s\n' "$base/$name" >&2
                    exit "$status"
                }
            done <<EOF
$names
EOF
        else
            lock_inventory
            # Preserve the ordinary locked diagnostic on a stale set.
            before=$(lock_receipts V) || before=
        fi
        while IFS= read -r name; do
            lock_inputs
            case $actions in
                68)
                    if [ -n "$project_lowering" ]; then
                        compile "$project_lowering" > /dev/null
                    elif [ -n "$thread_task" ]; then
                        compile --threads-project-locked --async "$lock_task" > /dev/null
                    elif [ -n "$lock_task" ]; then
                        compile --project-locked --async "$lock_task" > /dev/null
                    else
                        compile --project-locked > /dev/null
                    fi ;;
                144) compile --c-api-project-locked "$@" > /dev/null ;;
                69) compile --check-project-locked ;;
                *) fail 'missing project verification pass' ;;
            esac
        done <<EOF
$names
EOF
        lock_inventory
        summary=$(lock_receipts W) || fail 'graph changed during project lock verification'
        [ -n "$summary" ] || fail 'missing project lock checks'
        lock_inventory
        if [ -n "$out" ]; then publish_directory "$pins"; fi
        if [ "$summary" != - ]; then printf '%s %s\n' "$summary" "$destination"; fi
        exit 0 ;;
esac

# The entry, import root and supplied pin may be in different trees.
# Validate each path independently without resolving any indirect parent.
api_file() {
    case $1 in */*) container=${1%/*}; container=${container:-/} ;; *) container=. ;; esac
    open_parent "$container"
    src=/proc/self/fd/6/${1##*/}
    [ -f "$src" ] && [ ! -L "$src" ] || fail 'invalid API input'
}
# Bound each original before cp. A missing or wrong receipt cannot
# authorize a different kind of input, even on a successful exit.
abi_size() {
    measured=$("$bin/c100-plan" --scan-graph "$1" < "$2") || fail "$3"
    [ "$measured" = "$1+" ] || fail 'invalid ABI size receipt'
}
# Match a reviewed ABI to the exact locked translation. Never include
# the reviewed file in C source or use it as a linker input.
snapshot_declarations() {
    [ -n "$declarations" ] || return 0
    abi_size H "$declarations" 'invalid C declarations size'
    cp -P -- "$declarations" "$work/reviewed.h" || fail 'cannot snapshot C declarations'
    [ -f "$work/reviewed.h" ] && [ ! -L "$work/reviewed.h" ] || fail 'invalid C declarations snapshot'
}
check_declarations() {
    [ -n "$declarations" ] || return 0
    cmp -s -- "$work/reviewed.h" "$1" || fail 'C declarations differ from generated header'
}
recheck_declarations() {
    [ -n "$declarations" ] || return 0
    [ -f "$declarations" ] && [ ! -L "$declarations" ] &&
        cmp -s -- "$declarations" "$work/reviewed.h" || fail 'C declarations changed'
}
import_header() {
    compile --c-header-project-locked > "$work/imports.h"
    [ -s "$work/imports.h" ] || fail 'missing C declarations'
    check_declarations "$work/imports.h"
}
api_snapshot() {
    reserve_directory
    api_source=$source
    api_pin=$pin
    api_root=$root
    api_file "$source"
    abi_size S "$src" 'invalid API input or size exceeds 4 MiB'
    cp -P -- "$src" "$work/source" || fail 'cannot snapshot API input'
    [ -f "$work/source" ] && [ ! -L "$work/source" ] || fail 'invalid API input'
    source=$work/source
    open_parent "$root"
    exec 3<&6 6<&-
    root=/proc/self/fd/3
    mkdir "$work/api" || fail 'cannot stage API files'
}
# Forward only the appended export names to either emission pass.
api_compile() {
    api_mode=$1
    shift
    shift "$argc"
    compile "$api_mode" "$@"
}
guard_copy() {
    # Keep one extra byte so the checker rejects oversized evidence.
    # Refuse links and avoid waiting for a replaced pipe on either pass.
    [ -f "$1" ] && [ ! -L "$1" ] || fail 'invalid certificate file'
    dd if="$1" of="$2" iflag=nofollow,nonblock,fullblock conv=excl bs=8193 count=1 status=none ||
        fail 'cannot snapshot certificate'
}
api_evidence() {
    phase=$1
    shift
    pending=$api_guards
    while [ -n "$pending" ]; do
        read -r namearg certarg pending <<EOF
$pending
EOF
        pick "$certarg" "$@"
        api_file "$selected"
        proof=$work/guard.$certarg.$phase
        guard_copy "$src" "$proof"
        exec 6<&-
        if [ "$phase" = replay ]; then
            pick "$namearg" "$@"
            replay "$selected" "$proof" > "$work/guard-report"
            [ -s "$work/guard-report" ] || fail 'missing API proof report'
            guard_receipt "$selected"
        else
            cmp -s -- "$work/guard.$certarg.replay" "$proof" || fail 'API certificate changed'
        fi
    done
}
api_inputs() {
    open_parent "$api_root"
    [ /proc/self/fd/6 -ef "$root" ] || fail 'API root changed'
    api_file "$api_source"
    cmp -- "$source" "$src" > /dev/null || fail 'API entry changed'
    if [ -n "$api_pin" ]; then
        api_file "$api_pin"
        cmp -- "$pin" "$src" > /dev/null || fail 'API lock changed'
    fi
    exec 6<&-
}
api_validate() {
    api_inputs
    compile --check-project-locked
    if [ -n "$api_guards" ] || [ -n "$declarations" ]; then
        api_evidence compare "$@"
        recheck_declarations
        # A proof or reviewed header may take time to read. Check the
        # held root, entry, supplied lock and imported bytes again.
        api_inputs
        locked_review
    fi
}
api_lower() {
    optimize "$1"
    status=0
    "$codegen" -filetype=obj "$1" -relocation-model=pic \
        -mtriple=x86_64-unknown-linux-gnu -o "$work/module.o" - \
        < "$ir" 2> "$work/diagnostics" || status=$?
    # LLVM reports excessive native stack frames as warnings.
    if [ "$status" != 0 ] || [ -s "$work/diagnostics" ]; then
        cat "$work/diagnostics" >&2
        fail 'LLVM library code generation failed'
    fi
    [ -f "$work/module.o" ] && [ ! -L "$work/module.o" ] || fail 'missing API object'
    "$bin/c100-plan" --tokens < "$work/module.o" || fail 'invalid API object'
}
api_inspect() {
    lib=$work/api/libc100.so
    [ -f "$lib" ] && [ ! -L "$lib" ] || fail 'missing API library'
    {
        cat "$work/api/c100.h"
        printf '\000'
        cat "$lib"
    } > "$work/image"
    "$bin/c100-plan" --tokens < "$work/image" || fail 'invalid library or ABI symbol set'
}
perform_link() {
    linker=${C100_LD:-ld}
    if [ -n "$native_cache" ]; then linker=$cache_ld; fi
    "$linker" -static -e _start --build-id=none --fatal-warnings \
        -o "$work/product" "$work/module.o" || fail 'link failed'
    [ -f "$work/product" ] && [ -x "$work/product" ] || fail 'missing executable'
}
# Keep the manifest, directory grant and fixture bytes stable through
# preflight and publication. The planner checks exact membership.
manifest_current() {
    directory "$root"
    directory "$cases"
    [ "$root" -ef /proc/self/fd/7 ] && [ "$cases" -ef /proc/self/fd/8 ] &&
        [ -f "$source" ] && [ ! -L "$source" ] &&
        cmp -s -- "$source" "$work/manifest" || fail 'manifest or suite directory changed'
    (directory_names "$cases") > "$work/current"
    cmp -s -- "$work/current" "$work/names" || fail 'fixture directory changed during test'
    while IFS="$tab" read -r want offset bytes name; do
        [ -f "$cases/$name" ] && [ ! -L "$cases/$name" ] &&
            cmp -s -- "$cases/$name" "$work/cases/$name" || fail "fixture changed: $name"
    done < "$work/list"
}
# Send one observation, retaining its mode and any unexpected stream
# bytes. The boundary precedes the worker even if it omits its result.
case_result() {
    printf '\000O%s%s %s\000!%s %s %s\n' "$1" "$2" "$name" "$want" "$status" "$bytes" > "$work/frame"
    printf '\001' >> "$work/results"
    "$bin/c100-plan" --project < "$work/frame" 3< "$work/stdout" 4< "$work/stderr" ||
        fail "tool failure testing $name"
}
case_native() {
    lower "$1"
    perform_link
    status=0
    "$work/product" < /dev/null > "$work/stdout" 2> "$work/stderr" || status=$?
    case_result "$2" 0 >> "$work/results"
    rm -f "$work/product" "$work/module.o"
}
translation_streams() {
    [ -f "$work/module.ll" ] && [ ! -L "$work/module.ll" ] &&
        [ -f "$work/stderr" ] && [ ! -L "$work/stderr" ] || fail 'missing translation output'
    module=0
    diagnostics=0
    if [ -s "$work/module.ll" ]; then module=1; fi
    if [ -s "$work/stderr" ]; then diagnostics=1; fi
}
# Retain the interpreter receipt separately so the planner can bind
# the native decision to the same fixture before calling the backend.
case_translation() {
    translation_streams
    stream_flags=$module$diagnostics
    printf '\000A%s %s %s%s %s %s %s\000%s %s\n' "$actions" "$status" "$module" "$diagnostics" \
        "$want" "$bytes" "$name" "$offset" "$manifest_bytes" > "$work/frame"
    "$bin/c100-plan" --check-project < "$work/frame" 3< "$work/observation" 4< "$work/manifest" \
        > "$work/dispatch" || fail "invalid translation for $name"
    next=$("$bin/c100-plan" --lock-project < "$work/frame" 3< "$work/observation" \
        4< "$work/manifest" 5< "$work/dispatch") || fail 'invalid native test plan'
    translation_streams
    [ "$stream_flags" = "$module$diagnostics" ] || fail 'translation outputs changed'
    case $manifest_route:$next in
        *:C)
            : > "$work/stdout"
            case_result C "$module" >> "$work/results" ;;
        8:8) case_native -O=0 N ;;
        9:9) case_native -O=2 N ;;
        89:89)
            case_native -O=0 8
            case_native -O=2 9 ;;
        *) fail 'invalid native test action' ;;
    esac
}
# Keep the pre-copy cap independent of the private copy's validator.
suite_size() {
    length=$("$bin/c100-plan" --editor-buffer < "$1") || fail "cannot inspect $1"
    case $length in ''|0*|*[!0-9]*) fail 'invalid byte count' ;; esac
    [ "$length" -le "$2" ] || fail "oversized suite input $1"
}
manifest_suite() {
    scratch
    [ -f "$source" ] && [ ! -L "$source" ] || fail 'expected a regular manifest'
    directory "$root/cases"
    cases=$path
    exec 7< "$root" 8< "$cases"
    suite_size "$source" 1048576
    manifest_bytes=$length
    cp -P -- "$source" "$work/manifest" || fail 'cannot snapshot manifest'
    [ -f "$work/manifest" ] && [ ! -L "$work/manifest" ] || fail 'invalid manifest snapshot'
    (directory_names "$cases") > "$work/names"
    printf '%s %s\n' "$actions" "$manifest_bytes" > "$work/request"
    plan=$("$bin/c100-plan" --project-locked < "$work/request" 3< "$work/manifest" 4< "$work/names") ||
        fail 'invalid manifest or case inventory'
    lf='
'
    rows=${plan##*:}
    case $plan in *"$lf=$actions:$manifest_route:$rows") ;; *) fail 'incomplete test plan' ;; esac
    printf '%s\n' "${plan%"$lf"*}" > "$work/request"
    seen=0
    mkdir "$work/cases"
    : > "$work/results"
    tab=$(printf '\t')
    : > "$work/list"
    while IFS="$tab" read -r want offset name; do
        case $name in */*|'') fail 'invalid case name' ;; esac
        input=$cases/$name
        local_case=$work/cases/$name
        [ ! -e "$local_case" ] || fail 'duplicate case name'
        [ -f "$input" ] && [ ! -L "$input" ] || fail "invalid fixture $name"
        suite_size "$input" 4194304
        cp -P -- "$input" "$local_case" || fail 'cannot snapshot fixture'
        [ -f "$local_case" ] && [ ! -L "$local_case" ] || fail 'invalid snapshot'
        receipt=$("$bin/c100-plan" --format-map < "$local_case") || fail "invalid source bytes in $name"
        [ "$receipt" = "$length+" ] || fail "incomplete fixture check for $name"
        printf '%s\t%s\t%s\t%s\n' "$want" "$offset" "$length" "$name" >> "$work/list"
        if [ "$manifest_route" = 0 ]; then printf '\001%s\000' "$name" >> "$work/results"; fi
        seen=$((seen+1))
    done < "$work/request"
    [ "$seen+" = "$rows" ] && [ "$seen" -gt 0 ] || fail 'incomplete fixture set'
    manifest_current
    while IFS="$tab" read -r want offset bytes name; do
        if [ "$manifest_route" = 0 ]; then break; fi
        local_case=$work/cases/$name
        status=0
        "$bin/c100-ir" --test-interpret < "$local_case" > "$work/stdout" 2> "$work/stderr" || status=$?
        if [ "$manifest_route" = 1 ]; then case_result I 0 >> "$work/results"; continue; fi
        case_result I 0 > "$work/observation"
        cat "$work/observation" >> "$work/results"
        status=0
        "$bin/c100-ir" --test-print-result < "$local_case" > "$work/module.ll" 2> "$work/stderr" || status=$?
        case_translation
    done < "$work/list"
    manifest_current
    printf '\002' >> "$work/results"
    printf '%s %s\n' "$actions" "$manifest_bytes" > "$work/request"
    status=0
    "$bin/c100-plan" --check-project-locked < "$work/request" 3< "$work/manifest" \
        4< "$work/names" 5< "$work/results" > "$work/report" || status=$?
    case $status in 0|1) ;; *) fail 'invalid or incomplete test run' ;; esac
    [ -s "$work/report" ] || fail 'missing test report'
    manifest_current
    summary=
    while IFS= read -r line; do
        [ -z "$summary" ] || fail 'unexpected trailing test output'
        case $line in
            'FAIL '*) printf '%s\n' "$line" >&2 ;;
            *) summary=$line ;;
        esac
    done < "$work/report"
    [ -n "$summary" ] || fail 'missing test summary'
    printf '%s\n' "$summary"
    exit "$status"
}
if [ -n "$manifest_route" ]; then manifest_suite; fi


# The planner records argv positions, never shell words. Keep all
# comparisons ahead of publication, cache insertion and execution.
validate_guards() {
    case ${guard_actions-} in '47 '*) ;; *) return 0 ;; esac
    # Project builds and runs already recheck their inputs in project_current.
    if [ "$1" = check ] || { [ "$project" != 61 ] && [ -z "$native_cache" ]; }; then
        [ -f "$campaign_source" ] && [ ! -L "$campaign_source" ] &&
            cmp -s -- "$source" "$campaign_source" || fail 'guarded source changed'
        if [ -n "$campaign_pin" ]; then
            [ -f "$campaign_pin" ] && [ ! -L "$campaign_pin" ] &&
                cmp -s -- "$pin" "$campaign_pin" || fail 'guarded lock changed'
        fi
        compile --check-project-locked
    fi
    pending=$guard_actions
    while [ "$pending" != "${pending#47 }" ]; do
        read -r prefix namearg certarg pending <<EOF
$pending
EOF
        pick "$certarg" "$@"
        guard_copy "$selected" "$work/guard.$certarg.final"
        cmp -s -- "$work/guard.$certarg" "$work/guard.$certarg.final" || fail 'certificate changed'
        if [ "$cache_result" = miss ] && [ "$slot" -ef "$selected" ]; then
            fail 'native cache slot aliases evidence'
        fi
    done
}

# Only the compiler can accept a certificate. Start with the usual
# source check (including the project entry requirement) on the private
# lock. Delay publication until all checked evidence is revalidated.
proof_entry_stream() {
    check_kind=1
    if [ "$project" = 61 ]; then check_kind=3; fi
    if [ -n "$task" ]; then
        compile --check-json Y "$proof_source" "$root" "$bin/.." "$task"
    else
        compile --check-json "$check_kind" "$proof_source" "$root" "$bin/.."
    fi
}
check_proof_entry() {
    status=0
    proof_entry_stream > "$work/check" 2> "$work/check.err" || status=$?
    if [ "$status" != 0 ]; then
        if [ -s "$work/check.err" ]; then cat "$work/check.err" >&2; fi
        if [ -n "$1" ]; then cat "$work/check"; else cat "$work/check" >&2; fi
        exit "$status"
    fi
    [ ! -s "$work/check.err" ] || fail 'unexpected entry diagnostics'
    # Hold the validated revision outside the file used in the final join.
    receipt=$(printf '\000V' | "$bin/c100-plan" --lock-project 3< "$work/check") ||
        fail 'invalid check report'
    [ "${#receipt}" = 16 ] || fail 'missing check report'
}
guard_receipt() {
    accepted=$(printf '\000H%s\000' "$1" |
        "$bin/c100-plan" --lock-project 3< "${2:-$work/guard-report}") || fail 'invalid proof report'
    [ "$accepted" = ok ] || fail 'missing proof report'
}
# Guarded checks against installed std modules must read the original
# descriptor. The private snapshot alone has project identity. Bind its
# bytes, the original inode, the lock and the evidence before success.
guard_check_input() {
    if [ "$project" != 61 ] && [ "$source" -ef "$bin/../std/${source##*/}" ]; then
        issue_json=$1
        certificate_input
        guard_library=1
    else
        proof_source=$source
        proof_snapshot "$1"
    fi
}
guarded_check_json() {
    guard_check_input diagnostics
    check_proof_entry diagnostics
    guard_actions=$actions
    # Only the launcher writes selectors and completion count. The
    # planner binds the separate worker streams to this request.
    printf '\000U%s\n' "$receipt" > "$work/requests"
    : > "$work/results"
    : > "$work/replay.err"
    : > "$work/diagnostic"
    kind=S completed=0
    while [ "${actions%% *}" = 47 ]; do
        read -r prefix namearg certarg actions <<EOFPLAN
$actions
EOFPLAN
        pick "$namearg" "$@"; fn=$selected
        printf '%s\000' "$fn" >> "$work/requests"
        if [ "$status" != 0 ]; then continue; fi
        pick "$certarg" "$@"
        proof=$work/guard.$certarg
        if (guard_copy "$selected" "$proof") 2>/dev/null; then
            replay "$fn" "$proof" >> "$work/results" 2> "$work/replay.err" || status=$?
            case $status in
                0)
                    [ ! -s "$work/replay.err" ] || fail 'unexpected replay diagnostics'
                    printf '\000' >> "$work/results"
                    completed=$((completed+1))
                    continue ;;
                1) kind=A ;;
                *) fail 'certificate replay failed' ;;
            esac
        else
            kind=C
        fi
        status=0
        compile --check-json "$kind" "$proof_source" "$root" "$bin/.." "${fn%%@*}" \
            > "$work/diagnostic" 2> "$work/diagnostic.err" || status=$?
        [ ! -s "$work/diagnostic.err" ] || fail 'unexpected rejection diagnostics'
        [ "$status" = 1 ] || [ "$status" = 2 ] || fail 'missing rejection'
    done
    [ "$actions" = 164 ] || fail 'invalid proof request'
    printf '\000%s%s%s+' "$status" "$kind" "$completed" >> "$work/requests"
    "$bin/c100-plan" --lock-project < "$work/requests" 3< "$work/check" 4< "$work/results" \
        5< "$work/replay.err" 6< "$work/diagnostic" > "$work/summary" || fail 'invalid guarded check report'
    [ -s "$work/summary" ] || fail 'missing guarded check report'
    if [ -n "$guard_library" ]; then certificate_current; fi
    if [ "$status" = 0 ]; then validate_guards "$@"; fi
    if [ -n "$guard_library" ]; then certificate_current; fi
    cat "$work/summary"
    exit "$status"
}

project_current() {
    [ -f "$base/main.c100" ] && [ ! -L "$base/main.c100" ] &&
        cmp -s -- "$source" "$base/main.c100" || fail 'project entry changed'
    if [ -n "$pins" ]; then
        [ -f "$pins/main.c100.lock" ] && [ ! -L "$pins/main.c100.lock" ] &&
            cmp -s -- "$pin" "$pins/main.c100.lock" || fail 'project lock changed'
    fi
    # Recheck the freestanding entry under its target's lock. The
    # hosted validator expects a different target on AArch64.
    if [ -n "$core_receipt" ]; then compile "$project_lowering" > /dev/null
    elif [ -n "$thread_task" ]; then locked_review
    else compile --check-project-locked; fi
}

perform() {
    for action in $actions; do
        case $action in
            70|71)
                kind=R
                if [ "$action" = 71 ]; then kind=K; fi
                (
                    if "$bin/c100-ir" --format-map < "$source"; then
                        printf '\000\002'
                    elif [ "$?" = 1 ]; then
                        printf '\000\003'
                    else exit 2; fi
                ) | "$bin/c100-fmt" --format-project "$kind" || {
                    case $? in
                        1) printf 'c100 fmt: would reformat %s\n' "$source" >&2 ;;
                        3) ;; # The lexer already emitted its diagnostic.
                        4) printf 'c100 fmt: nesting limit exceeded in %s\n' "$source" >&2 ;;
                        *) fail 'formatter failed' ;;
                    esac
                    exit 1
                } ;;
            63) compile --project > /dev/null ;;
            64) compile --project-locked > /dev/null ;;
            14|65)
                verdict=--interpret
                if [ "$action" = 14 ]; then verdict=--check; fi
                (
                    if [ -n "$task" ]; then printf '\000R1'; else printf '\000R0'; fi || exit 2
                    status=0
                    if [ "$action" = 14 ]; then "$work/product" || status=$?
                    elif [ -n "$pin" ]; then compile --interpret-project-locked || status=$?
                    else compile --interpret-project || status=$?
                    fi
                    printf '\000%s\000' "$status"
                ) | "$bin/c100-plan" "$verdict" >&2 ;;
            250|251|252|253)
                case $action in
                    250) check_kind=T ;;
                    251) check_kind=U ;;
                    252) check_kind=V ;;
                    253) check_kind=W ;;
                esac
                compile --check-json "$check_kind" "$source" "$root" "$bin/.." ;;
            164)
                check_kind=0
                if [ "$project" = 61 ]; then check_kind=2; fi
                if [ -n "$pin" ]; then check_kind=$((check_kind+1)); fi
                if [ -n "$task" ]; then
                    if [ -n "$pin" ]; then check_kind=Y; else check_kind=X; fi
                    compile --check-json "$check_kind" "$source" "$root" "$bin/.." "$task"
                else
                    compile --check-json "$check_kind" "$source" "$root" "$bin/.."
                fi ;;
            1) compile --check-project ;;
            2) compile --check-project-locked ;;
            3)
                scratch
                compile "$lock_writer" > "$work/product" 2> "$work/lock.err" || {
                    status=$?
                    cat "$work/lock.err" >&2
                    exit "$status"
                }
                [ ! -s "$work/lock.err" ] || fail 'unexpected lock diagnostics' ;;
            300) scratch; compile --serial-project > "$work/module.ll" ;;
            301) scratch; compile --serial-project-locked > "$work/module.ll" ;;
            302) scratch; compile --serial-project-result > "$work/module.ll" ;;
            303) scratch; compile --serial-project-locked-result > "$work/module.ll" ;;
            294) scratch; compile --threads-project > "$work/module.ll" ;;
            295) scratch; compile --threads-project-locked > "$work/module.ll" ;;
            296) scratch; compile --threads-project-result > "$work/module.ll" ;;
            297) scratch; compile --threads-project-locked-result > "$work/module.ll" ;;
            4) scratch; compile --project > "$work/module.ll" ;;
            5) scratch; compile --project-locked > "$work/module.ll" ;;
            6) scratch; compile --project-print-result > "$work/module.ll" ;;
            7) scratch; compile --project-locked-print-result > "$work/module.ll" ;;
            8) lower -O=0 ;;
            9) lower -O=2 ;;
            10) if [ "$cache_result" != hit ]; then perform_link; fi ;;
            11)
                [ -s "$work/product" ] && [ ! -L "$work/product" ] || fail 'invalid product'
                if [ "$project" = 61 ]; then
                    project_current
                    [ ! -L "$out" ] || fail 'symlink output'
                    [ ! -e "$out" ] || [ -f "$out" ] || fail 'invalid destination'
                fi
                if [ -n "$native_cache" ]; then build_stage; fi
                validate_guards "$@"
                if [ -n "$native_cache" ] && [ "$cache_result" != bypass ]; then
                    slot_plan=$(build_decision "$work/product") || fail 'native cache changed before publication'
                    case $cache_result/$slot_plan in
                        hit/H|miss/N|miss/R) ;;
                        *) fail 'missing native cache publication plan' ;;
                    esac
                fi
                if [ -n "$native_cache" ]; then build_review; else launch_review; fi
                if [ -n "$entry_begin" ]; then publication_decision; fi
                if [ -n "$entry_begin" ] && [ "$disposition" = N ]; then
                    # A new destination can still appear after inspection.
                    # GNU mv -n also returns success when it skips the move.
                    mv -Tn -- "$work/product" "$out" || fail 'publication failed'
                    [ ! -e "$work/product" ] || fail 'project destination already exists'
                else
                    mv -T -- "$work/product" "$out" || fail 'publication failed'
                fi
                if [ -n "$native_cache" ]; then build_save; fi ;;
            12)
                if [ "$project" = 61 ]; then project_current; fi
                validate_guards "$@"
                launch_review
                if [ -n "$tls_ca" ]; then "$work/product" --tls "$tls_ca" "$tls_chain" "$tls_key"
                elif [ -n "$tls_listen_slot" ]; then
                    shift "$((tls_listen_slot-1))"
                    if [ -n "$tls_named" ] && [ -n "$tls_batch" ]; then
                        "$work/product" --mtls-serve "$1" "$2" "$3" "$4" "$5" "$6"
                    elif [ -n "$tls_named" ]; then
                        "$work/product" --mtls-name "$1" "$2" "$3" "$4" "$5"
                    elif [ -n "$tls_mutual" ]; then
                        "$work/product" --mtls-listen "$1" "$2" "$3" "$4"
                    elif [ -n "$tls_batch" ]; then
                        "$work/product" --tls-serve "$1" "$2" "$3" "$4"
                    else
                        "$work/product" --tls-listen "$1" "$2" "$3"
                    fi
                elif [ -n "$tls_peer_slot" ]; then
                    shift "$((tls_peer_slot-1))"
                    if [ -n "$tls_client" ]; then
                        "$work/product" --mtls-peer "$1" "$2" "$3" "$4" "$5"
                    elif [ -n "$tls_crl" ]; then
                        "$work/product" --tls-peer-crl "$1" "$2" "$3"
                    else
                        "$work/product" --tls-peer "$1" "$2" "$3"
                    fi
                elif [ -n "$serve_slot" ]; then
                    shift "$((serve_slot-1))"
                    "$work/product" --tcp-serve "$1" "$2"
                elif [ -n "$udp_slot" ]; then
                    shift "$((udp_slot-1))"
                    "$work/product" --udp-peer "$1"
                elif [ -n "$dns_slot" ]; then
                    shift "$((dns_slot-1))"
                    "$work/product" --dns-query "$1" "$2" "$3"
                elif [ -n "$listen_slot" ]; then
                    shift "$((listen_slot-1))"
                    "$work/product" --tcp-listen "$1"
                elif [ -n "$peer_slot" ]; then
                    shift "$((peer_slot-1))"
                    "$work/product" --tcp-peer "$1"
                elif [ -n "$grant" ]; then "$work/product" --input-file "$grant"
                elif [ -n "$runtime_arg" ]; then "$work/product" "$runtime_arg"
                else "$work/product"; fi ;;
            15) api_snapshot; snapshot_declarations ;;
            140)
                compile "$lock_writer" > "$work/pin"
                pin=$work/pin ;;
            141)
                api_file "$pin"
                cp -P -- "$src" "$work/pin" || fail 'cannot snapshot API lock'
                [ -f "$work/pin" ] && [ ! -L "$work/pin" ] || fail 'invalid API lock'
                exec 6<&-
                pin=$work/pin ;;
            16)
                api_evidence replay "$@"
                api_compile --c-api-header-project-locked "$@" > "$work/api/c100.h"
                check_declarations "$work/api/c100.h"
                "$bin/c100-plan" --tokens < "$work/api/c100.h" > "$work/map" ||
                    fail 'invalid ABI header' ;;
            17|271)
                if [ "$action" = 17 ]; then api_compile --c-api-project-locked "$@" > "$work/module.ll"
                else compile --c-imports-project-locked > "$work/module.ll"; fi
                [ -s "$work/module.ll" ] || fail 'missing C ABI module' ;;
            18) api_lower -O=0 ;;
            19) api_lower -O=2 ;;
            20)
                "${C100_LD:-ld}" -m elf_x86_64 -shared -z defs --fatal-warnings \
                    --build-id=none --version-script "$work/map" -o "$work/api/libc100.so" \
                    "$work/module.o" || fail 'library link failed' ;;
            21) api_inspect ;;
            142) api_validate "$@" ;;
            269) cat -- "$work/api/c100.h" ;;
            270) cat -- "$work/module.ll" ;;
            276) import_header ;;
            22) publish_directory "$work/api" ;;
            24)
                if [ -n "$pin" ]; then compile --interpret-project-locked
                else compile --interpret-project
                fi ;;
            196)
                if [ -n "$task" ]; then
                    if [ -n "$pin" ]; then compile --project-locked
                    else compile --project
                    fi
                elif [ -n "$pin" ]; then compile --project-locked-emit-llvm
                else compile --project-emit-llvm
                fi ;;
            197)
                if [ -n "$pin" ]; then compile --project-locked-print-result
                else compile --project-print-result
                fi ;;
            195)
                if [ -n "$pin" ]; then compile --eval-project-locked --ir
                else compile --eval-project --ir
                fi ;;
            25) "$bin/c100-ir" --tokens < "$source" ;;
            26) "$bin/c100-ir" --c-header < "$source" ;;
            131)
                if [ "$project" = 61 ]; then
                    # A file header can describe a library. A project
                    # header must also correspond to a runnable entry.
                    compile "$project_lowering" > /dev/null
                    import_header
                    project_current
                    cat -- "$work/imports.h"
                elif [ -n "$pin" ]; then compile --c-header-project-locked
                else compile --c-header-project; fi ;;
            130) scratch; compile --c-imports-lock > "$work/product" ;;
            128)
                scratch
                if [ -n "$adapter" ]; then
                    abi_size A "$adapter" 'invalid adapter or size exceeds 8 MiB'
                    cp -P -- "$adapter" "$work/adapter.o" || fail 'cannot snapshot adapter'
                    [ -f "$work/adapter.o" ] && [ ! -L "$work/adapter.o" ] || fail 'invalid adapter snapshot'
                    "$bin/c100-plan" --archive < "$work/adapter.o" || fail 'invalid x86-64 ELF adapter or import function'
                fi
                snapshot_declarations
                if [ -n "$foreign_source" ] || [ -n "$declarations" ]; then import_header; fi
                if [ -n "$pin" ]; then compile --c-imports-project-locked > "$work/module.ll"
                else compile --c-imports-project > "$work/module.ll"; fi ;;
            129)
                set --
                if [ -n "$foreign_source" ]; then
                    "${C100_CC:-cc}" -std=c11 -Werror -fno-lto -include "$work/imports.h" \
                        -x c -c "$foreign_source" -o "$work/foreign.o" || fail 'adapter compilation failed'
                    "$bin/c100-plan" --archive < "$work/foreign.o" || fail 'invalid compiled adapter'
                    set -- "$work/foreign.o"
                fi
                if [ -n "$adapter" ]; then set -- "$@" "$work/adapter.o"; fi
                # Use the system C runtime startup for explicitly hosted
                # foreign adapters. Never feed a user's filename to ld.
                crt=/usr/lib/x86_64-linux-gnu
                "${C100_LD:-ld}" -e _start --dynamic-linker /lib64/ld-linux-x86-64.so.2 \
                    --build-id=none --fatal-warnings -o "$work/product" \
                    "$crt/crt1.o" "$crt/crti.o" "$work/module.o" "$@" \
                    -lc "$crt/crtn.o" || fail 'adapter link failed'
                recheck_declarations
                [ -f "$work/product" ] && [ -x "$work/product" ] || fail 'missing executable' ;;
            27) "$bin/c100-ir" --emit-llvm < "$source" ;;
            28) "$bin/c100-ir" --c-imports < "$source" ;;
            171) scratch; compile --transform-aarch64-lock-project > "$work/product" ;;
            165|166|167|168|274|275)
                case $action in
                    165|167|274) mode=--transform-project; machine=X ;;
                    166|168|275) mode=--transform-aarch64-project; machine=A ;;
                esac
                if [ -n "$pin" ]; then mode=$mode-locked; fi
                case $action in
                    165|166) compile "$mode" > /dev/null ;;
                    274|275) compile "$mode" ;;
                    167|168)
                        scratch
                        compile "$mode" > "$work/module.ll"
                        IFS= read -r entry < "$work/module.ll" || fail 'missing freestanding IR'
                        case $entry in
                            '; c100_run') if [ "$machine" = X ]; then machine=x; else machine=a; fi ;;
                            '; c100_transform') ;;
                            *) fail 'unrecognized freestanding entry' ;;
                        esac ;;
                esac ;;
            169|170)
                if [ "$action" = 169 ]; then level=-O=0; else level=-O=2; fi
                optimize "$level"
                "$codegen" -relocation-model=pic -filetype=obj "$level" \
                    -o "$work/product" - < "$ir" 2> "$work/diagnostics" || {
                        cat "$work/diagnostics" >&2
                        fail 'transform lowering failed'
                    }
                if [ -s "$work/diagnostics" ]; then
                    cat "$work/diagnostics" >&2
                    fail 'unexpected backend diagnostics'
                fi
                [ -f "$work/product" ] && [ ! -L "$work/product" ] || fail 'missing object'
                printf '!%s' "$machine" > "$work/inspect"
                cat "$work/product" >> "$work/inspect"
                "$bin/c100-plan" --symbols < "$work/inspect" || fail 'invalid transform object' ;;
            29) "$bin/c100-ir" --transform < "$source" ;;
            30) "$bin/c100-ir" --transform-aarch64 < "$source" ;;
            31) "$bin/c100-ir" --c-api "$@" < "$source" ;;
            32) "$bin/c100-ir" --print-result < "$source" ;;
            34) scratch; compile --linux-loopback-project > "$work/module.ll" ;;
            35) scratch; compile --linux-loopback-project-locked > "$work/module.ll" ;;
            36) scratch; compile --linux-loopback-lock > "$work/product" ;;
            39)
                issue_json=
                case $actions in *' 41') issue_json=diagnostics ;; esac
                certificate_input
                if [ -n "$cache_path" ]; then
                    cache_issue
                else
                    issue_step "$work/product" compile --certify-project-locked "$proof_target"
                    checked_product=$work/issued
                    guard_copy "$work/product" "$checked_product"
                    issue_step "$work/report" replay "$proof_target" "$checked_product"
                    guard_receipt "$proof_target" "$work/report"
                fi
                [ -s "$work/report" ] || fail 'missing proof report'
                certificate_current publish ;;
            40)
                if [ "$project" = 61 ]; then
                    issue_json=
                    certificate_input
                    guard_copy "$certificate" "$work/evidence"
                    replay "$proof_target" "$work/evidence" > "$work/report"
                    guard_receipt "$proof_target" "$work/report"
                    certificate_current publish
                    guard_copy "$certificate" "$work/current"
                    cmp -s -- "$work/evidence" "$work/current" || fail 'certificate changed'
                    [ -s "$work/report" ] || fail 'missing proof report'
                    cat "$work/report"
                else
                    file_replay
                fi ;;
            41) cat "$work/report" ;;
            100|101|102)
                # A private copy loses the installed std.* identity. Check
                # the original descriptor twice instead. The stream checks
                # module identity and the complete graph on both passes.
                if [ "$source" -ef "$bin/../std/${source##*/}" ]; then
                    proof_options=$((action-96))
                    joined_proof
                    continue
                fi
                proof_source=$source
                proof_snapshot diagnostics
                case $action in
                    100) mode=--inventory-locked ;;
                    101) mode=--inventory-strict-locked ;;
                    102) mode=--inventory-expired-locked ;;
                esac
                compile "$mode" 0 "$proof_source" "$root" "$bin/.." > "$work/inventory" 2> "$work/proof.err" ||
                    proof_failure "$?" 5 inventory
                cat "$work/inventory" ;;
            60)
                if [ -n "$strict_certificate" ]; then
                    issue_json=diagnostics
                    certificate_input
                    status=0
                    compile --certificate-coverage-project-locked > "$work/coverage" || status=$?
                    certificate_current publish
                    [ -s "$work/coverage" ] || fail 'missing certificate coverage'
                    cat "$work/coverage"
                    exit "$status"
                fi
                if [ -n "$pin" ]; then compile --certificate-coverage-project-locked
                else compile --certificate-coverage-project
                fi ;;
            42) scratch; compile --linux-loopback-tls-project > "$work/module.ll" ;;
            43) scratch; compile --linux-loopback-tls-project-locked > "$work/module.ll" ;;
            44) scratch; compile --linux-loopback-tls-lock > "$work/product" ;;
            46)
                "${C100_LD:-ld}" -e _start --dynamic-linker /lib64/ld-linux-x86-64.so.2 \
                    --build-id=none --fatal-warnings -o "$work/product" "$work/module.o" \
                    -l:libssl.so.3 -l:libcrypto.so.3 -lc || fail 'TLS link failed'
                [ -f "$work/product" ] && [ -x "$work/product" ] || fail 'missing TLS executable' ;;
            *) fail 'unknown command action' ;;
        esac
    done
}
case $actions in
    '247 '*|'248 '*|'243 '*|'244 '*|'245 '*|'246 '*)
        read -r op skip fromarg backendarg guard namearg certarg controls <<EOFPLAN
$actions
EOFPLAN
        case $op in
            247) kind=--bench; scope=file ;;
            248) kind=--bench-native; scope=file ;;
            243) kind=--bench-rooted; scope=rooted ;;
            244) kind=--bench-rooted-native; scope=rooted ;;
            245) kind=--bench-project; scope=project ;;
            246) kind=--bench-project-native; scope=project ;;
        esac
        scratch
        case $scope/$guard in file/0) ;; file/*) fail 'missing benchmark graph' ;; esac
        case $guard in
            235) pick "$namearg" "$@"; selector=$selected ;;
            47)
                pick "$namearg" "$@"; selector=$selected
                pick "$certarg" "$@"; evidence=$selected
                guard_copy "$evidence" "$work/proof" ;;
            0) ;;
            *) fail 'invalid benchmark proof plan' ;;
        esac
        if [ "$project" != 61 ]; then
            if [ "$scope" = rooted ]; then
                watch_input "$source"
                entry=$leaf
                base=$path
                directory "$root"
                root=$path
                if [ -n "$pin" ]; then
                    watch_input "$pin"
                    pins=$path
                    pin=$pins/$leaf
                fi
            fi
            case $source in */*) ;; *) source=./$source ;; esac
        fi
        pick "$fromarg" "$@"; from=$selected
        pick "$((fromarg+1))" "$@"; to=$selected
        cp -P -- "$source" "$work/original" || fail 'cannot snapshot benchmark input'
        [ -f "$work/original" ] && [ ! -L "$work/original" ] || fail 'invalid benchmark input'
        { printf 'E%s\000%s\000' "$from" "$to"; cat "$work/original"; } > "$work/input"
        "$bin/c100-plan" --compiler < "$work/input" > "$work/candidate" ||
            fail 'expected one unambiguous change within the source limit'
        if [ "$backendarg" != 0 ]; then
            pick "$backendarg" "$@"; bench_llc=$selected
            pick "$((backendarg+1))" "$@"; bench_ld=$selected
        fi
        shift "$skip"
        {
            printf 'call %s\ncall' "$controls"
            printf ' %s' "$@"
            printf '\n'
        } > "$work/arguments"
        set -- "$kind" "$work/original" "$work/candidate"
        if [ "$backendarg" != 0 ]; then set -- "$@" "$bench_llc" "$bench_ld"; fi
        if [ "$scope" != file ]; then
            case $guard in
                235) set -- "$@" --derive-cert "$selector" ;;
                47) set -- "$@" --require-cert "$selector" "$work/proof" ;;
            esac
            # Both cold checks and every timed reload consume one private
            # lock. Never use a candidate's own imports as its reference.
            if [ -n "$pin" ]; then
                cp -P -- "$pin" "$work/main.c100.lock" || fail 'cannot snapshot benchmark lock'
                [ -f "$work/main.c100.lock" ] && [ ! -L "$work/main.c100.lock" ] || fail 'invalid benchmark lock'
            else
                compile --lock-project > "$work/main.c100.lock" || fail 'cannot snapshot benchmark graph'
            fi
            if [ "$scope" = rooted ]; then
                "$bin/c100-ir" "$@" "$entry" < "$work/arguments" 3< "$root" 4< "$bin/.." 5< "$work" 6< "$base" > "$work/report" ||
                    fail 'file benchmark failed during reload, execution or result comparison'
                directory "$base"
            else
                "$bin/c100-ir" "$@" < "$work/arguments" 3< "$root" 4< "$bin/.." 5< "$work" > "$work/report" ||
                    fail 'project benchmark failed during reload, execution or result comparison'
            fi
            # A save during the last native link must invalidate the
            # distribution too. Recheck the graph before publishing it.
            supplied=$pin
            pin=$work/main.c100.lock
            directory "$root"
            [ -f "$source" ] && [ ! -L "$source" ] || fail 'stale benchmark entry'
            compile --check-project-locked || fail 'stale benchmark imports'
            if [ -n "$supplied" ]; then
                directory "$pins"
                [ -f "$supplied" ] && [ ! -L "$supplied" ] &&
                    cmp -s -- "$supplied" "$pin" || fail 'stale benchmark lock'
            fi
            if [ "$guard" = 47 ]; then
                guard_copy "$evidence" "$work/final-proof"
                cmp -s -- "$work/proof" "$work/final-proof" || fail 'stale benchmark certificate'
            fi
        else
            "$bin/c100-ir" "$@" < "$work/arguments" > "$work/report" ||
                fail 'benchmark failed during reload, execution or result comparison'
        fi
        [ -f "$source" ] && [ ! -L "$source" ] &&
            cmp -s -- "$source" "$work/original" || fail 'stale benchmark entry'
        cat "$work/report"
        exit 0 ;;
esac
# By default rebuild only the installation. An explicit --from
# authorizes a trusted source checkout, including its package adapter.
case $actions in
    '80 '*|'86 '*|'87 '*)
        operation=${actions%% *}
        if [ "$operation" = 87 ]; then
            [ -f "$out" ] || fail 'missing archive'
            expected=${out##*/}
            out=
        fi
        reserve_directory
        [ ! -L "$bin" ] || fail 'invalid tool directory'
        installation=$(CDPATH= cd -P -- "$bin/.." && printf '%s.' "$PWD") || fail 'invalid installation'
        installation=${installation%.}
        tree=$installation
        if [ "$dirarg" != 0 ]; then
            pick "$dirarg" "$@"
            open_parent "$selected"
            tree=/proc/self/fd/6
        fi
        script=$tree/tools/package-ir.sh
        [ ! -L "$tree/tools" ] && [ ! -L "$script" ] && [ -f "$script" ] || fail 'invalid package adapter'
        for tool in "${C100_LLC:-llc}" "${C100_LD:-ld}"; do
            case $tool in /*) ;; */*) fail 'use absolute backend and linker paths for self-rebuild' ;; esac
        done
        if [ "$operation" != 80 ]; then
            origin=
            if [ "$dirarg" != 0 ]; then origin=$installation; fi
            (unset CDPATH; cd -P "$tree" && exec /bin/sh tools/package-ir.sh --dist "$origin" "${actions#* }") ||
                fail 'archive build failed'
            archive=$work/rebuild/output.gz
            [ -f "$archive" ] && [ ! -L "$archive" ] && [ -s "$archive" ] || fail 'missing staged archive'
            open_parent "$requested_parent"
            [ /proc/self/fd/6 -ef "$parent" ] && [ ! -L "$staging" ] && [ "$staging" -ef "$work" ] ||
                fail 'archive directory changed'
            if [ "$operation" = 87 ]; then
                [ -f "$parent/$expected" ] && [ ! -L "$parent/$expected" ] &&
                    cmp -s "$archive" "$parent/$expected" || fail 'archive mismatch'
                printf '%s\n' 'Verified reproducible C100 archive.'
            else
                ln -T -- "$archive" "$out" || fail 'cannot publish archive'
                printf '%s\n' 'Published verified C100 archive.'
            fi
            exit 0
        fi
        set -- --self "$actions"
        case $actions in
            '80 183 '*)
                pipeline
                case $optimizer in /*) ;; *) fail 'full self-rebuild requires an absolute matching opt' ;; esac
                case $codegen in /*) ;; *) fail 'full self-rebuild requires an absolute llc' ;; esac
                set -- "$@" "$optimizer" "$codegen" ;;
        esac
        if [ "$dirarg" != 0 ]; then
            [ -n "$out" ] || fail 'source upgrade needs a new directory'
            shift
            set -- --install "$installation" "$@"
        fi
        (unset CDPATH; cd -P "$tree" && exec /bin/sh tools/package-ir.sh "$@") ||
            fail 'self-rebuild failed'
        if [ -n "$out" ]; then
            publish_directory "$work/installation"
            printf '%s\n' 'Verified stages 2 and 3 and tools. Published new installation.'
        else
            printf '%s\n' 'Verified stages 2 and 3, tools and installed executables.'
        fi
        exit 0 ;;
esac
# Replay each requirement against the exact bytes used by the compiler.
# The root still refers to the original project, never the scratch directory.
# The planner reuses the bounded input stream of the editor symbol mode.
case_words() {
    "$bin/c100-plan" --editor-symbols < "$1"
}
# Read at most one byte beyond the largest legal case, including
# when the input changes between path validation and open.
campaign_copy() {
    [ -f "$prior" ] && [ ! -L "$prior" ] &&
        dd if="$prior" of="$1" iflag=nofollow,nonblock,fullblock conv=excl bs=65536 count=1 status=none &&
        [ -f "$1" ] && [ ! -L "$1" ] || fail 'cannot snapshot case'
}
# Keep a plain file command independent of temporary files and PATH.
campaign_stream() {
    target=$1
    mode=--eval-project
    graph=0
    if [ -n "$pin" ]; then mode=--eval-project-locked; graph=1; fi
    if [ "$op" = 49 ]; then
        kind=1 channel=F
        set -- "$mode" "$target" --fuzz "$runs" "$seed" "$fuel" 1
    else
        kind=2 channel=E
        set -- "$mode" "$target" --all "$fuel"
    fi
    {
        printf '\000f%s%s\000%s\000%s\000%s\000' "$kind" "$target" "$runs" "$seed" "$fuel" || exit 2
        checked=0
        compile --check-json "$graph" "$campaign_source" "$root" "$bin/.." || checked=$?
        printf '\000%s\000' "$checked" || exit 2
        trial_worker "$channel" compile "$@"
        printf '\000' || exit 2
        checked=0
        compile --check-json "$graph" "$campaign_source" "$root" "$bin/.." || checked=$?
        printf '\000%s\000+' "$checked"
    } | "$bin/c100-plan" --interpret
}
# Remember the exact installed participants, entry, pin and original
# evidence and case paths. This catches a replacement even if the new
# file has identical bytes. Imported source bytes are checked by the VM
# against the private dependency lock.
trial_snapshot() {
    kind=$1 previous=$2
    shift 2
    {
        printf '\000z%s%s\000%s\000' "$kind" "$#" "$previous" &&
            entry_batch '' "$@" && printf +
    } | "$bin/c100-plan" --interpret
}
campaign_identity() {
    remaining=$campaign_actions
    count=$#
    set -- "$@" "$bin/c100" "$bin/c100-plan" "$bin/c100-ir" "$campaign_source"
    if [ -n "$campaign_pin" ]; then set -- "$@" "$campaign_pin"; fi
    while [ "$remaining" != "${remaining#47 }" ]; do
        read -r prefix namearg certarg remaining <<EOF
$remaining
EOF
        pick "$certarg" "$@"
        set -- "$@" "$selected"
    done
    if [ "${remaining##* }" != 0 ]; then
        pick "${remaining##* }" "$@"
        set -- "$@" "$selected"
    fi
    shift "$count"
    trial_snapshot C "$campaign_before" "$@"
}
campaign_files_current() {
    [ -f "$campaign_source" ] && [ ! -L "$campaign_source" ] &&
        cmp -s -- "$source" "$campaign_source" || fail 'campaign source changed'
    if [ -n "$campaign_pin" ]; then
        [ -f "$campaign_pin" ] && [ ! -L "$campaign_pin" ] &&
            cmp -s -- "$pin" "$campaign_pin" || fail 'campaign lock changed'
    fi
}
campaign_fresh() {
    [ "$project" = 61 ] || [ -n "$campaign_before" ] || return 0
    current=$(campaign_identity "$@") && [ "$current" = + ] ||
        fail 'project campaign inputs changed'
    if [ -n "$case_before" ]; then
        current=$(trial_snapshot W "$case_before" "$prior") && [ "$current" = + ] ||
            fail 'saved case changed'
    fi
    if [ -n "$out" ]; then
        [ ! -e "$out" ] && [ ! -L "$out" ] || fail 'case already exists'
    fi
}
campaign_before= case_before=
campaign_source=${source:-}
campaign_pin=$pin
campaign= review_launch= guard_library=
if [ -n "$native_cache" ]; then
    cache_source=$source
    cache_pin=$pin
fi
case $actions in
    58) exec "$bin/c100-ir" --symbols < "$source" ;;
    '47 '*' 164') guarded_check_json "$@" ;;
    '290 '*|'291 '*|'292 '*|'293 '*)
        snapshot=${actions%% *}
        actions=${actions#* }
        case $snapshot in
            291) review_launch=1 ;;
            292)
                campaign=1
                campaign_actions=$actions
                # A file fuzz case must remain unopened until lock
                # validation. Give it a separate receipt at first read.
                if [ "$project" != 61 ] && [ "$1" != schedule ]; then
                    campaign_actions="${actions% *} 0"
                fi
                campaign_before=$(campaign_identity "$@") && [ -n "$campaign_before" ] ||
                    fail 'invalid campaign input' ;;
            293) lock_writer=--c-imports-lock; review_launch=1 ;;
        esac
        # File schedules validate the replay file before checking source.
        case "$1/$project/$actions" in
            'schedule//193 '*) ;;
            check/*/'47 '*) guard_check_input "" ;;
            *) proof_snapshot ;;
        esac ;;
    '47 '*|'5 '*|'7 '*|'295 '*|'297 '*|'301 '*|'303 '*) [ -n "$entries" ] || fail 'missing input snapshot' ;;
esac
guard_actions=$actions
while [ "$actions" != "${actions#47 }" ]; do
    read -r prefix namearg certarg actions <<EOF
$actions
EOF
    pick "$namearg" "$@"; fn=$selected
    pick "$certarg" "$@"; certificate=$selected
    [ -f "$certificate" ] && [ ! -L "$certificate" ] || fail 'invalid certificate file'
    if [ -n "$out" ] && [ "$out" -ef "$certificate" ]; then fail 'output aliases evidence'; fi
    if [ "$1" = build ] || [ "$1" = run ] || [ -n "$guard_library" ]; then
        guard_copy "$certificate" "$work/guard.$certarg"
        certificate=$work/guard.$certarg
    elif [ -n "$campaign" ]; then
        cp -P -- "$certificate" "$work/guard.$certarg" || fail 'cannot snapshot evidence'
        certificate=$work/guard.$certarg
        [ -f "$certificate" ] && [ ! -L "$certificate" ] || fail 'invalid campaign evidence'
    fi
    replay "$fn" "$certificate" > "$work/guard-report"
    [ -s "$work/guard-report" ] || fail 'missing proof report'
    guard_receipt "$fn"
    if [ -n "$guard_library" ]; then certificate_current; fi
done
case $actions in
    '241 '*)
        read -r op fnarg timearg policy <<EOF
$actions
EOF
        pick "$fnarg" "$@"; target=$selected
        timeout=5000
        if [ "$timearg" != 0 ]; then pick "$timearg" "$@"; timeout=$selected; fi
        proof_source=$source
        mode=--eval-project
        if [ "$project" = 61 ]; then
            # Freeze the entry and lock for both output formats. The task
            # (or main) must be valid even though only the target runs.
            campaign_actions=0
            campaign_before=$(campaign_identity "$@") || fail 'invalid project proof input'
            issue_json=
            if [ "$policy" -ge 2 ]; then issue_json=diagnostics; fi
            certificate_input
        elif [ "$policy" -ge 2 ]; then
            # As for inventory reports, recheck only initial source errors
            # on the same snapshot. Never retry or replace a VM verdict.
            issue_json=diagnostics
            certificate_input
            compile --check-project-locked > "$work/inventory" 2> "$work/proof.err" ||
                proof_failure "$?" 5
        fi
        graph=0
        if [ -n "$pin" ]; then mode=--eval-project-locked; graph=1; fi
        # Request one JSON verdict from the VM, including for offline
        # text output. Never pass unchecked bytes through shell strings.
        status=0
        report=$({
            printf '\000A%s%s\000%s\000' "$policy" "$target" "$timeout" || exit 2
            result=0
            set -- "$mode" "$target" --all 100000 "$((2+policy%2))" "$timeout" "$proof_source" "$root" "$bin/.."
            if [ "$project" = 61 ]; then
                compile "$@" 2> "$work/finite.err" || result=$?
                [ ! -s "$work/finite.err" ] || exit 2
            else
                compile "$@" || result=$?
            fi
            printf '\000%s\000' "$result" || exit 2
            checked=0
            if [ "$project" = 61 ] && [ "$result" -le 1 ]; then
                proof_entry_stream > "$work/recheck" 2> "$work/check.err" &&
                    [ ! -s "$work/check.err" ] && cmp -s -- "$work/check" "$work/recheck" &&
                    cat "$work/recheck" || exit 2
            elif [ "$result" -le 1 ]; then
                compile --check-json "$graph" "$proof_source" "$root" "$bin/.." || checked=$?
            fi
            printf '\000%s\000+' "$checked"
        } | "$bin/c100-plan" --interpret) || status=$?
        if [ "$project" = 61 ]; then
            # Includes strict text failures (status 3). No diagnostic or
            # counterexample escapes if the selected inputs changed.
            certificate_current finite
            campaign_fresh "$@"
        fi
        case $status in
            0|1)
                if [ -z "$report" ]; then
                    [ "$project" != 61 ] && [ "$status" = 1 ] && [ "$policy" -lt 2 ] && exit 1
                    fail 'missing finite proof'
                fi
                if [ "$project" != 61 ] && [ "$policy" -ge 2 ]; then certificate_current finite; fi ;;
            3)
                # The planner sends a strict text diagnostic first.
                lf='
'
                case $report in *"$lf"*) ;; *) fail 'missing finite diagnostic' ;; esac
                printf '%s\n' "${report%%"$lf"*}" >&2
                report=${report#*"$lf"}
                status=1 ;;
            2)
                [ -n "$report" ] || fail 'invalid finite proof'
                printf '%s\n' "$report" >&2
                exit 2 ;;
            *) fail 'finite proof validation failed' ;;
        esac
        printf '%s\n' "$report"
        exit "$status" ;;
    '49 '*|'2 49 '*|'50 '*|'64 50 '*)
        case $actions in
            '64 50 '*) compile --project-locked > /dev/null; actions=${actions#64 } ;;
            '2 49 '*) compile --check-project-locked; actions=${actions#2 } ;;
        esac
        read -r op runarg seedarg fuelarg priorarg <<EOF
$actions
EOF
        runs=1000 seed=1 fuel=100000
        if [ "$runarg" != 0 ]; then pick "$runarg" "$@"; runs=$selected; fi
        if [ "$seedarg" != 0 ]; then pick "$seedarg" "$@"; seed=$selected; fi
        if [ "$fuelarg" != 0 ]; then pick "$fuelarg" "$@"; fuel=$selected; fi
        if [ -n "$work" ]; then
            target=$3
            entry=
            if [ "$project" = 61 ]; then target=$4; entry=--entry; fi
            # Always request a case line for private fuzz runs. The
            # planner checks it even when no case will be published.
            flags=1
            prior=
            words=
            if [ "$priorarg" != 0 ]; then
                pick "$priorarg" "$@"; prior=$selected
                [ -f "$prior" ] && [ ! -L "$prior" ] || fail 'invalid saved case'
                # A previously stale dependency lock is a source rejection.
                # Changes across the subsequent witness read are a failed
                # snapshot and must never produce a campaign report.
                if [ "$project" = 61 ] && [ -n "$campaign_pin" ]; then
                    compile --check-project-locked
                fi
                if [ "$project" != 61 ]; then
                    case_before=$(trial_snapshot W "" "$prior") && [ -n "$case_before" ] ||
                        fail 'invalid saved case'
                fi
                campaign_copy "$work/input"
                campaign_fresh "$@"
                {
                    if [ "$1" = replay ]; then printf '\000R\000'
                    else printf '\000F\000%s\000%s\000%s\000' "$target" "$runs" "$fuel"; fi
                    cat "$work/input"
                } > "$work/request"
                words=$(case_words "$work/request") || fail 'invalid saved case'
                read -r flags runs fuel target words <<EOF
$words
EOF
                case $flags in 3|4) ;; *) fail 'missing case plan' ;; esac
                [ -n "$words" ] || fail 'incomplete case plan'
            fi
            # Only the planner can supply extra VM arguments. These are
            # decimal words, with glob expansion disabled. Paths never
            # pass through this split.
            status=0
            if [ "$op" = 50 ]; then
                campaign_stream "$target" > "$work/report" || status=$?
            else
                compile --eval-project-locked "$target" --fuzz $entry "$runs" "$seed" "$fuel" "$flags" $words \
                    > "$work/report" 2> "$work/error" || status=$?
                receipt=0
                printf '\000Y%s\n' "$status" | "$bin/c100-plan" --project \
                    3< "$work/error" 4< "$work/report" > "$work/diagnostic" || receipt=$?
                case $receipt in
                    100) [ -s "$work/report" ] && [ ! -s "$work/diagnostic" ] ||
                        fail 'missing campaign report' ;;
                    111) [ "$status" = 1 ] && [ ! -s "$work/report" ] && [ -s "$work/diagnostic" ] ||
                        fail 'invalid campaign rejection'
                        campaign_fresh "$@" ;;
                    *) fail 'invalid campaign report or diagnostics' ;;
                esac
            fi
            if [ "$status" -gt 1 ]; then
                if [ "$project" = 61 ]; then fail 'invalid project campaign or stale case'; fi
                exit "$status"
            fi
            if [ ! -s "$work/report" ]; then
                [ "$status" != 0 ] || fail 'missing campaign report'
                if [ "$project" = 61 ] && [ -n "$prior" ]; then
                    compile --check-project-locked || fail 'project dependencies changed'
                fi
                if [ "$op" != 50 ]; then cat "$work/diagnostic" >&2; fi
                exit "$status"
            fi
            report=$work/report
            saved=-
            if [ "$op" = 50 ]; then
                compile --check-project-locked || fail 'project dependencies changed'
            else
                {
                    printf '\000F%s%s\000%s\000%s\000%s\000%s' "$status" "$target" "$runs" "$seed" "$fuel" "$flags"
                    compile --check-json 1 "$campaign_source" "$root" "$bin/.." || fail 'campaign dependencies changed'
                    printf '\000'
                    if [ -n "$prior" ]; then cat "$work/input"; fi
                    printf '\000'
                    cat "$work/report"
                } > "$work/frame"
                "$bin/c100-plan" --interpret < "$work/frame" > "$work/checked" || fail 'invalid campaign report'
                {
                    IFS= read -r saved || fail 'incomplete case'
                    cat > "$work/json" || fail 'cannot capture report'
                } < "$work/checked"
                [ -s "$work/json" ] || fail 'empty campaign report'
                if [ -n "$out" ] && [ "$saved" != - ]; then
                    printf '%s\n' "$saved" > "$work/case"
                fi
                report=$work/json
            fi
            campaign_files_current
            if [ -n "$prior" ]; then
                campaign_copy "$work/current"
                cmp -s -- "$work/input" "$work/current" || fail 'saved case changed'
            fi
            while [ "$guard_actions" != "${guard_actions#47 }" ]; do
                read -r prefix namearg certarg guard_actions <<EOF
$guard_actions
EOF
                pick "$certarg" "$@"
                [ -f "$selected" ] && [ ! -L "$selected" ] &&
                    cmp -s -- "$work/guard.$certarg" "$selected" || fail 'project evidence changed'
            done
            campaign_fresh "$@"
            if [ -n "$out" ] && [ "$saved" != - ]; then
                ln -T -- "$work/case" "$out" || fail 'cannot publish case'
            fi
            cat "$report" || fail 'cannot write report'
            exit "$status"
        fi
        campaign_stream "$3"
        exit 0 ;;
    '193 '*)
        read -r op namearg replay <<EOF
$actions
EOF
        pick "$namearg" "$@"; target=$selected
        mode=--eval-project
        if [ -n "$pin" ]; then mode=--eval-project-locked; fi
        if [ "$replay" = 0 ] && [ -z "$out" ]; then
            # The plain trial needs no scratch files or PATH utilities.
            shift "$argc"
            {
                printf '\000t0%s\000' "$target" || exit 2
                trial_worker T compile "$mode" "$target" --schedule "$@"
                printf +
            } | "$bin/c100-plan" --interpret
            exit 0
        fi
        scratch
        kind=T canonical=/dev/null
        if [ "$replay" != 0 ]; then
            pick "$replay" "$@"; prior=$selected
            [ -f "$prior" ] && [ ! -L "$prior" ] || fail 'invalid schedule file'
            dd if="$prior" of="$work/input" iflag=nofollow,nonblock,fullblock conv=excl bs=2000001 count=1 status=none ||
                fail 'cannot snapshot schedule'
            kind=P canonical=$work/canonical
            printf '\000n' | "$bin/c100-plan" --lock-project 3< "$work/input" > "$canonical" || fail 'invalid schedule'
            IFS= read -r words < "$canonical" || fail 'missing schedule parameters'
            case $words in '--seed '*) ;; *) fail 'invalid schedule parameters' ;; esac
        fi
        if [ "$project" != 61 ]; then
            [ -n "$campaign_before" ] || fail 'missing schedule snapshot'
            proof_snapshot
            mode=--eval-project-locked
        fi
        # Preserve the original campaign arguments for the final recheck.
        # Only C100 emits replay options. Globbing is disabled throughout.
        status=0
        (
            if [ "$kind" = P ]; then set -- --trace $words
            else
                shift "$argc"
                set -- --schedule "$@"
            fi
            compile "$mode" "$target" "$@"
        ) > "$work/report" 2> "$work/diagnostics" || status=$?
        verdict=0
        printf '\000%s%s%s\000' "$kind" "$status" "$target" |
            "$bin/c100-plan" --lock-project 3< "$work/report" 4< "$work/diagnostics" 5< "$canonical" \
                > "$work/checked" || verdict=$?
        case $verdict in
            3|4)
                [ -s "$work/checked" ] || fail 'missing schedule diagnostic'
                cat "$work/checked" >&2
                if [ "$verdict" = 3 ]; then exit 1; fi
                exit 2 ;;
        esac
        [ "$verdict" -le 1 ] && [ -s "$work/checked" ] || fail 'invalid schedule report'
        if [ "$project" = 61 ]; then
            project_current
        else
            compile --check-project-locked
            campaign_files_current
        fi
        if [ "$kind" = P ]; then
            [ -f "$prior" ] && [ ! -L "$prior" ] &&
                cmp -s -- "$work/input" "$prior" || fail 'schedule witness changed'
        fi
        campaign_fresh "$@"
        if [ "$kind" = P ]; then cat "$work/checked"; exit "$verdict"; fi
        [ "$verdict" = 0 ] && ln -T -- "$work/checked" "$out" || fail 'cannot publish schedule'
        cat "$work/report"
        exit "$status" ;;
    285)
        kind=X mode=--eval-project check=--project
        if [ -n "$pin" ]; then kind=Y mode=--eval-project-locked check=--project-locked; fi
        {
            printf '\000r0%s\000%s\000%s\000%s\000' "$task" "$trace_seed" "$trace_steps" "$script" || exit 2
            checked=0
            compile --check-json "$kind" entry . . "$task" || checked=$?
            printf '\000%s\000' "$checked" || exit 2
            case $checked in
                0) trial_worker T compile "$mode" "$task" --trace --seed "$trace_seed" \
                       --steps "$trace_steps" --input-hex "$script" ;;
                1) trial_worker T compile "$check" ;;
                *) exit 2 ;;
            esac
            printf +
        } | "$bin/c100-plan" --interpret
        exit 0 ;;
    '33 '*|'249 '*)
        # The planner locates the call suffix. In the name-first form
        # preserve the function preceding the graph options.
        case $actions in
            '249 '*)
                if [ "$project" = 61 ]; then target=$4; else target=$3; fi
                shift "${actions#249 }"; set -- "$target" "$@" ;;
            *) shift "${actions#33 }" ;;
        esac
        if [ -n "$pin" ]; then
            exec "$bin/c100-ir" --eval-project-locked "$@" < "$source" 3< "$root" 4< "$bin/.." 5< "$pin"
        fi
        exec "$bin/c100-ir" --eval-project "$@" < "$source" 3< "$root" 4< "$bin/.." ;;
esac
if [ -z "$entries" ]; then
    case $guard_actions in
        '15 '*|31|'47 '*) perform "$@" ;;
        '35 '*|'43 '*) if [ -n "$peer_slot$listen_slot$serve_slot$udp_slot$dns_slot$tls_peer_slot$tls_listen_slot" ]; then perform "$@"; else perform; fi ;;
        *) perform ;;
    esac
    if [ -n "$guard_library" ]; then
        validate_guards "$@"
        certificate_current
    fi
    exit 0
fi

# Pass worker bytes to C100 without first filtering them through a
# shell variable. The planner binds the result to this name and mode.
check_root() {
    printf '\000Q%s%s\000' "$kind" "$name" || exit 2
    check_report '' "$@"
}
check_report() {
    code=0
    compile --check-json "$kind" "${2:-$source}" "$root" "$bin/.." || code=$?
    printf '\000%s%s\000' "$1" "$code" || exit 2
}
check_inputs() {
    source=$base/$name
    [ -f "$source" ] && [ ! -L "$source" ] && [ -r "$source" ] || fail 'project input changed'
    if [ -n "$pins" ]; then
        pin=$pins/$name.lock
        [ -f "$pin" ] && [ ! -L "$pin" ] && [ -r "$pin" ] || fail 'project lock changed'
    fi
}
check_directories() {
    # The canonical listing is checked against every reported root.
    # Check permits extra lock directory entries, unlike lock --verify.
    directory "$root"
    directory "$base"
    [ "$root" -ef /proc/self/fd/7 ] && [ "$base" -ef /proc/self/fd/8 ] || fail 'project directories changed'
    if [ -n "$pins" ]; then
        directory "$pins"
        [ "$pins" -ef /proc/self/fd/9 ] || fail 'lock directory changed'
    fi
}
snapshot_root() {
    receipt=$(check_root "$@" | "$bin/c100-plan" --interpret) || fail 'cannot read project snapshot'
    [ -n "$receipt" ] && printf '%s' "$receipt" || fail 'missing project snapshot'
}
suite_probes() {
    if [ "$1" = first ]; then printf '\000q%s%s\000' "$kind" "$total" || exit 2; fi
    while IFS= read -r name; do
        check_inputs
        if [ "$1" = first ]; then printf '%s\000' "$name" || exit 2; fi
        check_report /
    done <<EOF
$names
EOF
    printf '\000' || exit 2
}
suite_checks() {
    line='
'
    while IFS= read -r name; do
        check_inputs
        status=0
        receipt=$(check_root | "$bin/c100-plan" --interpret) || status=$?
        case $status in
            0) [ -n "$receipt" ] || fail 'missing check receipt' ;;
            1) case $receipt in
                   *"$line"*) printf '%s\n' "${receipt#*"$line"}" >&2 ;;
                   *) fail 'missing check diagnostic' ;;
               esac ;;
            *) fail "cannot check tests/$name (tool or input failure, source limit 4 MiB)" ;;
        esac
        printf '%s%s%s\000' "${receipt%%"$line"*}" "$status" "$name" || exit 2
    done <<EOF
$names
EOF
    printf '\000' || exit 2
}
suite_roots() {
    exec 7< "$root" 8< "$base"
    probe='('
    if [ -n "$pins" ]; then exec 9< "$pins"; probe=')'; fi
    case $1/$actions in
        check/1) suite=C; kind='*' ;;
        check/2) suite=C; kind='+' ;;
        test/*) suite=J; kind=$probe ;;
        *) exit 2 ;;
    esac
    printf '\000%s%s%s\000' "$suite" "$kind" "$total" || exit 2
    if [ "$suite" = J ]; then
        # Only the full, checked preflight can authorize execution.
        # Keep directory grants private during each bounded test.
        status=0
        suite_probes first | "$bin/c100-plan" --interpret || status=$?
        [ "$status" = 100 ] || fail 'cannot read project snapshots'
        check_directories
        while IFS= read -r name; do
            check_inputs
            test_one "$@" < /dev/null 7<&- 8<&- 9<&-
        done <<EOF
$names
EOF
    else
        suite_checks
    fi
    # Resolve the graph and lock again without a second semantic pass.
    # Stream replies directly to the suite scanner. Slash separates
    # each observed status from any possible raw directory entry.
    check_directories
    kind=$probe
    suite_probes final
    check_directories
    while IFS= read -r name; do
        check_inputs
    done <<EOF
$names
EOF
    directory_names "$base" || exit 2
    if [ "$suite" = J ]; then printf '%s\000' "$outcomes"; fi
}
if [ "$project" = 62 ] && [ "$1" = check ]; then
    suite_roots "$@" | "$bin/c100-plan" --scan-graph C || {
        if [ "$?" = 1 ]; then exit 1; fi
        fail 'incomplete check results or changed project inputs'
    }
    exit 0
fi

# Each child owns its cleanup trap. Collect its status before continuing
# so a rejection can never run a previous test's executable.
outcomes=
file_state=
test_label=
test_one() {
    label_path=${test_label:-$source}
    if [ -n "$task" ]; then printf 'TEST %s --async %s\n' "$label_path" "$task" >&2
    else printf 'TEST %s\n' "$label_path" >&2; fi
    set +e
    # A matrix holds private roots in the parent. Never share scratch
    # objects, executables or results between test processes.
    (set -e; work=; bounded_case=1
     if [ "$file_state" = '!' ]; then fail 'expected a regular source'; fi
     resolve_source "$@"; perform)
    status=$?
    set -e
    label=$(printf '\000B%s\000' "$status" | "$bin/c100-plan" --interpret) ||
        fail 'invalid test status'
    [ -n "$label" ] || fail 'missing test status'
    outcomes="$outcomes$status "
    printf '%s %s\n' "$label" "$label_path" >&2
}
# Use the project inventory verifier on the original directories.
# A dependency lock excludes the test root, so compare those bytes too.
matrix_tools() {
    if [ "$#" = 1 ]; then printf '%s\000' "$1" || return 2; fi
    entry_batch --dereference "$bin/c100" "$bin/c100-ir" "$bin/c100-plan" && printf +
}
matrix_current() (
    actions=277
    lock_inventory
    while IFS= read -r name; do
        cmp -s -- "$base/$name" "$work/inputs/$name" || fail 'project test changed'
        cmp -s -- "$pins/$name.lock" "$work/pins/$name.lock" || fail 'project test lock changed'
    done <<EOF
$names
EOF
)
matrix_inputs() {
    scratch
    mkdir "$work/inputs" "$work/pins"
    if [ -z "$pins" ]; then pins=$work/pins; fi
    exec 3< "$root" 8< "$base" 6< "$pins"
    while IFS= read -r name; do
        source=$work/inputs/$name
        dd if="$base/$name" of="$source" iflag=nofollow,nonblock,fullblock conv=excl bs=4194305 count=1 status=none ||
            fail 'cannot snapshot project test'
        pin=
        if [ "$pins" = "$work/pins" ]; then
            compile --lock-project > "$work/pins/$name.lock"
        else
            dd if="$pins/$name.lock" of="$work/pins/$name.lock" iflag=nofollow,nonblock,fullblock conv=excl bs=4194305 count=1 status=none ||
                fail 'cannot snapshot project test lock'
        fi
        pin=$work/pins/$name.lock
        compile --check-project-locked
    done <<EOF
$names
EOF
    matrix_current
}
case $project/$actions in
    '62/277'|'62/277 '*)
        plan=${actions#277 }
        schedule=$({ printf '\000m%s\000' "$plan" && matrix_tools; } |
            "$bin/c100-plan" --interpret) || fail 'incomplete project test plan or tool observation'
        engines=${schedule%%|*}
        matrix_before=${schedule#*|}
        case $matrix_before in *+) ;; *) fail 'missing project test tools' ;; esac
        [ "$engines" = 'VM O0 O2' ] || fail 'invalid project test schedule'
        matrix_inputs
        for engine in $engines; do
            actions=${plan%% 0 *}
            plan=${plan#* 0 }
            outcomes="${outcomes}$engine:$actions "
            while IFS= read -r name; do
                source=$work/inputs/$name
                pin=$work/pins/$name.lock
                test_label="[$engine] $base/$name"
                test_one "$@" < /dev/null 3<&- 6<&- 8<&-
            done <<EOF
$names
EOF
        done
        matrix_current
        # Require complete successful locked checks of all imports, even
        # ones used only by the first test, before reporting the totals.
        (actions=69; base=$work/inputs; pins=$work/pins; lock_receipts V) > /dev/null ||
            fail 'project test graph changed'
        matrix_current
        # Check tool identity once more after the final source and lock
        # comparisons. Never put raw stat output in a shell variable.
        { printf '\000M' && matrix_tools "$matrix_before" && printf '%s\000%s\000' "$total" "$outcomes"; } |
            "$bin/c100-plan" --interpret || {
                result=$?
                if [ "$result" = 3 ]; then fail 'project test tools changed'; fi
                exit "$result"
            }
        exit 0 ;;
esac
if [ "$project" = 62 ]; then
    # A conditional pipeline would disable errexit inside test_one:
    # a rejected translation must never advance to lowering or linking.
    set +e
    (set -e; suite_roots "$@") | "$bin/c100-plan" --scan-graph J
    status=$?
    case $status in 0|1) exit "$status" ;; esac
    fail 'project test error, incomplete results or changed inputs'
fi
# A selected filename can contain control bytes or lack a suffix.
# Use a constant display label for both private probes. File grants
# and the import root always come from the original arguments.
file_test_snapshot() {
    resolve_source "$@"
    [ -f "$pin" ] && [ ! -L "$pin" ] && [ -r "$pin" ] || fail 'invalid lock file'
    kind=')'
    name=entry.c100
    snapshot_root "$name"
}
if [ -n "$pin" ]; then
    pick "$entries" "$@"
    source=$selected
    before=$(file_test_snapshot "$@") || fail 'cannot inspect locked test'
    test_one "$@"
    after=$(file_test_snapshot "$@") || fail 'cannot refresh locked test'
    printf '\000j%s\000%s\000%s\000' "$before" "$after" "$outcomes" |
        "$bin/c100-plan" --interpret || {
            if [ "$?" = 1 ]; then exit 1; fi
            fail 'locked test error or changed inputs'
        }
    exit 0
fi
# File lists can cross directories and repeat paths. Collect the entire
# list before the first execution and refresh it after the last one.
file_probes() {
    kind='('
    name=entry.c100
    for index in $entries; do
        pick "$index" "$@"
        source=$selected
        if [ ! -f "$source" ] || [ -L "$source" ] || [ ! -r "$source" ]; then
            printf '!' || exit 2
            continue
        fi
        resolve_source "$@"
        snapshot_root "$name" || exit 2
    done
}
total=0
for index in $entries; do total=$((total+1)); done
before=$(file_probes "$@") || fail 'cannot inspect test inputs'
plan=$(printf '\000K%s\000%s\000' "$total" "$before" | "$bin/c100-plan" --interpret) ||
    fail 'invalid test inputs'
[ "${#plan}" = "$total" ] || fail 'incomplete test inputs'
for index in $entries; do
    pick "$index" "$@"
    source=$selected
    file_state=${plan%"${plan#?}"}
    plan=${plan#?}
    case $file_state in '+'|'!') ;; *) fail 'invalid test input' ;; esac
    test_one "$@"
done
after=$(file_probes "$@") || fail 'cannot refresh test inputs'
status=0
summary=$(printf '\000k%s\000%s\000%s\000%s\000' "$total" "$before" "$after" "$outcomes" |
    "$bin/c100-plan" --interpret) || status=$?
case $status in 0|1|2) ;; *) fail 'invalid test status' ;; esac
[ -n "$summary" ] || fail 'incomplete test results or changed file inputs'
printf '%s\n' "$summary"
exit "$status"
