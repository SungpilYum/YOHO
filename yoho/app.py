import sys
from collections import deque
from copy import deepcopy
from pathlib import Path
from time import monotonic
from PySide6.QtCore import Qt, QUrl, QTimer, QSignalBlocker, Signal
from PySide6.QtGui import QAction, QKeySequence, QIcon, QPixmap, QPainter, QPen, QColor
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QFileDialog, QComboBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QSlider, QProgressBar, QMessageBox, QAbstractItemView, QSpinBox,
    QFrame, QDialog, QMenu, QInputDialog, QSizePolicy, QBoxLayout, QCheckBox, QGridLayout)
from .domain import Transcript, timestamp, short_timestamp
from .text_format import format_fillers
from . import __version__
from .preferences import DEVELOPER_ENGINES, Preferences
from .dialogs import SettingsDialog, SpeakerNamesDialog, ExportDialog
from .worker import Worker
from . import engine
from .theme import apply_theme, set_button_role, TranscriptDelegate, SPEAKER_ID_ROLE, SPEAKER_NAME_ROLE
from .correction import CorrectionTable, CorrectionTextEdit, EDIT_COLUMNS, ROW_SHORTCUTS
from .transcript_rows import RowEdit, consecutive_runs, merged_row, merged_turn
from .workspace_ui import WorkspaceController

AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".wma", ".mp4", ".mov", ".m4v"}


def supported_file(path):
    p = Path(path)
    return p.is_file() and (p.suffix.lower() in AUDIO_EXTENSIONS or p.suffix.lower()=='.yoho' or p.name.lower().endswith(".yoho.json"))


