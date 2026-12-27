"""Cohere Transcribe 2.0 래퍼. 단어 단위 타임스탬프를 뽑아 segmenter가 자막 길이로 재구성할 수 있게 한다.

GPU 여유분과 시스템 RAM을 device_map/max_memory로 함께 쓰고, 인식이 끝나면 close()로 메모리를 비운다.
"""
from __future__ import annotations

import gc
import logging
import re
import tempfile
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


# 긴 오디오를 통째로 넣으면 processor가 모든 조각을 한 배치로 돌려 VRAM이 넘친다
# (2026-12-25 실측: 여러 편 연속 처리 중 20GiB 할당 시도로 OOM). 이 길이마다 잘라 따로 인식한다.
SLICE_SECONDS = 900


def _cut_points(samples, rate: int, slice_s: float = SLICE_SECONDS, search_s: float = 10.0, frame_s: float = 0.2) -> list[int]:
    """slice_s 간격 근처(±search_s)에서 가장 조용한 지점을 골라 자를 위치(샘플 번호)를 돌려준다. 처음 0, 끝 len."""
    import numpy as np

    n = len(samples)
    step, win, frame = int(slice_s * rate), int(search_s * rate), max(1, int(frame_s * rate))
    cuts = [0]
    target = step
    while n - target > step // 2:  # 남은 꼬리가 짧으면 앞 조각에 붙인다
        lo, hi = max(cuts[-1] + frame, target - win), min(n, target + win)
        k = (hi - lo) // frame
        if k > 0:
            seg = np.asarray(samples[lo:lo + k * frame], dtype=np.float32).reshape(k, frame)
            cut = lo + int((seg ** 2).mean(axis=1).argmin()) * frame + frame // 2
        else:
            cut = target
        cuts.append(cut)
        target = cut + step
    cuts.append(n)
    return cuts


def _max_memory(gpu_memory: str, cpu_memory: str, device: str) -> dict:
    mem: dict = {"cpu": cpu_memory}
    if device == "cuda":
        mem[0] = gpu_memory
    return mem


def transcript_language(words: list[Word]) -> str:
    """Auto ASR emits text without a language label. Choose the dominant supported script."""
    text = "".join(w.text for w in words)
    counts = {
        "ja": len(re.findall(r"[ぁ-ヿ一-鿿ｦ-ﾟ]", text)),
        "ko": len(re.findall(r"[가-힣ㄱ-ㅎㅏ-ㅣ]", text)),
        "en": len(re.findall(r"[A-Za-z]", text)),
    }
    # English words tend to have more letters per syllable than kana or Hangul.
    counts["en"] /= 3
    if not any(counts.values()):
        return "und"
    return max(counts, key=counts.get)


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
        if language == "auto":
            language = None
        wav_path = Path(wav_path)
        duration = _wav_duration(wav_path)
        if duration <= SLICE_SECONDS * 1.5:
            res = self._transcribe_file(wav_path, language, transcript_mode, duration)
            self._free_cuda()  # 여러 편 연속 처리 시 캐시가 쌓여 다음 편이 OOM 나지 않게
            return res

        import numpy as np

        with wave.open(str(wav_path), "rb") as wf:
            params = wf.getparams()
            raw = wf.readframes(params.nframes)
        rate, width = params.framerate, params.sampwidth * params.nchannels
        if params.sampwidth == 2 and params.nchannels == 1:
            samples = np.frombuffer(raw, dtype=np.int16)
        else:  # 예상 밖 형식: 조용한 곳 찾기 없이 일정 간격으로 자른다
            samples = np.zeros(len(raw) // width, dtype=np.int8)
        cuts = _cut_points(samples, rate)
        words: list[Word] = []
        with tempfile.TemporaryDirectory(prefix="sori_stt_") as tmp:
            for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
                part = Path(tmp) / f"part{i:03d}.wav"
                with wave.open(str(part), "wb") as out:
                    out.setparams(params)
                    out.writeframes(raw[a * width:b * width])
                res = self._transcribe_file(part, language, transcript_mode, (b - a) / rate)
                offset = a / rate
                words.extend(Word(w.start + offset, w.end + offset, w.text, w.prob) for w in res.words)
                self._free_cuda()
        logger.info("긴 오디오를 %d조각으로 나눠 인식했습니다 (%.1f분)", len(cuts) - 1, duration / 60)
        return TranscriptionResult(
            words=words,
            language=language or transcript_language(words),
            language_probability=1.0 if language else 0.0,
            duration=duration,
        )

    def _transcribe_file(self, wav_path: Path, language: Optional[str], transcript_mode: str, duration: float) -> TranscriptionResult:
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
            language=lang,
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
            language=lang or transcript_language(words),
            language_probability=1.0 if lang else 0.0,
            duration=duration,
        )

    def close(self) -> None:
        """인식 후 VRAM/RAM을 비워 번역 모델이 GPU를 쓸 수 있게 한다."""
        self.model = None
        self.processor = None
        self._free_cuda()

    def _free_cuda(self) -> None:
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
