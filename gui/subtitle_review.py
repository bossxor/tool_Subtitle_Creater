"""Existing subtitles: inspect, preview translation changes, then apply with backups."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLineEdit, QHBoxLayout, QHeaderView,
    QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from core.errors import PipelineCancelled
from core.subtitle_review import (
    SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS, annotation_fixes, apply_changes, auto_targets, file_hash, find_video,
    glossary_for_row, inspect_subtitle, manifest_path, recycle,
)
from core.writers import wrap_lines


def _file_labels(entries):
    """Distinguish duplicate basenames with the shortest useful folder suffix."""
    groups = {}
    labels = {}
    for entry in entries:
        path = entry.path
        groups.setdefault(path.name.casefold(), []).append(path)
        labels[path] = path.name
    for paths in groups.values():
        if len(paths) < 2:
            continue
        parts = [path.parent.resolve().parts for path in paths]
        for i, path in enumerate(paths):
            for depth in range(1, len(parts[i]) + 1):
                folder = Path(*parts[i][-depth:])
                if all(i == j or str(folder).casefold() != str(Path(*other[-depth:])).casefold()
                       for j, other in enumerate(parts)):
                    break
            labels[path] = f"{path.name}\n{folder}"
    return labels


class ReviewWorker(QThread):
    progress = Signal(str)
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, job, parent=None):
        super().__init__(parent)
        self.job = job

    def run(self):
        try:
            self.result.emit(self.job(self.isInterruptionRequested, self.progress.emit))
        except PipelineCancelled:
            self.failed.emit("취소됨. 기존 자막은 변경하지 않았습니다.")
        except Exception as error:
            self.failed.emit(str(error))


class SubtitleReviewDialog(QDialog):
    regenerate = Signal(list)

    def __init__(self, config, parent=None, glossary=None):
        super().__init__(parent)
        self.config = config.copy()
        self.glossary = glossary
        self.entries = []
        self.previews = {}
        self.preview_glossaries = {}
        self.worker = None
        self._close_pending = False
        self._auto_run = False
        self._kept_note = ""
        self.setAcceptDrops(True)
        self.setWindowTitle("이미 만든 자막 고치기")
        self.setMinimumSize(600, 440)
        self._size_for_screen(self, 1100, 720)
        layout = QVBoxLayout(self)
        heading = QLabel("이미 만든 자막 고치기")
        heading.setObjectName("dialogTitle")
        layout.addWidget(heading)
        hint = QLabel("① 자막 파일을 끌어다 놓거나 ‘자막 추가’ → ② 고칠 파일 체크 → ③ 아래 버튼 하나만 누르면 돼요. 고친 파일은 백업이 남고, 지운 파일은 휴지통으로 가요.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        toolbar = QHBoxLayout()
        self.add_btn = QPushButton("자막 추가…")
        self.folder_btn = QPushButton("폴더 추가…")
        self.confirmed_btn = QPushButton("내가 만든 것만 선택")
        self.confirmed_btn.setToolTip("이 도구로 만든 자막(생성 이력이 있거나 작업 캐시와 일치하는 파일)만 체크합니다.")
        self.add_btn.clicked.connect(self._add_files)
        self.folder_btn.clicked.connect(self._add_folder)
        self.confirmed_btn.clicked.connect(self._select_confirmed)
        self.all_btn = QPushButton("전체 선택")
        self.none_btn = QPushButton("선택 해제")
        self.all_btn.clicked.connect(lambda: self._set_all_files(Qt.Checked))
        self.none_btn.clicked.connect(lambda: self._set_all_files(Qt.Unchecked))
        self.recursive = QCheckBox("하위 폴더 포함")
        for widget in (self.add_btn, self.folder_btn, self.recursive):
            toolbar.addWidget(widget)
        toolbar.addStretch()
        for widget in (self.all_btn, self.confirmed_btn, self.none_btn):
            toolbar.addWidget(widget)
        layout.addLayout(toolbar)
        splitter = QSplitter(Qt.Vertical)
        self.files = QTableWidget(0, 5)
        self.files.setHorizontalHeaderLabels(["선택", "파일", "생성 이력", "원문", "검사 결과"])
        self.files.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.files.setSelectionMode(QAbstractItemView.SingleSelection)
        self.files.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.files.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.files.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.files.currentCellChanged.connect(lambda *_: self._show_preview())
        splitter.addWidget(self.files)
        self.detail = QWidget()
        details = QVBoxLayout(self.detail)
        self.detail_label = QLabel("파일을 선택하면 문제 줄과 변경 후보를 확인할 수 있습니다.")
        self.detail_label.setWordWrap(True)
        self.detail_label.setTextFormat(Qt.PlainText)
        details.addWidget(self.detail_label)
        view = QHBoxLayout()
        self.cand_all_btn = QPushButton("후보 전체 선택")
        self.cand_none_btn = QPushButton("후보 전체 해제")
        self.cand_all_btn.clicked.connect(lambda: self._set_all_candidates(True))
        self.cand_none_btn.clicked.connect(lambda: self._set_all_candidates(False))
        self.problem_only = QCheckBox("점검 필요한 줄만 보기")
        self.problem_only.toggled.connect(lambda _: self._show_preview())
        for widget in (self.cand_all_btn, self.cand_none_btn, self.problem_only):
            view.addWidget(widget)
        view.addStretch()
        details.addLayout(view)
        self.changes = QTableWidget(0, 6)
        self.changes.setHorizontalHeaderLabels(["적용", "시간", "원문", "현재 자막", "새 번역", "판정"])
        self.changes.setTabKeyNavigation(False)
        self.changes.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.changes.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.changes.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.changes.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.changes.itemChanged.connect(self._change_checked)
        details.addWidget(self.changes)
        preview_actions = QHBoxLayout()
        self.details_btn = QPushButton("선택한 줄 크게 보기…")
        self.details_btn.setEnabled(False)
        self.details_btn.clicked.connect(self._show_row_details)
        self.changes.currentCellChanged.connect(lambda *_: self._update_details_action())
        preview_actions.addStretch()
        preview_actions.addWidget(self.details_btn)
        details.addLayout(preview_actions)
        self.only_flagged = QCheckBox("점검 필요한 줄만 다시 번역 (직접 고친 줄 보존)")
        self.only_flagged.setChecked(True)
        self.only_flagged.setToolTip("끄면 선택한 파일의 모든 줄을 새로 번역해 비교합니다. 직접 다듬은 줄도 후보로 나옵니다.")
        self.auto_apply = QCheckBox("자동 개선·주석 삭제는 바로 적용 (끄면 미리보기)")
        self.auto_apply.setChecked(True)
        self.tone = QComboBox()
        self.tone.addItems(["말투: 원문 따라", "말투: 반말·구어체", "말투: 존댓말"])
        self.tone.setToolTip("번역 후보를 만들 때 말투를 고정합니다. 원문 따라는 일본어 문장 끝으로 판별합니다.")
        self.replace_btn = QPushButton("찾아 바꾸기…")
        self.replace_btn.setToolTip("선택한 파일의 모든 줄에서 단어를 바꾼 후보를 만듭니다. 호칭·슬랭 통일용.")
        self.translate_btn = QPushButton("번역 후보 만들기")
        self.link_btn = QPushButton("원본 영상 직접 지정…")
        self.apply_btn = QPushButton("선택한 변경 적용")
        self.apply_btn.setEnabled(False)
        options = QHBoxLayout()
        for widget in (self.auto_apply, self.only_flagged, self.tone):
            options.addWidget(widget)
        options.addStretch()
        details.addLayout(options)
        advanced = QHBoxLayout()
        advanced.addStretch()
        for widget in (self.replace_btn, self.translate_btn, self.link_btn, self.apply_btn):
            advanced.addWidget(widget)
        details.addLayout(advanced)
        self.translate_hint = QLabel()
        self.translate_hint.setWordWrap(True)
        self.translate_hint.setTextFormat(Qt.PlainText)
        details.addWidget(self.translate_hint)
        splitter.addWidget(self.detail)
        splitter.setSizes([300, 400])
        self.detail.hide()
        layout.addWidget(splitter, 1)
        actions = QHBoxLayout()
        self.auto_btn = QPushButton("자동 개선")
        self.auto_btn.setObjectName("primaryButton")
        self.auto_btn.setToolTip("점검에 걸린 줄 중 이 도구가 만든 줄만 고칩니다(주석 제거 + 다시 번역).\n직접 고친 줄과 출처를 알 수 없는 줄은 건드리지 않습니다.")
        self.clean_btn = QPushButton("주석 삭제")
        self.clean_btn.setToolTip("AI 없이 번역 뒤에 붙은 괄호 설명·해설만 지웁니다.")
        self.regenerate_btn = QPushButton("새로 만들기")
        self.regenerate_btn.setToolTip("원본 영상을 찾아 음성 인식부터 다시 만듭니다. 영상은 자동으로 찾고, 못 찾으면 물어봅니다.")
        self.delete_btn = QPushButton("자막 삭제")
        self.delete_btn.setObjectName("dangerButton")
        self.delete_btn.setToolTip("체크한 자막 파일을 휴지통으로 보냅니다.")
        for button in (self.auto_btn, self.clean_btn, self.regenerate_btn, self.delete_btn):
            actions.addWidget(button)
        self.auto_btn.clicked.connect(self._auto_improve)
        self.clean_btn.clicked.connect(self._clean_annotations)
        self.replace_btn.clicked.connect(self._find_replace)
        self.translate_btn.clicked.connect(lambda: self._translate())
        self.link_btn.clicked.connect(self._link_video)
        self.regenerate_btn.clicked.connect(self._regenerate)
        self.delete_btn.clicked.connect(self._delete)
        self.apply_btn.clicked.connect(self._apply)
        layout.addLayout(actions)
        self.files.itemChanged.connect(lambda item: self._update_translation_action() if item.column() == 0 else None)
        self._update_translation_action()
        footer = QHBoxLayout()
        self.status = QLabel("자막을 추가해 주세요.")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        footer.addWidget(self.status, 1)
        self.detail_toggle = QPushButton("자세히 보기")
        self.detail_toggle.setCheckable(True)
        self.detail_toggle.toggled.connect(self._toggle_detail)
        footer.addWidget(self.detail_toggle)
        self.cancel_btn = QPushButton("닫기")
        self.cancel_btn.clicked.connect(self._cancel_or_close)
        footer.addWidget(self.cancel_btn)
        layout.addLayout(footer)
        self._add_icons(getattr(parent, "_theme_mode", "light"))

    def _add_icons(self, mode):
        from gui.theme import ICONS, glyph_icon, tokens

        t = tokens(mode)
        primary = "#1a120c" if mode == "dark" else "#ffffff"
        for button, name, color in (
            (self.add_btn, "file", t["text"]), (self.folder_btn, "folder", t["text"]),
            (self.all_btn, "select", t["text"]), (self.confirmed_btn, "check", t["text"]),
            (self.none_btn, "close", t["text"]), (self.auto_btn, "bolt", primary),
            (self.clean_btn, "eraser", t["text"]), (self.regenerate_btn, "refresh", t["text"]),
            (self.delete_btn, "trash", t["danger"]), (self.detail_toggle, "search", t["text"]),
        ):
            button.setIcon(glyph_icon(ICONS[name], color, 18))

    def _toggle_detail(self, shown):
        self.detail.setVisible(shown)
        self.detail_toggle.setText("자세히 닫기" if shown else "자세히 보기")

    @staticmethod
    def _size_for_screen(dialog, width, height):
        screen = dialog.screen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, max(1, available.width() - 24))
            height = min(height, max(1, available.height() - 32))
        dialog.resize(width, height)

    @property
    def _buttons(self):
        return [self.add_btn, self.folder_btn, self.all_btn, self.none_btn, self.confirmed_btn,
                self.cand_all_btn, self.cand_none_btn, self.auto_btn, self.replace_btn, self.clean_btn, self.translate_btn,
                self.link_btn, self.regenerate_btn, self.delete_btn]

    def _set_all_files(self, state):
        for row in range(self.files.rowCount()):
            self.files.item(row, 0).setCheckState(state)

    def _set_all_candidates(self, checked):
        entry = self._current()
        if entry and entry.path in self.previews:
            self.previews[entry.path] = {row: (text, checked) for row, (text, _) in self.previews[entry.path].items()}
            self._show_preview()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        found = []
        for path in paths:
            if path.is_dir():
                found += [p for p in path.iterdir() if p.is_file() and p.suffix.lower() in SUBTITLE_EXTENSIONS]
            elif path.suffix.lower() in SUBTITLE_EXTENSIONS:
                found.append(path)
        if found:
            self.scan(found)

    def _find_replace(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("찾아 바꾸기")
        form = QFormLayout(dialog)
        find, replace = QLineEdit(), QLineEdit()
        form.addRow("찾을 말", find)
        form.addRow("바꿀 말", replace)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() == QDialog.Accepted and find.text():
            self._replace_rows(find.text(), replace.text())

    def _replace_rows(self, find, replace):
        total = 0
        for entry in self._selected():
            if not entry.editable:
                continue
            base = {row: text for row, (text, _) in self.previews.get(entry.path, {}).items()}
            fixes = {}
            for row, cue in enumerate(entry.cues):
                current = base.get(row, cue.text)
                if find in current and current.replace(find, replace).strip():
                    fixes[row] = current.replace(find, replace)
            if fixes:
                self.previews.setdefault(entry.path, {}).update({row: (text, True) for row, text in fixes.items()})
                total += len(fixes)
        self.apply_btn.setEnabled(bool(self.previews))
        self._show_preview()
        self.status.setText(f"'{find}' → '{replace}' 후보 {total}줄. 비교 후 적용하세요." if total else "바꿀 줄이 없습니다.")

    def _finish_action(self):
        """자동 동작이 후보를 만든 뒤: 바로 적용을 켰으면 백업을 남기며 적용하고, 아니면 미리보기를 연다."""
        if self.auto_apply.isChecked():
            self._apply(confirm=False)
        else:
            self.detail_toggle.setChecked(True)

    def _clean_annotations(self):
        total = 0
        for entry in self._selected():
            if not entry.editable:
                continue
            fixes = {row: (wrap_lines(text, self.config.get("subtitle.max_chars_per_line", 20),
                                      self.config.get("subtitle.max_lines", 2)), True)
                     for row, text in annotation_fixes(entry).items()}
            if fixes:
                self.previews[entry.path] = {**self.previews.get(entry.path, {}), **fixes}
                total += len(fixes)
        self.apply_btn.setEnabled(bool(self.previews))
        self._show_preview()
        self.status.setText(f"주석 제거 후보 {total}줄." if total
                            else "지울 수 있는 주석이 없습니다. 대사가 통째로 해설인 줄은 '자동 개선'으로 다시 번역하세요.")
        self._auto_run = False
        if total:
            self._finish_action()

    def _selected(self):
        return [entry for row, entry in enumerate(self.entries)
                if (item := self.files.item(row, 0)) is not None and item.checkState() == Qt.Checked]

    @staticmethod
    def _translation_block(entry):
        if not entry.editable:
            return "읽기 전용 자막"
        if entry.metadata.get("bilingual"):
            return "이중 자막"
        if not entry.source_cues:
            return "분할·중복 원문은 보기만 가능" if entry.provenance_cues else "줄별 원문 없음"
        return None

    def _update_translation_action(self):
        selected = self._selected()
        blocked = [reason for entry in selected if (reason := self._translation_block(entry))]
        eligible = len(selected) - len(blocked)
        self.translate_btn.setEnabled(self.worker is None and eligible > 0)
        if not selected:
            text = "번역 후보를 만들 파일에 체크하세요."
        elif not blocked:
            text = f"선택한 {eligible}개 파일의 번역 후보를 만들 수 있습니다."
        else:
            reasons = " · ".join(dict.fromkeys(blocked))
            if eligible:
                text = f"{eligible}개는 번역 가능 · {len(blocked)}개는 제외: {reasons}."
            else:
                text = f"선택한 파일은 줄별로 번역할 수 없습니다: {reasons}. 필요하면 전체 재생성을 이용하세요."
        self.translate_hint.setText(text)

    def _current(self):
        row = self.files.currentRow()
        return self.entries[row] if 0 <= row < len(self.entries) else None

    def _start(self, job, done):
        if self.worker is not None:
            return
        self.worker = ReviewWorker(job, self)
        for button in self._buttons + [self.apply_btn, self.details_btn]:
            button.setEnabled(False)
        self.files.setEnabled(False)
        self.changes.setEnabled(False)
        self.tone.setEnabled(False)
        self.cancel_btn.setText("작업 취소")
        self.cancel_btn.setEnabled(True)
        self.worker.progress.connect(self.status.setText)
        self.worker.result.connect(done)
        self.worker.failed.connect(self.status.setText)
        self.worker.finished.connect(self._stopped)
        self.worker.start()

    def _stopped(self):
        worker, self.worker = self.worker, None
        worker.deleteLater()
        for button in self._buttons:
            if button is not self.translate_btn:  # 번역 버튼은 선택한 파일에 맞춰 _update_translation_action이 정한다
                button.setEnabled(True)
        self.files.setEnabled(True)
        self.changes.setEnabled(True)
        self.tone.setEnabled(True)
        self.apply_btn.setEnabled(bool(self.previews))
        self._update_translation_action()
        self._update_details_action()
        self.cancel_btn.setText("닫기")
        self.cancel_btn.setEnabled(True)
        if self._close_pending:
            super().reject()

    def _add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "검사할 자막 선택", "", "자막 (*.srt *.ass *.smi)")
        if paths:
            self.scan([Path(p) for p in paths])

    def _add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "검사할 자막 폴더")
        if folder:
            recursive = self.recursive.isChecked()
            def job(cancel, progress):
                paths = []
                for path in Path(folder).rglob("*") if recursive else Path(folder).iterdir():
                    if cancel():
                        raise PipelineCancelled()
                    if path.is_file() and path.suffix.lower() in SUBTITLE_EXTENSIONS:
                        paths.append(path)
                return self._inspect(paths, cancel, progress)
            self._start(job, self._scanned)

    def _inspect(self, paths, cancel, progress):
        known = {e.path.resolve(): e for e in self.entries}
        seen = set()
        entries, errors = [], []
        for i, path in enumerate(paths):
            if cancel():
                raise PipelineCancelled()
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            progress(f"자막 검사 {i + 1}/{len(paths)} · {path.name}")
            try:
                previous = known.get(key)
                if previous is not None and file_hash(path) == previous.digest:
                    continue
                entries.append(inspect_subtitle(previous.path if previous else path, self.config, cancel_check=cancel))
            except PipelineCancelled:
                raise
            except Exception as error:
                errors.append(f"{path.name}: {error}")
        return entries, errors

    def scan(self, paths):
        self._start(lambda cancel, progress: self._inspect(paths, cancel, progress), self._scanned)

    def _scanned(self, result):
        entries, errors = result
        positions = {entry.path: index for index, entry in enumerate(self.entries)}
        refreshed = 0
        for entry in entries:
            if entry.path in positions:
                self.entries[positions[entry.path]] = entry
                self.previews.pop(entry.path, None)
                self.preview_glossaries.pop(entry.path, None)
                refreshed += 1
            else:
                self.entries.append(entry)
        self._fill_files()
        self.status.setText(f"총 {len(self.entries)}개 · 생성 확인 {sum(e.confirmed for e in self.entries)}개 · 읽기 실패 {len(errors)}개"
                            + (f" · 변경된 {refreshed}개 다시 검사 완료 (이전 후보 제외)" if refreshed else "")
                            + ("\n" + "\n".join(errors[:5]) if errors else ""))

    def _fill_files(self):
        checked = {self.files.item(row, 0).data(Qt.UserRole): self.files.item(row, 0).checkState()
                   for row in range(self.files.rowCount()) if self.files.item(row, 0) is not None}
        self.files.blockSignals(True)
        self.files.setRowCount(len(self.entries))
        labels = _file_labels(self.entries)
        row_height = self.files.verticalHeader().defaultSectionSize()
        line_spacing = self.files.fontMetrics().lineSpacing()
        for row, entry in enumerate(self.entries):
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            key = str(entry.path.resolve())
            check.setData(Qt.UserRole, key)
            check.setCheckState(checked.get(key, Qt.Checked if entry.confirmed and entry.editable else Qt.Unchecked))
            self.files.setItem(row, 0, check)
            label = labels[entry.path]
            self.files.setRowHeight(row, row_height + line_spacing if "\n" in label else row_height)
            for col, text in enumerate((label, entry.origin,
                                        "있음" if entry.source_cues else "보기 가능" if entry.provenance_cues else "없음",
                                        f"점검 필요 {len(entry.issues)}줄 · 의미 미검증" + (" · 읽기 전용" if not entry.editable else "")), 1):
                item = QTableWidgetItem(text)
                item.setToolTip(str(entry.path) if col == 1 else entry.note or text)
                self.files.setItem(row, col, item)
        self.files.blockSignals(False)
        self._update_translation_action()
        self.files.resizeColumnToContents(0)
        self.files.resizeColumnToContents(2)
        self.files.resizeColumnToContents(3)
        if self.entries and self.files.currentRow() < 0:
            self.files.selectRow(0)
        self._show_preview()

    def _select_confirmed(self):
        for row, entry in enumerate(self.entries):
            self.files.item(row, 0).setCheckState(Qt.Checked if entry.origin != "출처 불명" and entry.editable else Qt.Unchecked)

    def _update_details_action(self):
        entry = self._current()
        self.details_btn.setEnabled(
            self.worker is None and entry is not None and 0 <= self.changes.currentRow() < len(entry.cues)
        )

    def _show_row_details(self):
        entry = self._current()
        row = self.changes.currentRow()
        if entry is None or not 0 <= row < len(entry.cues):
            return
        cue = entry.cues[row]
        original = entry.source_for_row(row)
        candidate = self.previews.get(entry.path, {}).get(row)
        invoker = self.focusWidget() or self.details_btn
        detail = QDialog(self)
        detail.setWindowTitle(f"{row + 1}번째 자막 · {cue.start:.2f}–{cue.end:.2f}초")
        self._size_for_screen(detail, 700, 520)
        body = QVBoxLayout(detail)
        text = QPlainTextEdit(detail)
        text.setAccessibleName("선택한 자막 줄의 원문과 번역")
        text.setReadOnly(True)
        text.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        text.setPlainText(
            f"원문\n{original.text if original is not None else '확인할 수 있는 원문이 없습니다.'}\n\n"
            f"현재 자막\n{cue.text}\n\n"
            f"새 번역\n{candidate[0] if candidate else '아직 새 번역이 없습니다.'}"
        )
        body.addWidget(text)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("닫기")
        buttons.rejected.connect(detail.reject)
        body.addWidget(buttons)
        text.setFocus()
        detail.exec()
        if self.isVisible() and self.isAncestorOf(invoker) and invoker.isEnabled():
            self.activateWindow()
            invoker.setFocus(Qt.OtherFocusReason)

    def _show_preview(self):
        self.changes.blockSignals(True)
        self.changes.setRowCount(0)
        entry = self._current()
        if entry is None:
            self.changes.blockSignals(False)
            self._update_details_action()
            return
        self.detail_label.setText(str(entry.path) + "\n" + (entry.note or
            ("원문을 사용해 번역을 다시 만들 수 있습니다." if entry.source_cues else "일본어 원문이 없어 문자·형식 검사만 가능합니다. 원본 영상을 연결하면 다시 인식할 수 있습니다.")))
        preview = self.previews.get(entry.path, {})
        issues = dict(entry.issues)
        self.changes.setRowCount(len(entry.cues))
        for row, cue in enumerate(entry.cues):
            candidate = preview.get(row)
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemIsEnabled | (Qt.ItemIsUserCheckable if candidate else Qt.NoItemFlags))
            check.setCheckState(Qt.Checked if candidate and candidate[1] else Qt.Unchecked)
            self.changes.setItem(row, 0, check)
            original = entry.source_for_row(row)
            source = original.text if original is not None else ""
            values = (f"{cue.start:.2f}–{cue.end:.2f}", source, cue.text,
                      candidate[0] if candidate else "", "변경 후보" if candidate else issues.get(row, "검사상 이상 없음 · 의미 미검증"))
            for col, text in enumerate(values, 1):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if col != 4 or not entry.editable:
                    item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                self.changes.setItem(row, col, item)
        if self.problem_only.isChecked():
            for row in range(len(entry.cues)):
                self.changes.setRowHidden(row, row not in issues and row not in preview)
        self.changes.resizeRowsToContents()
        self.changes.blockSignals(False)
        if self.changes.rowCount() > 0 and self.changes.currentRow() < 0:
            self.changes.setCurrentCell(0, 3)
        self._update_details_action()

    def _change_checked(self, item):
        entry = self._current()
        if entry and item.column() == 4 and entry.editable and 0 <= item.row() < len(entry.cues):
            text = item.text().strip()
            row = item.row()
            if text and text != entry.cues[row].text:
                self.previews.setdefault(entry.path, {})[row] = (text, True)
            else:
                self.previews.get(entry.path, {}).pop(row, None)
            self.apply_btn.setEnabled(bool(self.previews))
            QTimer.singleShot(0, self._show_preview)  # 편집 중인 칸을 바로 지우면 안 된다
            return
        if entry and item.column() == 0 and item.row() in self.previews.get(entry.path, {}):
            text, _ = self.previews[entry.path][item.row()]
            self.previews[entry.path][item.row()] = text, item.checkState() == Qt.Checked

    def _auto_improve(self):
        """점검에 걸린 줄 중 이 도구가 쓴 줄만 알아서 고친다: 주석은 AI 없이 지우고, 나머지는 다시 번역한다.
        직접 고친 줄과 출처를 알 수 없는 줄은 건드리지 않는다."""
        selected = [e for e in self._selected() if e.editable]
        base, rows_for, kept = {}, {}, 0
        width, lines = self.config.get("subtitle.max_chars_per_line", 20), self.config.get("subtitle.max_lines", 2)
        for entry in selected:
            mine, skipped = auto_targets(entry)
            kept += skipped
            fixes = {row: (wrap_lines(text, width, lines), True) for row, text in annotation_fixes(entry).items() if row in mine}
            rest = {row for row in mine if row not in fixes} if self._translation_block(entry) is None else set()
            if fixes:
                base[entry.path] = fixes
            if rest:
                rows_for[entry.path] = rest
        if not base and not rows_for:
            self.status.setText("고칠 줄이 없습니다. " + (f"점검은 필요하지만 직접 고쳤거나 출처를 알 수 없는 {kept}줄은 건드리지 않았습니다." if kept else "점검에 걸린 줄이 없습니다."))
            return
        self._kept_note = f" · 직접 고쳤거나 출처 불명인 {kept}줄은 건드리지 않음" if kept else ""
        for path, fixes in base.items():
            self.previews[path] = dict(fixes)
        if rows_for:
            self._translate(rows_for=rows_for, base=base, auto=True)
        else:
            self._show_preview()
            self.apply_btn.setEnabled(bool(self.previews))
            self.status.setText(f"주석 제거 후보 {sum(len(v) for v in base.values())}줄{self._kept_note}.")
            self._finish_action()

    def _translate(self, rows_for=None, base=None, auto=False):
        selected = self._selected()
        eligible = [e for e in selected if self._translation_block(e) is None]
        if auto:
            eligible = [e for e in eligible if e.path in rows_for]
        if not eligible:
            self.status.setText("원문이 있고 편집 가능한 파일을 선택해 주세요. 이중 자막·스타일 보존 불가 파일은 전체 재생성을 이용하세요.")
            return
        only_flagged = auto or self.only_flagged.isChecked()
        if not auto:
            self.config.set("llm.translate_register", ["auto", "casual", "polite"][self.tone.currentIndex()])
            if only_flagged and not any(e.issues for e in eligible):
                self.status.setText("점검 필요한 줄이 없습니다. 전부 새로 번역하려면 '점검 필요한 줄만 다시 번역'을 끄세요.")
                return
        self._auto_run = auto

        def target_rows(entry):
            if auto:
                return rows_for[entry.path]
            flagged = {row for row, _ in entry.issues}
            if entry.tool_rows and not entry.confirmed:  # 직접 고친 줄이 섞인 자막: 도구가 쓴 줄만
                flagged &= entry.tool_rows
            return flagged

        def job(cancel, progress):
            from core.pipeline import _start_server_with_fallback
            from core.translate import translate_cues, TranslateReport
            from core.translate_gemma import translate_cues_gemma, translate_server_args, uses_hymt
            gemma = self.config.get("llm.translate_backend", "translategemma") == "translategemma"
            key = "translate_" if gemma else ""
            log = self.config.resolve_path("paths.cache_dir", "cache") / "subtitle-review.log"
            log.parent.mkdir(parents=True, exist_ok=True)
            server = _start_server_with_fallback(self.config, self.config.resolve_path("llm." + key + "model"),
                self.config.get("llm." + key + "port", 8092 if gemma else 8090),
                self.config.get("llm." + key + "ctx_size", 3072 if gemma else 8192),
                translate_server_args(self.config) if gemma else [], log,
                "llm.hymt_n_gpu_layers" if gemma and uses_hymt(self.config) else "llm." + key + "n_gpu_layers")
            results = {}
            try:
                for i, entry in enumerate(eligible):
                    if cancel():
                        raise PipelineCancelled()
                    progress(f"번역 후보 {i + 1}/{len(eligible)} · {entry.path.name}")
                    flagged_rows = target_rows(entry)
                    if only_flagged and not flagged_rows:
                        continue
                    groups, row_glossaries = [], {}
                    for row, cue in enumerate(entry.source_cues):
                        if only_flagged and row not in flagged_rows:
                            continue
                        terms = dict(self.glossary or glossary_for_row(entry, row))
                        row_glossaries[row] = terms
                        if not groups or groups[-1][0] != terms:
                            groups.append((terms, []))
                        groups[-1][1].append(cue)
                    out, report = {}, TranslateReport(total=sum(len(g) for _, g in groups))
                    for terms, group in groups:
                        translated, partial = (translate_cues_gemma if gemma else translate_cues)(
                            group, server, self.config, glossary=terms,
                            source_lang=entry.metadata.get("source_language", "ja"),
                            target_lang=entry.metadata.get("target_language", "ko"), cancel_check=cancel,
                            on_batch_done=lambda: progress(f"번역 중 · {entry.path.name}"),
                            **({"context_cues": entry.source_cues} if gemma else {}))
                        out.update(translated)
                        report.failed_ids.extend(partial.failed_ids)
                        report.transliterated_ids.extend(partial.transliterated_ids)
                        report.issues.update(partial.issues)
                    flagged = set(report.failed_ids) | set(report.transliterated_ids)
                    replacements = {}
                    for row, source in enumerate(entry.source_cues):
                        if source.id not in out:
                            continue
                        text = wrap_lines(out[source.id], self.config.get("subtitle.max_chars_per_line", 20), self.config.get("subtitle.max_lines", 2))
                        if source.id not in flagged and text != entry.cues[row].text:
                            replacements[row] = (text, True)
                    results[entry.path] = {**(base or {}).get(entry.path, {}), **replacements}, report, row_glossaries
            finally:
                server.stop()
            return results
        self._start(job, self._translated)

    def _translated(self, result):
        for path, (changes, report, glossary) in result.items():
            self.previews[path] = changes
            self.preview_glossaries[path] = glossary
            entry = next(e for e in self.entries if e.path == path)
            entry.note = "후보 생성: " + report.summary() + " · 미번역·음역은 적용 후보에서 제외했습니다."
        self._show_preview()
        self.status.setText(f"번역 후보 준비 완료 · 변경 {sum(len(v[0]) for v in result.values())}줄{getattr(self, '_kept_note', '') if self._auto_run else ''}. 비교 후 선택한 변경만 적용하세요.")
        if self._auto_run:
            QTimer.singleShot(0, self._finish_action)
        else:
            self.detail_toggle.setChecked(True)

    def _apply(self, confirm=True):
        selected = [(entry, {row: value for row, (value, checked) in self.previews.get(entry.path, {}).items() if checked})
                    for entry in self._selected()]
        selected = [(entry, changes) for entry, changes in selected if changes]
        if not selected:
            self.status.setText("적용할 파일과 변경 줄을 선택해 주세요.")
            return
        if confirm and QMessageBox.question(self, "변경 적용", f"선택한 {len(selected)}개 파일의 {sum(len(c) for _, c in selected)}줄을 적용합니다.\n원본 백업을 같은 폴더에 남깁니다. 적용할까요?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        messages = []
        for entry, changes in selected:
            try:
                backup = apply_changes(entry, changes, glossary_by_row=self.preview_glossaries.get(entry.path))
                messages.append(f"적용: {entry.path.name} · 백업 {backup.name}")
                self.previews.pop(entry.path, None)
                self.preview_glossaries.pop(entry.path, None)
                self.entries[self.entries.index(entry)] = inspect_subtitle(entry.path, self.config, legacy=False)
            except Exception as error:
                messages.append(f"실패: {entry.path.name} · {error}")
        self._fill_files()
        self.apply_btn.setEnabled(bool(self.previews))
        if self._auto_run and self._kept_note:
            messages.append(self._kept_note.strip(" ·"))
        self._auto_run = False
        self.status.setText("\n".join(messages))

    def _link_video(self):
        entry = self._current()
        if entry is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "이 자막의 원본 영상 선택", str(entry.path.parent), "영상 (*.mp4 *.mkv *.avi *.mov *.wmv *.ts *.webm *.m4v *.flv *.wav)")
        if path:
            entry.metadata["video"] = path
            self.status.setText(f"연결: {entry.path.name} → {Path(path).name}")

    def _regenerate(self):
        selected = self._selected()
        if not selected:
            self.status.setText("새로 만들 자막에 체크해 주세요.")
            return
        videos, missing = [], []
        for entry in selected:
            path = find_video(entry)
            if path is None:
                missing.append(entry)
            else:
                videos.append(str(path))
        for entry in missing:  # 못 찾은 것만 물어본다
            path, _ = QFileDialog.getOpenFileName(self, f"'{entry.path.name}'의 원본 영상 선택 (건너뛰려면 취소)", str(entry.path.parent),
                                                  "영상 (*.mp4 *.mkv *.avi *.mov *.wmv *.ts *.webm *.m4v *.flv *.wav)")
            if path:
                videos.append(path)
        if not videos:
            self.status.setText("원본 영상을 찾지 못해 새로 만들지 않았습니다.")
            return
        videos = list(dict.fromkeys(videos))
        if QMessageBox.question(self, "새로 만들기", f"영상 {len(videos)}개를 음성 인식부터 처음부터 다시 만듭니다. 시간이 오래 걸리고 기존 자막은 새 결과로 바뀝니다. 진행할까요?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not self._confirm_discard_candidates():
            return
        self.regenerate.emit(videos)
        self.accept()

    def _delete(self):
        selected = self._selected()
        if not selected:
            self.status.setText("삭제할 자막에 체크해 주세요.")
            return
        names = "\n".join(entry.path.name for entry in selected[:8]) + (f"\n… 외 {len(selected) - 8}개" if len(selected) > 8 else "")
        if QMessageBox.question(self, "자막 삭제", f"체크한 자막 {len(selected)}개를 휴지통으로 보냅니다(생성 이력 파일 포함).\n{names}\n삭제할까요?",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        done, errors = set(), []
        for entry in selected:
            try:
                recycle(entry.path)
                if manifest_path(entry.path).exists():
                    recycle(manifest_path(entry.path))
                done.add(entry.path)
            except OSError as error:
                errors.append(f"{entry.path.name}: {error}")
        self.entries = [entry for entry in self.entries if entry.path not in done]
        for path in done:
            self.previews.pop(path, None)
            self.preview_glossaries.pop(path, None)
        self._fill_files()
        self.apply_btn.setEnabled(bool(self.previews))
        self.status.setText(f"휴지통으로 보냄 {len(done)}개" + (" · 실패 " + " / ".join(errors[:3]) if errors else ""))

    def _request_worker_cancel(self):
        self.worker.requestInterruption()
        self.cancel_btn.setEnabled(False)
        self.status.setText("작업 취소 요청 중… 진행 중인 요청이 끝나면 중단합니다.")

    def _cancel_or_close(self):
        if self.worker is not None:
            self._request_worker_cancel()
        else:
            self.reject()

    def _confirm_discard_candidates(self):
        count = sum(len(changes) for changes in self.previews.values())
        if not count:
            return True
        invoker = self.focusWidget()
        discard = QMessageBox.question(
            self, "적용하지 않은 번역 후보",
            f"적용하지 않은 번역 후보가 {count}줄 있습니다. 창을 닫으면 후보와 선택 내역이 저장되지 않습니다. 닫을까요?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes
        if not discard and invoker is not None and self.isVisible() and invoker.isEnabled():
            self.activateWindow()
            invoker.setFocus(Qt.OtherFocusReason)
        return discard

    def reject(self):
        if self._close_pending or not self._confirm_discard_candidates():
            return
        if self.worker is not None:
            self._close_pending = True
            self._request_worker_cancel()
            return
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
