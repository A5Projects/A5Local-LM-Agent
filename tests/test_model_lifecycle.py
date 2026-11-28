import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException
from starlette.requests import Request

from app import main
from app.config import AppSettings
from app.lmstudio_client import ModelClient
from app.model_lifecycle import ModelLifecycle


REAL_CLIENT = httpx.AsyncClient


class EjectClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = AppSettings(model="chosen", lmstudio_api_key="private-token")
        self.requests = []
        self.models = [
            {"type": "llm", "key": "chosen", "loaded_instances": [{"id": "chosen:1"}]},
            {"type": "llm", "key": "other", "loaded_instances": [{"id": "other:1"}]},
            {"type": "embedding", "key": "embed", "loaded_instances": [{"id": "embed:1"}]},
        ]

    def transport(self, error=False):
        def respond(request):
            self.requests.append(request)
            payload = {"models": self.models} if request.method == "GET" else ({"error": "native failure"} if error else {"ok": True})
            return httpx.Response(200, json=payload)
        transport = httpx.MockTransport(respond)
        return patch("app.lmstudio_client.httpx.AsyncClient", side_effect=lambda **kw: REAL_CLIENT(transport=transport, **kw))

    async def test_only_selected_model_is_ejected_with_auth_and_no_loading(self):
        with self.transport():
            result = await ModelClient(self.settings).eject_model("chosen")
        self.assertEqual(result["unloaded_instance_ids"], ["chosen:1"])
        self.assertEqual([r.url.path for r in self.requests], ["/api/v1/models", "/api/v1/models/unload"])
        self.assertEqual(json.loads(self.requests[-1].content), {"instance_id": "chosen:1"})
        for request in self.requests:
            self.assertEqual(request.headers["Authorization"], "Bearer private-token")

    async def test_instance_id_unloaded_selection_and_default(self):
        with self.transport():
            self.assertEqual((await ModelClient(self.settings).eject_model("chosen:1"))["unloaded_instance_ids"], ["chosen:1"])
            self.assertEqual((await ModelClient(self.settings).eject_model("not-loaded"))["unloaded_instance_ids"], [])
            with self.assertRaisesRegex(RuntimeError, "Multiple"):
                await ModelClient(self.settings).eject_model()
            self.models.pop(1)
            self.assertEqual((await ModelClient(self.settings).eject_model())["unloaded_instance_ids"], ["chosen:1"])
            self.models.pop(0)
            self.assertEqual((await ModelClient(self.settings).eject_model())["unloaded_instance_ids"], [])

    async def test_generic_mode_never_contacts_lmstudio(self):
        self.settings.model_provider = "openai"
        with self.transport(), self.assertRaisesRegex(RuntimeError, "unavailable"):
            await ModelClient(self.settings).eject_model("chosen")
        self.assertEqual(self.requests, [])

    async def test_successful_http_with_server_error_is_not_success(self):
        with self.transport(error=True), self.assertRaisesRegex(RuntimeError, "native failure"):
            await ModelClient(self.settings).eject_model("chosen")


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.lifecycle = ModelLifecycle()
        self.settings = AppSettings(model="chosen", auto_eject_model_after_run=True, lmstudio_api_key="private-token")
        self.eject = AsyncMock(return_value={"ok": True, "unloaded_instance_ids": ["chosen:1"]})
        for p in [patch.object(ModelClient, "eject_model", self.eject),
                  patch("app.model_lifecycle.db.get_chat", return_value={"workspace_id": "ws"}),
                  patch("app.model_lifecycle.db.add_log")]:
            p.start()
            self.addCleanup(p.stop)

    async def test_eject_once_at_end_not_during_tools_and_snapshot_survives_switch(self):
        events = []
        async def progress(event):
            events.append(event)
        async with self.lifecycle.run(self.settings, "chat", progress) as report:
            await report({"type": "tool", "tool": "write_file"})
            await report({"type": "tool", "tool": "check_html_file"})
            self.settings.model_provider = "openai"
            self.settings.model = "unrelated"
            self.settings.auto_eject_model_after_run = False
            self.eject.assert_not_awaited()
        self.eject.assert_awaited_once_with("chosen")
        self.assertEqual(events[-1]["type"], "model_lifecycle")
        self.assertTrue(events[-1]["ok"])

    async def test_default_selection_tracks_used_model_from_usage(self):
        self.settings.model = ""
        async with self.lifecycle.run(self.settings, "chat") as report:
            await report({"type": "usage", "model": "actual-instance"})
        self.eject.assert_awaited_once_with("actual-instance")

    async def test_auto_off_and_generic_do_not_eject(self):
        for settings in [AppSettings(), AppSettings(model_provider="openai", auto_eject_model_after_run=True)]:
            async with self.lifecycle.run(settings, "chat"):
                pass
        self.eject.assert_not_awaited()

    async def test_manual_eject_and_switch_refused_while_active(self):
        async with self.lifecycle.run(self.settings, "chat"):
            with self.assertRaisesRegex(ValueError, "active"):
                await self.lifecycle.eject(self.settings)
            with self.assertRaisesRegex(ValueError, "active"):
                await self.lifecycle.activate(self.settings, "other")
            self.eject.assert_not_awaited()

    async def test_overlapping_runs_defer_until_last_finishes(self):
        first = self.lifecycle.run(self.settings, "first")
        second = self.lifecycle.run(self.settings.model_copy(update={"auto_eject_model_after_run": False}), "second")
        await first.__aenter__()
        await second.__aenter__()
        await first.__aexit__(None, None, None)
        self.eject.assert_not_awaited()
        await second.__aexit__(None, None, None)
        self.eject.assert_awaited_once_with("chosen")
        self.assertFalse(self.lifecycle.pending)

    async def test_cancel_and_errors_release_once_and_preserve_original_error(self):
        for error in [RuntimeError("run failed"), asyncio.CancelledError()]:
            self.eject.reset_mock()
            with self.assertRaises(type(error)):
                async with self.lifecycle.run(self.settings, "chat"):
                    raise error
            self.eject.assert_awaited_once_with("chosen")
            self.assertFalse(self.lifecycle.active)

    async def test_unload_failure_is_warning_not_failed_answer_and_redacts_credentials(self):
        self.eject.side_effect = RuntimeError("failed with private-token")
        events = []
        async def progress(event):
            events.append(event)
        async with self.lifecycle.run(self.settings, "chat", progress):
            pass
        self.assertFalse(events[-1]["ok"])
        self.assertNotIn("private-token", events[-1]["text"])

    async def test_http_run_paths_both_use_lifecycle(self):
        async def agent(*args, **kwargs):
            self.eject.assert_not_awaited()
            self.assertEqual(kwargs["stream_model"], streaming)
            await kwargs["progress"]({"type": "tool", "text": "test"})
            return {"assistant": "Done", "tool_log": []}
        with patch.object(main, "model_lifecycle", self.lifecycle), patch.object(main, "run_agent", side_effect=agent), \
                patch.object(main.db, "workspace_settings_for_chat", return_value=self.settings), \
                patch.object(main, "pending_actions_with_previews", return_value=[]):
            for streaming in [False, True]:
                self.eject.reset_mock()
                if streaming:
                    response = await main.chat_send_stream("chat", main.SendPayload(message="hi"))
                    body = "".join([chunk async for chunk in response.body_iterator])
                    self.assertIn('"type": "model_lifecycle"', body)
                    self.assertIn('"type": "final"', body)
                else:
                    self.assertEqual((await main.chat_send("chat", main.SendPayload(message="hi")))["assistant"], "Done")
                self.eject.assert_awaited_once_with("chosen")
                self.assertNotIn("chat", main.RUNNING_CHAT_TASKS)

    async def test_endpoint_local_and_provider_guards(self):
        request = Request({"type": "http", "client": ("127.0.0.1", 123), "headers": []})
        with self.assertRaises(HTTPException) as error:
            await main.eject_model(request, "")
        self.assertEqual(error.exception.status_code, 403)
        with patch.object(main, "load_settings", return_value=AppSettings(model_provider="openai")):
            with self.assertRaises(HTTPException) as error:
                await main.eject_model(request, "1")
            self.assertEqual(error.exception.status_code, 409)
        self.eject.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
