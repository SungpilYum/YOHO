from types import SimpleNamespace as NS
from threading import Event
import pytest
from yoho.diarization import Turn, attribute_segment, speaker_label, validate_count, diarize
from yoho.engine import Cancelled


def test_split_at_word_speaker_change_preserves_every_word():
    segment = NS(start=0, end=5, text="Hello there. Good morning.", words=[
        NS(start=0, end=1, word=" Hello"), NS(start=1, end=2, word=" there."),
        NS(start=3, end=4, word=" Good"), NS(start=4, end=5, word=" morning.")])
    result = attribute_segment(segment, [Turn(0, 2, "A"), Turn(3, 5, "B")])
    assert [(s.start, s.end, s.text, s.speaker) for s in result] == [
        (0, 2, "Hello there.", "A"), (3, 5, "Good morning.", "B")]


def test_no_turn_does_not_invent_speaker():
    s = NS(start=0, end=1, text="hello", words=None)
    assert attribute_segment(s, [])[0].speaker == "미지정"
    assert attribute_segment(s, [Turn(10, 11, "A")])[0].speaker == "미지정"


def test_speaker_labels_beyond_z():
    assert [speaker_label(i) for i in (0, 1, 2, 25, 26, 49)] == ["A", "B", "C", "Z", "AA", "AX"]


@pytest.mark.parametrize("count", [0, -1, 51, 2.5, True, "2"])
def test_invalid_count(count):
    with pytest.raises(ValueError):
        validate_count(count)


def test_cancel_before_native_inference():
    cancel = Event()
    cancel.set()
    with pytest.raises(Cancelled):
        diarize([], cancel=cancel)
