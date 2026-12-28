"""Execute each row in docs/certificate-coverage.md with the registered checker."""
import functools
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if not __debug__:
    raise SystemExit("Run this suite with Python assertions enabled.")
ROOT = Path(__file__).resolve().parents[1]
CC = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "build/c100").resolve()
DOC = ROOT / "docs/certificate-coverage.md"
MARKDOWN = DOC.read_text()
LEGACY = "slice-scan-v1"


def registry():
    # Read both the enum and table so an omitted initializer or a new spelling
    # cannot drop a family from this test without a failure.
    source = (ROOT / "bootstrap/certificate.c").read_text()
    enum = re.search(r"typedef\s+enum\s*\{([^{}]+)\}\s*Rule;", source)[1]
    ids = [item.strip() for item in enum.rstrip().rstrip(",").split(",")]
    table = source.split("static const RuleInfo rules[]={", 1)[1].split("\n};", 1)[0]
    entries = re.findall(r'^\s*\[([A-Z_]+)\]\s*=\s*\{\s*"([^"]+)"\s*,\s*"([^"]+)"\s*,\s*"([^"]*)"',
                         table, re.M)
    assert sorted(ids) == sorted(entry[0] for entry in entries), entries
    rules = {name: (profile, tag) for _, name, profile, tag in entries}
    assert len(rules) == len(entries)
    assert rules.pop("unsupported") == ("unsupported", "")
    return rules


def section(header):
    text = MARKDOWN.split(f"\n## {header}\n", 1)[1].split("\n## ", 1)[0]
    for link in re.findall(r"\[.*?\]\(([^)]+)\)", text):
        path, _, anchor = link.partition("#")
        doc = DOC.parent / path
        assert doc.is_file(), link
        if anchor:
            headings = re.findall(r"^#+ (.+)$", doc.read_text(), re.M)
            assert anchor in [h.lower().replace(" ", "-") for h in headings], link
    return text


def links(text):
    for name, path in re.findall(r"\[(\w+)\]\((\.\./[^)]+\.c100)\)", text):
        yield name, (DOC.parent / path).resolve().relative_to(ROOT)


def rows(header):
    table = [line for line in section(header).splitlines() if line.startswith("| ")]
    for line in table[2:]:
        assert line.endswith(" |"), line
        yield [cell.strip() for cell in line[1:-1].split("|")]


def matrix(rules):
    cases = {}
    for cell, claim, suite, source in rows("Coverage matrix"):
        rule = cell.strip("`")
        assert rule in rules and rule not in cases, rule
        assert claim and re.search(r"\(\.\./tools/test_\w+\.py\)", suite), rule
        case, = links(source)
        cases[rule] = case
    assert cases.keys() == rules.keys(), rules.keys() ^ cases.keys()
    text = section("Coverage matrix")
    assert f"{len(cases)-1} current issuance rules" in text
    assert f"For all {len(cases)}" in text
    assert len(set(cases.values())) == len(cases)
    return cases


def run(*args, status=0):
    p = subprocess.run([CC, *args], cwd=ROOT, capture_output=True, text=True,
                       env=dict(os.environ, PATH="", C100_CLANG="/no/compiler"), timeout=45)
    assert p.returncode == status, (args, p.returncode, p.stdout[:400], p.stderr[:400])
    return p.stdout


def report(*args, status=0):
    d = json.loads(run(*args, "--json", status=status))
    assert d["ok"] is (status == 0), d
    assert d["whole_program"] is False and d["native_code"] is False, d
    if status:
        assert not d.get("checked") and not d.get("conditional"), d
    return d


@functools.lru_cache(None)
def coverage(path):
    data = report("prove", path, "--certificate-coverage")
    assert data["scope"] == "root-source-functions"
    return {f["function"]: f for f in data["functions"]}


