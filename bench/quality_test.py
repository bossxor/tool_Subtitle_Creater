"""Translation quality boundary regressions; no GPU needed."""
import json
import sys
import unittest
import tempfile
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import Config
from core.segmenter import Cue, build_cues
from core.stt import Word
from core.translate import translate_cues
from core.translate_gemma import translate_cues_gemma, build_prompt
from core.validate import validate_batch, translation_issue
from core.textfix import collapse_repeats, japanese_register
from core.pipeline import stage_audio, stage_translate, _stt_cache_file, _translation_cache_file, _write_json
from core.llm import LlamaServer, LlamaServerError


class FakeLLM:
    generation = 0
    restart_count = 0

    def __init__(self, output):
        self.output = output
        self.prompts = []

    def complete(self, prompt, **kwargs):
        self.prompts.append(prompt)
        return self.output

    def chat(self, *args, **kwargs):
        return json.dumps([{"id": 0, "ko": self.output}], ensure_ascii=False)


class QualityTests(unittest.TestCase):
    def setUp(self):
        self.config = Config.load()
        self.config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
        self.config.set("source_language", "ja")
        self.config.set("llm.translate_parallel", 1)

    def test_repeat_compression_preserves_meaning_and_identifiers(self):
        for source in ["10000円です。", "1111号室", "11112222", "00000001", "ABABABAB", "そうそうそうそう", "待て待て待て待て"]:
            with self.subTest(source=source):
                self.assertEqual(collapse_repeats(source), source)
        self.assertEqual(collapse_repeats("あっあっあっあっあっ"), "あっあっあっ")

    def test_short_interjection_is_not_merged_across_silence(self):
        cues = build_cues([Word(1, 1.2, "あっ！"), Word(30, 31, "帰ろう。")], self.config)
        self.assertEqual([(c.start, c.end, c.text) for c in cues], [(1, 1.2, "あっ！"), (30, 31, "帰ろう。")])

    def test_tiny_fragment_merges_only_with_adjacent_incomplete_speech(self):
        cues = build_cues([Word(0, .1, "そ"), Word(.15, 1, "れだ。")], self.config)
        self.assertEqual([c.text for c in cues], ["それだ。"])
        cues = build_cues([Word(0, .1, "そ"), Word(10, 11, "れだ。")], self.config)
        self.assertEqual(len(cues), 2)

    def test_tiny_fragment_merge_respects_duration_limit(self):
        self.config.set("segmenter.max_cue_duration", 1)
        cues = build_cues([Word(0, .1, "そ"), Word(.15, 1.1, "れだ。")], self.config)
        self.assertEqual(len(cues), 2)

    def test_dialogue_mentioning_blocked_phrase_is_not_deleted(self):
        source = "チャンネル登録なんてしなくていいよ。"
        self.assertEqual([c.text for c in build_cues([Word(0, 3, source)], self.config)], [source])

    def test_polite_forms_inside_casual_words_do_not_force_polite_register(self):
        for source in ["これはますます困る。", "明日はそのままですぐ帰る。", "はいしゃに行く。",
                       "話は聞いたし、もう帰るよ。", "お前の態度は失礼だよ。",
                       "話の腰を折らないで。", "ここで泳いで。", "先に読んで。"]:
            with self.subTest(source=source):
                self.assertEqual(japanese_register(source), "casual")
        for source in ["もう行きます。", "行きますけど、いいですか？", "そうですね。", "はい、わかりました。",
                       "ごめんなさい、先生。", "承知いたしました。"]:
            with self.subTest(source=source):
                self.assertEqual(japanese_register(source), "polite")

    def test_acronym_alone_cannot_replace_a_whole_sentence(self):
        for source, output in [("DVDを見せてください。", "DVD"), ("USBでつないで。", "USB USB USB")]:
            self.assertIsNotNone(translation_issue(output, source))
        self.assertIsNone(translation_issue("DVD", "DVD。"))
        self.assertIsNone(translation_issue("Tokyo", "東京", glossary={"東京": "Tokyo"}))
        self.assertIsNotNone(translation_issue("Tokyo", "東京に行く", glossary={"東京": "Tokyo"}))

    def test_translation_keyword_does_not_exempt_meta_responses(self):
        self.assertIsNotNone(translation_issue("번역할 내용이 없습니다.", "翻訳の仕事を辞めた。"))
        self.assertIsNone(translation_issue("죄송하지만 번역할 수 없어요.", "すみません、訳せません。"))
        self.assertIsNone(translation_issue("죄송하지만 번역할 수 없어요.", "すみませんが、訳すことはできません。"))
        self.assertIsNotNone(translation_issue("번역할 내용이 없습니다.", "帰ろう。", glossary={"他": "번역할 내용이 없습니다."}))

    def test_cutoff_model_output_is_not_accepted_as_complete(self):
        server = LlamaServer(Path("server.exe"), Path("model.gguf"))
        for flags in [{"stop_type": "limit"}, {"truncated": True}, {"stopped_limit": True}]:
            response = type("Response", (), {"raise_for_status": lambda self: None,
                "json": lambda self: {"content": "고개를 들 수", **flags}})()
            with self.subTest(flags=flags), patch("core.llm.requests.post", return_value=response):
                with self.assertRaises(LlamaServerError):
                    server.complete("prompt")
        response = type("Response", (), {"raise_for_status": lambda self: None,
            "json": lambda self: {"content": "고개를 들 수 없어.", "stop_type": "eos", "truncated": False}})()
        with patch("core.llm.requests.post", return_value=response):
            self.assertEqual(server.complete("prompt"), "고개를 들 수 없어.")

    def test_glossary_does_not_mutate_stt_config(self):
        from core.pipeline import run_batch
        self.config.set("subtitle.worklog", False)
        with patch("core.pipeline.stage_audio", return_value={}) as audio, \
             patch("core.pipeline.stage_stt", return_value={}), \
             patch("core.pipeline.stage_segment", return_value={}), \
             patch("core.pipeline.stage_translate", return_value={}), \
             patch("core.pipeline.stage_write", return_value={}):
            run_batch([], Path("unused"), self.config, glossary={"紗夜": "사야", "東京": "도쿄"})
        recognition_config = audio.call_args.args[1]
        self.assertIsNone(recognition_config.get("stt.hotwords"))
        self.assertIsNone(self.config.get("stt.hotwords"))

    def test_gemma_never_accepts_english_fallback_even_with_source_acronym(self):
        for source in ["本当にありがとう。", "DVDを見せてください。"]:
            out, report = translate_cues_gemma([Cue(0, 0, 2, source)], FakeLLM("Please provide the Japanese text."), self.config)
            self.assertEqual(report.failed_ids, [0])
            self.assertEqual(out[0], source)

    def test_korean_meta_response_is_not_a_translation(self):
        for output in ["죄송합니다. 해당 문구는 번역할 내용이 없습니다.", "(빈칸)",
                       "번역할 텍스트가 없습니다.", "죄송하지만, 이 텍스트는 번역할 수 없습니다.",
                       "현재 번역할 원문이 제공되지 않았습니다."]:
            out, report = translate_cues_gemma([Cue(0, 0, 1, "申")], FakeLLM(output), self.config)
            self.assertEqual(report.failed_ids, [0])

    def test_meaningful_yes_no_responses_are_not_phonetic_fallbacks(self):
        for translator in (translate_cues, translate_cues_gemma):
            for source in ("ううん", "ええ", "うん"):
                _, report = translator([Cue(0, 0, 1, source)], FakeLLM(source), self.config)
                self.assertEqual(report.failed_ids, [0])
                self.assertEqual(report.transliterated_ids, [])

    def test_failed_meaningful_kana_is_not_transliterated(self):
        out, report = translate_cues_gemma([Cue(0, 0, 1, "ありがとう")], FakeLLM("ありがとう"), self.config)
        self.assertEqual(report.failed_ids, [0])
        self.assertEqual(report.transliterated_ids, [])
        self.assertEqual(out[0], "ありがとう")

    def test_json_backend_rejects_english(self):
        out, report = translate_cues([Cue(0, 0, 1, "帰ろう")], FakeLLM("Let's go home."), self.config)
        self.assertEqual(report.failed_ids, [0])

    def test_empty_null_and_extra_ids_are_not_accepted(self):
        for value in ["", "  ", None, 123]:
            result = validate_batch([0], json.dumps([{"id": 0, "ko": value}, {"id": 9, "ko": "외부 항목"}]))
            self.assertFalse(result.ok)
            self.assertNotIn(9, result.by_id)

    def test_source_acronym_is_preserved_in_korean(self):
        out, report = translate_cues_gemma([Cue(0, 0, 1, "DVDを見せてください。")], FakeLLM("DVD를 보여주세요."), self.config)
        self.assertEqual(out[0], "DVD를 보여주세요.")
        self.assertEqual(report.failed_ids, [])

    def test_neighboring_source_is_used_without_crossing_long_silence(self):
        cues = [Cue(0, 0, 1, "ただいま。"), Cue(1, 1.1, 2, "おかえり。"), Cue(2, 50, 51, "帰ろう。")]
        llm = FakeLLM("왔어?")
        translate_cues_gemma(cues, llm, self.config)
        contextual = [p for p in llm.prompts if "ただいま。" in p and "おかえり。" in p]
        self.assertTrue(contextual)
        self.assertTrue(all("帰ろう。" not in p for p in contextual))

    def test_targeted_translation_can_reference_the_whole_scene(self):
        scene = [Cue(0, 0, 1, "ただいま。"), Cue(1, 1.1, 2, "おかえり。")]
        llm = FakeLLM("おかえり。")
        llm.output = "어서 와."
        result, _ = translate_cues_gemma(scene[1:], llm, self.config, context_cues=scene)
        self.assertEqual(result, {1: "어서 와."})
        self.assertEqual(len(llm.prompts), 1)
        self.assertIn("Previous: ただいま。", llm.prompts[0])

    def test_explicit_glossary_is_preserved(self):
        for translator in (translate_cues_gemma, translate_cues):
            _, report = translator([Cue(0, 0, 1, "東京に行く。")], FakeLLM("Tokyo에 가."),
                                   self.config, glossary={"東京": "Tokyo"})
            self.assertEqual(report.failed_ids, [])

    def test_real_repeated_dialogue_is_not_deleted(self):
        words = [Word(0, 1, "待って！"), Word(2, 3, "待って！")]
        self.assertEqual(len(build_cues(words, self.config)), 2)

    def test_japanese_acronyms(self):
        for src, out, short in [("防犯カメラに映ったやつ", "CCTV에 찍힌 녀석", "CCTV"),
                                ("テレビとかの脚本を書いてます", "TV 같은 곳의 대본을 쓰고 있어요", "TV")]:
            self.assertIsNone(translation_issue(out, src, "ko"))
            self.assertTrue(translation_issue(short, src, "ko"))
            self.assertTrue(translation_issue(out, "帰ろう", "ko"))
        self.assertTrue(translation_issue("Watch TV", "テレビを見て", "ko"))

    def test_cached_failure_only_retries_missing_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "video.mp4"
            video.write_bytes(b"v")
            self.config.set("paths.cache_dir", str(Path(tmp) / "cache"))
            self.config.set("llm.polish_stiff", False)
            cues = [Cue(0, 0, 1, "帰ろう"), Cue(1, 1, 2, "テレビとかの脚本を書いてます")]
            cache = _translation_cache_file(video, cues, self.config, None)
            _write_json(cache, {"version": 2, "translations": {"0": "돌아가자", "1": cues[1].text},
                               "report": {"total": 2, "failed_ids": [1], "transliterated_ids": [], "issues": {"1": "실패"}}})
            reports = {}
            with patch("core.pipeline._start_server_with_fallback") as start:
                server = start.return_value
                server.complete.return_value = "TV 대본을 써요"
                out = stage_translate([video], {video: cues}, self.config, reports=reports)
                self.assertEqual(out[video], {0: "돌아가자", 1: "TV 대본을 써요"})
                self.assertEqual(reports[video].status, "완료")
                self.assertEqual(reports[video].issues, {})
                self.assertEqual(reports[video].total, 2)
                server.complete.assert_called_once()
                self.assertIn("帰ろう", server.complete.call_args.args[0])
                self.assertEqual(stage_translate([video], {video: cues}, self.config), out)
                start.assert_called_once()

    def test_second_model_recovers_only_valid_lines(self):
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "video.mp4"
            video.write_bytes(b"v")
            self.config.set("paths.cache_dir", str(Path(tmp) / "cache"))
            self.config.set("llm.max_retries", 1)
            cues = [Cue(0, 0, 1, "帰ろう"), Cue(1, 1, 2, "テレビとかの脚本を書いてます"),
                    Cue(2, 2, 3, "防犯カメラに映ったやつ")]
            first, second = MagicMock(), MagicMock()
            first.complete.side_effect = ["돌아가자", "English", "残り"]
            second.chat_user.side_effect = ["TV 대본을 써요", "English"]
            reports = {}
            with patch("core.pipeline.polish_model_path", return_value=Path("Hy-MT2.gguf")), \
                 patch("core.pipeline._start_server_with_fallback", side_effect=[first, second]):
                out = stage_translate([video], {video: cues}, self.config, reports=reports)
            self.assertEqual(out[video], {0: "돌아가자", 1: "TV 대본을 써요", 2: cues[2].text})
            self.assertEqual(reports[video].failed_ids, [2])
            self.assertEqual(set(reports[video].issues), {2})
            self.assertEqual(second.chat_user.call_count, 2)
            cache = json.loads(_translation_cache_file(video, cues, self.config, None).read_bytes())
            self.assertEqual(cache["report"]["failed_ids"], [2])

    def test_running_server_with_different_model_is_not_reused(self):
        server = LlamaServer(Path("server.exe"), Path("expected.gguf"))
        response = type("Response", (), {"raise_for_status": lambda self: None,
                    "json": lambda self: {"model_path": "other.gguf"}})()
        with patch.object(server, "is_alive", return_value=True), patch("core.llm.requests.get", return_value=response):
            with self.assertRaises(LlamaServerError):
                server.start()

    def test_full_reprocess_reextracts_missing_audio_despite_stt_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "video.mp4"
            video.write_bytes(b"video")
            self.config.set("paths.cache_dir", str(Path(tmp) / "cache"))
            self.config.set("pipeline.reprocess", "all")
            _write_json(_stt_cache_file(video, self.config), {"words": []})
            with patch("core.pipeline.extract_audio") as extract:
                stage_audio([video], self.config)
            extract.assert_called_once()

