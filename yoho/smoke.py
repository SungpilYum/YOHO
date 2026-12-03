"""End-to-end package verification: offline ASR, TXT, project and Qt playback."""
import json
import socket
import os
import time
from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
from PySide6.QtWidgets import QApplication
from .domain import Segment, Transcript
from .engine import transcribe_session, model_path, MODEL_REVISION


def run(audio: Path, report: Path):
    result = {}
    try:
        def blocked(*a, **k):
            raise RuntimeError("Network blocked in smoke test")
        socket.socket.connect = blocked
        socket.create_connection = blocked
        # Exercise TXT formatting in the frozen app as well as in source tests.
        probe = Transcript(str(audio), [Segment(0, 5, "음, 계속 말할게요.", "A"),
                                      Segment(1, 2, "음음", "B")])
        probe_path = report.with_suffix(".fillers.txt")
        probe.export_txt(probe_path, include_metadata=False, filler_parentheses=True)
        assert probe_path.read_text(encoding="utf-8-sig") == (
            "[00:00:00.000 – 00:00:05.000] A\n(음), 계속 말할게요.\n\n"
            "[00:00:01.000 – 00:00:02.000] B\n(음음)\n")
        assert probe.segments[1].text == "음음"
        counseling = Transcript(str(audio), [Segment(0,1,'첫 문장.','A'),
            Segment(1,2,'계속.','A','(침묵)'), Segment(1.5,1.8,'네.','B'),
            Segment(2,3,'다음.','A')], speaker_names={'A':'김','B':'박'})
        counseling_path = report.with_suffix('.counseling.txt')
        counseling.export_counseling(counseling_path)
        assert counseling_path.read_text(encoding='utf-8-sig') == (
            '김1: 첫 문장. 계속. (침묵)\n\n박1: 네.\n\n김2: 다음.\n')
        start = time.perf_counter()
        requested = os.environ.get("YOHO_SMOKE_SPEAKERS")
        requested = int(requested) if requested else None
        key = os.environ.get("YOHO_SMOKE_ENGINE", "moss")
        expressions = os.environ.get("YOHO_SMOKE_EXPRESSIONS", "0") == "1"
        stream_events = []
        def partial(doc):
            stream_events.append({"seconds": round(time.perf_counter() - start, 3),
                                  "rows": len(doc.segments), "phase": doc.processing_state})
        language = os.environ.get("YOHO_SMOKE_LANGUAGE", "en")
        injected = []
        if os.environ.get("YOHO_SMOKE_FAIL_OUTPUT_ONCE") == "1":
            from . import transcription_language
            from .transcription_recovery import WindowOutputError
            original_repair = transcription_language.repair_korean_output
            def fail_once(*args, **kwargs):
                if not injected:
                    injected.append(True)
                    raise WindowOutputError("Intentional smoke-test output failure")
                return original_repair(*args, **kwargs)
            transcription_language.repair_korean_output = fail_once
        doc = transcribe_session(audio, key=key, language=language, num_speakers=requested, expressions=expressions,
                                 partial=partial)
        if os.environ.get("YOHO_SMOKE_FAIL_OUTPUT_ONCE") == "1":
            transcription_language.repair_korean_output = original_repair
            assert injected and "구간 복구" in doc.model
        if language == "ko":
            import re
            assert re.search(r"[가-힣]", " ".join(s.text for s in doc.segments)), "Missing Korean text"
        assert doc.segments, "No transcript segments"
        assert any(e["phase"] == "transcribing" and e["rows"] for e in stream_events)
        from .runtime import device_spec, cache_stats
        from .runtime import _models
        graph_decoder = next((value for key, value in _models.items() if isinstance(key, tuple) and key[0] == "moss_decoder"), None)
        if os.environ.get("YOHO_SMOKE_EXPECT_GRAPH") == "1":
            assert graph_decoder is not None and graph_decoder.calls > 0 and not graph_decoder.disabled, getattr(graph_decoder, "last_error", "missing decoder")
        active_device = device_spec()[0]
        if os.environ.get("YOHO_SMOKE_EXPECT_DEVICE"):
            assert active_device == os.environ["YOHO_SMOKE_EXPECT_DEVICE"], active_device
        if expressions:
            assert doc.expression_status == "완료", doc.expression_status
            assert doc.expression_model and all(s.expression_source == "auto" for s in doc.segments)
        else:
            assert not doc.expression_status and not doc.expression_model
            assert not any(s.expression or s.expression_source for s in doc.segments)
            assert not any(isinstance(k, tuple) and k[0] == "qwen3" for k in _models)
        labels = sorted({s.speaker for s in doc.segments})
        expected = os.environ.get("YOHO_SMOKE_EXPECT_SPEAKERS")
        if expected:
            assert doc.detected_speakers == int(expected), labels
            assert len(labels) == int(expected) and "미지정" not in labels, labels
        first_id = doc.segments[0].speaker
        doc.rename_speaker(first_id, "화자 A")
        doc.export_txt(report.with_suffix(".txt"))
        doc.save(report.with_suffix(".yoho.json"))
        assert Transcript.load(report.with_suffix(".yoho.json")) == doc
        assert "화자 A" in report.with_suffix(".txt").read_text(encoding="utf-8-sig")
        doc.export_srt(report.with_suffix(".srt"))
        doc.export_csv(report.with_suffix(".csv"))
        assert "화자 A" in report.with_suffix(".srt").read_text(encoding="utf-8-sig")
        assert "화자 A" in report.with_suffix(".csv").read_text(encoding="utf-8-sig")
        app = QApplication.instance() or QApplication([])
        from .app import MainWindow
        from .preferences import Preferences
        from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
        from PySide6.QtGui import QDragEnterEvent, QDropEvent
        window = MainWindow(preferences=Preferences(engine=key, language=language),workspace_enabled=False)
        assert [window.table.horizontalHeaderItem(i).text() for i in (2,3,4)] == ['화자','대화','비언어']
        from .dialogs import ExportDialog
        export_dialog = ExportDialog(window)
        assert export_dialog.format.currentData()=='counseling' and not export_dialog.timestamps.isChecked()
        assert not window.speaker_auto.isChecked() and window.speaker_mode.isHidden()
        assert window.expressions_btn.isHidden()
        export_dialog.format.setCurrentIndex(export_dialog.format.findData('counseling'))
        assert export_dialog.merge_consecutive.isChecked() and export_dialog.number_speakers.isChecked()
        assert export_dialog.timestamps.isEnabled()
        export_dialog.close()
        from PySide6.QtGui import QPalette, QPixmap
        assert app.palette().color(QPalette.ColorRole.Window).name() == "#f7f5f0"
        assert not QPixmap(":/yoho/down.png").isNull()
        assert window.speaker_mode.currentData() == "fixed" and window.speaker_count.value() == 2
        assert not window.preferences.expressions and not window.preferences.filler_parentheses
        from .dialogs import SettingsDialog
        settings = SettingsDialog(window.preferences)
        assert not settings.expressions.isChecked() and not settings.filler_parentheses.isChecked()
        settings.expressions.setChecked(True)
        assert settings.value().expressions
        settings.close()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(audio.resolve()))])
        enter = QDragEnterEvent(QPoint(50,50), Qt.DropAction.CopyAction, mime,
                               Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        window.dragEnterEvent(enter)
        assert enter.isAccepted()
        drop = QDropEvent(QPointF(50,50), Qt.DropAction.CopyAction, mime,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        window.dropEvent(drop)
        assert drop.isAccepted() and window.doc.audio_path == str(audio.resolve())
        window.doc = probe
        window.set_doc()
        assert window.table.item(0, 3).text() == "음, 계속 말할게요."
        window.preferences.filler_parentheses = True
        window.refresh_table()
        assert window.table.item(0, 3).text() == "(음), 계속 말할게요."
        assert window.table.item(1, 3).text() == "(음음)"
        window.table.item(0, 3).setText("(한숨) 계속 말할게요.")
        window.refresh_table()
        assert probe.segments[0].text == "(한숨) 계속 말할게요."
        assert window.table.item(0, 3).text() == "(한숨) 계속 말할게요."
        window.doc = doc
        window.set_doc()
        assert window.table.columnCount() == 5
        window.table.item(0, 4).setText("(대답을 망설이며)")
        assert doc.segments[0].expression == "(대답을 망설이며)"
        assert doc.segments[0].expression_source == "edited"
        doc.save(report.with_suffix(".edited.yoho.json"))
        assert Transcript.load(report.with_suffix(".edited.yoho.json")).segments[0].expression == "(대답을 망설이며)"
        window.apply_speaker_names({first_id: "이름 변경"})
        for row, segment in enumerate(doc.segments):
            if segment.speaker == first_id:
                assert "이름 변경" in window.table.item(row,2).text()
        from .correction_check import exercise, reading_exercise, multiline_exercise
        correction = exercise(window,audio,report)
        reading = reading_exercise(window)
        multiline = multiline_exercise(window)
        from .review_check import exercise as review_exercise
        review=review_exercise(window)
        from .job_check import exercise as job_exercise
        jobs=job_exercise(window,report)
        window.dirty = False
        window.close()
        player = QMediaPlayer()
        output = QAudioOutput()
        output.setVolume(0)
        player.setAudioOutput(output)
        player.setSource(QUrl.fromLocalFile(str(audio.resolve())))
        deadline = time.monotonic() + 15
        while player.duration() == 0 and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.02)
        assert player.duration() > 0, player.errorString()
        player.setPosition(5000)
        player.play()
        deadline = time.monotonic() + 5
        while player.position() <= 5100 and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.02)
        assert player.position() > 5100, f"Playback did not advance: {player.errorString()}"
        player.pause()
        if key == 'moss-mlx':
            from .moss_mlx import model_path as active_model_path, MODEL_REVISION as active_revision
        elif key == "moss":
            from .moss import model_path as active_model_path, MODEL_REVISION as active_revision
        else:
            active_model_path, active_revision = model_path, MODEL_REVISION
        result = {"ok": True, "segments": len(doc.segments), "network": "blocked",
                  "model": doc.model, "output_failure_injected": bool(injected),
                  "requested_speakers": requested, "detected_speakers": doc.detected_speakers,
                  "speaker_labels": labels,
                  "engine": key, "drag_and_drop": True, "speaker_rename": True,
                  "expression_model": doc.expression_model, "expression_status": doc.expression_status,
                  "expressions_enabled": expressions,
                  "default_preset": {"speaker_mode": "fixed", "speakers": 2, "expressions": False, "filler_parentheses": False},
                  "theme": "warm-paper",
                  "correction": correction,
                  "reading_workflow": reading,
                  "multiline_editing": multiline,
                  "review_controls": review,
                  "job_controls": jobs,
                  "expression_cell_edit": True,
                  "device": active_device, "stream_events": stream_events,
                  "model_loads": {str(k): v for k, v in cache_stats().items()},
                  "moss_decoder": {"calls": graph_decoder.calls, "captures": graph_decoder.captures,
                      "fallbacks": graph_decoder.fallbacks, "error": graph_decoder.last_error} if graph_decoder else None,
                  "exports": ["txt", "counseling", "srt", "csv", "project"],
                  "counseling_merge_and_speaker_numbers": True,
                  "model_path": str(active_model_path()), "model_revision": active_revision,
                  "playback_duration_ms": player.duration(), "playback_position_ms": player.position(),
                  "seconds": round(time.perf_counter()-start, 2)}
        player.stop()
    except Exception as exc:
        import traceback
        result = {"ok": False, "error": str(exc), "traceback": traceback.format_exc()}
    report.write_text(json.dumps(result, indent=2), encoding="utf-8")
