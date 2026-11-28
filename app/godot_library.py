"""Read-only, data-only source for reusable assets from the installed starter packs."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import struct
from urllib.parse import unquote

from . import config, execution
from .workspace.sandbox import WorkspaceError

TYPES = {'.glb': 'model', '.png': 'image', '.ogg': 'sound', '.ttf': 'font'}
LIMIT = 64 * 1024 * 1024


def schema():
    return {'type':'function', 'function':{'name':'godot_asset_library',
        'description':'Search the read-only Godot Storepacks for starter models, textures, sprites, sounds or fonts before building from scratch. Search with optional keywords/page. Preview a result by asset_id (model previews use the Blender asset tool permission). Import an asset and dependencies by ID into a workspace Godot project; returns its res:// path. No scripts, scenes, or whole-pack copies.',
        'parameters':{'type':'object','additionalProperties':False,'required':['action'],'properties':{
            'action':{'type':'string','enum':['search','preview','import']}, 'query':{'type':'string'},
            'page':{'type':'integer','minimum':1}, 'asset_id':{'type':'string'},
            'project':{'type':'string','description':'Workspace-relative folder containing project.godot; required for import.'}}}}}


def check(settings):
    if not (settings.allow_execution_tools and settings.allow_godot_tools):
        raise WorkspaceError('Enable Godot and execution tools to use the starter library.')
    lib = Path(settings.godot_storepacks_dir or config.DEFAULT_STOREPACKS)
    execution.no_links(Path(lib.anchor), lib)
    if not lib.is_dir():
        raise WorkspaceError(f'Storepacks folder not found: {lib}. Set the folder in Settings > Godot and Blender paths.')
    ws, lib = Path(settings.workspace_root).resolve(), lib.resolve()
    if ws.is_relative_to(lib) or lib.is_relative_to(ws):
        raise WorkspaceError('Select a project workspace separate from the read-only Storepacks library.')
    return lib


def ordinary(path):
    info = path.lstat()
    return not (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or path.is_symlink())


def files(root):
    entries = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        base = Path(folder)
        dirs[:] = [d for d in dirs if not d.startswith('.') and d.lower() not in {'node_modules','__pycache__'} and ordinary(base/d)]
        for name in names:
            path = base/name
            if name.startswith('.') or path.suffix.lower() not in TYPES or not ordinary(path) or not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if '/' in rel and path.stat().st_nlink == 1:
                entries[hashlib.sha256(rel.encode()).hexdigest()[:16]] = rel
    return entries


def search(settings, query='', page=1):
    root = check(settings)
    if not isinstance(query, str) or type(page) is not int or page < 1:
        raise WorkspaceError('Use text keywords and a page number starting at 1.')
    words = query.casefold().split()
    matches = []
    for key, rel in sorted(files(root).items(), key=lambda item:item[1].casefold()):
        kind = TYPES[Path(rel).suffix.lower()]
        if all(word in (kind + ' ' + rel.casefold()) for word in words):
            matches.append({'asset_id': key, 'kind': kind, 'path': rel})
    return {'ok':True, 'library':'Storepacks', 'total':len(matches), 'page':page,
            'pages':(len(matches)+19)//20, 'items':matches[(page-1)*20:page*20]}


def read_path(root, rel):
    from .video import relative_path
    rel = relative_path(rel)
    if any(p.startswith('.') for p in Path(rel).parts):
        raise WorkspaceError('Private library paths are not assets.')
    src = root/rel
    execution.no_links(Path(root.anchor), src)
    if not src.is_file() or not ordinary(src) or src.stat().st_nlink != 1 or src.stat().st_size > LIMIT:
        raise WorkspaceError('Missing, linked or oversized library input: ' + rel)
    return src


def dependencies(model):
    with model.open('rb') as f:
        header = f.read(20)
        if len(header) != 20:
            raise WorkspaceError('Incomplete GLB header.')
        magic, version, total, length, kind = struct.unpack('<4sIII4s', header)
        if (magic, version, kind) != (b'glTF', 2, b'JSON') or total != model.stat().st_size or length > min(4*1024**2, total-20):
            raise WorkspaceError('Unsupported GLB header.')
        doc = json.loads(f.read(length))
    if set(doc.get('extensionsUsed', [])) - {'KHR_texture_transform', 'KHR_materials_unlit'}:
        raise WorkspaceError('Unsupported GLB extension; the library cannot verify all external dependencies.')
    for group, allowed in [('images',{'.png','.jpg','.jpeg','.webp'}), ('buffers',{'.bin'})]:
        for entry in doc.get(group, []):
            uri = entry.get('uri')
            if uri is None or uri.startswith('data:'):
                continue
            name = unquote(uri)
            if any(c in name for c in ':?#\\') or name.startswith('/') or any(p in {'','..','.'} or p.startswith('.') for p in name.split('/')) or Path(name).suffix.lower() not in allowed:
                raise WorkspaceError('Model has an unsupported external dependency.')
            yield Path(name)


def stage(settings, key, work):
    root = check(settings)
    rel = files(root).get(key)
    if not rel:
        raise WorkspaceError('Unknown asset ID; search the library again.')
    main = Path(rel)
    staged = {}
    total = 0

    def copy(path):
        nonlocal total
        if path in staged:
            return
        src = read_path(root, path)
        total += src.stat().st_size
        if total > LIMIT or len(staged) >= 64:
            raise WorkspaceError('Asset and dependencies exceed the library import limit.')
        out = work/'source'/path
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out)
        staged[path] = out

    copy(main)
    if main.suffix.lower() == '.glb':
        for dep in dependencies(staged[main]):
            copy(main.parent/dep)
    for parent in main.parents:
        if parent == Path('.'):
            break
        for notice in ('LICENSE.md','License.txt','LICENSE'):
            if (root/parent/notice).is_file():
                copy(parent/notice)
    return main, staged


def import_files(settings, project, main, staged, job):
    from . import video
    project = Path(video.relative_path(project))
    video.source_path(settings, (project/'project.godot').as_posix())
    prefix = Path('assets/storepacks')
    outputs = []
    for rel, source in staged.items():
        destination = (project/prefix/rel).as_posix()
        before = video.output_before(settings, destination)
        if before != execution.digest(source):
            outputs.append((destination, source, before))
    result = video.publish(settings, job, outputs) if outputs else {'ok':True,'already_present':True}
    changes = result.get('changes', {})
    ready = not any(changes.get(key) for key in ('pending','blocked','conflicting'))
    return {'requested_resource':'res://' + (prefix/main).as_posix(), 'ready_in_project':ready, **result}


async def preview(settings, main, staged, work):
    from PIL import Image
    source = staged[main]
    if main.suffix.lower() == '.glb':
        from . import blender_assets
        blender_assets.check(settings)
        (work/'source-path.txt').write_text(str(source.relative_to(work)), encoding='utf-8')
        await blender_assets.render(settings, work, blender_assets.DRIVER.with_name('preview_library.py'))
    elif main.suffix.lower() == '.png':
        with Image.open(source) as im:
            if im.width * im.height > 32000000:
                raise WorkspaceError('Preview image is too large.')
            im.thumbnail((640,640))
            rgba = im.convert('RGBA')
            canvas = Image.new('RGB', rgba.size, '#424954')
            canvas.paste(rgba, mask=rgba.getchannel('A'))
            canvas.save(work/'library.jpg', quality=88)
    return {'asset':main.as_posix(),'kind_of_asset':TYPES[main.suffix.lower()],
            'size_bytes':source.stat().st_size, 'files':[p.as_posix() for p in staged]}
