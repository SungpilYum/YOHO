import csv
import json
from threading import Event

import numpy as np
import pytest
from yoho.domain import Segment, Transcript
from yoho import engine, expressions


def test_expression_roundtrip_and_legacy_projects(tmp_path):
    audio = tmp_path / "audio.wav"
    doc = Transcript(str(audio), [Segment(1, 4, "음, 모르겠어요.", "A",
        "(대답을 망설이는 듯 · 추정)", "auto", {"gap_before_seconds": 3})], expression_model="local")
    path = tmp_path / "session.yoho.json"
    doc.save(path)
    assert Transcript.load(path) == doc
    doc.export_txt(tmp_path / "session.txt", include_metadata=False)
    text = (tmp_path / "session.txt").read_text(encoding="utf-8-sig")
    assert text == "[00:00:01.000 – 00:00:04.000] A\n음, 모르겠어요.\n(대답을 망설이는 듯 · 추정)\n"
    doc.export_csv(tmp_path / "session.csv")
    with (tmp_path / "session.csv").open(encoding="utf-8-sig", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["expression"] == doc.segments[0].expression
    assert json.loads(row["expression_evidence"]) == {"gap_before_seconds": 3}
    data = json.loads(path.read_text(encoding="utf-8"))
    data["version"] = 1
    for key in ("expression", "expression_source", "expression_evidence"):
        data["segments"][0].pop(key)
    data.pop("expression_model")
    data.pop("expression_status")
    path.write_text(json.dumps(data), encoding="utf-8")
    assert Transcript.load(path).segments[0].expression == ""


def test_overlap_uses_union_and_ignores_same_speaker():
    a = Segment(0, 10, "main", "A")
    assert expressions.overlap_seconds(a, [a, Segment(1, 4, "", "B"),
        Segment(2, 5, "", "C"), Segment(6, 9, "", "A")]) == 4


def test_acoustic_pause_does_not_count_padding():
    tone = np.full(16000, .1, dtype=np.float32)
    quiet = np.zeros(16000, dtype=np.float32)
    assert expressions.acoustic_features(np.concatenate([quiet, tone, quiet]))["low_energy_pause_seconds"] == 0
    assert expressions.acoustic_features(np.concatenate([tone, quiet, tone]))["low_energy_pause_seconds"] == 1
    assert expressions.acoustic_features(quiet)["low_energy_pause_seconds"] == 0


@pytest.mark.parametrize("raw,expected", [
    ('{"codes":["hesitation"]}', "대답을 망설이는 듯"),
    ('```json\n{"codes":["event:Laughter"]}\n```', "웃으며 답하는 듯"),
    ('{"codes":[]}', ""), ('{"codes":123}', ""), ("not json", ""),
    ('{"codes":["hallucinated_laughter"]}', ""),
])
def test_generated_note_requires_structured_string(raw, expected):
    assert expressions.parse_suggestion(raw, {"hesitation": "대답을 망설이는 듯", "event:Laughter": "웃으며 답하는 듯"}) == expected


def test_cancel_and_user_edits_do_not_load_or_overwrite_models(monkeypatch):
    doc = Transcript("audio.wav", [Segment(0, 1, "text", "A", "사용자 메모", "edited")])
    monkeypatch.setattr(expressions, "ready", lambda: pytest.fail("Must not load models"))
    result = expressions.annotate(doc)
    assert result.segments[0].expression == "사용자 메모"
    assert result is not doc
    cancel = Event()
    cancel.set()
    with pytest.raises(engine.Cancelled):
        expressions.annotate(doc, cancel=cancel)


def test_expression_failure_keeps_transcript_and_cancel_propagates(monkeypatch):
    doc = Transcript("audio.wav", [Segment(0, 2, "원문", "A")])
    monkeypatch.setattr(engine, "transcribe", lambda *a, **k: doc)
    def fail(*args, **kwargs):
        raise ValueError("missing model")
    monkeypatch.setattr(expressions, "annotate", fail)
    result = engine.transcribe_session("audio.wav", expressions=True)
    assert result.segments[0].text == "원문" and result.expression_status.startswith("실패")
    monkeypatch.setattr(expressions, "annotate", lambda *a, **k: pytest.fail("disabled"))
    assert engine.transcribe_session("audio.wav", expressions=False) is doc
    def cancel(*args, **kwargs):
        raise engine.Cancelled()
    monkeypatch.setattr(expressions, "annotate", cancel)
    with pytest.raises(engine.Cancelled):
        engine.transcribe_session("audio.wav", expressions=True)


def test_expression_cell_edit_preserves_content_and_survives_refresh(tmp_path):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from yoho.app import MainWindow
    from yoho.preferences import Preferences
    app = QApplication.instance() or QApplication([])
    w = MainWindow(preferences=Preferences())
    w.doc = Transcript(str(tmp_path / "audio.wav"), [Segment(0, 2, "원문", "A", "(웃음 · 추정)", "auto")])
    w.set_doc()
    assert w.table.columnCount() == 5
    assert w.table.item(0, 4).flags() & Qt.ItemFlag.ItemIsEditable
    w.table.item(0, 4).setText("(대답을 망설이며)")
    assert w.doc.segments[0].expression_source == "edited" and w.dirty
    w.apply_speaker_names({"A": "상담자"})
    assert w.table.item(0, 4).text() == "(대답을 망설이며)"
    assert w.doc.segments[0].text == "원문"
    w.table.item(0, 4).setText("")
    assert w.doc.segments[0].expression_source == "edited"
    w.dirty = False
    w.close()
