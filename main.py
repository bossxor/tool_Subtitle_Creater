"""Sori GUI 실행 진입점.

    python main.py

Phase 3에서 이 파일을 PyInstaller로 묶어 exe로 만든다.
"""
from __future__ import annotations

import logging
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.cleanup import kill_orphan_llama_server
from core.config import ROOT, Config, DEFAULT_CONFIG_PATH
from gui.main_window import MainWindow
from gui.theme import APP_NAME


def _selftest() -> int:
    """exe로 묶인 뒤 STT/번역 경로가 실제로 해석되는지 확인하는 숨은 모드.
    `Subtitle_Tool.exe --selftest`로 실행. Qt 창은 띄우지 않는다."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
    import core.config as cfgmod
    from core.config import Config, DEFAULT_CONFIG_PATH

    config = Config.load(DEFAULT_CONFIG_PATH)
    model_dir = config.resolve_path("stt.model_dir")
    print(f"[selftest] ROOT={cfgmod.ROOT}, stt={model_dir}")
    print(f"[selftest] STT 모델 경로: {model_dir} (존재: {model_dir.exists()})")
    if model_dir.exists():
        from core.stt import STTEngine

        engine = STTEngine(
            model_dir,
            device=config.get("stt.device", "cuda"),
            gpu_memory=config.get("stt.gpu_memory", "4GiB"),
            cpu_memory=config.get("stt.cpu_memory", "16GiB"),
            dtype=config.get("stt.dtype", "float16"),
        )
        engine.close()
        print("[selftest] STTEngine 로드 성공 (Transcribe 2.0)")
    else:
        print("[selftest] 모델이 없어 STT 로드는 건너뜀 (경로 해석만 확인)")

    server_exe = config.resolve_path("llm.server_exe")
    print(f"[selftest] llama-server 경로: {server_exe} (존재: {server_exe.exists()})")

    if "--full-pipeline" in sys.argv:
        idx = sys.argv.index("--full-pipeline")
        if len(sys.argv) < idx + 3:
            print("[selftest] 사용법: Subtitle_Tool.exe --selftest --full-pipeline <영상 경로> <출력 폴더>")
            return 2
        video, out_dir = sys.argv[idx + 1], sys.argv[idx + 2]
        from core.pipeline import run_batch

        print(f"[selftest] 전체 파이프라인 실행: {video} -> {out_dir}")
        outputs = run_batch([video], out_dir, config, progress_cb=lambda m: print(f"[selftest] {m}"))
        print(f"[selftest] 파이프라인 결과: {outputs}")

    print("[selftest] OK")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")

    if "--selftest" in sys.argv:
        return _selftest()

    try:
        kill_orphan_llama_server(Config.load(DEFAULT_CONFIG_PATH))
    except Exception:
        logging.getLogger(__name__).debug("잔여 프로세스 정리 단계에서 오류 (무시)", exc_info=True)

    if sys.platform == "win32":
        # 소스(pythonw)로 실행해도 작업 표시줄에 파이썬 대신 Sori 아이콘이 뜨게 앱 ID를 따로 준다.
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Sori.SubtitleTool")
        except Exception:  # noqa: BLE001
            pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    icon = ROOT / "assets" / "sori.ico"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
