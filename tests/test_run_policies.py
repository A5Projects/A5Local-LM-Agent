from __future__ import annotations

import asyncio
from pathlib import Path
import unittest
from unittest.mock import patch

from app import config, db, file_provenance, main
from app.config import AppSettings
from app.run_guard import RunGuard
from app.tools.workspace_tools import WorkspaceToolkit, execute_mutation, restore_backup
from app.workspace.sandbox import WorkspaceError, WorkspaceSandbox
from tests import test_context_continuation as continuation, test_skills as skills_tests
from tests.test_context_continuation import ScriptedClient, answer, call


class ProvenanceTests(unittest.TestCase):
    setUp = skills_tests.SkillsCase.setUp

    def write(self, path, text="agent"):
        return execute_mutation(self.settings, "write_file", {"path": path, "content": text}, self.chat)

    def delete(self, path):
        return WorkspaceToolkit(self.settings).queue_or_run("delete_file", {"path": path}, self.chat)

    def test_defaults_and_created_delete_backup(self):
        self.assertTrue(self.settings.allow_delete_agent_created)
        self.assertFalse(self.settings.allow_delete)
        self.write("generated.txt")
        db.init_db()
        result = self.delete("generated.txt")
        self.assertFalse(result["pending"])
        self.assertTrue(result["backup"])
        self.assertFalse((self.workspace / "generated.txt").exists())
        restore_backup(self.settings, result["backup"]["id"])
        self.assertEqual((self.workspace / "generated.txt").read_text(), "agent")

    def test_existing_overwrite_does_not_grant_ownership(self):
        (self.workspace / "existing.txt").write_text("user")
        self.write("existing.txt")
        with self.assertRaisesRegex(WorkspaceError, "disabled"):
            self.delete("existing.txt")

    def test_external_edit_then_agent_edit_stays_protected(self):
        self.write("file.txt")
        (self.workspace / "file.txt").write_text("outside")
        self.write("file.txt", "agent again")
        with self.assertRaisesRegex(WorkspaceError, "disabled"):
            self.delete("file.txt")

    def test_agent_edits_preserve_ownership_across_chats(self):
        self.write("file.txt")
        execute_mutation(self.settings, "replace_in_file", {"path": "file.txt", "old_text": "agent", "new_text": "edited"}, self.chat)
        db.delete_chat(self.chat)
        self.chat = db.create_chat("Another", self.ws["id"])["id"]
        self.assertTrue(self.delete("file.txt")["ok"])

    def test_independent_permissions_and_confirmation_recheck(self):
        self.write("own.txt")
        self.settings.allow_delete_agent_created = False
        self.settings.allow_delete = True
        with self.assertRaisesRegex(WorkspaceError, "agent-created"):
            self.delete("own.txt")
        (self.workspace / "user.txt").write_text("protected")
        pending = self.delete("user.txt")["pending_action"]
        self.assertTrue((self.workspace / "user.txt").exists())
        self.settings.allow_delete = False
        with self.assertRaises(WorkspaceError):
            execute_mutation(self.settings, "delete_file", pending["payload"], self.chat, pending["id"])
        self.settings.allow_delete = True
        self.assertTrue(execute_mutation(self.settings, "delete_file", pending["payload"], self.chat, pending["id"])["ok"])

    def test_mixed_folder_and_empty_unknown_directory(self):
        self.write("mixed/own.txt")
        (self.workspace / "mixed/user.txt").write_text("user")
        with self.assertRaises(WorkspaceError):
            self.delete("mixed")
        self.write("own-folder/a.txt")
        self.assertTrue(self.delete("own-folder")["ok"])
        (self.workspace / "empty").mkdir()
        with self.assertRaises(WorkspaceError):
            self.delete("empty")

    def test_deleted_path_recreated_externally_is_not_owned(self):
        self.write("file.txt")
        self.delete("file.txt")
        (self.workspace / "file.txt").write_text("agent")
        with self.assertRaises(WorkspaceError):
            self.delete("file.txt")

    def test_staged_and_approved_creation_are_tracked(self):
        (self.workspace / "draft.txt").write_text("draft")
        execute_mutation(self.settings, "finish_file_write", {"path": "new.txt", "staged_path": "draft.txt"}, self.chat)
        self.assertTrue(self.delete("new.txt")["ok"])
        self.settings.confirm_writes = True
        pending = WorkspaceToolkit(self.settings).queue_or_run("write_file", {"path": "approved.txt", "content": "new"}, self.chat)["pending_action"]
        execute_mutation(self.settings, "write_file", pending["payload"], self.chat, pending["id"])
        self.assertTrue(self.delete("approved.txt")["ok"])

    def test_workspace_root_and_escape_remain_blocked(self):
        self.settings.allow_delete = True
        self.settings.confirm_deletes = False
        for path in [".", "../data/settings.json"]:
            with self.assertRaises(WorkspaceError):
                self.delete(path)

    def test_replaced_identity_and_same_text_touch_are_protected(self):
        import os
        self.write("file.txt")
        target = self.workspace / "file.txt"
        stamp = target.stat()
        os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 10_000_000))
        with self.assertRaises(WorkspaceError):
            self.delete("file.txt")

    def test_mixed_empty_descendant_is_protected(self):
        self.write("folder/agent.txt")
        (self.workspace / "folder/user-empty").mkdir()
        with self.assertRaises(WorkspaceError):
            self.delete("folder")


