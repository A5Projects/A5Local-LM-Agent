"""Local component recipes. The release feed contains files, never install commands."""
import importlib.util
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import uuid
from zipfile import ZipFile

from release import safe, sha

DEPS = {'core':(), 'execution':(), 'godot':('execution',), 'storepacks':('godot',),
        'blender':(), 'starters':('blender',), 'blender-mcp':('blender',),
        'video':('execution',), 'whisper':('video',), 'phonon':('execution',), 'scylla':('execution',)}
LABELS = {'core':'Agent only', 'execution':'Sandbox (MXC + portable Node)', 'godot':'Godot engine',
          'storepacks':'Godot starter packs', 'blender':'Blender', 'starters':'Blender starter models',
          'blender-mcp':'Opt-in live Blender connector', 'video':'Remotion, FFmpeg and rendering browser',
          'whisper':'Whisper transcription', 'phonon':'English CPU voice', 'scylla':'Character and German CPU voices'}
NODE = 'node-v24.22.2-win-x64'
NODE_SHA = '1c331340fa6cac5e4294725959070a143fa0507195a78ad77eed7943f719aac9'
NODE_ZIP = 'ca1bff5d8ead13c9f2ea404a176db46bd430704d5b5113734049fa365e7799e2'
PHONON = 'ptts-0.7.1-x86_64-pc-windows-msvc'
PHONON_ZIP = 'a9f958e97909044af3dd1560c55cfb146f5dca6dd60dc3261ec0a25d24340e26'
SCYLLA = '1b8482fee277c1e864d46f3a9983a59b3bf29203'


def closure(selected):
    wanted = {'core'}
    def add(name):
        if name not in DEPS:
            raise ValueError(f'Unknown extra: {name}')
        if name not in wanted:
            wanted.add(name)
            for dep in DEPS[name]:
                add(dep)
    for name in selected:
        add(name)
    return [k for k in DEPS if k in wanted]


def call(args, **kwargs):
    subprocess.run(list(map(str,args)),check=True,**kwargs)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def matching(path,digest):
    return path.is_file() and sha(path)==digest


def inventory(root,name,settings):
    # A quick inventory for the menu; recipes do the stronger version/file checks.
    external = settings.get({'storepacks':'godot_storepacks_dir','blender':'blender_executable'}.get(name,''))
    if external:
        return 'external' if Path(external).exists() else 'external path missing: '+external
    probes = {'core':'.venv/Scripts/python.exe','execution':'runtime/execution/node_modules/@microsoft/mxc-sdk/package.json',
              'godot':'runtime/godot/bin/Godot*.exe','storepacks':'libraries/godot/Storepacks','blender':'runtime/blender/blender-*/blender.exe',
              'starters':'runtime/blender/library/office-human.glb','blender-mcp':'runtime/blender-mcp/venv/Scripts/mcp-for-blender.exe',
              'video':'runtime/video/bin/remotion.exe','whisper':'runtime/video/whisper/ggml-base.bin',
              'phonon':'runtime/narration/phonon/ptts.exe','scylla':'runtime/narration/scylla/litert/manifest.json'}
    status = 'present; verify' if any(root.glob(probes[name])) else 'not installed'
    if name in ('phonon','scylla') and status=='not installed':
        sizes = read(Path(__file__).with_name('voices.json'))[name]
        status += f' ({sum(n for _,n in sizes.values())/1024**2:.0f} MiB model/runtime files, plus dependencies)'
    return status


def fetch(root,url,digest):
    cache = safe(root,'.install/cache/'+digest)
    cache.parent.mkdir(parents=True,exist_ok=True)
    if not matching(cache,digest):
        temp = safe(root,'.install/cache/'+digest+'.part')
        call(['curl.exe','--fail','--location','--proto','=https','--proto-redir','=https','--retry','2',
              '--connect-timeout','30','--max-time','1200','--output',temp,url])
        if sha(temp)!=digest:
            raise ValueError('Checksum mismatch: '+url)
        temp.replace(cache)
    return cache


def python(root):
    return safe(root,'.venv/Scripts/python.exe')


