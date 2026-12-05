"""Persistent, cancellable speaker worker isolated from transcription."""
import atexit
from concurrent.futures import ProcessPoolExecutor, TimeoutError
import multiprocessing as mp
import os
from pathlib import Path
from threading import Event, Lock, Thread

_worker_cancel = None
_worker_progress = None
_worker_provider = None
_service = None
_lock = Lock()


def speaker_provider():
    return os.environ.get('YOHO_SPEAKER_PROVIDER', 'cpu')


def _initialize(cancel_event, progress, root, provider):
    global _worker_cancel, _worker_progress, _worker_provider
    _worker_cancel = cancel_event
    _worker_progress = progress
    _worker_provider = provider
    from . import engine
    engine.model_root = lambda: Path(root)
    # An ASR process can be killed by OOM; don't leave its speaker child behind.
    parent=mp.parent_process()
    if parent is not None:
        def watch_parent():
            import os,time
            while True:
                time.sleep(1)
                if not parent.is_alive():os._exit(74)
        from threading import Thread
        Thread(target=watch_parent,daemon=True).start()


def _analyze(samples, count):
    from .diarization import diarize

    def progress(value):
        _worker_progress.value = min(value, 99)

    if samples is None:
        from .diarization import prepare_diarizer
        prepare_diarizer(count, _worker_provider)
        return _worker_provider
    return diarize(samples, count, progress, cancel=_worker_cancel, provider=_worker_provider)


class SpeakerTask:
    def __init__(self, future, event, parent_cancel):
        self.future, self.event, self.parent_cancel = future, event, parent_cancel
        self.reporter = None

    def follow_progress(self, value, report):
        self.stop_reporting = Event()

        def poll():
            previous = -1
            while not self.stop_reporting.wait(.15):
                percent = value.value
                if percent != previous:
                    report(percent)
                    previous = percent
                if self.done():
                    break

        self.reporter = Thread(target=poll, daemon=True)
        self.reporter.start()

    def finish_reporting(self):
        if self.reporter is not None:
            self.stop_reporting.set()
            self.reporter.join()
            self.reporter = None

    def done(self):
        return self.future.done()

    def result(self):
        try:
            while True:
                if self.parent_cancel.is_set():
                    self.event.set()
                try:
                    return self.future.result(timeout=.1)
                except TimeoutError:
                    if self.done():
                        return self.future.result()
        finally:
            self.finish_reporting()

    def stop(self):
        self.finish_reporting()
        if not self.done():
            self.event.set()
            try:
                self.future.result(timeout=15)
            except TimeoutError:
                close_speaker_worker()
            except Exception:
                pass


class SpeakerService:
    def __init__(self, root, provider):
        self.root = str(root)
        self.provider = provider
        context = mp.get_context("spawn")
        self.event = context.Event()
        # One child writes a single number. The parent resets it only between jobs.
        self.progress = context.Value("i", -1, lock=False)
        self.pool = ProcessPoolExecutor(max_workers=1, mp_context=context,
            initializer=_initialize, initargs=(self.event, self.progress, self.root, provider))
        self.active = None

    def submit(self, samples, count, cancel, report):
        if self.active is not None and not self.active.done():
            raise RuntimeError("화자 분석 작업이 이미 진행 중입니다.")
        self.event.clear()
        self.progress.value = -1
        self.active = SpeakerTask(self.pool.submit(_analyze, samples, count), self.event, cancel)
        if report is not None:
            self.active.follow_progress(self.progress, report)
        return self.active


class SpeakerSession:
    def __init__(self, cancel, report=None, *, provider=None):
        self.cancel = cancel
        self.report = report
        self.provider = provider
        self.task = None

    def __enter__(self):
        return self

    def submit(self, samples, count):
        global _service
        from .engine import model_root
        root = str(model_root())
        provider = self.provider or speaker_provider()
        with _lock:
            if _service is not None and (_service.root != root or _service.provider != provider):
                _close()
            if _service is None:
                _service = SpeakerService(root, provider)
            self.task = _service.submit(samples, count, self.cancel, self.report)
        return self.task

    def __exit__(self, exc_type, exc, traceback):
        from concurrent.futures.process import BrokenProcessPool

        if self.task is not None:
            self.task.stop()
        if isinstance(exc, BrokenProcessPool):
            close_speaker_worker()


def _close():
    global _service
    service, _service = _service, None
    if service is not None:
        service.event.set()
        # An unresponsive native call cannot keep the application alive forever.
        processes = list((getattr(service.pool, "_processes", None) or {}).values())
        service.pool.shutdown(wait=False, cancel_futures=True)
        for process in processes:
            process.join(timeout=2)
            if process.is_alive():
                process.terminate()
                process.join(timeout=2)


def close_speaker_worker():
    with _lock:
        _close()


atexit.register(close_speaker_worker)