class GuardTests(unittest.TestCase):
    def round(self, guard, name, args, result):
        guard.begin_round()
        guard.observe(name, args, result)
        return guard.end_round()

    def test_progress_extends_but_obeys_absolute_limit(self):
        guard = RunGuard(AppSettings(max_tool_rounds=2, tool_round_hard_limit=70))
        for i in range(2):
            self.round(guard, "read_file", {"path": str(i)}, {"ok": True, "text": str(i)})
        self.assertTrue(guard.extend(2))
        self.assertEqual(guard.limit, 52)
        self.assertTrue(guard.extend(52))
        self.assertEqual(guard.limit, 70)
        self.assertFalse(guard.extend(70))

    def test_strict_mode_never_extends(self):
        guard = RunGuard(AppSettings(auto_extend_tool_rounds=False))
        self.round(guard, "read_file", {}, {"ok": True, "text": "new"})
        self.assertFalse(guard.extend(20))

    def test_repeat_warns_then_recovers_or_stops(self):
        guard = RunGuard(AppSettings())
        events = [self.round(guard, "read_file", {"path": "a"}, {"ok": True, "content": "same"}) for _ in range(3)]
        self.assertEqual(events[-1]["kind"], "warning")
        self.assertFalse(guard.extend(20))
        recovery = self.round(guard, "read_file", {"path": "b"}, {"ok": True, "content": "new"})
        self.assertEqual(recovery["kind"], "recovered")
        for _ in range(6):
            event = self.round(guard, "read_file", {"path": "a"}, {"ok": True, "content": "same"})
        self.assertEqual(event["kind"], "stop")

    def test_reworded_searches_same_sources_do_not_earn_progress(self):
        guard = RunGuard(AppSettings())
        for i in range(6):
            event = self.round(guard, "web_search", {"query": f"variation {i}"},
                               {"ok": True, "query": f"variation {i}", "results": [{"url": "https://example.test/a", "snippet": str(i)}]})
        self.assertEqual(event["kind"], "stop")

    def test_noop_and_oscillating_writes_not_progress(self):
        guard = RunGuard(AppSettings())
        def write(before, after):
            return self.round(guard, "write_file", {}, {"ok": True, "file_versions": [{"path": "a", "before_sha256": before, "sha256": after}]})
        write("one", "two")
        self.assertTrue(guard.round_progress)
        write("two", "one")
        self.assertFalse(guard.round_progress)
        write("one", "one")
        self.assertFalse(guard.round_progress)

    def test_same_test_after_real_edit_is_legitimate(self):
        guard = RunGuard(AppSettings())
        for i in range(6):
            self.round(guard, "write_file", {}, {"ok": True, "file_versions": [{"path": "a", "before_sha256": str(i), "sha256": str(i + 1)}]})
            self.round(guard, "run_python_tests", {"path": "a"}, {"ok": True, "stdout": "passed", "duration": i})
            self.assertFalse(guard.warning)

    def test_browser_cycle_ignores_changing_screenshot_names(self):
        guard = RunGuard(AppSettings())
        for i in range(9):
            event = self.round(guard, "browser_open", {"url": f"https://example.test/{i % 2}"},
                               {"ok": True, "kind": "browser_observation", "url": f"https://example.test/{i % 2}", "screenshot_path": str(i)})
        self.assertEqual(event["kind"], "stop")

    def test_compaction_does_not_make_old_writes_progress(self):
        guard = RunGuard(AppSettings())
        result = {"ok": True, "file_versions": [{"path": "a", "before_sha256": None, "sha256": "same"}]}
        self.round(guard, "write_file", {}, result)
        guard.context_reset()
        self.round(guard, "write_file", {}, result)
        self.assertFalse(guard.round_progress)

    def test_same_round_bulk_repeats_are_blocked_but_other_actions_allowed(self):
        guard = RunGuard(AppSettings())
        guard.begin_round()
        for _ in range(3):
            guard.observe("web_search", {"query": "repeat"}, {"ok": True, "results": [{"url": "https://example.test"}]})
        self.assertTrue(guard.blocked("web_search", {"query": "rephrased"}))
        self.assertFalse(guard.blocked("read_file", {"path": "file.txt"}))
        self.assertEqual(guard.end_round()["kind"], "warning")
        guard.begin_round()
        self.assertFalse(guard.blocked("web_search", {"query": "new strategy"}))

    def test_varying_failed_patches_warn_and_do_not_extend(self):
        guard = RunGuard(AppSettings())
        for i in range(4):
            event = self.round(guard, "replace_in_file", {"path": "a", "old_text": str(i)}, {"ok": False, "error": f"Missing anchor {i}"})
        self.assertEqual(event["kind"], "warning")
        self.assertFalse(guard.extend(20))

    def test_pending_approvals_are_not_progress_or_failures(self):
        guard = RunGuard(AppSettings())
        for i in range(20):
            self.assertIsNone(self.round(guard, "delete_file", {"path": str(i)}, {"ok": True, "pending": True}))
        self.assertFalse(guard.warning)
        self.assertFalse(guard.extend(20))


