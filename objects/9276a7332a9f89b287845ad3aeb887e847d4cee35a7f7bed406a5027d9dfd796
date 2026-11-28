"""Per-run skill snapshot and narrowly scoped resource/helper tools."""
from __future__ import annotations

import asyncio
import hashlib
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import db, skills
from .workspace.indexer import classify
from .workspace.sandbox import WorkspaceError

SKILL_TOOL_NAMES = {"activate_skill", "read_skill_resource", "copy_skill_resource", "run_skill_script"}


def tool_schemas(execution: bool) -> list[dict]:
    def schema(name, description, fields, required):
        return {"type": "function", "function": {"name": name, "description": description,
                "parameters": {"type": "object", "properties": fields, "required": required}}}
    identity = {"skill_id": {"type": "string", "description": "Skill id or unambiguous catalog name."}}
    path = {**identity, "path": {"type": "string", "description": "Resource path relative to the skill folder; '.' lists resources."}}
    result = [
        schema("activate_skill", "Load an approved relevant skill. Instructions are added to protected context for this chat; resources load separately. Does not install dependencies or grant permissions.",
               {**identity, "arguments": {"type": "string"}}, ["skill_id"]),
        schema("read_skill_resource", "Read an active skill's references/scripts/assets, or list its resources with path='.'. Images are attached visually. Use offset for further text, page for directory listings.",
               {**path, "offset": {"type": "integer", "minimum": 0}, "page": {"type": "integer", "minimum": 1}}, ["skill_id", "path"]),
        schema("copy_skill_resource", "Copy one active skill template/asset to a workspace-relative destination with normal write approval and backup. Source files stay unchanged.",
               {**path, "destination": {"type": "string"}}, ["skill_id", "path", "destination"]),
    ]
    if execution:
        result.append(schema("run_skill_script", "Execute a bundled Python or Node helper from an active approved skill using the configured execution policy. Default sandbox uses a private project copy, read-only skill resources and reviewed output changes. No shell or dependency installation.",
                             {**path, "args": {"type": "array", "items": {"type": "string"}}, "scope": {"type": "string", "description": "Optional workspace-relative project directory."}}, ["skill_id", "path"]))
    return result


