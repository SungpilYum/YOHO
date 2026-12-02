import pytest

from yoho.domain import Segment, Transcript
from yoho.text_format import parenthesize_fillers


@pytest.mark.parametrize("raw,expected", [
    ("음, 요즘은 음음 좀 힘들어요. 아~ 그랬어요.", "(음), 요즘은 (음음) 좀 힘들어요. (아~) 그랬어요."),
    ("으음… 어, 흠. 아아～", "(으음)… (어), (흠). (아아～)"),
    ("음성, 음악, 마음, 아름다운 어머니", "음성, 음악, 마음, 아름다운 어머니"),
    ("네. 예, 응. 아니요.", "네. 예, 응. 아니요."),
    ("(음) (작게 음음) [음] （아~） {어}", "(음) (작게 음음) [음] （아~） {어}"),
    ("음\n(메모 (음)) 어", "(음)\n(메모 (음)) (어)"),
    ("음 (작성 중 음", "(음) (작성 중 음"),
    ("", ""),
])
def test_fillers_preserve_words_annotations_and_punctuation(raw, expected):
    assert parenthesize_fillers(raw) == expected
    assert parenthesize_fillers(expected) == expected


def test_txt_preserves_times_speakers_overlap_order_and_original(tmp_path):
    doc = Transcript("audio.wav", [Segment(0, 5, "음, 계속 말할게요.", "A"),
                                  Segment(1, 2, "음음", "B")])
    doc.rename_speaker("A", "상담자")
    path = tmp_path / "session.txt"
    doc.export_txt(path, include_metadata=False, filler_parentheses=True)
    assert path.read_text(encoding="utf-8-sig") == (
        "[00:00:00.000 – 00:00:05.000] 상담자\n(음), 계속 말할게요.\n\n"
        "[00:00:01.000 – 00:00:02.000] B\n(음음)\n")
    project = tmp_path / "session.yoho.json"
    doc.save(project)
    restored = Transcript.load(project)
    assert [(s.start, s.end, s.speaker, s.text) for s in restored.segments] == [
        (0, 5, "A", "음, 계속 말할게요."), (1, 2, "B", "음음")]
    doc.export_txt(path, False, False, False, filler_parentheses=True)
    assert path.read_text(encoding="utf-8-sig") == "(음), 계속 말할게요.\n\n(음음)\n"
