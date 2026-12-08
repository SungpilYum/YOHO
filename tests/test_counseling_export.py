from copy import deepcopy
from yoho.domain import Transcript, Segment
import pytest


@pytest.mark.parametrize('note,expected', [
    (' 침묵 ', '(침묵)'), ('(침묵)', '(침묵)'), ('((침묵))', '(침묵)'),
    ('(웃음) 뒤 잠시 침묵', '((웃음) 뒤 잠시 침묵)'),
    ('(웃음) (침묵)', '((웃음) (침묵))'), (' ', ''), ('()', '')])
def test_nonverbal_plain_parentheses_in_both_text_exports(tmp_path, note, expected):
    doc = Transcript('a.wav', [Segment(0,1,'대화','A',note)])
    for method in (doc.export_txt, doc.export_counseling):
        path=tmp_path/'out.txt'
        method(path)
        text=path.read_text(encoding='utf-8-sig')
        assert '비언어:' not in text
        if expected:
            assert expected in text
        else:
            assert '()' not in text


def test_merged_numbering_annotations_overlap_and_source_preserved(tmp_path):
    doc = Transcript('audio.wav', [
        Segment(0, 8, '첫 문장.', 'A', '(침묵)'),
        Segment(8, 12, '계속 말해요.', 'A'),
        Segment(10, 11, '네.', 'B'),
        Segment(11, 20, '다시 말해요.', 'A'),
        Segment(21, 22, '알겠어요.', 'B')], speaker_names={'A': '김', 'B': '박'})
    before = deepcopy(doc)
    path = tmp_path/'상담.txt'
    doc.export_counseling(path, include_timestamps=True)
    text = path.read_text(encoding='utf-8-sig')
    assert '[00:00:00.000 – 00:00:12.000] 김1: 첫 문장. (침묵) 계속 말해요.' in text
    assert '[00:00:10.000 – 00:00:11.000] 박1: 네.' in text
    assert '김2: 다시 말해요.' in text and '박2: 알겠어요.' in text
    assert doc == before


def test_no_merge_independent_counts_to_199_and_duplicate_names(tmp_path):
    doc = Transcript('a.wav', [Segment(i, i+1, '말', 'A') for i in range(199)] +
                     [Segment(199, 200, '말', 'B')], speaker_names={'A':'김','B':'김'})
    path = tmp_path/'out.txt'
    doc.export_counseling(path, merge_consecutive=False)
    text = path.read_text(encoding='utf-8-sig')
    assert text.startswith('김1: 말\n\n김2: 말')
    assert '김199: 말\n\n김1: 말' in text
    doc.export_counseling(path, merge_consecutive=True, number_speakers=False)
    assert path.read_text(encoding='utf-8-sig').count('김:') == 2


def test_counseling_header_contains_only_client_and_session(tmp_path):
    doc = Transcript('audio.wav', [Segment(0, 1, '대화', 'A')])
    path = tmp_path / '상담.txt'
    doc.export_counseling(path, client='내담자 A', session=3)
    assert path.read_text(encoding='utf-8-sig') == '내담자: 내담자 A\n회기: 3회기\n\nA1: 대화\n'


def test_edited_text_and_filler_preference(tmp_path):
    doc = Transcript('a.wav', [Segment(0,1,'음','A'), Segment(1,2,'아','A',text_edited=True)])
    path=tmp_path/'out.txt'
    doc.export_counseling(path, filler_parentheses=True)
    assert path.read_text(encoding='utf-8-sig') == 'A1: (음) 아\n'
    doc.export_counseling(path, filler_parentheses=False)
    assert path.read_text(encoding='utf-8-sig') == 'A1: 음 아\n'

def test_export_duration_uses_full_recording_and_preserves_precise_audio(tmp_path):
    doc = Transcript('a.wav', [Segment(1.219, 1.843, '네.', 'A')], media_duration=3605.8)
    path = tmp_path / 'record.yoho.json'
    doc.save(path)
    reopened = Transcript.load(path)
    assert not reopened.resume_data
    assert (reopened.segments[0].start, reopened.segments[0].end) == (1.219, 1.843)
    assert reopened.counseling_text() == '전체 상담 시간: 1:00:05\n\nA1: 네.\n'
