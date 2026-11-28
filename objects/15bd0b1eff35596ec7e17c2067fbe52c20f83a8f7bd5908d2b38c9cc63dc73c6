"""Codex/CLI entry point for the same data-only portable asset renderer."""
import argparse
import asyncio
from pathlib import Path
import tempfile

from . import blender_assets, config


async def render(scene, output):
    source = scene.absolute()
    if source.is_symlink() or not source.is_file():
        raise ValueError('Choose an ordinary scene JSON file.')
    settings = config.load_settings().model_copy(update=dict(workspace_root=str(source.parent.resolve()), allow_execution_tools=True, allow_blender_tools=True))
    blender_assets.check(settings)
    if Path(output).name != output or output in {'', '.', '..'} or ':' in output:
        raise ValueError('Output must name a new folder next to the scene JSON.')
    destination = source.parent / output
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f'Output already exists: {destination}')
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        root = Path(tmp)
        work = root/'work'
        work.mkdir()
        await blender_assets.preview(settings, {'id':'local-cli'}, work, source.name)
        (work/'views.jpg').rename(root/'asset/views.jpg')
        blender_assets.retain_views(work, root/'asset')
        (root/'asset').rename(destination)
    return destination


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Render scene JSON to Blend, GLB, preview sheet and individual PNGs without a live editor.')
    parser.add_argument('scene', type=Path)
    parser.add_argument('output', help='New directory name beside the input. Existing folders are never reused.')
    args = parser.parse_args()
    print(asyncio.run(render(args.scene, args.output)))
