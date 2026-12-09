from yoho.domain import Segment, Transcript, insert_silence_rows


def test_interior_gaps_follow_playback_coverage_and_survive_editing(tmp_path):
    doc = Transcript('example.wav', [
        Segment(5, 10, '기다릴게요.', 'A'),
        Segment(7, 8, '네.', 'B'),
        Segment(12, 13, '다시 말해 볼게요.', 'A'),
        Segment(14.999, 15.5, '음.', 'A'),
        Segment(18, 20, '그랬군요.', 'A'),
    ], resume_data={'complete': True, 'signature': {'engine': 'moss-only'}})
    insert_silence_rows(doc)
    gaps = [r for r in doc.segments if not r.speaker]
    assert [(r.start, r.end, r.text) for r in gaps] == [
        (10, 12, '(침묵 2초)'), (15.5, 18, '(침묵 3초)')]
    assert '\n\n(침묵 3초)\n\nA3: 그랬군요.' in doc.counseling_text()
    path = tmp_path / 'project.json'
    doc.segments.remove(gaps[0])
    gaps[1].text = '(잠시 기다림)'
    doc.save(path)
    restored = Transcript.load(path)
    insert_silence_rows(restored)
    assert [(r.id, r.text) for r in restored.segments if not r.speaker] == [(gaps[1].id, '(잠시 기다림)')]
