"""Read-only subtitle inspection, provenance and backed-up text-only updates."""
from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from core.encoding_fix import detect_and_decode
from core.errors import PipelineCancelled
from core.segmenter import Cue, cues_from_json, cues_to_json
from core.textfix import is_stiff
from core.validate import strip_annotations, translation_issue
from core.writers import DisplayCue, build_display_cues

logger = logging.getLogger(__name__)
_TIME = r"\d{1,3}:\d{2}:\d{2}[,.]\d{2,3}"
_SRT = re.compile(rf"^\d+[ \t]*\r?\n(?P<start>{_TIME})[ \t]+-->[ \t]+(?P<end>{_TIME})[^\r\n]*\r?\n(?P<text>.*?)(?=\r?\n[ \t]*\r?\n|\Z)", re.M | re.S)
_SYNC = re.compile(r'<SYNC\b[^>]*\bStart\s*=\s*["\x27]?(\d+)[^>]*>', re.I)
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".smi"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".ts", ".webm", ".m4v", ".flv", ".wav"}


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest_path(path: Path) -> Path:
    return Path(str(path) + ".subtitle-tool.json")


def _save_manifest(path: Path, data: dict) -> None:
    target = manifest_path(path)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".json.tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def line_key(text: str) -> str:
    """줄 내용의 짧은 지문. 도구가 쓴 줄과 사람이 고친 줄을 구분하는 데 쓴다."""
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:12]


def record_generation(path: Path, video: Path, cues: list[Cue], config, *, report=None, glossary=None,
                      output_source_indices: list[int | None] | None = None) -> None:
    """Sidecar is deliberately independent of optional human-readable work logs."""
    video = Path(video)
    stat = video.stat() if video.exists() else None
    parsed = _parse(Path(path)).cues
    metadata = {
        "version": 1, "output_sha256": file_hash(path), "video": str(video.resolve()),
        "video_size": stat.st_size if stat else None,
        "video_mtime_ns": stat.st_mtime_ns if stat else None,
        "source_language": config.get("source_language", "ja"),
        "target_language": config.get("target_language", "ko"),
        "bilingual": config.get("subtitle.bilingual", False),
        "glossary": glossary or {},
        "model": config.get("llm.translate_model") if config.get("llm.translate_backend") == "translategemma" else config.get("llm.model"),
        "output_times": [[c.start, c.end] for c in parsed],
        "line_keys": [line_key(c.text) for c in parsed],
        "quality": {"status": report.status, "summary": report.summary()} if report else {},
    }
    if output_source_indices is not None:
        if not _valid_source_indices(output_source_indices, len(parsed), len(cues)):
            raise ValueError("생성된 자막과 원문 위치를 연결할 수 없습니다.")
        # Keep legacy readers safe: only store displayed originals, in first
        # output order, so a split group can never look like a 1:1 sidecar.
        groups = {}
        row_groups = []
        for index in output_source_indices:
            assert index is not None  # validated above
            if index not in groups:
                groups[index] = len(groups)
            row_groups.append(groups[index])
        metadata["source_cues"] = cues_to_json([cues[index] for index in groups])
        metadata["output_source_indices"] = row_groups
    else:
        metadata["source_cues"] = cues_to_json(cues)
    _save_manifest(path, metadata)


def _valid_source_indices(value, output_count: int, source_count: int) -> bool:
    return isinstance(value, list) and len(value) == output_count and all(
        type(index) is int and 0 <= index < source_count for index in value
    )


@dataclass
class SubtitleEntry:
    path: Path
    raw: str
    digest: str
    cues: list[DisplayCue]
    spans: list[tuple[int, int]]
    editable: bool = True
    origin: str = "출처 불명"
    confirmed: bool = False
    source_cues: list[Cue] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
    issues: list[tuple[int, str]] = field(default_factory=list)
    note: str = ""
    provenance_cues: list[Cue] = field(default_factory=list)
    output_source_indices: list[int] = field(default_factory=list)

    def source_for_row(self, row: int) -> Cue | None:
        """Original for display only; source_cues is reserved for safe row retranslation."""
        if 0 <= row < len(self.output_source_indices):
            return self.provenance_cues[self.output_source_indices[row]]
        if 0 <= row < len(self.source_cues):
            return self.source_cues[row]
        return None

    # 이 도구가 쓴 줄(사람이 고치지 않은 줄) 번호. 구분할 근거가 없으면 비어 있다.
    tool_rows: set[int] = field(default_factory=set)


