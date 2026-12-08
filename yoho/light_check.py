"""Exercise a Full work file in the model-free editor and save a return copy."""
import json
import sys
import traceback

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QFontInfo
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .preferences import Preferences
from .workbench import Workbench
from .workbench_theme import FONT_FAMILY, register_fonts
from .workspace_check import wait


def run(project, root, report):
    app = QApplication([])
    shell = Workbench(preferences=Preferences(), workspace_root=root, light=True)
    shell.show()
    assert shell.load_path(project)
    window = shell.active
    errors = []
    window.show_error = errors.append
    window.audio_output.setVolume(0)
    result = {'ok': False}
    try:
        assert window.inference is None and window.transcribe_btn.isHidden()
        assert not hasattr(window, 'speaker_stepper')
        assert register_fonts() and QFontInfo(window.table.font()).family() == FONT_FAMILY
        assert not shell.logo.pixmap().isNull()
        assert window.speaker_analyze_btn.isHidden() and window.resume_transcription_btn.isHidden()
        wait(app, lambda: not window.workspace.pending and not window.workspace.suspended)
        assert not errors, errors
        wait(app, lambda: window.player.duration() > 0 and window.seek.peaks is not None)
        assert max(window.seek.peaks) > 0 and window.progress_box.isHidden()
        position = QPoint(window.seek.width() // 2, window.seek.height() // 2)
        QTest.mouseClick(window.seek, Qt.MouseButton.LeftButton, pos=position)
        assert abs(window.player.position() - window.player.duration() // 2) < 100
        assert window.doc.segments[0].text == 'Full에서 교정한 내용'
        assert window.doc.segments[0].versions['text']['ai']
        assert window.doc.resume_data['complete']
        window.play_segment(0)
        wait(app, lambda: window.player.position() > round(window.doc.segments[0].start*1000) + 100)
        window.player.pause()
        window.table.item(0, 3).setText('Light에서 이어서 교정한 내용')
        output = root / 'light-to-full.yoho'
        assert window.workspace.save_copy(output)
        assert not ({'torch', 'transformers', 'sherpa_onnx', 'faster_whisper'} & sys.modules.keys())
        shell.close()
        result.update(ok=True, project=str(output), no_ai_imports=True, actual_audio_playback=True,
                      waveform_and_seek=True, font=FONT_FAMILY, wide_round_logo=True,
                      roundtrip_text='Light에서 이어서 교정한 내용')
    except Exception:
        result['error'] = traceback.format_exc()
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1