class RunBudgetTests(unittest.TestCase):
    setUp = continuation.ContextContinuationTests.setUp
    tearDown = continuation.ContextContinuationTests.tearDown
    run_model = continuation.ContextContinuationTests.run_model

    def test_productive_run_extends_then_finishes(self):
        self.settings.max_tool_rounds = 2
        client = ScriptedClient([answer(calls=[call("write_file", {"path": f"{i}.txt", "content": str(i)})]) for i in range(4)] + [answer("Done")])
        result = self.run_model(client)
        self.assertEqual(result["assistant"], "Done")
        self.assertTrue(any(item.get("kind") == "budget_extension" for item in result["agent_trace"]))

    def test_no_hidden_100_round_cap(self):
        self.settings.max_tool_rounds = 105
        self.settings.auto_extend_tool_rounds = False
        client = ScriptedClient([answer(calls=[call("read_file", {"path": f"{i}.txt"})]) for i in range(102)] + [answer("Done")])
        for i in range(102):
            (self.root / f"{i}.txt").write_text(str(i))
        self.assertEqual(self.run_model(client)["assistant"], "Done")

    def test_absolute_stop_checkpoint_and_continue_without_duplicate_prompt(self):
        self.settings.max_tool_rounds = 2
        self.settings.tool_round_hard_limit = 2
        client = ScriptedClient([answer(calls=[call("write_file", {"path": f"{i}.txt", "content": str(i)})]) for i in range(2)] + [answer("More to do")])
        result = self.run_model(client, "UNIQUE ORIGINAL TASK")
        self.assertIn("absolute run limit", result["assistant"])
        messages = db.list_messages(self.chat["id"])
        paused = messages[-1]
        self.assertTrue(paused["metadata"]["run_checkpoint"]["resumable"])
        self.assertTrue(db.get_chat_context(self.chat["id"])["checkpoint"]["changed_files"])
        config.save_settings(self.settings)
        second = ScriptedClient([answer("Finished continuation")])
        with patch("app.agent_loop.ModelClient", return_value=second):
            result = asyncio.run(main.run_chat_agent(self.chat["id"], main.SendPayload(message="ignored", continue_message_id=paused["id"]), self.settings))
        self.assertEqual(result["assistant"], "Finished continuation")
        self.assertEqual(sum(m["content"] == "UNIQUE ORIGINAL TASK" for m in db.list_messages(self.chat["id"])), 1)
        self.assertIn("Verified checkpoint", str(second.calls[0][0]))
        with self.assertRaisesRegex(ValueError, "no longer"):
            asyncio.run(main.run_chat_agent(self.chat["id"], main.SendPayload(message="ignored", continue_message_id=paused["id"]), self.settings))

    def test_repeated_reads_warn_then_stop_with_checkpoint(self):
        (self.root / "a.txt").write_text("same")
        client = ScriptedClient([answer(calls=[call("read_file", {"path": "a.txt"})])] * 6 + [answer("Stopped")])
        result = self.run_model(client)
        self.assertIn("three recovery rounds", result["assistant"])
        self.assertTrue(any("Harness progress warning" in str(m) for m, _ in client.calls))

    def test_strict_budget_keeps_unfinished_staged_source(self):
        self.settings.max_tool_rounds = 1
        self.settings.tool_round_hard_limit = 2
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "draft.js"})]),
            lambda m, k: answer(f'<<<AGENT_FILE_CONTENT session_id="{continuation.ContextContinuationTests.session_from(m)}" finish="false">>>\nconst retained = true;\n<<<END_AGENT_FILE_CONTENT>>>'),
            answer("Unfinished draft retained."),
        ])
        result = self.run_model(client)
        self.assertIn("absolute run limit", result["assistant"])
        self.assertFalse((self.root / "draft.js").exists())
        drafts = WorkspaceToolkit(self.settings, self.chat["id"]).write_store.available()
        self.assertEqual(len(drafts), 1)
        self.assertGreater(drafts[0]["total_bytes"], 0)


