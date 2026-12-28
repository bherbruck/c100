"""Small stdio clients for the compiler's versioned diagnostics and symbol queries."""
import argparse
import bisect
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[1]
CC = ROOT / "build/c100"
KINDS = {"function": 12, "struct": 23, "enum": 10, "alias": 26, "constant": 14}
QUERIES = {"check": ["--json"], "prove": ["--json"], "index": []}


def query(cmd, src, root=None):
    args = [CC, cmd, src, *QUERIES[cmd]]
    if root:
        args.extend(["--root", root])
    proc = subprocess.run(args, capture_output=True, timeout=20)
    if proc.returncode not in (0, 1):
        raise ValueError(proc.stderr.decode(errors="replace").strip() or "compiler failed")
    return json.loads(proc.stdout)


DISCOVERY = {"search": "query", "describe": "id", "examples": "id", "capabilities": None}


def documentation(data, offset):
    """Only adjacent documentation comments supply prose. No signature parsing."""
    lines = data[:offset].rstrip(b" \t").splitlines()
    comments = []
    for line in reversed(lines):
        if not line.lstrip().startswith(b"//"):
            break
        comments.append(line.lstrip()[2:].strip().decode())
    return "\n".join(reversed(comments))


def catalogue():
    """Resolve the installed core and its examples afresh, independent of cwd."""
    entries = {}
    examples = []
    profiles = set()
    for src in sorted((ROOT / "std").glob("*.c100")):
        index = query("index", src)
        if not index["ok"]:
            raise ValueError(f"cannot index {src.name}: {index['diagnostics']}")
        profiles.add((index["target"], index["runtimeABI"], json.dumps(index["executor"], sort_keys=True)))
        data = src.read_bytes()
        for entry in index["api"]:
            if not entry["public"]:
                continue
            entry["documentation"] = documentation(data, entry["start"])
            entry["examples"] = []
            entries[entry["id"]] = entry
    if len(profiles) != 1:
        raise ValueError("missing or inconsistent toolchain profile")
    target, abi, executor = profiles.pop()
    for src in sorted((ROOT / "examples").glob("*.c100")):
        index = query("index", src, ROOT)
        if not index["ok"]:
            raise ValueError(f"cannot index {src.name}: {index['diagnostics']}")
        if not any(e["id"] == index["module"] + ".main" for e in index["api"]):
            continue
        used = sorted({s["id"] for s in index["symbols"]
                       if not s["declaration"] and s.get("id") in entries})
        if not used:
            continue
        name = src.relative_to(ROOT).as_posix()
        for identifier in used:
            entries[identifier]["examples"].append(name)
        examples.append(dict(id=name, source=src.read_bytes().decode(), symbols=used,
                             revision=index["revision"], target=target))
    return target, abi, json.loads(executor), entries, examples


def discovery(cmd, args):
    field = DISCOVERY[cmd]
    allowed = {"target"} | ({field} if field else set())
    if (not isinstance(args, dict) or set(args) - allowed or
            (field and field not in args) or
            any(not isinstance(x, str) or not x.strip() for x in args.values())):
        raise ValueError(f"expected {field or 'optional target'} for {cmd}")
    host, abi, executor, entries, examples = catalogue()
    target = args.get("target", host)
    # A presentation revision over all semantic and documentation inputs.
    # Never use it to authorize reads or accept cached proof results.
    payload = json.dumps([target, host, abi, executor, entries, examples], sort_keys=True).encode()
    rev = "i" + hashlib.blake2b(payload, digest_size=8).hexdigest()
    modules = sorted({key.rsplit(".", 1)[0] for key in entries})
    report = dict(schema=1, ok=True, diagnostics=[], target=target, runtimeABI=abi,
                  revision=rev, indexRevision=rev, availability="available", targets=[host], executor=executor)
    if target != host:
        return dict(report, ok=False, availability="unavailable", modules=[], capabilities=[], executor=None,
                    reason=f"Unsupported target {target}. This toolchain supports {host}.")
    if cmd == "capabilities":
        caps = sorted({c for entry in entries.values() for c in (entry["capabilities"] or [])})
        return dict(report, capabilities=caps, modules=modules)
    if cmd == "search":
        words = re.findall("[a-z0-9]+", args["query"].casefold())
        def matches(entry):
            text = " ".join((entry["id"], entry["signature"], entry["documentation"])).casefold()
            return words and all(word in text for word in words)
        return dict(report, matches=[entries[key] for key in sorted(entries) if matches(entries[key])])
    key = args["id"]
    if cmd == "describe" and key in entries:
        return {**report, **entries[key]}
    if cmd == "examples" and (key in modules or key in entries):
        return dict(report, examples=[item for item in examples if any(
            ref == key or ref.startswith(key + ".") for ref in item["symbols"])])
    return dict(report, ok=False, availability="unavailable", modules=modules,
                reason=f"{key} is unavailable for {target}. Installed modules: {', '.join(modules)}.")


