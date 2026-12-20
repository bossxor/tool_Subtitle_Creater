"""Side-by-side translation comparison of candidate models on fixed Japanese dialogue (ja -> ko).

Run: .venv/Scripts/python.exe bench/model_compare.py gemma12 hymt30 plamo8 [--lines N]
Extra private test lines go in local/bench_cases.txt (one Japanese line per row, git-ignored).
Output: bench/out/model_compare.json. Semantic quality must be reviewed by a human; this prints no score.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.config import ROOT, Config  # noqa: E402
from core.llm import LlamaServer  # noqa: E402
from core.segmenter import Cue  # noqa: E402
from core.translate_gemma import translate_cues_gemma  # noqa: E402

CASES = [
    "ただいま。", "おかえり。", "遅かったね。", "電車が止まっちゃってさ。", "ご飯できてるよ。先に食べる？",
    "うん、ありがとう。", "課長はもういらっしゃいますか？", "ええ、朝から会議中です。", "彼には頭が上がらない。",
    "DVDを見せてください。", "マジで？ありえないんだけど。", "もう、いい加減にしてよ。", "何言ってんの、お前。",
    "ちょっと待って、まだ心の準備が。", "別に、あんたのためじゃないし。", "やばい、遅刻しそう！", "あー、疲れた。もう帰りたい。",
    "それ、本気で言ってるの？", "ごめん、聞いてなかった。もう一回言って。", "ほんと、君って面白いよね。",
    "今日は天気がいいから、散歩でもしない？", "私、あなたのこと、ずっと前から好きだったの。", "えっ、そうなの？知らなかった。",
    "あまり無理しないでくださいね。", "そんなこと、できるわけないでしょ。", "いいから早くして。", "もう一度やってみようか。",
    "これ、いくらですか？", "三千円になります。", "お願い、誰にも言わないで。", "はあ？意味わかんない。",
    "ああ、もう最悪。", "ねえ、こっち見て。", "うるさいなあ、ちょっと黙っててよ。", "どうしたの？顔色悪いよ。",
    "あとで電話するね。", "わかった、わかった。降参。", "あの人、前に会ったことあるような気がする。", "なに、それ。ウケる。",
    "んっ……あっ……", "はぁ……はぁ……", "ありがとうございました。またお越しください。",
]


def load_cases(limit: int | None) -> list[str]:
    cases = list(CASES)
    extra = ROOT / "local" / "bench_cases.txt"
    if extra.exists():
        cases += [line.strip() for line in extra.read_text(encoding="utf-8").splitlines() if line.strip()]
    return cases[:limit] if limit else cases


def _context(cases, i, n=2):
    return cases[max(0, i - n):i], cases[i + 1:i + 1 + n]


def _post(server, messages, extra=None, temperature=0.3, max_tokens=300):
    body = {"messages": messages, "temperature": temperature, "max_tokens": max_tokens, **(extra or {})}
    r = requests.post(f"{server.base_url}/v1/chat/completions", json=body, timeout=300)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"].strip()


def hymt_plain(server, cases, i):
    return _post(server, [{"role": "user", "content": "Translate the following text into Korean. Note that you should only output the translated result without any additional explanation:\n\n" + cases[i]}],
                 {"top_p": 1.0, "top_k": 0})


def hymt_style(server, cases, i):
    before, after = _context(cases, i)
    ctx = ("Context (do not translate): " + " / ".join(before + ["<<"] + after) + "\n\n") if before or after else ""
    return _post(server, [{"role": "user", "content": "Please translate the following text into Korean. Note that the translation style must strictly conform to [natural spoken Korean for video subtitles: short, colloquial, informal for casual speakers, no notes or parentheses]:\n\n" + ctx + cases[i]}],
                 {"top_p": 1.0, "top_k": 0})


def plamo(server, cases, i):
    before, after = _context(cases, i)
    kwargs = {"source_lang": "ja", "target_lang": "ko"}
    if before or after:
        kwargs["context"] = "映像の台詞。前後: " + " / ".join(before) + " ＜現在行＞ " + " / ".join(after)
    return _post(server, [{"role": "user", "content": cases[i]}],
                 {"chat_template_kwargs": kwargs, "stop": ["<|plamo:tag|>", "<|plamo:bos|>"]})


MODELS = {
    # name: (gguf, kind, server extra args, ngl)
    "gemma12": ("translategemma-12b-it.IQ4_XS.gguf", "gemma", ["--no-jinja", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0"], None),
    "gemma27": ("translategemma-27b-it.Q4_K_M.gguf", "gemma", ["--no-jinja", "-fa", "on", "-ctk", "q8_0", "-ctv", "q8_0"], None),
    "hymt30": ("Hy-MT2-30B-A3B-Q4_K_M.gguf", "hymt", ["--jinja", "-fa", "on", "--cpu-moe"], 99),
    "hymt30b": ("Hy-MT2-30B-A3B-Q4_K_M.gguf", "hymt", ["--jinja", "-fa", "on", "--n-cpu-moe", "30"], 99),
    "hymt7": ("Hy-MT2-7B-Q4_K_M.gguf", "hymt", ["--jinja", "-fa", "on"], None),
    "plamo8": ("plamo-3-translate-8b-Q4_K_M.gguf", "plamo", ["--jinja", "--no-prefill-assistant", "-fa", "on"], None),
}


def run(name, cases, server_exe=None):
    gguf, kind, extra, ngl = MODELS[name]
    config = Config.load()
    config.set("llm.max_retries", 1)
    config.set("llm.translate_model", gguf)  # 백엔드 판별은 모델 파일 이름으로 한다
    config.set("llm.translate_parallel", 1)
    out = Path(__file__).resolve().parent / "out"
    out.mkdir(exist_ok=True)
    server = LlamaServer(server_exe or config.resolve_path("llm.server_exe"), ROOT / "models" / "llm" / gguf, port=18095,
                         n_gpu_layers=ngl, ctx_size=4096, extra_args=extra, log_path=out / f"compare_{name}.log")
    result = {"model": gguf, "extra": extra, "variants": {}}
    started = time.monotonic()
    server.start(timeout=600)
    result["load_seconds"] = round(time.monotonic() - started, 1)
    try:
        if kind == "gemma":
            variants = {"default": None}
        elif kind == "hymt":
            variants = {"plain": hymt_plain, "style": hymt_style}
        else:
            variants = {"context": plamo}
        for label, fn in variants.items():
            rows, t0 = [], time.monotonic()
            if fn is None:
                cues = [Cue(i, i * 3.0, i * 3.0 + 2.0, text) for i, text in enumerate(cases)]
                config.set("llm.context_sentences", 2)
                translated, _ = translate_cues_gemma(cues, server, config)
                rows = [translated[i] for i in range(len(cases))]
            else:
                for i in range(len(cases)):
                    try:
                        rows.append(fn(server, cases, i))
                    except Exception as error:  # noqa: BLE001
                        rows.append(f"[ERROR] {error}")
            result["variants"][label] = {"seconds": round(time.monotonic() - t0, 1), "rows": rows}
            print(name, label, result["variants"][label]["seconds"], "s", flush=True)
    finally:
        server.stop()
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="+", choices=sorted(MODELS))
    parser.add_argument("--lines", type=int)
    parser.add_argument("--server", help="다른 llama-server.exe 경로(새 버전 시험용)")
    args = parser.parse_args()
    cases = load_cases(args.lines)
    path = Path(__file__).resolve().parent / "out" / "model_compare.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data["cases"] = cases
    for name in args.models:
        data[name + ("@new" if args.server else "")] = run(name, cases, args.server)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
