from copy import deepcopy
from threading import Event
from queue import Queue
import numpy as np
from yoho.domain import Transcript,Segment
from yoho.diarization import Turn
from yoho.revisions import edit
from yoho.speaker_update import analyze,child


def test_fresh_analysis_masks_holes_ignores_unfinished_tail_and_keeps_edits(monkeypatch):
    source=np.ones(40*16000,dtype=np.float32);seen=[]
    monkeypatch.setattr('yoho.runtime.load_audio',lambda _:source)
    def diarize(samples,count,progress,cancel):
        seen.append(samples.copy());assert count==2
        return [Turn(0,10,'A'),Turn(20,30,'B')]
    monkeypatch.setattr('yoho.diarization.diarize',diarize)
    first=Segment(0,9,'원문','A');edit(first,'text','사용자 교정');edit(first,'expression','(침묵)');edit(first,'speaker','A')
    tail=Segment(31,38,'보존할 이전 수정','B',revision_unmatched=True)
    doc=Transcript('a.wav',[first,Segment(21,29,'다음','B'),tail],speaker_names={'A':'상담자','B':'내담자'},
        resume_data={'duration':40,'windows':[[0,10],[10,20],[20,30],[30,40]],'completed':[0,2],
            'turns':[{'start':0,'end':40,'speaker':'잘못된 이전 화자'}]})
    original=deepcopy(doc)
    result=analyze(doc,2,lambda _:None,Event())
    assert len(seen[0])==30*16000 and not seen[0][10*16000:20*16000].any()
    assert seen[0][:10*16000].all() and seen[0][20*16000:].all()
    assert doc==original and result.segments[0].text=='사용자 교정' and result.segments[0].expression=='(침묵)'
    assert result.segments[0].speaker=='A' and result.segments[0].speaker_edited
    assert result.segments[-1].speaker=='B' and result.speaker_names==doc.speaker_names
    assert result.resume_data['turns_scope_end']==30 and not result.resume_data['turns_complete_audio']
    analyze(doc,2,lambda _:None,Event());assert len(seen)==2 # Recompute, never reuse the old result.


def test_moss_window_labels_and_existing_names_survive_reanalysis(monkeypatch):
    monkeypatch.setattr('yoho.runtime.load_audio',lambda _:np.ones(20*16000,dtype=np.float32))
    monkeypatch.setattr('yoho.diarization.diarize',lambda *args:[Turn(0,10,'B'),Turn(10,20,'A')])
    a=Segment(0,9,'첫 화자','A');b=Segment(10,19,'두 번째 화자','B')
    doc=Transcript('a.wav',[a,b],speaker_names={'A':'상담자','B':'내담자'},resume_data={
        'windows':[[0,10],[10,20]],'completed':[0,1],'duration':20,'raw_speakers':{a.id:'S0',b.id:'S0'}})
    result=analyze(doc,None,lambda _:None,Event())
    assert [s.speaker for s in result.segments]==['A','B']
    assert result.speaker_names==doc.speaker_names and result.resume_data['turns_complete_audio']


def test_cancelled_manual_analysis_never_activates_a_partial_result(tmp_path,monkeypatch):
    from yoho.engine import Cancelled
    monkeypatch.setattr('yoho.speaker_update.analyze',lambda *args:(_ for _ in ()).throw(Cancelled()))
    events=Queue();target=tmp_path/'result.json'
    child({'doc':Transcript('a'),'count':2},events,Event(),str(target))
    assert not target.exists()
    assert events.get()[0] == 'status'
    assert events.get() == ('speaker_progress', ('prepare', -1))
    assert events.get() == ('execution', ('speakers', 'pyannote + ERes2Net', 'cpu'))
    assert events.get() == ('cancelled', None)
    assert events.empty()
