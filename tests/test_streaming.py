from copy import deepcopy
from threading import Event
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QAbstractItemView, QPlainTextEdit
from yoho.app import MainWindow
from yoho.domain import Segment, Transcript
from yoho.preferences import Preferences
from yoho import runtime
from yoho.expressions import parse_batch


def test_streaming_updates_preserve_edits_and_order(tmp_path):
    app = QApplication.instance() or QApplication([])
    w = MainWindow(preferences=Preferences())
    w.doc = Transcript(str(tmp_path / "audio.wav"), processing_state="transcribing")
    w.set_doc()
    first = Transcript(w.doc.audio_path, [Segment(0, 3, "음, 원문", "A")], processing_state="transcribing")
    w.apply_partial(first)
    assert w.table.item(0, 3).icon().isNull()
    assert w.table.item(0, 4).icon().isNull()
    w.table.item(0, 3).setText("수정한 내용")
    w.table.item(0, 4).setText("(사용자가 확인한 표현)")
    assert not w.table.item(0, 3).icon().isNull()
    assert not w.table.item(0, 4).icon().isNull()
    incoming = deepcopy(first)
    incoming.segments[0].expression = "(자동 결과 · 추정)"
    incoming.segments.append(Segment(3, 6, "다음 발화", "B"))
    incoming.processing_state = "expressions"
    w.apply_partial(incoming)
    assert w.table.isEnabled() and w.export_btn.isEnabled()
    assert [s.text for s in w.doc.segments] == ["수정한 내용", "다음 발화"]
    assert w.doc.segments[0].expression == "(사용자가 확인한 표현)"
    incoming.processing_state = "complete"
    w.transcribed(incoming)
    assert w.doc.segments[0].expression_source == "edited"
    assert w.doc.segments[0].text == "수정한 내용"
    # A manual correction is literal, even if it removes automatic parentheses.
    w.table.item(0, 3).setText("음, 직접 고친 표현")
    w.apply_partial(incoming)
    assert w.doc.segments[0].text == "음, 직접 고친 표현"
    path = tmp_path / "partial.yoho.json"
    w.doc.save(path)
    assert Transcript.load(path).segments[0].id == first.segments[0].id
    w.doc = Transcript.load(path)
    w.set_doc()
    assert w.doc.segments[0].text_edited
    assert not w.table.item(0, 3).icon().isNull()
    assert not w.table.item(0, 4).icon().isNull()
    assert w.table.item(0, 3).text() == "음, 직접 고친 표현"
    w.dirty = False
    w.close()


def test_active_editor_survives_append_and_late_ai_result(tmp_path):
    app = QApplication.instance() or QApplication([])
    w = MainWindow(preferences=Preferences())
    first = Transcript(str(tmp_path / "audio.wav"), [Segment(0, 1, "원문", "A")])
    w.doc = deepcopy(first)
    w.set_doc()
    w.show()
    w.table.editItem(w.table.item(0, 4))
    app.processEvents()
    editor = w.table.findChild(QPlainTextEdit)
    assert editor is not None
    editor.setText("작성 중인 메모")
    incoming = deepcopy(first)
    incoming.segments[0].expression = "(나중에 도착한 추정)"
    incoming.segments.append(Segment(1, 2, "새 행", "B"))
    w.apply_partial(incoming)
    assert editor.text() == "작성 중인 메모"
    assert w.table.rowCount() == 2
    from PySide6.QtTest import QTest
    QTest.keyClick(editor, Qt.Key.Key_Return)
    app.processEvents()
    w.apply_partial(incoming)
    assert w.doc.segments[0].expression == "작성 중인 메모"
    w.dirty = False
    w.close()


def test_background_worker_exposes_rows_before_completion_and_keeps_cancelled_prefix(tmp_path):
    app = QApplication.instance() or QApplication([])
    w = MainWindow(preferences=Preferences())
    w.doc = Transcript(str(tmp_path / "audio.wav"), processing_state="transcribing")
    w.set_doc()
    released = Event()
    def action(worker):
        doc = Transcript(w.doc.audio_path, [Segment(0, 2, "완성된 발화", "A")], processing_state="transcribing")
        worker.publish(doc)
        released.wait(3)
        from yoho.engine import check_cancel
        check_cancel(worker.cancel)
        return doc
    w.launch(action, w.transcribed)
    deadline = time.monotonic() + 3
    while not w.table.rowCount() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.005)
    assert w.worker and w.table.rowCount() == 1 and w.table.isEnabled()
    w.table.item(0, 3).setText("작업 중 교정")
    w.cancel_work()
    released.set()
    while w.worker and time.monotonic() < deadline + 3:
        app.processEvents()
        time.sleep(.005)
    assert w.worker is None and w.doc.processing_state == "cancelled"
    assert w.doc.segments[0].text == "작업 중 교정"
    w.dirty = False
    w.close()


def test_batch_parser_rejects_unknown_rows_and_codes():
    raw = '{"rows":[{"id":1,"codes":["pause","fake"]},{"id":99,"codes":["pause"]}]}'
    assert parse_batch(raw, {1: {"pause": "잠시 멈춤"}}) == {1: "잠시 멈춤"}
    assert parse_batch('{"rows":[{"id":1,"codes":[]}]}', {1: {"pause": "잠시 멈춤"}}) == {1: ""}
    assert parse_batch("bad json", {1: {}}) == {}


def test_model_reuse_loads_once_and_inputs_keep_integer_ids(monkeypatch):
    import torch
    # Use isolated cache dictionaries so this test never discards live model instances.
    monkeypatch.setattr(runtime, "_models", {})
    monkeypatch.setattr(runtime, "_loads", {})
    calls = []
    def factory():
        calls.append(1)
        return object()
    assert runtime.cached_model("test", factory) is runtime.cached_model("test", factory)
    assert calls == [1]
    batch = runtime.move_inputs({"input_ids": torch.tensor([[1, 2]]), "features": torch.ones(2)}, "cpu", torch.float32)
    assert batch["input_ids"].dtype == torch.int64
    monkeypatch.setenv("YOHO_DEVICE", "cpu")
    assert runtime.device_spec() == ("cpu", torch.float32)
