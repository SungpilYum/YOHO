from pathlib import Path
import json
import pytest
from yoho.domain import Transcript, Segment, timestamp


def test_project_roundtrip_and_export(tmp_path):
    audio = tmp_path / "상담 녹음.wav"
    audio.touch()
    doc = Transcript(str(audio), [Segment(0.25, 3.5, "음, 요즘 좀 힘들어요.", "내담자"),
                                 Segment(4, 7, "어떤 점이 힘드신가요?", "상담자")], model="test")
    project = tmp_path / "session.yoho.json"
    doc.save(project)
    restored = Transcript.load(project)
    assert restored == doc
    assert json.loads(project.read_text(encoding="utf-8"))["audio_path"] == audio.name
    out = tmp_path / "축어록.txt"
    restored.export_txt(out)
    text = out.read_text(encoding="utf-8-sig")
    assert "[00:00:00.250 – 00:00:03.500] 내담자" in text
    assert "음, 요즘 좀 힘들어요." in text
    assert "(음)" not in text
    assert restored.segments[0].text == "음, 요즘 좀 힘들어요."


@pytest.mark.parametrize("start,end", [(-1, 1), (3, 1), (float("nan"), 1), (0, float("inf"))])
def test_invalid_times(start, end):
    with pytest.raises(ValueError):
        Segment(start, end, "text")


def test_timestamp_carry():
    assert timestamp(59.9996) == "00:01:00.000"


def test_unknown_project_version(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text('{"version": 99}')
    with pytest.raises(ValueError):
        Transcript.load(p)


def test_diarization_options_and_labels_survive_save_and_txt(tmp_path):
    doc = Transcript(str(tmp_path / "audio.wav"), [Segment(0, 1, "안녕하세요", "A"),
        Segment(1, 2, "반갑습니다", "B"), Segment(2, 3, "저도요", "C")],
        speaker_mode="fixed", requested_speakers=3, detected_speakers=3, diarization_model="test")
    path = tmp_path / "session.yoho.json"
    doc.save(path)
    assert Transcript.load(path) == doc
    doc.export_txt(tmp_path / "session.txt")
    text = (tmp_path / "session.txt").read_text(encoding="utf-8-sig")
    assert "3명 지정 · 감지 3명" in text
    for label in ("A", "B", "C"):
        assert f"] {label}\n" in text
