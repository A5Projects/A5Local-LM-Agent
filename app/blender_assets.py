"""Data-only interface to the portable Blender renderer. No model-authored host code."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import subprocess
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import config, execution
from .skill_runtime import windows_process_job
from .workspace.sandbox import WorkspaceError


DRIVER = config.APP_ROOT / 'runtime/blender/build_asset.py'
VIEWS = ('front', 'rear', 'top')
SLOT = asyncio.Semaphore(1)
Number = Annotated[float, Field(ge=-10000, le=10000, allow_inf_nan=False)]
Unit = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Length = Annotated[float, Field(gt=0, le=10000, allow_inf_nan=False)]
Vec = tuple[Number, Number, Number]
Name = Annotated[str, Field(min_length=1, max_length=60, pattern=r'^[\w .-]+$')]


class Fields(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Material(Fields):
    color: tuple[Unit, Unit, Unit] = (.55, .6, .65)
    metallic: Unit = 0
    roughness: Unit = .45


class Part(Fields):
    name: Name
    kind: Literal['box', 'sphere', 'cylinder', 'cone', 'torus', 'mesh', 'tube']
    material: Name | None = None
    position: Vec = (0, 0, 0)
    rotation_deg: Vec = (0, 0, 0)
    size: tuple[Length, Length, Length] | None = None
    bevel: float = Field(default=0, ge=0, le=100)
    smooth: bool = False
    vertices: list[Vec] = Field(default_factory=list, max_length=30000)
    faces: list[Annotated[list[Annotated[int, Field(ge=0, strict=True)]], Field(min_length=3, max_length=32)]] = Field(default_factory=list, max_length=30000)
    points: list[Vec] = Field(default_factory=list, max_length=1000)
    radius: Length = .05

    @model_validator(mode='after')
    def geometry(self):
        if self.kind == 'mesh':
            if len(self.vertices) < 3 or not self.faces or any(max(f) >= len(self.vertices) or len(set(f)) != len(f) for f in self.faces):
                raise ValueError(f'{self.name}: supply vertices and faces with distinct, in-range, zero-based indices.')
        elif self.vertices or self.faces:
            raise ValueError('vertices/faces are only for mesh parts.')
        if (self.kind == 'tube' and len(self.points) < 2) or (self.kind != 'tube' and self.points):
            raise ValueError('Supply points only for a tube (two or more).')
        if self.bevel and self.kind not in ('box', 'cone', 'cylinder'):
            raise ValueError('Edge bevels are supported on boxes, cones and cylinders.')
        if self.size and self.kind in ('mesh', 'tube'):
            raise ValueError('Mesh vertices and tube points use local units; omit size.')
        return self


class StarterEdit(Fields):
    offset: Vec = (0, 0, 0)
    scale: tuple[Length, Length, Length] = (1, 1, 1)
    material: Name | None = None


class Scene(Fields):
    library_asset: Annotated[str, Field(pattern=r'^[a-z0-9][a-z0-9-]{0,59}$')] | None = None
    library_edits: dict[Name, StarterEdit] = Field(default_factory=dict, max_length=192)
    materials: dict[Name, Material] = Field(default_factory=dict, max_length=96)
    objects: list[Part] = Field(default_factory=list, max_length=192)

    @model_validator(mode='after')
    def references(self):
        if not self.library_asset and (not self.objects or self.library_edits):
            raise ValueError('Provide objects or a library_asset; library_edits require a starter.')
        if any(edit.material and edit.material not in self.materials for edit in self.library_edits.values()):
            raise ValueError('Define the replacement material in materials first.')
        if len({obj.name for obj in self.objects}) != len(self.objects):
            raise ValueError('Object names must be unique.')
        for obj in self.objects:
            if obj.material and obj.material not in self.materials:
                raise ValueError(f'{obj.name}: unknown material {obj.material}.')
        if sum(len(obj.vertices) + sum(map(len, obj.faces)) + 16 * len(obj.points) for obj in self.objects) > 400000:
            raise ValueError('Scene exceeds the preview geometry budget; simplify the mesh.')
        return self


EXAMPLE = {'materials': {'brass': {'color': [.65, .36, .09], 'metallic': .75}},
           'objects': [{'name': 'Body', 'kind': 'box', 'size': [2, 1, .5], 'bevel': .08, 'material': 'brass'}]}


def executable(settings):
    exe = Path(settings.blender_executable or config.DEFAULT_BLENDER)
    execution.no_links(Path(exe.anchor), exe)
    if not exe.is_file():
        raise WorkspaceError(f'Blender not found: {exe}. Select a trusted blender.exe in Settings > Godot and Blender paths, or run setup-blender.bat.')
    workspace = Path(settings.workspace_root).resolve()
    for path in (exe.parent, DRIVER.parent, config.DATA_DIR):
        private = path.resolve()
        if private.is_relative_to(workspace) or workspace.is_relative_to(private):
            raise WorkspaceError('Select a project workspace separate from the Blender runtime, driver and private job cache.')
    return exe


def check(settings):
    if not (settings.allow_blender_tools and settings.allow_execution_tools):
        raise WorkspaceError('Enable Blender asset tools and Execution tools in Settings.')
    executable(settings)
    if not DRIVER.is_file():
        raise WorkspaceError('Blender asset driver missing; repair the agent installation.')


async def preview(settings, job, work, scene_path, asset_id=''):
    from . import video
    from PIL import Image, ImageDraw
    if asset_id:
        scene = Scene(library_asset=asset_id)
    else:
        source = video.source_path(settings, scene_path)
        if source.suffix.lower() != '.json':
            raise WorkspaceError('Choose a workspace .json asset description, not Python or a .blend file.')
        with source.open('rb') as stream:
            raw = stream.read(4_000_001)
        if len(raw) > 4_000_000:
            raise WorkspaceError('Scene description exceeds 4 MB.')
        scene = Scene.model_validate_json(raw)
    spec = scene.model_dump()
    starter = {}
    if scene.library_asset:
        from . import blender_library
        starter = await execution.joined_thread(blender_library.stage, scene.library_asset, work)
        parts = set(starter['parts'])
        if set(scene.library_edits) - parts or any(o.name in parts for o in scene.objects):
            raise WorkspaceError('Edit known starter parts only and give additions new names. Starter parts: '+', '.join(starter['parts']))
        spec['starter_credit'] = starter['credit']+'; '+starter['license']+'; '+starter['source']
    (work / 'scene.json').write_text(json.dumps(spec), encoding='utf-8')
    await render(settings, work, DRIVER)
    sheet = Image.new('RGB', (1200, 426), '#182024')
    draw = ImageDraw.Draw(sheet)
    for i, label in enumerate(('Front three-quarter', 'Rear three-quarter', 'Top')):
        with Image.open(work / f'view{i}.png') as image:
            if image.size != (400, 400):
                raise WorkspaceError('Unexpected Blender preview dimensions.')
            sheet.paste(image.convert('RGB'), (400*i, 0))
        draw.text((400*i + 10, 407), label, fill='white')
    sheet.save(work / 'views.jpg', quality=88)
    cache = work.parent / 'asset'
    cache.mkdir()
    for ext in ('blend', 'glb'):
        src = work / ('asset.' + ext)
        if not src.is_file() or not src.stat().st_size:
            raise WorkspaceError('Blender did not finish both asset formats.')
        src.replace(cache / src.name)
    return {'preview_id': job['id'], 'scene_path': scene_path, **starter, 'objects': len(scene.objects)+len(starter.get('parts',[])),
            'formats': ['blend', 'glb']}


def retain_views(work, destination):
    names = []
    for index, view in enumerate(VIEWS):
        names.append(f'{view}.png')
        (work / f'view{index}.png').replace(destination / names[-1])
    return names


async def render(settings, work, driver):
    home = work.parent / 'home'
    command = [str(executable(settings)), '--background', '--factory-startup', '--disable-autoexec', '--offline-mode',
               '--threads', '4', '--python-exit-code', '1', '--python', str(driver)]
    env = execution.minimal_environment(home, command)
    for key in ('CONFIG', 'SCRIPTS', 'EXTENSIONS', 'DATAFILES'):
        directory = home / key.lower()
        directory.mkdir(exist_ok=True)
        env['BLENDER_USER_' + key] = str(directory)
    async with SLOT:
        log = work / 'render.log'
        with log.open('wb') as out:
            proc = await asyncio.create_subprocess_exec(*command, cwd=work, env=env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
            group = windows_process_job(proc.pid)
            try:
                if not group:
                    raise WorkspaceError('Could not attach portable Blender to a kill-on-close job.')
                await asyncio.wait_for(proc.wait(), settings.video_timeout_seconds)
            except asyncio.TimeoutError:
                raise WorkspaceError('Blender preview timed out; simplify the scene or increase the video job timeout.') from None
            finally:
                if group:
                    group[0].CloseHandle(group[1])
                elif proc.returncode is None:
                    proc.kill()
                await proc.wait()
        if proc.returncode:
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size - 2400))
                raise WorkspaceError(f'Blender exited {proc.returncode}: ' + stream.read().decode('utf-8', 'replace'))
