from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import HTTPException

from app import main
from app.config import AppSettings
from app.security import redact_tool_error
from app.tools.workspace_tools import WorkspaceToolkit, builtin_duckduckgo_search, tool_schemas
from app.workspace.sandbox import WorkspaceError


REAL_CLIENT = httpx.AsyncClient


class WebSearchRoutingTests(unittest.IsolatedAsyncioTestCase):
    def settings(self, **overrides):
        values = dict(model_provider="openai", allow_web_search=True, web_search_provider="builtin_duckduckgo",
                      workspace_root=".", valyu_api_key="val_private-test-secret")
        values.update(overrides)
        return AppSettings(**values)

    def transport(self, handler):
        return patch("app.tools.workspace_tools.httpx.AsyncClient",
                     side_effect=lambda **kwargs: REAL_CLIENT(transport=httpx.MockTransport(handler), **kwargs))

    async def test_duckduckgo_ignores_saved_adapter_and_never_calls_valyu(self):
        requests = []
        def handler(request):
            requests.append(request)
            self.assertEqual(request.url.host, "html.duckduckgo.com")
            self.assertNotIn("authorization", request.headers)
            self.assertNotIn("x-api-key", request.headers)
            return httpx.Response(200, text='<a class="result__a" href="https://example.org/page">Example</a><a class="result__snippet">A result.</a>')
        settings = self.settings(web_search_endpoint="https://mcp.valyu.ai/mcp?valyuApiKey=unused-secret")
        with self.transport(handler), patch("app.tools.workspace_tools.db.add_log") as log, patch("app.tools.workspace_tools.db.active_workspace", return_value={"id": "test"}):
            kit = WorkspaceToolkit(settings)
            result = await kit.execute("web_search", {"query": "example"})
            self.assertTrue(result["ok"])
            self.assertEqual(result["source"], "builtin_duckduckgo")
            self.assertEqual(result["results"][0]["url"], "https://example.org/page")
            self.assertEqual(result["results"][0]["snippet"], "A result.")
            self.assertNotIn("private-test-secret", str(log.call_args))
            rejected = await kit.execute("extract_url_content", {"urls": ["https://example.org"]})
            self.assertFalse(rejected["ok"])
            self.assertEqual(len(requests), 1)
            self.assertEqual(kit.valyu_calls, 0)

    def test_tool_visibility_follows_selected_provider_and_enable_switch(self):
        for provider in ("builtin_duckduckgo", "http_adapter", "lmstudio_mcp", "valyu"):
            with self.subTest(provider=provider):
                settings = self.settings(web_search_provider=provider)
                names = {x["function"]["name"] for x in tool_schemas(settings)}
                self.assertEqual("extract_url_content" in names, provider == "valyu")
                settings.allow_web_search = False
                names = {x["function"]["name"] for x in tool_schemas(settings)}
                self.assertFalse({"web_search", "extract_url_content"} & names)

    async def test_bad_adapter_urls_are_blocked_before_network_and_do_not_leak(self):
        for endpoint in ("https://mcp.valyu.ai/mcp?valyuApiKey=adapter-secret",
                         "https://example.org/search?api_key=adapter-secret",
                         "https://user:adapter-secret@example.org/search"):
            with self.subTest(endpoint=endpoint), patch("app.tools.workspace_tools.httpx.AsyncClient") as client:
                result = await WorkspaceToolkit(self.settings(web_search_provider="http_adapter", web_search_endpoint=endpoint)).execute("web_search", {"query": "test"})
                self.assertFalse(result["ok"])
                self.assertNotIn("adapter-secret", str(result))
                client.assert_not_called()

    async def test_settings_reject_mcp_adapter_before_saving(self):
        with patch("app.main.load_settings", return_value=self.settings()), patch("app.main.update_settings") as save:
            with self.assertRaises(HTTPException) as caught:
                await main.save_settings(main.SettingsPayload(web_search_provider="http_adapter", web_search_endpoint="https://mcp.valyu.ai/mcp?valyuApiKey=adapter-secret"))
            self.assertEqual(caught.exception.status_code, 400)
            self.assertNotIn("adapter-secret", caught.exception.detail)
            save.assert_not_called()

    def test_redaction_survives_malformed_saved_endpoint(self):
        result = redact_tool_error(RuntimeError("val_private-test-secret"), self.settings(web_search_endpoint="https://[invalid"))
        self.assertEqual(result, "[REDACTED]")

    async def test_valyu_uses_header_and_sanitizes_http_error_before_tool_result(self):
        settings = self.settings(web_search_provider="valyu")
        def handler(request):
            self.assertEqual(request.url.host, "api.valyu.ai")
            self.assertEqual(request.headers["x-api-key"], settings.valyu_api_key)
            self.assertNotIn(settings.valyu_api_key, str(request.url))
            return httpx.Response(401)
        with self.transport(handler):
            result = await WorkspaceToolkit(settings).execute("extract_url_content", {"urls": ["https://example.org"]})
        self.assertFalse(result["ok"])
        self.assertNotIn(settings.valyu_api_key, str(result))

    async def test_exception_echoed_credentials_are_redacted(self):
        settings = self.settings(web_search_endpoint="https://example.org/?valyuApiKey=adapter%2Fsecret")
        error = RuntimeError("https://example.org/?valyuApiKey=adapter%2Fsecret&access_token=redirect-secret val_private-test-secret")
        with patch("app.tools.workspace_tools.builtin_duckduckgo_search", new=AsyncMock(side_effect=error)):
            result = await WorkspaceToolkit(settings).execute("web_search", {"query": "test"})
        for secret in ("adapter%2Fsecret", "redirect-secret", settings.valyu_api_key):
            self.assertNotIn(secret, result["error"])
        self.assertIn("[REDACTED]", result["error"])

    async def test_duckduckgo_challenge_and_changed_markup_are_not_success(self):
        for status, body in ((202, '<form id="challenge-form"></form>'), (200, '<script src="anomaly.js"></script>'), (200, '<html>Unexpected page</html>')):
            with self.subTest(status=status, body=body), self.transport(lambda request: httpx.Response(status, text=body)):
                with self.assertRaises(WorkspaceError):
                    await builtin_duckduckgo_search("test")

    async def test_real_no_results_is_valid(self):
        with self.transport(lambda request: httpx.Response(200, text='<div class="no-results">No results found</div>')):
            self.assertEqual(await builtin_duckduckgo_search("test"), {"results": []})

    async def test_network_failure_identifies_duckduckgo_without_fallback(self):
        def handler(request):
            raise httpx.ConnectError("All connection attempts failed", request=request)
        with self.transport(handler):
            result = await WorkspaceToolkit(self.settings()).execute("web_search", {"query": "test"})
        self.assertFalse(result["ok"])
        self.assertIn("DuckDuckGo", result["error"])
        self.assertIn("No other search provider was used", result["error"])


if __name__ == "__main__":
    unittest.main()
