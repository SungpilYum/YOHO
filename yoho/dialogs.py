from PySide6.QtWidgets import (QDialog, QVBoxLayout, QFormLayout, QComboBox, QLabel,
    QPlainTextEdit, QDialogButtonBox, QLineEdit, QCheckBox, QPushButton, QScrollArea, QWidget, QColorDialog, QAbstractButton)
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from .preferences import Preferences
from .moss_presets import MOSS_FULL_SPEAKERS, MOSS_ONLY, MOSS_ONLY_MLX
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS, parallel_preset_available
from .workbench_theme import PALETTES


class DeveloperModeSwitch(QAbstractButton):
    def __init__(self, enabled, theme):
        super().__init__()
        self.colors = PALETTES[theme]
        self.setCheckable(True)
        self.setChecked(enabled)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(44, 25)
        self.setAccessibleName('개발자 모드')
        self.setToolTip('개발자용 분석 방식과 화자 점검 상세 결과 표시')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = self.isChecked()
        colors = self.colors
        painter.setPen(QPen(QColor(colors['focus' if self.hasFocus() else 'line'])))
        painter.setBrush(QColor(colors['accent' if checked else 'track']))
        painter.drawRoundedRect(QRectF(1, 2, 42, 21), 10.5, 10.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#FFFFFF'))
        painter.drawEllipse(QRectF(23 if checked else 5, 5, 15, 15))
        painter.end()


class SettingsDialog(QDialog):
    def __init__(self, preferences, parent=None, *, light=False, task_model_choices=False):
        super().__init__(parent)
        self.setWindowTitle("설정")
        self.transcript_font_px = preferences.transcript_font_px
        self.layout_density = preferences.layout_density
        self.expression_preference = preferences.expressions
        self.speaker_colors = preferences.speaker_colors
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        outer=layout
        scroll=QScrollArea();scroll.setWidgetResizable(True)
        body=QWidget();layout=QVBoxLayout(body);scroll.setWidget(body);outer.addWidget(scroll)
        self.colors={name:getattr(preferences,name) for name in ('light_ai','light_user','dark_ai','dark_user')}
        self.color_buttons={}
        form = QFormLayout()
        self.engine = QComboBox()
        from .moss_mlx import offered
        mlx = offered()
        solo = MOSS_ONLY_MLX if mlx and preferences.engine != MOSS_ONLY else MOSS_ONLY
        self.engine.addItem('MOSS 단독 · 최대 1분 겹침', solo)
        if parallel_preset_available():
            self.engine.addItem('Whisper Turbo + ER 병렬', PARALLEL_PRESET)
        self.engine.setCurrentIndex(max(0, self.engine.findData(preferences.general_engine or preferences.engine)))
        self.developer_mode = DeveloperModeSwitch(preferences.developer_mode, preferences.theme)
        self.developer_engine = QComboBox()
        self.developer_engine.addItem('일반 분석 방식 사용')
        if mlx:
            self.developer_engine.addItem('통합 · MOSS Apple GPU (MLX)', 'moss-mlx')
        self.developer_engine.addItem('통합 · MOSS 호환 모드' if mlx else '통합 · MOSS (음성·화자 함께 분석)', 'moss')
        self.developer_engine.addItem('MOSS + 전체 화자 분석 (pyannote·ERes2Net)', MOSS_FULL_SPEAKERS)
        self.developer_engine.addItem('faster-whisper · 전사만', 'turbo')
        if preferences.developer_mode:
            self.developer_engine.setCurrentIndex(max(0, self.developer_engine.findData(preferences.engine)))
        if not light:
            if not task_model_choices:
                form.addRow("일반 분석 방식", self.engine)
            form.addRow('개발자 모드', self.developer_mode)
            form.addRow('개발자용 분석 방식', self.developer_engine)
            self.developer_mode.toggled.connect(lambda checked: form.setRowVisible(self.developer_engine, checked))
            form.setRowVisible(self.developer_engine, preferences.developer_mode)
        self.memory_policy = QComboBox()
        self.memory_policy.addItem('안정 우선', 'stable')
        self.memory_policy.addItem('메모리 최대 활용', 'maximum')
        self.memory_policy.setCurrentIndex(self.memory_policy.findData(preferences.memory_policy))
        self.engine.currentIndexChanged.connect(self.update_memory_policy)
        self.developer_engine.currentIndexChanged.connect(self.update_memory_policy)
        self.developer_mode.toggled.connect(self.update_memory_policy)
        self.update_memory_policy()
        if not light:
            form.addRow('MOSS 메모리 사용', self.memory_policy)
        self.limit_speakers = QCheckBox('입력한 화자 수를 상한으로 적용')
        self.limit_speakers.setChecked(preferences.limit_speakers)
        if not light:
            form.addRow('최대 인원 제한', self.limit_speakers)
        self.language = QComboBox()
        for label, code in [("한국어", "ko"), ("영어", "en"), ("자동", "")]:
            self.language.addItem(label, code)
        self.language.setCurrentIndex(self.language.findData(preferences.language))
        if not light:
            form.addRow("녹음 언어", self.language)
        self.rate = QComboBox()
        for rate in [.5, .75, 1., 1.25, 1.5, 2.]:
            self.rate.addItem(f"{rate:g}배", rate)
        self.rate.setCurrentIndex(self.rate.findData(preferences.playback_rate))
        form.addRow("재생 속도", self.rate)
        self.theme=QComboBox();self.theme.addItem('라이트','light');self.theme.addItem('다크','dark')
        self.theme.setCurrentIndex(self.theme.findData(preferences.theme));form.addRow('화면 모드',self.theme)
        for name,label in [('light_ai','라이트 · AI 원문'),('light_user','라이트 · 사용자 수정'),('dark_ai','다크 · AI 원문'),('dark_user','다크 · 사용자 수정')]:
            button=QPushButton();self.color_buttons[name]=button
            button.clicked.connect(lambda checked=False,key=name:self.choose_color(key))
            form.addRow(label,button)
        reset=QPushButton('글자색 기본값 복원');reset.clicked.connect(self.reset_colors);form.addRow(reset)
        self.refresh_colors()
        layout.addLayout(form)
        self.filler_parentheses = QCheckBox("추임새를 괄호로 표시 (아), (음)")
        self.filler_parentheses.setChecked(preferences.filler_parentheses)
        layout.addWidget(self.filler_parentheses)
        self.hotwords = QPlainTextEdit(preferences.hotwords)
        self.hotwords.setPlaceholderText("예: 인지행동치료, 상담센터 이름\n음성에 실제로 나온 용어의 인식을 돕습니다.")
        self.hotwords.setMaximumHeight(100)
        if not light:
            layout.addWidget(QLabel("고유명사·전문 용어 (선택)"))
            layout.addWidget(self.hotwords)
        self.open_project_btn = QPushButton("저장한 작업 열기…")
        self.open_project_btn.clicked.connect(lambda: self.done(2))
        layout.addWidget(self.open_project_btn)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)

    def refresh_colors(self):
        for name,button in self.color_buttons.items():
            background=PALETTES[name.split('_', 1)[0]]['surface']
            button.setText('글자색 선택 · '+self.colors[name])
            button.setStyleSheet(f'background:{background};color:{self.colors[name]};')

    def choose_color(self,name):
        color=QColorDialog.getColor(QColor(self.colors[name]),self,'글자색 선택')
        if color.isValid():self.colors[name]=color.name();self.refresh_colors()

    def reset_colors(self):
        defaults=Preferences()
        self.colors={name:getattr(defaults,name) for name in self.colors};self.refresh_colors()

    def selected_engine(self):
        if self.developer_mode.isChecked() and (engine := self.developer_engine.currentData()):
            return engine
        return self.engine.currentData()

    def update_memory_policy(self):
        self.engine.setEnabled(not (self.developer_mode.isChecked() and self.developer_engine.currentIndex() > 0))
        self.memory_policy.setEnabled(self.selected_engine() not in WHISPER_PRESETS)

    def value(self):
        engine = self.selected_engine()
        general = self.engine.currentData()
        return Preferences(engine=engine, memory_policy=self.memory_policy.currentData(), language=self.language.currentData(),
            hotwords=self.hotwords.toPlainText().strip()[:2000], playback_rate=self.rate.currentData(),
            expressions=self.expression_preference, filler_parentheses=self.filler_parentheses.isChecked(),
            transcript_font_px=self.transcript_font_px, layout_density=self.layout_density,
            theme=self.theme.currentData(), speaker_colors=self.speaker_colors, limit_speakers=self.limit_speakers.isChecked(),
            developer_mode=self.developer_mode.isChecked(),
            general_engine=PARALLEL_PRESET if engine != general and general == PARALLEL_PRESET else None, **self.colors)


