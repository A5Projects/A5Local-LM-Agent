"""Use the pinned upstream server over stdio. Editor and host are fixed by the launcher."""
import asyncio
import base64
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    request = json.load(sys.stdin)
    name = request['name']
    if name not in {'get_scene_info', 'execute_blender_code', 'look'}:
        raise ValueError('Unknown live Blender tool')
    params = StdioServerParameters(command=str(Path(sys.executable).with_name('mcp-for-blender.exe')),
                                   env=dict(os.environ))
    with open(os.devnull, 'w') as err:
        async with stdio_client(params, errlog=err) as (reader, writer), ClientSession(reader, writer) as session:
            await session.initialize()
            reply = await session.call_tool(name, request['args'])
    text = '\n'.join(part.text for part in reply.content if part.type == 'text')[:10000]
    has_image = False
    for part in reply.content:
        if name == 'look' and part.type == 'image' and len(part.data) < 8_000_000:
            Path('viewport.img').write_bytes(base64.b64decode(part.data, validate=True))
            has_image = True
            break
    ok = not reply.isError and not text.lower().startswith(('error', 'failed', 'rejected by safe mode'))
    return {'ok': ok and (name != 'look' or has_image), 'content': text}


if __name__ == '__main__':
    print(json.dumps(asyncio.run(main())))
