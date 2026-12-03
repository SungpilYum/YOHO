"""Actual MOSS subprocess kill + resume with a GUI correction preserved; no packaging."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from copy import deepcopy
import argparse,json,sys,time



def exercise(audio, report):
    from PySide6.QtCore import Qt,QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication
    from yoho.app import MainWindow
    from yoho.domain import Transcript
    from yoho.preferences import Preferences
    from yoho.workspace import fingerprint
    from yoho.resume import recover_progress
    from yoho.transcription_process import TranscriptionWorker
    app=QApplication([]);root=report.parent/('.process-check-'+report.stem)
    w=MainWindow(preferences=Preferences(),workspace_root=root)
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
    w.doc=Transcript(str(audio.resolve()))
    w.workspace.audio=audio.resolve();w.workspace.identity=fingerprint(audio)
    w.workspace.create_work(w.doc);w.set_doc();w.show()
    path=Path(str(w.workspace.path)+'.progress.json')
    key = os.environ.get('YOHO_RELEASE_SMOKE_ENGINE', 'moss')
    base=dict(audio=str(audio.resolve()),key=key,language='en',num_speakers=2,hotwords='',expressions=False,
              memory_policy='stable',window_limit=32)
    errors=[];seen=[];edited_id=None
    phases=[];resumed_progress=None
    def execute(resume=None,kill=False):
        nonlocal resumed_progress
        worker=TranscriptionWorker({**base,'resume':resume},path,w)
        w.job_panel.start('convert')
        if resume is not None:
            resumed_progress=w.progress.value()
        def speaker_progress(stage,value):
            w.job_panel.speaker_progress(stage,value)
            phases.append([stage,value,w.progress.value(),w.speaker_meter.value()])
        def partial(doc):
            nonlocal edited_id
            w.apply_partial(doc);seen.append(len(doc.segments))
            if kill and edited_id is None and doc.segments and doc.resume_data.get('completed'):
                edited_id=doc.segments[0].id
                w.table.item(0,3).setText('사용자가 이미 고친 대화')
                assert w.workspace.flush()
                worker.process.terminate()
        worker.partial.connect(partial);worker.result.connect(w.apply_partial);worker.error.connect(errors.append)
        worker.speaker_progress.connect(speaker_progress)
        worker.start();deadline=time.monotonic()+240
        while worker.isRunning() and time.monotonic()<deadline:app.processEvents();time.sleep(.02)
        if worker.isRunning():worker.process.terminate();worker.wait(5000);raise TimeoutError('ASR timeout')
        worker.wait();app.processEvents();w.job_panel.finish()
    execute(kill=True)
    assert errors and edited_id and path.exists()
    saved=w.workspace.store.load(w.workspace.path)[0]
    w.doc=recover_progress(saved,w.workspace.path,w.workspace.identity)
    w.set_doc();before=w.doc.resume_data['completed'][:]
    errors.clear();execute(deepcopy(w.doc))
    assert not errors and w.doc.resume_data['complete']
    assert resumed_progress and w.progress.value() == w.speaker_meter.value() == 100
    assert not phases
    assert '예상' not in w.timing_caption.text()
    corrected=next(s for s in w.doc.segments if s.id==edited_id)
    assert corrected.text=='사용자가 이미 고친 대화' and corrected.versions['text']['ai']
    assert len({s.id for s in w.doc.segments})==len(w.doc.segments)
    row=w.correction_row(edited_id)
    w.table.scrollToItem(w.table.item(row, 3))
    app.processEvents()
    buttons = w.revision_controls.visible[(edited_id, 3)]
    ai, pen = buttons['ai'], buttons['user']
    QApplication.sendEvent(ai,QEvent(QEvent.Type.Enter))
    assert not hasattr(w,'revision_preview') and corrected.text=='사용자가 이미 고친 대화'
    ai.click()
    assert corrected.text==corrected.versions['text']['ai'] and not corrected.text_edited
    QApplication.sendEvent(pen,QEvent(QEvent.Type.Enter));assert corrected.text==corrected.versions['text']['ai']
    pen.click();assert corrected.text=='사용자가 이미 고친 대화'
    w.restore_revision(edited_id,3,'ai');w.begin_correction(edited_id,3)
    editor=w.table.itemDelegate().active_editor
    assert editor.text()==corrected.versions['text']['ai']
    editor.setText('AI 기준 새 수정본')
    QApplication.sendEvent(editor,QKeyEvent(QEvent.Type.KeyPress,Qt.Key.Key_Return,Qt.KeyboardModifier.NoModifier))
    for _ in range(8):app.processEvents();time.sleep(.02)
    assert corrected.versions['text']['user']=='AI 기준 새 수정본'
    w.table.itemDelegate().close_active()
    assert w.workspace.flush()
    result={'ok':True,'forced_process_exit':True,'gui_survived':True,'user_edit_preserved':True,
        'ai_alternative_preserved':True,'before_windows':before,'after_windows':w.doc.resume_data['completed'],
        'sequential_rows':seen,'no_duplicate_ids':True,'explicit_revision_single_click':True,
        'ai_base_edit_replaces_user':True,'resumed_progress':resumed_progress,'speaker_phases':phases}
    w.close();report.write_text(json.dumps(result,indent=2),encoding='utf-8')



def run(audio, report):
    try:
        exercise(audio,report)
    except Exception as exc:
        import traceback
        report.write_text(json.dumps({"ok":False,"error":str(exc),"traceback":traceback.format_exc()},indent=2),encoding="utf-8")
