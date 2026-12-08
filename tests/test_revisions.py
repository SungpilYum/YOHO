import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from copy import deepcopy
from PySide6.QtCore import Qt,QEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from yoho.domain import Segment,Transcript
from yoho.revisions import edit,apply,merge,revision
from yoho.app import MainWindow
from yoho.preferences import Preferences


def test_two_versions_edit_from_ai_replaces_only_user_and_roundtrips(tmp_path):
    s=Segment(0,1,'AI 원문','A')
    edit(s,'text','사용자 교정')
    assert s.versions['text']['ai']=='AI 원문' and s.text=='사용자 교정'
    assert apply(s,'text','ai') and s.text=='AI 원문' and not s.text_edited
    edit(s,'text','AI 기준 새 교정')
    assert s.versions['text']['user']=='AI 기준 새 교정' and s.versions['text']['ai']=='AI 원문'
    new=Segment(0,1,'새 AI 결과','B',id=s.id)
    merge(new,s,prefer_user=True)
    assert new.text=='AI 기준 새 교정' and new.versions['text']['ai']=='새 AI 결과'
    assert new.versions['text']['ai_history']==['AI 원문']
    path=tmp_path/'p.yoho.json';Transcript('a.wav',[new]).save(path)
    restored=Transcript.load(path).segments[0]
    assert restored.versions==new.versions
    assert apply(restored,'text','ai') and restored.text=='새 AI 결과'
    assert apply(restored,'text','user') and restored.text=='AI 기준 새 교정'


def test_legacy_edit_never_fabricates_missing_original():
    old=Segment(0,1,'과거 교정','A',text_edited=True)
    assert revision(old,'text')['ai'] is None
    assert not apply(old,'text','ai')
    new=Segment(0,1,'실제 재인식','A',id=old.id);merge(new,old)
    assert new.text=='과거 교정' and new.versions['text']['ai']=='실제 재인식'


def test_gui_explicit_restore_without_hover_and_rerecognition_keep_user(tmp_path):
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    w.doc=Transcript(str(tmp_path/'a.wav'),[Segment(0,2,'AI 원문','A'),Segment(2,3,'다음','B')]);w.set_doc();w.show()
    for _ in range(4):app.processEvents();QTest.qWait(10)
    incoming=deepcopy(w.doc)
    w.table.item(0,3).setText('사용자 수정')
    w.table.item(1,4).setText('다른 칸의 수정')
    app.processEvents()
    buttons=w.revision_controls.visible[(w.doc.segments[0].id,3)]
    other=w.revision_controls.visible[(w.doc.segments[1].id,4)]
    ai=buttons['ai'];user=buttons['user']
    assert all(button.isVisible() for button in (*buttons.values(), *other.values()))
    QApplication.sendEvent(ai,QEvent(QEvent.Type.Enter))
    assert not hasattr(w,'revision_preview') and w.doc.segments[0].text=='사용자 수정'
    assert ai.toolTip()==''
    assert ai.x()==user.x() and ai.y()<user.y()
    assert ai.x()<w.table.visualItemRect(w.table.item(0,3)).left()+10
    QApplication.sendEvent(ai,QEvent(QEvent.Type.Leave))
    assert w.table.item(0,3).text()=='사용자 수정'
    QTest.mouseClick(ai,Qt.MouseButton.LeftButton)
    assert w.doc.segments[0].text=='AI 원문' and not w.doc.segments[0].text_edited
    assert other['ai'].isVisible() and w.doc.segments[1].expression=='다른 칸의 수정'
    QTest.mouseClick(user,Qt.MouseButton.LeftButton)
    assert w.doc.segments[0].text=='사용자 수정'
    QTest.mouseClick(ai,Qt.MouseButton.LeftButton)
    w.apply_partial(incoming)
    assert w.doc.segments[0].text=='AI 원문' and w.doc.segments[0].versions['text']['user']=='사용자 수정'
    w.begin_correction(w.doc.segments[0].id,3)
    e=w.table.itemDelegate().active_editor;e.setText('AI에서 다시 교정')
    QTest.keyClick(e,Qt.Key.Key_Return)
    for _ in range(5):app.processEvents();QTest.qWait(10)
    assert w.doc.segments[0].versions['text']['user']=='AI에서 다시 교정'
    w.table.itemDelegate().close_active()
    new=deepcopy(incoming);new.segments[0].text='재전사'
    w.apply_partial(new)
    assert w.doc.segments[0].text=='AI에서 다시 교정'
    assert w.doc.segments[0].versions['text']['ai']=='재전사'
    w.dirty=False;w.close();app.processEvents()


