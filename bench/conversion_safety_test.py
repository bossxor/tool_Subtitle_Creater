"""Model-free SMI conversion safety: python -m unittest bench.conversion_safety_test."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from core.config import Config
from core.folder_scan import ConvertJob, FolderScanPlan, run_conversions
from core.worklog import WorkLog


class ConversionSafetyTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = Config.load()
        self.config.set("paths.cache_dir", str(self.root / "cache"))

    def test_empty_smi_keeps_original_without_ai(self):
        smi = self.root / "empty.ko.smi"
        smi.write_text("<SAMI><BODY></BODY></SAMI>", encoding="utf-8")
        plan = FolderScanPlan(
            generate=[],
            convert_jobs=[ConvertJob(video=self.root / "empty.mp4", smi_path=smi)],
            encoding_fix_jobs=[],
        )
        converted, fixed, deleted = run_conversions(
            plan, ["srt"], self.config, delete_old_smi=True, verify_with_ai=False,
            worklog=WorkLog(self.root),
        )
        self.assertEqual((converted, fixed, deleted), (0, 0, 0))
        self.assertTrue(smi.exists())
        self.assertTrue(plan.convert_jobs[0].error)

    def test_ai_server_starts_only_after_readable_smi(self):
        empty = self.root / "empty.ko.smi"
        empty.write_text("<SAMI><BODY></BODY></SAMI>", encoding="utf-8")
        good = self.root / "good.ko.smi"
        good.write_text(
            "<SAMI><BODY><SYNC Start=0><P Class=KRCC>안녕"
            "<SYNC Start=1000><P Class=KRCC>&nbsp;</BODY></SAMI>",
            encoding="utf-8",
        )
        plan = FolderScanPlan(
            generate=[],
            convert_jobs=[
                ConvertJob(video=self.root / "empty.mp4", smi_path=empty),
                ConvertJob(video=self.root / "good.mp4", smi_path=good),
            ],
            encoding_fix_jobs=[],
        )
        fake = MagicMock()
        fake.start = MagicMock()
        fake.stop = MagicMock()
        with patch("core.folder_scan.LlamaServer", return_value=fake), patch(
            "core.folder_scan.verify_cues",
            return_value=({0: "안녕"}, MagicMock(failed_ids=[])),
        ) as verify:
            converted, _, deleted = run_conversions(
                plan, ["srt"], self.config, delete_old_smi=False, verify_with_ai=True,
            )
        self.assertEqual(converted, 1)
        self.assertEqual(deleted, 0)
        self.assertTrue(plan.convert_jobs[0].error)
        self.assertIsNone(plan.convert_jobs[1].error)
        fake.start.assert_called_once()
        fake.stop.assert_called_once()
        verify.assert_called_once()
        out = self.root / "good.ko.srt"
        self.assertTrue(out.exists())
        self.assertIn("안녕", out.read_text(encoding="utf-8-sig"))

    def test_all_unreadable_smi_never_starts_ai_server(self):
        smi = self.root / "blank.ko.smi"
        smi.write_text("<SAMI><BODY></BODY></SAMI>", encoding="utf-8")
        plan = FolderScanPlan(
            generate=[],
            convert_jobs=[ConvertJob(video=self.root / "blank.mp4", smi_path=smi)],
            encoding_fix_jobs=[],
        )
        fake = MagicMock()
        with patch("core.folder_scan.LlamaServer", return_value=fake):
            run_conversions(plan, ["srt"], self.config, delete_old_smi=True, verify_with_ai=True)
        fake.start.assert_not_called()
        fake.stop.assert_not_called()
        self.assertTrue(smi.exists())


class WrapContractTest(unittest.TestCase):
    def test_wrap_keeps_chars_and_respects_line_width(self):
        from core.writers import wrap_lines

        text = "가" * 61
        wrapped = wrap_lines(text, 20, 2)
        self.assertEqual(wrapped.replace("\n", ""), text)
        self.assertTrue(all(len(line) <= 20 for line in wrapped.splitlines()))
        self.assertGreater(len(wrapped.splitlines()), 2)


if __name__ == "__main__":
    unittest.main()
