"""Clean C100-managed bootstrap and failure paths without Make or Python on PATH."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def invoke(root, env, expected=0):
    result = subprocess.run(["build/c100", "bootstrap"], cwd=root, env=env,
                            timeout=120, capture_output=True)
    assert result.returncode == expected, (result.returncode, result.stdout, result.stderr)
    assert not list((root / "build").glob(".bootstrap-*"))
    return result


with tempfile.TemporaryDirectory(prefix="stage test ") as temp:
    root = Path(temp)
    for folder in ("bootstrap", "runtime", "compiler"):
        shutil.copytree(ROOT / folder, root / folder)
    (root / "build").mkdir()
    for name in ("c100", "host.o"):
        shutil.copy2(ROOT / "build" / name, root / "build")
    commands = root / "commands"
    commands.mkdir()
    for name in ("as", "ld"):
        (commands / name).symlink_to(shutil.which(name))
    clang = shutil.which(os.environ.get("C100_CLANG") or "clang")
    assert clang
    env = dict(os.environ, PATH=str(commands), C100_CLANG=str(Path(clang).resolve()))
    invoke(root, env)
    outputs = [root / "build" / f"stage{i}" for i in range(1, 4)]
    saved = [p.read_bytes() for p in outputs]
    assert saved[1] == saved[2] and saved[1]
    # Simulate a backend which succeeds but changes just one stage.
    wrapper = commands / "compiler with spaces"
    wrapper.write_text('''#!/bin/sh
"$REAL_CLANG" "$@" || exit 2
for arg in "$@"; do
    case "$arg" in
        */.c100-seed-*/program)
            if [ ! -f marker ]; then
                : > marker
                printf x >> "$arg"
            fi ;;
    esac
done
''')
    wrapper.chmod(0o755)
    mismatch = invoke(root, dict(env, C100_CLANG=str(wrapper), REAL_CLANG=env["C100_CLANG"]), 2)
    assert b"fixed point failed" in mismatch.stderr, mismatch
    assert saved == [p.read_bytes() for p in outputs]
    (root / "compiler/seed.c100").write_text("module seed; i32 main(){return missing;}")
    invoke(root, env, 1)
    assert saved == [p.read_bytes() for p in outputs]
    invoke(root, dict(env, C100_CLANG="/missing/c100-clang"), 2)
    assert saved == [p.read_bytes() for p in outputs]
print("C100 bootstrap passed fixed-point, backend failure and source rejection checks")