class AnnotationStyleTests(unittest.TestCase):
    def test_annotation_detect_and_strip(self):
        from core.validate import annotation_issue, strip_annotations
        note = "(문맥에 따라 의미가 달라질 수 있습니다. 일반적인 의미로 번역했습니다.) 정말 놀랐어."
        self.assertEqual(annotation_issue(note, "びっくりした"), "주석·해설 포함")
        self.assertEqual(strip_annotations(note, "びっくりした"), "정말 놀랐어.")
        self.assertIsNone(annotation_issue("(웃음) 그래?", "そう？"))
        self.assertIsNone(annotation_issue(note, "（笑）びっくり"))  # 원문에 괄호가 있으면 대사로 본다
        only = "(번역할 일본어 텍스트가 제공되지 않았습니다.)"
        self.assertEqual(strip_annotations(only, "あ"), only)

    def test_style_issue(self):
        from core.subtitle_review import style_issue
        self.assertEqual(style_issue("정말 그렇게 생각하고 계신 건가요?", "うん", 2.0), "자막이 너무 김")
        self.assertIn("딱딱", style_issue("그랬군요.", "悪い、やだよ", 2.0))
        self.assertIsNone(style_issue("그랬어?", "そうなの？", 2.0))


class LocalOverrideTests(unittest.TestCase):
    def test_local_style_and_glossary_reach_prompt_per_line(self):
        from core.segmenter import Cue
        from core.translate_gemma import translate_cues_gemma
        prompts = []

        class Llm:
            generation = 0
            def complete(self, prompt, **kw):
                prompts.append(prompt)
                return "응"

        config = Config.load()
        config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
        config.set("llm.extra_style", "EXTRA-STYLE-MARK")
        config.set("llm.local_glossary", {"東京": "도쿄", "大阪": "오사카"})
        translate_cues_gemma([Cue(0, 0, 1, "東京だよ")], Llm(), config)
        self.assertIn("EXTRA-STYLE-MARK", prompts[0])
        self.assertIn("東京 -> 도쿄", prompts[0])
        self.assertNotIn("大阪", prompts[0])

    def test_local_config_is_merged(self):
        from core.config import _deep_merge
        base = {"llm": {"a": 1, "b": 2}}
        _deep_merge(base, {"llm": {"b": 3}, "x": 1})
        self.assertEqual(base, {"llm": {"a": 1, "b": 3}, "x": 1})


