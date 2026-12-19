"""Model-free writer regression: python -m unittest discover -s bench -p writers_display_test.py."""
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from core.writers import build_display_cues, write_smi


@dataclass
class Cue:
    id: int
    start: float
    end: float
    text: str


class WriterDisplayTest(unittest.TestCase):
    def test_korean_overflow_and_colliding_cues(self):
        rows = build_display_cues([
            Cue(1, 0, 1, "가" * 61),
            Cue(2, .02, 1.02, "나"),
            Cue(3, .02, 1.02, "다"),
        ], {}, {})
        self.assertEqual("".join(r.text.replace("\n", "") for r in rows), "가" * 61 + "나다")
        self.assertTrue(all(len(r.text.splitlines()) <= 2 for r in rows))
        self.assertTrue(all(len(line) <= 20 for r in rows for line in r.text.splitlines()))
        self.assertTrue(all(r.end > r.start for r in rows))
        self.assertTrue(all(a.end <= b.start for a, b in zip(rows, rows[1:])))
        with TemporaryDirectory() as directory:
            out = Path(directory) / "test.smi"
            write_smi(rows, out)
            starts = [line.split(">")[0] for line in out.read_text(encoding="utf-8-sig").splitlines() if line.startswith("<SYNC")]
            self.assertEqual(len(starts), len(set(starts)))

    def test_bilingual_overflow_preserves_both_languages(self):
        rows = build_display_cues([Cue(1, 0, 2, "가" * 45)], {}, {}, {1: "日" * 63})
        self.assertEqual(sum(r.text.count("가") for r in rows), 45)
        self.assertEqual(sum(r.text.count("日") for r in rows), 63)
        self.assertTrue(all(len(line) <= 20 for r in rows for line in r.text.splitlines()))
