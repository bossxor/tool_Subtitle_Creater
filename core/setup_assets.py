"""모델/런타임을 exe에 동봉하지 않고 첫 실행 때 내려받는다.

전체 모델을 exe 배포판에 동봉하면 배포 용량이 너무 커지므로,
config.yaml이 실제로 필요로 하는 것만 첫 실행 시 받는다.
"""
from __future__ import annotations

import logging
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import requests

from core.stt import COHERE_READY_MARKER, COHERE_REPO

logger = logging.getLogger(__name__)

ProgressCB = Optional[Callable[[str, int, int], None]]  # (label, downloaded_bytes, total_bytes)

LLAMA_CPP_VERSION = "b13545"  # PLaMo 3(plamo3 토크나이저)는 b11070에서 로드 실패. MoE 속도도 b13545가 나음
LLAMA_CPP_BASE = f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_CPP_VERSION}"
LLAMA_CPP_ASSETS = [
    f"llama-{LLAMA_CPP_VERSION}-bin-win-cuda-12.4-x64.zip",
    f"cudart-llama-bin-win-cuda-12.4-x64.zip",
]

LLM_REPO = "unsloth/Qwen3.5-9B-GGUF"
LLM_FILE = "Qwen3.5-9B-Q4_K_M.gguf"

# 번역 전용 모델 (기본 번역 백엔드). 6.6GB, GPU 8GB에 올라가는 4비트 양자화본
TRANSLATE_REPO = "mradermacher/translategemma-12b-it-GGUF"
TRANSLATE_FILE = "translategemma-12b-it.IQ4_XS.gguf"
TRANSLATE_QUALITY_FILE = "translategemma-27b-it.Q4_K_M.gguf"
TRANSLATE_PLAMO_FILE = "plamo-3-translate-8b-Q4_K_M.gguf"  # 일본어 중심 번역 전용 8B. GPU에 다 올라가 가장 빠르다
TRANSLATE_BEST_FILE = "Hy-MT2-30B-A3B-Q4_K_M.gguf"  # 번역 전용 MoE(30B 중 3B 활성). 전문가는 RAM/CPU에서 돈다


@dataclass
class AssetTask:
    label: str
    check_path: Path  # 이 파일/폴더가 있으면 이미 받은 것으로 본다
    fetch: Callable[[ProgressCB], None]


