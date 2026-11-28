"""Host-owned execution broker. Workloads never receive host mutation authority."""
from __future__ import annotations

import asyncio
import contextvars
import functools
import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from . import config, db
from .execution_proxy import ExecutionProxy
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox

LAUNCHER = config.APP_ROOT / "runtime" / "execution" / "launcher.mjs"
LAUNCHER_NODE = LAUNCHER.parent / "node" / "node.exe"
RUNS: dict[str, "ExecutionRun"] = {}
CURRENT = contextvars.ContextVar("execution_run", default=None)
LOCKS: dict[str, asyncio.Lock] = {}
VERIFIED: set[str] = set()
EXCLUDED = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
            ".ssh", ".aws", ".azure", ".kube", ".gnupg", ".npmrc", ".pypirc", ".netrc"}


@dataclass
class ExecutionRun:
    chat_id: str | None
    settings: config.AppSettings
    progress: object = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    active: bool = True
    public_internet: bool = False
    permission_requested: set[str] = field(default_factory=set)
    large_copy_approved: set[str] = field(default_factory=set)
    blender_live_approved: bool = False
    pending_ids: set[str] = field(default_factory=set)
    proxies: set = field(default_factory=set)


def execution_run(function):
    @functools.wraps(function)
    async def wrapped(chat_id, user_message, context_files, settings, *args, **kwargs):
        state = ExecutionRun(chat_id, settings.model_copy(deep=True), kwargs.get("progress") or (args[0] if args else None))
        token = CURRENT.set(state)
        RUNS[state.id] = state
        try:
            return await function(chat_id, user_message, context_files, settings, *args, **kwargs)
        finally:
            state.active = state.public_internet = False
            for identifier in state.pending_ids:
                action = db.get_pending_action(identifier)
                if action and action["status"] == "pending":
                    db.resolve_pending_action(identifier, "rejected")
            RUNS.pop(state.id, None)
            CURRENT.reset(token)
    return wrapped


def root_dir() -> Path:
    path = config.DATA_DIR / "execution"
    path.mkdir(parents=True, exist_ok=True)
    return path.resolve()


def audit(state, event, result):
    chat = db.get_chat(state.chat_id) if state.chat_id else None
    if chat:
        db.add_log(chat.get("workspace_id"), state.chat_id, "info", event, {"run_id": state.id, **result})


def no_links(root: Path, target: Path) -> None:
    absolute = Path(os.path.abspath(target))
    try:
        parts = absolute.relative_to(Path(os.path.abspath(root))).parts
    except ValueError as exc:
        raise WorkspaceError("Execution path escapes its authorized root.") from exc
    probe = root
    for part in (None, *parts):
        probe = probe if part is None else probe / part
        if probe.is_symlink() or (hasattr(probe, "is_junction") and probe.is_junction()):
            raise WorkspaceError(f"Links and junctions are not permitted here: {probe.name}")


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_remove(root: Path, target: Path):
    no_links(root, target)
    if target.resolve() == root.resolve():
        raise WorkspaceError("Refusing to remove execution storage root.")
    if target.is_dir():
        shutil.rmtree(target)
    elif target.exists():
        target.unlink()


async def joined_thread(function, *args, **kwargs):
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        # Do not release a copy's lock while its synchronization thread is still writing.
        await task
        raise


def excluded(path: Path, workspace: Path) -> bool:
    rel = path.relative_to(workspace)
    if any(part.lower() in EXCLUDED or part.lower().startswith(".agent_") for part in rel.parts):
        return True
    if path.name.lower() == ".env" or (path.name.lower().startswith(".env.") and path.suffix.lower() not in {".example", ".sample", ".template"}):
        return True
    resolved = path.resolve()
    # Selecting a parent folder as workspace must not expose the agent's own state/runtime.
    return any(resolved == private or private in resolved.parents for private in (
        config.DATA_DIR.resolve(), (config.APP_ROOT / "runtime").resolve(), (config.APP_ROOT / ".venv").resolve()))


