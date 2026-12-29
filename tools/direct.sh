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
        'c100 run --project DIR --linux-loopback-tls --tls CA CHAIN KEY [--locked DIR] [--opt 0|2]' \
        'c100 build|run --project DIR --linux-loopback [--locked DIR] [--opt 0|2] (build requires -o FILE, run accepts --input-file PATH)' \
        'c100 lock|build|run FILE --linux-loopback [--root DIR] (run also accepts --input-file PATH)' \
        'c100 lock|build FILE --linux-loopback-tls [--root DIR] -o OUTPUT' \
        'c100 run FILE --linux-loopback-tls --tls CA CHAIN KEY [--root DIR] [--locked PIN] [--opt 0|2]' \
        'c100 check --project DIR [--entry [--json] [--async NAME] [--require-cert NAME[@RULE] CERT]...] [--locked DIR]' \
        'c100 lock --project DIR [--entry [--c-api | --async NAME | --linux-loopback | --linux-loopback-tls]] (-o NEW_DIR | --verify DIR)' \
        'c100 interpret --project DIR [--locked DIR] [--async NAME [--input-hex HEX]]' \
        'c100 test --project DIR [--locked DIR] [--opt 0|2 | --all-backends] [--async NAME [--input-hex HEX]]' \
        'c100 run|build --project DIR [--locked DIR] [--async NAME [--input-hex HEX | --stdin | --input-file | --input-tcp]] [--opt 0|2] [--print-result] (build requires -o FILE)' \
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
        'c100 bench FILE --replace FROM TO [--root DIR] [--locked PIN] [--native LLC LD] [--samples N] [--warmup N] --call NAME [ARG ...]' \
        'c100 self-rebuild --verify | -o NEW_DIR (insert --opt 2 before either option for full compiler optimization)' \
        'c100 lsp [ROOT] | lsp --project DIR [--locked PINS]' \
        'c100 test --examples' \
        'c100 test [--lint | --opt 0|2 | --all-backends]' \
        'c100 test --manifest FILE [--lint | --opt 0|2 | --all-backends]' \
        'c100 test [--root DIR] [--opt 0|2] [--async NAME [--input-hex HEX]] [--] FILE ...' \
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
        'c100 prove --project DIR --entry [--async NAME] [--locked PINS] [--strict] [--timeout 0] [--json]' \
        'c100 prove --project DIR --entry [--async NAME] [--locked PINS] --certify NAME -o CERT [--strict] [--proof-cache DIR] [--json]' \
        'c100 replay-proof --project DIR --entry [--async NAME] [--locked PINS] NAME[@RULE] CERT [--json]' \
        'c100 prove --project DIR --certificate-coverage --json [--locked PINS]' \
        'c100 prove FILE --exhaustive NAME [--strict] [--timeout MS] [--json] [--root DIR] [--locked PIN]' \
        'c100 prove FILE [--json] [--strict | --timeout 0] [--root DIR] [--locked PIN]' \
        'c100 prove FILE --certificate-coverage --json [--strict] [--root DIR] [--locked PIN]' \
        'c100 prove FILE --certify NAME -o CERT [--strict] [--proof-cache DIR] [--root DIR] [--locked PIN] [--json]' \
        'c100 replay-proof FILE NAME[@RULE] CERT [--root DIR] [--locked PIN] [--json]' \
        'c100 serve FILE --session NAME [--extend] [--watch] [--native /path/to/llc /path/to/ld] [--require-cert FUNCTION[@RULE] CERT]' \
        'c100 serve --project DIR --session NAME [--extend] [--watch] [--locked PINS] [--async NAME | --native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT]' \
        'c100 watch FILE [--extend] [--root DIR] [--locked PIN] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT] [--call FUNCTION [ARG ...] | --step FUNCTION]' \
        'c100 watch --project DIR [--extend] [--locked DIR] [--async NAME | --native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT] [--call FUNCTION [ARG ...] | --step FUNCTION]' \
        'c100 client NAME COMMAND [ARG ...]' \
        'c100 live --project DIR [--extend] [--locked PINS] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT]' \
        'c100 live FILE [--extend] [--root DIR] [--locked PIN] [--native /path/to/llc /path/to/ld] [--require-cert NAME[@RULE] CERT]' \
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
        'c100 build FILE [--root DIR] [--locked PIN] [--opt 0|2] [--print-result] -o FILE' \
        'synchronous file and project builds also accept --cache DIR' \
        'c100 run FILE [--root DIR] [--locked PIN] [--opt 0|2] [--print-result]' \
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
# File plans use fixed argument slots. Drop exactly the option selected
# by the planner. Project plans retain the original positional indices.
growth=
case $actions in
    '206 '*)
        read -r op at actions <<EOF
$actions
EOF
        case $at in
            0) ;;
            3) cmd=$1; file=$2; shift 3; set -- "$cmd" "$file" "$@" ;;
            *) fail 'invalid extension plan' ;;
        esac
        growth=--extend ;;
