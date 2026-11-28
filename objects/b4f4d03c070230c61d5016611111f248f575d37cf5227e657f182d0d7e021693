"""Reusable WebVTT sidecars for local speech edits (no model or network imports)."""
from pathlib import Path
import re

from .workspace.sandbox import WorkspaceError

MEDIA = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.mp3', '.wav', '.m4a', '.ogg', '.flac'}
SETUP = 'Run setup-whisper.bat once to install the optional local Whisper CPU runtime and multilingual base model.'
MAX_BYTES = 32 * 1024 * 1024


def ready(runtime):
    try:
        return all((runtime / 'whisper' / name).is_file() for name in
                   ('whisper-cli.exe', 'whisper.dll', 'ggml.dll', 'ggml-cpu.dll', 'ggml-base.dll', 'ggml-base.bin'))
    except OSError:
        return False  # an inaccessible optional runtime must not disable the other video tools


def configure(request, relative_path):
    if len(request.inputs) != 1 or Path(relative_path(request.inputs[0])).suffix.lower() not in MEDIA:
        raise WorkspaceError('Transcription needs exactly one workspace audio or video file.')
    suffix = '.words.vtt' if request.timing == 'word' else '.transcript.vtt'
    request.output = relative_path(request.output or (request.inputs[0] + suffix))
    if Path(request.output).suffix.lower() != '.vtt':
        raise WorkspaceError('Transcript output must be a workspace .vtt file.')


def cache_note(digest, request):
    return f'NOTE local-whisper/1 whisper.cpp-1.8.3/base sha256={digest} language={request.language} timing={request.timing}'


def cached_text(path, note):
    if path.stat().st_size > MAX_BYTES:
        return None
    try:
        with path.open(encoding='utf-8-sig') as src:
            if [src.readline(512).rstrip() for _ in range(3)] != ['WEBVTT', '', note]:
                return None
            return 'WEBVTT\n\n' + note + '\n' + src.read()
    except UnicodeError:
        return None


def shifted(stamp, offset_ms):
    hour, minute, sec, ms = map(int, re.split('[:.]', stamp))
    total = max(0, ((hour * 60 + minute) * 60 + sec) * 1000 + ms + offset_ms)
    sec, ms = divmod(total, 1000)
    minute, sec = divmod(sec, 60)
    hour, minute = divmod(minute, 60)
    return f'{hour:02}:{minute:02}:{sec:02}.{ms:03}'


def finish(raw, note, offset_ms):
    if not raw.is_file() or raw.stat().st_size > MAX_BYTES:
        raise WorkspaceError('Whisper did not return a supported transcript.')
    text = raw.read_text(encoding='utf-8-sig')
    header, separator, cues = text.partition('\n\n')
    if header != 'WEBVTT' or not separator:
        raise WorkspaceError('Whisper returned an invalid WebVTT transcript.')
    if offset_ms:
        stamp = r'(\d+:\d{2}:\d{2}\.\d{3})'
        cues = re.sub(rf'^{stamp} --> {stamp}$',
                      lambda m: shifted(m[1], offset_ms) + ' --> ' + shifted(m[2], offset_ms), cues, flags=re.M)
    return f'WEBVTT\n\n{note}\n\n{cues}'


def model_excerpt(path, limit=32000):
    # Only include the transcript once, in the tool reply, never in polled job lists.
    with path.open(encoding='utf-8') as src:
        for _ in range(4):  # header and cache note
            src.readline()
        cues = src.read(limit + 1)
    return {'content': cues[:limit].rstrip(), 'truncated': len(cues) > limit}
