"""Persistent, cancellable CPU speaker worker, isolated from the GUI/GPU GIL."""
import atexit
from concurrent.futures import ProcessPoolExecutor, TimeoutError
import multiprocessing as mp
from pathlib import Path
from threading import Lock

_worker_cancel = None
_service = None
_lock = Lock()


def _initialize(cancel_event, root):
    global _worker_cancel
    _worker_cancel = cancel_event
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
    return diarize(samples, count, cancel=_worker_cancel)


class SpeakerTask:
    def __init__(self, future, event, parent_cancel):
        self.future, self.event, self.parent_cancel = future, event, parent_cancel

    def done(self):
        return self.future.done()

    def result(self):
        while True:
            if self.parent_cancel.is_set():
                self.event.set()
            try:
                return self.future.result(timeout=.1)
            except TimeoutError:
                continue

    def stop(self):
        if not self.done():
            self.event.set()
            try:
                self.future.result(timeout=15)
            except TimeoutError:
                close_speaker_worker()
            except Exception:
                pass


class SpeakerService:
    def __init__(self, root):
        self.root = str(root)
        context = mp.get_context("spawn")
        self.event = context.Event()
        self.pool = ProcessPoolExecutor(max_workers=1, mp_context=context,
            initializer=_initialize, initargs=(self.event, self.root))
        self.active = None

    def submit(self, samples, count, cancel):
        if self.active is not None and not self.active.done():
            raise RuntimeError("화자 분석 작업이 이미 진행 중입니다.")
        self.event.clear()
        self.active = SpeakerTask(self.pool.submit(_analyze, samples, count), self.event, cancel)
        return self.active


class SpeakerSession:
    def __init__(self, cancel):
        self.cancel = cancel
        self.task = None

    def __enter__(self):
        return self

    def submit(self, samples, count):
        global _service
        from .engine import model_root
        root = str(model_root())
        with _lock:
            if _service is not None and _service.root != root:
                _close()
            if _service is None:
                _service = SpeakerService(root)
            self.task = _service.submit(samples, count, self.cancel)
        return self.task

    def __exit__(self, exc_type, exc, traceback):
        if self.task is not None and not self.task.done():
            self.task.stop()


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
