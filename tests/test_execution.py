from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import AsyncMock, patch

from app import config, db, execution, execution_changes
from app.config import AppSettings
from app.execution_proxy import ExecutionProxy, local_endpoints
from app.tools.workspace_tools import WorkspaceToolkit, execute_mutation
from app.workspace.sandbox import WorkspaceError
from tests import test_skills as skills_tests


class ExecutionTests(unittest.TestCase):
    setUp = skills_tests.SkillsCase.setUp

    def stage(self, before, after):
        for name, value in before.items():
            path = self.workspace / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        work = self.root / "copy"
        work.mkdir()
        files, _ = execution.scan(self.workspace, inputs=True)
        baseline = execution.sync_copy(self.workspace, work, self.root / "baseline.json", files)
        for name in before:
            if name not in after:
                (work / name).unlink()
        for name, value in after.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(value)
        identifier = "a" * 32
        job = execution.root_dir() / "jobs" / identifier
        job.mkdir(parents=True)
        state = execution.ExecutionRun(self.chat, self.settings)
        execution_changes.collect_changes(self.settings, self.workspace, work, baseline, job, state, "run_python_file")
        return identifier

    def test_defaults_seed_once_and_validate(self):
        s = AppSettings()
        self.assertEqual(s.execution_mode, "sandboxed")
        self.assertEqual(s.execution_network_policy, "approved-local")
        self.assertIn("http://127.0.0.1:1234", s.execution_allowed_local_origins)
        self.assertEqual(AppSettings(execution_allowed_local_origins=[]).execution_allowed_local_origins, [])
        for origin in ("http://example.com", "http://127.0.0.1:8765", "file:///c:/", "http://localhost:3000/path"):
            with self.assertRaises(ValueError):
                AppSettings(execution_allowed_local_origins=[origin])

    def test_binary_publish_backups_and_owned_delete(self):
        identifier = self.stage({"a.bin": b"before"}, {"a.bin": b"\x00\xffafter", "new.txt": b"new"})
        result = execution_changes.apply_changes(self.settings, identifier, self.chat)
        self.assertEqual(result["changes"]["applied"], 2)
        self.assertEqual((self.workspace / "a.bin").read_bytes(), b"\x00\xffafter")
        self.assertTrue(result["change_results"][0]["backup"])
        self.assertTrue(execute_mutation(self.settings, "delete_file", {"path": "new.txt"}, self.chat)["ok"])
        with self.assertRaises(WorkspaceError):
            execute_mutation(self.settings, "delete_file", {"path": "a.bin"}, self.chat)

    def test_grouped_confirmation_and_conflict(self):
        self.settings.confirm_writes = True
        identifier = self.stage({"a.txt": b"old"}, {"a.txt": b"new", "b.txt": b"second"})
        result = execution_changes.apply_changes(self.settings, identifier, self.chat)
        self.assertEqual(len(db.list_pending_actions(self.chat)), 1)
        self.assertEqual((self.workspace / "a.txt").read_bytes(), b"old")
        (self.workspace / "a.txt").write_bytes(b"external edit")
        action = result["pending_action"]
        result = execute_mutation(self.settings, action["action_type"], action["payload"], self.chat, action["id"])
        self.assertEqual(result["changes"]["conflicting"], 1)
        self.assertEqual(result["changes"]["applied"], 1)
        self.assertEqual((self.workspace / "a.txt").read_bytes(), b"external edit")

    def test_protected_delete_cannot_be_approved(self):
        identifier = self.stage({"original.txt": b"protected"}, {})
        result = execution_changes.apply_changes(self.settings, identifier, self.chat, approved=True, action_id="approval")
        self.assertEqual(result["changes"]["blocked"], 1)
        self.assertTrue((self.workspace / "original.txt").exists())

    def test_partial_outputs_require_review_even_without_confirmation(self):
        identifier = self.stage({}, {"partial.txt": b"partial"})
        result = execution_changes.queue_changes(self.settings, identifier, self.chat, partial=True)
        self.assertTrue(result["pending"])
        self.assertFalse((self.workspace / "partial.txt").exists())
        other = db.create_chat("Other", self.ws["id"])["id"]
        with self.assertRaises(WorkspaceError):
            execution_changes.apply_changes(self.settings, identifier, other, approved=True)

    def test_artifact_tampering_is_blocked(self):
        identifier = self.stage({}, {"file.txt": b"expected"})
        (execution_changes.job_dir(identifier) / "outputs/0").write_text("tampered")
        result = execution_changes.apply_changes(self.settings, identifier, self.chat)
        self.assertEqual(result["changes"]["blocked"], 1)
        self.assertFalse((self.workspace / "file.txt").exists())

    def test_working_copy_resync_does_not_publish_previous_pending_work(self):
        identifier = self.stage({"a.txt": b"original"}, {"a.txt": b"unapproved", "new.txt": b"unapproved"})
        files, _ = execution.scan(self.workspace, inputs=True)
        execution.sync_copy(self.workspace, self.root / "copy", self.root / "baseline.json", files)
        self.assertEqual((self.root / "copy/a.txt").read_bytes(), b"original")
        self.assertFalse((self.root / "copy/new.txt").exists())

    def test_internal_folders_not_copied(self):
        (self.workspace / ".agent_backups").mkdir()
        (self.workspace / ".agent_backups/private.txt").write_text("private")
        (self.workspace / "ordinary.txt").write_text("project")
        (self.workspace / ".env").write_text("API_TOKEN=canary")
        (self.workspace / ".env.local").write_text("API_TOKEN=canary")
        files, _ = execution.scan(self.workspace, inputs=True)
        self.assertEqual(list(files), ["ordinary.txt"])

    def test_sync_reuses_unchanged_files_and_detects_copy_race(self):
        origin = self.workspace / "a.txt"
        origin.write_bytes(b"original")
        work = self.root / "copy"
        work.mkdir()
        files, _ = execution.scan(self.workspace, inputs=True)
        cache = self.root / "baseline.json"
        execution.sync_copy(self.workspace, work, cache, files)
        with patch.object(shutil, "copyfile", side_effect=AssertionError("unnecessary recopy")):
            execution.sync_copy(self.workspace, work, cache, files)
        origin.write_bytes(b"changed")
        real_copy = shutil.copyfile
        def copy_race(source, target):
            source.write_bytes(b"intervening edit")
            return real_copy(source, target)
        with patch.object(shutil, "copyfile", side_effect=copy_race), self.assertRaises(RuntimeError):
            execution.sync_copy(self.workspace, work, cache, files)

    def test_broad_runtime_grant_rejected(self):
        with patch.object(execution, "python_runtime_paths", return_value=[str(Path.home())]):
            with self.assertRaisesRegex(WorkspaceError, "too broad"):
                execution.runtime_paths([sys.executable], [])

    def test_output_hardlinks_rejected_and_inputs_copied_without_links(self):
        first = self.workspace / "a.txt"
        first.write_text("original")
        second = self.workspace / "b.txt"
        os.link(first, second)
        files, _ = execution.scan(self.workspace, inputs=True)
        work = self.root / "copy"
        work.mkdir()
        execution.sync_copy(self.workspace, work, self.root / "baseline.json", files)
        self.assertEqual((work / "a.txt").stat().st_nlink, 1)
        with self.assertRaisesRegex(WorkspaceError, "hard links"):
            execution.scan(self.workspace)

    def test_proxy_scope_and_private_dns_rebinding(self):
        with ExecutionProxy(["http://localhost:3000"]) as proxy:
            self.assertTrue(proxy.resolve("localhost", 3000))
            self.assertTrue(proxy.resolve("::1", 3000))
            for host, port in (("127.0.0.1", 3001), ("127.0.0.1", 8765), ("example.com", 80), ("192.168.1.1", 80)):
                with self.assertRaises(PermissionError):
                    proxy.resolve(host, port)
            proxy.public_allowed = lambda: True
            with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 80))]):
                with self.assertRaises(PermissionError):
                    proxy.resolve("rebind.example", 80)
        self.assertNotIn(("127.0.0.1", 8765), local_endpoints(["http://localhost:8765"]))

    def test_internet_approval_revoke_and_large_copy(self):
        async def exercise():
            state = execution.ExecutionRun(self.chat, self.settings)
            token = execution.CURRENT.set(state)
            execution.RUNS[state.id] = state
            events = []
            async def progress(event):
                events.append(event)
                if event["type"] != "execution_approval":
                    return
                action = db.get_pending_action(event["action_id"])
                execution.approve_permission(action["payload"], self.chat)
                db.resolve_pending_action(action["id"], "approved")
            state.progress = progress
            try:
                self.assertTrue((await execution.request_permission("internet", "test"))["ok"])
                self.assertTrue(state.public_internet)
                execution.revoke_internet(self.chat)
                self.assertFalse(state.public_internet)
                self.assertFalse((await execution.request_permission("internet", "again"))["ok"])
                self.assertTrue((await execution.request_permission("large_copy", "test", scope="scope", size=11 * 1024**3))["ok"])
                self.assertIn("scope", state.large_copy_approved)
                self.assertEqual([event["type"] for event in events],
                                 ["execution_approval", "status", "execution_approval", "status"])
                self.assertEqual(events[-1], {"type": "status", "text": "Running approved tool",
                                              "action_id": events[-2]["action_id"]})
            finally:
                execution.CURRENT.reset(token)
                execution.RUNS.pop(state.id)
        asyncio.run(exercise())

    def test_permission_expiry_and_repeat_rejection(self):
        async def exercise():
            state = execution.ExecutionRun(self.chat, self.settings)
            token = execution.CURRENT.set(state)
            execution.RUNS[state.id] = state
            async def progress(event):
                action = db.get_pending_action(event["action_id"])
                db.resolve_pending_action(action["id"], "rejected")
            state.progress = progress
            try:
                self.assertFalse((await execution.request_permission("internet", "test"))["ok"])
                self.assertIn("already", (await execution.request_permission("internet", "again"))["error"])
                state.active = False
                with self.assertRaises(WorkspaceError):
                    execution.approve_permission({"run_id": state.id, "kind": "internet"}, self.chat)
            finally:
                execution.CURRENT.reset(token)
                execution.RUNS.pop(state.id)
        asyncio.run(exercise())

    def test_failed_native_verification_never_runs_script(self):
        script = self.workspace / "run.py"
        script.write_text("raise Exception('must not run')")
        with patch.object(execution, "self_test", AsyncMock(return_value={"ok": False, "error": "unsupported"})), patch.object(execution, "VERIFIED", set()):
            result = asyncio.run(execution.run_execution([sys.executable, str(script)], self.settings, chat_id=self.chat))
        self.assertEqual(result["error"], "unsupported")

    def test_implicit_scope_narrows_before_approval_or_copy(self):
        project = self.workspace / "code"
        project.mkdir()
        script = project / "run.py"
        script.write_text("pass")
        # Exercise real scanning with a tiny test budget rather than a multi-GiB fixture.
        settings = self.settings.model_copy(update={"execution_copy_limit_gib": 100 / 1024**3})
        def run(**kw):
            return asyncio.run(execution.run_execution([sys.executable, str(script)], settings, chat_id=self.chat, **kw))
        with patch.object(execution, "self_test", AsyncMock(return_value={"ok":True})), \
             patch.object(execution, "sync_copy", side_effect=RuntimeError("sync reached")) as copy, \
             patch.object(execution, "request_permission", AsyncMock(return_value={"ok":False})) as approval:
            self.assertEqual(run()["error"], "sync reached")
            (self.workspace / "large.bin").write_bytes(bytes(256))
            copy.reset_mock()
            self.assertEqual(run()["code"], "execution_scope_required")
            self.assertEqual(run(scope=" ")["code"], "execution_scope_required")
            copy.assert_not_called()
            approval.assert_not_awaited()
            self.assertEqual(run(scope="code")["error"], "sync reached")
            self.assertEqual(copy.call_args.args[0], project)
            self.assertFalse(run(scope=".")["ok"])
            approval.assert_awaited_once()
            self.assertEqual(approval.await_args.kwargs["size"], 260)
            self.assertIn("run.py", approval.await_args.args[1])


