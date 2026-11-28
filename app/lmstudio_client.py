from __future__ import annotations

import asyncio
import copy
import json
import math
import re
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Awaitable, Callable
from urllib.parse import quote, urlsplit

import httpx

from .config import AppSettings


DEFAULT_CONTEXT_TOKENS = 100_000
TRANSIENT_RETRY_DELAYS_SECONDS = (4, 8, 16)
TRANSIENT_LMSTUDIO_ERROR_MARKERS = (
    "engine protocol predict request failed: fetch failed",
    "predict request failed: fetch failed",
    "engine protocol predict stream returned an error: fetch failed",
)
CONTEXT_LMSTUDIO_ERROR_MARKERS = (
    "context length",
    "context window",
    "too many tokens",
    "n_ctx",
    "prompt is too long",
    "maximum context",
    "exceeds the available context",
    "truncate",
)
MODEL_LIST_CACHE: dict[tuple[str, str], list[dict[str, Any]]] = {}


class LMStudioTransientError(RuntimeError):
    pass


class LMStudioContextError(RuntimeError):
    pass


def is_transient_lmstudio_detail(detail: str) -> bool:
    lowered = str(detail or "").lower()
    return any(marker in lowered for marker in TRANSIENT_LMSTUDIO_ERROR_MARKERS)


def is_context_lmstudio_detail(detail: str) -> bool:
    lowered = str(detail or "").lower()
    return any(marker in lowered for marker in CONTEXT_LMSTUDIO_ERROR_MARKERS)