def scan(root: Path, *, inputs=False, workspace=None, skip_dirs=()) -> tuple[dict, list[str]]:
    files, skipped = {}, []
    def fail(error):
        raise error
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        parent = Path(directory)
        for name in list(dirs):
            if inputs and name.lower() in skip_dirs:
                dirs.remove(name)
                continue
            target = parent / name
            if target.is_symlink() or (hasattr(target, "is_junction") and target.is_junction()):
                if not inputs:
                    raise WorkspaceError("Execution output contains a directory link; no changes were applied.")
                dirs.remove(name)
                skipped.append(str(target.relative_to(root)))
            elif inputs and excluded(target, workspace or root):
                dirs.remove(name)
        for name in names:
            target = parent / name
            if inputs and excluded(target, workspace or root):
                continue
            if target.is_symlink():
                if not inputs:
                    raise WorkspaceError("Execution output contains a file link; no changes were applied.")
                skipped.append(str(target.relative_to(root)))
                continue
            stat = target.stat()
            if not target.is_file() or (not inputs and stat.st_nlink > 1):
                raise WorkspaceError("Special files and output hard links are not accepted.")
            files[target.relative_to(root).as_posix()] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return files, skipped


def python_runtime_paths(executable: Path) -> list[str]:
    paths = [str(executable.parent)]
    # A venv redirects to its base interpreter; read its declarative config, not user code.
    venv = executable.parent.parent
    cfg = venv / "pyvenv.cfg"
    if cfg.is_file():
        paths.append(str(venv))
        for line in cfg.read_text(encoding="utf-8").splitlines():
            key, separator, value = line.partition("=")
            if separator and key.strip() == "home":
                paths.append(str(Path(value.strip()).resolve()))
    return paths


def runtime_paths(command: list[str], resources: list[Path]) -> list[str]:
    exe = Path(shutil.which(command[0]) or command[0]).resolve(strict=True)
    roots = python_runtime_paths(exe) if "python" in exe.name.lower() else [str(exe.parent)]
    for value in roots:
        root = Path(value).resolve(strict=True)
        protected = [Path.home().resolve(), config.DATA_DIR.resolve()]
        if root == Path(root.anchor) or any(root == path or root in path.parents for path in protected):
            raise WorkspaceError(f"Interpreter directory is too broad for a read-only sandbox grant: {root}. Use a dedicated runtime directory or virtual environment.")
    return list(dict.fromkeys(roots + [str(path.resolve(strict=True)) for path in resources]))


