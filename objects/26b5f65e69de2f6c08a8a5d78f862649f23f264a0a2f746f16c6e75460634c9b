"""User-run installer. Model tools never download executables or weights."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
DEST = ROOT / "whisper"
RELEASE = "https://github.com/ggml-org/whisper.cpp/releases/download/v1.8.3/whisper-bin-x64.zip"
ZIP_SHA = "d824b1e37599f882b396e73f1ee0bfd5d0529f700314c48311dcbd00b803321d"
MODEL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.bin"
MODEL_SHA = "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"


def download(url, path, sha):
    print(f"Downloading {path.name} ...", flush=True)
    subprocess.run(["curl.exe", "--fail", "--location", "--proto", "=https", "--proto-redir", "=https",
                    "--retry", "2", "--connect-timeout", "30", "--output", str(path), url], check=True)
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != sha:
            raise ValueError(f"Checksum mismatch for {path.name}; nothing installed.")


def main():
    if all((DEST / name).is_file() for name in
           ("whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-cpu.dll", "ggml-base.dll", "ggml-base.bin")):
        print("Optional Whisper runtime already present.")
        return
    if DEST.exists():
        raise ValueError(f"Incomplete installation. Move {DEST} aside before retrying.")
    with tempfile.TemporaryDirectory(prefix="whisper-setup-", dir=ROOT) as tmp:
        stage = Path(tmp) / "install"
        stage.mkdir()
        archive = Path(tmp) / "whisper-bin-x64.zip"
        download(RELEASE, archive, ZIP_SHA)
        with ZipFile(archive) as zf:
            exe, = [p for p in zf.namelist() if Path(p).name == "whisper-cli.exe"]
            for member in zf.namelist():
                p = Path(member)
                if member == exe or (p.parent == Path(exe).parent and p.suffix.lower() == ".dll"):
                    with zf.open(member) as src, (stage / p.name).open("xb") as dst:
                        shutil.copyfileobj(src, dst)
        download(MODEL, stage / "ggml-base.bin", MODEL_SHA)
        # Python's temporary directory has a private Windows ACL. Publish through
        # a regular sibling so the installed runtime inherits the app directory's
        # permissions (including read access for the contained worker).
        candidate = ROOT / ("whisper-install-" + uuid.uuid4().hex)
        candidate.mkdir()
        try:
            for item in stage.iterdir():
                shutil.copyfile(item, candidate / item.name)
            candidate.rename(DEST)
        finally:
            if candidate.exists():
                shutil.rmtree(candidate)
    print("Installed local Whisper (CPU, multilingual base). No network needed during transcription.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit(f"Whisper setup failed: {exc}")
