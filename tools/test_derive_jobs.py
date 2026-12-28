"""Exercise in-memory proof construction, independent replay and mixed live gates."""
import json
import os
from pathlib import Path
import shutil
import tempfile

from test_live_certificate import BASE, UPDATE, CC, IO_ERROR, REJECTED, issue, run, start
from test_proof_jobs import quit_session, wait


def derived(reply, rev):
    assert reply["ok"] and reply["revision"] == rev, reply
    assert reply["activeCertificate"] == dict(function="midpoint", status="checked",
                                              revision=rev, evidence="derived", scope="typed-ast")


def invalid_args():
    src.write_text(BASE)
    for args in [("--derive-cert",), (*flags, *flags), ("--derive-cert", "3bad"),
                 (*flags, "--require-cert", "midpoint", cert),
                 ("--require-cert", "midpoint", cert, *flags),
                 tuple(x for i in range(17) for x in ("--derive-cert", f"f{i}"))]:
        run("live", src, *args, status=2)
    for cmd in ("watch", "run", "check", "build"):
        run(cmd, src, *flags, status=2)
    run("watch", src, "--call", "midpoint", *flags, status=2)
    failure = json.loads(run("live", src, "--derive-cert", "tick", status=1))
    assert failure["error"] == REJECTED and failure["revision"] == 0, failure


def construction(native):
    src.write_text(BASE)
    env = os.environ.copy() if native else dict(os.environ, PATH="")
    with start("live", src, *flags, *(["--native"] if native else []), env=env) as (proc, read):
        derived(read(), 1)
        handle = read("handle midpoint")["handle"]
        call = "call " + handle + " 40 46"
        src.write_text(UPDATE)
        derived(read("prepare 1"), 1)
        assert read(call)["value"] == 43
        wait(read, 1)
        assert read(call)["value"] == 43
        derived(read("commit 1"), 2)
        assert read(call)["value"] == 42 and read("call tick 1")["value"] == 5
        # Type-correct and safe, outside the selected quotient rule.
        src.write_text(BASE.replace("a + (b - a) / 2", "a"))
        derived(read("prepare 2"), 2)
        wait(read, 2, "rejected")
        fail = read("commit 2")
        assert fail["error"] == REJECTED and fail["failedCertificate"] == "midpoint"
        assert read(call)["value"] == 42
        src.write_text(BASE)
        derived(read("prepare 2"), 2)
        wait(read, 3)
        src.write_text(UPDATE)
        assert read("commit 3")["error"] == "stale inputs"
        assert read(call)["value"] == 42
        src.write_text(BASE)
        derived(read("reload 2"), 3)
        assert read(call)["value"] == 43
        quit_session(proc)
    assert set(root.iterdir()) == {src}


def changed_constructor():
    cc = root/"copy/build/c100"
    cc.parent.mkdir(parents=True)
    shutil.copy2(CC, cc)
    tool = root/"copy/tools/derive.c100"
    tool.parent.mkdir()
    for name in ("cert.c100", "derive.c100"):
        shutil.copy2(CC.parents[1]/"tools"/name, tool.parent)
    original = tool.read_text()
    malicious = original.replace("io_offer(4, 1, 1, 1)", "io_offer(4, 1, 1, 0)")
    assert malicious != original
    src.write_text(BASE)
    with start("live", src, *flags, cc=cc) as (proc, read):
        derived(read(), 1)
        src.write_text(UPDATE)
        derived(read("prepare 1"), 1)
        tool.write_text(malicious)
        wait(read, 1)
        assert read("commit 1")["error"] == "stale inputs"
        # Correct row count and a success code cannot bypass independent replay.
        derived(read("prepare 1"), 1)
        tool.write_text(original)
        wait(read, 2, "rejected")
        assert read("commit 2")["error"] == REJECTED
        tool.unlink()
        assert read("prepare 1")["error"] == IO_ERROR
        assert read("reload 1")["error"] == IO_ERROR
        assert read("call tick 1")["value"] == 2
        tool.write_text(original)
        derived(read("prepare 1"), 1)
        wait(read, 3)
        derived(read("commit 3"), 2)
        quit_session(proc)


def shared():
    # The file-backed member's failure must block the whole mixed set.
    extra = BASE[BASE.index("#pure"):BASE.index("i32 tick")].replace("midpoint", "second")
    src.write_text(BASE + extra)
    original = issue(src, cert)
    other = ("--derive-cert", "second")
    exact = ("--require-cert", "midpoint", cert)
    for args in ((*exact, *other), (*other, *exact)):
        name = f"mixed-{os.getpid()}"

        def client(*args):
            return json.loads(run("client", name, *args))

        with start("serve", src, "--session", name, *args) as (proc, read):
            assert read()["ok"]
            cert.write_bytes(original[:-1])
            assert client("prepare", "1")["ok"]
            cert.write_bytes(original)
            wait(client, 1, "rejected")
            answer = client("commit", "1")
            assert answer["failedCertificate"] == "midpoint" and answer["revision"] == 1
            assert client("prepare", "1")["ok"]
            wait(client, 2)
            result = client("commit", "2")
            assert result["ok"] and result["revision"] == 2, result
            checked = result["activeCertificates"]
            assert {x["function"]: x.get("evidence") for x in checked} == {
                "midpoint": None, "second": "derived"}
            assert cert.read_bytes() == original
            assert client("stop")["ok"] and proc.wait(timeout=10) == 0


with tempfile.TemporaryDirectory(prefix="derived proofs ") as directory:
    root = Path(directory)
    src, cert = root/"sample.c100", root/"sample.cert"
    flags = ("--derive-cert", "midpoint")
    invalid_args()
    construction(False)
    construction(True)
    changed_constructor()
    shared()
print("Checked in-memory derivation, independent replay, stale constructors and mixed publication")
