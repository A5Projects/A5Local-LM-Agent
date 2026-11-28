from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
import webbrowser
from urllib.parse import urlsplit
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from . import db
from . import image_sessions
from . import skills
from .skill_api import router as skill_router
from .video_api import router as video_router
from . import video
from .agent_loop import (
    changed_files_from_results,
    create_extra_system_prompt,
    delete_extra_system_prompt,
    load_extra_system_prompts,
    load_modes,
    pop_active_run_changed_files,
    reset_mode,
    request_context_rollover,
    run_agent,
    save_mode,
    update_extra_system_prompt,
)
from .browser_agent import browser_manager
from .preview_server import preview_server
from .config import STATIC_DIR, AppSettings, ScyllaQuality, ScyllaVoice, load_settings, update_settings
from .lmstudio_client import ModelClient
from .model_lifecycle import model_lifecycle
from .local_web_mcp import local_mcp_request
from .security import redact_tool_error
from .security import validate_search_adapter_endpoint
from .tools.workspace_tools import execute_mutation, preview_mutation, restore_backup
from .workspace.indexer import (
    build_tree,
    classify,
    read_document_text,
    read_pdf_text,
    read_text_file,
    rebuild_workspace_index,
    search_workspace,
    workspace_index_stats,
    workspace_summary,
)
from .workspace.sandbox import WorkspaceError, WorkspaceSandbox
from .workspace_preview import (
    PREVIEW_GRANTS, effective_preview_policy, isolated_preview_url, preview_csp, workspace_id_for_root,
)


app = FastAPI(title="Local LM Agent")
RUNNING_CHAT_TASKS: dict[str, asyncio.Task] = {}
APP_STARTED_AT = time.time()
APP_SHUTDOWN_REQUESTED = False
app.include_router(skill_router(RUNNING_CHAT_TASKS))
app.include_router(video_router)


@app.middleware("http")
async def protect_app_origin(request: Request, call_next):
    from .execution_proxy import register_control_port
    register_control_port(request.url.port or 80)
    if request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        own_origin = str(request.base_url).rstrip("/")
        site = request.headers.get("sec-fetch-site", "")
        if ((origin and origin != own_origin) or site in {"cross-site", "same-site"}
                or request.headers.get("sec-fetch-dest") in {"iframe", "frame"}):
            return JSONResponse({"detail": "Cross-origin access to the agent API is not allowed."}, status_code=403)
    response = await call_next(request)
    if not request.url.path.startswith("/preview-sandbox/"):
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = response.headers.get("Content-Security-Policy", "") + "; frame-ancestors 'none'"
    return response


class SettingsPayload(BaseModel):
    model_provider: str | None = None
    openai_base_url: str | None = None
    openai_api_key: str | None = None
    clear_openai_api_key: bool | None = None
    openai_model: str | None = None
    openai_context_tokens: int | None = None
    openai_request_timeout_seconds: int | None = None
    lmstudio_base_url: str | None = None
    lmstudio_api_key: str | None = None
    clear_lmstudio_api_key: bool | None = None
    model: str | None = None
    recent_models: list[str] | None = None
    unload_other_models_before_load: bool | None = None
    auto_eject_model_after_run: bool | None = None
    workspace_root: str | None = None
    active_mode: str | None = None
    confirm_writes: bool | None = None
    confirm_deletes: bool | None = None
    allow_delete: bool | None = None
    allow_delete_agent_created: bool | None = None
    allow_web_search: bool | None = None
    web_search_provider: str | None = None
    web_search_endpoint: str | None = None
    local_web_mcp_script: str | None = None
    local_web_mcp_node: str | None = None
    local_web_mcp_timeout_seconds: int | None = None
    local_web_mcp_max_chars: int | None = None
    lmstudio_web_search_plugin: str | None = None
    valyu_api_key: str | None = None
    clear_valyu_api_key: bool | None = None
    valyu_search_type: str | None = None
    valyu_response_length: str | None = None
    valyu_search_max_price: float | None = None
    valyu_contents_max_price_dollars: float | None = None
    valyu_max_calls_per_turn: int | None = None
    max_history_messages: int | None = None
    max_tool_rounds: int | None = None
    auto_extend_tool_rounds: bool | None = None
    tool_round_hard_limit: int | None = None
    model_context_tokens: int | None = None
    agent_completion_token_limit: int | None = None
    staged_completion_token_limit: int | None = None
    context_rollover_enabled: bool | None = None
    context_rollover_threshold_percent: int | None = None
    context_rollover_summary_tokens: int | None = None
    max_file_bytes: int | None = None
    prefer_staged_writes: bool | None = None
    max_write_chunk_chars: int | None = None
    tool_result_verbosity: str | None = None
    pdf_visual_max_pages: int | None = None
    pdf_visual_dpi: int | None = None
    pdf_ocr_max_pages: int | None = None
    pdf_ocr_dpi: int | None = None
    image_folder_handling: str | None = None
    image_managed_threshold: int | None = None
    image_batch_size: int | None = None
    image_contact_sheet_size: int | None = None
    image_model_max_edge: int | None = None
    image_model_high_edge: int | None = None
    allow_image_tools: bool | None = None
    allow_execution_tools: bool | None = None
    allow_video_tools: bool | None = None
    allow_blender_tools: bool | None = None
    allow_blender_live_tools: bool | None = None
    allow_godot_tools: bool | None = None
    godot_storepacks_dir: str | None = None
    blender_executable: str | None = None
    video_timeout_seconds: int | None = Field(default=None, ge=30, le=7200)
    video_render_concurrency: int | None = Field(default=None, ge=1, le=8)
    scylla_voice: ScyllaVoice | None = None
    scylla_quality: ScyllaQuality | None = None
    scylla_pace: float | None = Field(default=None, ge=-2, le=2)
    python_interpreter: str | None = None
    skill_node_interpreter: str | None = None
    execution_timeout_seconds: int | None = None
    execution_max_output_chars: int | None = None
    execution_mode: Literal["sandboxed", "trusted"] | None = None
    execution_network_policy: Literal["offline", "approved-local"] | None = None
    execution_allowed_local_origins: list[str] | None = None
    execution_scope: str | None = None
    execution_copy_limit_gib: int | None = None
    allow_browser_tools: bool | None = None
    browser_network_policy: str | None = None
    preview_network_policy: str | None = None
    preview_allowed_local_origins: list[str] | None = None
    browser_idle_timeout_minutes: int | None = None
    browser_action_timeout_seconds: int | None = None
    browser_allowed_local_origins: list[str] | None = None
    browser_allowed_asset_hosts: list[str] | None = None
    browser_capture_screenshots: bool | None = None
    browser_allow_downloads: bool | None = None
    browser_allow_local_uploads: bool | None = None
    browser_screenshot: bool | None = None
    lmstudio_request_timeout_seconds: int | None = None
    temperature: float | None = None
    extra_system_prompt_enabled: bool | None = None
    active_extra_system_prompt_id: str | None = None


