# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Sori (repo: Subtitle_Tool) is a Windows-only, fully local desktop tool. It turns videos into subtitle files with no cloud APIs. Speech recognition runs in-process with transformers. Translation runs through a local `llama-server` (llama.cpp CUDA). The output is SRT by default (ASS/SMI optional), written as UTF-8 with BOM. The default direction is Japanese → Korean. User-facing text, comments and docs are in Korean. `DESIGN.md` is the decision log: it records why each model or approach was chosen or rejected, with measurements. Read it before changing models, prompts or quality rules, and add a dated section when you make such a decision.

## Commands

The repo uses a `.venv` with Python 3.11. Every command below runs `.venv/Scripts/python.exe` (the README writes it as `.venv\Scripts\python.exe`). `ffmpeg` must be on PATH.

```bash
.venv/Scripts/python.exe main.py                                   # GUI
.venv/Scripts/python.exe -m core.cli --videos a.mp4 --out-dir D:\subs   # CLI (same pipeline)
.venv/Scripts/python.exe build_exe.py                              # PyInstaller onedir -> dist/Subtitle_Tool/
dist/Subtitle_Tool/Subtitle_Tool.exe --selftest                    # check that the frozen exe resolves its paths
```

Tests live in `bench/*_test.py`. Most of them are `unittest` modules. Qt tests need the offscreen platform and UTF-8 output:

```bash
export PYTHONIOENCODING=utf-8 QT_QPA_PLATFORM=offscreen
.venv/Scripts/python.exe -m unittest bench/quality_test.py                     # one file
.venv/Scripts/python.exe -m unittest bench.quality_test.PlamoTests             # one class
.venv/Scripts/python.exe -m unittest bench.quality_test.PlamoTests.test_name   # one test
.venv/Scripts/python.exe bench/textfix_test.py      # script-style tests: run directly; a nonzero exit means failure
.venv/Scripts/python.exe bench/gui_smoke_test.py
.venv/Scripts/python.exe bench/gui_cancel_test.py
```

Two kinds of `bench/` files are not tests:

- Benchmarks and model comparisons (`model_compare.py`, `polish_compare.py`, `bench_*.py`, `*_benchmark.py`). They load real models on the GPU and take minutes. They write to the git-ignored `bench/out/`.
- `gui_smoke`/`gui_cancel` import the speech-recognition stack. They need `soundfile`, `soxr` and a `torchaudio` that matches the torch CUDA build (`--index-url https://download.pytorch.org/whl/cu124`).
## Architecture

**Pipeline (`core/pipeline.py`, `run_batch`).** The pipeline runs fixed stages over all videos:

`stage_audio` (ffmpeg) → `stage_stt` (`core/stt.py`, Cohere Transcribe 2.0, word timestamps) → `stage_segment` (`core/segmenter.py`, words → `Cue`s) → `stage_translate` → `stage_write` (`core/writers.py`).

- **Timestamps are owned by code.** The LLM only ever sees text, so translation cannot break sync.
- **Each stage caches JSON** under `cache/<video-stem>_<hash>/`. Cache keys fingerprint the input file and the relevant config subtree. For example, the translation cache key includes `config.get("llm")` and the glossary, so changing model, prompt-affecting settings or the glossary invalidates it. `pipeline.reprocess` (`resume`/`translate`/`all`) forces recomputation.
- The GUI (`gui/worker.py`) and the CLI (`core/cli.py`) both call `run_batch`, with progress and cancel callbacks. `PipelineCancelled` is raised through `cancel_check`.

**Translation backends are chosen by the model file name, not by a flag.** `llm.translate_backend: translategemma` routes to `core/translate_gemma.py:translate_cues_gemma`, which branches on `llm.translate_model`:

- `plamo*`: PLaMo 3 Translate 8B, the default. It goes through `/v1/chat/completions` with `chat_template_kwargs` (languages, context, glossary). PLaMo has no tone control, so `llm.translate_register` and `llm.extra_style` do not apply to it.
- `hy-mt2*`: Hy-MT2 30B-A3B MoE. It runs with `--cpu-moe`, which keeps the experts in system RAM. Its GPU-layer setting is a separate key, `llm.hymt_n_gpu_layers`.
- Any other model: TranslateGemma. It uses a hand-built prompt via `/completion`, and the server runs with `--no-jinja`.

