"""번역 전후에 쓰는 작은 텍스트 보정 함수들.

- collapse_repeats: 같은 소리가 길게 반복되는 줄(예: 음성 인식 반복 루프, 신음 같은 소리)을 줄여서
  LLM이 반복 출력으로 토큰을 다 써버려 JSON이 잘리는 문제를 막는다.
- kana_to_hangul: 가나만으로 된 줄(감탄사 등)을 LLM이 끝내 한글로 못 바꿨을 때, 일본어 그대로 남기지
  않고 소리 나는 대로 한글로 옮기는 마지막 수단.
"""
from __future__ import annotations

import re

# 같은 1~4글자 덩어리가 4번 이상 연속되면 3번으로 줄인다 ("あっあっあっあっあっ" -> "あっあっあっ")
_REPEAT_RE = re.compile(r"(.{1,4}?)\1{3,}", re.DOTALL)
_KANA_ONLY_RE = re.compile(r"^[぀-ヿー、。！？!?…・〜~\s]+$")
_HAS_KANA_RE = re.compile(r"[぀-ヿー]")


def collapse_repeats(text: str, keep: int = 3) -> str:
    # Repeated digits, names and real words carry meaning; only shorten nonlexical sounds.
    return _REPEAT_RE.sub(lambda m: m.group(1) * keep if is_vocalization(m.group(1)) else m.group(0), text)


def is_kana_only(text: str) -> bool:
    """한자 없이 가나(와 기호)로만 이뤄졌고 가나가 하나 이상 있으면 True."""
    return bool(_KANA_ONLY_RE.match(text)) and bool(_HAS_KANA_RE.search(text))


def is_vocalization(text: str) -> bool:
    """Only unambiguous nonlexical sounds qualify for transliteration fallback."""
    text = re.sub(r"[、。！？!?…〜~\s]", "", text)
    return bool(re.fullmatch(
        r"(?:"
        r"あ+[ぁっー]*|ア+[ァッー]*|"
        r"は[ぁあー]+|ハ[ァアー]+|"
        r"ひ+[ぃーっ]*|ヒ+[ィーッ]*|"
        r"ふ[ぅうー]+|フ[ゥウー]+|"
        r"へ+[ぇーっ]*|ヘ+[ェーッ]*|"
        r"ほ+[ぉーっ]*|ホ+[ォーッ]*|"
        r"う[ぅー]+|ウ[ゥー]+|"
        r"え[ぇー]+|エ[ェー]+|"
        r"お[ぉー]+|オ[ォー]+|"
        r"ん+|ン+|"
        r"ん[んぁあ]+|ン[ンァア]+|"
        r"あっ+|アッ+|"
        r"んあっ*|ンアッ*"
        r")+",
        text,
    ))


# ---- 가나 -> 한글 (소리 나는 대로, 단순 규칙) ----
_L = {"ㄱ": 0, "ㄴ": 2, "ㄷ": 3, "ㄹ": 5, "ㅁ": 6, "ㅂ": 7, "ㅅ": 9, "ㅇ": 11, "ㅈ": 12, "ㅊ": 14,
      "ㅋ": 15, "ㅌ": 16, "ㅍ": 17, "ㅎ": 18}
_V = {"ㅏ": 0, "ㅑ": 2, "ㅓ": 4, "ㅔ": 5, "ㅗ": 8, "ㅘ": 9, "ㅛ": 12, "ㅜ": 13, "ㅠ": 17, "ㅡ": 18, "ㅣ": 20}


def _syl(cons: str, vowel: str, final: int = 0) -> str:
    return chr(0xAC00 + (_L[cons] * 21 + _V[vowel]) * 28 + final)


