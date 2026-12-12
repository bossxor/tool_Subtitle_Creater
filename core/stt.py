"""Cohere Transcribe 2.0 래퍼. 단어 단위 타임스탬프를 뽑아 segmenter가 자막 길이로 재구성할 수 있게 한다.

GPU 여유분과 시스템 RAM을 device_map/max_memory로 함께 쓰고, 인식이 끝나면 close()로 메모리를 비운다.
"""
from __future__ import annotations

import gc
import logging
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

COHERE_REPO = "CohereLabs/cohere-transcribe-2.0"
COHERE_READY_MARKER = "config.json"


@dataclass
class Word:
    start: float
    end: float
    text: str
    prob: float | None = None  # 단어 인식 확신도(0~1). 예전 캐시·이 모델에는 없을 수 있다


@dataclass
class TranscriptionResult:
    words: list[Word]
    language: str
    language_probability: float
    duration: float


def _wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 1
        return frames / float(rate)


def _max_memory(gpu_memory: str, cpu_memory: str, device: str) -> dict:
    mem: dict = {"cpu": cpu_memory}
    if device == "cuda":
        mem[0] = gpu_memory
    return mem


class STTEngine:
    """모델을 한 번 로드해 여러 영상을 순서대로 처리하기 위한 클래스."""

    def __init__(
        self,
        model_dir: Path,
        device: str = "cuda",
        gpu_memory: str = "4GiB",
        cpu_memory: str = "16GiB",
        dtype: str = "float16",
    ):
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

        self.device = device
        self._torch = torch
        model_path = str(Path(model_dir))
        use_cuda = device == "cuda" and torch.cuda.is_available()
        if device == "cuda" and not use_cuda:
            logger.warning("CUDA를 쓸 수 없어 CPU로 음성 인식을 합니다")
        torch_dtype = torch.float16 if (use_cuda and dtype in {"float16", "fp16"}) else torch.float32

        self.processor = AutoProcessor.from_pretrained(model_path)
        load_kwargs: dict = {
            "dtype": torch_dtype,
            "low_cpu_mem_usage": True,
            # Windows에는 triton이 없어 hub kernels(liger) 기본값을 끈다
            "use_kernels": False,
        }
        if use_cuda:
            load_kwargs["device_map"] = "auto"
            load_kwargs["max_memory"] = _max_memory(gpu_memory, cpu_memory, "cuda")
        else:
            load_kwargs["device_map"] = "cpu"

        self.model = AutoModelForSpeechSeq2Seq.from_pretrained(model_path, **load_kwargs)
        self.model.eval()

    def transcribe(
        self,
        wav_path: Path,
        language: Optional[str] = None,
        transcript_mode: str = "verbatim",
    ) -> TranscriptionResult:
        wav_path = Path(wav_path)
        duration = _wav_duration(wav_path)
        lang = language or None

        inputs = self.processor.apply_transcription_request(
            str(wav_path),
            language=lang,
            transcript_mode=transcript_mode,
        )
        # device_map=auto 이면 입력을 모델 첫 파라미터 장치에 맞춤
        try:
            first_param = next(self.model.parameters())
            target_device = first_param.device
            target_dtype = first_param.dtype
        except StopIteration:
            target_device = self._torch.device("cpu")
            target_dtype = self._torch.float32
        inputs = inputs.to(target_device, dtype=target_dtype)

        with self._torch.inference_mode():
            outputs = self.model.generate(**inputs, return_alignment_logits=True)

        transcripts = self.processor.decode(
            outputs.sequences,
            skip_special_tokens=True,
            audio_chunk_index=inputs.get("audio_chunk_index"),
        )
        if isinstance(transcripts, str):
            transcripts = [transcripts]

        timestamps = self.processor.align_word_timestamps(
            transcripts,
            outputs.alignment_logits,
            inputs["attention_mask"],
            language=lang or "ja",
            audio_chunk_index=inputs.get("audio_chunk_index"),
        )
        # 단일 입력이면 dict, 배치면 list
        if isinstance(timestamps, dict):
            chunks = timestamps.get("chunks") or []
        else:
            chunks = []
            for item in timestamps:
                chunks.extend(item.get("chunks") or [])

        words: list[Word] = []
        for chunk in chunks:
            text = (chunk.get("text") or "").strip()
            if not text:
                continue
            ts = chunk.get("timestamp") or (0.0, 0.0)
            start = float(ts[0]) if ts[0] is not None else 0.0
            end = float(ts[1]) if ts[1] is not None else start
            words.append(Word(start=start, end=max(end, start), text=text))

        if not words:
            joined = " ".join(t.strip() for t in transcripts if t and t.strip())
            if joined:
                words.append(Word(start=0.0, end=duration, text=joined))

        return TranscriptionResult(
            words=words,
            language=lang or "ja",
            language_probability=1.0 if lang else 0.0,
            duration=duration,
        )

    def close(self) -> None:
        """인식 후 VRAM/RAM을 비워 번역 모델이 GPU를 쓸 수 있게 한다."""
        self.model = None
        self.processor = None
        gc.collect()
        try:
            if self._torch.cuda.is_available():
                self._torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            logger.debug("CUDA 캐시 비우기 실패", exc_info=True)


def confidence_summary(result: TranscriptionResult) -> tuple[float, float, str] | None:
    """(평균 확신도, 확신도 0.5 미만 단어 비율(%), 판정). 확신도 정보가 없으면(예전 캐시) None.

    소음을 섞어 잰 값: 깨끗한 음성 낮은 단어 약 2%, 소음 10dB 약 3%, 소음 3dB 12~15%(이때 인식 결과가
    정답과 약 25% 어긋남). 실제 배경음악·겹치는 말소리는 다를 수 있으니 참고용 기준이다.
    """
    probs = [w.prob for w in result.words if w.prob is not None]
    if not probs:
        return None
    avg = sum(probs) / len(probs)
    low = sum(1 for p in probs if p < 0.5) / len(probs) * 100
    label = "양호" if low < 5 else ("보통" if low < 10 else "불안정")
    return avg, low, label


def words_to_json(result: TranscriptionResult) -> dict:
    return {
        "language": result.language,
        "language_probability": result.language_probability,
        "duration": result.duration,
        "words": [{"start": w.start, "end": w.end, "text": w.text, "prob": w.prob} for w in result.words],
    }


def words_from_json(data: dict) -> TranscriptionResult:
    return TranscriptionResult(
        words=[Word(**w) for w in data["words"]],
        language=data["language"],
        language_probability=data["language_probability"],
        duration=data["duration"],
    )
