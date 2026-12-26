"""긴 오디오를 조용한 지점에서 잘라 따로 인식하고 시간을 이어 붙이는지 확인 (GPU 불필요)."""
import tempfile
import types
import unittest
import wave
from pathlib import Path

import numpy as np

from core import stt
from core.stt import STTEngine, TranscriptionResult, Word, _cut_points


class CutPointTests(unittest.TestCase):
    def test_cuts_at_quiet_spot_and_merges_short_tail(self):
        rate = 100
        samples = np.full(rate * 2500, 1000, dtype=np.int16)
        samples[rate * 905:rate * 906] = 0  # 900초 근처 조용한 구간
        cuts = _cut_points(samples, rate, slice_s=900)
        self.assertEqual(cuts[0], 0)
        self.assertEqual(cuts[-1], len(samples))
        self.assertTrue(rate * 905 <= cuts[1] < rate * 906, cuts)
        self.assertEqual(len(cuts), 4)  # 0, ~905, ~1805, 끝(꼬리 695초는 따로)

    def test_short_audio_is_one_piece(self):
        self.assertEqual(_cut_points(np.zeros(100 * 1000, dtype=np.int16), 100, slice_s=900), [0, 100 * 1000])


class SliceTranscribeTests(unittest.TestCase):
    def test_long_audio_offsets_words(self):
        rate = 100
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "a.wav"
            with wave.open(str(wav), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(np.full(rate * 2000, 500, dtype=np.int16).tobytes())
            engine = object.__new__(STTEngine)
            engine._torch = types.SimpleNamespace(cuda=types.SimpleNamespace(is_available=lambda: False))
            seen = []

            def fake(path, language, mode, duration):
                seen.append(duration)
                return TranscriptionResult([Word(1.0, 2.0, "x")], "ja", 1.0, duration)

            engine._transcribe_file = fake
            old = stt.SLICE_SECONDS
            stt.SLICE_SECONDS = 900
            try:
                res = engine.transcribe(wav, language="ja")
            finally:
                stt.SLICE_SECONDS = old
        self.assertEqual(len(seen), 2)
        self.assertAlmostEqual(sum(seen), 2000, places=1)
        self.assertAlmostEqual(res.duration, 2000)
        self.assertEqual(res.words[0].start, 1.0)
        self.assertAlmostEqual(res.words[1].start, seen[0] + 1.0, places=2)


if __name__ == "__main__":
    unittest.main()