def test_retranscription_mapping_keeps_new_user_edits_and_unmatched_rows(tmp_path):
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    old=Segment(0,2,'원래 AI','A');edit(old,'text','이전 수정')
    unmatched=Segment(6,8,'기존','B');edit(unmatched,'text','연결 안 된 수정')
    w.doc=Transcript(str(tmp_path/'a.wav'),[old,unmatched]);w.set_doc()
    w._retranscription_edits={s.id:deepcopy(s) for s in w.doc.segments}
    incoming=Transcript(w.doc.audio_path,[Segment(0,2,'재인식 AI','A')])
    w.apply_partial(incoming)
    assert w.doc.segments[0].id==old.id and w.doc.segments[0].text=='이전 수정'
    assert w.doc.segments[1].revision_unmatched and w.doc.segments[1].text=='연결 안 된 수정'
    w.table.item(0,3).setText('재전사 중 새 교정')
    w.apply_partial(incoming)
    assert w.doc.segments[0].text=='재전사 중 새 교정'
    assert w.doc.segments[0].versions['text']['ai']=='재인식 AI'
    assert len({s.id for s in w.doc.segments})==2
    assert w.restore_revision(old.id,3,'ai')
    w.apply_partial(incoming)
    assert w.doc.segments[0].text=='재인식 AI'
    assert w.doc.segments[0].versions['text']['user']=='재전사 중 새 교정'
    w.dirty=False;w.close();app.processEvents()


def test_speaker_restore_uses_active_speakers_name(tmp_path,monkeypatch):
    from PySide6.QtGui import QPainter,QPixmap
    from PySide6.QtWidgets import QStyleOptionViewItem
    from PySide6.QtCore import QRect
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences(),workspace_enabled=False)
    w.doc=Transcript(str(tmp_path/'a.wav'),[Segment(0,1,'대화','A')],speaker_names={'A':'상담자','B':'내담자'})
    w.set_doc();w.assign_speaker(0,'B')
    assert w.restore_revision(w.doc.segments[0].id,2,'ai')
    drawn=[];original=QPainter.drawText
    def draw(painter,*args):
        if isinstance(args[-1],str):drawn.append(args[-1])
        return original(painter,*args)
    monkeypatch.setattr(QPainter,'drawText',draw)
    pixmap=QPixmap(180,80);pixmap.fill(Qt.GlobalColor.white)
    painter=QPainter(pixmap);option=QStyleOptionViewItem();option.rect=QRect(0,0,180,80)
    w.table.itemDelegate().paint(painter,option,w.table.model().index(0,2));painter.end()
    assert '상담자' in drawn and '내담자' not in drawn
    w.dirty=False;w.close();app.processEvents()


def test_revision_buttons_follow_scroll_and_hidden_columns():
    app = QApplication.instance() or QApplication([])
    window = MainWindow(preferences=Preferences(), workspace_enabled=False)
    rows = [Segment(i, i+1, 'AI 원문', 'A') for i in range(30)]
    for row in rows:
        edit(row, 'text', '교정')
    window.doc = Transcript('test.wav', rows)
    window.set_doc()
    window.show()

    def settle():
        for _ in range(3):
            app.processEvents()
            QTest.qWait(5)

    try:
        settle()
        controls = window.revision_controls
        assert (rows[0].id, 3) in controls.visible
        table = window.table
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
        settle()
        assert (rows[0].id, 3) not in controls.visible
        last = controls.visible[(rows[-1].id, 3)]
        QTest.mouseClick(last['ai'], Qt.MouseButton.LeftButton)
        assert rows[-1].text == 'AI 원문' and rows[0].text == '교정'
        table.columns.set_collapsed(3, True)
        settle()
        assert not controls.visible
        table.columns.set_collapsed(3, False)
        table.verticalScrollBar().setValue(0)
        settle()
        assert controls.visible[(rows[0].id, 3)]['ai'].isVisible()
    finally:
        window.dirty = False
        window.close()
        settle()
