"""One-shot, offline CPU narration using read-only app-owned runtimes."""
import asyncio
from pathlib import Path
import sys
import wave

from . import config, execution
from .workspace.sandbox import WorkspaceError

ROOT = config.APP_ROOT / "runtime/narration"
PHONON_REV = "8f7a37c94a4c58b04c8287300c53f11d2e208eae"
SLOT = asyncio.Semaphore(1)
SETUP = "Use install.bat and select the desired CPU voice, or import a prepared offline runtime with setup-narration.bat --source PATH."


def available():
    return {
        "phonon": (ROOT / "phonon/ptts.exe").is_file() and
                  all((ROOT / "phonon/hub/models--gradium--phonon-31m-en/snapshots" / PHONON_REV / name).is_file()
                      for name in ("model.q8.gguf", "default-voice.safetensors", "tokenizer.json", "config.json")),
        "scylla": all((ROOT / "scylla" / name).is_file() for name in
                      ("litert/manifest.json", "packages/scyllasband/cli.py", f"python-{sys.version_info.major}.{sys.version_info.minor}")),
    }


def options(request, settings):
    if not request.text.strip() or "\0" in request.text:
        raise WorkspaceError("Provide non-empty narration text for one scene.")
    if Path(request.output).suffix.lower() != ".wav":
        raise WorkspaceError("Choose an explicit workspace .wav output for narration.")
    language = "en" if request.language == "auto" else request.language
    if language not in {"en", "de"}:
        raise WorkspaceError("Video narration currently supports English (en) and German (de).")
    customized = any(value is not None for value in
                     (request.voice, request.quality, request.pace, request.intensity, request.pitch))
    engine = request.engine
    if engine == "auto":
        engine = "scylla" if language == "de" or customized else "phonon"
    if engine == "phonon":
        if language != "en" or customized:
            raise WorkspaceError("Phonon uses its default English voice. Select Scylla for German, character voices or delivery controls.")
        return {"engine": engine, "language": language, "voice": "default"}
    return {"engine": engine, "language": language, "voice": request.voice or settings.scylla_voice,
            "quality": request.quality or settings.scylla_quality,
            "pace": settings.scylla_pace if request.pace is None else request.pace,
            "intensity": request.intensity or 0, "pitch": request.pitch or 0}


async def generate(request, settings, work):
    opts = options(request, settings)
    engine = opts["engine"]
    if not available()[engine]:
        raise WorkspaceError(f"{engine.capitalize()} is not installed for this runtime. {SETUP}")
    root = ROOT / engine
    if engine == "phonon":
        # The directory loader canonicalizes Windows paths, unavailable inside MXC.
        # The pinned, offline hub loader reads only the installed snapshot.
        command = [str(root / "ptts.exe"), "--model", f"hf://gradium/phonon-31m-en@{PHONON_REV}", "--device", "cpu",
                   "--threads", "4", "--weights", "model.q8.gguf", "--lang", "en",
                   "-o", "narration.wav", "--", request.text.strip()]
    else:
        (work / "line.txt").write_text(request.text.strip(), encoding="utf-8")
        locale = ("de" if opts["language"] == "de" else
                  "en_gb" if opts["voice"] in {"ink", "orpheus", "tuesday"} else "en_us")
        detailed = opts["quality"] == "detailed"
        # Do not activate a venv, import app packages or run the upstream first-run installer.
        entry = "import sys;sys.path.insert(0,sys.argv.pop(1));from scyllasband.cli import main;sys.exit(main())"
        command = [sys._base_executable, "-I", "-B", "-S", "-c", entry, str(root / "packages"),
                   "speak", "--bundle", str(root / "litert"), "--engine", "python", "--backend", "litert",
                   "--compute-units", "cpu", "--threads", "4", "--voice", opts["voice"], "--language", locale,
                   "--sampler", "heun" if detailed else "euler", "--steps", "8" if detailed else "4",
                   "--pace", str(opts["pace"]), "--intensity", str(opts["intensity"]), "--pitch", str(opts["pitch"]),
                   "--seed", "42", "--no-progress", "-o", "narration.wav", "--file", "line.txt"]
    payload = execution.mxc_request(command, work, work.parent / "home", [root], settings.video_timeout_seconds)
    payload["environment"].update(HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES="-1", HF_HUB_DISABLE_TELEMETRY="1",
                                  OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="4", RAYON_NUM_THREADS="4")
    if engine == "phonon":
        payload["environment"].update(HF_HUB_CACHE=str(root / "hub"), HF_HUB_DISABLE_IMPLICIT_TOKEN="1")
    async with SLOT:
        result = await execution.launcher_request({"request": payload, "output_limit": 6000}, settings.video_timeout_seconds + 20)
    if not result.get("ok"):
        raise WorkspaceError(f"{engine} narration failed: " + str(result.get("stderr") or result.get("error") or result.get("exit_code")))
    path = work / "narration.wav"
    execution.no_links(work, path)
    with wave.open(str(path), "rb") as wav:
        frames, rate = wav.getnframes(), wav.getframerate()
        if rate != 24000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2 or frames == 0:
            raise WorkspaceError("Narrator returned an unexpected or empty WAV.")
    return {**opts, "narration_path": request.output, "duration_seconds": frames / rate, "sample_rate": rate}
