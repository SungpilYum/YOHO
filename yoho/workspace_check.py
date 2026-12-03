"""Isolated crash/reopen regression checks, never used by the normal UI."""
from pathlib import Path
from uuid import uuid4
import json
import os
import signal
import subprocess
import sys
import time
import traceback
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from .domain import Transcript,Segment,atomic_write
from .preferences import Preferences


def wait(app,predicate,timeout=15):
    deadline=time.monotonic()+timeout
    while not predicate() and time.monotonic()<deadline:
        app.processEvents();time.sleep(.01)
    if not predicate():raise AssertionError('Workspace transition timed out')


def make_window(root):
    from .workbench import Workbench
    shell=Workbench(preferences=Preferences(),workspace_root=root)
    shell.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
    shell.show()
    return shell


def open_audio(shell, audio):
    assert shell.load_path(audio)
    pane=shell.active
    pane.audio_output.setVolume(0)
    pane.errors=[];pane.show_error=pane.errors.append
    return pane


def crash_child(audio,root,ready):
    """Wait for the parent to terminate the app after a timed autosave."""
    try:
        app=QApplication.instance() or QApplication([])
        shell=make_window(root)
        window=open_audio(shell,audio)
        wait(app,lambda:not window.workspace.pending)
        assert window.workspace.path is not None and not window.errors,window.errors
        wait(app,lambda:window.player.duration()>6000)
        from .resume import signature
        duration=window.player.duration()/1000
        boundaries=[0,3,6,*[6+(duration-6)*index/4 for index in range(1,5)]]
        doc=Transcript(str(audio.resolve()),[Segment(0,3,'첫 원문','A'),Segment(3,6,'둘째 원문','B')],
            speaker_mode='fixed',requested_speakers=2,detected_speakers=2,processing_state='transcribing',
            model='workspace-check fixture',resume_data={
                'signature':signature(audio,'moss','en',2,'',memory_policy='stable'),
                'windows':list(zip(boundaries,boundaries[1:])), 'completed':[0,1], 'until':6, 'duration':duration})
        window.apply_partial(doc)
        window.table.item(0,3).setText('확정한 사용자 수정')
        window.table.item(0,4).setText('(사용자 관찰)')
        window.assign_speaker(0,'B')
        window.apply_speaker_names({'B':'내담자'})
        window.begin_correction(doc.segments[1].id,3)
        editor=window.table.itemDelegate().active_editor
        editor.setText('Enter 전 입력 중인 초안');editor.setCursorPosition(4)
        wait(app,lambda:window.player.duration()>0)
        window.player.setPosition(3200)
        def saved():
            _,view,_,_=window.workspace.store.load(window.workspace.path)
            return view.get('cell',{}).get('draft')=='Enter 전 입력 중인 초안' and view.get('playback_ms')==3200 and window.workspace.save_status.text().startswith('자동 저장됨')
        wait(app,saved)
        atomic_write(ready,json.dumps({'path':str(window.workspace.path),'segment_id':doc.segments[1].id,
            'digest':window.workspace.identity.digest,'pid':os.getpid()}))
        sys.exit(app.exec())
    except Exception:
        atomic_write(ready,json.dumps({'error':traceback.format_exc()}))
        os._exit(30)


def exercise(audio,report):
    app=QApplication.instance() or QApplication([])
    root=report.parent/('.workspace-check-'+uuid4().hex)
    root.mkdir(parents=True)
    ready=root/'crashed.json'
    entry=[sys.executable] if getattr(sys,'frozen',False) else [sys.executable,str(Path(__file__).resolve().parents[1]/'run_yoho.py')]
    command=[*entry,'--workspace-crash-test',str(audio.resolve()),str(root),str(ready)]
    kwargs={}
    if sys.platform=='win32':
        startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow=0;kwargs['startupinfo']=startup
    process=subprocess.Popen(command,**kwargs)
    shell=window=None
    try:
        wait(app,lambda:ready.exists() or process.poll() is not None,45)
        info=json.loads(ready.read_text(encoding='utf-8'))
        assert process.poll() is None and 'error' not in info,info
        if process.pid == info['pid']:
            process.kill()
        elif sys.platform == 'win32':
            subprocess.run(['taskkill', '/F', '/PID', str(info['pid'])], check=True,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.kill(info['pid'], signal.SIGKILL)
        forced_exit_code=process.wait(timeout=10)
        assert forced_exit_code != 0
        renamed=root/('renamed'+audio.suffix)
        with audio.open('rb') as source,renamed.open('wb') as target:
            while data:=source.read(4*1024*1024):target.write(data)
        shell=make_window(root)
        window=open_audio(shell,renamed)
        wait(app,lambda:not window.workspace.pending)
        assert window.workspace.list.count()==1 and window.workspace.path is None
        window.workspace.resume_button.click()
        wait(app,lambda:not window.workspace.suspended and window.table.itemDelegate().active_editor is not None)
        assert not window.errors,window.errors
        editor=window.table.itemDelegate().active_editor
        assert editor.segment_id==info['segment_id'] and editor.column==3
        assert editor.text()=='Enter 전 입력 중인 초안' and editor.cursorPosition()==4
        assert window.doc.segments[1].text=='둘째 원문'  # Draft is separate until committed.
        assert window.doc.segments[0].text=='확정한 사용자 수정' and window.doc.segments[0].text_edited
        assert window.doc.segments[0].speaker=='B' and window.doc.segments[0].speaker_edited
        assert window.doc.segments[0].expression=='(사용자 관찰)' and window.doc.speaker_names['B']=='내담자'
        assert window.doc.processing_state=='cancelled' and window.worker is None
        assert window.table.isVisible() and window.table.item(0,2).text()=='B · 내담자'
        assert window.table.item(0,3).text()=='확정한 사용자 수정'
        assert window.resume_strip.isVisible() and window.resume_strip.resume.isEnabled()
        assert '00:00:06까지 저장됨' in window.resume_strip.detail.text()
        wait(app,lambda:window.player.position()==3200)
        assert window.player.playbackState()!=window.player.PlaybackState.PlayingState
        previous=window.workspace.path
        assert window.workspace.new_work()
        assert window.workspace.path!=previous and window.workspace.list.count()==2
        assert window.save_work()
        assert window.workspace.resume_path(previous)
        wait(app,lambda:not window.workspace.suspended and window.table.itemDelegate().active_editor is not None)
        assert window.table.itemDelegate().active_editor.text()=='Enter 전 입력 중인 초안'
        result={'ok':True,'forced_app_exit':True,'forced_exit_code':forced_exit_code,
            'exact_bytes_after_rename':True,'work_history':2,
            'draft_and_cursor_restored':True,'cell_restored':True,'edits_and_markers_restored':True,
            'playback_restored_without_autoplay':True,'interrupted_analysis_not_restarted':True,
            'recovered_transcript_visible':True,'saved_speakers_visible':True,'resume_button_visible':True,
            'workspace_root':str(root)}
        return result
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=5)
        if window is not None:
            window.table.itemDelegate().commit_active()
            shell.close()


def run(audio,report):
    try:result=exercise(audio,report)
    except Exception:result={'ok':False,'error':traceback.format_exc()}
    atomic_write(report,json.dumps(result,ensure_ascii=False,indent=2))
