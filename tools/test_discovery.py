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
from service import DISCOVERY, ROOT, documentation, query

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


data = catalogue()
rev = compare("capabilities")
for term in ("STD", "empty slice", "Copy...bytes", "!!!", "💡", "--target", "u32",
             "unicode UTF-8", "std.math", "Result", "a", "unmatched", " --json"):
    assert compare("search", query=term) == rev
for key in (*sorted(data[3]), "std.absent", "std", "--json"):
    assert compare("describe", id=key) == rev
for key in ("std", "std.math", "std.json", "std.stream", "std.slice.is_empty", "std.absent", "--"):
    assert compare("examples", id=key) == rev
for target in ("wasm32", "--json", 'a"b\n'):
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
print("Discovery, checked metadata, example references, revisions and Python-free queries passed")
