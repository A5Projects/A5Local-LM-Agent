import asyncio
import json
import os
from pathlib import Path
import struct
import unittest

from PIL import Image, ImageStat
from app import godot_library as lib, godot_tools, video, video_tools
from tests import test_skills as fixtures


class LibraryTests(unittest.TestCase):
    def setUp(self):
        fixtures.SkillsCase.setUp(self)
        self.settings.allow_godot_tools = True
        self.game = self.workspace/'my game'
        self.game.mkdir()
        (self.game/'project.godot').write_text('config_version=5\n[application]\nconfig/name="Import test"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n')

    def tool(self, **args):
        return asyncio.run(video_tools.execute(self.settings, self.chat, 'godot_asset_library', args))

    def test_creative_path_settings_persist_and_clear(self):
        from app import config
        from app.main import public_settings, SettingsPayload
        values = dict(godot_storepacks_dir=str(self.root/'art'), blender_executable=str(self.root/'editor/blender.exe'))
        config.update_settings(SettingsPayload(**values).model_dump(exclude_unset=True))
        saved = public_settings(config.load_settings())
        self.assertEqual([saved[k] for k in values],list(values.values()))
        with self.assertRaisesRegex(ValueError,'Storepacks folder not found'):
            lib.search(config.load_settings().model_copy(update={'allow_godot_tools':True,'allow_execution_tools':True}))
        for key in values:
            self.assertEqual(config.update_settings({key:''}).model_dump()[key],'')
            self.assertTrue(Path(saved['default_'+key]).is_absolute())

    def fake(self, uri='Textures/colormap.png'):
        library = self.root/'external/godot/Storepacks'
        pack = library/'kit/models'
        (pack/'Textures').mkdir(parents=True)
        (pack/'.godot').mkdir()
        (pack/'.godot/hidden.png').touch()
        (pack/'tool.gd').touch()
        (pack/'Textures/colormap.png').write_bytes(b'texture')
        (pack.parent/'LICENSE.md').write_text('Pack terms')
        body = json.dumps({'images':[{'uri':uri}]}).encode()
        (pack/'tree.glb').write_bytes(struct.pack('<4sIII4s',b'glTF',2,len(body)+20,len(body),b'JSON')+body)
        self.settings.godot_storepacks_dir = str(library)
        return pack

    def test_import_only_asset_and_dependencies(self):
        pack = self.fake()
        self.assertEqual(self.tool(action='search')['total'], 2)
        item = self.tool(action='search', query='tree model')['items'][0]
        exported = self.tool(action='import', asset_id=item['asset_id'], project='my game')
        self.assertTrue(exported['ok'], exported)
        self.assertEqual(exported['changes']['applied'], 3)
        self.assertEqual((self.game/exported['requested_resource'][6:]).read_bytes(), (pack/'tree.glb').read_bytes())
        self.assertTrue(self.tool(action='import', asset_id=item['asset_id'], project='my game')['already_present'])
        self.settings.confirm_writes = True
        dest = self.game/'assets/storepacks/kit/models/Textures/colormap.png'
        dest.write_text('edited')
        r = self.tool(action='import', asset_id=item['asset_id'], project='my game')
        self.assertEqual(r['changes']['pending'],1)
        self.assertEqual(dest.read_text(),'edited')
        self.assertEqual((pack/'Textures/colormap.png').read_bytes(),b'texture')
        self.settings.allow_godot_tools = False
        with self.assertRaises(ValueError):
            self.tool(action='search')

    def test_install_portable_storepacks(self):
        from app.install_storepacks import import_packs
        pack = self.fake()
        source = Path(self.settings.godot_storepacks_dir)
        target = self.root/'portable/libraries/godot/Storepacks'
        ids = lib.files(source)
        self.assertEqual(import_packs(source,target), (2,3))
        self.assertEqual(lib.files(target),ids)
        self.assertEqual({p.name for p in target.rglob('*') if p.is_file()}, {'colormap.png','LICENSE.md','tree.glb'})
        self.assertTrue((pack/'tool.gd').exists())
        with self.assertRaisesRegex(ValueError,'already exists'):
            import_packs(source,target)
        with self.assertRaisesRegex(ValueError, 'separate folders'):
            import_packs(source,source/'nested')
        (pack/'Textures/colormap.png').unlink()
        with self.assertRaisesRegex(ValueError,'Missing'):
            import_packs(source,self.root/'incomplete')
        self.assertFalse((self.root/'incomplete').exists())

    def test_refuse_external_dependency_and_workspace_overlap(self):
        self.fake('../outside.png')
        key = self.tool(action='search', query='tree')['items'][0]['asset_id']
        r = self.tool(action='import', asset_id=key, project='my game')
        self.assertFalse(r['ok'])
        self.assertFalse((self.game/'assets').exists())
        self.settings.workspace_root = str(Path(self.settings.godot_storepacks_dir).parent)
        with self.assertRaises(ValueError):
            self.tool(action='search')

    @unittest.skipUnless(os.getenv('RUN_NATIVE_GODOT_LIBRARY') == '1', 'Uses local Storepacks, portable Blender and MXC')
    def test_real_model_preview_and_import(self):
        self.settings.allow_blender_tools = True
        items = self.tool(action='search',query='tree model')['items']
        tree = next(i for i in items if Path(i['path']).name=='tree.glb')
        shot = self.tool(action='preview', asset_id=tree['asset_id'])
        self.assertEqual(shot.get('kind'),'video_visual',shot)
        with Image.open(video.job_path(shot['video_job_id'])/'artifacts/library.jpg') as im:
            self.assertGreater(max(ImageStat.Stat(im).stddev), 5)
        result = self.tool(action='import', asset_id=tree['asset_id'], project='my game')
        self.assertTrue(result['ok'],result)
        self.assertTrue((self.game/result['requested_resource'][6:]).is_file())
        imported = asyncio.run(godot_tools.execute(self.settings, {'action':'validate', 'project':'my game'}))
        self.assertTrue(imported['ok'], imported)