class SendPayload(BaseModel):
    message: str
    context_files: list[str] = []
    existing_message_id: str | None = None
    skills: list[dict[str, Any]] = []
    continue_message_id: str | None = None


class ModelActivationPayload(BaseModel):
    model: str = ""


class RenamePayload(BaseModel):
    title: str


class MessagePayload(BaseModel):
    content: str


class ModePayload(BaseModel):
    name: str | None = None
    description: str | None = None
    system_prompt: str | None = None


class ExtraSystemPromptPayload(BaseModel):
    name: str | None = None
    content: str | None = None
    behavior: str | None = None


class WorkspacePayload(BaseModel):
    name: str | None = None
    root_path: str | None = None


class BranchPayload(BaseModel):
    message_id: str
    edited_content: str | None = None


class RerunPayload(BaseModel):
    message_id: str
    edited_content: str | None = None


class BrowserKeepOpenPayload(BaseModel):
    keep_open: bool


class SystemBrowserPayload(BaseModel):
    url: str | None = None
    path: str | None = None


class BrowserControlPayload(BaseModel):
    action: str
    tab_id: str | None = None
    url: str | None = None
    full_page: bool = False


class ManualBrowserPayload(BaseModel):
    action: str
    url: str = ""
    text: str = ""
    key: str = ""
    x: float = -1
    y: float = -1
    amount: float = 650
    tab_id: str = ""


class BrowserBookmarkPayload(BaseModel):
    name: str
    url: str


class ImageSessionPayload(BaseModel):
    path: str
    handling: str | None = None
    completion_rule: str | None = None
    sidecar_extension: str | None = None
    process_all: bool = True
    batch_size: int | None = None


class ImageSidecarPayload(BaseModel):
    content: str


class ImageItemStatusPayload(BaseModel):
    status: str
    summary: str = ""


def public_settings(settings: AppSettings) -> dict[str, Any]:
    data = settings.model_dump()
    from .config import DEFAULT_BLENDER, DEFAULT_STOREPACKS
    data["default_blender_executable"] = str(DEFAULT_BLENDER)
    data["default_godot_storepacks_dir"] = str(DEFAULT_STOREPACKS)
    data.pop("lmstudio_api_key", None)
    data.pop("openai_api_key", None)
    data.pop("valyu_api_key", None)
    data["has_lmstudio_api_key"] = bool(settings.lmstudio_api_key.strip())
    data["has_openai_api_key"] = bool(settings.openai_api_key.strip())
    data["effective_web_search_provider"] = settings.effective_web_search_provider
    data["has_valyu_api_key"] = bool(settings.valyu_api_key.strip())
    return data


def require_local_app_control(request: Request, control_header: str) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost"} or control_header != "1":
        raise HTTPException(status_code=403, detail="Local app control request rejected.")


def pending_actions_with_previews(chat_id: str) -> list[dict[str, Any]]:
    settings = db.workspace_settings_for_chat(chat_id)
    actions = db.list_pending_actions(chat_id)
    for action in actions:
        if action["action_type"] == "execution_changes":
            from .execution_changes import preview_changes
            try:
                action["preview"] = preview_changes(settings, action["payload"], chat_id)
            except Exception as exc:
                action["preview"] = {"ok": False, "error": str(exc)}
        elif action["action_type"] == "execution_permission":
            action["preview"] = {"ok": True, "operation": "execution_permission", **action["payload"]}
        else:
            action["preview"] = preview_mutation(settings, action["action_type"], action["payload"])
    return actions


@app.on_event("startup")
async def startup() -> None:
    db.init_db()
    skills.ensure_tables()
    load_settings()
    await browser_manager.start()


@app.on_event("shutdown")
async def shutdown() -> None:
    tasks = [task for task in RUNNING_CHAT_TASKS.values() if not task.done()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    await browser_manager.shutdown()
    await video.close()
    await asyncio.to_thread(preview_server.close)


@app.get("/api/execution/status")
async def execution_status():
    from .execution import sandbox_status
    return await sandbox_status(load_settings())


@app.post("/api/execution/self-test")
async def execution_self_test(request: Request, x_local_agent_control: str = Header(default="")):
    require_local_app_control(request, x_local_agent_control)
    from .execution import self_test
    return await self_test(load_settings())


@app.post("/api/chats/{chat_id}/execution/revoke")
async def revoke_execution_internet(chat_id: str, request: Request, x_local_agent_control: str = Header(default="")):
    require_local_app_control(request, x_local_agent_control)
    from .execution import revoke_internet
    revoke_internet(chat_id)
    return {"ok": True}


@app.get("/api/health")
async def health() -> dict[str, Any]:
    settings = load_settings()
    try:
        settings.workspace_root = db.active_workspace()["root_path"]
    except Exception:
        pass
    client = ModelClient(settings)
    server = {"ok": False, "error": None, "provider": settings.model_provider, "label": settings.provider_label, "base_url": client.base_url}
    try:
        online = await client.server_reachable()
        server.update({"ok": online, "error": None if online else f"{client.label} at {client.base_url} is unreachable."})
    except Exception as exc:
        server["error"] = str(exc)
    return {"ok": True, "settings": public_settings(settings), "workspaces": db.list_workspaces(), "active_workspace": db.active_workspace(), "server": server, "lmstudio": server if settings.model_provider == "lmstudio" else {"ok": False, "inactive": True}}


@app.get("/api/ping")
def app_ping() -> dict[str, Any]:
    active_runs = sum(1 for task in RUNNING_CHAT_TASKS.values() if not task.done())
    return {
        "ok": True,
        "pid": os.getpid(),
        "uptime_seconds": max(0, int(time.time() - APP_STARTED_AT)),
        "status": "stopping" if APP_SHUTDOWN_REQUESTED else ("generating" if active_runs else "idle"),
        "active_generations": active_runs,
        "shutdown_supported": callable(getattr(app.state, "request_shutdown", None)),
        "browser": browser_manager.runtime_state(),
    }


@app.post("/api/app/release-browser")
async def app_release_browser(
    request: Request,
    x_local_agent_control: str = Header(default=""),
) -> dict[str, Any]:
    require_local_app_control(request, x_local_agent_control)
    active_runs = sum(1 for task in RUNNING_CHAT_TASKS.values() if not task.done())
    if active_runs:
        raise HTTPException(status_code=409, detail="Stop active generation before releasing browser resources.")
    return await browser_manager.release_runtime()


@app.post("/api/app/shutdown")
async def app_shutdown(
    request: Request,
    x_local_agent_control: str = Header(default=""),
) -> dict[str, Any]:
    global APP_SHUTDOWN_REQUESTED
    require_local_app_control(request, x_local_agent_control)
    request_shutdown = getattr(app.state, "request_shutdown", None)
    if not callable(request_shutdown):
        raise HTTPException(status_code=409, detail="UI shutdown is unavailable for this launch method. Use stop.bat.")
    if APP_SHUTDOWN_REQUESTED:
        return {"ok": True, "status": "stopping", "cancelled_generations": 0}
    APP_SHUTDOWN_REQUESTED = True
    active_tasks = [task for task in RUNNING_CHAT_TASKS.values() if not task.done()]
    for task in active_tasks:
        task.cancel()
    asyncio.get_running_loop().call_later(0.4, request_shutdown)
    return {"ok": True, "status": "stopping", "cancelled_generations": len(active_tasks)}


@app.get("/api/models")
async def models() -> dict[str, Any]:
    try:
        return {"ok": True, "models": await ModelClient(load_settings()).list_models(force_refresh=True)}
    except Exception as exc:
        return {"ok": False, "models": [], "error": str(exc)}


@app.get("/api/server/connection")
async def server_connection() -> dict[str, Any]:
    return await ModelClient(load_settings()).connection_info()


@app.post("/api/models/activate")
async def activate_model(payload: ModelActivationPayload) -> dict[str, Any]:
    settings = load_settings()
    if settings.model_provider != "lmstudio":
        raise HTTPException(status_code=409, detail="Model loading is unavailable in OpenAI-compatible mode. Manage the model on the server.")
    selected = payload.model.strip()
    try:
        result = await model_lifecycle.activate(settings, selected)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LM Studio model switch failed: {exc}") from exc

    recents: list[str] = []
    if selected:
        recents.append(selected)
    for recent in settings.recent_models:
        value = str(recent).strip()
        if value and value not in recents:
            recents.append(value)
        if len(recents) >= 12:
            break
    updated = update_settings({"model": selected, "recent_models": recents})
    return {**result, "settings": public_settings(updated)}


@app.post("/api/models/eject")
async def eject_model(request: Request, x_local_agent_control: str = Header(default="")) -> dict[str, Any]:
    require_local_app_control(request, x_local_agent_control)
    settings = load_settings()
    if settings.model_provider != "lmstudio":
        raise HTTPException(status_code=409, detail="Model ejection is only available in LM Studio mode.")
    try:
        result = await model_lifecycle.eject(settings)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"LM Studio model eject failed: {redact_tool_error(exc, settings)}") from exc
    db.add_log(None, None, "info", "model_ejected", result)
    return result


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    return public_settings(load_settings())


