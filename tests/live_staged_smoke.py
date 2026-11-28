"""Opt-in live harness smoke test; never collected by unittest discovery.

Run from the repository root: .venv/Scripts/python.exe -B tests/live_staged_smoke.py
Uses the saved server/model connection, isolated workspaces/DB, and bounded requests.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

from app import agent_loop, config, db
from app.lmstudio_client import ModelClient
from app.tools.workspace_tools import WorkspaceToolkit


class ObservedClient(ModelClient):
    def __init__(self, settings, output: Path, inject_missing_marker=False):
        super().__init__(settings)
        self.output = output
        self.requests = 0
        self.inject_missing_marker = inject_missing_marker
        self.injected = False

    async def chat_completion(self, messages, **kwargs):
        self.requests += 1
        if self.requests > 12:
            raise RuntimeError("Live smoke-test request budget reached (12 requests).")
        started = time.monotonic()
        print(f"{self.output.name}: model request {self.requests}", flush=True)
        response = await super().chat_completion(messages, **kwargs)
        original = deepcopy(response)
        message = response.get("choices", [{}])[0].get("message", {})
        content = message.get("content") or ""
        if self.inject_missing_marker and not self.injected and "<<<END_AGENT_FILE_CONTENT>>>" in content:
            message["content"] = content.replace("<<<END_AGENT_FILE_CONTENT>>>", "", 1)
            self.injected = True
            print("Injected test fault: removed one end marker after the real model response.", flush=True)
        record = {"response": response, "original_response": original,
                  "fault_injected": response != original, "elapsed_seconds": time.monotonic() - started}
        (self.output / f"response-{self.requests:02}.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        names = [c.get("function", {}).get("name") for c in message.get("tool_calls", [])]
        print(json.dumps({"request": self.requests, "seconds": round(record["elapsed_seconds"], 1),
                          "tools": names, "visible_chars": len(message.get("content") or ""),
                          "usage": response.get("usage", {})}), flush=True)
        return response


async def run_case(base, output: Path, name: str, seed: str, path: str, plan: str, prompt: str, inject=False):
    case = output / name
    case.mkdir()
    workspace = case / "workspace"
    workspace.mkdir()
    settings = base.model_copy(update={
        "workspace_root": str(workspace), "active_mode": "build", "confirm_writes": False,
        "allow_delete": False, "allow_web_search": False, "allow_browser_tools": False,
        "allow_image_tools": False, "allow_execution_tools": False, "extra_system_prompt_enabled": False,
        "max_tool_rounds": 12, "agent_completion_token_limit": 8192, "staged_completion_token_limit": 8192,
    })
    with patch("app.db.load_settings", return_value=settings):
        registered = db.create_workspace(str(workspace), name)
        chat = db.create_chat(name, registered["id"])
        toolkit = WorkspaceToolkit(settings, chat["id"])
        sid = toolkit.start_file_write({"path": path, "plan": plan})["session_id"]
        chunk = max(500, settings.max_write_chunk_chars)
        for start in range(0, len(seed), chunk):
            result = toolkit.append_file_chunk({"session_id": sid, "content": seed[start:start + chunk], "literal": True})
            if not result.get("ok"):
                raise RuntimeError(result)
        client = ObservedClient(settings, case, inject)
        async def progress(event):
            if event.get("type") == "status":
                print(f"{name}: {event.get('text')}", flush=True)
        started = time.monotonic()
        try:
            with patch("app.agent_loop.ModelClient", return_value=client):
                result = await asyncio.wait_for(agent_loop.run_agent(chat["id"], prompt, [], settings, progress), 600)
        except Exception as exc:
            result = {"test_error": str(exc) or type(exc).__name__}
        (case / "run.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        tools = [(item["tool"], bool(item["result"].get("ok"))) for item in result.get("tool_log", [])]
        summary = {"case": name, "elapsed_seconds": round(time.monotonic() - started, 1),
                   "requests": client.requests, "fault_injected": client.injected, "tools": tools,
                   "final": result.get("assistant"), "error": result.get("test_error"),
                   "destination_exists": (workspace / path).exists(), "workspace": str(workspace)}
        if (workspace / path).exists():
            text = (workspace / path).read_text(encoding="utf-8")
            summary["bytes"] = (workspace / path).stat().st_size
            if path.endswith(".html"):
                scripts = re.findall(r"<script\b[^>]*>([\s\S]*?)</script>", text, re.I)
                summary["checks"] = {
                    "single_script": len(scripts) == 1,
                    "single_document_end": text.lower().count("</html>") == 1,
                    "preserved_records": all(line in text for line in seed.splitlines() if line.startswith("// fixture-note-")),
                    "title_changed": "<title>Probe verified</title>" in text,
                    "function_in_script": len(scripts) == 1 and "resultLabel" in scripts[0],
                    "used_draft_repair": any(name == "patch_staged_file" and ok for name, ok in tools),
                }
                node = shutil.which("node")
                if node and scripts:
                    check = subprocess.run([node, "--check", "-"], input=scripts[0], text=True, capture_output=True, timeout=15)
                    summary["checks"]["javascript_syntax"] = check.returncode == 0
                    summary["syntax_error"] = check.stderr[:1500]
            else:
                try:
                    compile(text, str(workspace / path), "exec")
                    valid = True
                except SyntaxError:
                    valid = False
                summary["checks"] = {
                    "python_syntax": valid,
                    "base_preserved": text.startswith(seed),
                    "function_present": "def total_with_tax(" in text,
                    "used_response_recovery": any(name == "recover_staged_response" and ok for name, ok in tools),
                    "fault_was_injected": client.injected,
                }
        (case / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(summary, ensure_ascii=False), flush=True)
        return summary


async def main():
    base = config.load_settings()
    saved_settings_hash = hashlib.sha256(config.SETTINGS_PATH.read_bytes()).hexdigest()
    original_settings_path = config.SETTINGS_PATH
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = ROOT / "data" / "live-harness-tests" / f"{stamp}-{uuid.uuid4().hex[:6]}"
    output.mkdir(parents=True)
    print(f"RESULT_DIRECTORY={output}", flush=True)
    config.DATA_DIR = output
    config.DEFAULT_WORKSPACE = output / "bootstrap"
    config.SETTINGS_PATH = output / "settings.json"
    # Never persist copied connection credentials in test artifacts.
    config.save_settings(config.AppSettings(workspace_root=str(config.DEFAULT_WORKSPACE)))
    db.DB_PATH = output / "agent.db"
    db.init_db()
    seed = ('<!doctype html>\n<html><head><title>Probe draft</title></head>\n'
            '<body><output id="result"></output>\n<script>\nconst BASE = 40;\n'
            + "".join(f"// fixture-note-{i:04}: preserve this existing line in the unfinished draft.\n" for i in range(1200))
            + '</script>\n</body>\n</html>\n')
    summaries = []
    summaries.append(await run_case(base, output, "large-draft-repair", seed, "probe.html",
        "Existing BASE and fixture-note records must survive. Repair premature closing tags, then append resultLabel and output initialization, then close/finalize once.",
        "Continue the existing unfinished probe.html draft, without rewriting/regenerating its existing content. "
        "It has premature closing script/body/html tags. Repair that structure, change its title from Probe draft to Probe verified, "
        "and add function resultLabel() returning 'Result: ' followed by BASE + 2. Set the existing output element's textContent using that function. "
        "Preserve every fixture-note comment exactly. Close the document once, finalize, and read the saved file to check it. "
        "Keep this small; no libraries, styling, extra features, or extra files. Execution/browser tools are intentionally disabled; do not claim browser testing."))
    summaries.append(await run_case(base, output, "missing-marker-recovery", "TAX_RATE = 0.2\n\n", "totals.py",
        "Preserve TAX_RATE. Append total_with_tax(amount), then finalize. Recover retained source if transfer framing fails.",
        "Continue the unfinished totals.py draft. Keep TAX_RATE and append total_with_tax(amount), returning round(amount * (1 + TAX_RATE), 2). "
        "Add a simple assertion that total_with_tax(10) equals 12.0. Finalize and read the saved file. "
        "If a transfer-formatting failure occurs, inspect the retained response and reuse its valid source rather than regenerating it. "
        "No extra features or files. Keep the final answer short and distinguish inspection from execution.", inject=True))
    report = {"model": base.request_model or "server default", "provider": base.model_provider,
              "settings_unchanged": hashlib.sha256(original_settings_path.read_bytes()).hexdigest() == saved_settings_hash,
              "cases": summaries}
    (output / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"FINAL_REPORT={output / 'summary.json'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
