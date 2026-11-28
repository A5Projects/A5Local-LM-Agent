"""Exercise a real browser and the full agent loop against a paced, local Strata fixture."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
import re
import socket
import sys
from unittest.mock import patch

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from playwright.async_api import async_playwright, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import config, db, main
from app.tools.workspace_tools import WorkspaceToolkit
from tests.test_skills import SkillsCase


@asynccontextmanager
async def serve(app):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", timeout_graceful_shutdown=2))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(.02)
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            await task


def chunk(delta=None, finish=None, **fields):
    return "data: " + json.dumps({
        "choices": [{"delta": delta or {}, "finish_reason": finish}], **fields,
    }) + "\n\n"


async def check_reader(browser, base):
    page = await browser.new_page(viewport={"width":420,"height":740})
    try:
        await page.goto(base, wait_until="networkidle")
        await page.evaluate("""() => {
            const host = document.createElement('main');
            document.body.replaceChildren(host);
            window.reader = LiveProgress.mount(host, document.scrollingElement, {});
            reader.update({type:'reasoning',text:'first line\\n'.repeat(200)});
        }""")
        details = page.locator(".live-reasoning")
        await details.locator("summary").click()
        body = details.locator(".reasoning-body")
        grip = details.locator(".thinking-grip")
        rect = await grip.bounding_box()
        await page.mouse.move(rect["x"]+rect["width"]/2, rect["y"]+4)
        await page.mouse.down()
        await page.mouse.move(rect["x"]+rect["width"]/2, rect["y"]+100, steps=6)
        await page.mouse.up()
        assert float(await page.evaluate("localStorage.liveThinkingHeight")) > 250
        await body.evaluate("n => n.scrollTop = 42")
        await page.evaluate("reader.update({type:'reasoning',text:'continued'})")
        await expect(body).to_contain_text("continued")
        assert await body.evaluate("n => n.scrollTop") == 42
        await page.evaluate("reader.update({type:'reasoning',text:'more text\\n'.repeat(12000)+'latest'})")
        await body.evaluate("n => n.scrollTop = n.scrollHeight")
        await expect(body).to_contain_text("latest")
        await page.evaluate("reader.update({type:'round_start',round:2})")
        await expect(details).to_be_visible()
        await expect(details).to_have_attribute("open", "")
        await page.evaluate("reader.stop()")
    finally:
        await page.close()


async def check(case):
    gates = {name: asyncio.Event() for name in ("prefill", "thinking", "args", "tool", "memo", "answer")}
    requests = []
    model = FastAPI()

    @model.get("/v1/models")
    async def models():
        return {"data": [{"id": "fixture", "object": "model", "status": {"value": "loaded"},
                          "meta": {"n_ctx": 131072}}]}

    @model.post("/v1/chat/completions")
    async def completions(request: Request):
        payload = await request.json()
        if not payload.get("stream"):
            assert "continuation memo" in payload["messages"][-1]["content"].lower(), "Unexpected nonstreaming request"
            await asyncio.wait_for(gates["memo"].wait(), 12)
            return {"choices": [{"message": {"role": "assistant", "content": "The fixture file was read."},
                                 "finish_reason": "stop"}]}
        assert payload.get("return_progress") is True
        requests.append(payload)
        number = len(requests)

        async def events():
            if number == 1:
                yield chunk(prompt_progress={"total": 16000, "processed": 8000, "cache": 4000, "time_ms": 230})
                await asyncio.wait_for(gates["prefill"].wait(), 12)
                yield chunk({"reasoning_content": "Checking the fixture file."})
                await asyncio.wait_for(gates["thinking"].wait(), 12)
                yield chunk({"tool_calls": [{"index": 0, "type": "function", "id": "read-1",
                                             "function": {"name": "read_file", "arguments": ""}}]})
                await asyncio.wait_for(gates["args"].wait(), 12)
                yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": '{"path":"sample.txt"}'}}]})
                yield chunk(finish="tool_calls")
            elif number == 2:
                yield chunk({"content": "Fixture read successfully."})
                await asyncio.wait_for(gates["answer"].wait(), 12)
                yield chunk(finish="stop")
            else:
                yield chunk({"reasoning_content": "Checking the interruption case."})
                if number == 3:
                    yield 'data: {"error":{"message":"Fixture prediction failure"}}\n\n'
                else:
                    await asyncio.sleep(12)  # Cancelled by the Stop button.
                return
            yield chunk(usage={"prompt_tokens": 5240, "completion_tokens": 32, "total_tokens": 5272})
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    execute = WorkspaceToolkit.execute

    async def paced_tool(self, name, args, *rest, **kwargs):
        if name == "read_file":
            await asyncio.wait_for(gates["tool"].wait(), 12)
        return await execute(self, name, args, *rest, **kwargs)

    (case.workspace / "sample.txt").write_text("Browser fixture", encoding="utf-8")
    async with serve(model) as upstream:
        config.update_settings({"model_provider": "openai", "openai_base_url": upstream + "/v1"})
        async with serve(main.app) as base, async_playwright() as p:
            browser = await p.chromium.launch(channel="msedge", headless=True)
            try:
                with patch.object(WorkspaceToolkit, "execute", paced_tool):
                    page = await browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda exc: errors.append(str(exc)))
                    await page.goto(base, wait_until="networkidle")
                    await page.locator("#messageInput").fill("Read sample.txt and report the result.")
                    await page.locator("#sendButton").click()
                    live = page.locator(".live-progress")
                    status = live.locator(".live-status")
                    await expect(status).to_contain_text(re.compile(r"(prompt|prefill)", re.I))
                    await expect(live).to_contain_text(re.compile(r"131[,.\s]?072|131[.]?1?k", re.I))
                    gates["prefill"].set()
                    await expect(status).to_contain_text("Thinking")
                    details = live.locator("details.live-reasoning")
                    await expect(details).not_to_have_attribute("open", "")
                    await details.locator("summary").click()
                    await expect(details).to_contain_text("Checking the fixture file.")
                    body = details.locator(".reasoning-body")
                    height = (await body.bounding_box())["height"]
                    await details.locator(".thinking-grip").press("ArrowDown")
                    resized = (await body.bounding_box())["height"]
                    assert resized > height
                    gates["thinking"].set()
                    await expect(status).to_contain_text(re.compile(r"prepar.*read_file", re.I))
                    await expect(details).to_have_attribute("open", "")
                    gates["args"].set()
                    await expect(status).to_contain_text("sample.txt")
                    await page.request.post(f"{base}/api/chats/{case.chat}/compact-context")
                    gates["tool"].set()
                    await expect(status).to_contain_text(re.compile(r"compact|rollover", re.I))
                    gates["memo"].set()
                    await expect(status).to_contain_text(re.compile(r"generat|writing|answer", re.I))
                    await expect(details).to_be_visible()
                    await expect(details).to_have_attribute("open", "")
                    await expect(body).to_contain_text("Checking the fixture file.")
                    assert (await body.bounding_box())["height"] == resized
                    await expect(live).to_contain_text(re.compile(r"rollover\s*#?\s*1", re.I))
                    gates["answer"].set()
                    await expect(page.locator("#messages")).to_contain_text("Fixture read successfully.")
                    await expect(page.locator(".live-status")).to_have_count(0)
                    message = db.list_messages(case.chat)[-1]
                    assert message["content"] == "Fixture read successfully."
                    assert [row["round"] for row in message["metadata"]["agent_trace"] if row.get("kind") != "context_rollover"] == [1, 2]
                    assert len(requests) == 2
                    await expect(page.locator(".run-usage").last).to_contain_text(re.compile(r"5[.,\s]?272"))
                    for prompt, expected in (("Exercise failure", "Fixture prediction failure"),
                                             ("Exercise stop", "Stopped.")):
                        await page.wait_for_function("!state.isGenerating")
                        await page.locator("#messageInput").fill(prompt)
                        await page.locator("#sendButton").click()
                        if expected == "Stopped.":
                            await expect(status).to_contain_text("Thinking")
                            await page.locator("#sendButton").click()
                        await expect(page.locator(".message.assistant").last).to_contain_text(expected)
                        await expect(page.locator(".run-usage").last).to_contain_text("Estimated input")
                        await page.reload(wait_until="networkidle")
                        saved = db.list_messages(case.chat)[-1]["metadata"]["activity"]
                        assert saved["status"] == "Thinking" and saved["context_snapshot"]["context_limit"] == 131072
                        await expect(page.locator(".run-usage").last).to_contain_text("Last activity")
                    assert not errors, errors
                    await check_reader(browser, base)
                    print("PASS: prefill, context, opt-in reasoning, tool preparation/execution, rollover, success, error and stop")
            finally:
                for event in gates.values():
                    event.set()
                await browser.close()


if __name__ == "__main__":
    case = SkillsCase()
    case.setUp()
    try:
        asyncio.run(check(case))
    finally:
        case.doCleanups()
