from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from yoho.app import MainWindow
from yoho.domain import Segment, Transcript
from yoho.preferences import Preferences
from yoho.workbench import Workbench


def test_numeric_progress_preserves_speaker_ordinal_and_window_count():
    from yoho.transcription_state import parallel_progress_text, window_progress_text

    windows = [[i, i + 1] for i in range(10)]
    assert window_progress_text({'windows': windows, 'completed': [0, 1, 3]}) == (
        '전체 10구간 중 3구간 완료 · 3번 구간 처리 중')
    assert window_progress_text({'windows': windows, 'completed': list(range(10)), 'asr_complete': True}) == (
        '전체 10구간 중 10구간 완료')
    assert parallel_progress_text({'parallel_progress': {'phase': 'extracting', 'done': 6, 'total': 24}}).endswith('24줄 중 7번째')


def test_whole_moss_percentage_uses_draft_timestamps_and_real_completion():
    from yoho.transcription_state import whole_moss_progress_text

    data = {'signature': {'engine': 'moss'}, 'windows': [[0, 100]], 'duration': 100}
    # An older checkpoint incorrectly marked this window completed; a retry has no position yet.
    failed = {**data, 'completed': [0], 'empty_windows': [0], 'until': 100}
    assert '첫 시간표시 대기 중' in whole_moss_progress_text(failed)
    draft = {**data, 'draft_ids': ['private-draft'], 'until': 42.7}
    assert whole_moss_progress_text(draft) == '전사 위치 · 42% · 00:00:42 / 00:01:40'
    assert '99%' in whole_moss_progress_text({**draft, 'until': 100})
    assert '100%' in whole_moss_progress_text({**data, 'completed': [0]})
    assert whole_moss_progress_text({**draft, 'windows': [[0, 50], [50, 100]]}) == ''
    assert whole_moss_progress_text({**draft, 'signature': {'engine': 'turbo-er'}}) == ''


def test_compact_status_stays_on_one_line_with_detailed_status_hidden():
    from PySide6.QtWidgets import QScrollArea
    from yoho.transcription_state import TranscriptionState

    app = QApplication.instance() or QApplication([])
    state = TranscriptionState(lambda: None, lambda: None)
    state.resize(300, 280)
    state.update_state('light', True, {'duration': 80}, stage='음성을 텍스트로 변환 중…')
    state.show()
    app.processEvents()
    assert state.width() == 300 and not state.heading.wordWrap()
    assert state.heading.text() == '전사 중'
    assert state.heading.fontMetrics().horizontalAdvance(state.heading.text()) <= state.heading.width()
    assert state.details_panel.stage.text() == '음성을 텍스트로 변환 중…' and state.details_panel.isHidden()
    assert state.findChild(QScrollArea, 'transcriptionBody').horizontalScrollBar().maximum() == 0
    state.close()


