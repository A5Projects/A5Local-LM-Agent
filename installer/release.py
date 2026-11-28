"""Build and consume a private-folder-free, content-addressed Windows release."""
import argparse
from contextlib import contextmanager
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CORE = """README.md requirements.txt run.bat install.bat update.bat stop.bat stop-port.ps1
setup-blender.bat setup-godot.bat setup-narration.bat setup-video.bat setup-whisper.bat start-blender-live.bat
installer/__init__.py installer/manage.py installer/release.py installer/components.py installer/voices.json installer/whisper.json installer/lock.py installer/launch.bat
app/*.py app/*.mjs app/modes/*.yaml app/tools/*.py app/workspace/*.py
static/*.js static/*.html static/*.css docs/*.md docs/examples/*.json docs/codex-creative-tools.toml
workflow-skills/*/SKILL.md runtime/import_narration.py runtime/godot/*.py runtime/godot/*.gd
runtime/blender/*.py runtime/blender-mcp/*.py runtime/execution/setup.ps1 runtime/execution/launcher.mjs
runtime/execution/package*.json runtime/video/package*.json runtime/video/*.py runtime/video/*.mjs
runtime/video/templates/package.json runtime/video/templates/README.md runtime/video/templates/src/*.tsx
runtime/video/skills/*/SKILL.md""".split()
LIB = 'libraries/godot/Storepacks/'
STARTERS = 'runtime/blender/library/'
GROUPS = ('core','storepacks','starters')
HEX = re.compile(r'[a-f0-9]{64}\Z')


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def allowed(group, name):
    parts = name.split('/')
    if any(not p or p.startswith('.') or p.endswith((' ','.')) or '~' in p or
           re.search(r'[\x00-\x1f<>:"\\|?*]',p) or (os.path.isreserved(p) if hasattr(os.path,'isreserved') else PureWindowsPath(p).is_reserved()) for p in parts):
        return False
    if group == 'core':
        return any(len(pattern.split('/')) == len(parts) and fnmatch.fnmatchcase(name,pattern) for pattern in CORE)
    if group == 'starters':
        return name.startswith(STARTERS) and len(parts)==4 and (name.endswith(('.glb','.json')) or parts[-1]=='SOURCES.md')
    if group!='storepacks' or not name.startswith(LIB):
        return False
    ext = Path(name).suffix.lower()
    return ext in {'.glb','.png','.ogg','.ttf','.jpg','.jpeg','.webp','.bin'} or (
        ext in {'','.txt','.md'} and Path(name).stem.lower() in {'license','licence','copying','notice','credits','authors','readme'})


def safe(root, rel):
    p = root
    for part in Path(rel).parts:
        if part in ('..','.') or Path(part).anchor:
            raise ValueError(f'Unsafe destination: {rel}')
        p = p / part
        if p.is_symlink() or (p.exists() and getattr(p.lstat(),'st_file_attributes',0) & 1024):
            raise ValueError(f'Linked destination: {p}')
    return p


def atomic_json(path, obj):
    with tempfile.NamedTemporaryFile('w',dir=path.parent,delete=False,encoding='utf-8') as f:
        json.dump(obj,f,indent=2)
    os.replace(f.name,path)


def validate(doc):
    groups = doc['components']
    if doc.get('format') != 1 or not isinstance(groups,dict) or not groups.get('core') or groups.keys()-set(GROUPS):
        raise ValueError('Unsupported release manifest')
    seen = set()
    for group, files in groups.items():
        for name, info in files.items():
            if (not allowed(group,name) or name.casefold() in seen or not HEX.fullmatch(info['sha256'])
                    or type(info['bytes']) != int or not 0 <= info['bytes'] <= 512*1024**2):
                raise ValueError(f'Invalid release entry: {name}')
            seen.add(name.casefold())
    return doc


def source_base(value):
    if '://' in value:
        u = urllib.parse.urlsplit(value)
        if u.scheme != 'https' or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise ValueError('Use a trusted HTTPS release directory or a local folder.')
        return value.removesuffix('/release.json').rstrip('/')
    p = Path(value).expanduser().resolve()
    return str(p.parent if p.name=='release.json' else p)


@contextmanager
def stream(base, name):
    if base.startswith('https://'):
        with urllib.request.urlopen(base+'/'+name,timeout=90) as response:
            if not response.geturl().startswith('https://'):
                raise ValueError('Refusing insecure release redirect.')
            yield response
    else:
        with safe(Path(base),name).open('rb') as f:
            yield f


def manifest(base):
    with stream(base,'release.json') as f:
        raw = f.read(4_000_001)
    if len(raw)>4_000_000:
        raise ValueError('Release manifest too large')
    return validate(json.loads(raw))


def object_file(base, info, storage):
    digest = info['sha256']
    dest = safe(storage,digest)
    if dest.is_file() and dest.stat().st_size==info['bytes'] and sha(dest)==digest:
        return dest
    partial = safe(storage,digest+'.part')
    with stream(base,'objects/'+digest) as src, partial.open('wb') as out:
        remaining = info['bytes']
        while remaining:
            block = src.read(min(remaining,1024**2))
            if not block:
                raise ValueError('Incomplete download: '+digest)
            out.write(block)
            remaining -= len(block)
        if src.read(1):
            raise ValueError('Oversized download: '+digest)
    if sha(partial)!=digest:
        raise ValueError('Download checksum mismatch: '+digest)
    partial.replace(dest)
    return dest


def build(root, out, version, channel='', libraries=()):
    out.mkdir(parents=True,exist_ok=True)
    objs = out/'objects'
    objs.mkdir(exist_ok=True)
    groups = {}
    for group in ('core',*libraries):
        paths = (set(p for pat in CORE for p in root.glob(pat)) if group=='core' else
                 (root/(LIB if group=='storepacks' else STARTERS)).rglob('*'))
        files = {}
        for p in sorted(paths):
            rel = p.relative_to(root).as_posix()
            if not p.is_file() or not allowed(group,rel):
                continue
            safe(root,rel)
            digest = sha(p)
            target = objs/digest
            if not target.is_file() or sha(target)!=digest:
                shutil.copyfile(p,target)
            files[rel] = {'bytes':p.stat().st_size,'sha256':digest}
        if not files:
            raise ValueError(f'Missing release component: {group}')
        groups[group] = files
    doc = validate(dict(format=1,version=version,components=groups))
    atomic_json(out/'release.json',doc)
    with ZipFile(out/'local-agent.zip','w',ZIP_DEFLATED) as archive:
        for name in groups['core']:
            archive.write(root/name,name)
        if channel:
            archive.writestr('installer/channel.txt',source_base(channel)+'\n')
    return doc


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--version',required=True)
    parser.add_argument('--channel',default='',help='Trusted HTTPS or local release directory saved in the bootstrap ZIP.')
    parser.add_argument('--libraries',nargs='*',choices=GROUPS[1:],default=[])
    args = parser.parse_args()
    build(ROOT,args.out.resolve(),args.version,args.channel,args.libraries)
    print('Release ready:',args.out)