class SpeakerNamesDialog(QDialog):
    def __init__(self, doc, selected=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("화자 이름")
        self.resize(420, 360)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("이름을 바꾸면 같은 화자의 모든 발화에 적용합니다."))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        form = QFormLayout(body)
        self.edits = {}
        for speaker in dict.fromkeys(s.speaker for s in doc.segments):
            edit = QLineEdit(doc.speaker_names.get(speaker, ""))
            edit.setPlaceholderText("이름 또는 역할 (예: 상담자)")
            edit.setMaxLength(80)
            form.addRow(speaker, edit)
            self.edits[speaker] = edit
        scroll.setWidget(body)
        layout.addWidget(scroll)
        if selected in self.edits:
            self.edits[selected].setFocus()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self):
        return {key: edit.text().strip() for key, edit in self.edits.items()}


class ExportDialog(QDialog):
    def __init__(self, parent=None, *, allow_work_file=True):
        super().__init__(parent)
        self.setWindowTitle("내보내기")
        self.resize(460, 340)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.format = QComboBox()
        for label, key in [("상담 축어록 · TXT", "counseling"), ("YOHO 파일 · .yoho", "yoho"),
                           ("텍스트 · TXT", "txt"), ("자막 · SRT", "srt"), ("표 · CSV", "csv"),
                           ("프로젝트 사본 · JSON", "project")]:
            self.format.addItem(label, key)
        self.format.model().item(self.format.findData("yoho")).setEnabled(allow_work_file)
        self.format.setCurrentIndex(self.format.findData('counseling'))
        form.addRow("저장 형식", self.format)
        layout.addLayout(form)
        self.timestamps = QCheckBox("시간 표시 포함")
        self.timestamps.setChecked(False)
        self.speakers = QCheckBox("화자 이름 포함")
        self.speakers.setChecked(True)
        layout.addWidget(self.timestamps)
        layout.addWidget(self.speakers)
        self.merge_consecutive = QCheckBox("같은 화자의 연속 대화를 하나로 합치기")
        self.merge_consecutive.setChecked(True)
        self.number_speakers = QCheckBox("화자별 번호 붙이기 (김1, 박1, 김2…)")
        self.number_speakers.setChecked(True)
        layout.addWidget(self.merge_consecutive)
        layout.addWidget(self.number_speakers)
        self.note = QLabel("작업은 앱 안에 자동 저장됩니다. 이 내보내기는 별도 사본입니다. 프로젝트 사본을 옮길 때는 원본 녹음도 함께 보관하세요.")
        self.note.setWordWrap(True)
        self.format_note = QLabel()
        self.format_note.setWordWrap(True)
        layout.addWidget(self.format_note)
        layout.addWidget(self.note)
        self.format.currentIndexChanged.connect(self.update_options)
        self.update_options()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def update_options(self):
        key = self.format.currentData()
        self.format_note.setVisible(key == "yoho")
        self.format_note.setText("편집 내용과 현재 위치를 YOHO 작업 파일로 저장합니다. 다른 PC로 옮길 때는 원본 녹음도 함께 복사하세요." if key == "yoho" else "")
        self.note.setVisible(key != "yoho")
        self.timestamps.setEnabled(key in ("txt", "counseling"))
        self.timestamps.setVisible(key != "yoho")
        self.speakers.setEnabled(key in ("txt", "srt"))
        self.speakers.setVisible(key not in ("counseling", "yoho"))
        self.merge_consecutive.setVisible(key == "counseling")
        self.number_speakers.setVisible(key == "counseling")
