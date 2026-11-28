from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from installer.lock import exclusive

import uvicorn

from .main import app


async def serve(host: str, port: int) -> None:
    config = uvicorn.Config(app, host=host, port=port)
    server = uvicorn.Server(config)
    app.state.request_shutdown = lambda: setattr(server, "should_exit", True)
    try:
        await server.serve()
    finally:
        app.state.request_shutdown = None


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Local LM Agent server.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    with exclusive(Path(__file__).resolve().parents[1]):
        asyncio.run(serve(args.host, args.port))


if __name__ == "__main__":
    main()
