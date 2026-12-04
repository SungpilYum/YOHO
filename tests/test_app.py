import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
from PySide6.QtWidgets import QApplication
from yoho.app import MainWindow
from yoho.domain import Segment, Transcript
from types import SimpleNamespace
from threading import Event
from yoho.preferences import Preferences


def test_edit_and_segment_seek(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(preferences=Preferences())
    assert window.speaker_mode.currentData() == "hint"
    assert window.speaker_count.isEnabled()
    assert window.speaker_count.value() == 2
    window.speaker_mode.setCurrentIndex(1)
    assert window.speaker_count.isEnabled()
    window.speaker_count.setValue(3)
    assert window.speaker_count.value() == 3
    window.speaker_mode.setCurrentIndex(0)
    assert not window.speaker_count.isEnabled()
    window.doc = Transcript(str(tmp_path / "audio.wav"), [Segment(1, 2, "원문", "A"), Segment(3,4,"두 번째", "A")])
    window.set_doc()
    window.table.item(0, 3).setText("수정된 축어록")
    window.apply_speaker_names({"A": "상담자"})
    assert window.doc.segments[0].text == "수정된 축어록"
    assert window.doc.segments[0].speaker == "A"
    assert window.doc.speaker_name("A") == "상담자"
    assert window.table.item(1, 2).text() == "A · 상담자"
    assert window.dirty
    window.play_segment(0)
    assert window.segment_end == 2000
    window.on_position(2000)
    assert window.segment_end is None
    window.dirty = False
    window.close()


def test_transcription_receives_auto_hint_or_limit(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(preferences=Preferences())
    window.doc = Transcript(str(tmp_path / "audio.wav"))
    received = []
    monkeypatch.setattr("yoho.app.engine.transcribe_session",
                        lambda *args, **kwargs: received.append((kwargs["num_speakers"], kwargs["speaker_policy"])))
    worker = SimpleNamespace(status=SimpleNamespace(emit=lambda _: None),
        progress=SimpleNamespace(emit=lambda _: None), speaker_progress=SimpleNamespace(emit=lambda *_: None),
        execution=SimpleNamespace(emit=lambda *_: None),
        cancel=Event())
    monkeypatch.setattr(window, "launch", lambda action, handler: action(worker))
    window.speaker_mode.setCurrentIndex(0)
    window.start_transcription()
    window.speaker_mode.setCurrentIndex(1)
    window.speaker_count.setValue(3)
    window.start_transcription()
    window.preferences.limit_speakers = True
    window.set_speaker_auto(False)
    window.start_transcription()
    assert received == [(None, 'auto'), (3, 'hint'), (3, 'fixed')]
    window.close()


def test_visible_fillers_can_be_edited_saved_and_exported(tmp_path):
    app = QApplication.instance() or QApplication([])
    window = MainWindow(preferences=Preferences(filler_parentheses=True))
    window.doc = Transcript(str(tmp_path / "audio.wav"), [
        Segment(0, 5, "음, 계속 말할게요.", "A"), Segment(1, 2, "(음음)", "B")])
    window.set_doc()
    assert window.table.item(0, 3).text() == "(음), 계속 말할게요."
    assert window.table.item(1, 3).text() == "(음음)"
    assert not window.dirty  # Display formatting never rewrites the project.
    window.table.item(0, 3).setText("(한숨) 계속 말할게요.")
    window.table.item(1, 3).setText("네.")
    window.apply_speaker_names({"A": "상담자"})
    assert window.table.item(0, 3).text() == "(한숨) 계속 말할게요."
    assert window.table.item(1, 3).text() == "네."
    project = tmp_path / "session.yoho.json"
    window.doc.save(project)
    window.doc = Transcript.load(project)
    window.set_doc()
    assert not window.dirty
    assert window.table.item(0, 3).text() == "(한숨) 계속 말할게요."
    path = tmp_path / "session.txt"
    window.doc.export_txt(path, include_metadata=False)
    assert path.read_text(encoding="utf-8-sig") == (
        "[00:00:00.000 – 00:00:05.000] 상담자\n(한숨) 계속 말할게요.\n\n"
        "[00:00:01.000 – 00:00:02.000] B\n네.\n")
    window.close()