def exercise(directory, rule, name, path, profile, tag, other):
    proof = directory / f"{rule}.cert"
    if rule == LEGACY:
        proof.write_bytes("".join(json.loads((ROOT / "tests/replay/scan-v1.json").read_text())).encode("ascii"))
    else:
        issued = report("prove", path, "--certify", name, "-o", proof)
        assert issued == coverage(path)[name], (rule, path, issued)
    replay = report("replay-proof", path, name, proof)
    assert replay["certificate"] == "checked" and replay["checked"], replay
    assert (replay["rule"], replay["function"], replay["profile"]) == (rule, name, profile), replay
    assert replay["scope"] == "typed-ast"
    if rule == LEGACY:
        assert coverage(path)[name]["rule"] == "slice-scan-v2"
        assert not {"first-match", "absence", "prefix-exclusion"}.intersection(replay["checked"])
    else:
        assert issued == replay, (issued, replay)
    if rule == "slice-bisect-v2":
        c = replay["conditional"]
        assert c["assumption"] == "nondecreasing(a)" and "first-position" in c["checked"]
        assert set(c["checked"]).isdisjoint(replay["checked"])

    for required, code, state in ((rule, 0, "checked"), (other, 1, "rejected")):
        pin = report("check", path, "--require-cert", f"{name}@{required}", proof, status=code)
        assert pin["certificate"] == state and pin["requiredRule"] == required, pin

    data = proof.read_bytes()
    lines = data.decode("ascii").splitlines()
    assert lines[1].split()[:2] == ["profile", profile]
    assert lines[2] == f"rule {rule}"
    goals = next(line for line in lines if line.startswith("goals "))
    claims = goals[6:]
    bound = json.loads(claims) if claims.startswith("[") else claims.split()
    assert bound == replay["checked"], (rule, bound, replay["checked"])

    def reject(modified, expected):
        assert modified != data
        proof.write_bytes(modified)
        d = report("replay-proof", path, name, proof, status=1)
        assert d["certificate"] == "rejected" and d["rule"] == expected, d

    # A changed root claim must fail even with an untouched derivation.
    # A corrupt legacy header cannot select v1 replay, so the rejection
    # identifies the new rule reconstructed from the checked source.
    reject(data.replace(goals.encode(), goals.encode() + b" whole-program", 1),
           coverage(path)[name]["rule"])
    # Keep the rule, goal, dependencies and field count intact. Flip one
    # integer in the final root inference, within the evidence number syntax.
    fields = lines[-1].split()
    assert fields[0] == tag and len(fields) == 5, (rule, lines[-1])
    fields[-1] = str(int(fields[-1]) ^ 1)
    lines[-1] = " ".join(fields)
    reject(("\n".join(lines) + "\n").encode(), rule)


def unsupported(directory):
    spec = (ROOT / "spec/C100-Addendum-003.md").read_text()
    table = spec.split("| Domain | First obligations |", 1)[1].split("\n\n", 1)[0]
    domains = re.findall(r"^\| ([A-Z][^|]+) \|", table, re.M)
    actual, cases = [], set()
    for domain, gap, examples in rows("Uncovered obligations"):
        actual.append(domain)
        assert gap and list(links(examples)), domain
        for name, path in links(examples):
            case = (name, path)
            assert case not in cases
            cases.add(case)
            row = coverage(path)[name]
            assert row["certificate"] == "unsupported" and row["checked"] == [], row
            proof = directory / f"{name}.missing"
            info = report("prove", path, "--certify", name, "-o", proof, status=1)
            assert not proof.exists() and 0 <= row["start"] < row["end"]
            assert info == {k: v for k, v in row.items() if k not in ("start", "end")}, info
    assert sorted(actual) == sorted(domains) and domains, (actual, domains)
    path = Path("tests/replay/unsupported.c100")
    assert cases == {(name, path) for name in coverage(path)}
    return len(domains), len(cases)


def witness(directory):
    (name, path), = links(section("Replayable counterexample"))
    proof = directory / "unpublished"
    msg = report("prove", path, "--certify", name, "-o", proof, status=1)
    assert msg["certificate"] == "refuted" and msg["rule"] == "ieee-increment-v1", msg
    assert msg["diagnostics"][0]["code"] == "E0701" and not proof.exists()
    w = msg["witness"]
    assert (w["file"], w["function"]) == ("tools/rounding.c100", "replay_increment")
    command = ("eval", w["file"], w["function"], "--root", ".")
    args = w["args"]
    assert run(*command, *args).strip() == "1"
    args[-1] = str(int(args[-1]) ^ 1)
    assert run(*command, *args).strip() != "1"


def main():
    rules = registry()
    cases = matrix(rules)
    names = list(cases)
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        for rule, other in zip(names, names[1:] + names[:1]):
            exercise(directory, rule, *cases[rule], *rules[rule], other)
        domains, count = unsupported(directory)
        witness(directory)
    print(f"{len(rules)} replay rules ({len(rules)-1} issued, 1 legacy), wrong pins and "
          f"altered evidence rejected, {count} unsupported cases in {domains} domains, 1 refutation")


if __name__ == "__main__":
    main()