esac
# Installed CI uses fixed commands only. Check the complete schedule
# before touching the working directory or invoking a child command.
case $actions in
    '220 '*|'221 '*)
        request=${actions%% *}
        jobs=${actions#* }
        case $jobs in
            '222 223 224 225 226 227 228 254 255 256 229'|'222 223 224 225 226 227 228 254 255 256 230') ;;
            *) fail 'incomplete installed validation plan' ;;
        esac
        if [ "$request" = 220 ]; then
            work=$(mktemp -d "${TMPDIR:-.}/.c100.XXXXXXXX") || fail 'cannot create validation directory'
            trap 'rm -rf -- "$work"' EXIT
            trap 'exit 2' HUP INT TERM PIPE
        fi
        examples=$bin/../examples
        sample=$examples/midpoint.c100
        for job in $jobs; do
            case $job in
                222) label=check-lock ;;
                223) label=examples ;;
                224) label=fuzz ;;
                225) label=issue ;;
                226) label=replay ;;
                227) label=acceptance-O0 ;;
                228) label=acceptance-O2 ;;
                254) label=async-O2 ;;
                255) label=core-x86_64 ;;
                256) label=core-aarch64 ;;
                229) label=self-rebuild ;;
                230) label=self-rebuild-O2 ;;
            esac
            if [ "$request" = 221 ]; then printf '%s\n' "$label"; continue; fi
            printf 'CI %s\n' "$label" >&2
            case $job in
                222) "$bin/c100" check "$bin/../examples/modules.c100" --locked "$bin/../examples/modules.lock" ;;
                223) "$bin/c100" test --examples ;;
                224) "$bin/c100" fuzz "$sample" midpoint --seed 84 --runs 1000 ;;
                225)
                    "$bin/c100" prove "$sample" --strict --certify midpoint -o "$work/mid.cert" --json > "$work/issued" || {
                        status=$?
                        cat "$work/issued" >&2
                        exit "$status"
                    } ;;
                226)
                    "$bin/c100" replay-proof "$sample" midpoint "$work/mid.cert" --json > "$work/replayed"
                    cmp -s -- "$work/issued" "$work/replayed" || fail 'certificate reports disagree'
                    "$bin/c100" check "$sample" --require-cert midpoint@ordered-quotient-v1 "$work/mid.cert" ;;
                227) "$bin/c100" test --opt 0 ;;
                228) "$bin/c100" test --opt 2 ;;
                254)
                    "$bin/c100" test --async example --opt 2 "$examples/channels.c100" "$examples/clock.c100" ;;
                255|256)
                    target=x86_64-pc-linux-gnu
                    if [ "$job" = 256 ]; then target=aarch64-linux-gnu; fi
                    for entry in packet gunzip; do
                        src=$examples/$entry.c100
                        pin=$work/$entry.$target.lock
                        "$bin/c100" lock "$src" --freestanding --target "$target" -o "$pin"
                        "$bin/c100" check "$src" --freestanding --target "$target" --locked "$pin"
                        # A native-only LLVM installation can still lower
                        # and check AArch64 without a cross code generator.
                        if [ "$job" = 255 ]; then
                            "$bin/c100" build "$src" --freestanding --target "$target" --locked "$pin" \
                                --opt 2 -o "$work/$entry.o"
                        fi
                    done ;;
                229) "$bin/c100" self-rebuild --verify ;;
                230) "$bin/c100" self-rebuild --opt 2 --verify ;;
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
        case $status in
            0) ;;
            1)
                for export_id in ${answer%.}; do
                    printf 'c100 test: no published example for %s\n' "$export_id" >&2
                done
                exit 1 ;;
            *) fail 'cannot read installed library and examples' ;;
        esac
        # Globbing is disabled and catalogue paths have a restricted
        # alphabet. Never evaluate a generated command or source text.
        set -- ${answer%.}
        total=$1 exports=$2
        shift 2
        [ "$total" -gt 0 ] && [ "$#" -eq "$((total*3))" ] || fail 'invalid example inventory'
        outcomes=
        while [ "$#" -gt 0 ]; do
            sample=$1 revision=$3
            case $2 in 1) entry=main ;; 3) entry=example ;; *) fail 'invalid example entry' ;; esac
            shift 3
            path=$home/$sample
            [ -f "$path" ] && [ ! -L "$path" ] || fail "invalid example $sample"
            verdict=0
            result=$(
                {
                    printf '\000X\000'
                    code=0
                    "$bin/c100-ir" --test-case --eval-project "$entry" --example "$revision" \
                        < "$path" 3< "$home" 4< "$home" 2>&1 || code=$?
                    printf '\000%s\000' "$code"
                } | "$bin/c100-plan" --interpret
            ) || verdict=$?
            case $verdict in
                0) printf 'PASS %s\n' "$sample" ;;
                1) printf 'FAIL %s %s\n' "$sample" "$result" >&2 ;;
                *) fail "invalid example or execution limits exceeded for $sample ($result)" ;;
            esac
            outcomes=$outcomes$verdict
        done
        printf '\000Y%s %s %s\000' "$total" "$exports" "$outcomes" | "$bin/c100-plan" --interpret
        exit 0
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
# The planner allows one evidence path for each project or watch session.
# Capture the original words before changing the tool or action arguments.
live_guard() {
    read -r guard namearg certarg <<EOF
$options
EOF
    [ "$guard" = 47 ] || fail 'invalid live requirement'
    pick "$namearg" "$@"; selector=$selected
    pick "$certarg" "$@"; evidence=$selected
}
# Append the selected argv words without re-tokenizing names as shell
# text. Original positions remain valid until every path is resolved.
case $actions in
    '150 '*)
        actions=${actions#150 }
        while [ "${actions%% *}" != 0 ]; do
            pick "${actions%% *}" "$@"
            set -- "$@" "$selected"
            actions=${actions#* }
        done
        actions=${actions#0 } ;;
esac
declarations=
case $actions in
    '268 '*)
        read -r prefix headerarg actions <<EOF
$actions
EOF
        pick "$headerarg" "$@"; declarations=$selected
        [ -f "$declarations" ] && [ ! -L "$declarations" ] || fail 'invalid C declarations' ;;
esac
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
project=
pins=
entries=
proof_task=
lock_task=
# An explicit project profile selects the lock writer and lowering pass.
# The receipt and inventory checks are shared with ordinary applications.
lock_writer=--lock-project
project_lowering=
core_receipt=
case $actions in
    '272 66 68 237'|'272 68 237'|'272 61 '*)
        actions=${actions#272 }
        core_receipt=U
        project_lowering=--transform-project-locked ;;
    '273 66 68 237'|'273 68 237'|'273 61 '*)
        actions=${actions#273 }
        core_receipt=W
        lock_writer=--transform-aarch64-lock-project
        project_lowering=--transform-aarch64-project-locked ;;
    '130 66 68 237'|'130 68 237'|'130 61 '*|'130 15 '*)
        actions=${actions#130 }
        lock_writer=--c-imports-lock
        project_lowering=--c-imports-project-locked ;;
    '36 66 68 237'|'36 68 237'|'36 61 '*)
        actions=${actions#36 }
        lock_writer=--linux-loopback-lock
        project_lowering=--linux-loopback-project-locked ;;
    '44 66 68 237'|'44 68 237'|'44 61 '*)
        actions=${actions#44 }
        lock_writer=--linux-loopback-tls-lock
        project_lowering=--linux-loopback-tls-project-locked ;;
esac
case $actions in
    '66 68 237 '*|'68 237 '*)
        pick "${actions##* }" "$@"
        lock_task=$selected
        actions=${actions% *} ;;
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
            if [ "$actions" != "$proof_options" ]; then
                pick "${actions%% *}" "$@"
                proof_task=$selected
            fi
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

    132|133|134|238|278)
        source=$bin/../tests/manifest.json
        resolve_source "$@" ;;
    234) actions=70; source=$3; resolve_source "$@" ;;
    111|112|113|239|279) source=$3; resolve_source "$@" ;;
    210|'210 '*|135|136|137|'135 '*|'136 '*|'137 '*|119|120|121|'119 '*|'120 '*|'121 '*)
        read -r op options <<EOF
$actions
EOF
        case $op in
            210|135|136|137)
                watch_input "$2"
                entry=$leaf
                base=$path
                root=$base
                prefix=2
                if [ "$dirarg" != 0 ]; then
                    pick "$dirarg" "$@"
                    directory "$selected"
                    root=$path
                    prefix=$((prefix+2))
                fi ;;
            *)
                directory "$3"
                root=$path
                prefix=3 ;;
        esac
        if [ "$pinarg" != 0 ]; then
            pick "$pinarg" "$@"
            case $op in
                210|135|136|137) watch_input "$selected"; pin=$leaf ;;
                *) directory "$selected" ;;
            esac
            pins=$path
            prefix=$((prefix+2))
        fi
        if [ -n "$growth" ]; then prefix=$((prefix+1)); fi
        # Resolve paths while their original argv positions are available.
        backend=
        watch_task=
        case $options in
            '23 '*)
                read -r start taskarg inputmode inputarg options <<EOF
$options
EOF
                pick "$taskarg" "$@"; watch_task=$selected
                prefix=$((prefix+2)) ;;
            '59 '*)
                read -r start llcarg options <<EOF
$options
EOF
                pick "$llcarg" "$@"; backend=$selected
                pick "$((llcarg+1))" "$@"; linker=$selected
                prefix=$((prefix+3)) ;;
        esac
        if [ -n "$options" ]; then
            live_guard "$@"
            prefix=$((prefix+3))
        fi
        shift "$prefix"
        case $op in
            119|135) set -- status ;;
            120|136) shift; set -- call "$@" ;;
            121|137) shift; set -- step "$@" ;;
        esac
        if [ -n "$options" ]; then set -- --require-cert "$selector" "$evidence" "$@"; fi
        if [ -n "$backend" ]; then set -- --native "$backend" "$linker" "$@"; fi
        if [ -n "$watch_task" ]; then set -- --async "$watch_task" "$@"; fi
        case $op in
            210)
                if [ "$pinarg" != 0 ]; then
                    exec "$bin/c100-ir" ${growth:+"$growth"} --live-file-locked "$entry" "$pin" "$@" \
                        3< "$root" 4< "$bin/.." 5< "$pins" 6< "$base"
                fi
                exec "$bin/c100-ir" ${growth:+"$growth"} --live-file "$entry" "$@" \
                    3< "$root" 4< "$bin/.." 6< "$base" ;;
            135|136|137)
                if [ "$pinarg" != 0 ]; then
                    exec "$bin/c100-ir" ${growth:+"$growth"} --watch-file-locked "$entry" "$pin" "$@" \
                        < /dev/null 3< "$root" 4< "$bin/.." 5< "$pins" 6< "$base"
                fi
                exec "$bin/c100-ir" ${growth:+"$growth"} --watch-file "$entry" "$@" \
                    < /dev/null 3< "$root" 4< "$bin/.." 6< "$base" ;;
        esac
        if [ "$pinarg" != 0 ]; then
            exec "$bin/c100-ir" ${growth:+"$growth"} --watch-project-locked "$@" < /dev/null 3< "$root" 4< "$bin/.." 5< "$pins"
        fi
        exec "$bin/c100-ir" ${growth:+"$growth"} --watch-project "$@" < /dev/null 3< "$root" 4< "$bin/.." ;;
    '52 '*|'55 '*|'172 '*|'173 '*)
        case ${actions%% *} in
            52|55)
                source=$2
                resolve_source "$@"
                name=$4
                option=--serve
                if [ "${actions%% *}" = 55 ]; then option=--serve-watch; fi ;;
            *)
                directory "$3"
                root=$path
                name=$5
                option=--serve-project
                if [ "${actions%% *}" = 173 ]; then option=--serve-project-watch; fi ;;
        esac
        if [ "$pinarg" != 0 ]; then
            pick "$pinarg" "$@"
            directory "$selected"
            pins=$path
            option=$option-locked
        fi
        read -r op backend options <<EOF
