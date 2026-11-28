"""Install an unmodified, pinned portable Blender release; never called by model tools."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import tempfile
import zipfile

VERSION = "5.3.0"
BASE = f"blender-{VERSION}-windows-x64"
URL = f"https://download.blender.org/release/Blender5.3/{BASE}.zip"
SHA256 = "3ac567a63d59d9934f7b9213bfb27ba05760e1fb366f8f55c381573ec3eabfa8"


def install(archive=None):
    root = Path(__file__).resolve().parent
    dest = root / BASE
    if dest.exists():
        if not (dest / "blender.exe").is_file():
            raise ValueError(f"Incomplete installation: {dest}")
        print(f"Keeping existing installation: {dest}")
        return
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        if not archive:
            archive = Path(tmp) / "release.zip"
            print(f"Downloading {URL}", flush=True)
            subprocess.run(["curl.exe", "--fail", "--location", "--silent", "--show-error",
                            "--retry", "2", "--max-time", "900", "--output", str(archive), URL], check=True)
        with Path(archive).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA256:
                raise ValueError("Blender archive SHA-256 mismatch; nothing installed.")
        with zipfile.ZipFile(archive) as release:
            release.extractall(tmp)
        (Path(tmp) / BASE).rename(dest)
        print(f"Installed {dest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Optional previously downloaded official ZIP")
    install(parser.parse_args().archive)