def minimal_environment(home: Path, command: list[str]) -> dict[str, str]:
    temp = home / "tmp"
    temp.mkdir(parents=True, exist_ok=True)
    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "SYSTEMDRIVE") if key in os.environ}
    env.update({"USERPROFILE": str(home), "HOME": str(home), "APPDATA": str(home), "LOCALAPPDATA": str(home),
                "TEMP": str(temp), "TMP": str(temp), "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1", "NODE_USE_ENV_PROXY": "1",
                "NODE_OPTIONS": "--preserve-symlinks --preserve-symlinks-main",
                "PATH": str(Path(shutil.which(command[0]) or command[0]).resolve().parent) + os.pathsep + str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32")})
    return env


async def launcher_request(payload: dict, timeout=45, node="node") -> dict:
    if os.name != "nt":
        return {"ok": False, "code": "sandbox_unavailable", "error": "Native script isolation currently requires Windows 11 with MXC support. Execution was not started."}
    process = None
    from .skill_runtime import windows_process_job
    job = None
    try:
        executable = str(LAUNCHER_NODE) if LAUNCHER_NODE.exists() else node
        process = await asyncio.create_subprocess_exec(executable, str(LAUNCHER), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW, limit=10_000_000)
        job = windows_process_job(process.pid)
        if not job:
            raise WorkspaceError("Cannot attach the execution launcher to a kill-on-close job. Execution was not started.")
        process.stdin.write((json.dumps(payload) + "\n").encode())
        await process.stdin.drain()
        async def collect():
            # SDK output is bounded in the launcher, but native diagnostics are capped here too.
            async def read_capped(stream, cap):
                result = bytearray()
                while data := await stream.read(65536):
                    result.extend(data[:max(0, cap - len(result))])
                return bytes(result)
            out = asyncio.create_task(read_capped(process.stdout, 10_000_000))
            err = asyncio.create_task(read_capped(process.stderr, 16000))
            try:
                await process.wait()
                return await out, await err
            finally:
                for task in (out, err):
                    if not task.done():
                        task.cancel()
        output, errors = await asyncio.wait_for(collect(), timeout)
        rows = [json.loads(line) for line in output.decode("utf-8", "replace").splitlines() if line.strip()]
        result = next((row for row in reversed(rows) if row.get("type") == "result"), None)
        if result is None:
            raise WorkspaceError("Sandbox launcher returned no result. " + errors.decode("utf-8", "replace")[:2000])
        return result
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return {"ok": False, "code": "sandbox_unavailable", "error": str(exc), "exit_code": None}
    finally:
        if process:
            if process.returncode is None:
                try:
                    process.stdin.write(b"cancel\n")
                    await process.stdin.drain()
                    await asyncio.wait_for(process.wait(), 3)
                except (OSError, asyncio.TimeoutError, ConnectionError):
                    if job:
                        job[0].TerminateJobObject(job[1], 1)
                    else:
                        process.kill()
                    await process.wait()
            if process.stdin:
                process.stdin.close()
        if job:
            # Also removes surviving descendants after a parent exits normally.
            job[0].TerminateJobObject(job[1], 1)
            job[0].CloseHandle(job[1])


def mxc_request(command, cwd, home, resources, timeout, proxy=None):
    env = minimal_environment(home, command)
    readonly = runtime_paths(command, resources)
    readonly.extend(str(path) for path in cwd.rglob("node_modules") if path.is_dir())
    network = {"egress": {"default": "deny"}, "ingress": {"default": "deny", "hostLoopback": "deny"}}
    if proxy:
        network = {"egress": {"default": "deny"}, "ingress": {"default": "allow", "hostLoopback": "allow"},
                   "runtimeConfig": {"networkProxy": proxy}}
        env.update({"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "http_proxy": proxy, "https_proxy": proxy, "NO_PROXY": "", "no_proxy": ""})
    return {"command": subprocess.list2cmdline(command), "containment": {"type": "processcontainer", "config": {
                "ui": {"isolation": "container", "desktopSystemControl": False, "systemSettings": "none", "ime": False}}},
            "workingDirectory": str(cwd), "filesystem": {"readwritePaths": [str(cwd), str(home)], "readonlyPaths": readonly},
            # Pillow links GDI even for offscreen images. Keep GUI object isolation, not Win32k lockdown.
            "network": network, "ui": {"disable": False, "clipboard": "none", "allowInputInjection": False},
            "environment": env, "inheritDefaultEnvironment": False, "timeoutMs": timeout * 1000}


def verification_key(settings):
    from .tools.workspace_tools import python_interpreter
    paths = [LAUNCHER, LAUNCHER_NODE, Path(python_interpreter(settings)), Path(shutil.which(settings.skill_node_interpreter) or settings.skill_node_interpreter)]
    versions = [(str(path), path.stat().st_mtime_ns if path.exists() else 0) for path in paths]
    return hashlib.sha256(json.dumps(versions).encode()).hexdigest()


async def sandbox_status(settings):
    result = await launcher_request({"action": "probe"}, node=settings.skill_node_interpreter or "node")
    result["verified"] = verification_key(settings) in VERIFIED
    result["mode"] = settings.execution_mode
    return result


async def self_test(settings):
    from .tools.workspace_tools import python_interpreter
    import tempfile
    # Known canaries only: never read actual user documents during the test.
    with tempfile.TemporaryDirectory(prefix="verify-", dir=root_dir()) as temp:
        base = Path(temp)
        work, home = base / "work", base / "home"
        work.mkdir(); home.mkdir()
        secret = base / "outside.txt"
        secret.write_text("sandbox-canary", encoding="utf-8")
        dependencies = work / "node_modules"
        dependencies.mkdir()
        dependency = dependencies / "canary.txt"
        dependency.write_text("read-only-dependency", encoding="utf-8")
        code = (
            "import os,json,pathlib,socket,subprocess,sys,importlib.util\n"
            "p=pathlib.Path(" + repr(str(secret)) + ")\n"
            "checks={}\n"
            "try: p.read_text(); checks['outside_read_blocked']=False\n"
            "except PermissionError: checks['outside_read_blocked']=True\n"
            "try: p.write_text('bad'); checks['outside_write_blocked']=False\n"
            "except PermissionError: checks['outside_write_blocked']=True\n"
            "checks['dependency_read']=pathlib.Path('node_modules/canary.txt').read_text()=='read-only-dependency'\n"
            "try: pathlib.Path('node_modules/canary.txt').write_text('bad'); checks['dependency_write_blocked']=False\n"
            "except PermissionError: checks['dependency_write_blocked']=True\n"
            "if importlib.util.find_spec('PIL') is not None:\n"
            " from PIL import Image\n"
            " Image.new('RGB',(2,2)).save('test.png'); checks['pillow']=True\n"
            "checks['private_home']=os.environ['USERPROFILE']==" + repr(str(home)) + "\n"
            "child=subprocess.run([sys.executable,'-B','-c',\"import pathlib; pathlib.Path(\"+repr(str(p))+\").read_text()\"],capture_output=True)\n"
            "checks['child_contained']=child.returncode!=0\n"
            "print(json.dumps(checks))\n"
        )
        command = [python_interpreter(settings), "-B", "-c", code]
        result = await launcher_request({"request": mxc_request(command, work, home, [], 15), "output_limit": 4000}, timeout=30, node=settings.skill_node_interpreter or "node")
        try:
            checks = json.loads(result.get("stdout", "").strip().splitlines()[-1])
            result["checks"] = checks
            result["ok"] = bool(result.get("ok") and checks and all(checks.values()) and secret.read_text() == "sandbox-canary")
        except (ValueError, IndexError):
            result["ok"] = False
        if result["ok"]:
            network = await verify_network(settings, work, home)
            result["checks"].update(network.get("checks", {}))
            result["ok"] = bool(network.get("ok"))
            if not result["ok"]:
                result["error"] = network.get("error") or network.get("stderr") or "Network containment verification failed."
        if result["ok"]:
            VERIFIED.add(verification_key(settings))
        else:
            VERIFIED.discard(verification_key(settings))
            result["error"] = "Sandbox verification failed; helper execution remains blocked. " + result.get("error", result.get("stderr", ""))
        return result


async def verify_network(settings, work, home):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from .tools.workspace_tools import python_interpreter
    class Canary(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"sandbox-network-canary")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Canary)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}"
    code = (
        "import json,socket,urllib.request,urllib.error,os\n"
        "checks={}\n"
        "checks['approved_local_proxy']=urllib.request.urlopen(" + repr(url) + ",timeout=4).read()==b'sandbox-network-canary'\n"
        "for name,url in [('public_blocked','http://example.com'),('control_api_blocked','http://127.0.0.1:8765'),('lan_blocked','http://192.168.1.1')]:\n"
        " try: urllib.request.urlopen(url,timeout=3); checks[name]=False\n"
        " except urllib.error.HTTPError as e: checks[name]=e.code==403\n"
        "s=socket.socket(); s.settimeout(1)\n"
        "try: s.connect(('127.0.0.1'," + str(server.server_port) + ")); checks['direct_socket_blocked']=False\n"
        "except OSError: checks['direct_socket_blocked']=True\n"
        "finally: s.close()\n"
        "print(json.dumps(checks))\n"
    )
    try:
        with ExecutionProxy([url]) as proxy:
            command = [python_interpreter(settings), "-B", "-c", code]
            result = await launcher_request({"request": mxc_request(command, work, home, [], 15, proxy.url)}, 30, settings.skill_node_interpreter or "node")
        try:
            checks = json.loads(result.get("stdout", "").strip().splitlines()[-1])
            result["checks"] = checks
            result["ok"] = bool(result.get("ok") and all(checks.values()))
        except (ValueError, IndexError):
            result["ok"] = False
        return result
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)


async def request_permission(kind: str, reason: str, *, scope="", size=0, file_count=None):
    state = CURRENT.get()
    if not state or not state.chat_id or not state.active:
        return {"ok": False, "error": "This permission requires an active chat run."}
    key = kind + ":" + scope
    if kind == "blender_live" and state.blender_live_approved:
        return {"ok": True}
    if kind == "internet" and state.public_internet:
        return {"ok": True, "message": "Public HTTP(S) access is already approved for this run."}
    copy_refusal = {"ok": False, "code": "sandbox_copy_not_approved", "scope": scope, "bytes": size,
                    "error": f"The sandbox copy of {scope} ({size / 1024**3:.2f} GiB) was not approved. No script ran. Do not retry this copy. Choose a smaller scope or a dedicated file/media tool; Python itself is not disabled."}
    if key in state.permission_requested:
        if kind == "large_copy":
            return copy_refusal
        return {"ok": False, "error": "This permission was already requested in this run. Do not request it again."}
    state.permission_requested.add(key)
    payload = {"run_id": state.id, "kind": kind, "reason": reason[:2000], "scope": scope, "bytes": size}
    if file_count is not None:
        payload["file_count"] = file_count
    action = db.create_pending_action(state.chat_id, "execution_permission", payload)
    state.pending_ids.add(action["id"])
    audit(state, "execution_permission_requested", payload)
    if state.progress:
        await state.progress({"type": "execution_approval", "text": "Waiting for script permission approval", "action_id": action["id"]})
    deadline = time.monotonic() + 900
    while state.active and time.monotonic() < deadline:
        current = db.get_pending_action(action["id"])
        if not current or current["status"] != "pending":
            allowed = bool(current and current["status"] == "approved")
            if allowed and state.progress:
                await state.progress({"type": "status", "text": "Running approved tool", "action_id": action["id"]})
            if not allowed and kind == "large_copy":
                return copy_refusal
            return {"ok": allowed, "message": "Permission approved for this run." if allowed else "Permission declined; continue without it."}
        await asyncio.sleep(0.2)
    db.resolve_pending_action(action["id"], "rejected")
    return {"ok": False, "error": "Permission request expired."}


def approve_permission(payload, chat_id):
    state = RUNS.get(payload.get("run_id"))
    if not state or not state.active or state.chat_id != chat_id:
        raise WorkspaceError("This run has ended; its execution permission request has expired.")
    if payload["kind"] == "internet":
        state.public_internet = True
    elif payload["kind"] == "large_copy":
        state.large_copy_approved.add(payload["scope"])
    elif payload["kind"] == "blender_live":
        state.blender_live_approved = True
    else:
        raise WorkspaceError("Unknown execution permission.")
    return {"ok": True, "operation": "execution_permission", "kind": payload["kind"], "run_id": state.id, "chat_id": chat_id, "message": "Approved for this active run only."}


def revoke_internet(chat_id):
    for state in list(RUNS.values()):
        if state.chat_id == chat_id:
            state.public_internet = False
            for proxy in list(state.proxies):
                proxy.disconnect()
            audit(state, "execution_internet_revoked", {})


def sync_copy(source: Path, work: Path, cache: Path, files: dict):
    old = json.loads(cache.read_text()) if cache.exists() else {}
    present, _ = scan(work)
    for rel in present.keys() - files.keys():
        safe_remove(work, work / rel)
    baseline = {}
    for rel, stat in files.items():
        origin, target = source / rel, work / rel
        no_links(source, origin)
        before = origin.stat()
        source_hash = digest(origin)
        previous = old.get(rel, {})
        if not target.exists() or previous.get("sha256") != source_hash or digest(target) != source_hash:
            target.parent.mkdir(parents=True, exist_ok=True)
            no_links(work, target)
            shutil.copyfile(origin, target)
            if digest(target) != source_hash:
                raise RuntimeError(f"Project input changed while copying: {rel}. No script ran; retry after the file has finished saving.")
        after = origin.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise RuntimeError(f"Project input changed during synchronization: {rel}. No script ran; retry after the file has finished saving.")
        baseline[rel] = {**stat, "sha256": source_hash}
    cache.write_text(json.dumps(baseline), encoding="utf-8")
    return baseline


async def run_execution(command, settings, *, operation="run_python_file", chat_id=None, resources=(), scope=None, timeout=None, output_limit=None):
    if not settings.allow_execution_tools:
        return {"ok": False, "error": "Execution tools are disabled."}
    if settings.execution_mode == "trusted":
        from .skill_runtime import run_trusted_helper
        result = await run_trusted_helper(command, settings)
        result.update(operation=operation, execution_mode="trusted")
        return result
    state = CURRENT.get() or ExecutionRun(chat_id, settings)
    if verification_key(settings) not in VERIFIED:
        verified = await self_test(settings)
        if not verified.get("ok"):
            return verified
    sandbox = WorkspaceSandbox(settings.workspace_root)
    explicit_scope = bool(isinstance(scope, str) and scope.strip())
    source = sandbox.resolve(scope if explicit_scope else settings.execution_scope, must_exist=True)
    no_links(sandbox.root, source)
    if not source.is_dir():
        return {"ok": False, "error": "Execution scope must be a workspace directory."}
    key = hashlib.sha256((str(sandbox.root) + "\0" + (state.chat_id or "standalone") + "\0" + str(source)).encode()).hexdigest()
    lock = LOCKS.setdefault(key, asyncio.Lock())
    async with lock:
        storage = root_dir() / "copies" / key
        work, home = storage / "work", storage / "home"
        files, skipped = await joined_thread(scan, source, inputs=True, workspace=sandbox.root)
        size = sum(item["size"] for item in files.values())
        if size > settings.execution_copy_limit_gib * 1024**3:
            if not explicit_scope:
                return {"ok": False, "code": "execution_scope_required", "scope": sandbox.relative(source),
                        "bytes": size, "file_count": len(files),
                        "error": f"No script ran and no project files were copied. The default folder {source} contains {size / 1024**3:.2f} GiB. "
                                 "Set scope to the smallest project directory containing the script and its inputs (its contents are copied recursively). "
                                 "For random image picks or Remotion assets, use sample_images or import_remotion_assets instead when available. "
                                 "Only specify this entire folder explicitly if the task really needs it; that requires copy approval."}
            if str(source) not in state.large_copy_approved:
                script = next((Path(arg).name for arg in command[1:] if Path(arg).suffix.lower() in {".py", ".mjs", ".cjs", ".js"}), None)
                reason = f"Prepare isolated inputs for {operation}" + (f": {script}" if script else "")
                response = await request_permission("large_copy", reason, scope=str(source), size=size, file_count=len(files))
                if not response.get("ok"):
                    return response
        for folder in (work, home):
            no_links(root_dir(), folder)
            folder.mkdir(parents=True, exist_ok=True)
        try:
            baseline = await joined_thread(sync_copy, source, work, storage / "baseline.json", files)
        except WorkspaceError:
            # A previous workload may have left links. Never follow them during reuse.
            quarantine = storage.with_name(key + "-quarantine-" + uuid.uuid4().hex)
            storage.rename(quarantine)
            return {"ok": False, "error": "Unsafe previous working copy quarantined. Retry to create a clean copy."}
        except (OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc), "code": "execution_copy_failed"}
        job_id = uuid.uuid4().hex
        job = root_dir() / "jobs" / job_id
        job.mkdir(parents=True)
        command = list(command)
        # Remap only complete argument paths, never rewrite source code or opaque argument text.
        for index, argument in enumerate(command[1:], 1):
            path = Path(argument)
            if path.is_absolute():
                try:
                    command[index] = str(work / path.resolve().relative_to(source))
                except ValueError:
                    pass
        timeout = max(1, timeout or settings.execution_timeout_seconds)
        origins = settings.execution_allowed_local_origins if settings.execution_network_policy == "approved-local" else []
        proxy = ExecutionProxy(origins, lambda: state.active and state.public_internet)
        start = time.monotonic()
        cancelled = False
        result = {}
        audit(state, "execution_started", {"job_id": job_id, "operation": operation, "scope": sandbox.relative(source), "input_bytes": size,
                                          "network": settings.execution_network_policy, "public_internet": state.public_internet})
        try:
            with proxy:
                state.proxies.add(proxy)
                request = mxc_request(command, work, home, list(resources), timeout, proxy.url if origins or state.public_internet else None)
                result = await launcher_request({"request": request, "output_limit": output_limit or settings.execution_max_output_chars}, timeout + 15, settings.skill_node_interpreter or "node")
        except asyncio.CancelledError:
            cancelled = True
            result = {"ok": False, "cancelled": True}
        finally:
            state.proxies.discard(proxy)
            from .execution_changes import collect_changes, apply_changes, queue_changes
            try:
                manifest = await joined_thread(collect_changes, settings, source, work, baseline, job, state, operation)
                if result.get("ok"):
                    changes = apply_changes(settings, job_id, state.chat_id, approved=False)
                else:
                    changes = queue_changes(settings, job_id, state.chat_id, partial=True)
                result.update(changes)
            except Exception as exc:
                result["ok"] = False
                result["change_error"] = str(exc)
            result.update(operation=operation, execution_mode="sandboxed", execution_id=job_id,
                          duration=round(time.monotonic() - start, 3), policy_blocked_requests=proxy.blocked,
                          input_files=len(files), copied_input_bytes=size, skipped_links=skipped[:20])
            audit(state, "execution_completed", {"job_id": job_id, "result": result})
        if cancelled:
            raise asyncio.CancelledError
        return result