class MainWindow(QMainWindow):
    job_completed = Signal(str)
    show_transcription_updates = True
    ready_to_transcribe = '준비됐습니다. 시작을 누르면 변환하고 작업을 자동 저장합니다.'

    def __init__(self, preferences=None, workspace_root=None, workspace_enabled=True, *, light=False, inference=None,
                 apply_initial_theme=True):
        super().__init__()
        self.light, self.inference = light, inference
        self.preferences = preferences if preferences is not None else Preferences.load()
        if apply_initial_theme:
            apply_theme(self.preferences)
        if not light:
            from .expressions import ready as expressions_ready
            if not expressions_ready():self.preferences.expressions=False
        self.setWindowTitle(f"{'YOHO Light' if light else 'YOHO'} {__version__} · You Only Hear Once")
        self.resize(1080, 760)
        self.setAcceptDrops(True)
        self.doc, self.project_path, self.worker = None, None, None
        self.dirty, self.segment_end = False, None
        self._text_edits = set()
        self._correction_undo = deque(maxlen=10)
        self._correction_redo = deque(maxlen=10)
        self._refresh_pending = False
        self._playing_row = -1
        self.review_group_numbers = {}
        self._compact_header = False
        marker = QPixmap(12, 12)
        marker.fill(Qt.GlobalColor.transparent)
        painter = QPainter(marker)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#A6772E"), 2))
        painter.drawLine(3, 9, 9, 3)
        painter.drawLine(5, 10, 10, 5)
        painter.drawLine(2, 10, 5, 10)
        painter.end()
        self._edited_icon = QIcon(marker)
        self.player = QMediaPlayer(self)
        self.audio_output = QAudioOutput(self)
        self.player.setAudioOutput(self.audio_output)
        self.player.setPlaybackRate(self.preferences.playback_rate)
        self.player.positionChanged.connect(self.on_position)
        self.player.durationChanged.connect(self.on_duration)
        self.player.errorOccurred.connect(lambda *args: self.status.setText(f"재생 오류: {self.player.errorString()}"))
        self.player.playbackStateChanged.connect(self.play_state)
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        brand = QLabel(("YOHO Light" if light else "YOHO") + " <span style='font-size:13px'>You Only Hear Once</span>")
        brand.setStyleSheet("font-size:30px;font-weight:700")
        header.addWidget(brand)
        header.addStretch()
        self.theme_toggle=QCheckBox('다크 모드');self.theme_toggle.setChecked(self.preferences.theme=='dark')
        self.theme_toggle.toggled.connect(self.toggle_theme);header.addWidget(self.theme_toggle)
        self.settings_btn = self.button("설정", self.open_settings, header)
        layout.addLayout(header)
        self.drop_zone = QFrame()
        self.drop_zone.setObjectName("dropZone")
        drop = QVBoxLayout(self.drop_zone)
        self.drop_layout = drop
        drop.setContentsMargins(24, 20, 24, 20)
        drop.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_zone.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.filename = QLabel("YOHO 작업을 여기에 놓으세요" if light else "녹음 파일을 여기에 놓으세요")
        self.filename.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.filename.setWordWrap(True)
        self.filename.setStyleSheet("font-size:20px;font-weight:600")
        drop.addWidget(self.filename)
        self.drop_hint = QLabel("원본 녹음과 연결해 들으면서 교정하세요." if light else "PC 안에서 변환하고, 들으며 다듬으세요.")
        self.drop_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_hint.setObjectName("muted")
        drop.addWidget(self.drop_hint)
        choose = QHBoxLayout()
        choose.addStretch()
        self.open_audio = self.button("파일 선택", self.import_audio, choose)
        self.open_audio.setObjectName("primaryButton" if light else "secondaryButton")
        choose.addStretch()
        drop.addLayout(choose)
        layout.addWidget(self.drop_zone)
        flow = QHBoxLayout()
        self.speaker_count_label = QLabel("예상 화자 수")
        flow.addWidget(self.speaker_count_label)
        self.speaker_mode = QComboBox()
        self.speaker_mode.addItem("자동 감지", "auto")
        self.speaker_mode.addItem("예상 화자 수", "hint")
        self.speaker_mode.addItem("최대 인원 제한", "fixed")
        self.speaker_mode.hide()  # Stable mode values retained for saved work.
        self.speaker_auto = QCheckBox("자동")
        self.speaker_auto.setObjectName('speakerAuto')
        self.speaker_auto.setToolTip('켜면 녹음에서 화자 수를 자동으로 감지합니다.')
        self.speaker_auto.toggled.connect(self.set_speaker_auto)
        self.speaker_count = QSpinBox()
        self.speaker_count.setRange(1, 50)
        self.speaker_count.setValue(2)
        self.speaker_count.setSuffix("명")
        self.speaker_count.setEnabled(True)
        self.speaker_count.setVisible(not self.light)
        flow.addWidget(self.speaker_count)
        flow.addWidget(self.speaker_auto)
        self.speaker_mode.currentIndexChanged.connect(self.update_speaker_options)
        self.set_speaker_auto(False)
        flow.addStretch()
        self.action_layout=QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self.action_layout.addLayout(flow)
        flow=QHBoxLayout()
        self.action_layout.addLayout(flow,1)
        self.cancel_btn = self.button("취소", self.cancel_work, flow)
        self.cancel_btn.setObjectName("stopButton")
        self.cancel_btn.setVisible(False)
        self.transcribe_btn = self.button("시작", self.start_or_stop, flow)
        self.resume_transcription_btn=self.button('전사 이어서',self.resume_transcription,flow)
        self.resume_transcription_btn.setObjectName("primaryButton")
        self.resume_transcription_btn.setEnabled(False)
        self.speaker_analyze_btn=self.button('화자 분석',self.start_speaker_analysis,flow)
        self.speaker_analyze_btn.setObjectName("secondaryButton")
        self.speaker_analyze_btn.setEnabled(False)
        self.transcribe_btn.setObjectName("primaryButton")
        self.transcribe_btn.setMinimumWidth(100)
        self.transcribe_btn.setEnabled(False)
        self.export_btn = self.button("내보내기", self.export_dialog, flow)
        self.export_btn.setObjectName("secondaryButton")
        self.export_btn.setEnabled(False)
        if light:
            for widget in (self.speaker_count_label, self.speaker_auto, self.speaker_count, self.transcribe_btn,
                           self.resume_transcription_btn, self.speaker_analyze_btn):
                widget.hide()
        layout.addLayout(self.action_layout)
        self.results = QWidget()
        result_layout = QVBoxLayout(self.results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_header = QHBoxLayout()
        title = QLabel("축어록")
        title.setStyleSheet("font-size:18px;font-weight:600")
        result_header.addWidget(title)
        self.count = QLabel("")
        self.count.setObjectName("metadata")
        result_header.addWidget(self.count)
        result_header.addStretch()
        self.names_btn = self.button("화자 이름", self.rename_speakers, result_header)
        self.names_btn.setEnabled(False)
        self.expressions_btn = self.button("비언어 분석", self.analyze_expressions, result_header)
        self.expressions_btn.setEnabled(False)
        self.expressions_btn.hide()
        result_layout.addLayout(result_header)
        speaker_key = '⌘' if sys.platform == 'darwin' else 'Ctrl'
        self.correction_legend = QLabel(f"더블클릭 듣기·교정　·　Enter 다음 행　·　우클릭 행 메뉴　·　{speaker_key}+1~9 화자 변경")
        self.correction_legend.setObjectName("correctionLegend")
        self.correction_legend.setWordWrap(True)
        result_layout.addWidget(self.correction_legend)
        self.table = CorrectionTable(self)
        self.table.setHorizontalHeaderLabels(["시각", "끝", "화자", "대화", "비언어"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(4, 140)
        self.table.horizontalHeaderItem(4).setToolTip("")
        for col, width in [(0, 84), (2, 120)]:
            self.table.setColumnWidth(col, width)
        header = self.table.horizontalHeader()
        header.moveSection(header.visualIndex(0), 4)
        self.table.setColumnHidden(1, True)
        numbers = self.table.verticalHeader()
        numbers.setSectionsClickable(True)
        numbers.sectionClicked.connect(self.row_number_menu)
        numbers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        numbers.customContextMenuRequested.connect(lambda pos: self.row_number_menu(numbers.logicalIndexAt(pos)))
        self.table.verticalHeader().setMinimumSectionSize(self.minimum_transcript_row_height())
        self.table.setShowGrid(False)
        from .columns import ColumnControls
        self.table.columns=ColumnControls(self.table)
        self.table.setItemDelegate(TranscriptDelegate(self))
        self._row_resize_timer = QTimer(self)
        self._row_resize_timer.setSingleShot(True)
        self._row_resize_timer.timeout.connect(self.resize_transcript_rows)
        self._zoom_save_timer = QTimer(self)
        self._zoom_save_timer.setSingleShot(True)
        self._zoom_save_timer.timeout.connect(self.save_font_preference)
        self.table.horizontalHeader().sectionResized.connect(
            lambda col, old, new: self._row_resize_timer.start(80) if col in (3,4) else None)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        self.table.setWordWrap(True)
        self.table.setToolTip("")
        self.table.cellChanged.connect(self.edit_cell)
        self.table.cellDoubleClicked.connect(self.double_click)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.row_menu)
        result_layout.addWidget(self.table, 1)
        self.results.setVisible(False)
        layout.addWidget(self.results, 1)
        self.playback = QWidget()
        self.playback.setObjectName("playbackBar")
        controls = QHBoxLayout(self.playback)
        controls.setContentsMargins(12, 10, 12, 10)
        self.play_btn = self.button("▶ 재생", self.toggle_play, controls)
        self.play_btn.setObjectName("secondaryButton")
        self.clock = QLabel("00:00:00.000")
        controls.addWidget(self.clock)
        self.seek = QSlider(Qt.Orientation.Horizontal)
        self.seek.sliderMoved.connect(self.seek_to)
        controls.addWidget(self.seek, 1)
        self.replay_button = self.button("다시 듣기", self.play_selected, controls)
        self.replay_button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.replay_button.setToolTip("F4 · 현재 줄 다시 듣기\nShift+F4 · 앞뒤 1초와 함께 듣기")
        self.correction_legend.setToolTip("Shift+Enter 이전 행 · Tab 열 이동 · F4 다시 듣기 · Shift+F4 앞뒤 1초 포함 · Ctrl+휠 글자 크기")
        self.playback.setVisible(False)
        layout.addWidget(self.playback)
        self.progress_box=QFrame();self.progress_box.setObjectName('progressBox')
        panel=QVBoxLayout(self.progress_box);panel.setContentsMargins(10,6,10,6);panel.setSpacing(5)
        meters = QGridLayout()
        meters.setHorizontalSpacing(9)
        meters.setVerticalSpacing(4)
        meters.setColumnStretch(1, 1)
        self.progress_name = QLabel('전사')
        self.progress_caption = QLabel()
        self.progress = QProgressBar()
        self.speaker_name = QLabel('화자 연결')
        self.speaker_caption = QLabel()
        self.speaker_meter = QProgressBar()
        self.speaker_meter.setObjectName('speakerMeter')
        for row, name, meter, caption in (
            (0, self.progress_name, self.progress, self.progress_caption),
            (1, self.speaker_name, self.speaker_meter, self.speaker_caption),
        ):
            meter.setAccessibleName(name.text())
            meter.setTextVisible(False)
            caption.setObjectName('metadata')
            caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            caption.setWordWrap(True)
            meters.addWidget(name, row, 0)
            meters.addWidget(meter, row, 1)
            meters.addWidget(caption, row, 2)
        panel.addLayout(meters)
        self.timing_caption=QLabel('');self.timing_caption.setWordWrap(True);self.timing_caption.setObjectName('metadata')
        panel.addWidget(self.timing_caption)
        self.execution_labels = {}
        for phase in ('asr', 'speakers'):
            badge = QLabel()
            badge.setObjectName('metadata')
            badge.setWordWrap(True)
            badge.hide()
            panel.addWidget(badge)
            self.execution_labels[phase] = badge
        self._completed_job = None
        self.status=QLabel('녹음은 외부 서버로 전송되지 않습니다.');self.status.setWordWrap(True);self.status.setObjectName('status')
        panel.addWidget(self.status)
        layout.insertWidget(3,self.progress_box)
        for shortcut, handler in [("Ctrl+O", self.import_audio), ("Ctrl+S", self.save_work),
                                   ("Ctrl+Space", self.toggle_play), ("F4", self.play_selected),
                                   ("Shift+F4", lambda: self.play_segment(self.table.currentRow(), context_ms=1000))]:
            action = QAction(self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(handler)
            self.addAction(action)
        self.workspace=WorkspaceController(self,layout,workspace_root,workspace_enabled)
        self.player.seekableChanged.connect(lambda _: self.workspace.restore_playhead())
        self.player.mediaStatusChanged.connect(lambda _: self.workspace.restore_playhead())
        from .revision_ui import RevisionControls
        self.revision_controls=RevisionControls(self)
        self._retranscription_edits={}
        self._retranscription_map={}
        from .job_panel import JobPanel
        self.job_panel=JobPanel(self);self.job_panel.refresh()

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'action_layout'):
            self.action_layout.setDirection(QBoxLayout.Direction.TopToBottom if self.width()<940 else QBoxLayout.Direction.LeftToRight)

    def button(self, label, handler, layout):
        button = QPushButton(label)
        button.clicked.connect(handler)
        layout.addWidget(button)
        return button

    def set_speaker_auto(self, automatic):
        mode = 'auto' if automatic else 'fixed' if self.preferences.limit_speakers else 'hint'
        self.speaker_mode.setCurrentIndex(self.speaker_mode.findData(mode))
        self.update_speaker_options()

    def update_speaker_options(self):
        mode = self.speaker_mode.currentData()
        blocker = QSignalBlocker(self.speaker_auto)
        self.speaker_auto.setChecked(mode == 'auto')
        self.speaker_count_label.setText("최대 화자 수" if mode == 'fixed' else "예상 화자 수")
        self.speaker_count.setVisible(not self.light)
        self.speaker_count.setEnabled(self.worker is None and mode != 'auto')

    def transcript_font_size(self, column):
        return self.preferences.transcript_font_px - (0 if column == 3 else 3 if column in (0,1) else 2)

    def transcript_row_padding(self):
        return 4 if self.preferences.layout_density == 'compact' else 8

    def minimum_transcript_row_height(self):
        return self.preferences.transcript_font_px + self.transcript_row_padding() * 2 + 10

    def revision_button_height(self):
        return 18 if self.preferences.layout_density == 'compact' else 24

    def resize_transcript_rows(self):
        anchor = self.table.capture_anchor()
        self.table.verticalHeader().setMinimumSectionSize(self.minimum_transcript_row_height())
        self.table.resizeRowsToContents()
        self.table.restore_anchor(anchor)
        delegate = self.table.itemDelegate()
        if delegate.editing_cell() is not None and delegate.active_editor.column in (3, 4):
            delegate.style_text_editor(delegate.active_editor, delegate.active_editor.column)

    def zoom_transcript(self, steps):
        size = max(12, min(30, self.preferences.transcript_font_px + steps))
        if size == self.preferences.transcript_font_px:
            return
        self.preferences.transcript_font_px = size
        self.resize_transcript_rows()
        editor = self.table.itemDelegate().active_editor
        if editor is not None:
            from shiboken6 import isValid
            if isValid(editor) and editor.column == 2:
                self.table.itemDelegate().style_speaker_editor(editor)
        self.table.viewport().update()
        self._zoom_save_timer.start(600)

    def save_font_preference(self):
        try:
            self.preferences.save()
        except OSError as exc:
            self.status.setText(f'글자 크기 설정을 저장하지 못했습니다: {exc}')

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if self.worker is None and len(urls) == 1 and urls[0].isLocalFile() and supported_file(urls[0].toLocalFile()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if self.worker is None and len(urls) == 1 and urls[0].isLocalFile() and supported_file(urls[0].toLocalFile()):
            if self.load_path(Path(urls[0].toLocalFile())):
                event.acceptProposedAction()
                return
        event.ignore()

    def confirm_discard(self):
        self.table.itemDelegate().commit_active()
        if self.workspace.path is not None:
            return self.workspace.flush(checkpoint=True)
        if not self.dirty:
            return True
        choice = QMessageBox.question(self, "수정 내용 저장", "현재 축어록의 수정 내용을 저장할까요?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Save:
            return self.save_project()
        return choice == QMessageBox.StandardButton.Discard

    def import_audio(self):
        path, _ = QFileDialog.getOpenFileName(self, "파일 선택", "", "녹음 (*.wav *.mp3 *.m4a *.flac *.ogg *.aac *.wma *.mp4 *.mov *.m4v);;YOHO 작업 (*.yoho *.yoho.json)")
        if path:
            self.load_path(Path(path))

    def load_path(self, path, *, create_new=False):
        if self.worker or not supported_file(path):
            self.status.setText("지원하는 녹음 또는 YOHO 프로젝트 한 개를 선택하세요.")
            return False
        if not self.confirm_discard():
            return False
        try:
            if path.suffix.lower()=='.yoho':
                return self.workspace.open_work_file(path)
            if path.name.lower().endswith(".yoho.json"):
                doc = Transcript.load(path)
                if not Path(doc.audio_path).is_file():
                    replacement, _ = QFileDialog.getOpenFileName(self, "원본 녹음 위치를 지정하세요")
                    if not replacement:
                        return False
                    doc.audio_path = replacement
                if self.workspace.enabled:
                    return self.workspace.open_audio(Path(doc.audio_path),imported=doc,portable_path=path)
                self.doc, self.project_path = doc, path
            else:
                if self.workspace.enabled:
                    return self.workspace.open_audio(path, create_new=create_new)
                self.doc, self.project_path = Transcript(str(path.resolve())), None
            self.set_doc()
            self.status.setText("화자 수를 선택하고 시작을 누르세요." if not self.doc.segments else "프로젝트를 불러왔습니다.")
            return True
        except Exception as exc:
            self.show_error(str(exc))
            return False

    def load_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "작업 열기", "", "YOHO (*.yoho *.yoho.json)")
        if path:
            self.load_path(Path(path))

    def set_doc(self):
        self.review_group_numbers.clear()
        self._retranscription_edits={};self._retranscription_map={}
        self._correction_undo.clear()
        self._correction_redo.clear()
        self.table.itemDelegate().close_active()
        self._text_edits = {s.id for s in self.doc.segments if s.text_edited}
        self.player.stop()
        self.segment_end = None
        self.player.setSource(QUrl.fromLocalFile(self.doc.audio_path))
        self.filename.setText(Path(self.doc.audio_path).name)
        self.filename.setToolTip(self.doc.audio_path)
        self.drop_hint.setText("다른 파일을 놓으면 녹음을 바꿀 수 있습니다.")
        self.refresh_table()
        self.transcribe_btn.setEnabled(self.worker is None)
        self.export_btn.setEnabled(self.worker is None)
        self.names_btn.setEnabled(bool(self.doc.segments) and self.worker is None)
        self.expressions_btn.setEnabled(bool(self.doc.segments) and self.worker is None)
        self.playback.setVisible(True)
        if self.doc.speaker_mode in ("auto", "fixed", "hint"):
            self.set_speaker_auto(self.doc.speaker_mode == "auto")
            if self.doc.requested_speakers is not None:
                self.speaker_count.setValue(self.doc.requested_speakers)
        self.dirty = False

    def displayed_text(self, segment):
        return format_fillers(segment.text, self.preferences.filler_parentheses, segment.text_edited)

    def display_speaker_label(self, speaker):
        if speaker.startswith('확인 · '):
            number = self.review_group_numbers.setdefault(speaker, len(self.review_group_numbers) + 1)
            return f'확인 {number}'
        name = self.doc.speaker_names.get(speaker)
        return f'{speaker} · {name}' if name else speaker

    def compact_header(self, compact):
        if compact == self._compact_header:
            return
        self._compact_header = compact
        self.drop_layout.setDirection(QBoxLayout.Direction.LeftToRight if compact else QBoxLayout.Direction.TopToBottom)
        self.drop_layout.setContentsMargins(18,10,14,10) if compact else self.drop_layout.setContentsMargins(24,20,24,20)
        self.drop_layout.setStretch(0,1 if compact else 0)
        self.filename.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft if compact else Qt.AlignmentFlag.AlignCenter)
        self.filename.setStyleSheet(f"font-size:{14 if compact else 20}px;font-weight:600")
        self.drop_hint.setVisible(not compact)
        self.open_audio.setText("파일 바꾸기" if compact else "파일 선택")
        self.drop_zone.setMaximumHeight(68 if compact else 16777215)
        self.drop_zone.setProperty("compact",compact)
        self.drop_zone.style().unpolish(self.drop_zone)
        self.drop_zone.style().polish(self.drop_zone)

    def refresh_table(self):
        anchor = self.table.capture_anchor() if self.table.itemDelegate().editing_cell() is not None else None
        has_results = bool(self.doc.segments)
        self.results.setVisible(has_results)
        self.compact_header(has_results)
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.doc.segments))
        editing_cell = self.table.itemDelegate().editing_cell()
        changed_rows = set()
        for row, s in enumerate(self.doc.segments):
            name = self.doc.speaker_names.get(s.speaker)
            original = s.versions.get('speaker', {}).get('ai')
            if original and original.startswith('확인 · '):
                self.display_speaker_label(original)
            speaker = self.display_speaker_label(s.speaker)
            for col, value in enumerate([short_timestamp(s.start), timestamp(s.end), speaker, self.displayed_text(s), s.expression]):
                item = self.table.item(row, col)
                if item is not None and (row,col) == editing_cell:
                    if not self._refresh_pending:
                        self._refresh_pending = True
                        QTimer.singleShot(100, self.deferred_refresh)
                    continue
                if item is None:
                    item = QTableWidgetItem(value)
                    self.table.setItem(row, col, item)
                    changed_rows.add(row)
                elif item.text() != value:
                    item.setText(value)
                    changed_rows.add(row)
                edited = (col == 2 and s.speaker_edited) or (col == 3 and s.text_edited) or (col == 4 and s.expression_source == "edited")
                item.setForeground(QColor(getattr(self.preferences,self.preferences.theme+('_user' if edited else '_ai'))))
                if col == 2:
                    item.setData(SPEAKER_ID_ROLE,s.speaker)
                    item.setData(SPEAKER_NAME_ROLE,name or "")
                    item.setToolTip("")
                from .revisions import FIELDS
                has_user=col in FIELDS and s.versions.get(FIELDS[col],{}).get('user') is not None
                item.setIcon(self._edited_icon if edited or has_user else QIcon())
                item.setToolTip("")
                if col < 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        self.table.blockSignals(False)
        for row in changed_rows:
            self.table.resizeRowToContents(row)
        self.table.restore_anchor(anchor)
        self.refresh_count()
        if hasattr(self,'job_panel'):self.job_panel.refresh()

    def other_job_running(self):
        return False

    def refresh_count(self):
        from .resume import can_continue
        available = self.worker is None and not self.other_job_running()
        self.resume_transcription_btn.setEnabled(available and can_continue(self.doc.resume_data))
        self.speaker_analyze_btn.setEnabled(available and bool(self.doc.segments))
        detail = f" · 화자 {self.doc.detected_speakers}명" if self.doc.detected_speakers is not None else ""
        phase = {"transcribing": " · 음성 변환 중", "expressions": " · 비언어 분석 중", "cancelled": " · 중단됨", "error": " · 처리 중 오류"}.get(self.doc.processing_state, "")
        self.count.setText(f"{len(self.doc.segments)}개 구간{detail}{phase}")
        if 'until' in self.doc.resume_data and not self.doc.resume_data.get('complete'):
            self.count.setText(self.count.text()+f" · {timestamp(self.doc.resume_data.get('until',0))}까지 변환 저장")
        unmatched=sum(s.revision_unmatched for s in self.doc.segments)
        if unmatched:self.count.setText(self.count.text()+f' · 이전 수정 {unmatched}개 연결 확인 필요')

    def deferred_refresh(self):
        self._refresh_pending = False
        if self.doc:
            if self.table.itemDelegate().editing_cell() is not None:
                self._refresh_pending = True
                QTimer.singleShot(100,self.deferred_refresh)
                return
            self.refresh_table()

    def receive_transcription_snapshot(self, incoming):
        if self.show_transcription_updates:
            self.apply_partial(incoming)

    def apply_partial(self, incoming, *, preserve_order=False):
        """Merge worker snapshots by immutable ID, preserving GUI edits and playback."""
        from copy import deepcopy
        incoming = deepcopy(incoming)
        current = {s.id: s for s in self.doc.segments} if self.doc else {}
        from .revisions import apply, merge
        for segment in incoming.segments:
            first_match=False
            ai_id=segment.id
            segment.id=self._retranscription_map.get(ai_id,ai_id)
            old = current.get(segment.id)
            if old is None:
                candidates=[s for s in self._retranscription_edits.values() if abs(s.start-segment.start)<.15 and abs(s.end-segment.end)<.15]
                if len(candidates)==1:
                    old=current.get(candidates[0].id,candidates[0]);segment.id=old.id
                    first_match=ai_id not in self._retranscription_map
                    self._retranscription_map[ai_id]=old.id
            if old is not None:
                for field in segment.versions:
                    apply(segment, field, 'ai')
                merge(segment,old,prefer_user=first_match or old.revision_unmatched)
                if old.speaker_edited:
                    segment.speaker = old.speaker
                    segment.speaker_edited = True
                if segment.id in self._text_edits:
                    changed = old.text != self.displayed_text(segment)
                    segment.text = old.text
                    segment.text_edited = True
                    if changed and old.expression_source != "edited":
                        segment.expression = ""
                        segment.expression_evidence = {"text_changed": True}
                if old.expression_source == "edited":
                    segment.expression = old.expression
                    segment.expression_source = "edited"
                    segment.expression_evidence = old.expression_evidence
        matched={s.id for s in incoming.segments}
        for segment_id,old in self._retranscription_edits.items():
            if segment_id not in matched:
                retained=deepcopy(current.get(segment_id,old));retained.revision_unmatched=True
                incoming.segments.append(retained)
        if self._retranscription_edits:incoming.segments.sort(key=lambda s:s.start)
        if preserve_order and not incoming.resume_data.get("silence_rows_added"):
            order = {segment_id: index for index, segment_id in enumerate(current)}
            incoming.segments.sort(key=lambda segment: order.get(segment.id, len(order)))
        if incoming.resume_data and self._retranscription_map:
            from .resume import remap_speaker_evidence
            incoming.resume_data['revision_id_map']={**incoming.resume_data.get('revision_id_map',{}),**self._retranscription_map}
            if 'draft_ids' in incoming.resume_data:
                incoming.resume_data['draft_ids']=[self._retranscription_map.get(key,key) for key in incoming.resume_data['draft_ids']]
            raw=incoming.resume_data.get('raw_speakers',{})
            raw.update({old:raw[new] for new,old in self._retranscription_map.items() if new in raw})
            remap_speaker_evidence(incoming.resume_data, self._retranscription_map)
        if self.doc:
            incoming.speaker_names.update(self.doc.speaker_names)
            incoming.media_duration = self.doc.media_duration or incoming.media_duration
        if incoming.detected_speakers is not None and any(s.speaker_edited for s in incoming.segments):
            incoming.detected_speakers = len({s.speaker for s in incoming.segments if s.speaker not in ('', '미지정')})
        self.doc = incoming
        self.dirty = True
        self.refresh_table()
        self.export_btn.setEnabled(bool(self.doc.segments))
        self.workspace.mark(data=True)
        if incoming.resume_data:self.workspace.save_now()

    def edit_cell(self, row, col):
        # Icon/tooltip changes also emit cellChanged; they are presentation only.
        blocker = QSignalBlocker(self.table)
        if self.doc and col == 3:
            from .revisions import edit
            edit(self.doc.segments[row],'text',self.table.item(row,col).text())
            self.doc.segments[row].text_edited = True
            self.table.item(row, col).setForeground(QColor(getattr(self.preferences,self.preferences.theme+"_user")))
            self.table.item(row, col).setIcon(self._edited_icon)
            self.table.item(row, col).setToolTip("")
            self._text_edits.add(self.doc.segments[row].id)
            self.dirty = True
            self.workspace.mark(data=True)
        elif self.doc and col == 4:
            segment = self.doc.segments[row]
            from .revisions import edit
            edit(segment,'expression',self.table.item(row,col).text())
            segment.expression_source = "edited"
            self.table.item(row, col).setForeground(QColor(getattr(self.preferences,self.preferences.theme+"_user")))
            self.table.item(row, col).setIcon(self._edited_icon)
            self.table.item(row, col).setToolTip("")
            self.dirty = True
            self.workspace.mark(data=True)

    def restore_revision(self,segment_id,col,source):
        from .revisions import FIELDS,apply
        row=self.correction_row(segment_id)
        if row is None or col not in FIELDS:return False
        if not apply(self.doc.segments[row],FIELDS[col],source):return False
        if col==3:
            if source=='user':self._text_edits.add(segment_id)
            else:self._text_edits.discard(segment_id)
        if col==2 and self.doc.detected_speakers is not None:
            self.doc.detected_speakers=len({s.speaker for s in self.doc.segments if s.speaker not in ('', '미지정')})
        self.dirty=True;self.refresh_table();self.workspace.mark(data=True);self.workspace.save_now()
        return True

    def double_click(self, row, col):
        if col < 2:
            self.play_segment(row)
        elif col in EDIT_COLUMNS and self.doc and 0 <= row < len(self.doc.segments):
            segment_id = self.doc.segments[row].id
            QTimer.singleShot(0, self, lambda: self.begin_correction(segment_id, col, play=col == 3))

    def correction_row(self, segment_id):
        if self.doc:
            return next((i for i,s in enumerate(self.doc.segments) if s.id == segment_id), None)
        return None

    def correction_speakers(self):
        from .diarization import speaker_label
        speakers = dict.fromkeys(s.speaker for s in self.doc.segments if s.speaker)
        speakers.update(dict.fromkeys(self.doc.speaker_names))
        if self.speaker_mode.currentData() == "fixed":
            speakers.update(dict.fromkeys(speaker_label(i) for i in range(self.speaker_count.value())))
        bookmark=self.workspace.bookmark
        if bookmark.get('column')==2 and isinstance(bookmark.get('draft'),str) and bookmark['draft']:
            speakers[bookmark['draft']]=None
        return list(speakers)

    def begin_correction(self, segment_id, col, play=False, anchor_y=None):
        row = self.correction_row(segment_id)
        if row is None or col not in EDIT_COLUMNS:
            return
        visible=[c for c in EDIT_COLUMNS if not self.table.columns.is_collapsed(c)]
        if not visible:return
        if col not in visible:col=min(visible,key=lambda c:abs(c-col))
        delegate = self.table.itemDelegate()
        active = delegate.active_editor
        already_editing = active is not None and not active.finishing and active.segment_id == segment_id and active.column == col
        if not already_editing:
            self.refresh_table()
            self.table.setCurrentCell(row,col)
            self.table.scrollToItem(self.table.item(row,col),QAbstractItemView.ScrollHint.EnsureVisible)
            self.table.editItem(self.table.item(row,col))
        if anchor_y is not None:
            # Keep the intended position through the wrapped editor's next layout pass.
            self.table.doItemsLayout()
            self.table.restore_anchor((segment_id, max(0, min(anchor_y, self.table.viewport().height()-self.table.rowHeight(row)))))
            editor = delegate.active_editor
            if isinstance(editor, CorrectionTextEdit):
                editor.layout_anchor_y = anchor_y
                editor.layout_position_y = self.table.rowViewportPosition(row)
        if play:
            self.play_segment(row)

    def correction_target(self, segment_id, col, rows, columns):
        row = self.correction_row(segment_id)
        if row is None:
            return
        target_row = max(0,min(len(self.doc.segments)-1,row+rows))
        visible=[c for c in EDIT_COLUMNS if not self.table.columns.is_collapsed(c)]
        if not visible:return
        current=min(range(len(visible)),key=lambda i:abs(visible[i]-col))
        target_col=visible[max(0,min(len(visible)-1,current+columns))]
        return self.doc.segments[target_row].id, target_col

    def advance_correction(self, segment_id, col, rows, columns, anchor_y=None):
        target = self.correction_target(segment_id, col, rows, columns)
        if target is None:
            return
        if anchor_y is None:
            anchor_y = self.table.rowViewportPosition(self.correction_row(segment_id))
        self.begin_correction(*target, play=target[0] != segment_id, anchor_y=anchor_y)

    def correction_state(self, segment_id, col):
        from .revisions import FIELDS, correction_state

        index = self.correction_row(segment_id)
        if index is None:
            return
        return correction_state(self.doc.segments[index], FIELDS[col])

    def record_correction(self, segment_id, col, before, direction, anchor_y):
        after = {key: self.correction_state(segment_id, int(key)) for key in before}
        target = self.correction_target(segment_id, col, *direction) or (segment_id, col)
        if after != before and all(state is not None for state in (*before.values(), *after.values())):
            self.push_correction((segment_id, col, before, after, target, anchor_y))

    def push_correction(self, entry):
        self._correction_undo.append(entry)
        self._correction_redo.clear()

    def replay_correction(self, redo):
        history = self._correction_redo if redo else self._correction_undo
        if not history or not self.apply_correction(history[-1], redo):
            return False
        (self._correction_undo if redo else self._correction_redo).append(history.pop())
        return True

    def can_replay_correction(self, redo):
        return bool(self._correction_redo if redo else self._correction_undo)

    def apply_correction(self, entry, redo):
        from .revisions import FIELDS, restore_correction

        if isinstance(entry, RowEdit):
            return self.apply_row_edit(entry, redo)
        if isinstance(entry, dict) and 'speaker_merge' in entry:
            return self.apply_speaker_merge(entry['speaker_merge'], redo)
        segment_id, col, before, after, target, anchor_y = entry
        index = self.correction_row(segment_id)
        if index is None:
            return False
        self.table.itemDelegate().close_active()
        row = self.doc.segments[index]
        if not isinstance(before, dict):
            before, after = {str(col): before}, {str(col): after}
        saved_fields, previous_fields = (after, before) if redo else (before, after)
        for column, saved in saved_fields.items():
            restore_correction(row, FIELDS[int(column)], saved, previous_fields[column])
        if '3' in saved_fields:
            if row.text_edited:
                self._text_edits.add(segment_id)
            else:
                self._text_edits.discard(segment_id)
        if self.doc.detected_speakers is not None:
            self.doc.detected_speakers = len({s.speaker for s in self.doc.segments if s.speaker not in ('', '미지정')})
        self.dirty = True
        self.refresh_count()
        self.workspace.mark(data=True)
        self.begin_correction(*(target if redo else (segment_id, col)), anchor_y=anchor_y)
        self.workspace.save_now()
        return True

    def commit_correction(self, segment_id, col, value):
        row = self.correction_row(segment_id)
        if row is None:
            return
        if col == 2:
            self.assign_speaker(row, value, allow_new=True)
        elif col in (3,4):
            blocker = QSignalBlocker(self.table)
            self.table.item(row,col).setText(value)
            self.edit_cell(row,col)
            self.table.resizeRowToContents(row)

    def acknowledge_review(self, segment_id):
        from .review_warnings import acknowledge

        row = self.correction_row(segment_id)
        if row is not None and acknowledge(self.doc.segments[row]):
            self.dirty = True
            self.workspace.mark(data=True)
            self.workspace.save_now()
            self.table.viewport().update()

    def assign_speaker(self, row, speaker, *, allow_new=False):
        if not self.doc or not speaker or (not allow_new and speaker not in self.correction_speakers()):
            return
        segment = self.doc.segments[row]
        if segment.speaker == speaker:
            return
        from .revisions import edit
        edit(segment,'speaker',speaker)
        name = self.doc.speaker_names.get(speaker)
        blocker = QSignalBlocker(self.table)
        item = self.table.item(row,2)
        item.setText(self.display_speaker_label(speaker))
        item.setData(SPEAKER_ID_ROLE,speaker)
        item.setData(SPEAKER_NAME_ROLE,name or "")
        item.setIcon(self._edited_icon)
        item.setToolTip("")
        if self.doc.detected_speakers is not None:
            self.doc.detected_speakers = len({s.speaker for s in self.doc.segments if s.speaker not in ('', '미지정')})
        viewport = self.table.viewport()
        viewport.update(0, self.table.rowViewportPosition(row), viewport.width(), self.table.rowHeight(row))
        self.refresh_count()
        self.dirty = True
        self.workspace.mark(data=True)

    def speaker_merge_targets(self):
        from .moss_speaker_recovery import confirmed

        return [speaker for speaker in self.correction_speakers() if confirmed(speaker)]

    def choose_speaker_merge(self, source):
        from .dialogs import SpeakerMergeDialog

        rows = [row for row in self.doc.segments if row.speaker == source] if self.doc else []
        speakers = self.speaker_merge_targets() if rows else []
        if not speakers:
            return
        dialog = SpeakerMergeDialog(self, source, speakers, rows)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.merge_speaker_group(source, dialog.target.currentData())
        dialog.deleteLater()

    def merge_speaker_group(self, source, target):
        from .revisions import correction_state, edit

        if not self.doc or not source.startswith('확인 · ') or target not in self.speaker_merge_targets():
            return False
        delegate = self.table.itemDelegate()
        delegate.commit_active()
        changes = {}
        for row in self.doc.segments:
            if row.speaker == source:
                before = correction_state(row, 'speaker')
                edit(row, 'speaker', target)
                changes[row.id] = (before, correction_state(row, 'speaker'))
        if not changes:
            return False
        delegate.close_active()
        self.push_correction({'speaker_merge': changes})
        self.finish_speaker_merge()
        return True

    def apply_speaker_merge(self, changes, redo):
        from .revisions import restore_correction

        rows = {row.id: row for row in self.doc.segments} if self.doc else {}
        if not changes.keys() <= rows.keys():
            return False
        self.table.itemDelegate().close_active()
        for segment_id, (before, after) in changes.items():
            saved, previous = (after, before) if redo else (before, after)
            restore_correction(rows[segment_id], 'speaker', saved, previous)
        self.finish_speaker_merge()
        return True

    def finish_speaker_merge(self):
        if self.doc.detected_speakers is not None:
            self.doc.detected_speakers = len({row.speaker for row in self.doc.segments if row.speaker not in ('', '미지정')})
        self.dirty = True
        self.refresh_table()
        self.table.setFocus()
        self.workspace.mark(data=True)
        self.workspace.save_now()

    def rename_speakers(self, selected=None):
        if not self.doc or not self.doc.segments or self.worker:
            return
        dialog = SpeakerNamesDialog(self.doc, selected=selected, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_speaker_names(dialog.values())

    def apply_speaker_names(self, names):
        for key, name in names.items():
            self.doc.rename_speaker(key, name)
        self.dirty = True
        self.refresh_table()
        self.workspace.mark(data=True)

    def confirm_turn_merge(self, before, after, runs):
        return QMessageBox.question(self, '연속 대화 합치기',
            f'현재 축어록 {before}행 → {after}행\n같은 화자의 연속 대화 {runs}곳을 합칠까요?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    def merge_consecutive_turns(self):
        if not self.doc or self.worker:
            return False
        delegate = self.table.itemDelegate()
        if getattr(delegate.active_editor, 'composing', False):
            return False
        delegate.commit_active()
        rows = self.doc.segments
        runs = list(consecutive_runs(rows))
        if not runs:
            return False
        count = len(rows) - sum(end - start - 1 for start, end in runs)
        if not self.confirm_turn_merge(len(rows), count, len(runs)):
            return False
        start, stop = runs[0][0], runs[-1][1]
        focus_row = self.table.currentRow()
        focus = rows[focus_row].id if 0 <= focus_row < len(rows) else rows[start].id
        replacement, ranges = [], []
        cursor = start
        for lo, hi in runs:
            replacement.extend(rows[cursor:lo])
            turn = merged_turn(rows[lo:hi])
            replacement.append(turn)
            ranges.append((turn.start, turn.end))
            if lo <= focus_row < hi:
                focus = turn.id
            cursor = hi
        return self.change_rows(start, stop, replacement, focus_row, self.row_column(),
                                after_focus=focus, edited_times=ranges)

    def change_rows(self, start, stop, replacement, focus_row, column, *, after_focus=None, edited_times=None):
        from .progress import union

        if not self.doc or self.worker:
            return False
        delegate = self.table.itemDelegate()
        delegate.commit_active()
        delegate.close_active()
        rows = self.doc.segments
        before = rows[start:stop]
        previous = rows[start - 1].id if start else None
        following = rows[stop].id if stop < len(rows) else None
        before_focus = rows[focus_row].id if 0 <= focus_row < len(rows) else None
        if after_focus is None:
            after_focus = replacement[0].id if replacement else following or previous
        before_ranges = tuple(tuple(bounds) for bounds in self.doc.resume_data.get('row_edit_ranges', ()))
        if edited_times is None:
            edited_times = [(row.start, row.end) for row in (*before, *replacement)]
        after_ranges = tuple(tuple(bounds) for bounds in union([*before_ranges, *edited_times]))
        change = RowEdit(tuple(deepcopy(before)), tuple(deepcopy(replacement)), previous, following,
                         before_focus, after_focus, column, before_ranges, after_ranges)
        if not self.apply_row_edit(change, True):
            return False
        self.push_correction(change)
        return True

    def apply_row_edit(self, change, forward):
        if not self.doc or self.worker:
            return False
        before, after = (change.before, change.after) if forward else (change.after, change.before)
        if before:
            start = self.correction_row(before[0].id)
        elif change.following_id is not None:
            start = self.correction_row(change.following_id)
        elif change.previous_id is not None:
            previous = self.correction_row(change.previous_id)
            start = previous + 1 if previous is not None else None
        else:
            start = 0
        rows = self.doc.segments
        if start is None or [row.id for row in rows[start:start + len(before)]] != [row.id for row in before]:
            return False
        self.table.itemDelegate().close_active()
        anchor_y = self.table.rowViewportPosition(self.table.currentRow()) if self.table.currentRow() >= 0 else None
        rows[start:start + len(before)] = deepcopy(after)
        self._text_edits.difference_update(row.id for row in before)
        self._text_edits.update(row.id for row in after if row.text_edited)
        if self.doc.detected_speakers is not None:
            self.doc.detected_speakers = len({row.speaker for row in rows if row.speaker not in ('', '미지정')})
        data = self.doc.resume_data
        data['row_revision'] = int(data.get('row_revision', 0)) + 1
        data['row_edit_ranges'] = change.after_ranges if forward else change.before_ranges
        self.dirty = True
        self.refresh_table()
        self.names_btn.setEnabled(bool(rows))
        self.expressions_btn.setEnabled(bool(rows))
        focus = change.after_focus if forward else change.before_focus
        index = self.correction_row(focus)
        if index is not None:
            self.table.setCurrentCell(index, change.column)
            self.table.scrollToItem(self.table.item(index, change.column), QAbstractItemView.ScrollHint.EnsureVisible)
            if anchor_y is not None:
                self.table.restore_anchor((focus, anchor_y))
        else:
            self.workspace.bookmark = {}
        self.table.setFocus()
        self.workspace.mark(data=True)
        self.workspace.save_now(checkpoint=True)
        return True

    def row_number_menu(self, row):
        if row < 0 or QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier):
            return
        menu = self.transcript_row_menu(row)
        if menu is not None:
            numbers = self.table.verticalHeader()
            pos = numbers.viewport().rect().topRight()
            pos.setY(numbers.sectionViewportPosition(row) + numbers.sectionSize(row))
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            menu.popup(numbers.viewport().mapToGlobal(pos))

    def row_menu(self, position):
        row = self.table.indexAt(position).row()
        menu = self.transcript_row_menu(row)
        if menu is not None:
            menu.exec(self.table.viewport().mapToGlobal(position))
            menu.deleteLater()

    def row_column(self):
        columns = [col for col in EDIT_COLUMNS if not self.table.columns.is_collapsed(col)]
        col = self.table.currentColumn()
        return col if col in columns else min(columns, key=lambda c: abs(c - 3), default=3)

    def selected_row_range(self, row):
        selected = sorted(index.row() for index in self.table.selectionModel().selectedRows())
        if row in selected and selected == list(range(selected[0], selected[-1] + 1)):
            return selected[0], selected[-1] + 1
        return row, row + 1

    def row_action_enabled(self, action, row):
        if not self.doc or self.worker or row is None:
            return False
        count = len(self.doc.segments)
        if action == 'insert_empty':
            return not count
        if not 0 <= row < count:
            return False
        if action == 'merge_above':
            return row > 0
        if action == 'merge_below':
            return row + 1 < count
        if action in ('merge_selected', 'delete_selected'):
            lo, hi = self.selected_row_range(row)
            return hi - lo > 1
        return action in ('insert_above', 'insert_below', 'delete')

    def perform_row_action(self, action, row):
        if not self.row_action_enabled(action, row):
            return False
        column = self.row_column()
        delegate = self.table.itemDelegate()
        if getattr(delegate.active_editor, 'composing', False):
            return False
        lo, hi = self.selected_row_range(row) if action in ('delete_selected', 'merge_selected') else (row, row + 1)
        delegate.commit_active()
        if action.startswith('insert_'):
            from .domain import Segment
            rows = self.doc.segments
            index = 0 if not rows else row + int(action == 'insert_below')
            if rows:
                source = rows[max(0, index - 1)]
                start, end = source.start, source.end
            else:
                start, end = 0., self.doc.audio_duration or self.player.duration() / 1000
            new = Segment(start, end, '')
            if not self.change_rows(index, index, [new], row, column):
                return False
            self.begin_correction(new.id, 3, play=True)
            return True
        if action in ('delete', 'delete_selected'):
            if not self.change_rows(lo, hi, [], row, column):
                return False
            if self.doc.segments:
                index = self.table.currentRow()
                if index >= 0:
                    segment_id = self.doc.segments[index].id
                    anchor = self.table.rowViewportPosition(index)
                    self.begin_correction(segment_id, column, play=True, anchor_y=anchor)
                    # A layout where all editable columns are collapsed can still replay a row.
                    if not self.table.itemDelegate().editing_cell():
                        self.play_segment(index)
            else:
                self.segment_end = None
                self.player.pause()
                self._playing_row = -1
            return True
        if action == 'merge_above':
            lo, hi = row - 1, row + 1
        elif action == 'merge_below':
            lo, hi = row, row + 2
        return self.change_rows(lo, hi, [merged_row(self.doc.segments[lo:hi])], row, column)

    def add_row_actions(self, menu, row, *, compact=False):
        from .workbench_theme import PALETTES, icon

        colors = PALETTES[self.preferences.theme]

        def add(parent, key, text, picture):
            entry = parent.addAction(icon(picture, colors), text)
            shortcut = 'delete' if key == 'delete_selected' else key
            if shortcut in ROW_SHORTCUTS:
                entry.setShortcut(QKeySequence(ROW_SHORTCUTS[shortcut][0]))
            entry.setEnabled(self.row_action_enabled(key, row))
            if compact:
                # The native text menu must finish before an action can destroy its editor.
                entry.triggered.connect(lambda: QTimer.singleShot(0, self, lambda: self.perform_row_action(key, row)))
            else:
                entry.triggered.connect(lambda: self.perform_row_action(key, row))

        if row < 0:
            add(menu, 'insert_empty', '행 추가', 'row-insert-below')
            return
        lo, hi = self.selected_row_range(row)
        if hi - lo > 1:
            add(menu, 'merge_selected', '선택한 행 병합', 'row-merge-selected')
            add(menu, 'delete_selected', '선택한 행 삭제', 'trash')
            return
        add(menu, 'insert_above', '위에 행 추가', 'row-insert-above')
        add(menu, 'insert_below', '아래에 행 추가', 'row-insert-below')
        menu.addSeparator()
        add(menu, 'merge_above', '위 행과 병합', 'row-merge-above')
        add(menu, 'merge_below', '아래 행과 병합', 'row-merge-below')
        menu.addSeparator()
        add(menu, 'delete', '이 행 삭제', 'trash')

    def add_speaker_merge_action(self, menu, row):
        source = self.doc.segments[row].speaker
        if not source.startswith('확인 · '):
            return False
        action = menu.addAction('확인 그룹 전체 병합…')
        action.setEnabled(bool(self.speaker_merge_targets()))
        action.triggered.connect(lambda: QTimer.singleShot(0, self, lambda: self.choose_speaker_merge(source)))
        return True

    def add_text_row_actions(self, menu, segment_id):
        row = self.correction_row(segment_id)
        if row is None:
            return
        if self.worker:
            if self.doc.segments[row].speaker.startswith('확인 · '):
                menu.addSeparator()
                self.add_speaker_merge_action(menu, row)
        else:
            menu.addSeparator()
            self.add_row_actions(menu.addMenu('행 편집'), row, compact=True)

    def transcript_row_menu(self, row):
        if not self.doc or (row < 0 and (self.doc.segments or self.worker)):
            return
        menu = QMenu(self)
        if self.worker:
            if self.add_speaker_merge_action(menu, row):
                return menu
            menu.deleteLater()
            return
        if row < 0:
            self.add_row_actions(menu, row)
            return menu
        self.add_row_actions(menu, row)
        lo, hi = self.selected_row_range(row)
        if hi - lo == 1:
            menu.addSeparator()
            self.add_speaker_merge_action(menu, row)
            choices = menu.addMenu('화자 변경…')
            segment_id = self.doc.segments[row].id
            for speaker in self.correction_speakers():
                name = self.doc.speaker_names.get(speaker)
                choice = choices.addAction(f'{speaker} · {name}' if name else speaker)
                choice.triggered.connect(lambda _checked=False, speaker=speaker: QTimer.singleShot(
                    0, self, lambda: self.table.itemDelegate().stage_speaker(segment_id, speaker)))
        if self.can_retranscribe_range():
            menu.addAction('선택 구간 한국어로 다시 전사', lambda: self.retranscribe_range(list(range(lo, hi))))
        return menu

    def choose_row_speaker(self, row):
        ids = list(dict.fromkeys(segment.speaker for segment in self.doc.segments if segment.speaker))
        labels = [f'{key} · {self.doc.speaker_name(key)}' for key in ids]
        chosen, ok = QInputDialog.getItem(self, '화자 변경', '이 구간을 말한 화자', labels, editable=False)
        if ok:
            self.assign_speaker(row, ids[labels.index(chosen)])
            self.refresh_table()

    def can_retranscribe_range(self):
        return bool(not self.light and self.doc and self.doc.segments and not self.worker
                    and not self.other_job_running() and self.doc.audio_path
                    and Path(self.doc.audio_path).is_file()
                    and (not hasattr(self, 'connected') or self.connected))

    def retranscribe_range(self, rows):
        if not self.can_retranscribe_range():
            return
        from tempfile import TemporaryDirectory

        from .moss_mlx import offered
        from .moss_presets import MOSS_PRESETS, MOSS_MLX_PRESETS
        from .preferences import default_engine
        from .startup import ensure_model

        self.table.itemDelegate().commit_active()
        self.table.itemDelegate().close_active()
        selected = [self.doc.segments[row] for row in rows
                    if 0 <= row < len(self.doc.segments) and not self.doc.segments[row].revision_unmatched]
        if not selected:
            return
        original = self.doc.resume_data.get('signature', {}).get('engine')
        key = original if original in MOSS_PRESETS else self.preferences.engine
        if key not in MOSS_PRESETS or (key in MOSS_MLX_PRESETS and not offered()):
            key = default_engine()
        if not ensure_model(self, self.inference, key, self.preferences.theme):
            return
        self._range_ids = {segment.id for segment in selected}
        self._range_temp = TemporaryDirectory(prefix='yoho-range-')
        self._range_config = dict(audio=self.doc.audio_path, key=key, hotwords=self.preferences.hotwords,
                                  range_review=(min(s.start for s in selected), max(s.end for s in selected)))
        self.launch(None, self.range_transcribed)

    def range_transcribed(self, result):
        from .range_review import apply_candidates

        self.table.itemDelegate().commit_active()
        matched, requested = apply_candidates(self.doc, self._range_ids, result.segments)
        self.dirty = True
        self.refresh_table()
        self.workspace.mark(data=True)
        self.workspace.save_now(checkpoint=True)
        self.status.setText(f'선택 구간 다시 전사 완료 · {matched}/{requested}줄 연결')
        self._completed_job = '선택 구간 다시 전사 완료'

    def open_settings(self):
        dialog = SettingsDialog(self.preferences, self, light=self.light)
        result = dialog.exec()
        if result == 2:
            self.load_project()
        elif result == QDialog.DialogCode.Accepted:
            preferences = dialog.value()
            if preferences.engine != self.preferences.engine and not self.worker:
                from .startup import ensure_model
                if not ensure_model(self, self.inference, preferences.engine, preferences.theme):
                    preferences.engine = self.preferences.engine
                    preferences.general_engine = self.preferences.general_engine
                    if preferences.engine in DEVELOPER_ENGINES:
                        preferences.developer_mode = self.preferences.developer_mode
            self.preferences = preferences
            apply_theme(self.preferences)
            with QSignalBlocker(self.theme_toggle):self.theme_toggle.setChecked(self.preferences.theme=='dark')
            self.player.setPlaybackRate(self.preferences.playback_rate)
            if self.doc:
                self.refresh_table()
            try:
                self.preferences.save()
            except OSError as exc:
                self.show_error(f"설정을 저장할 수 없습니다: {exc}")

    def save_work(self):
        if self.workspace.enabled and self.workspace.path is not None:
            return self.workspace.manual_save()
        if self.workspace.enabled and self.workspace.pending:
            self.status.setText('녹음 파일 확인이 끝나면 작업을 저장할 수 있습니다.')
            return False
        return self.save_project()

    def save_project(self):
        if not self.doc:
            return False
        self.table.itemDelegate().commit_active()
        path = self.project_path
        if not path:
            name, _ = QFileDialog.getSaveFileName(self, "프로젝트 저장", str(Path(self.doc.audio_path).with_suffix(".yoho.json")), "YOHO (*.yoho.json)")
            if not name:
                return False
            path = Path(name)
        try:
            self.doc.save(path)
            self.project_path, self.dirty = path, False
            self.status.setText(f"저장했습니다: {path.name}")
            return True
        except Exception as exc:
            self.show_error(str(exc))
            return False

    def export_dialog(self):
        if not self.doc:
            return
        self.table.itemDelegate().commit_active()
        dialog = ExportDialog(self, allow_work_file=self.workspace.path is not None and self.worker is None)
        dialog.set_preview(self.doc, '', None, self.preferences.filler_parentheses)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        key = dialog.format.currentData()
        if key not in ("project", "yoho") and not self.doc.segments:
            self.show_error("먼저 녹음을 변환하세요.")
            return
        extension, label = {"txt": (".txt", "텍스트 (*.txt)"), "counseling": (".txt", "상담 축어록 (*.txt)"), "srt": (".srt", "자막 (*.srt)"),
                            "csv": (".csv", "표 (*.csv)"), "project": (".yoho.json", "YOHO (*.yoho.json)"),
                            "yoho": (".yoho", "YOHO 작업 (*.yoho)")}[key]
        options = QFileDialog.Option.DontConfirmOverwrite if key == "yoho" else QFileDialog.Option(0)
        name, _ = QFileDialog.getSaveFileName(self, "저장 위치", str(Path(self.doc.audio_path).with_suffix(extension)), label,
                                               options=options)
        if not name:
            return
        path = Path(name)
        try:
            if key == "txt":
                self.doc.export_txt(path, dialog.timestamps.isChecked(), dialog.speakers.isChecked(), include_metadata=False,
                                    filler_parentheses=self.preferences.filler_parentheses)
            elif key == "counseling":
                self.doc.export_counseling(path, include_timestamps=dialog.timestamps.isChecked(),
                    merge_consecutive=dialog.merge_consecutive.isChecked(),
                    number_speakers=dialog.number_speakers.isChecked(),
                    filler_parentheses=self.preferences.filler_parentheses, client='')
            elif key == "srt":
                self.doc.export_srt(path, dialog.speakers.isChecked(), filler_parentheses=self.preferences.filler_parentheses)
            elif key == "csv":
                self.doc.export_csv(path, filler_parentheses=self.preferences.filler_parentheses)
            elif key == "yoho":
                if path.suffix.lower() != ".yoho":
                    path = Path(name + extension)
                if not self.workspace.save_copy(path):
                    return
            else:
                self.doc.save(path)
                self.project_path, self.dirty = path, False
            self.status.setText(f"저장했습니다: {path.name}")
        except Exception as exc:
            self.show_error(str(exc))

    def toggle_theme(self,checked):
        self.preferences.theme='dark' if checked else 'light'
        apply_theme(self.preferences)
        if self.doc:self.refresh_table()
        editor=self.table.itemDelegate().active_editor
        if editor is not None and hasattr(editor,'text'):
            self.table.itemDelegate().style_text_editor(editor,editor.column)
        try:self.preferences.save()
        except OSError as exc:self.status.setText(f'화면 설정 저장 실패: {exc}')

    def start_or_stop(self):
        if self.worker:self.cancel_work()
        else:self.start_transcription()

    def start_speaker_analysis(self):
        if self.light or self.worker or self.other_job_running() or not self.doc or not self.doc.segments:return
        if self.workspace.pending:return
        self.table.itemDelegate().commit_active()
        if not self.workspace.flush(checkpoint=True):return
        from copy import deepcopy
        import tempfile
        self._speaker_temp=tempfile.TemporaryDirectory(prefix='yoho-speaker-')
        self._speaker_path=str(Path(self._speaker_temp.name)/'result.json')
        self._speaker_config={'doc':deepcopy(self.doc),'count':self.speaker_count.value() if self.speaker_mode.currentData()=='fixed' else None}
        self.launch(None,self.speakers_analyzed)

    def speakers_analyzed(self,result):
        from .speaker_update import merge_speaker
        by_id={s.id:s for s in result.segments}
        for segment in self.doc.segments:
            if segment.id in by_id:
                proposed=by_id[segment.id]
                label=proposed.versions.get('speaker',{}).get('ai',proposed.speaker)
                merge_speaker(segment,label)
        for key in ('turns','turns_complete_audio','turns_scope_end','speaker_update_ranges','speaker_update_count'):
            if key in result.resume_data:self.doc.resume_data[key]=result.resume_data[key]
        self.doc.detected_speakers=len({s.speaker for s in self.doc.segments if s.speaker not in ('', '미지정')})
        self.dirty=True;self.refresh_table();self.workspace.mark(data=True);self.workspace.save_now(checkpoint=True)
        self.job_panel.speaker_progress('complete', 100)
        self.status.setText('완료된 음성 범위의 화자를 새로 분석했습니다. 대화와 사용자 수정은 유지했습니다.')
        self._completed_job = '화자 분석 완료'

    def start_transcription(self, *, engine_key=None):
        if self.light or not self.doc or self.worker:
            return
        if self.workspace.enabled and (self.workspace.pending or (self.workspace.audio is not None and self.workspace.path is None)):
            self.status.setText('이전 작업을 열거나 새 작업을 먼저 선택해 주세요.')
            return
        self.table.itemDelegate().commit_active()
        from copy import deepcopy
        has_previous_work = bool(self.doc.segments or self.doc.resume_data)
        previous={s.id:deepcopy(s) for s in self.doc.segments if s.text_edited or s.speaker_edited or s.expression_source=='edited' or any(v.get('user') is not None for v in s.versions.values())}
        if has_previous_work:
            message = "현재 축어록과 수정 내용을 보관하고 새 작업에서 처음부터 전사할까요?"
            if QMessageBox.question(self, "처음부터 전사", message,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            if self.workspace.path is None:
                if not self.save_project():
                    return
        requested_at = monotonic()
        from .startup import ensure_model
        key = engine_key or self.preferences.engine
        if not ensure_model(self, self.inference, key, self.preferences.theme):
            return
        if has_previous_work and self.workspace.path is not None:
            if not self.workspace.new_work():return
        mode = self.speaker_mode.currentData()
        count = self.speaker_count.value() if mode != 'auto' else None
        audio, pref = Path(self.doc.audio_path), self.preferences
        self.doc = Transcript(str(audio), language=pref.language or "auto", processing_state="transcribing")
        for old in previous.values():
            retained=deepcopy(old);retained.revision_unmatched=True;self.doc.segments.append(retained)
        self.set_doc()
        self._retranscription_edits=previous
        self._retranscription_map={}
        self._next_transcription_config=dict(audio=str(audio),key=key,language=pref.language,num_speakers=count,
            hotwords=pref.hotwords,expressions=False,resume=None,memory_policy=pref.memory_policy,speaker_policy=mode)
        self._transcription_requested_at = requested_at
        self.workspace.mark(data=True)
        self.workspace.save_now()
        self.launch(lambda w: engine.transcribe_session(audio, key=key, language=pref.language,
            status=w.status.emit, progress=w.progress.emit, cancel=w.cancel,
            speaker_progress=w.speaker_progress.emit, execution=w.execution.emit,
            num_speakers=count, hotwords=pref.hotwords, expressions=False, memory_policy=pref.memory_policy, speaker_policy=mode,
            partial=getattr(w, "publish", lambda _: None)), self.transcribed)

    def resume_transcription(self, *, confirm_model_change=True):
        from .resume import can_continue
        if self.light or self.worker or not self.doc or not can_continue(self.doc.resume_data):return
        self.table.itemDelegate().commit_active()
        if not self.workspace.flush(checkpoint=True):return
        from copy import deepcopy
        signature=self.doc.resume_data.get('signature',{})
        if not signature:return
        selected, saved = self.preferences.engine, signature['engine']
        if confirm_model_change and selected != saved:
            from .job_panel import MODEL_NAMES
            message = (f"설정의 기본 모델은 {MODEL_NAMES.get(selected, selected)}입니다.\n"
                       f"이 작업은 {MODEL_NAMES.get(saved, saved)}로 시작했습니다.\n\n"
                       "기존 작업의 모델로 전사를 이어서 진행할까요?")
            if QMessageBox.warning(self, "전사 모델이 다릅니다", message,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        requested_at = monotonic()
        from .startup import ensure_model
        if not ensure_model(self, self.inference, saved, self.preferences.theme):
            return
        drafts = set(self.doc.resume_data.get('draft_ids', ()))
        self._retranscription_edits={s.id:deepcopy(s) for s in self.doc.segments if s.revision_unmatched
            or s.id in drafts and (s.text_edited or s.speaker_edited or s.expression_source=='edited'
                                   or any(v.get('user') is not None for v in s.versions.values()))}
        self._retranscription_map={}
        config=dict(audio=self.doc.audio_path,key=signature['engine'],language=signature['language'],
            num_speakers=signature['speakers'],hotwords=signature['hotwords'],expressions=False,
            resume=deepcopy(self.doc),memory_policy=signature['memory_policy'],speaker_policy=signature.get('speaker_policy'))
        self._next_transcription_config=config
        self._transcription_requested_at = requested_at
        self.doc.processing_state='transcribing';self.refresh_count()
        self.launch(lambda w:engine.transcribe_session(Path(config['audio']),**{k:v for k,v in config.items() if k!='audio'},
            status=w.status.emit,progress=w.progress.emit,cancel=w.cancel,partial=w.publish,
            speaker_progress=w.speaker_progress.emit, execution=w.execution.emit),self.transcribed)

    def analyze_expressions(self):
        if self.light or not self.doc or not self.doc.segments or self.worker:
            return
        from copy import deepcopy
        from .expressions import annotate
        doc = deepcopy(self.doc)
        self.launch(lambda w: annotate(doc, status=w.status.emit, progress=w.progress.emit,
                                       cancel=w.cancel, partial=w.publish), self.expressions_analyzed)

    def expressions_analyzed(self, doc):
        self.apply_partial(doc)
        self.status.setText("비언어 분석 완료 · AI 추정입니다. 비언어 셀을 두 번 클릭해 수정하세요. 사용자 수정은 유지됩니다.")

    def transcribed(self, doc):
        self.apply_partial(doc)
        from .progress import clock_text, completed_window_indices

        message = '전사 완료 · 화자는 직접 지정할 수 있습니다.' if doc.detected_speakers is None else f'전사 완료 · 화자 {doc.detected_speakers}명'
        if doc.speaker_mode == 'hint':
            message = f'전사 완료 · 예상 {doc.requested_speakers}명 · 결과 {doc.detected_speakers}명'
        elif doc.requested_speakers is not None and doc.requested_speakers != doc.detected_speakers:
            message += f" 지정한 {doc.requested_speakers}명과 감지 인원이 다릅니다."
        if "구간 복구" in doc.model:
            message += " 일부 구간은 동봉 보조 전사로 복구했습니다. 원음을 확인하세요."
        if doc.expression_status.startswith("실패"):
            message += " 비언어 분석은 완료되지 않았습니다: " + doc.expression_status
        elif doc.expression_status == "완료":
            message += " 비언어은 AI 추정이며 두 번 클릭해 수정할 수 있습니다."
        if doc.resume_data.get('empty_windows'):
            message = (message + " · 일부 구간에서 대사를 읽지 못했습니다." if doc.segments
                       else "MOSS가 유효한 대사를 생성하지 못했습니다. 원음을 확인하고 다시 전사해 주세요.")
        elif not doc.segments:
            message = "음성 구간을 찾지 못했습니다."
        gap_count = len(doc.resume_data.get('moss_unresolved_gaps', ()))
        if gap_count:
            message += f' · 대사 누락 {gap_count}구간 확인 필요'
        report = doc.resume_data.get('parallel_speaker_report')
        if report:
            message += f" · 화자 확인 {report['review_rows']}줄"
            if report['speaker_count_review']:
                message += ' · 화자 수 확인 필요'
        elapsed = None
        if self.job_panel.kind == 'convert' and self.job_panel.started:
            started = getattr(self, '_transcription_requested_at', self.job_panel.started)
            elapsed = clock_text(monotonic() - started)
            saved = (getattr(self, '_next_transcription_config', None) or {}).get('resume')
            windows = self.doc.resume_data.get('windows') or ()
            if saved is not None and len(windows) > 1:
                from .progress import completed_ranges

                previous = completed_ranges(saved)
                done = sum(not any(low <= windows[i][0] and windows[i][1] <= high for low, high in previous)
                           for i in completed_window_indices(self.doc.resume_data))
                elapsed = f'이번 실행 {done}/{len(windows)}구간 · {elapsed}'
            else:
                elapsed = f'소요시간 {elapsed}'
            self.doc.resume_data['last_run_elapsed'] = elapsed
            message += f' · {elapsed}'
        self.status.setText(message)
        self._completed_job = '전사 완료' if doc.segments else '전사 완료 · 음성 구간 없음'
        if gap_count:
            self._completed_job += f' · 대사 누락 {gap_count}구간 확인 필요'
        if elapsed:
            self._completed_job += f' · {elapsed}'

    def show_execution(self, phase, model, device):
        from .job_panel import DEVICE_NAMES, MODEL_NAMES
        badge = self.execution_labels[phase]
        prefix = '전사' if phase == 'asr' else '화자 연결'
        badge.setText(f'{prefix} · {MODEL_NAMES.get(model, model)} · {DEVICE_NAMES.get(device, device)}')
        badge.show()

    def report_worker_status(self, message):
        self.status.setText(message)

    def busy_controls(self):
        return [self.open_audio, self.transcribe_btn, self.names_btn, self.expressions_btn, self.settings_btn,
                self.speaker_mode, self.speaker_auto, self.speaker_count,self.resume_transcription_btn,self.speaker_analyze_btn]

    def launch(self, action, result_handler):
        if self.worker:
            return
        self._completed_job = None
        for badge in self.execution_labels.values():
            badge.hide()
        context={
            "operation": result_handler.__name__, "engine": self.preferences.engine,
            "language": self.preferences.language, "expressions": self.preferences.expressions,
            "filler_parentheses": self.preferences.filler_parentheses,
            "speaker_mode": self.speaker_mode.currentData(),
            "speakers": self.speaker_count.value() if self.speaker_mode.currentData() != "auto" else None}
        if result_handler.__name__=='transcribed' and self.workspace.path is not None:
            from .transcription_process import TranscriptionWorker
            self.worker=TranscriptionWorker(self._next_transcription_config,str(self.workspace.path)+'.progress.json',self,
                                             service=self.inference)
        elif result_handler.__name__ == 'range_transcribed':
            from .transcription_process import TranscriptionWorker
            self.worker = TranscriptionWorker(self._range_config, Path(self._range_temp.name) / 'result.json',
                                              self, service=self.inference)
        elif result_handler.__name__=='speakers_analyzed':
            from .transcription_process import TranscriptionWorker
            from .speaker_update import child
            self.worker=TranscriptionWorker(self._speaker_config,self._speaker_path,self,target=child,
                                             service=self.inference,command='speakers')
        else:self.worker=Worker(action,self,context=context)
        self.worker.status.connect(self.report_worker_status)
        self.worker.progress.connect(self.job_panel.progress)
        self.worker.speaker_progress.connect(self.job_panel.speaker_progress)
        self.worker.execution.connect(self.show_execution)
        if result_handler.__name__ == 'transcribed':
            self.worker.partial.connect(self.receive_transcription_snapshot)
        elif result_handler.__name__ != 'range_transcribed':
            self.worker.partial.connect(self.apply_partial)
        self.worker.result.connect(result_handler)
        self.worker.error.connect(self.analysis_error)
        self.worker.finished.connect(self.work_finished)
        self.cancel_btn.setVisible(False)
        self.cancel_btn.setEnabled(True)
        for control in self.busy_controls():
            control.setEnabled(False)
        self.transcribe_btn.setEnabled(True);self.transcribe_btn.setText('중단')
        set_button_role(self.transcribe_btn, 'stopButton')
        kind = {'speakers_analyzed': 'speakers', 'expressions_analyzed': 'expressions',
                'range_transcribed': 'range'}.get(result_handler.__name__, 'convert')
        self.job_panel.start(kind)
        self.worker.start()
        self.workspace.update_controls()

    def cancel_work(self):
        if self.worker:
            self.worker.cancel.set()
            self.status.setText("분석을 안전하게 마친 뒤 취소합니다…")
            self.cancel_btn.setEnabled(False)
            self.transcribe_btn.setText('중단 중…');self.transcribe_btn.setEnabled(False)

    def work_finished(self):
        worker, self.worker = self.worker, None
        if (not self.show_transcription_updates and self.doc and self.job_panel.kind == 'convert'
                and self.doc.processing_state != 'complete' and self.workspace.path and self.workspace.identity):
            from .resume import recover_progress
            state = 'cancelled' if worker.cancel.is_set() else self.doc.processing_state
            try:
                recovered = recover_progress(self.doc, self.workspace.path, self.workspace.identity)
                if recovered is not self.doc:
                    self.apply_partial(recovered)
                if not self.doc.resume_data.get('complete'):
                    self.doc.processing_state = state
            except (OSError, ValueError) as error:
                self.status.setText(str(error))
        if self.doc and self.job_panel.kind != 'range' and worker.cancel.is_set() and self.doc.processing_state != "complete":
            self.doc.processing_state = "cancelled"
            self.dirty = True
            self.refresh_table()
        worker.deleteLater()
        if hasattr(self,'_speaker_temp'):
            self._speaker_temp.cleanup();del self._speaker_temp
        if hasattr(self, '_range_temp'):
            self._range_temp.cleanup()
            del self._range_temp, self._range_ids, self._range_config
        for control in self.busy_controls():
            control.setEnabled(True)
        self.transcribe_btn.setEnabled(self.doc is not None)
        self.names_btn.setEnabled(bool(self.doc and self.doc.segments))
        self.expressions_btn.setEnabled(bool(self.doc and self.doc.segments))
        self.cancel_btn.setVisible(False)
        self.transcribe_btn.setText('시작')
        set_button_role(self.transcribe_btn, 'primaryButton')
        self.job_panel.finish()
        self.update_speaker_options()
        if self.doc:self.refresh_count()
        self.workspace.mark(data=True)
        self.workspace.save_now(checkpoint=True)
        self.workspace.update_controls()
        self.__dict__.pop('_transcription_requested_at', None)
        if self._completed_job:
            self.job_completed.emit(self._completed_job)
            self._completed_job = None

    def analysis_error(self, message):
        if self.doc and self.job_panel.kind not in ('speakers', 'range'):
            self.doc.processing_state = "error"
            self.refresh_table()
        self.show_error(message)

    def show_error(self, message):
        self.status.setText(message)
        QMessageBox.warning(self, "YOHO", message)

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        elif self.doc:
            self.segment_end = None
            if self.workspace.pending_position is not None:
                if not self.workspace.restore_playhead():
                    return
                self.workspace.pending_position = None
            self.player.play()

    def play_state(self, state):
        self.play_btn.setText("일시정지" if state == QMediaPlayer.PlaybackState.PlayingState else "▶ 재생")
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self._playing_row = -1
            self.table.viewport().update()
        else:
            self.highlight_position(self.player.position())

    def seek_to(self, position):
        self.workspace.pending_position = None
        self.segment_end = None
        self.player.setPosition(position)

    def play_selected(self):
        self.play_segment(self.table.currentRow())

    def play_segment(self, row, *, context_ms=0):
        if self.doc and 0 <= row < len(self.doc.segments):
            s = self.doc.segments[row]
            self.workspace.pending_position = None
            if s.start == s.end:
                self.segment_end = None
                self.player.pause()
                self.player.setPosition(round(s.start * 1000))
                return
            self.segment_end = round(s.end * 1000) + context_ms
            self._playing_row = row
            self.table.viewport().update()
            self.player.setPosition(max(0, round(s.start * 1000) - context_ms))
            self.player.play()

    def on_position(self, position):
        if hasattr(self, 'workspace') and self.workspace.pending_position is not None:
            position = self.workspace.pending_position
        self.clock.setText(timestamp(position / 1000))
        if not self.seek.isSliderDown():
            self.seek.setValue(position)
        if self.player.playbackState() != QMediaPlayer.PlaybackState.StoppedState:
            self.highlight_position(position)
        if self.segment_end is not None and position >= self.segment_end:
            self.player.pause()
            self.segment_end = None
        if hasattr(self,'workspace'):self.workspace.mark()

    def on_duration(self, duration):
        if hasattr(self,'job_panel'):self.job_panel.refresh()
        if hasattr(self,'seek'):self.seek.setMaximum(duration)
        if hasattr(self,'workspace'):self.workspace.on_duration(duration)

    def highlight_position(self, position):
        row = -1
        if self.doc:
            for index, segment in enumerate(self.doc.segments):
                if segment.start*1000 <= position < segment.end*1000:
                    row = index
                    if index == self._playing_row:
                        break
        if row != self._playing_row:
            self._playing_row = row
            self.table.viewport().update()

    def closeEvent(self, event):
        if self.worker:
            self.status.setText("분석을 완료하거나 취소한 뒤 닫아주세요.")
            event.ignore()
        elif self.confirm_discard():
            if not self.workspace.stop():
                self.status.setText('파일 확인을 안전하게 끝낸 뒤 다시 닫아주세요.')
                event.ignore();return
            if self._zoom_save_timer.isActive():
                self._zoom_save_timer.stop()
                self.save_font_preference()
            self.workspace.close()
            if self.inference is not None:
                self.inference.close()
            if not self.light:
                from .speaker_process import close_speaker_worker
                close_speaker_worker()
            self.player.stop()
            self.player.setSource(QUrl())
            event.accept()
        else:
            event.ignore()


def main(*, light=False):
    if len(sys.argv) == 5 and sys.argv[1] == '--window-frame-smoke':
        from .row_editor_check import run_window_frame
        sys.exit(run_window_frame(*(Path(arg) for arg in sys.argv[2:])))
    if len(sys.argv) == 5 and sys.argv[1] == '--silence-review-smoke':
        from .row_editor_check import run_silence_review
        sys.exit(run_silence_review(*(Path(arg) for arg in sys.argv[2:])))
    if len(sys.argv) == 5 and sys.argv[1] == '--row-editor-smoke':
        from .row_editor_check import run
        sys.exit(run(*(Path(arg) for arg in sys.argv[2:])))
    if not light and len(sys.argv) == 5 and sys.argv[1] == '--resident-smoke':
        from .resident_check import run
        sys.exit(run(*(Path(arg) for arg in sys.argv[2:])))
    if not light and len(sys.argv) == 4 and sys.argv[1] == '--model-switch-smoke':
        from .resident_check import run_model_switch
        sys.exit(run_model_switch(*(Path(arg) for arg in sys.argv[2:])))
    if light and len(sys.argv) == 5 and sys.argv[1] == '--light-smoke':
        from .light_check import run
        sys.exit(run(*(Path(arg) for arg in sys.argv[2:])))
    if len(sys.argv)==4 and sys.argv[1]=='--release-smoke':
        from .release_check import run
        run(Path(sys.argv[2]),Path(sys.argv[3]))
        return
    if len(sys.argv)==5 and sys.argv[1]=='--workspace-crash-test':
        from .workspace_check import crash_child
        crash_child(Path(sys.argv[2]),Path(sys.argv[3]),Path(sys.argv[4]))
        return
    if len(sys.argv)==4 and sys.argv[1]=='--workspace-smoke':
        from .workspace_check import run
        run(Path(sys.argv[2]),Path(sys.argv[3]))
        return
    if len(sys.argv) == 4 and sys.argv[1] == "--smoke-test":
        from .smoke import run
        run(Path(sys.argv[2]), Path(sys.argv[3]))
        return
    from .workbench_theme import BRAND_DIR

    app = QApplication(sys.argv)
    app.setApplicationName('YOHO Light' if light else 'YOHO')
    app.setApplicationDisplayName(app.applicationName())
    app.setWindowIcon(QIcon(str(BRAND_DIR / "yoho.png")))
    preferences = Preferences.load()
    inference = None
    if sys.platform in ('win32', 'darwin') and not light:
        from .moss_presets import MOSS_ONLY, MOSS_ONLY_MLX
        from .resident import ResidentService
        from .startup import StartupDialog

        inference = ResidentService()
        apply_theme(preferences)
        splash = StartupDialog(inference, preferences.engine, theme=preferences.theme)
        prepared = splash.exec()
        if prepared == 2:
            splash.worker.wait()
            preferences.engine = MOSS_ONLY if preferences.engine == MOSS_ONLY_MLX else 'moss'
            splash = StartupDialog(inference, preferences.engine, theme=preferences.theme)
            prepared = splash.exec()
        if prepared != QDialog.DialogCode.Accepted:
            inference.close(force=True)
            return
    from .workbench import Workbench

    window = Workbench(preferences=preferences, light=light, inference=inference)
    window.show()
    if len(sys.argv) == 2 and supported_file(sys.argv[1]):
        QTimer.singleShot(0, window, lambda: window.load_path(Path(sys.argv[1])))
    sys.exit(app.exec())
