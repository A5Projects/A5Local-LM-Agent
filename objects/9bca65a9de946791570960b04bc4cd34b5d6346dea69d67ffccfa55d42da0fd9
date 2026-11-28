"""User-run import into the portable library. Never called by agent tools."""
import argparse
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from . import config, execution, godot_library as library


def import_packs(source, destination):
    source, destination = (Path(os.path.abspath(p)) for p in (source, destination))
    for p in (source, destination):
        execution.no_links(Path(p.anchor), p)
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise ValueError('Source and destination must be separate folders.')
    if destination.exists():
        raise ValueError(f'Library already exists: {destination}. It was not changed. To use another collection directly, select it in Settings.')
    assets = library.files(source) if source.is_dir() else {}
    if not assets:
        raise ValueError('No supported assets found. Select the Storepacks directory containing pack subfolders.')
    paths = {Path(rel) for rel in assets.values()}
    for asset in tuple(paths):
        if asset.suffix.lower() == '.glb':
            paths.update(asset.parent / dep for dep in library.dependencies(library.read_path(source,asset)))
    # Retain pack documentation and attribution, including notices next to fonts/textures.
    for folder in {p for asset in paths for p in asset.parents}:
        execution.no_links(source, source/folder)
        for file in (source/folder).iterdir():
            if file.name.casefold().split('.')[0] in {'license','licence','copying','notice','credits','authors','readme'} and file.suffix.lower() in {'','.txt','.md'} and file.is_file():
                paths.add(folder/file.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix='.import-') as tmp:
        staged = Path(tmp)/'library'
        for rel in sorted(paths):
            src = library.read_path(source, rel)
            out = staged/rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src,out)
        if library.files(staged) != assets:
            raise ValueError('Staged asset catalog differs from the source. Nothing installed.')
        staged.rename(destination)
    return len(assets), len(paths)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Existing directory containing the individual packs')
    try:
        assets, files = import_packs(parser.parse_args().source, config.DEFAULT_STOREPACKS)
        print(f'Installed {assets} assets ({files} files including dependencies and notices) in {config.DEFAULT_STOREPACKS}')
    except (OSError, ValueError) as exc:
        parser.exit(1, f'Import failed: {exc}\n')