# (자음 목록, 모음 목록) 행 단위 정의. 모음 순서는 a i u e o.
_ROWS = [
    ("あいうえお", ["ㅇ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("かきくけこ", ["ㅋ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("さしすせそ", ["ㅅ"] * 5, "ㅏㅣㅡㅔㅗ"),
    ("たちつてと", ["ㅌ", "ㅊ", "ㅊ", "ㅌ", "ㅌ"], "ㅏㅣㅡㅔㅗ"),
    ("なにぬねの", ["ㄴ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("はひふへほ", ["ㅎ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("まみむめも", ["ㅁ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("やゆよ", ["ㅇ"] * 3, "ㅑㅠㅛ"),
    ("らりるれろ", ["ㄹ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("わを", ["ㅇ"] * 2, "ㅘㅗ"),
    ("がぎぐげご", ["ㄱ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("ざじずぜぞ", ["ㅈ"] * 5, "ㅏㅣㅡㅔㅗ"),
    ("だぢづでど", ["ㄷ", "ㅈ", "ㅈ", "ㄷ", "ㄷ"], "ㅏㅣㅡㅔㅗ"),
    ("ばびぶべぼ", ["ㅂ"] * 5, "ㅏㅣㅜㅔㅗ"),
    ("ぱぴぷぺぽ", ["ㅍ"] * 5, "ㅏㅣㅜㅔㅗ"),
]
_KANA: dict[str, str] = {}
for _chars, _cons, _vows in _ROWS:
    for _c, _k, _v in zip(_chars, _cons, _vows):
        _KANA[_c] = _syl(_k, _v)
_SMALL_VOWEL = {"ぁ": "아", "ぃ": "이", "ぅ": "우", "ぇ": "에", "ぉ": "오"}
# 요음: き+ゃ -> 캬 등
_YOON_BASE = {"き": "ㅋ", "ぎ": "ㄱ", "し": "ㅅ", "じ": "ㅈ", "ち": "ㅊ", "に": "ㄴ", "ひ": "ㅎ",
              "び": "ㅂ", "ぴ": "ㅍ", "み": "ㅁ", "り": "ㄹ"}
_YOON_VOWEL = {"ゃ": "ㅑ", "ゅ": "ㅠ", "ょ": "ㅛ"}


def _to_hiragana(ch: str) -> str:
    o = ord(ch)
    return chr(o - 0x60) if 0x30A1 <= o <= 0x30F6 else ch


def _add_final(prev: str, final: int) -> str | None:
    """직전 글자가 받침 없는 한글 음절이면 받침을 붙여서 돌려준다."""
    o = ord(prev) - 0xAC00
    if 0 <= o < 11172 and o % 28 == 0:
        return chr(0xAC00 + o + final)
    return None


def kana_to_hangul(text: str) -> str:
    out: list[str] = []
    chars = [_to_hiragana(c) for c in text]
    i = 0
    while i < len(chars):
        c = chars[i]
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if c in _YOON_BASE and nxt in _YOON_VOWEL:
            out.append(_syl(_YOON_BASE[c], _YOON_VOWEL[nxt]))
            i += 2
            continue
        if c in _KANA:
            out.append(_KANA[c])
        elif c in _SMALL_VOWEL:
            out.append(_SMALL_VOWEL[c])
        elif c == "ん":
            merged = _add_final(out[-1], 21) if out else None  # ㅇ 받침
            if merged:
                out[-1] = merged
            else:
                out.append("응")
        elif c == "っ":
            merged = _add_final(out[-1], 19) if out else None  # ㅅ 받침
            if merged:
                out[-1] = merged
        elif c == "ー":
            out.append("~")
        elif c in "、。":
            out.append("," if c == "、" else ".")
        elif c == "！":
            out.append("!")
        elif c == "？":
            out.append("?")
        elif c == "・":
            out.append(" ")
        else:
            out.append(c)
        i += 1
    return "".join(out)


# ---- 일본어 말투 판별 (번역 모델에 존댓말/반말 지시를 줄 때 쓴다) ----
_POLITE_RE = re.compile(
    r"(?:(?:です|ます|ません|でした|ました|ましょう|おります|でしょう)"
    r"(?=$|[\s、。！？!?…」』\"）)]|ね|よ|か|が|けど|ので|のに|から|し|って|と|なら|れば)"
    r"|ください|下さい|^(?:ええ|はい)(?=$|[\s、。！？!?…])"
    r"|すみません|ごめんなさい|申し訳|お疲れ様|よろしくお願)"
)
_CASUAL_ANYWHERE_RE = re.compile(r"(お前|てめえ|おまえ|あんた|おい|俺|おれ|あたし|うん|ううん|ごめん|悪い|やだ|まじ|やばい|ねえ|なあ|じゃん)")
_CASUAL_END_RE = re.compile(
    r"(だ|だよ|だね|だろ|だぞ|だぜ|だわ|だって|だっけ|かよ|かな|かい|かしら|っけ|よ|ね|ぞ|ぜ|わ|な|さ|のよ|のね|んだ"
    r"|ない|なきゃ|なくちゃ|ちゃう|ちゃった|ちゃって|てよ|てね|いで|んで|て|ろ|れ|る|う|く|ぐ|す|つ|ぬ|ぶ|む|い|た|か|たら)$"
)
_END_STRIP_RE = re.compile(r"[\s、。！？!?…・〜~]+$")
_SENTENCE_SPLIT_RE = re.compile(r"[。！？!?…]+")


_STIFF_RE = re.compile(r"(?:요|니다|세요|습니까|십시오)[.!?…~ ]*$")
_STIFF_PLAIN_RE = re.compile(r"(?:요|니다|세요|습니까|십시오|[가-힣]다)[.!?…~ ]*$")


def is_stiff(source: str, text: str, plain: bool = False) -> bool:
    """반말인 일본어 대사가 존댓말(plain=True면 문어체 '~다'까지)로 번역됐는지. 어미만 보는 규칙이라 틀릴 수 있다."""
    return japanese_register(source) == "casual" and bool((_STIFF_PLAIN_RE if plain else _STIFF_RE).search(text.strip()))


def japanese_register(text: str) -> str | None:
    """'polite'(존댓말), 'casual'(반말), 또는 확실치 않으면 None.

    문장 끝/표지로만 판단하는 규칙이라 틀릴 수 있다. 그래서 애매한 짧은 인사말 같은 건 None으로 두고
    모델 기본값에 맡긴다(잘못된 지시를 주는 것보다 안전). 한 줄에 문장이 여러 개면 문장마다 끝을 본다.
    """
    t = text.strip()
    if _POLITE_RE.search(t):
        return "polite"
    if _CASUAL_ANYWHERE_RE.search(t):
        return "casual"
    for seg in _SENTENCE_SPLIT_RE.split(t):
        seg = _END_STRIP_RE.sub("", seg.strip())
        if len(seg) > 4 and _CASUAL_END_RE.search(seg):
            return "casual"
    return None
