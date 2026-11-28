"""Validate startup or capture a rendered playtest, offline on a disposable project copy."""
import asyncio
import json
import math
import re
from pathlib import Path
import shutil
import tempfile
import uuid

from . import config, execution, video
from .workspace.sandbox import WorkspaceError

ENGINE = config.APP_ROOT / 'runtime/godot/bin/Godot_v4.7.2-stable_win64.exe'
SLOT = asyncio.Semaphore(1)
KEYS = [*'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789','Up','Down','Left','Right','Space','Enter','Escape','Tab','Shift','Wait']


def schema():
    return {'type': 'function', 'function': {'name': 'godot_project', 'description':
        'Test a local Godot 4 project after writing project.godot, scenes and GDScript using workspace tools. '
        'inspect lists scenes/scripts; validate imports resources headlessly; run also steps the main or named scene. '
        'For a game, use playtest before claiming it works: launches the real renderer, attaches the initial view and a view after each optional key hold. '
        'For WASD or arrow movement test all four directions. Supply track_node (player path relative to the running scene) or a unique player body is detected. '
        'direction_checks compares actual movement with conventional keys in screen space (2D) or relative to camera heading (3D). Review mismatches against the intended controls. '
        'frames is the number of 60 Hz ticks per view. Inspect the first view as well as movement. '
        'All modes use a disposable offline copy. A headless run is not a visual test.',
        'parameters': {'type': 'object', 'additionalProperties': False, 'required': ['action', 'project'], 'properties': {
            'action': {'type': 'string', 'enum': ['inspect','validate','run','playtest']},
            'project': {'type': 'string', 'description': 'Workspace-relative folder containing project.godot.'},
            'scene': {'type': 'string', 'description': 'Optional scene path relative to the project, e.g. scenes/Main.tscn.'},
            'track_node': {'type':'string','maxLength':256,'description':'Optional player Node2D/Node3D path relative to the scene root, e.g. Player or World/Hero. Use . for the root. With no steps, tests W/S/A/D.'},
            'steps': {'type':'array','maxItems':4,'items':{'type':'string','enum':KEYS},'description':'Optional sequential key holds for playtest; Wait advances time without input.'},
            'frames': {'type': 'integer', 'minimum': 1, 'maximum': 600, 'default': 60}}}}}


def inventory(settings, project):
    source = video.source_path(settings, project, directory=True)
    video.source_path(settings, (Path(project) / 'project.godot').as_posix())
    files, skipped = execution.scan(source, inputs=True, workspace=Path(settings.workspace_root).resolve(),
                                    skip_dirs={'.godot', 'node_modules'})
    if skipped:
        raise WorkspaceError('Project contains linked inputs; select a standalone ordinary project.')
    return source, files


def stage(source, files, work):
    for rel in files:
        execution.no_links(source, source / rel)
        out = work / rel
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / rel, out)


def install_probe(work, steps, frames, track_node):
    folder = work/('agent_playtest_' + uuid.uuid4().hex)
    folder.mkdir()
    shutil.copyfile(config.APP_ROOT/'runtime/godot/playtest.gd', folder/'probe.gd')
    (folder/'plan.json').write_text(json.dumps({'steps':steps,'frames':frames,'track_node':track_node}), encoding='utf-8')
    with (work/'project.godot').open('a', encoding='utf-8') as f:
        f.write(f'\n[autoload]\nAgentPlaytest{folder.name[-10:]}="*res://{folder.name}/probe.gd"\n')
    return folder


