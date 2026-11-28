from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import config, db
from app.agent_loop import run_agent
from app.config import AppSettings
from app.lmstudio_client import LMStudioContextError


class RecordingClient:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.last_context_stats = {
            "context_limit": 32768,
            "prompt_budget": 24576,
            "output_reserve": 8192,
            "estimated_tokens_before": 100,
            "estimated_tokens_after": 100,
            "compacted": False,
        }

    async def chat_completion(self, messages, **_kwargs):
        self.messages = messages
        return {
            "choices": [{"message": {"role": "assistant", "content": "Replay complete."}, "finish_reason": "stop"}],
            "usage": {"completion_tokens": 4},
        }


class RolloverClient:
    def __init__(self) -> None:
        self.calls: list[list[dict]] = []
        self.last_context_stats = {
            "context_limit": 20_000,
            "prompt_budget": 12_000,
            "output_reserve": 8_000,
            "estimated_tokens_before": 100,
            "estimated_tokens_after": 100,
            "compacted": False,
        }

    async def context_capacity(self, _max_tokens=None):
        return {
            "context_limit": 20_000,
            "prompt_budget": 12_000,
            "output_reserve": 8_000,
            "model": "test-model",
            "source": "test",
        }

    def estimated_tokens(self, messages, _tools=None):
        if any("Verified harness checkpoint" in str(item.get("content")) for item in messages):
            return 1500
        return 11_000

    async def chat_completion(self, messages, **_kwargs):
        self.calls.append(messages)
        last_content = str(messages[-1].get("content") or "")
        content = "Continue from the verified state." if "continuation memo" in last_content.lower() else "Rollover complete."
        return {
            "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"completion_tokens": 4},
        }


class RejectingContextClient(RolloverClient):
    def estimated_tokens(self, _messages, _tools=None):
        return 1000

    async def chat_completion(self, messages, **_kwargs):
        self.calls.append(messages)
        last_content = str(messages[-1].get("content") or "")
        if "continuation memo" in last_content.lower():
            return {
                "choices": [{"message": {"role": "assistant", "content": "Retry from checkpoint."}, "finish_reason": "stop"}],
                "usage": {"completion_tokens": 4},
            }
        if any("Verified harness checkpoint" in str(item.get("content")) for item in messages):
            return {
                "choices": [{"message": {"role": "assistant", "content": "Recovered after overflow."}, "finish_reason": "stop"}],
                "usage": {"completion_tokens": 4},
            }
        raise LMStudioContextError("context window rejected")


class RerunTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_db_path = db.DB_PATH
        self._original_settings_path = config.SETTINGS_PATH
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name) / "workspace"
        self.root.mkdir()
        db.DB_PATH = Path(self._temporary.name) / "agent.db"
        config.SETTINGS_PATH = Path(self._temporary.name) / "settings.json"
        db.init_db()
        self.workspace = db.create_workspace(str(self.root), "Rerun")
        self.chat = db.create_chat("Rerun test", self.workspace["id"])
        self.settings = AppSettings(workspace_root=str(self.root), model="test-model", model_context_tokens=32768)
        db.save_settings(self.settings)

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db_path
        config.SETTINGS_PATH = self._original_settings_path
        self._temporary.cleanup()

    def test_latest_prompt_rerun_removes_result_but_keeps_logs(self) -> None:
        first_prompt = db.add_message(self.chat["id"], "user", "First")
        db.add_message(self.chat["id"], "assistant", "First result")
        latest_prompt = db.add_message(self.chat["id"], "user", "Mistaken prompt", {"context_files": ["guide.txt"]})
        pending = db.create_pending_action(self.chat["id"], "write_file", {"path": "draft.txt", "content": "draft"})
        db.add_message(
            self.chat["id"],
            "assistant",
            "Waiting for approval",
            {"pending_action_ids": [pending["id"]]},
        )
        db.add_log(self.workspace["id"], self.chat["id"], "info", "test_run", {"kept": True})

        prepared = db.prepare_rerun(self.chat["id"], latest_prompt["id"], "Corrected prompt")

        self.assertFalse(prepared["branched"])
        self.assertEqual(prepared["chat"]["id"], self.chat["id"])
        self.assertEqual(prepared["prompt"]["content"], "Corrected prompt")
        remaining = db.list_messages(self.chat["id"])
        self.assertEqual([item["role"] for item in remaining], ["user", "assistant", "user"])
        self.assertEqual([item["id"] for item in remaining if item["role"] == "user"], [first_prompt["id"], latest_prompt["id"]])
        self.assertEqual(db.get_pending_action(pending["id"])["status"], "rejected")
        self.assertEqual(db.list_logs(chat_id=self.chat["id"])[0]["event"], "test_run")

    def test_older_prompt_rerun_branches_and_preserves_source(self) -> None:
        first_prompt = db.add_message(self.chat["id"], "user", "Original first", {"context_files": ["image.png"]})
        db.add_message(self.chat["id"], "assistant", "First result")
        db.add_message(self.chat["id"], "user", "Later prompt")
        db.add_message(self.chat["id"], "assistant", "Later result")

        prepared = db.prepare_rerun(self.chat["id"], first_prompt["id"], "Edited branch prompt")

        self.assertTrue(prepared["branched"])
        self.assertNotEqual(prepared["chat"]["id"], self.chat["id"])
        self.assertEqual(prepared["chat"]["workspace_id"], self.workspace["id"])
        self.assertEqual(prepared["prompt"]["content"], "Edited branch prompt")
        self.assertEqual(prepared["prompt"]["metadata"]["context_files"], ["image.png"])
        self.assertEqual(len(db.list_messages(prepared["chat"]["id"])), 1)
        self.assertEqual(db.get_message(first_prompt["id"])["content"], "Original first")
        self.assertEqual(len(db.list_messages(self.chat["id"])), 4)

    def test_branch_strips_stale_pending_action_references(self) -> None:
        prompt = db.add_message(self.chat["id"], "user", "Prompt")
        result = db.add_message(self.chat["id"], "assistant", "Result", {"pending_action_ids": ["source-action"]})

        branch = db.branch_chat(self.chat["id"], result["id"])

        copied = branch["marker_message"]
        self.assertEqual(copied["content"], "Result")
        self.assertNotIn("pending_action_ids", copied["metadata"])
        self.assertEqual(db.get_message(prompt["id"])["content"], "Prompt")

    def test_existing_prompt_replay_restores_context_without_duplicate(self) -> None:
        (self.root / "guide.txt").write_text("Important attachment content", encoding="utf-8")
        prompt = db.add_message(self.chat["id"], "user", "Use the guide", {"context_files": ["guide.txt"]})
        client = RecordingClient()

        with patch("app.agent_loop.ModelClient", return_value=client):
            asyncio.run(
                run_agent(
                    self.chat["id"],
                    prompt["content"],
                    [],
                    self.settings,
                    existing_user_message_id=prompt["id"],
                )
            )

        stored = db.list_messages(self.chat["id"])
        self.assertEqual(sum(item["role"] == "user" for item in stored), 1)
        replayed = next(item for item in client.messages if item["role"] == "user")
        self.assertIn("Important attachment content", str(replayed["content"]))

    def test_long_run_rolls_context_and_persists_checkpoint(self) -> None:
        client = RolloverClient()
        events: list[dict] = []

        async def progress(event: dict) -> None:
            events.append(event)

        with patch("app.agent_loop.ModelClient", return_value=client):
            result = asyncio.run(
                run_agent(
                    self.chat["id"],
                    "Inspect the workspace carefully",
                    [],
                    self.settings,
                    progress=progress,
                )
            )

        self.assertEqual(result["assistant"], "Rollover complete.")
        self.assertTrue(any(item.get("kind") == "context_rollover" for item in result["agent_trace"]))
        self.assertTrue(any(item.get("type") == "context" and item.get("rollover") for item in events))
        context = db.get_chat_context(self.chat["id"])
        self.assertIsNotNone(context)
        self.assertIn("Verified outcome", context["summary"])
        self.assertEqual(context["rollover_count"], 1)

    def test_editing_history_invalidates_persisted_context(self) -> None:
        message = db.add_message(self.chat["id"], "user", "Original")
        db.save_chat_context(self.chat["id"], "memory", {"state": "old"}, 2)

        db.update_message(message["id"], "Edited")

        self.assertIsNone(db.get_chat_context(self.chat["id"]))

    def test_context_rejection_forces_one_rollover_and_retries(self) -> None:
        client = RejectingContextClient()
        events: list[dict] = []

        async def progress(event: dict) -> None:
            events.append(event)

        with patch("app.agent_loop.ModelClient", return_value=client):
            result = asyncio.run(
                run_agent(
                    self.chat["id"],
                    "Continue despite a server context rejection",
                    [],
                    self.settings,
                    progress=progress,
                )
            )

        self.assertEqual(result["assistant"], "Recovered after overflow.")
        self.assertTrue(any("model server context rejection" in item.get("text", "") for item in events))


if __name__ == "__main__":
    unittest.main()