def _seconds(value: str) -> float:
    h, m, s = value.replace(",", ".").split(":")
    if not 0 <= int(m) < 60 or not 0 <= float(s) < 60:
        raise ValueError("자막 시간 형식 오류")
    return int(h) * 3600 + int(m) * 60 + float(s)


def _parse(path: Path) -> SubtitleEntry:
    data = path.read_bytes()
    raw = detect_and_decode(data)
    if raw is None:
        raise ValueError("인코딩을 확인할 수 없습니다.")
    entry = SubtitleEntry(path, raw, hashlib.sha256(data).hexdigest(), [], [])

    def add(start, end, text_start, text_end, text):
        if end <= start:
            raise ValueError("종료 시간이 시작 시간보다 빠르거나 같습니다.")
        entry.cues.append(DisplayCue(start, end, text))
        entry.spans.append((text_start, text_end))

    if path.suffix.lower() == ".srt":
        for match in _SRT.finditer(raw):
            text = match["text"].rstrip("\r\n")
            add(_seconds(match["start"]), _seconds(match["end"]), match.start("text"), match.start("text") + len(text),
                text.replace("\r\n", "\n"))
            if re.search(r"<[^>]+>|\{[^}]+\}", text):
                entry.editable = False
    elif path.suffix.lower() == ".ass":
        fields = []
        in_events = False
        for line in re.finditer(r"[^\r\n]+", raw):
            value = line.group()
            if value.startswith("["):
                in_events = value.strip().lower() == "[events]"
            if not in_events:
                continue
            if value.lower().startswith("format:"):
                fields = [s.strip().lower() for s in value.split(":", 1)[1].split(",")]
            if not value.lower().startswith("dialogue:"):
                continue
            if not fields or fields[-1] != "text" or "start" not in fields or "end" not in fields:
                raise ValueError("지원하지 않는 ASS 이벤트 필드입니다.")
            body = value.split(":", 1)[1]
            parts = body.split(",", len(fields) - 1)
            if len(parts) != len(fields):
                raise ValueError("손상된 ASS 대사입니다.")
            text = parts[-1]
            offset = line.start() + value.index(":") + 1 + sum(len(s) + 1 for s in parts[:-1])
            add(_seconds(parts[fields.index("start")].strip()), _seconds(parts[fields.index("end")].strip()),
                offset, offset + len(text), text.replace(r"\N", "\n").replace(r"\n", "\n"))
            if "{" in text or re.search(r"\\(?![Nn])", text):
                entry.editable = False
    elif path.suffix.lower() == ".smi":
        marks = list(_SYNC.finditer(raw))
        classes = set()
        for i, mark in enumerate(marks):
            end = marks[i + 1].start() if i + 1 < len(marks) else len(raw)
            body = raw[mark.end():end]
            paragraphs = list(re.finditer(r"<P\b[^>]*>", body, re.I))
            if len(paragraphs) != 1:
                entry.editable = False
            if not paragraphs:
                continue
            p = paragraphs[0]
            cls = re.search(r'\bclass\s*=\s*["\x27]?([^\s>"\x27]+)', p.group(), re.I)
            if cls:
                classes.add(cls[1].lower())
            content = body[p.end():]
            close = re.search(r"</(?:P|BODY|SAMI)\b", content, re.I)
            if close:
                content = content[:close.start()]
            payload = content.strip()
            clean = html.unescape(re.sub(r"<br\s*/?>", "\n", payload, flags=re.I)).strip()
            if not clean:
                continue
            offset = mark.end() + p.end() + len(content) - len(content.lstrip())
            finish = int(marks[i + 1][1]) / 1000 if i + 1 < len(marks) else int(mark[1]) / 1000 + 4
            add(int(mark[1]) / 1000, finish, offset, offset + len(payload), clean)
            if re.search(r"<(?!br\b)[^>]+>", payload, re.I):
                entry.editable = False
        if len(classes) > 1:
            entry.editable = False
    else:
        raise ValueError("지원 형식은 SRT, ASS, SMI입니다.")
    if not entry.cues:
        raise ValueError("읽을 수 있는 자막 대사가 없습니다.")
    if not entry.editable:
        entry.note = "스타일·다국어 구조 보존을 위해 읽기 전용입니다."
    return entry


