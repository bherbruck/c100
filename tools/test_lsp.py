"""Drive the compiler's stdio LSP with no Python or other executables on PATH."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()


class Client:
    def __init__(self, proc):
        self.proc = proc
        self.pending = b""
        self.sequence = 0

    def send(self, body):
        if not isinstance(body, bytes):
            body = json.dumps({"jsonrpc": "2.0", **body}, ensure_ascii=False).encode()
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def receive(self):
        # Editor clients wait for the reply with stdin open. Check flushing and
        # byte framing, allowing both fragmented and back-to-back messages.
        deadline = time.monotonic() + 15
        while True:
            header, sep, body = self.pending.partition(b"\r\n\r\n")
            if sep:
                fields = dict(line.split(b":", 1) for line in header.lower().split(b"\r\n"))
                size = int(fields[b"content-length"])
                assert 0 < size <= 32 * 1024 * 1024, size
                if len(body) >= size:
                    reply = json.loads(body[:size].decode("utf-8"))
                    self.pending = body[size:]
                    assert reply["jsonrpc"] == "2.0", reply
                    return reply
            ready, _, _ = select.select([self.proc.stdout], [], [], max(0, deadline - time.monotonic()))
            assert ready, ("timed out waiting for LSP response", self.pending[:500])
            data = os.read(self.proc.stdout.fileno(), 65536)
            assert data, ("unexpected EOF", self.proc.poll(), self.pending[:500])
            self.pending += data

    def notify(self, method, **params):
        self.send({"method": method, "params": params})

    def request(self, method, **params):
        self.sequence += 1
        self.send({"id": self.sequence, "method": method, "params": params})
        reply = self.receive()
        assert reply.get("id") == self.sequence and "error" not in reply, reply
        return reply["result"]

    def diagnostics(self, uri, version):
        item = self.receive()
        assert item.get("method") == "textDocument/publishDiagnostics" and "id" not in item, item
        params = item["params"]
        assert params["uri"] == uri and params.get("version") == version, params
        return params["diagnostics"]

    def open(self, uri, text):
        self.notify("textDocument/didOpen", textDocument={
            "uri": uri, "languageId": "c100", "text": text, "version": 1})
        errors = self.diagnostics(uri, 1)
        assert not errors, errors

    def change(self, uri, version, *replacements):
        self.notify("textDocument/didChange", textDocument={"uri": uri, "version": version},
                    contentChanges=[{"text": text} for text in replacements])


def span(source, token, occurrence=0):
    # Model positions independently in UTF-16 code units, including CRLF.
    start = -1
    for _ in range(occurrence + 1):
        start = source.index(token, start + 1)

    def position(offset):
        lines = source[:offset].replace("\r\n", "\n").replace("\r", "\n").split("\n")
        return {"line": len(lines) - 1, "character": len(lines[-1].encode("utf-16-le")) // 2}

    return {"start": position(start), "end": position(start + len(token))}


def documents(client, folder):
    # The first document has no file. The second overrides a different saved revision.
    path = folder / "editing.c100"
    other = folder / "installed.c100"
    other.write_text("module installed; i32 incomplete(", encoding="utf-8")
    uri = path.as_uri()
    doc = {"uri": uri}
    first = "i32 adjust(i32 input) { i32 count = input + 1; return count + count; }"
    second = "i32 main(){i32 count = 3; return adjust(count);}"
    source = "module editing;\r\n/*🌙α*/ " + first + "\r\n" + second
    client.open(uri, source)
    lib = ("module installed; import std.slice;\n"
           "bool empty(slice<u8> b) { return slice.is_empty(b); }")
    client.open(other.as_uri(), lib)

    def query(method, **params):
        return client.request("textDocument/" + method, textDocument=doc, **params)

    symbols = query("documentSymbol")
    assert [(s["name"], s["kind"], s["range"]) for s in symbols] == [
        ("adjust", 12, span(source, first)), ("main", 12, span(source, second))], symbols
    uses = [span(source, "count", i) for i in (1, 2)]
    declaration = span(source, "i32 count = input + 1;")
    at = uses[1]["start"]
    hover = query("hover", position=at)
    assert hover["range"] == uses[1] and "i32 count" in hover["contents"]["value"], hover
    assert query("definition", position=at) == [{"uri": uri, "range": declaration}]
    # Same-spelling bindings in main must never be included.
    for include in (False, True):
        refs = query("references", position=at, context={"includeDeclaration": include})
        expected = uses + ([declaration] if include else [])
        assert len(refs) == len(expected) and all(
            {"uri": uri, "range": r} in refs for r in expected), refs
    at = span(source, "adjust", 1)["start"]
    assert query("definition", position=at) == [{"uri": uri, "range": span(source, first)}]
    assert query("hover", position={"line": 1, "character": 1}) is None

    # Splitting the moon's surrogate pair is invalid. An overlong column at
    # the same line must clamp to its end, outside the function.
    client.send({"id": "split", "method": "textDocument/hover", "params": {
        "textDocument": doc, "position": {"line": 1, "character": 3}}})
    reply = client.receive()
    assert reply["id"] == "split" and reply["error"]["code"] == -32602, reply
    assert query("hover", position={"line": 1, "character": 1000}) is None
    # The server advertises full synchronization. A ranged edit must leave
    # both the previous content and its version available for a full retry.
    client.notify("textDocument/didChange", textDocument=dict(doc, version=2),
                  contentChanges=[{"text": "", "range": uses[0]}])
    warning = client.receive()
    assert warning.get("method") == "window/logMessage", warning
    assert query("documentSymbol") == symbols

    client.notify("textDocument/didChange", textDocument=dict(doc, version=2),
                  contentChanges=[{"text": "", "range": uses[0]}, {"text": "module empty;"}])
    assert client.receive().get("method") == "window/logMessage"
    assert query("documentSymbol") == symbols

    # A lone CR is a lexer error, but its range must still cross an LSP line.
    lone = "module editing;\ri32 main(){return 42;}"
    client.change(uri, 2, lone)
    errors = client.diagnostics(uri, 2)
    assert len(errors) == 1 and errors[0]["code"] == "E0001", errors
    assert errors[0]["range"] == span(lone, "\r"), errors
    bad = "module editing;\r\n/*é🧭*/ i32 broken(){return missing;}"
    client.change(uri, 4, bad)
    errors = client.diagnostics(uri, 4)
    assert len(errors) == 1, errors
    error = errors[0]
    assert error["code"] == "E0301" and error["severity"] == 1 and "missing" in error["message"], error
    assert error["range"] == span(bad, "missing"), error
    client.change(uri, 5, source, "module editing; i32 repaired(){return 42;}")
    assert not client.diagnostics(uri, 5)
    client.change(uri, 4, bad)
    client.change(uri, 5, source)
    assert [s["name"] for s in query("documentSymbol")] == ["repaired"]
    client.notify("textDocument/didClose", textDocument=doc)
    assert not client.diagnostics(uri, None)

    # The other buffer and installed library still resolve after closing the first.
    target = {"textDocument": {"uri": other.as_uri()}, "position": span(lib, "is_empty")["start"]}
    hover = client.request("textDocument/hover", **target)["contents"]["value"]
    assert "bool is_empty" in hover and "without reading its contents" in hover, hover
    locations = client.request("textDocument/definition", **target)
    installed = CC.parent.parent / "std/slice.c100"
    assert len(locations) == 1 and locations[0]["uri"] == installed.as_uri(), locations
    assert locations[0]["range"]["start"] == span(installed.read_text(), "pub")["start"]
    assert not path.exists() and other.read_text().endswith("incomplete(")


def session(folder, shutdown):
    with subprocess.Popen([CC, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            client = Client(proc)
            caps = client.request("initialize", processId=None, rootUri=folder.as_uri(),
                                  capabilities={})["capabilities"]
            assert caps["textDocumentSync"] == 1 and caps["positionEncoding"] == "utf-16", caps
            assert all(caps[name + "Provider"] for name in ("documentSymbol", "hover", "references", "definition"))
            client.notify("initialized")
            if shutdown:
                client.send(b'{"jsonrpc":"2.0","id":9,"method":')
                reply = client.receive()
                assert reply["id"] is None and reply["error"]["code"] == -32700, reply
                client.notify("unknown/notification")
                client.send({"method": "unknown/request", "id": "unsupported", "params": {}})
                reply = client.receive()
                assert reply["id"] == "unsupported" and reply["error"]["code"] == -32601, reply
                documents(client, folder)
                assert client.request("shutdown") is None
            client.notify("exit")
            assert proc.wait(timeout=10) == (0 if shutdown else 1), proc.returncode
            assert not client.pending and not proc.stdout.read(), "unexpected trailing LSP output"
        finally:
            if proc.poll() is None:
                proc.kill()


def broken_frames(folder):
    # A malformed frame cannot be resynchronized like a bad JSON body.
    for frame in (b"Content-Length: 8\r\n\r\n{}",
                  b"Content-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
                  b"Content-Length: -1\r\n\r\n"):
        bad = subprocess.run([CC, "lsp"], cwd=folder, env=dict(os.environ, PATH=""),
                             input=frame, capture_output=True, timeout=10)
        assert bad.returncode == 2 and not bad.stdout, (frame, bad)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="c100 editor é ") as tmp:
        session(Path(tmp), True)
        session(Path(tmp), False)
        broken_frames(Path(tmp))
    print("LSP framing, recovery, unsaved documents, UTF-16 and installed std passed")
