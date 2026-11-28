import asyncio
import os
import runpy
import socket
import subprocess
import time
import unittest
from unittest.mock import AsyncMock, patch

from app import blender_assets, blender_live, config, execution, godot_tools, render_asset, video, video_tools
from app.tools.workspace_tools import WorkspaceToolkit, tool_schemas
from tests import test_skills as fixtures


class CreativeToolsTests(unittest.TestCase):
    setUp = fixtures.SkillsCase.setUp

    def test_separate_permissions(self):
        names = lambda: {tool['function']['name'] for tool in tool_schemas(self.settings)}
        self.assertTrue({'blender_live', 'godot_project'}.isdisjoint(names()))
        self.settings.allow_blender_live_tools = self.settings.allow_godot_tools = True
        self.assertTrue({'blender_live', 'godot_project'} <= names())
        with patch.object(execution, 'request_permission', AsyncMock(return_value={'ok': False})), patch.object(blender_live, 'call') as call:
            res = asyncio.run(blender_live.execute(self.settings, {'action':'edit', 'code':'import bpy'}))
            self.assertFalse(res['ok'])
            call.assert_not_called()
        self.settings.allow_execution_tools = False
        self.assertTrue({'blender_live', 'godot_project'}.isdisjoint(names()))

    def test_project_inventory(self):
        self.settings.allow_godot_tools = True
        project = self.workspace/'game'
        (project/'.godot').mkdir(parents=True)
        (project/'project.godot').write_text('config_version=5')
        (project/'main.tscn').touch()
        (project/'.godot/cache.tscn').touch()
        self.assertEqual(asyncio.run(godot_tools.execute(self.settings, {'action':'inspect','project':'game'}))['paths'], ['main.tscn'])
        with self.assertRaises(ValueError):
            asyncio.run(godot_tools.execute(self.settings, {'action':'run','project':'game','scene':'../other.tscn'}))

    def test_blender_path_override(self):
        exe = self.root/'Installed Blender'/'blender.exe'
        exe.parent.mkdir()
        self.settings.blender_executable = str(exe)
        with self.assertRaisesRegex(ValueError, 'Blender not found'):
            blender_assets.executable(self.settings)
        exe.touch()
        self.assertEqual(blender_assets.executable(self.settings),exe)
        self.settings.workspace_root = str(exe.parent)
        with self.assertRaisesRegex(ValueError, 'separate'):
            blender_assets.executable(self.settings)

    def test_direction_check_without_evidence(self):
        result = godot_tools.direction_checks(['Wait','W','A','S'], 'AGENT_MOTION {"step":3,"space":"2D","right":0,"forward":0}\n'
            'AGENT_MOTION {"step":4,"space":"3D","right":1,"forward":1}')
        self.assertEqual([c['status'] for c in result], ['inconclusive']*3)

    def test_playtest_gates_and_bounds(self):
        toolkit = WorkspaceToolkit(self.settings,self.chat)
        run = lambda **args: asyncio.run(toolkit.execute('godot_project',{'action':'playtest','project':'game',**args}))
        self.assertFalse(run()['ok'])
        self.settings.allow_godot_tools = True
        self.assertFalse(run(steps=['W']*5)['ok'])
        self.assertFalse(run(steps=['Unknown key'])['ok'])
        self.assertFalse(run(frames=0)['ok'])
        self.assertFalse(run(output='outside.jpg')['ok'])

    def test_incomplete_capture_is_not_a_visual_pass(self):
        with self.assertRaisesRegex(ValueError,'not verified'):
            godot_tools.collect_frames(self.root,self.workspace,[],self.root/'artifacts')

    @unittest.skipUnless(os.getenv('RUN_NATIVE_GODOT_PLAYTEST')=='1','Requires Godot, MXC and a graphics driver')
    def test_playtest_input_and_visual_handoff(self):
        self.settings.allow_godot_tools = True
        self.settings.allow_video_tools = False
        project = self.workspace/'test-game'
        project.mkdir()
        (project/'project.godot').write_text('config_version=5\n[application]\nrun/main_scene="res://main.tscn"\n'
            '[rendering]\nrenderer/rendering_method="gl_compatibility"\n')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n'
            '[ext_resource type="Script" path="res://main.gd" id="1"]\n[node name="Main" type="Node2D"]\nscript=ExtResource("1")\n')
        (project/'main.gd').write_text('extends Node2D\nvar moved := false\n'
            'func _process(_dt):\n if Input.is_key_pressed(KEY_W):\n  position.y += 1\n  moved=true\n  queue_redraw()\n'
            ' if Input.is_key_pressed(KEY_D):\n  position.x += 1\n'
            'func _draw():\n draw_rect(Rect2(0,0,2000,2000),Color.WHITE)\n'
            ' if moved:\n  draw_rect(Rect2(0,0,350,2000),Color.BLUE)\n')
        before = {p.name:p.read_bytes() for p in project.iterdir()}
        call = WorkspaceToolkit(self.settings,self.chat).execute
        res = asyncio.run(call('godot_project',{'action':'playtest','project':'test-game','frames':12,'steps':['W','D'],'track_node':'.'}))
        self.assertTrue(res['ok'],res)
        self.assertEqual(res['kind'],'video_visual')
        self.assertGreater(res['views'][0]['dominant_color_fraction'],.99)
        self.assertGreater(res['views'][1]['mean_pixel_change_0_to_255'],20)
        self.assertEqual(res['visual_status'],'review_flagged_frames')
        self.assertEqual(res['artifacts'][0]['name'],'playtest.jpg')
        self.assertTrue(video.visual_payload(res['video_job_id'],self.chat,self.settings).startswith('data:image/jpeg;base64,'))
        self.assertFalse(res['headless'])
        self.assertEqual([(c['key'],c['status']) for c in res['direction_checks']], [('W','mismatch'),('D','matches')])
        self.assertEqual(before,{p.name:p.read_bytes() for p in project.iterdir()})

    @unittest.skipUnless(os.getenv('RUN_NATIVE_GODOT_PLAYTEST')=='1','Requires Godot, MXC and a graphics driver')
    def test_playtest_rotated_3d_camera(self):
        self.settings.allow_godot_tools = True
        project = self.workspace/'turn'
        project.mkdir()
        (project/'project.godot').write_text('config_version=5\n[application]\nrun/main_scene="res://main.tscn"\n'
            '[rendering]\nrenderer/rendering_method="gl_compatibility"\n')
        (project/'main.tscn').write_text('[gd_scene load_steps=2 format=3]\n'
            '[ext_resource type="Script" path="res://walk.gd" id="1"]\n[node name="Player" type="CharacterBody3D"]\n'
            'script=ExtResource("1")\n[node name="Eye" type="Camera3D" parent="."]\nrotation=Vector3(0,1.570796,0)\n')
        (project/'walk.gd').write_text('extends CharacterBody3D\nfunc _physics_process(dt):\n'
            ' position.x += (int(Input.is_key_pressed(KEY_S)) - int(Input.is_key_pressed(KEY_W))) * dt\n'
            ' position.z += (int(Input.is_key_pressed(KEY_D)) - int(Input.is_key_pressed(KEY_A))) * dt\n')
        result = asyncio.run(WorkspaceToolkit(self.settings,self.chat).execute('godot_project',
            {'action':'playtest','project':'turn','frames':15,'steps':['W','S','A','D']}))
        self.assertTrue(result['ok'],result)
        self.assertEqual([c['status'] for c in result['direction_checks']], ['matches','matches','mismatch','mismatch'])

    @unittest.skipUnless(os.getenv('RUN_NATIVE_BLENDER') == '1', 'Requires portable Blender')
    def test_background_cli(self):
        source = self.workspace/'radio.json'
        source.write_bytes((config.APP_ROOT/'docs/examples/table-radio.json').read_bytes())
        out = asyncio.run(render_asset.render(source, 'radio-render'))
        self.assertEqual({p.name for p in out.iterdir()}, {'asset.blend','asset.glb','views.jpg','front.png','rear.png','top.png'})
        with self.assertRaises(FileExistsError):
            asyncio.run(render_asset.render(source, 'radio-render'))

    @unittest.skipUnless(os.getenv('RUN_LIVE_BLENDER') == '1', 'Requires an unused bridge port and desktop')
    def test_disposable_editor(self):
        with socket.socket() as probe:
            if probe.connect_ex(('127.0.0.1', blender_live.PORT)) == 0:
                self.skipTest('A live editor is already open; do not touch it.')
        profile = self.root/'editor'
        cmd, env = runpy.run_path(str(blender_live.ROOT/'editor.py'))['setup'](profile)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        self.settings.allow_blender_live_tools = True
        with (self.root/'editor.log').open('w+b') as log:
            proc = subprocess.Popen(cmd, cwd=profile, env=env, stdout=log, stderr=subprocess.STDOUT, startupinfo=si)
            try:
                deadline = time.monotonic() + 40
                while time.monotonic() < deadline and proc.poll() is None:
                    with socket.socket() as probe:
                        probe.settimeout(.3)
                        if probe.connect_ex(('127.0.0.1', blender_live.PORT)) == 0:
                            break
                    time.sleep(.25)
                else:
                    log.seek(0)
                    self.fail('Editor did not start: ' + log.read().decode(errors='replace')[-1600:])
                run = lambda **args: asyncio.run(video_tools.execute(self.settings, self.chat, 'blender_live', args))
                self.assertIn('Cube', run(action='scene')['content'])
                with patch.object(execution, 'request_permission', AsyncMock(return_value={'ok':True})):
                    edit = run(action='edit', code="import bpy\nbpy.data.objects['Cube'].name = 'BridgeSmoke'")
                self.assertTrue(edit['ok'], edit)
                self.assertIn('BridgeSmoke', run(action='scene')['content'])
                shot = run(action='look')
                self.assertEqual(shot.get('kind'), 'video_visual', shot)
                self.assertTrue(video.visual_payload(shot['video_job_id'], self.chat, self.settings).startswith('data:image/jpeg;base64,'))
            finally:
                if proc.poll() is None:
                    proc.terminate()
                proc.wait(timeout=15)
