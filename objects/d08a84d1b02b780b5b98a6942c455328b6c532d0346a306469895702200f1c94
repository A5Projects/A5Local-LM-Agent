"""Local video jobs: contained compilation/encoding and a private render browser."""
from __future__ import annotations

import asyncio
import base64
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Literal
import shutil
import socket
import uuid
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ConfigDict, Field

from . import blender_assets, config, db, execution, execution_changes, video_narration, video_transcript
from .execution_proxy import ExecutionProxy
from .video_server import VideoServer
from . import video_transition
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox

RUNTIME = config.APP_ROOT / 'runtime' / 'video'
VERSION = '4.0.543'
TASKS: dict[str, asyncio.Task] = {}
JOBS: dict[str, dict] = {}
LOCKS: dict[str, asyncio.Lock] = {}
SERVER: VideoServer | None = None
SLOTS = asyncio.Semaphore(2)


class VideoRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: str = Field(pattern=r'^(create|import_assets|inspect|preview|frame|render|probe|edit|frames|transcribe|narrate|blender_preview|blender_export|blender_look|godot_asset_preview|godot_asset_import|godot_playtest)$')
    scene: str = ''
    steps: list[str] = Field(default_factory=list,max_length=4)
    track_node: str = Field(default='', max_length=256)
    frames: int = Field(default=60,ge=1,le=600,strict=True)
    asset_id: str = ''
    scene_path: str = ''
    preview_id: str = ''
    view: Literal['front', 'rear', 'top'] | None = None
    project: str = 'video-project'
    entry: str = 'src/index.tsx'
    composition: str = ''
    input_props: dict = Field(default_factory=dict)
    frame: int = Field(default=0, ge=0)
    inputs: list[str] = Field(default_factory=list, max_length=100)
    output: str = ''
    operation: str = Field(default='trim', pattern=r'^(trim|concat|resize|mute|audio|add_audio|slideshow|subtitles)$')
    start: float = Field(default=0, ge=0, le=86400)
    duration: float | None = Field(default=None, gt=0, le=7200)
    width: int = Field(default=1280, ge=16, le=7680, multiple_of=2)
    height: int = Field(default=720, ge=16, le=7680, multiple_of=2)
    fps: int = Field(default=30, ge=1, le=120)
    seconds_per_image: float = Field(default=3, ge=0.1, le=60)
    times: list[float] = Field(default_factory=list, max_length=12)
    transition_start: float | None = Field(default=None, ge=0, le=86400)
    transition_duration: float | None = Field(default=None, gt=0, le=7200)
    language: str = Field(default='auto', pattern=r'^(auto|[a-z]{2,3})$', description='Spoken language code such as en or de; auto detects it.')
    timing: str = Field(default='segment', pattern=r'^(segment|word)$', description='Readable phrase cues by default; word for approximate fine cut points.')
    text: str = Field(default='', max_length=4000, description='Spoken text for one scene, not stage directions.')
    engine: Literal['auto', 'phonon', 'scylla'] = 'auto'
    voice: config.ScyllaVoice | None = None
    quality: config.ScyllaQuality | None = None
    pace: float | None = Field(default=None, ge=-2, le=2)
    intensity: float | None = Field(default=None, ge=-2, le=2)
    pitch: float | None = Field(default=None, ge=-2, le=2)


def storage():
    root = config.DATA_DIR / 'video'
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def job_path(identifier):
    if not isinstance(identifier, str) or len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
        raise WorkspaceError('Invalid video job identifier.')
    path = storage() / identifier
    execution.no_links(storage(), path)
    return path


def server():
    global SERVER
    if SERVER is None:
        SERVER = VideoServer()
    return SERVER


def runtime_status():
    browsers = sorted((RUNTIME / 'node_modules/.remotion').glob('**/chrome-headless-shell.exe'))
    required = [RUNTIME / 'node_modules/@remotion/renderer/package.json', RUNTIME / 'node_modules/ffmpeg-static/ffmpeg.exe',
                RUNTIME / 'node_modules/ffprobe-static/bin/win32/x64/ffprobe.exe', RUNTIME / 'bin/version.json', execution.LAUNCHER_NODE]
    missing = [str(p.relative_to(config.APP_ROOT)) for p in required if not p.is_file()]
    if not browsers:
        missing.append('Managed Remotion browser')
    return {'ready': not missing, 'version': VERSION, 'missing': missing,
            'whisper_ready': video_transcript.ready(RUNTIME), 'whisper_setup': video_transcript.SETUP,
            'narrators': video_narration.available(),
            'browser': str(browsers[0]) if browsers else '', 'sandbox': 'MXC; private local-only rendering browser',
            'setup': 'Run setup-video.bat once. Dependencies are never installed by model tools.'}