def _hf_url(repo: str, filename: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/main/{filename}"


def _download_file(url: str, dest: Path, label: str, progress_cb: ProgressCB) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length", 0))
        downloaded = 0
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                f.write(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(label, downloaded, total)
    tmp.replace(dest)


def _fetch_cohere_model(out_dir: Path) -> Callable[[ProgressCB], None]:
    def _fetch(progress_cb: ProgressCB) -> None:
        out_dir.mkdir(parents=True, exist_ok=True)
        if progress_cb:
            progress_cb("음성 인식 모델 (Transcribe 2.0)", 0, 0)
        from huggingface_hub import snapshot_download

        snapshot_download(
            repo_id=COHERE_REPO,
            local_dir=str(out_dir),
        )
        if progress_cb:
            progress_cb("음성 인식 모델 (Transcribe 2.0)", 1, 1)

    return _fetch


def _fetch_llama_cpp(out_dir: Path) -> Callable[[ProgressCB], None]:
    def _fetch(progress_cb: ProgressCB) -> None:
        tmp_dir = out_dir / "_download_tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            for asset in LLAMA_CPP_ASSETS:
                zip_path = tmp_dir / asset
                _download_file(f"{LLAMA_CPP_BASE}/{asset}", zip_path, f"llama.cpp 런타임: {asset}", progress_cb)
                with zipfile.ZipFile(zip_path) as zf:
                    zf.extractall(out_dir)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return _fetch


def _fetch_llm(out_dir: Path) -> Callable[[ProgressCB], None]:
    def _fetch(progress_cb: ProgressCB) -> None:
        dest = out_dir / LLM_FILE
        _download_file(_hf_url(LLM_REPO, LLM_FILE), dest, f"번역 모델: {LLM_FILE}", progress_cb)

    return _fetch


def _fetch_translate_model(out_dir: Path, filename: str = TRANSLATE_FILE) -> Callable[[ProgressCB], None]:
    repos = {TRANSLATE_FILE: TRANSLATE_REPO,
             TRANSLATE_QUALITY_FILE: "mradermacher/translategemma-27b-it-GGUF",
             TRANSLATE_BEST_FILE: "tencent/Hy-MT2-30B-A3B-GGUF",
             TRANSLATE_PLAMO_FILE: "pfnet/plamo-3-translate-8b-GGUF"}
    def _fetch(progress_cb: ProgressCB) -> None:
        if filename not in repos:
            raise ValueError(f"번역 모델 파일이 없습니다. 설정한 경로를 확인해 주세요: {out_dir / filename}")
        dest = out_dir / filename
        _download_file(_hf_url(repos[filename], filename), dest, f"번역 모델: {filename}", progress_cb)

    return _fetch


def list_missing(config, include_verify_model: bool = False) -> list[AssetTask]:
    """현재 설정(config)이 실제로 필요로 하는 것 중 아직 없는 항목만 반환한다.

    include_verify_model: smi 변환 때 AI 검수에 쓰는 Qwen 모델까지 확인할지(기본은 번역에 필요한 것만).
    """
    tasks: list[AssetTask] = []

    model_dir = config.resolve_path("stt.model_dir")
    if not (model_dir / COHERE_READY_MARKER).is_file():
        tasks.append(
            AssetTask(
                label="음성 인식 모델 (Transcribe 2.0)",
                check_path=model_dir / COHERE_READY_MARKER,
                fetch=_fetch_cohere_model(model_dir),
            )
        )

    server_exe = config.resolve_path("llm.server_exe")
    if not server_exe.exists():
        tasks.append(
            AssetTask(
                label="번역 실행 엔진 (llama.cpp)",
                check_path=server_exe,
                fetch=_fetch_llama_cpp(server_exe.parent),
            )
        )

    use_gemma = config.get("llm.translate_backend", "translategemma") == "translategemma"
    if use_gemma:
        translate_model = config.resolve_path("llm.translate_model")
        if not translate_model.is_file() or translate_model.stat().st_size == 0:
            tasks.append(
                AssetTask(
                    label={TRANSLATE_BEST_FILE: "번역 모델 (Hy-MT2 30B, 18GB)",
                           TRANSLATE_PLAMO_FILE: "번역 모델 (PLaMo 3 Translate 8B, 5.3GB)",
                           TRANSLATE_QUALITY_FILE: "번역 모델 (TranslateGemma 27B, 16.5GB)"}.get(translate_model.name, "번역 모델 (TranslateGemma 12B, 6.6GB)"),
                    check_path=translate_model,
                    fetch=_fetch_translate_model(translate_model.parent, translate_model.name),
                )
            )

    # Qwen: json 백엔드의 번역 모델이거나, smi 변환의 AI 검수 모델
    llm_model = config.resolve_path("llm.model")
    if (not use_gemma or include_verify_model) and not llm_model.exists():
        tasks.append(
            AssetTask(
                label="범용 AI 모델 (Qwen3.5-9B, 5.7GB)",
                check_path=llm_model,
                fetch=_fetch_llm(llm_model.parent),
            )
        )

    return tasks


def download_all(tasks: list[AssetTask], progress_cb: ProgressCB = None, cancel_check=None) -> None:
    from core.errors import PipelineCancelled

    for task in tasks:
        if cancel_check is not None and cancel_check():
            raise PipelineCancelled()
        logger.info("다운로드 중: %s", task.label)
        task.fetch(progress_cb)
