"""Local UI-only library management; the model receives no installation tools."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from . import db, skills, skill_imports
from .config import load_settings


class SourceInput(BaseModel):
    path: str = ""
    approved: bool = False


class SkillInput(BaseModel):
    id: str = ""
    arguments: str = Field(default="", max_length=32000)
    enabled: bool = True
    approved: bool | None = None


class InstallInput(BaseModel):
    token: str
    keys: list[str]
    scope: str = "user"
    replace: bool = False
    approve: bool = True


def local_control(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in {"127.0.0.1", "::1", "localhost"} or request.headers.get("x-local-app-control") != "1":
        raise HTTPException(403, "Skill management requires the local app UI.")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "Cross-origin skill management is not allowed.")


def router(running_tasks: dict) -> APIRouter:
    routes = APIRouter(dependencies=[Depends(local_control)])

    def settings_for(chat_id: str | None):
        if chat_id and not db.get_chat(chat_id):
            raise HTTPException(404, "Chat not found.")
        return db.workspace_settings_for_chat(chat_id) if chat_id else load_settings()

    def registry(chat_id: str | None = None):
        return skills.SkillRegistry(settings_for(chat_id).workspace_root)

    def idle(chat_id: str):
        settings_for(chat_id)
        task = running_tasks.get(chat_id)
        if task and not task.done():
            raise HTTPException(409, "Stop or finish this run before changing its active skills.")

    def wrap(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ValueError, OSError, KeyError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @routes.get("/api/skills")
    def list_skills(chat_id: str | None = None):
        return registry(chat_id).public()

    @routes.post("/api/skills/sources")
    def add_source(payload: SourceInput):
        if not payload.path or not Path(payload.path).expanduser().is_dir():
            raise HTTPException(400, "Select an existing skill library directory.")
        wrap(skills.save_source, payload.path, payload.approved, True)
        return {"ok": True}

    @routes.patch("/api/skills/sources/{source_id}")
    def approve_source(source_id: str, payload: SourceInput, chat_id: str | None = None):
        source = next((s for s in registry(chat_id).sources if s["id"] == source_id), None)
        if not source:
            raise HTTPException(404, "Source not found.")
        wrap(skills.save_source, source["path"], payload.approved, bool(source["custom"]))
        db.add_log(None, None, "info", "skill_source_approval", {"path": source["path"], "approved": payload.approved})
        return {"ok": True}

    @routes.delete("/api/skills/sources/{source_id}")
    def delete_source(source_id: str):
        skills.ensure_tables()
        with db.connect() as conn:
            conn.execute("delete from skill_sources where id=? and custom=1", (source_id,))
        return {"ok": True}

    @routes.post("/api/skills/imports/preview")
    async def preview_import(chat_id: str | None = Form(None), local_path: str = Form(""), url: str = Form(""), archive: UploadFile | None = File(None)):
        workspace = settings_for(chat_id).workspace_root
        if sum(bool(v) for v in (local_path, url, archive)) != 1:
            raise HTTPException(400, "Choose exactly one import source.")
        contents = None
        if archive:
            contents = await archive.read(skill_imports.MAX_DOWNLOAD + 1)
            if len(contents) > skill_imports.MAX_DOWNLOAD:
                raise HTTPException(413, "Skill archive exceeds 100 MiB.")
        try:
            return await asyncio.to_thread(skill_imports.preview, workspace, local_path=local_path, url=url, archive=contents)
        except Exception as exc:
            raise HTTPException(400, str(exc)) from exc

    @routes.post("/api/skills/imports/install")
    async def install_import(payload: InstallInput, chat_id: str | None = None):
        workspace = settings_for(chat_id).workspace_root
        return await asyncio.to_thread(wrap, skill_imports.install, workspace, **payload.model_dump())

    @routes.delete("/api/skills/imports/{token}")
    def discard_import(token: str, chat_id: str | None = None):
        stage, _ = wrap(skill_imports.load_preview, token, settings_for(chat_id).workspace_root)
        wrap(skill_imports.remove_owned, stage, skill_imports.cache_root())
        return {"ok": True}

    @routes.get("/api/skills/{skill_id}")
    def skill_detail(skill_id: str, chat_id: str | None = None):
        item = registry(chat_id).items.get(skill_id)
        if not item:
            raise HTTPException(404, "Skill not found.")
        return item

    @routes.patch("/api/skills/{skill_id}")
    def skill_preference(skill_id: str, payload: SkillInput, chat_id: str | None = None):
        if skill_id not in registry(chat_id).items:
            raise HTTPException(404, "Skill not found.")
        wrap(skills.preference, skill_id, payload.enabled, payload.approved)
        return {"ok": True}

    @routes.delete("/api/skills/{skill_id}")
    def uninstall_skill(skill_id: str, confirmed: bool = False, chat_id: str | None = None):
        if not confirmed:
            raise HTTPException(400, "Uninstall requires confirmation.")
        return wrap(skill_imports.uninstall, registry(chat_id), skill_id)

    @routes.get("/api/chats/{chat_id}/skills")
    def chat_skills(chat_id: str):
        catalog = registry(chat_id)
        result = []
        for item in skills.active_skills(chat_id):
            public = {k: v for k, v in item.items() if k != "instructions"}
            try:
                catalog.get(item["id"])
            except ValueError as exc:
                public["error"] = str(exc)
            result.append(public)
        return {"items": result}

    @routes.post("/api/chats/{chat_id}/skills")
    def activate_skill(chat_id: str, payload: SkillInput):
        idle(chat_id)
        wrap(skills.activate, registry(chat_id), chat_id, payload.id, payload.arguments, "manual")
        return chat_skills(chat_id)

    @routes.delete("/api/chats/{chat_id}/skills/{skill_id}")
    def remove_skill(chat_id: str, skill_id: str):
        idle(chat_id)
        wrap(skills.remove, chat_id, skill_id)
        return chat_skills(chat_id)

    return routes