def save(job):
    path = job_path(job['id']) / 'job.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(job, indent=2), encoding='utf-8')
    os.replace(temporary, path)


def get(identifier, chat_id, settings):
    path = job_path(identifier)
    job = JOBS.get(identifier)
    if job is None:
        job = json.loads((path / 'job.json').read_text(encoding='utf-8'))
        if job['status'] in {'queued', 'running'}:
            job.update(status='interrupted', error='App stopped before this job finished. Start it again; no unfinished output was published.')
        job.pop('preview_url', None)
        job.pop('preview_token', None)
        JOBS[identifier] = job
    if job['chat_id'] != chat_id or os.path.normcase(job['workspace']) != os.path.normcase(str(Path(settings.workspace_root).resolve())):
        raise WorkspaceError('Video job belongs to another chat or workspace.')
    publication = job.get('result', {}).get('execution_id')
    if publication:
        manifest = execution_changes.load_manifest(settings, publication, chat_id)
        action = job['result'].get('pending_action')
        current = db.get_pending_action(action['id']) if action else None
        pending = current if current and current['status'] == 'pending' else None
        job['result'].update(execution_changes.summarize(manifest, pending))
        job['result']['approval_status'] = current['status'] if current else 'not_required'
    if job['status'] == 'completed' and (path / 'work/bundle/index.html').is_file() and not job.get('preview_url'):
        token, url = server().reserve(path / 'work/bundle')
        compositions = job.get('result', {}).get('compositions', [])
        selected = job.get('result', {}).get('composition') or (compositions[0]['id'] if compositions else '')
        job.update(preview_token=token, preview_url=url + 'index.html' + ('?/' + quote(selected, safe='') if selected else ''))
    return job


def public(job):
    result = {k: v for k, v in job.items() if k not in {'workspace', 'preview_token', 'before_sha256'}}
    progress = job_path(job['id']) / 'work/progress.json'
    try:
        execution.no_links(job_path(job['id']), progress)
        if progress.is_file() and progress.stat().st_size < 2048:
            value = json.loads(progress.read_text(encoding='utf-8'))
            result['phase'] = str(value.get('phase', ''))[:100]
            result['progress'] = min(1, max(0, float(value.get('progress', 0))))
    except (ValueError, OSError, WorkspaceError):
        pass
    result['ok'] = job['status'] == 'completed'
    result['artifacts'] = [{'name': name, 'url': f"/api/video/jobs/{job['id']}/artifacts/{name}?chat_id={job['chat_id']}"}
                           for name in job.get('artifact_names', [])]
    return result


