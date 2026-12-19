"""번역된 cue를 실제 자막 표시 규격(줄바꿈, 표시 시간)에 맞춰 srt/smi로 저장한다."""
from __future__ import annotations

import html
import textwrap
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.segmenter import Cue


@dataclass
class DisplayCue:
    start: float
    end: float
    text: str
    source_index: int | None = field(default=None, compare=False, repr=False)


def _wrapped_pages(text: str, width: int, lines_per_page: int) -> list[str]:
    lines = textwrap.wrap(
        " ".join(text.split()), width=max(1, width),
        break_long_words=True, break_on_hyphens=False,
    )
    count = max(1, lines_per_page)
    return ["\n".join(lines[i : i + count]) for i in range(0, len(lines), count)]


def wrap_lines(text: str, max_chars_per_line: int, max_lines: int) -> str:
    """Wrap content without inserting spaces into words or dropping overflow."""
    return "\n".join(_wrapped_pages(text, max_chars_per_line, max_lines))


def _visible_char_count(text: str) -> int:
    return len(text.replace("\n", "").replace(" ", ""))


def build_display_cues(
    cues: list[Cue],
    text_by_id: dict[int, str],
    config,
    source_text_by_id: dict[int, str] | None = None,
) -> list[DisplayCue]:
    """Split overflow into consecutive screens and keep their timing non-overlapping."""
    max_lines = config.get("subtitle.max_lines", 2)
    max_chars = config.get("subtitle.max_chars_per_line", 20)
    min_sec = config.get("subtitle.min_display_sec", 1.0)
    max_sec = config.get("subtitle.max_display_sec", 7.0)
    max_cps = config.get("subtitle.max_cps", 15)

    entries = []
    for source_index, c in sorted(enumerate(cues), key=lambda entry: entry[1].start):
        raw_text = text_by_id.get(c.id, c.text)
        source = source_text_by_id.get(c.id, "") if source_text_by_id else ""
        if source and raw_text.strip() and max_lines >= 2:
            translation = _wrapped_pages(raw_text, max_chars, max_lines - 1)
            originals = _wrapped_pages(source, max_chars, 1)
            pages = [
                "\n".join(page for page in pair if page)
                for pair in zip_longest(translation, originals, fillvalue="")
            ]
        else:
            pages = _wrapped_pages(raw_text, max_chars, max_lines)
            pages += _wrapped_pages(source, max_chars, max_lines)
        if pages:
            entries.append((c, pages, source_index))

    display: list[DisplayCue] = []
    # All output formats have at least 10 ms resolution. If cues start too
    # close together, shift the later cue rather than emit zero-length frames.
    tick = 0.01
    for i, (c, pages, source_index) in enumerate(entries):
        start = max(0.0, c.start, display[-1].end if display else 0.0)
        duration = max(0.0, c.end - c.start) / len(pages)
        desired = [
            max(tick, min(max_sec, max(duration, min_sec,
                _visible_char_count(page) / max_cps if max_cps > 0 else 0.0)))
            for page in pages
        ]
        next_start = entries[i + 1][0].start if i + 1 < len(entries) else None
        if next_start is not None:
            available = max(tick * len(pages), next_start - start)
            total = sum(desired)
            if available < total:
                # Preserve a representable interval for every page.
                factor = (available - tick * len(pages)) / (total - tick * len(pages))
                desired = [tick + (span - tick) * factor for span in desired]
        for page, span in zip(pages, desired):
            end = start + span
            display.append(DisplayCue(start=start, end=end, text=page, source_index=source_index))
            start = end
    return display


