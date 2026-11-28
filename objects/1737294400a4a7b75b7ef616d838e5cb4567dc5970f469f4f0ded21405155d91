"""Small model-facing surface for local media and Remotion."""
import asyncio

from . import blender_assets, execution, video, video_narration, video_transcript

NAMES = {'create_video_project', 'import_remotion_assets', 'remotion_project', 'inspect_media', 'edit_video', 'inspect_video_frames', 'transcribe_media', 'generate_narration', 'video_job'}


def schemas():
    fields = video.VideoRequest.model_json_schema()['properties']
    def tool(name, description, names, required, extra=None):
        return {'type': 'function', 'function': {'name': name, 'description': description,
                'parameters': {'type': 'object', 'properties': {**{key: fields[key] for key in names}, **(extra or {})}, 'required': required}}}
    items = [
        tool('create_video_project', 'Create a local Remotion React/TypeScript project with pinned dependencies. Uses normal write approvals. After publication use import_remotion_assets for selected files, then edit src/Main.tsx.', ['project'], ['project']),
        tool('import_remotion_assets', 'Import only the explicitly named workspace media/font/subtitle files into an existing project/public/. No Python, directory recursion or workspace snapshot. Use returned static_file names with staticFile() after changes are applied. Normal backups and approvals.', ['project', 'inputs'], ['project', 'inputs']),
        tool('remotion_project', 'Compile and inspect/preview a Remotion project, inspect a frame, or export MP4. Offline: assets/fonts must be local in public/ and referenced with staticFile(). Use Html5Video/Html5Audio, not OffthreadVideo (render-side localhost services unavailable). No shell/config hooks/dependency installs. Preview is a built snapshot; rebuild after edits. Frame attaches pixels. Render only when the user requests export. Long operations wait and report progress; outputs use write confirmations/backups.',
             ['project', 'entry', 'composition', 'frame', 'output', 'input_props'], ['action', 'project'],
             {'action': {'type': 'string', 'enum': ['inspect', 'preview', 'frame', 'render']}}),
        tool('inspect_media', 'Inspect one local media file: duration, codec, resolution, frame rate, audio tracks. Does not send video pixels. Use inspect_video_frames for visual inspection.', ['inputs'], ['inputs']),
        tool('edit_video', 'Local FFmpeg editing, no cloud or arbitrary flags. trim/resize/mute/audio take one input; add_audio/subtitles take video plus audio or SRT/VTT; concat takes compatible clips; slideshow takes JPEG/PNG/WebP files in order. Output .mp4, or .mp3/.wav for audio extraction. Re-encodes H.264/AAC. Existing outputs require normal write permissions. Inspect inputs first. Failed jobs do not publish partial files.',
             ['operation', 'inputs', 'output', 'start', 'duration', 'width', 'height', 'fps', 'seconds_per_image'], ['operation', 'inputs', 'output']),
        tool('inspect_video_frames', 'Inspect decoded frames of one exported video. To verify motion, specify transition_start and transition_duration in seconds instead of times. Samples around and inside the transition, attaches a labelled sheet and reports pixel changes. Ordinary times selects up to 12 frames; default five evenly spaced.', ['inputs', 'times', 'transition_start', 'transition_duration'], ['inputs']),
        tool('video_job', 'Inspect or cancel a video job belonging to this chat.', [], ['job_id'],
             {'job_id': {'type': 'string'}, 'cancel': {'type': 'boolean'}}),
    ]
    narrators = [k for k, ready in video_narration.available().items() if ready]
    if narrators:
        items.append(tool('generate_narration', 'Generate a local CPU voice-over for one scene into an explicit workspace WAV. '
                          'Default English: omit engine, voice and all delivery options for Phonon. German (language=de) or '
                          'character/delivery options use Scylla. Pace, intensity and pitch range from -2 to 2. Detailed quality '
                          'uses more CPU steps; leave options unset to respect user defaults. Returns duration_seconds for timing. '
                          'For Remotion write into project/public/ and use Html5Audio with staticFile after publication. '
                          'Installed: ' + ', '.join(narrators) + '.',
                          ['text', 'output', 'engine', 'voice', 'quality', 'pace', 'intensity', 'pitch'], ['text', 'output'],
                          {'language': {'type': 'string', 'enum': ['en', 'de'], 'default': 'en'}}))
    if video_transcript.ready(video.RUNTIME):
        items.append(tool('transcribe_media', 'Transcribe the first audio track of one workspace video/audio file with local Whisper. '
                          'Returns timestamped speech and saves WebVTT beside the source (or at output). Reuses matching saved transcripts. '
                          'Read the saved file on later turns. Default segment timing is useful for choosing takes; use word for finer, approximate cuts. '
                          'Use edit_video trim with start and duration=end-start in seconds, then concat kept clips. No frames or cloud needed.',
                          ['inputs', 'output', 'language', 'timing'], ['inputs']))
    return items