def test_progress_stacks_larger_art_above_centered_wrapping_details():
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea
    from yoho.transcription_state import TranscriptionState

    app = QApplication.instance() or QApplication([])
    state = TranscriptionState(lambda: None, lambda: None)
    state.resize(740, 520)
    data = {'windows': [[i * 10, (i + 1) * 10] for i in range(8)], 'completed': [0, 1], 'duration': 80}
    note = '메모리에 맞춰 녹음을 구간으로 나누고 완료한 대사를 저장하고 있습니다. ' * 2
    state.update_state('light', False, data, stage='대사와 화자를 함께 처리 중…', note=note)
    state.show()
    app.processEvents()
    widgets = (state.picture, state.heading_row, state.details_toggle)
    rects = [widget.geometry() for widget in widgets]
    assert all(upper.bottom() < lower.top() for upper, lower in zip(rects, rects[1:]))
    assert max(rect.center().x() for rect in rects) - min(rect.center().x() for rect in rects) <= 1
    assert state.heading.geometry().right() < state.ring.geometry().left()
    assert abs(state.heading.geometry().center().y() - state.ring.geometry().center().y()) <= 1
    assert max(state.picture.pixmap().width(), state.picture.pixmap().height()) == 195
    state.details_toggle.click()
    app.processEvents()
    assert state.details_panel.isVisible() and state.details_panel.y() > state.details_toggle.geometry().bottom()
    assert state.details_panel.width() >= state.width() - 100
    assert state.details_panel.windows.text() == '전체 8구간 중 2구간 완료 · 3번 구간 처리 중'
    assert state.details_panel.coverage.x() == state.details_panel.windows.x()
    assert state.details_panel.coverage.y() > state.details_panel.windows.geometry().bottom()
    assert all(line.alignment() & Qt.AlignmentFlag.AlignHCenter for line in state.details_panel.lines)
    assert state.findChild(QScrollArea).horizontalScrollBar().maximum() == 0
    state.resize(390, 340)
    state.update_state('dark', True, data, stage='대사와 화자를 함께 처리 중…', note=note)
    app.processEvents()
    assert max(state.picture.pixmap().width(), state.picture.pixmap().height()) == 101
    assert state.details_panel.isVisible()
    assert state.details_panel.coverage.y() > state.details_panel.windows.geometry().bottom()
    assert state.details_panel.notes.height() > state.details_panel.notes.fontMetrics().lineSpacing()
    assert state.findChild(QScrollArea).horizontalScrollBar().maximum() == 0
    state.close()


def test_whole_moss_percentage_is_available_only_in_details():
    from yoho.transcription_state import TranscriptionState

    app = QApplication.instance() or QApplication([])
    state = TranscriptionState(lambda: None, lambda: None)
    state.update_state('light', False, {'signature': {'engine': 'moss'}, 'windows': [[0, 100]],
                                       'duration': 100, 'until': 42, 'draft_ids': ['private']},
                       stage='대사와 화자를 함께 처리 중…')
    state.show()
    app.processEvents()
    assert state.heading.text() == '전사 중' and state.details_panel.isHidden()
    state.details_toggle.click()
    assert state.details_panel.windows.isVisible() and '42%' in state.details_panel.windows.text()
    state.close()


def test_split_moss_details_reset_the_percentage_for_the_next_window():
    from yoho.moss_presets import MOSS_ONLY
    from yoho.transcription_state import window_progress_text

    data = {'signature': {'engine': MOSS_ONLY}, 'windows': [[0, 60], [60, 120], [120, 180]],
            'completed': [0], 'moss_window_progress': {'index': 1, 'percent': 42}}
    assert window_progress_text(data) == '구간 2/3 · 현재 구간 42%'
    data['completed'].append(1)
    assert window_progress_text(data) == '구간 3/3 · 현재 구간 0%'
    data['completed'].append(2)
    assert window_progress_text(data) == '구간 3/3 · 100% 완료'


def test_completion_records_this_runs_elapsed_and_only_new_windows(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Preferences(), workspace_root=tmp_path, workspace_enabled=False)
    windows = [[0, 20], [20, 40], [40, 60]]
    saved = Transcript('audio.wav', resume_data={'windows': windows, 'completed': [0]})
    window.doc = Transcript('audio.wav')
    window._next_transcription_config = {'resume': saved}
    window.job_panel.kind = 'convert'
    window.job_panel.started = 100.
    monkeypatch.setattr('yoho.app.monotonic', lambda: 175.)
    window.transcribed(Transcript('audio.wav', [Segment(0, 2, '대사', 'A')],
        resume_data={'windows': windows, 'completed': [0, 1, 2], 'complete': True}))
    assert window.doc.resume_data['last_run_elapsed'] == '이번 실행 2/3구간 · 00:01:15'
    assert window.status.text().endswith('이번 실행 2/3구간 · 00:01:15')
    window.dirty = False
    window.close()


