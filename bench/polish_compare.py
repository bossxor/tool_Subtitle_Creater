"""Second-pass polish test: PLaMo draft (ja->ko) refined by another model. Human review required.

Run: .venv/Scripts/python.exe bench/polish_compare.py hymt30 qwen35
Drafts come from bench/out/real_compare.json (real dialogue) and model_compare.json (plamo8@new).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import requests  # noqa: E402

from core.config import ROOT, Config  # noqa: E402
from core.llm import LlamaServer  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
MODELS = {
    "hymt30": ("Hy-MT2-30B-A3B-Q4_K_M.gguf", ["--jinja", "-fa", "on", "--cpu-moe"], 99, {}),
    "qwen35": ("Qwen3.5-9B-Q4_K_M.gguf", ["--jinja", "-fa", "on"], None, {"chat_template_kwargs": {"enable_thinking": False}}),
}
TASK = ("Revise the Korean draft into the final subtitle line. Check it against the Japanese source and fix any mistranslation. "
        "Make it natural spoken Korean: short, colloquial, informal (반말) when the Japanese speaker is casual, polite (존댓말) when polite. "
        "Keep the exact meaning and explicit wording; do not add, soften or explain. No notes, no parentheses. Output only the final Korean line.")


def pairs():
    real = json.loads((OUT / "real_compare.json").read_text(encoding="utf-8"))["rows"]
    items = [(r["src"], r["pl"]) for r in real if len(r["src"]) >= 4 and "違う違う違う" not in r["src"]]
    comp = json.loads((OUT / "model_compare.json").read_text(encoding="utf-8"))
    items += list(zip(comp["cases"], comp["plamo8@new"]["variants"]["context"]["rows"]))
    return items


def polish(server, extra, src, draft):
    prompt = f"Japanese source:\n{src}\n\nKorean draft:\n{draft}\n\n{TASK}"
    r = requests.post(f"{server.base_url}/v1/chat/completions", timeout=300, json={
        "messages": [{"role": "user", "content": prompt}], "temperature": 0.3, "max_tokens": 200, **extra})
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def main():
    items = pairs()
    path = OUT / "polish_compare.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data["items"] = items
    config = Config.load()
    for name in sys.argv[1:]:
        gguf, args, ngl, extra = MODELS[name]
        server = LlamaServer(config.resolve_path("llm.server_exe"), ROOT / "models" / "llm" / gguf, port=18097,
                             n_gpu_layers=ngl, ctx_size=4096, extra_args=args, log_path=OUT / f"polish_{name}.log")
        server.start(timeout=600)
        try:
            t = time.monotonic()
            rows = []
            for src, draft in items:
                try:
                    rows.append(polish(server, extra, src, draft))
                except Exception as error:  # noqa: BLE001
                    rows.append(f"[ERROR] {error}")
            data[name] = {"seconds": round(time.monotonic() - t), "rows": rows}
            print(name, data[name]["seconds"], "s", flush=True)
        finally:
            server.stop()
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
