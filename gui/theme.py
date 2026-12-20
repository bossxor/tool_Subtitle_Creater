"""화면 색·글꼴 정의 (라이트/다크).

Sori 브랜드: 잉크 슬레이트 베이스 + 코퍼 액센트(스튜디오/자막 작업 톤).
색은 토큰으로만 정의하고 스타일시트·팔레트를 거기서 만든다. 대비는 WCAG 본문 4.5:1 이상.
상태(완료/실패 등)는 색만으로 구분하지 않고 글자("● 완료")를 함께 쓴다.
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

# 본문은 맑은 고딕: 화면용 힌팅이 있어 작은 글자가 또렷하고, 보통·굵게 두 굵기가 실제로 있다.
# Pretendard는 SemiBold/ExtraBold만 깔린 PC가 많아 본문에 쓰면 보통 글자까지 SemiBold로 그려지고
# 중간 굵기가 합성돼 번져 보였다. 그래서 큰 제목(800)에만 쓴다. 없으면 맑은 고딕으로 대체된다.
FONT_STACK = "'Malgun Gothic', 'Segoe UI'"
TITLE_FONT = "'Pretendard', 'Malgun Gothic'"
# 아이콘은 Windows 10/11에 기본으로 있는 MDL2 아이콘 글꼴을 쓴다. Fluent Icons는 일부 아이콘이
# 컬러 글리프라 테마 색으로 칠해지지 않아서 단색인 MDL2를 우선한다.
ICON_FONT = "Segoe MDL2 Assets"
ICON_FONT_FALLBACK = "Segoe Fluent Icons"
ICONS = {
    "video": "\uE714", "folder": "\uE8B7", "open": "\uE838", "select": "\uE8B3", "remove": "\uE738",
    "trash": "\uE74D", "edit": "\uE70F", "play": "\uE768", "stop": "\uE71A", "palette": "\uE790",
    "gear": "\uE713", "file": "\uE8E5", "check": "\uE930", "close": "\uE894", "bolt": "\uE945",
    "eraser": "\uE75C", "refresh": "\uE72C", "search": "\uE721",
}
APP_NAME = "Sori"
APP_TAGLINE = "로컬 자막 스튜디오"

LIGHT = {
    "bg": "#f6f5f2", "surface": "#ffffff", "field": "#ffffff", "alt_row": "#f9f7f4",
    "border": "#e4dfd7", "btn_border": "#cdc6ba", "field_border": "#8f887c", "text": "#1f1d1a", "muted": "#605a52",
    "title": "#15130f", "accent": "#a8501d", "accent_hover": "#8d4016", "accent_soft": "#f7e8dd",
    "accent_text": "#7a3912", "chunk": "#c0622b", "focus": "#a8501d",
    "danger": "#a32d1f", "danger_soft": "#fcefec", "hover": "#efece6", "disabled_text": "#8b857b",
    "disabled_bg": "#ece9e3", "scroll": "#c2bbb0",
    "hero_bg": "#f6f5f2", "hero_title": "#15130f", "hero_desc": "#605a52", "eyebrow": "#7a3912",
    "badge_bg": "#f7e8dd", "badge_text": "#7a3912",
    "ok_fg": "#165a3a", "ok_bg": "#d9efe4", "fail_fg": "#922424", "fail_bg": "#f9ddd9",
    "warn_fg": "#7a4200", "warn_bg": "#fceec8", "info_fg": "#1f4570", "info_bg": "#dce8f5",
    "idle_fg": "#4d4840", "idle_bg": "#e8e5e0",
    "cap_min": "#7a4e00", "cap_max": "#146c32", "cap_close": "#b42318",
}

DARK = {
    "bg": "#121115", "surface": "#1b1a1f", "field": "#232228", "alt_row": "#1f1e24",
    "border": "#2f2d36", "btn_border": "#47444f", "field_border": "#7d7769", "text": "#f1eee8", "muted": "#b8b1a6",
    "title": "#fff7ee", "accent": "#ee9d62", "accent_hover": "#f4b383", "accent_soft": "#3a2a1d",
    "accent_text": "#f8d3b0", "chunk": "#ee9d62", "focus": "#ee9d62",
    "danger": "#ffaa9b", "danger_soft": "#3a2220", "hover": "#2a2830", "disabled_text": "#7f7a71",
    "disabled_bg": "#1d1c22", "scroll": "#5b5663",
    "hero_bg": "#121115", "hero_title": "#fff7ee", "hero_desc": "#b8b1a6", "eyebrow": "#f8d3b0",
    "badge_bg": "#3a2a1d", "badge_text": "#f8d3b0",
    "ok_fg": "#8febbc", "ok_bg": "#143b2b", "fail_fg": "#ffb0b0", "fail_bg": "#4a1f22",
    "warn_fg": "#f8d07a", "warn_bg": "#43330f", "info_fg": "#aed2f5", "info_bg": "#17304a",
    "idle_fg": "#b8b1a6", "idle_bg": "#2a2831",
    "cap_min": "#f0c14a", "cap_max": "#6ee7a0", "cap_close": "#ff8d82",
}

THEMES = {"light": LIGHT, "dark": DARK}

# 강조색 프리셋: (이름, 라이트 (accent, hover, soft, text), 다크 (...)).
# 모두 흰/검정 글자 대비 5:1 이상, 강조 글자/연한 배경 6.5:1 이상으로 맞췄다.
ACCENTS = {
    "copper": ("주황", ("#a8501d", "#8d4016", "#f7e8dd", "#7a3912"), ("#ee9d62", "#f4b383", "#3a2a1d", "#f8d3b0")),
    "blue": ("파랑", ("#1d5fb8", "#174d96", "#e3edfa", "#174a8c"), ("#7fb2f0", "#a3c8f5", "#1b2c45", "#cfe2fa")),
    "green": ("초록", ("#1d7748", "#17603a", "#dff2e7", "#165c37"), ("#6fd3a0", "#94e0b9", "#163626", "#c4f0d8")),
    "purple": ("보라", ("#6a3fb5", "#573293", "#eee7fa", "#55308f"), ("#b59af0", "#cbb7f5", "#2c2142", "#e2d6fa")),
    "pink": ("분홍", ("#b3306b", "#952657", "#fae4ee", "#8f2556"), ("#f292bd", "#f6b0cf", "#42192c", "#fbd3e5")),
}
# 글꼴 후보: 설치돼 있고 보통 굵기가 실제로 있는 것만 고를 수 있게 보여준다(없는 굵기는 번져 보인다).
FONT_CHOICES = [
    ("맑은 고딕 (기본)", "Malgun Gothic"), ("Noto Sans KR", "Noto Sans KR"), ("나눔고딕", "NanumGothic"),
    ("나눔바른고딕", "NanumBarunGothic"), ("Pretendard", "Pretendard"), ("SUIT", "SUIT"),
    ("IBM Plex Sans KR", "IBM Plex Sans KR"), ("한컴 고딕", "Hancom Gothic"), ("함초롬돋움", "함초롬돋움"),
    ("한컴 산뜻돋움", "Han Santteut Dotum"),
]
SCALES = [("작게", 0.93), ("보통", 1.0), ("크게", 1.13), ("아주 크게", 1.27)]
_prefs = {"accent": "copper", "font": "Malgun Gothic", "scale": 1.0}


def set_preferences(accent: str | None = None, font: str | None = None, scale: float | None = None) -> None:
    if accent in ACCENTS:
        _prefs["accent"] = accent
    if font:
        _prefs["font"] = font
    if scale:
        _prefs["scale"] = float(scale)


def preferences() -> dict:
    return dict(_prefs)


def available_fonts() -> list[tuple[str, str]]:
    from PySide6.QtGui import QFontDatabase

    families = set(QFontDatabase.families())
    out = []
    for label, family in FONT_CHOICES:
        if family in families and any(s in ("Regular", "Normal", "Medium") for s in QFontDatabase.styles(family)):
            out.append((label, family))
    return out or FONT_CHOICES[:1]


def tokens(mode: str) -> dict:
    t = dict(THEMES[mode])
    light, dark = ACCENTS[_prefs["accent"]][1:]
    accent, hover, soft, text = light if mode == "light" else dark
    t.update(accent=accent, accent_hover=hover, accent_soft=soft, accent_text=text, chunk=accent, focus=accent,
             badge_bg=soft, badge_text=text, eyebrow=text)
    return t


def icon_family() -> str:
    from PySide6.QtGui import QFontDatabase

    return ICON_FONT if ICON_FONT in QFontDatabase.families() else ICON_FONT_FALLBACK


def glyph_icon(glyph: str, color: str, size: int = 20):
    """아이콘 글꼴(Windows 기본 Segoe 아이콘)의 글자 하나를 테마 색 아이콘으로 만든다. 추가 이미지 파일이 필요 없다."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QFont, QFontDatabase, QIcon, QPainter, QPixmap

    family = icon_family()
    ratio = 2
    pix = QPixmap(size * ratio, size * ratio)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont(family)
    font.setPixelSize(int(size * ratio * 0.8))
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(QRectF(0, 0, size * ratio, size * ratio), Qt.AlignCenter, glyph)
    painter.end()
    pix.setDevicePixelRatio(ratio)
    return QIcon(pix)