$actions
EOF
        session_task=
        case $options in
            '23 '*)
                read -r start taskarg inputmode inputarg options <<EOF
$options
EOF
                pick "$taskarg" "$@"; session_task=$selected ;;
        esac
        if [ -n "$options" ]; then live_guard "$@"; fi
        if [ -n "$session_task" ]; then
            set -- --async "$session_task"
        elif [ "$backend" = 0 ]; then
            set --
        else
            pick "$backend" "$@"; llc=$selected
            pick "$((backend+1))" "$@"
            set -- "$llc" "$selected"
        fi
        if [ -n "$options" ]; then set -- "$@" --require-cert "$selector" "$evidence"; fi
        case $op in
            52|55) exec "$bin/c100-ir" ${growth:+"$growth"} "$option" "$name" "$source" "$@" ;;
        esac
        if [ "$pinarg" != 0 ]; then
            exec "$bin/c100-ir" ${growth:+"$growth"} "$option" "$name" "$@" < /dev/null 3< "$root" 4< "$bin/.." 5< "$pins"
        fi
        exec "$bin/c100-ir" ${growth:+"$growth"} "$option" "$name" "$@" < /dev/null 3< "$root" 4< "$bin/.." ;;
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
        # Optional task arguments can be zero. Only the last zero
        # separates actions from the nonzero file argument indices.
        entries=${actions##* 0 }
        actions=${actions% 0 *}
        [ -n "$entries" ] || fail 'empty test plan' ;;
    '80 '*|'86 '*|'87 '*) source= ;;
    *) source=$2; resolve_source "$@" ;;
esac
# The C100 planner validates the task and provider flags and chooses which argument
# belongs to compilation and which belongs only to program execution.
task=
script=
runtime_arg=
grant=
tls_ca=
case $actions in
    '45 '*)
        read -r prefix caarg chainarg keyarg actions <<EOF
$actions
EOF
        pick "$caarg" "$@"; tls_ca=$selected
        pick "$chainarg" "$@"; tls_chain=$selected
        pick "$keyarg" "$@"; tls_key=$selected
        for credential in "$tls_ca" "$tls_chain" "$tls_key"; do
            [ -f "$credential" ] && [ -r "$credential" ] || fail 'expected a readable TLS file'
        done ;;
    '37 '*)
        read -r prefix inputarg actions <<EOF
$actions
EOF
        pick "$inputarg" "$@"
        grant=$selected ;;
    '23 '*)
        read -r prefix entryarg inputmode inputarg actions <<EOF
$actions
EOF
        pick "$entryarg" "$@"
        task=$selected
        if [ "$inputarg" != 0 ]; then
            pick "$inputarg" "$@"
            if [ "$inputmode" = 13 ]; then script=$selected; else runtime_arg=$selected; fi
        fi ;;
esac
adapter=
foreign_source=
case $actions in
    '127 '*)
        read -r prefix objectarg adapterarg actions <<EOF
$actions
EOF
        if [ "$objectarg" != 0 ]; then
            pick "$objectarg" "$@"; adapter=$selected
            [ -f "$adapter" ] && [ ! -L "$adapter" ] || fail 'invalid adapter object'
        fi
        if [ "$adapterarg" != 0 ]; then
            pick "$adapterarg" "$@"
            case $selected in /*) foreign_source=$selected ;; *) foreign_source=./$selected ;; esac
            [ -f "$foreign_source" ] && [ ! -L "$foreign_source" ] || fail 'invalid adapter source'
        fi ;;
esac
strict_certificate=
case $actions in
    '236 '*) strict_certificate=1; actions=${actions#236 } ;;
esac
native_cache=
cache_result=
cache_path=
case $actions in
    '182 '*)
        read -r prefix cachearg actions <<EOF
$actions
EOF
        pick "$cachearg" "$@"; cache_path=$selected; native_cache=1 ;;
    '72 '*)
        read -r prefix cachearg actions <<EOF
$actions
EOF
        pick "$cachearg" "$@"; cache_path=$selected ;;
esac
proof_target=
case $actions in
    '39 '*)
        read -r prefix namearg actions <<EOF
$actions
EOF
        pick "$namearg" "$@"; proof_target=$selected
        actions="39 $actions" ;;
    40|'40 '*)
        if [ "$project" = 61 ]; then
            read -r prefix namearg certarg <<EOF
$actions
EOF
            pick "$namearg" "$@"; proof_target=$selected
            pick "$certarg" "$@"; certificate=$selected
            actions=40
        else
            proof_target=$3
            certificate=$4
        fi
        [ -f "$certificate" ] && [ ! -L "$certificate" ] || fail 'invalid certificate file' ;;
esac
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
entry_publication() {
    [ ! -L "$out" ] || return 2
    if [ -n "$entry_pin" ]; then printf 1; else printf 0; fi
    if [ -e "$out" ]; then printf 1; else printf 0; fi
    LC_ALL=C stat -Lc '%d %i %f' -- "$entry_parent" "$parent" || return 2
    LC_ALL=C stat -c '%d %i %f' -- "$root" || return 2
    if [ -n "$pins" ]; then LC_ALL=C stat -c '%d %i %f' -- "$pins" || return 2; fi
    LC_ALL=C stat -Lc '%d %i %f %h %s %.9Y %.9Z' -- "$bin/c100" "$bin/c100-plan" "$bin/c100-ir" || return 2
    if [ "$entry_begin" = C ]; then
        LC_ALL=C stat -c '%d %i %f %h %s %.9Y %.9Z' -- "$entry_source" || return 2
        if [ -n "$entry_pin" ]; then
            LC_ALL=C stat -c '%d %i %f %h %s %.9Y %.9Z' -- "$entry_pin" || return 2
        fi
    fi
    if [ -e "$out" ]; then LC_ALL=C stat -c '%d %i %f %h %s %.9Y %.9Z' -- "$out" || return 2; fi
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
        compile --check-json 1 entry . . 2>&1 &&
        LC_ALL=C stat --format '%d %i %f %h %s %.9Y %.9Z' -- "$pin"
}
publication_decision() {
    disposition=$({
        printf '\000Z%s%s\000' "$entry_end" "$entry_before" || exit 2
        if [ "$entry_end" = L ]; then file_lock_receipt || exit 2; fi
        entry_publication "$entry_end"
    } |
        "$bin/c100-plan" --interpret) || fail 'project destination or compiler changed'
    case $disposition in N|R) ;; *) fail 'invalid publication decision' ;; esac
}
# A benchmark can end with argv index 11, the same number as the
# publish action. Match the command as well as its action suffix.
entry_begin=
entry_pin=$pins
case "$project/$1/$actions" in
    '/lock/3 11') entry_begin=C; entry_end=L; entry_source=$source; entry_pin= ;;
    '61/build/'*' 11') entry_begin=B; entry_end=F ;;
    '61/prove/39 11'|'61/prove/39 11 41') entry_begin=B; entry_end=E ;;
    '/prove/39 11'|'/prove/39 11 41')
        entry_begin=C; entry_end=D; entry_source=$source; entry_pin=$pin ;;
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
    # Lock creation, proof replay and publication checks use the graph
    # independently of the task selected for lowering or interpretation.
    case $1 in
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
    (graph_pass --format-project && graph_pass --format-project && printf '\002') |
        "$bin/c100-ir" --format-project J |
        "$bin/c100-fmt" --format-project C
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
    current=$(directory_names "$base" | "$bin/c100-plan" --interpret) || exit 2
    [ "$current" = "$names" ] || exit 2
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
        ${proof_task:+"$proof_task"} || {
        if [ "$?" = 1 ]; then printf '\003'; fi
        exit 2
    }
}
joined_proof() {
    (entry_proof_pass && entry_proof_pass && printf '\002') | "$bin/c100-ir" --prove-entry J ||
        { [ "$?" = 1 ] && exit 1; fail 'incomplete entry proof'; }
}
# Status 3 is a checked first-pass diagnostic. Never expose a partial
# first report when a second pass fails. The join enforces both rules.
text_proof() {
    status=0
    summary=$( (entry_proof_pass && entry_proof_pass && printf '\002') | "$bin/c100-ir" --prove-entry T) || status=$?
    case $status in
        0|1) printf '%s\n' "$summary"; exit "$status" ;;
        3) printf '%s\n' "$summary" >&2; exit 1 ;;
        *) fail 'incomplete text proof' ;;
    esac
}
case $actions in
    157)
        case ${proof_task:+task}$proof_options in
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
    231|232|233)
        if [ "$source" -ef "$bin/../std/${source##*/}" ]; then
            case $actions in 231) proof_options=H ;; 232) proof_options=I ;; 233) proof_options=J ;; esac
        else
            case $actions in 231) proof_options=L ;; 232) proof_options=M ;; 233) proof_options=N ;; esac
        fi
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
            status=0
            if [ -n "$pins" ]; then
                reason=$("$bin/c100-ir" --mcp-locked "$@" </dev/null 3<"$root" 4<"$bin/.." 5<"$pins" 2>&1 >&6 6>&-) || status=$?
            else
                reason=$("$bin/c100-ir" --mcp-main "$@" </dev/null 3<"$root" 4<"$bin/.." 2>&1 >&6 6>&-) || status=$?
            fi
            if [ "$status" = 1 ]; then
                printf '\000I%s\000' "$reason" | "$bin/c100-plan" --interpret >&2 || fail 'invalid binding diagnostic'
                exit 1
            fi
            [ "$status" = 0 ] && [ -z "$reason" ] || fail 'project index failed'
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
        report=$(format_report) || { [ "$?" = 1 ] && exit 1; fail 'invalid or incomplete project format check'; }
        # The formatter only returns printable relative paths and a
        # checked count. These names are display data, never file inputs.
        seen=0
        files=
        while IFS= read -r line; do
            [ -z "$files" ] || fail 'surplus formatter output'
            case $line in
                =*)
                    counts=${line#=}
                    files=${counts%% *}
                    failures=${counts#* }
                    case $files in ''|*[!0-9]*) fail 'invalid formatter count' ;; esac
                    [ "$failures" = "$seen" ] && [ "$files" -ge "$seen" ] &&
                        [ "$files" -gt 0 ] || fail 'inconsistent formatter counts' ;;
                *)
                    printf 'c100 fmt: would reformat %s/%s\n' "${root%/}" "$line" >&2
                    seen=$((seen+1)) ;;
            esac
        done <<EOF
