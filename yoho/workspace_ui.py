"""Audio-specific work history, autosave and editor restoration."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QObject,QTimer,Qt,QLockFile,QSize,Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,
    QListWidget,QListWidgetItem,QPlainTextEdit,QComboBox,QFileDialog,QSizePolicy)
from shiboken6 import isValid
from .domain import Transcript
from .workspace import WorkspaceStore
from .workspace_io import WorkspaceLookup,WorkspaceWriter


class WorkspaceController(QObject):
    controls_changed = Signal()

    def __init__(self, window, layout, root=None, enabled=True):
        super().__init__(window)
        self.window=window
        self.enabled=enabled
        self.store=WorkspaceStore(root)
        self.writer=WorkspaceWriter(self.store,self)
        self.writer.saved.connect(self.saved)
        self.path=self.identity=self.audio=self.file_lock=None
        self.lookup=None
        self.lookups=set()
        self.lookup_token=0
        self.items={}
        self.bookmark={}
        self.suspended=False
        self.closed=False
        self.data_revision=0
        self.change_serial=0
        self.snapshot_revision=-1
        self.snapshot_doc=None
        self.last_error=''
        self.manual_ticket=None
        self.pending_position=None
        self.history_expanded=True
        self.debounce=QTimer(self);self.debounce.setSingleShot(True);self.debounce.setInterval(900)
        self.debounce.timeout.connect(self.save_now)
        self.maximum=QTimer(self);self.maximum.setSingleShot(True);self.maximum.setInterval(2500)
        self.maximum.timeout.connect(self.save_now)
        self.panel=QWidget()
        self.panel.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
        box=QVBoxLayout(self.panel);box.setContentsMargins(0,0,0,0);box.setSpacing(6)
        header=QHBoxLayout()
        self.title=QLabel('이 녹음의 작업');self.title.setObjectName('metadata');header.addWidget(self.title)
        self.save_status=QLabel('');self.save_status.setObjectName('metadata');header.addWidget(self.save_status)
        header.addStretch()
        self.history_button=QPushButton('작업 목록');self.history_button.setIconSize(QSize(12,8));self.history_button.clicked.connect(self.toggle_history);header.addWidget(self.history_button)
        self.save_button=QPushButton('작업 저장');self.save_button.clicked.connect(self.manual_save);header.addWidget(self.save_button)
        self.save_button.setObjectName('secondaryButton')
        self.resume_button=QPushButton('이전 작업 열기');self.resume_button.clicked.connect(self.resume_selected);header.addWidget(self.resume_button)
        self.resume_button.setObjectName('primaryButton')
        self.new_button=QPushButton('새 작업');self.new_button.clicked.connect(self.new_work);header.addWidget(self.new_button)
        self.new_button.setVisible(not window.light)
        box.addLayout(header)
        self.list=QListWidget();self.list.setObjectName('workList');self.list.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.list.currentRowChanged.connect(lambda _:self.update_controls())
        self.list.itemDoubleClicked.connect(lambda _:self.resume_selected())
        box.addWidget(self.list)
        layout.insertWidget(2,self.panel)
        self.blank=QWidget();self.blank.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding)
        layout.insertWidget(4,self.blank,1);self.blank.hide()
        self.panel.hide()
        window.table.currentCellChanged.connect(self.selection_changed)
        window.table.verticalScrollBar().valueChanged.connect(lambda _:self.mark())
        window.table.horizontalScrollBar().valueChanged.connect(lambda _:self.mark())
        window.speaker_mode.currentIndexChanged.connect(lambda _:self.mark())
        window.speaker_count.valueChanged.connect(lambda _:self.mark())

    @property
    def pending(self):return self.lookup is not None

    def mark(self, data=False):
        if not self.enabled or self.closed or self.suspended or self.path is None:return
        if data:self.data_revision+=1
        self.change_serial+=1
        self.save_status.setText('저장 대기 중…')
        self.debounce.start()
        if not self.maximum.isActive():self.maximum.start()

    def editor_state(self, editor):
        if not isValid(editor) or self.window.correction_row(editor.segment_id) is None:return {}
        value=editor.currentData() if isinstance(editor,QComboBox) else editor.text()
        cursor=editor.cursorPosition() if isinstance(editor,QPlainTextEdit) else None
        preedit=getattr(editor,'preedit_text','') if getattr(editor,'composing',False) else ''
        if preedit:
            raw=value.encode('utf-16-le')
            offset=cursor*2
            value=raw[:offset].decode('utf-16-le')+preedit+raw[offset:].decode('utf-16-le')
            cursor+=len(preedit.encode('utf-16-le'))//2
        state={'segment_id':editor.segment_id,'column':editor.column,'editing':True,
            'draft':value,'draft_changed':value!=getattr(editor,'initial_value',value)}
        if isinstance(editor,QPlainTextEdit):
            state.update(cursor=cursor,selection_start=-1 if preedit else editor.selectionStart(),
                selection_length=0 if preedit else len(editor.selectedText().encode('utf-16-le'))//2)
        return state

    def editor_changed(self, editor):
        if self.suspended or self.closed:return
        self.bookmark=self.editor_state(editor)
        self.mark()

    def editor_cancelled(self, editor):
        editor.cancelled=True
        self.bookmark={'segment_id':editor.segment_id,'column':editor.column,'editing':False}
        self.mark()
        QTimer.singleShot(0,self,self.save_now)

    def selection_changed(self, row, col, *unused):
        if self.suspended or not self.window.doc or not 0<=row<len(self.window.doc.segments):return
        self.bookmark={'segment_id':self.window.doc.segments[row].id,'column':col,'editing':False}
        self.mark()

    def capture_view(self):
        editor=self.window.table.itemDelegate().active_editor
        if editor is not None and isValid(editor) and not getattr(editor,'cancelled',False) and self.window.table.itemDelegate().editing_cell() is not None:
            self.bookmark=self.editor_state(editor)
        return {'cell':deepcopy(self.bookmark),'playback_ms':self.pending_position if self.pending_position is not None else self.window.player.position(),
            'duration_ms':self.window.player.duration(),
            'vertical_scroll':self.window.table.verticalScrollBar().value(),
            'horizontal_scroll':self.window.table.horizontalScrollBar().value(),
            'speaker_mode':self.window.speaker_mode.currentData(),'speaker_count':self.window.speaker_count.value()}

    def save_now(self, checkpoint=False):
        self.debounce.stop();self.maximum.stop()
        if not self.enabled or self.closed or self.suspended or self.path is None or not self.window.doc:return
        if self.snapshot_revision!=self.data_revision:
            self.snapshot_doc=deepcopy(self.window.doc)
            self.snapshot_revision=self.data_revision
        doc=self.window.doc
        phase='new' if not doc.segments and not doc.model and doc.processing_state=='complete' else doc.processing_state
        summary={'segments':len(doc.segments),'phase':phase,'audio_sha256':self.identity.digest,
            'audio_path':str(self.audio),'audio_name':self.audio.name}
        self.save_status.setText('저장 중…')
        self.writer.submit(self.path,self.snapshot_doc,self.capture_view(),self.data_revision,summary,
            checkpoint=checkpoint,ticket=self.change_serial)

    def saved(self, result):
        if self.closed:return
        if self.identity is None or result['summary'].get('audio_sha256')!=self.identity.digest:return
        path=result['path']
        if result['error']:
            if path==str(self.path):
                self.last_error=result['error']
                self.save_status.setText('자동 저장 실패')
                self.window.status.setText('자동 저장 실패: '+result['error'])
            return
        item=self.items.get(path,{})
        item.update(result['summary']);item.update(path=path,saved_ns=result['saved_ns'])
        self.items[path]=item
        if path==str(self.path):
            self.last_error=''
            if result['ticket']==self.change_serial:
                label='작업 저장됨' if result['ticket']==self.manual_ticket else '자동 저장됨'
                self.save_status.setText(label+' · '+datetime.fromtimestamp(result['saved_ns']/1e9).strftime('%H:%M:%S'))
        self.refresh_list()

    def flush(self, checkpoint=False):
        try:
            self.save_now(checkpoint=checkpoint)
            self.writer.flush()
            self.last_error=''
            self.window.dirty=False
            return True
        except Exception as exc:
            self.last_error=str(exc)
            self.save_status.setText('자동 저장 실패')
            self.window.show_error('작업을 저장하지 못했습니다. 현재 창을 유지합니다.\n'+str(exc))
            return False

    def manual_save(self):
        if self.path is None:
            self.window.status.setText('이전 작업을 열거나 새 작업을 선택해 주세요.')
            return False
        self.manual_ticket=self.change_serial
        return self.flush(checkpoint=True)

    def save_copy(self, path):
        if self.path is None or self.pending or self.window.worker or not self.flush(checkpoint=True):
            return False
        self.store.copy_work(self.path, path, include_progress=True)
        return True

    def cancel_lookup(self):
        self.lookup_token+=1
        if self.lookup is not None:self.lookup.cancel.set()
        self.lookup=None

    def release(self):
        if self.file_lock is not None:self.file_lock.unlock()
        self.file_lock=None;self.path=None

    def open_audio(self, audio, imported=None, portable_path=None, requested_work=None, *, create_new=False):
        self.cancel_lookup();self.release()
        self.audio=Path(audio).resolve();self.identity=None;self.bookmark={}
        self.pending_position=None
        self.snapshot_doc=None;self.snapshot_revision=-1
        self.suspended=True
        self.window.doc=imported or Transcript(str(self.audio))
        self.window.project_path=portable_path
        self.window.set_doc()
        self.suspended=False
        self.items={};self.panel.show();self.list.hide()
        self.blank.hide()
        self.history_expanded=True
        self.title.setText('이전 작업 확인 중…');self.save_status.setText('녹음 파일 확인 중…')
        self.window.transcribe_btn.setEnabled(False);self.window.table.setEnabled(False)
        self.window.status.setText('녹음 파일 전체를 확인하고 이전 작업을 찾는 중입니다…')
        thread=WorkspaceLookup(self.store,self.audio)
        token=self.lookup_token
        self.lookup=thread;self.lookups.add(thread)
        thread.result.connect(lambda result:self.lookup_result(token,result,imported,requested_work,create_new))
        thread.error.connect(lambda message:self.lookup_error(token,message))
        thread.finished.connect(lambda:self.lookup_finished(thread))
        thread.start();self.update_controls()
        return True

    def lookup_result(self, token, result, imported, requested_work, create_new=False):
        try:
            self.lookup_done(token,result,imported,requested_work,create_new)
        except Exception as exc:
            self.suspended=False
            self.window.transcribe_btn.setEnabled(False)
            self.save_status.setText('작업 준비 실패')
            self.window.show_error(str(exc))
            self.update_controls()

    def lookup_finished(self, thread):
        self.lookups.discard(thread)
        thread.deleteLater()

    def lookup_error(self, token, message):
        if token!=self.lookup_token:return
        self.lookup=None
        self.save_status.setText('파일 확인 실패')
        self.window.status.setText(message)
        self.update_controls()

    def lookup_done(self, token, result, imported, requested_work, create_new=False):
        if token!=self.lookup_token or self.closed:return
        self.lookup=None
        self.identity,items=result
        self.items={item['path']:item for item in items}
        self.window.table.setEnabled(True)
        self.title.setText('이 녹음의 작업')
        self.refresh_list()
        if requested_work is not None:
            self.resume_path(requested_work)
        elif imported is not None:
            self.create_work(imported)
            self.window.status.setText('프로젝트를 내부 작업으로 가져왔습니다. 이후 수정은 자동 저장됩니다.')
        elif create_new or not items:
            if self.window.light:
                self.save_status.setText('연결된 작업 없음')
                self.window.status.setText('이 녹음의 YOHO 작업 파일을 열어 교정하세요.')
            else:
                self.create_work(self.window.doc)
                self.window.status.setText(self.window.ready_to_transcribe)
        else:
            self.window.transcribe_btn.setEnabled(False)
            self.save_status.setText('이전 작업을 선택하세요')
            self.window.compact_header(True)
            self.blank.show()
            self.window.status.setText('같은 녹음의 이전 작업을 선택하세요.' if self.window.light else
                '같은 녹음의 이전 작업을 찾았습니다. 이전 작업을 열거나 새 작업을 만들 수 있습니다.')
        self.update_controls()

    def lock_work(self, path):
        lock=QLockFile(str(path)+'.lock');lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            raise ValueError('다른 YOHO 창에서 이 작업을 사용 중입니다. 그 창을 닫거나 새 작업을 시작해 주세요.')
        self.file_lock=lock

    def attach(self, path, meta):
        self.path=Path(path)
        self.data_revision+=1;self.change_serial+=1
        self.snapshot_revision=-1
        self.manual_ticket=None
        self.items[str(self.path)]={'path':str(self.path),**meta}
        self.history_expanded=False
        self.blank.hide()
        self.window.transcribe_btn.setEnabled(self.window.worker is None)
        self.refresh_list(select=str(self.path));self.update_controls()

    def create_work(self, doc):
        path,meta=self.store.create(self.identity,self.audio,doc)
        self.lock_work(path)
        self.attach(path,meta)
        self.mark(data=True)
        self.save_now()

    def new_work(self):
        if self.window.light or self.identity is None or self.pending or self.window.worker:return False
        if self.path is not None and not self.flush(checkpoint=True):return False
        if not self.identity.unchanged(self.audio):
            self.window.status.setText('녹음 파일이 바뀌었습니다. 다시 넣어 확인해 주세요.');return False
        self.release();self.bookmark={};self.pending_position=None
        self.suspended=True
        self.window.doc=Transcript(str(self.audio));self.window.project_path=None;self.window.set_doc()
        self.suspended=False
        self.create_work(self.window.doc)
        self.window.status.setText('새 작업입니다. 이전 작업은 목록에 보관됩니다.')
        return True

    def selected_path(self):
        item=self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def resume_selected(self):
        path=self.selected_path()
        if path is not None:self.resume_path(path)

    def resume_path(self, path):
        if self.identity is None or self.window.worker:return False
        if self.path is not None and not self.flush(checkpoint=True):return False
        try:
            if not self.identity.unchanged(self.audio):
                raise ValueError('녹음 파일이 바뀌었습니다. 다시 넣어 확인해 주세요.')
            target=Path(path)
            external=not target.resolve().is_relative_to(self.store.root.resolve())
            if self.path is not None and self.path.resolve()==target.resolve():return True
            self.release()
            if not external:self.lock_work(target)
            doc,view,meta,recovered=self.store.load(target,self.identity)
            from .resume import recover_progress
            doc=recover_progress(doc,target,self.identity)
            doc.audio_path=str(self.audio)
            if doc.processing_state in ('transcribing','expressions'):doc.processing_state='cancelled'
            self.suspended=True
            self.window.doc=doc;self.window.project_path=None;self.window.set_doc()
            self.suspended=False
            if external:
                target,meta=self.store.create(self.identity,self.audio,doc,view)
                self.lock_work(target)
            self.attach(target,meta)
            self.suspended=True
            self.bookmark=deepcopy(view.get('cell',{}))
            QTimer.singleShot(0,self,lambda:self.restore_view(view))
            self.window.status.setText('복구본에서 작업을 불러왔습니다.' if recovered else '이전 작업과 편집 위치를 복원했습니다. 음성은 자동 재생하지 않습니다.')
            return True
        except Exception as exc:
            self.suspended=False;self.release();self.update_controls()
            self.window.show_error(str(exc));return False

    def restore_view(self, view):
        def number(value,default=0):return value if type(value) is int else default
        try:
            mode=view.get('speaker_mode')
            if mode in ('auto','fixed','hint'):self.window.set_speaker_auto(mode=='auto')
            count=view.get('speaker_count')
            if type(count) is int:self.window.speaker_count.setValue(max(1,min(50,count)))
            cell=view.get('cell',{})
            if not isinstance(cell,dict):cell={}
            row=self.window.correction_row(cell.get('segment_id'))
            col=cell.get('column',3)
            if row is not None and type(col) is int and 0<=col<5:
                self.window.table.setCurrentCell(row,col)
                self.window.table.scrollToItem(self.window.table.item(row,col))
                if cell.get('editing') and col in (2,3,4):
                    self.window.begin_correction(cell['segment_id'],col,play=False)
                    editor=self.window.table.itemDelegate().active_editor
                    if editor is not None:
                        if isinstance(editor,QComboBox):
                            index=editor.findData(cell.get('draft'))
                            if index>=0:editor.setCurrentIndex(index)
                        elif isinstance(cell.get('draft'),str):
                            editor.setText(cell['draft'])
                            editor.setCursorPosition(max(0,number(cell.get('cursor',0))))
                            start=cell.get('selection_start',-1);length=cell.get('selection_length',0)
                            if type(start) is int and type(length) is int and start>=0 and length>0:
                                editor.setSelection(start+length,-length) if cell.get('cursor')==start else editor.setSelection(start,length)
            self.window.table.verticalScrollBar().setValue(number(view.get('vertical_scroll',0)))
            self.window.table.horizontalScrollBar().setValue(number(view.get('horizontal_scroll',0)))
            self.pending_position=max(0,number(view.get('playback_ms',0)))
            self.on_duration(self.window.player.duration())
        finally:
            self.suspended=False
            self.mark(data=True)

    def on_duration(self, duration):
        self.restore_playhead()
        self.mark()

    def restore_playhead(self):
        from PySide6.QtMultimedia import QMediaPlayer

        player = self.window.player
        ready = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
                 QMediaPlayer.MediaStatus.BufferingMedia, QMediaPlayer.MediaStatus.EndOfMedia)
        if self.pending_position is None or not player.isSeekable() or player.duration() <= 0 or player.mediaStatus() not in ready:
            return False
        self.pending_position = min(self.pending_position, player.duration())
        if player.position() != self.pending_position:
            player.setPosition(self.pending_position)
        self.window.on_position(self.pending_position)
        return True

    def refresh_list(self, select=None):
        if not self.enabled:return
        selected=select or self.selected_path()
        self.list.blockSignals(True);self.list.clear()
        items=sorted(self.items.values(),key=lambda item:item.get('saved_ns',0),reverse=True)
        for entry in items:
            path=entry['path']
            if entry.get('error'):
                label='읽을 수 없는 작업 · '+Path(path).name
            else:
                date=datetime.fromtimestamp(entry.get('saved_ns',0)/1e9).strftime('%m/%d %H:%M:%S')
                phase={'new':'새 작업','complete':'완료','transcribing':'전사 중','expressions':'비언어 분석 중','cancelled':'중단됨','error':'오류 후 저장'}.get(entry.get('phase'),'저장됨')
                if path!=str(self.path) and entry.get('phase') in ('transcribing','expressions'):phase='중단된 작업'
                label=('현재 작업 · ' if path==str(self.path) else '')+f"{date} · {phase} · {entry.get('segments',0)}개 구간"
            item=QListWidgetItem(label);item.setData(Qt.ItemDataRole.UserRole,path)
            item.setToolTip(entry.get('error') or path);self.list.addItem(item)
            if entry.get('error'):item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
            if path==selected:self.list.setCurrentItem(item)
        if self.list.currentRow()<0 and self.list.count():self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self.list.setFixedHeight(min(3,max(1,len(items)))*30+12)
        self.list.setVisible(bool(items) and self.history_expanded)
        self.history_button.setText(f"작업 목록 ({len(items)})")
        self.history_button.setIcon(QIcon(':/yoho/up.png' if self.history_expanded else ':/yoho/down.png'))
        self.resume_button.setVisible(self.history_expanded)
        self.update_controls()

    def toggle_history(self):
        self.history_expanded=not self.history_expanded
        self.refresh_list()

    def update_controls(self):
        if not self.enabled:return
        busy=self.pending or self.window.worker is not None
        self.new_button.setEnabled(not busy and self.identity is not None)
        self.resume_button.setEnabled(not busy and self.identity is not None and self.selected_path() is not None and self.selected_path()!=str(self.path))
        self.save_button.setEnabled(self.path is not None and not self.pending)
        self.history_button.setEnabled(not self.pending and bool(self.items))
        editable=not busy and self.path is not None and bool(self.window.doc and self.window.doc.segments)
        self.window.names_btn.setEnabled(editable)
        self.window.expressions_btn.setEnabled(editable)
        if self.pending or (self.audio is not None and self.path is None):
            self.window.transcribe_btn.setEnabled(False)
            self.window.export_btn.setEnabled(False)
        elif self.window.worker is None and self.window.doc is not None:
            self.window.transcribe_btn.setEnabled(not self.window.other_job_running())
            self.window.export_btn.setEnabled(True)
        self.controls_changed.emit()

    def open_work_file(self, path):
        meta=self.store.inspect(path)
        audio=Path(meta['audio_path'])
        if not audio.is_file():
            sibling = Path(path).parent / Path(meta.get('audio_name', audio.name)).name
            if sibling.is_file():
                audio = sibling
            else:
                replacement,_=QFileDialog.getOpenFileName(self.window,'이 작업의 원본 녹음을 선택하세요',str(Path(path).parent))
                if not replacement:return False
                audio=Path(replacement)
        return self.open_audio(audio,requested_work=Path(path))

    def stop(self):
        self.cancel_lookup()
        for thread in list(self.lookups):
            thread.cancel.set()
            if not thread.wait(5000):return False
        return True

    def close(self):
        self.closed=True;self.debounce.stop();self.maximum.stop()
        self.writer.close()
        self.release()
