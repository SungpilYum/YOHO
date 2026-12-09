"""Actual MOSS subprocess kill + resume with a GUI correction preserved; no packaging."""
import os
import re
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import json,time



def exercise(audio, report):
    from PySide6.QtCore import Qt,QEvent
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from yoho.app import MainWindow
    from yoho.domain import Transcript
    from yoho.preferences import Preferences
    from yoho.progress import completed_window_indices
    from yoho.workspace import fingerprint
    from yoho.transcription_process import TranscriptionWorker
    from yoho.workbench import Workbench
    from yoho.workspace_check import wait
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
    phases=[]
    def interrupt_first_run():
        worker=TranscriptionWorker(base,path,w)
        w.job_panel.start('convert')
        def speaker_progress(stage,value):
            w.job_panel.speaker_progress(stage,value)
            phases.append([stage,value,w.progress.value(),w.speaker_meter.value()])
        def partial(doc):
            nonlocal edited_id
            w.apply_partial(doc);seen.append(len(doc.segments))
            if edited_id is None and doc.segments and doc.resume_data.get('completed'):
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
    interrupt_first_run()
    assert errors and edited_id and path.exists()
    work_path = w.workspace.path
    original_speaker = w.doc.segments[0].speaker
    assert w.close()

    shell = Workbench(preferences=Preferences(engine=key, language='en', limit_speakers=True), workspace_root=root)
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    shell.show()
    assert shell.load_path(audio)
    w = shell.active
    w.audio_output.setVolume(0)
    errors.clear()
    w.show_error = errors.append
    wait(app, lambda: not w.workspace.pending)
    w.workspace.resume_button.click()
    wait(app, lambda: w.workspace.path == work_path and not w.workspace.suspended)
    before = w.doc.resume_data['completed'][:]
    before_audit = w.doc.resume_data.get('speaker_audit', {}).get('windows', {})
    assert before_audit, 'Completed MOSS windows must preserve speaker audit inputs'
    original = next(segment for segment in w.doc.segments if segment.id == edited_id)
    assert original.text == '사용자가 이미 고친 대화' and original.speaker == original_speaker
    assert w.table.isVisible() and w.resume_strip.resume.isEnabled() and w.worker is None
    saved_rows = w.table.rowCount()
    total = len(w.doc.resume_data['windows'])
    assert 0 < len(before) < total
    w.resume_strip.resume.click()
    assert w.worker is not None and w.table.isVisible() and w.table.rowCount() == saved_rows
    assert w.resume_strip.heading.text() == '녹음 준비 중'
    assert w.resume_strip.details_panel.isHidden()
    w.resume_strip.details_toggle.click()
    completed = completed_window_indices(w.doc.resume_data)
    next_window = next(index + 1 for index in range(total) if index not in completed)
    caption = w.resume_strip.details_panel.windows.text()
    prefix = f'구간 {next_window}/{total} · 현재 구간 '
    percent = caption.removeprefix(prefix).removesuffix('%')
    if not (caption.startswith(prefix) and caption.endswith('%') and percent.isdecimal() and 0 <= int(percent) <= 100):
        w.cancel_work()
        wait(app, lambda: w.worker is None, timeout=30)
        shell.close()
        raise AssertionError(f'Expected numeric progress for resumed window {next_window}/{total}, got {caption!r}')
    w.resume_strip.details_toggle.click()
    w.begin_correction(edited_id, 3, play=False)
    active_editor = w.table.itemDelegate().active_editor
    active_editor.setText('전사 중 작성하고 있는 임시 문장')
    active_editor.setCursorPosition(4)
    wait(app, lambda: w.worker is None or w.table.rowCount() > saved_rows, timeout=240)
    assert w.worker is not None and w.table.rowCount() > saved_rows, errors
    assert w.table.itemDelegate().active_editor is active_editor
    assert active_editor.text() == '전사 중 작성하고 있는 임시 문장' and active_editor.cursorPosition() == 4
    QTest.keyClick(active_editor, Qt.Key.Key_Escape)
    wait(app, lambda: w.worker is None, timeout=240)
    assert not errors and w.doc.resume_data['complete'] and w.resume_strip.isHidden()
    for segment in w.doc.segments:
        if re.fullmatch(r'\(침묵 \d+초\)', segment.text):
            assert segment.speaker == '' and segment.end - segment.start >= 2 - 1e-9, segment
        else:
            assert segment.speaker in {'A', 'B', '미지정'}, segment
    audit = w.doc.resume_data['speaker_audit']['report']
    assert audit['available'] and not audit['failed'] and audit['samples'] > 0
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
        'ai_base_edit_replaces_user':True,'speaker_phases':phases,
        'recovered_transcript_visible':True,'saved_speakers_visible':True,
        'resumed_with_numeric_progress':True,
        'live_completed_rows':True,'open_editor_preserved':True,'fixed_speakers_limited':True,
        'speaker_audit_recovered':True,'speaker_audit_samples':audit['samples']}
    assert shell.close()
    report.write_text(json.dumps(result,indent=2),encoding='utf-8')



def run(audio, report):
    try:
        exercise(audio,report)
    except Exception as exc:
        import traceback
        report.write_text(json.dumps({"ok":False,"error":str(exc),"traceback":traceback.format_exc()},indent=2),encoding="utf-8")
