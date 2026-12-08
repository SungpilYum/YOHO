"""Developer-only, read-only voice scores with per-window review controls."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView,
                               QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from .progress import clock_text


STATUS = {'ok': '일치', 'insufficient': '근거 부족', 'review': '확인 필요',
          'corrected': '자동 교정', 'reverted': '교정 취소'}


class SpeakerPlot(QWidget):
    def __init__(self, report, colors):
        super().__init__()
        self.report = report
        self.colors = colors
        self.setMinimumHeight(157)
        self.setAccessibleName('구역별 화자 벡터 군집 분포')

    def paintEvent(self, _event):
        colors = self.colors
        labels = self.report['labels']
        points = self.report['points']
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            bounds = QRectF(self.rect()).adjusted(38, 13, -18, -33)
            painter.fillRect(bounds, QColor(colors['surface']))
            painter.setPen(QPen(QColor(colors['line'])))
            painter.drawRect(bounds)
            if not points:
                painter.setPen(QColor(colors['text']))
                painter.drawText(bounds, Qt.AlignmentFlag.AlignCenter, '비교할 대표 발화가 부족합니다.')
                return
            signed = len(labels) == 2
            center = bounds.center().y() if signed else bounds.bottom()
            painter.drawLine(QPointF(bounds.left(), center), QPointF(bounds.right(), center))
            total = max(1, len(self.report['windows']) - 1)
            for window, cluster, online, score in points:
                pos = labels.index(cluster)
                base = colors['icon'] if pos == 0 else colors['icon2'] if pos == 1 else QColor.fromHsv((pos*67)%360,160,205)
                painter.setBrush(QColor(base))
                painter.setPen(QPen(QColor(colors['text']), 1.1) if cluster != online else QPen(Qt.PenStyle.NoPen))
                x = bounds.left() + 5 + (bounds.width()-10) * min(window/total, 1)
                y = center - max(-1, min(score, 1)) * (bounds.height()*.46 if signed else bounds.height()*.94)
                painter.drawEllipse(QPointF(x,y), 3.3, 3.3)
            painter.setPen(QColor(colors['muted']))
            axis = (f'{labels[0]} 유사도 - {labels[1]} 유사도' if signed else '화자 간 유사도 차이')
            painter.drawText(QRectF(4,bounds.bottom()+4,self.width()-8,26),
                             Qt.AlignmentFlag.AlignCenter, f'구역 순서 →   ·   {axis}')


class SpeakerReportDialog(QDialog):
    def __init__(self, pane, report):
        super().__init__(pane)
        self.pane, self.report = pane, report
        self.setWindowTitle('화자 연결 상세 결과')
        self.resize(720, 505)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        layout.addWidget(SpeakerPlot(report, pane.colors))
        self.table = QTableWidget(len(report['windows']), 4)
        self.table.setHorizontalHeaderLabels(['구역', '시간', '결과', '판정 근거'])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setColumnWidth(0, 63)
        self.table.setColumnWidth(2, 88)
        layout.addWidget(self.table, 1)
        self.table.itemSelectionChanged.connect(self.update_selection)
        self.table.cellDoubleClicked.connect(lambda *_: self.jump())
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        actions.button(QDialogButtonBox.StandardButton.Close).setText('닫기')
        self.go = QPushButton('해당 구역 열기')
        self.undo = QPushButton('이 구역 교정 취소')
        actions.addButton(self.go, QDialogButtonBox.ButtonRole.ActionRole)
        actions.addButton(self.undo, QDialogButtonBox.ButtonRole.ActionRole)
        self.go.clicked.connect(self.jump)
        self.undo.clicked.connect(self.revert)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self.refresh()

    def refresh(self):
        report = self.report
        agreement = report['agreement']
        separation = report['silhouette']
        details = [f"대표 발화 {report['samples']}개", f"자동 교정 {report['corrected']}구역",
                   f"확인 필요 {sum(w['status']=='review' for w in report['windows'])}구역"]
        if agreement is not None:
            details.append(f'교정 전 군집 일치 {agreement:.1%}')
        if separation is not None:
            details.append(f'분리도 {separation:.2f}')
        if report['failed'] or not report['available']:
            details.append('일부 화자 벡터를 준비할 수 없었습니다.')
        self.summary.setText(' · '.join(details))
        for row, window in enumerate(report['windows']):
            text = (str(window['index']+1), f"{clock_text(window['start'])}–{clock_text(window['end'])}",
                    STATUS[window['status']], window['reason'])
            for col, value in enumerate(text):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.update_selection()

    def selected(self):
        row = self.table.currentRow()
        return self.report['windows'][row] if row >= 0 else None

    def update_selection(self):
        if not hasattr(self, 'go'):
            return
        selected = self.selected()
        self.go.setEnabled(selected is not None)
        self.undo.setEnabled(bool(selected and selected['status']=='corrected'))

    def jump(self):
        if (window := self.selected()) is None:
            return
        pane = self.pane
        row = next((i for i,s in enumerate(pane.doc.segments) if s.end>window['start'] and s.start<window['end']), None)
        if row is not None:
            pane.table.setCurrentCell(row, 3)
            pane.table.scrollToItem(pane.table.item(row, 3))
        if pane.connected:
            pane.seek_to(round(window['start']*1000))
        self.accept()

    def revert(self):
        if (window := self.selected()) is None or window['status'] != 'corrected':
            return
        from .speaker_update import merge_speaker
        pane = self.pane
        rows = {row.id: row for row in pane.doc.segments}
        for key, before, after in window['corrections']:
            row = rows.get(key)
            if row is not None and row.versions.get('speaker', {}).get('ai', row.speaker) == after:
                merge_speaker(row, before)
        window['status'], window['reason'] = 'reverted', '이 구역의 자동 교정을 취소했습니다.'
        self.report['corrected'] = sum(w['status']=='corrected' for w in self.report['windows'])
        pane.refresh_table()
        pane.workspace.mark(data=True)
        pane.workspace.save_now()
        self.refresh()