def collect_frames(work, folder, steps, artifact_dir):
    from PIL import Image, ImageChops, ImageDraw, ImageStat
    labels = ['Initial', *[f'{i+1}: {s}' for i,s in enumerate(steps)]]
    cell_w, cell_h = (576,324) if steps else (768,432)
    cols = min(2,len(labels))
    sheet = Image.new('RGB',(cell_w*cols,(cell_h+24)*((len(labels)+cols-1)//cols)),'#182024')
    draw = ImageDraw.Draw(sheet)
    previous, stats, warnings = None, [], []
    for i,label in enumerate(labels):
        path = folder/f'frame{i}.png'
        execution.no_links(work,path)
        if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 3*1024**2:
            raise WorkspaceError('Godot exited without a complete set of ordinary viewport captures. Visual test not verified.')
        with Image.open(path,formats=['PNG']) as img:
            if img.width > 768 or img.height > 540 or getattr(img,'n_frames',1) != 1:
                raise WorkspaceError('Unexpected Godot viewport capture dimensions.')
            rgb = img.convert('RGB')
        sample = rgb.resize((96,64))
        colors = sample.point(lambda v:v//16).getcolors(96*64)
        dominant = max(count for count,_ in colors)/(96*64)
        info = {'view':label,'dominant_color_fraction':round(dominant,3)}
        if dominant >= .97:
            warnings.append(f'{label}: nearly uniform view. Check camera occlusion, startup screen or missing content.')
        if previous is not None:
            info['mean_pixel_change_0_to_255'] = round(sum(ImageStat.Stat(ImageChops.difference(previous,sample)).mean)/3,2)
        stats.append(info)
        previous = sample
        rgb.thumbnail((cell_w,cell_h))
        x,y = i%cols*cell_w,i//cols*(cell_h+24)
        sheet.paste(rgb,(x+(cell_w-rgb.width)//2,y+(cell_h-rgb.height)//2))
        draw.text((x+8,y+cell_h+4),label,fill='white')
    artifact_dir.mkdir(exist_ok=True)
    sheet.save(artifact_dir/'playtest.jpg',quality=90)
    return {'views':stats,'warnings':warnings,'visual_status':'review_flagged_frames' if warnings else 'frames_captured',
            'next_step':'Inspect the attached initial and input views. A successful capture does not establish that gameplay is correct.'}


DIRECTIONS = {'W': 'up/forward', 'Up': 'up/forward', 'S': 'down/back', 'Down': 'down/back',
              'A': 'left', 'Left': 'left', 'D': 'right', 'Right': 'right'}


def direction_checks(steps, log):
    samples = {}
    for line in log.splitlines():
        if line.startswith('AGENT_MOTION '):
            try:
                sample = json.loads(line[13:])
                samples[sample['step']] = sample
            except (KeyError, TypeError, ValueError):
                continue
    checks = []
    for i, key in enumerate(steps, 1):
        if key not in DIRECTIONS:
            continue
        check = {'key': key, 'expected': DIRECTIONS[key], 'status': 'inconclusive'}
        checks.append(check)
        sample = samples.get(i, {})
        x, y = sample.get('right'), sample.get('forward')
        space = sample.get('space')
        if space not in ('2D','3D') or not all(type(n) in (int,float) and math.isfinite(n) for n in (x,y)):
            check['reason'] = 'No stable player/camera measurement. Set track_node explicitly.'
            continue
        check.update(node=sample.get('node'), space=space, right=round(x,4), forward=round(y,4))
        if max(abs(x),abs(y)) < (0.5 if space=='2D' else 0.001):
            check['reason'] = 'No measurable movement; check collisions, focus and bindings.'
        elif min(abs(x),abs(y)) * 1.5 >= max(abs(x),abs(y)):
            check['reason'] = 'Diagonal movement; no clear primary direction.'
        else:
            observed = ('right' if x>0 else 'left') if abs(x)>abs(y) else ('up/forward' if y>0 else 'down/back')
            check.update(observed=observed, status='matches' if observed==DIRECTIONS[key] else 'mismatch')
    return checks


async def execute(settings, args, *, artifact_dir=None):
    if not (settings.allow_execution_tools and settings.allow_godot_tools):
        raise WorkspaceError('Enable Godot and Execution tools in Settings.')
    action, project = args['action'], args['project']
    if action not in ('inspect','validate','run','playtest'):
        raise WorkspaceError('Choose inspect, validate, run or playtest.')
    visual = action == 'playtest'
    track_node = args.get('track_node', '')
    if not isinstance(track_node, str) or (track_node and (not visual or len(track_node)>256 or track_node != '.' and
            any(not p or p in ('.','..') or any(c in p for c in ':\\%') for p in track_node.split('/')))):
        raise WorkspaceError('track_node must be a playtest node path relative to the running scene.')
    steps = args.get('steps',[])
    if track_node and steps == []:
        steps = ['W','S','A','D']
    if not isinstance(steps,list) or len(steps)>4 or any(s not in KEYS for s in steps) or (steps and not visual):
        raise WorkspaceError('Only playtest accepts steps: up to four supported key names or Wait.')
    if visual and artifact_dir is None:
        raise WorkspaceError('Start a visual playtest from a chat.')
    source, files = await execution.joined_thread(inventory, settings, project)
    if action == 'inspect':
        paths = sorted(p for p in files if Path(p).suffix.lower() in {'.tscn','.scn','.gd','.glb'})
        return {'ok': True, 'project': project, 'paths': paths[:120], 'matched': len(paths), 'engine_installed': ENGINE.is_file()}
    if not ENGINE.is_file():
        raise WorkspaceError('Godot is not installed. Run setup-godot.bat, or pass it the tested offline executable or ZIP.')
    ws = Path(settings.workspace_root).resolve()
    if ENGINE.is_relative_to(ws) or ws.is_relative_to(ENGINE.parent):
        raise WorkspaceError('Select a project workspace separate from the trusted Godot runtime.')
    if len(files) > 50000 or sum(item['size'] for item in files.values()) > settings.execution_copy_limit_gib*1024**3:
        raise WorkspaceError('Godot project exceeds the copy limit. Select a smaller self-contained project.')
    scene = video.relative_path(args['scene']) if args.get('scene') else None
    if scene and (scene not in files or Path(scene).suffix.lower() not in {'.tscn','.scn'}):
        raise WorkspaceError('Select a scene inside this Godot project.')
    frames = args.get('frames', 60)
    if type(frames) is not int or not 1 <= frames <= 600:
        raise WorkspaceError('frames must be an integer from 1 to 600.')
    async with SLOT:
        with tempfile.TemporaryDirectory(prefix='godot-', dir=execution.root_dir()) as temp:
            work, home = Path(temp)/'project', Path(temp)/'home'
            work.mkdir(); home.mkdir()
            await execution.joined_thread(stage, source, files, work)
            probe = install_probe(work,steps,frames,track_node) if visual else None
            phases = [('import', ['--quiet', '--import'])]
            if action == 'run':
                phases.append(('run', ['--fixed-fps','60','--quit-after',str(frames)] +
                               (['res://' + scene] if scene else [])))
            if visual:
                phases.append(('playtest',['--windowed','--resolution','768x432','--audio-driver','Dummy',
                    '--fixed-fps','60','--quit-after',str((1+len(steps))*(frames+4)+60),
                    *(['res://'+scene] if scene else [])]))
            logs = {}
            for phase, flags in phases:
                command = [str(ENGINE), *([] if phase=='playtest' else ['--headless']),'--path','.', *flags]
                timeout = max(5, min(settings.execution_timeout_seconds, 180))
                req = execution.mxc_request(command, work, home, [], timeout)
                result = await execution.launcher_request({'request': req, 'output_limit': 12000}, timeout + 12)
                log = '\n'.join(filter(None, (result.get('stdout'), result.get('stderr'))))
                logs[phase] = log
                # This Windows volume-type query is denied by MXC even on a known-good import.
                diagnostics = re.sub(r'(?m)^ERROR: Method/function failed\. Returning: ""\r?\n +at: get_filesystem_type \(drivers/windows/dir_access_windows\.cpp:412\)\r?$', '', log)
                if (not result.get('ok') or 'ERROR:' in diagnostics or result.get('stderr_truncated') or result.get('stdout_truncated')):
                    return {'ok': False, 'phase': phase, 'logs': logs, 'exit_code': result.get('exit_code'),
                            'error': result.get('error') or 'Godot reported errors, timed out, or diagnostics were truncated. Review the phase log.'}
            observation = await execution.joined_thread(collect_frames,work,probe,steps,artifact_dir) if visual else {}
            if visual:
                observation['direction_checks'] = direction_checks(steps, logs['playtest'])
                if any(c['status'] != 'matches' for c in observation['direction_checks']):
                    observation['warnings'].append('Movement mismatch or inconclusive direction. Compare direction_checks with the intended bindings; retest away from obstacles.')
                    observation['visual_status'] = 'review_flagged_frames'
            return {'ok': True, 'logs': logs, 'headless': not visual, 'workspace_modified': False, **observation,
                    **({'next_step':'Startup checked only. Use playtest with game-appropriate input to verify appearance and movement.'} if action=='run' else {})}