def list_jobs(chat_id, settings):
    result = []
    for path in sorted(storage().glob('*/job.json'), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            job = get(path.parent.name, chat_id, settings)
            result.append(public(job))
            if len(result) == 30:
                break
        except (WorkspaceError, ValueError, OSError, KeyError):
            continue
    return result


def source_path(settings, relative, *, directory=False):
    sandbox = WorkspaceSandbox(settings.workspace_root)
    relative = relative_path(relative)
    execution.no_links(sandbox.root, sandbox.root / relative)
    path = sandbox.resolve(relative, must_exist=True)
    execution.no_links(sandbox.root, path)
    if execution.excluded(path, sandbox.root) or (not path.is_dir() if directory else not path.is_file()):
        raise WorkspaceError('Select an ordinary workspace folder/file, not agent-private storage.')
    return path


def output_before(settings, relative):
    sandbox = WorkspaceSandbox(settings.workspace_root)
    relative = relative_path(relative)
    execution.no_links(sandbox.root, sandbox.root / relative)
    path = sandbox.resolve(relative, for_write=True)
    execution.no_links(sandbox.root, path)
    if execution.excluded(path, sandbox.root) or (path.exists() and not path.is_file()):
        raise WorkspaceError('Invalid video output path.')
    return execution.digest(path) if path.exists() else None


def relative_path(value):
    path = Path(str(value).replace('\\', '/'))
    if path.is_absolute() or path.drive or '..' in path.parts or ':' in str(value) or '\0' in str(value):
        raise WorkspaceError('Video paths must be workspace-relative, without traversal or alternate streams.')
    if any(part.endswith((' ', '.')) or os.path.isreserved(part) for part in path.parts if part != '.'):
        raise WorkspaceError('Invalid Windows filename in video path.')
    return path.as_posix()


def publish(settings, job, outputs):
    identifier = uuid.uuid4().hex
    destination = execution_changes.job_dir(identifier)
    (destination / 'outputs').mkdir(parents=True)
    files = []
    for index, (path, source, before) in enumerate(outputs):
        execution.no_links(job_path(job['id']), source)
        if not source.is_file() or source.stat().st_nlink > 1:
            raise WorkspaceError('Invalid render output; no file was published.')
        retained = destination / 'outputs' / str(index)
        shutil.copyfile(source, retained)
        files.append({'path': path, 'change_type': 'modified' if before else 'created', 'before_sha256': before,
                      'sha256': execution.digest(retained), 'size': retained.stat().st_size, 'state': 'unapplied',
                      'artifact': f'outputs/{index}'})
    manifest = {'workspace': job['workspace'], 'chat_id': job['chat_id'], 'run_id': job['run_id'],
                'operation': 'video_output', 'files': files}
    execution_changes.save_manifest(identifier, manifest)
    return {**execution_changes.apply_changes(settings, identifier, job['chat_id']), 'execution_id': identifier}


def copy_project(settings, request, work):
    source = source_path(settings, request.project, directory=True)
    files, skipped = execution.scan(source, inputs=True, workspace=Path(settings.workspace_root).resolve())
    files = {rel: info for rel, info in files.items() if not set(Path(rel).parts) & {'node_modules', '.remotion', '.cache'}}
    if skipped:
        raise WorkspaceError('Project contains links. Copy ordinary source/assets instead: ' + ', '.join(skipped[:5]))
    if len(files) > 50000 or sum(i['size'] for i in files.values()) > settings.execution_copy_limit_gib * 1024**3:
        raise WorkspaceError('Video project exceeds the execution copy limit. Select a narrower project with only needed assets.')
    target = work / 'project'
    target.mkdir()
    for rel in files:
        execution.no_links(source, source / rel)
        out = target / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, out)
    entry = target / relative_path(request.entry)
    execution.no_links(target, entry)
    if not entry.is_file() or entry.suffix not in {'.js', '.jsx', '.ts', '.tsx'}:
        raise WorkspaceError('Choose an existing JS/TS Remotion entry file, normally src/index.tsx.')
    return entry.relative_to(work).as_posix()