MODE_LABELS = {"auto": "자동", "light": "라이트", "dark": "다크"}
MODE_ORDER = ("auto", "light", "dark")

STATUS_STYLE = {
    "완료": ("● 완료", "ok"),
    "일부 미번역": ("● 일부 미번역", "warn"),
    "검토 필요": ("● 검토 필요", "warn"),
    "실패": ("● 실패", "fail"),
    "취소됨": ("● 취소됨", "warn"),
    "대기": ("● 대기", "warn"),
    "대기열 추가": ("● 대기열", "info"),
    "변경 없음": ("● 변경 없음", "idle"),
}


def system_prefers_dark() -> bool:
    try:
        return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    except Exception:  # noqa: BLE001
        return False


def resolve_mode(pref: str) -> str:
    if pref == "dark":
        return "dark"
    if pref == "light":
        return "light"
    return "dark" if system_prefers_dark() else "light"


def status_colors(mode: str, kind: str) -> tuple[QColor, QColor]:
    t = THEMES[mode]
    return QColor(t[f"{kind}_fg"]), QColor(t[f"{kind}_bg"])


def _chevron(mode: str) -> str:
    """콤보박스 화살표 이미지(작은 PNG)를 만들어 경로를 돌려준다. 스타일시트로 칸을 꾸미면 기본 화살표가 사라지기 때문."""
    import tempfile
    from pathlib import Path

    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPainter, QPen, QPixmap

    path = Path(tempfile.gettempdir()) / "sori_ui" / f"chevron_{mode}.png"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        pix = QPixmap(24, 16)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        pen = QPen(QColor(THEMES[mode]["muted"]), 2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(5, 4.5), QPointF(12, 11), QPointF(19, 4.5)])
        painter.end()
        pix.save(str(path), "PNG")
    return path.as_posix()


