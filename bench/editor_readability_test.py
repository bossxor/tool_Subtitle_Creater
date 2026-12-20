"""Run model-free: QT_QPA_PLATFORM=offscreen python -m unittest discover -s bench -p editor_readability_test.py."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit
from core.pipeline import stage_write
from core.segmenter import Cue
from core.subtitle_review import inspect_subtitle
from gui.subtitle_review import SubtitleReviewDialog


class EditorReadabilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_long_original_remains_readable_and_split_translation_is_disabled(self):
        original = "LONGUNBROKENENGLISHORIGINAL" * 26
        config = {"subtitle.formats": ["srt"], "source_language": "en", "target_language": "ko"}
        with TemporaryDirectory() as temp:
            root = Path(temp)
            split, regular = root / "split.mp4", root / "regular.mp4"
            cues = {split: [Cue(1, 0, 2, original)], regular: [Cue(2, 4, 5, "Good evening.")]}
            translations = {split: {1: "가나다라마바사" * 12}, regular: {2: "안녕하세요."}}
            written = stage_write([split, regular], cues, translations, root, config)
            dialog = SubtitleReviewDialog(config)
            try:
                dialog.resize(760, 560)
                dialog.show()
                self.assertLessEqual(dialog.width(), 760)
                self.assertLessEqual(dialog.height(), 560)
                self.assertFalse(dialog.translate_btn.isEnabled())
                dialog.entries = [inspect_subtitle(written[v][0], config, legacy=False) for v in [split, regular]]
                dialog._fill_files()
                self.assertTrue(dialog.translate_btn.isEnabled())
                self.assertIn("1개는 제외", dialog.translate_hint.text())
                dialog.files.item(1, 0).setCheckState(Qt.Unchecked)
                dialog.files.setCurrentCell(0, 0)
                self.app.processEvents()
                self.assertFalse(dialog.translate_btn.isEnabled())
                self.assertIn("분할", dialog.translate_hint.text())
                self.assertEqual(dialog.changes.horizontalHeaderItem(2).text(), "원문")

                dialog.detail_toggle.setChecked(True)  # 줄별 비교는 '자세히 보기' 안에 있다
                self.app.processEvents()
                dialog.changes.setCurrentCell(0, 3)
                current = dialog.changes.item(0, 3).text()
                dialog.changes.setFocus()
                QTest.keyClick(dialog.changes, Qt.Key_Tab)
                self.assertIs(self.app.focusWidget(), dialog.details_btn)
                observed = {}

                def inspect_full_text():
                    modal = self.app.activeModalWidget()
                    if modal is None:
                        return
                    try:
                        box = modal.findChild(QPlainTextEdit)
                        if box is not None:
                            observed["read_only"] = box.isReadOnly()
                            observed["width"] = box.viewport().width()
                            observed["text"] = box.toPlainText()
                            observed["source_lines"] = box.document().findBlockByNumber(1).layout().lineCount()
                            QTest.keyClick(box, Qt.Key_Escape)
                    finally:
                        if modal.isVisible():
                            modal.reject()

                QTimer.singleShot(0, inspect_full_text)
                QTest.keyClick(dialog.details_btn, Qt.Key_Space)
                self.app.processEvents()
                self.assertIs(self.app.focusWidget(), dialog.details_btn)
                self.assertTrue(observed.get("read_only"))
                self.assertGreater(observed["width"], 500)
                self.assertGreater(observed["source_lines"], 1)
                self.assertIn(original, observed["text"])
                self.assertIn(current, observed["text"])
                self.assertIsNone(dialog.worker)
            finally:
                dialog.close()


if __name__ == "__main__":
    unittest.main()