class HymtTests(unittest.TestCase):
    def test_prompt_register_terms_and_context(self):
        from core.translate_gemma import build_hymt_prompt
        text = build_hymt_prompt("遅かったね。", "ja", "ko", "casual", terms={"東京": "도쿄"}, before=["ただいま。"], after=["ごめん。"])
        self.assertIn("東京 translates to 도쿄", text)
        self.assertIn("informal (반말)", text)
        self.assertIn("ただいま。 / << / ごめん。", text)
        self.assertTrue(text.endswith("遅かったね。"))
        self.assertIn("polite (존댓말)", build_hymt_prompt("はい。", "ja", "ko", "polite"))

    def test_backend_selected_by_model_name_and_server_args(self):
        from core.translate_gemma import translate_server_args, uses_hymt
        config = Config.load()
        config.set("llm.translate_model", "models/llm/Hy-MT2-30B-A3B-Q4_K_M.gguf")
        self.assertTrue(uses_hymt(config))
        self.assertIn("--cpu-moe", translate_server_args(config))
        config.set("llm.translate_model", "models/llm/translategemma-12b-it.IQ4_XS.gguf")
        self.assertFalse(uses_hymt(config))
        self.assertIn("--no-jinja", translate_server_args(config))

    def test_hymt_path_uses_chat_endpoint(self):
        from core.segmenter import Cue
        from core.translate_gemma import translate_cues_gemma
        sent = []

        class Llm:
            generation = 0
            def chat_user(self, prompt, **kw):
                sent.append(prompt)
                return "다녀왔어."
            def complete(self, *a, **k):
                raise AssertionError("gemma endpoint must not be used")

        config = Config.load()
        config.set("llm.translate_model", "models/llm/Hy-MT2-30B-A3B-Q4_K_M.gguf")
        out, _ = translate_cues_gemma([Cue(0, 0, 1, "ただいま。")], Llm(), config)
        self.assertEqual(out[0], "다녀왔어.")
        self.assertIn("ただいま。", sent[0])