def discovery_cli(parser, args):
    field = DISCOVERY[args.command]
    if bool(args.file) != bool(field):
        parser.error(f"{args.command} expects {field or 'no positional arguments'}")
    fields = {field: args.file} if field else {}
    if args.target is not None:
        fields["target"] = args.target
    result = discovery(args.command, fields)
    if args.json:
        print(json.dumps(result))
    elif not result["ok"]:
        print(result["reason"], file=sys.stderr)
    elif args.command == "search":
        for entry in result["matches"]:
            print(entry["id"], entry["documentation"].split("\n")[0])
    elif args.command == "describe":
        print(result["id"], result["signature"].strip(), result["documentation"], sep="\n")
        if result["errors"]:
            print("Error alternatives", ", ".join(result["errors"]))
    elif args.command == "examples":
        for item in result["examples"]:
            print(item["id"], item["source"], sep="\n")
    else:
        print(result["target"], *result["capabilities"], *result["modules"], sep="\n")
        executor = result["executor"]
        print("Executor", executor["kind"], executor["queue"], executor["clock"] + " clock")
    return int(not result["ok"])


def tool(cmd):
    props = {}
    field = "file" if cmd in QUERIES else DISCOVERY[cmd]
    if field:
        props[field] = {"type": "string"}
    if cmd in DISCOVERY:
        props["target"] = {"type": "string"}
    return dict(name="c100_" + cmd, description=f"C100 {cmd} query",
                inputSchema={"type": "object", "properties": props,
                             "required": [field] if field else [], "additionalProperties": False},
                annotations={"readOnlyHint": True})


def format_text(src):
    """Only change indentation and trailing whitespace, never token boundaries."""
    source = src.read_bytes()
    tokens = subprocess.run([CC, "tokens", src], check=True, capture_output=True)
    braces = {}
    for pair in tokens.stdout.splitlines():
        a, b = map(int, pair.split())
        if source[a:b] in (b"{", b"}"):
            braces[a] = source[a:b]
    depth = pos = 0
    output = []
    for raw in source.splitlines(keepends=True):
        stripped = raw.strip(b" \t\r\n")
        at = pos + len(raw) - len(raw.lstrip(b" \t"))
        indent = max(0, depth - int(braces.get(at) == b"}"))
        output.append((b"    " * indent + stripped if stripped else b"") + b"\n")
        for m in re.finditer(rb"[{}]", raw):
            token = braces.get(pos + m.start())
            if token:
                depth = max(0, depth + (1 if token == b"{" else -1))
        pos += len(raw)
    return b"".join(output).decode("utf-8")


