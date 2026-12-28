"""Independent coverage check for docs/implementation.md. No Git or build required."""

import os
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
NATIVE = re.compile(r"\.(?:c|h|cc|cpp|cxx|rs|hpp|hh|hxx|inc|s|asm|ll|bc|o|a|so(?:\.\d+)*)$", re.I)
LAUNCH = re.compile(r"\b(?:posix_spawnp?|spawn_tool|v?fork|exec[lv]p?e?|system|popen|dlopen|dlmopen)\s*\(")
ROLES = {"Port", "Host", "Test", "C100", "Output"}


def sources(root):
    """Scan actual sources so even an unlisted new C file needs an owner."""
    result = {"Makefile", "bootstrap/stage0.sh", "examples/gunzip.c100"}
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(set(dirs) - {".git", "__pycache__", ".pytest_cache", ".c100-cache"})
        if Path(directory) == root and "build" in dirs:
            dirs.remove("build")
        for name in files:
            path = (Path(directory) / name).relative_to(root)
            if NATIVE.search(name) or (
                path.suffix == ".c100" and path.parts[0] in {"compiler", "std", "tools", "bootstrap", "runtime"}
            ):
                result.add(path.as_posix())
    return result


def tables(text):
    """Read just the two attribution tables, independent of their row order."""
    components, sites = {}, set()
    for row in text.splitlines():
        if not row.startswith("|") or row.startswith(("| ---", "| Directory |", "| C source |")):
            continue
        fields = [field.strip() for field in row.strip("|").split("|")]
        if len(fields) == 2:
            site = fields[0].strip("`")
            if not fields[1] or site in sites:
                raise ValueError(f"Missing or duplicate process attribution: {row}")
            sites.add(site)
        elif len(fields) == 4:
            folder, names, role, action = fields
            names = names.strip("`").split()
            if not names or not action or role not in ROLES:
                raise ValueError(f"Incomplete component assignment: {row}")
            for name in names:
                path = (Path(folder) / name).as_posix()
                if path in components:
                    raise ValueError(f"Duplicate inventory entry: {path}")
                if ((role == "Output") != path.startswith("build/") or
                        (role == "C100") != path.endswith(".c100")):
                    raise ValueError(f"Incorrect role {role} for {path}")
                components[path] = role
        else:
            raise ValueError(f"Malformed attribution row: {row}")
    return set(components), sites


def compare(label, actual, documented):
    missing = sorted(actual - documented)
    stale = sorted(documented - actual)
    if missing or stale:
        raise ValueError(f"{label}: unassigned {missing}, stale {stale}")


def check(root):
    components, sites = tables((root / "docs/implementation.md").read_text())
    files = sources(root)
    # The package inventory owns membership. Only its installed build
    # products and the files attributed in the implementation guide matter.
    manifest = {line[2:] for line in (root / "tools/distribution.txt").read_text().splitlines()}
    products = {s for s in manifest if s.startswith("build/")}
    compare("Components", files | products, components)
    for path in sorted(files):
        if not (root / path).is_file() or path not in manifest:
            raise ValueError(f"Missing source or package entry: {path}")
    # Direct C call spellings trigger a review of process and loader sites.
    called = {s for s in files if s.lower().endswith((".c", ".cc", ".cpp", ".cxx"))
              and LAUNCH.search((root / s).read_text())}
    compare("Process and loader sites", called, sites)
    print(f"Attributed {len(files)} source files, {len(products)} products and {len(sites)} launcher or loader sites")


if __name__ == "__main__":
    check(ROOT)
