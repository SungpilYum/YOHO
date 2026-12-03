from PySide6.QtWidgets import QApplication
from yoho.app import MainWindow
from yoho.domain import Transcript
from yoho.preferences import Preferences
from yoho.progress import completed_ranges, amounts


def document():
    return Transcript('a.wav',[],resume_data={'duration':100,'windows':[[0,25],[25,50],[50,75],[75,100]],'completed':[0,2]})


def test_completed_ranges_preserve_holes_instead_of_using_last_timestamp():
    doc=document();doc.resume_data['until']=75
    assert completed_ranges(doc)==[[0,25],[50,75]]
    assert amounts(doc)==(100,50,100,50)


def test_known_silence_counts_as_coverage():
    doc=document();doc.resume_data.update(completed=[0],silent_windows=[1,3])
    assert amounts(doc)==(100,75,50,25)
    assert completed_ranges(doc)==[[0,25]]


def test_resume_shows_saved_transcription_and_independent_speaker_progress(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(Preferences(), workspace_root=tmp_path)
    window.doc = document()
    window.doc.processing_state = 'cancelled'
    window.set_doc()
    window.show()
    app.processEvents()
    panel = window.job_panel
    try:
        panel.start('convert')
        app.processEvents()
        assert window.progress_name.text() == '전사'
        assert window.speaker_name.text() == '화자 연결'
        assert window.progress.x() == window.speaker_meter.x()
        assert window.progress.width() == window.speaker_meter.width()
        assert window.progress.y() < window.speaker_meter.y()
        assert window.progress.value() == 50
        assert '00:00:50 / 00:01:40 · 50%' in window.progress_caption.text()
        assert window.speaker_caption.text() == '대기'
        assert window.speaker_meter.value() == 0
        panel.speaker_progress('prepare', -1)
        assert window.speaker_caption.text() == '모델 준비 중'
        panel.speaker_progress('analyze', 62)
        assert (window.progress.value(), window.speaker_meter.value()) == (50, 62)

        window.doc.resume_data['completed'] = [0, 1, 2, 3]
        panel.refresh()
        assert (window.progress.value(), window.speaker_meter.value()) == (100, 62)
        panel.speaker_progress('apply', -1)
        assert window.speaker_caption.text() == '결과 반영 중'
        assert window.timing_caption.text().startswith('이번 실행 경과 ')
        assert '예상' not in window.timing_caption.text()

        panel.finish()
        assert window.progress.value() == 100
        assert window.speaker_meter.value() == 0
        panel.start('convert')
        panel.speaker_progress('cached', -1)
        assert '저장된 분석 결과' in window.speaker_caption.text()
        window.doc.resume_data['complete'] = True
        window.doc.processing_state = 'complete'
        panel.finish()
        assert window.speaker_meter.value() == 100
        assert window.timing_caption.text() == '완료'
    finally:
        panel.finish()
        window.close()
