"""YOHO navigation, transcript tabs, and client library."""
from dataclasses import asdict
from pathlib import Path
from sqlite3 import Error as SQLiteError
import sys
from uuid import uuid4

from PySide6.QtCore import QEvent, QRect, QSize, QSignalBlocker, QThreadPool, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QIcon, QKeySequence, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPushButton, QSizePolicy, QSpinBox,
    QStackedWidget, QStyle, QStyleOptionViewItem, QSystemTrayIcon, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from .workbench_actions import LibraryActions
from .workbench_management import ClientCatalog, LibraryStore
from .workbench_navigation import EditableTitle, ROLE, ThemeSwitch, TrashTarget, WorkTree
from .workbench_theme import (FONT_FAMILY, PALETTES, STYLES, ControlArt, SpeakerStepper,
                              brand_logo, dialogue_fonts, icon, register_fonts, spinning_icon, workbench_palette)
from .app import AUDIO_EXTENSIONS, MainWindow, supported_file
from .correction import TranscriptFrame
from .dialogs import SettingsDialog
from .moss_presets import MOSS_FULL_SPEAKERS
from .preferences import DEVELOPER_ENGINES, Preferences, default_engine
from .progress import clock_text, completed_ranges, completed_window_indices
from .revisions import visible_revision
from .domain import short_timestamp
from .transcript_rows import consecutive_runs
from .theme import TranscriptDelegate, speaker_style, theme_color
from .transcription_state import ResumeStrip, TranscriptionState, full_speaker_progress_text
from .waveform import WaveformSlider
from .window_chrome import WindowChrome
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS, WPE_PRESET, parallel_preset_available
from .workspace import AudioIdentity, WorkspaceStore
from .workspace_io import WorkspaceLookup


LABELS = {"home": "홈", "clients": "내담자 관리", "settings": "설정"}
NAV_ICONS = {"home": "home", "clients": "people", "settings": "settings"}


def label(text, role=None):
    widget = QLabel(text)
    if role:
        widget.setObjectName(role)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def button(text, callback, role=None):
    widget = QPushButton(text)
    if role:
        widget.setObjectName(role)
    widget.clicked.connect(callback)
    return widget


def restyle(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


class DropCard(QFrame):
    dropped = Signal(object)

    def __init__(self, text, choose, *, large=False, accepts=supported_file):
        super().__init__()
        self.setObjectName("dropCard")
        self.setAcceptDrops(True)
        self.large = large
        self.accepts = accepts
        self.choose = choose
        self.message = label(text, "dropTitle" if large else None)
        self.picture = QLabel()
        layout = QVBoxLayout(self) if large else QHBoxLayout(self)
        layout.setContentsMargins(20, 16 if large else 8, 20, 16 if large else 8)
        layout.setSpacing(12)
        if large:
            self.setMinimumHeight(280)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            choose_button = button("또는 클릭하여 파일 선택", choose, "dropChoose")
            for child in (self.picture, self.message, choose_button):
                layout.addWidget(child, alignment=Qt.AlignmentFlag.AlignHCenter)
            formats = QHBoxLayout()
            formats.setSpacing(6)
            for suffix in ("mp3", "wav", "m4a"):
                formats.addWidget(label(suffix, "formatChip"))
            formats.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            layout.addLayout(formats)
            layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        else:
            choose_button = button("파일 선택", choose)
            layout.addWidget(self.picture)
            layout.addWidget(self.message, 1)
            layout.addWidget(choose_button)

    def mouseReleaseEvent(self, event):
        if self.large and event.button() == Qt.MouseButton.LeftButton:
            self.choose()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def update_icon(self, colors):
        size = 60 if self.large else 22
        self.picture.setPixmap(icon("drop", colors).pixmap(size, size))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and self.accepts(Path(urls[0].toLocalFile())):
            event.acceptProposedAction()
            self.setProperty("dragging", True)
            restyle(self)

    def dragLeaveEvent(self, event):
        self.setProperty("dragging", False)
        restyle(self)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        self.dragLeaveEvent(event)
        if len(urls) == 1 and urls[0].isLocalFile() and self.accepts(Path(urls[0].toLocalFile())):
            self.dropped.emit(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()


class PreviewDelegate(TranscriptDelegate):
    def row_surface(self):
        return self.window.colors['surface']

    def row_background(self, segment, *, playing=False):
        if segment.revision_unmatched:
            return QColor(theme_color(self.window.preferences, 'unmatched'))
        return QColor(self.window.colors['edit' if playing else 'surface'])

    def paint(self, painter, option, index):
        view = QStyleOptionViewItem(option)
        self.initStyleOption(view, index)
        colors = self.window.colors
        selected = bool(view.state & QStyle.StateFlag.State_Selected)
        playing = self.window._playing_row == index.row()
        view.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_HasFocus)
        rect = QRect(view.rect)
        segment = self.window.doc.segments[index.row()]
        painter.save()
        if self.window.table.columns.is_collapsed(index.column()):
            painter.fillRect(rect, QColor(colors["hiddenColumn"]))
            painter.setPen(QPen(QColor(colors["line"]), 1))
            painter.drawLine(rect.topRight(), rect.bottomRight())
            painter.restore()
            return
        background = self.row_background(segment, playing=playing or selected)
        view.backgroundBrush = QBrush(background)
        painter.fillRect(rect, background)
        revised = visible_revision(segment, index.column()) is not None
        warning_space = 20 if self.warning(index) else 0
        view.icon = QIcon()
        padding = self.window.transcript_row_padding()
        view.rect = rect.adjusted(11 + (34 if revised else 0), padding, -11 - warning_space, -padding)
        if index.column() in (3, 4):
            self.draw_wrapped_text(painter, view)
        else:
            if index.column() == 2:
                pending = self.pending_speaker(segment.id)
                if pending:
                    view.text = self.window.display_speaker_label(pending)
                color = QColor(speaker_style(pending or segment.speaker, self.window.preferences)[1])
                view.palette.setColor(view.palette.ColorRole.Text, color)
            elif index.column() == 0:
                view.palette.setColor(view.palette.ColorRole.Text, QColor(colors['muted']))
            self.window.table.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, view, painter, self.window.table)
        if warning_space:
            self.paint_warning(painter, rect)
        if selected or playing:
            painter.setPen(QPen(QColor(colors['accent']), 1))
            painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.restore()

    def style_text_editor(self, editor, col):
        super().style_text_editor(editor, col)
        editor.setStyleSheet(editor.styleSheet().replace("#247C73", self.window.colors["focus"]))


