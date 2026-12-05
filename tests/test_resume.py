from copy import deepcopy
from yoho.domain import Transcript,Segment,atomic_write
from yoho.workspace import fingerprint,encode_document
from yoho.resume import prepare,recover_progress
from yoho.revisions import edit
import pytest


def test_structural_edit_wins_over_an_older_complete_checkpoint(tmp_path):
    audio = tmp_path / 'audio.wav'
    audio.write_bytes(b'audio')
    identity = fingerprint(audio)
    data = {'signature': {'audio_sha256': identity.digest}, 'windows': [[0, 2]], 'completed': [0], 'complete': True}
    kept = Segment(0, 1, '보관할 대화')
    deleted = Segment(1, 2, '삭제한 대화')
    modified = Transcript(str(audio), [kept], resume_data={**data, 'row_revision': 1})
    stale = Transcript(str(audio), [kept, deleted], resume_data=data)
    file = tmp_path / 'job.yoho'
    file.with_suffix('.yoho.progress.json').write_text(encode_document(stale), encoding='utf-8')
    assert recover_progress(modified, file, identity) is modified


def test_resume_signature_and_ai_inputs_preserve_saved_user():
    s=Segment(0,1,'AI','A');edit(s,'text','수정')
    doc=Transcript('a',[s],resume_data={'signature':{'engine':'moss'},'completed':[0],'until':20})
    resumed=prepare(Transcript('a'),{'engine':'moss'},doc)
    assert resumed.segments[0].text=='AI' and doc.segments[0].text=='수정'
    assert resumed.resume_data['completed']==[0]
    with pytest.raises(ValueError):prepare(Transcript('a'),{'engine':'turbo'},doc)


def test_disk_first_progress_recovers_unseen_window_without_losing_corrections(tmp_path):
    audio=tmp_path/'a.wav';audio.write_bytes(b'audio');identity=fingerprint(audio)
    s=Segment(0,1,'AI','A')
    saved=Transcript(str(audio),[deepcopy(s)],resume_data={'signature':{'audio_sha256':identity.digest},'until':10})
    edit(saved.segments[0],'text','사용자 수정')
    latest=deepcopy(saved);latest.segments[0]=s
    latest.segments.append(Segment(10,20,'강제 종료 직전 완성','B'))
    latest.resume_data['until']=20
    path=tmp_path/'job.yoho'
    atomic_write(tmp_path/'job.yoho.progress.json',encode_document(latest))
    result=recover_progress(saved,path,identity)
    assert result.segments[0].text=='사용자 수정' and result.segments[1].text=='강제 종료 직전 완성'
    assert result.resume_data['until']==20
    latest.resume_data['signature']['audio_sha256']='wrong'
    atomic_write(tmp_path/'job.yoho.progress.json',encode_document(latest))
    with pytest.raises(ValueError):recover_progress(saved,path,identity)


def test_replanned_recovery_beats_legacy_false_completion(tmp_path):
    from yoho.progress import amounts
    from yoho.resume import can_continue

    audio = tmp_path / 'a.wav'
    audio.write_bytes(b'audio')
    identity = fingerprint(audio)
    signature = {'format': 2, 'engine': 'moss', 'audio_sha256': identity.digest}
    old = Transcript(str(audio), resume_data={'signature': signature, 'duration': 60,
        'windows': [[0, 30], [30, 60]], 'completed': [0, 1],
        'empty_windows': [0], 'until': 60, 'complete': True})
    row = Segment(34, 45, '저장된 대사', 'B')
    old.segments.append(row)
    replanned = deepcopy(old)
    replanned.resume_data = {'signature': signature, 'duration': 60, 'until': 60,
        'windows': [[0, 15], [15, 30], [30, 60]], 'completed': [2],
        'format_windows': [0, 1], 'window_revision': 1}
    path = tmp_path / 'job.yoho'
    atomic_write(tmp_path / 'job.yoho.progress.json', encode_document(replanned))

    assert can_continue(old.resume_data) and amounts(old) == (60, 30, 60, 30)
    restored = recover_progress(old, path, identity)
    assert restored.resume_data == replanned.resume_data
    assert restored.segments[0].id == row.id


def test_whisper_resume_crops_audio_and_offsets_word_times(tmp_path,monkeypatch):
    import numpy as np
    from types import SimpleNamespace
    from yoho import engine,runtime,diarization
    from yoho.resume import signature
    audio=tmp_path/'a.wav';audio.write_bytes(b'audio')
    settings=signature(audio,'turbo','ko',None,'',memory_policy='stable')
    prefix=Segment(0,9,'이전 결과','A')
    saved=Transcript(str(audio),[prefix],resume_data={'signature':settings,'until':10})
    monkeypatch.setattr(engine,'ready',lambda *_:True)
    monkeypatch.setattr(runtime,'load_audio',lambda _:np.zeros(320000,dtype=np.float32))
    monkeypatch.setattr(diarization,'diarize',lambda *a,**kw:pytest.fail('Whisper must only transcribe'))
    seen=[]
    part=SimpleNamespace(start=0,end=2,text='다음',words=[SimpleNamespace(start=.2,end=1.7,word='다음')])
    model=SimpleNamespace(transcribe=lambda samples,**kwargs:(seen.append(len(samples)) or iter([part]),SimpleNamespace(language='ko',duration=10)))
    monkeypatch.setattr(runtime,'cached_model',lambda *a:model)
    result=engine.transcribe(audio,key='turbo',language='ko',num_speakers=2,resume=saved)
    assert seen==[160000] and result.segments[0].id==prefix.id
    assert (result.segments[1].start, result.segments[1].end, result.segments[1].speaker) == (10, 12, '미지정')
    assert result.resume_data['until']==12 and result.resume_data['complete']
