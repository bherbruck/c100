"""Independent test of the command planner from a trusted local release."""
from itertools import permutations, product
from pathlib import Path
import subprocess
import tarfile
import tempfile

BUILD = Path(__file__).resolve().parents[1] / "build"
NAME = "c100-ir-linux-x86_64"


def invoke(planner, data, expected):
    result = subprocess.run([planner], input=data, capture_output=True,
                            env={"PATH": ""}, timeout=10)
    assert result.returncode == expected and not result.stderr, (data, result)
    return result.stdout


def verify(planner):
    runs = 0
    for command in ("check", "lock", "build", "run"):
        for root, pin, debug, printing in product((False, True), repeat=4):
            if command == "lock" and pin:
                continue
            if command in ("check", "lock") and (debug or printing):
                continue
            flags = []
            if root:
                flags.append(["--root", "root"])
            if pin:
                flags.append(["--locked", "pin"])
            if command in ("build", "lock"):
                flags.append(["-o", "out"])
            if command in ("run", "build"):
                flags.append(["--opt", "0" if debug else "2"])
            if printing:
                flags.append(["--print-result"])
            for order in permutations(flags):
                args = [command, "source"] + [arg for pair in order for arg in pair]
                expected = [len(args)]
                for value in ("root", "pin", "out"):
                    expected.append(args.index(value) + 1 if value in args else 0)
                if command == "check":
                    expected.append(2 if pin else 1)
                elif command == "lock":
                    expected.extend([3, 11])
                else:
                    expected.extend([4 + int(pin) + 2 * int(printing), 8 if debug else 9,
                                     10, 12 if command == "run" else 11])
                data = ("\0".join(args) + "\0\0").encode()
                actual = invoke(planner, data, 0)
                assert list(map(int, actual.split())) == expected, (args, actual)
                runs += 1
    # Truncated and surplus data, prefixes, noncanonical levels, empty
    # paths and repeated selectors must never produce usable actions.
    for invalid in (
        b"", b"\0", b"build", b"check\0x\0", b"check\0x\0\0trailer",
        b"check\0x\0\0\0", b"run\0x\0--print-resultz\0\0",
        b"run\0x\0--opt\x0002\0\0", b"build\0x\0-o\0\0\0",
        b"lock\0x\0-o\0out\0--root\0dir\0--root\0other\0\0",
    ):
        assert invoke(planner, invalid, 2) == b"", invalid
    print(f"Direct command planner passed {runs} valid orders and invalid framing checks")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=BUILD) as folder:
        planner = Path(folder) / "planner"
        with tarfile.open(BUILD / (NAME + ".tar"), "r:") as archive:
            entry = archive.getmember(NAME + "/bin/c100-plan")
            assert entry.isfile() and entry.mode == 0o755
            planner.write_bytes(archive.extractfile(entry).read())
        planner.chmod(0o700)
        verify(planner)
