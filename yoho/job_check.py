"""Frozen UI verification for progress, themes and a real paused-scope speaker job."""
from copy import deepcopy
import time
from pathlib import Path
from PySide6.QtWidgets import QApplication,QStyleOptionViewItem
from PySide6.QtGui import QPalette,QFontDatabase
from .domain import Transcript
from .revisions import edit


def exercise(window,report):
    app=QApplication.instance();original=window.doc;pref=deepcopy(window.preferences)
    old_error=window.show_error;errors=[];window.show_error=errors.append
    def pump():app.processEvents();time.sleep(.02)
    try:
        for font in ('C:/Windows/Fonts/malgun.ttf','C:/Windows/Fonts/segoeui.ttf'):
            if Path(font).is_file():QFontDatabase.addApplicationFont(font)
        window.doc=deepcopy(original)
        window.doc.resume_data.update(duration=120,windows=[[0,30],[30,60],[60,90],[90,120]],completed=[0,2],complete=False)
        window.set_doc();window.job_panel.refresh()
        assert '00:01:00 / 00:02:00' in window.progress_caption.text() and not window.progress.isTextVisible()
        window.preferences.dark_ai='#ddeeff';window.preferences.dark_user='#88bbff'
        window.theme_toggle.setChecked(True)
        window.table.item(0,3).setText('다크 모드 사용자 수정')
        option=QStyleOptionViewItem();window.table.itemDelegate().initStyleOption(option,window.table.model().index(0,3))
        assert option.palette.color(QPalette.ColorRole.Text).name()=='#88bbff'
        window.resize(860,780)
        for _ in range(5):pump()
        assert window.progress_box.geometry().bottom()<window.height()
        window.grab().save(str(report.with_suffix('.dark.png')))
        window.preferences=deepcopy(pref);window.theme_toggle.setChecked(False)
        # A 16-second sample models an interrupted job with only the first 8
        # seconds complete. The remaining 8 seconds must not enter diarization.
        window.doc=deepcopy(original)
        window.doc.segments=[deepcopy(s) for s in original.segments if s.end<=8]
        assert window.doc.segments
        window.doc.resume_data.update(duration=16,windows=[[0,8],[8,16]],completed=[0],until=8,complete=False)
        window.doc.processing_state='cancelled'
        edit(window.doc.segments[0],'text','중단 후 보존할 사용자 교정')
        edit(window.doc.segments[0],'speaker',window.doc.segments[0].speaker)
        window.set_doc();window.speaker_auto.setChecked(True)
        before=deepcopy(window.doc)
        window.start_speaker_analysis()
        assert window.worker is not None and window.transcribe_btn.text()=='중단'
        assert not window.speaker_analyze_btn.isEnabled()
        deadline=time.monotonic()+120
        while window.worker is not None and time.monotonic()<deadline:pump()
        assert window.worker is None and not errors,errors
        assert window.doc.resume_data['turns_scope_end']==8
        assert not window.doc.resume_data['turns_complete_audio']
        assert window.doc.segments[0].text==before.segments[0].text
        assert window.doc.segments[0].speaker==before.segments[0].speaker and window.doc.segments[0].speaker_edited
        assert window.doc.resume_data['completed']==[0] and not window.doc.resume_data['complete']
        window.grab().save(str(report.with_suffix('.light.png')))
        return {'remaining_scope_progress':True,'dark_custom_colors':True,'readable_small_window':True,
            'actual_speaker_subprocess':True,'fresh_completed_scope_only':True,'manual_edits_preserved':True}
    finally:
        if window.worker is not None:
            window.cancel_work()
            while window.worker is not None:pump()
        window.show_error=old_error;window.preferences=pref
        window.theme_toggle.setChecked(pref.theme=='dark')
        from .theme import apply_theme
        apply_theme(pref);window.doc=original;window.set_doc()
