"""Isolated crash/reopen regression checks, never used by the normal UI."""
from pathlib import Path
from uuid import uuid4
import json
import os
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
    from .app import MainWindow
    window=MainWindow(preferences=Preferences(),workspace_root=root)
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
    window.audio_output.setVolume(0)
    window.errors=[];window.show_error=window.errors.append
    window.show()
    return window


def crash_child(audio,root,ready):
    """Exit without closeEvent/destructors, after a real timed autosave."""
    try:
        app=QApplication.instance() or QApplication([])
        window=make_window(root)
        assert window.load_path(audio)
        wait(app,lambda:not window.workspace.pending)
        assert window.workspace.path is not None and not window.errors,window.errors
        doc=Transcript(str(audio.resolve()),[Segment(0,3,'첫 원문','A'),Segment(3,6,'둘째 원문','B')],
            speaker_mode='fixed',requested_speakers=2,detected_speakers=2,processing_state='transcribing',model='workspace-check fixture')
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
        os._exit(29)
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
    window=None
    try:
        wait(app,lambda:process.poll() is not None,45)
        info=json.loads(ready.read_text(encoding='utf-8'))
        assert process.returncode==29,info
        renamed=root/('renamed'+audio.suffix)
        with audio.open('rb') as source,renamed.open('wb') as target:
            while data:=source.read(4*1024*1024):target.write(data)
        window=make_window(root)
        assert window.load_path(renamed)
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
        wait(app,lambda:window.player.position()==3200)
        assert window.player.playbackState()!=window.player.PlaybackState.PlayingState
        previous=window.workspace.path
        assert window.workspace.new_work()
        assert window.workspace.path!=previous and window.workspace.list.count()==2
        assert window.save_work()
        assert window.workspace.resume_path(previous)
        wait(app,lambda:not window.workspace.suspended and window.table.itemDelegate().active_editor is not None)
        assert window.table.itemDelegate().active_editor.text()=='Enter 전 입력 중인 초안'
        result={'ok':True,'forced_exit_code':29,'exact_bytes_after_rename':True,'work_history':2,
            'draft_and_cursor_restored':True,'cell_restored':True,'edits_and_markers_restored':True,
            'playback_restored_without_autoplay':True,'interrupted_analysis_not_restarted':True,
            'workspace_root':str(root)}
        return result
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=5)
        if window is not None:
            window.table.itemDelegate().commit_active()
            window.close()


def run(audio,report):
    try:result=exercise(audio,report)
    except Exception:result={'ok':False,'error':traceback.format_exc()}
    atomic_write(report,json.dumps(result,ensure_ascii=False,indent=2))
