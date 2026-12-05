import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import csv
import json
from PySide6.QtCore import QMimeData, QUrl, QPoint, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import QApplication
from yoho.app import MainWindow, supported_file
from yoho.preferences import Preferences
from yoho.domain import Transcript, Segment
from yoho.dialogs import ExportDialog, SettingsDialog
from yoho.moss import parse_output, relabel, analysis_windows


def test_drop_loads_local_file_and_rejects_multi_remote_or_busy(tmp_path):
    app = QApplication.instance() or QApplication([])
    w = MainWindow(preferences=Preferences())
    audio = tmp_path / "상담 녹음.WAV"
    audio.write_bytes(b"RIFF")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(audio))])
    enter = QDragEnterEvent(QPoint(40,40), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.dragEnterEvent(enter)
    assert enter.isAccepted()
    drop = QDropEvent(QPointF(40,40), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    w.dropEvent(drop)
    assert drop.isAccepted() and w.doc.audio_path == str(audio)
    from PySide6.QtTest import QTest
    import time
    deadline=time.monotonic()+5
    while w.workspace.pending and time.monotonic()<deadline:
        app.processEvents();QTest.qWait(10)
    assert w.transcribe_btn.isEnabled()
    for urls in [[QUrl("https://example.com/test.wav")], [QUrl.fromLocalFile(str(audio))]*2]:
        mime.setUrls(urls)
        event = QDragEnterEvent(QPoint(40,40), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        w.dragEnterEvent(event)
        assert not event.isAccepted()
    assert not supported_file(tmp_path)
    assert not supported_file(tmp_path / "missing.wav")
    w.close()


def test_export_names_are_stable_and_all_formats_preserve_them(tmp_path):
    doc = Transcript(str(tmp_path / "audio.wav"), [Segment(.5,2,'처음, "말"',"A"),
        Segment(1,3,"맞장구", "B"), Segment(3,5,"계속", "A")])
    doc.rename_speaker("A", "상담자")
    doc.rename_speaker("A", "김상담")
    assert [s.speaker for s in doc.segments] == ["A","B","A"]
    path = tmp_path / "session.yoho.json"
    doc.save(path)
    loaded = Transcript.load(path)
    assert loaded.speaker_name("A") == "김상담"
    loaded.export_txt(tmp_path/"plain.txt", False, True, False)
    text=(tmp_path/"plain.txt").read_text(encoding="utf-8-sig")
    assert text.count("김상담") == 2 and "00:" not in text
    loaded.export_srt(tmp_path/"sub.srt")
    text=(tmp_path/"sub.srt").read_text(encoding="utf-8-sig")
    assert "00:00:00,500 --> 00:00:02,000" in text and "김상담:" in text
    loaded.export_csv(tmp_path/"table.csv")
    with (tmp_path/"table.csv").open(encoding="utf-8-sig",newline="") as stream:
        rows=list(csv.DictReader(stream))
    assert rows[0]["text"] == '처음, "말"' and rows[0]["speaker"] == "김상담"
    assert rows[0]["speaker_id"] == "A" and rows[2]["speaker"] == "김상담"


def test_export_options_and_settings_live_in_dialogs():
    app = QApplication.instance() or QApplication([])
    d=ExportDialog()
    assert [d.format.itemData(i) for i in range(d.format.count())] == ["counseling","yoho","txt","srt","csv","project"]
    d.format.setCurrentIndex(d.format.findData('counseling'))
    assert d.timestamps.isEnabled() and not d.speakers.isEnabled()
    assert d.merge_consecutive.isChecked() and d.number_speakers.isChecked()
    assert not d.merge_consecutive.isHidden() and not d.number_speakers.isHidden()
    d.format.setCurrentIndex(d.format.findData('project'))
    assert not d.timestamps.isEnabled() and not d.speakers.isEnabled()
    from yoho.preferences import default_engine
    settings=SettingsDialog(Preferences())
    assert settings.engine.currentData() == default_engine()
    assert settings.value() == Preferences()
    d.close();settings.close()


def test_moss_parser_preserves_overlap_and_rejects_invalid_spans():
    raw="[0.0][S03]긴 본문[6.0][1.1][S01]음음[1.7][9][S02]잘못된 시간[8]"
    segments=relabel(parse_output(raw,6))
    assert [(s.start,s.end,s.speaker,s.text) for s in segments] == [(0,6,"A","긴 본문"),(1.1,1.7,"B","음음")]


def test_long_audio_windows_are_contiguous_bounded_and_cover_the_end():
    windows=analysis_windows(144,[])
    assert windows[0][0] == 0 and windows[-1][1] == 144
    assert all(0 < b-a <= 30 for a,b in windows)
    assert all(windows[i][1] == windows[i+1][0] for i in range(len(windows)-1))


def test_preferences_corrupt_file_falls_back_and_roundtrips(tmp_path,monkeypatch):
    p=tmp_path/"preferences.json"
    monkeypatch.setattr(Preferences,"path",staticmethod(lambda:p))
    p.write_text("{bad")
    assert Preferences.load() == Preferences()
    pref=Preferences("turbo","en","domain term",.75, developer_mode=True)
    pref.save()
    assert Preferences.load() == pref
