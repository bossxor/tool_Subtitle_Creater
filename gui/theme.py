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

# Pretendard 미설치 PC가 많아 Windows 기본 스택 유지. 설치돼 있으면 제목 계열에 우선.
FONT_STACK = "'Pretendard', 'Segoe UI', 'Malgun Gothic'"
APP_NAME = "Sori"
APP_TAGLINE = "로컬 자막 스튜디오"

LIGHT = {
    "bg": "#f1efeb", "surface": "#ffffff", "field": "#ffffff", "alt_row": "#ebe7e1",
    "border": "#c9c2b6", "field_border": "#6f685c", "text": "#141311", "muted": "#4d4840",
    "title": "#1c1915", "accent": "#a34f20", "accent_hover": "#863f16", "accent_soft": "#f0ddd0",
    "accent_text": "#6a320f", "chunk": "#b35c2a", "focus": "#a34f20",
    "danger": "#9a3224", "danger_soft": "#fbefeb", "hover": "#ebe6df", "disabled_text": "#7a746a",
    "disabled_bg": "#e5e1db", "scroll": "#a89f92",
    "hero_bg": "#12111a", "hero_title": "#ffffff", "hero_desc": "#ddd6cb", "eyebrow": "#e0b07a",
    "badge_bg": "#2f2b26", "badge_text": "#f2e4d4",
    "ok_fg": "#165a3a", "ok_bg": "#d9efe4", "fail_fg": "#922424", "fail_bg": "#f9ddd9",
    "warn_fg": "#7a4200", "warn_bg": "#fceec8", "info_fg": "#1f4570", "info_bg": "#dce8f5",
    "idle_fg": "#4d4840", "idle_bg": "#e8e5e0",
    "cap_min": "#7a4e00", "cap_max": "#146c32", "cap_close": "#b42318",
}

DARK = {
    "bg": "#0c0b0f", "surface": "#1a191f", "field": "#222128", "alt_row": "#1e1d24",
    "border": "#4a4652", "field_border": "#9a9286", "text": "#f5f2ec", "muted": "#c4bcb1",
    "title": "#fff8ef", "accent": "#e8985a", "accent_hover": "#f0ad78", "accent_soft": "#33261a",
    "accent_text": "#f6d0a8", "chunk": "#e8985a", "focus": "#e8985a",
    "danger": "#ffb0a2", "danger_soft": "#3a2321", "hover": "#2a2831", "disabled_text": "#8a847a",
    "disabled_bg": "#1c1b21", "scroll": "#6a6470",
    "hero_bg": "#101018", "hero_title": "#ffffff", "hero_desc": "#d6cfc4", "eyebrow": "#efb878",
    "badge_bg": "#2c2933", "badge_text": "#f5e6d4",
    "ok_fg": "#8febbc", "ok_bg": "#143b2b", "fail_fg": "#ffb0b0", "fail_bg": "#4a1f22",
    "warn_fg": "#f8d07a", "warn_bg": "#43330f", "info_fg": "#aed2f5", "info_bg": "#17304a",
    "idle_fg": "#c4bcb1", "idle_bg": "#2a2831",
    "cap_min": "#f0c14a", "cap_max": "#6ee7a0", "cap_close": "#ff8d82",
}

THEMES = {"light": LIGHT, "dark": DARK}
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