def core(root):
    exe = python(root)
    if not exe.exists():
        call([sys._base_executable,'-I','-m','venv',exe.parents[1]])
    # Adopt healthy pre-installer environments without asking pip to contact an index.
    probe = """from importlib import metadata
from pip._vendor.packaging.requirements import Requirement
from pathlib import Path
import sys
try:
 reqs=[Requirement(x) for x in Path(sys.argv[1]).read_text().splitlines() if x.strip() and not x.startswith('#')]
 sys.exit(0 if all(metadata.version(r.name) in r.specifier for r in reqs) else 1)
except metadata.PackageNotFoundError:
 sys.exit(1)
"""
    req = safe(root,'requirements.txt')
    if subprocess.run([exe,'-I','-c',probe,req]).returncode:
        call([exe,'-I','-m','pip','--disable-pip-version-check','install','-r',req])
    else:
        print('Core Python dependencies already installed.')


def recipe_module(path):
    spec = importlib.util.spec_from_file_location('_component_recipe',path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def npm(root, folder):
    node = safe(root,'runtime/execution/node/node.exe')
    cli = safe(root,'.install/npm/'+NODE+'/node_modules/npm/bin/npm-cli.js')
    if not matching(node,NODE_SHA) or not cli.exists():
        archive = fetch(root,'https://nodejs.org/dist/v24.22.2/'+NODE+'.zip',NODE_ZIP)
        with ZipFile(archive) as z:
            for member in z.infolist():
                s = member.filename
                if member.is_dir() or not (s==NODE+'/node.exe' or s.startswith(NODE+'/node_modules/npm/')):
                    continue
                dest = node if s==NODE+'/node.exe' else safe(root,'.install/npm/'+s)
                dest.parent.mkdir(parents=True,exist_ok=True)
                with z.open(member) as src, dest.open('wb') as out:
                    shutil.copyfileobj(src,out)
    env = {**os.environ,'PATH':str(node.parent)+os.pathsep+os.environ['PATH']}
    call([node,cli,'ci','--no-audit','--no-fund','--ignore-scripts'],cwd=folder,env=env)
    return node,env


def npm_ready(folder):
    installed = folder/'node_modules/.package-lock.json'
    if not installed.is_file():
        return False
    lock = read(folder/'package-lock.json')['packages']
    got = read(installed)['packages']
    return all(k in lock and v.get('integrity')==lock[k].get('integrity') for k,v in got.items() if k) and all(
        got.get('node_modules/'+k,{}).get('version')==v for k,v in read(folder/'package.json')['dependencies'].items())


def publish_file(src,dst):
    dst.parent.mkdir(parents=True,exist_ok=True)
    temp = dst.with_name('.install-'+uuid.uuid4().hex)
    try:
        shutil.copyfile(src,temp)
        os.replace(temp,dst)
    finally:
        temp.unlink(missing_ok=True)


def voice(root,name):
    catalog = read(root/'installer/voices.json')[name]
    folder = 'runtime/narration/'+name+'/'
    for rel,(digest,_) in catalog.items():
        dest = safe(root,folder+rel)
        if matching(dest,digest):
            continue
        if name=='phonon' and '/' not in rel:
            archive = fetch(root,'https://github.com/gradium-ai/xn-ptts/releases/download/v0.7.1/'+PHONON+'.zip',PHONON_ZIP)
            with ZipFile(archive) as z, tempfile.TemporaryDirectory() as tmp:
                member, = [n for n in z.namelist() if Path(n).name==rel]
                stage = Path(tmp)/rel
                with z.open(member) as src, stage.open('wb') as out:
                    shutil.copyfileobj(src,out)
                if sha(stage)!=digest:
                    raise ValueError('Phonon executable/license verification failed.')
                publish_file(stage,dest)
        else:
            url = ('https://huggingface.co/gradium/phonon-31m-en/resolve/'+rel.split('/')[-2]+'/'+dest.name
                   if name=='phonon' else 'https://huggingface.co/spybyscript/scyllasband/resolve/v4-20261106-apple/'+rel)
            publish_file(fetch(root,url,digest),dest)
    if name=='scylla':
        base = safe(root,folder.rstrip('/'))
        marker = base/f'python-{sys.version_info.major}.{sys.version_info.minor}'
        pkgs = safe(root,folder+'packages')
        def package_ok(folder):
            source = folder/'scyllasband'
            code = hashlib.sha256(b''.join(p.relative_to(source).as_posix().encode()+b'\0'+p.read_bytes().replace(b'\r\n',b'\n')
                                           for p in sorted(source.rglob('*.py')))).hexdigest()
            return code=='3cdf991ed80283e949b14bd69ee457b5d477b89fc6e9776eff034139bf9e40e7' and all(
                (folder/d).is_dir() for d in ('ai_edge_litert-2.2.0.dist-info','numpy-2.5.5.dist-info','huggingface_hub-2.4.0.dist-info'))
        if not (marker.exists() and package_ok(pkgs)):
            stage = base/('.packages-'+uuid.uuid4().hex)
            call([python(root),'-I','-m','pip','install','--target',stage,'numpy==2.5.5','ai-edge-litert==2.2.0',
                  'huggingface-hub==2.4.0','https://github.com/lowkeytea/scyllasband/archive/'+SCYLLA+'.zip'])
            if not package_ok(stage):
                raise ValueError('New Scylla packages did not match the tested CPU runtime; previous packages kept.')
            if pkgs.exists():
                pkgs.rename(base/('.previous-packages-'+uuid.uuid4().hex))
            stage.rename(pkgs)
            marker.touch()


def provision(root, name, settings):
    runtime = safe(root,'runtime')
    if name=='core':
        return core(root)
    if name=='godot':
        recipe_module(runtime/'godot/install.py').install()
    elif name=='blender':
        if settings.get('blender_executable'):
            if not Path(settings['blender_executable']).is_file():
                raise ValueError('Configured external Blender is missing. Correct its path in Settings.')
            print('Keeping external Blender.')
        else:
            recipe_module(runtime/'blender/install.py').install()
    elif name=='execution':
        folder = safe(root,'runtime/execution')
        if not (matching(folder/'node/node.exe',NODE_SHA) and npm_ready(folder) and
                (folder/'node_modules/@microsoft/mxc-sdk/package.json').is_file()):
            npm(root,folder)
    elif name=='video':
        folder = safe(root,'runtime/video')
        if not (npm_ready(folder) and all((folder/f).is_file() for f in ('bin/ffmpeg.exe','bin/remotion.exe','bin/ffprobe.exe','bin/version.json'))
                and any((folder/'node_modules/.remotion').rglob('chrome-headless-shell.exe'))):
            node,env = npm(root,folder)
            call([node,'node_modules/ffmpeg-static/install.js'],cwd=folder,env=env)
            call([node,'setup.mjs'],cwd=folder,env=env)
    elif name=='whisper':
        recipe = recipe_module(runtime/'video/setup_whisper.py')
        pins = read(root/'installer/whisper.json')
        missing = [n for n,d in pins.items() if not matching(safe(root,'runtime/video/whisper/'+n),d)]
        if missing:
            with ZipFile(fetch(root,recipe.RELEASE,recipe.ZIP_SHA)) as z, tempfile.TemporaryDirectory() as tmp:
                exe, = [Path(n) for n in z.namelist() if Path(n).name=='whisper-cli.exe']
                for n in missing:
                    stage = Path(tmp)/n
                    with z.open((exe.parent/n).as_posix()) as src, stage.open('wb') as out:
                        shutil.copyfileobj(src,out)
                    if sha(stage)!=pins[n]:
                        raise ValueError('Whisper runtime verification failed: '+n)
                    publish_file(stage,safe(root,'runtime/video/whisper/'+n))
        model = safe(root,'runtime/video/whisper/ggml-base.bin')
        if not matching(model,recipe.MODEL_SHA):
            publish_file(fetch(root,recipe.MODEL,recipe.MODEL_SHA),model)
    elif name in ('phonon','scylla'):
        voice(root,name)
    elif name=='blender-mcp':
        env = safe(root,'runtime/blender-mcp/venv')
        exe = env/'Scripts/python.exe'
        if not exe.exists():
            call([sys._base_executable,'-I','-m','venv',env])
        if not (env/'Lib/site-packages/mcp_for_blender-2.3.1.dist-info').is_dir() or not (env/'Scripts/mcp-for-blender.exe').is_file():
            call([exe,'-I','-m','pip','install','mcp-for-blender==2.3.1'])
    elif name=='starters' and not (runtime/'blender/library/office-human.glb').is_file():
        raise ValueError('Missing Blender starter library. Choose a release feed with starter assets.')
    elif name=='storepacks' and not Path(settings.get('godot_storepacks_dir') or root/'libraries/godot/Storepacks').is_dir():
        raise ValueError('No Storepacks installed. Select a release with Storepacks or configure an existing library in Settings.')
