"""Offline GPU preview check through the startup dialog and normal editor actions."""
from copy import deepcopy
import json
import os
import time
import traceback

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QApplication, QDialog

from .moss_presets import MOSS_FULL_SPEAKERS
from .preferences import DEVELOPER_ENGINES, Preferences, default_engine
from .resident import ResidentService
from .startup import StartupDialog, ensure_model
from .theme import apply_theme
from .workbench import Workbench
from .workbench_theme import FONT_FAMILY, register_fonts
from .workspace_check import wait
from .whisper_backend import WPE_PRESET


def run_model_switch(root, report):
    app = QApplication([])
    service = ResidentService()
    preferences = Preferences()
    shell = Workbench(preferences=preferences, workspace_root=root, preview=True)
    shell.show()
    shown = []

    class ObserveSwitches(QObject):
        def eventFilter(self, widget, event):
            if event.type() == QEvent.Type.Show and isinstance(widget, StartupDialog):
                shown.append({'model':widget.worker.key, 'caption':widget.detail.text(),
                              'frameless':bool(widget.windowFlags() & Qt.WindowType.FramelessWindowHint),
                              'model_label':widget.target_label.text()})
                widget.worker.error.connect(widget.reject)
            return False

    observer = ObserveSwitches()
    app.installEventFilter(observer)
    result = {'ok': False}
    try:
        moss = default_engine()
        devices = []
        pid = None
        for key in (moss, WPE_PRESET, moss):
            assert ensure_model(shell, service, key, preferences.theme), key
            assert service.is_prepared(key), key
            pid = service.process.pid if pid is None else pid
            assert service.process.pid == pid
            devices.append(service.prepared_device)
        assert ensure_model(shell, service, moss, preferences.theme)
        assert [entry['model'] for entry in shown] == [moss, WPE_PRESET, moss]
        for entry in shown:
            assert entry['frameless'] and entry['model_label'].endswith('불러오는 중')
            assert entry['caption'] == '잠깐만요, AI가 새 모델을 깨우고 있어요.'
        result.update(ok=True, model_switch_prepared=True, confirmed_devices=devices, dialogs=shown)
    except Exception:
        result['error'] = traceback.format_exc()
    finally:
        app.removeEventFilter(observer)
        service.close(force=True)
        shell.close()
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return 0 if result['ok'] else 1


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
        preferences = Preferences(language=os.environ.get('YOHO_RESIDENT_LANGUAGE', 'en'), engine=key,
                                  developer_mode=key in DEVELOPER_ENGINES)
        apply_theme(preferences)
        started = time.monotonic()
        splash = StartupDialog(service, key, theme=preferences.theme)
        assert not splash.logo.pixmap().isNull()
        assert splash.detail.text() == 'AI가 받아 적을 준비 중…' and not splash.detail.isHidden()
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
        if key == WPE_PRESET:
            from .review_warnings import visible_warning

            assert not hasattr(shell.home_drop, 'model_choices') and window.model_choices.isVisible()
            window.wpe_choice.click()
            window.start_transcription_button.click()
            assert window.worker is not None and not window.model_choices.isVisible()
            wait(app, lambda: window.transcription_progress.get('until', 0) > 40 or bool(errors), timeout=190)
            assert not errors, errors
            window.transcript_state.stop.click()
            wait(app, lambda: window.worker is None, timeout=190)
            assert not errors and window.doc.resume_data['signature']['engine'] == WPE_PRESET
            checkpoint = window.doc.resume_data['until']
            assert 40 < checkpoint < window.doc.resume_data['duration']
            assert window.resume_transcription_button.isVisible() and 'WPE' in window.resume_model.text()
            assert not window.model_choices.isVisible()
            work = window.workspace.path
            first_id = window.doc.segments[0].id
            window.resume_transcription_button.click()
            assert window.worker is not None and window._next_transcription_config['key'] == WPE_PRESET
            wait(app, lambda: window.worker is None, timeout=200)
            assert not errors, errors
            doc = window.doc
            assert doc.resume_data['complete'] and doc.segments[0].id == first_id
            assert 'NVIDIA CUDA' in window.transcription_device and 'CPU' in window.transcription_speaker_device
            assert all(row.speaker != '미지정' for row in doc.segments)
            provisional = sum(bool(visible_warning(row, 2)) for row in doc.segments)
            assert provisional == doc.resume_data['wpe_provisional_count'] and provisional > 0
            assert not window.model_choices.isVisible()
            window.new_transcription.click()
            fresh = shell.active
            wait(app, lambda: fresh.workspace.path is not None)
            assert fresh is not window and fresh.model_choices.isVisible() and not fresh.doc.segments
            assert work == window.workspace.path and work != fresh.workspace.path
            assert shell.store.load(work)[0].resume_data['complete']
            assert service.process.pid == pid
            shell.close()
            assert service.process is None
            result.update(ok=True, device=device, speaker_device='cpu', rows=len(doc.segments),
                          provisional=provisional, resumed_from_s=checkpoint, new_tab=True, offline=True)
            report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            return 0

        def select_legacy_model(pane):
            if key in DEVELOPER_ENGINES:
                pane.developer_choice.click()

        def open_new_tab(pane):
            previous_path = pane.workspace.path
            pane.new_transcription.click()
            fresh = shell.active
            wait(app, lambda: fresh.workspace.path is not None)
            assert fresh is not pane and previous_path == pane.workspace.path and fresh.workspace.path != previous_path
            assert not fresh.doc.segments
            fresh.show_error = errors.append
            fresh.audio_output.setVolume(0)
            select_legacy_model(fresh)
            return fresh

        select_legacy_model(window)
        if key == MOSS_FULL_SPEAKERS:
            window.start_transcription_button.click()
            worker = window.worker
            assert worker is not None
            wait(app, lambda: window.worker is None, timeout=190)
            assert not errors, errors
            assert service.process.pid == pid and worker.job_info['moss_model_loads'] == 1
            assert worker.job_info['er_submissions'] == 0  # Separate full-recording worker.
            data = window.doc.resume_data
            assert data['complete'] and data['full_speaker_turns'] and data['full_speaker_sources']
            assert 'speaker_audit' not in data and window.doc.detected_speakers >= 1
            assert any(row.speaker != '미지정' for row in window.doc.segments)
            assert 'CPU' in window.transcription_speaker_device
            shell.close()
            assert service.process is None
            result.update(ok=True, device=device, speaker_device='cpu', rows=len(window.doc.segments),
                          timeline_turns=len(data['full_speaker_turns']), windows=len(data['windows']), offline=True)
            report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
            return 0
        runs = []
        original = None
        for _ in range(2):
            started = time.monotonic()
            assert window.transcription_tools.isEnabled() and window.start_transcription_button.text() == '전사 시작'
            window.start_transcription_button.click()
            worker = window.worker
            assert worker is not None and window.transcript_state.isVisible() and window.transcript_state.stop.isVisible()
            assert window.table.isHidden() and window.transcript_state.heading.text() == '녹음 준비 중'
            assert not window.transcript_state.show_transcript.isEnabled()
            assert not window.transcription_tools.isEnabled()
            from .job_panel import DEVICE_NAMES
            model_badge = window.transcript_state.details_panel.model_device
            wait(app, lambda: bool(model_badge.text()) or bool(errors), timeout=180)
            assert DEVICE_NAMES[device] in model_badge.text()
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
                window = open_new_tab(window)

        previous_submissions = 0
        for _ in range(2):
            window = open_new_tab(window)
            launch = window.launch

            def launch_split(action, handler):
                window._next_transcription_config['window_limit'] = 15
                launch(action, handler)

            window.launch = launch_split
            window.start_transcription_button.click()
            window.launch = launch
            worker = window.worker
            wait(app, lambda: window.worker is None, timeout=190)
            assert not errors and worker.job_info, errors
            assert len(window.doc.resume_data['windows']) > 1
            audit = window.speaker_report()
            assert audit and audit['available'] and not audit['failed'] and audit['samples'] > 0, audit
            assert worker.job_info['er_starts'] == 1 and worker.job_info['er_submissions'] > previous_submissions
            previous_submissions = worker.job_info['er_submissions']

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
            assert ensure_model(shell, service, WPE_PRESET, preferences.theme)
            assert service.is_prepared(WPE_PRESET) and service.process.pid == pid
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