def context_budget_values(context_limit: int, output_reserve_tokens: int | None = None) -> dict[str, int]:
    limit = max(4096, int(context_limit or DEFAULT_CONTEXT_TOKENS))
    default_reserve = min(16_384, max(2048, limit // 5))
    requested_reserve = max(2048, int(output_reserve_tokens or default_reserve))
    output_reserve = min(requested_reserve, max(2048, limit // 3), max(2048, limit - 2048))
    return {
        "context_limit": limit,
        "output_reserve": output_reserve,
        "prompt_budget": max(2048, limit - output_reserve),
    }


def rollover_threshold_tokens(settings: AppSettings, prompt_budget: int) -> int:
    percent = max(60, min(95, int(settings.context_rollover_threshold_percent or 85)))
    return max(2048, int(prompt_budget * percent / 100))


def context_safe_value(value: Any) -> Any:
    if isinstance(value, str):
        if value.startswith("data:image/") and ";base64," in value:
            return "[attached image payload: estimated 1500 tokens]"
        return value
    if isinstance(value, list):
        return [context_safe_value(item) for item in value]
    if isinstance(value, dict):
        return {key: context_safe_value(item) for key, item in value.items()}
    return value


def estimate_context_tokens(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    payload = {"messages": context_safe_value(wire_messages(messages)), "tools": context_safe_value(tools or [])}
    chars = len(json.dumps(payload, ensure_ascii=False, default=str))
    image_count = sum(
        1
        for message in messages
        for part in (message.get("content") if isinstance(message.get("content"), list) else [])
        if isinstance(part, dict) and part.get("type") == "image_url"
    )
    return max(1, math.ceil(chars / 4)) + image_count * 1500


def wire_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Internal retention markers must never reach an OpenAI-compatible server."""
    return [{key: value for key, value in message.items() if not key.startswith("_agent_")} for message in messages]


def compact_tool_result_content(content: Any) -> str:
    try:
        parsed = json.loads(content) if isinstance(content, str) else content
    except (TypeError, ValueError):
        parsed = {"message": str(content or "")[:400]}
    if not isinstance(parsed, dict):
        parsed = {"result": str(parsed)[:400]}
    keep = {
        key: parsed[key]
        for key in (
            "ok",
            "error",
            "message",
            "path",
            "operation",
            "pending",
            "kind",
            "partial",
            "truncated",
            "source_truncated",
            "range",
            "exit_code",
            "timed_out",
        )
        if key in parsed
    }
    keep["context_note"] = "Older tool payload omitted by the local context budget; the durable agent trace retains it."
    return json.dumps(keep, ensure_ascii=False)


def compact_tool_call_arguments(raw: Any) -> str:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    except (TypeError, ValueError):
        return json.dumps({"context_note": "Older malformed arguments omitted."})
    compact: dict[str, Any] = {}
    for key in ("path", "target_path", "path_or_dir", "query", "url", "tail", "start_char", "max_chars", "session_id"):
        if key in parsed:
            compact[key] = parsed[key]
    if isinstance(parsed.get("content"), str):
        compact["content_chars"] = len(parsed["content"])
    if isinstance(parsed.get("old_text"), str):
        compact["old_text_chars"] = len(parsed["old_text"])
    if isinstance(parsed.get("new_text"), str):
        compact["new_text_chars"] = len(parsed["new_text"])
    if isinstance(parsed.get("edits"), list):
        compact["edits"] = len(parsed["edits"])
    compact["context_note"] = "Older tool arguments omitted by the local context budget."
    return json.dumps(compact, ensure_ascii=False)


def current_prompt_index(messages: list[dict[str, Any]]) -> int:
    marked = [index for index, message in enumerate(messages) if message.get("_agent_current_prompt")]
    if marked:
        return marked[-1]
    first_tool = next(
        (index for index, message in enumerate(messages) if message.get("role") == "assistant" and message.get("tool_calls")),
        len(messages),
    )
    candidates = [index for index in range(1, first_tool) if messages[index].get("role") == "user"]
    if candidates:
        return candidates[-1]
    candidates = [index for index, message in enumerate(messages) if message.get("role") == "user"]
    return candidates[-1] if candidates else min(1, len(messages))


def truncate_message_content(content: Any, max_chars: int) -> Any:
    marker = "\n\n[Older/middle content omitted to fit the model context window.]\n\n"
    if isinstance(content, str):
        if len(content) <= max_chars:
            return content
        side = max(200, (max_chars - len(marker)) // 2)
        return content[:side] + marker + content[-side:]
    if isinstance(content, list):
        result = copy.deepcopy(content)
        text_parts = [item for item in result if isinstance(item, dict) and isinstance(item.get("text"), str)]
        if text_parts:
            per_part = max(400, max_chars // len(text_parts))
            for item in text_parts:
                item["text"] = truncate_message_content(item["text"], per_part)
        return result
    return content


def prepare_messages_for_context(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    context_limit: int,
    output_reserve_tokens: int | None = None,
    estimate_scale: float = 1.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    working = copy.deepcopy(messages)
    budget = context_budget_values(context_limit, output_reserve_tokens)
    context_limit = budget["context_limit"]
    output_reserve = budget["output_reserve"]
    prompt_budget = budget["prompt_budget"]
    estimate_scale = max(0.5, min(3.0, float(estimate_scale or 1.0)))

    def estimate(items: list[dict[str, Any]]) -> int:
        return max(1, math.ceil(estimate_context_tokens(items, tools) * estimate_scale))

    before = estimate(working)
    stats = {
        "context_limit": context_limit,
        "prompt_budget": prompt_budget,
        "output_reserve": output_reserve,
        "estimated_tokens_before": before,
        "estimated_tokens_after": before,
        "estimate_scale": estimate_scale,
        "compacted": False,
    }
    if before <= prompt_budget:
        return wire_messages(working), stats

    stats["compacted"] = True
    prompt_index = current_prompt_index(working)
    if prompt_index > 1:
        working = [
            working[0],
            {
                "role": "system",
                "content": f"{prompt_index - 1} older chat message(s) were omitted to respect the detected context window.",
            },
            *working[prompt_index:],
        ]

    tool_indices = [index for index, message in enumerate(working) if message.get("role") == "tool"]
    keep_full_tools = 4
    old_tool_indices = set(tool_indices[:-keep_full_tools])
    for index in old_tool_indices:
        working[index]["content"] = compact_tool_result_content(working[index].get("content"))

    old_tool_ids = {working[index].get("tool_call_id") for index in old_tool_indices}
    for message in working:
        if message.get("role") != "assistant" or not message.get("tool_calls"):
            continue
        calls = message.get("tool_calls") or []
        if any(call.get("id") in old_tool_ids for call in calls):
            message["content"] = "[Earlier tool decision retained in compact form.]"
            for call in calls:
                function = call.get("function") or {}
                function["arguments"] = compact_tool_call_arguments(function.get("arguments"))

    after = estimate(working)
    # Emergency fallback when semantic rollover is disabled/unavailable. Staged
    # source is safely on disk and can be read again; don't trim it at low usage.
    for message in working:
        if after <= prompt_budget:
            break
        if message.get("_agent_staged_content"):
            message["content"] = (
                "[Earlier staged source omitted under context pressure. "
                f"Session {message['_agent_staged_content']}, destination {message.get('_agent_staged_path', 'see write result')}; "
                "use read_staged_file while active, or read_file on the destination after finalization, for exact source.]"
            )
            after = estimate(working)
    if after > prompt_budget:
        for index in tool_indices:
            if index >= len(working):
                continue
            working[index]["content"] = compact_tool_result_content(working[index].get("content"))
        for message in working:
            if message.get("role") == "assistant" and message.get("tool_calls"):
                message["content"] = "[Tool decision retained in compact form.]"
                for call in message.get("tool_calls") or []:
                    function = call.get("function") or {}
                    function["arguments"] = compact_tool_call_arguments(function.get("arguments"))
        after = estimate(working)

    if after > prompt_budget:
        prompt_index = current_prompt_index(working)
        prompt_content = working[prompt_index].get("content")
        if isinstance(prompt_content, str) and "\n\nSelected workspace context:" in prompt_content:
            instruction, attachments = prompt_content.split("\n\nSelected workspace context:", 1)
            fixed = copy.deepcopy(working)
            fixed[prompt_index]["content"] = instruction
            available_chars = max(1600, int((prompt_budget - estimate(fixed) - 1000) * 4 / estimate_scale))
            working[prompt_index]["content"] = (
                instruction
                + "\n\nSelected workspace context:\n"
                + truncate_message_content(attachments, available_chars)
            )
            after = estimate(working)
        elif isinstance(prompt_content, list):
            text_item = next(
                (
                    item
                    for item in prompt_content
                    if isinstance(item, dict)
                    and isinstance(item.get("text"), str)
                    and "\n\nSelected workspace context:" in item["text"]
                ),
                None,
            )
            if text_item:
                instruction, attachments = text_item["text"].split("\n\nSelected workspace context:", 1)
                fixed = copy.deepcopy(working)
                fixed_text_item = next(
                    item
                    for item in fixed[prompt_index]["content"]
                    if isinstance(item, dict) and isinstance(item.get("text"), str)
                )
                fixed_text_item["text"] = instruction
                available_chars = max(1600, int((prompt_budget - estimate(fixed) - 1000) * 4 / estimate_scale))
                text_item["text"] = (
                    instruction
                    + "\n\nSelected workspace context:\n"
                    + truncate_message_content(attachments, available_chars)
                )
                after = estimate(working)

    stats["estimated_tokens_after"] = after
    if after > prompt_budget:
        raise LMStudioContextError(
            "Context window too small for the enabled system prompt, tool schemas, and current request. "
            f"The configured/detected context is {context_limit:,} tokens; the estimated safe prompt budget is {prompt_budget:,}, "
            f"but approximately {after:,} tokens remain after compaction. Increase the loaded context length, "
            "disable unneeded browser/execution tools, reduce attached context, or set the context override in Settings."
        )
    return wire_messages(working), stats


class ModelClient:
    def __init__(self, settings: AppSettings):
        self.settings = settings.model_copy(deep=True)
        self.base_url = self.settings.server_base_url.rstrip("/")
        self.api_root = self.base_url.removesuffix("/v1")
        self.label = self.settings.provider_label
        self.request_timeout = max(60, int(self.settings.request_timeout_seconds or 900))
        self.last_context_stats: dict[str, Any] = {}
        self.context_estimate_scale = 1.0
        self._metadata_loaded = False
        self._metadata: list[dict[str, Any]] = []
        self._metadata_error: str | None = None
        self._metadata_supported = True
        self._unsupported_stream_fields: set[str] = set()
        self.reported_model = self.settings.request_model

    def headers(self) -> dict[str, str]:
        token = self.settings.server_api_key.strip()
        if not token:
            return {}
        return {"Authorization": f"Bearer {token}"}

    def require_lmstudio(self) -> None:
        if self.settings.model_provider != "lmstudio":
            raise RuntimeError("LM Studio model management and MCP are unavailable in OpenAI-compatible mode.")

    async def server_metadata(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        if self._metadata_loaded and not force_refresh:
            return self._metadata
        self._metadata_loaded = True
        self._metadata = []
        self._metadata_error = None
        self._metadata_supported = True
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(f"{self.base_url}/models", headers=self.headers())
            if response.status_code in {404, 405, 501}:
                self._metadata_supported = False
                self._metadata_error = "Model metadata is unavailable; chat can still use the server default."
                return []
            self.raise_server_status(response)
            data = response.json()
            self.check_response_error(data)
            if not isinstance(data, dict) or not isinstance(data.get("data"), list):
                raise RuntimeError("The models endpoint did not return a model list.")
            self._metadata = [item for item in data["data"] if isinstance(item, dict)]
            match = self.active_metadata()
            if match:
                self.reported_model = str(match.get("id") or self.reported_model)
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            self._metadata_error = f"{self.label} at {self.base_url}: {exc}"
        return self._metadata

    def active_metadata(self) -> dict[str, Any] | None:
        if self.settings.request_model:
            return next((item for item in self._metadata if item.get("id") == self.settings.request_model), None)
        loaded = [item for item in self._metadata if item.get("status") in ("loaded", "ready") or
                  (isinstance(item.get("status"), dict) and item["status"].get("value") == "loaded")]
        candidates = loaded or self._metadata
        return candidates[0] if len(candidates) == 1 else None

    async def connection_info(self) -> dict[str, Any]:
        await self.server_metadata()
        context_limit, source = await self.context_length(self.settings.request_model)
        reachable = not self._metadata_error or not self._metadata_supported
        no_models = not self._metadata and not self._metadata_error
        return {
            "ok": reachable and not no_models,
            "provider": self.settings.model_provider,
            "label": self.label,
            "base_url": self.base_url,
            "model": self.reported_model,
            "context_limit": context_limit,
            "context_source": source,
            "metadata_supported": self._metadata_supported,
            "warning": self._metadata_error if not self._metadata_supported else None,
            "error": (self._metadata_error if self._metadata_supported else None) or
                     ("The server reports no available model. Start/load a model on the server." if no_models else None),
        }

    async def server_reachable(self) -> bool:
        parsed = urlsplit(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        hosts = ["127.0.0.1", "::1"] if host.lower() == "localhost" else [host]
        for candidate in hosts:
            writer: asyncio.StreamWriter | None = None
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(candidate, port), timeout=2.0)
                return True
            except (OSError, asyncio.TimeoutError):
                continue
            finally:
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except Exception:
                        pass
        return False

    async def activate_model(self, model: str, unload_others: bool = False) -> dict[str, Any]:
        self.require_lmstudio()
        selected = str(model or "").strip()
        if not selected:
            return {
                "ok": True,
                "selected_model": "",
                "request_model": "",
                "loaded": False,
                "already_loaded": False,
                "unloaded_instance_ids": [],
            }

        timeout = max(120, int(self.settings.lmstudio_request_timeout_seconds or 900))
        async with httpx.AsyncClient(timeout=timeout) as client:
            models_response = await client.get(
                f"{self.api_root}/api/v1/models",
                headers=self.headers(),
            )
            models_response.raise_for_status()
            payload = models_response.json()
            native_models = payload.get("models") or payload.get("data") or []

            loaded_instances: list[dict[str, str]] = []
            for item in native_models:
                if not isinstance(item, dict) or item.get("type") not in {None, "llm"}:
                    continue
                model_key = str(item.get("key") or item.get("id") or "").strip()
                for instance in item.get("loaded_instances") or []:
                    if not isinstance(instance, dict):
                        continue
                    instance_id = str(instance.get("id") or "").strip()
                    if instance_id:
                        loaded_instances.append({"model_key": model_key, "instance_id": instance_id})

            matching = [
                item
                for item in loaded_instances
                if selected in {item["model_key"], item["instance_id"]}
            ]
            keep_instance = matching[0]["instance_id"] if matching else ""
            unloaded: list[str] = []
            if unload_others:
                for item in loaded_instances:
                    instance_id = item["instance_id"]
                    if instance_id == keep_instance:
                        continue
                    unload_response = await client.post(
                        f"{self.api_root}/api/v1/models/unload",
                        json={"instance_id": instance_id},
                        headers=self.headers(),
                    )
                    unload_response.raise_for_status()
                    unloaded.append(instance_id)

            if keep_instance:
                return {
                    "ok": True,
                    "selected_model": selected,
                    "request_model": keep_instance,
                    "loaded": False,
                    "already_loaded": True,
                    "unloaded_instance_ids": unloaded,
                }

            load_response = await client.post(
                f"{self.api_root}/api/v1/models/load",
                json={"model": selected, "echo_load_config": False},
                headers=self.headers(),
            )
            load_response.raise_for_status()
            loaded_payload = load_response.json()
            request_model = str(loaded_payload.get("instance_id") or selected).strip()
            return {
                "ok": True,
                "selected_model": selected,
                "request_model": request_model,
                "loaded": True,
                "already_loaded": False,
                "unloaded_instance_ids": unloaded,
            }

    async def eject_model(self, model: str = "") -> dict[str, Any]:
        self.require_lmstudio()
        selected = str(model or "").strip()
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.get(f"{self.api_root}/api/v1/models", headers=self.headers())
            self.raise_server_status(response)
            payload = response.json()
            self.check_response_error(payload)
            native_models = payload.get("models", payload.get("data")) if isinstance(payload, dict) else None
            if not isinstance(native_models, list):
                raise RuntimeError("LM Studio did not return its loaded model list.")
            loaded = {}
            for item in native_models:
                if not isinstance(item, dict) or item.get("type") not in {None, "llm"}:
                    continue
                key = str(item.get("key") or item.get("id") or "").strip()
                for instance in item.get("loaded_instances") or []:
                    if isinstance(instance, dict) and instance.get("id"):
                        loaded[str(instance["id"])] = key
            if not selected and len(loaded) > 1:
                raise RuntimeError("Multiple LM Studio models are loaded. Select the model to eject first.")
            targets = [instance for instance, key in loaded.items() if not selected or selected in {instance, key}]
            for instance in targets:
                response = await client.post(
                    f"{self.api_root}/api/v1/models/unload",
                    json={"instance_id": instance}, headers=self.headers(),
                )
                self.raise_server_status(response)
                if response.content:
                    self.check_response_error(response.json())
        return {"ok": True, "selected_model": selected, "unloaded_instance_ids": targets}

    async def list_models(self, force_refresh: bool = False) -> list[dict[str, Any]]:
        self.require_lmstudio()
        cache_key = (self.base_url, self.settings.server_api_key)
        if cache_key in MODEL_LIST_CACHE and not force_refresh:
            return [dict(item) for item in MODEL_LIST_CACHE[cache_key]]
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{self.base_url}/models", headers=self.headers())
            response.raise_for_status()
            data = response.json()
        models = [item for item in data.get("data", []) if isinstance(item, dict)]
        MODEL_LIST_CACHE[cache_key] = [dict(item) for item in models]
        return models

    async def model_details(self, model: str) -> dict[str, Any] | None:
        if self.settings.model_provider == "openai":
            await self.server_metadata()
            return self.active_metadata()
        selected = str(model or "").strip()
        if not selected:
            return None
        try:
            encoded = quote(selected, safe="")
            async with httpx.AsyncClient(timeout=10) as client:
                response = await client.get(
                    f"{self.api_root}/api/v0/models/{encoded}",
                    headers=self.headers(),
                )
                response.raise_for_status()
                data = response.json()
            if isinstance(data, dict) and isinstance(data.get("data"), dict):
                return data["data"]
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    async def context_length(self, model: str) -> tuple[int, str]:
        override = int(self.settings.context_override_tokens or 0)
        if self.settings.model_provider == "openai":
            await self.server_metadata()
        if override > 0:
            return max(4096, override), "settings override"
        match = await self.model_details(model)
        if match:
            if self.settings.model_provider == "openai":
                meta = match.get("meta") if isinstance(match.get("meta"), dict) else {}
                value = match.get("loaded_context_length") or meta.get("n_ctx")
                try:
                    loaded = int(value or 0)
                except (ValueError, TypeError):
                    loaded = 0
                if loaded > 0:
                    return max(4096, loaded), "server reported context"
                return DEFAULT_CONTEXT_TOKENS, "100K fallback"
            loaded = int(match.get("loaded_context_length") or 0)
            maximum = int(match.get("max_context_length") or 0)
            if loaded > 0:
                return max(4096, loaded), "LM Studio loaded context"
            if maximum > 0:
                return max(4096, maximum), "LM Studio model maximum"
        return DEFAULT_CONTEXT_TOKENS, "100K fallback"

    async def pick_model(self) -> str:
        return self.settings.request_model

    async def context_capacity(self, max_completion_tokens: int | None = None) -> dict[str, Any]:
        model = await self.pick_model()
        context_limit, source = await self.context_length(model)
        capacity: dict[str, Any] = context_budget_values(context_limit, max_completion_tokens)
        capacity.update({"model": self.reported_model or model, "source": source, "provider": self.settings.model_provider})
        return capacity

    def estimated_tokens(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> int:
        return max(1, math.ceil(estimate_context_tokens(messages, tools) * self.context_estimate_scale))

    def record_context_usage(self, response: dict[str, Any], context_stats: dict[str, Any]) -> None:
        if response.get("model"):
            self.reported_model = str(response["model"])
        context_stats["model"] = self.reported_model
        context_stats["provider"] = self.settings.model_provider
        usage = response.get("usage") or {}
        actual = int(usage.get("prompt_tokens") or 0)
        estimated = int(context_stats.get("estimated_tokens_after") or 0)
        completion = int(usage.get("completion_tokens") or 0)
        total = int(usage.get("total_tokens") or (actual + completion))
        completion_details = usage.get("completion_tokens_details") or {}
        reasoning = int(completion_details.get("reasoning_tokens") or 0)
        context_stats.update(
            {
                "actual_prompt_tokens": actual,
                "completion_tokens": completion,
                "reasoning_tokens": reasoning,
                "total_tokens": total,
            }
        )
        if response.get("stats"):
            context_stats["generation_stats"] = response["stats"]
        if response.get("system_fingerprint"):
            context_stats["system_fingerprint"] = response["system_fingerprint"]
        if actual <= 0 or estimated <= 0:
            return
        # estimated_tokens_after already includes the previous scale. Dividing
        # only actual/estimated made calibration oscillate back toward 1.
        observed_scale = actual / estimated * float(context_stats.get("estimate_scale") or self.context_estimate_scale)
        self.context_estimate_scale = max(0.5, min(3.0, observed_scale))
        context_stats["estimate_scale_next"] = self.context_estimate_scale

    async def chat_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        progress: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        stream: bool = True,
        max_completion_tokens: int | None = None,
    ) -> dict[str, Any]:
        model = await self.pick_model()
        context_limit, context_source = await self.context_length(model)
        requested_completion_tokens = max(256, int(max_completion_tokens or 0)) if max_completion_tokens else None
        prepared_messages, context_stats = prepare_messages_for_context(
            messages,
            tools,
            context_limit,
            output_reserve_tokens=requested_completion_tokens,
            estimate_scale=self.context_estimate_scale,
        )
        context_stats["source"] = context_source
        context_stats["model"] = self.reported_model or model
        context_stats["provider"] = self.settings.model_provider
        self.last_context_stats = context_stats
        if progress and context_stats.get("compacted"):
            await progress(
                {
                    "type": "context",
                    "text": (
                        f"Context compacted: about {context_stats['estimated_tokens_before']:,} to "
                        f"{context_stats['estimated_tokens_after']:,} estimated tokens "
                        f"({context_source}, {context_limit:,} token window)."
                    ),
                    **context_stats,
                }
            )
        if progress and stream:
            prompt_budget = context_stats["prompt_budget"]
            await progress({
                "type": "context_snapshot",
                "estimated_prompt_tokens": context_stats["estimated_tokens_after"],
                "context_limit": context_limit,
                "context_source": context_source,
                "output_reserve": context_stats["output_reserve"],
                "prompt_budget": prompt_budget,
                "threshold_tokens": rollover_threshold_tokens(self.settings, prompt_budget)
                if self.settings.context_rollover_enabled else None,
            })
        payload: dict[str, Any] = {"messages": prepared_messages}
        if self.settings.model_provider == "lmstudio":
            payload["temperature"] = self.settings.temperature
        if model:
            payload["model"] = model
        if requested_completion_tokens:
            payload["max_tokens"] = min(requested_completion_tokens, int(context_stats["output_reserve"]))
            context_stats["max_completion_tokens"] = payload["max_tokens"]
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient(timeout=self.request_timeout) as client:
            for attempt in range(len(TRANSIENT_RETRY_DELAYS_SECONDS) + 1):
                try:
                    if progress and stream:
                        await progress({"type": "model_phase", "phase": "waiting", "reset": True})
                        streamed = await self.chat_completion_stream(payload, progress)
                        if streamed is not None:
                            self.record_context_usage(streamed, context_stats)
                            return streamed
                    response = await client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers=self.headers(),
                    )
                    self.raise_server_status(response)
                    try:
                        result = response.json()
                    except ValueError as exc:
                        raise RuntimeError(f"{self.label} at {self.base_url} returned invalid JSON.") from exc
                    self.validate_completion(result)
                    self.record_context_usage(result, context_stats)
                    return result
                except (LMStudioTransientError, httpx.TransportError) as exc:
                    if attempt >= len(TRANSIENT_RETRY_DELAYS_SECONDS):
                        detail = str(exc).strip() or type(exc).__name__
                        raise RuntimeError(
                            f"{self.label} at {self.base_url}: {detail} Automatic transient retries were exhausted after {attempt + 1} attempts."
                        ) from exc
                    delay = TRANSIENT_RETRY_DELAYS_SECONDS[attempt]
                    if progress:
                        await progress(
                            {
                                "type": "status",
                                "text": (
                                    f"{self.label} prediction was interrupted; retrying in {delay} seconds "
                                    f"({attempt + 1}/{len(TRANSIENT_RETRY_DELAYS_SECONDS)})"
                                ),
                            }
                        )
                    await asyncio.sleep(delay)

        raise RuntimeError(f"{self.label} at {self.base_url} did not return a chat completion.")

    @asynccontextmanager
    async def _stream_response(self, client: httpx.AsyncClient, payload: dict[str, Any]) -> AsyncIterator[httpx.Response | None]:
        # Strata and llama.cpp expose this optional extension on the same
        # protocol. Detect their metadata shape even when /models lists aliases
        # alongside the loaded model. Port numbers and model names vary.
        request_progress = self.settings.model_provider == "openai" and any(
            str(model.get("owned_by", "")).lower() == "strata"
            or (isinstance(model.get("meta"), dict) and "n_ctx" in model["meta"]
                and isinstance(model.get("status"), dict) and "value" in model["status"])
            for model in self._metadata
        )
        fields = {"stream": True, "stream_options": {"include_usage": True}}
        if request_progress:
            fields["return_progress"] = True
        while "stream" not in self._unsupported_stream_fields:
            options = {key: value for key, value in fields.items() if key not in self._unsupported_stream_fields}
            async with client.stream("POST", f"{self.base_url}/chat/completions",
                                     json={**payload, **options}, headers=self.headers()) as response:
                if response.is_error:
                    await response.aread()
                    detail = response.text.lower()
                    # Negotiate only after an explicit request validation failure,
                    # before the server has accepted the prediction.
                    if response.status_code in (400, 422) and any(
                        phrase in detail for phrase in ("unsupported", "not support", "unknown", "extra",
                                                       "unrecognized", "not permitted", "not allowed", "must be false")
                    ):
                        rejected = next((name for name in ("return_progress", "stream_options", "stream")
                                         if name in options and re.search(
                                             r"\bstream(?:ing)?\b" if name == "stream" else rf"\b{name}\b", detail)), None)
                        if rejected:
                            self._unsupported_stream_fields.add(rejected)
                            continue
                self.raise_server_status(response)
                yield response
                return
        yield None

    async def chat_completion_stream(
        self,
        payload: dict[str, Any],
        progress: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any] | None:
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tool_calls: dict[int, dict[str, Any]] = {}
        argument_parts: dict[int, list[str]] = {}
        role = "assistant"
        finish_reason = ""
        usage: dict[str, Any] = {}
        stats: dict[str, Any] = {}
        system_fingerprint = ""
        response_model = ""
        last_phase: tuple[str, str] = ("waiting", "")
        reasoning_sent = 0
        last_reasoning_update = 0.0

        async def flush_reasoning() -> None:
            nonlocal reasoning_sent, last_reasoning_update
            if reasoning_sent < len(reasoning_parts):
                await progress({"type": "reasoning", "text": "".join(reasoning_parts[reasoning_sent:])})
                reasoning_sent = len(reasoning_parts)
                last_reasoning_update = time.monotonic()

        async def enter_phase(phase: str, tool: str = "") -> None:
            nonlocal last_phase
            if last_phase != (phase, tool):
                await flush_reasoning()
                last_phase = (phase, tool)
                event = {"type": "model_phase", "phase": phase}
                if tool:
                    event["tool"] = tool
                await progress(event)

        async with httpx.AsyncClient(timeout=self.request_timeout) as client:
            async with self._stream_response(client, payload) as response:
                if response is None:
                    return None
                if "application/json" in response.headers.get("content-type", ""):
                    await response.aread()
                    try:
                        result = response.json()
                    except ValueError as exc:
                        raise RuntimeError(f"{self.label} at {self.base_url} returned invalid JSON.") from exc
                    self.validate_completion(result)
                    return result
                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise RuntimeError(f"{self.label} at {self.base_url} returned an invalid streaming event.") from exc
                    self.check_response_error(chunk)
                    if not isinstance(chunk, dict):
                        raise RuntimeError(f"{self.label} at {self.base_url} returned a malformed streaming event.")
                    prompt = chunk.get("prompt_progress")
                    if isinstance(prompt, dict):
                        total, processed, cache = prompt.get("total"), prompt.get("processed"), prompt.get("cache", 0)
                        if all(type(value) is int for value in (total, processed, cache)) and total > 0:
                            await progress({"type": "prompt_progress", "total": total,
                                            "processed": max(0, min(processed, total)), "cache": max(0, min(cache, total))})
                    if chunk.get("model"):
                        response_model = str(chunk["model"])
                    if isinstance(chunk.get("usage"), dict):
                        usage = chunk["usage"]
                    if isinstance(chunk.get("stats"), dict):
                        stats = chunk["stats"]
                    if chunk.get("system_fingerprint"):
                        system_fingerprint = str(chunk["system_fingerprint"])
                    choice = (chunk.get("choices") or [{}])[0]
                    if choice.get("finish_reason"):
                        finish_reason = str(choice["finish_reason"])
                    delta = choice.get("delta") or {}
                    role = delta.get("role") or role
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if reasoning:
                        await enter_phase("reasoning")
                        reasoning_parts.append(reasoning)
                        if time.monotonic() - last_reasoning_update >= 0.12:
                            await flush_reasoning()
                    content = delta.get("content")
                    if content:
                        # Preserve server fields exactly, as with non-streaming.
                        # Only interpret inline envelopes once the full response
                        # is available and quoted/code delimiters can be resolved.
                        content_parts.append(content)
                        await enter_phase("answer")
                    for item in delta.get("tool_calls") or []:
                        index = int(item.get("index") or 0)
                        target = tool_calls.setdefault(
                            index,
                            {"type": "function", "id": "", "function": {"name": "", "arguments": ""}},
                        )
                        if item.get("id"):
                            target["id"] = item["id"]
                        if item.get("type"):
                            target["type"] = item["type"]
                        function = item.get("function") or {}
                        if function.get("name"):
                            target["function"]["name"] += function["name"]
                        if function.get("name") or last_phase[0] != "tool_call":
                            await enter_phase("tool_call", target["function"]["name"])
                        if function.get("arguments"):
                            argument_parts.setdefault(index, []).append(function["arguments"])
        await flush_reasoning()
        if not finish_reason:
            raise LMStudioTransientError(f"{self.label} at {self.base_url}: response stream ended without a completion marker.")

        message: dict[str, Any] = {
            "role": role,
            "content": "".join(content_parts),
        }
        if reasoning_parts:
            message["reasoning_content"] = "".join(reasoning_parts)
        if tool_calls:
            for index, parts in argument_parts.items():
                tool_calls[index]["function"]["arguments"] = "".join(parts)
            message["tool_calls"] = [tool_calls[index] for index in sorted(tool_calls)]
        result: dict[str, Any] = {
            "choices": [{"message": message, "finish_reason": finish_reason or None}],
            "model": response_model or self.reported_model,
        }
        if usage:
            result["usage"] = usage
        if stats:
            result["stats"] = stats
        if system_fingerprint:
            result["system_fingerprint"] = system_fingerprint
        return result

    def raise_server_error(self, detail: str, status: int | None = None) -> None:
        token = self.settings.server_api_key.strip()
        if token:
            detail = detail.replace(token, "[redacted]")
        detail = detail[:800]
        prefix = f"{self.label} at {self.base_url}"
        if status is not None:
            prefix += f" (HTTP {status})"
        if is_context_lmstudio_detail(detail):
            raise LMStudioContextError(f"{prefix}: context window rejected. Check the context override in Settings. Server response: {detail}")
        transient = is_transient_lmstudio_detail(detail)
        if self.settings.model_provider == "openai":
            transient |= status in {408, 429, 500, 502, 503, 504}
            transient |= any(marker in detail.lower() for marker in ("engine died", "model_busy", "engine is starting", "next request restarts"))
        if transient:
            raise LMStudioTransientError(f"{prefix}: temporary prediction failure. Server response: {detail}")
        hint = ""
        if any(word in detail.lower() for word in ("image", "base64", "vision")):
            hint = " Check that the loaded model supports vision and accepts the attached image format."
        raise RuntimeError(f"{prefix}: {detail or 'The server rejected the request.'}{hint}")

    def raise_server_status(self, response: httpx.Response) -> None:
        if response.is_error:
            self.raise_server_error(response.text.strip() or response.reason_phrase, response.status_code)
        response.raise_for_status()

    def check_response_error(self, data: Any) -> None:
        if isinstance(data, dict) and data.get("error") is not None:
            error = data["error"]
            self.raise_server_error(json.dumps(error, ensure_ascii=False) if isinstance(error, dict) else str(error))

    def validate_completion(self, data: Any) -> None:
        self.check_response_error(data)
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict) or not isinstance(choices[0].get("message"), dict):
            raise RuntimeError(f"{self.label} at {self.base_url} returned no valid chat completion (missing choices/message).")

    async def mcp_web_search(self, query: str, max_results: int = 5) -> dict[str, Any]:
        self.require_lmstudio()
        model = await self.pick_model()
        plugin_id = self.settings.lmstudio_web_search_plugin.strip() or "mcp/web-search"
        prompt = (
            "Use the configured web-search MCP integration to search the web. "
            "Return concise JSON with a top-level results array. Each result should have title, url, and snippet. "
            f"Query: {query}\nMaximum results: {max_results}"
        )
        payload: dict[str, Any] = {
            "input": prompt,
            "integrations": [
                {
                    "type": "plugin",
                    "id": plugin_id,
                }
            ],
            "store": False,
            "temperature": 0,
        }
        if model:
            payload["model"] = model
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{self.api_root}/api/v1/chat",
                json=payload,
                headers=self.headers(),
            )
            response.raise_for_status()
            return response.json()


# Keep the existing import available for integrations using the original client name.
LMStudioClient = ModelClient