$report
EOF
        [ -n "$files" ] || fail 'missing formatter counts'
        # Diagnostics can block on the consumer. Before publishing a
        # summary, check the inventory, locks and formatting results
        # again if any paths were printed.
        if [ "$seen" -gt 0 ]; then
            current_report=$(format_report) || fail 'project changed during format check'
            [ "$current_report" = "$report" ] || fail 'format report changed'
        fi
        file_word=files
        failure_word=failures
        if [ "$files" = 1 ]; then file_word=file; fi
        if [ "$failures" = 1 ]; then failure_word=failure; fi
        printf 'Checked %s project %s, %s formatting %s\n' "$files" "$file_word" "$failures" "$failure_word"
        if [ "$failures" != 0 ]; then exit 1; fi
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
# Keep the raw reports on an anonymous pipe. fd 6 belongs to the
# evidence file. Only diagnostics pass through shell variables.
file_replay() {
    locked=0
    if [ -n "$pin" ]; then locked=1; fi
    {
        printf '\000h%s\000' "$proof_target" || exit 2
        checked=0
        compile --check-json "$locked" "$source" "$root" "$bin/.." 2>&1 || checked=$?
        printf '\000%s\000' "$checked" || exit 2
        exec 8>&1
        for pass in 1 2; do
            [ -f "$certificate" ] && [ ! -L "$certificate" ] || exit 2
            result=0
            reason=$(replay "$proof_target" "$certificate" 2>&1 >&8 8>&-) || result=$?
            diagnostic=0
            if [ -n "$reason" ]; then printf '%s\n' "$reason" >&2 || exit 2; diagnostic=1; fi
            printf '\000%s%s\000' "$result" "$diagnostic" || exit 2
            if [ "$result" != 0 ] || [ "$diagnostic" != 0 ] || [ "$checked" != 0 ]; then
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
        K) wc -c < "$2" ;;
        R) stat -c %h:%s -- "$2" ;;
        W) stat -c %s -- "$2" ;;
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
build_request() {
    printf '%s%s\n' "$1" "$key_size" > "$work/request"
    shift
    cat "$work/key" "$@" >> "$work/request" || fail 'cannot stage native input'
}
# Reopen the supplied path one component at a time, independently of
# the descriptor locked by this build. Only the C100 planner validates
# both directory identities and the original slot state.
cache_slot_facts() (
    case $cache_path in */*) container=${cache_path%/*}; container=${container:-/} ;; *) container=. ;; esac
    open_parent "$container"
    current=/proc/self/fd/6/${cache_path##*/}
    exists=0
    if [ -e "$slot" ] || [ -L "$slot" ]; then exists=1; fi
    printf '%s%s\n%s\n' "$exists" "$number" "$owner" || exit 2
    LC_ALL=C stat -c '%u %d %i %f' -- "$current" || exit 2
    LC_ALL=C stat -Lc '%u %d %i %f' -- "$cache" || exit 2
    if [ "$exists" = 1 ]; then
        LC_ALL=C stat -c '%u %d %i %f %h %s %.9Y %.9Z' -- "$slot" || exit 2
    fi
    printf +
)
# Verify the staged bytes against the selected key and executable, even
# after the executable rename. An unsuccessful producer omits the '+'.
build_decision() {
    {
        case $cache_result in
            hit) printf UH || exit 2 ;;
            miss) printf UM || exit 2 ;;
            *) exit 2 ;;
        esac
        printf '%s\000' "$slot_before" && cache_slot_facts || exit 2
        printf '%s\n' "$key_size" && cat "$work/key" || exit 2
        [ -f "$candidate" ] && [ ! -L "$candidate" ] && [ -f "$1" ] && [ ! -L "$1" ] || exit 2
        dd if="$candidate" iflag=nofollow,nonblock,fullblock bs=1536011 count=1 status=none || exit 2
        printf '\000' || exit 2
        dd if="$1" iflag=nofollow,nonblock,fullblock bs=512001 count=1 status=none || exit 2
        [ -f "$candidate" ] && [ ! -L "$candidate" ] &&
            admission=$(cache_admit P "$candidate") && [ "$admission" = P ] || exit 2
        printf +
    } | "$bin/c100-plan" --compiler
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
    cat "$work/identity" "$work/module.ll" > "$work/key" || fail 'cannot read build inputs'
    admission=$(cache_admit K "$work/key") || fail 'invalid native cache key'
    case $admission in
        B) cache_result=bypass; return 0 ;;
        K?*) key_size=${admission#K} ;;
        *) fail 'missing cache key plan' ;;
    esac
    build_request K
    number=$("$bin/c100-plan" --compiler < "$work/request") || fail 'invalid native cache key'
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
    build_request R "$candidate"
    if "$bin/c100-plan" --compiler < "$work/request" > "$work/product"; then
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
        admission=$(cache_admit W "$work/product") || fail 'cannot inspect executable'
        case $admission in
            B) cache_result=bypass ;;
            W) cache_staging
               build_request W "$work/product"
               candidate=$staging/record
               "$bin/c100-plan" --compiler < "$work/request" > "$candidate" ||
                   fail 'invalid native executable' ;;
            *) fail 'missing cache publication plan' ;;
        esac
    fi
    verified=$({ printf IF && cat "$work/identity" && build_facts; } | "$bin/c100-plan" --compiler) ||
        fail 'build tools changed'
    [ "$verified" = ok ] || fail 'missing native cache verification'
    if [ "$project" != 61 ]; then
        [ -f "$cache_source" ] && [ ! -L "$cache_source" ] &&
            cmp -s -- "$cache_source" "$source" || fail 'source changed'
        if [ -n "$cache_pin" ]; then
            [ -f "$cache_pin" ] && [ ! -L "$cache_pin" ] &&
                cmp -s -- "$cache_pin" "$pin" || fail 'lock changed'
        fi
        compile --check-project-locked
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
cache_read() {
    slot=$cache/c100-proof-$1
    [ ! -L "$slot" ] || fail 'symlink proof slot'
    if [ ! -e "$slot" ]; then : > "$2"; return; fi
    [ -f "$slot" ] && admission=$(cache_admit P "$slot") && [ "$admission" = P ] ||
        fail 'invalid proof slot'
    for input in "$cache_source" "$cache_pin" "$out"; do
        if [ -n "$input" ] && [ "$slot" -ef "$input" ]; then fail 'proof slot aliases an input or output'; fi
    done
    dd if="$slot" of="$2" iflag=nofollow,nonblock,fullblock bs=8193 count=1 status=none ||
        fail 'cannot read proof slot'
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
        record=$work/record.$lemmas
        cache_read "$number" "$record"
        { printf P && cache_slot_facts && cat "$record" && printf +; } |
            "$bin/c100-plan" --compiler > "$work/before.$lemmas" || fail 'unsafe proof slot'
        [ -s "$work/before.$lemmas" ] || fail 'missing proof slot snapshot'
        wc -c < "$record" >> "$work/lookup"
        cat "$record" >> "$work/lookup"
    done
}
# Keep raw observations until C100 has validated the whole transaction.
# A partial split must never publish an earlier row.
cache_event() {
    printf '%s' "$1" >> "$work/events"
    date +%s%N >> "$work/events" || fail 'cannot read proof clock'
}
cache_stage() {
    index=0
    for number in $slots; do
        index=$((index+1))
        { printf S; cat "$work/goals"; printf '%s\n' "$index"; cat "$work/product"; } > "$work/split"
        "$bin/c100-plan" --compiler < "$work/split" > "$staging/$index" || fail 'cannot split checked evidence'
    done
}
cache_transaction() {
    printf T
    cat "$work/goals"
    printf '%s\000' "$proof_target"
    cat "$work/report"
    printf '\000'
    cat "$work/events" "$work/product"
    printf '\000'
    index=0
    for number in $slots; do
        index=$((index+1))
        printf '%s' "$number"
        wc -c < "$work/record.$index"
        cat "$work/record.$index"
        if [ "$fresh" = 1 ]; then
            wc -c < "$staging/$index"
            cat "$staging/$index"
        fi
    done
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
        cache_read "$number" "$work/latest"
        cat "$work/before.$index" && cache_slot_facts &&
            wc -c < "$work/latest" && cat "$work/latest" || exit 2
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
    index=0
    for number in $slots; do
        index=$((index+1))
        slot=$cache/c100-proof-$number
        case $updates in
            N*) mv -Tn -- "$staging/$index" "$slot" || fail 'cannot create checked lemma' ;;
            R*) mv -T -- "$staging/$index" "$slot" || fail 'cannot replace checked lemma' ;;
        esac
        updates=${updates#?}
    done
}
cache_issue() {
    cache_source=$proof_source
    cache_pin=$proof_pin
    cache_event S
    cache_inputs
    fresh=1
    if "$bin/c100-plan" --compiler < "$work/lookup" > "$work/product"; then
        cache_event A
        checked_product=$work/reused
        guard_copy "$work/product" "$checked_product"
        if replay "$proof_target" "$checked_product" > "$work/report" 2> "$work/rejected"; then
            cache_event H
            [ ! -s "$work/rejected" ] || fail 'unexpected replay diagnostics'
            fresh=0
        else
            status=$?
            if [ "$status" != 1 ]; then cat "$work/rejected" >&2; exit "$status"; fi
            cache_event R
        fi
    else
        [ "$?" = 3 ] || fail 'invalid cache lookup'
    fi
    if [ "$fresh" = 1 ]; then
        cache_event D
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
        printf '\000K%s\n\000' "$names" || exit 2
        if [ "$actions" = 69 ]; then
            directory_names "$base" | "$bin/c100-plan" --interpret || exit 2
        else
            printf '%s\n' "$names" || exit 2
        fi
        printf '\000' && directory_names "$pins"
    } | "$bin/c100-plan" --interpret) || fail 'project or lock inventory changed'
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
                compile --check-json Y "$source" "$root" "$bin/.." "$lock_task" || exit 2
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
# Match a reviewed ABI to the exact locked translation. Never include
# the reviewed file in C source or use it as a linker input.
snapshot_declarations() {
    [ -n "$declarations" ] || return 0
    bytes=$(wc -c < "$declarations") || fail 'cannot inspect C declarations'
    [ "$bytes" -gt 0 ] && [ "$bytes" -le 8388608 ] || fail 'invalid C declarations size'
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
    bytes=$(wc -c < "$src") || fail 'cannot inspect API input'
    [ "$bytes" -le 4194304 ] || fail 'API input exceeds 4 MiB'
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
api_validate() {
    open_parent "$api_root"
    [ /proc/self/fd/6 -ef "$root" ] || fail 'API root changed'
    api_file "$api_source"
    cmp -- "$source" "$src" > /dev/null || fail 'API entry changed'
    if [ -n "$api_pin" ]; then
        api_file "$api_pin"
        cmp -- "$pin" "$src" > /dev/null || fail 'API lock changed'
    fi
    exec 6<&-
    compile --check-project-locked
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
    while IFS="$tab" read -r want name; do
        [ -f "$cases/$name" ] && [ ! -L "$cases/$name" ] &&
            cmp -s -- "$cases/$name" "$work/cases/$name" || fail "fixture changed: $name"
    done < "$work/list"
}
manifest_input() {
    printf '\000%s%s %s\n' "$1" "$actions" "$manifest_bytes"
    cat "$work/manifest"
    printf '\000'
    cat "$work/names"
}
# Send one observation, retaining its mode and any unexpected stream
# bytes. The boundary precedes the worker even if it omits its result.
case_result() {
    printf '\000O%s%s %s\000!%s %s %s\n' "$1" "$2" "$name" "$want" "$status" "$bytes" > "$work/frame"
    cat "$work/stdout" >> "$work/frame"
    printf '\000' >> "$work/frame"
    cat "$work/stderr" >> "$work/frame"
    printf '\000' >> "$work/frame"
    printf '\001' >> "$work/results"
    "$bin/c100-plan" --symbols < "$work/frame" || fail "tool failure testing $name"
}
case_native() {
    lower "$1"
    perform_link
    status=0
    "$work/product" < /dev/null > "$work/stdout" 2> "$work/stderr" || status=$?
    case_result "$2" 0 >> "$work/results"
    rm -f "$work/product" "$work/module.o"
}
# Retain the interpreter receipt separately so the planner can bind
# the native decision to the same fixture before calling the backend.
case_translation() {
    module=0
    diagnostics=0
    if [ -s "$work/module.ll" ]; then module=1; fi
    if [ -s "$work/stderr" ]; then diagnostics=1; fi
    printf '\000A%s %s %s%s %s %s %s\000\001' "$actions" "$status" "$module" "$diagnostics" \
        "$want" "$bytes" "$name" > "$work/frame"
    cat "$work/observation" >> "$work/frame"
    "$bin/c100-plan" --symbols < "$work/frame" > "$work/dispatch" || fail "invalid translation for $name"
    IFS= read -r next < "$work/dispatch" || fail 'incomplete native test plan'
    # Accept only a complete plan matching the original suite action.
    dispatch_bytes=$(wc -c < "$work/dispatch")
    case $actions:$next:$dispatch_bytes in
        *:C:2)
            extra=$(wc -c < "$work/module.ll")
            : > "$work/stdout"
            case_result C "$extra" >> "$work/results" ;;
        112:8:2|133:8:2) case_native -O=0 N ;;
        113:9:2|134:9:2) case_native -O=2 N ;;
        278:89:3|279:89:3)
            case_native -O=0 8
            case_native -O=2 9 ;;
        *) fail 'invalid native test action' ;;
    esac
}
manifest_suite() {
    scratch
    [ -f "$source" ] && [ ! -L "$source" ] || fail 'expected a regular manifest'
    directory "$root/cases"
    cases=$path
    exec 7< "$root" 8< "$cases"
    manifest_bytes=$(wc -c < "$source")
    [ "$manifest_bytes" -le 1048576 ] || fail 'oversized manifest'
    cp -P -- "$source" "$work/manifest" || fail 'cannot snapshot manifest'
    [ -f "$work/manifest" ] && [ ! -L "$work/manifest" ] || fail 'invalid manifest snapshot'
    (directory_names "$cases") > "$work/names"
    manifest_input M > "$work/frame"
    "$bin/c100-plan" --symbols < "$work/frame" > "$work/list" || fail 'invalid manifest or case inventory'
    [ -s "$work/list" ] || fail 'missing test plan'
    mkdir "$work/cases"
    : > "$work/results"
    tab=$(printf '\t')
    while IFS="$tab" read -r want name; do
        input=$cases/$name
        local_case=$work/cases/$name
        [ -f "$input" ] && [ ! -L "$input" ] || fail "invalid fixture $name"
        length=$(wc -c < "$input") || fail "cannot inspect fixture $name"
        [ "$length" -le 4194304 ] || fail "oversized fixture $name"
        cp -P -- "$input" "$local_case" || fail 'cannot snapshot fixture'
        [ -f "$local_case" ] && [ ! -L "$local_case" ] || fail 'invalid snapshot'
        "$bin/c100-plan" --format-map < "$local_case" || fail "invalid source bytes in $name"
        case $actions in 238|239) printf '\001%s\000' "$name" >> "$work/results" ;; esac
    done < "$work/list"
    manifest_current
    while IFS="$tab" read -r want name; do
        case $actions in 238|239) break ;; esac
        local_case=$work/cases/$name
        bytes=$(wc -c < "$local_case")
        status=0
        "$bin/c100-ir" --test-interpret < "$local_case" > "$work/stdout" 2> "$work/stderr" || status=$?
        case $actions in 111|132) case_result I 0 >> "$work/results"; continue ;; esac
        case_result I 0 > "$work/observation"
        cat "$work/observation" >> "$work/results"
        status=0
        "$bin/c100-ir" --test-print-result < "$local_case" > "$work/module.ll" 2> "$work/stderr" || status=$?
        case_translation
    done < "$work/list"
    manifest_current
    manifest_input Q > "$work/frame"
    cat "$work/results" >> "$work/frame"
    printf '\002' >> "$work/frame"
    status=0
    "$bin/c100-plan" --symbols < "$work/frame" > "$work/report" || status=$?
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
case $actions in 111|112|113|132|133|134|238|239|278|279) manifest_suite ;; esac


