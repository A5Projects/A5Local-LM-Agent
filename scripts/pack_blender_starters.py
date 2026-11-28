"""Curator-only: build the bundled catalog from known local assets, never during a run.

Run in factory-startup/offline Blender after makehuman_starter.py, from local-lm-agent.
"""
import hashlib
import json
from pathlib import Path

import bpy

root = Path(__file__).resolve().parents[1]
library = root/'runtime/blender/library'
arena = root/'libraries/godot/Storepacks/starter-kit-basic-scene/sample/Mini Arena/Models/GLB format'


def register(key, title, words, credit, source, path=None):
    dest = library/(key+'.glb')
    if path:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(path))
        for ob in list(bpy.context.scene.objects):
            if ob.type in ('CAMERA','LIGHT'):
                bpy.data.objects.remove(ob,do_unlink=True)
        bpy.ops.export_scene.gltf(filepath=str(dest),export_format='GLB',export_cameras=False)
    with dest.open('rb') as f:
        sha = hashlib.file_digest(f,'sha256').hexdigest()
    (library/(key+'.json')).write_text(json.dumps(dict(title=title,tags=words,credit=credit,
        license='CC0-1.0',source=source,sha256=sha),indent=2)+'\n',encoding='utf-8')


register('office-human','Office worker','human character male person white shirt necktie black pants trousers shoes',
         'MakeHuman Community; formal tie and white-shirt material by Margaret Toigo',
         'https://static.makehumancommunity.org/assets/assetpacks/suits01.html')
register('toy-car','Toy Car','car vehicle automobile coupe toy glass wheels',
         'Guido Odendahl and Eric Chadwick (Khronos glTF Sample Assets)', 'https://github.com/KhronosGroup/glTF-Sample-Assets/tree/main/Models/ToyCar',
         root/'data/mh-library-toycar.glb')
for key,title,words in [('tree','Arena tree','tree foliage plant nature low-poly'),('trophy','Cup trophy','prop cup trophy prize award')]:
    register(key,title,words,'Kenney - Mini Arena; additional credit: Tony Sch\u00e4r','https://kenney.nl/assets/mini-arena',arena/(key+'.glb'))
