"""Actual MOSS subprocess kill + resume with a GUI correction preserved; no packaging."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from copy import deepcopy
import argparse,json,sys,time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def target(config,events,cancel,checkpoint):
    from yoho import engine
    root=config.pop('validation_root');engine.model_root=lambda:Path(root)
    from yoho.transcription_process import child
    child(config,events,cancel,checkpoint)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('audio',type=Path);parser.add_argument('report',type=Path)
    parser.add_argument('--model-root',type=Path,required=True);args=parser.parse_args()
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from yoho.app import MainWindow
    from yoho.domain import Transcript
    from yoho.preferences import Preferences
    from yoho.workspace import fingerprint
    from yoho.resume import recover_progress
    from yoho.transcription_process import TranscriptionWorker
    app=QApplication([]);root=args.report.parent/('.process-check-'+args.report.stem)
    w=MainWindow(preferences=Preferences(),workspace_root=root)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
    w.doc=Transcript(str(args.audio.resolve()))
    w.workspace.audio=args.audio.resolve();w.workspace.identity=fingerprint(args.audio)
    w.workspace.create_work(w.doc);w.set_doc();w.show()
    path=Path(str(w.workspace.path)+'.progress.json')
    base=dict(audio=str(args.audio.resolve()),key='moss',language='en',num_speakers=2,hotwords='',expressions=False,
        validation_root=str(args.model_root))
    errors=[];seen=[];edited_id=None
    def execute(resume=None,kill=False):
        worker=TranscriptionWorker({**base,'resume':resume},path,w,target=target)
        def partial(doc):
            nonlocal edited_id
            w.apply_partial(doc);seen.append(len(doc.segments))
            if kill and edited_id is None and doc.segments:
                edited_id=doc.segments[0].id
                w.table.item(0,3).setText('사용자가 이미 고친 대화')
                assert w.workspace.flush()
                worker.process.terminate()
        worker.partial.connect(partial);worker.result.connect(w.apply_partial);worker.error.connect(errors.append)
        worker.start();deadline=time.monotonic()+240
        while worker.isRunning() and time.monotonic()<deadline:app.processEvents();time.sleep(.02)
        if worker.isRunning():worker.process.terminate();worker.wait(5000);raise TimeoutError('ASR timeout')
        worker.wait();app.processEvents()
    execute(kill=True)
    assert errors and edited_id and path.exists()
    saved=w.workspace.store.load(w.workspace.path)[0]
    w.doc=recover_progress(saved,w.workspace.path,w.workspace.identity)
    w.set_doc();before=w.doc.resume_data['completed'][:]
    errors.clear();execute(deepcopy(w.doc))
    assert not errors and w.doc.resume_data['complete']
    corrected=next(s for s in w.doc.segments if s.id==edited_id)
    assert corrected.text=='사용자가 이미 고친 대화' and corrected.versions['text']['ai']
    assert len({s.id for s in w.doc.segments})==len(w.doc.segments)
    assert w.workspace.flush()
    result={'ok':True,'forced_process_exit':True,'gui_survived':True,'user_edit_preserved':True,
        'ai_alternative_preserved':True,'before_windows':before,'after_windows':w.doc.resume_data['completed'],
        'sequential_rows':seen,'no_duplicate_ids':True}
    w.close();args.report.write_text(json.dumps(result,indent=2),encoding='utf-8')


if __name__=='__main__':
    from multiprocessing import freeze_support
    freeze_support();main()
