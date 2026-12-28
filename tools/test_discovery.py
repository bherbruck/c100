"""Differential tests against the 0.6 Python discovery implementation."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import service
from test_lsp import Client
from service import DISCOVERY, ROOT, documentation, query

ARM = "aarch64-linux-gnu"
CC = service.CC = Path(sys.argv[1] if len(sys.argv)>1 else "build/c100").resolve()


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
        entries_by_id = {e["id"]: e for e in index["api"]}
        async_entry = index["module"] + ".main" not in entries_by_id
        entry = entries_by_id.get(index["module"] + (".example" if async_entry else ".main"))
        if (not entry or entry["parameters"] or entry["result"] != "i32" or
                (entry["kind"] == "async") != async_entry):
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
        if async_entry:
            examples[-1]["asyncEntry"] = "example"
    return target, abi, json.loads(executor), entries, examples


def reference(cmd, args, data):
    field = DISCOVERY[cmd]
    allowed = {"target"} | ({field} if field else set())
    if (not isinstance(args, dict) or set(args) - allowed or
            (field and field not in args) or
            any(not isinstance(x, str) or not x.strip() for x in args.values())):
        raise ValueError(f"expected {field or 'optional target'} for {cmd}")
    host, abi, executor, entries, examples = data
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
                    targets=[host, ARM], reason=f"Unsupported target {target}. This toolchain supports {host} and {ARM} (freestanding only).")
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


def unique(pairs):
    result = dict(pairs)
    assert len(result) == len(pairs), pairs
    return result


def native(*argv, status=0, cc=CC):
    proc = subprocess.run([cc, *argv], cwd="/", capture_output=True, timeout=15,
                          env={**os.environ, "PATH": "/nonexistent"})
    assert proc.returncode == status, (argv, proc.stderr, proc.stdout[:200])
    if status == 2:
        assert not proc.stdout and proc.stderr
    else:
        return json.loads(proc.stdout, object_pairs_hook=unique)


def compare(cmd, **args):
    expected = reference(cmd, args, data)
    argv = [cmd, "--json"]
    if "target" in args:
        argv.append("--target=" + args["target"])
    if field := DISCOVERY[cmd]:
        argv += ["--", args[field]]
    actual = native(*argv, status=int(not expected["ok"]))
    revision = actual["indexRevision"]
    assert re.fullmatch("i[0-9a-f]{16}", revision)
    if expected["revision"] == expected["indexRevision"]:
        expected["revision"] = revision
    expected["indexRevision"] = revision
    assert actual == expected, (argv, actual, expected)
    return revision


def arm(*argv, status=0, cc=CC):
    result = native(*argv, "--json", "--target", ARM, status=status, cc=cc)
    assert result["target"] == ARM and result["targets"] == [ARM], result
    assert result["profile"] == "freestanding" and result["executor"] is None
    assert result["ok"] == (status == 0)
    return result


def freestanding(host_revision):
    caps = arm("capabilities")
    assert caps["capabilities"] == ["core"] and "std.stream" not in caps["modules"]
    assert caps["indexRevision"] != host_revision
    plain = subprocess.check_output([CC, "capabilities", "--target=" + ARM], text=True)
    assert "freestanding" in plain and "Executor" not in plain and "std.stream" not in plain
    found = arm("search", "std")
    # Pure floating-point APIs require hosted code even without any effects.
    assert data[3]["std.real.sqrt"]["capabilities"] == ["core"] and "std.real" not in caps["modules"]
    assert [row["id"] for row in found["matches"]] == sorted(
        key for key, row in data[3].items() if row["capabilities"] == ["core"] and key != "std.real.sqrt")
    for row in found["matches"]:
        assert row["kind"] == "sync" and row["capabilities"] == ["core"]
        assert row["targets"] == [ARM] and "examples/packets.c100" not in row["examples"]
        assert row["id"].rsplit(".", 1)[0] in caps["modules"]
    assert not arm("search", "std.stream.read_message")["matches"]
    writer = arm("describe", "std.io.write_u32_be")
    assert writer["capabilities"] == ["core"] and writer["effects"]
    samples = arm("examples", "std.text")
    assert {s["entry"] for s in samples["examples"]} == {"main", "bytes_main"}
    for sample in samples["examples"]:
        assert sample["target"] == ARM and "asyncEntry" not in sample
        assert "std.text.parse_message" in sample["symbols"]
    unavailable = arm("describe", "std.stream.read_message", status=1)
    missing = arm("examples", "std.stream", status=1)
    assert all(item["availability"] == "unavailable" and "std.stream" not in item["modules"]
               for item in (missing, unavailable))

    floating = arm("describe", "std.real.sqrt", status=1)
    radicals = arm("examples", "std.real", status=1)
    assert floating["availability"] == radicals["availability"] == "unavailable"

    # Verify complete JSON records and unavailable responses on both protocols.
    cases = [("capabilities", {}, caps), ("search", {"query": "std"}, found),
             ("describe", {"id": writer["id"]}, writer), ("examples", {"id": "std.text"}, samples),
             ("describe", {"id": "std.stream.read_message"}, unavailable),
             ("examples", {"id": "std.stream"}, missing),
             ("describe", {"id": "std.real.sqrt"}, floating),
             ("examples", {"id": "std.real"}, radicals)]
    assert all(result["indexRevision"] == caps["indexRevision"] for _, _, result in cases)
    env = dict(os.environ, PATH="/nonexistent", C100_CLANG="/nonexistent/clang")
    with tempfile.TemporaryDirectory() as cwd:
        with subprocess.Popen([CC, "lsp"], cwd=cwd, env=env,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                client = Client(proc)
                client.request("initialize")
                for method, params, expected in cases:
                    assert client.request("c100/" + method, target=ARM, **params) == expected
                client.request("shutdown")
                client.notify("exit")
                assert proc.wait(timeout=10) == 0
            finally:
                if proc.poll() is None:
                    proc.kill()
        calls = [dict(jsonrpc="2.0", id=i, method="tools/call", params=dict(
            name="c100_" + method, arguments=dict(params, target=ARM)))
            for i, (method, params, _) in enumerate(cases)]
        replies = subprocess.check_output([CC, "mcp"], cwd=cwd, env=env, timeout=60,
                                          input=b"".join(json.dumps(q).encode() + b"\n" for q in calls))
        results = [json.loads(line)["result"] for line in replies.splitlines()]
        assert len(results) == len(cases)
        for (_, _, expected), result in zip(cases, results):
            assert result["structuredContent"] == expected and result["isError"] != expected["ok"]


def mixed_installation(root, cc):
    # Whole-unit checks apply even to private, unused definitions and imports.
    (root / "std/private_heap.c100").write_text(
        "module std.private_heap; pub #pure i32 simple(){return 42;}"
        "i32 unused(){auto p=alloc(2);free(p);return 2;}")
    (root / "std/indirect.c100").write_text(
        "module std.indirect; import std.stream; pub #pure i32 simple(){return 42;}")
    (root / "std/private_float.c100").write_text(
        "module std.private_float; pub #pure i32 simple(){return 42;}"
        "f64 unused(f64 x){return x;}")
    (root / "std/indirect_float.c100").write_text(
        "module std.indirect_float; import std.private_float; pub #pure i32 simple(){return 42;}")
    (root / "std/mixed.c100").write_text(
        "module std.mixed; pub #effects(alloc) i32 broad(){return 2;}"
        "pub #pure i32 narrow(){i32 f64=1;return f64;}")
    examples = {
        "ok": "",
        "float_job": "i32 unused(){auto x=1.0;return 0;}",
        "async_job": "async i32 unused(){return 0;}",
        "arena_job": "i32 unused(){arena r{} return 0;}",
        "duplicate_entry": "i32 bytes_main(slice<u8> b){return 1;}",
        "wide": "i32 other(){return mixed.broad();}",
    }
    for name, body in examples.items():
        (root / "examples" / (name + ".c100")).write_text(
            "module sample; import std.mixed; i32 main(){return mixed.narrow();}" + body)
    host = native("describe", "std.mixed.narrow", "--json", cc=cc)
    assert len(host["examples"]) == len(examples)
    for module in ("std.indirect", "std.private_heap", "std.private_float", "std.indirect_float"):
        assert native("describe", module + ".simple", "--json", cc=cc)["ok"]
        assert module not in arm("capabilities", cc=cc)["modules"]
    assert not arm("search", "mixed broad", cc=cc)["matches"]
    assert arm("describe", "std.mixed.narrow", cc=cc)["examples"] == ["examples/ok.c100"]
    assert [s["id"] for s in arm("examples", "std.mixed", cc=cc)["examples"]] == ["examples/ok.c100"]


data = catalogue()
rev = compare("capabilities")
for term in ("STD", "empty slice", "Copy...bytes", "!!!", "💡", "--target", "u32",
             "unicode UTF-8", "std.math", "Result", "a", "unmatched", " --json"):
    assert compare("search", query=term) == rev
for key in (*sorted(data[3]), "std.absent", "std", "--json"):
    assert compare("describe", id=key) == rev
for key in ("std", "std.math", "std.json", "std.stream", "std.slice.is_empty", "std.absent", "--"):
    assert compare("examples", id=key) == rev
freestanding(rev)
for target in ("aarch64", "arm64-linux-gnu", ARM.upper(), "wasm32", "--json", 'a"b\n'):
    assert compare("capabilities", target=target) != rev
assert native("status")["compiler"] == str(CC)
assert native("status", "--json")["indexRevision"] == rev
for args in (["search"], ["search", " "], ["search", "q", "extra"], ["describe", "--json"],
             ["examples", "x"*4097], ["capabilities", "--target", "--json"],
             ["capabilities", "--target="], ["capabilities", "extra"], ["search", b"\xff"]):
    native(*args, status=2)
assert service.discovery("search", {"query": "--json"}) == native("search", "--json", "--", "--json")
for args in ({"query": "x", "root": "/"}, {"query": "x", "target": []}, {"query": "   "}):
    try:
        service.discovery("search", args)
        raise AssertionError(args)
    except ValueError:
        pass

with tempfile.TemporaryDirectory(prefix="c100 installed ") as tmp:
    root = Path(tmp)
    cc = root / "bin/c100"
    cc.parent.mkdir()
    shutil.copy(CC, cc)
    for part in ("examples", "std"):
        shutil.copytree(ROOT / part, root / part)
    (root / "tools").mkdir()
    native("capabilities", status=2, cc=cc)
    shutil.copy(ROOT / "tools/discover.c100", root / "tools")
    assert native("capabilities", "--json", cc=cc)["indexRevision"] == rev
    mixed_installation(root, cc)
    src = root / "std/math.c100"
    src.write_text(src.read_text().replace("pub ", "// Café\n// Second line\npub ", 1))
    changed = native("search", "math Second line", "--json", cc=cc)
    assert changed["indexRevision"] != rev
    assert changed["matches"][0]["documentation"].endswith("Café\nSecond line")
    sample = root / changed["matches"][0]["examples"][0]
    sample.write_text(sample.read_text() + "\n// edited\n")
    assert native("capabilities", "--json", cc=cc)["indexRevision"] != changed["indexRevision"]
    sample.write_text("module broken; i32 bad() { return missing; }")
    native("capabilities", status=2, cc=cc)
    sample.unlink()
    os.mkfifo(sample)
    native("capabilities", status=2, cc=cc)
print("Discovery, checked metadata, example references, revisions and freestanding CLI, LSP and MCP queries passed")