# The planner records argv positions, never shell words. Keep all
# comparisons ahead of publication, cache insertion and execution.
validate_guards() {
    case ${guard_actions-} in '47 '*) ;; *) return 0 ;; esac
    if [ "$1" = run ] || [ "$1" = check ] || { [ "$project" != 61 ] && [ -z "$native_cache" ]; }; then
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
check_proof_entry() {
    check_kind=1
    if [ "$project" = 61 ]; then check_kind=3; fi
    status=0
    if [ -n "$task" ]; then
        compile --check-json Y "$proof_source" "$root" "$bin/.." "$task" > "$work/check" || status=$?
    else
        compile --check-json "$check_kind" "$proof_source" "$root" "$bin/.." > "$work/check" || status=$?
    fi
    if [ "$status" != 0 ]; then
        if [ -n "$1" ]; then cat "$work/check"; else cat "$work/check" >&2; fi
        exit "$status"
    fi
    # The lock verifier already requires the exact successful check
    # schema, revision, line ending and EOF. Finish this before replay.
    receipt=$({
        printf '\000V1\000\001' && cat "$work/check" && printf '\000'
    } | "$bin/c100-plan" --interpret) || fail 'invalid check report'
    [ -n "$receipt" ] || fail 'missing check report'
}
guard_receipt() {
    accepted=$({
        printf '\000H%s\000' "$1" && cat "${2:-$work/guard-report}" && printf '\000'
    } | "$bin/c100-plan" --interpret) || fail 'invalid proof report'
    [ "$accepted" = ok ] || fail 'missing proof report'
}
guarded_check_json() {
    proof_source=$source
    proof_snapshot diagnostics
    check_proof_entry diagnostics
    guard_actions=$actions
    # Keep the complete ordered request separate from worker results.
    # Include the selectors even when an earlier replay fails.
    printf '\000U' > "$work/requests"
    cat "$work/check" >> "$work/requests"
    printf '\000' >> "$work/requests"
    : > "$work/results"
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
            replay "$fn" "$proof" > "$work/report" 2> "$work/replay.err" || status=$?
            case $status in
                0)
                    [ ! -s "$work/replay.err" ] || fail 'unexpected replay diagnostics'
                    printf '0' >> "$work/results"
                    cat "$work/report" >> "$work/results"
                    printf '\000' >> "$work/results"
                    continue ;;
                1) kind=A ;;
                *) fail 'certificate replay failed' ;;
            esac
        else
            kind=C
        fi
        status=0
        compile --check-json "$kind" "$proof_source" "$root" "$bin/.." "${fn%%@*}" > "$work/diagnostic" || status=$?
        [ "$status" = 1 ] || [ "$status" = 2 ] || fail 'missing rejection'
        if [ "$kind" = A ]; then
            printf '%sR\000' "$status" >> "$work/results"
            cat "$work/replay.err" >> "$work/results"
            printf '\000' >> "$work/results"
        else
            printf '%sM\000' "$status" >> "$work/results"
        fi
        cat "$work/diagnostic" >> "$work/results"
        printf '\000' >> "$work/results"
    done
    [ "$actions" = 164 ] || fail 'invalid proof request'
    {
        cat "$work/requests" && printf '\000' && cat "$work/results" && printf '\000'
    } | "$bin/c100-plan" --interpret > "$work/summary" || fail 'invalid guarded check report'
    [ -s "$work/summary" ] || fail 'missing guarded check report'
    if [ "$status" = 0 ]; then validate_guards "$@"; fi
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
            65)
                (
                    if [ -n "$task" ]; then printf '\000R1'; else printf '\000R0'; fi
                    status=0
                    if [ -n "$pin" ]; then compile --interpret-project-locked || status=$?
                    else compile --interpret-project || status=$?
                    fi
                    printf '\000%s\000' "$status"
                ) | "$bin/c100-plan" --interpret >&2 ;;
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
                compile --lock-project > "$work/product" 2> "$work/lock.err" || {
                    status=$?
                    cat "$work/lock.err" >&2
                    exit "$status"
                }
                [ ! -s "$work/lock.err" ] || fail 'unexpected lock diagnostics' ;;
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
                if [ -n "$project_lowering" ]; then project_current; fi
                validate_guards "$@"
                if [ -n "$tls_ca" ]; then "$work/product" --tls "$tls_ca" "$tls_chain" "$tls_key"
                elif [ -n "$grant" ]; then "$work/product" --input-file "$grant"
                elif [ -n "$runtime_arg" ]; then "$work/product" "$runtime_arg"
                else "$work/product"; fi ;;
            14)
                "$work/product" > "$work/result" || {
                    status=$?
                    if [ "$status" = 101 ]; then exit 101; fi
                    fail "unexpected program status $status"
                }
                check_file=$work/result
                if [ -n "$task" ]; then
                    check_file=$work/task-result
                    { printf '@' && cat "$work/result"; } > "$check_file" || fail 'cannot read task result'
                fi
                "$bin/c100-plan" --check < "$check_file" || {
                    status=$?
                    [ "$status" = 3 ] || fail 'missing or invalid test result'
                    printf 'Returned ' >&2
                    cat "$work/result" >&2
                    exit 3
                } ;;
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
            142) api_validate; api_evidence compare "$@"; recheck_declarations ;;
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
                    bytes=$(wc -c < "$adapter") || fail 'cannot inspect adapter'
                    [ "$bytes" -le 8388608 ] || fail 'adapter exceeds 8 MiB'
                    cp -P -- "$adapter" "$work/adapter.o" || fail 'cannot snapshot adapter'
                    [ -f "$work/adapter.o" ] && [ ! -L "$work/adapter.o" ] || fail 'invalid adapter snapshot'
                    "$bin/c100-plan" --archive < "$work/adapter.o" || fail 'invalid x86-64 ELF adapter or import function'
                fi
                snapshot_declarations
                if [ -n "$foreign_source" ] || [ -n "$declarations" ]; then
                    # Projects already hold one private root and lock.
                    # File adapters need the same pair for the two passes.
                    if [ "$project" != 61 ]; then
                        lock_writer=--c-imports-lock
                        proof_snapshot
                    fi
                    import_header
                fi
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
            38) exec "$bin/c100-ir" ${growth:+"$growth"} --live "$source" ;;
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
        if [ "$project" = 61 ]; then
            case $guard in
                235) pick "$namearg" "$@"; selector=$selected ;;
                47)
                    pick "$namearg" "$@"; selector=$selected
                    pick "$certarg" "$@"; evidence=$selected
                    guard_copy "$evidence" "$work/proof" ;;
                0) ;;
                *) fail 'invalid benchmark proof plan' ;;
            esac
        else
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
        (unset CDPATH; cd -P "$installation" && exec /bin/sh tools/package-ir.sh "$@") ||
            fail 'self-rebuild failed'
        if [ -n "$out" ]; then
            publish_directory "$work/installation"
            printf '%s\n' 'Verified stages 2 and 3 and tools. Published new installation.'
        else
            printf '%s\n' 'Verified stages 2 and 3, tools and installed executables.'
        fi
        exit 0 ;;