class SkillRuntime:
    def __init__(self, settings, chat_id: str, message_id: str, run_id: str):
        self.settings, self.chat_id = settings, chat_id
        self.message_id, self.run_id = message_id, run_id
        self.registry = skills.SkillRegistry(settings.workspace_root)
        self.active, self.notices = skills.refresh_active(self.registry, chat_id, message_id, run_id)

    def activate(self, identifier: str, arguments: str = "", origin: str = "auto") -> dict:
        snapshot = skills.activate(self.registry, self.chat_id, identifier, arguments, origin, self.message_id, self.run_id)
        self.active = [s for s in self.active if s["id"] != snapshot["id"]] + [snapshot]
        return {"ok": True, "skill_id": snapshot["id"], "name": snapshot["name"], "version": snapshot["version"],
                "message": "Full skill instructions are now in protected context. Use skill resource tools for supporting files.",
                "resources": self.read(snapshot["id"], ".").get("items", [])}

    def section(self) -> str:
        return "\n\n".join(s for s in (self.registry.catalog(), skills.protected_instructions(self.active)) if s)

    def schemas(self) -> list[dict]:
        if not self.registry.catalog() and not self.active:
            return []
        return tool_schemas(self.settings.allow_execution_tools)

    def resolve(self, identifier: str, relative: str) -> tuple[dict, Path]:
        item = self.registry.get(identifier)
        if not any(s["id"] == item["id"] for s in self.active):
            raise WorkspaceError("Activate this skill before accessing its resources.")
        if skills.canonical(item["root"]) != Path(item["root"]):
            raise WorkspaceError("Skill root was redirected during this run. Refresh and approve its new source before use.")
        # Resources may be read during the run, but instructions cannot change under a snapshot.
        current = skills.parse_skill(Path(item["root"]))
        if current["version"] != item["version"]:
            raise WorkspaceError("Skill instructions changed during this run. Start a new run to load the updated version.")
        return item, skills.resource_path(Path(item["root"]), relative)

    def read(self, identifier: str, relative: str, offset: int = 0, page: int = 1) -> dict:
        from .tools.workspace_tools import read_context_file
        item, target = self.resolve(identifier, relative)
        root = Path(item["root"])
        if target.is_dir():
            paths = skills.resource_files(target)
            start = (max(1, page) - 1) * 100
            return {"ok": True, "kind": "skill_directory", "skill_id": item["id"], "total": len(paths), "page": max(1, page),
                    "items": [p.relative_to(root).as_posix() for p in paths[start:start + 100]], "has_more": len(paths) > start + 100}
        kind = classify(target)
        result = {"ok": True, "skill_id": item["id"], "path": target.relative_to(root).as_posix(), "kind": kind}
        if kind == "image":
            return result
        if kind == "binary":
            return {**result, "bytes": target.stat().st_size, "content": "Binary asset. Use copy_skill_resource or a bundled helper."}
        limit = self.settings.max_file_bytes
        if kind in {"text", "html"}:
            offset = max(0, offset)
            # Seek in characters without loading a potentially huge file into memory.
            with target.open(encoding="utf-8", errors="replace") as handle:
                remaining = offset
                while remaining:
                    skipped = handle.read(min(remaining, 65536))
                    if not skipped:
                        break
                    remaining -= len(skipped)
                content = handle.read(limit + 1)
            return {**result, "content": content[:limit], "offset": offset, "next_offset": offset + min(limit, len(content)), "truncated": len(content) > limit}
        scoped = self.settings.model_copy(update={"workspace_root": str(root)})
        return {**read_context_file(scoped, result["path"]), **result}

    def image(self, identifier: str, relative: str) -> dict:
        from .tools.workspace_tools import model_image_payload
        _, target = self.resolve(identifier, relative)
        if classify(target) != "image":
            raise WorkspaceError("Not an image resource.")
        return model_image_payload(target)

    async def execute(self, toolkit, name: str, args: dict) -> dict:
        identifier = str(args.get("skill_id") or "")
        if name == "activate_skill":
            result = self.activate(identifier, str(args.get("arguments") or ""))
        elif name == "read_skill_resource":
            result = self.read(identifier, str(args.get("path") or "."), int(args.get("offset") or 0), int(args.get("page") or 1))
        elif name == "copy_skill_resource":
            _, source = self.resolve(identifier, str(args.get("path") or ""))
            if not source.is_file():
                raise WorkspaceError("Copy one resource file at a time.")
            if source.stat().st_size > 500 * 1024 * 1024:
                raise WorkspaceError("Resource exceeds 500 MiB.")
            target = toolkit.sandbox.resolve(args["destination"], for_write=True)
            if target.exists() and not target.is_file():
                raise WorkspaceError("The resource destination must be a file.")
            stage = toolkit.sandbox.resolve(f".agent_runs/skills/{self.run_id}/{uuid.uuid4().hex}.asset", for_write=True)
            stage.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copyfile(source, stage)
            result = toolkit.queue_or_run("copy_skill_resource", {
                "path": toolkit.sandbox.relative(target), "staged_path": toolkit.sandbox.relative(stage),
                "staged_sha256": file_hash(stage), "original_sha256": file_hash(target) if target.is_file() else None,
                "skill_id": identifier, "resource": str(args["path"]),
            }, self.chat_id)
        elif name == "run_skill_script":
            toolkit.ensure_execution_enabled()
            _, target = self.resolve(identifier, str(args.get("path") or ""))
            from .tools.workspace_tools import python_interpreter
            if target.suffix.lower() == ".py":
                command = [python_interpreter(self.settings), "-B", str(target)]
            elif target.suffix.lower() in {".js", ".mjs", ".cjs"}:
                command = [self.settings.skill_node_interpreter or "node", str(target)]
            else:
                raise WorkspaceError("Only bundled Python and Node scripts are supported. No shell execution.")
            user_args = args.get("args") or []
            if not isinstance(user_args, list) or not all(isinstance(a, str) for a in user_args):
                raise WorkspaceError("Script args must be an array of strings.")
            from .execution import run_execution
            _, root = self.resolve(identifier, ".")
            result = await run_execution(command + user_args, self.settings, operation="run_skill_script",
                                         chat_id=self.chat_id, resources=[root], scope=args.get("scope"))
        else:
            raise WorkspaceError("Unknown skill tool.")
        chat = db.get_chat(self.chat_id) or {}
        db.add_log(chat.get("workspace_id"), self.chat_id, "info", name,
                   {"run_id": self.run_id, "skill_id": identifier, "path": args.get("path"), "result": result})
        return result