def test_mismatched_resume_requires_confirmation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(preferences=Preferences(engine='moss'), workspace_root=tmp_path)
    window.doc = Transcript('audio.wav', resume_data={'signature': {
        'format': 2, 'memory_policy': 'stable', 'engine': 'turbo', 'language': 'ko', 'speakers': None, 'hotwords': '',
    }})
    launched = []
    warnings = []
    monkeypatch.setattr(window, 'launch', lambda *_: launched.append(window._next_transcription_config))
    monkeypatch.setattr(QMessageBox, 'warning',
                        lambda *args: warnings.append(args[2]) or QMessageBox.StandardButton.No)
    window.resume_transcription()
    assert not launched and 'MOSS' in warnings[0] and 'Whisper' in warnings[0]
    monkeypatch.setattr(QMessageBox, 'warning', lambda *_: QMessageBox.StandardButton.Yes)
    window.resume_transcription()
    assert launched[0]['key'] == 'turbo'
    window.close()


def test_legacy_layout_starts_compact_and_preserves_other_settings(tmp_path, monkeypatch):
    path = tmp_path / 'preferences.json'
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: path))
    path.write_text('{"layout_density":"standard","transcript_font_px":21}', encoding='utf-8')
    prefs = Preferences.load()
    assert (prefs.layout_density, prefs.transcript_font_px) == ('compact', 21)
    prefs.layout_density = 'spacious'
    prefs.save()
    assert Preferences.load().layout_density == 'spacious'