@app.post("/api/settings")
async def save_settings(payload: SettingsPayload) -> dict[str, Any]:
    previous = load_settings()
    data = {key: value for key, value in payload.model_dump().items() if value is not None}
    clear_openai_token = data.pop("clear_openai_api_key", False)
    if clear_openai_token:
        data["openai_api_key"] = ""
    elif "openai_api_key" in data:
        data["openai_api_key"] = str(data["openai_api_key"]).strip()
    try:
        validated = AppSettings(**{**previous.model_dump(), **data})
    except ValidationError as exc:
        # Never include validation input values: settings can contain API credentials.
        detail = "; ".join(f"{'.'.join(map(str, item['loc']))}: {item['msg']}" for item in exc.errors())
        raise HTTPException(status_code=400, detail=detail) from exc
    if validated.effective_web_search_provider in {"http_adapter", "auto"} and validated.web_search_endpoint.strip():
        try:
            validate_search_adapter_endpoint(validated.web_search_endpoint.strip())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "openai_base_url" in data:
        data["openai_base_url"] = validated.openai_base_url
    clear_token = data.pop("clear_lmstudio_api_key", False)
    if clear_token:
        data["lmstudio_api_key"] = ""
    elif "lmstudio_api_key" in data:
        data["lmstudio_api_key"] = str(data["lmstudio_api_key"]).strip()
    clear_valyu_token = data.pop("clear_valyu_api_key", False)
    if clear_valyu_token:
        data["valyu_api_key"] = ""
    elif "valyu_api_key" in data:
        data["valyu_api_key"] = str(data["valyu_api_key"]).strip()
    if "model" in data:
        selected_model = str(data["model"]).strip()
        data["model"] = selected_model
        if selected_model:
            current = load_settings()
            recents = [selected_model]
            for model in current.recent_models:
                model = str(model).strip()
                if model and model not in recents:
                    recents.append(model)
                if len(recents) >= 12:
                    break
            data["recent_models"] = recents
    if "browser_idle_timeout_minutes" in data:
        data["browser_idle_timeout_minutes"] = max(1, min(int(data["browser_idle_timeout_minutes"]), 240))
    if "browser_action_timeout_seconds" in data:
        data["browser_action_timeout_seconds"] = max(5, min(int(data["browser_action_timeout_seconds"]), 120))
    if "browser_network_policy" in data and data["browser_network_policy"] not in {"local-only", "local-assets", "public-web", "unrestricted"}:
        raise HTTPException(status_code=400, detail="Invalid browser network policy.")
    if "preview_network_policy" in data and data["preview_network_policy"] not in {"follow-browser", "local-only", "local-assets", "unrestricted"}:
        raise HTTPException(status_code=400, detail="Invalid preview network policy.")
    if "browser_allowed_asset_hosts" in data:
        values: list[str] = []
        for value in data["browser_allowed_asset_hosts"] or []:
            host = str(value).strip().lower()
            if host and host not in values:
                values.append(host)
        data["browser_allowed_asset_hosts"] = values[:100]
    if "image_folder_handling" in data and data["image_folder_handling"] not in {"auto", "direct", "managed"}:
        raise HTTPException(status_code=400, detail="Invalid image-folder handling mode.")
    if "image_managed_threshold" in data:
        data["image_managed_threshold"] = max(1, min(int(data["image_managed_threshold"]), 200))
    if "image_batch_size" in data:
        data["image_batch_size"] = max(1, min(int(data["image_batch_size"]), 20))
    if "image_contact_sheet_size" in data:
        data["image_contact_sheet_size"] = max(4, min(int(data["image_contact_sheet_size"]), 40))
    if "image_model_max_edge" in data:
        data["image_model_max_edge"] = max(512, min(int(data["image_model_max_edge"]), 3072))
    if "image_model_high_edge" in data:
        data["image_model_high_edge"] = max(512, min(int(data["image_model_high_edge"]), 4096))
    if "context_rollover_threshold_percent" in data:
        data["context_rollover_threshold_percent"] = max(
            60,
            min(int(data["context_rollover_threshold_percent"]), 95),
        )
    if "context_rollover_summary_tokens" in data:
        data["context_rollover_summary_tokens"] = max(
            2048,
            min(int(data["context_rollover_summary_tokens"]), 16_384),
        )
    browser_policy_changed = any(
        key in data and data[key] != getattr(previous, key)
        for key in ("browser_network_policy", "browser_allowed_local_origins", "browser_allowed_asset_hosts")
    )
    updated = update_settings(data)
    if browser_policy_changed:
        await browser_manager.close_all()
    return public_settings(updated)


@app.post("/api/web-search/test-local-mcp")
async def test_local_mcp(payload: SettingsPayload) -> dict[str, Any]:
    settings = load_settings()
    fields = {key: value for key, value in payload.model_dump().items() if key.startswith("local_web_mcp_") and value is not None}
    try:
        settings = AppSettings(**{**settings.model_dump(), **fields})
        return await local_mcp_request(settings)
    except Exception as exc:
        return {"ok": False, "error": redact_tool_error(exc, settings)}


