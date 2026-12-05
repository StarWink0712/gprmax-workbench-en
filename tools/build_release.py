"""Build a locked installer ZIP, Python distributions and SHA-256 checksums."""

import argparse
import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist"))
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[1]
    version = tomllib.loads((project / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    output = args.output.resolve()
    uv = shutil.which("uv")
    if not uv:
        candidate = Path.home() / ".local/bin" / ("uv.exe" if os.name == "nt" else "uv")
        if candidate.is_file():
            uv = str(candidate)
    if not uv:
        raise SystemExit("uv is required; run scripts/install first.")
    with tempfile.TemporaryDirectory(prefix="gpr-release-") as directory:
        staging = Path(directory)
        # uv output stays intact; the caller can capture a complete build log.
        subprocess.run([uv, "build", "--out-dir", str(staging)], cwd=project, check=True)
        sdists = list(staging.glob("*.tar.gz"))
        wheels = list(staging.glob("*.whl"))
        if len(sdists) != 1 or len(wheels) != 1:
            raise RuntimeError("Expected exactly one wheel and one source distribution")
        installer = staging / f"gprmax-workbench-en-{version}-install.zip"
        with tarfile.open(sdists[0], "r:gz") as archive, zipfile.ZipFile(
            installer, "w", zipfile.ZIP_DEFLATED, compresslevel=9
        ) as package:
            for member in sorted(archive.getmembers(), key=lambda item: item.name):
                if member.isdir():
                    continue
                path = PurePosixPath(member.name)
                if not member.isfile() or path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
                    raise RuntimeError(f"Unsafe source distribution entry: {member.name}")
                name = PurePosixPath(f"gprmax-workbench-en-{version}", *path.parts[1:]).as_posix()
                entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                entry.external_attr = (0o100000 | member.mode) << 16
                package.writestr(entry, archive.extractfile(member).read())
        artifacts = [wheels[0], sdists[0], installer]
        sums = staging / "SHA256SUMS"
        sums.write_text("".join(
            f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
            for path in sorted(artifacts)
        ), "ascii")
        artifacts.append(sums)
        output.mkdir(parents=True, exist_ok=True)
        if any((output / path.name).exists() for path in artifacts):
            raise SystemExit("Output artifacts already exist; choose an empty output directory.")
        for artifact in artifacts:
            shutil.copy2(artifact, output / artifact.name)
            print(output / artifact.name)


if __name__ == "__main__":
    main()
