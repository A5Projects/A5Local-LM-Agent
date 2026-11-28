"""Explicit launcher: only this portable editor loads the community add-on."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
APP = ROOT.parents[1]


def setup(profile):
    # The .bat starts this script in isolated mode; import only from the installed app.
    if str(APP) not in sys.path:
        sys.path.insert(0, str(APP))
    from app import blender_assets, config
    exe = blender_assets.executable(config.load_settings())
    addon = ROOT/'venv/Lib/site-packages/blender_mcp/bundled/addon.py'
    if not exe.is_file() or not addon.is_file():
        raise SystemExit('Install portable Blender and the pinned MCP first. See docs/creative-tools.md.')
    env = {k: os.environ[k] for k in ('SystemRoot','WINDIR','SYSTEMDRIVE') if k in os.environ}
    for key in ('CONFIG','SCRIPTS','EXTENSIONS','DATAFILES'):
        directory = profile/key.lower()
        directory.mkdir(parents=True, exist_ok=True)
        env['BLENDER_USER_'+key] = str(directory)
    tmp = profile/'temp'
    tmp.mkdir(exist_ok=True)
    env.update(HOME=str(profile), USERPROFILE=str(profile), APPDATA=str(profile), LOCALAPPDATA=str(profile),
               TEMP=str(tmp), TMP=str(tmp), PATH=str(exe.parent)+os.pathsep+str(Path(env['SystemRoot'])/'System32'),
               DISABLE_TELEMETRY='true')
    addons = profile/'scripts/addons'
    addons.mkdir(exist_ok=True)
    shutil.copyfile(addon, addons/'blender_mcp.py')
    return [str(exe),'--factory-startup','--disable-autoexec','--offline-mode',
            '--python',str(ROOT/'start_editor_bridge.py')], env


if __name__ == '__main__':
    profile = APP/'data/blender-editor'
    cmd, env = setup(profile)
    subprocess.Popen(cmd, cwd=profile, env=env)
