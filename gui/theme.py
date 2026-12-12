"""화면 색·글꼴 정의 (라이트/다크).

Sori 브랜드: 잉크 슬레이트 베이스 + 코퍼 액센트(스튜디오/자막 작업 톤).
색은 토큰으로만 정의하고 스타일시트·팔레트를 거기서 만든다. 대비는 WCAG 본문 4.5:1 이상.
상태(완료/실패 등)는 색만으로 구분하지 않고 글자("● 완료")를 함께 쓴다.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication

# Pretendard 미설치 PC가 많아 Windows 기본 스택 유지. 설치돼 있으면 제목 계열에 우선.
FONT_STACK = "'Pretendard', 'Segoe UI', 'Malgun Gothic'"
APP_NAME = "Sori"
APP_TAGLINE = "로컬 자막 스튜디오"

LIGHT = {
    "bg": "#f3f2f0", "surface": "#ffffff", "field": "#faf9f7", "alt_row": "#f0eeea",
    "border": "#ddd8d0", "field_border": "#8a8378", "text": "#1a1917", "muted": "#6a655c",
    "title": "#2a2620", "accent": "#b35c2a", "accent_hover": "#94491f", "accent_soft": "#f3e4d8",
    "accent_text": "#7a3b16", "chunk": "#c4783a", "focus": "#b35c2a",
    "danger": "#a33b2a", "danger_soft": "#fbefeb", "hover": "#f0ebe4", "disabled_text": "#8f8a82",
    "disabled_bg": "#ebe8e3", "scroll": "#c4bdb2",
    "hero_bg": "#16151a", "hero_title": "#f7f4ef", "hero_desc": "#c8c2b8", "eyebrow": "#d4a574",
    "badge_bg": "#2a2723", "badge_text": "#e8d5c4",
    "ok_fg": "#1f6b45", "ok_bg": "#e4f2ea", "fail_fg": "#a12c2c", "fail_bg": "#fbe6e3",
    "warn_fg": "#8a4b00", "warn_bg": "#fdf0d0", "info_fg": "#2a4f78", "info_bg": "#e4edf6",
    "idle_fg": "#6a655c", "idle_bg": "#eceae6",
}

DARK = {
    "bg": "#0e0d10", "surface": "#18171c", "field": "#1f1e24", "alt_row": "#1c1b21",
    "border": "#322f38", "field_border": "#7a7368", "text": "#efece6", "muted": "#a39c92",
    "title": "#f0e6d8", "accent": "#e08a4f", "accent_hover": "#f0a06a", "accent_soft": "#2c2218",
    "accent_text": "#f0c49a", "chunk": "#e08a4f", "focus": "#e08a4f",
    "danger": "#ff9b8a", "danger_soft": "#3a2321", "hover": "#242229", "disabled_text": "#736e66",
    "disabled_bg": "#1a191e", "scroll": "#4a4550",
    "hero_bg": "#12111a", "hero_title": "#f7f4ef", "hero_desc": "#b8b2a8", "eyebrow": "#e0a86a",
    "badge_bg": "#25232c", "badge_text": "#ead7c4",
    "ok_fg": "#7fe0b0", "ok_bg": "#143b2b", "fail_fg": "#ff9e9e", "fail_bg": "#4a1f22",
    "warn_fg": "#f5c86b", "warn_bg": "#43330f", "info_fg": "#9cc7f0", "info_bg": "#17304a",
    "idle_fg": "#a39c92", "idle_bg": "#242229",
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
QWidget {{ font-family: {FONT_STACK}; font-size: 13px; color: {t['text']}; }}
QDialog, QMessageBox, QProgressDialog {{ background: {t['bg']}; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; padding: 4px 6px; }}
QWidget#hero {{ background: {t['hero_bg']}; border-radius: 14px; }}
QWidget#hero QLabel {{ background: transparent; }}
QLabel#heroTitle {{ color: {t['hero_title']}; font-size: 28px; font-weight: 800; letter-spacing: -0.4px; }}
QLabel#heroDescription {{ color: {t['hero_desc']}; font-size: 13px; }}
QLabel#badge {{ color: {t['badge_text']}; background: {t['badge_bg']}; border-radius: 8px; padding: 7px 12px; }}
QLabel#eyebrow {{ color: {t['eyebrow']}; font-size: 12px; font-weight: 700; }}
QPushButton#themeButton {{ background: {t['badge_bg']}; color: {t['badge_text']}; border: 1px solid transparent;
    border-radius: 8px; padding: 7px 12px; }}
QPushButton#themeButton:hover {{ border-color: {t['eyebrow']}; }}
QLabel#muted {{ color: {t['muted']}; }}
QLabel#emptyState {{ color: {t['muted']}; background: {t['field']}; border: 1px dashed {t['field_border']};
    border-radius: 10px; padding: 22px; font-size: 14px; }}
QGroupBox {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: 10px;
    margin-top: 18px; padding: 14px 12px 12px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; top: 0px; padding: 0 4px;
    color: {t['title']}; font-size: 13px; font-weight: 700; }}
QScrollArea {{ border: none; background: transparent; }}
QWidget#settingsContent {{ background: transparent; }}
QListWidget, QPlainTextEdit, QTableWidget, QLineEdit {{ background: {t['field']};
    border: 1px solid {t['border']}; border-radius: 7px; padding: 6px;
    selection-background-color: {t['accent_soft']}; selection-color: {t['accent_text']}; }}
QLineEdit {{ border-color: {t['field_border']}; }}
QLineEdit:focus, QComboBox:focus, QListWidget:focus, QPlainTextEdit:focus, QTableWidget:focus {{
    border: 2px solid {t['focus']}; }}
QListWidget::item {{ padding: 8px; border-bottom: 1px solid {t['border']}; }}
QTableWidget {{ gridline-color: transparent; alternate-background-color: {t['alt_row']}; }}
QTableWidget::item {{ padding: 4px 8px; }}
QHeaderView::section {{ background: {t['accent_soft']}; border: none; padding: 8px 10px; color: {t['accent_text']};
    font-weight: 700; }}
QTabWidget::pane {{ border: none; background: {t['surface']}; }}
QTabBar::tab {{ background: {t['hover']}; color: {t['muted']}; border-radius: 7px;
    padding: 8px 14px; margin: 0 4px 8px 0; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
QTabBar::tab:selected {{ background: {t['accent_soft']}; color: {t['accent_text']}; font-weight: 700; }}
QPushButton {{ background: {t['surface']}; border: 1px solid {t['field_border']}; border-radius: 8px;
    padding: 8px 13px; color: {t['text']}; }}
QPushButton:hover {{ background: {t['hover']}; border-color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['accent_soft']}; }}
QPushButton:focus {{ border: 2px solid {t['focus']}; padding: 7px 12px; }}
QPushButton:disabled {{ color: {t['disabled_text']}; background: {t['disabled_bg']}; border-color: {t['border']}; }}
QPushButton#primaryButton {{ background: {t['accent']}; border-color: {t['accent']};
    color: {primary_fg}; font-size: 15px; font-weight: 700; padding: 12px 18px; }}
QPushButton#primaryButton:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton#primaryButton:disabled {{ background: {t['disabled_bg']}; border-color: {t['border']}; color: {t['disabled_text']}; }}
QPushButton#dangerButton {{ color: {t['danger']}; border-color: {t['danger']}; }}
QPushButton#dangerButton:hover {{ background: {t['danger_soft']}; }}
QPushButton#dangerButton:disabled {{ color: {t['disabled_text']}; border-color: {t['border']}; }}
QComboBox {{ background: {t['field']}; border: 1px solid {t['field_border']}; border-radius: 7px;
    padding: 6px 10px; min-height: 22px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; color: {t['text']};
    selection-background-color: {t['accent_soft']}; selection-color: {t['accent_text']}; }}
QCheckBox {{ spacing: 8px; padding: 3px 0; }}
QProgressBar {{ background: {t['accent_soft']}; border: none; border-radius: 8px;
    min-height: 18px; text-align: center; color: {t['text']}; font-weight: 700; }}
QProgressBar::chunk {{ background: {t['chunk']}; border-radius: 8px; }}
QLabel#counts {{ color: {t['accent_text']}; font-weight: 600; }}
QLabel#statusText {{ font-size: 14px; font-weight: 600; }}
QLabel#timeLabel {{ color: {t['muted']}; font-size: 13px; padding: 2px 0 4px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QSplitter::handle {{ background: transparent; width: 14px; }}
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


STYLE_SHEET = build_stylesheet("light")
