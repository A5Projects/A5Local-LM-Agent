"""User-run offline import of the tested Windows audition into private app runtimes."""
import argparse
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory


def install(source, target, engine):
    if target.exists():
        print(f"Keeping existing {target}")
        return
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / engine
        stage.mkdir()
        if engine == "phonon":
            binary = source / "phonon/bin/ptts-0.7.1-x86_64-pc-windows-msvc"
            for name in ("ptts.exe", "LICENSE-APACHE", "LICENSE-MIT"):
                shutil.copy2(binary / name, stage)
            model = stage / "hub/models--gradium--phonon-31m-en/snapshots/8f7a37c94a4c58b04c8287300c53f11d2e208eae"
            model.mkdir(parents=True)
            for name in ("LICENSE", "README.md", "config.json", "generation_config.json", "model.q8.gguf",
                         "default-voice.safetensors", "processor_config.json", "tokenizer.json",
                         "tokenizer_config.json", "tokenizer.model"):
                shutil.copy2(source / "phonon/model" / name, model)
        else:
            venv = source / ".venv"
            version = f"{sys.version_info.major}.{sys.version_info.minor}"
            if not any(line.startswith(f"version = {version}.") for line in (venv / "pyvenv.cfg").read_text().splitlines()):
                raise ValueError("Scylla needs audition packages for the same Python major/minor as the app.")
            shutil.copytree(venv / "Lib/site-packages", stage / "packages", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copytree(source / "models/litert", stage / "litert")
            for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                if (source / "scyllasband" / name).is_file():
                    shutil.copy2(source / "scyllasband" / name, stage)
            (stage / f"python-{version}").touch()
        stage.rename(target)
        print(f"Installed {target}")


if __name__ == "__main__":
    app = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Prepared audition directory (required only to import a missing engine)")
    parser.add_argument("--engine", choices=["both", "phonon", "scylla"], default="both")
    args = parser.parse_args()
    root = app / "runtime/narration"
    root.mkdir(exist_ok=True)
    for engine in (("phonon", "scylla") if args.engine == "both" else (args.engine,)):
        if not (root / engine).exists() and not (args.source and args.source.is_dir()):
            parser.exit(1, f"Missing {engine}. Run setup-narration.bat --source PATH with a prepared audition directory; no models downloaded.\n")
        install(args.source.resolve() if args.source else None, root / engine, engine)