class Document:
    def __init__(self, uri, text, version):
        self.uri = uri
        self.version = version
        self.text = text
        self.data = text.encode("utf8")
        self.lines = [0] + [i + 1 for i, b in enumerate(self.data) if b == 10]
        self.path = Path(unquote(urlparse(uri).path)).resolve()
        with tempfile.TemporaryDirectory(prefix="c100-editor-") as tmp:
            # Only a saved, canonical std file may declare its installed name.
            if self.path.parent == ROOT / "std" and self.path.is_file() and self.path.read_bytes() == self.data:
                src = self.path
            else:
                src = Path(tmp) / self.path.name
                src.write_bytes(self.data)
            self.index = query("index", src, self.path.parent)
            # Concrete instances share source spans. Keep one editor location
            # for each occurrence and surface unused generic declarations too.
            unique = {}
            for sym in self.index.get("symbols", []):
                key = (sym["start"], sym["end"], sym["kind"], sym["name"])
                unique.setdefault(key, sym)
            for template in self.index.get("templates", []):
                name = template["id"].rsplit(".", 1)[1]
                key = (template["start"], template["end"], "function", name)
                unique[key] = dict(template, name=name, kind="function", type="fn",
                                   definition=template["start"], declaration=True, file=str(src))
            self.symbols = list(unique.values())
            self.diagnostics = [d for d in self.index["diagnostics"] if d["file"] == str(src)]
            for item in self.symbols:
                if item["file"] == str(src):
                    item["file"] = str(self.path)

    def position(self, offset):
        line = bisect.bisect_right(self.lines, offset) - 1
        prefix = self.data[self.lines[line]:offset].decode("utf8", "replace")
        return {"line": line, "character": len(prefix.encode("utf-16-le")) // 2}

    def span(self, item):
        return {"start": self.position(item["start"]), "end": self.position(item["end"])}

    def locate(self, pos):
        start = self.lines[pos["line"]]
        line = self.data[start:].split(b"\n", 1)[0].decode()
        prefix = line.encode("utf-16-le")[:2 * pos["character"]].decode("utf-16-le", "ignore")
        at = start + len(prefix.encode())
        return min((s for s in self.symbols if s["start"] <= at < s["end"]),
                   key=lambda s: s["end"] - s["start"], default=None)

    def request(self, method, params):
        if method == "textDocument/documentSymbol":
            return [dict(name=s["name"], kind=KINDS[s["kind"]], range=self.span(s),
                         selectionRange=self.span(s)) for s in self.symbols
                    if s["declaration"] and s["kind"] in KINDS]
        sym = self.locate(params["position"])
        if not sym:
            return None
        target = Path(sym["file"]).resolve()
        if (sym.get("id", "").startswith("std.") and target.parent == ROOT / "std"
                and method == "textDocument/definition" and target != self.path):
            # Resolve the ID again in case the library changed since didOpen.
            current = Document(target.as_uri(), target.read_bytes().decode(), 0)
            return [dict(uri=current.uri, range=current.span(item)) for item in current.symbols
                    if item["declaration"] and item.get("id") == sym["id"]]
        if method == "textDocument/hover":
            value = sym.get("signature", sym["type"] + " " + sym["name"]).strip()
            if sym.get("typeArguments"):
                value += "\n\nType arguments " + ", ".join(sym["typeArguments"])
            if sym.get("id", "").startswith("std.") and target.parent == ROOT / "std":
                data = target.read_bytes()
                if data[sym["definition"]:].startswith(value.encode()):
                    value += "\n\n" + documentation(data, sym["definition"])
            return {"contents": {"kind": "plaintext", "value": value}, "range": self.span(sym)}
        key = (sym["file"], sym["definition"])
        return [dict(uri=self.uri, range=self.span(s)) for s in self.symbols
                if (s["file"], s["definition"]) == key and
                (s["declaration"] if method == "textDocument/definition" else
                 not s["declaration"] or params.get("context", {}).get("includeDeclaration"))]


def send(message, lsp=True):
    data = json.dumps({"jsonrpc": "2.0", **message}, separators=(",", ":")).encode()
    if lsp:
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
    else:
        sys.stdout.buffer.write(data + b"\n")
    sys.stdout.buffer.flush()


def read_lsp():
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if not line.strip():
            break
        key, value = line.split(b":", 1)
        headers[key.lower()] = value.strip()
    length = int(headers[b"content-length"])
    if length < 0 or length > 32 * 1024 * 1024:
        raise ValueError("invalid message length")
    return json.loads(sys.stdin.buffer.read(length))


def language_server():
    docs = {}
    shutdown = False
    while True:
        message = read_lsp()
        if not message:
            return 0
        method = message.get("method")
        params = message.get("params", {})
        doc = params.get("textDocument", {})
        uri = doc.get("uri")
        try:
            if method == "initialize":
                result = {"capabilities": {"textDocumentSync": 1, "positionEncoding": "utf-16",
                          "documentSymbolProvider": True, "hoverProvider": True,
                          "referencesProvider": True, "definitionProvider": True,
                          "experimental": {"c100": {"schema": 1,
                                           "methods": ["c100/" + q for q in DISCOVERY]}}}}
            elif method.startswith("c100/") and method[5:] in DISCOVERY:
                result = discovery(method[5:], params)
            elif method == "shutdown":
                result = None
                shutdown = True
            elif method == "exit":
                return int(not shutdown)
            elif method in ("textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"):
                diagnostics = []
                if method == "textDocument/didClose":
                    docs.pop(uri, None)
                else:
                    if uri in docs and docs[uri].version >= doc["version"]:
                        continue
                    text = doc["text"] if "text" in doc else params["contentChanges"][-1]["text"]
                    current = docs[uri] = Document(uri, text, doc["version"])
                    diagnostics = [dict(range=current.span(d), severity=1, source="c100",
                                        code=d["code"], message=d["message"]) for d in current.diagnostics]
                send({"method": "textDocument/publishDiagnostics",
                      "params": {"uri": uri, "version": doc.get("version"), "diagnostics": diagnostics}})
                continue
            elif method in ("textDocument/documentSymbol", "textDocument/hover",
                            "textDocument/definition", "textDocument/references"):
                result = docs[uri].request(method, params)
            else:
                if "id" in message:
                    send({"id": message["id"], "error": {"code": -32601, "message": "Unknown method"}})
                continue
            send({"id": message["id"], "result": result})
        except (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
            if "id" in message:
                send({"id": message["id"], "error": {"code": -32602, "message": str(exc)}})
            else:
                send({"method": "window/logMessage", "params": {"type": 1, "message": str(exc)}})


def mcp(root):
    """Read-only project queries. No execution of user code or build actions."""
    for line in sys.stdin.buffer:
        request = {}
        try:
            request = json.loads(line)
            method = request["method"]
            if "id" not in request:
                continue
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "c100", "version": "0.1"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": [tool(name) for name in (*QUERIES, *DISCOVERY)]}
            elif method == "tools/call":
                params = request["params"]
                name = params["name"]
                if not isinstance(name, str) or not name.startswith("c100_"):
                    raise ValueError("unknown C100 query")
                cmd = name.removeprefix("c100_")
                args = params.get("arguments", {})
                if cmd in DISCOVERY:
                    report = discovery(cmd, args)
                else:
                    src = (root / args["file"]).resolve()
                    if cmd not in QUERIES or src.suffix != ".c100" or root not in src.parents:
                        raise ValueError("expected a C100 file inside the project")
                    report = query(cmd, src, root)
                result = {"content": [{"type": "text", "text": json.dumps(report)}],
                          "structuredContent": report, "isError": not report["ok"]}
            else:
                send({"id": request["id"], "error": {"code": -32601, "message": "Unknown method"}}, False)
                continue
            send({"id": request["id"], "result": result}, False)
        except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError) as exc:
            send({"id": request.get("id"), "error": {"code": -32602, "message": str(exc)}}, False)
    return 0


def main():
    global CC
    parser = argparse.ArgumentParser(prog="c100")
    argv = sys.argv[1:]
    if argv[:1] == ["--compiler"] and len(argv) >= 2:
        CC = Path(argv[1]).resolve(strict=True)
        argv = argv[2:]
    parser.add_argument("command", choices=("lsp", "mcp", "test", "status", "doc", "fmt", *DISCOVERY))
    parser.add_argument("file", nargs="?")
    parser.add_argument("--target")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.command in DISCOVERY:
        return discovery_cli(parser, args)
    if args.target is not None:
        parser.error("--target is available on discovery queries")
    if args.file:
        args.file = Path(args.file)
    if args.command == "lsp":
        return language_server()
    if args.command == "mcp":
        return mcp((args.file or Path.cwd()).resolve())
    if args.command == "test" and not args.file:
        return subprocess.call([sys.executable, ROOT / "tools/test.py", "--compiler", CC])
    if args.command == "status" and not args.file:
        profile = discovery("capabilities", {})
        print(json.dumps(dict(profile, compiler=str(CC), queries=[*QUERIES, *DISCOVERY])))
        return 0
    if not args.file:
        parser.error("expected a file")
    if args.command == "fmt":
        sys.stdout.write(format_text(args.file))
        return 0
    if args.command == "test":
        return subprocess.call([CC, "run", args.file])
    index = query("index", args.file)
    if args.command == "status" or not index["ok"]:
        print(json.dumps(index))
        return int(not index["ok"])
    print("#", index["module"])
    data = args.file.read_bytes()
    functions = [fn for fn in index["api"] if not fn["typeArguments"]]
    for entry in sorted(functions + index["templates"], key=lambda fn: fn["start"]):
        name = entry["id"].rsplit(".", 1)[1]
        print(f'\n## {name}\n\n```c\n{entry["signature"].strip()}\n```')
        print(documentation(data, entry["start"]))
        if "typeParameters" in entry:
            print("\nGeneric type parameters", ", ".join(entry["typeParameters"]))
            continue
        if entry["errors"]:
            print("\nError alternatives", ", ".join(entry["errors"]))
        effects = entry["effectSummary"]["inferred"]
        if entry["kind"] == "async":
            print("\nCreation effects", ", ".join(entry["creationEffects"]) or "none")
            print("Inferred poll effects", effects if isinstance(effects, str) else ", ".join(effects) or "none")
        else:
            print("\nInferred effects", effects if isinstance(effects, str) else ", ".join(effects) or "none")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"c100: {error}", file=sys.stderr)
        sys.exit(2)