def test_compact_rows_and_background_completion(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    window = Workbench(workspace_root=tmp_path / 'work')
    window.show()
    pane = window.add_tab('작업')
    pane.doc = Transcript(str(Path('audio.wav')), [Segment(0, 1, '첫 줄', 'A'),
                                Segment(1, 2, ('긴 대화 ' * 40).strip(), 'B')])
    window.activate_tab(pane)
    pane.refresh_table()
    pane.resize_transcript_rows()
    assert window.density_selector.currentData() == 'compact'
    window.density_selector.setCurrentIndex(window.density_selector.findData('spacious'))
    assert Preferences.load().layout_density == 'spacious'
    before = pane.table.rowHeight(0)
    window.density_selector.setCurrentIndex(window.density_selector.findData('compact'))
    pane.zoom_transcript(-4)
    assert pane.table.rowHeight(0) < before
    assert pane.table.rowHeight(1) > pane.table.rowHeight(0)
    assert Preferences.load().layout_density == 'compact'
    pane.show_execution('asr', 'turbo', 'cuda')
    assert 'Whisper' in pane.execution_labels['asr'].text() and 'CUDA' in pane.execution_labels['asr'].text()
    window.show_page('home')
    pane.job_completed.emit('전사 완료')
    assert window.page == 'home' and window.completion_banner.isVisible()
    window.open_completed_job()
    assert window.active is pane and window.page == 'editor'
    window.close()


def test_window_close_keeps_the_job_and_tray_exit_waits_for_it(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtGui import QIcon, QPixmap
    from PySide6.QtWidgets import QSystemTrayIcon

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('yoho.workbench.sys', SimpleNamespace(platform='win32'))
    monkeypatch.setattr(QSystemTrayIcon, 'isSystemTrayAvailable', staticmethod(lambda: True))
    window = Workbench(workspace_root=tmp_path / 'work', preferences=Preferences())
    window.setWindowIcon(QIcon(QPixmap(16, 16)))
    actions = []
    running = [SimpleNamespace(cancel_work=lambda: actions.append('stopping'))]
    monkeypatch.setattr(window, 'running_tab', lambda: next(iter(running), None))
    monkeypatch.setattr(window, 'activate_tab', lambda _pane: None)
    window.show()
    assert not window.close()
    assert not window.isVisible() and not actions
    tray = window.notification_tray
    open_window, _, quit_app = tray.contextMenu().actions()
    open_window.trigger()
    assert window.isVisible()
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.No)
    quit_app.trigger()
    assert window.isVisible() and not actions
    monkeypatch.setattr(QMessageBox, 'question', lambda *_: QMessageBox.StandardButton.Yes)
    quit_app.trigger()
    assert actions == ['stopping'] and window.isVisible() and tray.isVisible()
    running.clear()
    window.job_changed()
    app.processEvents()
    assert not window.isVisible() and not tray.isVisible()


def test_full_speaker_progress_appears_separately_in_the_details(tmp_path):
    from types import SimpleNamespace
    from yoho.moss_presets import MOSS_FULL_SPEAKERS

    app = QApplication.instance() or QApplication([])
    window = Workbench(preferences=Preferences(), workspace_root=tmp_path, preview=True)
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.doc = Transcript('audio.wav')
    pane.job_panel.kind = 'convert'
    pane.worker = SimpleNamespace()
    pane.transcription_progress = {'signature': {'engine': MOSS_FULL_SPEAKERS}, 'duration': 60,
                                   'windows': [[0, 30], [30, 60]], 'completed': [0],
                                   'moss_window_progress': {'index': 1, 'percent': 25}}
    try:
        window.show()
        details = pane.transcript_state.details_panel
        pane.job_panel.speaker_progress('analyze', 63)
        pane.transcript_state.details_toggle.click()
        app.processEvents()
        assert details.windows.text() == '구간 2/2 · 현재 구간 25%'
        assert details.speaker_progress.text() == '전체 화자 분석 · 63%'
        pane.job_panel.speaker_progress('complete', 100)
        assert details.speaker_progress.text() == '전체 화자 분석 · 100% 완료'
    finally:
        pane.worker = None
        window.close()


def test_numeric_details_and_restored_transcript_follow_the_work_state(tmp_path, monkeypatch):
    from threading import Event
    from types import SimpleNamespace
    from PySide6.QtWidgets import QScrollArea
    from yoho.transcription_state import ActivityRing

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    window = Workbench(workspace_root=tmp_path / 'work')
    window.show()
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.doc = Transcript('audio.wav', [Segment(0, 12, '저장된 문장', 'A')],
                          processing_state='transcribing', resume_data={'signature': {'format': 2, 'engine': 'moss'}, 'until': 18})
    pane.workspace.path = tmp_path / 'job.yoho'
    app.processEvents()
    speaker_button = pane.names_btn.geometry()
    pane.job_panel.kind = 'convert'
    pane.worker = SimpleNamespace(cancel=Event())
    pane.update_transcript_view()
    app.processEvents()
    assert pane.status.isHidden() and pane.names_btn.isVisible()
    assert pane.names_btn.width() == speaker_button.width()
    assert pane.names_btn.geometry().right() == speaker_button.right()
    assert pane.table.isHidden() and pane.transcript_state.heading.text() == '녹음 준비 중'
    assert not pane.transcript_state.picture.pixmap().isNull()
    state = pane.transcript_state
    assert state.ring.isVisible() and len(state.findChildren(ActivityRing)) == 1
    assert not state.show_transcript.isEnabled()
    pane.report_worker_status('대사와 화자를 함께 처리 중…')
    pane.show_execution('asr', 'moss', 'cuda')
    assert state.details_panel.model_device.text() == 'MOSS · NVIDIA CUDA'
    snapshot = Transcript('audio.wav', [Segment(0, 55, '저장 중인 초안', 'A')],
                          resume_data={'windows': [[i * 10, (i + 1) * 10] for i in range(8)],
                                       'completed': [0, 1], 'until': 55, 'duration': 80})
    pane.receive_transcription_snapshot(snapshot)
    assert len(state.findChildren(ActivityRing)) == 1 and not state.details_panel.findChildren(ActivityRing)
    assert state.details_panel.isHidden() and state.heading.text() == '전사 중'
    state.details_toggle.click()
    assert state.details_panel.isVisible() and state.details_panel.coverage.isVisible()
    assert pane.table.isHidden() and pane.doc.segments[0].text == '저장된 문장'
    assert state.details_panel.windows.text() == '전체 8구간 중 2구간 완료 · 3번 구간 처리 중'
    assert state.details_panel.stage.text() == '대사와 화자를 함께 처리 중…'
    assert state.show_transcript.isEnabled()
    window.preferences.layout_density = 'compact'
    window.apply_layout_density()
    window.resize(760, 500)
    app.processEvents()
    scroll = state.findChild(QScrollArea, 'transcriptionBody')
    assert not state.heading.wordWrap()
    assert state.heading.fontMetrics().horizontalAdvance(state.heading.text()) <= state.heading.width()
    assert scroll.horizontalScrollBar().maximum() == 0
    action_edge = state.show_transcript.mapTo(state, state.show_transcript.rect().bottomRight())
    assert action_edge.y() < state.height()
    pane.worker = None
    pane.doc.processing_state = 'cancelled'
    pane.doc.resume_data.update(snapshot.resume_data)
    pane.update_transcript_view()
    assert pane.table.isVisible() and pane.resume_strip.isVisible() and state.isHidden()
    assert pane.resume_strip.detail.text().startswith('00:00:20까지 저장됨')
    pane.worker = SimpleNamespace(cancel=Event())
    pane.live_view_opened = pane.live_transcript = True
    pane.receive_transcription_snapshot(snapshot)
    assert pane.table.isVisible() and pane.resume_strip.heading.text() == '전사 중'
    assert pane.resume_strip.details_panel.isVisible()
    assert pane.resume_strip.details_panel.windows.text() == '전체 8구간 중 2구간 완료 · 3번 구간 처리 중'
    snapshot.resume_data['completed'] = [0, 1, 2]
    pane.receive_transcription_snapshot(snapshot)
    assert pane.resume_strip.details_panel.windows.text() == '전체 8구간 중 3구간 완료 · 4번 구간 처리 중'
    assert pane.doc.segments[0].text == '저장된 문장'
    pane.worker = None
    pane.workspace.path = None
    window.close()


@pytest.mark.parametrize('preset', ['moss', 'moss-mlx', 'turbo', 'turbo-er'])
def test_live_transcript_opens_by_choice_and_excludes_private_drafts(tmp_path, monkeypatch, preset):
    from dataclasses import replace
    from threading import Event
    from types import SimpleNamespace

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    window = Workbench(workspace_root=tmp_path / 'work')
    window.show()
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.doc = Transcript('audio.wav', processing_state='transcribing')
    def launch_worker(pane, _action, _result):
        pane.worker = SimpleNamespace(cancel=Event())
        pane.job_panel.kind = 'convert'
        pane.update_transcript_view()

    monkeypatch.setattr(MainWindow, 'launch', launch_worker)
    pane._next_transcription_config = {'key': preset, 'resume': None}
    pane.launch(None, pane.transcribed)
    data = {'signature': {'engine': preset, 'format': 2}, 'duration': 30, 'until': 10}
    if preset.startswith('moss'):
        data.update(windows=[[0, 10], [10, 20], [20, 30]], completed=[0])
    if preset == 'turbo-er':
        data['parallel_progress'] = {'phase': 'extracting', 'done': 0, 'total': 1}
        pane.show_execution('asr', 'turbo', 'cuda')
        pane.show_execution('speakers', 'ERes2Net', 'cpu')
    first = Segment(1, 8, '저장된 첫 대사', 'A')
    snapshot = Transcript('audio.wav', [first], processing_state='transcribing', resume_data=data)
    pane.receive_transcription_snapshot(snapshot)
    assert pane.table.isHidden() and pane.table.rowCount() == 0
    assert pane.transcript_state.show_transcript.isEnabled()
    if preset == 'turbo-er':
        pane.transcript_state.details_toggle.click()
        details = pane.transcript_state.details_panel
        assert details.speaker_device.text() == 'ERes2Net · CPU'
        assert details.speaker_progress.text().endswith('1줄 중 1번째')
        assert pane.transcript_state.heading.text() == '녹음 준비 중'
    staged = Segment(11, 15, '아직 확정되지 않은 대사', 'B')
    pane.receive_transcription_snapshot(replace(snapshot, segments=[first, staged], resume_data={
        **data, 'draft_ids': [staged.id], 'until': 15}))
    pane.transcript_state.show_transcript.click()
    assert pane.table.isVisible() and pane.table.rowCount() == 1
    assert pane.table.item(0, 3).text() == '저장된 첫 대사'
    pane.table.item(0, 3).setText('사용자 수정')
    pane.receive_transcription_snapshot(replace(snapshot, segments=[first, replace(staged, text='확정된 대사')],
        resume_data={**data, 'completed': [0, 1], 'until': 20}))
    pane.publish_live_snapshot()
    assert pane.table.rowCount() == 2
    assert [pane.table.item(index, 3).text() for index in range(2)] == ['사용자 수정', '확정된 대사']
    assert pane.doc.segments[0].versions['text']['ai'] == '저장된 첫 대사'
    pane.resume_strip.show_progress.click()
    assert pane.transcript_state.isVisible() and pane.table.isHidden()
    pane.transcript_state.show_transcript.click()
    assert pane.table.isVisible() and pane.table.rowCount() == 2
    pane.worker = None
    pane.dirty = False
    window.close()


def test_empty_first_window_cannot_open_a_blank_transcript(tmp_path):
    from types import SimpleNamespace

    app = QApplication.instance() or QApplication([])
    window = Workbench(workspace_root=tmp_path / 'work', preferences=Preferences())
    window.show()
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.doc = Transcript('audio.wav', processing_state='transcribing')
    pane.worker = SimpleNamespace()
    pane.job_panel.kind = 'convert'
    data = {'windows': [[0, 10], [10, 20]], 'completed': [0], 'empty_windows': [0], 'duration': 20}
    try:
        pane.receive_transcription_snapshot(Transcript('audio.wav', processing_state='transcribing', resume_data=data))
        assert not pane.transcript_state.show_transcript.isEnabled()
        assert pane.transcript_state.details_panel.isHidden()
        pane.transcript_state.details_toggle.click()
        assert '대사를 읽지 못한 구간 1개' in pane.transcript_state.details_panel.notes.text()
        pane.show_completed_transcript()
        assert pane.table.isHidden()
        row = Segment(12, 15, '저장된 대사', 'A')
        pane.receive_transcription_snapshot(Transcript('audio.wav', [row], processing_state='transcribing',
                                            resume_data={**data, 'completed': [0, 1]}))
        assert pane.transcript_state.show_transcript.isEnabled()
        pane.show_completed_transcript()
        assert pane.table.isVisible() and pane.table.item(0, 3).text() == '저장된 대사'
    finally:
        pane.worker = None
        pane.dirty = False
        window.close()


def test_reopening_a_legacy_empty_completion_offers_recovery(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = Workbench(workspace_root=tmp_path / 'work', preferences=Preferences())
    window.show()
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.workspace.path = tmp_path / 'job.yoho'
    pane.connected = True
    monkeypatch.setattr(pane, 'can_process_audio', lambda: True)
    pane.doc = Transcript('audio.wav', resume_data={'signature': {'engine': 'moss', 'format': 2},
        'windows': [[0, 20]], 'completed': [0], 'empty_windows': [0], 'complete': True})
    try:
        pane.update_transcript_view()
        app.processEvents()
        assert pane.retry_empty.isVisible() and pane.resume_strip.isVisible()
        assert pane.resume_strip.detail.text() == '실패한 구간부터 다시 처리합니다'
    finally:
        pane.workspace.path = None
        window.close()
