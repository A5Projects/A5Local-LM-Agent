from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app import config, main
from app.agent_loop import build_system_prompt, semantic_continuation_memo
from app.config import AppSettings
from app.lmstudio_client import DEFAULT_CONTEXT_TOKENS, LMStudioContextError, ModelClient
from app.tools.workspace_tools import WorkspaceToolkit


REAL_CLIENT = httpx.AsyncClient
MODELS = {"data": [{"id": "strata-test", "status": {"value": "loaded"}, "meta": {"n_ctx": 131072}}]}


def completion(content="OK"):
    return {"model": "strata-test", "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35}}


def event_stream(chunks):
    return httpx.Response(
        200, headers={"content-type": "text/event-stream"},
        text="".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n",
    )


class ProviderClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = AppSettings(model_provider="openai", lmstudio_api_key="private-lm-token",
                                    model="lm-model", model_context_tokens=262144)
        self.requests = []

    def transport(self, handler):
        def record(request):
            self.requests.append(request)
            return handler(request)
        transport = httpx.MockTransport(record)
        return patch("app.lmstudio_client.httpx.AsyncClient", side_effect=lambda **kwargs: REAL_CLIENT(transport=transport, **kwargs))

    async def test_generic_rounds_keep_tools_vision_and_only_fetch_metadata_once(self):
        tool_call = {"id": "call-1", "type": "function", "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'}}
        tool_result = completion(None)
        tool_result["choices"][0].update(message={"role": "assistant", "content": None, "reasoning_content": "Inspect first.", "tool_calls": [tool_call]}, finish_reason="tool_calls")
        replies = [tool_result, completion("Read successfully.")]
        def handler(request):
            return httpx.Response(200, json=MODELS if request.method == "GET" else replies.pop(0))
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,fixture"}}
        messages = [{"role": "user", "content": [{"type": "text", "text": "Inspect"}, image]}]
        tools = [{"type": "function", "function": {"name": "read_file", "parameters": {"type": "object"}}}]
        client = ModelClient(self.settings)
        with self.transport(handler):
            first = await client.chat_completion(messages, tools=tools, stream=False, max_completion_tokens=2048)
            messages += [first["choices"][0]["message"], {"role": "tool", "tool_call_id": "call-1", "content": "read OK"}]
            await client.chat_completion(messages, tools=tools, stream=False)
        self.assertEqual(sum(r.method == "GET" for r in self.requests), 1)
        for request in self.requests:
            self.assertEqual(request.url.host, "127.0.0.1")
            self.assertEqual(request.url.port, 8080)
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("/api/", request.url.path)
        payload = json.loads(self.requests[1].content)
        self.assertNotIn("model", payload)
        self.assertNotIn("temperature", payload)
        self.assertNotIn("stop", payload)
        self.assertNotIn("reasoning_effort", payload)
        self.assertEqual(payload["tools"], tools)
        self.assertEqual(payload["max_tokens"], 2048)
        self.assertEqual(payload["messages"][0]["content"][1], image)
        self.assertEqual(first["choices"][0]["message"]["tool_calls"], [tool_call])
        self.assertEqual(client.last_context_stats["context_limit"], 131072)
        self.assertEqual(client.last_context_stats["actual_prompt_tokens"], 30)
        self.assertEqual(client.last_context_stats["provider"], "openai")

    async def test_non_streaming_empty_content_and_control_examples_are_not_rewritten(self):
        for reasoning, content in [
            ('Markers: `<|im_start|>`, `', None),
            ('Example: `<think>...', ""),
            ('Code: // <|im_start|>...', ""),
            ('Literal example only.', "const marker = '<|im_end|>';\nFINISHED"),
        ]:
            with self.subTest(reasoning=reasoning):
                expected = completion(content)
                expected["choices"][0]["message"]["reasoning_content"] = reasoning
                with self.transport(lambda r: httpx.Response(200, json=MODELS if r.method == "GET" else expected)):
                    actual = await ModelClient(self.settings).chat_completion([], stream=False)
                self.assertEqual(actual, expected)

    async def test_explicit_id_token_and_context_are_independent_and_snapshotted(self):
        self.settings.openai_model = "custom"
        self.settings.openai_api_key = "generic-token"
        self.settings.openai_context_tokens = 64000
        client = ModelClient(self.settings)
        self.settings.model_provider = "lmstudio"
        with self.transport(lambda r: httpx.Response(200, json=MODELS if r.method == "GET" else completion())):
            await client.chat_completion([{"role": "user", "content": "hello"}], stream=False)
        request = self.requests[-1]
        self.assertEqual(request.headers["authorization"], "Bearer generic-token")
        self.assertEqual(json.loads(request.content)["model"], "custom")
        self.assertEqual(client.last_context_stats["context_limit"], 64000)
        self.assertEqual(client.last_context_stats["source"], "settings override")

    async def test_metadata_unavailable_is_not_a_chat_failure(self):
        for status in (404, 405, 501):
            with self.subTest(status=status):
                client = ModelClient(self.settings)
                with self.transport(lambda r: httpx.Response(status, text="unsupported") if r.method == "GET" else httpx.Response(200, json=completion())):
                    result = await client.chat_completion([{"role": "user", "content": "hi"}], stream=False)
                self.assertEqual(result["choices"][0]["message"]["content"], "OK")
                self.assertEqual(client.last_context_stats["context_limit"], DEFAULT_CONTEXT_TOKENS)

    async def test_metadata_is_refreshed_for_each_run_and_not_each_round(self):
        count = 0
        def handler(request):
            nonlocal count
            count += 1
            return httpx.Response(200, json={"data": [{"id": "same-model", "meta": {"n_ctx": 64000 * count}}]})
        with self.transport(handler):
            first = ModelClient(self.settings)
            self.assertEqual((await first.context_capacity())["context_limit"], 64000)
            self.assertEqual((await first.context_capacity())["context_limit"], 64000)
            self.assertEqual((await ModelClient(self.settings).context_capacity())["context_limit"], 128000)
        self.assertEqual(count, 2)

    async def test_does_not_guess_context_from_multiple_or_unrelated_models(self):
        for model, metadata in [("other", MODELS), ("", {"data": [{"id": "a", "meta": {"n_ctx": 262144}}, {"id": "b"}]})]:
            self.settings.openai_model = model
            with self.transport(lambda r: httpx.Response(200, json=metadata)):
                capacity = await ModelClient(self.settings).context_capacity()
            self.assertEqual(capacity["context_limit"], DEFAULT_CONTEXT_TOKENS)

    async def test_native_operations_are_blocked_without_network_calls(self):
        client = ModelClient(self.settings)
        with self.transport(lambda r: self.fail(f"Unexpected network call: {r.url}")):
            for operation in [client.activate_model("x"), client.list_models(), client.mcp_web_search("hello")]:
                with self.assertRaisesRegex(RuntimeError, "unavailable"):
                    await operation
        self.assertEqual(self.requests, [])

    async def test_http_200_error_and_malformed_responses_are_reported(self):
        for result, pattern in [({"error": {"message": "No model loaded"}}, "No model loaded"), ({"choices": []}, "missing choices/message")]:
            client = ModelClient(self.settings)
            with self.transport(lambda r: httpx.Response(200, json=MODELS if r.method == "GET" else result)):
                with self.assertRaisesRegex(RuntimeError, pattern) as caught:
                    await client.chat_completion([], stream=False)
            self.assertIn("127.0.0.1:8080", str(caught.exception))
            self.assertNotIn("LM Studio", str(caught.exception))

    async def test_offline_error_identifies_server_and_retries(self):
        def handler(request):
            raise httpx.ConnectError("Connection refused", request=request)
        with self.transport(handler), patch("app.lmstudio_client.asyncio.sleep", new=AsyncMock()) as sleep:
            with self.assertRaisesRegex(RuntimeError, "127.0.0.1:8080.*Connection refused"):
                await ModelClient(self.settings).chat_completion([], stream=False)
        self.assertEqual(sleep.await_count, 3)

    async def test_context_rejection_is_distinct_from_transient_error(self):
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else httpx.Response(400, json={"error": "prompt exceeds context length"})):
            with self.assertRaises(LMStudioContextError):
                await ModelClient(self.settings).chat_completion([], stream=False)

    async def test_generic_transient_http_failure_retries(self):
        posts = 0
        def handler(request):
            nonlocal posts
            if request.method == "GET":
                return httpx.Response(200, json=MODELS)
            posts += 1
            return httpx.Response(503, json={"error": "busy"}) if posts == 1 else httpx.Response(200, json=completion())
        with self.transport(handler), patch("app.lmstudio_client.asyncio.sleep", new=AsyncMock()):
            await ModelClient(self.settings).chat_completion([], stream=False)
        self.assertEqual(posts, 2)

    async def test_streaming_collects_tool_fragments_reasoning_and_usage(self):
        chunks = [
            {"model": "strata-test", "choices": [{"delta": {"reasoning_content": "Inspect.", "tool_calls": [{"index": 0, "id": "call-1", "function": {"name": "read_file", "arguments": '{"path":'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": '"a.txt"}'}}]}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 8}},
        ]
        body = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})):
            result = await ModelClient(self.settings).chat_completion([], progress=AsyncMock())
        message = result["choices"][0]["message"]
        self.assertEqual(message["reasoning_content"], "Inspect.")
        self.assertEqual(json.loads(message["tool_calls"][0]["function"]["arguments"]), {"path": "a.txt"})
        self.assertEqual(result["usage"]["prompt_tokens"], 40)

    async def test_strata_prefill_and_provisional_phase_events(self):
        chunks = [
            {"prompt_progress": {"processed": 750, "cache": 500, "total": 1000, "time_ms": 100}},
            {"choices": [{"delta": {"reasoning": "Consider."}}]},
            {"choices": [{"delta": {"content": "Working."}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "1", "function": {"name": "read_file"}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "private argument"}}]},
                          "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 10}},
        ]
        observed = AsyncMock()
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else event_stream(chunks)):
            result = await ModelClient(self.settings).chat_completion([], progress=observed)
        self.assertIs(json.loads(self.requests[-1].content)["return_progress"], True)
        events = [call.args[0] for call in observed.await_args_list]
        self.assertEqual(events[0]["type"], "context_snapshot")
        self.assertEqual(events[0]["context_limit"], 131072)
        self.assertGreater(events[0]["estimated_prompt_tokens"], 0)
        self.assertEqual(events[0]["output_reserve"] + events[0]["prompt_budget"], 131072)
        self.assertEqual(events[0]["threshold_tokens"], int(events[0]["prompt_budget"] * 0.85))
        self.assertEqual(events[1], {"type": "model_phase", "phase": "waiting", "reset": True})
        self.assertIn({"type": "prompt_progress", "processed": 750, "cache": 500, "total": 1000}, events)
        self.assertEqual([e["phase"] for e in events if e["type"] == "model_phase"], ["waiting", "reasoning", "answer", "tool_call"])
        self.assertIn({"type": "model_phase", "phase": "tool_call", "tool": "read_file"}, events)
        self.assertNotIn("private argument", json.dumps(events))
        self.assertEqual(result["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"], "private argument")
        self.assertEqual(result["usage"]["prompt_tokens"], 1000)

    async def test_unsupported_stream_options_downgrade_once_per_run(self):
        posts = []
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json=MODELS)
            payload = json.loads(request.content)
            posts.append(payload)
            for field in ("return_progress", "stream_options"):
                if field in payload:
                    return httpx.Response(422, json={"error": f"Unknown field {field}"})
            return event_stream([{"choices": [{"delta": {"content": "OK"}, "finish_reason": "stop"}]}])

        with self.transport(handler):
            client = ModelClient(self.settings)
            for _ in range(2):
                result = await client.chat_completion([], progress=AsyncMock())
                self.assertEqual(result["choices"][0]["message"]["content"], "OK")
        self.assertEqual(len(posts), 4)
        self.assertTrue(all(p["stream"] for p in posts))
        self.assertEqual(len([p for p in posts if "return_progress" in p]), 1)
        self.assertNotIn("stream_options", posts[-1])

    async def test_generic_server_without_streaming_keeps_lifecycle_feedback(self):
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json={"data": [{"id": "generic"}]})
            payload = json.loads(request.content)
            self.assertNotIn("return_progress", payload)
            if payload.get("stream"):
                return httpx.Response(400, json={"error": "streaming is not supported"})
            return httpx.Response(200, json=completion())

        observed = AsyncMock()
        with self.transport(handler):
            client = ModelClient(self.settings)
            for _ in range(2):
                self.assertEqual(await client.chat_completion([], progress=observed), completion())
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 3)
        self.assertEqual([call.args[0]["type"] for call in observed.await_args_list],
                         ["context_snapshot", "model_phase"] * 2)

    async def test_interrupted_stream_resets_provisional_reasoning_on_transient_retry(self):
        responses = [event_stream([{"choices": [{"delta": {"reasoning_content": "old"}}]}]),
                     event_stream([{"choices": [{"delta": {"reasoning_content": "new", "content": "OK"}, "finish_reason": "stop"}]}])]
        observed = AsyncMock()
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else responses.pop(0)), patch(
            "app.lmstudio_client.asyncio.sleep", new=AsyncMock()
        ):
            result = await ModelClient(self.settings).chat_completion([], progress=observed)
        self.assertEqual(result["choices"][0]["message"]["reasoning_content"], "new")
        events = [call.args[0] for call in observed.await_args_list]
        self.assertEqual([e["text"] for e in events if e["type"] == "reasoning"], ["old", "new"])
        self.assertEqual(sum(e.get("reset", False) for e in events), 2)
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 2)

    async def test_streaming_error_is_not_swallowed_or_reissued_as_plain_chat(self):
        body = 'data: {"error":{"message":"No model loaded"}}\n\ndata: [DONE]\n\n'
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else httpx.Response(200, text=body)):
            with self.assertRaisesRegex(RuntimeError, "No model loaded"):
                await ModelClient(self.settings).chat_completion([], progress=AsyncMock())
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 1)

    async def test_streaming_preserves_literal_tags_in_both_server_fields(self):
        # Include single-character chunks and content before the first reasoning
        # delta: transport must not make irreversible early classification guesses.
        content = '```html\n<think>literal</think>\n```\nUse `<|channel|>final`.'
        reasoning = 'Inspect `</think>` without ending this field.'
        chunks = [{"choices": [{"delta": {"content": char}}]} for char in content]
        chunks.extend({"choices": [{"delta": {"reasoning_content": char}}]} for char in reasoning)
        chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
        observed = AsyncMock()
        with self.transport(lambda r: httpx.Response(200, json=MODELS) if r.method == "GET" else httpx.Response(200, text=body)), patch(
            "app.lmstudio_client.time"
        ) as clock:
            clock.monotonic.return_value = 1.0
            result = await ModelClient(self.settings).chat_completion([], progress=observed)
        message = result["choices"][0]["message"]
        self.assertEqual(message["content"], content)
        self.assertEqual(message["reasoning_content"], reasoning)
        live_parts = [call.args[0]["text"] for call in observed.await_args_list if call.args[0]["type"] == "reasoning"]
        self.assertEqual("".join(live_parts), reasoning)
        self.assertEqual(len(live_parts), 2)  # leading update plus final flush

    async def test_inline_streaming_and_nonstreaming_return_identical_text(self):
        content = '<think>Consider `</think>` as a string.</think>Use `<think>` literally.'
        chunks = [{"choices": [{"delta": {"content": char}}]} for char in content]
        chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
        def handler(request):
            if request.method == "GET":
                return httpx.Response(200, json=MODELS)
            if json.loads(request.content).get("stream"):
                return httpx.Response(200, text=body)
            return httpx.Response(200, json=completion(content))
        with self.transport(handler):
            client = ModelClient(self.settings)
            streaming = await client.chat_completion([], progress=AsyncMock())
            plain = await client.chat_completion([], stream=False)
        self.assertEqual(streaming["choices"][0]["message"]["content"], plain["choices"][0]["message"]["content"])

    async def test_continuation_summary_uses_generic_server_and_defaults(self):
        with self.transport(lambda r: httpx.Response(200, json=MODELS if r.method == "GET" else completion("Verified checkpoint"))):
            memo = await semantic_continuation_memo(ModelClient(self.settings), self.settings, [{"role": "user", "content": "continue"}], None)
        self.assertIn("Verified checkpoint", memo)
        self.assertTrue(all(r.url.port == 8080 for r in self.requests))
        self.assertNotIn("temperature", json.loads(self.requests[-1].content))


