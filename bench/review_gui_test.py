"""Exercise review/preview/apply and quality presentation without model inference."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from core.config import Config
from core.segmenter import Cue
from core.subtitle_review import record_generation, inspect_subtitle, apply_changes
from core.translate import TranslateReport
from core.writers import DisplayCue, write_srt
from gui.main_window import MainWindow
from gui.subtitle_review import SubtitleReviewDialog


class Server:
    generation = restart_count = 0
    def complete(self, *args, **kwargs):
        return "왔어?"
    def stop(self):
        pass


class ReviewGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def wait_worker(self, dialog):
        deadline = time.monotonic() + 10
        while dialog.worker is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertIsNone(dialog.worker)

    def test_rescan_replaces_changed_snapshot_but_keeps_other_pending_decisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config.load()
            paths = [Path(tmp) / f"{n}.srt" for n in range(2)]
            video = Path(tmp) / "source.mp4"
            video.touch()
            for path in paths:
                write_srt([DisplayCue(0, 2, "원래 자막")], path)
                record_generation(path, video, [Cue(0, 0, 2, "source")], config)
            dialog = SubtitleReviewDialog(config)
            dialog.scan(paths)
            self.wait_worker(dialog)
            for path in paths:
                dialog.previews[path] = {0: ("후보", False)}
                dialog.preview_glossaries[path] = {0: {"source": "용어"}}
            dialog.files.item(0, 0).setCheckState(Qt.Unchecked)
            emitted = []
            dialog.regenerate.connect(emitted.append)
            with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
                dialog.regenerate_btn.click()
            self.assertEqual(ask.call_args.args[-1], QMessageBox.No)
            self.assertEqual(emitted, [])
            write_srt([DisplayCue(0, 2, "새 자막")], paths[0])
            dialog.scan([*paths, paths[0]])
            self.wait_worker(dialog)
            self.assertEqual([e.path for e in dialog.entries], paths)
            self.assertEqual(dialog.entries[0].cues[0].text, "새 자막")
            self.assertEqual(dialog.files.item(0, 0).checkState(), Qt.Unchecked)
            self.assertEqual(dialog.previews, {paths[1]: {0: ("후보", False)}})
            self.assertEqual(dialog.preview_glossaries, {paths[1]: {0: {"source": "용어"}}})
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.regenerate_btn.click()
            self.assertEqual(emitted, [[str(video)]])
            dialog.deleteLater()

    def test_select_all_clean_annotations_and_flagged_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"video")
            path = root / "movie.ko.srt"
            note = "(문맥에 따라 의미가 달라질 수 있습니다. 일반적인 의미로 번역했습니다.) 돌아왔어?"
            write_srt([DisplayCue(0, 2, note), DisplayCue(2, 4, "응.")], path)
            record_generation(path, video, [Cue(0, 0, 2, "おかえり。"), Cue(1, 2, 4, "うん。")], config)
            dialog = SubtitleReviewDialog(config)
            dialog.scan([path])
            self.wait_worker(dialog)
            dialog._set_all_files(Qt.Unchecked)
            self.assertEqual(dialog.files.item(0, 0).checkState(), Qt.Unchecked)
            dialog.all_btn.click()
            self.assertEqual(dialog.files.item(0, 0).checkState(), Qt.Checked)
            dialog.auto_apply.setChecked(False)
            dialog.clean_btn.click()
            self.assertEqual(dialog.previews[dialog.entries[0].path], {0: ("돌아왔어?", True)})
            dialog.cand_none_btn.click()
            self.assertFalse(dialog.previews[dialog.entries[0].path][0][1])
            dialog.cand_all_btn.click()
            dialog.problem_only.setChecked(True)
            self.assertTrue(dialog.changes.isRowHidden(1))
            self.assertFalse(dialog.changes.isRowHidden(0))

    def test_edit_cell_replace_and_forced_tone(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"video")
            path = root / "movie.ko.srt"
            write_srt([DisplayCue(0, 2, "돌아오셨군요."), DisplayCue(2, 4, "응.")], path)
            record_generation(path, video, [Cue(0, 0, 2, "おかえり。"), Cue(1, 2, 4, "うん。")], config)
            dialog = SubtitleReviewDialog(config)
            dialog.scan([path])
            self.wait_worker(dialog)
            dialog.changes.item(0, 4).setText("왔냐")
            self.assertEqual(dialog.previews[dialog.entries[0].path], {0: ("왔냐", True)})
            dialog.changes.item(0, 4).setText("돌아오셨군요.")
            self.assertEqual(dialog.previews[dialog.entries[0].path], {})
            self.assertFalse(dialog.changes.item(0, 1).flags() & Qt.ItemIsEditable)
            dialog._replace_rows("응", "ㅇㅇ")
            self.assertEqual(dialog.previews[dialog.entries[0].path].get(1), ("ㅇㅇ.", True))

    def test_auto_improve_touches_only_tool_made_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"video")
            path = root / "movie.ko.srt"
            note = "(문맥에 따라 의미가 달라질 수 있습니다. 일반적인 의미로 번역했습니다.) 돌아왔어?"
            write_srt([DisplayCue(0, 2, note), DisplayCue(2, 4, "응."), DisplayCue(4, 6, "알았어.")], path)
            record_generation(path, video, [Cue(0, 0, 2, "おかえり。"), Cue(1, 2, 4, "うん。"), Cue(2, 4, 6, "わかった。")], config)
            # 사람이 2번째 줄을 직접 고침(점검 규칙에는 걸리는 존댓말) -> 건드리면 안 된다
            path.write_text(path.read_text(encoding="utf-8-sig").replace("응.", "그렇습니다."), encoding="utf-8-sig")
            dialog = SubtitleReviewDialog(config)
            dialog.scan([path])
            self.wait_worker(dialog)
            entry = dialog.entries[0]
            self.assertEqual(entry.origin, "수정됨")
            self.assertEqual(entry.tool_rows, {0, 2})
            self.assertEqual(sorted(row for row, _ in entry.issues), [0, 1])
            dialog._set_all_files(Qt.Checked)
            dialog.auto_apply.setChecked(False)
            dialog._auto_improve()
            self.assertEqual(dialog.previews[entry.path], {0: ("돌아왔어?", True)})
            self.assertTrue(dialog.detail_toggle.isChecked())  # 미리보기 모드: 상세 창이 열림
            dialog.auto_apply.setChecked(True)
            dialog._auto_improve()  # 바로 적용 모드(기본)
            text = path.read_text(encoding="utf-8-sig")
            self.assertIn("돌아왔어?", text)
            self.assertIn("그렇습니다.", text)
            self.assertNotIn("문맥에 따라", text)
            self.assertTrue(list(root.glob("movie.ko.srt.backup-*")))

    def test_simple_actions_select_delete_and_find_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("paths.cache_dir", str(root / "cache"))
            made, other = root / "a.ko.srt", root / "b.srt"
            write_srt([DisplayCue(0, 2, "응.")], made)
            write_srt([DisplayCue(0, 2, "다운받은 자막")], other)
            (root / "다른 이름.mp4").write_bytes(b"v")  # 자막 이름과 달라도 폴더에 영상이 하나뿐이면 찾는다는 보장은 없음
            record_generation(made, root / "없는영상.mp4", [Cue(0, 0, 2, "うん。")], config)
            dialog = SubtitleReviewDialog(config)
            dialog.scan([made, other])
            self.wait_worker(dialog)
            dialog.confirmed_btn.click()
            checked = [dialog.files.item(r, 0).checkState() == Qt.Checked for r in range(2)]
            self.assertEqual(checked, [True, False])
            dialog._set_all_files(Qt.Unchecked)
            dialog.files.item(1, 0).setCheckState(Qt.Checked)
            with patch("gui.subtitle_review.recycle") as recycle, patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog.delete_btn.click()
            recycle.assert_called_once_with(other)
            self.assertEqual([e.path for e in dialog.entries], [made])

    def test_find_video_uses_history_then_folder(self):
        from core.subtitle_review import find_video
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            sub = root / "movie.ko.srt"
            write_srt([DisplayCue(0, 2, "응.")], sub)
            record_generation(sub, root / "old" / "movie.mp4", [Cue(0, 0, 2, "うん。")], config)
            self.assertIsNone(find_video(inspect_subtitle(sub, config)))
            (root / "movie.mkv").write_bytes(b"v")
            self.assertEqual(find_video(inspect_subtitle(sub, config)), root / "movie.mkv")

    def test_scan_preview_apply_preserves_original_until_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"video")
            path = root / "movie.ko.srt"
            write_srt([DisplayCue(0, 2, "돌아오셨군요.")], path)
            record_generation(path, video, [Cue(0, 0, 2, "おかえり。")], config)
            original = path.read_bytes()
            dialog = SubtitleReviewDialog(config)
            dialog.scan([path])
            self.wait_worker(dialog)
            self.assertEqual(dialog.files.item(0, 0).checkState(), Qt.Checked)
            self.assertEqual(path.read_bytes(), original)
            with patch("core.pipeline._start_server_with_fallback", return_value=Server()):
                dialog.only_flagged.setChecked(False)
                dialog._translate()
                self.wait_worker(dialog)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(dialog.changes.item(0, 4).text(), "왔어?")
            with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                dialog._apply()
            self.assertIn("왔어?", path.read_text(encoding="utf-8-sig"))
            self.assertEqual(next(root.glob("*.backup-*")).read_bytes(), original)
            dialog.close()

    def test_quality_failures_are_visible_in_main_results(self):
        window = MainWindow()
        window.worker = type("Worker", (), {"reports": {Path("v.mp4"): TranslateReport(total=1, failed_ids=[0])}})()
        with patch.object(QMessageBox, "information"):
            window._on_finished_ok({"v.mp4": ["v.ko.srt"]})
        self.assertEqual(window._result_rows[0][2], "일부 미번역")
        window.worker = None
        window.close()

    def test_reprocess_option_is_passed_to_pipeline(self):
        window = MainWindow()
        self.assertTrue(hasattr(window, "reprocess_combo"))
        window.reprocess_combo.setCurrentIndex(window.reprocess_combo.findData("all"))
        self.assertEqual(window._build_config().get("pipeline.reprocess"), "all")
        window.close()

    def test_quality_translation_choice_reaches_pipeline_with_one_worker(self):
        window = MainWindow()
        index = next(i for i in range(window.translation_combo.count())
                     if "27b" in window.translation_combo.itemData(i))
        window.translation_combo.setCurrentIndex(index)
        config = window._build_config()
        self.assertIn("27b", config.get("llm.translate_model"))
        self.assertEqual(config.get("llm.translate_parallel"), 1)
        self.assertIn("32GB", window.translation_combo.toolTip())
        window.close()

    def test_stt_model_dir_comes_from_config(self):
        window = MainWindow()
        self.assertEqual(window._build_config().get("stt.model_dir"), "models/cohere-transcribe-2.0")
        window.close()

    def test_retranslation_preserves_selected_rows_glossary_and_scene_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"video")
            path = root / "movie.ko.srt"
            source = [Cue(0, 0, 2, "東京"), Cue(1, 2.1, 4, "東京")]
            write_srt([DisplayCue(0, 2, "Tokyo"), DisplayCue(2.1, 4, "Tokyo")], path)
            record_generation(path, video, source, config, glossary={"東京": "Tokyo"})
            apply_changes(inspect_subtitle(path, config), {0: "Tokio"}, glossary_by_row={0: {"東京": "Tokio"}})
            original = path.read_bytes()
            dialog = SubtitleReviewDialog(config)
            dialog.scan([path])
            self.wait_worker(dialog)
            calls = []
            def translate(cues, server, config, *, glossary, context_cues, **kwargs):
                calls.append((glossary, len(context_cues)))
                return {c.id: glossary["東京"] for c in cues}, TranslateReport(total=len(cues))
            with patch("core.pipeline._start_server_with_fallback", return_value=Server()), \
                 patch("core.translate_gemma.translate_cues_gemma", side_effect=translate):
                dialog.only_flagged.setChecked(False)
                dialog._translate()
                self.wait_worker(dialog)
            self.assertEqual(calls, [({"東京": "Tokio"}, 2), ({"東京": "Tokyo"}, 2)])
            self.assertEqual(dialog.previews[path], {})
            self.assertEqual(path.read_bytes(), original)
            dialog.close()

    def test_excluded_file_stays_excluded_when_more_files_are_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config.load()
            config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
            config.set("paths.cache_dir", str(root / "cache"))
            video = root / "movie.mp4"
            video.write_bytes(b"v")
            paths = []
            for name in ("a", "b"):
                path = root / f"{name}.ko.srt"
                write_srt([DisplayCue(0, 2, "안녕")], path)
                record_generation(path, video, [Cue(0, 0, 2, "やあ")], config)
                paths.append(path)
            dialog = SubtitleReviewDialog(config)
            dialog.scan([paths[0]])
            self.wait_worker(dialog)
            dialog.files.item(0, 0).setCheckState(Qt.Unchecked)
            dialog.scan([paths[1]])
            self.wait_worker(dialog)
            self.assertEqual(dialog.files.item(0, 0).checkState(), Qt.Unchecked)
            dialog.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
