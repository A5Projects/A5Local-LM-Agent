# Starter library sources

These are static, locally curated GLBs, not downloaded or generated during agent runs.
Each adjacent JSON records the final GLB fingerprint. Additional categories need no
application changes. The test character is not an installation of MPFB or the
MakeHuman editor. Its UVs come from the original fitted meshes.

## Rebuild inputs

The curator scripts expect these names in the app's private `data` folder. SHA-256
identifies the exact source bytes used here independently of upstream URL changes.

| Local name | Source | SHA-256 |
|---|---|---|
| mh-base.obj | [MakeHuman HM08](https://raw.githubusercontent.com/makehumancommunity/makehuman/master/makehuman/data/3dobjs/base.obj) | 8e761e6624b8f54536409135d1636da63b32486a90d4897f84e121d144f6fb4c |
| mh-male.target | [Young male](https://raw.githubusercontent.com/makehumancommunity/makehuman/master/makehuman/data/targets/macrodetails/caucasian-male-young.target) | 70e228ba7164737dae664454394536fc5935fa48d333c1a97d77e2dc6eacc5f5 |
| mh-build.target | [Average build](https://raw.githubusercontent.com/makehumancommunity/makehuman/master/makehuman/data/targets/macrodetails/universal-male-young-averagemuscle-averageweight.target) | 4ba5396ddabda448ece15650a566fbebfbb10239256ccb201e8f883429e12249 |
| mh-suits-primary.zip | [Suits 01](https://files.makehumancommunity.org/asset_packs/suits01/suits01_cc0.zip) | 2b1d8676f3863b188e9eea98c1d8f234543d54c440e791d92b819f8ee1861f19 |
| mh-system.zip | [System assets](https://files.makehumancommunity.org/asset_packs/makehuman_system_assets/makehuman_system_assets_cc0.zip) | b542127a8e25547c7c29c19f2d1d2adb9a664c80396ecd694095dbc8028a0107 |
| mh-materials.zip | [System clothes materials 01](https://files.makehumancommunity.org/asset_packs/system_clothes_materials01/system_clothes_materials01_cc0.zip) | d99fdd8d393b46c545ad40ac6f1304c43dd47e215300e0021d740124b5cd05f5 |
| mh-library-toycar.glb | [Toy Car](https://raw.githubusercontent.com/KhronosGroup/glTF-Sample-Assets/main/Models/ToyCar/glTF-Binary/ToyCar.glb) | 01a60862de55cd4b9f3acfab0b0def86451800f9c42467fcd61052c16cb9838c |

Tree and trophy are the local Kenney Mini Arena 1.0 GLBs with their shared colormap
embedded. Their original license is in the installed Godot pack alongside the Models folder.

For an intentional maintainer rebuild from the app directory, use the fixed portable
Blender with `--background --factory-startup --disable-autoexec --offline-mode --python-exit-code 1`.
First run `--python scripts/makehuman_starter.py -- data runtime/blender/library/office-human.glb`,
then `--python scripts/pack_blender_starters.py`. Review the renders and fingerprints
before accepting an updated master. Normal use does not require the source archives.