class HymtLeak(unittest.TestCase):
    def test_hymt_context_leak_is_retried_without_context(self):
        from core.segmenter import Cue
        from core.translate_gemma import translate_cues_gemma
        prompts = []

        class Llm:
            generation = 0
            def chat_user(self, prompt, **kw):
                prompts.append(prompt)
                return "<< 앞 문장 / 지금 문장" if "Context" in prompt else "지금 문장"
            def complete(self, *a, **k):
                raise AssertionError

        config = Config.load()
        config.set("llm.translate_model", "models/llm/Hy-MT2-30B-A3B-Q4_K_M.gguf")
        out, _ = translate_cues_gemma([Cue(0, 0, 1, "ねえ。"), Cue(1, 1.5, 2.5, "あのさ。")], Llm(), config)
        self.assertEqual(out[1], "지금 문장")


class PolishStiffTests(unittest.TestCase):
    def test_only_stiff_casual_lines_are_retranslated(self):
        from core.segmenter import Cue
        from core.translate import TranslateReport
        from core.translate_gemma import polish_stiff_lines, stiff_ids

        cues = [Cue(0, 0, 1, "いいから入れよ"), Cue(1, 1, 2, "ちょっと待ってください。"),
                Cue(2, 2, 3, "見せてどうぞ"), Cue(3, 3, 4, "彼には頭が上がらない。")]
        ko = {0: "됐으니까 들어와", 1: "잠시만 기다려 주세요.", 2: "보여주세요", 3: "꼼짝 못 한다."}
        self.assertEqual(stiff_ids(cues, ko, TranslateReport(total=4)), [2, 3])
        sent = []

        class Llm:
            generation = 0
            def chat_user(self, prompt, **kw):
                sent.append(prompt)
                return "꼼짝 못 해" if prompt.strip().endswith("上がらない。") else "보여줘"

        config = Config.load()
        config.set("llm.translate_model", "models/llm/plamo-3-translate-8b-Q4_K_M.gguf")
        report = TranslateReport(total=4)
        changed = polish_stiff_lines(cues, ko, report, Llm(), config)
        self.assertEqual(changed, 2)
        self.assertEqual((ko[2], ko[3], ko[1]), ("보여줘", "꼼짝 못 해", "잠시만 기다려 주세요."))
        self.assertEqual(len(sent), 2)

    def test_keeps_original_when_polish_is_still_stiff(self):
        from core.segmenter import Cue
        from core.translate import TranslateReport
        from core.translate_gemma import polish_stiff_lines

        class Llm:
            generation = 0
            def chat_user(self, prompt, **kw):
                return "보여주세요"

        config = Config.load()
        ko = {0: "보여주세요"}
        self.assertEqual(polish_stiff_lines([Cue(0, 0, 1, "見せてどうぞ")], ko, TranslateReport(total=1), Llm(), config), 0)

    def test_disabled_for_hymt_and_when_off(self):
        from core.translate_gemma import polish_model_path
        config = Config.load()
        config.set("llm.translate_model", "models/llm/Hy-MT2-30B-A3B-Q4_K_M.gguf")
        self.assertIsNone(polish_model_path(config))
        config.set("llm.translate_model", "models/llm/plamo-3-translate-8b-Q4_K_M.gguf")
        config.set("llm.polish_stiff", False)
        self.assertIsNone(polish_model_path(config))


