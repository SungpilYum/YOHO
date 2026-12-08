import json
import pytest
from PySide6.QtWidgets import QApplication
from yoho.app import MainWindow
from yoho.dialogs import SettingsDialog
from yoho.preferences import Preferences
from yoho.domain import Segment, Transcript
from yoho.text_format import format_fillers


def test_legacy_preferences_default_off_and_setting_roundtrips(tmp_path, monkeypatch):
    # Preference round-trip should not depend on downloading optional models.
    monkeypatch.setattr('yoho.expressions.ready',lambda:True)
    path=tmp_path/'preferences.json'
    monkeypatch.setattr(Preferences,'path',staticmethod(lambda:path))
    path.write_text(json.dumps({'engine':'moss','language':'ko','expressions':True}))
    pref=Preferences.load()
    assert not pref.filler_parentheses and pref.expressions
    app=QApplication.instance() or QApplication([])
    dialog=SettingsDialog(pref)
    assert not dialog.filler_parentheses.isChecked()
    dialog.filler_parentheses.setChecked(True)
    dialog.value().save()
    assert Preferences.load().filler_parentheses
    assert Preferences.load().expressions
    dialog.close()


def test_toggle_is_reversible_and_preserves_streamed_edits_and_expression(tmp_path):
    app=QApplication.instance() or QApplication([])
    w=MainWindow(preferences=Preferences())
    doc=Transcript(str(tmp_path/'audio.wav'),[
        Segment(0,2,'음, 아 그래요.','A','(대답을 망설이며)','auto'),
        Segment(2,3,'(음) 이전 버전 결과','B')])
    w.doc=doc
    w.set_doc()
    assert w.table.item(0,3).text()=='음, 아 그래요.'
    assert w.table.item(1,3).text()=='음 이전 버전 결과'
    w.preferences.filler_parentheses=True
    w.refresh_table()
    assert w.table.item(0,3).text()=='(음), (아) 그래요.'
    assert doc.segments[0].text=='음, 아 그래요.'
    w.table.item(1,3).setText('(음) 직접 편집')
    w.preferences.filler_parentheses=False
    w.apply_partial(doc)
    assert w.table.item(0,3).text()=='음, 아 그래요.'
    assert w.table.item(0,4).text()=='(대답을 망설이며)'
    assert w.table.item(1,3).text()=='(음) 직접 편집'
    assert not w.table.item(1,3).icon().isNull()
    assert w.table.item(0,3).icon().isNull()
    w.dirty=False
    w.close()


@pytest.mark.parametrize('enabled',[False,True])
def test_export_formats_follow_setting_without_changing_source(tmp_path,enabled):
    doc=Transcript('audio.wav',[Segment(0,1,'음, 아~','A','(한숨)','auto')])
    for name in ('txt','srt','csv'):
        path=tmp_path/f'out.{name}'
        getattr(doc,f'export_{name}')(path,filler_parentheses=enabled)
        value=path.read_text(encoding='utf-8-sig')
        assert ('(음)' in value)==enabled
    assert doc.segments[0].text=='음, 아~'
    assert doc.segments[0].expression=='(한숨)'


def test_off_keeps_annotations_and_manual_parentheses():
    assert format_fillers('(음), (한숨) [아] (작게 (음))')=='음, (한숨) [아] (작게 (음))'
    assert format_fillers('(아)',edited=True)=='(아)'
    assert format_fillers('음',True,edited=True)=='음'