`translate_server_args(config)` returns the matching `llama-server` args for each backend.

- **Translation is per line.** Lines go in parallel through a thread pool (`llm.translate_parallel`), with neighbouring lines as context.
- **Every output is checked** by `core/validate.py:translation_issue`, which catches leftover source script, refusals and annotations, and retried. Retries drop the context.
- **After translation, `_polish_stiff` re-translates with Hy-MT2** the lines whose source is casual but whose output is formal (`core/textfix.py:is_stiff`), when `llm.polish_stiff` is on.
- `core/translate.py` is the older JSON-batch backend that uses a general model (Qwen3). The general model is still used for AI-assisted SMI conversion.
- `pipeline._start_server_with_fallback` retries with fewer GPU layers when VRAM is short. Run one model server at a time: STT frees the GPU before translation starts.

**Config (`core/config.py`).**

- `Config.load()` reads `config.yaml`. When it loads the default path, it deep-merges the git-ignored `local/config.yaml` on top. That file holds personal `llm.extra_style` and `llm.local_glossary`.
- `ROOT` is detected so that paths work both from source and from the PyInstaller exe (`_internal/`). Use `config.resolve_path(...)` for any path setting.
**Existing-subtitle review (`core/subtitle_review.py` + `gui/subtitle_review.py`).**

- Provenance: every generated file gets a sidecar manifest, `<subtitle>.subtitle-tool.json`. It records the output hash, the source cues, the output times, `output_source_indices` (for split cues) and `line_keys`, which are per-line fingerprints.
- `inspect_subtitle` classifies a file and sets `entry.tool_rows`:
  - **생성 확인**: the hash matches.
  - **수정됨**: the hash differs. Per-line `line_keys` tell tool-written lines apart from hand-edited ones.
  - **캐시 일치**: no manifest, but the content matches a legacy cache.
  - **출처 불명**: none of the above.
- `auto_targets` and "자동 개선" only touch flagged rows that the tool wrote.
- `apply_changes` does span-based, text-only replacement, and always writes a `.backup-<time>-<id>` file first.

**Build (`build_exe.py`).**

- PyInstaller wipes `dist/Subtitle_Tool`. The script preserves and restores the user-data folders `cache`, `models`, `tools` and `local` across builds.
- Models and llama.cpp are not bundled. The exe looks for them next to itself, or downloads them on first run.
- Dependencies that transformers loads lazily (`soundfile`, `soxr`, `torchaudio`) are collected explicitly.

**GUI.**

- The GUI uses PySide6 with the Fusion style. All colours come from the `LIGHT`/`DARK` token dicts in `gui/theme.py`, which builds the QSS and palette. Contrast targets are WCAG 4.5:1 for text and 3:1 for input borders.
- The default font is Pretendard, bundled in `assets/fonts` (four weights) and registered at startup. Do not rely on a system-installed Pretendard: a PC with only heavy weights renders body text blurry. Malgun Gothic is the fallback.
## Repository rules

- **Keep content specific to the user's video genre out of git.** That covers code, tests, docs, commit messages and benchmark cases. Such content means genre slang, style rules and example lines; keep everything neutral. It belongs only in the git-ignored `local/` folder: `local/config.yaml` and `local/bench_cases.txt`. Release zips must exclude `dist/Subtitle_Tool/local/`. Before committing, scan the diff for such words.
- Commit, push, rebuild the exe or upload releases only when asked. Do not commit `Subtitle_Tool.code-workspace`.
- The GitHub repo `bossxor/tool_Subtitle_Creater` may receive commits from other sessions. Fetch and rebase before pushing.
- Do not load the GPU with model benchmarks while the user is gaming or doing other GPU work. Benchmark timings are only meaningful on an idle GPU.
- Known pre-existing failures: `bench/editor_readability_test.py` and `bench/writers_roundtrip_test.py` each have one failure on this Windows checkout, caused by `\r\n` versus `\n`. They also fail on `origin/main`.
- `bench/textfix_test.py` is a script-style suite (run the file directly). Empty-SMI safety checks must use `verify_with_ai=False`; AI verify starts `llama-server` only after a readable SMI is found.