@unittest.skipUnless(os.name == "nt" and os.environ.get("RUN_NATIVE_SANDBOX") == "1", "Opt-in native Windows containment tests")
class NativeExecutionTests(unittest.TestCase):
    setUp = skills_tests.SkillsCase.setUp

    def run_script(self, code, **updates):
        self.settings = self.settings.model_copy(update=updates)
        script = self.workspace / "helper.py"
        script.write_text(code, encoding="utf-8")
        return asyncio.run(WorkspaceToolkit(self.settings, self.chat).execute("run_python_file", {"path": "helper.py"}, self.chat))

    def test_native_checks_and_publication(self):
        checked = asyncio.run(execution.self_test(self.settings))
        self.assertTrue(checked["ok"], checked)
        result = self.run_script("from pathlib import Path\nfrom PIL import Image\nImage.new('RGB',(4,4)).save('out.png')\nPath('done.txt').write_text('done')\nprint('finished')")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["changes"]["applied"], 2, result)
        self.assertTrue((self.workspace / "out.png").exists())

    def test_node_arguments_output_limits_and_timeout(self):
        node = shutil.which("node")
        script = self.workspace / "helper.cjs"
        script.write_text("console.log(process.argv.slice(2).join('|')); console.log('x'.repeat(10000));")
        self.settings.execution_max_output_chars = 1000
        result = asyncio.run(execution.run_execution([node, str(script), "a b", ";not-shell"], self.settings, chat_id=self.chat))
        self.assertTrue(result["ok"], result)
        self.assertIn("a b|;not-shell", result["stdout"])
        self.assertTrue(result["stdout_truncated"])
        result = self.run_script("import time\ntime.sleep(30)", execution_timeout_seconds=1)
        self.assertTrue(result.get("timed_out"), result)

    def test_failed_script_keeps_outputs_unapplied(self):
        result = self.run_script("from pathlib import Path\nPath('partial.txt').write_text('partial')\nraise ValueError('intentional')")
        self.assertFalse(result["ok"], result)
        self.assertTrue(result["pending"], result)
        self.assertFalse((self.workspace / "partial.txt").exists())

    def test_real_workspace_and_credentials_not_exposed(self):
        real_file = self.workspace / "protected.txt"
        real_file.write_text("original")
        with patch.dict(os.environ, {"EXECUTION_SECRET_CANARY": "must-not-inherit", "OPENAI_API_KEY": "must-not-inherit"}):
            result = self.run_script(
                "import os\nfrom pathlib import Path\n"
                "assert 'EXECUTION_SECRET_CANARY' not in os.environ\n"
                "assert 'OPENAI_API_KEY' not in os.environ\n"
                f"p=Path({str(real_file)!r})\n"
                "try: p.write_text('bad')\n"
                "except PermissionError: print('workspace protected')\n"
                "else: raise AssertionError('real workspace writable')\n")
        self.assertTrue(result["ok"], result)
        self.assertEqual(real_file.read_text(), "original")

    def test_syntax_unittest_and_pytest_in_sandbox(self):
        target = self.workspace / "test_sample.py"
        target.write_text("import unittest\nclass TestSample(unittest.TestCase):\n def test_ok(self): self.assertEqual(2+2,4)\n")
        toolkit = WorkspaceToolkit(self.settings, self.chat)
        result = asyncio.run(toolkit.execute("check_python_syntax", {"path": target.name}, self.chat))
        self.assertTrue(result["ok"], result)
        result = asyncio.run(toolkit.execute("run_python_tests", {"path_or_dir": "."}, self.chat))
        self.assertTrue(result["ok"], result)
        result = asyncio.run(execution.run_execution([sys.executable, "-m", "unittest", "discover"], self.settings, chat_id=self.chat))
        self.assertTrue(result["ok"], result)

    def test_node_skill_resource_and_readonly_access(self):
        skill = self.root / "approved-skill"
        skill.mkdir()
        script = skill / "helper.mjs"
        script.write_text("import fs from 'node:fs'; fs.writeFileSync('skill-output.txt', process.argv[2]); console.log('skill ran');")
        result = asyncio.run(execution.run_execution([shutil.which("node"), str(script), "two words"], self.settings,
            chat_id=self.chat, resources=[skill], operation="run_skill_script"))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.workspace / "skill-output.txt").read_text(), "two words")

    def test_cancellation_kills_children(self):
        script = self.workspace / "parent.py"
        script.write_text("import subprocess,sys,time\nsubprocess.Popen([sys.executable,'-c',\"import time; from pathlib import Path; time.sleep(2); Path('orphan.txt').write_text('bad')\"])\ntime.sleep(30)")
        async def exercise():
            checked = await execution.self_test(self.settings)
            self.assertTrue(checked["ok"], checked)
            task = asyncio.create_task(execution.run_execution([sys.executable, str(script)], self.settings, chat_id=self.chat))
            await asyncio.sleep(.8)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.sleep(2)
            self.assertFalse(list(execution.root_dir().glob("copies/**/orphan.txt")))
        asyncio.run(exercise())