@app.post("/api/workspace/open-folder")
def workspace_open_folder() -> dict[str, Any]:
    workspace = db.active_workspace()
    path = Path(workspace["root_path"]).resolve(strict=False)
    if not path.exists() or not path.is_dir():
        raise HTTPException(status_code=400, detail="Active workspace folder does not exist.")
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, str(path)])
        return {"ok": True, "path": str(path)}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/system-browser/open")
def open_system_browser(
    payload: SystemBrowserPayload, request: Request,
    x_local_agent_control: str = Header(default=""),
) -> dict[str, Any]:
    require_local_app_control(request, x_local_agent_control)
    if (payload.url is None) == (payload.path is None):
        raise HTTPException(status_code=400, detail="Provide either a page URL or a workspace HTML path.")
    try:
        if payload.path is not None:
            path = payload.path.replace("\\", "/")
            if (not path.strip() or path.startswith("/") or ":" in path
                    or any(part in {".", ".."} for part in path.split("/"))
                    or any(ord(char) < 32 for char in path)):
                raise ValueError("Use a workspace-relative HTML file path.")
            sandbox = WorkspaceSandbox(db.workspace_settings().workspace_root)
            target = sandbox.resolve(path, must_exist=True)
            if not target.is_file() or target.suffix.lower() not in {".html", ".htm"}:
                raise ValueError("Only existing workspace HTML files can be opened directly.")
            # The external browser opens the original file, without preview CSP.
            url = target.as_uri()
        else:
            url = payload.url.strip()
            parsed = urlsplit(url)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or "\\" in url or any(ord(char) < 32 for char in url)):
                raise ValueError("Only HTTP/HTTPS page addresses without credentials are supported.")
            _ = parsed.port
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        if os.name == "nt":
            os.startfile(url)  # type: ignore[attr-defined]
        elif not webbrowser.open(url, new=2):
            raise RuntimeError("No system browser accepted the address.")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not open system browser: {exc}") from exc
    return {"ok": True}


@app.get("/api/workspaces")
def workspaces() -> dict[str, Any]:
    return {"items": db.list_workspaces(), "active": db.active_workspace()}


@app.post("/api/workspaces")
async def workspace_create(payload: WorkspacePayload) -> dict[str, Any]:
    if not payload.root_path:
        raise HTTPException(status_code=400, detail="root_path is required.")
    try:
        await browser_manager.close_all()
        await video.close()
        workspace = db.create_workspace(payload.root_path, payload.name)
        return {"ok": True, "workspace": workspace, "items": db.list_workspaces()}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/workspaces/{workspace_id}")
async def workspace_update(workspace_id: str, payload: WorkspacePayload) -> dict[str, Any]:
    try:
        if payload.root_path:
            await browser_manager.close_workspace(workspace_id)
            await video.close()
        workspace = db.update_workspace(workspace_id, payload.name, payload.root_path)
        if not workspace:
            raise HTTPException(status_code=404, detail="Workspace not found.")
        return {"ok": True, "workspace": workspace, "items": db.list_workspaces()}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/workspaces/{workspace_id}/activate")
async def workspace_activate(workspace_id: str) -> dict[str, Any]:
    await browser_manager.close_all()
    await video.close()
    workspace = db.activate_workspace(workspace_id)
    if not workspace:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    return {"ok": True, "workspace": workspace, "items": db.list_workspaces()}


@app.delete("/api/workspaces/{workspace_id}")
async def workspace_delete(workspace_id: str) -> dict[str, Any]:
    await browser_manager.close_workspace(workspace_id)
    await video.close()
    if not db.delete_workspace(workspace_id):
        raise HTTPException(status_code=400, detail="Cannot delete the last workspace.")
    return {"ok": True, "items": db.list_workspaces(), "active": db.active_workspace()}


@app.get("/api/workspaces/pick-folder")
def workspace_pick_folder() -> dict[str, Any]:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        selected = filedialog.askdirectory(title="Select workspace folder")
        root.destroy()
        return {"ok": bool(selected), "path": selected}
    except Exception as exc:
        return {"ok": False, "error": str(exc), "path": ""}


@app.get("/api/modes")
def modes() -> list[dict[str, Any]]:
    return load_modes()


