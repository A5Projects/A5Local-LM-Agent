"""Separate opt-in, local editor connection; the data-only renderer never uses this."""
import asyncio
import json
from pathlib import Path
import subprocess
import tempfile

from . import config, execution
from .skill_runtime import windows_process_job
from .workspace.sandbox import WorkspaceError

ROOT = config.APP_ROOT / 'runtime/blender-mcp'
PYTHON = ROOT / 'venv/Scripts/python.exe'
PORT = 19876


def check(settings):
    if not (settings.allow_execution_tools and settings.allow_blender_live_tools):
        raise WorkspaceError('Enable Live Blender editor and Execution tools for this connection.')
    ws = Path(settings.workspace_root).resolve()
    protected = (config.APP_ROOT / 'runtime', config.DATA_DIR)
    if any(p.resolve().is_relative_to(ws) or ws.is_relative_to(p.resolve()) for p in protected):
        raise WorkspaceError('Choose a workspace separate from the trusted bridge and private app data.')
    if not PYTHON.is_file():
        raise WorkspaceError('The dedicated Blender MCP environment is missing. See docs/creative-tools.md.')


def schema():
    return {'type':'function', 'function':{'name':'blender_live',
        'description':'Access the manually started portable Blender editor, not the background renderer. scene reads object facts; look attaches viewport pixels; edit runs Blender Python outside the workspace sandbox and requires separate run approval. Do not retry an uncertain edit; inspect the scene first.',
        'parameters':{'type':'object','additionalProperties':False,'required':['action'],'properties':{
            'action':{'type':'string','enum':['scene','look','edit']}, 'code':{'type':'string','maxLength':12000}}}}}


async def call(settings, name, args, work, home):
    check(settings)
    env = execution.minimal_environment(home, [str(PYTHON)])
    env.update(BLENDER_HOST='127.0.0.1', BLENDER_PORT=str(PORT), DISABLE_TELEMETRY='true', BLENDER_MCP_SAFE_MODE='1')
    proc = await asyncio.create_subprocess_exec(str(PYTHON), '-I', str(ROOT/'call_tool.py'),
        cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW)
    group = windows_process_job(proc.pid)
    try:
        if not group:
            raise WorkspaceError('Could not supervise the editor bridge.')
        out, err = await asyncio.wait_for(proc.communicate(json.dumps({'name':name,'args':args}).encode()), 65)
        if proc.returncode:
            raise WorkspaceError('Blender MCP connection failed. Start the dedicated live editor. ' + err.decode(errors='replace')[-700:])
        result = json.loads(out)
        if not result.get('ok'):
            raise WorkspaceError(result.get('content') or 'Blender MCP returned no result. Check the dedicated editor connection.')
        return result
    except asyncio.TimeoutError:
        raise WorkspaceError('Editor reply timed out. An already dispatched edit may have executed; inspect the scene before retrying.') from None
    finally:
        if group:
            group[0].CloseHandle(group[1])
        elif proc.returncode is None:
            proc.kill()
        await proc.wait()


async def execute(settings, args):
    check(settings)
    action = args['action']
    if action not in {'scene','edit'}:
        raise WorkspaceError('Choose scene, look, or edit.')
    params = {}
    if action == 'edit':
        code = args.get('code')
        if not isinstance(code, str) or not code.strip() or len(code) > 12000:
            raise WorkspaceError('Supply up to 12,000 characters of Blender Python.')
        grant = await execution.request_permission('blender_live', 'Run Blender Python in the dedicated editor for this run, outside MXC. Blender changes do not use workspace backups.')
        if not grant.get('ok'):
            return grant
        params['code'] = code
    with tempfile.TemporaryDirectory(prefix='blender-live-', dir=execution.root_dir()) as temp:
        return await call(settings, 'get_scene_info' if action == 'scene' else 'execute_blender_code',
                          params, Path(temp), Path(temp)/'home')
