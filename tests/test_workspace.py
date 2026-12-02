import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import json
import sqlite3
import subprocess
import sys
import signal
import time
from pathlib import Path
from threading import Event
import pytest
from PySide6.QtCore import QLockFile
from PySide6.QtWidgets import QApplication
from yoho.workspace import WorkspaceStore,fingerprint,encode_document
from yoho.workspace_io import WorkspaceWriter
from yoho.domain import Transcript,Segment


def setup_work(tmp_path):
    audio=tmp_path/'audio.wav';audio.write_bytes(b'example audio bytes')
    store=WorkspaceStore(tmp_path/'work')
    identity=fingerprint(audio)
    doc=Transcript(str(audio),[Segment(0,2,'원문','A')])
    path,meta=store.create(identity,audio,doc)
    return store,identity,doc,path


def test_full_bytes_match_renamed_files_but_not_same_names(tmp_path):
    original=tmp_path/'audio.wav';original.write_bytes(b'original')
    renamed=tmp_path/'renamed.wav';renamed.write_bytes(original.read_bytes())
    other=tmp_path/'other';other.mkdir();same_name=other/'audio.wav';same_name.write_bytes(b'different')
    assert fingerprint(original).digest==fingerprint(renamed).digest
    assert fingerprint(original).digest!=fingerprint(same_name).digest
    cancel=Event();cancel.set()
    with pytest.raises(InterruptedError):fingerprint(original,cancel)
    with pytest.raises(ValueError,match='바뀌'):
        fingerprint(original,progress=lambda _:original.write_bytes(b'changed during hash'))


def test_work_state_drafts_markers_and_newest_first(tmp_path):
    store,identity,doc,path=setup_work(tmp_path)
    doc.segments[0].text='수정';doc.segments[0].text_edited=True
    doc.segments[0].speaker='B';doc.segments[0].speaker_edited=True
    view={'cell':{'segment_id':doc.segments[0].id,'column':3,'draft':'입력 중','cursor':2,'editing':True},'playback_ms':1234}
    saved=store.save(path,encode_document(doc),view,{'segments':1,'phase':'complete'},True)
    loaded,restored,meta,recovered=store.load(path,identity)
    assert loaded==doc and restored==view and not recovered and meta['saved_ns']==saved
    second,_=store.create(identity,Path(doc.audio_path),doc)
    assert [item['path'] for item in store.list(identity)]==[str(second),str(path)]
    store.save(path,None,view,{'phase':'cancelled'})
    assert store.list(identity)[0]['path']==str(path)
    different=tmp_path/'different.wav';different.write_bytes(b'not same')
    with pytest.raises(ValueError,match='다른 파일'):store.load(path,fingerprint(different))


def test_rollback_and_bounded_recovery_copies(tmp_path):
    store,identity,doc,path=setup_work(tmp_path)
    for index in range(9):
        doc.segments[0].text=f'수정 {index}'
        store.save(path,encode_document(doc),{'cursor':index},{'segments':1},True)
    with sqlite3.connect(path) as db:
        assert db.execute('SELECT COUNT(*) FROM checkpoints').fetchone()[0]==5
    with pytest.raises(TypeError):store.save(path,encode_document(Transcript('bad')),{'bad':object()},{})
    assert store.load(path)[0].segments[0].text=='수정 8'
    with sqlite3.connect(path) as db:db.execute("UPDATE state SET payload='invalid' WHERE key='document'")
    restored,view,meta,recovered=store.load(path)
    assert recovered and restored.segments[0].text=='수정 8' and view['cursor']==8


def test_killed_transaction_cannot_pair_new_text_with_old_position(tmp_path):
    store,identity,doc,path=setup_work(tmp_path)
    store.save(path,encode_document(doc),{'position':100},{})
    ready=tmp_path/'ready'
    script="""import sqlite3,sys,time,os
from pathlib import Path
db=sqlite3.connect(sys.argv[1]);db.execute('BEGIN IMMEDIATE')
db.execute(\"UPDATE state SET payload='uncommitted' WHERE key='document'\")
Path(sys.argv[2]).write_text(str(os.getpid()))
time.sleep(60)
"""
    process=subprocess.Popen([sys.executable,'-c',script,str(path),str(ready)])
    try:
        deadline=time.monotonic()+10
        while not ready.exists() and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists()
    finally:
        if ready.exists():os.kill(int(ready.read_text()),signal.SIGTERM)
        else:process.kill()
        process.wait(timeout=5)
    loaded,view,meta,recovered=store.load(path)
    assert loaded==doc and view=={'position':100} and not recovered


def test_writer_coalesces_and_keeps_latest_document_with_latest_draft(tmp_path):
    store,identity,doc,path=setup_work(tmp_path)
    writer=WorkspaceWriter(store)
    entered,release=Event(),Event()
    original=store.save
    def blocked(*args,**kwargs):
        if not entered.is_set():entered.set();release.wait(5)
        return original(*args,**kwargs)
    store.save=blocked
    writer.submit(path,doc,{'draft':'first'},1,{})
    assert entered.wait(3)
    changed=Transcript(doc.audio_path,[Segment(0,2,'latest','B')])
    writer.submit(path,changed,{'draft':'second'},2,{})
    writer.submit(path,changed,{'draft':'latest'},2,{})
    release.set();writer.flush()
    loaded,view,meta,recovered=store.load(path)
    assert loaded.segments[0].text=='latest' and view['draft']=='latest'
    writer.close()


def test_session_lock_is_live_exclusive_and_recovers_after_process_death(tmp_path):
    app=QApplication.instance() or QApplication([])
    path=tmp_path/'work.lock';ready=tmp_path/'ready'
    script="""import sys,time,os
from pathlib import Path
from PySide6.QtCore import QCoreApplication,QLockFile
app=QCoreApplication([]);lock=QLockFile(sys.argv[1]);lock.setStaleLockTime(0)
assert lock.tryLock(0)
Path(sys.argv[2]).write_text(str(os.getpid()))
time.sleep(60)
"""
    process=subprocess.Popen([sys.executable,'-c',script,str(path),str(ready)])
    lock=QLockFile(str(path));lock.setStaleLockTime(0)
    try:
        deadline=time.monotonic()+10
        while not ready.exists() and time.monotonic()<deadline:time.sleep(.02)
        assert ready.exists() and not lock.tryLock(0)
    finally:
        if ready.exists():os.kill(int(ready.read_text()),signal.SIGTERM)
        else:process.kill()
        process.wait(timeout=5)
    assert lock.tryLock(0)
    lock.unlock()