def _srt_timestamp(t: float) -> str:
    t = max(0.0, t)
    total_ms = round(t * 1000)
    h, rem = divmod(total_ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1_000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(cues: list[DisplayCue], path: Path, encoding: str = "utf-8-sig") -> None:
    """encoding 기본값은 BOM이 붙는 utf-8-sig다. BOM이 없으면 곰플레이어 등 일부 플레이어가
    한글을 시스템 기본 코드페이지(CP949)로 잘못 해석해 깨진 글자로 보여준다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, c in enumerate(cues, start=1):
        lines.append(str(i))
        lines.append(f"{_srt_timestamp(c.start)} --> {_srt_timestamp(c.end)}")
        lines.append(c.text)
        lines.append("")
    path.write_text("\n".join(lines), encoding=encoding)


def _smi_ms(t: float) -> int:
    return max(0, round(t * 1000))


def write_smi(cues: list[DisplayCue], path: Path, encoding: str = "utf-8-sig", lang_class: str = "KRCC") -> None:
    """encoding 기본값은 BOM이 붙는 utf-8-sig. SAMI(.smi)는 원래 EUC-KR/CP949 시대의 포맷이라
    BOM 없이 UTF-8로만 저장하면 곰플레이어 등에서 한글이 깨져 보이는 경우가 많다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    parts = [
        "<SAMI>",
        "<HEAD>",
        "<STYLE TYPE=\"text/css\">",
        "<!--",
        "P { font-family: 맑은 고딕, sans-serif; font-size: 20pt; text-align: center;"
        " color: white; background-color: black; }",
        f".{lang_class} {{ Name: Korean; lang: ko-KR; SAMIType: CC; }}",
        "-->",
        "</STYLE>",
        "</HEAD>",
        "<BODY>",
    ]
    for index, c in enumerate(cues):
        text_html = html.escape(c.text, quote=False).replace("\n", "<br>")
        parts.append(f"<SYNC Start={_smi_ms(c.start)}><P Class={lang_class}>{text_html}")
        if index + 1 == len(cues) or _smi_ms(c.end) < _smi_ms(cues[index + 1].start):
            parts.append(f"<SYNC Start={_smi_ms(c.end)}><P Class={lang_class}>&nbsp;")
    parts.append("</BODY></SAMI>")
    path.write_text("\n".join(parts), encoding=encoding, errors="replace")


def _ass_timestamp(total_cs: int) -> str:
    """정수 센티초를 H:MM:SS.cc 형식으로 변환한다."""
    h, rem = divmod(total_cs, 360_000)
    m, rem = divmod(rem, 6_000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    # { } 는 ASS에서 스타일 오버라이드 태그로 해석되므로 전각 문자로 바꿔 깨지지 않게 한다
    text = text.replace("{", "｛").replace("}", "｝")
    return text.replace("\n", "\\N")


def write_ass(
    cues: list[DisplayCue],
    path: Path,
    encoding: str = "utf-8-sig",
    font_name: str = "맑은 고딕",
    font_size: int = 20,
) -> None:
    """encoding 기본값은 BOM이 붙는 utf-8-sig (srt/smi와 동일한 이유)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    header = f"""[Script Info]
Title: Subtitle Tool
ScriptType: v4.00+
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: None
PlayResX: 1920
PlayResY: 1080

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size * 2},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,2,1,2,30,30,36,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""

    lines = [header]
    previous_end = 0.0
    previous_end_cs = 0
    for c in cues:
        start_cs = round(max(0.0, c.start) * 100)
        end_cs = round(max(0.0, c.end) * 100)
        # Half-tick ties can round a 10ms cue's endpoints to the same
        # centisecond. Preserve its text and keep originally adjacent cues
        # ordered after quantization without changing intentional overlaps.
        if c.start >= previous_end:
            start_cs = max(start_cs, previous_end_cs)
        end_cs = max(end_cs, start_cs + 1)
        previous_end, previous_end_cs = c.end, end_cs
        text = _ass_escape(c.text)
        lines.append(
            f"Dialogue: 0,{_ass_timestamp(start_cs)},{_ass_timestamp(end_cs)},Default,,0,0,0,,{text}"
        )
    path.write_text("\n".join(lines) + "\n", encoding=encoding)