class WorkPane(MainWindow):
    """Each open tab keeps its own document, player, correction widget and writer."""

    ready_to_transcribe = "전사 방식을 선택하고 전사 시작을 누르세요."
    show_transcription_updates = False

    def push_correction(self, entry):
        self.shell.record_work_edit(self.workspace.path, entry)

    def replay_correction(self, redo):
        return self.shell.replay_management(redo)

    def can_replay_correction(self, redo):
        return bool(self.shell.catalog.history_step(redo))

    def __init__(self, shell):
        super().__init__(preferences=shell.preferences, workspace_root=shell.store.root,
                         light=shell.light, inference=shell.inference, apply_initial_theme=False)
        self.shell = shell
        self.workspace.store = self.workspace.writer.store = shell.store
        self.setParent(shell.editor_stack)
        self.setWindowFlags(Qt.WindowType.Widget)
        self.relink_task = None
        self.connected = False
        self.initial_source = None
        self.saved_tab_view = None
        self.transcription_progress = {}
        self.transcription_note = ''
        self.transcription_stage = ''
        self.transcription_device = ''
        self.transcription_speaker_device = ''
        self.live_transcript = False
        self.live_view_opened = False
        self.live_units = 0
        self.live_speaker_revision = 0
        self.pending_live_snapshot = None
        self.hidden_draft_rows = set()
        self.live_timer = QTimer(self, interval=120, singleShot=True)
        self.live_timer.timeout.connect(self.publish_live_snapshot)
        self.legacy_panel = self.takeCentralWidget()
        self.legacy_panel.setParent(self)
        self.legacy_panel.hide()
        self.setCentralWidget(self.build_editor())
        self.workspace.controls_changed.connect(self.update_transcription_actions)
        self.workspace.controls_changed.connect(self.title_editor.refresh)
        self.workspace.controls_changed.connect(self.update_transcript_view)
        self.job_panel.speaker_changed.connect(self.update_transcript_view)
        for action in self.actions():
            if action.shortcut() == QKeySequence("Ctrl+O"):
                self.removeAction(action)
            else:
                action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.workspace.writer.saved.connect(self.on_workspace_saved)
        self.player.durationChanged.connect(self.media_changed)
        self.job_completed.connect(lambda title: self.shell.notify_completed(self, title))
        self.apply_layout_density()

    @property
    def colors(self):
        return self.shell.colors

    @property
    def example_audio(self):
        return self.shell.example_audio

    def page_layout(self, _name):
        page = QWidget()
        page.setObjectName("previewPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 19, 28, 20)
        layout.setSpacing(10)
        return page, layout

    def add_drop(self, layout, text, editor=False):
        card = DropCard(text, self.import_audio)
        card.dropped.connect(self.route_file)
        layout.addWidget(card)
        return card

    def import_audio(self):
        self.shell.pick_file(self.route_file)

    def load_path(self, path):
        return self.route_file(Path(path))

    def route_file(self, path):
        if path.suffix.lower() == ".yoho":
            return self.shell.open_saved(path)
        if self.workspace.path is not None and not self.connected and path.suffix.lower() in AUDIO_EXTENSIONS:
            self.connect_audio(path)
            return True
        return self.shell.open_source(path)

    def load_recording(self, path, *, create_new=False):
        self.initial_source = path
        self.connected = True
        return super().load_path(path, create_new=create_new)

    def other_job_running(self):
        return hasattr(self, "shell") and self.shell.transcription_blocked(self)

    def start_transcription(self):
        if not self.can_process_audio():
            return
        if self.doc.segments or self.doc.resume_data:
            self.create_new_work()
            return
        super().start_transcription(engine_key=self.selected_transcription_engine())

    def resume_transcription(self):
        if self.can_process_audio() and self.can_resume_audio():
            super().resume_transcription(confirm_model_change=False)

    def start_speaker_analysis(self):
        self.status.setText('자동 화자 구분은 MOSS 전사에서 함께 실행합니다.')

    def can_process_audio(self):
        return bool(self.can_create_work() and self.doc is not None and self.workspace.path)

    def can_create_work(self):
        return bool(not self.light and self.connected and self.workspace.identity
                    and not self.workspace.pending and self.worker is None and not self.other_job_running())

    def create_new_work(self):
        if self.can_create_work():
            return self.shell.open_fresh_transcript(self)
        return False

    def can_resume_audio(self):
        from .resume import can_continue
        if (self.doc and self.doc.resume_data.get('signature', {}).get('engine') == PARALLEL_PRESET
                and not parallel_preset_available()):
            return False
        return bool(self.doc and can_continue(self.doc.resume_data))

    def launch(self, action, result_handler):
        if self.light or self.worker or self.shell.transcription_blocked(self):
            return
        if result_handler.__name__ == 'transcribed':
            config = self._next_transcription_config
            saved = config.get('resume')
            self.transcription_progress = saved.resume_data if saved is not None else {}
            self.transcription_note = ''
            self.transcription_stage = '녹음 준비 중…'
            self.transcription_device = ''
            self.transcription_speaker_device = ''
            self.live_units = self.saved_units(saved) if saved is not None else 0
            self.live_view_opened = self.live_transcript = bool(self.live_units)
            self.live_speaker_revision = self.transcription_progress.get('speaker_revision', 0)
            self.pending_live_snapshot = None
            self.transcript_state.details_toggle.setChecked(False)
        super().launch(action, result_handler)
        self.update_editor_header()
        self.shell.job_changed()

    def work_finished(self):
        self.live_timer.stop()
        self.pending_live_snapshot = None
        super().work_finished()
        self.update_editor_header()
        self.shell.job_changed()

    def cancel_work(self):
        super().cancel_work()
        if self.worker is not None:
            self.cancel_btn.setText("중단 중…")
            self.status.setText("저장된 구간을 보관하고 안전하게 중단하는 중입니다…")
            self.update_transcript_view()

    def leave_view(self):
        self.table.itemDelegate().commit_active()
        if self.doc is not None and self.workspace.path is not None:
            self.saved_tab_view = self.workspace.capture_view()
        self.player.pause()

    def enter_view(self):
        if self.saved_tab_view is not None:
            view, self.saved_tab_view = self.saved_tab_view, None
            self.workspace.restore_view(view)

    def refresh_paint(self):
        self.editor_drop.update_icon(self.colors)
        self.seek.set_colors(self.colors["wave_played"], self.colors["wave_remaining"])
        self.back_button.setIcon(QIcon(self.shell.control_icons["back"]))
        self.title_editor.pencil.setIcon(QIcon(self.shell.control_icons['pencil']))
        if not self.light:
            self.speaker_stepper.set_icons(self.shell.control_icons)
            self.moss_choice.setIcon(icon('precision', self.colors))
            self.wpe_choice.setIcon(icon('fast-wave', self.colors))
        self.transcript_frame.set_colors(self.colors)
        self.table.viewport().update()
        self.table.horizontalHeader().viewport().update()
        with QSignalBlocker(self.rate_control):
            self.rate_control.setCurrentIndex(self.rate_control.findData(self.preferences.playback_rate))
        self.player.setPlaybackRate(self.preferences.playback_rate)
        if self.doc is not None:
            self.refresh_table()
            self.resize_transcript_rows()
        self.update_transcript_view()

    def apply_layout_density(self):
        compact = self.preferences.layout_density == 'compact'
        self.centralWidget().layout().setContentsMargins(*( (14, 8, 14, 9) if compact else (28, 19, 28, 20)))
        self.centralWidget().layout().setSpacing(5 if compact else 10)
        self.seek.setMinimumHeight(32 if compact else 48)
        self.resize_transcript_rows()
        self.update_transcript_view()

    def build_editor(self):
        page, layout = self.page_layout(None)
        heading = QHBoxLayout()
        self.back_button = button("목록", lambda: self.shell.show_page("clients"), "plain")
        self.back_button.setIconSize(QSize(14, 14))
        heading.addWidget(self.back_button)
        self.editor_heading = label("축어록", "previewPageTitle")
        self.title_editor = EditableTitle(self)
        self.title_editor.pencil.setIcon(QIcon(self.shell.control_icons['pencil']))
        heading.addWidget(self.title_editor, 1)
        tag = button("내담자·회기", self.edit_work_details)
        heading.addWidget(tag)
        self.details_button = tag
        self.workspace.save_button.setObjectName("previewPrimary")
        self.workspace.save_button.clicked.disconnect(self.workspace.manual_save)
        self.workspace.save_button.clicked.connect(self.save_work)
        heading.addWidget(self.workspace.save_button)
        heading.addWidget(self.export_btn)
        self.focus_toggle = QToolButton()
        self.focus_toggle.setCheckable(True)
        self.focus_toggle.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.focus_toggle.setFixedSize(30, 30)
        self.focus_toggle.toggled.connect(self.update_editor_header)
        heading.addWidget(self.focus_toggle)
        layout.addLayout(heading)
        self.session_duration = label('', 'previewMuted')
        layout.addWidget(self.session_duration)
        if not self.light:
            layout.addWidget(self.build_transcription_actions())
        self.editor_drop = self.add_drop(layout, "오디오 파일 놓기", editor=True)

        self.connection_notice = QFrame()
        self.connection_notice.setObjectName("notice")
        notice = QHBoxLayout(self.connection_notice)
        self.connection_text = label("오디오 미연결 · 축어록 편집 가능")
        notice.addWidget(self.connection_text, 1)
        self.example_relink_button = button("예시 오디오 연결", lambda: self.connect_audio(self.example_audio))
        notice.addWidget(self.example_relink_button)
        layout.addWidget(self.connection_notice)

        playback = self.playback.layout()
        original_seek = self.seek
        self.seek = WaveformSlider(self.shell.waveform_pool, self.playback)
        self.seek.sliderMoved.connect(self.seek_to)
        self.seek.actionTriggered.connect(
            lambda _action: self.seek_to(self.seek.sliderPosition()) if not self.seek.isSliderDown() else None)
        self.player.sourceChanged.connect(self.seek.set_audio)
        seek_index = playback.indexOf(original_seek)
        playback.removeWidget(original_seek)
        original_seek.hide()
        original_seek.deleteLater()
        playback.insertWidget(seek_index, self.seek, 1)
        playback.addWidget(self.make_rate_control())
        layout.addWidget(self.playback)
        layout.addWidget(self.workspace.panel)
        self.workspace.new_button.hide()
        self.workspace.panel.show()
        progress_footer = QHBoxLayout()
        progress_layout = self.progress_box.layout()
        progress_layout.removeWidget(self.timing_caption)
        progress_footer.addWidget(self.timing_caption, 1)
        self.cancel_btn.setText("중단")
        progress_footer.addWidget(self.cancel_btn)
        progress_layout.addLayout(progress_footer)
        layout.addWidget(self.progress_box)
        self.progress_box.hide()
        status_row = QHBoxLayout()
        status_size = self.status.sizePolicy()
        status_size.setRetainSizeWhenHidden(True)
        self.status.setSizePolicy(status_size)
        status_row.addWidget(self.status, 1)
        self.retry_empty = button("실패한 구간 다시 전사", self.resume_transcription)
        self.retry_empty.hide()
        status_row.addWidget(self.retry_empty)
        self.next_review = button('다음 확인 줄', self.go_to_next_review, 'plain')
        status_row.addWidget(self.next_review)
        self.names_btn.clicked.disconnect(self.rename_speakers)
        self.names_btn.setText('화자 편집')
        self.names_btn.setObjectName('speakerEdit')
        speaker_menu = QMenu(self.names_btn)
        speaker_menu.addAction('화자 이름 지정…', lambda: self.rename_speakers())
        self.merge_turns_action = speaker_menu.addAction('같은 화자의 연속 행 합치기…', self.merge_consecutive_turns)
        speaker_menu.aboutToShow.connect(lambda: self.merge_turns_action.setEnabled(
            bool(self.doc and not self.worker and next(consecutive_runs(self.doc.segments), None))))
        self.names_btn.setMenu(speaker_menu)
        status_row.addWidget(self.names_btn, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(status_row)
        self.resume_strip = ResumeStrip(self.resume_transcription, self.cancel_work, self.show_illustrated_progress)
        layout.addWidget(self.resume_strip)
        layout.addWidget(self.correction_legend)
        self.table.setItemDelegate(PreviewDelegate(self))
        self.nonverbal_requested = False
        for column, width in ((0, 116), (1, 116), (2, 120), (4, 122)):
            self.table.setColumnWidth(column, width)
        self.transcript_view = QStackedWidget()
        self.transcript_frame = TranscriptFrame(self.table, self.colors)
        self.transcript_view.addWidget(self.transcript_frame)
        self.transcript_state = TranscriptionState(self.cancel_work, self.show_completed_transcript)
        self.transcript_state.details_toggle.toggled.connect(self.resume_strip.details_toggle.setChecked)
        self.resume_strip.details_toggle.toggled.connect(self.transcript_state.details_toggle.setChecked)
        self.transcript_view.addWidget(self.transcript_state)
        layout.addWidget(self.transcript_view, 1)
        return page

    def go_to_next_review(self):
        from .review_warnings import visible_warning

        if not self.doc:
            return
        count = len(self.doc.segments)
        start = self.table.currentRow()
        for offset in range(1, count + 1):
            row = (start + offset) % count
            if self.table.isRowHidden(row):
                continue
            segment = self.doc.segments[row]
            for col in (2, 3):
                if visible_warning(segment, col):
                    self.begin_correction(segment.id, col, play=True)
                    return
        self.status.setText('확인할 줄을 모두 검토했습니다.')
        self.next_review.hide()

    def receive_transcription_snapshot(self, snapshot):
        data = snapshot.resume_data
        finished_audio = data.get('asr_complete') and not self.transcription_progress.get('asr_complete')
        completed_window = bool(completed_window_indices(data) - completed_window_indices(self.transcription_progress))
        self.transcription_progress = data
        units = self.saved_units(snapshot)
        revision = data.get('speaker_revision', 0)
        if ((units > self.live_units or revision > self.live_speaker_revision or finished_audio or completed_window)
                and not data.get('draft_ids') and not data.get('complete')):
            self.live_units = units
            self.live_speaker_revision = revision
            self.pending_live_snapshot = snapshot
            if self.live_transcript and not self.live_timer.isActive():
                self.live_timer.start()
        self.update_transcript_view()

    @staticmethod
    def saved_units(snapshot):
        data = snapshot.resume_data
        if not (data.get('completed') or data.get('asr_complete') or
                data.get('signature', {}).get('engine') in WHISPER_PRESETS):
            return 0
        drafts = set(data.get('draft_ids') or ())
        return sum(bool(row.text.strip()) and not row.revision_unmatched and row.id not in drafts
                   for row in snapshot.segments)

    def publish_live_snapshot(self):
        if self.worker is None or not self.live_transcript or self.pending_live_snapshot is None:
            return
        snapshot, self.pending_live_snapshot = self.pending_live_snapshot, None
        self.apply_partial(snapshot)
        self.update_transcript_view()

    def apply_partial(self, incoming):
        preserve_view = self.live_view_opened and self.job_panel.kind == 'convert'
        scroll = self.table.verticalScrollBar().value()
        super().apply_partial(incoming, preserve_order=preserve_view)
        if preserve_view:
            self.table.verticalScrollBar().setValue(scroll)

    def show_completed_transcript(self):
        if self.worker is not None and self.live_units:
            self.live_view_opened = self.live_transcript = True
            self.publish_live_snapshot()
            self.update_transcript_view()

    def show_illustrated_progress(self):
        if self.worker is not None:
            delegate = self.table.itemDelegate()
            delegate.commit_active()
            delegate.close_active()
            self.live_transcript = False
            self.live_timer.stop()
            self.update_transcript_view()

    def report_worker_status(self, message):
        super().report_worker_status(message)
        if self.job_panel.kind != 'convert':
            return
        if message.startswith(('메모리에 맞춰', '메모리 부족으로', '시간표시가 빠져')):
            self.transcription_note = message
        else:
            self.transcription_stage = message
        if message.startswith(('Whisper GPU 실행에 실패', 'Apple GPU에서 처리를 계속')):
            self.transcription_device = ''
        self.update_transcript_view()

    def show_execution(self, phase, model, device):
        super().show_execution(phase, model, device)
        if phase in ('asr', 'speakers') and self.job_panel.kind == 'convert':
            from .job_panel import DEVICE_NAMES, MODEL_NAMES

            name = 'MOSS' if model == 'moss-mlx' else MODEL_NAMES.get(model, model)
            badge = f'{name} · {DEVICE_NAMES.get(device, device)}'
            if phase == 'asr':
                self.transcription_device = badge
            else:
                self.transcription_speaker_device = badge
            self.update_transcript_view()

    def update_transcript_view(self):
        if not hasattr(self, 'transcript_view'):
            return
        converting = self.worker is not None and self.job_panel.kind == 'convert'
        reviewing = converting and self.live_transcript
        stopping = converting and not self.cancel_btn.isEnabled()
        data = self.doc.resume_data if self.doc else {}
        interrupted = self.doc and not data.get('complete') and self.doc.processing_state in ('cancelled', 'error')
        recovered = bool(self.workspace.path and not self.worker and (interrupted or data.get('empty_windows')))
        details = dict(stage=self.transcription_stage, note=self.transcription_note,
                       model_device=self.transcription_device, speaker_device=self.transcription_speaker_device)
        config = getattr(self, '_next_transcription_config', None) or {}
        engine = config.get('key') or self.transcription_progress.get('signature', {}).get('engine')
        if converting and engine in (MOSS_FULL_SPEAKERS, WPE_PRESET):
            details['full_speaker_progress'] = full_speaker_progress_text(
                self.job_panel.speaker_stage, self.job_panel.speaker_percent)
        if reviewing:
            self.resume_strip.show_running(self.transcription_progress, self.preferences.theme,
                                           stopping=stopping, **details)
        elif recovered:
            self.show_recovered_transcript(data)
        else:
            self.resume_strip.hide()
        illustrated = converting and not reviewing
        finished = bool(self.worker is None and self.doc and self.doc.segments
                        and self.doc.processing_state == 'complete' and not recovered and not self.can_resume_audio())
        focused = finished and self.focus_toggle.isChecked()
        self.focus_toggle.setVisible(finished)
        self.focus_toggle.setArrowType(Qt.ArrowType.DownArrow if focused else Qt.ArrowType.UpArrow)
        caption = '상단 도구 펼치기' if focused else '상단 도구 접기'
        self.focus_toggle.setAccessibleName(caption)
        self.focus_toggle.setToolTip(caption)
        for widget in (self.details_button, self.workspace.save_button, self.export_btn, self.workspace.panel):
            widget.setVisible(not focused)
        self.editor_drop.setVisible(not focused or not self.connected)
        if not self.light:
            self.transcription_actions.setVisible(not focused and self.has_transcription_actions)
        if illustrated:
            self.transcript_state.update_state(self.preferences.theme, self.preferences.layout_density == 'compact',
                                                self.transcription_progress, stopping=stopping,
                                                show_enabled=bool(self.live_units), **details)
        self.transcript_view.setCurrentIndex(int(illustrated))
        self.table.setVisible(not illustrated)
        draft_ids = set(data.get('draft_ids', ())) if reviewing else set()
        hidden = ({index for index, row in enumerate(self.doc.segments) if row.id in draft_ids}
                  if draft_ids else set())
        for index in self.hidden_draft_rows | hidden:
            if index < self.table.rowCount():
                self.table.setRowHidden(index, index in hidden)
        self.hidden_draft_rows = hidden
        self.correction_legend.setVisible(not illustrated and not focused)
        self.next_review.setVisible(not illustrated and getattr(self, 'has_review_warnings', False))
        self.status.setVisible(not converting and not focused)
        self.progress_box.setVisible(self.worker is not None and not converting)
        self.cancel_btn.setVisible(self.worker is not None and self.job_panel.kind == 'range')
        self.retry_empty.setVisible(bool(self.worker is None and self.doc and not self.doc.segments
                                        and data.get('empty_windows') and self.can_resume_audio()
                                        and self.can_process_audio()))

    def show_recovered_transcript(self, data):
        resumable = not self.light and self.can_resume_audio()
        if resumable:
            until = max((end for _, end in completed_ranges(self.doc)), default=0)
            if data.get('empty_windows'):
                detail = '저장된 대사를 유지하고 실패한 구간부터 다시 처리합니다' if until else '실패한 구간부터 다시 처리합니다'
            else:
                detail = f'{clock_text(until)}까지 저장됨'
            if data.get('signature', {}).get('engine') == WPE_PRESET and data.get('draft_ids'):
                detail += ' · 저장된 대사를 유지하고 화자를 연결합니다'
            elif data.get('draft_ids'):
                detail += ' · 처리 중이던 구간은 다시 전사합니다'
            if not self.connected:
                detail += ' · 원본 오디오를 연결하세요'
            elif self.other_job_running():
                detail += ' · 다른 작업 전사 중'
            heading = '이어서 작업할 수 있어요'
        elif self.doc.segments:
            heading = '저장된 축어록 복원됨'
            detail = '전사를 계속하려면 처음부터 다시 시작해야 합니다' if not self.light else '저장된 대사와 수정 내용을 편집할 수 있습니다'
        else:
            heading = '전사가 중단됐어요'
            detail = '저장된 대사가 없습니다'
        self.resume_strip.show_saved(heading, detail, resumable=resumable, enabled=resumable and self.can_process_audio())

    def build_transcription_actions(self):
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        self.saved_actions = QWidget()
        saved = QHBoxLayout(self.saved_actions)
        saved.setContentsMargins(0, 0, 0, 0)
        saved.addStretch()
        self.new_transcription = button('새 전사', self.create_new_work)
        self.new_transcription.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        self.new_transcription.setMinimumWidth(88)
        self.new_transcription.setToolTip('같은 녹음으로 새 축어록 탭을 엽니다.')
        self.resume_model = label('', 'resumeModel')
        self.resume_model.setWordWrap(True)
        self.resume_transcription_button = button('전사 이어서', self.resume_transcription, 'previewPrimary')
        for widget in (self.new_transcription, self.resume_model, self.resume_transcription_button):
            saved.addWidget(widget)
        layout.addWidget(self.saved_actions)
        layout.addWidget(self.build_model_choices())
        row.hide()
        self.transcription_actions = row
        self.has_transcription_actions = False
        return row

    def build_model_choices(self):
        widget = QWidget()
        grid = QGridLayout(widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        self.model_heading = label('전사 방식')
        grid.addWidget(self.model_heading, 0, 0, left)
        self.start_transcription_button = button('전사 시작', self.start_transcription, 'previewPrimary')
        grid.addWidget(self.start_transcription_button, 0, 2, right)
        self.speaker_controls = QWidget()
        options = QHBoxLayout(self.speaker_controls)
        options.setContentsMargins(0, 0, 0, 0)
        options.setSpacing(4)
        options.addWidget(self.speaker_count_label)
        self.speaker_stepper = SpeakerStepper(self.speaker_count)
        options.addWidget(self.speaker_stepper)
        options.addWidget(self.speaker_auto)
        grid.addWidget(self.speaker_controls, 1, 2, right)
        choices = QWidget()
        layout = QHBoxLayout(choices)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        grid.addWidget(choices, 1, 0, left)
        self.model_buttons = QButtonGroup(widget)
        self.moss_choice = QPushButton('화자 구분 우선 · MOSS')
        self.wpe_choice = QPushButton('빠른 초안 · WPE')
        self.developer_choice = QPushButton('개발자 모델')
        for choice in (self.moss_choice, self.wpe_choice, self.developer_choice):
            choice.setCheckable(True)
            choice.setObjectName('transcriptionChoice')
            choice.setIconSize(QSize(24, 24))
            self.model_buttons.addButton(choice)
            layout.addWidget(choice)
        self.moss_choice.clicked.connect(lambda: setattr(self.shell, 'last_new_engine', default_engine()))
        self.wpe_choice.clicked.connect(lambda: setattr(self.shell, 'last_new_engine', WPE_PRESET))
        self.moss_choice.setIcon(icon('precision', self.colors))
        self.wpe_choice.setIcon(icon('fast-wave', self.colors))
        self.wpe_choice.setToolTip('Whisper Turbo로 전사하고 Pyannote·ERes2Net으로 화자를 구분합니다.')
        prefer_fast = (self.shell.last_new_engine == WPE_PRESET or self.shell.last_new_engine is None
                       and getattr(self.inference, 'prepared_device', None) == 'cpu')
        (self.wpe_choice if prefer_fast else self.moss_choice).setChecked(True)
        self.model_choices = widget
        widget.hide()
        return widget

    def selected_transcription_engine(self):
        if self.wpe_choice.isChecked():
            return WPE_PRESET
        if self.developer_choice.isChecked() and self.preferences.developer_mode and self.preferences.engine in DEVELOPER_ENGINES:
            return self.preferences.engine
        return default_engine()

    def update_transcription_actions(self):
        if self.light:
            return
        available = self.can_process_audio()
        can_create = self.can_create_work()
        data = self.doc.resume_data if self.doc else {}
        signature = data.get('signature', {})
        saved_engine = signature.get('engine')
        existing = bool(self.doc and (self.doc.segments or data))
        fresh = bool(available and not existing)
        show_new = bool(can_create and (existing or not self.workspace.path))
        can_resume = bool(available and self.can_resume_audio())
        show_saved = bool(existing and saved_engine and not data.get('complete') and not self.worker)
        self.saved_actions.setVisible(show_new or show_saved or can_resume)
        self.speaker_controls.setVisible(fresh)
        self.new_transcription.setVisible(show_new)
        self.start_transcription_button.setVisible(fresh)
        self.resume_transcription_button.setVisible(can_resume)
        self.resume_transcription_button.setText('실패한 구간부터 이어서' if data.get('empty_windows') else '전사 이어서')
        from .job_panel import MODEL_NAMES
        model = MODEL_NAMES.get(saved_engine, saved_engine)
        if saved_engine in WHISPER_PRESETS:
            model = 'Whisper Turbo' if saved_engine == 'turbo' else model
        self.resume_model.setText(f'이어서 사용할 모델 · {model}' if can_resume else f'저장된 모델 · {model}')
        self.resume_model.setVisible(show_saved or can_resume)
        self.resume_transcription_button.setAccessibleDescription(self.resume_model.text() if can_resume else '')
        self.has_transcription_actions = fresh or show_new or show_saved or can_resume
        self.transcription_actions.setVisible(self.has_transcription_actions)
        developer = self.preferences.developer_mode and self.preferences.engine in DEVELOPER_ENGINES
        self.developer_choice.setVisible(developer)
        if not developer and self.developer_choice.isChecked():
            self.moss_choice.setChecked(True)
        self.model_choices.setVisible(fresh)
        if hasattr(self, 'transcript_view'):
            self.update_transcript_view()

    def make_rate_control(self):
        self.rate_control = QComboBox()
        self.rate_control.setAccessibleName("재생 속도")
        for speed in (.5, .75, 1., 1.25, 1.5, 2.):
            self.rate_control.addItem(f"{speed:g}×", speed)
        self.rate_control.setCurrentIndex(self.rate_control.findData(self.preferences.playback_rate))
        self.rate_control.currentIndexChanged.connect(self.change_rate)
        return self.rate_control

    def open_saved(self, target, *, restore_view=True):
        from yoho.resume import recover_progress

        target = target.resolve()
        if self.workspace.path == target:
            self.shell.activate_tab(self)
            return True
        if self.worker is not None or self.workspace.pending or self.relink_task is not None:
            return False
        if not self.confirm_discard():
            return False
        store = self.workspace.store
        try:
            meta = store.inspect(target)
            identity = AudioIdentity(meta["audio_sha256"], meta["audio_size"], 0, 0)
            doc, view, meta, _ = store.load(target)
            doc = recover_progress(doc, target, identity)
            audio = Path(meta["audio_path"])
            external = not target.is_relative_to(store.root.resolve())
            if external:
                local = store.root / identity.digest / (uuid4().hex + ".yoho")
                local.parent.mkdir(parents=True, exist_ok=True)
                store.copy_work(target, local)
                target = local
        except Exception as error:
            self.show_error(str(error))
            return False

        workspace = self.workspace
        old_lock = workspace.file_lock
        try:
            workspace.lock_work(target)
        except ValueError as error:
            self.show_error(str(error))
            return False
        if old_lock is not None:
            old_lock.unlock()
        workspace.path = None
        workspace.suspended = True
        try:
            workspace.identity = identity
            workspace.audio = audio
            workspace.items = {item["path"]: item for item in store.list(identity)}
            workspace.bookmark = {}
            self.connected = False
            self.doc = doc
            if doc.processing_state in ("transcribing", "expressions"):
                doc.processing_state = "cancelled"
            self.project_path = None
            self.set_doc()
            workspace.attach(target, meta)
        finally:
            workspace.suspended = False
        self.status.setText("작업을 불러왔습니다.")
        self.update_editor_header()
        if restore_view:
            QTimer.singleShot(0, self, lambda: workspace.restore_view(view))
        sibling = target.parent / audio.name
        if audio.is_file():
            self.connect_audio(audio)
        elif sibling.is_file():
            self.connect_audio(sibling)
        return True

    def set_doc(self):
        audio_path = self.doc.audio_path
        if not self.connected:
            self.doc.audio_path = ""
        try:
            super().set_doc()
        finally:
            self.doc.audio_path = audio_path
        self.update_editor_header()

    def update_editor_header(self):
        meta = self.workspace.items.get(str(self.workspace.path), {})
        title = self.shell.title_for(self.workspace.path, meta) if self.workspace.path else (Path(self.doc.audio_path).stem if self.doc else "축어록")
        self.editor_heading.setText(title)
        duration = self.doc.audio_duration if self.doc else None
        self.session_duration.setText(f'전체 상담 시간  {short_timestamp(duration)}' if duration else '')
        self.session_duration.setVisible(bool(duration))
        self.title_editor.refresh()
        name = self.shell.client_name(self.workspace.path)
        session = self.shell.catalog.session(self.workspace.path, meta)
        self.details_button.setText(f"{name} · {session}회기" if name and session else name or "내담자·회기")
        self.details_button.setEnabled(self.workspace.path is not None and self.worker is None)
        detached = self.doc is not None and not self.connected
        self.connection_notice.setVisible(detached)
        self.example_relink_button.setVisible(bool(detached and self.example_audio and meta.get("preview_fixture")))
        if self.worker is not None and self.job_panel.kind != 'convert':
            self.cancel_btn.setText("중단" if self.cancel_btn.isEnabled() else "중단 중…")
            self.cancel_btn.show()
        self.editor_drop.message.setText("원본 오디오 놓기" if detached else "오디오 또는 YOHO 파일 놓기")
        self.playback.setEnabled(not detached)
        self.update_transcription_actions()
        self.update_transcript_view()
        if detached:
            for control in (self.transcribe_btn, self.resume_transcription_btn, self.speaker_analyze_btn):
                control.setEnabled(False)
        tab_title = f"{name} / {session}회기" if name and session else f"{name} / {title}" if name else title
        self.shell.update_tab(self, tab_title)


    def refresh_count(self):
        super().refresh_count()
        if hasattr(self, "connection_notice") and not self.connected:
            self.update_editor_header()

    def show_nonverbal_column(self):
        self.nonverbal_requested = True
        self.table.setColumnHidden(4, False)

    def begin_correction(self, segment_id, col, play=False, anchor_y=None):
        if col == 4:
            self.show_nonverbal_column()
        super().begin_correction(segment_id, col, play, anchor_y)

    def refresh_table(self):
        if hasattr(self, 'nonverbal_requested'):
            show_notes = self.nonverbal_requested or any(row.expression or row.versions.get('expression')
                                                        for row in self.doc.segments)
            self.table.setColumnHidden(4, not show_notes)
        super().refresh_table()
        self.refresh_review_button()

    def refresh_review_button(self):
        from .review_warnings import visible_warning

        self.has_review_warnings = any(visible_warning(row, 2) or visible_warning(row, 3)
                                       for row in self.doc.segments)
        if hasattr(self, 'next_review'):
            self.next_review.setVisible(self.has_review_warnings and self.transcript_view.currentIndex() == 0)

    def acknowledge_review(self, segment_id):
        super().acknowledge_review(segment_id)
        self.refresh_review_button()

    def media_changed(self, duration):
        if self.doc is not None and duration > 0 and self.connected:
            self.playback.setEnabled(True)
            if self.player.source().toLocalFile() and Path(self.player.source().toLocalFile()) == Path(self.doc.audio_path):
                seconds = duration / 1000
                self.doc.media_duration = seconds
                self.session_duration.setText(f'전체 상담 시간  {short_timestamp(seconds)}')
                self.session_duration.show()

    def play_segment(self, row, *, context_ms=0):
        if self.connected:
            super().play_segment(row, context_ms=context_ms)

    def toggle_play(self):
        if self.connected:
            super().toggle_play()

    def connect_audio(self, path):
        if self.relink_task is not None or self.workspace.path is None:
            return
        self.connection_text.setText("같은 녹음인지 확인 중…")
        task = WorkspaceLookup(self.workspace.store, path)
        self.relink_task = task
        task.result.connect(self.relink_result)
        task.error.connect(self.relink_error)
        task.finished.connect(self.relink_finished)
        task.start()

    def relink_result(self, result):
        identity, works = result
        if self.workspace.identity.digest != identity.digest:
            self.relink_error("다른 녹음입니다. 이 축어록의 원본 오디오를 선택하세요.")
            return
        self.workspace.identity = identity
        self.workspace.audio = self.relink_task.audio
        self.workspace.items.update({item["path"]: item for item in works})
        self.doc.audio_path = str(self.relink_task.audio)
        self.connected = True
        self.player.setSource(QUrl.fromLocalFile(self.doc.audio_path))
        self.workspace.update_controls()
        self.refresh_count()
        self.update_editor_header()
        self.workspace.mark(data=True)
        self.workspace.save_now()
        self.status.setText("원본 오디오를 연결했습니다.")
        self.connection_text.setText("오디오 미연결 · 축어록 편집 가능")

    def relink_error(self, message):
        self.connection_text.setText(message)

    def relink_finished(self):
        task, self.relink_task = self.relink_task, None
        task.deleteLater()

    def edit_work_details(self):
        if self.workspace.path is None or self.worker:
            return
        meta = self.workspace.store.inspect(self.workspace.path)
        dialog = QDialog(self)
        dialog.setWindowTitle("내담자·회기")
        form = QFormLayout(dialog)
        name = QComboBox()
        name.setEditable(True)
        name.addItem("")
        for key, alias in self.shell.catalog.named_clients():
            name.addItem(alias, key)
        name.setCurrentText(self.shell.client_name(self.workspace.path) or "")
        session = QSpinBox()
        session.setRange(0, 999)
        session.setSpecialValueText("미지정")
        session.setValue(self.shell.catalog.session(self.workspace.path, meta) or 0)
        form.addRow("내담자 이름 또는 별칭", name)
        form.addRow("회기", session)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        form.addRow(actions)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.save_details(name.currentText().strip(), session.value() or None)

    def change_rate(self):
        self.preferences.playback_rate = self.rate_control.currentData()
        self.player.setPlaybackRate(self.preferences.playback_rate)
        self.preferences.save()

    def closeEvent(self, event):
        if self.relink_task is not None:
            task = self.relink_task
            task.cancel.set()
            if not task.wait(5000):
                event.ignore()
                return
        if self.worker or not self.confirm_discard():
            event.ignore()
            return
        if not self.workspace.stop():
            self.status.setText("파일 확인을 안전하게 끝낸 뒤 다시 닫아주세요.")
            event.ignore()
            return
        if self._zoom_save_timer.isActive():
            self._zoom_save_timer.stop()
            self.save_font_preference()
        self.workspace.close()
        self.seek.cancel_decode()
        # Clearing the source already stops Qt Multimedia. Avoid a second stop
        # while a different tab has its own player on the Windows audio backend.
        self.player.setSource(QUrl())
        event.accept()


    def save_details(self, name, session):
        workspace = self.workspace
        if workspace.path is None or not workspace.flush(checkpoint=True):
            return False
        try:
            self.shell.catalog.set_work_details(workspace.path, name, session)
        except (OSError, ValueError) as error:
            self.show_error(str(error))
            return False
        self.shell.refresh_managed_items()
        return True

    def export_dialog(self):
        if self.workspace.path is None:
            return super().export_dialog()
        return self.shell.export_library([self.workspace.path])

    def save_work(self):
        if self.title_editor.edit_path is not None and not self.title_editor.save():
            return False
        return super().save_work()

    def on_workspace_saved(self, _):
        self.update_editor_header()
        self.shell.schedule_library_refresh()


class Workbench(QMainWindow, LibraryActions):
    def __init__(self, *, workspace_root=None, catalog_path=None, preferences=None, inference=None,
                 light=False, preview=False):
        super().__init__()
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        workspace_root = Path(workspace_root) if workspace_root is not None else WorkspaceStore.default_root()
        self.preferences = preferences or Preferences.load()
        self.last_new_engine = None
        self.inference = inference
        self.light = light
        self.preview = preview
        if inference is not None:
            QTimer.singleShot(0, self, inference.prewarm_speaker)
        self.catalog = ClientCatalog(catalog_path or workspace_root.with_name(workspace_root.name + "-library.json"))
        self.store = LibraryStore(workspace_root, self.catalog)
        self.example_audio = None
        self.control_art = ControlArt()
        self.waveform_pool = QThreadPool(self)
        self.waveform_pool.setMaxThreadCount(2)
        self.colors = PALETTES[self.preferences.theme]
        self.active = None
        self.page = "home"
        self.name_editor = None
        self.name_key = None
        self.setWindowTitle("YOHO Light" if light else "YOHO · You Only Hear Once")
        self.setMinimumSize(920, 625)
        self.resize(1250, 850)
        app = QApplication.instance()
        if app.style().objectName().lower() != 'fusion':
            app.setStyle('Fusion')

        shell = QWidget()
        shell.setObjectName("previewShell")
        self.setCentralWidget(shell)
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.sidebar = self.build_sidebar()
        row.addWidget(self.sidebar)
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        row.addLayout(main, 1)
        self.top_bar = self.build_top_bar()
        main.addWidget(self.top_bar)
        self.completion_banner = QFrame()
        self.completion_banner.setObjectName('notice')
        notification = QHBoxLayout(self.completion_banner)
        notification.setContentsMargins(6, 0, 2, 0)
        self.completion_text = label('')
        notification.addWidget(self.completion_text, 1)
        notification.addWidget(button('작업 보기', self.open_completed_job, 'plain'))
        notification.addWidget(button('닫기', self.dismiss_completion, 'plain'))
        self.completed_pane = None
        self.notification_timer = QTimer(self, singleShot=True, interval=8000)
        self.notification_timer.timeout.connect(self.dismiss_completion)
        self.notification_tray = None
        self._quit_requested = False
        self._quit_when_idle = False
        self.pages = QStackedWidget()
        self.editor_stack = QStackedWidget()
        main.addWidget(self.pages, 1)
        main.addWidget(self.build_management_footer())
        self.page_widgets = {"home": self.build_home(), "clients": self.build_clients(),
                             "settings": self.build_settings(), "editor": self.editor_stack}
        for page in self.page_widgets.values():
            self.pages.addWidget(page)
        self.library_timer = QTimer(self)
        self.library_timer.setSingleShot(True)
        self.library_timer.setInterval(160)
        self.library_timer.timeout.connect(self.refresh_library)
        self.spin_angle = 0
        self.spin_timer = QTimer(self)
        self.spin_timer.setInterval(60)
        self.spin_timer.timeout.connect(self.spin_tab_icon)
        open_action = QAction(self)
        open_action.setShortcut(QKeySequence("Ctrl+O"))
        open_action.triggered.connect(self.choose_for_page)
        self.addAction(open_action)
        QApplication.instance().installEventFilter(self)
        self.show_page("home")
        self.apply_layout_density()
        self.apply_colors()
        self.update_history_buttons()
        if sys.platform == 'win32' and not self.preview:
            self.ensure_tray()

    def ensure_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable() or self.windowIcon().isNull():
            return None
        if self.notification_tray is None:
            tray = QSystemTrayIcon(self.windowIcon(), self)
            name = 'YOHO Light' if self.light else 'YOHO'
            tray.setToolTip(name)
            menu = QMenu(self)
            open_window = menu.addAction(f'{name} 열기', self.restore_from_tray)
            menu.setDefaultAction(open_window)
            menu.addSeparator()
            menu.addAction('종료', self.request_tray_exit)
            tray.setContextMenu(menu)
            tray.activated.connect(self.tray_activated)
            tray.messageClicked.connect(self.open_completed_job)
            self.notification_tray = tray
            tray.show()
        return self.notification_tray

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_from_tray()

    def restore_from_tray(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def request_tray_exit(self):
        ongoing = self.running_tab()
        if ongoing is not None:
            self.restore_from_tray()
            self.activate_tab(ongoing)
            answer = QMessageBox.question(self, 'YOHO 종료',
                '진행 중인 작업을 중단하고 저장한 뒤 종료할까요?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            ongoing = self.running_tab()
            if ongoing is not None:
                self._quit_when_idle = True
                ongoing.cancel_work()
                return
        self._quit_requested = True
        try:
            self.close()
        finally:
            self._quit_requested = False

    def notify_completed(self, pane, title):
        self.completed_pane = pane
        self.completion_text.setText(title)
        self.footer_messages.setCurrentWidget(self.completion_banner)
        self.notification_timer.start()
        if not self.isActiveWindow() and QSystemTrayIcon.supportsMessages():
            if tray := self.ensure_tray():
                tray.showMessage(tray.toolTip(), title, QSystemTrayIcon.MessageIcon.Information, 8000)

    def open_completed_job(self):
        self.dismiss_completion()
        if self.completed_pane in self.panes():
            self.activate_tab(self.completed_pane)
        self.restore_from_tray()

    def dismiss_completion(self):
        self.notification_timer.stop()
        self.footer_messages.setCurrentWidget(self.management_feedback)

    def build_sidebar(self):
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(177)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(13, 17, 13, 18)
        layout.setSpacing(5)
        self.logo = label("YOHO", "brandLogo")
        self.logo.setAccessibleName("YOHO")
        layout.addWidget(self.logo, alignment=Qt.AlignmentFlag.AlignLeft)
        detail = label("상담 축어록", "metadata")
        detail.setContentsMargins(7, 1, 0, 11)
        layout.addWidget(detail)
        self.nav = {}
        for key, caption in LABELS.items():
            item = button(caption, lambda checked=False, page=key: self.show_page(page), "nav")
            item.setIconSize(QSize(22, 22))
            item.setCheckable(True)
            item.setMinimumHeight(43)
            self.nav[key] = item
            layout.addWidget(item)
        layout.addStretch()
        return rail

    def build_top_bar(self):
        frame = QFrame()
        frame.setObjectName("previewHeader")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(20, 8, 21, 8)
        layout.setSpacing(12)
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setMovable(True)
        self.tabs.setIconSize(QSize(18, 18))
        self.tabs.setDrawBase(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setAccessibleName("열린 축어록")
        self.tabs.currentChanged.connect(self.tab_selected)
        self.tabs.tabBarClicked.connect(self.tab_selected)
        layout.addWidget(self.tabs, 1)
        self.to_running = button("작업 중인 탭", self.show_running)
        self.to_running.hide()
        layout.addWidget(self.to_running)
        if self.preview:
            layout.addWidget(label("화면 샘플", "metadata"))
        self.theme_switch = ThemeSwitch(self.preferences.theme)
        self.theme_switch.toggled.connect(lambda light: self.set_preview_theme("light" if light else "dark"))
        layout.addWidget(self.theme_switch)
        self.window_chrome = WindowChrome(self, frame, self.tabs, layout)
        return frame

    def page_layout(self, name=None):
        page = QWidget()
        page.setObjectName("previewPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(29, 22, 29, 21)
        layout.setSpacing(13)
        if name:
            layout.addWidget(label(name, "previewPageTitle"))
        return page, layout

    def build_home(self):
        page, layout = self.page_layout("홈")
        layout.addStretch()
        prompt = "YOHO 작업 또는 오디오 파일을 여기에 놓아주세요" if self.light else "오디오 파일을 여기에 놓아주세요"
        accepts = supported_file if self.light else lambda path: path.is_file() and path.suffix.lower() in AUDIO_EXTENSIONS
        self.home_drop = DropCard(prompt, self.pick_home, large=True, accepts=accepts)
        self.home_drop.dropped.connect(self.load_path)
        layout.addWidget(self.home_drop)
        layout.addStretch()
        return page

    def build_clients(self):
        page, layout = self.page_layout()
        top = QHBoxLayout()
        top.addWidget(label("내담자 관리", "previewPageTitle"), 1)
        top.addWidget(button("YOHO 파일 열기", lambda: self.pick_file(self.open_saved, work_only=True)))
        layout.addLayout(top)
        tip = label("미분류 축어록을 내담자 이름으로 끌어다 놓으면 분류됩니다.", "muted")
        layout.addWidget(tip)

        body = QHBoxLayout()
        body.setSpacing(15)
        layout.addLayout(body, 1)
        left, right = QVBoxLayout(), QVBoxLayout()
        body.addLayout(left, 5)
        body.addLayout(right, 4)
        client_header = QHBoxLayout()
        self.add_client = QToolButton()
        self.add_client.setObjectName("addClient")
        self.add_client.setText("+")
        self.add_client.setToolTip("내담자 추가")
        self.add_client.setAccessibleName("내담자 추가")
        self.add_client.setFixedSize(32, 31)
        self.add_client.clicked.connect(lambda: self.edit_client_name())
        client_header.addWidget(self.add_client)
        client_header.addWidget(label("내담자", "previewSection"), 1)
        left.addLayout(client_header)
        self.client_tree = WorkTree(clients=True)
        self.client_tree.open_work.connect(self.open_saved)
        self.client_tree.assign_work.connect(self.assign_files)
        self.client_tree.context_requested.connect(self.show_library_menu)
        left.addWidget(self.client_tree, 1)
        unassigned_title = label("미분류 축어록", "previewSection")
        unassigned_title.setMinimumHeight(31)
        right.addWidget(unassigned_title)
        self.unclassified_tree = WorkTree(clients=False)
        self.unclassified_tree.open_work.connect(self.open_saved)
        self.unclassified_tree.assign_work.connect(self.assign_files)
        self.unclassified_tree.context_requested.connect(self.show_library_menu)
        right.addWidget(self.unclassified_tree, 1)
        self.trash_target = TrashTarget()
        self.trash_target.discarded.connect(self.trash_selection)
        self.trash_view = button("휴지통 보기", self.show_trash, "plain")
        self.trash_target.layout().addWidget(self.trash_view)
        layout.addWidget(self.trash_target, alignment=Qt.AlignmentFlag.AlignHCenter)
        return page

    def build_management_footer(self):
        frame = QFrame()
        frame.setObjectName("managementFooter")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(24, 6, 23, 6)
        self.management_feedback = label("", "metadata")
        self.footer_messages = QStackedWidget()
        self.footer_messages.addWidget(self.management_feedback)
        self.footer_messages.addWidget(self.completion_banner)
        layout.addWidget(self.footer_messages, 1)
        self.undo_button = button("되돌리기", lambda: self.replay_management(False))
        self.redo_button = button("다시 실행", lambda: self.replay_management(True))
        layout.addWidget(self.undo_button)
        layout.addWidget(self.redo_button)
        return frame

    def build_settings(self):
        page, layout = self.page_layout("설정")
        card = QFrame()
        card.setProperty("restyled", True)
        body = QVBoxLayout(card)
        body.setContentsMargins(19, 15, 19, 16)
        body.addWidget(label("화면과 편집", "previewSection"))
        form = QFormLayout()
        self.theme_selector = QComboBox()
        self.theme_selector.addItem("라이트", "light")
        self.theme_selector.addItem("다크", "dark")
        self.theme_selector.currentIndexChanged.connect(lambda: self.set_preview_theme(self.theme_selector.currentData()))
        self.font_control = QSpinBox()
        self.font_control.setRange(12, 30)
        self.font_control.setSuffix(" px")
        self.font_control.setValue(self.preferences.transcript_font_px)
        self.font_control.valueChanged.connect(self.change_font_size)
        form.addRow("테마", self.theme_selector)
        self.density_selector = QComboBox()
        self.density_selector.addItem('촘촘하게 (기본)', 'compact')
        self.density_selector.addItem('여유 있게', 'spacious')
        self.density_selector.setCurrentIndex(self.density_selector.findData(self.preferences.layout_density))
        self.density_selector.currentIndexChanged.connect(self.change_layout_density)
        form.addRow('화면 배치', self.density_selector)
        self.dialogue_font_selector = QComboBox()
        featured, installed = dialogue_fonts()
        for name, family in featured:
            self.dialogue_font_selector.addItem(name, family)
        if installed:
            self.dialogue_font_selector.insertSeparator(self.dialogue_font_selector.count())
        for family in installed:
            self.dialogue_font_selector.addItem(family, family)
        selected = self.dialogue_font_selector.findData(self.preferences.dialogue_font)
        if selected < 0:
            self.preferences.dialogue_font = ''
        self.dialogue_font_selector.setCurrentIndex(max(0, selected))
        self.dialogue_font_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.dialogue_font_selector.setMinimumContentsLength(16)
        self.dialogue_font_selector.currentIndexChanged.connect(self.change_dialogue_font)
        form.addRow("대화 글꼴", self.dialogue_font_selector)
        form.addRow("축어록 글자 크기", self.font_control)
        body.addLayout(form)
        layout.addWidget(card)
        layout.addWidget(button("전사 및 고급 설정", self.open_settings), alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch()
        return page

    def show_page(self, page):
        if self.page == "editor" and page != "editor" and self.active is not None:
            self.active.leave_view()
        if self.page == "clients" and page != "clients":
            self.cancel_client_name()
        self.page = page
        self.pages.setCurrentWidget(self.page_widgets[page])
        selected = "clients" if page == "editor" else page
        for key, widget in self.nav.items():
            widget.setChecked(key == selected)
        self.tabs.setProperty("browsing", page != "editor")
        restyle(self.tabs)
        self.refresh_icons()
        if page == "clients":
            self.catalog.reload()
            self.refresh_library()
            self.update_history_buttons()
        elif page == "settings":
            with QSignalBlocker(self.font_control):
                self.font_control.setValue(self.preferences.transcript_font_px)
        elif page == "editor" and self.active:
            self.active.update_editor_header()
        self.to_running.setVisible(self.running_tab() is not None and (page != "editor" or self.active != self.running_tab()))

    def all_works(self, *, trashed=False):
        works = []
        for path in self.store.work_files():
            if self.catalog.trashed(path) != trashed:
                continue
            try:
                works.append((path, self.store.inspect(path)))
            except (OSError, SQLiteError, ValueError, TypeError, KeyError):
                if trashed:
                    works.append((path, {}))
                continue
        return sorted(works, key=lambda pair: pair[1].get("saved_ns", 0), reverse=True)

    @staticmethod
    def title_for(path, meta):
        return meta.get('title', meta.get('preview_title')) or Path(meta.get('audio_name', path.name)).stem

    def client_name(self, path):
        if path is None:
            return None
        return self.catalog.clients.get(self.catalog.owner(path))

    def selected_client(self):
        item = self.client_tree.currentItem()
        if item is not None and item.parent() is not None:
            item = item.parent()
        return item.data(0, ROLE) if item is not None else None

    def refresh_library(self, expand=None):
        if self.name_editor is not None:
            return
        tree = self.client_tree
        opened = {tree.topLevelItem(i).data(0, ROLE) for i in range(tree.topLevelItemCount())
                  if tree.topLevelItem(i).isExpanded()}
        selected = expand or self.selected_client()
        works = self.all_works()
        if self.preview:
            self.catalog.import_labels(works)
        grouped = {}
        self.unclassified_tree.clear()
        for path, meta in works:
            owner = self.catalog.owner(path)
            if owner is None:
                self.unclassified_tree.add_work(path, meta, self.title_for(path, meta), self.colors)
            else:
                grouped.setdefault(owner, []).append((path, meta))
        tree.clear()
        for key, name in self.catalog.named_clients():
            rows = grouped.get(key, [])
            parent = tree.add_client(key, name, len(rows), self.colors)
            rows.sort(key=lambda pair: self.catalog.session(*pair) or 0, reverse=True)
            for path, meta in rows:
                tree.add_work(path, meta, self.title_for(path, meta), self.colors, parent, self.catalog.session(path, meta))
            parent.setExpanded(key == expand or key in opened)
            if key == selected:
                tree.setCurrentItem(parent)

    def schedule_library_refresh(self):
        if self.page == "clients":
            self.library_timer.start()

    def pick_file(self, callback, *, audio_only=False, work_only=False):
        extensions = " ".join(f"*{suffix}" for suffix in sorted(AUDIO_EXTENSIONS))
        filters = f"녹음 ({extensions})" if audio_only else "YOHO 작업 (*.yoho)" if work_only else f"녹음과 YOHO 작업 ({extensions} *.yoho *.yoho.json)"
        selected, _ = QFileDialog.getOpenFileName(self, "파일 선택", "", filters)
        if selected:
            callback(Path(selected))

    def choose_for_page(self):
        if self.page == "editor" and self.active is not None:
            self.active.import_audio()
        elif self.page == "home":
            self.pick_home()
        else:
            self.pick_file(self.open_saved, work_only=True)

    def pick_home(self):
        self.pick_file(self.load_path, audio_only=not self.light)

    def load_path(self, path):
        return self.open_source(Path(path))

    def panes(self):
        return [self.editor_stack.widget(index) for index in range(self.editor_stack.count())]

    def tab_index(self, pane):
        return next((index for index in range(self.tabs.count()) if self.tabs.tabData(index) is pane), -1)

    def add_tab(self, title):
        pane = WorkPane(self)
        self.editor_stack.addWidget(pane)
        with QSignalBlocker(self.tabs):
            index = self.tabs.addTab(title)
            self.tabs.setTabData(index, pane)
            self.tabs.setTabIcon(index, icon("file", self.colors))
            inset = QWidget(self.tabs)
            inset.setFixedSize(30, 22)
            button_layout = QHBoxLayout(inset)
            button_layout.setContentsMargins(0, 1, 10, 1)
            close = QToolButton(inset)
            close.setObjectName("tabClose")
            close.setText("×")
            close.setFixedSize(20, 20)
            close.setAccessibleName("축어록 탭 닫기")
            close.clicked.connect(lambda: self.close_tab(self.tab_index(pane)))
            button_layout.addWidget(close)
            self.tabs.setTabButton(index, QTabBar.ButtonPosition.RightSide, inset)
        self.apply_colors()
        return pane

    def open_source(self, path):
        path = path.resolve()
        if not supported_file(path):
            return False
        if path.suffix.lower() == ".yoho":
            return self.open_saved(path)
        for pane in self.panes():
            if pane.initial_source == path or (pane.connected and pane.workspace.audio == path):
                self.activate_tab(pane)
                return True
        pane = self.add_tab(path.stem)
        if pane.load_recording(path):
            self.activate_tab(pane)
            return True
        self.close_tab(self.tab_index(pane))
        return False

    def open_fresh_transcript(self, previous):
        audio = previous.workspace.audio
        if audio is None or not audio.is_file() or not previous.workspace.identity.unchanged(audio):
            previous.status.setText('녹음 파일이 바뀌었거나 연결이 끊겼습니다. 다시 연결해 주세요.')
            return False
        if previous.workspace.path is not None:
            previous.table.itemDelegate().commit_active()
            if not previous.save_work():
                return False
        pane = self.add_tab(f'{audio.stem} / 새 축어록')
        if pane.load_recording(audio, create_new=True):
            self.activate_tab(pane)
            return True
        self.close_tab(self.tab_index(pane))
        return False

    def open_saved(self, path, *, restore_view=True):
        path = path.resolve()
        if not supported_file(path) or path.suffix.lower() != ".yoho" or self.catalog.trashed(path):
            return False
        for pane in self.panes():
            if pane.workspace.path == path or pane.initial_source == path:
                self.activate_tab(pane)
                return True
        pane = self.add_tab("축어록")
        if pane.open_saved(path, restore_view=restore_view):
            if self.preview and pane.workspace.path is not None:
                self.catalog.import_labels([(pane.workspace.path, self.store.inspect(pane.workspace.path))])
            if not path.is_relative_to(self.store.root.resolve()):
                pane.initial_source = path
            self.activate_tab(pane)
            return True
        self.close_tab(self.tab_index(pane))
        return False

    def tab_selected(self, index):
        pane = self.tabs.tabData(index) if index >= 0 else None
        if pane is not None:
            self.activate_tab(pane)

    def activate_tab(self, pane):
        if self.active is not None and self.active is not pane and self.page == "editor":
            self.active.leave_view()
        changed = self.active is not pane or self.page != "editor"
        self.active = pane
        self.editor_stack.setCurrentWidget(pane)
        with QSignalBlocker(self.tabs):
            self.tabs.setCurrentIndex(self.tab_index(pane))
        self.show_page("editor")
        if changed:
            pane.enter_view()
            if pane.table.itemDelegate().editing_cell() is None:
                pane.table.setFocus()

    def close_tab(self, index):
        pane = self.tabs.tabData(index) if index >= 0 else None
        if pane is None:
            return False
        if pane.worker is not None:
            self.activate_tab(pane)
            pane.status.setText("이 탭에서 진행 중인 작업을 중단하거나 완료한 뒤 닫아 주세요.")
            return False
        if not pane.close():
            return False
        was_active = pane is self.active
        with QSignalBlocker(self.tabs):
            self.tabs.removeTab(index)
        self.editor_stack.removeWidget(pane)
        pane.deleteLater()
        if was_active:
            self.active = None
            if self.page == "editor" and self.tabs.count():
                self.tab_selected(self.tabs.currentIndex())
            elif self.page == "editor":
                self.show_page("clients")
        return True

    def running_tab(self):
        return next((pane for pane in self.panes() if pane.worker is not None), None)

    def transcription_blocked(self, pane):
        running = self.running_tab()
        return running is not None and running is not pane

    def show_running(self):
        running = self.running_tab()
        if running is not None:
            self.activate_tab(running)

    def update_tab(self, pane, title):
        index = self.tab_index(pane)
        if index >= 0:
            running = self.running_tab() is pane
            self.tabs.setTabText(index, title)
            operation = "화자 분석 중" if pane.job_panel.kind == "speakers" else "전사 중"
            self.tabs.setTabToolTip(index, f"{title} · {operation}" if running else title)
            self.tabs.setTabIcon(index, spinning_icon(self.spin_angle, self.colors) if running else icon("file", self.colors))

    def spin_tab_icon(self):
        pane = self.running_tab()
        if pane is None:
            self.spin_timer.stop()
            return
        self.spin_angle = (self.spin_angle + 32) % 360
        index = self.tab_index(pane)
        if index >= 0:
            self.tabs.setTabIcon(index, spinning_icon(self.spin_angle, self.colors))

    def job_changed(self):
        for pane in self.panes():
            pane.workspace.update_controls()
            if pane.doc is not None and pane.worker is None:
                pane.refresh_count()
            pane.update_editor_header()
        running = self.running_tab()
        if running is None:
            self.spin_timer.stop()
            if self._quit_when_idle:
                self._quit_when_idle = False
                QTimer.singleShot(0, self, self.request_tray_exit)
        elif not self.spin_timer.isActive():
            self.spin_timer.start()
        self.to_running.setVisible(running is not None and (self.page != "editor" or self.active is not running))

    def change_dialogue_font(self, index):
        self.preferences.dialogue_font = self.dialogue_font_selector.itemData(index) or ''
        for pane in self.panes():
            if pane.doc is not None:
                pane.resize_transcript_rows()
                pane.table.viewport().update()
        self.preferences.save()

    def change_font_size(self, size):
        self.preferences.transcript_font_px = size
        for pane in self.panes():
            pane.refresh_paint()
            pane.update_editor_header()
        self.preferences.save()

    def change_layout_density(self, _index):
        self.preferences.layout_density = self.density_selector.currentData()
        self.apply_layout_density()
        self.apply_colors()
        self.preferences.save()

    def apply_layout_density(self):
        compact = self.preferences.layout_density == 'compact'
        self.setMinimumSize(*( (760, 500) if compact else (920, 625)))
        self.sidebar.setFixedWidth(143 if compact else 177)
        self.top_bar.layout().setContentsMargins(*( (10, 3, 10, 3) if compact else (20, 8, 21, 8)))
        self.tabs.setIconSize(QSize(15, 15) if compact else QSize(18, 18))
        for control in self.nav.values():
            control.setIconSize(QSize(17, 17) if compact else QSize(22, 22))
            control.setMinimumHeight(32 if compact else 43)
        for page in self.page_widgets.values():
            if page.layout() is not None:
                page.layout().setContentsMargins(*( (16, 11, 16, 11) if compact else (29, 22, 29, 21)))
                page.layout().setSpacing(8 if compact else 13)
        for pane in self.panes():
            pane.apply_layout_density()

    def open_settings(self):
        dialog = SettingsDialog(self.preferences, self, light=self.light, task_model_choices=True)
        result = dialog.exec()
        if result == 2:
            self.pick_file(self.open_saved, work_only=True)
        elif result == QDialog.DialogCode.Accepted:
            preferences = dialog.value()
            if preferences.engine != self.preferences.engine and not any(pane.worker for pane in self.panes()):
                from .startup import ensure_model
                if not ensure_model(self, self.inference, preferences.engine, preferences.theme):
                    preferences.engine = self.preferences.engine
                    preferences.general_engine = self.preferences.general_engine
                    if preferences.engine in DEVELOPER_ENGINES:
                        preferences.developer_mode = self.preferences.developer_mode
            self.preferences = preferences
            for pane in self.panes():
                pane.preferences = self.preferences
                pane.set_speaker_auto(pane.speaker_auto.isChecked())
                pane.update_transcription_actions()
            self.set_preview_theme(self.preferences.theme)

    def set_preview_theme(self, mode, persist=True):
        self.preferences.theme = mode
        self.colors = PALETTES[mode]
        light = mode == "light"
        if self.theme_switch.isChecked() != light:
            with QSignalBlocker(self.theme_switch):
                self.theme_switch.setChecked(light)
            self.theme_switch.move_knob(light)
        with QSignalBlocker(self.theme_selector):
            self.theme_selector.setCurrentIndex(self.theme_selector.findData(mode))
        self.apply_colors()
        if self.page == "clients":
            self.refresh_library()
        if persist:
            self.preferences.save()

    def apply_colors(self):
        register_fonts()
        self.control_icons = self.control_art.icons(self.preferences.theme, self.colors)
        compact = self.preferences.layout_density == 'compact'
        css = STYLES.substitute(self.colors, family=FONT_FAMILY, **self.control_icons)
        if compact:
            css += ('QPushButton {padding:3px 8px;min-height:18px;} '
                    'QPushButton#nav {padding-left:8px;} QTabBar::tab {padding:4px 7px;} '
                    'QComboBox {padding:3px 23px 3px 7px;} QHeaderView::section {padding:5px 6px;} '
                    'QLabel#previewPageTitle,QLineEdit#transcriptTitleInput {font-size:19px;}')
        app = QApplication.instance()
        palette = workbench_palette(self.colors)
        if app.palette() != palette:
            app.setPalette(palette)
        if app.styleSheet() != css:
            app.setStyleSheet(css)
        self.home_drop.update_icon(self.colors)
        self.trash_target.update_icon(self.colors)
        self.undo_button.setIcon(icon("undo", self.colors))
        self.redo_button.setIcon(icon("redo", self.colors))
        logo = brand_logo(self.preferences.theme, icon_size=34 if compact else 43, wordmark_height=22 if compact else 27)
        if logo.isNull():
            self.logo.setText("YOHO")
        else:
            self.logo.setPixmap(logo)
        self.theme_switch.colors = self.colors
        self.theme_switch.update()
        self.window_chrome.update_icons(self.colors)
        self.refresh_icons()
        for pane in self.panes():
            pane.refresh_paint()

    def refresh_icons(self):
        for key, item in self.nav.items():
            item.setIcon(icon(NAV_ICONS[key], self.colors, highlighted=item.isChecked()))

    def eventFilter(self, receiver, event):
        if (isinstance(receiver, QWidget) and (receiver is self or self.isAncestorOf(receiver))
                and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress)
                and event.modifiers() == Qt.KeyboardModifier.ControlModifier
                and event.key() in (Qt.Key.Key_Z, Qt.Key.Key_Y) and QApplication.activeModalWidget() is None):
            if self.active and getattr(self.active.table.itemDelegate().active_editor, 'composing', False):
                return False
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                self.replay_management(event.key() == Qt.Key.Key_Y)
            return True
        return super().eventFilter(receiver, event)

    def closeEvent(self, event):
        if (sys.platform == 'win32' and not self.preview and not self._quit_requested
                and self.ensure_tray() is not None):
            self.hide()
            event.ignore()
            return
        ongoing = next((pane for pane in self.panes() if pane.worker is not None), None)
        if ongoing is not None:
            self.activate_tab(ongoing)
            ongoing.status.setText("진행 중인 작업을 중단하거나 완료한 뒤 닫아 주세요.")
            event.ignore()
            return
        self.catalog.reload()
        trash = tuple(stem for stem, pending in self.catalog.data["trash"].items() if pending)
        if trash:
            if self.isHidden() or self.isMinimized():
                self.restore_from_tray()
            answer = QMessageBox.warning(self, "YOHO 종료 · 휴지통 비우기",
                f"종료하면 휴지통의 축어록 {len(trash)}개가 영구 삭제됩니다.\n"
                "삭제한 축어록은 복원할 수 없습니다. 종료할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                self.restore_from_tray()
                event.ignore()
                return
        for pane in self.panes():
            if not self.close_tab(self.tab_index(pane)):
                event.ignore()
                return
        if trash:
            try:
                failures = self.catalog.purge(trash, self.store.remove_trashed)
            except OSError as error:
                failures = [str(error)]
            if failures:
                self.restore_from_tray()
                self.refresh_managed_items()
                QMessageBox.warning(self, "휴지통 비우기 실패", "\n".join(failures))
                event.ignore()
                return
        if self.inference is not None:
            self.inference.close()
        if self.notification_tray is not None:
            self.notification_tray.hide()
        QApplication.instance().removeEventFilter(self)
        event.accept()