def stage_assets(settings, request, work):
    project = Path(relative_path(request.project))
    source_path(settings, (project / 'package.json').as_posix())
    if not request.inputs:
        raise WorkspaceError('Name the individual workspace media files to import; no folders or wildcards.')
    sources = [source_path(settings, path) for path in request.inputs]
    if len({p.name.casefold() for p in sources}) != len(sources):
        raise WorkspaceError('Two inputs have the same destination filename. Import distinct names.')
    if sum(p.stat().st_size for p in sources) > settings.execution_copy_limit_gib * 1024**3:
        raise WorkspaceError('Selected assets exceed the copy limit. Import fewer/smaller files.')
    outputs, assets = [], []
    for i, src in enumerate(sources):
        if src.suffix.lower() not in video_transcript.MEDIA | {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.woff', '.woff2', '.ttf', '.otf', '.srt', '.vtt'}:
            raise WorkspaceError(f'Unsupported static media asset: {src.name}')
        dest = (project / 'public' / src.name).as_posix()
        before = output_before(settings, dest)
        if src == Path(settings.workspace_root).resolve() / dest:
            raise WorkspaceError(f'{dest} is already in public/. Use staticFile({src.name!r}) directly.')
        target = work / f'asset{i}'
        shutil.copyfile(src, target)
        outputs.append((dest, target, before))
        assets.append({'source': request.inputs[i], 'destination': dest, 'static_file': src.name})
    return outputs, assets


def copy_inputs(settings, request, work):
    if not request.inputs:
        raise WorkspaceError('Select at least one workspace input file.')
    sources = [source_path(settings, path) for path in request.inputs]
    if sum(p.stat().st_size for p in sources) > settings.execution_copy_limit_gib * 1024**3:
        raise WorkspaceError('Media inputs exceed the copy limit. Use fewer/smaller inputs.')
    inputs = []
    for index, source in enumerate(sources):
        suffix = source.suffix.lower()
        if suffix not in video_transcript.MEDIA | {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.srt', '.vtt'}:
            raise WorkspaceError(f'Unsupported media input extension: {suffix}')
        path = work / f'input{index}{suffix}'
        shutil.copyfile(source, path)
        inputs.append(path.name)
    return inputs


def edit_arguments(request, inputs, work):
    op = request.operation
    required = 2 if op in {'add_audio', 'subtitles'} else 1
    if len(inputs) < required or (op not in {'concat', 'slideshow'} and len(inputs) != required):
        raise WorkspaceError(f'{op} needs {required} input file(s).')
    if op == 'audio' and Path(request.output).suffix.lower() not in {'.mp3', '.wav'}:
        raise WorkspaceError('Audio extraction output must be .mp3 or .wav.')
    if op != 'audio' and Path(request.output).suffix.lower() != '.mp4':
        raise WorkspaceError('Video editing output must be .mp4 (H.264/AAC).')
    filename = 'output' + Path(request.output).suffix.lower()
    args = ['-protocol_whitelist', 'file,pipe']
    filters = []
    if op == 'slideshow':
        if any(Path(p).suffix not in {'.jpg', '.jpeg', '.png', '.webp'} for p in inputs):
            raise WorkspaceError('Slideshow accepts JPEG/PNG/WebP images only.')
        chains = []
        for index, path in enumerate(inputs):
            args += ['-loop', '1', '-t', str(request.seconds_per_image), '-i', path]
            chains.append(f'[{index}:v]scale={request.width}:{request.height}:force_original_aspect_ratio=decrease,pad={request.width}:{request.height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={request.fps},format=yuv420p[v{index}]')
        chains.append(''.join(f'[v{i}]' for i in range(len(inputs))) + f'concat=n={len(inputs)}:v=1:a=0[outv]')
        args += ['-filter_complex', ';'.join(chains), '-map', '[outv]']
    elif op == 'concat':
        lines = []
        for path in inputs:
            lines.append(f"file '{path}'")
        (work / 'inputs.txt').write_text('\n'.join(lines), encoding='utf-8')
        args += ['-f', 'concat', '-safe', '1', '-i', 'inputs.txt']
    else:
        if request.start:
            args += ['-ss', str(request.start)]
        args += ['-i', inputs[0]]
        if op == 'add_audio':
            args += ['-protocol_whitelist', 'file,pipe', '-i', inputs[1], '-map', '0:v:0', '-map', '1:a:0', '-shortest']
    if request.duration:
        args += ['-t', str(request.duration)]
    if op == 'resize':
        filters.append(f'scale={request.width}:{request.height}:force_original_aspect_ratio=decrease,pad={request.width}:{request.height}:(ow-iw)/2:(oh-ih)/2')
    if op == 'subtitles':
        if Path(inputs[1]).suffix not in {'.srt', '.vtt'}:
            raise WorkspaceError('Second input must be a local .srt or .vtt subtitle file.')
        filters.append(f'subtitles={inputs[1]}')
    if op == 'audio':
        args += ['-vn', '-c:a', 'libmp3lame' if filename.endswith('.mp3') else 'pcm_s16le']
    else:
        if op != 'slideshow':
            filters.append('scale=trunc(iw/2)*2:trunc(ih/2)*2')
            args += ['-vf', ','.join(filters)]
        args += ['-r', str(request.fps), '-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-pix_fmt', 'yuv420p']
        args += ['-an'] if op == 'mute' else ['-c:a', 'aac', '-b:a', '192k']
        args += ['-movflags', '+faststart']
    return args + [filename], filename


async def worker(job, settings, payload, proxy=None):
    root = job_path(job['id'])
    control = root / 'control'
    control.mkdir(exist_ok=True)
    request_path = control / 'request.json'
    request_path.write_text(json.dumps(payload), encoding='utf-8')
    result_file = root / 'work/result.json'
    if result_file.exists():
        execution.no_links(root, result_file)
        result_file.unlink()
    command = [str(execution.LAUNCHER_NODE), str(RUNTIME / 'worker.mjs'), str(request_path)]
    request = execution.mxc_request(command, root / 'work', root / 'home', [RUNTIME, control], settings.video_timeout_seconds, proxy)
    result = await execution.launcher_request({'request': request, 'output_limit': 16000}, settings.video_timeout_seconds + 20)
    execution.no_links(root, result_file)
    value = json.loads(result_file.read_text(encoding='utf-8')) if result_file.is_file() and result_file.stat().st_size < 1000000 else {}
    if not result.get('ok') or not value.get('ok'):
        raise WorkspaceError(value.get('error') or result.get('error') or result.get('stderr') or 'Video process stopped without a result (timeout or cancellation).')
    return value


async def transcribe(job, settings, request, work):
    text = None
    if job.get('before_sha256'):
        # A cache hit only reads the media fingerprint: no copying or decoding a large clip.
        source = source_path(settings, request.inputs[0])
        digest = await execution.joined_thread(execution.digest, source)
        candidate = source_path(settings, request.output)
        text = await execution.joined_thread(video_transcript.cached_text, candidate, video_transcript.cache_note(digest, request))
    reused = text is not None
    if not reused:
        if not video_transcript.ready(RUNTIME):
            raise WorkspaceError(video_transcript.SETUP)
        input_name, = await execution.joined_thread(copy_inputs, settings, request, work)
        # Stamp the snapshot actually decoded, not a potentially changed original.
        digest = await execution.joined_thread(execution.digest, work / input_name)
        metadata = await worker(job, settings, {'action': 'transcribe', 'input': input_name,
                                                'language': request.language, 'timing': request.timing})
        raw = work / 'speech.vtt'
        execution.no_links(work, raw)
        text = video_transcript.finish(raw, video_transcript.cache_note(digest, request), int(metadata.get('offset_ms', 0)))
    (work / 'transcript.vtt').write_text(text, encoding='utf-8')
    return {'transcript_path': request.output, 'reused': reused,
            'cue_count': text.count(' --> '), 'timing': request.timing}


@asynccontextmanager
async def render_browser(job, url):
    from playwright.async_api import async_playwright
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    async with async_playwright() as pw:
        context = await pw.chromium.launch_persistent_context(str(job_path(job['id']) / 'browser'),
            executable_path=runtime_status()['browser'], headless=True, chromium_sandbox=True,
            accept_downloads=False, service_workers='block', permissions=[],
            args=[f'--remote-debugging-port={port}', '--remotion-shared-memory-capture'])
        try:
            async def route(request):
                if request.request.url.startswith(url) and request.request.method in {'GET', 'HEAD'}:
                    await request.continue_()
                else:
                    job.setdefault('blocked_requests', [])
                    if len(job['blocked_requests']) < 20:
                        job['blocked_requests'].append(request.request.url.split('?', 1)[0][:250])
                    await request.abort('blockedbyclient')
            await context.route('**/*', route)
            await context.route_web_socket('**/*', lambda ws: ws.close())
            async with httpx.AsyncClient(trust_env=False) as client:
                endpoint = (await client.get(f'http://127.0.0.1:{port}/json/version')).json()['webSocketDebuggerUrl']
            with ExecutionProxy([server().origin, f'http://127.0.0.1:{port}']) as proxy:
                yield endpoint, proxy.url
                if proxy.blocked:
                    job['blocked_requests'] = job.get('blocked_requests', []) + proxy.blocked
        finally:
            await context.close()


async def run_job(job, settings, request):
    root = job_path(job['id'])
    work = root / 'work'
    state = execution.ExecutionRun(job['chat_id'], settings, id=job['run_id'])
    try:
        async with LOCKS.setdefault(job['chat_id'], asyncio.Lock()), SLOTS:
            job['status'] = 'running'
            save(job)
            execution.audit(state, 'video_job_started', {'job_id': job['id'], 'action': request.action, 'project': request.project})
            if request.action == 'godot_playtest':
                from . import godot_tools
                job['result'] = await godot_tools.execute(settings, {
                    'action':'playtest','project':request.project,'scene':request.scene,
                    'frames':request.frames,'steps':request.steps,'track_node':request.track_node}, artifact_dir=root/'artifacts')
                if not job['result']['ok']:
                    raise WorkspaceError(job['result']['error'])
                job['artifact_names'] = ['playtest.jpg']
            elif request.action in {'godot_asset_import','godot_asset_preview'}:
                from . import godot_library
                main, staged = await execution.joined_thread(godot_library.stage, settings, request.asset_id, work)
                if request.action == 'godot_asset_import':
                    job['result'] = await execution.joined_thread(godot_library.import_files, settings, request.project, main, staged, job)
                else:
                    job['result'] = await godot_library.preview(settings, main, staged, work)
                    if (work/'library.jpg').is_file():
                        (root/'artifacts').mkdir()
                        (work/'library.jpg').replace(root/'artifacts/library.jpg')
                        job['artifact_names'] = ['library.jpg']
            elif request.action == 'blender_look':
                from . import blender_live
                from PIL import Image
                await blender_live.call(settings, 'look', {'mode':'viewport','shading':'solid','max_size':768}, work, root/'home')
                artifacts = root/'artifacts'
                artifacts.mkdir()
                with Image.open(work/'viewport.img') as image:
                    if max(image.size) > 4096:
                        raise WorkspaceError('Unexpectedly large editor preview.')
                    image.convert('RGB').save(artifacts/'viewport.jpg', quality=85)
                job['artifact_names'] = ['viewport.jpg']
                job['result'] = {'ok': True}
            elif request.action == 'blender_preview':
                job['result'] = await blender_assets.preview(settings, job, work, request.scene_path, request.asset_id)
                artifacts = root / 'artifacts'
                artifacts.mkdir()
                (work / 'views.jpg').replace(artifacts / 'views.jpg')
                job['artifact_names'] = ['views.jpg', *blender_assets.retain_views(work, artifacts)]
                job['result']['available_views'] = list(blender_assets.VIEWS)
            elif request.action == 'blender_export':
                previous = get(request.preview_id, job['chat_id'], settings)
                if previous['request']['action'] != 'blender_preview' or previous['status'] != 'completed':
                    raise WorkspaceError('Select a completed Blender preview from this chat.')
                if request.view:
                    name = f'{request.view}.png'
                    if name not in previous.get('artifact_names', []):
                        raise WorkspaceError('This older preview has no original PNG views. Preview the scene JSON again.')
                    cached = job_path(previous['id']) / 'artifacts' / name
                else:
                    cached = job_path(previous['id']) / 'asset' / ('asset' + Path(request.output).suffix.lower())
                execution.no_links(job_path(previous['id']), cached)
                export = work / cached.name
                shutil.copyfile(cached, export)
                job['result'] = {'preview_id': previous['id'], **publish(settings, job, [(request.output, export, job['before_sha256'])])}
            elif request.action == 'import_assets':
                outputs, assets = await execution.joined_thread(stage_assets, settings, request, work)
                job['result'] = {'assets': assets, **publish(settings, job, outputs)}
            elif request.action == 'create':
                outputs = []
                for source in (RUNTIME / 'templates').rglob('*'):
                    if not source.is_file():
                        continue
                    relative = (Path(request.project) / source.relative_to(RUNTIME / 'templates')).as_posix()
                    if output_before(settings, relative) is not None:
                        raise WorkspaceError('Project files already exist. Edit them with workspace tools or choose a new project folder.')
                    target = work / source.relative_to(RUNTIME / 'templates')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, target)
                    outputs.append((relative, target, None))
                job['result'] = publish(settings, job, outputs)
            else:
                status = runtime_status()
                if not status['ready'] and request.action != 'narrate':
                    raise WorkspaceError(status['setup'] + ' Missing: ' + ', '.join(status['missing']))
                if execution.verification_key(settings) not in execution.VERIFIED:
                    verification = await execution.self_test(settings)
                    if not verification.get('ok'):
                        raise WorkspaceError('Native containment self-test failed: ' + json.dumps(verification))
                output_name = None
                if request.action == 'narrate':
                    job['result'] = await video_narration.generate(request, settings, work)
                    output_name = 'narration.wav'
                elif request.action == 'transcribe':
                    job['result'] = await transcribe(job, settings, request, work)
                    output_name = 'transcript.vtt'
                elif request.action in {'probe', 'edit', 'frames'}:
                    inputs = await execution.joined_thread(copy_inputs, settings, request, work)
                    if request.action == 'probe':
                        job['result'] = await worker(job, settings, {'action': 'probe', 'input': inputs[0]})
                    elif request.action == 'edit':
                        args, output_name = edit_arguments(request, inputs, work)
                        job['result'] = await worker(job, settings, {'action': 'edit', 'args': args})
                    else:
                        info = await worker(job, settings, {'action': 'probe', 'input': inputs[0]})
                        duration = float(info['media'].get('format', {}).get('duration', 0))
                        times = request.times or [round(duration * fraction, 2) for fraction in (0, .2, .4, .6, .8)]
                        if request.transition_start is not None:
                            times = video_transition.sample_times(info['media'], request.transition_start, request.transition_duration)
                        if any(not 0 <= t < max(duration, .01) for t in times):
                            raise WorkspaceError('Frame times must be inside the video duration.')
                        for index, timestamp in enumerate(times):
                            await worker(job, settings, {'action': 'edit', 'args': ['-protocol_whitelist', 'file,pipe', '-ss', str(timestamp), '-i', inputs[0],
                                '-frames:v', '1', '-vf', 'scale=640:360:force_original_aspect_ratio=decrease', f'frame{index}.jpg']})
                        from PIL import Image, ImageDraw
                        sheet = Image.new('RGB', (960, ((len(times) + 2) // 3) * 205), '#161c20')
                        draw = ImageDraw.Draw(sheet)
                        for index, timestamp in enumerate(times):
                            with Image.open(work / f'frame{index}.jpg') as image:
                                image.thumbnail((320, 180))
                                x, y = (index % 3) * 320, (index // 3) * 205
                                sheet.paste(image, (x + (320 - image.width) // 2, y))
                                draw.text((x + 8, y + 185), f'{timestamp:.2f}s', fill='white')
                        sheet.save(work / 'frames.jpg', quality=85)
                        output_name = 'frames.jpg'
                        job['result'] = {'ok': True, 'timestamps': times, 'duration': duration}
                        if request.transition_start is not None:
                            job['result']['transition_check'] = video_transition.compare_frames(work, times)
                else:
                    entry = await execution.joined_thread(copy_project, settings, request, work)
                    token, url = server().reserve(work / 'bundle')
                    job.update(preview_token=token, preview_url=url + 'index.html')
                    await worker(job, settings, {'action': 'bundle', 'entry': entry, 'publicPath': '/' + token + '/'})
                    execution.scan(work / 'bundle')
                    async with render_browser(job, url) as (endpoint, proxy):
                        job['result'] = await worker(job, settings, {'action': request.action, 'url': url + 'index.html', 'browser': endpoint,
                            'composition': request.composition, 'frame': request.frame, 'input_props': request.input_props,
                            'concurrency': settings.video_render_concurrency}, proxy)
                    compositions = job['result'].get('compositions', [])
                    selected = request.composition or (compositions[0]['id'] if compositions else '')
                    if selected:
                        job['preview_url'] += '?/' + quote(selected, safe='')
                    if request.action in {'frame', 'render'}:
                        output_name = 'output.jpg' if request.action == 'frame' else 'output.mp4'
                if output_name:
                    execution.no_links(root, work / output_name)
                    if not (work / output_name).is_file() or (work / output_name).stat().st_size == 0:
                        raise WorkspaceError('Renderer did not produce a non-empty output.')
                    (root / 'artifacts').mkdir(exist_ok=True)
                    shutil.copyfile(work / output_name, root / 'artifacts' / output_name)
                    job['artifact_names'] = [output_name]
                    if request.output and not job['result'].get('reused'):
                        job['result'].update(publish(settings, job, [(request.output, work / output_name, job.get('before_sha256'))]))
            job['status'] = 'completed'
    except asyncio.CancelledError:
        job.update(status='cancelled', error='Cancelled. No unfinished output was published.')
        raise
    except Exception as exc:
        error = str(exc)[:12000]
        if job.get('blocked_requests'):
            error += '\nVideo network policy blocked requests outside this job\'s local assets. Use public/ assets and Html5Video/Html5Audio; renderer-side services such as OffthreadVideo are unavailable. This is not an ad blocker.'
        job.update(status='failed', error=error)
    finally:
        save(job)
        execution.audit(state, 'video_job_finished', {'job_id': job['id'], 'status': job['status'], 'error': job.get('error'),
                        'changes': job.get('result', {}).get('changes'), 'blocked_requests': job.get('blocked_requests', [])})
        # Keep only the compiled preview and exported artifacts, not source copies/browser profiles.
        for name in ('home', 'browser', 'control'):
            try:
                execution.safe_remove(root, root / name)
            except (OSError, WorkspaceError):
                pass
        for path in list(work.iterdir()):
            if path.name not in {'bundle', 'progress.json', 'result.json'}:
                try:
                    execution.safe_remove(root, path)
                except (OSError, WorkspaceError):
                    pass


def start(settings, chat_id, request):
    if request.action == 'godot_playtest':
        if not (settings.allow_execution_tools and settings.allow_godot_tools) or request.output:
            raise WorkspaceError('Playtest requires Godot and execution permissions and does not publish workspace files.')
    elif request.action in {'godot_asset_import','godot_asset_preview'}:
        from . import godot_library
        godot_library.check(settings)
        if request.output or not request.asset_id:
            raise WorkspaceError('Use a library asset ID. Imports use a fixed destination inside the project.')
        if request.action == 'godot_asset_import':
            source_path(settings, (Path(relative_path(request.project))/'project.godot').as_posix())
    elif request.action == 'blender_look':
        from . import blender_live
        blender_live.check(settings)
        if request.output:
            raise WorkspaceError('A live viewport check is read-only.')
    elif request.action in {'blender_preview', 'blender_export'}:
        blender_assets.check(settings)
        if request.action == 'blender_preview' and (request.output or bool(request.asset_id) == bool(request.scene_path)
                or (request.scene_path and Path(request.scene_path).suffix.lower() != '.json')):
            raise WorkspaceError('Preview takes either a workspace .json scene_path or a library asset_id, not both. Export the accepted preview separately.')
        if request.action == 'blender_export':
            job_path(request.preview_id)
            if Path(request.output).suffix.lower() not in ({'.png'} if request.view else {'.blend', '.glb'}):
                raise WorkspaceError('Export .blend or .glb without view, or .png with view set to front, rear, or top.')
    elif not settings.allow_video_tools or not settings.allow_execution_tools:
        raise WorkspaceError('Enable both Video tools and Execution tools in Settings.')
    if not chat_id or not db.get_chat(chat_id):
        raise WorkspaceError('Video jobs require an existing chat.')
    if request.action == 'transcribe':
        video_transcript.configure(request, relative_path)
    if request.action == 'narrate':
        video_narration.options(request, settings)
    if len(json.dumps(request.input_props)) > 32000:
        raise WorkspaceError('Input props exceed 32,000 characters. Put large data files in project/public.')
    if request.action in {'render', 'edit'} and not request.output:
        raise WorkspaceError('An explicit workspace output path is required for exports.')
    if request.action == 'render' and Path(request.output).suffix.lower() != '.mp4':
        raise WorkspaceError('Remotion video export uses .mp4 (H.264).')
    if request.action == 'frame' and request.output and Path(request.output).suffix.lower() != '.jpg':
        raise WorkspaceError('Remotion still export uses .jpg.')
    if request.action == 'import_assets' and request.output:
        raise WorkspaceError('Asset destinations are fixed under project/public/.')
    if request.transition_start is not None or request.transition_duration is not None:
        if (request.action != 'frames' or len(request.inputs) != 1 or request.times or
                request.transition_start is None or request.transition_duration is None):
            raise WorkspaceError('For transition checks supply one exported video, transition_start and transition_duration in seconds, without times.')
    if request.action == 'frames' and request.output:
        raise WorkspaceError('Frame sheets are inspection artifacts, not exports.')
    if sum(1 for j in JOBS.values() if j['chat_id'] == chat_id and j['status'] in {'running', 'queued'}) >= 3:
        raise WorkspaceError('Three video jobs are already queued in this chat. Wait or cancel one.')
    identifier = uuid.uuid4().hex
    root = job_path(identifier)
    (root / 'work').mkdir(parents=True)
    (root / 'home').mkdir()
    current = execution.CURRENT.get()
    job = {'id': identifier, 'chat_id': chat_id, 'workspace': str(Path(settings.workspace_root).resolve()),
           'run_id': current.id if current else identifier, 'status': 'queued',
           'request': request.model_dump(exclude={'text'} if request.action == 'narrate' else
                                         {'text', 'engine', 'voice', 'quality', 'pace', 'intensity', 'pitch'}),
           'created_at': datetime.now(timezone.utc).isoformat(), 'artifact_names': []}
    if request.output:
        job['before_sha256'] = output_before(settings, request.output)
    JOBS[identifier] = job
    save(job)
    TASKS[identifier] = asyncio.create_task(run_job(job, settings.model_copy(deep=True), request))
    return job


def delete(identifier, chat_id, settings):
    job = get(identifier, chat_id, settings)
    task = TASKS.get(identifier)
    if task and not task.done():
        raise WorkspaceError('Cancel the running job before clearing its cache.')
    if SERVER and job.get('preview_token'):
        SERVER.remove(job['preview_token'])
    execution.safe_remove(storage(), job_path(identifier))
    JOBS.pop(identifier, None)
    TASKS.pop(identifier, None)
    return {'ok': True}


async def close(chat_id=None):
    tasks = [task for key, task in TASKS.items() if not task.done() and (chat_id is None or JOBS[key]['chat_id'] == chat_id)]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    for job in JOBS.values():
        if chat_id is None or job['chat_id'] == chat_id:
            if job['status'] in {'queued', 'running'}:
                job.update(status='cancelled', error='Cancelled before execution.')
                save(job)
            if SERVER and job.get('preview_token'):
                SERVER.remove(job.pop('preview_token'))
                job.pop('preview_url', None)
    if chat_id is None:
        global_server = SERVER
        if global_server:
            await asyncio.to_thread(global_server.close)
            globals()['SERVER'] = None


async def cancel(identifier):
    task = TASKS.get(identifier)
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    job = JOBS[identifier]
    if job['status'] == 'queued':
        job.update(status='cancelled', error='Cancelled before execution.')
        save(job)
    return public(job)


def visual_payload(identifier, chat_id, settings):
    job = get(identifier, chat_id, settings)
    filename = next((n for n in job.get('artifact_names', []) if n.endswith('.jpg')), None)
    if not filename:
        return None
    path = job_path(identifier) / 'artifacts' / filename
    execution.no_links(job_path(identifier), path)
    return 'data:image/jpeg;base64,' + base64.b64encode(path.read_bytes()).decode('ascii')