def build_stylesheet(mode: str = "light") -> str:
    import re

    t = tokens(mode)
    family = _prefs["font"]
    font_stack = FONT_STACK if family == "Malgun Gothic" else f"'{family}', {FONT_STACK}"
    title_font = TITLE_FONT if family == "Malgun Gothic" else font_stack
    scale = _prefs["scale"]
    css = _stylesheet(t, mode, font_stack, title_font)
    # 글자 크기 설정: 모든 px 글자 크기를 같은 비율로 키운다.
    return re.sub(r"font-size: (\d+)px", lambda m: f"font-size: {round(int(m.group(1)) * scale)}px", css)


def _stylesheet(t: dict, mode: str, FONT_STACK: str, TITLE_FONT: str) -> str:
    chevron = _chevron(mode) if QApplication.instance() is not None else ""
    primary_fg = "#1a120c" if mode == "dark" else "#ffffff"
    return f"""
QMainWindow, QWidget#root {{ background: {t['bg']}; }}
QWidget {{ font-family: {FONT_STACK}; font-size: 15px; font-weight: 400; color: {t['text']}; }}
QDialog, QMessageBox, QProgressDialog {{ background: {t['bg']}; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['btn_border']}; padding: 6px 9px; font-size: 13px; }}
QWidget#hero {{ background: transparent; }}
QWidget#hero QLabel {{ background: transparent; }}
QLabel#heroTitle {{ font-family: {TITLE_FONT}; color: {t['hero_title']}; font-size: 28px; font-weight: 800; letter-spacing: -0.4px; }}
QLabel#heroDescription {{ color: {t['hero_desc']}; font-size: 14px; }}
QLabel#badge {{ color: {t['badge_text']}; background: {t['badge_bg']}; border-radius: 13px; padding: 6px 13px; font-size: 13px; font-weight: 600; }}
QLabel#eyebrow {{ color: {t['eyebrow']}; font-size: 12px; font-weight: 700; }}
QPushButton#themeButton {{ background: transparent; color: {t['text']}; border: 1px solid {t['btn_border']};
    border-radius: 10px; padding: 7px 13px; font-weight: 500; font-size: 14px; }}
QPushButton#themeButton:hover {{ background: {t['hover']}; border-color: {t['accent']}; }}
QLabel#dialogTitle {{ font-family: {TITLE_FONT}; color: {t['title']}; font-size: 22px; font-weight: 800; }}
QLabel#muted {{ color: {t['muted']}; font-size: 14px; }}
QLabel#emptyState {{ color: {t['muted']}; background: {t['alt_row']}; border: 1px dashed {t['btn_border']};
    border-radius: 12px; padding: 22px; font-size: 15px; }}
QGroupBox {{ font-weight: 700; background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 14px;
    margin-top: 28px; padding: 20px 18px 18px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 4px; top: 0px; padding: 0 2px;
    color: {t['title']}; font-size: 17px; font-weight: 700; }}
QScrollArea {{ border: none; background: transparent; }}
QWidget#settingsContent {{ background: transparent; }}
QListWidget, QPlainTextEdit, QTableWidget, QLineEdit {{ background: {t['field']};
    border: 1px solid {t['field_border']}; border-radius: 10px; padding: 8px 10px;
    selection-background-color: {t['accent_soft']}; selection-color: {t['title']}; font-size: 15px; }}
QLineEdit {{ min-height: 22px; }}
QLineEdit:focus, QComboBox:focus, QListWidget:focus, QPlainTextEdit:focus, QTableWidget:focus {{
    border: 2px solid {t['focus']}; }}
QListWidget::item {{ padding: 10px 8px; border-bottom: 1px solid {t['border']}; }}
QTableWidget {{ gridline-color: transparent; alternate-background-color: {t['alt_row']}; }}
QTableWidget::item {{ padding: 6px 10px; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; border: none; border-bottom: 1px solid {t['border']}; padding: 9px 10px;
    color: {t['muted']}; font-weight: 600; font-size: 13px; }}
QTabWidget::pane {{ border: none; background: transparent; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; border-radius: 9px;
    padding: 8px 15px; margin: 0 4px 10px 0; font-weight: 600; }}
QTabBar::tab:hover {{ background: {t['hover']}; color: {t['text']}; }}
QTabBar::tab:selected {{ background: {t['accent_soft']}; color: {t['accent_text']}; font-weight: 700; }}
QPushButton {{ background: {t['surface']}; border: 1px solid {t['btn_border']}; border-radius: 10px;
    padding: 9px 16px; color: {t['text']}; font-weight: 500; }}
QPushButton:hover {{ background: {t['hover']}; border-color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['accent_soft']}; }}
QPushButton:focus {{ border: 2px solid {t['focus']}; padding: 8px 15px; }}
QPushButton:disabled {{ color: {t['disabled_text']}; background: {t['disabled_bg']}; border-color: {t['border']}; }}
QPushButton:checked {{ background: {t['accent_soft']}; color: {t['accent_text']}; border-color: {t['accent']}; }}
QPushButton#accentButton {{ background: {t['accent_soft']}; border-color: {t['accent']}; color: {t['accent_text']}; font-weight: 700; }}
QPushButton#accentButton:hover {{ background: {t['accent']}; color: {primary_fg}; }}
QPushButton#ghostButton {{ background: transparent; border: none; color: {t['accent_text']}; padding: 7px 8px; font-weight: 400; }}
QPushButton#ghostButton:hover {{ background: {t['hover']}; }}
QPushButton#ghostButton:disabled {{ background: transparent; color: {t['disabled_text']}; }}
QPushButton#primaryButton {{ background: {t['accent']}; border-color: {t['accent']};
    color: {primary_fg}; font-size: 16px; font-weight: 700; padding: 10px 20px; }}
QPushButton#primaryButton:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton#primaryButton:disabled {{ background: {t['disabled_bg']}; border-color: {t['border']}; color: {t['disabled_text']}; }}
QPushButton#dangerButton {{ color: {t['danger']}; border-color: {t['danger']}; }}
QPushButton#dangerButton:hover {{ background: {t['danger_soft']}; }}
QPushButton#dangerButton:disabled {{ color: {t['disabled_text']}; border-color: {t['border']}; }}
QComboBox {{ background: {t['field']}; border: 1px solid {t['field_border']}; border-radius: 10px;
    padding: 7px 12px; min-height: 24px; font-size: 15px; }}
QComboBox::drop-down {{ border: none; width: 30px; subcontrol-origin: padding; subcontrol-position: center right; }}
QComboBox::down-arrow {{ image: url({chevron}); width: 12px; height: 8px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['btn_border']};
    selection-background-color: {t['accent_soft']}; selection-color: {t['title']}; }}
QCheckBox {{ spacing: 9px; padding: 4px 0; font-size: 15px; }}
QProgressBar {{ background: {t['accent_soft']}; border: none; border-radius: 9px;
    min-height: 18px; text-align: center; color: {t['title']}; font-weight: 700; font-size: 13px; }}
QProgressBar::chunk {{ background: {t['chunk']}; border-radius: 9px; }}
QLabel#counts {{ color: {t['accent_text']}; font-weight: 600; font-size: 14px; }}
QLabel#statusText {{ font-size: 17px; font-weight: 700; color: {t['title']}; }}
QLabel#timeLabel {{ color: {t['muted']}; font-size: 14px; padding: 2px 0 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QSplitter::handle {{ background: transparent; width: 14px; }}
QWidget#captionBar {{ background: {t['bg']}; border-bottom: 1px solid {t['border']}; }}
QWidget#captionBar QLabel {{ background: transparent; }}
QLabel#captionTitle {{ color: {t['muted']}; font-size: 13px; font-weight: 600; }}
QPushButton#captionMin, QPushButton#captionMax, QPushButton#captionClose {{
    background: transparent; border: none; border-radius: 0; padding: 0; margin: 0;
    min-width: 46px; max-width: 46px; min-height: 40px; max-height: 40px;
    font-family: "Segoe Fluent Icons", "Segoe MDL2 Assets"; font-size: 11px; font-weight: 400; }}
QPushButton#captionMin {{ color: {t['cap_min']}; }}
QPushButton#captionMax {{ color: {t['cap_max']}; }}
QPushButton#captionClose {{ color: {t['cap_close']}; }}
QPushButton#captionMin:hover {{ background: #e0a100; color: #1a120c; }}
QPushButton#captionMax:hover {{ background: #146c32; color: #ffffff; }}
QPushButton#captionClose:hover {{ background: #d92d20; color: #ffffff; }}
QPushButton#captionMin:pressed {{ background: #c48d00; }}
QPushButton#captionMax:pressed {{ background: #187332; }}
QPushButton#captionClose:pressed {{ background: #b42318; }}
QLabel#readyHint {{ color: {t['muted']}; font-size: 14px; padding: 2px 2px 0; }}
QLabel#readyHint[ready="true"] {{ color: {t['ok_fg']}; font-weight: 700; }}
QLabel#sectionHint {{ color: {t['muted']}; font-size: 13px; }}
QLabel#guide {{ color: {t['muted']}; background: {t['alt_row']}; border: 1px dashed {t['btn_border']};
    border-radius: 12px; padding: 18px 20px; font-size: 15px; }}
QPushButton#linkButton {{ background: transparent; border: none; color: {t['accent_text']}; padding: 4px 2px;
    font-weight: 600; text-align: left; }}
QPushButton#linkButton:hover {{ text-decoration: underline; }}
"""


