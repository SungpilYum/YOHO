from pathlib import Path
import os
from queue import Empty
from threading import Event

from PySide6.QtWidgets import QApplication

from yoho.domain import Segment, Transcript, atomic_write
from yoho.resident import ResidentService
from yoho.transcription_process import TranscriptionWorker, publish_snapshot
from yoho.workspace import decode_document, encode_document
from yoho.workspace_check import wait


def fake_resident(commands, events, cancel, shutdown, read_ack):
    while not shutdown.is_set():
        try:
            _, (config, path) = commands.get(timeout=.1)
        except Empty:
            continue
        doc = Transcript('audio.wav', [Segment(0, 1, config['mode'], 'A')])
        if config['mode'] == 'crash':
            # Abrupt exit may drop the queue notification. The disk copy is authoritative.
            atomic_write(Path(path), encode_document(doc))
            events.put(('partial', None))
            os._exit(53)
        publish_snapshot(path, doc, events, read_ack)
        if config['mode'] == 'stream':
            Path(path + '.second').touch()
            doc.segments.append(Segment(1, 2, '두 번째 구간', 'B'))
            publish_snapshot(path, doc, events, read_ack)
        if config['mode'] == 'cancel':
            assert cancel.wait(10)
            events.put(('cancelled', None))
        else:
            assert not cancel.is_set()
            events.put(('result', None))


def test_resident_cancel_reuses_process_and_crash_allows_a_fresh_job(tmp_path):
    app = QApplication.instance() or QApplication([])
    service = ResidentService(target=fake_resident)

    def run(mode):
        path = tmp_path / (mode + '.json')
        worker = TranscriptionWorker({'mode': mode}, path, service=service)
        errors = []
        results = []
        worker.error.connect(errors.append)
        worker.result.connect(results.append)
        worker.start()
        try:
            if mode == 'cancel':
                wait(app, path.exists)
                worker.cancel.set()
            wait(app, lambda: not worker.isRunning())
            app.processEvents()
            assert decode_document(path.read_text(encoding='utf-8')).segments[0].text == mode
            if mode == 'crash':
                assert errors and '53' in errors[0] and service.process is None
            elif mode == 'cancel':
                assert not errors and not results
            else:
                assert not errors and results[0].segments[0].text == mode
            return worker.process.pid
        finally:
            if worker.isRunning():
                worker.cancel.set()
                worker.wait(16000)

    try:
        pid = run('cancel')
        assert run('complete') == pid
        assert run('crash') == pid
        assert run('recovered') != pid
    finally:
        service.close(force=True)


def test_slow_checkpoint_read_delays_only_the_next_publish(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    service = ResidentService(target=fake_resident)
    checkpoint = tmp_path / 'stream.yoho.progress.json'
    second = tmp_path / 'stream.yoho.progress.json.second'
    held, release = Event(), Event()
    original_read = Path.read_text

    def delayed_read(path, *args, **kwargs):
        if path == checkpoint and not held.is_set():
            with path.open('r', encoding='utf-8') as stream:
                held.set()
                assert release.wait(10)
                return stream.read()
        return original_read(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', delayed_read)
    worker = TranscriptionWorker({'mode': 'stream'}, checkpoint, service=service)
    partials, results, errors = [], [], []
    worker.partial.connect(partials.append)
    worker.result.connect(results.append)
    worker.error.connect(errors.append)
    worker.start()
    try:
        wait(app, held.is_set)
        # Hold longer than the file-lock retry budget. The child must wait for
        # the acknowledgement, including on hosts where open files can be replaced.
        assert not service.read_ack.wait(1)
        assert not second.exists()
        release.set()
        wait(app, lambda: not worker.isRunning())
        app.processEvents()
        assert not errors
        assert [len(doc.segments) for doc in partials] == [1, 2]
        assert results[0].segments[-1].text == '두 번째 구간'
        assert decode_document(original_read(checkpoint, encoding='utf-8')) == results[0]
    finally:
        release.set()
        worker.wait(16000)
        service.close(force=True)


def fake_model_preparation(commands, events, cancel, shutdown, read_ack):
    while not shutdown.is_set():
        try:
            command, key = commands.get(timeout=.1)
        except Empty:
            continue
        if command == 'warm_speaker':
            continue
        assert command == 'prepare'
        events.put(('stage', (-1, 'Loading weights', 'cpu')))
        if key == 'bad':
            events.put(('error', 'Model failed'))
        else:
            events.put(('ready', {'key': key, 'device': 'cpu'}))


def deny_first_bootstrap(commands, events, cancel, shutdown, read_ack):
    from yoho.process_bootstrap import BOOTSTRAP_DENIED

    marker = Path(os.environ['YOHO_TEST_BOOTSTRAP_MARKER'])
    if not marker.exists():
        marker.touch()
        os._exit(BOOTSTRAP_DENIED)
    fake_model_preparation(commands, events, cancel, shutdown, read_ack)


def test_warmup_retries_a_child_denied_access_to_the_startup_pipe(tmp_path, monkeypatch):
    from PySide6.QtCore import QTimer
    from yoho.startup import StartupDialog

    app = QApplication.instance() or QApplication([])
    marker = tmp_path / 'denied'
    monkeypatch.setenv('YOHO_TEST_BOOTSTRAP_MARKER', str(marker))
    service = ResidentService(target=deny_first_bootstrap)
    dialog = StartupDialog(service, 'moss')
    QTimer.singleShot(7000, dialog, dialog.reject)
    try:
        assert dialog.exec() == StartupDialog.DialogCode.Accepted
        assert marker.is_file() and service.is_prepared('moss')
    finally:
        service.close(force=True)


def test_switching_model_reuses_worker_and_failed_preparation_can_retry():
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QWidget
    from yoho.startup import StartupDialog, ensure_model

    app = QApplication.instance() or QApplication([])
    parent = QWidget()
    service = ResidentService(target=fake_model_preparation)
    try:
        assert ensure_model(parent, service, 'moss', 'light')
        pid = service.process.pid
        assert service.is_prepared('moss')
        assert ensure_model(parent, service, 'moss', 'light')
        assert ensure_model(parent, service, 'turbo', 'dark')
        assert service.is_prepared('turbo') and service.process.pid == pid
        dialog = StartupDialog(service, 'bad', parent=parent)
        QTimer.singleShot(2000, dialog, dialog.reject)
        assert dialog.exec() == StartupDialog.DialogCode.Rejected
        assert dialog.stage_label.text() == 'Model failed'
        assert not service.is_prepared('turbo')
        assert ensure_model(parent, service, 'moss', 'light')
    finally:
        service.close(force=True)
