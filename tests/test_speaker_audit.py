from threading import Event

import numpy as np

from yoho.domain import Segment, Transcript
from yoho.revisions import edit
from yoho.speaker_audit import SpeakerAudit, representative_ranges
from yoho.speaker_embedding import DIMENSIONS, pack
from yoho.workspace import decode_document, encode_document


def fixture_rows(window, first='A', second='B'):
    start = window*20
    rows = [Segment(start, start+9, '첫 발화', first), Segment(start+10, start+19, '둘째 발화', second)]
    parts = [Segment(start, start+9, '첫 발화', 'S01'), Segment(start+10, start+19, '둘째 발화', 'S02')]
    return rows, parts


def record(audit, index, rows, parts, overlap=()):
    start = index*20
    audit.doc.segments.extend(rows)
    audit.record(index, start, start+20, parts, rows, {r.id:p.speaker for r,p in zip(rows,parts)}, set(overlap))


def sample_vectors():
    points = np.eye(2, DIMENSIONS, dtype=np.float32)
    return {name: [pack(p), pack(p)] for name,p in zip(('S01','S02'), points)}


def test_clip_selection_excludes_competing_voice():
    parts = [Segment(0, 20, '대화', 'S01'), Segment(8, 14, '겹침', 'S02')]
    assert np.allclose(representative_ranges(parts, 'S01', 0, 20), [(1.95, 5.95), (15.05, 19.05)])


def test_audit_reconnects_after_checkpoint_and_marks_strong_overlap_for_review(tmp_path):
    audio = np.zeros(100*16000, dtype=np.float32)
    doc = Transcript(str(tmp_path / 'audio.wav'))
    audit = SpeakerAudit(doc, audio, 'cuda', 2, Event())
    reference = sample_vectors()
    rows, parts = fixture_rows(0)
    record(audit, 0, rows, parts)
    audit._accept(audit.windows['0'], reference)
    rows, parts = fixture_rows(1, '미지정', '미지정')
    record(audit, 1, rows, parts)
    project = tmp_path / 'round-trip.yoho'
    doc.save(project)
    assert Transcript.load(project) == doc
    resumed = decode_document(encode_document(doc))
    audit = SpeakerAudit(resumed, audio, 'cuda', 2, Event())
    audit._accept(audit.windows['1'], reference)
    assert [row.speaker for row in resumed.segments[-2:]] == ['A','B']
    rows, parts = fixture_rows(2, 'B', 'A')
    record(audit, 2, rows, parts, {'S01'})
    audit._accept(audit.windows['2'], reference)
    audit.report()
    assert audit.state['report']['windows'][2]['status'] == 'review'
    assert [row.speaker for row in rows] == ['B','A']


def test_whole_recording_check_swaps_pair_without_overwriting_user():
    doc = Transcript('audio.wav')
    audit = SpeakerAudit(doc, np.zeros(30*16000), 'cpu', 2, Event())
    reference = sample_vectors()
    for index in (0, 1, 3):
        rows, parts = fixture_rows(index)
        record(audit, index, rows, parts)
        audit._accept(audit.windows[str(index)], reference)
    rows, parts = fixture_rows(2, 'B','A')
    record(audit, 2, rows, parts)
    audit._accept(audit.windows['2'], reference)
    edit(rows[0], 'speaker', '상담자')
    edit(rows[1], 'text', '사용자 수정')
    audit.report()
    result = audit.state['report']
    assert result['corrected'] == 1 and result['samples'] == 16 and len(result['points']) == 16
    assert rows[0].speaker == '상담자' and rows[0].versions['speaker']['ai'] == 'A'
    assert rows[1].speaker == 'B' and rows[1].text == '사용자 수정'


def test_speaker_bootstrap_retry_keeps_the_pending_window(monkeypatch):
    from yoho.speaker_embedding import SpeakerBootstrapError

    doc = Transcript('audio.wav')
    audit = SpeakerAudit(doc, np.zeros(20*16000), 'cuda', 2, Event())
    audit.available = True
    rows, parts = fixture_rows(0)
    record(audit, 0, rows, parts)
    processes = []

    class SimulatedWorker:
        def __init__(self, *_):
            processes.append(self)
        def submit(self, clips):
            assert clips
        def result(self, _timeout):
            if self is processes[0]:
                raise SpeakerBootstrapError('pipe')
            return sample_vectors()
        def close(self):
            pass

    monkeypatch.setattr('yoho.speaker_audit.EmbeddingWorker', SimulatedWorker)
    audit.finish(lambda _: None, lambda _: None)
    assert len(processes) == 2 and audit.windows['0']['status'] == 'done' and not audit.failed
