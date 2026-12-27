"""Sori 메인 창.

영상 다중 선택 + 출력 폴더 지정 + 옵션 설정 후 실행하면 core.pipeline.run_batch가
백그라운드 스레드(worker.PipelineWorker)에서 돌아가고, 진행 상황은 로그창에 표시된다.
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QEventLoop, QObject, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QBrush, QColor, QCursor, QDesktopServices, QDragEnterEvent, QDropEvent, QFont,
                           QGuiApplication, QIcon, QPixmap)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.config import ROOT as APP_ROOT, Config, DEFAULT_CONFIG_PATH
from core.errors import OutputCollisionError
from core.pipeline import predict_output_paths
from core.setup_assets import list_missing, TRANSLATE_BEST_FILE, TRANSLATE_PLAMO_FILE
from core.worklog import LOG_FILENAME
from gui.asset_worker import AssetDownloadWorker
from gui.folder_worker import FolderCleanupWorker
from gui.folder_picker import FolderPickerDialog, VIDEO_EXTENSIONS
from gui.progress_model import EtaEstimator, StageTracker, format_duration, format_remaining
from gui.worker import PipelineWorker

from gui.theme import (
    add_card_shadow,
    default_font,
    ACCENTS,
    ICONS,
    SCALES,
    available_fonts,
    glyph_icon,
    icon_family,
    preferences,
    set_preferences,
    tokens,
    APP_NAME,
    APP_TAGLINE,
    MODE_LABELS,
    MODE_ORDER,
    STATUS_STYLE,
    apply_theme,
    resolve_mode,
    status_colors,
    sync_win_caption,
)

# 창 버튼은 오른쪽(Windows 위치). 색만 신호등: 최소화 노랑, 최대화 초록, 닫기 빨강.
_CAP_MIN, _CAP_MAX, _CAP_RESTORE, _CAP_CLOSE = "\uE921", "\uE922", "\uE923", "\uE8BB"
_WM_NCCALCSIZE, _WM_NCHITTEST, _WM_GETMINMAXINFO = 0x0083, 0x0084, 0x0024
_HTCLIENT, _HTCAPTION = 1, 2
_HTLEFT, _HTRIGHT, _HTTOP = 10, 11, 12
_HTTOPLEFT, _HTTOPRIGHT = 13, 14
_HTBOTTOM, _HTBOTTOMLEFT, _HTBOTTOMRIGHT = 15, 16, 17
_RESIZE = 6

# 진행 메시지 형식: "[단계 k/N] 파일명" (core/pipeline.py, core/folder_scan.py 에서 만든다)

class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_uint64),
        ("lParam", ctypes.c_int64),
        ("time", ctypes.c_ulong),
        ("pt", _POINT),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _WINDOWPOS(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p), ("hwndInsertAfter", ctypes.c_void_p),
        ("x", ctypes.c_int), ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int),
        ("flags", ctypes.c_uint),
    ]


class _NCCALCSIZE_PARAMS(ctypes.Structure):
    _fields_ = [("rgrc", _RECT * 3), ("lppos", ctypes.POINTER(_WINDOWPOS))]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", ctypes.c_ulong)]


class _MINMAXINFO(ctypes.Structure):
    _fields_ = [
        ("ptReserved", _POINT), ("ptMaxSize", _POINT), ("ptMaxPosition", _POINT),
        ("ptMinTrackSize", _POINT), ("ptMaxTrackSize", _POINT),
    ]


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint), ("flags", ctypes.c_uint), ("showCmd", ctypes.c_uint),
        ("ptMinPosition", _POINT), ("ptMaxPosition", _POINT), ("rcNormalPosition", _RECT),
    ]


def _monitor_work(hwnd: int):
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.MonitorFromWindow.restype = ctypes.c_void_p
    user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetMonitorInfoW.restype = ctypes.c_int
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    monitor = user32.MonitorFromWindow(hwnd, 2)
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    return info


def _fit_max_track(hwnd: int, lparam: int) -> None:
    info = _monitor_work(hwnd)
    if info is None:
        return
    work, mon = info.rcWork, info.rcMonitor
    bounds = _MINMAXINFO.from_address(lparam)
    bounds.ptMaxPosition.x = work.left - mon.left
    bounds.ptMaxPosition.y = work.top - mon.top
    bounds.ptMaxSize.x = work.right - work.left
    bounds.ptMaxSize.y = work.bottom - work.top
    bounds.ptMaxTrackSize.x = bounds.ptMaxSize.x
    bounds.ptMaxTrackSize.y = bounds.ptMaxSize.y


def _fit_maximized_client(hwnd: int, lparam: int) -> None:
    user32 = ctypes.windll.user32
    user32.GetWindowPlacement.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.GetWindowPlacement.restype = ctypes.c_int
    placement = _WINDOWPLACEMENT()
    placement.length = ctypes.sizeof(placement)
    if not user32.GetWindowPlacement(hwnd, ctypes.byref(placement)) or placement.showCmd != 3:
        return
    info = _monitor_work(hwnd)
    if info is None:
        return
    params = ctypes.cast(lparam, ctypes.POINTER(_NCCALCSIZE_PARAMS)).contents
    work = info.rcWork
    params.rgrc[0].left = work.left
    params.rgrc[0].top = work.top
    params.rgrc[0].right = work.right
    params.rgrc[0].bottom = work.bottom


class _WinCaptionFilter(QObject):
    """나중에 뜨는 대화상자 제목 표시줄도 같은 테마 색을 쓰게 한다."""

    def __init__(self, window: MainWindow):
        super().__init__(window)
        self._window = window

    def eventFilter(self, obj, event):
        if (
            event.type() == QEvent.Type.Show
            and isinstance(obj, QWidget)
            and obj.isWindow()
            and not (obj.windowFlags() & (Qt.WindowType.ToolTip | Qt.WindowType.Popup))
        ):
            sync_win_caption(obj, self._window._theme_mode)
        return False

LANGUAGES = [
    ("일본어", "ja"),
    ("한국어", "ko"),
    ("영어", "en"),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} — {APP_TAGLINE}")
        self.resize(1240, 840)
        self.setMinimumSize(980, 640)
        self.setAcceptDrops(True)
        icon_path = APP_ROOT / "assets" / "sori.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self._settings = QSettings("Sori", "Sori")
        pref = str(self._settings.value("theme", "auto"))
        self._theme_pref = pref if pref in MODE_ORDER else "auto"
        self._theme_mode = "light"
        set_preferences(
            accent=str(self._settings.value("accent", "copper")),
            font=str(self._settings.value("font", default_font())),
            scale=float(self._settings.value("scale", 1.0) or 1.0),
        )
        self._icon_buttons: list[tuple[QPushButton, str, str]] = []
        self._result_rows: list[tuple[str, str, str, str]] = []

        self._close_pending = False
        self.worker: PipelineWorker | None = None
        self.tracker = StageTracker()
        self._t0 = 0.0
        self._clock_dialog = None  # 폴더 정리 중에는 진행 다이얼로그에도 시간을 보여준다
        self._current_videos: list[str] = []

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._caption = self._build_caption()
        layout.addWidget(self._caption)

        body = QWidget()
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(22, 14, 22, 20)
        body_layout.setSpacing(14)
        layout.addWidget(body, 1)
        layout = body_layout

        hero = QWidget()
        hero.setObjectName("hero")
        hero_layout = QHBoxLayout(hero)
        hero_layout.setContentsMargins(4, 0, 4, 2)
        intro = QVBoxLayout()
        intro.setSpacing(0)
        title = QLabel(APP_NAME)
        title.setObjectName("heroTitle")
        description = QLabel("영상을 넣고 시작만 누르면 자막이 만들어져요. 인터넷 없이 내 컴퓨터에서.")
        description.setObjectName("heroDescription")
        intro.addWidget(title)
        intro.addWidget(description)
        hero_layout.addLayout(intro)
        hero_layout.addStretch()
        self.theme_btn = QPushButton("화면 설정")
        self.theme_btn.setObjectName("themeButton")
        self.theme_btn.setCursor(Qt.PointingHandCursor)
        self.theme_btn.setToolTip("밝기(라이트/다크), 색상, 글꼴, 글자 크기를 바꿉니다.")
        self.theme_btn.clicked.connect(self._open_appearance)
        self._set_icon(self.theme_btn, "palette")
        hero_layout.addWidget(self.theme_btn)
        layout.addWidget(hero)

        workspace = QSplitter(Qt.Horizontal)
        settings_panel = QWidget()
        settings_layout = QVBoxLayout(settings_panel)
        settings_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("settingsContent")
        self.settings_content = content
        cards = QVBoxLayout(content)
        cards.setContentsMargins(0, 0, 8, 0)
        cards.setSpacing(6)
        self.file_section = self._build_file_section()
        self.output_section = self._build_output_section()
        self.options_section = self._build_options_section()
        cards.addWidget(self.file_section)
        cards.addWidget(self.output_section)
        cards.addWidget(self.options_section)
        cards.addStretch()
        scroll.setWidget(content)
        settings_layout.addWidget(scroll)
        settings_layout.addLayout(self._build_action_section())
        workspace.addWidget(settings_panel)
        workspace.addWidget(self._build_progress_section())
        workspace.setChildrenCollapsible(False)
        workspace.setSizes([590, 650])
        layout.addWidget(workspace, 1)
        self._load_config_options()
        self._update_file_count()
        self._update_more_text()
        self._apply_theme()
        try:  # 자동 모드에서는 Windows의 라이트/다크 설정이 바뀌면 바로 따라간다
            QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: self._apply_theme())
        except AttributeError:  # Qt 6.5 미만
            pass

    # ---------- 화면 모드 (라이트/다크) ----------

    def _apply_theme(self) -> None:
        self._theme_mode = resolve_mode(self._theme_pref)
        apply_theme(self._theme_mode)
        self._refresh_icons()
        self.result_table.verticalHeader().setDefaultSectionSize(round(36 * preferences()["scale"]))
        self._show_results(self._result_rows, switch_tab=False)  # 상태 색을 새 테마로 다시 입힌다
        self._sync_open_captions()

    def _sync_open_captions(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        if not getattr(self, "_cap_filter", None):
            self._cap_filter = _WinCaptionFilter(self)
            app.installEventFilter(self._cap_filter)
        for widget in app.topLevelWidgets():
            if widget.isVisible():
                sync_win_caption(widget, self._theme_mode)

    def _set_icon(self, button: QPushButton, name: str, role: str = "text") -> None:
        """버튼에 아이콘을 붙인다. 색은 테마를 바꿀 때 _refresh_icons()가 다시 칠한다."""
        self._icon_buttons.append((button, ICONS[name], role))

    def _refresh_icons(self) -> None:
        t = tokens(self._theme_mode)
        size = round(18 * preferences()["scale"])
        for button, glyph, role in self._icon_buttons:
            if role == "primary":
                color = "#1a120c" if self._theme_mode == "dark" else "#ffffff"
            else:
                color = t[role]
            button.setIcon(glyph_icon(glyph, color, size))
            button.setIconSize(QSize(size, size))
        if hasattr(self, "empty_state"):
            self.empty_state.setText(
                f"<div style=\"font-family:'{icon_family()}'; font-size:34px; color:{t['accent_text']};\">{ICONS['video']}</div>"
                "<div style='margin-top:8px; font-weight:700;'>여기에 영상을 끌어다 놓으세요</div>"
                "<div style='margin-top:4px;'>폴더째 놓아도 돼요</div>"
            )

    def _open_appearance(self) -> None:
        """화면 설정: 밝기·색상·글꼴·글자 크기. 고르는 즉시 바뀌고 다음 실행에도 기억한다."""
        dlg = QDialog(self)
        dlg.setWindowTitle("화면 설정")
        dlg.setMinimumWidth(440)
        form = QFormLayout(dlg)
        form.setVerticalSpacing(14)
        form.setHorizontalSpacing(16)
        prefs = preferences()

        mode = QComboBox()
        for key in MODE_ORDER:
            mode.addItem({"auto": "자동 (Windows 따라가기)", "light": "밝게", "dark": "어둡게"}[key], key)
        mode.setCurrentIndex(mode.findData(self._theme_pref))

        accent = QComboBox()
        t = tokens(self._theme_mode)
        for key, (label, light, dark) in ACCENTS.items():
            swatch = QPixmap(16, 16)
            swatch.fill(QColor((dark if self._theme_mode == "dark" else light)[0]))
            accent.addItem(QIcon(swatch), label, key)
        accent.setCurrentIndex(max(0, accent.findData(prefs["accent"])))

        font = QComboBox()
        for label, family in available_fonts():
            font.addItem(label, family)
            font.setItemData(font.count() - 1, QFont(family), Qt.FontRole)
        font.setCurrentIndex(max(0, font.findData(prefs["font"])))

        size = QComboBox()
        for label, value in SCALES:
            size.addItem(label, value)
        size.setCurrentIndex(min(range(len(SCALES)), key=lambda i: abs(SCALES[i][1] - prefs["scale"])))

        preview = QLabel("미리보기 · 자막을 쉽게 만들어요. 가나다 ABC 123")
        preview.setObjectName("guide")
        preview.setWordWrap(True)

        def changed() -> None:
            self._theme_pref = mode.currentData()
            set_preferences(accent=accent.currentData(), font=font.currentData(), scale=size.currentData())
            for key, value in (("theme", self._theme_pref), ("accent", accent.currentData()),
                               ("font", font.currentData()), ("scale", size.currentData())):
                self._settings.setValue(key, value)
            self._apply_theme()

        for combo in (mode, accent, font, size):
            combo.currentIndexChanged.connect(changed)
        reset = QPushButton("처음 설정으로")
        reset.clicked.connect(lambda: (mode.setCurrentIndex(mode.findData("auto")),
                                       accent.setCurrentIndex(accent.findData("copper")),
                                       font.setCurrentIndex(max(0, font.findData(default_font()))),
                                       size.setCurrentIndex(1)))
        close = QPushButton("닫기")
        close.setObjectName("primaryButton")
        close.clicked.connect(dlg.accept)
        buttons = QHBoxLayout()
        buttons.addWidget(reset)
        buttons.addStretch(1)
        buttons.addWidget(close)
        form.addRow("밝기", mode)
        form.addRow("색상", accent)
        form.addRow("글꼴", font)
        form.addRow("글자 크기", size)
        form.addRow(preview)
        form.addRow(buttons)
        dlg.exec()

    def _build_caption(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("captionBar")
        bar.setFixedHeight(40)
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 0, 0, 0)
        row.setSpacing(8)
        icon = self.windowIcon()
        if not icon.isNull():
            mark = QLabel()
            mark.setPixmap(icon.pixmap(16, 16))
            row.addWidget(mark)
        title = QLabel(self.windowTitle())
        title.setObjectName("captionTitle")
        row.addWidget(title)
        row.addStretch(1)
        self._cap_min = self._caption_button("captionMin", "최소화", self.showMinimized, _CAP_MIN)
        self._cap_max = self._caption_button("captionMax", "최대화", self._toggle_max, _CAP_MAX)
        self._cap_close = self._caption_button("captionClose", "닫기", self.close, _CAP_CLOSE)
        for button in (self._cap_min, self._cap_max, self._cap_close):
            row.addWidget(button)
        return bar

    def _caption_button(self, name: str, tip: str, slot, glyph: str) -> QPushButton:
        button = QPushButton(glyph)
        button.setObjectName(name)
        button.setToolTip(tip)
        button.setAccessibleName(tip)
        button.setFocusPolicy(Qt.NoFocus)
        button.setCursor(Qt.ArrowCursor)
        button.setFixedSize(46, 40)
        button.clicked.connect(slot)
        return button

    def _toggle_max(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def _sync_max_glyph(self) -> None:
        maxed = self.isMaximized()
        self._cap_max.setText(_CAP_RESTORE if maxed else _CAP_MAX)
        tip = "이전 크기로" if maxed else "최대화"
        self._cap_max.setToolTip(tip)
        self._cap_max.setAccessibleName(tip)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        sync_win_caption(self, self._theme_mode)
        self._extend_frame()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_cap_max"):
            self._sync_max_glyph()

    def _extend_frame(self) -> None:
        # ponytail: 1px DWM 여백으로 그림자만 유지. 자동 숨김 작업 표시줄은 가릴 수 있다.
        if sys.platform != "win32":
            return

        class MARGINS(ctypes.Structure):
            _fields_ = [("cxLeftWidth", ctypes.c_int), ("cxRightWidth", ctypes.c_int),
                        ("cyTopHeight", ctypes.c_int), ("cyBottomHeight", ctypes.c_int)]

        hwnd = int(self.winId())
        margins = MARGINS(1, 1, 1, 1)
        ctypes.windll.dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))

    def nativeEvent(self, eventType, message):
        if sys.platform != "win32" or bytes(eventType) != b"windows_generic_MSG":
            return False, 0
        msg = _MSG.from_address(int(message))
        hwnd = int(msg.hwnd)
        if msg.message == _WM_NCCALCSIZE and msg.wParam:
            _fit_maximized_client(hwnd, int(msg.lParam))
            return True, 0
        if msg.message == _WM_GETMINMAXINFO:
            _fit_max_track(hwnd, int(msg.lParam))
            return True, 0
        if msg.message == _WM_NCHITTEST:
            return True, self._hit_test()
        return False, 0

    def _hit_test(self) -> int:
        pos = self.mapFromGlobal(QCursor.pos())
        if self._caption.rect().contains(self._caption.mapFrom(self, pos)):
            for button in (self._cap_min, self._cap_max, self._cap_close):
                if button.rect().contains(button.mapFrom(self, pos)):
                    return _HTCLIENT
        x, y, w, h = pos.x(), pos.y(), self.width(), self.height()
        if not self.isMaximized():
            left, right = x < _RESIZE, x >= w - _RESIZE
            top, bottom = y < _RESIZE, y >= h - _RESIZE
            if top and left:
                return _HTTOPLEFT
            if top and right:
                return _HTTOPRIGHT
            if bottom and left:
                return _HTBOTTOMLEFT
            if bottom and right:
                return _HTBOTTOMRIGHT
            if left:
                return _HTLEFT
            if right:
                return _HTRIGHT
            if top:
                return _HTTOP
            if bottom:
                return _HTBOTTOM
        if self._caption.rect().contains(self._caption.mapFrom(self, pos)):
            return _HTCAPTION
        return _HTCLIENT

    # ---------- UI 구성 ----------

    def _card(self, title: str, number: int | None = None, hint: str = "") -> tuple[QGroupBox, QVBoxLayout]:
        """단계 카드. 그룹 제목은 화면 읽기 프로그램용으로 두고(화면에는 QSS로 숨김) 번호 동그라미 머리글을 직접 그린다."""
        box = QGroupBox(f"{number:02d}  {title}" if number else title)
        box.setObjectName("card")
        add_card_shadow(box)
        v = QVBoxLayout(box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        if number:
            badge = QLabel(str(number))
            badge.setObjectName("stepBadge")
            badge.setAlignment(Qt.AlignCenter)
            head.addWidget(badge)
        heading = QLabel(title)
        heading.setObjectName("cardTitle" if number else "cardCaption")
        head.addWidget(heading)
        if hint:
            note = QLabel(hint)
            note.setObjectName("sectionHint")
            head.addWidget(note)
        head.addStretch(1)
        v.addLayout(head)
        return box, v

    def _build_file_section(self) -> QGroupBox:
        box, v = self._card("영상 넣기", 1)
        self.file_box = box

        self.file_list = QListWidget()
        self.file_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.empty_state = QLabel()
        self.empty_state.setObjectName("emptyState")
        self.empty_state.setTextFormat(Qt.RichText)
        self.empty_state.setWordWrap(True)
        self.empty_state.setAccessibleName("여기에 영상을 끌어다 놓으세요")
        self.empty_state.setAlignment(Qt.AlignCenter)
        v.addWidget(self.empty_state)
        self.file_list.setMinimumHeight(110)
        self.file_list.setMaximumHeight(170)
        v.addWidget(self.file_list)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("영상 추가")
        add_btn.setObjectName("accentButton")
        add_btn.setToolTip("자막을 만들 영상 파일을 고릅니다. 여러 개를 한 번에 골라도 돼요.")
        add_btn.clicked.connect(self._on_add_files)
        self._set_icon(add_btn, "video", "accent_text")
        add_folder_btn = QPushButton("폴더 추가")
        add_folder_btn.setToolTip(
            "폴더 안의 영상을 찾아서 보여줍니다. 처리할 파일을 직접 고를 수 있어요.\n"
            "찾기만 하고, 고르기 전에는 아무 작업도 시작하지 않아요."
        )
        add_folder_btn.clicked.connect(self._on_add_folder)
        self._set_icon(add_folder_btn, "folder")
        select_btn = QPushButton("전체 선택")
        select_btn.setToolTip("목록의 영상을 모두 선택합니다.")
        select_btn.clicked.connect(self.file_list.selectAll)
        remove_btn = QPushButton("선택 빼기")
        remove_btn.setToolTip("선택한 영상을 목록에서 뺍니다. 파일은 지워지지 않아요.")
        remove_btn.clicked.connect(self._on_remove_selected)
        clear_btn = QPushButton("모두 비우기")
        clear_btn.setToolTip("목록을 비웁니다. 파일은 지워지지 않아요.")
        clear_btn.clicked.connect(self._on_clear_all)
        for quiet, icon in ((select_btn, "select"), (remove_btn, "remove"), (clear_btn, "trash")):
            quiet.setObjectName("ghostButton")
            self._set_icon(quiet, icon, "accent_text")
        btn_row.addWidget(add_btn)
        btn_row.addWidget(add_folder_btn)
        btn_row.addStretch(1)
        v.addLayout(btn_row)
        self.list_tools = QWidget()
        list_row = QHBoxLayout(self.list_tools)
        list_row.setContentsMargins(0, 0, 0, 0)
        list_row.setSpacing(2)
        list_row.addWidget(select_btn)
        list_row.addWidget(remove_btn)
        list_row.addWidget(clear_btn)
        list_row.addStretch(1)
        self.review_btn = QPushButton("이미 만든 자막 고치기…")
        self.review_btn.setObjectName("ghostButton")
        self.review_btn.setToolTip("이미 만든 자막을 자동으로 다듬거나, 주석을 지우거나, 새로 만들거나, 지웁니다.")
        self._set_icon(self.review_btn, "edit", "accent_text")
        self.review_btn.clicked.connect(self._on_review_subtitles)
        v.addWidget(self.list_tools)
        review_row = QHBoxLayout()
        review_row.addWidget(self.review_btn)
        review_row.addStretch(1)
        v.addLayout(review_row)
        return box

    def _build_output_section(self) -> QGroupBox:
        box, v = self._card("저장할 곳", 2)
        h = QHBoxLayout()
        self.out_dir_edit = QLineEdit()
        self.out_dir_edit.setPlaceholderText("영상을 넣으면 자동으로 정해져요")
        self.out_dir_edit.textChanged.connect(lambda _: self._update_ready())
        browse_btn = QPushButton("바꾸기")
        browse_btn.setToolTip("자막을 저장할 폴더를 직접 고릅니다.")
        browse_btn.clicked.connect(self._on_browse_out_dir)
        self._set_icon(browse_btn, "folder")
        open_btn = QPushButton("열기")
        open_btn.setToolTip("저장 폴더를 탐색기로 엽니다.")
        open_btn.clicked.connect(self._open_out_dir)
        self._set_icon(open_btn, "open")
        h.addWidget(self.out_dir_edit, 1)
        h.addWidget(browse_btn)
        h.addWidget(open_btn)
        v.addLayout(h)
        hint = QLabel("영상과 같은 폴더에 두면 플레이어가 자막을 알아서 찾아요.")
        hint.setObjectName("sectionHint")
        hint.setWordWrap(True)
        v.addWidget(hint)
        return box

    def _build_options_section(self) -> QGroupBox:
        box, form = self._card("설정", 3, "그대로 둬도 돼요")

        # 주의: QHBoxLayout을 form.addLayout()으로 바로 끼우면, QSS로 키운 QComboBox의
        # 실제 렌더링 높이가 레이아웃이 계산한 행 높이보다 커져서 다음 행과 겹치는 문제가 있었다
        # (Qt에서 스타일시트 입힌 콤보박스가 자주 겪는 문제). 그래서 각 행을 진짜 QWidget으로
        # 감싸서 자기 sizeHint를 제대로 갖게 만든다.
        def _row(*widgets) -> QWidget:
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            for item in widgets:
                lay.addWidget(item)
            lay.addStretch(1)
            return w

        self.source_lang_combo = QComboBox()
        self.source_lang_combo.addItem("자동 감지", "auto")
        self.source_lang_combo.setToolTip("영상별로 일본어·한국어·영어를 판별합니다. 짧은 영상이나 다중 음성은 직접 선택하세요.")
        for name, code in LANGUAGES:
            self.source_lang_combo.addItem(name, code)
        self.target_lang_combo = QComboBox()
        self.target_lang_combo.addItem("한국어 (고정)", "ko")
        self.target_lang_combo.setEnabled(False)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(2, 1)
        for row, (text, combo) in enumerate((("영상 속 말:", self.source_lang_combo), ("자막 언어:", self.target_lang_combo))):
            combo.setMinimumWidth(200)
            grid.addWidget(QLabel(text), row, 0)
            grid.addWidget(combo, row, 1)
        form.addLayout(grid)

        stt_hint = QLabel("음성 인식: 영상별로 일본어·한국어·영어를 자동 감지합니다. 한국어 음성은 그대로 자막으로 만듭니다.")
        stt_hint.setObjectName("muted")
        stt_hint.setWordWrap(True)
        stt_hint.setToolTip("Cohere Transcribe 2.0(2B). GPU 여유와 시스템 메모리를 함께 사용합니다.")
        self.reprocess_combo = QComboBox()
        self.reprocess_combo.addItem("이어하기 · 완료된 단계 재사용", "resume")
        self.reprocess_combo.addItem("번역만 다시 · 음성 인식 유지", "translate")
        self.reprocess_combo.addItem("음성 인식부터 다시", "all")
        model_config = Config.load(DEFAULT_CONFIG_PATH)
        self.translation_combo = QComboBox()
        self.translation_combo.addItem("추천 (빠름)", f"models/llm/{TRANSLATE_PLAMO_FILE}")
        self.translation_combo.addItem("구어체 (느림)", f"models/llm/{TRANSLATE_BEST_FILE}")
        configured_model = model_config.get("llm.translate_model", f"models/llm/{TRANSLATE_PLAMO_FILE}")
        model_index = self.translation_combo.findData(configured_model)
        if model_index < 0:
            self.translation_combo.addItem("사용자 지정 모델", configured_model)
            model_index = self.translation_combo.count() - 1
        self.translation_combo.setCurrentIndex(model_index)
        for combo in (self.translation_combo, self.reprocess_combo):  # 좁은 창·큰 글자에서도 옆으로 넘치지 않게
            combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(14)
        self.translation_combo.setToolTip("추천: PLaMo 8B(5.3GB). 그래픽카드에 다 올라가 가장 빠르고 원문에 충실해요(말투 지침은 적용 안 됨).\n구어체: Hy-MT2 30B(18GB). 시스템 메모리 24GB 이상, 더 구어체지만 약 9배 느려요.")
        self.translation_combo.setEnabled(model_config.get("llm.translate_backend", "translategemma") == "translategemma")
        self.translation_combo.setMinimumWidth(200)
        grid.addWidget(QLabel("번역 품질:"), 2, 0)
        grid.addWidget(self.translation_combo, 2, 1)
        self.more_btn = QPushButton()
        self.more_btn.setObjectName("linkButton")
        self.more_btn.setCheckable(True)
        self.more_btn.setCursor(Qt.PointingHandCursor)
        self._set_icon(self.more_btn, "gear", "accent_text")
        form.addWidget(self.more_btn, 0, Qt.AlignLeft)
        self.advanced = QWidget()
        adv = QVBoxLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        adv.setSpacing(12)
        form.addWidget(self.advanced)
        model_name = Path(model_config.get("llm.translate_model", "") if model_config.get("llm.translate_backend", "translategemma") == "translategemma" else model_config.get("llm.model", "")).name
        model_hint = QLabel(f"번역 모델: {model_name}\n미번역·음역은 완료와 구분해 표시합니다.")
        model_hint.setWordWrap(True)
        model_hint.setObjectName("muted")
        self.translation_combo.currentIndexChanged.connect(lambda _: model_hint.setText(
            f"번역 모델: {Path(self.translation_combo.currentData()).name}\n미번역·음역은 완료와 구분해 표시합니다."))
        adv.addWidget(stt_hint)
        adv.addWidget(model_hint)

        fmt_label = QLabel("자막 형식:")
        fmt_label.setToolTip("체크한 형식마다 자막 파일이 하나씩 따로 생성됩니다. 보통은 하나만 선택하세요.")
        self.format_srt_chk = QCheckBox("SRT (추천)")
        self.format_srt_chk.setToolTip("거의 모든 플레이어에서 열리는 기본 자막 형식이에요.")
        self.format_srt_chk.setChecked(True)
        self.format_ass_chk = QCheckBox("ASS")
        self.format_ass_chk.setToolTip("글꼴·위치 같은 꾸밈을 지원하는 형식이에요.")
        self.format_ass_chk.setChecked(False)
        self.format_smi_chk = QCheckBox("SMI")
        self.format_smi_chk.setToolTip("옛날 플레이어용 형식이에요.")
        self.format_smi_chk.setChecked(False)
        adv.addWidget(_row(fmt_label, self.format_srt_chk, self.format_ass_chk, self.format_smi_chk))

        self.emit_source_chk = QCheckBox("원문(원어) 자막도 따로 생성")
        self.bilingual_chk = QCheckBox("이중 자막 (번역 위 · 원문 아래)")
        self.bilingual_chk.setToolTip("번역과 원문을 같은 자막 파일에 함께 표시합니다.")
        adv.addWidget(self.emit_source_chk)
        adv.addWidget(self.bilingual_chk)
        adv.addWidget(_row(QLabel("처리 방식:"), self.reprocess_combo))
        for chk in (self.format_srt_chk, self.format_ass_chk, self.format_smi_chk, self.emit_source_chk, self.bilingual_chk):
            chk.toggled.connect(lambda _: self._update_more_text())
        self.more_btn.toggled.connect(self._toggle_advanced)
        show = str(self._settings.value("show_advanced", "false")).lower() == "true"
        self.more_btn.setChecked(show)
        self.advanced.setVisible(show)

        # --- 용어집 (자세한 설정 안) ---
        adv.addWidget(QLabel("용어집"))
        gv = adv
        glossary_hint = QLabel("사람 이름처럼 늘 똑같이 번역돼야 하는 말을 적어 두세요. (안 써도 돼요)\n왼쪽에 원래 말, 오른쪽에 원하는 번역을 적습니다.")
        glossary_hint.setObjectName("muted")
        glossary_hint.setWordWrap(True)
        gv.addWidget(glossary_hint)
        self.glossary_table = QTableWidget(0, 2)
        self.glossary_table.setHorizontalHeaderLabels(["원어 표기", "번역 고정"])
        self.glossary_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.glossary_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.glossary_table.setMinimumHeight(150)
        gv.addWidget(self.glossary_table)
        g_btn_row = QHBoxLayout()
        g_add_btn = QPushButton("줄 추가")
        g_add_btn.clicked.connect(lambda: self.glossary_table.insertRow(self.glossary_table.rowCount()))
        g_del_btn = QPushButton("선택한 줄 지우기")
        g_del_btn.clicked.connect(self._on_remove_glossary_rows)
        g_btn_row.addWidget(g_add_btn)
        g_btn_row.addWidget(g_del_btn)
        g_btn_row.addStretch(1)
        gv.addLayout(g_btn_row)

        return box

    def _build_action_section(self) -> QVBoxLayout:
        v = QVBoxLayout()
        v.setSpacing(6)
        self.ready_hint = QLabel()
        self.ready_hint.setObjectName("readyHint")
        self.ready_hint.setWordWrap(True)
        v.addWidget(self.ready_hint)
        h = QHBoxLayout()
        self.start_btn = QPushButton("자막 만들기 시작")
        self.start_btn.setObjectName("primaryButton")
        self.start_btn.setMinimumHeight(50)
        self.start_btn.clicked.connect(self._on_start)
        self._set_icon(self.start_btn, "play", "primary")
        self.cancel_btn = QPushButton("멈추기")
        self.cancel_btn.setObjectName("dangerButton")
        self.cancel_btn.setMinimumHeight(50)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setToolTip("작업을 멈춥니다. 끝난 단계는 저장돼서 다음에 이어서 할 수 있어요.")
        self.cancel_btn.clicked.connect(self._on_cancel)
        self._set_icon(self.cancel_btn, "stop", "danger")
        h.addWidget(self.start_btn, stretch=3)
        h.addWidget(self.cancel_btn, stretch=1)
        v.addLayout(h)
        return v

    def _update_ready(self) -> None:
        """시작 버튼 위에 지금 무엇을 하면 되는지 한 줄로 알려준다."""
        if not hasattr(self, "ready_hint"):
            return
        count = self.file_list.count()
        if count == 0:
            text, ready = "① 먼저 영상을 넣어 주세요.", False
        elif not self.out_dir_edit.text().strip():
            text, ready = "② 자막을 저장할 곳을 골라 주세요.", False
        else:
            text, ready = f"준비 끝! 영상 {count}개 · ‘자막 만들기 시작’을 누르세요.", True
        self.ready_hint.setText(text)
        if self.ready_hint.property("ready") != ready:
            self.ready_hint.setProperty("ready", ready)
            self.ready_hint.style().unpolish(self.ready_hint)
            self.ready_hint.style().polish(self.ready_hint)

    def _toggle_advanced(self, show: bool) -> None:
        self.advanced.setVisible(show)
        self._settings.setValue("show_advanced", show)
        self._update_more_text()

    def _update_more_text(self) -> None:
        if not hasattr(self, "more_btn"):
            return
        if self.more_btn.isChecked():
            self.more_btn.setText("자세한 설정 접기")
            return
        parts = [", ".join(f.upper() for f in self._selected_formats()) or "형식 없음"]
        if self.emit_source_chk.isChecked():
            parts.append("원문 자막")
        if self.bilingual_chk.isChecked():
            parts.append("이중 자막")
        self.more_btn.setText(f"자세한 설정 보기  ({' · '.join(parts)})")

    def _open_out_dir(self) -> None:
        path = self.out_dir_edit.text().strip()
        if path and Path(path).is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        else:
            self.status_label.setText("저장 폴더가 아직 없어요. ‘바꾸기’로 골라 주세요.")

    def _build_progress_section(self) -> QGroupBox:
        box, v = self._card("진행 상황")
        self.count_label = QLabel("")
        self.count_label.setObjectName("counts")
        self.count_label.setVisible(False)
        self.status_label = QLabel("아직 시작하지 않았어요")
        self.status_label.setObjectName("statusText")
        self.status_label.setWordWrap(True)
        self.count_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setVisible(False)
        self.time_label = QLabel("")
        self.time_label.setObjectName("timeLabel")
        self.time_label.setVisible(False)
        self.eta = EtaEstimator()
        self._last_fraction = 0.0
        self.clock = QTimer(self)
        self.clock.setInterval(1000)
        self.clock.timeout.connect(self._refresh_time)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText(
            "이렇게 쓰면 돼요\n\n"
            "①  왼쪽 칸에 영상을 끌어다 놓거나 ‘영상 추가’를 누르세요.\n\n"
            "②  저장할 곳은 자동으로 정해져요.\n\n"
            "③  ‘자막 만들기 시작’을 누르면 끝!\n\n"
            "처음 한 번은 필요한 파일을 내려받느라 시간이 걸려요.\n"
            "진행 기록은 여기에, 만든 자막 목록은 ‘결과’ 탭에 나와요."
        )
        self.log_view.setMaximumBlockCount(5000)
        self.result_table = QTableWidget(0, 4)
        self.result_table.setHorizontalHeaderLabels(["구분", "파일", "상태", "결과"])
        self.result_table.horizontalHeader().setStretchLastSection(True)
        self.result_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.result_table.setVisible(False)
        self.result_title = QLabel("결과")
        self.result_title.setVisible(False)
        v.addWidget(self.count_label)
        v.addWidget(self.status_label)
        v.addWidget(self.progress_bar)
        v.addWidget(self.time_label)
        self.open_result_btn = QPushButton("만든 자막 폴더 열기")
        self.open_result_btn.setObjectName("accentButton")
        self.open_result_btn.clicked.connect(self._open_out_dir)
        self.open_result_btn.setVisible(False)
        self._set_icon(self.open_result_btn, "open", "accent_text")
        open_row = QHBoxLayout()
        open_row.addWidget(self.open_result_btn)
        open_row.addStretch(1)
        v.addLayout(open_row)
        self.progress_tabs = QTabWidget()
        self.progress_tabs.addTab(self.log_view, "작업 로그")
        self.progress_tabs.addTab(self.result_table, "결과 · 0")
        self.result_table.setVisible(True)
        v.addWidget(self.progress_tabs, 1)
        self.result_table.setWordWrap(False)
        self.result_table.setAlternatingRowColors(True)
        self.result_table.setShowGrid(False)
        self.result_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.result_table.verticalHeader().setDefaultSectionSize(36)
        self.result_table.verticalHeader().setVisible(False)
        self.result_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.result_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        return box

    def _load_config_options(self) -> None:
        config = Config.load(DEFAULT_CONFIG_PATH)
        for combo, key in ((self.source_lang_combo, "source_language"),
                           (self.target_lang_combo, "target_language")):
            index = combo.findData(config.get(key))
            if index >= 0:
                combo.setCurrentIndex(index)
        formats = config.get("subtitle.formats", ["srt"])
        for checkbox, fmt in ((self.format_srt_chk, "srt"), (self.format_ass_chk, "ass"),
                              (self.format_smi_chk, "smi")):
            checkbox.setChecked(fmt in formats)
        self.emit_source_chk.setChecked(config.get("subtitle.emit_source", False))
        self.bilingual_chk.setChecked(config.get("subtitle.bilingual", False))

    def _refresh_counts(self) -> None:
        self.count_label.setText("\n".join(self.tracker.lines()))
        self.count_label.setVisible(bool(self.count_label.text()))

    def _folder_result_rows(self, plan) -> list[tuple[str, str, str, str]]:
        rows: list[tuple[str, str, str, str]] = []
        for j in plan.convert_jobs:
            if j.error:
                status, detail = "실패", j.error
            elif j.written:
                status, detail = "완료", ", ".join(p.name for p in j.written)
            else:
                status, detail = "대기", "아직 처리 안 됨(취소됨)"
            rows.append(("smi 변환", j.smi_path.name, status, detail))
        for j in plan.encoding_fix_jobs:
            if j.error:
                status, detail = "실패", j.error
            elif j.fixed:
                status, detail = "완료", "BOM UTF-8로 다시 저장"
            else:
                status, detail = "변경 없음", "이미 괜찮거나 인코딩 확인 불가"
            rows.append(("인코딩 수정", j.path.name, status, detail))
        for v in plan.generate:
            rows.append(("자막생성", v.name, "대기열 추가", "'자막 생성 시작'을 누르면 처리"))
        return rows

    def _show_results(self, rows: list[tuple[str, str, str, str]], switch_tab: bool = True) -> None:
        """rows: (구분, 파일, 상태, 결과) 목록을 결과 표에 채운다. 상태는 색 + 글자("● 완료")로 보여준다."""
        self._result_rows = list(rows)
        self.result_table.setRowCount(len(rows))
        for r, (kind, name, status, detail) in enumerate(rows):
            shown, color_kind = STATUS_STYLE.get(status, (f"● {status}", "idle"))
            for c, text in enumerate((kind, name, shown, detail)):
                item = QTableWidgetItem(text)
                item.setToolTip(detail if c == 3 else text)
                if c == 2:
                    fg, bg = status_colors(self._theme_mode, color_kind)
                    item.setForeground(QBrush(fg))
                    item.setBackground(QBrush(bg))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.result_table.setItem(r, c, item)
        self.result_table.resizeColumnToContents(0)
        self.result_table.resizeColumnToContents(2)
        self.progress_tabs.setTabText(1, f"결과 · {len(rows)}")
        if rows and switch_tab:
            self.progress_tabs.setCurrentIndex(1)

    def _elapsed_text(self) -> str:
        return format_duration(time.monotonic() - self._t0 if self._t0 else 0)

    def _refresh_time(self) -> None:
        """1초마다 가동 시간과 남은 시간(추정)을 갱신한다."""
        now = time.monotonic()
        text = f"가동 시간 {self._elapsed_text()}"
        if self._last_fraction > 0:
            remaining = self.eta.remaining(now)
            if remaining is None:
                text += "   ·   남은 시간 계산 중..."
            else:
                finish = time.strftime("%H:%M", time.localtime(time.time() + remaining))
                text += f"   ·   남은 시간 {format_remaining(remaining)} (예상 종료 {finish})"
        self.time_label.setText(text)
        if self._clock_dialog is not None:
            self._clock_dialog.setLabelText("\n".join([*self.tracker.lines(), "", text]))

    def _start_clock(self) -> None:
        self._t0 = time.monotonic()
        self.eta.reset(self._t0)
        self._last_fraction = 0.0
        self.time_label.setVisible(True)
        self._refresh_time()
        self.clock.start()

    def _stop_clock(self) -> None:
        self.clock.stop()
        self.time_label.setText(f"가동 시간 {self._elapsed_text()}")

    # ---------- 이벤트 핸들러 ----------

    def _on_add_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(
            self, "영상 선택", "", f"영상 파일 ({exts});;모든 파일 (*.*)"
        )
        self._add_files(files)

    def _add_files(self, paths: list[str]) -> None:
        existing = set(self._video_paths())
        added = []
        for p in paths:
            if p and p not in existing:
                # 목록에는 파일 이름만 크게 보여주고, 전체 경로는 데이터와 툴팁에 둔다.
                item = QListWidgetItem(Path(p).name)
                item.setData(Qt.UserRole, p)
                item.setToolTip(p)
                self.file_list.addItem(item)
                existing.add(p)
                added.append(p)
        # 저장 위치를 비워 두었으면 첫 영상 폴더로 정한다. 같은 폴더·같은 이름이면 플레이어가 자막을 자동으로 찾는다.
        if added and not self.out_dir_edit.text().strip():
            self.out_dir_edit.setText(Path(added[0]).parent.as_posix())
        self._update_file_count()

    def _video_paths(self) -> list[str]:
        return [self.file_list.item(i).data(Qt.UserRole) for i in range(self.file_list.count())]

    def _on_clear_all(self) -> None:
        self.file_list.clear()
        self._update_file_count()

    def _update_file_count(self) -> None:
        count = self.file_list.count()
        self.file_box.setTitle(f"01  영상 넣기 · {count}개" if count else "01  영상 넣기")
        self.empty_state.setVisible(count == 0)
        self.file_list.setVisible(count > 0)
        self.list_tools.setVisible(count > 0)  # 목록이 비면 목록 도구는 숨겨 처음 화면을 단순하게
        self._update_ready()

    def _on_remove_selected(self) -> None:
        for item in self.file_list.selectedItems():
            self.file_list.takeItem(self.file_list.row(item))
        self._update_file_count()

    def _on_remove_glossary_rows(self) -> None:
        rows = sorted({idx.row() for idx in self.glossary_table.selectedIndexes()}, reverse=True)
        for r in rows:
            self.glossary_table.removeRow(r)

    def _on_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "영상이 들어있는 폴더 선택")
        if not folder:
            return
        out_dir = self.out_dir_edit.text().strip()
        if not out_dir:  # 저장 위치를 안 골랐으면 고른 폴더에 저장한다
            out_dir = Path(folder).as_posix()
            self.out_dir_edit.setText(out_dir)

        config = self._build_config()
        picker = FolderPickerDialog(folder, out_dir, config, self)
        if picker.exec() != QDialog.Accepted:
            picker.deleteLater()
            return
        plan = picker.selected_plan()
        verify_with_ai = picker.ai_chk.isChecked()
        delete_old_smi = picker.delete_chk.isChecked()
        picker.deleteLater()
        # Conversion must produce a different format; an SMI-only selection
        # would rewrite the input instead of converting it.
        formats = [fmt for fmt in self._selected_formats() if fmt != "smi"]
        if plan.convert_jobs and not formats:
            QMessageBox.warning(self, "변환 형식 선택", "SMI를 변환하려면 기본 옵션에서 SRT 또는 ASS를 선택해 주세요.")
            return

        if plan.convert_jobs and verify_with_ai:
            missing = [t for t in list_missing(config, include_verify_model=True)
                       if "Qwen" in t.label or "llama.cpp" in t.label]
            if missing:
                names = "\n".join(f"- {t.label}" for t in missing)
                ask = QMessageBox.question(
                    self, "AI 검수 준비", f"선택한 SMI의 AI 검수에 필요한 파일을 받을까요?\n\n{names}",
                    QMessageBox.Yes | QMessageBox.No,
                )
                if ask != QMessageBox.Yes or not self._run_asset_download(missing):
                    return

        self._add_files([str(video) for video in plan.generate])
        if not plan.convert_jobs and not plan.encoding_fix_jobs:
            self._show_results(self._folder_result_rows(plan))
            self.status_label.setText(f"영상 {len(plan.generate)}개를 담았어요. ‘자막 만들기 시작’을 누르세요.")
            return

        converted, fixed, deleted = self._run_folder_cleanup(
            plan, formats, config, delete_old_smi, verify_with_ai=verify_with_ai,
        )
        self._show_results(self._folder_result_rows(plan))
        self._refresh_counts()
        if converted is None:
            return
        failed = sum(bool(job.error) for job in [*plan.convert_jobs, *plan.encoding_fix_jobs])
        message = f"선택한 작업 완료 · SMI 변환 {converted}개 / 인코딩 수정 {fixed}개"
        if plan.generate:
            message += f"\n새 자막을 만들 영상 {len(plan.generate)}개는 대기열에 담았습니다. 시작 버튼을 눌러 실행하세요."
        if deleted:
            message += f"\n변환에 성공한 원본 SMI {deleted}개를 삭제했습니다."
        if failed:
            message += f"\n실패 {failed}개 · 결과 탭에서 확인하세요."
        QMessageBox.information(self, "선택한 작업 완료", message)

    def _run_folder_cleanup(self, plan, formats, config, delete_old_smi: bool, verify_with_ai: bool = True):
        """FolderCleanupWorker를 돌리며 진행 다이얼로그를 보여준다.
        성공하면 (converted, fixed, deleted), 취소/실패면 (None, None, None)."""
        total = len(plan.convert_jobs) + len(plan.encoding_fix_jobs)
        self.tracker.reset()
        conversion_stage = "smi 변환+검수" if verify_with_ai else "smi 변환"
        self.tracker.set_expected(conversion_stage, len(plan.convert_jobs))
        self.tracker.set_expected("인코딩 수정", len(plan.encoding_fix_jobs))
        dlg = QProgressDialog("폴더를 정리하는 중...", "취소", 0, max(total, 1), self)
        dlg.setWindowTitle("폴더 정리")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(420)

        worker = FolderCleanupWorker(plan, formats, config, delete_old_smi, self.out_dir_edit.text().strip(),
                                     verify_with_ai=verify_with_ai)
        loop = QEventLoop()
        result = {"ok": None}

        stages = (conversion_stage, "인코딩 수정")

        def on_progress(message: str) -> None:
            self.tracker.update(message)
            done, _all = self.tracker.overall_done(stages)
            dlg.setValue(done)
            self._on_progress_fraction(done / max(total, 1))
            self._refresh_time()
            self.status_label.setText(message)
            self.log_view.appendPlainText(message)
            self._refresh_counts()

        def on_finished(converted: int, fixed: int, deleted: int) -> None:
            self.tracker.finish_all()
            dlg.setValue(max(total, 1))
            result["ok"] = (converted, fixed, deleted)

        def on_cancelled() -> None:
            pass

        def on_failed(msg: str) -> None:
            QMessageBox.critical(self, "폴더 정리 실패", f"정리 중 오류가 발생했습니다:\n{msg}")

        worker.finished.connect(loop.quit)
        worker.progress.connect(on_progress)
        worker.finished_ok.connect(on_finished)
        worker.cancelled.connect(on_cancelled)
        worker.failed.connect(on_failed)
        dlg.canceled.connect(worker.request_cancel)

        self._clock_dialog = dlg
        self._start_clock()
        worker.start()
        dlg.show()
        try:
            loop.exec()
        finally:
            self._clock_dialog = None
            self._stop_clock()
        dlg.close()
        worker.wait()
        return result["ok"] if result["ok"] is not None else (None, None, None)

    def _on_browse_out_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "자막 저장 폴더 선택")
        if d:
            self.out_dir_edit.setText(d)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = []
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile()) if url.toLocalFile() else None
            if p is None:
                continue
            if p.is_dir():  # 폴더를 놓으면 안에 있는 영상을 모두 담는다
                paths += sorted(f.as_posix() for f in p.rglob("*") if f.suffix.lower() in VIDEO_EXTENSIONS)
            elif p.suffix.lower() in VIDEO_EXTENSIONS:
                paths.append(p.as_posix())
        if not paths:
            self.status_label.setText("영상 파일이 아니에요. mp4, mkv 같은 영상을 넣어 주세요.")
            return
        self._add_files(paths)

    def _selected_formats(self) -> list[str]:
        formats = []
        if self.format_srt_chk.isChecked():
            formats.append("srt")
        if self.format_ass_chk.isChecked():
            formats.append("ass")
        if self.format_smi_chk.isChecked():
            formats.append("smi")
        return formats

    def _build_config(self) -> Config:
        config = Config.load(DEFAULT_CONFIG_PATH)
        config.set("source_language", self.source_lang_combo.currentData())
        config.set("target_language", "ko")
        if config.get("llm.translate_backend", "translategemma") == "translategemma":
            config.set("llm.translate_model", self.translation_combo.currentData())
        config.set("pipeline.reprocess", self.reprocess_combo.currentData())
        config.set("subtitle.formats", self._selected_formats())
        config.set("subtitle.emit_source", self.emit_source_chk.isChecked())
        config.set("subtitle.bilingual", self.bilingual_chk.isChecked())
        return config

    def _on_review_subtitles(self) -> None:
        from gui.subtitle_review import SubtitleReviewDialog
        dialog = SubtitleReviewDialog(self._build_config(), self, glossary=self._collect_glossary())

        def queue_regeneration(videos):
            self._add_files(videos)
            self.reprocess_combo.setCurrentIndex(self.reprocess_combo.findData("all"))
            if not self.out_dir_edit.text().strip():
                self.out_dir_edit.setText(str(Path(videos[0]).parent))
            self.status_label.setText("원본 영상을 목록에 담았어요. 저장할 곳을 확인하고 시작하세요.")

        dialog.regenerate.connect(queue_regeneration)
        dialog.exec()

    def _collect_glossary(self) -> dict[str, str] | None:
        glossary = {}
        for r in range(self.glossary_table.rowCount()):
            src_item = self.glossary_table.item(r, 0)
            dst_item = self.glossary_table.item(r, 1)
            src = src_item.text().strip() if src_item else ""
            dst = dst_item.text().strip() if dst_item else ""
            if src and dst:
                glossary[src] = dst
        return glossary or None

    def _on_start(self) -> None:
        if self.worker is not None and self.worker.isRunning():
            return  # 이미 돌아가는 중이면 무시 (중복 실행 방지)
        videos = self._video_paths()
        if not videos:
            QMessageBox.warning(self, "영상이 없어요", "자막을 만들 영상을 먼저 넣어 주세요.\n‘영상 추가’를 누르거나 영상을 끌어다 놓으면 돼요.")
            return
        out_dir = self.out_dir_edit.text().strip()
        if not out_dir:
            QMessageBox.warning(self, "저장할 곳이 없어요", "자막을 저장할 폴더를 골라 주세요.\n‘02 저장할 곳’의 ‘바꾸기’를 누르면 돼요.")
            return
        missing = [v for v in videos if not Path(v).exists()]
        if missing:
            QMessageBox.warning(self, "영상을 찾을 수 없어요", "옮겨졌거나 지워진 영상이 있어요. 목록에서 빼고 다시 넣어 주세요.\n\n" + "\n".join(missing))
            return
        if not self._selected_formats():
            QMessageBox.warning(self, "자막 형식을 골라 주세요", "‘자세한 설정 보기’에서 자막 형식(SRT 추천)을 하나 이상 골라 주세요.")
            return

        config = self._build_config()
        glossary = self._collect_glossary()

        try:
            predicted = predict_output_paths(videos, out_dir, config)
        except OutputCollisionError as error:
            QMessageBox.warning(self, "자막 저장 이름 중복", str(error))
            return
        existing_files = [p for paths in predicted.values() for p in paths if p.exists()]
        if existing_files:
            names = "\n".join(f"- {p.name}" for p in existing_files)
            reply = QMessageBox.question(
                self,
                "이미 자막이 있어요",
                f"같은 이름의 자막 파일이 이미 있어요. 새로 만든 자막으로 바꿀까요?\n\n{names}",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return

        missing = list_missing(config)
        if missing:
            names = "\n".join(f"- {t.label}" for t in missing)
            reply = QMessageBox.question(
                self,
                "처음 한 번만 준비가 필요해요",
                f"자막을 만들려면 아래 파일을 한 번 내려받아야 해요 (용량이 커서 시간이 걸릴 수 있어요):\n{names}\n\n지금 받을까요?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            if not self._run_asset_download(missing):
                return

        self.log_view.clear()
        self.tracker.reset()
        self.tracker.set_expected("오디오 추출", len(videos))
        self._current_videos = videos
        self._start_clock()
        self._show_results([])
        self.progress_tabs.setCurrentIndex(0)
        self.settings_content.setEnabled(False)
        self.setAcceptDrops(False)
        self._refresh_counts()
        self.status_label.setText("준비하는 중이에요…")
        self.open_result_btn.setVisible(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(True)
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)

        self.worker = PipelineWorker(videos, out_dir, config, glossary=glossary, parent=self)
        self.worker.finished.connect(self._on_worker_stopped)
        self.worker.progress.connect(self._on_progress)
        self.worker.progress_fraction.connect(self._on_progress_fraction)
        self.worker.log.connect(self.log_view.appendPlainText)
        self.worker.finished_ok.connect(self._on_finished_ok)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _run_asset_download(self, tasks) -> bool:
        """첫 실행에 필요한 파일을 내려받는다. 완료하면 True, 취소/실패하면 False."""
        dlg = QProgressDialog("필요한 파일을 준비하는 중...", "취소", 0, 100, self)
        dlg.setWindowTitle("첫 실행 준비")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setMinimumWidth(420)

        worker = AssetDownloadWorker(tasks)
        loop = QEventLoop()
        result = {"ok": False}

        def on_progress(label: str, downloaded: int, total: int) -> None:
            mb = downloaded / 1_000_000
            if total > 0:
                dlg.setMaximum(100)
                dlg.setValue(int(downloaded / total * 100))
                dlg.setLabelText(f"{label}\n{mb:.0f}MB / {total / 1_000_000:.0f}MB")
            else:
                dlg.setMaximum(0)
                dlg.setLabelText(f"{label}\n{mb:.0f}MB")

        def on_finished() -> None:
            result["ok"] = True

        def on_cancelled() -> None:
            pass

        def on_failed(msg: str) -> None:
            QMessageBox.critical(self, "다운로드 실패", f"필요한 파일을 받는 중 오류가 발생했습니다:\n{msg}")

        worker.finished.connect(loop.quit)
        worker.progress.connect(on_progress)
        worker.finished_ok.connect(on_finished)
        worker.cancelled.connect(on_cancelled)
        worker.failed.connect(on_failed)
        dlg.canceled.connect(worker.request_cancel)

        worker.start()
        dlg.show()
        loop.exec()
        dlg.close()
        worker.wait()
        return result["ok"]

    def _on_cancel(self) -> None:
        if self.worker is not None:
            self.cancel_btn.setEnabled(False)
            self.worker.request_cancel()

    def _on_progress(self, message: str) -> None:
        if self.tracker.update(message):
            self._refresh_counts()
        self.status_label.setText(message)

    def _on_progress_fraction(self, fraction: float) -> None:
        self.progress_bar.setValue(round(fraction * 100))
        self._last_fraction = fraction
        self.eta.update(time.monotonic(), fraction)

    def _reset_run_state(self) -> None:
        self._stop_clock()
        self.cancel_btn.setEnabled(False)

    def _on_worker_stopped(self) -> None:
        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.deleteLater()
        self.start_btn.setEnabled(True)
        self.settings_content.setEnabled(True)
        self.setAcceptDrops(True)
        if self._close_pending:
            QTimer.singleShot(0, self.close)

    def _on_finished_ok(self, outputs: dict) -> None:
        reports = getattr(self.worker, "reports", {})
        flagged = sum(report.status != "완료" for report in reports.values())
        self.status_label.setText(f"다 됐어요! · 확인이 필요한 영상 {flagged}개" if flagged else "다 됐어요! 자막을 저장했어요.")
        self.open_result_btn.setVisible(True)
        self.log_view.appendPlainText(f"작업 로그: {Path(self.out_dir_edit.text().strip()) / LOG_FILENAME}")
        self.tracker.finish_all()
        self._refresh_counts()
        self.count_label.setText(self.count_label.text() + f"\n소요 시간 {self._elapsed_text()}")
        self.progress_bar.setValue(100)
        rows = []
        lines = ["=== 완료 ==="]
        for video, paths in outputs.items():
            lines.append(video)
            for p in paths:
                lines.append(f"  - {p}")
            detail = ", ".join(Path(p).name for p in paths) or "결과 파일 없음"
            report = reports.get(Path(video))
            if report:
                detail += " · " + report.summary()
            rows.append(("자막생성", Path(video).name, report.status if report else "완료", detail))
        self.log_view.appendPlainText("\n".join(lines))
        self._show_results(rows)
        self._reset_run_state()
        if not self._close_pending:
            QMessageBox.information(self, "다 됐어요", f"자막을 저장했어요. 확인이 필요한 영상이 {flagged}개 있어요.\n‘결과’ 탭에서 번역 안 된 줄 개수를 볼 수 있어요." if flagged else "자막을 저장했어요.\n‘만든 자막 폴더 열기’로 바로 볼 수 있어요.")

    def _on_cancelled(self) -> None:
        self.status_label.setText("멈췄어요 · 다시 시작하면 이어서 해요")
        self._show_results([("자막생성", Path(v).name, "취소됨", "처리 전에 중단") for v in self._current_videos])
        self.log_view.appendPlainText("사용자 요청으로 취소되었습니다. 완료된 단계는 캐시에 남아있어 이어서 재개할 수 있습니다.")
        self._reset_run_state()

    def _on_failed(self, message: str) -> None:
        self.status_label.setText("문제가 생겼어요 · 아래 기록을 확인하세요")
        self._show_results(
            [("자막생성", Path(v).name, "실패", message.splitlines()[0][:80]) for v in self._current_videos]
        )
        self.log_view.appendPlainText(f"오류: {message}")
        self._reset_run_state()
        if not self._close_pending:
            QMessageBox.critical(self, "문제가 생겼어요", f"자막을 만드는 중에 문제가 생겼어요.\n다시 시작하면 끝난 단계부터 이어서 해요.\n\n{message}")

    def closeEvent(self, event) -> None:
        if self.worker is not None and self.worker.isRunning():
            if self._close_pending:
                event.ignore()
                return
            reply = QMessageBox.question(
                self,
                "아직 만드는 중이에요",
                "자막을 만드는 중이에요. 멈추고 닫을까요?\n끝난 단계는 저장돼서 다음에 이어서 할 수 있어요.",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                event.ignore()
                return
            self._close_pending = True
            self._on_cancel()
            self.status_label.setText("작업을 정리한 뒤 창을 닫습니다…")
            event.ignore()
            return
        event.accept()
