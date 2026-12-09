"""Fresh offline diarization of completed audio only, isolated from ASR."""
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
import os,threading
from .progress import completed_ranges


def merge_speaker(segment,label):
    from .revisions import revision,apply
    state=revision(segment,'speaker')
    if state.get('ai')!=label and state.get('ai') is not None:
        state['ai_history']=(state.get('ai_history',[])+[state['ai']])[-5:]
    state['ai']=label
    if not segment.speaker_edited:apply(segment,'speaker','ai')


def analyze(doc,count,progress,cancel, *, run_diarization=None):
    import numpy as np
    from .runtime import load_audio
    from .diarization import diarize,Turn,speaker_at
    from .engine import check_cancel
    ranges=completed_ranges(doc)
    if not ranges or not doc.segments:raise ValueError('먼저 음성을 변환해 주세요.')
    original=load_audio(Path(doc.audio_path));end=min(len(original),round(ranges[-1][1]*16000))
    samples=np.zeros(end,dtype=np.float32)
    for a,b in ranges:
        a=max(0,round(a*16000));b=min(end,round(b*16000));samples[a:b]=original[a:b]
    check_cancel(cancel)
    # Always a fresh full pass over this scope; no old turn/embedding cache is used.
    turns=(run_diarization or diarize)(samples,count,progress,cancel)
    # One-to-one label alignment protects established names and manual anchors.
    scores={}
    for turn in turns:
        for seg in doc.segments:
            if seg.speaker in ('', '미지정'):continue
            overlap=max(0,min(turn.end,seg.end)-max(turn.start,seg.start))
            if overlap:scores[turn.speaker,seg.speaker]=scores.get((turn.speaker,seg.speaker),0)+overlap*(4 if seg.speaker_edited else 1)
    mapping={};used=set()
    for (new,old),score in sorted(scores.items(),key=lambda x:x[1],reverse=True):
        if new not in mapping and old not in used:mapping[new]=old;used.add(old)
    from .diarization import speaker_label
    reserved=set(doc.speaker_names)|{s.speaker for s in doc.segments if s.speaker not in ('', '미지정')}
    for new in dict.fromkeys(t.speaker for t in turns):
        if new not in mapping:
            label=new;i=0
            while label in used or label in reserved:label=speaker_label(i);i+=1
            mapping[new]=label;used.add(label)
    turns=[Turn(t.start,t.end,mapping[t.speaker]) for t in turns]
    result=deepcopy(doc)
    # Retain MOSS's joint per-window turns instead of reducing every line to its
    # starting sound. Re-link joint labels against the new acoustic analysis.
    raw=result.resume_data.get('raw_speakers',{});windows=result.resume_data.get('windows',[])
    from .moss import link_group_speakers
    original_speakers={s.id:s.speaker for s in result.segments}
    eligible={s.id for s in result.segments if s.speaker and not s.revision_unmatched and any(s.start<b and s.end>a for a,b in ranges)}
    proposed={}
    for a,b in windows:
        group=[(s,raw[s.id]) for s in result.segments if s.id in eligible and s.id in raw and a<=s.start<b]
        if group:
            link_group_speakers(group,turns);proposed.update({s.id:s.speaker for s,_ in group})
    for seg in result.segments:
        if seg.id not in eligible:continue
        label=proposed.get(seg.id,speaker_at(seg.start,seg.end,turns))
        seg.speaker=original_speakers[seg.id]
        merge_speaker(seg,label)
    result.resume_data.update(turns=[asdict(t) for t in turns],turns_complete_audio=(len(ranges)==1 and ranges[0][0]==0 and end>=len(original)),
        turns_scope_end=end/16000,speaker_update_ranges=ranges,speaker_update_count=count)
    result.detected_speakers=len({s.speaker for s in result.segments if s.speaker not in ('', '미지정')})
    check_cancel(cancel);return result


def child(config,events,cancel,checkpoint, *, resident=False):
    from .engine import Cancelled
    from .domain import atomic_write
    from .workspace import encode_document
    import multiprocessing as mp
    parent=mp.parent_process()
    if parent and not resident:
        def watch():
            while not cancel.wait(1):
                if not parent.is_alive():os._exit(74)
        threading.Thread(target=watch,daemon=True).start()
    try:
        events.put(('status','완료된 음성 범위의 화자를 새로 분석하는 중…'))
        events.put(('speaker_progress', ('audio' if resident else 'prepare', -1)))
        from .speaker_process import speaker_provider
        events.put(('execution', ('speakers', 'pyannote + ERes2Net', speaker_provider() if resident else 'cpu')))
        def report(value):
            update = ('apply', -1) if value == 100 else ('analyze', value)
            events.put(('speaker_progress', update))
        if resident:
            from .speaker_process import SpeakerSession

            def diarize(samples, count, progress, cancel):
                with SpeakerSession(cancel, progress) as session:
                    return session.submit(samples, count).result()

            result=analyze(config['doc'],config['count'],report,cancel,run_diarization=diarize)
        else:
            result=analyze(config['doc'],config['count'],report,cancel)
        atomic_write(Path(checkpoint),encode_document(result));events.put(('result',None))
    except Cancelled:events.put(('cancelled',None))
    except Exception as exc:events.put(('error',f'화자 분석 실패: {type(exc).__name__}: {exc} · 기존 결과는 유지됩니다.'))