def build_palette(mode: str) -> QPalette:
    t = tokens(mode)
    p = QPalette()
    roles = {
        QPalette.Window: t["bg"], QPalette.WindowText: t["text"], QPalette.Base: t["field"],
        QPalette.AlternateBase: t["alt_row"], QPalette.Text: t["text"], QPalette.Button: t["surface"],
        QPalette.ButtonText: t["text"], QPalette.ToolTipBase: t["surface"], QPalette.ToolTipText: t["text"],
        QPalette.Highlight: t["accent"], QPalette.HighlightedText: "#1a120c" if mode == "dark" else "#ffffff",
        QPalette.PlaceholderText: t["muted"], QPalette.Link: t["accent_text"], QPalette.BrightText: "#ffffff",
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(t["disabled_text"]))
    return p


def apply_theme(mode: str) -> None:
    app = QApplication.instance()
    if app is None:
        return
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    app.setPalette(build_palette(mode))
    app.setStyleSheet(build_stylesheet(mode))


def _colorref(hex_color: str) -> int:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def sync_win_caption(widget, mode: str) -> None:
    """대화상자 등 네이티브 제목 표시줄을 앱 테마 색으로 맞춘다. 메인 창 버튼은 따로 그린다."""
    if sys.platform != "win32":
        return
    import ctypes

    hwnd = int(widget.winId())
    if not hwnd:
        return
    dwm = ctypes.windll.dwmapi
    dwm.DwmSetWindowAttribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
    dwm.DwmSetWindowAttribute.restype = ctypes.c_long
    t = tokens(mode)
    dark = ctypes.c_int(1 if mode == "dark" else 0)
    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)  # DWMWA_USE_IMMERSIVE_DARK_MODE
    corner = ctypes.c_int(2)  # DWMWCP_ROUND
    dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)
    for attr, color in ((35, t["bg"]), (36, t["text"]), (34, t["border"])):
        val = ctypes.c_int(_colorref(color))
        dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4)


STYLE_SHEET = build_stylesheet("light")
