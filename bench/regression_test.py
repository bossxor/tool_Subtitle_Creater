r"""Regression checks without model downloads or GPU inference.

Run: .venv\Scripts\python.exe bench/regression_test.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QEventLoop, QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from core.audio import AudioExtractionError, extract_audio
from core.config import Config
from core.errors import PipelineCancelled
from core.pipeline import (
    ProgressTracker, _stt_cache_file, _translation_cache_file, _write_json,
    cache_dir_for, stage_audio, stage_translate, stage_write,
)
from core.segmenter import Cue
from core.setup_assets import _fetch_cohere_model, _fetch_translate_model, list_missing
from core.stt import COHERE_READY_MARKER
from gui.main_window import MainWindow


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = self.root / "video.mp4"
        self.video.write_bytes(b"video")
        self.config = Config.load()
        self.config.set("paths.cache_dir", str(self.root / "cache"))
        self.cues = [Cue(0, 0, 2, "Hello")]

    def test_auto_language_cache_and_korean_passthrough(self):
        from core.pipeline import run_batch, predict_output_paths
        from core.stt import TranscriptionResult, Word, transcript_language
        for text, expected in [("今から行くよ", "ja"), ("우리 집에 가자", "ko"), ("See you", "en"), ("123", "und")]:
            self.assertEqual(transcript_language([Word(0, 1, text)]), expected)
        self.config.set("subtitle.emit_source", True)
        self.config.set("subtitle.formats", ["srt"])
        self.config.set("source_language", "auto")
        predicted = predict_output_paths([self.video], self.root, self.config)[self.video]
        self.assertEqual({p.name for p in predicted}, {"video.ko.srt", "video.ja.srt", "video.en.srt"})
        self.config.set("target_language", "en")
        with patch("core.pipeline.extract_audio"), patch("core.pipeline.STTEngine") as engine, \
             patch("core.pipeline._start_server_with_fallback") as start:
            engine.return_value.transcribe.return_value = TranscriptionResult(
                [Word(0, .5, "집에"), Word(.5, 1, "가자")], "ko", 0, 1)
            for _ in range(2):
                out = run_batch([self.video], self.root, self.config)
                self.assertEqual(out[self.video], [self.root / "video.ko.srt"])
                self.assertIn("집에 가자", out[self.video][0].read_text(encoding="utf-8-sig"))
            start.assert_not_called()
            engine.return_value.transcribe.assert_called_once()
            self.assertIsNone(engine.return_value.transcribe.call_args.kwargs["language"])
        self.assertEqual(self.config.get("source_language"), "auto")

    def test_replaced_video_does_not_reuse_audio(self):
        before = cache_dir_for(self.video, self.config)
        self.video.write_bytes(b"replacement video")
        self.assertNotEqual(before, cache_dir_for(self.video, self.config))

    def test_stt_cache_depends_on_language_and_memory(self):
        before = _stt_cache_file(self.video, self.config)
        self.config.set("source_language", "en")
        self.assertNotEqual(before, _stt_cache_file(self.video, self.config))
        before = _stt_cache_file(self.video, self.config)
        self.config.set("stt.gpu_memory", "3GiB")
        self.assertNotEqual(before, _stt_cache_file(self.video, self.config))

    def test_translation_uses_cues_model_and_glossary(self):
        def key(cues=None, glossary=None):
            return _translation_cache_file(self.video, cues or self.cues, self.config, glossary)
        before = key()
        self.assertNotEqual(before, key([Cue(0, 0, 2, "Goodbye")]))
        self.assertNotEqual(before, key(glossary={"Alice": "A"}))
        self.config.set("llm.translate_backend", "json")
        self.assertNotEqual(before, key())

    def test_output_options_do_not_invalidate_translation(self):
        before = _translation_cache_file(self.video, self.cues, self.config, None)
        self.config.set("subtitle.bilingual", True)
        self.assertEqual(before, _translation_cache_file(self.video, self.cues, self.config, {}))

    def test_completed_stt_skips_audio_even_if_wav_is_missing(self):
        _write_json(_stt_cache_file(self.video, self.config), {"words": []})
        with patch("core.pipeline.extract_audio") as extract:
            stage_audio([self.video], self.config)
        extract.assert_not_called()

    def test_quality_model_download_uses_selected_weights(self):
        filename = "translategemma-27b-it.Q4_K_M.gguf"
        with patch("core.setup_assets._download_file") as download:
            _fetch_translate_model(self.root, filename)(None)
        url, destination, _, _ = download.call_args.args
        self.assertIn("translategemma-27b-it-GGUF", url)
        self.assertTrue(url.endswith(filename))
        self.assertEqual(destination, self.root / filename)

    def test_silent_video_needs_no_translation_server(self):
        fractions = []
        tracker = ProgressTracker(1, fractions.append)
        with patch("core.pipeline._start_server_with_fallback") as start:
            result = stage_translate([self.video], {self.video: []}, self.config, tracker=tracker)
        start.assert_not_called()
        self.assertEqual(result, {self.video: {}})
        self.assertEqual(fractions, [0.63])

    def test_translation_cache_hit_needs_no_server(self):
        cache = _translation_cache_file(self.video, self.cues, self.config, None)
        _write_json(cache, {"version": 2, "translations": {"0": "번역됨"},
                            "report": {"total": 1, "failed_ids": [], "transliterated_ids": [], "issues": {}}})
        with patch("core.pipeline._start_server_with_fallback") as start:
            result = stage_translate([self.video], {self.video: self.cues}, self.config)
        start.assert_not_called()
        self.assertEqual(result[self.video], {0: "번역됨"})

    def test_failed_ffmpeg_does_not_publish_partial_wav(self):
        out = self.root / "audio.wav"
        def fail(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"partial WAV")
            return type("Result", (), {"returncode": 1, "stderr": "failed"})()
        with patch("core.audio.subprocess.run", side_effect=fail):
            with self.assertRaises(AudioExtractionError):
                extract_audio(self.video, out)
        self.assertFalse(out.exists())
        self.assertEqual(list(self.root.glob("*.wav")), [])

    def test_cancel_before_saving_creates_no_subtitles(self):
        with self.assertRaises(PipelineCancelled):
            stage_write([self.video], {self.video: self.cues}, {self.video: {0: "text"}},
                        self.root, self.config, cancel_check=lambda: True)
        self.assertEqual(list(self.root.glob("*.srt")), [])

    def test_cancel_is_honored_when_translation_is_skipped(self):
        self.config.set("target_language", self.config.get("source_language"))
        with self.assertRaises(PipelineCancelled):
            stage_translate([self.video], {self.video: self.cues}, self.config,
                            cancel_check=lambda: True)

    def test_missing_stt_model_is_detected(self):
        model = self.root / "cohere-transcribe-2.0"
        model.mkdir()
        self.config.set("stt.model_dir", str(model))
        tasks = list_missing(self.config)
        self.assertTrue(any(t.check_path == model / COHERE_READY_MARKER for t in tasks))
        with patch("huggingface_hub.snapshot_download") as download:
            _fetch_cohere_model(model)(None)
        download.assert_called_once()
        self.assertEqual(download.call_args.kwargs["local_dir"], str(model))

    def test_locked_executable_prevents_moving_user_data(self):
        import build_exe
        (self.root / "Subtitle_Tool.exe").touch()
        with patch.object(build_exe, "DIST_APP", self.root), \
             patch.object(Path, "open", side_effect=PermissionError("in use")), \
             patch.object(build_exe, "preserve_user_data") as preserve:
            with self.assertRaises(SystemExit):
                build_exe.main()
        preserve.assert_not_called()


class SlowFinishingWorker(QThread):
    finished_ok = Signal(dict)
    progress = Signal(str)
    progress_fraction = Signal(float)
    log = Signal(str)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, *args, parent=None, **kwargs):
        super().__init__(parent)
        self.cancel_requested = False

    def request_cancel(self):
        self.cancel_requested = True

    def run(self):
        self.finished_ok.emit({})
        self.msleep(150)  # A terminal result is not the QThread.finished signal.


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.addCleanup(self.window.close)

    def wait_events(self, milliseconds):
        loop = QEventLoop()
        QTimer.singleShot(milliseconds, loop.quit)
        loop.exec()

    def test_auto_source_and_fixed_korean(self):
        self.assertEqual(self.window.source_lang_combo.currentData(), "auto")
        self.assertEqual(self.window.target_lang_combo.count(), 1)
        self.assertFalse(self.window.target_lang_combo.isEnabled())
        for code in ["ja", "ko", "en", "auto"]:
            combo = self.window.source_lang_combo
            combo.setCurrentIndex(combo.findData(code))
            config = self.window._build_config()
            self.assertEqual(config.get("source_language"), code)
            self.assertEqual(config.get("target_language"), "ko")

    def test_setup_order_follows_pipeline(self):
        self.assertTrue(self.window.file_box.title().startswith("01"))
        self.assertTrue(self.window.output_section.title().startswith("02"))
        self.assertTrue(self.window.options_section.title().startswith("03"))
        labels = [label.text() for label in self.window.options_section.findChildren(QLabel)]
        order = [text for text in ("음성 인식:", "번역 품질:", "자막 형식:", "처리 방식:") if any(text in item for item in labels)]
        self.assertEqual(order, ["음성 인식:", "번역 품질:", "자막 형식:", "처리 방식:"])

    def test_small_window_and_config_defaults(self):
        self.window.resize(980, 640)
        self.window.show()
        self.app.processEvents()
        self.assertEqual(self.window.height(), 640)
        self.assertTrue(self.window.empty_state.isVisible())
        self.assertEqual(Config.load().get("stt.model_dir"), "models/cohere-transcribe-2.0")

    def test_worker_retained_until_thread_finished(self):
        with tempfile.TemporaryDirectory() as td:
            video = Path(td) / "a.mp4"
            video.touch()
            self.window._add_files([str(video)])
            self.window.out_dir_edit.setText(td)
            with patch("gui.main_window.PipelineWorker", SlowFinishingWorker), \
                 patch("gui.main_window.list_missing", return_value=[]), \
                 patch.object(QMessageBox, "information"):
                self.window._on_start()
                self.wait_events(40)
                self.assertIsNotNone(self.window.worker)
                self.assertFalse(self.window.start_btn.isEnabled())
                self.assertFalse(self.window.settings_content.isEnabled())
                self.wait_events(200)
                self.assertIsNone(self.window.worker)
                self.assertTrue(self.window.start_btn.isEnabled())

    def test_close_waits_asynchronously_for_worker(self):
        self.window.show()
        worker = SlowFinishingWorker(parent=self.window)
        self.window.worker = worker
        worker.finished.connect(self.window._on_worker_stopped)
        worker.start()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.window.close()
        self.assertTrue(self.window.isVisible())
        self.assertTrue(worker.cancel_requested)
        self.wait_events(250)
        self.assertFalse(self.window.isVisible())
        self.assertIsNone(self.window.worker)


if __name__ == "__main__":
    unittest.main(verbosity=2)
