"""Check the built app's active Mach-O slices with the runner's Apple tools."""
import os
from pathlib import Path
import platform
import re
import subprocess
import sys


MACH_O = {bytes.fromhex(magic) for magic in (
    "feedface", "cefaedfe", "feedfacf", "cffaedfe",
    "cafebabe", "bebafeca", "cafebabf", "bfbafeca",
)}


def deployment_targets(binary, arch):
    output = subprocess.check_output(
        ["otool", "-arch", arch, "-l", str(binary)], text=True
    )
    for command in re.split(r"^Load command \d+\s*$", output, flags=re.MULTILINE):
        if "cmd LC_BUILD_VERSION" in command:
            field = "minos"
        elif "cmd LC_VERSION_MIN_MACOSX" in command:
            field = "version"
        else:
            continue
        version = re.search(rf"^\s*{field}\s+(\d+(?:\.\d+)*)\s*$", command, re.MULTILINE)
        if version is None:
            raise ValueError(f"Cannot read {field} in {binary}")
        yield tuple(map(int, version[1].split(".")))


def check(app):
    arch = platform.machine()
    # SciPy's macosx_12_0_arm64 wheel contains 12.3 load commands.
    limit = (12, 3, 0) if arch == "arm64" else (12, 0, 0)
    launcher = app / "Contents" / "MacOS" / "HelioLoop-Device"
    checked = set()
    failures = []
    for directory, _, files in os.walk(app):
        for name in files:
            binary = Path(directory) / name
            if binary.is_symlink():
                continue
            with binary.open("rb") as stream:
                if stream.read(4) not in MACH_O:
                    continue
            versions = list(deployment_targets(binary, arch))
            if not versions or max(versions) > limit:
                failures.append((binary.relative_to(app), versions))
            checked.add(binary)
    if launcher not in checked or failures:
        raise SystemExit(f"Monterey target check failed. Launcher checked: "
                         f"{launcher in checked}. Incompatible binaries: {failures}")
    print(f"Checked {len(checked)} bundled {arch} binaries against macOS "
          f"{limit[0]}.{limit[1]}.")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