def build_stylesheet(mode: str = "light") -> str:
    t = THEMES[mode]
    primary_fg = "#1a120c" if mode == "dark" else "#ffffff"
    return f"""
QMainWindow, QWidget#root {{ background: {t['bg']}; }}
QWidget {{ font-family: {FONT_STACK}; font-size: 14px; color: {t['text']}; }}
QDialog, QMessageBox, QProgressDialog {{ background: {t['bg']}; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; padding: 5px 8px; font-size: 13px; }}
QWidget#hero {{ background: {t['hero_bg']}; border-radius: 14px; }}
QWidget#hero QLabel {{ background: transparent; }}
QLabel#heroTitle {{ color: {t['hero_title']}; font-size: 30px; font-weight: 800; letter-spacing: -0.3px; }}
QLabel#heroDescription {{ color: {t['hero_desc']}; font-size: 14px; }}
QLabel#badge {{ color: {t['badge_text']}; background: {t['badge_bg']}; border-radius: 8px; padding: 8px 12px; font-size: 13px; font-weight: 600; }}
QLabel#eyebrow {{ color: {t['eyebrow']}; font-size: 13px; font-weight: 700; }}
QPushButton#themeButton {{ background: {t['badge_bg']}; color: {t['badge_text']}; border: 1px solid {t['border']};
    border-radius: 8px; padding: 8px 12px; font-weight: 600; }}
QPushButton#themeButton:hover {{ border-color: {t['eyebrow']}; }}
QLabel#muted {{ color: {t['muted']}; font-size: 13px; }}
QLabel#emptyState {{ color: {t['muted']}; background: {t['field']}; border: 1px dashed {t['field_border']};
    border-radius: 10px; padding: 24px; font-size: 15px; }}
QGroupBox {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px;
    margin-top: 20px; padding: 16px 14px 14px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: 0px; padding: 0 5px;
    color: {t['title']}; font-size: 14px; font-weight: 800; }}
QScrollArea {{ border: none; background: transparent; }}
QWidget#settingsContent {{ background: transparent; }}
QListWidget, QPlainTextEdit, QTableWidget, QLineEdit {{ background: {t['field']};
    border: 1px solid {t['field_border']}; border-radius: 7px; padding: 7px;
    selection-background-color: {t['accent_soft']}; selection-color: {t['accent_text']}; font-size: 14px; }}
QLineEdit {{ border-color: {t['field_border']}; min-height: 24px; }}
QLineEdit:focus, QComboBox:focus, QListWidget:focus, QPlainTextEdit:focus, QTableWidget:focus {{
    border: 2px solid {t['focus']}; }}
QListWidget::item {{ padding: 9px; border-bottom: 1px solid {t['border']}; }}
QTableWidget {{ gridline-color: transparent; alternate-background-color: {t['alt_row']}; }}
QTableWidget::item {{ padding: 5px 9px; }}
QHeaderView::section {{ background: {t['accent_soft']}; border: none; padding: 9px 10px; color: {t['accent_text']};
    font-weight: 800; font-size: 13px; }}
QTabWidget::pane {{ border: none; background: {t['surface']}; }}
QTabBar::tab {{ background: {t['hover']}; color: {t['text']}; border-radius: 7px;
    padding: 9px 15px; margin: 0 4px 8px 0; font-weight: 600; }}
QTabBar::tab:hover {{ color: {t['accent_text']}; }}
QTabBar::tab:selected {{ background: {t['accent_soft']}; color: {t['accent_text']}; font-weight: 800; }}
QPushButton {{ background: {t['surface']}; border: 1px solid {t['field_border']}; border-radius: 8px;
    padding: 9px 14px; color: {t['text']}; font-weight: 600; }}
QPushButton:hover {{ background: {t['hover']}; border-color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['accent_soft']}; }}
QPushButton:focus {{ border: 2px solid {t['focus']}; padding: 8px 13px; }}
QPushButton:disabled {{ color: {t['disabled_text']}; background: {t['disabled_bg']}; border-color: {t['border']}; }}
QPushButton#primaryButton {{ background: {t['accent']}; border-color: {t['accent']};
    color: {primary_fg}; font-size: 16px; font-weight: 800; padding: 13px 18px; }}
QPushButton#primaryButton:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton#primaryButton:disabled {{ background: {t['disabled_bg']}; border-color: {t['border']}; color: {t['disabled_text']}; }}
QPushButton#dangerButton {{ color: {t['danger']}; border-color: {t['danger']}; }}
QPushButton#dangerButton:hover {{ background: {t['danger_soft']}; }}
QPushButton#dangerButton:disabled {{ color: {t['disabled_text']}; border-color: {t['border']}; }}
QComboBox {{ background: {t['field']}; border: 1px solid {t['field_border']}; border-radius: 7px;
    padding: 7px 10px; min-height: 26px; font-size: 14px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']};
    selection-background-color: {t['accent_soft']}; selection-color: {t['accent_text']}; }}
QCheckBox {{ spacing: 8px; padding: 4px 0; font-size: 14px; }}
QProgressBar {{ background: {t['accent_soft']}; border: 1px solid {t['border']}; border-radius: 8px;
    min-height: 20px; text-align: center; color: {t['text']}; font-weight: 800; }}
QProgressBar::chunk {{ background: {t['chunk']}; border-radius: 7px; }}
QLabel#counts {{ color: {t['accent_text']}; font-weight: 700; font-size: 14px; }}
QLabel#statusText {{ font-size: 15px; font-weight: 700; }}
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
"""


def build_palette(mode: str) -> QPalette:
    t = THEMES[mode]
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
    t = THEMES[mode]
    dark = ctypes.c_int(1 if mode == "dark" else 0)
    dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark), 4)  # DWMWA_USE_IMMERSIVE_DARK_MODE
    corner = ctypes.c_int(2)  # DWMWCP_ROUND
    dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)
    for attr, color in ((35, t["bg"]), (36, t["text"]), (34, t["border"])):
        val = ctypes.c_int(_colorref(color))
        dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4)


STYLE_SHEET = build_stylesheet("light")
