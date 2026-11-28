import asyncio
from pathlib import Path
import shutil
import unittest
from unittest.mock import AsyncMock, patch

from app.config import AppSettings
from app.local_web_mcp import LocalMCPError, PAGE_TOOL, SEARCH_TOOL, local_mcp_request
from app.tools.workspace_tools import WorkspaceToolkit, tool_schemas


@unittest.skipUnless(shutil.which("node"), "Node.js required for stdio fixture")
class LocalMCPTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = AppSettings(model_provider="openai", web_search_provider="local_mcp", allow_web_search=True,
                                    workspace_root=".", local_web_mcp_script=str(Path(__file__).parent / "fixtures" / "search_mcp.mjs"))

    async def test_discovery_search_and_bounded_page(self):
        result = await local_mcp_request(self.settings)
        self.assertEqual(set(result["tools"]), {SEARCH_TOOL, PAGE_TOOL})
        result = await local_mcp_request(self.settings, SEARCH_TOOL, {"query": "test", "limit": 3})
        self.assertIn("https://example.org", result["text"])
        result = await local_mcp_request(self.settings, PAGE_TOOL, {"url": "https://example.org"})
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["text"]), self.settings.local_web_mcp_max_chars)

    async def test_failure_and_unknown_tools(self):
        with self.assertRaisesRegex(LocalMCPError, "Fixture search failed"):
            await local_mcp_request(self.settings, SEARCH_TOOL, {"query": "error"})
        with self.assertRaisesRegex(LocalMCPError, "not enabled"):
            await local_mcp_request(self.settings, "arbitrary_tool")

    async def test_timeout_and_cancellation_clean_up_owned_process(self):
        import app.local_web_mcp as module
        real_popen = module.subprocess.Popen
        spawned = []
        def capture(*args, **kwargs):
            process = real_popen(*args, **kwargs)
            spawned.append(process)
            return process
        with patch.object(module.subprocess, "Popen", side_effect=capture):
            short = self.settings.model_copy(update={"local_web_mcp_timeout_seconds": 0.3})
            with self.assertRaisesRegex(LocalMCPError, "timed out"):
                await local_mcp_request(short, SEARCH_TOOL, {"query": "hang"})
            task = asyncio.create_task(local_mcp_request(self.settings, SEARCH_TOOL, {"query": "hang"}))
            await asyncio.sleep(0.3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(spawned)
        self.assertTrue(all(process.poll() is not None for process in spawned))

    async def test_provider_dispatch_and_tool_gates(self):
        with patch("app.tools.workspace_tools.db.add_log"), patch("app.tools.workspace_tools.db.active_workspace", return_value={"id": "test"}), patch("app.tools.workspace_tools.valyu_contents", new=AsyncMock()) as valyu:
            kit = WorkspaceToolkit(self.settings)
            result = await kit.execute("web_search", {"query": "test"})
            self.assertEqual(result["source"], "local_mcp")
            self.assertIn("Fixture", result["content"])
            result = await kit.execute("read_web_page", {"url": "https://example.org"})
            self.assertEqual(result["source"], "local_mcp")
            self.assertFalse((await kit.execute("extract_url_content", {"urls": ["https://example.org"]}))["ok"])
            valyu.assert_not_called()
        names = {t["function"]["name"] for t in tool_schemas(self.settings)}
        self.assertIn("read_web_page", names)
        self.assertNotIn("extract_url_content", names)
        self.settings.web_search_provider = "builtin_duckduckgo"
        self.assertNotIn("read_web_page", {t["function"]["name"] for t in tool_schemas(self.settings)})
        self.assertFalse((await kit.execute("read_web_page", {"url": "https://example.org"}))["ok"])


if __name__ == "__main__":
    unittest.main()
