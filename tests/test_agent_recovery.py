from __future__ import annotations

import asyncio
import unittest
from tempfile import TemporaryDirectory

from app.agent_loop import (
    BASE_SYSTEM_PROMPT,
    active_visual_context,
    apply_staged_content_blocks,
    build_system_prompt,
    changed_files_from_log,
    completion_limit_recovery_allowed,
    completion_limit_was_reached,
    completion_token_limit,
    empty_final_fallback,
    parse_staged_content_blocks,
    pop_active_run_changed_files,
    repeating_tool_cycle,
    recent_tool_context,
    response_token_usage,
    rolled_context_messages,
    staged_block_has_explicit_file_end,
    staged_write_chunk_chars,
    staged_write_instruction,
    track_active_run_changed_files,
    trace_model_round,
    tool_call_fingerprint,
)
from app.config import AppSettings
from app.lmstudio_client import estimate_context_tokens, prepare_messages_for_context
from app.tools.workspace_tools import WorkspaceToolkit, apply_text_edits, make_read_result, replace_compatible_text
from app.workspace.sandbox import WorkspaceError


class AgentRecoveryTests(unittest.TestCase):
    def test_changed_files_are_deduplicated_and_exclude_failed_or_pending_writes(self) -> None:
        log = [
            {"tool": "write_file", "result": {"ok": True, "operation": "write_file", "path": "new.txt", "change_type": "created"}},
            {"tool": "apply_patch", "result": {"ok": True, "operation": "apply_patch", "path": "new.txt", "change_type": "modified"}},
            {"tool": "replace_in_file", "result": {"ok": False, "operation": "replace_in_file", "path": "failed.py"}},
            {"tool": "write_file", "result": {"ok": True, "pending": True, "path": "waiting.txt"}},
            {
                "tool": "complete_image_batch",
                "result": {
                    "ok": True,
                    "operation": "image_sidecars",
                    "files": [
                        {"path": "images/one.txt", "change_type": "created"},
                        {"path": "images/two.txt", "change_type": "modified"},
                    ],
                },
            },
            {
                "tool": "recover_write_without_path",
                "result": {
                    "ok": True,
                    "finish_result": {
                        "ok": True,
                        "operation": "finish_file_write",
                        "path": "page.html",
                        "change_type": "created",
                    },
                },
            },
        ]

        self.assertEqual(
            changed_files_from_log(log),
            [
                {"path": "new.txt", "change_type": "created"},
                {"path": "images/one.txt", "change_type": "created"},
                {"path": "images/two.txt", "change_type": "modified"},
                {"path": "page.html", "change_type": "created"},
            ],
        )

        track_active_run_changed_files("chat-test", log)
        self.assertEqual(pop_active_run_changed_files("chat-test"), changed_files_from_log(log))
        self.assertEqual(pop_active_run_changed_files("chat-test"), [])

    def test_replace_accepts_lf_anchor_in_crlf_file(self) -> None:
        original = "first\r\nsecond\r\nthird\r\n"

        updated = replace_compatible_text(original, "second\nthird", "changed\nlines")

        self.assertEqual(updated, "first\r\nchanged\r\nlines\r\n")
        self.assertNotIn("\r\r\n", updated)

    def test_apply_patch_preserves_crlf_style(self) -> None:
        original = "alpha\r\nbeta\r\ngamma\r\n"

        updated, replacements = apply_text_edits(
            original,
            [{"old_text": "alpha\nbeta", "new_text": "one\ntwo"}],
        )

        self.assertEqual(replacements, 1)
        self.assertEqual(updated, "one\r\ntwo\r\ngamma\r\n")

    def test_partial_read_is_not_reported_as_source_truncation(self) -> None:
        result = make_read_result(
            "sample.html",
            "html",
            "middle",
            False,
            {
                "start_char": 100,
                "end_char": 106,
                "total_chars_returned_by_reader": 500,
                "tail": False,
                "partial": True,
            },
        )

        self.assertTrue(result["partial"])
        self.assertFalse(result["truncated"])
        self.assertFalse(result["source_truncated"])
        self.assertIn("not a read failure", result["range_note"])

    def test_empty_final_fallback_is_visible_and_actionable(self) -> None:
        message = empty_final_fallback(
            [
                {"tool": "read_file", "result": {"ok": True}},
                {"tool": "apply_patch", "result": {"ok": False, "error": "anchor missing"}},
            ]
        )

        self.assertIn("without a visible final response", message)
        self.assertIn("1 successful and 1 failed", message)
        self.assertIn("anchor missing", message)

    def test_tool_fingerprint_ignores_argument_order(self) -> None:
        first = tool_call_fingerprint("read_file", {"path": "a.txt", "max_chars": 20})
        second = tool_call_fingerprint("read_file", {"max_chars": 20, "path": "a.txt"})

        self.assertEqual(first, second)

    def test_detects_alternating_tool_cycle(self) -> None:
        self.assertEqual(repeating_tool_cycle(["a", "b", "a", "b", "a", "b"]), 2)
        self.assertEqual(repeating_tool_cycle(["a", "b", "a", "c", "a", "b"]), 0)

    def test_no_op_patch_is_rejected(self) -> None:
        with self.assertRaisesRegex(WorkspaceError, "no-op"):
            apply_text_edits("alpha\r\nbeta\r\n", [{"old_text": "alpha\nbeta", "new_text": "alpha\nbeta"}])

    def test_context_budget_compacts_old_tool_payloads(self) -> None:
        messages = [{"role": "system", "content": "system"}, {"role": "user", "content": "inspect the file"}]
        for index in range(8):
            call_id = f"call-{index}"
            messages.append(
                {
                    "role": "assistant",
                    "content": "checking",
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": "read_file", "arguments": '{"path":"large.html"}'},
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "content": '{"ok":true,"path":"large.html","content":"' + ("x" * 30_000) + '"}',
                }
            )

        prepared, stats = prepare_messages_for_context(messages, [], 32_768)

        self.assertTrue(stats["compacted"])
        self.assertLessEqual(stats["estimated_tokens_after"], stats["prompt_budget"])
        self.assertLess(estimate_context_tokens(prepared), estimate_context_tokens(messages))
        self.assertTrue(any("context budget" in str(item.get("content")) for item in prepared if item.get("role") == "tool"))

    def test_rollover_preserves_current_attachments_and_latest_runtime_visual(self) -> None:
        current = [
            {"type": "text", "text": "Inspect this screenshot"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,current"}},
        ]
        runtime_visual = {
            "role": "user",
            "content": [
                {"type": "text", "text": "Browser visual observation for localhost"},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,runtime"}},
            ],
        }
        messages = [
            {"role": "system", "content": "system"},
            {"role": "user", "content": current, "_agent_current_prompt": True},
            runtime_visual,
        ]

        visuals = active_visual_context(messages, current)
        rolled = rolled_context_messages(
            messages[0],
            current,
            "older memory",
            "continue testing",
            {"changed_files": []},
            [],
            visuals,
        )

        self.assertEqual(len(visuals), 1)
        current_message = next(item for item in rolled if item.get("_agent_current_prompt"))
        self.assertEqual(current_message["content"], current)
        self.assertTrue(any(item.get("content") == runtime_visual["content"] for item in rolled))
        self.assertIn("Verified harness checkpoint", rolled[-1]["content"])

    def test_recent_tool_context_compacts_oversized_payloads(self) -> None:
        messages = [
            {
                "role": "assistant",
                "content": "reading",
                "tool_calls": [
                    {
                        "id": "call-1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path":"large.html"}'},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call-1",
                "content": '{"ok":true,"path":"large.html","content":"' + ("x" * 40_000) + '"}',
            },
        ]

        retained = recent_tool_context(messages, token_budget=2000)

        self.assertEqual(len(retained), 2)
        self.assertIn("Older tool payload omitted", retained[1]["content"])

    def test_staged_chunk_shrinks_for_small_context(self) -> None:
        settings = AppSettings(workspace_root=".", max_write_chunk_chars=30_000)

        self.assertEqual(staged_write_chunk_chars(settings, {"context_limit": 8192}), 6144)
        self.assertEqual(staged_write_chunk_chars(settings, {"context_limit": 131072}), 30000)

    def test_completion_limits_are_generous_and_phase_specific(self) -> None:
        settings = AppSettings(
            workspace_root=".",
            agent_completion_token_limit=24_576,
            staged_completion_token_limit=32_768,
        )

        self.assertEqual(completion_token_limit(settings), 24_576)
        self.assertEqual(completion_token_limit(settings, "staged"), 32_768)
        self.assertEqual(completion_token_limit(settings, "final"), 8192)

    def test_completion_recovery_has_consecutive_and_run_caps(self) -> None:
        self.assertTrue(completion_limit_recovery_allowed(1, 1))
        self.assertTrue(completion_limit_recovery_allowed(2, 4))
        self.assertFalse(completion_limit_recovery_allowed(3, 3))
        self.assertFalse(completion_limit_recovery_allowed(1, 5))

    def test_completion_limit_detection_handles_incorrect_stop_reason(self) -> None:
        self.assertTrue(completion_limit_was_reached({}, "length", 24_576))
        self.assertTrue(
            completion_limit_was_reached(
                {"usage": {"completion_tokens": 24_576}},
                "stop",
                24_576,
            )
        )
        self.assertFalse(
            completion_limit_was_reached(
                {"usage": {"completion_tokens": 1200}},
                "stop",
                24_576,
            )
        )

    def test_trace_records_finish_reason(self) -> None:
        trace = trace_model_round(1, {"content": "partial"}, [], "length")

        self.assertEqual(trace["finish_reason"], "length")

    def test_trace_records_authoritative_lmstudio_token_usage(self) -> None:
        response = {
            "usage": {
                "prompt_tokens": 4487,
                "completion_tokens": 6990,
                "total_tokens": 11477,
                "completion_tokens_details": {"reasoning_tokens": 6950},
            },
            "stats": {
                "total_draft_tokens_count": 5430,
                "accepted_draft_tokens_count": 4275,
            },
            "system_fingerprint": "test-model@q5",
        }
        usage = response_token_usage(
            response,
            {"estimated_tokens_after": 4200, "context_limit": 190000, "source": "LM Studio loaded context"},
        )
        trace = trace_model_round(1, {"content": "working"}, [], "tool_calls", usage)

        self.assertEqual(usage["prompt_tokens"], 4487)
        self.assertEqual(usage["reasoning_tokens"], 6950)
        self.assertEqual(usage["accepted_draft_tokens_count"], 4275)
        self.assertEqual(usage["context_percent"], 6.0)
        self.assertEqual(trace["token_usage"], usage)

    def test_context_budget_reserves_requested_completion_limit(self) -> None:
        _, stats = prepare_messages_for_context(
            [{"role": "system", "content": "system"}, {"role": "user", "content": "hello"}],
            [],
            169_616,
            output_reserve_tokens=32_768,
        )

        self.assertEqual(stats["output_reserve"], 32_768)
        self.assertEqual(stats["prompt_budget"], 136_848)

    def test_staged_instruction_uses_exact_session_and_empty_finalization(self) -> None:
        with TemporaryDirectory() as root:
            settings = AppSettings(workspace_root=root)
            toolkit = WorkspaceToolkit(settings)
            started = toolkit.start_file_write({"path": "page.html"})

            instruction = staged_write_instruction(toolkit, settings, {"context_limit": 32768}, retry=True)

            self.assertIn(f'session_id="{started["session_id"]}"', instruction)
            self.assertNotIn('session_id="SESSION_ID"', instruction)
            self.assertIn("no content between the marker lines", instruction)
            self.assertIn("Use patch_staged_file", instruction)
            self.assertIn("finish_file_write when complete", instruction)
            self.assertIn("previous response did not contain a usable complete block", instruction)
            self.assertIn("read, patch, rewind", started["message"])

    def test_only_explicit_document_end_tags_auto_finalize(self) -> None:
        self.assertTrue(staged_block_has_explicit_file_end("page.html", "<html><body>ok</body></html>\n"))
        self.assertTrue(staged_block_has_explicit_file_end("icon.svg", "<svg></svg>"))
        self.assertFalse(staged_block_has_explicit_file_end("page.html", "<html><body>partial"))
        self.assertFalse(staged_block_has_explicit_file_end("script.py", "print('done')\n"))

    def test_empty_staged_block_can_explicitly_finalize(self) -> None:
        blocks = parse_staged_content_blocks(
            '<<<AGENT_FILE_CONTENT session_id="session-1" finish="true">>>\n'
            "<<<END_AGENT_FILE_CONTENT>>>"
        )

        self.assertEqual(blocks, [{"session_id": "session-1", "finish": True, "content": ""}])

    def test_staged_block_tolerates_single_closing_angle_on_opening_marker(self) -> None:
        blocks = parse_staged_content_blocks(
            '<<<AGENT_FILE_CONTENT session_id="session-1" finish="true">\n'
            "<!doctype html><html><body>recovered</body></html>\n"
            "<<<END_AGENT_FILE_CONTENT>>>"
        )

        self.assertEqual(len(blocks), 1)
        self.assertEqual(blocks[0]["session_id"], "session-1")
        self.assertTrue(blocks[0]["finish"])
        self.assertIn("<body>recovered</body>", blocks[0]["content"])

    def test_complete_html_labeled_unfinished_stays_staged(self) -> None:
        class FakeToolkit:
            def __init__(self) -> None:
                self.write_sessions = {"session-1": {"path": "page.html"}}
                self.appended: list[str] = []
                self.finished: list[str] = []

            def append_file_chunk(self, args: dict[str, str]) -> dict[str, object]:
                self.appended.append(args["content"])
                return {"ok": True, "bytes": len(args["content"]), "total_bytes": len("".join(self.appended))}

            def finish_file_write(self, args: dict[str, str], chat_id: str) -> dict[str, object]:
                self.finished.append(args["session_id"])
                return {"ok": True, "path": "page.html", "pending": False}

        toolkit = FakeToolkit()
        results, pending = asyncio.run(
            apply_staged_content_blocks(
                toolkit,  # type: ignore[arg-type]
                AppSettings(workspace_root=".", max_write_chunk_chars=8000),
                [
                    {
                        "session_id": "session-1",
                        "finish": False,
                        "content": "<!doctype html><html><body>done</body></html>",
                    }
                ],
                "chat-1",
            )
        )

        self.assertFalse(pending)
        self.assertEqual(toolkit.finished, [])
        self.assertFalse(results[0]["result"]["auto_finalize"])
        self.assertEqual(len(results), 1)

    def test_system_prompt_does_not_give_old_staged_tool_workflow(self) -> None:
        prompt = build_system_prompt(AppSettings(workspace_root="."))

        self.assertNotIn("append_file_chunk chunks", prompt)
        self.assertIn("staged read/repair/recovery tools remain available", prompt)

    def test_system_prompt_requests_temporary_file_cleanup(self) -> None:
        self.assertIn("temporary debug or patch helper files", BASE_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
