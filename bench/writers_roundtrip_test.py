"""Model-free export/reopen regression: python -m unittest discover -s bench -p writers_roundtrip_test.py."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.segmenter import Cue
from core.subtitle_review import inspect_subtitle, record_generation
from core.writers import DisplayCue, build_display_cues, write_ass, write_smi, write_srt


WRITERS = {"srt": write_srt, "ass": write_ass, "smi": write_smi}


class WritersRoundTripTest(unittest.TestCase):
    def test_bilingual_hangul_minute_boundary_and_gap_round_trip(self):
        source = [
            Cue(1, 59.950, 60.2, "가" * 63),
            Cue(2, 60.050, 60.3, "바로다음"),
            Cue(3, 65.000, 65.5, "잠깐뒤"),
        ]
        display = build_display_cues(source, {}, {}, {1: "日" * 59})
        self.assertTrue(any(c.start < 60 for c in display))
        self.assertTrue(any(c.start >= 60 for c in display))
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for ext, writer in WRITERS.items():
                with self.subTest(format=ext):
                    path = root / f"output.{ext}"
                    writer(display, path)
                    record_generation(path, root / "absent-synthetic-video.mp4", source, {})
                    reopened = inspect_subtitle(path, {}, legacy=False)
                    self.assertTrue(reopened.confirmed)
                    self.assertEqual([c.text for c in reopened.cues], [c.text for c in display])
                    self.assertEqual(sum(c.text.count("가") for c in reopened.cues), 63)
                    self.assertEqual(sum(c.text.count("日") for c in reopened.cues), 59)
                    self.assertTrue(all(len(c.text.splitlines()) <= 2 for c in reopened.cues))
                    for actual, expected in zip(reopened.cues, display):
                        self.assertLessEqual(abs(actual.start - expected.start), .0051)
                        self.assertLessEqual(abs(actual.end - expected.end), .0051)
                    self.assertTrue(all(c.start < c.end for c in reopened.cues))
                    self.assertTrue(all(a.end <= b.start for a, b in zip(reopened.cues, reopened.cues[1:])))
                    self.assertGreater(reopened.cues[-1].start - reopened.cues[-2].end, 3)

    def test_ass_half_tick_rapid_display_does_not_collapse(self):
        display = [
            DisplayCue(60.015, 60.025, "가"),
            DisplayCue(60.025, 60.035, "나"),
            DisplayCue(62, 63, "다"),
        ]
        with TemporaryDirectory() as temp:
            path = Path(temp) / "rapid.ass"
            write_ass(display, path)
            reopened = inspect_subtitle(path, {}, legacy=False)
        self.assertEqual([c.text for c in reopened.cues], ["가", "나", "다"])
        self.assertTrue(all(c.start < c.end for c in reopened.cues))
        self.assertTrue(all(a.end <= b.start for a, b in zip(reopened.cues, reopened.cues[1:])))
        self.assertEqual(reopened.cues[-1].start, 62)

    def test_smi_literal_markup_and_entities_survive_reopen(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "literal.smi"
            content = "문의 <본사> &copy;\n값이 10 > 9"
            write_smi([DisplayCue(59, 61, content)], path)
            reopened = inspect_subtitle(path, {}, legacy=False)
        self.assertTrue(reopened.editable)
        self.assertEqual(reopened.cues[0].text, content)
