"""Local pinned-model check: stop after one durable window, then resume the rest."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from threading import Event
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('audio',type=Path);parser.add_argument('report',type=Path)
    parser.add_argument('--model-root',type=Path);args=parser.parse_args()
    from yoho import engine
    if args.model_root:engine.model_root=lambda:args.model_root
    cancel=Event();snapshots=[]
    def partial(doc):
        snapshots.append(deepcopy(doc));cancel.set()
    try:
        engine.transcribe_session(args.audio,key='moss',language='en',num_speakers=2,cancel=cancel,partial=partial)
    except engine.Cancelled:pass
    first=snapshots[0]
    first_ids={s.id for s in first.segments}
    resumed=[]
    result=engine.transcribe_session(args.audio,key='moss',language='en',num_speakers=2,
        resume=first,cancel=Event(),partial=lambda doc:resumed.append(deepcopy(doc)))
    assert first_ids.issubset({s.id for s in result.segments})
    assert len({s.id for s in result.segments})==len(result.segments)
    assert result.resume_data['complete'] and result.resume_data['until']>=first.resume_data['until']
    assert len(result.resume_data['completed'])>len(first.resume_data['completed'])
    assert all(snap.resume_data['until']>=first.resume_data['until'] for snap in resumed)
    args.report.write_text(json.dumps({'ok':True,'first_completed':first.resume_data['completed'],
        'final_completed':result.resume_data['completed'],'first_rows':len(first.segments),
        'final_rows':len(result.segments),'first_ids_preserved':True,'no_duplicate_ids':True,
        'speaker_labels':sorted({s.speaker for s in result.segments})},indent=2),encoding='utf-8')


if __name__=='__main__':main()
