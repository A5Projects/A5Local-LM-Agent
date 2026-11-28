from __future__ import annotations

import asyncio
from pathlib import Path
import tempfile
import unittest

from PIL import Image, ImageDraw, ImageFont

from app import config, db, image_sessions
from app.agent_loop import evict_managed_visuals
from app.config import AppSettings
from app.tools.workspace_tools import WorkspaceToolkit


class ImageSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._original_db_path = db.DB_PATH
        self._original_settings_path = config.SETTINGS_PATH
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name) / "workspace"
        self.root.mkdir()
        db.DB_PATH = Path(self._temporary.name) / "agent.db"
        config.SETTINGS_PATH = Path(self._temporary.name) / "settings.json"
        db.init_db()
        self.workspace = db.create_workspace(str(self.root), "Images")
        self.chat = db.create_chat("Image test", self.workspace["id"])
        self.settings = AppSettings(
            workspace_root=str(self.root),
            image_folder_handling="auto",
            image_managed_threshold=20,
            image_batch_size=3,
            image_contact_sheet_size=20,
            image_model_max_edge=1280,
            image_model_high_edge=2048,
            confirm_writes=False,
        )
        db.save_settings(self.settings)

    def tearDown(self) -> None:
        db.DB_PATH = self._original_db_path
        config.SETTINGS_PATH = self._original_settings_path
        self._temporary.cleanup()

    @staticmethod
    def make_image(path: Path, color: str = "#3d7bc4", size: tuple[int, int] = (48, 32)) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, color).save(path)

    def test_auto_threshold_and_flat_manifest(self) -> None:
        folder = self.root / "dataset"
        for index in range(20):
            self.make_image(folder / f"image-{index:02d}.jpg")
        self.make_image(folder / "nested" / "ignored.png")

        direct = image_sessions.prepare_image_folder(self.settings, self.chat["id"], {"path": "dataset", "handling": "auto"})
        self.assertFalse(direct["managed"])
        self.assertEqual(direct["count"], 20)
        self.assertNotIn("dataset/nested/ignored.png", direct["files"])

        self.make_image(folder / "image-20.webp")
        managed = image_sessions.prepare_image_folder(
            self.settings,
            self.chat["id"],
            {"path": "dataset", "handling": "auto", "completion_rule": "explicit_status", "process_all": True},
        )
        self.assertTrue(managed["managed"])
        self.assertEqual(managed["counts"]["total"], 21)
        detail = image_sessions.session_detail(managed["id"], self.chat["id"], page_size=100)
        self.assertEqual(len(detail["items"]), 21)
        self.assertFalse(any("nested" in item["path"] for item in detail["items"]))
        overview_args = {"path": "dataset", "handling": "managed", "completion_rule": "explicit_status", "process_all": False}
        overview = image_sessions.prepare_image_folder(self.settings, self.chat["id"], overview_args)
        self.assertNotEqual(overview["id"], managed["id"])
        self.assertFalse(overview["process_all"])
        self.assertEqual(image_sessions.prepare_image_folder(self.settings, self.chat["id"], overview_args)["id"], overview["id"])

    def test_manifest_metadata_conflicts_and_decode_errors(self) -> None:
        folder = self.root / "mixed"
        self.make_image(folder / "same.jpg")
        self.make_image(folder / "same.png", color="#55aa66")
        Image.new("RGBA", (19, 17), (20, 40, 80, 90)).save(folder / "alpha.png")
        self.make_image(folder / "ordinary.webp", size=(31, 29))
        Image.new("RGB", (22, 18), "red").save(
            folder / "animated.gif",
            save_all=True,
            append_images=[Image.new("RGB", (22, 18), "blue")],
            duration=80,
            loop=0,
        )
        raw = Image.new("RGB", (40, 20), "yellow")
        exif = raw.getexif()
        exif[274] = 6
        raw.save(folder / "rotated.jpg", exif=exif)
        (folder / "broken.webp").write_bytes(b"not an image")

        session = image_sessions.prepare_image_folder(
            self.settings,
            self.chat["id"],
            {"path": "mixed", "handling": "managed", "completion_rule": "matching_sidecar", "sidecar_extension": ".txt"},
        )
        detail = image_sessions.session_detail(session["id"], self.chat["id"], page_size=100)
        by_name = {item["name"]: item for item in detail["items"]}
        self.assertEqual(by_name["same.jpg"]["status"], "conflict")
        self.assertEqual(by_name["same.png"]["status"], "conflict")
        self.assertEqual(by_name["broken.webp"]["status"], "error")
        self.assertTrue(by_name["alpha.png"]["has_alpha"])
        self.assertEqual(by_name["ordinary.webp"]["width"], 31)
        self.assertEqual(by_name["animated.gif"]["frames"], 2)
        self.assertEqual((by_name["rotated.jpg"]["width"], by_name["rotated.jpg"]["height"]), (20, 40))

    def test_contact_sheet_batches_sidecars_and_final_verification(self) -> None:
        folder = self.root / "captions"
        for index in range(6):
            self.make_image(folder / f"caption-{index}.png", color=f"#{index + 2}05588")
        session = image_sessions.prepare_image_folder(
            self.settings,
            self.chat["id"],
            {"path": "captions", "handling": "managed", "completion_rule": "matching_sidecar", "sidecar_extension": ".txt"},
        )
        sheet = image_sessions.contact_sheet(session["id"], 1, self.chat["id"])
        self.assertEqual([entry["name"] for entry in sheet["mapping"]], [f"caption-{index}.png" for index in range(6)])
        sheet_path = self.root / sheet["artifact_path"]
        self.assertTrue(sheet_path.exists())
        with Image.open(sheet_path) as rendered:
            self.assertEqual(rendered.format, "JPEG")

        label_canvas = Image.new("RGB", (240, 40), "black")
        label_draw = ImageDraw.Draw(label_canvas)
        label_font = ImageFont.load_default()
        long_label = "0016 bw_mix14464466495_cfd88da053_o_cr.jpg"
        lines = image_sessions._contact_label_lines(label_draw, label_font, long_label, 224)
        self.assertEqual(len(lines), 2)
        self.assertEqual("".join(lines), long_label)

        toolkit = WorkspaceToolkit(self.settings)
        batch = image_sessions.open_next_batch(session["id"], chat_id=self.chat["id"])
        self.assertEqual(len(batch["items"]), 3)
        payload = {
            "session_id": session["id"],
            "items": [{"path": item["path"], "content": f"Caption for {item['name']}"} for item in batch["items"]],
            "batch_summary": "First three captions",
        }
        completed = asyncio.run(toolkit.execute("complete_image_batch", payload, self.chat["id"]))
        self.assertTrue(completed["ok"])
        self.assertEqual(completed["counts"]["complete"], 3)
        self.assertFalse(image_sessions.finish_session(session["id"], self.chat["id"])["ok"])

        batch = image_sessions.open_next_batch(session["id"], chat_id=self.chat["id"])
        payload["items"] = [{"path": item["path"], "content": f"Caption for {item['name']}"} for item in batch["items"]]
        completed = asyncio.run(toolkit.execute("complete_image_batch", payload, self.chat["id"]))
        self.assertEqual(completed["counts"]["complete"], 6)
        finished = image_sessions.finish_session(session["id"], self.chat["id"])
        self.assertTrue(finished["ok"])
        self.assertEqual(finished["status"], "completed")
        for index in range(6):
            self.assertTrue((folder / f"caption-{index}.txt").read_text(encoding="utf-8").startswith("Caption for"))
        self.assertTrue((self.root / ".agent_runs" / "image_sessions" / session["id"] / "manifest.json").exists())
        self.assertTrue((self.root / ".agent_runs" / "image_sessions" / session["id"] / "manifest.csv").exists())

    def test_matching_sidecars_accept_summary_as_caption_fallback(self) -> None:
        folder = self.root / "summary-captions"
        self.make_image(folder / "sample.png")
        session = image_sessions.prepare_image_folder(
            self.settings,
            self.chat["id"],
            {"path": "summary-captions", "handling": "managed", "completion_rule": "matching_sidecar"},
        )
        batch = image_sessions.open_next_batch(session["id"], chat_id=self.chat["id"])
        completed = asyncio.run(
            WorkspaceToolkit(self.settings).execute(
                "complete_image_batch",
                {
                    "session_id": session["id"],
                    "items": [{"path": batch["items"][0]["path"], "status": "complete", "summary": "A concise image caption."}],
                },
                self.chat["id"],
            )
        )
        self.assertTrue(completed["ok"])
        self.assertEqual((folder / "sample.txt").read_text(encoding="utf-8").strip(), "A concise image caption.")

    def test_completed_batch_pixels_are_evicted_without_touching_user_images(self) -> None:
        messages = [
            {
                "role": "tool",
                "content": [
                    {"type": "text", "text": "Managed image batch session=session-1 batch=batch-1"},
                    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "My attachment"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}},
                ],
            },
        ]
        self.assertEqual(evict_managed_visuals(messages, "session-1", batch_id="batch-1"), 1)
        self.assertIsInstance(messages[0]["content"], str)
        self.assertIsInstance(messages[1]["content"], list)
        self.assertEqual(messages[1]["content"][1]["image_url"]["url"], "data:image/png;base64,BBBB")


if __name__ == "__main__":
    unittest.main()
