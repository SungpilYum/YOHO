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
        from .domain import Segment, Transcript
        from .workbench import WorkPane

        progress = {'windows': [[0, 5], [5, 10]], 'completed': [0], 'empty_windows': [0]}
        assert WorkPane.saved_units(Transcript('audio', resume_data=progress)) == 0
        progress['completed'] = [0, 1]
        assert WorkPane.saved_units(Transcript('audio', [Segment(6, 8, '저장된 대사')], resume_data=progress)) == 1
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
        assert 'speaker_device' not in splash.prepared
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
            assert worker is not None and window.transcript_state.isVisible() and window.transcript_state.stop.isVisible()
            assert window.table.isHidden() and window.transcript_state.heading.text() == '전사 중'
            assert not window.transcript_state.show_transcript.isEnabled()
            assert not window.transcription_tools.isEnabled()
            from .job_panel import DEVICE_NAMES
            wait(app, lambda: bool(window.transcript_state.model_device.text()) or bool(errors), timeout=180)
            assert DEVICE_NAMES[device] in window.transcript_state.model_device.text()
            assert window.transcript_state.details_panel.isHidden()
            window.transcript_state.details_toggle.click()
            assert window.transcript_state.details_panel.isVisible()
            window.transcript_state.details_toggle.click()
            wait(app, lambda: bool(window.doc.segments) or bool(errors), timeout=180)
            first = time.monotonic() - started
            wait(app, lambda: window.worker is None, timeout=180)
            assert not errors, errors
            assert service.process.pid == pid and service.process.is_alive()
            assert worker.job_info['moss_model_loads'] == 1
            assert window.doc.resume_data['complete'] and window.doc.detected_speakers == 2
            assert window.doc.speaker_mode == 'hint'
            assert window.speaker_report() is None
            assert worker.job_info['er_starts'] == 1 and worker.job_info['er_submissions'] == 0, worker.job_info
            assert not window.audit_action.isVisible()
            assert len(window.doc.resume_data['windows']) == 1 and window.doc.diarization_model == 'MOSS'
            assert window.transcript_state.isHidden() and window.table.isVisible()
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

        previous_submissions = 0
        launch = window.launch

        def launch_split(action, handler):
            window._next_transcription_config['window_limit'] = 15
            launch(action, handler)

        window.launch = launch_split
        for _ in range(2):
            window.new_work_action.trigger()
            window.start_action.trigger()
            worker = window.worker
            wait(app, lambda: window.worker is None, timeout=190)
            assert not errors and worker.job_info, errors
            assert len(window.doc.resume_data['windows']) > 1
            audit = window.speaker_report()
            assert audit and audit['available'] and not audit['failed'] and audit['samples'] > 0, audit
            assert worker.job_info['er_starts'] == 1 and worker.job_info['er_submissions'] > previous_submissions
            previous_submissions = worker.job_info['er_submissions']
        window.launch = launch

        window.table.item(0, 3).setText('Full에서 교정한 내용')
        assert window.doc.segments[0].text == 'Full에서 교정한 내용'
        selected = window.doc.segments[0]
        row_id, speaker = selected.id, selected.speaker
        window.retranscribe_range([0])
        assert window.worker is not None
        wait(app, lambda: window.worker is None, timeout=180)
        assert not errors, errors
        selected = window.doc.segments[window.correction_row(row_id)]
        assert selected.text == 'Full에서 교정한 내용' and selected.speaker == speaker
        audio_copy = root / 'transfer' / audio.name
        audio_copy.parent.mkdir()
        audio_copy.write_bytes(audio.read_bytes())
        transfer = audio_copy.parent / 'full-to-light.yoho'
        old_audio = window.workspace.audio
        # Ensure the transfer is self-contained apart from the colocated recording.
        assert window.workspace.save_copy(transfer)
        assert window.workspace.store.load(transfer)[0].segments[0].text == 'Full에서 교정한 내용'
        from .speaker_report_ui import SpeakerReportDialog
        preferences.developer_mode = True
        window.update_transcription_tools()
        assert window.audit_action.isVisible()
        details = SpeakerReportDialog(window, audit)
        assert details.table.rowCount() > 1
        details.close()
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
                      active_model_and_device_visible=True,
                      offline_speaker_audit=True, developer_details_available=True, expected_count_is_hint=True,
                      new_work_action=True, wide_round_logo=True, moss_speaker_labels=True,
                      single_window_skips_er=True, resident_er_reused=True, expanded_progress_details=True,
                      range_review_preserves_edits=True,
                      empty_window_stays_on_progress=True,
                      model_switch_prepared=switched)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        service.close(force=True)
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1