def file_hash(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def windows_process_job(pid: int):
    """Best-effort kill-on-close group, including children whose parent exits early."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes as w
    class BasicLimits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
                    ("flags", w.DWORD), ("min_working_set", ctypes.c_size_t), ("max_working_set", ctypes.c_size_t),
                    ("active_processes", w.DWORD), ("affinity", ctypes.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io", ctypes.c_ulonglong * 6),
                    ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                    ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, result in [
        ("CreateJobObjectW", [ctypes.c_void_p, w.LPCWSTR], w.HANDLE),
        ("SetInformationJobObject", [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        ("OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
        ("AssignProcessToJobObject", [w.HANDLE, w.HANDLE], w.BOOL),
        ("TerminateJobObject", [w.HANDLE, w.UINT], w.BOOL),
        ("CloseHandle", [w.HANDLE], w.BOOL),
    ]:
        getattr(api, name).argtypes, getattr(api, name).restype = args, result
    job = api.CreateJobObjectW(None, None)
    if not job:
        return None
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    handle = api.OpenProcess(0x0100 | 0x0001, False, pid)
    try:
        if not api.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not handle or not api.AssignProcessToJobObject(job, handle):
            api.CloseHandle(job)
            return None
    finally:
        if handle:
            api.CloseHandle(handle)
    return api, job


async def run_helper(command: list[str], settings) -> dict:
    from .execution import run_execution
    return await run_execution(command, settings, operation="run_skill_script")


async def run_trusted_helper(command: list[str], settings) -> dict:
    """Drain pipes with bounded retained buffers; keep cancellation live on Windows too."""
    from .tools.workspace_tools import kill_process_tree
    start = time.monotonic()
    cap = max(1000, settings.execution_max_output_chars) * 4
    buffers = [bytearray(), bytearray()]
    totals = [0, 0]
    process = subprocess.Popen(command, cwd=settings.workspace_root, shell=False, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                               start_new_session=os.name != "nt")
    job = windows_process_job(process.pid)
    def drain(pipe, index):
        try:
            while chunk := pipe.read(8192):
                totals[index] += len(chunk)
                buffers[index].extend(chunk[:max(0, cap - len(buffers[index]))])
        finally:
            pipe.close()
    readers = [threading.Thread(target=drain, args=(pipe, i), daemon=True) for i, pipe in enumerate((process.stdout, process.stderr))]
    for reader in readers:
        reader.start()
    timed_out = False
    def stop_tree():
        if os.name != "nt":
            import signal
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            if job:
                job[0].TerminateJobObject(job[1], 1)
            else:
                kill_process_tree(process)
    try:
        while process.poll() is None or any(r.is_alive() for r in readers):
            if time.monotonic() - start >= settings.execution_timeout_seconds:
                timed_out = True
                await asyncio.to_thread(stop_tree)
                break
            await asyncio.sleep(0.05)
    finally:
        try:
            # Never leave background helpers alive after the tool returns.
            await asyncio.to_thread(stop_tree)
            await asyncio.to_thread(process.wait, 5)
            for reader in readers:
                await asyncio.to_thread(reader.join, 1)
        finally:
            if job:
                job[0].CloseHandle(job[1])
    texts = [b.decode("utf-8", errors="replace") for b in buffers]
    limit = settings.execution_max_output_chars
    return {"ok": process.returncode == 0 and not timed_out, "operation": "run_skill_script", "command": command,
            "cwd": settings.workspace_root, "exit_code": process.returncode, "duration": round(time.monotonic() - start, 3),
            "timed_out": timed_out, "stdout": texts[0][:limit], "stderr": texts[1][:limit],
            "stdout_truncated": totals[0] > len(buffers[0]) or len(texts[0]) > limit,
            "stderr_truncated": totals[1] > len(buffers[1]) or len(texts[1]) > limit}