def _same_cues(left, right) -> bool:
    return len(left) == len(right) and all(
        abs(a.start - b.start) < 0.011 and abs(a.end - b.end) < 0.011
        and " ".join(a.text.split()) == " ".join(b.text.split()) for a, b in zip(left, right))


def _same_rows(left, right) -> set[int] | None:
    """구간 수와 시간이 모두 같고 절반 이상의 줄이 같을 때, 텍스트까지 같은 줄 번호. 아니면 None."""
    if len(left) != len(right) or not all(abs(a.start - b.start) < 0.011 and abs(a.end - b.end) < 0.011 for a, b in zip(left, right)):
        return None
    rows = {i for i, (a, b) in enumerate(zip(left, right)) if " ".join(a.text.split()) == " ".join(b.text.split())}
    return rows if len(rows) * 2 >= len(left) else None


def _legacy_source(entry: SubtitleEntry, config, cancel_check=None) -> None:
    """Content match only: a familiar filename alone never proves provenance."""
    stem = re.sub(r"\.(?:ko|ja|en)$", "", entry.path.stem, flags=re.I)
    roots = {config.resolve_path("paths.cache_dir", "cache")}
    from core.config import ROOT
    roots.add(ROOT / "dist" / "Subtitle_Tool" / "cache")
    for root in roots:
        if not root.exists():
            continue
        for folder in root.iterdir():
            if cancel_check and cancel_check():
                raise PipelineCancelled()
            if not folder.is_dir() or not re.fullmatch(re.escape(stem) + r"_[0-9a-f]{8,12}", folder.name):
                continue
            for translated in folder.glob("cues_translated.ko*.json"):
                if cancel_check and cancel_check():
                    raise PipelineCancelled()
                try:
                    saved = json.loads(translated.read_text(encoding="utf-8"))
                    mapping = {int(k): v for k, v in saved.get("translations", saved).items()}
                    for src in folder.glob("cues_source*.json"):
                        cues = cues_from_json(json.loads(src.read_text(encoding="utf-8")))
                        if set(mapping) != {c.id for c in cues}:
                            continue
                        display = build_display_cues(cues, mapping, config)
                        if _same_cues(entry.cues, display):
                            entry.origin = "캐시 일치"
                            entry.confirmed = True
                            entry.source_cues = cues
                            entry.metadata = {"source_language": "ja", "target_language": "ko", "source_cues": cues_to_json(cues)}
                            return
                        same = _same_rows(entry.cues, display)
                        if same is not None:  # 시간은 그대로이고 일부 줄만 다름 = 사람이 고친 줄이 섞인 자막
                            entry.origin = "캐시 일치(일부 직접 수정)"
                            entry.source_cues = cues
                            entry.tool_rows = same
                            entry.metadata = {"source_language": "ja", "target_language": "ko", "source_cues": cues_to_json(cues)}
                            return
                except (OSError, ValueError, TypeError, KeyError):
                    continue


