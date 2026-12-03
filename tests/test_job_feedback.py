from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from yoho.app import MainWindow
from yoho.domain import Segment, Transcript
from yoho.preferences import Preferences
from yoho.workbench import Workbench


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


def test_chunk_rings_and_restored_transcript_follow_the_work_state(tmp_path, monkeypatch):
    from threading import Event
    from types import SimpleNamespace

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    window = Workbench(workspace_root=tmp_path / 'work')
    window.show()
    pane = window.add_tab('작업')
    window.activate_tab(pane)
    pane.doc = Transcript('audio.wav', [Segment(0, 12, '저장된 문장', 'A')],
                          processing_state='transcribing', resume_data={'signature': {'format': 2}, 'until': 18})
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
    assert pane.table.isHidden() and pane.transcript_state.heading.text() == '전사 중'
    assert not pane.transcript_state.picture.pixmap().isNull()
    state = pane.transcript_state
    assert state.rings.isVisible() and state.rings.row.numbers == (None,)
    snapshot = Transcript('audio.wav', [Segment(0, 55, '저장 중인 초안', 'A')],
                          resume_data={'windows': [[i * 10, (i + 1) * 10] for i in range(6)],
                                       'completed': [0, 1], 'until': 55})
    pane.receive_transcription_snapshot(snapshot)
    assert state.rings.row.numbers == tuple(range(6))
    assert state.rings.row.completed == {0, 1} and state.rings.row.active == 2
    assert state.detail.text() == '2/6 구간 완료'
    assert pane.table.isHidden() and pane.doc.segments[0].text == '저장된 문장'
    pane.worker = None
    pane.doc.processing_state = 'cancelled'
    pane.doc.resume_data.update(snapshot.resume_data)
    pane.update_transcript_view()
    assert pane.table.isVisible() and pane.resume_strip.isVisible() and state.isHidden()
    assert pane.resume_strip.detail.text().startswith('00:00:20까지 저장됨')
    pane.worker = SimpleNamespace(cancel=Event())
    pane.resuming_transcription = True
    pane.resume_first_window = 2
    pane.receive_transcription_snapshot(snapshot)
    assert pane.table.isVisible() and pane.resume_strip.heading.text() == '이어서 전사 중'
    assert pane.resume_strip.rings.row.numbers == (2, 3, 4, 5)
    assert pane.resume_strip.detail.text() == '전체 2/6 구간 완료'
    snapshot.resume_data['completed'] = [0, 1, 2]
    pane.receive_transcription_snapshot(snapshot)
    assert pane.resume_strip.rings.row.completed == {0, 1, 2}
    assert pane.resume_strip.rings.row.active == 3
    assert pane.doc.segments[0].text == '저장된 문장'
    pane.worker = None
    pane.workspace.path = None
    window.close()
