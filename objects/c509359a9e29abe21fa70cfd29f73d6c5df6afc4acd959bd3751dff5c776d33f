"""Coordinate LM Studio unloading around entire runs, never individual tool rounds."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from . import db
from .config import AppSettings
from .lmstudio_client import ModelClient
from .security import redact_tool_error


class ModelLifecycle:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.active: dict[object, AppSettings] = {}
        self.pending: dict[tuple[str, str], tuple[AppSettings, str]] = {}

    @staticmethod
    def server(settings: AppSettings) -> str:
        return settings.server_base_url.rstrip("/")

    def busy(self, settings: AppSettings) -> bool:
        return any(self.server(item) == self.server(settings) for item in self.active.values())

    @asynccontextmanager
    async def run(self, settings: AppSettings, chat_id: str, progress=None):
        if settings.model_provider != "lmstudio":
            yield progress
            return
        snapshot = settings.model_copy(deep=True)

        async def report(event):
            if not snapshot.model and event.get("type") == "usage" and event.get("model"):
                snapshot.model = str(event["model"])
            if progress:
                await progress(event)

        token = object()
        async with self.lock:
            self.active[token] = snapshot
        try:
            yield report
        finally:
            async with self.lock:
                self.active.pop(token, None)
                if snapshot.auto_eject_model_after_run:
                    self.pending[(self.server(snapshot), snapshot.model)] = (snapshot, chat_id)
                # A second chat may still be using this server. Its finalizer will
                # drain the deferred ejections once the server is idle in this app.
                for key, (target, origin_chat) in list(self.pending.items()):
                    if self.busy(target):
                        continue
                    self.pending.pop(key)
                    try:
                        if progress:
                            await progress({"type": "status", "text": "Ejecting LM Studio model"})
                        result = await ModelClient(target).eject_model(target.model)
                        text = "LM Studio model ejected." if result["unloaded_instance_ids"] else "LM Studio model already unloaded."
                        level, event = "info", "model_auto_ejected"
                    except Exception as exc:
                        text = f"Auto-eject failed: {redact_tool_error(exc, target)}"
                        result = {"ok": False, "error": text}
                        level, event = "warning", "model_auto_eject_failed"
                    chat = db.get_chat(origin_chat) or {}
                    db.add_log(chat.get("workspace_id"), origin_chat, level, event, result)
                    if progress:
                        await progress({"type": "model_lifecycle", "text": text, "ok": result["ok"]})

    async def eject(self, settings: AppSettings):
        async with self.lock:
            if self.busy(settings):
                raise ValueError("Stop active LM Studio runs before ejecting a model.")
            return await ModelClient(settings).eject_model(settings.model)

    async def activate(self, settings: AppSettings, model: str):
        async with self.lock:
            if self.busy(settings):
                raise ValueError("Stop active LM Studio runs before switching models.")
            return await ModelClient(settings).activate_model(model, unload_others=settings.unload_other_models_before_load)


model_lifecycle = ModelLifecycle()
