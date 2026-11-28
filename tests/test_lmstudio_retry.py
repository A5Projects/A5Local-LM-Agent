from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.config import AppSettings
from app.lmstudio_client import (
    DEFAULT_CONTEXT_TOKENS,
    LMStudioClient,
    LMStudioContextError,
    context_budget_values,
    is_context_lmstudio_detail,
    is_transient_lmstudio_detail,
    prepare_messages_for_context,
)


class FakeAsyncClient:
    responses: list[httpx.Response] = []
    payloads: list[dict] = []
    calls = 0

    def __init__(self, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args) -> None:
        return None

    async def post(self, *_args, **kwargs) -> httpx.Response:
        type(self).calls += 1
        type(self).payloads.append(kwargs.get("json") or {})
        return type(self).responses.pop(0)


class FakeNativeModelClient:
    native_models: dict = {}
    posts: list[tuple[str, dict]] = []

    def __init__(self, **_kwargs) -> None:
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args) -> None:
        return None

    async def get(self, url: str, **_kwargs) -> httpx.Response:
        return httpx.Response(
            200,
            json=type(self).native_models,
            request=httpx.Request("GET", url),
        )

    async def post(self, url: str, json: dict, **_kwargs) -> httpx.Response:
        type(self).posts.append((url, json))
        payload = {"status": "unloaded"}
        if url.endswith("/models/load"):
            payload = {"status": "loaded", "instance_id": f"{json['model']}:instance"}
        return httpx.Response(200, json=payload, request=httpx.Request("POST", url))


def response(status: int, payload: dict) -> httpx.Response:
    return httpx.Response(
        status,
        json=payload,
        request=httpx.Request("POST", "http://127.0.0.1:1234/v1/chat/completions"),
    )


class LMStudioRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        FakeAsyncClient.calls = 0
        FakeAsyncClient.responses = []
        FakeAsyncClient.payloads = []
        FakeNativeModelClient.native_models = {}
        FakeNativeModelClient.posts = []
        self.settings = AppSettings(model="test-model", model_context_tokens=32768)

    async def test_auto_context_uses_100k_fallback_when_detection_is_unavailable(self) -> None:
        settings = AppSettings(model="test-model", model_context_tokens=0)
        client = LMStudioClient(settings)
        with patch.object(client, "model_details", new=AsyncMock(return_value=None)):
            context_limit, source = await client.context_length("test-model")

        self.assertEqual(DEFAULT_CONTEXT_TOKENS, 100_000)
        self.assertEqual(context_limit, 100_000)
        self.assertEqual(source, "100K fallback")

    async def test_blank_model_uses_lmstudio_default_without_listing_models(self) -> None:
        settings = AppSettings(model="", model_context_tokens=32_768)
        client = LMStudioClient(settings)
        FakeAsyncClient.responses = [
            response(200, {"choices": [{"message": {"role": "assistant", "content": "Default model"}}]}),
        ]

        with (
            patch("app.lmstudio_client.httpx.AsyncClient", FakeAsyncClient),
            patch.object(client, "list_models", new=AsyncMock()) as list_models,
        ):
            result = await client.chat_completion(
                [{"role": "user", "content": "Hello"}],
                stream=False,
            )

        self.assertEqual(result["choices"][0]["message"]["content"], "Default model")
        self.assertNotIn("model", FakeAsyncClient.payloads[0])
        list_models.assert_not_awaited()

    async def test_transient_predict_fetch_failure_retries_same_request(self) -> None:
        FakeAsyncClient.responses = [
            response(400, {"error": "Engine protocol predict request failed: fetch failed"}),
            response(200, {"choices": [{"message": {"role": "assistant", "content": "Recovered"}}]}),
        ]
        events: list[dict] = []

        async def progress(event: dict) -> None:
            events.append(event)

        with (
            patch("app.lmstudio_client.httpx.AsyncClient", FakeAsyncClient),
            patch("app.lmstudio_client.asyncio.sleep", new=AsyncMock()) as sleep,
        ):
            result = await LMStudioClient(self.settings).chat_completion(
                [{"role": "user", "content": "Hello"}],
                progress=progress,
                stream=False,
            )

        self.assertEqual(result["choices"][0]["message"]["content"], "Recovered")
        self.assertEqual(FakeAsyncClient.calls, 2)
        sleep.assert_awaited_once_with(4)
        self.assertIn("retrying in 4 seconds", events[0]["text"])

    async def test_non_transient_bad_request_is_not_retried(self) -> None:
        FakeAsyncClient.responses = [response(400, {"error": "Invalid tool schema"})]
        with (
            patch("app.lmstudio_client.httpx.AsyncClient", FakeAsyncClient),
            patch("app.lmstudio_client.asyncio.sleep", new=AsyncMock()) as sleep,
        ):
            with self.assertRaisesRegex(RuntimeError, "Invalid tool schema"):
                await LMStudioClient(self.settings).chat_completion(
                    [{"role": "user", "content": "Hello"}],
                    stream=False,
                )
        self.assertEqual(FakeAsyncClient.calls, 1)
        sleep.assert_not_awaited()

    def test_transient_classification_is_narrow(self) -> None:
        self.assertTrue(is_transient_lmstudio_detail("Engine protocol predict request failed: fetch failed"))
        self.assertFalse(is_transient_lmstudio_detail("Prompt exceeds context window"))
        self.assertFalse(is_transient_lmstudio_detail("Invalid image_url"))

    def test_context_classification_is_separate_from_transient_errors(self) -> None:
        self.assertTrue(is_context_lmstudio_detail("Prompt exceeds the maximum context length"))
        self.assertFalse(is_context_lmstudio_detail("Invalid tool schema"))

    def test_current_instruction_is_not_silently_truncated(self) -> None:
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "important instruction " * 5000, "_agent_current_prompt": True},
        ]

        with self.assertRaises(LMStudioContextError):
            prepare_messages_for_context(messages, [], 4096, output_reserve_tokens=2048)

    def test_actual_prompt_usage_calibrates_future_estimates(self) -> None:
        client = LMStudioClient(self.settings)
        stats = {"estimated_tokens_after": 1000}

        client.record_context_usage(
            {
                "usage": {
                    "prompt_tokens": 1750,
                    "completion_tokens": 250,
                    "total_tokens": 2000,
                    "completion_tokens_details": {"reasoning_tokens": 200},
                },
                "stats": {"accepted_draft_tokens_count": 75},
                "system_fingerprint": "test-model@q5",
            },
            stats,
        )

        self.assertEqual(stats["actual_prompt_tokens"], 1750)
        self.assertEqual(stats["completion_tokens"], 250)
        self.assertEqual(stats["reasoning_tokens"], 200)
        self.assertEqual(stats["generation_stats"]["accepted_draft_tokens_count"], 75)
        self.assertEqual(stats["system_fingerprint"], "test-model@q5")
        self.assertAlmostEqual(client.context_estimate_scale, 1.75)

    def test_small_context_does_not_reserve_most_of_window_for_output(self) -> None:
        budget = context_budget_values(32_768, 24_576)

        self.assertEqual(budget["output_reserve"], 10_922)
        self.assertEqual(budget["prompt_budget"], 21_846)

    async def test_model_activation_keeps_selected_instance_and_unloads_other_llms(self) -> None:
        FakeNativeModelClient.native_models = {
            "models": [
                {"type": "llm", "key": "model-a", "loaded_instances": [{"id": "model-a:1"}]},
                {"type": "llm", "key": "model-b", "loaded_instances": [{"id": "model-b:1"}]},
                {"type": "embedding", "key": "embed", "loaded_instances": [{"id": "embed:1"}]},
            ]
        }
        with patch("app.lmstudio_client.httpx.AsyncClient", FakeNativeModelClient):
            result = await LMStudioClient(self.settings).activate_model("model-a", unload_others=True)

        self.assertTrue(result["already_loaded"])
        self.assertFalse(result["loaded"])
        self.assertEqual(result["request_model"], "model-a:1")
        self.assertEqual(
            FakeNativeModelClient.posts,
            [("http://127.0.0.1:1234/api/v1/models/unload", {"instance_id": "model-b:1"})],
        )

    async def test_model_activation_unloads_old_llm_before_loading_new_model(self) -> None:
        FakeNativeModelClient.native_models = {
            "models": [
                {"type": "llm", "key": "model-a", "loaded_instances": [{"id": "model-a:1"}]},
            ]
        }
        with patch("app.lmstudio_client.httpx.AsyncClient", FakeNativeModelClient):
            result = await LMStudioClient(self.settings).activate_model("model-c", unload_others=True)

        self.assertTrue(result["loaded"])
        self.assertEqual(result["request_model"], "model-c:instance")
        self.assertEqual(FakeNativeModelClient.posts[0][1], {"instance_id": "model-a:1"})
        self.assertTrue(FakeNativeModelClient.posts[1][0].endswith("/models/load"))
        self.assertEqual(FakeNativeModelClient.posts[1][1]["model"], "model-c")


if __name__ == "__main__":
    unittest.main()