class PlamoTests(unittest.TestCase):
    def test_request_and_endpoint(self):
        from core.segmenter import Cue
        from core.translate_gemma import plamo_request, translate_cues_gemma, translate_server_args, uses_plamo
        body = plamo_request("遅かったね。", "ja", "ko", {"東京": "도쿄"}, ["ただいま。"], [])
        self.assertEqual(body["chat_template_kwargs"]["glossary"], [{"source": "東京", "target": "도쿄"}])
        self.assertIn("ただいま。", body["chat_template_kwargs"]["context"])
        sent = []

        class Llm:
            generation = 0
            def chat_user(self, prompt, **kw):
                sent.append((prompt, kw["extra"]))
                return "늦었네."
            def complete(self, *a, **k):
                raise AssertionError("gemma endpoint must not be used")

        config = Config.load()
        config.set("llm.translate_model", "models/llm/plamo-3-translate-8b-Q4_K_M.gguf")
        self.assertTrue(uses_plamo(config))
        self.assertIn("--no-prefill-assistant", translate_server_args(config))
        out, _ = translate_cues_gemma([Cue(0, 0, 1, "遅かったね。")], Llm(), config)
        self.assertEqual(out[0], "늦었네.")
        self.assertEqual(sent[0][0], "遅かったね。")
        self.assertEqual(sent[0][1]["chat_template_kwargs"]["target_lang"], "ko")


if __name__ == "__main__":
    unittest.main(verbosity=2)
