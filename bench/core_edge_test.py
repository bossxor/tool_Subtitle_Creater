"""Model-free edge cases for core helpers: python -m unittest bench.core_edge_test."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.cli import main, parse_args
from core.config import Config, _deep_merge
from core.converters import convert_smi_file, extract_lang_suffix, parse_smi
from core.folder_scan import find_subtitle_files, run_conversions, ConvertJob, FolderScanPlan
from core.segmenter import Cue, build_cues, cues_from_json, cues_to_json
from core.stt import Word, transcript_language
from core.subtitle_review import _seconds, style_issue
from core.validate import TranslationParseError, parse_translation_json, translation_issue, validate_batch
from core.writers import DisplayCue, _srt_timestamp, build_display_cues, wrap_lines, write_srt


class SegmenterEdgeTest(unittest.TestCase):
    def setUp(self):
        self.config = Config.load()

    def test_empty_words_and_json_roundtrip(self):
        self.assertEqual(build_cues([], self.config), [])
        cues = [Cue(0, 0.0, 1.0, "안녕", {"x": 1})]
        self.assertEqual(cues_from_json(cues_to_json(cues)), cues)

    def test_hallucination_blocklist_and_tiny_merge(self):
        words = [
            Word(0.0, 0.4, "ご視聴ありがとうございました。"),
            Word(1.0, 1.1, "あ"),
            Word(1.2, 2.0, "こんにちは。"),
        ]
        cues = build_cues(words, self.config)
        self.assertEqual([c.text for c in cues], ["あこんにちは。"])
        self.assertEqual(cues[0].start, 1.0)
        self.assertEqual(cues[0].end, 2.0)

    def test_sentence_end_keeps_short_exclamation(self):
        words = [Word(0.0, 0.1, "あ。"), Word(0.5, 1.5, "こんにちは。")]
        self.assertEqual([c.text for c in build_cues(words, self.config)], ["あ。", "こんにちは。"])

    def test_korean_words_join_with_spaces(self):
        cfg = self.config.copy()
        cfg.set("source_language", "ko")
        words = [Word(0.0, 0.5, "안녕"), Word(0.6, 1.2, "하세요")]
        self.assertEqual(build_cues(words, cfg)[0].text, "안녕 하세요")


class ConverterEdgeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_extract_lang_suffix_boundaries(self):
        self.assertEqual(extract_lang_suffix(Path("ep01.ko.smi"), "ep01"), "ko")
        self.assertEqual(extract_lang_suffix(Path("ep01.smi"), "ep01"), "")
        self.assertEqual(extract_lang_suffix(Path("other.ko.smi"), "ep01"), "")

    def test_parse_empty_or_garbage_smi(self):
        empty = self.root / "empty.smi"
        empty.write_text("<SAMI><BODY></BODY></SAMI>", encoding="utf-8")
        self.assertEqual(parse_smi(empty), [])
        garbage = self.root / "garbage.smi"
        garbage.write_text("not a subtitle", encoding="utf-8")
        self.assertEqual(parse_smi(garbage), [])
        with self.assertRaises(ValueError):
            convert_smi_file(garbage, self.root, ["srt"])

    def test_parse_smi_sorts_out_of_order_sync(self):
        path = self.root / "reverse.smi"
        path.write_text(
            "<SAMI><BODY>"
            "<SYNC Start=2000><P Class=KRCC>뒤"
            "<SYNC Start=1000><P Class=KRCC>앞"
            "<SYNC Start=3000><P Class=KRCC>&nbsp;"
            "</BODY></SAMI>",
            encoding="utf-8",
        )
        cues = parse_smi(path)
        self.assertEqual([(c.start, c.end, c.text) for c in cues], [(1.0, 2.0, "앞"), (2.0, 3.0, "뒤")])
        written = convert_smi_file(path, self.root, ["srt"], stem="reverse", lang="ko")
        body = written[0].read_text(encoding="utf-8-sig")
        self.assertLess(body.index("앞"), body.index("뒤"))

    def test_run_conversions_rejects_smi_only_formats(self):
        plan = FolderScanPlan([], [ConvertJob(self.root / "a.mp4", self.root / "a.smi")], [])
        with self.assertRaises(ValueError):
            run_conversions(plan, ["smi"], Config.load(), False, verify_with_ai=False)


class ConfigCliEdgeTest(unittest.TestCase):
    def test_deep_merge_and_dotted_access(self):
        base = {"llm": {"a": 1, "b": 2}, "x": 1}
        _deep_merge(base, {"llm": {"b": 9, "c": 3}, "y": 2})
        self.assertEqual(base, {"llm": {"a": 1, "b": 9, "c": 3}, "x": 1, "y": 2})
        cfg = Config({"subtitle": {"max_lines": 2}})
        self.assertEqual(cfg.get("subtitle.max_lines"), 2)
        self.assertIsNone(cfg.get("subtitle.missing"))
        self.assertEqual(cfg.get("subtitle.missing", 7), 7)
        cfg.set("subtitle.max_chars_per_line", 18)
        twin = cfg.copy()
        twin.set("subtitle.max_chars_per_line", 99)
        self.assertEqual(cfg.get("subtitle.max_chars_per_line"), 18)
        self.assertEqual(twin.get("subtitle.max_chars_per_line"), 99)

    def test_cli_requires_args_and_rejects_missing_videos(self):
        with self.assertRaises(SystemExit) as raised:
            parse_args([])
        self.assertEqual(raised.exception.code, 2)
        args = parse_args(["--videos", "a.mp4", "--out-dir", "out", "--source-lang", "auto", "--reprocess", "translate"])
        self.assertEqual(args.source_lang, "auto")
        self.assertEqual(args.reprocess, "translate")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(main(["--videos", str(root / "missing.mp4"), "--out-dir", str(root)]), 1)
            video = root / "clip.mp4"
            video.write_bytes(b"x")
            with patch("core.cli.run_batch", return_value={video: [root / "clip.ko.srt"]}) as batch:
                self.assertEqual(main(["--videos", str(video), "--out-dir", str(root), "--emit-source"]), 0)
            self.assertTrue(batch.call_args.args[2].get("subtitle.emit_source"))


class LanguageValidateWriterEdgeTest(unittest.TestCase):
    def test_transcript_language_empty_and_scripts(self):
        self.assertEqual(transcript_language([]), "und")
        self.assertEqual(transcript_language([Word(0, 1, "123 !!!")]), "und")
        self.assertEqual(transcript_language([Word(0, 1, "今から行くよ")]), "ja")
        self.assertEqual(transcript_language([Word(0, 1, "우리 집에 가자")]), "ko")
        self.assertEqual(transcript_language([Word(0, 1, "See you tomorrow")]), "en")

    def test_validate_empty_and_invalid_payloads(self):
        self.assertEqual(translation_issue(""), "빈 번역 또는 잘못된 자료형")
        self.assertEqual(translation_issue("   "), "빈 번역 또는 잘못된 자료형")
        self.assertEqual(translation_issue(None), "빈 번역 또는 잘못된 자료형")
        with self.assertRaises(TranslationParseError):
            parse_translation_json("no json here")
        result = validate_batch([1, 2], '[{"id": 1, "ko": "안녕"}]')
        self.assertEqual(result.bad_ids, [2])
        self.assertEqual(result.by_id, {1: "안녕"})

    def test_writer_empty_and_timestamp_bounds(self):
        self.assertEqual(wrap_lines("", 20, 2), "")
        self.assertEqual(wrap_lines("   ", 20, 2), "")
        self.assertEqual(_srt_timestamp(-1.5), "00:00:00,000")
        self.assertEqual(build_display_cues([], {}, {}), [])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "empty.srt"
            write_srt([], path)
            self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf")
            write_srt([DisplayCue(0, 1, "가")], path)
            text = path.read_text(encoding="utf-8-sig")
            self.assertIn("00:00:00,000 --> 00:00:01,000", text)
            self.assertIn("가", text)

    def test_seconds_and_style_boundaries(self):
        self.assertEqual(_seconds("00:00:00,000"), 0.0)
        self.assertEqual(_seconds("1:02:03.45"), 3723.45)
        with self.assertRaises(ValueError):
            _seconds("00:60:00,000")
        with self.assertRaises(ValueError):
            _seconds("00:00:60,000")
        self.assertIsNone(style_issue("안녕하세요", "こんにちは", 2.0))
        self.assertEqual(style_issue("가" * 20, "あ", 0.5), "자막이 너무 김")


class FolderFindEdgeTest(unittest.TestCase):
    def test_find_subtitle_files_matches_and_skips(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "movie.srt").write_text("a", encoding="utf-8")
            (root / "movie.ko.srt").write_text("b", encoding="utf-8")
            (root / "movie2.srt").write_text("c", encoding="utf-8")
            names = sorted(path.name for path in find_subtitle_files("movie", [root]))
            self.assertEqual(names, ["movie.ko.srt", "movie.srt"])
            self.assertEqual(find_subtitle_files("missing", [root]), [])
            self.assertEqual(find_subtitle_files("movie", [root / "absent"]), [])


if __name__ == "__main__":
    unittest.main()
