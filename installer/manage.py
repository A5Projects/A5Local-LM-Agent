"""Windows portable agent installer/updater. Use install.bat or update.bat."""
import argparse
from contextlib import closing
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import urllib.request
import uuid

sys.path.insert(0,str(Path(__file__).resolve().parent))
import components
from lock import exclusive
import release
from release import safe, sha


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}


def choose(mode, extras):
    names = list(components.DEPS)[1:]
    if extras:
        if mode not in (None,'select'):
            raise ValueError('Choose either a mode or --extras.')
        return components.closure(x.strip() for x in extras.split(','))
    if mode is None and sys.stdin.isatty():
        answer = input('1. Agent only [default]\n2. Choose extras\n3. Everything\nSelection [1]: ').strip() or '1'
        if answer not in '123' or len(answer)!=1:
            raise ValueError('Invalid selection.')
        mode = {'1':'core','2':'select','3':'full'}[answer]
    if mode=='select':
        for i,name in enumerate(names,1):
            print(f'{i:2}. {components.LABELS[name]} ({name})')
        picks = input('Select numbers or names separated by commas: ').split(',')
        choices = []
        for raw in picks:
            key = raw.strip()
            if key:
                choices.append(names[int(key)-1] if key.isdigit() and 1<=int(key)<=len(names) else key)
        return components.closure(choices)
    return components.closure(names if mode=='full' else [])


def plan(root, doc, selected, state, settings):
    changes, records = [], dict(state.get('files',{}))
    for group in selected:
        if group not in release.GROUPS or group=='storepacks' and settings.get('godot_storepacks_dir'):
            continue
        files = doc['components'].get(group)
        if files is None:
            if group=='core' or not (root/(release.LIB if group=='storepacks' else release.STARTERS)).is_dir():
                raise ValueError(f'Release does not provide selected component: {group}')
            continue
        previous = records.get(group,{})
        for name in sorted(set(files)|set(previous)):
            if not release.allowed(group,name):
                raise ValueError('Invalid installer receipt path: '+name)
            path = safe(root,name)
            old = sha(path) if path.is_file() else None
            info = files.get(name)
            new = info and info['sha256']
            if old==new:
                continue
            if old and name in previous and previous[name]!=old:
                raise ValueError(f'Locally modified managed file: {name}. Set your copy aside before updating.')
            changes.append((name,old,info))
        records[group] = {k:v['sha256'] for k,v in files.items()}
    return changes,records


def backup_db(root,dest):
    db = safe(root,'data/agent.db')
    if db.is_file():
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(dest/'agent.db')) as out:
            src.backup(out)
    settings = safe(root,'data/settings.json')
    if settings.is_file():
        shutil.copyfile(settings,dest/'settings.json')


def protect_workspaces(root,settings,changes,selected):
    paths = [settings['workspace_root']] if settings.get('workspace_root') else []
    db = safe(root,'data/agent.db')
    if db.is_file():
        with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as con:
            if con.execute("select 1 from sqlite_master where type='table' and name='workspaces'").fetchone():
                paths.extend(p for p, in con.execute('select root_path from workspaces'))
    writes = [safe(root,name) for name,_,_ in changes]
    owned = {'core':'.venv','execution':'runtime/execution','godot':'runtime/godot','video':'runtime/video',
             'whisper':'runtime/video/whisper','blender':'runtime/blender','blender-mcp':'runtime/blender-mcp',
             'phonon':'runtime/narration/phonon','scylla':'runtime/narration/scylla'}
    trees = [safe(root,owned[k]) for k in selected if k in owned and not(k=='blender' and settings.get('blender_executable'))]
    for raw in paths:
        workspace = Path(raw).resolve()
        if any(p.is_relative_to(workspace) for p in writes) or any(
                p.is_relative_to(workspace) or workspace.is_relative_to(p) for p in trees):
            raise ValueError(f'Selected installation files overlap a registered workspace: {workspace}. Keep the installation and this workspace separate.')


