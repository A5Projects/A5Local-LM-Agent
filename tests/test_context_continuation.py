from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import config, db
from app.agent_loop import (
    active_visual_context, apply_staged_content_blocks, context_checkpoint,
    compact_tool_result, fallback_continuation_memo, fallback_staged_content_blocks, parse_staged_content_blocks,
    run_agent, semantic_continuation_memo, staged_recovery_context, staged_response_diagnostic,
    request_context_rollover,
)
from app.config import AppSettings
from app.context_memory import summary_record_chunks
from app.file_continuation import read_text_range, source_outline
from app.lmstudio_client import LMStudioContextError, ModelClient, prepare_messages_for_context
from app.tools.workspace_tools import WorkspaceToolkit, execute_mutation
from app.workspace.sandbox import WorkspaceError


def answer(content="", calls=None, reasoning=""):
    return {
        "choices": [{
            "message": {"role": "assistant", "content": content, "reasoning_content": reasoning, "tool_calls": calls or []},
            "finish_reason": "tool_calls" if calls else "stop",
        }],
        "usage": {"completion_tokens": 30},
    }


def call(name, args, call_id="test-call"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class ScriptedClient:
    """Deterministic server double; no requests to the user's loaded model."""
    def __init__(self, steps, pressure_at=()):
        self.steps = steps
        self.position = 0
        self.calls = []
        self.pressure_at = set(pressure_at)
        self.compacted_at = set()
        self.context_estimate_scale = 1.0
        self.last_context_stats = {"context_limit": 131072, "prompt_budget": 98304, "max_completion_tokens": 32768}
        self.memos = 0

    async def context_capacity(self, _max_tokens=None):
        return {"context_limit": 131072, "prompt_budget": 98304, "output_reserve": 32768, "source": "test"}

    def estimated_tokens(self, messages, tools=None):
        if self.position in self.pressure_at and self.position not in self.compacted_at:
            return 90000
        return 10000

    async def chat_completion(self, messages, **kwargs):
        self.calls.append((deepcopy(messages), deepcopy(kwargs)))
        if "Create a concise continuation memo" in str(messages[-1].get("content")):
            self.memos += 1
            self.compacted_at.add(self.position)
            return answer(f"Memo {self.memos}: use registry WM and APPS; preserve all requested sections and verify the final file.")
        step = self.steps[self.position]
        self.position += 1
        return step(messages, kwargs) if callable(step) else step


class ContextContinuationTests(unittest.TestCase):
    def setUp(self):
        self.original_db = db.DB_PATH
        self.original_settings = config.SETTINGS_PATH
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"
        self.root.mkdir()
        db.DB_PATH = Path(self.temp.name) / "agent.db"
        config.SETTINGS_PATH = Path(self.temp.name) / "settings.json"
        db.init_db()
        self.workspace = db.create_workspace(str(self.root), "Continuation test")
        self.chat = db.create_chat("Continuation", self.workspace["id"])
        self.settings = AppSettings(
            workspace_root=str(self.root), model_context_tokens=131072,
            confirm_writes=False, max_history_messages=2, allow_image_tools=False,
        )
        db.save_settings(self.settings)

    def tearDown(self):
        db.DB_PATH = self.original_db
        config.SETTINGS_PATH = self.original_settings
        self.temp.cleanup()

    def run_model(self, client, prompt="Build and check the file", progress=None):
        with patch("app.agent_loop.ModelClient", return_value=client):
            return asyncio.run(run_agent(self.chat["id"], prompt, [], self.settings, progress=progress))

    def test_live_rejection_rollover_and_failed_tool(self):
        events = []

        async def progress(event):
            events.append(event)

        def rejected(messages, kwargs):
            raise LMStudioContextError("request exceeded context")

        client = ScriptedClient([
            rejected,
            answer(calls=[call("read_file", {"path": "missing.txt"}, "read1")]),
            answer("Reported the missing file."),
        ])
        result = self.run_model(client, progress=progress)
        types = [event["type"] for event in events]
        self.assertEqual(types, ["round_start", "rollover_start", "context", "usage", "tool",
                                 "tool_end", "round_start", "usage"])
        self.assertEqual([kwargs["stream"] for _, kwargs in client.calls], [True, False, True, True])
        self.assertEqual(events[1]["reason"], "model server context rejection")
        self.assertEqual(events[1]["threshold_tokens"], events[2]["threshold_tokens"])
        rollover = result["agent_trace"][0]
        self.assertEqual(rollover["estimated_tokens_after"], events[2]["estimated_tokens_after"])
        self.assertEqual(rollover["rollover_count"], 1)
        self.assertEqual(events[4]["tool_call_id"], events[5]["tool_call_id"])
        self.assertFalse(events[5]["ok"])
        self.assertEqual(events[6]["round"], 2)

    def test_manual_request_compacts_once_even_with_auto_disabled(self):
        self.settings.context_rollover_enabled = False
        client = ScriptedClient([answer("Done")])
        request_context_rollover(self.chat["id"])
        result = self.run_model(client, "Continue the work")
        self.assertEqual(client.memos, 1)
        self.assertEqual(sum(t.get("kind") == "context_rollover" for t in result["agent_trace"]), 1)
        self.assertNotIn("/compact", str(client.calls))
        second = ScriptedClient([answer("Follow-up")])
        self.run_model(second, "Next task")
        self.assertEqual(second.memos, 0)

    @staticmethod
    def session_from(messages):
        for message in reversed(messages):
            if message.get("role") == "tool":
                result = json.loads(message["content"])
                if result.get("session_id"):
                    return result["session_id"]
            text = str(message.get("content"))
            import re
            match = re.search(r'session_id[": ]+([a-f0-9]{32})', text)
            if match:
                return match.group(1)
        raise AssertionError("No session id available")

    def block(self, text, finish=False):
        def step(messages, kwargs):
            sid = self.session_from(messages)
            return answer(f'<<<AGENT_FILE_CONTENT session_id="{sid}" finish="{str(finish).lower()}">>>\n{text}<<<END_AGENT_FILE_CONTENT>>>')
        return step

    def test_exact_earlier_chunks_and_line_boundaries_survive(self):
        first = "<html><script>\nconst WM = {}; // important boundary\n"
        second = "WM.ready = true;\n</script></html>\n"
        def next_block(messages, kwargs):
            self.assertTrue(any(first in str(m.get("content")) for m in messages))
            self.assertEqual(sum(bool(m.get("_agent_transient")) for m in messages), 1)
            return self.block(second, True)(messages, kwargs)
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "os.html", "plan": "Define WM once, then initialize it."})]),
            self.block(first), next_block,
            answer(calls=[call("read_file", {"path": "os.html"})]), answer("Verified."),
        ])
        result = self.run_model(client)
        self.assertEqual((self.root / "os.html").read_text("utf-8"), first + second)
        self.assertEqual(result["assistant"], "Verified.")
        self.assertTrue(any("File transfer finished" in str(m.get("content")) for m in client.calls[3][0]))

    def test_two_rollovers_during_one_write_preserve_source_and_allow_reads(self):
        first = "<script>\nconst WM = {};\n"
        def read_earlier(messages, kwargs):
            self.assertTrue(any("const WM = {}" in str(m.get("content")) for m in messages))
            self.assertIn("read_staged_file", [tool["function"]["name"] for tool in kwargs["tools"]])
            return answer(calls=[call("read_staged_file", {"session_id": self.session_from(messages), "max_chars": 500})])
        def last_block(messages, kwargs):
            self.assertTrue(any("const WM = {}" in str(m.get("content")) for m in messages))
            self.assertTrue(any("WM.ready = true" in str(m.get("content")) for m in messages))
            return self.block("</script>\n", True)(messages, kwargs)
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "os.html", "plan": "WM, then readiness, then finish."})]),
            self.block(first), read_earlier, self.block("WM.ready = true;\n"),
            last_block, answer("Finished."),
        ], pressure_at={2, 4})
        result = self.run_model(client)
        self.assertEqual(client.memos, 2)
        self.assertEqual(sum(t.get("kind") == "context_rollover" for t in result["agent_trace"]), 2)
        self.assertEqual((self.root / "os.html").read_text("utf-8"), first + "WM.ready = true;\n</script>\n")
        checkpoint = db.get_chat_context(self.chat["id"])["checkpoint"]
        self.assertTrue(checkpoint["history_through_message_id"])

    def test_reasoning_only_response_can_recover_with_a_tool(self):
        client = ScriptedClient([
            answer(reasoning="I should inspect the actual saved source."),
            answer(calls=[call("write_file", {"path": "test.txt", "content": "done"})]),
            answer("Done."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["assistant"], "Done.")
        self.assertTrue(client.calls[1][1]["tools"])
        self.assertNotIn("Do not call tools.", str(client.calls[1][0][-1]["content"]))
        self.assertEqual((self.root / "test.txt").read_text(), "done")

    def test_reasoning_only_recovery_is_bounded(self):
        client = ScriptedClient([answer(reasoning="loop")] * 3 + [answer("Unable to continue.")])
        result = self.run_model(client)
        self.assertTrue(result["assistant"].startswith("**Run stopped: model-response recovery exhausted.**"))
        self.assertTrue(result["assistant"].endswith("Unable to continue."))
        self.assertEqual(client.position, 4)
        self.assertIsNone(client.calls[-1][1]["tools"])
        self.assertEqual(result["recovery_status"]["reason"], "empty response recovery exhausted")
        self.assertEqual(result["recovery_status"]["continuation_attempts"], 2)

    def test_middle_boundary_failure_survives_generic_empty_round_and_valid_summary(self):
        long_reasoning = "Planning only. " * 600 + "// im_start example ..."
        client = ScriptedClient([
            answer(reasoning='Markers: `<|im_start|>`, `'),
            answer(reasoning='Filtering: `<think>...'),
            answer(reasoning=long_reasoning),
            answer("Verified reads; requested edits remain undone."),
        ])
        result = self.run_model(client)
        self.assertIn("Run stopped", result["assistant"])
        self.assertIn("requested edits remain undone", result["assistant"])
        self.assertEqual(result["recovery_status"]["reason"], "reasoning boundary recovery exhausted")
        self.assertEqual(result["recovery_status"]["consecutive_no_action_responses"], 3)
        with db.connect() as conn:
            logs = [json.loads(r[0]) for r in conn.execute("select detail from operation_logs where event='model_no_action_response'")]
            finished = json.loads(conn.execute("select detail from operation_logs where event='agent_run_finished'").fetchone()[0])
        self.assertEqual(len(logs), 3)
        self.assertEqual(logs[-1]["reasoning"], long_reasoning)
        self.assertEqual(logs[-1]["finish_reason"], "stop")
        self.assertEqual(finished["termination_reason"], "reasoning boundary recovery exhausted")
        self.assertTrue(all(t.get("response_warning") for t in result["agent_trace"][:3]))
        self.assertNotIn(long_reasoning, str(client.calls[-1][0]))
        stored = db.list_context_messages(self.chat["id"])[-1]
        self.assertIn("Run stopped", stored["content"])
        self.assertEqual(db.get_message(stored["id"])["metadata"]["recovery_status"], result["recovery_status"])

    def test_forced_summary_error_is_logged_without_erasing_stop_reason(self):
        def fail_summary(messages, kwargs):
            raise RuntimeError("diagnostic final-report failure")
        client = ScriptedClient([answer(reasoning="loop")] * 3 + [fail_summary])
        result = self.run_model(client)
        self.assertIn("Run stopped", result["assistant"])
        self.assertEqual(client.position, 4)
        with db.connect() as conn:
            detail = json.loads(conn.execute("select detail from operation_logs where event='model_final_report_error'").fetchone()[0])
        self.assertIn("diagnostic final-report failure", detail["error"])

    def test_successful_tool_resets_boundary_reason_but_preserves_completed_changes(self):
        client = ScriptedClient([
            answer(reasoning='Filtering: `<think>...'),
            answer(calls=[call("write_file", {"path": "kept.txt", "content": "saved"})]),
            *[answer(reasoning="loop")] * 3,
            answer("Created kept.txt, unable to continue."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["recovery_status"]["reason"], "empty response recovery exhausted")
        self.assertEqual((self.root / "kept.txt").read_text(), "saved")
        self.assertEqual(result["changed_files"], [{"path": "kept.txt", "change_type": "created"}])

    def test_server_boundary_fragment_recovers_without_replaying_it(self):
        broken = answer('`, `<thinking>`, more planning here.', reasoning='Filtering: strip `<think>...')
        client = ScriptedClient([
            broken,
            answer(calls=[call("write_file", {"path": "test.txt", "content": "done"})]),
            answer("Done.", reasoning="Checked the saved file."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["assistant"], "Done.")
        self.assertEqual((self.root / "test.txt").read_text(), "done")
        self.assertNotIn("more planning here", str(client.calls[1][0]))
        self.assertIn("server appears", str(client.calls[1][0]))
        self.assertIn("response_warning", result["agent_trace"][0])
        with db.connect() as conn:
            row = conn.execute("select detail from operation_logs where event='model_response_boundary_error'").fetchone()
        self.assertEqual(json.loads(row[0])["content"], broken["choices"][0]["message"]["content"])

    def test_repeated_boundary_failures_end_with_clear_incomplete_status(self):
        client = ScriptedClient([answer('`, rest of a broken example', reasoning='Filtering: `<think>...')] * 4)
        result = self.run_model(client)
        self.assertEqual(client.position, 4)
        self.assertIn("work remains incomplete", result["assistant"])
        self.assertIn("Recovery attempts were exhausted", result["assistant"])
        self.assertEqual(result["tool_log"], [])

    def test_tag_removed_after_first_recovery_gets_second_recovery(self):
        client = ScriptedClient([
            answer(reasoning="Inline example: `<|im_start|>..."),
            answer("` blocks and reasoning_content remnants. The reasoning tags like `", reasoning="Filtering: strip ` "),
            answer(calls=[call("write_file", {"path": "recovered.txt", "content": "verified"})]),
            answer("Saved recovered.txt."),
        ])
        result = self.run_model(client)
        self.assertEqual((self.root / "recovered.txt").read_text(), "verified")
        self.assertEqual(result["assistant"], "Saved recovered.txt.")
        self.assertTrue(all("response_warning" in t for t in result["agent_trace"][:2]))
        self.assertNotIn("remnants. The reasoning", str(client.calls[2][0]))

    def test_removed_tag_failures_are_bounded_too(self):
        client = ScriptedClient([answer("` blocks, still planning", reasoning="Filtering: strip ` ")] * 4)
        result = self.run_model(client)
        self.assertEqual(client.position, 4)
        self.assertIn("work remains incomplete", result["assistant"])
        self.assertEqual(result["tool_log"], [])
        with db.connect() as conn:
            row = conn.execute("select detail from operation_logs where event='agent_run_finished'").fetchone()
        self.assertEqual(json.loads(row[0])["termination_reason"], "reasoning boundary recovery exhausted")

    def test_inline_reasoning_only_is_not_accepted_as_final(self):
        client = ScriptedClient([answer('<think>I should inspect `</think>` as literal code.</think>'), answer("Nothing changed.")])
        result = self.run_model(client)
        self.assertEqual(client.position, 2)
        self.assertEqual(result["assistant"], "Nothing changed.")

    def test_explicit_final_code_example_does_not_trigger_recovery(self):
        content = "Use `<think>...</think>` and `<|channel|>final` literally."
        client = ScriptedClient([answer(content, reasoning="These are examples.")])
        result = self.run_model(client)
        self.assertEqual(result["assistant"], content)
        self.assertEqual(client.position, 1)

    def test_requested_reads_return_source_again_after_rollover(self):
        (self.root / "source.txt").write_text("Required exact interface", encoding="utf-8")
        def verify(messages, kwargs):
            reads = [json.loads(m["content"]) for m in messages if m.get("role") == "tool"]
            self.assertEqual(reads[-1]["content"], "Required exact interface")
            return answer("Checked again.")
        client = ScriptedClient([
            answer(calls=[call("read_file", {"path": "source.txt"}, "first")]),
            answer(calls=[call("read_file", {"path": "source.txt"}, "second")]),
            verify,
        ], pressure_at={1})
        self.run_model(client)
        self.assertEqual(client.memos, 1)

    def test_history_is_not_silently_capped_at_configured_turn_count(self):
        db.add_message(self.chat["id"], "user", "Original requirement: unique-constraint-123")
        for i in range(10):
            db.add_message(self.chat["id"], "assistant" if i % 2 else "user", f"Turn {i}")
        client = ScriptedClient([answer("Understood.")])
        self.run_model(client, "Continue.")
        self.assertIn("unique-constraint-123", str(client.calls[0][0]))

    def test_interrupted_write_can_be_resumed_only_by_owning_chat(self):
        first = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = first.start_file_write({"path": "large.js", "plan": "Constants then exports"})["session_id"]
        first.append_file_chunk({"session_id": sid, "content": "const a = 1;\n", "literal": True})
        resumed = WorkspaceToolkit(self.settings, self.chat["id"])
        self.assertEqual(resumed.write_sessions, {})  # no automatic replay
        self.assertEqual(resumed.write_store.available()[0]["session_id"], sid)
        resumed.start_file_write({"path": "large.js", "resume_session_id": sid})
        resumed.append_file_chunk({"session_id": sid, "content": "export {a};\n"})
        result = resumed.finish_file_write({"session_id": sid}, self.chat["id"])
        self.assertTrue(result["ok"])
        self.assertEqual((self.root / "large.js").read_text(), "const a = 1;\nexport {a};\n")
        other = WorkspaceToolkit(self.settings, "different-chat")
        self.assertEqual(other.write_store.available(), [])
        with self.assertRaises(WorkspaceError):
            other.start_file_write({"path": "large.js", "resume_session_id": sid})

    def test_cross_chat_resume_of_active_session_is_rejected(self):
        first = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = first.start_file_write({"path": "large.js"})["session_id"]
        other = WorkspaceToolkit(self.settings, "other")
        with self.assertRaisesRegex(WorkspaceError, "different chat"):
            other.read_staged_file({"session_id": sid})

    def test_pending_finalization_does_not_change_destination_or_allow_append(self):
        settings = self.settings.model_copy(update={"confirm_writes": True})
        toolkit = WorkspaceToolkit(settings, self.chat["id"])
        (self.root / "existing.txt").write_text("original")
        sid = toolkit.start_file_write({"path": "existing.txt"})["session_id"]
        toolkit.append_file_chunk({"session_id": sid, "content": "replacement"})
        result = toolkit.finish_file_write({"session_id": sid}, self.chat["id"])
        self.assertTrue(result["pending"])
        self.assertEqual((self.root / "existing.txt").read_text(), "original")
        self.assertNotIn(sid, toolkit.write_sessions)
        self.assertEqual(toolkit.write_store.available(), [])
        staged = self.root / ".agent_write_sessions" / f"{sid}.tmp"
        staged.write_text("tampered")
        with self.assertRaisesRegex(WorkspaceError, "changed after"):
            execute_mutation(settings, "finish_file_write", result["pending_action"]["payload"], self.chat["id"])

    def test_staged_write_file_recovers_the_repeated_write_workflow(self):
        source = "<!doctype html>\n<html>" + "x" * 17000 + "</html>\n"
        def duplicate_start(messages, kwargs):
            self.assertIn("write_file", [item["function"]["name"] for item in kwargs["tools"]])
            return answer(calls=[call("start_file_write", {"path": "image editor.html"})])
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "image editor.html"})]),
            duplicate_start,
            answer(calls=[call("write_file", {"path": "image editor.html", "content": source})]),
            answer("Saved; testing is not included in this fixture."),
        ])
        result = self.run_model(client)
        self.assertEqual((self.root / "image editor.html").read_text(), source)
        self.assertTrue(result["tool_log"][1]["result"]["already_active"])
        recovery = result["tool_log"][2]["result"]
        self.assertEqual(recovery["operation"], "write_file_to_draft")
        self.assertTrue(recovery["finish_result"]["ok"])
        self.assertEqual(result["changed_files"], [{"path": "image editor.html", "change_type": "created"}])
        self.assertTrue(any(row["event"] == "staged_tool_recovery" for row in db.list_logs(chat_id=self.chat["id"])))

    def test_recovered_write_confirmation_backup_and_duplicate_batch(self):
        self.settings.confirm_writes = True
        path = self.root / "existing.txt"
        path.write_text("original")
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": path.name})]),
            answer(calls=[call("write_file", {"path": path.name, "content": "replacement"}, "first"),
                          call("write_file", {"path": path.name, "content": "duplicate"}, "second")]),
        ])
        result = self.run_model(client)
        self.assertEqual(path.read_text(), "original")
        self.assertEqual(result["changed_files"], [])
        actions = db.list_pending_actions(self.chat["id"])
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["action_type"], "finish_file_write")
        self.assertEqual(result["tool_log"][-1]["result"]["code"], "staged_write_already_completed")
        approved = execute_mutation(self.settings, actions[0]["action_type"], actions[0]["payload"], self.chat["id"], actions[0]["id"])
        self.assertEqual(path.read_text(), "replacement")
        self.assertEqual((self.root / approved["backup"]["backup_path"]).read_text(), "original")
        self.assertEqual(approved["change_type"], "modified")
        self.assertFalse(asyncio.run(WorkspaceToolkit(self.settings, self.chat["id"]).execute("delete_file", {"path": path.name}, self.chat["id"]))["ok"])

    def test_recovered_write_preserves_existing_draft_prefix(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "program.py"})["session_id"]
        prefix = "# Unicode \u20ac\r\n"
        toolkit.append_file_chunk({"session_id": sid, "content": prefix, "literal": True})
        restart = toolkit.start_file_write({"path": "program.py"})
        self.assertTrue(restart["already_active"])
        self.assertEqual(restart["session_id"], sid)
        source = prefix + "print('done')\r\n"
        result = asyncio.run(toolkit.execute("write_file", {"path": "program.py", "content": source}, self.chat["id"]))
        self.assertTrue(result["ok"], result)
        self.assertEqual((self.root / "program.py").read_bytes(), source.encode("utf-8"))

    def test_recovered_write_rejects_changed_prefix_and_different_target(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "program.py"})["session_id"]
        toolkit.append_file_chunk({"session_id": sid, "content": "# existing\n", "literal": True})
        for args, code in [({"path": "program.py", "content": "print('only a suffix')"}, "staged_prefix_conflict"),
                           ({"path": "different.py", "content": "print('new')"}, "staged_target_mismatch"),
                           ({"path": "program.py", "content": ""}, "staged_content_required")]:
            result = asyncio.run(toolkit.execute("write_file", args, self.chat["id"]))
            self.assertFalse(result["ok"], result)
            self.assertEqual(result["code"], code)
            self.assertFalse(result["retry_unchanged"])
            self.assertEqual(result["active_drafts"][0]["pause"]["arguments"], {"session_id": sid})
        listing = asyncio.run(toolkit.execute("list_file_writes", {}, self.chat["id"]))
        self.assertIn("do not restart or repeatedly list", listing["next_step"])
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "# existing\n")
        self.assertFalse((self.root / "different.py").exists())
        self.assertFalse((self.root / "program.py").exists())

    def test_recovered_write_does_not_guess_multiple_targets(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        toolkit.start_file_write({"path": "one.txt"})
        toolkit.start_file_write({"path": "two.txt"})
        result = asyncio.run(toolkit.execute("write_file", {"content": "ambiguous"}, self.chat["id"]))
        self.assertEqual(result["code"], "staged_target_mismatch")
        explicit = asyncio.run(toolkit.execute("write_file", {"path": "two.txt", "content": "two"}, self.chat["id"]))
        self.assertTrue(explicit["ok"], explicit)
        single = asyncio.run(toolkit.execute("write_file", {"content": "one"}, self.chat["id"]))
        self.assertTrue(single["ok"], single)
        self.assertEqual((self.root / "one.txt").read_text(), "one")

    def test_recovered_identical_draft_finalizes_without_duplicate_content(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "same.txt"})["session_id"]
        toolkit.append_file_chunk({"session_id": sid, "content": "same"})
        result = asyncio.run(toolkit.execute("write_file", {"path": "same.txt", "content": "same"}, self.chat["id"]))
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["draft_changed"])
        self.assertEqual((self.root / "same.txt").read_text(), "same")

    def test_recovered_write_keeps_external_edits_before_finalization_or_approval(self):
        for confirm in (False, True):
            settings = self.settings.model_copy(update={"confirm_writes": confirm})
            toolkit = WorkspaceToolkit(settings, self.chat["id"])
            path = self.root / f"existing-{confirm}.txt"
            path.write_text("original")
            sid = toolkit.start_file_write({"path": path.name})["session_id"]
            if not confirm:
                path.write_text("user edit")
            result = asyncio.run(toolkit.execute("write_file", {"path": path.name, "content": "generated"}, self.chat["id"]))
            if confirm:
                path.write_text("user edit")
                action = result["pending_action"]
                with self.assertRaisesRegex(WorkspaceError, "Destination changed"):
                    execute_mutation(settings, action["action_type"], action["payload"], self.chat["id"], action["id"])
            else:
                self.assertFalse(result["ok"], result)
                self.assertIn("Destination changed", result["error"])
                self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "generated")
            self.assertEqual(path.read_text(), "user edit")

    def test_cutoff_tool_response_never_publishes_full_file_recovery(self):
        limited = answer(calls=[call("write_file", {"path": "cutoff.txt", "content": "looks valid but cut off"})])
        limited["choices"][0]["finish_reason"] = "length"
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "cutoff.txt"})]), limited,
            lambda m, k: answer(calls=[call("pause_file_write", {"session_id": self.session_from(m)})]),
            answer("Stopped without publishing."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["tool_log"][1]["result"]["code"], "staged_tool_output_limit")
        self.assertFalse((self.root / "cutoff.txt").exists())

    def test_staged_wrong_tool_explains_workflow_not_permission_denial(self):
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "new.txt"})]),
            answer(calls=[call("delete_file", {"path": "protected.txt"})]),
            lambda m, k: answer(calls=[call("pause_file_write", {"session_id": self.session_from(m)})]),
            answer("Draft retained."),
        ])
        (self.root / "protected.txt").write_text("protected")
        result = self.run_model(client)
        rejected = result["tool_log"][1]["result"]
        self.assertEqual(rejected["code"], "staged_tool_unavailable")
        self.assertIn("not a delete/overwrite denial", rejected["error"])
        self.assertEqual((self.root / "protected.txt").read_text(), "protected")

    def test_cutoff_initial_batch_cannot_bypass_staged_write_guard(self):
        limited = answer(calls=[call("start_file_write", {"path": "cutoff.txt"}, "start"),
                               call("write_file", {"path": "cutoff.txt", "content": "cut off"}, "write")])
        limited["choices"][0]["finish_reason"] = "length"
        client = ScriptedClient([
            limited,
            lambda m, k: answer(calls=[call("pause_file_write", {"session_id": self.session_from(m)})]),
            answer("Stopped without publishing."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["tool_log"][1]["result"]["code"], "staged_tool_output_limit")
        self.assertFalse((self.root / "cutoff.txt").exists())

    def test_assembly_is_lossless_and_keeps_parts(self):
        (self.root / "p1.txt").write_bytes(b"first\r\n")
        (self.root / "p2.txt").write_bytes("second \u20ac\n".encode("utf-8"))
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        result = toolkit.assemble_files({"path": "joined.txt", "parts": ["p1.txt", "p2.txt"]}, self.chat["id"])
        self.assertTrue(result["ok"])
        self.assertEqual((self.root / "joined.txt").read_bytes(), b"first\r\n" + "second \u20ac\n".encode("utf-8"))
        self.assertTrue((self.root / "p1.txt").exists())

    def test_range_read_reaches_past_default_file_limit(self):
        content = "prefix " * 100 + "\u20ac\nwanted at the real end\n"
        (self.root / "large.txt").write_text(content, encoding="utf-8")
        toolkit = WorkspaceToolkit(self.settings.model_copy(update={"max_file_bytes": 50}))
        result = toolkit.read_file({"path": "large.txt", "start_char": 700, "max_chars": 50})
        self.assertEqual(result["content"], content[700:750])
        self.assertFalse(result["source_truncated"])
        result = toolkit.read_file({"path": "large.txt", "max_chars": 10, "tail": True})
        self.assertEqual(result["content"], content[-10:])

    def test_staged_recovery_includes_outline_when_source_is_large(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "large.js"})["session_id"]
        content = "const APPS = {};\n" + "// filler\n" * 500 + "function launch() {}\n"
        toolkit.append_file_chunk({"session_id": sid, "content": content})
        recovered = staged_recovery_context(toolkit, 1000)
        self.assertIn("const APPS", str(recovered))
        self.assertIn("start_char", str(recovered))
        self.assertIn("Middle source omitted", str(recovered))
        self.assertEqual(toolkit.read_staged_file({"session_id": sid, "tail": True, "max_chars": 21})["content"], content[-21:])

    def test_small_context_emergency_trims_staged_history_only_under_pressure(self):
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": "Continue the file", "_agent_current_prompt": True},
            {"role": "assistant", "content": "A" * 32000, "_agent_staged_content": "session"},
        ]
        prepared, stats = prepare_messages_for_context(messages, [], 131072)
        self.assertFalse(stats["compacted"])
        self.assertEqual(prepared[-1]["content"], "A" * 32000)
        self.assertFalse(any(k.startswith("_agent_") for m in prepared for k in m))
        prepared, stats = prepare_messages_for_context(messages, [], 8192)
        self.assertTrue(stats["compacted"])
        self.assertIn("read_staged_file", prepared[-1]["content"])

    def test_image_rollover_pins_unresolved_batch_and_explains_other_evictions(self):
        def image(label, identity):
            return {"role": "user", "content": [
                {"type": "text", "text": label},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{identity}"}},
            ]}
        old = image("Visual content for workspace image old.png:", "old")
        batch = image("Managed image batch session=123 batch=456", "current")
        kept = active_visual_context([old, batch], "Caption all images", token_budget=1)
        self.assertIn(batch, kept)
        self.assertNotIn(old, kept)
        self.assertIn("old.png", str(kept))

    def test_image_checkpoint_keeps_exact_active_paths_and_manifest(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        session = {
            "id": "session", "folder_path": "photos", "counts": {"total": 30, "unresolved": 22},
            "completion_rule": "matching_sidecar", "active_batch": {"id": "batch", "item_paths": ["photos/messy name.jpg"]},
            "manifest_json_url": "/manifest",
        }
        with patch("app.agent_loop.image_sessions.active_session", return_value=session):
            checkpoint = context_checkpoint(self.settings.model_copy(update={"allow_image_tools": True}), self.chat["id"], "run", [], toolkit, 2)
        self.assertEqual(checkpoint["managed_image_session"]["active_batch"]["item_paths"], ["photos/messy name.jpg"])
        self.assertEqual(checkpoint["managed_image_session"]["manifest_json_url"], "/manifest")

    def test_token_calibration_does_not_oscillate(self):
        client = ModelClient(self.settings)
        client.context_estimate_scale = 1.75
        client.record_context_usage(
            {"usage": {"prompt_tokens": 1750}},
            {"estimated_tokens_after": 1750, "estimate_scale": 1.75},
        )
        self.assertEqual(client.context_estimate_scale, 1.75)

    def test_offset_blocks_reject_replayed_source_without_duplicate_bytes(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "part.txt"})["session_id"]
        block = parse_staged_content_blocks(
            f'<<<AGENT_FILE_CONTENT session_id="{sid}" offset_bytes="0" finish="false">>>\n'
            "first line\n<<<END_AGENT_FILE_CONTENT>>>"
        )
        result, _ = asyncio.run(apply_staged_content_blocks(toolkit, self.settings, block, self.chat["id"]))
        self.assertTrue(result[0]["result"]["ok"])
        result, _ = asyncio.run(apply_staged_content_blocks(toolkit, self.settings, block, self.chat["id"]))
        self.assertFalse(result[0]["result"]["ok"])
        self.assertIn("duplicate", result[0]["result"]["error"])
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "first line\n")

    def test_staged_content_does_not_decode_literal_marker_text(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "part.txt"})["session_id"]
        block = [{"session_id": sid, "content": "{{LT}} is literal\n", "finish": True}]
        result, _ = asyncio.run(apply_staged_content_blocks(toolkit, self.settings, block, self.chat["id"]))
        self.assertTrue(result[-1]["result"]["ok"])
        self.assertEqual((self.root / "part.txt").read_text(), "{{LT}} is literal\n")

    def test_concurrent_destination_edit_is_not_overwritten(self):
        target = self.root / "existing.txt"
        target.write_text("old")
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "existing.txt"})["session_id"]
        target.write_text("user's newer work")
        result, _ = asyncio.run(apply_staged_content_blocks(
            toolkit, self.settings,
            [{"session_id": sid, "content": "model work\n", "finish": True}], self.chat["id"],
        ))
        self.assertFalse(result[-1]["result"]["ok"])
        self.assertIn("Destination changed", result[-1]["result"]["error"])
        self.assertEqual(target.read_text(), "user's newer work")
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "model work\n")

    def test_normal_verbosity_preserves_full_tool_output(self):
        result = {"ok": True, "content": "text" * 5000, "stdout": "output" * 3000}
        self.assertEqual(compact_tool_result(self.settings, result), result)
        compact = compact_tool_result(self.settings.model_copy(update={"tool_result_verbosity": "compact"}), result)
        self.assertLess(len(compact["content"]), len(result["content"]))

    def test_summary_chunks_preserve_old_constraints_and_late_corrections(self):
        records = summary_record_chunks([
            {"role": "system", "content": "Original system"},
            {"role": "user", "content": "Old requirement: SECRET_INTERFACE " + "x" * 15000},
            {"role": "user", "content": "Correction: USE_NEW_INTERFACE"},
        ], 3000)
        self.assertGreater(len(records), 1)
        self.assertTrue(all(len(record) <= 3000 for record in records))
        self.assertIn("SECRET_INTERFACE", records[0])
        self.assertIn("USE_NEW_INTERFACE", records[-1])

    def test_failed_summary_preserves_prior_memory(self):
        messages = [
            {"role": "system", "content": "Original system"},
            {"role": "system", "content": "Earlier compacted memory: preserve accessible keyboard controls"},
            {"role": "user", "content": "Continue"},
        ]
        self.assertIn("accessible keyboard controls", fallback_continuation_memo(messages))

    def test_oversized_history_is_summarized_in_ordered_segments(self):
        class SummaryClient:
            def __init__(self):
                self.calls = []
                self.context_estimate_scale = 1
            async def context_capacity(self, _limit):
                return {"prompt_budget": 14000}
            def estimated_tokens(self, _messages, _tools):
                return 90000
            async def chat_completion(self, messages, **kwargs):
                self.calls.append(deepcopy(messages))
                return answer(f"merged continuation {len(self.calls)}")
        client = SummaryClient()
        messages = [
            {"role": "system", "content": "System"},
            {"role": "user", "content": "Old requirement XYZ " + "context " * 10000},
            {"role": "user", "content": "Latest requirement ABC"},
        ]
        memo = asyncio.run(semantic_continuation_memo(client, self.settings, messages, None))
        self.assertGreater(len(client.calls), 1)
        self.assertIn("Old requirement XYZ", str(client.calls[0]))
        self.assertIn("Latest requirement ABC", str(client.calls[-1]))
        self.assertIn("merged continuation 1", str(client.calls[1]))
        self.assertEqual(memo, f"merged continuation {len(client.calls)}")

    def test_legacy_windows_text_and_binary_read_guard(self):
        target = self.root / "legacy.txt"
        target.write_bytes("Euro \u20ac".encode("cp1252"))
        self.assertEqual(read_text_range(target, 0, 100)[0], "Euro \u20ac")
        target.write_bytes(b"binary\x00text")
        with self.assertRaisesRegex(WorkspaceError, "binary"):
            read_text_range(target, 0, 100)

    def test_prose_is_not_mistaken_for_finished_source(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        toolkit.start_file_write({"path": "app.js"})
        self.assertEqual(fallback_staged_content_blocks(toolkit, "Continue with the next part."), [])
        fenced = fallback_staged_content_blocks(toolkit, "```js\nconst a = 1;\n```")
        self.assertFalse(fenced[0]["finish"])

    def test_prior_attachment_paths_remain_available_without_resending_pixels(self):
        db.add_message(self.chat["id"], "user", "Inspect this image", {"context_files": ["photos/selected.png"]})
        db.add_message(self.chat["id"], "assistant", "Image inspected.")
        client = ScriptedClient([answer("Understood.")])
        self.run_model(client, "Now compare it with the other one.")
        self.assertIn("photos/selected.png", str(client.calls[0][0]))

    def test_patch_active_draft_then_continue_and_finalize_with_tool(self):
        first = "<html><script>\nconst a = 1;\n</script></html>\n"
        def repair(messages, kwargs):
            names = [tool["function"]["name"] for tool in kwargs["tools"]]
            self.assertIn("patch_staged_file", names)
            self.assertIn("finish_file_write", names)
            return answer(calls=[call("patch_staged_file", {
                "session_id": self.session_from(messages),
                "edits": [{"old_text": "{{LT}}/script{{GT}}{{LT}}/html{{GT}}\n", "new_text": ""}],
            })])
        def verify_current(messages, kwargs):
            snapshots = [m for m in messages if m.get("_agent_staged_content")]
            self.assertEqual(len(snapshots), 1)
            self.assertNotIn("</script>", snapshots[0]["content"])
            self.assertIn("const a = 1", snapshots[0]["content"])
            return self.block("const b = a + 1;\n</script></html>\n")(messages, kwargs)
        def finish(messages, kwargs):
            return answer(calls=[call("finish_file_write", {"session_id": self.session_from(messages)})])
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "fixed.html"})]),
            self.block(first), repair, verify_current, finish, answer("Finished and repaired."),
        ])
        result = self.run_model(client)
        self.assertEqual(result["assistant"], "Finished and repaired.")
        self.assertEqual((self.root / "fixed.html").read_text(), "<html><script>\nconst a = 1;\nconst b = a + 1;\n</script></html>\n")
        backup = next((self.root / ".agent_write_sessions").glob("*.recovery/*.before.txt"))
        self.assertEqual(backup.read_text(), first)

    def test_draft_patch_is_atomic_and_preserves_crlf_unicode(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "large.txt"})["session_id"]
        original = "one €\r\ntwo\r\n"
        toolkit.append_file_chunk({"session_id": sid, "content": original, "literal": True})
        with self.assertRaises(WorkspaceError):
            toolkit.patch_staged_file({"session_id": sid, "edits": [
                {"old_text": "one €", "new_text": "changed"}, {"old_text": "missing", "new_text": "bad"},
            ]})
        path = self.root / ".agent_write_sessions" / f"{sid}.tmp"
        self.assertEqual(path.read_bytes(), original.encode())
        result = toolkit.patch_staged_file({"session_id": sid, "edits": [{"old_text": "two\n", "new_text": "new\n"}]})
        self.assertEqual(path.read_bytes(), "one €\r\nnew\r\n".encode())
        self.assertEqual((self.root / result["backup_path"]).read_bytes(), original.encode())
        self.assertEqual(toolkit.write_store.load(sid)["chunks"][-1]["end_byte"], result["total_bytes"])

    def test_rewind_checks_utf8_boundary_and_retains_backup(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "large.txt"})["session_id"]
        toolkit.append_file_chunk({"session_id": sid, "content": "a€\nbad tail", "literal": True})
        for offset in (-1, 2, 3, 999, True):
            with self.assertRaises(WorkspaceError):
                toolkit.rewind_staged_file({"session_id": sid, "offset_bytes": offset})
        result = toolkit.rewind_staged_file({"session_id": sid, "offset_bytes": 5})
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "a€\n")
        self.assertEqual((self.root / result["backup_path"]).read_text(encoding="utf-8"), "a\u20ac\nbad tail")
        toolkit.rewind_staged_file({"session_id": sid, "offset_bytes": 0})
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "")

    def test_rejected_visible_code_is_retained_and_recovered_without_regeneration(self):
        captured = {}
        def malformed(messages, kwargs):
            sid = self.session_from(messages)
            captured["sid"] = sid
            captured["source"] = "const longText = '" + "x" * 4000 + "';\n"
            captured["raw"] = f'<<<AGENT_FILE_CONTENT session_id="{sid}" offset_bytes="0" finish="false">>>\n' + captured["source"]
            return answer(captured["raw"], reasoning="Reasoning retained separately")
        def inspect(messages, kwargs):
            self.assertIn("missing_end_marker", str(messages))
            self.assertIn("about 10000 file-content characters", messages[-1]["content"])
            toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
            saved = toolkit.write_store.available()[0]["rejected_responses"][-1]
            captured["saved"] = saved
            self.assertEqual((self.root / saved["response_path"]).read_text(), captured["raw"])
            return answer(calls=[call("read_file", {"path": saved["response_path"], "tail": True, "max_chars": 100})])
        def recover(messages, kwargs):
            saved = captured["saved"]
            return answer(calls=[call("recover_staged_response", {
                "session_id": captured["sid"], "response_id": saved["response_id"],
                "start_char": saved["content_start_char"], "end_char": saved["total_chars"],
            })])
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "recovered.js"})]),
            malformed, inspect, recover,
            lambda m, k: answer(calls=[call("finish_file_write", {"session_id": captured["sid"]})]),
            answer("Recovered."),
        ])
        self.settings.max_write_chunk_chars = 20000
        result = self.run_model(client)
        self.assertEqual((self.root / "recovered.js").read_text(), captured["source"])
        rejected_trace = result["agent_trace"][1]
        self.assertEqual(rejected_trace["content_tail"], captured["raw"][-1500:])
        self.assertIn("staged_rejection", rejected_trace)
        record = json.loads((self.root / captured["saved"]["record_path"]).read_text())
        self.assertEqual(record["reasoning"], "Reasoning retained separately")

    def test_recovery_rejects_stale_ranges_replays_and_framing(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "large.txt"})["session_id"]
        raw = f'<<<AGENT_FILE_CONTENT session_id="{sid}" offset_bytes="0" finish="false">>>\nhello\n'
        saved = toolkit.write_store.retain_response(sid, toolkit.write_sessions[sid], raw, "", staged_response_diagnostic(raw))
        args = {"session_id": sid, "response_id": saved["response_id"], "start_char": saved["content_start_char"], "end_char": len(raw)}
        for start, end in ((0, len(raw)), (len(raw), len(raw)), (saved["content_start_char"], len(raw) + 1)):
            with self.assertRaises(WorkspaceError):
                toolkit.recover_staged_response({**args, "start_char": start, "end_char": end})
        result = toolkit.recover_staged_response(args)
        self.assertEqual(result["recovered_chars"], 6)
        self.assertFalse((self.root / "large.txt").exists())
        with self.assertRaisesRegex(WorkspaceError, "changed since"):
            toolkit.recover_staged_response(args)
        self.assertEqual(toolkit.read_staged_file({"session_id": sid})["content"], "hello\n")

    def test_response_recovery_uses_read_offsets_and_preserves_original_newlines(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "newlines.txt"})["session_id"]
        raw = f'<<<AGENT_FILE_CONTENT session_id="{sid}" offset_bytes="0" finish="false">>>\r\nfirst\r\nEuro \u20ac\r\n'
        saved = toolkit.write_store.retain_response(sid, toolkit.write_sessions[sid], raw, "", staged_response_diagnostic(raw))
        result = toolkit.read_file({"path": saved["response_path"], "start_char": saved["content_start_char"]})
        self.assertEqual(result["content"], "first\nEuro \u20ac\n")
        toolkit.recover_staged_response({"session_id": sid, "response_id": saved["response_id"],
                                        "start_char": saved["content_start_char"], "end_char": saved["total_chars"]})
        self.assertEqual((self.root / ".agent_write_sessions" / f"{sid}.tmp").read_bytes(), "first\r\nEuro \u20ac\r\n".encode())

    def test_empty_unfinished_blocks_do_not_reset_progress_guard(self):
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "empty.txt"})]),
            self.block(""), self.block(""), self.block(""),
        ])
        result = self.run_model(client)
        self.assertIn("makes no progress", result["assistant"])
        self.assertEqual(client.position, 4)

    def test_pause_allows_other_project_work_then_resume(self):
        captured = {}
        def pause_draft(messages, kwargs):
            captured["sid"] = self.session_from(messages)
            return answer(calls=[call("pause_file_write", {"session_id": captured["sid"]})])
        def other_file(messages, kwargs):
            self.assertIn("write_file", [t["function"]["name"] for t in kwargs["tools"]])
            self.assertFalse((self.root / "large.txt").exists())
            return answer(calls=[call("write_file", {"path": "other.txt", "content": "dependency"})])
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "large.txt"})]), self.block("first\n"),
            pause_draft, other_file,
            lambda m, k: answer(calls=[call("start_file_write", {"path": "large.txt", "resume_session_id": captured["sid"]})]),
            self.block("second\n", True), answer("Done."),
        ])
        self.run_model(client)
        self.assertEqual((self.root / "large.txt").read_text(), "first\nsecond\n")
        self.assertEqual((self.root / "other.txt").read_text(), "dependency")

    def test_explicit_finish_still_requires_write_approval(self):
        self.settings.confirm_writes = True
        events = []

        async def progress(event):
            events.append(event)

        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "large.txt"})]), self.block("complete\n"),
            lambda m, k: answer(calls=[call("finish_file_write", {"session_id": self.session_from(m)})]),
        ])
        result = self.run_model(client, progress=progress)
        self.assertIn("waiting for approval", result["assistant"])
        self.assertFalse((self.root / "large.txt").exists())
        self.assertEqual(len(result["pending_actions"]), 1)
        rounds = [event for event in events if event["type"] == "round_start"]
        self.assertEqual([(event["phase"], event.get("path")) for event in rounds],
                         [("agent", None), ("staged", "large.txt"), ("staged", "large.txt")])
        end_events = [event for event in events if event["type"] == "tool_end"]
        self.assertEqual([event["tool"] for event in end_events],
                         ["start_file_write", "append_file_content_block", "finish_file_write"])
        self.assertTrue(end_events[-1]["pending"])
        self.assertTrue(all(kwargs["stream"] for _, kwargs in client.calls))

    def test_repeated_draft_read_cycle_stops_but_distinct_reads_are_allowed(self):
        def read(start):
            return lambda m, k: answer(calls=[call("read_staged_file", {
                "session_id": self.session_from(m), "start_char": start, "max_chars": 5,
            })])
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "many.txt"})]), self.block("a" * 100 + "\n"),
            *[read(i) for i in range(10)], self.block("end\n", True), answer("Done."),
        ])
        self.assertEqual(self.run_model(client)["assistant"], "Done.")
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "loop.txt"})]), self.block("first\n"),
            *[read(0) for _ in range(6)], answer("Draft retained for continuation."),
        ])
        result = self.run_model(client)
        self.assertIn("cycle", result["assistant"])
        self.assertEqual(client.position, 9)
        self.assertFalse((self.root / "loop.txt").exists())

    def test_three_bad_frames_stop_with_correct_diagnostic_and_full_retention(self):
        def bad(messages, kwargs):
            return answer(f'<<<AGENT_FILE_CONTENT session_id="{self.session_from(messages)}" offset_bytes="0" finish="false">>>\nvisible code')
        client = ScriptedClient([
            answer(calls=[call("start_file_write", {"path": "bad.js"})]), bad, bad, bad,
        ])
        result = self.run_model(client)
        self.assertIn("omitted or malformed", result["assistant"])
        self.assertNotIn("instead of the required visible", result["assistant"])
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        saved = toolkit.write_store.available()[0]["rejected_responses"]
        self.assertEqual(len(saved), 3)
        self.assertTrue(all((self.root / item["response_path"]).exists() for item in saved))
        self.assertEqual(client.position, 4)

    def test_draft_tools_reject_cross_chat_paused_and_pending_edits(self):
        toolkit = WorkspaceToolkit(self.settings, self.chat["id"])
        sid = toolkit.start_file_write({"path": "large.txt"})["session_id"]
        toolkit.append_file_chunk({"session_id": sid, "content": "old"})
        patch_args = {"session_id": sid, "edits": [{"old_text": "old", "new_text": "new"}]}
        other = WorkspaceToolkit(self.settings, "other")
        with self.assertRaises(WorkspaceError):
            other.patch_staged_file(patch_args)
        toolkit.settings.confirm_writes = True
        stale = WorkspaceToolkit(toolkit.settings, self.chat["id"])
        stale.start_file_write({"path": "large.txt", "resume_session_id": sid})
        toolkit.finish_file_write({"session_id": sid}, self.chat["id"])
        with self.assertRaisesRegex(WorkspaceError, "waiting for approval"):
            stale.patch_staged_file(patch_args)
        with self.assertRaises(WorkspaceError):
            stale.finish_file_write({"session_id": sid}, self.chat["id"])


if __name__ == "__main__":
    unittest.main()
