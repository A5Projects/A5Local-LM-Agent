"""Install the pinned Godot engine. Accept a verified offline EXE or official ZIP."""
import argparse
import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile, BadZipFile

ROOT = Path(__file__).resolve().parent
NAME = "Godot_v4.7.2-stable_win64.exe"
SHA = "ab1824f85bfd8e0e4128182c000c4003a3e042245b2967848d089b2a04b22424"
ZIP_SHA = "731980f9608d61333e5baf54a2ef17210acc7a538446c0cb9969f002aca1e953"
URL = f"https://github.com/godotengine/godot-builds/releases/download/4.7.2-stable/{NAME}.zip"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(source=None, root=ROOT):
    dest = root / "bin" / NAME
    if source is None and dest.is_file() and digest(dest) == SHA:
        return dest
    with tempfile.TemporaryDirectory(dir=root) as temp:
        tmp = Path(temp)
        if source is None:
            source = tmp / (NAME + ".zip")
            print(f"Downloading pinned Godot from {URL}", flush=True)
            subprocess.run(["curl.exe","--fail","--location","--proto","=https","--proto-redir","=https",
                            "--retry","2","--max-time","600","--max-filesize","120000000","--output",str(source),URL], check=True)
        if source.suffix.lower() == ".zip":
            if digest(source) != ZIP_SHA:
                raise ValueError("Godot ZIP checksum mismatch. Existing installation unchanged.")
            staged = tmp / NAME
            with ZipFile(source) as archive, archive.open(NAME) as member, staged.open("wb") as out:
                shutil.copyfileobj(member,out)
        else:
            staged = tmp / NAME
            shutil.copyfile(source, staged)
        if digest(staged) != SHA:
            raise ValueError("Godot executable checksum mismatch. Existing installation unchanged.")
        dest.parent.mkdir(exist_ok=True)
        staged.replace(dest)
    return dest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", nargs="?", type=Path, help="Optional official Windows x64 ZIP or matching executable")
    try:
        print(f"Godot ready: {install(parser.parse_args().source)}")
    except (OSError, ValueError, BadZipFile, KeyError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Godot setup failed: {exc}\n")
