"""Curated, offline Blender starters. Only copied, fingerprinted GLBs reach the driver."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import struct

from . import config, execution
from .workspace.sandbox import WorkspaceError

ROOT = config.APP_ROOT/'runtime/blender/library'
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,59}')
LIMIT = 128 * 1024**2


def source(path, limit):
    execution.no_links(ROOT.parent, path)
    if not path.is_file() or path.stat().st_nlink != 1 or not 0 < path.stat().st_size <= limit:
        raise WorkspaceError('Missing, linked or oversized Blender library file: '+path.name)
    return path


def metadata(key):
    if not isinstance(key,str) or not ID.fullmatch(key):
        raise WorkspaceError('Use an asset_id returned by the Blender library.')
    f = source(ROOT/(key+'.json'), 16384)
    row = json.loads(f.read_text(encoding='utf-8'))
    if not all(isinstance(row.get(k),str) and row[k] for k in ('title','tags','credit','license','source','sha256')):
        raise WorkspaceError('Invalid library metadata: '+key)
    return {k:row[k] for k in ('title','tags','credit','license','source','sha256')}


def search(settings, query='', page=1):
    from .blender_assets import check
    check(settings)
    if type(page) != int or page < 1 or not isinstance(query,str):
        raise WorkspaceError('Use text keywords and page numbers starting at one.')
    items = []
    for path in sorted(ROOT.glob('*.json')):
        info = metadata(path.stem)
        if all(w in (path.stem+' '+info['title']+' '+info['tags']).casefold() for w in query.casefold().split()):
            items.append({'asset_id':path.stem, **{k:info[k] for k in ('title','tags','license','credit')}})
    return {'ok':True,'total':len(items),'page':page,'items':items[(page-1)*20:page*20],
            'next_step':'Preview with asset_id. To customize, write a scene JSON with library_asset and library_edits keyed by the returned mesh names, then preview scene_path.'}


def stage(key, work):
    info = metadata(key)
    src = source(ROOT/(key+'.glb'), LIMIT)
    dest = work/'starter.glb'
    shutil.copyfile(src,dest)
    with dest.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest() != info['sha256']:
            raise WorkspaceError('Starter fingerprint changed; ask the library curator to verify it.')
        f.seek(0)
        header = f.read(20)
        if len(header) != 20:
            raise WorkspaceError('Incomplete library GLB.')
        magic,version,size,length,kind = struct.unpack('<4sIII4s',header)
        if (magic,version,kind) != (b'glTF',2,b'JSON') or size != dest.stat().st_size or length > min(size-20,4*1024**2):
            raise WorkspaceError('Invalid library GLB header.')
        doc = json.loads(f.read(length))
    if any('uri' in e for k in ('images','buffers') for e in doc.get(k,[])):
        raise WorkspaceError('Library starters must be self-contained. Pack external textures and buffers first.')
    names = [node.get('name') for node in doc.get('nodes',[]) if 'mesh' in node]
    if not names or None in names or len(set(names)) != len(names):
        raise WorkspaceError('Starter mesh objects must have unique names.')
    return {'asset_id':key,'parts':names,**{k:info[k] for k in ('title','credit','license','source')}}