esac
# Preserve the distinction between a source rejection, a failed trial
# with a trace and a broken producer for both --save and --replay.
schedule_trial() {
    status=0
    compile "$@" > "$work/report" 2> "$work/diagnostics" || status=$?
    # Rejected source has a diagnostic and no trial. An empty producer
    # without a diagnostic must not masquerade as a source rejection.
    if [ -s "$work/diagnostics" ]; then
        cat "$work/diagnostics" >&2 || fail 'cannot write diagnostics'
        if [ "$status" = 1 ] && [ ! -s "$work/report" ]; then exit 1; fi
        fail 'unexpected schedule diagnostics'
    fi
    [ "$status" -le 1 ] || fail 'schedule producer failed'
}
# Keep the full argv in the caller for the campaign identity recheck.
schedule_run() {
    shift "$((prefix+1))"
    if [ -z "$out" ]; then
        compile "$mode" "$target" --schedule "$@"
        exit 0
    fi
    # The planner admitted --save only at the end. Preserve the
    # original word boundaries while dropping that final pair.
    last=$(($#-2))
    shift_count=$#
    for word do
        if [ "$last" = 0 ]; then break; fi
        set -- "$@" "$word"
        last=$((last-1))
    done
    shift "$shift_count"
    scratch
    schedule_trial "$mode" "$target" --schedule "$@"
}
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
# The VM writes raw bytes to the planner through fd 6. Capture only
# diagnostics in a shell variable and forward them on stderr.
campaign_stream() {
    target=$1
    mode=--eval-project
    graph=0
    if [ -n "$pin" ]; then mode=--eval-project-locked; graph=1; fi
    if [ "$op" = 49 ]; then
        kind=1
        set -- "$mode" "$target" --fuzz "$runs" "$seed" "$fuel" 1
    else
        kind=2
        set -- "$mode" "$target" --all "$fuel"
    fi
    {
        printf '\000f%s%s\000%s\000%s\000%s\000' "$kind" "$target" "$runs" "$seed" "$fuel" || exit 2
        checked=0
        compile --check-json "$graph" "$campaign_source" "$root" "$bin/.." || checked=$?
        printf '\000%s\000' "$checked" || exit 2
        result=0
        exec 6>&1
        reason=$(compile "$@" 2>&1 >&6 6>&-) || result=$?
        diagnostic=0
        if [ -n "$reason" ]; then printf '%s\n' "$reason" >&2 || exit 2; diagnostic=1; fi
        printf '\000%s%s\000' "$result" "$diagnostic" || exit 2
        checked=0
        compile --check-json "$graph" "$campaign_source" "$root" "$bin/.." || checked=$?
        printf '\000%s\000+' "$checked"
    } | "$bin/c100-plan" --interpret
}
# Remember the exact installed participants, entry, pin and original
# evidence and case paths. This catches a replacement even if the new
# file has identical bytes. Imported source bytes are checked by the VM
# against the private dependency lock.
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
    LC_ALL=C stat -Lc '%d %i %s %y %z' -- "$@"
}
campaign_fresh() {
    [ "$project" = 61 ] || return 0
    current=$(campaign_identity "$@") && [ "$current" = "$campaign_before" ] ||
        fail 'project campaign inputs changed'
    if [ -n "$out" ]; then
        [ ! -e "$out" ] && [ ! -L "$out" ] || fail 'case already exists'
    fi
}
campaign_source=${source:-}
campaign_pin=$pin
campaign=
case ${1:-} in
    fuzz|replay|exhaustive) campaign=1 ;;
    schedule)
        # A plain trial has no persistent artifact and needs no filesystem utilities.
        if [ -n "$out" ] || [ "${actions##* }" != 0 ]; then campaign=1; fi ;;
