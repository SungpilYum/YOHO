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
        'engine': 'turbo', 'language': 'ko', 'speakers': 2, 'hotwords': '',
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