def blender_schema():
    return {'type': 'function', 'function': {'name': 'blender_asset',
            'description': 'Create or customize an editable Blender asset. Search action=library for a reusable human, car, tree or prop first. Preview a starter by asset_id to see its mesh names. To edit a copy, preview a workspace scene_path JSON with library_asset, library_edits, materials and optional extra objects (schema for format). Export the accepted preview_id to workspace .blend, .glb, or .png with view=front/rear/top. No Python needed.',
            'parameters': {'type': 'object', 'required': ['action'], 'additionalProperties': False,
                           'properties': {'action': {'type': 'string', 'enum': ['library','schema', 'preview', 'export']},
                                          'query': {'type':'string'}, 'page': {'type':'integer','minimum':1}, 'asset_id': {'type':'string'},
                                          'scene_path': {'type': 'string'}, 'preview_id': {'type': 'string'}, 'output': {'type': 'string'},
                                          'view': {'type':'string','enum':['front','rear','top']}}}}}


async def execute(settings, chat_id, name, args):
    if name == 'godot_project' and args.get('action') == 'playtest':
        args = {**args, 'action':'godot_playtest'}
    elif name == 'godot_asset_library':
        from . import godot_library
        action = args.get('action')
        if action == 'search':
            return await execution.joined_thread(godot_library.search, settings, args.get('query',''), args.get('page',1))
        if action not in {'preview','import'} or not args.get('asset_id') or (action == 'import' and not args.get('project')):
            return {'ok':False,'error':'Search first; supply an asset_id for preview or import and an existing project folder for import.'}
        args = {'action':'godot_asset_' + action, 'asset_id':args['asset_id'], 'project':args.get('project','.')}
    elif name == 'blender_live':
        from . import blender_live
        if args.get('action') != 'look':
            return await blender_live.execute(settings, args)
        args = {'action': 'blender_look'}
    elif name == 'blender_asset':
        blender_assets.check(settings)
        action = args.get('action')
        if action == 'schema':
            return {'ok': True, 'example': blender_assets.EXAMPLE, 'schema': blender_assets.Scene.model_json_schema(),
                    'coordinates': 'Z up. Primitive size is full local dimensions; position is center; rotation_deg is XYZ Euler. Mesh vertices and tube points are local XYZ. Material color is linear RGB in [0,1].'}
        if action == 'library':
            from . import blender_library
            return await execution.joined_thread(blender_library.search, settings, args.get('query',''), args.get('page',1))
        if action not in {'preview', 'export'}:
            return {'ok': False, 'error': 'Choose library, schema, preview or export.'}
        args = {**args, 'action': 'blender_' + action}
    elif not settings.allow_video_tools or not settings.allow_execution_tools:
        return {'ok': False, 'error': 'Enable Video tools and Execution tools in Settings.'}
    if name == 'video_job':
        job = video.get(args['job_id'], chat_id, settings)
        task = video.TASKS.get(job['id'])
        if args.get('cancel') and task and not task.done():
            await video.cancel(job['id'])
        return video.public(job)
    actions = {'create_video_project': 'create', 'import_remotion_assets': 'import_assets', 'inspect_media': 'probe', 'edit_video': 'edit', 'inspect_video_frames': 'frames',
               'transcribe_media': 'transcribe', 'generate_narration': 'narrate'}
    request = video.VideoRequest(**{**args, **({'action': actions[name]} if name in actions else {})})
    job = video.start(settings, chat_id, request)
    task = video.TASKS[job['id']]
    state = execution.CURRENT.get()
    last = None
    try:
        while not task.done():
            await asyncio.wait({task}, timeout=2)
            status = video.public(job)
            phase = (status.get('phase', status['status']), int(status.get('progress', 0) * 100))
            if state and state.progress and phase != last:
                await state.progress({'type': 'status', 'text': f'Video: {phase[0]} ({phase[1]}%)', 'job_id': job['id']})
            last = phase
        await task
    except asyncio.CancelledError:
        await video.cancel(job['id'])
        raise
    result = {**video.public(job), **job.get('result', {}), 'ok': job['status'] == 'completed', 'video_job_id': job['id']}
    if (request.action in {'frame', 'frames', 'blender_preview', 'blender_look','godot_playtest'} or
            (request.action == 'godot_asset_preview' and job.get('artifact_names'))) and result['ok']:
        result['kind'] = 'video_visual'
    if request.action == 'transcribe' and result['ok']:
        result.update(video_transcript.model_excerpt(video.job_path(job['id']) / 'artifacts/transcript.vtt'))
        if result['truncated']:
            result['next_step'] = 'Read transcript_path with read_file for the remaining timestamped speech after publication.'
    return result
