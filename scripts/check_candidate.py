"""Build and test an isolated release. Only --promote updates packages and SHA256SUMS.txt."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from build_packages import ROOT, build


def checksums(directory):
    archives = sorted(directory.glob("*.zip"))
    if len(archives) != 3:
        raise ValueError("Expected three candidate ZIPs")
    return [
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  packages/{directory.name}/{path.name}".encode()
        for path in archives
    ]


def promote(directory, rows, root):
    target = root / "packages" / directory.name
    manifest = root / "SHA256SUMS.txt"
    if checksums(directory) != rows:
        raise ValueError("Candidate changed during validation")
    exists = target.exists()
    if exists:
        files = {path.name for path in directory.iterdir()}
        if files != {path.name for path in target.iterdir()} or any(
                (directory / name).read_bytes() != (target / name).read_bytes() for name in files):
            raise FileExistsError(f"Existing artifacts differ: {target}. Bump the version.")

    original = manifest.read_bytes()
    missing = []
    for row in rows:
        key = row.split(b"  ", 1)[1]
        matches = [line for line in original.splitlines() if line.endswith(b"  " + key)]
        if not matches:
            missing.append(row)
        elif matches != [row]:
            raise FileExistsError(f"Conflicting checksum or duplicate: {key.decode()}")

    # Prepare both changes on the same filesystem before touching released files.
    staged = directory.parent / "updated-sums.txt"
    if missing:
        nl = b"\r\n" if original.endswith(b"\r\n") else b"\n"
        separator = nl if original and not original.endswith(b"\n") else b""
        staged.write_bytes(original + separator + nl.join(missing) + nl)
    if not exists:
        directory.rename(target)
    try:
        if manifest.read_bytes() != original:
            raise RuntimeError("SHA256SUMS.txt changed while promoting")
        if missing:
            staged.replace(manifest)
    except BaseException:
        if not exists:
            target.rename(directory)
        raise


def check(publish=False):
    version = json.loads((ROOT / "expert-config.json").read_text(encoding="utf-8"))["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError(f"Invalid release version: {version}")
    with TemporaryDirectory(dir=ROOT, prefix=".candidate-") as tmp:
        candidate = Path(tmp)
        directory = candidate / "packages" / ("v" + version)
        build(directory)
        rows = checksums(directory)
        (candidate / "SHA256SUMS.txt").write_bytes(b"\n".join(rows) + b"\n")
        subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-s", "tests", "-q"],
            env=dict(os.environ, NEV_CANDIDATE_ROOT=tmp), cwd=ROOT, check=True,
        )
        if publish:
            promote(directory, rows, ROOT)
        result = "promoted locally" if publish else "checked only"
        print(f"v{version}: 3 ZIPs, skill parity and offline tests passed ({result}). WorkBuddy runtime untested.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--promote", action="store_true", help="Save validated packages and merge checksums")
    try:
        check(parser.parse_args().promote)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Candidate failed: {exc}")
