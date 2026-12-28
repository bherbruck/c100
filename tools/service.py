"""Small stdio clients for the compiler's versioned diagnostics and symbol queries."""
import argparse
import bisect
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
            src = Path(tmp) / self.path.name
            src.write_bytes(self.data)
            self.index = query("index", src, self.path.parent)
            self.symbols = self.index.get("symbols", [])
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
        if method == "textDocument/hover":
            value = sym.get("signature", sym["type"] + " " + sym["name"]).strip()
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
                          "referencesProvider": True, "definitionProvider": True}}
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
                result = {"tools": [dict(name="c100_" + cmd, description=f"C100 {cmd} query",
                          inputSchema={"type": "object", "properties": {"file": {"type": "string"}},
                                       "required": ["file"], "additionalProperties": False},
                          annotations={"readOnlyHint": True}) for cmd in QUERIES]}
            elif method == "tools/call":
                params = request["params"]
                cmd = params["name"].removeprefix("c100_")
                src = (root / params["arguments"]["file"]).resolve()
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
    parser = argparse.ArgumentParser(prog="c100")
    parser.add_argument("command", choices=("lsp", "mcp", "test", "status", "doc", "fmt"))
    parser.add_argument("file", type=Path, nargs="?")
    args = parser.parse_args()
    if args.command == "lsp":
        return language_server()
    if args.command == "mcp":
        return mcp((args.file or Path.cwd()).resolve())
    if args.command == "test" and not args.file:
        return subprocess.call([sys.executable, ROOT / "tools/test.py", "--compiler", CC])
    if args.command == "status" and not args.file:
        print(json.dumps({"schema": 1, "compiler": str(CC), "target": "x86_64-pc-linux-gnu",
                          "runtimeABI": 1, "queries": list(QUERIES)}))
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
    for s in index["symbols"]:
        if s["declaration"] and s["kind"] == "function":
            print(f'\n## {s["name"]}\n\n```c\n{s["signature"].strip()}\n```')
            effects = [name for bit, name in ((1, "allocation"), (2, "external effects"))
                       if s["effects"] & bit]
            print("\n" + (", ".join(effects) if effects else "No inferred external effects"))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"c100: {error}", file=sys.stderr)
        sys.exit(2)
