from threading import Event
import json

import numpy as np

from yoho.domain import Segment, Transcript
from yoho.range_review import apply_candidates, retranscribe
from yoho.review_warnings import ENGLISH, RETRY, SPEAKER, acknowledge, visible_warning
from yoho.revisions import edit, merge
from yoho.workspace import encode_document, decode_document


def test_range_retranscription_adds_context_without_shifting_the_recording_times(monkeypatch):
    monkeypatch.setattr('yoho.runtime.load_audio', lambda _: np.zeros(100*16000))

    def fake_decode(chunk, prompt, _limit, _draft):
        assert len(chunk) == 11*16000 and '한글' in prompt
        return '[1][S01]앞부분 맥락[3][4][S06]한국어 대화[7][8][S02]뒷부분 맥락[10]'

    monkeypatch.setattr('yoho.moss_job.prepare_decoder', lambda *_: (fake_decode, 'cuda', 2, 'MOSS'))
    result = retranscribe({'audio': 'sample.wav', 'key': 'moss', 'range_review': (20, 23)}, Event(), lambda _: None)
    assert [(row.start, row.end) for row in result.segments] == [(17, 19), (20, 23), (24, 26)]
    rows = [Segment(17, 19, '앞 줄', 'A'), Segment(20, 23, 'Old AI result', 'B', '(한숨)'),
            Segment(24, 26, '뒤 줄', 'A')]
    chosen = rows[1]
    edit(chosen, 'text', '사용자 수정')
    doc = Transcript('sample.wav', rows)
    assert apply_candidates(doc, {chosen.id}, result.segments) == (1, 1)
    assert chosen.text == '사용자 수정' and chosen.versions['text']['ai'] == '한국어 대화'
    assert chosen.speaker == 'B' and chosen.expression == '(한숨)'
    assert rows[0].text == '앞 줄' and rows[2].text == '뒤 줄'


def test_range_review_keeps_ambiguous_rows_and_only_reopens_changed_warnings():
    first = Segment(0, 3, 'I am speaking English.', '미지정')
    second = Segment(3, 6, '보존되는 다음 줄', 'B')
    first.review_warnings.update(speaker=SPEAKER, text=ENGLISH)
    acknowledge(first)
    unchanged = Segment(0, 3, first.text, first.speaker, review_warnings=dict(first.review_warnings))
    merge(unchanged, first)
    assert not visible_warning(unchanged, 2) and not visible_warning(unchanged, 3)
    doc = Transcript('audio.wav', [unchanged, second])
    assert apply_candidates(doc, {unchanged.id}, [Segment(0, 6, '모호하게 합쳐진 발화')]) == (0, 1)
    assert unchanged.text == first.text and second.text == '보존되는 다음 줄'
    assert visible_warning(unchanged, 3) == RETRY and not visible_warning(unchanged, 2)


def test_warning_storage_keeps_segment_schema_compatible():
    row = Segment(0, 3, 'I am speaking English.', '미지정', review_warnings={'text': ENGLISH})
    acknowledge(row)
    doc = Transcript('audio.wav', [row])
    encoded = encode_document(doc)
    legacy = json.loads(encoded)
    assert 'review_warnings' not in legacy['segments'][0] and 'reviewed' not in legacy['segments'][0]
    assert decode_document(encoded) == doc
