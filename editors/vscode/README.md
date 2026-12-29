# C100 for VS Code

Open a `.c100` file to get syntax highlighting, comment toggling and paired
brackets. This local extension has no executable extension code, compiler
dependency or language server. The active theme chooses the colors.

## Install locally

With the VSIX already built, use **Extensions → … → Install from VSIX…**
and select `c100-0.1.2.vsix`. Alternatively, run the following from the
repository root with Node.js 24, npm and the VS Code CLI to build and
install a local copy. The build downloads the packaging tool from npm.

```sh
mkdir -p build
(
  cd editors/vscode
  npx --yes --ignore-scripts @vscode/vsce@4.1.1 package --no-dependencies \
    --skip-license --baseContentUrl https://github.com/bherbruck/c100/blob/main/editors/vscode/ \
    --out ../../build/c100-0.1.2.vsix
)
code --install-extension build/c100-0.1.2.vsix
code editors/vscode/example.c100
```

Select **C100** in the status bar if an existing file association overrides
the extension. To preview without installing, use
`code --extensionDevelopmentPath="$PWD/editors/vscode" editors/vscode/example.c100`.
The repository has no selected license. The packaging option above lets
you build a private copy and grants no publication rights.

## Grammar and tests

The TextMate grammar is [syntaxes/c100.tmLanguage.json](syntaxes/c100.tmLanguage.json),
with root scope `source.c100`. It recognizes dotted modules, contracts,
generics, ownership, borrowed callbacks and non-nesting comments. It
highlights effect names inside `#effects(...)`, task and map operations,
parallel loop headers, two-arm blocks and numerical intrinsics. Decimal exponents can include a sign. Missing
exponent digits and unsupported numeric suffixes get an invalid token scope.

Highlighting is lexical. The grammar treats capitalized names as likely
types and unqualified calls such as `fma(...)` as potential intrinsics.
It cannot resolve shadowing or every use of contextual words such as
`match`. Use `c100 check` for diagnostics. In VS Code,
**Developer: Inspect Editor Tokens and Scopes** shows the scopes at the cursor.

To run the same grammar through VS Code's TextMate engine and Oniguruma,
from the repository root run

```sh
mkdir -p build/c100-grammar
cp editors/vscode/package.json editors/vscode/package-lock.json build/c100-grammar/
npm ci --prefix build/c100-grammar --ignore-scripts --no-audit --no-fund
NODE_PATH="$PWD/build/c100-grammar/node_modules" node editors/vscode/test.cjs --repository
c100 check editors/vscode/example.c100
```

GitHub does not load a grammar or VSIX from a repository. GitHub highlighting
depends on upstream Linguist registration, grammar licensing, language samples
and deployment. See the [Linguist proposal](../linguist/README.md) for details.