esac
if [ "$project" = 61 ] && [ -n "$campaign" ]; then
    campaign_actions=$actions
    campaign_before=$(campaign_identity "$@") || fail 'invalid project campaign input'
fi
if [ -n "$native_cache" ]; then
    cache_source=$source
    cache_pin=$pin
fi
case $actions in
    96|97|'96 '*|'97 '*|'114 '*|'115 '*)
        read -r op options <<EOF
$actions
EOF
        mode=--live-project
        case $op in
            114|115)
                read -r llcarg ldarg options <<EOF
$options
EOF
                pick "$llcarg" "$@"; backend=$selected
                pick "$ldarg" "$@"; linker=$selected
                mode=$mode-native ;;
        esac
        # Forward the path to the reload worker, which reads the evidence
        # alongside the current entry and imports in each candidate.
        if [ -n "$options" ]; then
            live_guard "$@"
            set -- --require-cert "$selector" "$evidence"
        else
            set --
        fi
        case $op in 114|115) set -- "$backend" "$linker" "$@" ;; esac
        case $op in
            97|115) exec "$bin/c100-ir" ${growth:+"$growth"} "$mode-locked" "$@" 3< "$root" 4< "$bin/.." 5< "$pins" ;;
        esac
        exec "$bin/c100-ir" ${growth:+"$growth"} "$mode" "$@" 3< "$root" 4< "$bin/.." ;;
    59) exec "$bin/c100-ir" ${growth:+"$growth"} --live-native "$source" "$4" "$5" ;;
    103) exec "$bin/c100-ir" ${growth:+"$growth"} --live-native "$source" "$4" "$5" --require-cert "$7" "$8" ;;
    104) exec "$bin/c100-ir" ${growth:+"$growth"} --live-native "$source" "$7" "$8" --require-cert "$4" "$5" ;;
    58) exec "$bin/c100-ir" --symbols < "$source" ;;
    48) exec "$bin/c100-ir" ${growth:+"$growth"} --live "$source" --require-cert "$4" "$5" ;;
    '47 '*' 164') guarded_check_json "$@" ;;
    '47 '*) proof_snapshot ;;
    '193 '*)
        if [ "$project" = 61 ] && [ -n "$campaign" ]; then proof_snapshot; fi ;;
    '49 '*|'2 49 '*|'64 50 '*)
        if [ "$project" = 61 ] || [ -n "$out" ] || [ "${actions##* }" != 0 ]; then proof_snapshot; fi ;;
    '15 '*|'39 '*) : ;;
    '35 '*|'43 '*|'128 '*|131) if [ -n "$project_lowering" ]; then proof_snapshot; fi ;;
    *) if [ -n "$native_cache" ] || { [ "$project" = 61 ] && [ -n "$out" ]; }; then proof_snapshot; fi ;;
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
    if [ "$1" = build ] || [ "$1" = run ]; then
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
        if [ "$policy" -ge 2 ]; then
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
            compile "$mode" "$target" --all 100000 "$((2+policy%2))" "$timeout" \
                "$proof_source" "$root" "$bin/.." || result=$?
            printf '\000%s\000' "$result" || exit 2
            checked=0
            if [ "$result" -le 1 ]; then
                compile --check-json "$graph" "$proof_source" "$root" "$bin/.." || checked=$?
            fi
            printf '\000%s\000+' "$checked"
        } | "$bin/c100-plan" --interpret) || status=$?
        case $status in
            0|1)
                if [ -z "$report" ]; then
                    [ "$status" = 1 ] && [ "$policy" -lt 2 ] && exit 1
                    fail 'missing finite proof'
                fi
                if [ "$policy" -ge 2 ]; then certificate_current finite; fi ;;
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
                if [ -s "$work/error" ]; then
                    cat "$work/error" >&2
                    [ ! -s "$work/report" ] && [ "$status" != 0 ] || fail 'unexpected campaign diagnostics'
                elif [ ! -s "$work/report" ] && [ "$status" -le 1 ]; then
                    fail 'missing campaign report'
                fi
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
            [ -f "$campaign_source" ] && [ ! -L "$campaign_source" ] &&
                cmp -s -- "$source" "$campaign_source" || fail 'campaign source changed'
            if [ -n "$campaign_pin" ]; then
                [ -f "$campaign_pin" ] && [ ! -L "$campaign_pin" ] &&
                    cmp -s -- "$pin" "$campaign_pin" || fail 'campaign lock changed'
            fi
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
        read -r op prefix replay <<EOF