@app.put("/api/modes/{mode_id}")
def mode_update(mode_id: str, payload: ModePayload) -> dict[str, Any]:
    try:
        return save_mode(mode_id, {key: value for key, value in payload.model_dump().items() if value is not None})
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/modes/{mode_id}/reset")
def mode_reset(mode_id: str) -> dict[str, Any]:
    try:
        return reset_mode(mode_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/extra-system-prompts")
def extra_system_prompts() -> dict[str, Any]:
    return {"items": load_extra_system_prompts()}


@app.post("/api/extra-system-prompts")
def extra_system_prompt_create(payload: ExtraSystemPromptPayload) -> dict[str, Any]:
    prompt = create_extra_system_prompt({key: value for key, value in payload.model_dump().items() if value is not None})
    update_settings({"active_extra_system_prompt_id": prompt["id"], "extra_system_prompt_enabled": True})
    return {"ok": True, "prompt": prompt, "items": load_extra_system_prompts()}


@app.patch("/api/extra-system-prompts/{prompt_id}")
def extra_system_prompt_update(prompt_id: str, payload: ExtraSystemPromptPayload) -> dict[str, Any]:
    prompt = update_extra_system_prompt(prompt_id, {key: value for key, value in payload.model_dump().items() if value is not None})
    if not prompt:
        raise HTTPException(status_code=404, detail="Extra system prompt not found.")
    return {"ok": True, "prompt": prompt, "items": load_extra_system_prompts()}


@app.delete("/api/extra-system-prompts/{prompt_id}")
def extra_system_prompt_delete(prompt_id: str) -> dict[str, Any]:
    if not delete_extra_system_prompt(prompt_id):
        raise HTTPException(status_code=404, detail="Extra system prompt not found.")
    settings = load_settings()
    if settings.active_extra_system_prompt_id == prompt_id:
        update_settings({"active_extra_system_prompt_id": "", "extra_system_prompt_enabled": False})
    return {"ok": True, "items": load_extra_system_prompts()}


@app.get("/api/workspace/tree")
def workspace_tree(path: str = "", max_depth: int = 5) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    try:
        return {
            "root": str(sandbox.root),
            "items": build_tree(sandbox, path=path, max_depth=max_depth),
        }
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/workspace/search")
def workspace_search(q: str = Query(...), max_results: int = 30) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    return {
        "results": search_workspace(
            sandbox,
            query=q,
            max_results=max_results,
            max_file_bytes=settings.max_file_bytes,
        )
    }


@app.get("/api/workspace/index")
def workspace_index_status() -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    return workspace_index_stats(sandbox)


@app.post("/api/workspace/index")
def workspace_index_refresh() -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    return rebuild_workspace_index(sandbox)


@app.get("/api/workspace/summary")
def workspace_summary_api() -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    return workspace_summary(sandbox)


@app.get("/api/workspace/file")
def workspace_file(path: str) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    try:
        target = sandbox.resolve(path, must_exist=True)
        kind = classify(target)
        if kind == "image":
            return {"path": sandbox.relative(target), "kind": kind, "raw_url": f"/api/workspace/raw?path={sandbox.relative(target)}"}
        if kind == "html":
            content, truncated = read_text_file(target, max_bytes=settings.max_file_bytes)
            rel = sandbox.relative(target)
            return {"path": rel, "kind": kind, "content": content, "truncated": truncated,
                    "raw_url": f"/api/workspace/raw?path={rel}",
                    "preview_url": preview_server.url(workspace_id_for_root(sandbox.root), rel, settings),
                    "preview_network_policy": effective_preview_policy(settings)}
        if kind == "pdf":
            content, truncated = read_pdf_text(target, max_chars=settings.max_file_bytes)
            return {"path": sandbox.relative(target), "kind": kind, "content": content, "truncated": truncated}
        if kind == "document":
            content, truncated = read_document_text(target, max_chars=settings.max_file_bytes)
            return {"path": sandbox.relative(target), "kind": kind, "content": content, "truncated": truncated}
        if kind == "binary":
            return {"path": sandbox.relative(target), "kind": kind, "content": "", "truncated": False}
        content, truncated = read_text_file(target, max_bytes=settings.max_file_bytes)
        return {"path": sandbox.relative(target), "kind": kind, "content": content, "truncated": truncated}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.get("/api/workspace/raw")
def workspace_raw(path: str) -> FileResponse:
    sandbox = WorkspaceSandbox(db.workspace_settings().workspace_root)
    try:
        target = sandbox.resolve(path, must_exist=True)
        if not target.is_file():
            raise WorkspaceError("Path is not a file.")
        return FileResponse(target)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def serve_preview_file(workspace_id: str, path: str, request: Request, headers: dict[str, str]) -> FileResponse | RedirectResponse:
    workspace = db.get_workspace(workspace_id)
    if not workspace:
        raise HTTPException(status_code=404, detail="Preview workspace no longer exists.")
    # HTTP paths are always relative POSIX paths, including on Windows. Reject
    # drive paths, backslashes, traversal and NTFS alternate streams up front.
    if "\\" in path or ":" in path or path.startswith("/") or any(part in {".", ".."} for part in path.split("/")):
        raise HTTPException(status_code=400, detail="Invalid preview path.")
    try:
        sandbox = WorkspaceSandbox(workspace["root_path"])
        target = sandbox.resolve(path, must_exist=True)
        if target.is_dir():
            if not request.url.path.endswith("/"):
                return RedirectResponse(str(request.url.replace(path=request.url.path + "/")), status_code=307)
            target = sandbox.resolve(target / "index.html", must_exist=True)
        if not target.is_file():
            raise WorkspaceError("Preview path is not a file.")
        # Windows MIME registry entries can otherwise turn module scripts into
        # text/plain (or application/octet-stream), which browsers reject.
        mime = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
                ".wasm": "application/wasm"}.get(target.suffix.lower())
        return FileResponse(target, media_type=mime, headers={
            "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", **headers,
        })
    except WorkspaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.api_route("/preview/{workspace_id}/{path:path}", methods=["GET", "HEAD"])
def workspace_preview(workspace_id: str, path: str, request: Request):
    # The model browser enforces its own request policy. Pin the workspace in
    # the URL so switching the UI workspace cannot redirect its asset reads.
    return serve_preview_file(workspace_id, path, request, {})


@app.api_route("/preview-sandbox/{token}/{path:path}", methods=["GET", "HEAD"])
def sandboxed_workspace_preview(token: str, path: str, request: Request):
    grant = PREVIEW_GRANTS.get(token)
    if not grant:
        raise HTTPException(status_code=404, detail="Preview expired. Reload it from the workspace file list.")
    return serve_preview_file(grant.workspace_id, path, request, {
        "Content-Security-Policy": preview_csp(str(request.base_url), token, grant),
        # Read-only capability route, never the app API. Opaque sandboxed
        # frames need CORS for local ES modules, fetch(), fonts and textures.
        "Access-Control-Allow-Origin": "*",
    })


@app.post("/api/workspace/upload")
async def upload_workspace_file(
    files: list[UploadFile] = File(...),
    target_dir: str = Form(""),
) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    saved = []
    try:
        directory = sandbox.resolve(target_dir or ".", must_exist=True)
        if not directory.is_dir():
            raise WorkspaceError("Upload target is not a directory.")
        for upload in files:
            safe_name = Path(upload.filename or "upload.bin").name
            target = sandbox.resolve(directory / safe_name, for_write=True)
            with target.open("wb") as handle:
                handle.write(await upload.read())
            saved.append(sandbox.relative(target))
        rebuild_workspace_index(sandbox)
        return {"ok": True, "files": saved}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/context/upload")
async def upload_context_files(files: list[UploadFile] = File(...)) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    saved = []
    try:
        upload_root = sandbox.resolve(".agent_context_uploads", for_write=True)
        upload_root.mkdir(parents=True, exist_ok=True)
        for upload in files:
            original = Path(upload.filename or "upload.bin").name
            stem = Path(original).stem or "upload"
            suffix = Path(original).suffix
            safe_stem = "".join(char if char.isalnum() or char in {"-", "_"} else "_" for char in stem).strip("_") or "upload"
            target = sandbox.resolve(upload_root / f"{safe_stem}-{uuid.uuid4().hex[:8]}{suffix}", for_write=True)
            with target.open("wb") as handle:
                handle.write(await upload.read())
            saved.append(sandbox.relative(target))
        return {"ok": True, "files": saved}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/chats")
def chats() -> list[dict[str, Any]]:
    items = db.list_chats()
    if not items:
        items.append(db.create_chat())
    return items


@app.post("/api/chats")
def create_chat() -> dict[str, Any]:
    return db.create_chat()


@app.get("/api/chats/{chat_id}")
def chat_detail(chat_id: str) -> dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return {
        "chat": chat,
        "messages": db.list_messages(chat_id),
        "pending_actions": pending_actions_with_previews(chat_id),
    }


