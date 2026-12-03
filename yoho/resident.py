"""Keep one isolated inference process alive across sequential GUI jobs."""
import multiprocessing as mp
import os
import sys
from queue import Empty

from PySide6.QtCore import QThread, Signal


def prepare_engine(key, report):
    from .runtime import device_spec

    if key == 'moss-mlx':
        from .moss_mlx import warmup_model
        warmup_model(report)
        return 'mlx'
    if key == 'turbo':
        from .engine import prepare_whisper
        from .whisper_backend import preferred_device
        device = preferred_device()
        report(-1, 'Whisper 가중치를 메모리에 올리는 중…', device)
        try:
            prepare_whisper(device)
        except (ImportError, OSError, RuntimeError, MemoryError, IndexError):
            if device == 'cpu':
                raise
            device = 'cpu'
            report(-1, 'CPU에서 Whisper를 준비하는 중…', device)
            prepare_whisper(device)
        return device

    from .moss import warmup_model
    report(8, 'CPU/GPU 실행 환경 확인 중…')
    device, dtype = device_spec()
    warmup_model(device, dtype, lambda value, label: report(value, label, device))
    return device


def serve(commands, events, cancel, shutdown, read_ack):
    from .runtime import cache_stats, release_audio
    from .speaker_process import SpeakerSession, close_speaker_worker
    from .speaker_update import child as update_speakers
    from .transcription_process import configure_child, transcribe_job

    configure_child()
    prepared_speakers = None
    prepared_key = None
    prepared_device = None

    def prepare_speakers(device):
        nonlocal prepared_speakers
        # Windows bundles CUDA; the Apple Silicon build uses Core ML for ONNX
        # speaker models and Metal for MOSS.
        provider = {'cuda': 'cuda', 'mps': 'coreml', 'mlx': 'coreml'}.get(device, 'cpu')
        if provider == 'cuda' and sys.platform != 'win32':
            provider = 'cpu'
        os.environ['YOHO_SPEAKER_PROVIDER'] = provider
        with SpeakerSession(cancel) as session:
            prepared_speakers = session.submit(None, 2).result()

    try:
        while not shutdown.is_set():
            try:
                command, data = commands.get(timeout=.2)
            except Empty:
                continue
            if command == 'prepare':
                try:
                    if sys.platform == 'darwin' and prepared_key not in (None, data):
                        from .runtime import clear_models
                        clear_models()
                        if prepared_key == 'moss-mlx':
                            from mlx.core import clear_cache
                            clear_cache()
                    prepared_key = None
                    device = prepare_engine(data, lambda value, label, target='':
                                            events.put(('stage', (value, label, target))))
                    if prepared_speakers is None:
                        events.put(('stage', (96, '화자 구분 모델을 준비하는 중…', device)))
                        if data == 'turbo' and device == 'cpu':
                            from .runtime import device_spec
                            prepare_speakers(device_spec()[0])
                        else:
                            prepare_speakers(device)
                    prepared_key, prepared_device = data, device
                    events.put(('ready', {'pid': os.getpid(), 'device': device, 'key': data,
                                         'speaker_device': prepared_speakers,
                                         'model_loads': sum(cache_stats().values())}))
                except Exception as error:
                    events.put(('error', f'{type(error).__name__}: {error}'))
            elif command == 'transcribe':
                config, checkpoint = data
                try:
                    if prepared_speakers is None:
                        from .runtime import device_spec
                        prepare_speakers(device_spec()[0])
                    transcribe_job(config, events, cancel, checkpoint, read_ack=read_ack, report_cache=True,
                                   prepared_device=prepared_device if config['key'] == prepared_key else None)
                except Exception as error:
                    events.put(('error', f'화자 모델을 준비하지 못했습니다: {error} · 저장된 구간은 유지됩니다.'))
                finally:
                    release_audio()
            elif command == 'speakers':
                config, checkpoint = data
                try:
                    if prepared_speakers is None:
                        from .runtime import device_spec
                        prepare_speakers(device_spec()[0])
                    update_speakers(config, events, cancel, checkpoint, resident=True)
                except Exception as error:
                    events.put(('error', f'화자 모델을 준비하지 못했습니다: {error} · 저장된 구간은 유지됩니다.'))
                finally:
                    release_audio()
    finally:
        close_speaker_worker()


class ResidentService:
    """One command at a time, owned by the startup dialog and then the main window."""

    def __init__(self, target=serve):
        self.context = mp.get_context('spawn')
        self.target = target
        self.process = None
        self.prepared_key = None

    def is_prepared(self, key):
        return self.prepared_key == key and self.process is not None and self.process.is_alive()

    def send(self, command, data):
        if self.process is None or not self.process.is_alive():
            self.close(force=True)
            self.commands = self.context.Queue(maxsize=1)
            self.events = self.context.Queue(maxsize=4)
            self.cancel = self.context.Event()
            self.shutdown = self.context.Event()
            self.read_ack = self.context.Event()
            self.process = self.context.Process(target=self.target,
                args=(self.commands, self.events, self.cancel, self.shutdown, self.read_ack))
            self.process.start()
        self.cancel.clear()
        self.commands.put((command, data), timeout=2)

    def close(self, force=False):
        process = self.process
        if process is None:
            return
        self.shutdown.set()
        if process.pid is not None:
            if not force:
                process.join(timeout=3)
            if process.is_alive():
                process.terminate()
                process.join(timeout=3)
            if process.is_alive():
                process.kill()
                process.join(timeout=3)
        for channel in (self.commands, self.events):
            channel.cancel_join_thread()
            channel.close()
        self.process = None
        self.prepared_key = None


class WarmupWorker(QThread):
    stage = Signal(int, str, str)
    ready = Signal(dict)
    error = Signal(str)

    def __init__(self, service, key, parent=None):
        super().__init__(parent)
        self.service = service
        self.key = key

    def run(self):
        try:
            self.service.send('prepare', self.key)
            while not self.isInterruptionRequested():
                try:
                    kind, payload = self.service.events.get(timeout=.1)
                except Empty:
                    if not self.service.process.is_alive():
                        raise RuntimeError(f'모델 준비 프로세스가 종료됐습니다 ({self.service.process.exitcode}).')
                    continue
                if kind == 'stage':
                    self.stage.emit(*(tuple(payload) + ('',) if len(payload) == 2 else payload))
                elif kind == 'ready':
                    if self.isInterruptionRequested():
                        break
                    self.service.prepared_key = self.key
                    self.ready.emit(payload)
                    return
                elif kind == 'error':
                    raise RuntimeError(payload)
        except Exception as error:
            self.error.emit(str(error))
        self.service.close(force=True)