class ProviderSettingsTests(unittest.IsolatedAsyncioTestCase):
    async def test_profiles_persist_and_credentials_are_never_returned(self):
        with tempfile.TemporaryDirectory() as root, patch.object(config, "SETTINGS_PATH", Path(root) / "settings.json"):
            original = AppSettings(lmstudio_api_key="lm-secret", model="lm-model", recent_models=["lm-model"], model_context_tokens=262144, unload_other_models_before_load=True)
            config.save_settings(original)
            public = await main.save_settings(main.SettingsPayload(model_provider="openai", openai_base_url="http://127.0.0.1:8080/", openai_api_key="api-secret", openai_context_tokens=64000))
            self.assertEqual(public["openai_base_url"], "http://127.0.0.1:8080/v1")
            self.assertNotIn("api-secret", json.dumps(public))
            self.assertNotIn("lm-secret", json.dumps(public))
            self.assertTrue(public["has_openai_api_key"])
            await main.save_settings(main.SettingsPayload(model_provider="lmstudio"))
            saved = config.load_settings()
            self.assertEqual(saved.model, "lm-model")
            self.assertEqual(saved.lmstudio_api_key, "lm-secret")
            self.assertEqual(saved.openai_api_key, "api-secret")
            self.assertEqual(saved.model_context_tokens, 262144)
            self.assertEqual(saved.openai_context_tokens, 64000)
            self.assertTrue(saved.unload_other_models_before_load)
            await main.save_settings(main.SettingsPayload(clear_openai_api_key=True))
            self.assertEqual(config.load_settings().openai_api_key, "")
            self.assertEqual(config.load_settings().lmstudio_api_key, "lm-secret")

    async def test_invalid_profile_is_rejected_without_overwriting_settings(self):
        with tempfile.TemporaryDirectory() as root, patch.object(config, "SETTINGS_PATH", Path(root) / "settings.json"):
            config.save_settings(AppSettings(model="keep-me"))
            for payload in [main.SettingsPayload(model_provider="unknown"), main.SettingsPayload(openai_base_url="file:///tmp"), main.SettingsPayload(openai_request_timeout_seconds=0)]:
                with self.assertRaises(HTTPException):
                    await main.save_settings(payload)
            self.assertEqual(config.load_settings().model, "keep-me")

    async def test_model_activation_api_cannot_cross_into_lmstudio(self):
        with patch("app.main.load_settings", return_value=AppSettings(model_provider="openai")), patch.object(ModelClient, "activate_model", new=AsyncMock()) as activate:
            with self.assertRaises(HTTPException) as caught:
                await main.activate_model(main.ModelActivationPayload(model="lm-model"))
            self.assertEqual(caught.exception.status_code, 409)
            activate.assert_not_awaited()

    async def test_search_fallback_executes_builtin_and_honors_enable_switch(self):
        settings = AppSettings(model_provider="openai", allow_web_search=True, workspace_root=".")
        with patch("app.tools.workspace_tools.builtin_duckduckgo_search", new=AsyncMock(return_value={"results": []})) as search, patch("app.tools.workspace_tools.db.add_log"), patch("app.tools.workspace_tools.db.active_workspace", return_value={"id": "test"}), patch.object(ModelClient, "mcp_web_search", new=AsyncMock()) as mcp:
            result = await WorkspaceToolkit(settings).web_search({"query": "test"})
            self.assertEqual(result["source"], "builtin_duckduckgo")
            search.assert_awaited_once()
            mcp.assert_not_awaited()
            settings.allow_web_search = False
            self.assertFalse((await WorkspaceToolkit(settings).web_search({"query": "test"}))["ok"])
            self.assertEqual(search.await_count, 1)
        settings.allow_web_search = True
        self.assertIn("builtin_duckduckgo", build_system_prompt(settings))
        settings.model_provider = "lmstudio"
        self.assertEqual(settings.effective_web_search_provider, "lmstudio_mcp")
        for provider in ("builtin_duckduckgo", "valyu", "http_adapter"):
            settings.model_provider = "openai"
            settings.web_search_provider = provider
            self.assertEqual(settings.effective_web_search_provider, provider)


if __name__ == "__main__":
    unittest.main()