@app.post("/api/chats/{chat_id}/rename")
def chat_rename(chat_id: str, payload: RenamePayload) -> dict[str, Any]:
    if not db.get_chat(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found.")
    db.rename_chat(chat_id, payload.title)
    return {"ok": True}


@app.delete("/api/chats/{chat_id}")
async def chat_delete(chat_id: str) -> dict[str, Any]:
    await browser_manager.close(chat_id)
    await video.close(chat_id)
    image_sessions.cleanup_chat_artifacts(chat_id)
    db.delete_chat(chat_id)
    return {"ok": True}


class FavoritePayload(BaseModel):
    favorite: bool


@app.post("/api/chats/{chat_id}/favorite")
def chat_favorite(chat_id: str, payload: FavoritePayload) -> dict[str, Any]:
    if not db.get_chat(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found.")
    db.favorite_chat(chat_id, payload.favorite)
    return {"ok": True, "chat": db.get_chat(chat_id)}


@app.post("/api/chats/{chat_id}/branch")
def chat_branch(chat_id: str, payload: BranchPayload) -> dict[str, Any]:
    try:
        return {"ok": True, **db.branch_chat(chat_id, payload.message_id, payload.edited_content)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/chats/{chat_id}/rerun")
def chat_rerun(chat_id: str, payload: RerunPayload) -> dict[str, Any]:
    if chat_id in RUNNING_CHAT_TASKS and not RUNNING_CHAT_TASKS[chat_id].done():
        raise HTTPException(status_code=409, detail="Stop the active generation before rerunning a prompt.")
    try:
        return {"ok": True, **db.prepare_rerun(chat_id, payload.message_id, payload.edited_content)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/chats/{chat_id}/clone")
def chat_clone(chat_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, **db.clone_chat(chat_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/messages/{message_id}")
def message_update(message_id: str, payload: MessagePayload) -> dict[str, Any]:
    message = db.get_message(message_id)
    if not message:
        raise HTTPException(status_code=404, detail="Message not found.")
    if message["role"] != "user":
        raise HTTPException(status_code=400, detail="Only prompt messages can be edited.")
    updated = db.update_message(message_id, payload.content)
    return {"ok": True, "message": updated}


@app.delete("/api/messages/{message_id}")
def message_delete(message_id: str) -> dict[str, Any]:
    if not db.delete_message(message_id):
        raise HTTPException(status_code=404, detail="Message not found.")
    return {"ok": True}


async def run_chat_agent(chat_id: str, payload: SendPayload, settings: AppSettings, progress=None):
    if payload.continue_message_id:
        messages = db.list_messages(chat_id)
        last = messages[-1] if messages else {}
        checkpoint = (last.get("metadata") or {}).get("run_checkpoint") or {}
        if last.get("id") != payload.continue_message_id or not checkpoint.get("resumable") or payload.existing_message_id:
            raise ValueError("This checkpoint is no longer the latest result. Continue from the current chat instead.")
        settings = settings.model_copy(update={"max_tool_rounds": 50, "tool_round_hard_limit": 50, "auto_extend_tool_rounds": False})
        payload = payload.model_copy(update={
            "message": "Continue the interrupted task from the saved checkpoint and verified workspace state. Do not repeat completed work. Resume unfinished drafts if relevant, finish the remaining work, and verify the result. This continuation has up to 50 rounds.",
            "context_files": [], "skills": [],
        })
    async with model_lifecycle.run(settings, chat_id, progress) as report:
        return await run_agent(
            chat_id, payload.message, payload.context_files, settings,
            stream_model=progress is not None,
            progress=report, existing_user_message_id=payload.existing_message_id,
            skill_selections=payload.skills,
            **({"continue_message_id": payload.continue_message_id} if payload.continue_message_id else {}),
        )


@app.post("/api/chats/{chat_id}/send")
async def chat_send(chat_id: str, payload: SendPayload) -> dict[str, Any]:
    if chat_id in RUNNING_CHAT_TASKS and not RUNNING_CHAT_TASKS[chat_id].done():
        raise HTTPException(status_code=409, detail="This chat is already generating.")
    task = asyncio.create_task(
        run_chat_agent(chat_id, payload, db.workspace_settings_for_chat(chat_id))
    )
    RUNNING_CHAT_TASKS[chat_id] = task
    try:
        result = await task
        result["pending_actions"] = pending_actions_with_previews(chat_id)
        return result
    except asyncio.CancelledError:
        changed_files = pop_active_run_changed_files(chat_id)
        metadata: dict[str, Any] = {"stopped": True}
        if changed_files:
            metadata["changed_files"] = changed_files
        db.add_message(chat_id, "assistant", "Stopped.", metadata)
        chat = db.get_chat(chat_id) or {}
        db.add_log(chat.get("workspace_id"), chat_id, "warning", "agent_run_cancelled", {"reason": "cancelled"})
        return {"assistant": "Stopped.", "tool_log": [], "changed_files": changed_files, "pending_actions": pending_actions_with_previews(chat_id)}
    except Exception as exc:
        changed_files = pop_active_run_changed_files(chat_id)
        metadata = {"error": True}
        if changed_files:
            metadata["changed_files"] = changed_files
        db.add_message(chat_id, "assistant", f"Error: {exc}", metadata)
        chat = db.get_chat(chat_id) or {}
        db.add_log(chat.get("workspace_id"), chat_id, "error", "agent_run_error", {"error": str(exc)})
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        pop_active_run_changed_files(chat_id)
        if RUNNING_CHAT_TASKS.get(chat_id) is task:
            RUNNING_CHAT_TASKS.pop(chat_id, None)


def remember_run_activity(activity: dict[str, Any], event: dict[str, Any]) -> None:
    """Keep a small last-known state for an interrupted run. Never store stream fragments."""
    kind = event.get("type")
    if kind == "round_start":
        activity.update(round=event["round"], status="Preparing request")
        activity.pop("usage", None)
        activity.pop("context_snapshot", None)
    elif kind == "context_snapshot":
        activity["context_snapshot"] = event
    elif kind == "usage":
        activity["usage"] = event
    elif kind == "rollover_start":
        activity["status"] = "Compacting context"
        activity["context_snapshot"] = {**event, "estimated_prompt_tokens": event["estimated_tokens_before"]}
        activity.pop("usage", None)
    elif kind == "context" and event.get("rollover"):
        activity["context_snapshot"] = {**event, "estimated_prompt_tokens": event["estimated_tokens_after"]}
        activity.setdefault("rollovers", []).append({key: event[key] for key in (
            "rollover_count", "estimated_tokens_before", "estimated_tokens_after", "reason",
            "context_limit", "threshold_tokens",
        ) if key in event})
    elif kind == "prompt_progress":
        activity["status"] = "Reading prompt"
        if "context_snapshot" in activity and event.get("total"):
            activity["context_snapshot"] = {**activity["context_snapshot"], "prompt_tokens": event["total"]}
    elif kind == "model_phase":
        labels = {"waiting": "Waiting for model", "reasoning": "Thinking", "answer": "Generating response",
                  "tool_call": f"Preparing {event.get('tool') or 'tool call'}"}
        if event.get("phase") in labels:
            activity["status"] = labels[event["phase"]]
    elif kind in {"tool", "tool_end", "status", "execution_approval", "run_budget"} and event.get("text"):
        activity["status"] = event["text"]


@app.post("/api/chats/{chat_id}/send-stream")
async def chat_send_stream(chat_id: str, payload: SendPayload) -> StreamingResponse:
    if chat_id in RUNNING_CHAT_TASKS and not RUNNING_CHAT_TASKS[chat_id].done():
        raise HTTPException(status_code=409, detail="This chat is already generating.")

    queue: asyncio.Queue[tuple[dict[str, Any], asyncio.Event | None]] = asyncio.Queue(maxsize=128)
    activity: dict[str, Any] = {}

    async def progress(event: dict[str, Any]) -> None:
        remember_run_activity(activity, event)
        # Some tools perform synchronous work on this event loop. Send their
        # start event over HTTP before dispatch so long tools are visible.
        delivered = asyncio.Event() if event.get("type") == "tool" else None
        await queue.put((event, delivered))
        if delivered is not None:
            await delivered.wait()

    task = asyncio.create_task(
        run_chat_agent(chat_id, payload, db.workspace_settings_for_chat(chat_id), progress)
    )
    RUNNING_CHAT_TASKS[chat_id] = task

    async def stream_events():
        try:
            while True:
                if task.done() and queue.empty():
                    break
                try:
                    event, delivered = await asyncio.wait_for(queue.get(), timeout=0.25)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                    if delivered is not None:
                        delivered.set()
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
            try:
                result = await task
                result["pending_actions"] = pending_actions_with_previews(chat_id)
                yield f"data: {json.dumps({'type': 'final', 'result': result}, ensure_ascii=False)}\n\n"
            except asyncio.CancelledError:
                changed_files = pop_active_run_changed_files(chat_id)
                metadata: dict[str, Any] = {"stopped": True, "activity": activity}
                if changed_files:
                    metadata["changed_files"] = changed_files
                db.add_message(chat_id, "assistant", "Stopped.", metadata)
                chat = db.get_chat(chat_id) or {}
                db.add_log(chat.get("workspace_id"), chat_id, "warning", "agent_run_cancelled", {"reason": "cancelled"})
                result = {"assistant": "Stopped.", "tool_log": [], "changed_files": changed_files, "pending_actions": pending_actions_with_previews(chat_id)}
                yield f"data: {json.dumps({'type': 'final', 'result': result}, ensure_ascii=False)}\n\n"
            except Exception as exc:
                changed_files = pop_active_run_changed_files(chat_id)
                metadata = {"error": True, "activity": activity}
                if changed_files:
                    metadata["changed_files"] = changed_files
                db.add_message(chat_id, "assistant", f"Error: {exc}", metadata)
                chat = db.get_chat(chat_id) or {}
                db.add_log(chat.get("workspace_id"), chat_id, "error", "agent_run_error", {"error": str(exc)})
                yield f"data: {json.dumps({'type': 'error', 'error': str(exc)}, ensure_ascii=False)}\n\n"
        finally:
            pop_active_run_changed_files(chat_id)
            if RUNNING_CHAT_TASKS.get(chat_id) is task:
                RUNNING_CHAT_TASKS.pop(chat_id, None)
            if not task.done():
                task.cancel()

    return StreamingResponse(stream_events(), media_type="text/event-stream")


@app.post("/api/chats/{chat_id}/stop")
async def chat_stop(chat_id: str) -> dict[str, Any]:
    task = RUNNING_CHAT_TASKS.get(chat_id)
    if not task or task.done():
        return {"ok": True, "stopped": False}
    task.cancel()
    return {"ok": True, "stopped": True}


@app.post("/api/chats/{chat_id}/compact-context")
def compact_chat_context(chat_id: str) -> dict[str, Any]:
    if not db.get_chat(chat_id):
        raise HTTPException(status_code=404, detail="Chat not found.")
    request_context_rollover(chat_id)
    task = RUNNING_CHAT_TASKS.get(chat_id)
    return {
        "ok": True,
        "queued": True,
        "active_generation": bool(task and not task.done()),
        "message": "Context rollover queued for the next model round.",
    }


@app.get("/api/chats/{chat_id}/pending")
def chat_pending(chat_id: str) -> list[dict[str, Any]]:
    return pending_actions_with_previews(chat_id)


@app.post("/api/actions/{action_id}/approve")
def approve_action(action_id: str) -> dict[str, Any]:
    action = db.get_pending_action(action_id)
    if not action or action["status"] != "pending":
        raise HTTPException(status_code=404, detail="Pending action not found.")
    try:
        settings = db.workspace_settings_for_chat(action["chat_id"])
        result = execute_mutation(settings, action["action_type"], action["payload"], chat_id=action["chat_id"], action_id=action_id)
        rebuild_workspace_index(WorkspaceSandbox(settings.workspace_root))
        db.resolve_pending_action(action_id, "approved")
        db.add_log(action.get("workspace_id"), action["chat_id"], "info", "action_approved", {"action_type": action["action_type"], "result": result})
        db.add_message(
            action["chat_id"],
            "assistant",
            f"Approved action completed: {json.dumps(result)}",
            {"action_result": result, "changed_files": changed_files_from_results([result])},
        )
        return {"ok": True, "result": result}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/actions/{action_id}/reject")
def reject_action(action_id: str) -> dict[str, Any]:
    action = db.get_pending_action(action_id)
    if not action or action["status"] != "pending":
        raise HTTPException(status_code=404, detail="Pending action not found.")
    db.resolve_pending_action(action_id, "rejected")
    db.add_log(action.get("workspace_id"), action["chat_id"], "info", "action_rejected", {"action_type": action["action_type"]})
    db.add_message(action["chat_id"], "assistant", f"Rejected pending action: {action['action_type']}")
    return {"ok": True}


@app.post("/api/actions/{action_id}/cancel")
def cancel_action(action_id: str) -> dict[str, Any]:
    action = db.get_pending_action(action_id)
    if not action or action["status"] != "pending":
        raise HTTPException(status_code=404, detail="Pending action not found.")
    db.resolve_pending_action(action_id, "rejected")
    db.add_log(action.get("workspace_id"), action["chat_id"], "info", "action_cancelled", {"action_type": action["action_type"]})
    return {"ok": True}


@app.get("/api/backups")
def backups() -> dict[str, Any]:
    return {"items": db.list_backups()}


@app.post("/api/backups/{backup_id}/restore")
def backup_restore(backup_id: str) -> dict[str, Any]:
    try:
        result = restore_backup(db.workspace_settings(), backup_id)
        rebuild_workspace_index(WorkspaceSandbox(db.workspace_settings().workspace_root))
        db.add_log(db.active_workspace()["id"], None, "info", "backup_restored", result)
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/logs")
def logs(limit: int = 200) -> dict[str, Any]:
    return {"items": db.list_logs(workspace_id=db.active_workspace()["id"], limit=limit)}


def require_active_browser_chat(chat_id: str) -> dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    if chat["workspace_id"] != db.active_workspace()["id"]:
        raise HTTPException(status_code=409, detail="The chat does not belong to the active workspace.")
    return chat


@app.get("/api/browser/chats/{chat_id}")
def browser_state(chat_id: str) -> dict[str, Any]:
    require_active_browser_chat(chat_id)
    return browser_manager.state(chat_id, db.workspace_settings_for_chat(chat_id))


@app.post("/api/browser/chats/{chat_id}/keep-open")
async def browser_keep_open(chat_id: str, payload: BrowserKeepOpenPayload) -> dict[str, Any]:
    require_active_browser_chat(chat_id)
    return await browser_manager.set_keep_open(chat_id, payload.keep_open)


@app.post("/api/browser/chats/{chat_id}/control")
async def browser_control(chat_id: str, payload: BrowserControlPayload) -> dict[str, Any]:
    require_active_browser_chat(chat_id)
    settings = db.workspace_settings_for_chat(chat_id)
    try:
        task = RUNNING_CHAT_TASKS.get(chat_id)
        if task and not task.done():
            raise HTTPException(status_code=409, detail="Stop the active run before navigating its browser manually.")
        session = browser_manager.sessions.get(chat_id)
        if session and session.manual_control:
            action = "refresh" if payload.action == "observe" else payload.action
            return await browser_manager.manual_action(chat_id, settings, action, payload.model_dump())
        if payload.action == "open":
            if not payload.url:
                raise HTTPException(status_code=400, detail="A URL is required.")
            return await browser_manager.open(chat_id, settings, payload.url)
        if payload.action == "observe":
            return await browser_manager.observe(chat_id, settings, full_page=payload.full_page)
        if payload.action in {"back", "forward", "reload"}:
            return await browser_manager.navigate(chat_id, settings, payload.action)
        if payload.action in {"switch_tab", "close_tab"}:
            action = "switch" if payload.action == "switch_tab" else "close"
            return await browser_manager.tabs(chat_id, settings, action, payload.tab_id or "")
        raise HTTPException(status_code=400, detail="Unsupported browser control action.")
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/browser/chats/{chat_id}/manual")
async def browser_manual(chat_id: str, payload: ManualBrowserPayload, request: Request,
                         x_local_agent_control: str = Header(default="")) -> dict[str, Any]:
    require_local_app_control(request, x_local_agent_control)
    require_active_browser_chat(chat_id)
    task = RUNNING_CHAT_TASKS.get(chat_id)
    if task and not task.done():
        raise HTTPException(status_code=409, detail="Stop the active run before taking browser control.")
    try:
        return await browser_manager.manual_action(chat_id, db.workspace_settings_for_chat(chat_id), payload.action, payload.model_dump())
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/browser/chats/{chat_id}/close")
async def browser_close(chat_id: str) -> dict[str, Any]:
    require_active_browser_chat(chat_id)
    return {"ok": True, "closed": await browser_manager.close(chat_id)}


@app.get("/api/browser/bookmarks")
def browser_bookmarks() -> dict[str, Any]:
    return {"items": db.list_browser_bookmarks()}


@app.post("/api/browser/bookmarks")
def browser_bookmark_create(payload: BrowserBookmarkPayload) -> dict[str, Any]:
    url = payload.url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="Bookmarks must use an HTTP or HTTPS URL.")
    return {"ok": True, "item": db.create_browser_bookmark(payload.name, url), "items": db.list_browser_bookmarks()}


@app.delete("/api/browser/bookmarks/{bookmark_id}")
def browser_bookmark_delete(bookmark_id: str) -> dict[str, Any]:
    if not db.delete_browser_bookmark(bookmark_id):
        raise HTTPException(status_code=404, detail="Bookmark not found.")
    return {"ok": True, "items": db.list_browser_bookmarks()}


def require_active_image_chat(chat_id: str) -> dict[str, Any]:
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    if chat["workspace_id"] != db.active_workspace()["id"]:
        raise HTTPException(status_code=409, detail="The chat does not belong to the active workspace.")
    return chat


@app.get("/api/image-sessions/chats/{chat_id}")
def image_session_list(chat_id: str) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    items = image_sessions.list_sessions(chat_id)
    return {"ok": True, "items": items, "active": next((item for item in items if item["active"]), None)}


@app.post("/api/image-sessions/chats/{chat_id}")
def image_session_create(chat_id: str, payload: ImageSessionPayload) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return image_sessions.prepare_image_folder(db.workspace_settings_for_chat(chat_id), chat_id, payload.model_dump(exclude_none=True))
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/image-sessions/{session_id}/activate")
def image_session_activate(session_id: str, chat_id: str = Query(...)) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return {"ok": True, "session": image_sessions.activate_session(session_id, chat_id)}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/image-sessions/{session_id}")
def image_session_detail(
    session_id: str,
    chat_id: str = Query(...),
    status: str = "",
    page: int = 1,
    page_size: int = 60,
) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return image_sessions.session_detail(session_id, chat_id, status, page, page_size)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/image-sessions/{session_id}/rescan")
def image_session_rescan(session_id: str, chat_id: str = Query(...)) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return image_sessions.rescan_session(session_id, chat_id)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/image-sessions/{session_id}/items/{item_id}/thumbnail")
def image_session_thumbnail(session_id: str, item_id: str, chat_id: str = Query(...)) -> FileResponse:
    require_active_image_chat(chat_id)
    try:
        image_sessions._session_for_chat(session_id, chat_id)
        return FileResponse(image_sessions.ensure_thumbnail(session_id, item_id), media_type="image/jpeg")
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/image-sessions/{session_id}/contact-sheets/{page}")
def image_session_contact_sheet(session_id: str, page: int, chat_id: str = Query(...)) -> FileResponse:
    require_active_image_chat(chat_id)
    try:
        result = image_sessions.contact_sheet(session_id, page, chat_id)
        sandbox = WorkspaceSandbox(db.workspace_settings_for_chat(chat_id).workspace_root)
        return FileResponse(sandbox.resolve(result["artifact_path"], must_exist=True), media_type="image/jpeg")
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.put("/api/image-sessions/{session_id}/items/{item_id}/sidecar")
def image_session_sidecar_save(
    session_id: str,
    item_id: str,
    payload: ImageSidecarPayload,
    chat_id: str = Query(...),
) -> dict[str, Any]:
    chat = require_active_image_chat(chat_id)
    content = payload.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="Caption sidecar cannot be empty.")
    try:
        item, output_path = image_sessions.expected_sidecar_path(session_id, item_id, chat_id)
        settings = db.workspace_settings_for_chat(chat_id)
        result = execute_mutation(settings, "write_file", {"path": output_path, "content": content + "\n"}, chat_id=chat_id)
        image_sessions.rescan_session(session_id, chat_id)
        db.add_log(chat["workspace_id"], chat_id, "info", "image_sidecar_edited", {"session_id": session_id, "image_path": item["path"], "output_path": output_path})
        return {"ok": True, "result": result, "item": image_sessions.session_detail(session_id, chat_id, page_size=200)}
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/image-sessions/{session_id}/items/{item_id}/status")
def image_session_item_status(
    session_id: str,
    item_id: str,
    payload: ImageItemStatusPayload,
    chat_id: str = Query(...),
) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return image_sessions.update_manual_status(session_id, item_id, payload.status, payload.summary, chat_id)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/image-sessions/{session_id}")
def image_session_delete(session_id: str, chat_id: str = Query(...)) -> dict[str, Any]:
    require_active_image_chat(chat_id)
    try:
        return image_sessions.delete_session(session_id, chat_id)
    except WorkspaceError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/context/suggest")
def suggest_context(q: str = Query(...), max_results: int = 6) -> dict[str, Any]:
    settings = db.workspace_settings()
    sandbox = WorkspaceSandbox(settings.workspace_root)
    return {"results": search_workspace(sandbox, q, max_results=max_results, max_file_bytes=settings.max_file_bytes)}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
