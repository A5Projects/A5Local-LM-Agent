import json
from pathlib import Path
import unittest

from app.agent_loop import trace_model_round
from app.reasoning import assistant_text, malformed_reasoning_boundary, split_reasoning


class ReasoningTests(unittest.TestCase):
    def test_inline_envelopes_and_literal_examples(self):
        cases = json.loads(Path(__file__).with_name("reasoning_cases.json").read_text())
        for case in cases:
            with self.subTest(text=case["text"]):
                self.assertEqual(split_reasoning(case["text"]), (case["thinking"], case["answer"]))

    def test_explicit_fields_are_authoritative_even_for_leading_tag(self):
        for key in ("reasoning_content", "reasoning"):
            message = {key: 'Consider `</think>` literally.', "content": "<think> is the tag to document."}
            self.assertEqual(assistant_text(message), (message[key], message["content"]))
            trace = trace_model_round(1, message, [])
            self.assertEqual(trace["reasoning"], message[key])
            self.assertEqual(trace["content"], message["content"])

    def test_specific_server_boundary_signature_not_ordinary_code_answers(self):
        self.assertTrue(malformed_reasoning_boundary({"reasoning_content": "Filtering: strip `<think>...", "content": "`, `<thinking>`, and other examples."}))
        self.assertTrue(malformed_reasoning_boundary({"reasoning_content": "Example `<|im_start|>...", "content": ""}))
        self.assertFalse(malformed_reasoning_boundary({"reasoning_content": "Document the tags.", "content": "Use `<think>...</think>`."}))
        self.assertFalse(malformed_reasoning_boundary({"reasoning_content": "Example `<think>` is valid.", "content": "Done."}))
        self.assertFalse(malformed_reasoning_boundary({"content": "Planning: I will explain `<think>` now."}))

    def test_removed_tag_leaves_code_span_split_across_fields(self):
        for delimiter in ("`", "``"):
            self.assertTrue(malformed_reasoning_boundary({
                "reasoning_content": "I need to make the edits.\n1. Filtering: strip " + delimiter + " ",
                "content": delimiter + " blocks and reasoning_content remnants from streamed text.",
            }))
        for reasoning, content in [
            ("Discuss `literal`", "` blocks are examples."),
            ("Code follows: ```", "``` blocks"),
            ("Consider ` ", "`valid_code` is the answer."),
            ("Finished reasoning.", "` blocks are examples."),
        ]:
            self.assertFalse(malformed_reasoning_boundary({"reasoning_content": reasoning, "content": content}))