class FavoriteTests(unittest.TestCase):
    setUp = skills_tests.SkillsCase.setUp

    def test_order_persistence_removal_and_independent_clones(self):
        newer = db.create_chat("Newer", self.ws["id"])
        old_stamp = db.get_chat(self.chat)["updated_at"]
        main.chat_favorite(self.chat, main.FavoritePayload(favorite=True))
        self.assertEqual(db.list_chats(self.ws["id"])[0]["id"], self.chat)
        self.assertEqual(db.get_chat(self.chat)["updated_at"], old_stamp)
        db.init_db()
        self.assertTrue(db.get_chat(self.chat)["favorite"])
        clone = db.clone_chat(self.chat)["chat"]
        self.assertFalse(db.get_chat(clone["id"])["favorite"])
        main.chat_favorite(self.chat, main.FavoritePayload(favorite=False))
        self.assertNotEqual(db.list_chats(self.ws["id"])[0]["id"], self.chat)

    def test_missing_chat(self):
        with self.assertRaises(main.HTTPException) as error:
            main.chat_favorite("missing", main.FavoritePayload(favorite=True))
        self.assertEqual(error.exception.status_code, 404)

    def test_clones_and_branches_do_not_inherit_resume_buttons(self):
        db.add_message(self.chat, "user", "task")
        stop = db.add_message(self.chat, "assistant", "paused", {"run_checkpoint": {"resumable": True, "prompt_id": "old"}})
        for child in [db.clone_chat(self.chat), db.branch_chat(self.chat, stop["id"])]:
            self.assertNotIn("run_checkpoint", child["messages"][-1]["metadata"])
