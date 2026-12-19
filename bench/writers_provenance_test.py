"""Model-free provenance regressions for generated multi-page subtitles."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.pipeline import stage_write
from core.segmenter import Cue
from core.subtitle_review import apply_changes, inspect_subtitle, manifest_path


class WritersProvenanceTest(unittest.TestCase):
    def generate(self, folder, cues, translations=None, *, formats=("srt", "ass", "smi")):
        video = folder / "synthetic-never-opened.mp4"
        config = {"subtitle.formats": formats}
        return stage_write([video], {video: cues}, {video: translations or {}}, folder, config)[video]

    def test_split_pages_restore_preview_only_and_keep_original_once(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            original = [Cue(1, 0, 2, "原文"), Cue(2, 5, 6, "次")]
            files = self.generate(root, original, {1: "가" * 65, 2: "다음"})
            for path in files:
                with self.subTest(path=path.suffix):
                    entry = inspect_subtitle(path, {}, legacy=False)
                    self.assertTrue(entry.confirmed)
                    self.assertEqual(len(entry.cues), 3)
                    self.assertFalse(entry.source_cues, "split groups must not enable row-by-row retranslation")
                    self.assertTrue(entry.note, "an empty note misreports that the original was lost")
                    self.assertEqual(len(entry.metadata["source_cues"]), 2)
                    self.assertEqual(entry.metadata["output_source_indices"], [0, 0, 1])
                    self.assertEqual([entry.source_for_row(i).text for i in range(3)], ["原文", "原文", "次"])
                    apply_changes(entry, {1: "수정"})
                    restored = inspect_subtitle(path, {}, legacy=False)
                    self.assertTrue(restored.confirmed)
                    self.assertEqual(restored.source_for_row(1).text, "原文")
                    self.assertFalse(restored.source_cues)
                    self.assertEqual(restored.cues[1].text, "수정")

    def test_restore_keeps_unique_legacy_behavior_and_never_guesses_after_change(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = [Cue(7, 0, 1, "원문")]
            path, = self.generate(root, source, formats=("srt",))
            entry = inspect_subtitle(path, {}, legacy=False)
            self.assertEqual([cue.text for cue in entry.source_cues], ["원문"])
            path.write_text(path.read_text(encoding="utf-8-sig").replace("00:00:00,000", "00:00:00,200"), encoding="utf-8-sig")
            changed = inspect_subtitle(path, {}, legacy=False)
            self.assertFalse(changed.confirmed)
            self.assertFalse(changed.source_cues)
            self.assertIsNone(changed.source_for_row(0))

    def test_mapping_uses_input_positions_and_old_sidecars_keep_working(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = [Cue(8, 5, 6, "나중"), Cue(9, 2, 3, "숨김"), Cue(10, 0, 1, "처음")]
            path, = self.generate(root, source, {9: ""}, formats=("srt",))
            entry = inspect_subtitle(path, {}, legacy=False)
            self.assertEqual(entry.output_source_indices, [0, 1])
            self.assertEqual(len(entry.metadata["source_cues"]), 2)
            self.assertEqual([cue.text for cue in entry.source_cues], ["처음", "나중"])
            manifest = manifest_path(path)
            metadata = json.loads(manifest.read_text(encoding="utf-8"))
            metadata["output_source_indices"] = [9, 0]
            manifest.write_text(json.dumps(metadata), encoding="utf-8")
            invalid = inspect_subtitle(path, {}, legacy=False)
            self.assertIsNone(invalid.source_for_row(0))
            self.assertFalse(invalid.source_cues)

            path, = self.generate(root, [Cue(12, 0, 2, "길게"), Cue(13, 3, 4, "숨김")],
                                  {12: "가" * 65, 13: ""}, formats=("srt",))
            split = inspect_subtitle(path, {}, legacy=False)
            self.assertEqual(len(split.cues), 2)
            self.assertEqual(len(split.metadata["source_cues"]), 1)

            path, = self.generate(root, [Cue(11, 0, 1, "기존")], formats=("srt",))
            metadata = json.loads(manifest.read_text(encoding="utf-8"))
            del metadata["output_source_indices"]
            manifest.write_text(json.dumps(metadata), encoding="utf-8")
            legacy = inspect_subtitle(path, {}, legacy=False)
            self.assertEqual(legacy.source_for_row(0).text, "기존")
            self.assertEqual(len(legacy.source_cues), 1)

    def test_legacy_duplicate_ids_do_not_enable_guessing_or_retranslation(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = [Cue(7, 0, 1, "서로다른원문"), Cue(7, 3, 4, "다른두번째원문")]
            path, = self.generate(root, source, formats=("srt",))
            metadata_path = manifest_path(path)
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            del metadata["output_source_indices"]
            metadata_path.write_text(json.dumps(metadata), encoding="utf-8")
            entry = inspect_subtitle(path, {}, legacy=False)
            self.assertTrue(entry.confirmed)
            self.assertEqual(len(entry.cues), 2)
            self.assertFalse(entry.source_cues)
            self.assertIsNone(entry.source_for_row(0))
            self.assertIsNone(entry.source_for_row(1))
            self.assertIn("중복", entry.note)

    def test_many_overlaps_and_duplicate_ids_bind_by_position(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = [Cue(i % 3, 59.995, 60.1, f"원문{i:03d}" + "가" * 59) for i in range(103)]
            for path in self.generate(root, source):
                with self.subTest(path=path.suffix):
                    entry = inspect_subtitle(path, {}, legacy=False)
                    self.assertEqual(len(entry.cues), 206)
                    self.assertEqual(len(entry.metadata["source_cues"]), 103)
                    self.assertTrue(all(row.end > row.start for row in entry.cues))
                    self.assertTrue(all(a.end <= b.start for a, b in zip(entry.cues, entry.cues[1:])))
                    self.assertEqual([entry.source_for_row(i * 2).text for i in range(103)], [cue.text for cue in source])
                    self.assertEqual(entry.source_for_row(205).text, source[-1].text)


if __name__ == "__main__":
    unittest.main()
