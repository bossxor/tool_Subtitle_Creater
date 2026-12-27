"""전체 흐름을 오케스트레이션한다.

핵심 원칙(DESIGN.md 4절): 여러 영상을 처리할 때 STT 모델과 LLM 서버를 영상마다 새로
띄우지 않고, 단계별로 한 번만 로드해 전체 영상에 적용한다. 각 단계 결과는 cache/에
저장해 중단 후 재개하거나 번역 설정만 바꿔 재실행할 수 있게 한다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import shutil
import tempfile
from datetime import datetime
from uuid import uuid4
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Optional

from core.audio import extract_audio
from core.errors import OutputCollisionError, PipelineCancelled
from core.llm import LlamaServer
from core.segmenter import Cue, build_cues, cues_from_json, cues_to_json
from core.stt import STTEngine, confidence_summary, words_from_json, words_to_json
from core.translate import TranslateReport, translate_cues
from core.translate_gemma import polish_model_path, polish_stiff_lines, stiff_ids, translate_cues_gemma, translate_server_args, uses_hymt
from core.worklog import WorkLog
from core.writers import build_display_cues, write_ass, write_smi, write_srt
from core.validate import translation_issue
from core.subtitle_review import record_generation

__all__ = ["run_batch", "PipelineCancelled", "cache_dir_for", "predict_output_paths"]

logger = logging.getLogger(__name__)

ProgressCB = Optional[Callable[[str], None]]
CancelCheck = Optional[Callable[[], bool]]
FractionCB = Optional[Callable[[float], None]]

# 영상 1개를 100으로 봤을 때 각 단계가 차지하는 비중. 번역이 필요 없는 경우(원어==번역 대상)에도
# translate 단계는 그대로 실행되어(캐시처럼 즉시) 63을 한 번에 더하므로 합이 항상 100을 유지한다.
STAGE_WEIGHTS = {"audio": 5, "stt": 25, "segment": 2, "translate": 63, "write": 5}


@dataclass
class ProgressTracker:
    """영상 여러 개를 한 번에 처리할 때 전체 진행률(0~1)을 계산해 콜백으로 알려준다."""

    total_videos: int
    on_fraction: FractionCB = None
    done: float = field(default=0.0, init=False)

    def add(self, amount: float) -> None:
        if amount <= 0:
            return
        self.done += amount
        if self.on_fraction:
            total = max(1, self.total_videos) * 100
            self.on_fraction(min(1.0, self.done / total))


def _report(progress_cb: ProgressCB, message: str) -> None:
    logger.info(message)
    if progress_cb:
        progress_cb(message)


def _check_cancel(cancel_check: CancelCheck) -> None:
    if cancel_check is not None and cancel_check():
        raise PipelineCancelled()


def cache_dir_for(video_path: Path, config) -> Path:
    root = config.resolve_path("paths.cache_dir", "cache")
    video_path = Path(video_path)
    stat = video_path.stat()
    identity = f"{video_path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
    h = hashlib.sha1(identity.encode("utf-8")).hexdigest()[:12]
    return root / f"{video_path.stem}_{h}"


def _fingerprint(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _stt_cache_file(video: Path, config) -> Path:
    key = _fingerprint({"version": 4, "stt": config.get("stt", {}),
                        "source_language": config.get("source_language")})
    return cache_dir_for(video, config) / f"raw_words.transcribe2.{key}.json"


def _translation_cache_file(video: Path, cues: list[Cue], config, glossary) -> Path:
    key = _fingerprint({"version": 3, "cues": cues_to_json(cues),
                        "llm": config.get("llm", {}), "glossary": glossary or {},
                        "source": config.get("source_language"),
                        "target": config.get("target_language")})
    return cache_dir_for(video, config) / f"cues_translated.{config.get('target_language')}.{key}.json"


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


#  지원하는 자막 포맷. 키가 config의 subtitle.formats에 쓰는 이름이자 그대로 파일 확장자가 된다.
SUBTITLE_FORMATS = ("srt", "ass", "smi")


def predict_output_paths(videos: list[str | Path], out_dir: str | Path, config) -> dict[Path, list[Path]]:
    """실제로 실행하지 않고, 이 설정으로 만들어질 출력 파일 경로만 미리 계산한다.
    (기존 자막 파일을 덮어쓸지 미리 물어보는 용도, '폴더 추가' 때 이미 자막 있는지 확인하는 용도)
    """
    out_dir = Path(out_dir)
    formats = [f for f in config.get("subtitle.formats", ["srt", "ass"]) if f in SUBTITLE_FORMATS]
    emit_source = config.get("subtitle.emit_source", False)
    target_lang = config.get("target_language", "ko")
    source_lang = config.get("source_language", "ja")

    result: dict[Path, list[Path]] = {}
    owners: dict[Path, Path] = {}
    for v in videos:
        v = Path(v)
        stem = v.stem
        paths = [out_dir / f"{stem}.{target_lang}.{ext}" for ext in formats]
        if emit_source and source_lang != target_lang:
            # Before ASR the overwrite dialog must cover either possible original file.
            languages = ("ja", "en") if source_lang == "auto" else (source_lang,)
            paths += [out_dir / f"{stem}.{lang}.{ext}" for lang in languages for ext in formats]
        for path in paths:
            owner = owners.setdefault(path, v)
            if owner != v:
                raise OutputCollisionError(
                    f"두 영상의 자막 저장 이름이 같습니다: {path.name}\n\n{owner}\n{v}\n\n"
                    "영상 이름을 다르게 바꾸거나, 저장 폴더를 나누어 한 편씩 실행해 주세요."
                )
        result[v] = paths
    return result


def _confidence_text(result) -> str:
    """작업 로그용: 음성 인식이 얼마나 불안했는지. 번역이 이상할 때 원인이 인식인지 번역인지 가리는 단서."""
    summary = confidence_summary(result)
    if summary is None:
        return ""
    avg, low, label = summary
    text = f", 인식 확신도 평균 {avg:.2f}, 낮은 단어 {low:.1f}% ({label})"
    if label == "불안정":
        text += " - 배경음·겹치는 말소리 때문에 인식이 불안정함. 번역이 이상하면 번역보다 음성 인식이 원인일 가능성이 큼"
    return text


def stage_audio(
    videos: list[Path],
    config,
    progress_cb: ProgressCB = None,
    cancel_check: CancelCheck = None,
    tracker: Optional[ProgressTracker] = None,
) -> dict[Path, Path]:
    wav_paths: dict[Path, Path] = {}
    for i, v in enumerate(videos, 1):
        _check_cancel(cancel_check)
        _report(progress_cb, f"[오디오 추출 {i}/{len(videos)}] {v.name}")
        cd = cache_dir_for(v, config)
        language = config.get("source_language", "ja")
        # Older WAV/STT caches may contain a different language's default audio track.
        wav = cd / f"audio.v3.{_fingerprint(language)}.wav"
        # Completed recognition needs no WAV. Avoid extracting hours of audio again
        # when only translation/output options changed and audio was cleaned up.
        if config.get("pipeline.reprocess") == "all" or not _stt_cache_file(v, config).exists():
            extract_audio(v, wav, language=language)
        wav_paths[v] = wav
        if tracker:
            tracker.add(STAGE_WEIGHTS["audio"])
    return wav_paths


def stage_stt(
    videos: list[Path],
    wav_paths: dict[Path, Path],
    config,
    progress_cb: ProgressCB = None,
    cancel_check: CancelCheck = None,
    tracker: Optional[ProgressTracker] = None,
    worklog: Optional[WorkLog] = None,
) -> dict[Path, "TranscriptionResult"]:
    model_dir = config.resolve_path("stt.model_dir")
    device = config.get("stt.device", "cuda")
    gpu_memory = config.get("stt.gpu_memory", "4GiB")
    cpu_memory = config.get("stt.cpu_memory", "16GiB")
    dtype = config.get("stt.dtype", "float16")
    source_lang = config.get("source_language")
    transcript_mode = config.get("stt.transcript_mode", "verbatim")

    results = {}
    engine: STTEngine | None = None
    try:
        for i, v in enumerate(videos, 1):
            _check_cancel(cancel_check)
            cache_file = _stt_cache_file(v, config)
            if cache_file.exists() and config.get("pipeline.reprocess") != "all":
                results[v] = words_from_json(json.loads(cache_file.read_text(encoding="utf-8")))
                if worklog:
                    worklog.event(
                        "음성 인식", v.name, "캐시 사용",
                        f"단어 {len(results[v].words)}개 (이전 결과 재사용){_confidence_text(results[v])}",
                    )
                if tracker:
                    tracker.add(STAGE_WEIGHTS["stt"])
                continue
            if engine is None:
                _report(progress_cb, "STT 모델 로드 중 (Transcribe 2.0, GPU+RAM)")
                engine = STTEngine(
                    model_dir,
                    device=device,
                    gpu_memory=gpu_memory,
                    cpu_memory=cpu_memory,
                    dtype=dtype,
                )
            _report(progress_cb, f"[음성 인식 {i}/{len(videos)}] {v.name}")
            res = engine.transcribe(wav_paths[v], language=None if source_lang == "auto" else source_lang, transcript_mode=transcript_mode)
            _write_json(cache_file, words_to_json(res))
            results[v] = res
            if worklog:
                worklog.event(
                    "음성 인식", v.name, "완료",
                    f"모델 Transcribe 2.0, 언어 {res.language}, 단어 {len(res.words)}개, 길이 {res.duration / 60:.1f}분"
                    f"{_confidence_text(res)}",
                )
            if tracker:
                tracker.add(STAGE_WEIGHTS["stt"])
    finally:
        if engine is not None:
            engine.close()
    return results


def stage_segment(
    videos: list[Path],
    stt_results: dict,
    config,
    progress_cb: ProgressCB = None,
    cancel_check: CancelCheck = None,
    tracker: Optional[ProgressTracker] = None,
    worklog: Optional[WorkLog] = None,
) -> dict[Path, list[Cue]]:
    results = {}
    for i, v in enumerate(videos, 1):
        _check_cancel(cancel_check)
        cd = cache_dir_for(v, config)
        # STT 결과가 바뀌면 단어 타임스탬프가 달라지므로 세그먼트도 다시 만들어야 한다
        key = _fingerprint({"version": 5, "words": words_to_json(stt_results[v]),
                            "segmenter": config.get("segmenter", {})})
        cache_file = cd / f"cues_source.transcribe2.{key}.json"
        if cache_file.exists():
            results[v] = cues_from_json(json.loads(cache_file.read_text(encoding="utf-8")))
            if worklog:
                worklog.event("자막 구간 나누기", v.name, "캐시 사용", f"{len(results[v])}줄")
            if tracker:
                tracker.add(STAGE_WEIGHTS["segment"])
            continue
        _report(progress_cb, f"[세그먼트 구성 {i}/{len(videos)}] {v.name}")
        cues = build_cues(stt_results[v].words, config)
        _write_json(cache_file, cues_to_json(cues))
        results[v] = cues
        if worklog:
            worklog.event("자막 구간 나누기", v.name, "완료", f"{len(cues)}줄")
        if tracker:
            tracker.add(STAGE_WEIGHTS["segment"])
    return results


def _start_server_with_fallback(
    config, model_path: Path, port: int, ctx: int, extra_args, log_path: Path, ngl_key: str = "llm.n_gpu_layers"
) -> LlamaServer:
    """GPU 메모리가 모자라 서버가 못 뜨면 GPU에 올리는 층 수를 줄여서 다시 시도한다 (느려지지만 동작).

    설정값이 "auto"면 -ngl을 넘기지 않아 llama.cpp가 남은 GPU 메모리에 맞춰 층 수를 정한다.
    """
    first = config.get(ngl_key, 999)
    if first == "auto":
        first = None
    last_error: Exception | None = None
    for ngl in dict.fromkeys([first, 24, 0] if first is None else [first, 36, 24, 0]):
        server = LlamaServer(
            server_exe=config.resolve_path("llm.server_exe"),
            model_path=model_path,
            port=port,
            n_gpu_layers=ngl,
            ctx_size=ctx,
            log_path=log_path,
            extra_args=extra_args,
        )
        try:
            server.start()
            if ngl != first:
                logger.warning("GPU 메모리 부족으로 GPU 층 수를 %s로 낮춰 번역 서버를 시작함 (느려질 수 있음)", ngl)
            return server
        except Exception as e:  # noqa: BLE001
            last_error = e
            server.stop()
            logger.warning("번역 서버 시작 실패(GPU 층 %s): %s", ngl, str(e).splitlines()[0])
    raise last_error  # type: ignore[misc]


def stage_translate(
    videos: list[Path],
    cues_map: dict[Path, list[Cue]],
    config,
    glossary: dict[str, str] | None = None,
    progress_cb: ProgressCB = None,
    cancel_check: CancelCheck = None,
    tracker: Optional[ProgressTracker] = None,
    worklog: Optional[WorkLog] = None,
    reports: dict[Path, TranslateReport] | None = None,
) -> dict[Path, dict[int, str]]:
    source_lang = config.get("source_language")
    target_lang = config.get("target_language")
    results: dict[Path, dict[int, str]] = {}
    translate_weight = STAGE_WEIGHTS["translate"]
    reports = reports if reports is not None else {}

    if source_lang == target_lang:
        for v in videos:
            _check_cancel(cancel_check)
            results[v] = {c.id: c.text for c in cues_map[v]}
            reports[v] = TranslateReport(total=len(cues_map[v]))
            if worklog:
                worklog.event("번역", v.name, "건너뜀", "원어와 번역 대상 언어가 같아 번역하지 않음")
            if tracker:
                tracker.add(translate_weight)
        return results

    retry_ids = {}
    pending = []
    for v in videos:
        _check_cancel(cancel_check)
        cache_file = _translation_cache_file(v, cues_map[v], config, glossary)
        if not cues_map[v]:
            results[v] = {}
            reports[v] = TranslateReport()
            if tracker:
                tracker.add(translate_weight)
        else:
            try:
                if config.get("pipeline.reprocess") in ("translate", "all"):
                    raise ValueError("사용자가 재처리를 선택함")
                saved = json.loads(cache_file.read_text(encoding="utf-8"))
                if saved.get("version") != 2:
                    raise ValueError("이전 번역 캐시")
                cached = {int(k): val for k, val in saved["translations"].items()}
                report = TranslateReport(**saved["report"])
                report.issues = {int(k): val for k, val in report.issues.items()}
                if set(cached) != {c.id for c in cues_map[v]} or report.total != len(cues_map[v]):
                    raise ValueError("번역 캐시 항목 불일치")
                flagged = set(report.failed_ids) | set(report.transliterated_ids)
                if not flagged <= set(cached) or any(not isinstance(t, str) or not t.strip() for t in cached.values()):
                    raise ValueError("번역 캐시 상태 오류")
                if any(translation_issue(cached[c.id], c.text, target_lang, glossary=glossary) for c in cues_map[v] if c.id not in flagged):
                    raise ValueError("번역 캐시 품질 검증 실패")
                results[v], reports[v] = cached, report
                if report.failed_ids:
                    retry_ids[v] = set(report.failed_ids)
                    pending.append(v)
                    continue
                if worklog:
                    worklog.event("번역", v.name, "캐시 사용", report.summary() + " · " + report.status)
                if tracker:
                    tracker.add(translate_weight)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pending.append(v)

    if not pending:
        return results

    _check_cancel(cancel_check)
    log_dir = config.resolve_path("paths.cache_dir", "cache")
    log_dir.mkdir(parents=True, exist_ok=True)
    use_gemma = config.get("llm.translate_backend", "translategemma") == "translategemma"
    if use_gemma:
        model_path = config.resolve_path("llm.translate_model")
        port = config.get("llm.translate_port", 8092)  # Qwen 서버(8090)와 포트를 나눠서 서로 안 섞이게 한다
        ctx = config.get("llm.translate_ctx_size", 4096)
        extra_args = translate_server_args(config)
        translate_fn = translate_cues_gemma
        ngl_key = "llm.hymt_n_gpu_layers" if uses_hymt(config) else "llm.translate_n_gpu_layers"
    else:
        model_path = config.resolve_path("llm.model")
        port = config.get("llm.port", 8090)
        ctx = config.get("llm.ctx_size", 8192)
        extra_args = []
        translate_fn = translate_cues
        ngl_key = "llm.n_gpu_layers"
    _report(progress_cb, f"번역 모델 시작 중 ({model_path.name})")
    server = _start_server_with_fallback(config, model_path, port, ctx, extra_args, log_dir / "llama-server.log", ngl_key)
    try:
        batch_size = config.get("llm.batch_sentences", 25)
        for i, v in enumerate(pending, 1):
            _check_cancel(cancel_check)
            _report(progress_cb, f"[번역 {i}/{len(pending)}] {v.name}")

            targets = cues_map[v]
            if v in retry_ids:
                targets = [c for c in targets if c.id in retry_ids[v]]
                _report(progress_cb, f"미번역 {len(targets)}줄 다시 번역 중")
            n_cues = len(targets)
            n_batches = max(1, math.ceil(n_cues / batch_size)) if n_cues else 1
            per_batch_weight = translate_weight / n_batches
            on_batch_done = (lambda w=per_batch_weight: tracker.add(w)) if tracker else None
            restarts_before = server.restart_count

            ko_map, report = translate_fn(
                targets,
                server,
                config,
                glossary=glossary,
                cancel_check=cancel_check,
                on_batch_done=on_batch_done,
                **({"context_cues": cues_map[v]} if use_gemma and v in retry_ids else {}),
            )
            if v in retry_ids:
                previous = reports[v]
                ko_map = {**results[v], **ko_map}
                report.total = len(cues_map[v])
                report.transliterated_ids = sorted(set(previous.transliterated_ids) | set(report.transliterated_ids))
                report.issues.update({k: val for k, val in previous.issues.items() if k not in retry_ids[v]})
            reports[v] = report
            _report(progress_cb, f"[번역 품질] {v.name}: {report.status} · {report.summary()}")
            if report.failed_ids:
                logger.warning(
                    "%s: 번역 실패로 원문이 유지된 항목 %d개: %s", v, len(report.failed_ids), report.failed_ids
                )
            if worklog:
                detail = f"총 {len(ko_map)}줄"
                if report.transliterated_ids:
                    detail += f", 소리 나는 대로 한글로 옮긴 줄 {len(report.transliterated_ids)}개"
                if report.failed_ids:
                    detail += f", 일본어 원문이 남은 줄 {len(report.failed_ids)}개(줄 번호 {report.failed_ids[:30]})"
                restarts = server.restart_count - restarts_before
                if restarts:
                    detail += f", 번역 서버가 응답하지 않아 {restarts}번 다시 시작함(GPU 메모리 부족 의심)"
                worklog.event("번역", v.name, "완료" if not report.failed_ids else "일부 미번역", detail)
            cache_file = _translation_cache_file(v, cues_map[v], config, glossary)
            _write_json(cache_file, {"version": 2, "translations": {str(k): val for k, val in ko_map.items()}, "report": asdict(report)})
            results[v] = ko_map
    finally:
        server.stop()
    if use_gemma:
        _polish_stiff(pending, cues_map, results, reports, config, glossary, log_dir, progress_cb, cancel_check,
                      worklog, retry_ids)
    return results


def _polish_stiff(pending, cues_map, results, reports, config, glossary, log_dir, progress_cb, cancel_check, worklog,
                  retry_ids) -> None:
    """Hy-MT2로 미번역을 복구하고 신규 번역만 말투를 다듬는다."""
    model = polish_model_path(config)
    if not model:
        return
    recover = config.get("source_language") == "ja" and config.get("target_language") == "ko"
    todo = [v for v in pending if (recover and reports[v].failed_ids)
            or (v not in retry_ids and stiff_ids(cues_map[v], results[v], reports[v]))]
    if not todo:
        return
    _check_cancel(cancel_check)
    _report(progress_cb, f"미번역 복구 및 말투 다듬기 ({model.name})")
    try:
        server = _start_server_with_fallback(config, model, config.get("llm.translate_port", 8092),
                                             config.get("llm.translate_ctx_size", 4096),
                                             ["--jinja", "-fa", "on", "--cpu-moe"], log_dir / "llama-server.log", "llm.hymt_n_gpu_layers")
    except Exception as e:  # noqa: BLE001
        logger.warning("말투 다듬기 모델 시작 실패, 건너뜀: %s", str(e).splitlines()[0])
        return
    try:
        for v in todo:
            _check_cancel(cancel_check)
            report = reports[v]
            changed = 0
            if v not in retry_ids:
                changed = polish_stiff_lines(cues_map[v], results[v], report, server, config, cancel_check,
                                             glossary=glossary)
            restored = 0
            if recover and report.failed_ids:
                fallback = config.copy()
                fallback.set("llm.translate_model", str(model))
                failed = set(report.failed_ids)
                out, partial = translate_cues_gemma(
                    [c for c in cues_map[v] if c.id in failed], server, fallback,
                    glossary=glossary, context_cues=cues_map[v], cancel_check=cancel_check)
                fixed = failed.intersection(out) - set(partial.failed_ids) - set(partial.transliterated_ids)
                for cid in fixed:
                    results[v][cid] = out[cid]
                    report.issues.pop(cid, None)
                report.failed_ids = [cid for cid in report.failed_ids if cid not in fixed]
                restored = len(fixed)
                _report(progress_cb, f"[미번역 복구] {v.name}: {restored}줄 복구 · {report.summary()}")
                if worklog:
                    worklog.event("미번역 복구", v.name, report.status, report.summary())
            if changed or restored:
                cache_file = _translation_cache_file(v, cues_map[v], config, glossary)
                _write_json(cache_file, {"version": 2, "translations": {str(k): val for k, val in results[v].items()}, "report": asdict(reports[v])})
            if worklog and changed:
                worklog.event("말투 다듬기", v.name, "완료", f"딱딱한 줄 {changed}개를 반말로 다시 번역")
    except PipelineCancelled:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning("말투 다듬기 중 오류, 기존 번역을 유지함: %s", e)
    finally:
        server.stop()


def stage_write(
    videos: list[Path],
    cues_map: dict[Path, list[Cue]],
    translations: dict[Path, dict[int, str]],
    out_dir: Path,
    config,
    progress_cb: ProgressCB = None,
    tracker: Optional[ProgressTracker] = None,
    worklog: Optional[WorkLog] = None,
    cancel_check: CancelCheck = None,
    reports: dict[Path, TranslateReport] | None = None,
    glossary: dict[str, str] | None = None,
) -> dict[Path, list[Path]]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    formats = [f for f in config.get("subtitle.formats", ["srt", "ass"]) if f in SUBTITLE_FORMATS]
    emit_source = config.get("subtitle.emit_source", False)
    bilingual = config.get("subtitle.bilingual", False)
    target_lang = config.get("target_language", "ko")
    source_lang = config.get("source_language", "ja")

    writer_for = {
        "srt": (write_srt, config.get("subtitle.srt_encoding", "utf-8-sig")),
        "ass": (write_ass, config.get("subtitle.ass_encoding", "utf-8-sig")),
        "smi": (write_smi, config.get("subtitle.smi_encoding", "utf-8-sig")),
    }

    current_video = {"name": ""}  # 로그에 영상 전체 이름을 쓰려고 _write_all이 읽는다

    def _write_all(display, stem: str, lang: str, paths: list[Path]) -> None:
        for fmt in formats:
            writer, encoding = writer_for[fmt]
            p = out_dir / f"{stem}.{lang}.{fmt}"
            existed = p.exists()
            with tempfile.NamedTemporaryFile(dir=out_dir, suffix="." + fmt, delete=False) as stream:
                temporary = Path(stream.name)
            try:
                writer(display, temporary, encoding=encoding)
                if existed:
                    backup = p.with_name(p.name + ".backup-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8])
                    shutil.copy2(p, backup)
                    if worklog:
                        worklog.note(f"기존 자막 백업: {backup.name}")
                temporary.replace(p)
            finally:
                temporary.unlink(missing_ok=True)
            paths.append(p)
            if worklog:
                worklog.event("자막 저장", current_video["name"], "덮어씀" if existed else "새로 만듦", f"{p.name} ({len(display)}줄)")

    outputs: dict[Path, list[Path]] = {}
    for i, v in enumerate(videos, 1):
        _check_cancel(cancel_check)
        _report(progress_cb, f"[자막 저장 {i}/{len(videos)}] {v.name}")
        stem = Path(v).stem
        current_video["name"] = Path(v).name
        cues = cues_map[v]
        src_map = {c.id: c.text for c in cues}
        bilingual_src = src_map if (bilingual and source_lang != target_lang) else None
        display = build_display_cues(cues, translations[v], config, source_text_by_id=bilingual_src)

        paths: list[Path] = []
        _write_all(display, stem, target_lang, paths)
        output_source_indices = [c.source_index for c in display]
        for output in paths:
            try:
                record_generation(output, v, cues, config, report=(reports or {}).get(v), glossary=glossary,
                                  output_source_indices=output_source_indices)
            except (OSError, ValueError, TypeError):
                logger.exception("생성 이력을 저장하지 못했습니다: %s", output)
                if worklog:
                    worklog.note(f"생성 이력 저장 실패: {output.name}. 기존 자막 검사 시 출처를 확인해야 함")
        if emit_source and source_lang != target_lang:
            src_display = build_display_cues(cues, src_map, config)
            _write_all(src_display, stem, source_lang, paths)

        outputs[v] = paths
        logger.info("완료: %s -> %s", v, [str(p) for p in paths])
        if tracker:
            tracker.add(STAGE_WEIGHTS["write"])
    return outputs


def run_batch(
    videos: list[str | Path],
    out_dir: str | Path,
    config,
    glossary: dict[str, str] | None = None,
    progress_cb: ProgressCB = None,
    cancel_check: CancelCheck = None,
    progress_fraction_cb: FractionCB = None,
    reports: dict[Path, TranslateReport] | None = None,
) -> dict[Path, list[Path]]:
    """videos를 일괄 처리한다. progress_cb(message)는 사람이 읽을 진행 상황 문자열을 받고,
    progress_fraction_cb(0.0~1.0)는 전체 진행률을, cancel_check()가 True를 반환하면
    다음 안전 지점(영상 단위, 번역은 배치 단위)에서 PipelineCancelled를 던진다.
    """
    videos = [Path(v) for v in videos]
    config = config.copy()
    config.set("target_language", "ko")
    predict_output_paths(videos, out_dir, config)  # Reject collisions before work or file writes.
    reports = reports if reports is not None else {}
    tracker = ProgressTracker(total_videos=len(videos), on_fraction=progress_fraction_cb)

    worklog = WorkLog(out_dir) if config.get("subtitle.worklog", True) else None
    if worklog:
        fmts = "/".join(config.get("subtitle.formats", ["srt"]))
        worklog.begin(
            f"자막 생성 시작 - 영상 {len(videos)}개",
            [
                f"언어: {config.get('source_language')} -> {config.get('target_language')}",
                f"음성 인식: Transcribe 2.0 (GPU+RAM), 자막 형식: {fmts}",
                "대상 파일:",
                *[f"  {i}. {v}" for i, v in enumerate(videos, 1)],
            ],
        )
    try:
        wav_paths = stage_audio(videos, config, progress_cb, cancel_check, tracker)
        stt_results = stage_stt(videos, wav_paths, config, progress_cb, cancel_check, tracker, worklog)
        groups = {}
        source = config.get("source_language", "ja")
        for video in videos:
            language = source
            if source == "auto":
                language = stt_results[video].language
                label = {"ko": "한국어", "ja": "일본어", "en": "영어"}.get(language)
                if not label:
                    if stt_results[video].words:
                        raise ValueError(f"{video.name}: 원어를 판별하지 못했습니다. 영상 속 말을 직접 선택해 주세요.")
                    language, label = "ko", "음성 없음"
                _report(progress_cb, f"[원어 자동 감지] {video.name} · {label}")
                if worklog:
                    worklog.event("원어 자동 감지", video.name, "완료", label)
            groups.setdefault(language, []).append(video)

        outputs = {}
        for language, group in groups.items():
            _check_cancel(cancel_check)
            resolved = config.copy()
            resolved.set("source_language", language)
            cues_map = stage_segment(group, stt_results, resolved, progress_cb, cancel_check, tracker, worklog)
            translations = stage_translate(
                group, cues_map, resolved, glossary, progress_cb, cancel_check, tracker, worklog, reports
            )
            _check_cancel(cancel_check)
            outputs.update(stage_write(group, cues_map, translations, out_dir, resolved, progress_cb, tracker,
                                       worklog, cancel_check, reports, glossary))
        outputs = {v: outputs[v] for v in videos}
    except PipelineCancelled:
        if worklog:
            worklog.note("사용자가 취소함. 이미 끝난 단계는 캐시에 남아 있어 이어서 할 수 있음")
            worklog.end("취소로 끝남")
        raise
    except Exception as e:
        if worklog:
            worklog.note(f"오류로 중단됨: {type(e).__name__}: {str(e).splitlines()[0][:200] if str(e) else ''}")
            worklog.end("오류로 끝남")
        raise
    if worklog:
        worklog.end(f"자막 생성 끝 - 영상 {len(outputs)}개")
    return outputs