$actions
EOF
        pick "$((prefix+1))" "$@"; target=$selected
        mode=--eval-project
        if [ -n "$pin" ]; then mode=--eval-project-locked; fi
        if [ "$replay" != 0 ]; then
            pick "$replay" "$@"; prior=$selected
            [ -f "$prior" ] && [ ! -L "$prior" ] || fail 'invalid schedule file'
            scratch
            dd if="$prior" of="$work/input" iflag=nofollow,nonblock,fullblock conv=excl bs=2000001 count=1 status=none ||
                fail 'cannot snapshot schedule'
            # Validate the exact bytes used for comparison. Only fixed
            # options, decimal numbers and lowercase hex may cross here.
            { printf 'C100-SCHEDULE-1\n'; cat "$work/input"; } > "$work/frame"
            "$bin/c100-plan" --navigation < "$work/frame" > "$work/canonical" || fail 'invalid schedule'
            { printf 'C100-SCHEDULE-1\n'; cat "$work/canonical"; } > "$work/frame"
            words=$(case_words "$work/frame") || fail 'invalid schedule'
            case $words in '--seed '*) ;; *) fail 'invalid schedule parameters' ;; esac
            schedule_trial "$mode" "$target" --trace $words
            { printf '\000P%s%s\000' "$status" "$target" && cat "$work/canonical" &&
                printf '\000' && cat "$work/report"; } > "$work/frame" || fail 'cannot stage replay'
            verdict=0
            "$bin/c100-plan" --interpret < "$work/frame" > "$work/json" || verdict=$?
            [ "$verdict" -le 1 ] && [ -s "$work/json" ] || fail 'invalid schedule replay'
            if [ "$project" = 61 ]; then
                project_current
                [ -f "$prior" ] && [ ! -L "$prior" ] &&
                    cmp -s -- "$work/input" "$prior" || fail 'schedule witness changed'
                campaign_fresh "$@"
            fi
            cat "$work/json" || fail 'cannot write replay'
            exit "$verdict"
        fi
        schedule_run "$@"
        # Validate every complete or failed trial before publication.
        { printf '\000T%s%s\000' "$status" "$target" && cat "$work/report"; } > "$work/frame" ||
            fail 'cannot stage schedule'
        "$bin/c100-plan" --interpret < "$work/frame" > "$work/witness" || fail 'invalid schedule report'
        [ -s "$work/witness" ] || fail 'missing witness'
        if [ "$project" = 61 ]; then
            project_current
            campaign_fresh "$@"
        fi
        ln -T -- "$work/witness" "$out" || fail 'cannot publish schedule'
        cat "$work/report"
        exit "$status" ;;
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
    case $guard_actions in '15 '*|31|'47 '*) perform "$@" ;; *) perform ;; esac
    exit 0
fi

# Pass worker bytes to C100 without first filtering them through a
# shell variable. The planner binds the result to this name and mode.
check_root() {
    printf '\000Q%s%s\000' "$kind" "$name" || exit 2
    code=0
    compile --check-json "$kind" "$source" "$root" "$bin/.." || code=$?
    printf '\000%s\000' "$code"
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
check_roots() {
    exec 7< "$root" 8< "$base"
    if [ -n "$pins" ]; then exec 9< "$pins"; fi
    case $actions in
        1) kind='*'; probe='(' ;;
        2) kind='+'; probe=')' ;;
        *) exit 2 ;;
    esac
    line='
'
    printf '\000C%s%s\000' "$kind" "$total" || exit 2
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
    # Resolve the graph and lock again without a second semantic pass.
    # C100 verifies each response before comparing both snapshot sets.
    check_directories
    kind=$probe
    while IFS= read -r name; do
        check_inputs
        receipt=$(check_root | "$bin/c100-plan" --interpret) || fail 'cannot refresh project snapshot'
        [ -n "$receipt" ] && printf '%s' "$receipt" || fail 'missing project snapshot'
    done <<EOF
$names
EOF
    printf '\000' || exit 2
    check_directories
    while IFS= read -r name; do
        check_inputs
    done <<EOF
$names
EOF
    directory_names "$base" | "$bin/c100-plan" --interpret || fail 'invalid final project inventory'
    printf '\000'
}
if [ "$project" = 62 ] && [ "$1" = check ]; then
    check_roots | "$bin/c100-plan" --interpret || {
        if [ "$?" = 1 ]; then exit 1; fi
        fail 'incomplete check results or changed project inputs'
    }
    exit 0
fi

# Each child owns its cleanup trap. Collect its status before continuing
# so a rejection can never run a previous test's executable.
outcomes=
test_label=
test_one() {
    label_path=${test_label:-$source}
    if [ -n "$task" ]; then printf 'TEST %s --async %s\n' "$label_path" "$task" >&2
    else printf 'TEST %s\n' "$label_path" >&2; fi
    set +e
    # A matrix holds private roots in the parent. Never share scratch
    # objects, executables or results between test processes.
    (set -e; work=; bounded_case=1; resolve_source "$@"; perform)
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
    LC_ALL=C stat -Lc '%d %i %s %y %z' -- "$bin/c100" "$bin/c100-plan" "$bin/c100-ir"
}
matrix_current() (
    current_tools=$(matrix_tools) && [ "$current_tools" = "$matrix_before" ] ||
        fail 'project test tools changed'
    actions=69
    lock_inventory
    while IFS= read -r name; do
        cmp -s -- "$base/$name" "$work/inputs/$name" || fail 'project test changed'
        cmp -s -- "$pins/$name.lock" "$work/pins/$name.lock" || fail 'project test lock changed'
    done <<EOF
$names
EOF
)
matrix_inputs() {
    matrix_before=$(matrix_tools) || fail 'cannot inspect project test tools'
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
        [ "$plan" = '65 0 7 8 10 14 0 7 9 10 14' ] || fail 'incomplete project test plan'
        matrix_inputs
        for engine in VM O0 O2; do
            actions=${plan%% 0 *}
            plan=${plan#* 0 }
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
        printf '\000N%s\000%s\000' "$total" "$outcomes" | "$bin/c100-plan" --interpret
        exit 0 ;;
esac
if [ "$project" = 62 ]; then
    while IFS= read -r name; do
        source=$base/$name
        if [ -n "$pins" ]; then pin=$pins/$name.lock; fi
        test_one "$@" < /dev/null
    done <<EOF
$names
EOF
else
    total=0
    for index in $entries; do total=$((total+1)); done
    for index in $entries; do
        pick "$index" "$@"
        source=$selected
        test_one "$@"
    done
fi
printf '\000J%s\000%s\000' "$total" "$outcomes" | "$bin/c100-plan" --interpret
