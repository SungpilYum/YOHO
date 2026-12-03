"""Offline GPU preview check through the startup dialog and normal editor actions."""
from copy import deepcopy
import json
import os
import time
import traceback

from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QApplication, QDialog

from .preferences import Preferences
from .resident import ResidentService
from .startup import StartupDialog
from .theme import apply_theme
from .workbench import Workbench
from .workbench_theme import FONT_FAMILY, register_fonts
from .workspace_check import wait


def run(audio, root, report):
    os.environ['YOHO_VALIDATION_OFFLINE'] = '1'
    app = QApplication([])
    service = ResidentService()
    result = {'ok': False}
    window = None
    try:
        key = os.environ.get('YOHO_RESIDENT_ENGINE', 'moss')
        preferences = Preferences(language='en', engine=key)
        apply_theme(preferences)
        started = time.monotonic()
        splash = StartupDialog(service, key, theme=preferences.theme)
        assert not splash.logo.pixmap().isNull()
        assert splash.exec() == QDialog.DialogCode.Accepted, splash.detail.text()
        startup_time = time.monotonic() - started
        device = os.environ.get('YOHO_RESIDENT_EXPECT_DEVICE', 'cuda')
        assert splash.bar.value() == 100 and splash.prepared['device'] == device
        assert splash.prepared['speaker_device'] == {'mps': 'coreml', 'mlx': 'coreml'}.get(device, device)
        assert splash.prepared['model_loads'] == 1
        shell = Workbench(preferences=preferences, workspace_root=root, inference=service)
        shell.show()
        assert not shell.logo.pixmap().isNull()
        assert shell.load_path(audio)
        window = shell.active
        window.audio_output.setVolume(0)
        errors = []
        window.show_error = errors.append
        wait(app, lambda: window.workspace.path is not None)
        wait(app, lambda: window.seek.peaks is not None)
        assert max(window.seek.peaks) > 0 and window.progress_box.isHidden()
        assert register_fonts() and QFontInfo(window.editor_heading.font()).family() == FONT_FAMILY
        assert window.speaker_stepper.plus.icon().isNull() is False
        window.speaker_stepper.plus.click()
        assert window.speaker_count.value() == 3
        window.speaker_stepper.minus.click()
        assert window.speaker_count.value() == 2
        pid = service.process.pid
        runs = []
        original = None
        for _ in range(2):
            started = time.monotonic()
            assert window.transcription_tools.isEnabled() and window.start_action.text() == '전사 시작'
            window.start_action.trigger()
            worker = window.worker
            assert worker is not None and window.progress_box.isVisible() and window.cancel_btn.isVisible()
            assert not window.transcription_tools.isEnabled()
            wait(app, lambda: bool(window.doc.segments) or bool(errors), timeout=180)
            first = time.monotonic() - started
            wait(app, lambda: window.worker is None, timeout=180)
            assert not errors, errors
            assert service.process.pid == pid and service.process.is_alive()
            assert worker.job_info['moss_model_loads'] == 1
            assert window.doc.resume_data['complete'] and window.doc.detected_speakers == 2
            assert window.progress_box.isHidden() and not window.cancel_btn.isVisible()
            text = [row.text for row in window.doc.segments]
            if original is None:
                original = deepcopy(text)
            else:
                assert original == text
            runs.append({'first_rows_s': round(first, 3), 'total_s': round(time.monotonic()-started, 3),
                         'pid': pid, 'moss_loads': worker.job_info['moss_model_loads']})
            if len(runs) == 1:
                first_path = window.workspace.path
                window.new_work_action.trigger()
                assert window.workspace.path != first_path and not window.doc.segments

        window.table.item(0, 3).setText('Full에서 교정한 내용')
        window.start_speaker_analysis()
        assert window.worker is not None
        wait(app, lambda: window.worker is None or bool(errors), timeout=180)
        assert not errors, errors
        assert service.process.pid == pid and window.doc.resume_data['speaker_update_ranges']
        assert window.doc.segments[0].text == 'Full에서 교정한 내용'
        audio_copy = root / 'transfer' / audio.name
        audio_copy.parent.mkdir()
        audio_copy.write_bytes(audio.read_bytes())
        transfer = audio_copy.parent / 'full-to-light.yoho'
        old_audio = window.workspace.audio
        # Ensure the transfer is self-contained apart from the colocated recording.
        assert window.workspace.save_copy(transfer)
        assert window.workspace.store.load(transfer)[0].segments[0].text == 'Full에서 교정한 내용'
        switched = False
        if os.environ.get('YOHO_RESIDENT_CHECK_SWITCH') == '1':
            from .startup import ensure_model
            assert ensure_model(shell, service, 'turbo', preferences.theme)
            assert service.is_prepared('turbo') and service.process.pid == pid
            assert ensure_model(shell, service, key, preferences.theme)
            assert service.is_prepared(key) and service.process.pid == pid
            assert window.doc.segments[0].text == 'Full에서 교정한 내용'
            switched = True
        shell.close()
        assert service.process is None
        result.update(ok=True, startup_s=round(startup_time, 3), startup=splash.prepared, runs=runs,
                      transfer=str(transfer), original_audio=str(old_audio), shutdown_clean=True,
                      waveform=True, progress_card_visibility=True, font=FONT_FAMILY, rounded_speaker_control=True,
                      new_work_action=True, wide_round_logo=True, resident_speaker_analysis=True,
                      model_switch_prepared=switched)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        service.close(force=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1
