# C100 registration for GitHub Linguist

**Draft only. Public usage and licensing are unresolved.** The
[VS Code grammar](../vscode/syntaxes/c100.tmLanguage.json) handles local
highlighting. GitHub's [language registry][registry] determines which
names are available on GitHub. A repository can [override][overrides]
classification with an existing name or change what counts in statistics.
Neither `linguist-detectable` nor a Markdown fence registers a language.

## Proposed entry

Insert [languages.yml](languages.yml) into `lib/linguist/languages.yml`
between `C-ObjDump` and `C2hs Haskell`. The [language reference][spec]
describes C100 as a separate programming language with its own module
declarations, checked views and contracts.

| Field | Choice |
|---|---|
| Name | `C100`, with the automatic lowercase alias `c100`. No parent group. |
| File extension | `.c100` only. Leave `.c` and `.h` alone. |
| Highlighting | `source.c100`, matching the TextMate grammar's `scopeName`. |
| Editing | `ace_mode: text` until a dedicated Ace mode is available. |
| Statistics color | `#0E8179`, a proposed teal distinct from the gray used for C. No official brand color is claimed. |
| Identifier | Omitted. Generate it only with upstream `script/update-ids`. |

At [Linguist 9.8.2][version] (commit [ebda35ed][snapshot]), the registry
had no exact name, alias, extension or color collision. The
[grammar index][grammars] had no `source.c100`. Repeat both checks on
current upstream main before applying the fragment. If another language
acquires `.c100`, follow the [shared-extension rules][adding], including
two samples per language and a distinguishing heuristic if necessary.

## Conditions for submission

1. **Demonstrate adoption.** The [usage policy][usage] requires at least
   **2,000 public files indexed in the last year**, excluding forks,
   for an extension used repeatedly in each repository. The
   once-per-repository exception does not apply. The [PR template][pr]
   also asks for use in hundreds of repositories. Maintainers check
   distribution across owners and repositories and can exclude a
   dominant owner. We confirmed one public source, [bherbruck/c100][repo].
   No qualifying count or distribution has been verified.
2. **Record real evidence.** Start with [all non-fork matches][all],
   [a syntax-specific search][syntax] and [matches outside the owner's
   repositories][others]. Check public visibility and sample results
   for actual C100. Record the date, links, counts and representative
   independent repositories. A keyword search misses valid files.
   Copies, generated fixtures and this sample do not establish adoption.
3. **Establish redistribution rights.** The [sample](samples/C100/geometry.c100)
   is an exact copy of the [original 3D transform][original] used in
   [numerical benchmarks][benchmark]. No project license has been chosen.
   Obtain explicit permission and identify the sample's license before
   contributing it. The grammar needs an applicable license accepted
   by [Linguist's license policy][licenses]. The extension's `UNLICENSED`
   declaration grants no such permission.
4. **Verify grammar packaging.** The [importer][importer] takes a
   repository URL and vendors it as a Git submodule. The [loader][loader]
   walks that repository and [recognizes JSON under `syntaxes/`][syntaxdir].
   Use a publicly accessible repository with a verifiable grammar license,
   ideally a small grammar-only distribution. A blob URL cannot select a
   subtree. Check that the importer discovers exactly the intended scope
   and accepts the grammar. Local tokenization alone cannot prove this.

## Validation

From this checkout, check the sample against the original and a built
compiler. The file exports a library function and needs no `main` for
`check`.

```sh
cmp bench/geometry.c100 editors/linguist/samples/C100/geometry.c100
build/c100 check editors/linguist/samples/C100/geometry.c100 --json
```

After the conditions above are met, use a [configured Linguist
checkout][setup] with Ruby, Bundler and Docker. Set `C100_ROOT` to this
checkout's absolute path and `GRAMMAR_REPO` to the approved grammar
repository URL. Insert the fragment, then run these commands from
Linguist's root.

```sh
set -eu
: "${C100_ROOT:?}" "${GRAMMAR_REPO:?}"
script/add-grammar "$GRAMMAR_REPO"
mkdir -p samples/C100
cp "$C100_ROOT/editors/linguist/samples/C100/geometry.c100" samples/C100/
script/update-ids
script/update-ids --check
bundle exec rake samples
bundle exec rake test
bundle exec rake check_grammars
bundle exec script/cross-validation --test
bundle exec bin/github-linguist --strategies samples/C100/geometry.c100
```

Expect `C100` from extension detection with no override. Review the
generated ID, grammar index, submodule and cached license. Resolve
new grammar errors or classification failures before filling in the
[upstream template][pr]. Include the usage evidence, sample provenance
and license, grammar URL and color rationale. Upstream validation has
not been run for this draft. Even after approval and merge, GitHub
requires a [Linguist release and deployment][deploy]. Code search can
update later.

[repo]: https://github.com/bherbruck/c100
[spec]: ../../spec/language.md
[original]: https://github.com/bherbruck/c100/blob/2a92cc6bcefb4f390c1b1aa0a66c2a061a5099de/bench/geometry.c100
[benchmark]: ../../bench/geometry.md
[registry]: https://github.com/github-linguist/linguist/blob/main/lib/linguist/languages.yml
[grammars]: https://github.com/github-linguist/linguist/blob/main/grammars.yml
[version]: https://github.com/github-linguist/linguist/blob/ebda35ed17a8c60935e25f0a9845507b1417e479/lib/linguist/VERSION
[snapshot]: https://github.com/github-linguist/linguist/commit/ebda35ed17a8c60935e25f0a9845507b1417e479
[overrides]: https://github.com/github-linguist/linguist/blob/main/docs/overrides.md
[adding]: https://github.com/github-linguist/linguist/blob/main/CONTRIBUTING.md#adding-a-language
[usage]: https://github.com/github-linguist/linguist/blob/main/CONTRIBUTING.md#language-extension-and-filename-usage-requirements
[pr]: https://github.com/github-linguist/linguist/blob/main/.github/PULL_REQUEST_TEMPLATE.md
[all]: https://github.com/search?type=code&q=NOT+is%3Afork+path%3A*.c100
[syntax]: https://github.com/search?type=code&q=NOT+is%3Afork+path%3A*.c100+%22slice_mut%22
[others]: https://github.com/search?type=code&q=NOT+is%3Afork+NOT+user%3Abherbruck+path%3A*.c100
[licenses]: https://github.com/github-linguist/linguist/blob/main/vendor/licenses/config.yml
[importer]: https://github.com/github-linguist/linguist/blob/main/script/add-grammar
[loader]: https://github.com/github-linguist/linguist/blob/main/tools/grammars/compiler/loader_fs.go
[syntaxdir]: https://github.com/github-linguist/linguist/blob/main/tools/grammars/compiler/loader.go
[setup]: https://github.com/github-linguist/linguist/blob/main/CONTRIBUTING.md#setting-up-a-working-environment
[deploy]: https://github.com/github-linguist/linguist/blob/main/docs/troubleshooting.md#my-linguist-pr-has-been-merged-but-github-doesnt-reflect-my-changes