def glossary_for_row(entry: SubtitleEntry, row: int) -> dict[str, str]:
    rows = entry.metadata.get("glossary_by_row", {})
    terms = rows.get(str(row), entry.metadata.get("glossary", {})) if isinstance(rows, dict) else entry.metadata.get("glossary", {})
    return {k: v for k, v in terms.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(terms, dict) else {}


def inspect_subtitle(path: Path, config, *, legacy: bool = True, cancel_check=None) -> SubtitleEntry:
    entry = _parse(Path(path))
    sidecar = manifest_path(entry.path)
    if sidecar.exists():
        try:
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
            if metadata.get("version") != 1:
                raise ValueError("생성 이력 버전 오류")
            originals = cues_from_json(metadata["source_cues"])
            entry.metadata = metadata
            entry.confirmed = metadata.get("output_sha256") == entry.digest
            entry.origin = "생성 확인" if entry.confirmed else "수정됨"
            keys = metadata.get("line_keys")
            if not entry.confirmed and isinstance(keys, list) and len(keys) == len(entry.cues):
                entry.tool_rows = {i for i, (key, cue) in enumerate(zip(keys, entry.cues)) if key == line_key(cue.text)}
            output_times = metadata.get("output_times", [])
            if len(output_times) != len(entry.cues) or any(
                len(times) != 2 or abs(c.start - times[0]) > .011 or abs(c.end - times[1]) > .011
                for c, times in zip(entry.cues, output_times)):
                entry.note = "자막 구간이 생성 이력과 달라 원문을 줄별로 연결할 수 없습니다. 전체 재생성을 이용하세요."
            elif "output_source_indices" in metadata:
                indices = metadata["output_source_indices"]
                if not _valid_source_indices(indices, len(entry.cues), len(originals)):
                    entry.note = "생성 이력의 원문 위치가 올바르지 않습니다. 전체 재생성을 이용하세요."
                else:
                    entry.provenance_cues = originals
                    entry.output_source_indices = indices
                    mapped = [originals[index] for index in indices]
                    if len(set(indices)) != len(indices):
                        entry.note = "분할된 자막의 원문을 확인할 수 있습니다. 번역을 다시 만들려면 전체 재생성을 이용하세요."
                    elif len({cue.id for cue in mapped}) != len(mapped):
                        entry.note = "원문 번호가 중복되어 줄별 재번역을 할 수 없습니다. 전체 재생성을 이용하세요."
                    else:
                        entry.source_cues = mapped
            elif len(originals) == len(entry.cues):
                if len({cue.id for cue in originals}) == len(originals):
                    entry.source_cues = originals
                else:
                    entry.note = "이전 생성 이력의 원문 번호가 중복되어 줄을 안전하게 연결할 수 없습니다. 전체 재생성을 이용하세요."
            elif originals:
                entry.note = "원문이 보관돼 있지만 이전 생성 이력에는 분할 위치가 없습니다. 전체 재생성을 이용하세요."
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            entry.confirmed = False
            entry.origin = "출처 불명"
            entry.source_cues = []
            entry.metadata = {}
            entry.note = "생성 이력을 읽을 수 없습니다. 출처 불명으로 처리합니다."
    elif legacy:
        _legacy_source(entry, config, cancel_check)
    if len(entry.source_cues) != len(entry.cues):
        entry.source_cues = []
    if entry.confirmed:
        entry.tool_rows = set(range(len(entry.cues)))
    elif not entry.source_cues:
        entry.tool_rows = set()
    source_by_row = {i: c.text for i, c in enumerate(entry.source_cues)}
    korean = entry.metadata.get("target_language", "ko") == "ko"
    max_cps = config.get("subtitle.max_cps", 15)
    for i, cue in enumerate(entry.cues):
        source = source_by_row.get(i, "")
        found = [translation_issue(cue.text, source, entry.metadata.get("target_language", "ko"), glossary=glossary_for_row(entry, i))]
        if korean:
            found += [style_issue(cue.text, source, cue.end - cue.start, max_cps)]
        found = [text for text in found if text]
        if found:
            entry.issues.append((i, " · ".join(found)))
    return entry


def style_issue(text: str, source: str, duration: float, max_cps: float = 15) -> str | None:
    """길이·말투 점검. 의미는 보지 않고, 짧은 대사에 비해 길거나 반말 대사가 존댓말인 줄만 가린다."""
    size = len(re.sub(r"\s", "", text))
    short_source = 0 < len(re.sub(r"\s", "", source)) <= 6
    if size >= 12 and (size / max(duration, .1) > max_cps * 1.3 or (short_source and size >= 14)):
        return "자막이 너무 김"
    if source and is_stiff(source, text):
        return "말투가 딱딱함(반말 대사를 존댓말로)"
    return None


def annotation_fixes(entry: SubtitleEntry) -> dict[int, str]:
    """AI 없이 주석·해설만 걷어낸 줄. 걷어낸 뒤 번역 검사를 통과하는 줄만 돌려준다."""
    fixes = {}
    for i, cue in enumerate(entry.cues):
        source = entry.source_cues[i].text if entry.source_cues else ""
        cleaned = strip_annotations(cue.text, source)
        if cleaned != cue.text and not translation_issue(cleaned, source, entry.metadata.get("target_language", "ko")):
            fixes[i] = cleaned
    return fixes


def apply_changes(entry: SubtitleEntry, replacements: dict[int, str], *,
                  glossary_by_row: dict[int, dict[str, str]] | None = None) -> Path:
    if not entry.editable or not replacements:
        raise ValueError("적용할 변경이 없거나 읽기 전용 자막입니다.")
    if file_hash(entry.path) != entry.digest:
        raise ValueError("검사 후 파일이 바뀌었습니다. 다시 검사해 주세요.")
    raw = entry.raw
    newline = "\r\n" if "\r\n" in raw else "\n"
    for index in sorted(replacements, reverse=True):
        if not 0 <= index < len(entry.spans) or not isinstance(replacements[index], str) or not replacements[index].strip():
            raise ValueError("유효하지 않은 변경 항목입니다.")
        text = "\n".join(line.strip() for line in replacements[index].splitlines() if line.strip())
        if entry.path.suffix.lower() == ".ass":
            text = text.replace("{", "｛").replace("}", "｝").replace("\n", r"\N")
        elif entry.path.suffix.lower() == ".smi":
            text = html.escape(text).replace("\n", "<br>")
        else:
            text = text.replace("\n", newline)
        start, end = entry.spans[index]
        raw = raw[:start] + text + raw[end:]
    backup = entry.path.with_name(entry.path.name + ".backup-" + datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8])
    shutil.copy2(entry.path, backup)
    with tempfile.NamedTemporaryFile(dir=entry.path.parent, suffix=".subtitle.tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        temporary.write_bytes(raw.encode("utf-8-sig"))
        if file_hash(entry.path) != entry.digest:
            raise ValueError("적용 중 파일이 바뀌었습니다. 다시 검사해 주세요.")
        os.replace(temporary, entry.path)
    finally:
        temporary.unlink(missing_ok=True)
    if entry.confirmed and entry.metadata:
        metadata = dict(entry.metadata, output_sha256=file_hash(entry.path), version=1,
                        output_times=[[c.start, c.end] for c in entry.cues],
                        line_keys=[line_key(replacements.get(i, c.text)) for i, c in enumerate(entry.cues)])
        if glossary_by_row is not None and entry.source_cues:
            previous = metadata.get("glossary_by_row", {})
            row_glossaries = dict(previous) if isinstance(previous, dict) else {}
            for row in replacements:
                source = entry.source_cues[row].text
                glossary = glossary_by_row.get(row, glossary_for_row(entry, row))
                row_glossaries[str(row)] = {key: value for key, value in glossary.items() if key and key in source}
            metadata["glossary_by_row"] = row_glossaries
        try:
            _save_manifest(entry.path, metadata)
        except OSError:
            logger.exception("자막은 적용됐지만 생성 이력을 갱신하지 못했습니다: %s", entry.path)
    return backup


def auto_targets(entry: SubtitleEntry) -> tuple[list[int], int]:
    """'알아서 개선' 대상 줄(점검 필요 + 이 도구가 쓴 줄)과, 점검은 필요하지만 건드리지 않는 줄 수.
    직접 고친 줄이나 출처를 알 수 없는 줄은 점검에 걸려도 대상에서 뺀다."""
    flagged = [row for row, _ in entry.issues]
    mine = [row for row in flagged if row in entry.tool_rows]
    return mine, len(flagged) - len(mine)


def find_video(entry: SubtitleEntry) -> Path | None:
    """자막에 맞는 원본 영상을 알아서 찾는다. 생성 이력의 경로 → 같은 폴더에서 이름이 같거나 한쪽이 다른 쪽을 포함하는 영상(하나뿐일 때만)."""
    known = Path(str(entry.metadata.get("video", "")))
    if known.name and known.is_file():
        return known
    folder = entry.path.parent
    videos = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS]
    if known.name:
        moved = [p for p in videos if p.name == known.name]
        if moved:
            return moved[0]
    stem = re.sub(r"\.(?:ko|ja|en)$", "", entry.path.stem, flags=re.I).casefold()
    exact = [p for p in videos if p.stem.casefold() == stem]
    if len(exact) == 1:
        return exact[0]
    near = [p for p in videos if stem and (stem in p.stem.casefold() or p.stem.casefold() in stem)]
    return near[0] if len(near) == 1 else None


def recycle(path: Path) -> None:
    """파일을 휴지통으로 보낸다(Windows). 휴지통을 쓸 수 없으면 OSError. 다른 OS는 바로 지운다."""
    path = Path(path)
    if os.name != "nt":
        path.unlink()
        return
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p),
                    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    source = ctypes.create_unicode_buffer(str(path.resolve()) + "\0\0")
    op = SHFILEOPSTRUCTW(None, 3, ctypes.addressof(source), None, 0x40 | 0x10 | 0x4 | 0x400, False, None, None)  # DELETE, UNDO|NOCONFIRM|SILENT|NOERRORUI
    if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) or op.fAnyOperationsAborted or path.exists():
        raise OSError(f"휴지통으로 보내지 못했습니다: {path.name}")