def apply(root, base, changes):
    if not changes:
        return
    cache = safe(root,'.install/cache')
    cache.mkdir(exist_ok=True)
    blobs = {i['sha256']:release.object_file(base,i,cache) for _,_,i in changes if i}
    backup = safe(root,'.install/backups/'+datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
    backup.mkdir(parents=True)
    if any(release.allowed('core',name) for name,_,_ in changes):
        backup_db(root,backup)
    applied = []
    try:
        for name,old,info in changes:
            path = safe(root,name)
            if (sha(path) if path.is_file() else None)!=old:
                raise ValueError('File changed while updating: '+name)
            if old:
                saved = backup/'files'/name
                saved.parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(path,saved)
            if info:
                components.publish_file(blobs[info['sha256']],path)
            else:
                path.unlink()
            applied.append((name,old))
    except BaseException:
        for name,old in reversed(applied):
            path = safe(root,name)
            if old:
                components.publish_file(backup/'files'/name,path)
            else:
                path.unlink()
        raise
    print('File update complete. Previous files and any database snapshot:',backup)


def check_legacy(root):
    if not (root/'data/agent.db').is_file():
        return
    port = int(os.environ.get('PORT','8765'))
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/ping',timeout=.5) as f:
            ping = json.loads(f.read(16384))
    except (OSError,ValueError):
        return
    if isinstance(ping,dict) and ping.get('pid') and 'active_generations' in ping:
        raise ValueError(f'Stop the local agent on port {port} before updating. No changes made.')


def main(args):
    if os.name!='nt' or sys.version_info < (3,12):
        raise ValueError('Windows x64 and Python 3.12+ required; Python 3.13 x64 recommended for speech.')
    root = args.target.resolve()
    root.mkdir(parents=True,exist_ok=True)
    if args.command=='provision':
        settings = read_json(safe(root,'data/settings.json'))
        selected = components.closure(args.extras.split(','))
        print('Checking: Agent only',flush=True)
        components.core(root)
        if len(selected)>1 and Path(sys.executable).resolve()!=components.python(root).resolve():
            # An install targeting another directory can have a different Python ABI.
            subprocess.run([components.python(root),'-I','-B',__file__,'provision','--target',root,'--extras',args.extras],check=True)
            return
        for name in selected[1:]:
            print('Checking:',components.LABELS[name],flush=True)
            components.provision(root,name,settings)
        return
    if args.command=='bootstrap':
        with exclusive(root):
            components.core(root)
        return
    selected = choose(args.mode or ('core' if (args.yes or args.dry_run) and not args.extras else None),args.extras)
    with exclusive(root):
        receipt = safe(root,'.install/state.json')
        state = read_json(receipt)
        settings = read_json(safe(root,'data/settings.json'))
        channel = safe(release.ROOT,'installer/channel.txt')
        value = args.source or state.get('source') or (channel.read_text().strip() if channel.is_file() else '')
        if not value and (release.ROOT/'dist/windows/release.json').is_file():
            value = str(release.ROOT/'dist/windows')
        needs_feed = any(name in selected and not (root/sub).is_dir() and not external for name,sub,external in (
            ('storepacks',release.LIB,settings.get('godot_storepacks_dir')),('starters',release.STARTERS,None)))
        if not value and (needs_feed or args.command=='update') and sys.stdin.isatty():
            value = input('Trusted HTTPS release directory or local release folder: ').strip().strip('"')
        if not value and (needs_feed or args.command=='update' or root!=release.ROOT):
            raise ValueError('No release source configured. Use --source URL or --source PATH to a release directory.')
        base = release.source_base(value) if value else ''
        changes,records = [],state.get('files',{})
        if base:
            doc = release.manifest(base)
            changes,records = plan(root,doc,selected,state,settings)
            print('Release:',doc['version'],'from',base)
        protect_workspaces(root,settings,changes,selected)
        print('Selected:',', '.join(selected))
        blobs = {i['sha256']:i['bytes'] for _,_,i in changes if i}
        needed = sum(size for digest,size in blobs.items() if not components.matching(safe(root,'.install/cache/'+digest),digest))
        print(f'Release files to change: {len(changes)}; release payload not cached: {needed:,} bytes.')
        for name in selected:
            print(f'  {components.LABELS[name]}: {components.inventory(root,name,settings)}')
        print('Only missing/changed dependencies of the selected components are installed.')
        if args.dry_run:
            return
        if sys.stdin.isatty() and not args.yes and input('Continue? [Y/n] ').strip().lower() not in ('','y','yes'):
            return
        check_legacy(root)
        # Reserve room for verified objects, replacement files and recovery copies.
        space = needed + sum((i['bytes'] if i else 0)+(safe(root,n).stat().st_size if old else 0) for n,old,i in changes)
        db = safe(root,'data/agent.db')
        if changes and db.is_file():
            space += db.stat().st_size
        if space>shutil.disk_usage(root).free:
            raise ValueError('Not enough free space to stage and back up this release.')
        apply(root,base,changes)
        # Record the installed release even if a subsequent optional upstream download fails.
        release.atomic_json(receipt,dict(source=base,files=records))
        # Run the newly installed recipes rather than those imported by an older updater.
        call = [sys.executable,'-I','-B',safe(root,'installer/manage.py'),'provision','--target',root,'--extras',','.join(selected)]
        subprocess.run(call,check=True)
        print('Ready. Your settings, chats, workspace files and tool permissions were not changed.')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['install','update','bootstrap','provision'])
    parser.add_argument('--source',help='Trusted release directory (HTTPS URL or local path)')
    parser.add_argument('--target',type=Path,default=release.ROOT)
    parser.add_argument('--mode',choices=['core','select','full'])
    parser.add_argument('--extras',help='Comma-separated component names; implies select')
    parser.add_argument('--dry-run',action='store_true')
    parser.add_argument('--yes',action='store_true')
    try:
        main(parser.parse_args())
    except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError,sqlite3.Error) as exc:
        print(f'Installer stopped: {exc}',file=sys.stderr)
        if sys.stdin.isatty() and len(sys.argv)==2 and sys.argv[1] in ('install','update'):
            input('Press Enter to close.')
        raise SystemExit(1)
