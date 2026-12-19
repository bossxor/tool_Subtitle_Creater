"""Model-free review session tests: QT_QPA_PLATFORM=offscreen python -m unittest discover -s bench -p editor_session_test.py."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from core.errors import PipelineCancelled
from core.segmenter import Cue
from core.subtitle_review import record_generation
from core.writers import DisplayCue, write_srt
from gui.subtitle_review import SubtitleReviewDialog


class EditorSessionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = [root / folder / "제1시즌" / "episode.ko.srt" for folder in ("샘플 A", "샘플 B")]
        for index, path in enumerate(self.paths):
            write_srt([DisplayCue(0, 2, f"원본 {index}"), DisplayCue(3, 5, "두 번째 문장")], path)
            record_generation(path, root / "not-a-real-video.mp4", [
                Cue(1, 0, 2, "First original"), Cue(2, 3, 5, "Second original"),
            ], {})
        self.originals = {path: path.read_bytes() for path in self.paths}
        self.dialog = SubtitleReviewDialog({})
        self.dialog.resize(760, 560)
        self.dialog.show()
        self.dialog.activateWindow()
        self.dialog.scan(self.paths)
        self.wait_worker()
        self.addCleanup(self.close_dialog)

    def wait_worker(self):
        deadline = time.monotonic() + 5
        while self.dialog.worker is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(self.dialog.worker)
        self.app.processEvents()

    def close_dialog(self):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.dialog.close()

    def candidate(self, path):
        report = SimpleNamespace(summary=lambda: "합성 비교 결과")
        self.dialog._translated({path: ({0: ("합성 번역 후보", True)}, report, {})})

    def assert_original_files_unchanged(self):
        for path, original in self.originals.items():
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.glob("*.backup-*")), [])

    def test_duplicate_basenames_are_disambiguated_before_keyboard_review(self):
        dialog = self.dialog
        self.assertEqual([dialog.files.item(i, 1).text() for i in range(2)], [
            f"episode.ko.srt\n{Path('샘플 A', '제1시즌')}",
            f"episode.ko.srt\n{Path('샘플 B', '제1시즌')}",
        ])
        self.assertGreater(dialog.files.rowHeight(0), dialog.files.verticalHeader().defaultSectionSize())
        dialog.files.setCurrentCell(0, 1)
        dialog.files.setFocus()
        QTest.keyClick(dialog.files, Qt.Key_Down)
        self.assertEqual(dialog.files.currentRow(), 1)
        self.assertEqual(dialog.changes.item(0, 3).text(), "원본 1")
        self.assertIn(str(self.paths[1]), dialog.detail_label.text())
        self.assert_original_files_unchanged()

    def test_declining_escape_or_window_close_keeps_unapplied_choices(self):
        dialog = self.dialog
        path = self.paths[1]
        self.candidate(path)
        dialog.files.setCurrentCell(1, 0)
        dialog.changes.setCurrentCell(0, 0)
        dialog.changes.setFocus()
        QTest.keyClick(dialog.changes, Qt.Key_Space)
        self.assertEqual(dialog.previews[path][0], ("합성 번역 후보", False))

        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            QTest.keyClick(dialog, Qt.Key_Escape)
            self.assertTrue(dialog.isVisible())
            dialog.close()
            self.assertTrue(dialog.isVisible())
            self.assertEqual(ask.call_count, 2)
            self.assertIn("1줄", ask.call_args.args[2])
        self.assertEqual(dialog.previews[path][0], ("합성 번역 후보", False))
        self.assert_original_files_unchanged()

        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertFalse(dialog.isVisible())
        self.assert_original_files_unchanged()

    def test_keyboard_escape_from_real_discard_prompt_returns_to_review_cell(self):
        dialog = self.dialog
        self.candidate(self.paths[0])
        dialog.changes.setCurrentCell(0, 0)
        dialog.changes.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), dialog.changes)
        prompts = []

        def dismiss_prompt():
            box = self.app.activeModalWidget()
            if isinstance(box, QMessageBox):
                prompts.append(box.text())
                QTest.keyClick(box, Qt.Key_Escape)

        QTimer.singleShot(0, dismiss_prompt)
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertIs(self.app.focusWidget(), dialog.changes)
        self.assertEqual(len(prompts), 1)
        self.assertIn("저장되지 않습니다", prompts[0])
        self.assert_original_files_unchanged()

    def test_cancel_only_stops_worker_and_never_discards_existing_candidates(self):
        dialog = self.dialog
        path = self.paths[0]
        self.candidate(path)

        def pending(cancel, progress):
            deadline = time.monotonic() + 3
            while not cancel() and time.monotonic() < deadline:
                time.sleep(.005)
            if cancel():
                raise PipelineCancelled()
            self.fail("synthetic worker never received cancellation")

        dialog._start(pending, lambda _: None)
        self.assertEqual(dialog.cancel_btn.text(), "작업 취소")
        dialog.cancel_btn.setFocus()
        with patch.object(QMessageBox, "question") as ask:
            QTest.keyClick(dialog.cancel_btn, Qt.Key_Space)
            self.wait_worker()
            ask.assert_not_called()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.cancel_btn.text(), "닫기")
        self.assertTrue(dialog.cancel_btn.isEnabled())
        self.assertEqual(dialog.previews[path][0], ("합성 번역 후보", True))
        self.assert_original_files_unchanged()


if __name__ == "__main__":
    unittest.main()
