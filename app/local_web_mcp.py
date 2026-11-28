"""Small, scoped MCP stdio client for mrkrsl/web-search-mcp.

Each operation owns its process and closes it, including on cancellation. Model
arguments can select neither a command nor an arbitrary MCP tool.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import queue
import shutil
import subprocess
import threading
import time
from typing import Any

from .config import AppSettings


SEARCH_TOOL = "get-web-search-summaries"
PAGE_TOOL = "get-single-web-page-content"
ALLOWED_TOOLS = {SEARCH_TOOL, PAGE_TOOL}
PROTOCOL_VERSION = "2024-11-05"


class LocalMCPError(RuntimeError):
    pass


def _command(settings: AppSettings) -> list[str]:
    script = Path(settings.local_web_mcp_script).expanduser()
    if not settings.local_web_mcp_script.strip() or not script.is_file() or script.suffix.lower() not in {".js", ".mjs"}:
        raise LocalMCPError("Select the installed Web Search MCP dist/index.js file in Web-search settings.")
    node = shutil.which(settings.local_web_mcp_node.strip() or "node")
    if not node:
        raise LocalMCPError("Node.js was not found. Set its executable path in Web-search settings.")
    return [node, str(Path(__file__).with_name("mcp_stdio_bootstrap.mjs")), str(script.resolve())]


def _stop(process: subprocess.Popen) -> None:
    if process.stdin:
        try:
            process.stdin.close()
        except OSError:
            pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        # Only terminate this operation's process tree, never other Node/LM Studio processes.
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=subprocess.CREATE_NO_WINDOW, timeout=5)
        else:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


def _request_sync(settings: AppSettings, tool: str | None, arguments: dict, cancelled: threading.Event) -> dict[str, Any]:
    command = _command(settings)
    environment = {**os.environ, "BROWSER_HEADLESS": "true", "MAX_BROWSERS": "2",
                   "MAX_CONTENT_LENGTH": str(settings.local_web_mcp_max_chars)}
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                               cwd=str(Path(command[-1]).parent), env=environment,
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    messages: queue.SimpleQueue = queue.SimpleQueue()

    def read_messages():
        try:
            while line := process.stdout.readline(2_000_000):
                try:
                    value = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if isinstance(value, dict) and value.get("jsonrpc") == "2.0":
                    messages.put(value)
        finally:
            messages.put(None)

    reader = threading.Thread(target=read_messages, daemon=True)
    reader.start()
    deadline = time.monotonic() + settings.local_web_mcp_timeout_seconds
    sequence = 0

    def send(message):
        process.stdin.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode("utf-8"))
        process.stdin.flush()

    def request(method, params):
        nonlocal sequence
        sequence += 1
        request_id = sequence
        send({"id": request_id, "method": method, "params": params})
        while True:
            if cancelled.is_set():
                raise LocalMCPError("Local MCP operation cancelled.")
            if time.monotonic() >= deadline:
                raise LocalMCPError("Local Web Search MCP timed out. No alternate provider was used.")
            try:
                message = messages.get(timeout=0.1)
            except queue.Empty:
                continue
            if message is None:
                raise LocalMCPError("Local Web Search MCP exited before replying. Check the script path and its installed Node/browser dependencies.")
            if "method" in message:
                if "id" in message:
                    reply = {"result": {}} if message["method"] == "ping" else {"error": {"code": -32601, "message": "Client capability not supported"}}
                    send({"id": message["id"], **reply})
                continue
            if message.get("id") != request_id:
                continue
            if "error" in message:
                raise LocalMCPError(str(message["error"].get("message", "MCP request failed"))[:2000])
            result = message.get("result")
            if not isinstance(result, dict):
                raise LocalMCPError("Local MCP server returned an invalid response.")
            return result

    try:
        initialized = request("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                               "clientInfo": {"name": "local-lm-agent", "version": "1.0"}})
        if initialized.get("protocolVersion") != PROTOCOL_VERSION:
            raise LocalMCPError("Local MCP server negotiated an unsupported protocol version.")
        send({"method": "notifications/initialized"})
        listed = request("tools/list", {})
        names = [item["name"] for item in listed.get("tools", []) if isinstance(item, dict) and isinstance(item.get("name"), str)]
        if tool is None:
            missing = ALLOWED_TOOLS - set(names)
            if missing:
                raise LocalMCPError("This server is missing required tools: " + ", ".join(sorted(missing)))
            return {"ok": True, "source": "local_mcp", "tools": names}
        if tool not in names:
            raise LocalMCPError(f"Local MCP server does not offer {tool}.")
        result = request("tools/call", {"name": tool, "arguments": arguments})
        text = "\n".join(str(part.get("text", "")) for part in result.get("content", []) if isinstance(part, dict) and part.get("type") == "text")
        if result.get("isError"):
            raise LocalMCPError(text[:2000] or "Local MCP tool reported an error.")
        if not text.strip():
            raise LocalMCPError("Local MCP tool returned no readable content.")
        limit = settings.local_web_mcp_max_chars
        return {"ok": True, "source": "local_mcp", "text": text[:limit], "truncated": len(text) > limit}
    finally:
        _stop(process)
        reader.join(timeout=1)
        process.stdout.close()


async def local_mcp_request(settings: AppSettings, tool: str | None = None, arguments: dict | None = None) -> dict[str, Any]:
    if tool is not None and tool not in ALLOWED_TOOLS:
        raise LocalMCPError("That MCP tool is not enabled by Local LM Agent.")
    cancelled = threading.Event()
    task = asyncio.create_task(asyncio.to_thread(_request_sync, settings, tool, arguments or {}, cancelled))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        cancelled.set()
        try:
            await asyncio.shield(task)
        except Exception:
            pass
        raise
