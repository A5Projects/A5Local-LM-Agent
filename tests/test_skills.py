from __future__ import annotations

import asyncio
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from app import config, db, skills, skill_imports
from app.config import AppSettings
from app.skill_runtime import SkillRuntime, run_helper
from app.tools.workspace_tools import WorkspaceToolkit, execute_mutation, preview_mutation
from app.workspace.sandbox import WorkspaceError, WorkspaceSandbox


class SkillsCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.data = self.root / "data"
        self.data.mkdir()
        self.patches = [patch.object(config, "DATA_DIR", self.data), patch.object(config, "DEFAULT_WORKSPACE", self.workspace),
                        patch.object(config, "SETTINGS_PATH", self.data / "settings.json"), patch.object(db, "DB_PATH", self.data / "agent.db"),
                        patch.object(db, "DEFAULT_WORKSPACE", self.workspace), patch.object(Path, "home", return_value=self.home)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        db.init_db()
        skills.ensure_tables()
        self.ws = db.create_workspace(str(self.workspace), "Skills test")
        self.chat = db.create_chat("Skills test", self.ws["id"])["id"]
        self.settings = AppSettings(workspace_root=str(self.workspace), python_interpreter=sys.executable,
                                    allow_execution_tools=True, confirm_writes=False, model_context_tokens=100000)
        config.save_settings(self.settings)

    def make_skill(self, name="example", body="Follow the UNIQUE_SKILL_RULE.", extra="", parent=None):
        parent = parent or self.workspace / ".agents/skills"
        folder = parent / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: A test skill\n{extra}---\n{body}\n", encoding="utf-8")
        return folder

    def trusted(self, folder=None):
        folder = folder or self.make_skill()
        skills.save_source(str(folder.parent), True)
        return skills.SkillRegistry(str(self.workspace)), folder

    def runtime(self, body="test"):
        prompt = db.add_message(self.chat, "user", body)
        return SkillRuntime(self.settings, self.chat, prompt["id"], "test-run")

    def test_discovery_trust_precedence_and_diagnostics(self):
        local = self.make_skill()
        self.make_skill(parent=self.workspace / ".claude/skills")
        self.make_skill(parent=self.home / ".agents/skills")
        self.make_skill(parent=self.home / ".claude/skills")
        bad = self.make_skill("broken")
        (bad / "SKILL.md").write_text("---\nname: [broken\n---\ntext")
        registry = skills.SkillRegistry(str(self.workspace))
        self.assertEqual(len(registry.items), 4)
        self.assertEqual(len(registry.errors), 1)
        self.assertFalse(registry.catalog())
        skills.save_source(str(local.parent), True)
        registry = skills.SkillRegistry(str(self.workspace))
        self.assertEqual(registry.get("example")["root"], str(local.resolve()))
        self.assertEqual(sum(bool(i["shadowed_by"]) for i in registry.items.values()), 3)
        skills.preference(skills.path_id(local), False)
        self.assertFalse(skills.SkillRegistry(str(self.workspace)).catalog())

    def test_fallback_flags_arguments_and_unsupported(self):
        folder = self.make_skill(body="$ARGUMENTS | $0 | $ARGUMENTS[1] | ${CLAUDE_SKILL_DIR}", extra="disable-model-invocation: yes\n")
        registry, _ = self.trusted(folder)
        self.assertFalse(registry.catalog())
        with self.assertRaisesRegex(WorkspaceError, "invocation"):
            registry.get("example", "auto")
        args = '"C:\\some folder\\test.txt" hello'
        text = skills.expand_arguments(registry.get("example", "explicit"), args)
        self.assertIn("C:\\some folder\\test.txt", text)
        self.assertIn(" | hello | ", text)
        self.assertIn(str(folder.resolve()), text)
        (folder / "SKILL.md").write_text("Just a useful opening description.\nDo the work.")
        self.assertEqual(skills.parse_skill(folder)["name"], "example")
        for extension in ["hooks: {Stop: command}\n", "context: fork\n", "disallowed-tools: Bash\n"]:
            item = self.make_skill(extra=extension)
            self.assertTrue(skills.parse_skill(item)["blocked"])
        self.assertTrue(skills.parse_skill(self.make_skill(body="Use !`echo danger`"))["blocked"])
        self.assertTrue(skills.parse_skill(self.make_skill(extra="model: opus\nallowed-tools: Bash\n"))["warnings"])
        with self.assertRaises(ValueError):
            skills.parse_skill(self.make_skill(extra="metadata: &a {recursive: *a}\n"))

    def test_explicit_parsing_only_at_start(self):
        self.assertEqual(len(skills.explicit_invocations("/example one\n/second two\nDo things")), 2)
        self.assertFalse(skills.explicit_invocations("Text\n/example"))
        self.assertFalse(skills.explicit_invocations("```\n/example\n```"))

    def test_resource_bounds_paging_image_and_workspace_sandbox_unchanged(self):
        registry, folder = self.trusted()
        ref = folder / "references"
        ref.mkdir()
        (ref / "guide.md").write_text("abcdefghij")
        from PIL import Image
        Image.new("RGB", (20, 20), "red").save(folder / "sample.png")
        runtime = self.runtime()
        with self.assertRaisesRegex(WorkspaceError, "Activate"):
            runtime.read("example", "references/guide.md")
        runtime.activate("example")
        runtime.settings = self.settings.model_copy(update={"max_file_bytes": 4})
        self.assertEqual(runtime.read("example", "references/guide.md", 4)["content"], "efgh")
        self.assertEqual(runtime.read("example", "sample.png")["kind"], "image")
        self.assertTrue(runtime.image("example", "sample.png")["data_url"].startswith("data:image/"))
        self.assertEqual(runtime.read("example", ".", page=2)["items"], [])
        for path in ["../outside", str(self.data), "C:/outside", "references/../../outside"]:
            with self.assertRaises(WorkspaceError):
                runtime.read("example", path)
        with self.assertRaises(WorkspaceError):
            WorkspaceSandbox(self.workspace).resolve(self.home)
        outside = self.root / "outside.txt"
        outside.write_text("secret")
        link = folder / "escape.txt"
        try:
            link.symlink_to(outside)
        except OSError:
            return
        with self.assertRaises(WorkspaceError):
            runtime.read("example", "escape.txt")

    def test_restart_refresh_disable_and_deduplication(self):
        registry, folder = self.trusted()
        runtime = self.runtime()
        runtime.activate("example", "first")
        runtime.activate("example", "first")
        with db.connect() as conn:
            self.assertEqual(conn.execute("select count(*) from skill_events").fetchone()[0], 1)
        self.assertEqual(len(self.runtime().active), 1)
        self.make_skill(body="Updated instruction.")
        updated = self.runtime()
        self.assertIn("Updated instruction.", updated.section())
        self.assertTrue(updated.notices)
        skills.preference(skills.path_id(folder), False)
        disabled = self.runtime()
        self.assertFalse(disabled.active)
        self.assertTrue(disabled.notices)

    def test_branch_clone_rerun_and_log_retention(self):
        registry, folder = self.trusted()
        first = db.add_message(self.chat, "user", "first")
        skills.activate(registry, self.chat, "example", "first", "explicit", first["id"], "first-run")
        answer = db.add_message(self.chat, "assistant", "first answer")
        later = db.add_message(self.chat, "user", "later")
        skills.activate(registry, self.chat, "example", "later", "auto", later["id"], "later-run")
        db.add_message(self.chat, "assistant", "later answer")
        branch = db.branch_chat(self.chat, answer["id"])["chat"]["id"]
        self.assertEqual(skills.active_skills(branch)[0]["arguments"], "first")
        clone = db.clone_chat(self.chat)["chat"]["id"]
        self.assertEqual(skills.active_skills(clone)[0]["arguments"], "later")
        skills.remove(clone, skills.path_id(folder))
        self.assertTrue(skills.active_skills(self.chat))
        db.prepare_rerun(self.chat, later["id"])
        self.assertEqual(skills.active_skills(self.chat)[0]["arguments"], "first")
        self.assertGreaterEqual(len(db.list_logs(chat_id=self.chat)), 2)
        db.delete_message(first["id"])
        self.assertFalse(skills.active_skills(self.chat))

    def test_copy_resource_approval_backup_and_race_checks(self):
        _, folder = self.trusted()
        (folder / "template.bin").write_bytes(b"\x00asset\xff")
        runtime = self.runtime()
        runtime.activate("example")
        toolkit = WorkspaceToolkit(self.settings, self.chat)
        toolkit.skill_runtime = runtime
        target = self.workspace / "output.bin"
        target.write_bytes(b"old")
        toolkit.settings.confirm_writes = True
        result = asyncio.run(toolkit.execute("copy_skill_resource", {"skill_id": "example", "path": "template.bin", "destination": "output.bin"}, self.chat))
        self.assertTrue(result["pending"])
        self.assertEqual(target.read_bytes(), b"old")
        payload = result["pending_action"]["payload"]
        self.assertTrue(preview_mutation(self.settings, "copy_skill_resource", payload)["ok"])
        done = execute_mutation(self.settings, "copy_skill_resource", payload, self.chat)
        self.assertEqual(target.read_bytes(), b"\x00asset\xff")
        self.assertTrue(done["backup"])
        with self.assertRaisesRegex(WorkspaceError, "Destination changed"):
            execute_mutation(self.settings, "copy_skill_resource", payload, self.chat)

    def test_import_preview_install_update_uninstall_preserves_edits(self):
        folder = self.make_skill(parent=self.root / "source")
        (folder / "asset.dat").write_bytes(b"asset")
        preview = skill_imports.preview(str(self.workspace), local_path=str(folder.parent))
        self.assertFalse((self.workspace / ".agents/skills/example").exists())
        result = skill_imports.install(str(self.workspace), preview["token"], ["0"], "workspace")
        identifier = result["installed"][0]
        registry = skills.SkillRegistry(str(self.workspace))
        self.assertTrue(registry.get(identifier)["trusted"])
        target = self.workspace / ".agents/skills/example"
        self.assertEqual((target / "asset.dat").read_bytes(), b"asset")
        with self.assertRaisesRegex(WorkspaceError, "replacement"):
            skill_imports.install(str(self.workspace), preview["token"], ["0"], "workspace")
        (target / "asset.dat").write_bytes(b"user edit")
        with self.assertRaisesRegex(WorkspaceError, "changed"):
            skill_imports.uninstall(registry, identifier)
        skill_imports.install(str(self.workspace), preview["token"], ["0"], "workspace", replace=True)
        self.assertTrue(list(skill_imports.cache_root().glob("backup-*")))
        (target / "node_modules").mkdir()
        (target / "node_modules/user-data").write_text("not ours")
        with self.assertRaisesRegex(WorkspaceError, "changed"):
            skill_imports.uninstall(registry, identifier)
        (target / "node_modules/user-data").unlink()
        (target / "node_modules").rmdir()
        self.assertTrue(skill_imports.uninstall(registry, identifier)["ok"])
        self.assertTrue(folder.exists())

    def archive(self, members):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            for name, content in members:
                z.writestr(name, content)
        return buffer.getvalue()

    def test_archive_formats_and_security(self):
        valid = self.archive([("example/SKILL.md", "---\nname: example\ndescription: test\n---\nUse me"), ("example/assets/a.txt", "yes")])
        preview = skill_imports.preview(str(self.workspace), archive=valid)
        skill_imports.install(str(self.workspace), preview["token"], ["0"], "user")
        self.assertTrue((self.home / ".agents/skills/example/assets/a.txt").exists())
        for bad in ["../escape", "C:/outside", "example/CON", "example/trailing.", "example/alternate:stream"]:
            with self.subTest(path=bad), self.assertRaises(WorkspaceError):
                skill_imports.preview(str(self.workspace), archive=self.archive([(bad, "bad")]))
        symlink = zipfile.ZipInfo("example/link")
        symlink.create_system = 3
        symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
        with self.assertRaises(WorkspaceError):
            skill_imports.preview(str(self.workspace), archive=self.archive([(symlink, "../../secret")]))
        with patch.object(skill_imports, "MAX_EXPANDED", 5), self.assertRaises(WorkspaceError):
            skill_imports.preview(str(self.workspace), archive=valid)

    def test_helpers_execution_caps_timeout_and_missing_dependencies(self):
        self.settings.execution_mode = "trusted"
        _, folder = self.trusted()
        script = folder / "helper.py"
        script.write_text("import sys\nprint('x'*6000)\nprint('stderr', file=sys.stderr)\nsys.exit(3)\n")
        self.settings.execution_max_output_chars = 1000
        runtime = self.runtime()
        runtime.activate("example")
        toolkit = WorkspaceToolkit(self.settings, self.chat)
        toolkit.skill_runtime = runtime
        async def execute():
            return await toolkit.execute("run_skill_script", {"skill_id": "example", "path": "helper.py", "args": []}, self.chat)
        result = asyncio.run(execute())
        self.assertEqual(result["exit_code"], 3)
        self.assertEqual(result["stderr"].strip(), "stderr")
        self.assertTrue(result["stdout_truncated"])
        self.assertEqual(len(result["stdout"]), 1000)
        script.write_text("import module_that_does_not_exist_for_skill_test")
        self.assertIn("ModuleNotFoundError", asyncio.run(execute())["stderr"])
        script.write_text("import time\ntime.sleep(30)")
        self.settings.execution_timeout_seconds = 1
        self.assertTrue(asyncio.run(execute())["timed_out"])
        self.settings.allow_execution_tools = False
        self.assertNotIn("run_skill_script", [s["function"]["name"] for s in runtime.schemas()])
        self.assertIn("disabled", asyncio.run(execute())["error"])

    def test_node_helper_and_cancel(self):
        self.settings.execution_mode = "trusted"
        node = shutil.which("node")
        if not node:
            self.skipTest("Node not installed")
        script = self.workspace / "helper.cjs"
        script.write_text("console.log(process.cwd()); console.log(process.argv.slice(2).join('|'))")
        result = asyncio.run(run_helper([node, str(script), "a b", ";not-shell"], self.settings))
        self.assertTrue(result["ok"])
        self.assertIn("a b|;not-shell", result["stdout"])
        marker = self.workspace / "too-late.txt"
        script.write_text(f"setTimeout(()=>require('fs').writeFileSync({json.dumps(str(marker))},'bad'),1000)")
        async def cancel():
            task = asyncio.create_task(run_helper([node, str(script)], self.settings))
            await asyncio.sleep(.15)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.sleep(1.1)
        asyncio.run(cancel())
        self.assertFalse(marker.exists())

    def test_explicit_and_automatic_agent_activation(self):
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, answer, call
        self.trusted()
        client = ScriptedClient([answer("Done")])
        with patch("app.agent_loop.ModelClient", return_value=client):
            asyncio.run(run_agent(self.chat, "/example first", [], self.settings))
        system = client.calls[0][0][0]["content"]
        self.assertEqual(system.count("UNIQUE_SKILL_RULE"), 1)
        self.assertIn("Invocation arguments: first", system)
        followup = ScriptedClient([answer("Follow-up")])
        with patch("app.agent_loop.ModelClient", return_value=followup):
            asyncio.run(run_agent(self.chat, "Keep going", [], self.settings))
        self.assertEqual(followup.calls[0][0][0]["content"].count("UNIQUE_SKILL_RULE"), 1)
        skills.remove(self.chat, skills.active_skills(self.chat)[0]["id"])
        client = ScriptedClient([answer(calls=[call("activate_skill", {"skill_id": "example"})]), answer("Done")])
        with patch("app.agent_loop.ModelClient", return_value=client):
            asyncio.run(run_agent(self.chat, "Use the relevant test skill", [], self.settings))
        self.assertNotIn("UNIQUE_SKILL_RULE", client.calls[0][0][0]["content"])
        self.assertEqual(client.calls[1][0][0]["content"].count("UNIQUE_SKILL_RULE"), 1)

    def test_helper_cleans_children_after_parent_exits(self):
        self.settings.execution_mode = "trusted"
        marker = self.workspace / "orphan.txt"
        child = f"import time; from pathlib import Path; time.sleep(2); Path({str(marker)!r}).write_text('bad')"
        parent = f"import subprocess,sys,time; time.sleep(.1); subprocess.Popen([sys.executable, '-c', {child!r}])"
        self.settings.execution_timeout_seconds = 1
        async def exercise():
            result = await run_helper([sys.executable, "-c", parent], self.settings)
            self.assertTrue(result["timed_out"])
            await asyncio.sleep(1.5)
        asyncio.run(exercise())
        self.assertFalse(marker.exists())

    def test_staged_skill_images_are_attached(self):
        from PIL import Image
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, answer, call, ContextContinuationTests
        _, folder = self.trusted()
        Image.new("RGB", (32, 32), "red").save(folder / "reference.png")
        def finish(messages, kwargs):
            self.assertTrue(any(p.get("type") == "image_url" for m in messages if isinstance(m.get("content"), list) for p in m["content"]))
            sid = ContextContinuationTests.session_from(messages)
            return answer(f'<<<AGENT_FILE_CONTENT session_id="{sid}" finish="true">>>\nfinished\n<<<END_AGENT_FILE_CONTENT>>>')
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "out.txt"})]),
            answer(calls=[call("read_skill_resource", {"skill_id": "example", "path": "reference.png"})]),
            finish, answer("Done"),
        ])
        with patch("app.agent_loop.ModelClient", return_value=client):
            asyncio.run(run_agent(self.chat, "/example\nCreate the file", [], self.settings))
        self.assertEqual((self.workspace / "out.txt").read_text().strip(), "finished")

    def test_no_trusted_skills_means_no_extra_tools(self):
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, answer
        self.make_skill()
        client = ScriptedClient([answer("Done")])
        with patch("app.agent_loop.ModelClient", return_value=client):
            asyncio.run(run_agent(self.chat, "Hello", [], self.settings))
        names = [s["function"]["name"] for s in client.calls[0][1]["tools"]]
        self.assertNotIn("activate_skill", names)
        self.assertNotIn("UNIQUE_SKILL_RULE", client.calls[0][0][0]["content"])

    def test_skills_survive_staged_writes_and_two_rollovers(self):
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, ContextContinuationTests, answer, call
        self.trusted()
        def block(text, finish):
            def step(messages, kwargs):
                self.assertEqual(messages[0]["content"].count("UNIQUE_SKILL_RULE"), 1)
                names = [t["function"]["name"] for t in kwargs["tools"]]
                self.assertIn("read_skill_resource", names)
                self.assertNotIn("run_skill_script", names)
                sid = ContextContinuationTests.session_from(messages)
                return answer(f'<<<AGENT_FILE_CONTENT session_id="{sid}" finish="{str(finish).lower()}">>>\n{text}<<<END_AGENT_FILE_CONTENT>>>')
            return step
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "page.html"})]),
            block("<!DOCTYPE html>\n<html>\n", False), block("</html>\n", True), answer("Done"),
        ], pressure_at={1, 2})
        with patch("app.agent_loop.ModelClient", return_value=client):
            result = asyncio.run(run_agent(self.chat, "/example\nCreate a page", [], self.settings))
        self.assertEqual(client.memos, 2)
        self.assertEqual(result["assistant"], "Done")
        self.assertTrue((self.workspace / "page.html").is_file())
        self.assertEqual(len(skills.active_skills(self.chat)), 1)
        normal = [m for m, _ in client.calls if "Create a concise continuation memo" not in str(m[-1].get("content"))]
        self.assertTrue(all(m[0]["content"].count("UNIQUE_SKILL_RULE") == 1 for m in normal))

    def test_oversize_protected_skills_fail_before_model_call(self):
        from app.agent_loop import run_agent
        from tests.test_context_continuation import ScriptedClient, answer
        self.trusted()
        client = ScriptedClient([answer("Must not run")])
        async def small_capacity(_=None):
            return {"context_limit": 8192, "prompt_budget": 4000, "source": "test"}
        client.context_capacity = small_capacity
        self.settings.context_rollover_enabled = False
        with patch("app.agent_loop.ModelClient", return_value=client), self.assertRaisesRegex(WorkspaceError, "No skill instructions were truncated"):
            asyncio.run(run_agent(self.chat, "/example", [], self.settings))
        self.assertEqual(client.calls, [])

    def test_github_import_is_pinned_and_does_not_execute(self):
        import httpx
        sha = "a" * 40
        archive = self.archive([(f"repo-{sha}/skills/example/SKILL.md", "# Example\nUse this guide"),
                                (f"repo-{sha}/skills/example/helper.py", "raise RuntimeError('DO NOT RUN')")])
        seen = []
        def handle(request):
            seen.append(str(request.url))
            if request.url.host == "codeload.github.com":
                return httpx.Response(200, content=archive)
            if request.url.path.endswith("/commits/main/skills/example") or request.url.path.endswith("/commits/main/skills"):
                return httpx.Response(404)
            return httpx.Response(200, json={"sha": sha})
        real_client = httpx.Client
        with patch.object(skill_imports.httpx, "Client", side_effect=lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs)):
            result = skill_imports.preview(str(self.workspace), url="https://github.com/test/repo/tree/main/skills/example")
        self.assertEqual(result["provenance"]["revision"], sha)
        self.assertEqual(len(result["items"]), 1)
        self.assertTrue(any(sha in url and "codeload" in url for url in seen))
        self.assertFalse((self.workspace / ".agents/skills").exists())

    def test_api_control_approval_activation_and_settings(self):
        import httpx
        from fastapi import FastAPI
        from app.skill_api import router
        folder = self.make_skill()
        app = FastAPI()
        app.include_router(router({}))
        async def exercise():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1)), base_url="http://test") as client:
                self.assertEqual((await client.get("/api/skills")).status_code, 403)
                client.headers["x-local-app-control"] = "1"
                self.assertEqual((await client.get("/api/skills", headers={"origin": "http://evil.invalid"})).status_code, 403)
                listing = (await client.get(f"/api/skills?chat_id={self.chat}")).json()
                item = listing["items"][0]
                self.assertEqual((await client.post(f"/api/chats/{self.chat}/skills", json={"id": item["id"]})).status_code, 400)
                response = await client.patch(f"/api/skills/sources/{item['source_id']}?chat_id={self.chat}", json={"approved": True})
                self.assertEqual(response.status_code, 200)
                self.assertEqual((await client.post(f"/api/chats/{self.chat}/skills", json={"id": item["id"]})).status_code, 200)
                self.assertEqual(len((await client.get(f"/api/chats/{self.chat}/skills")).json()["items"]), 1)
                await client.delete(f"/api/chats/{self.chat}/skills/{item['id']}")
                self.assertFalse((await client.get(f"/api/chats/{self.chat}/skills")).json()["items"])
                self.assertEqual((await client.delete(f"/api/skills/{item['id']}?confirmed=true&chat_id={self.chat}")).status_code, 400)
        asyncio.run(exercise())


if __name__ == "__main__":
    unittest.main()
