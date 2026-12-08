"""Keep one isolated inference process alive across sequential GUI jobs."""
import multiprocessing as mp
from queue import Empty, Full

from PySide6.QtCore import QThread, Signal
from .moss_presets import MOSS_AUDIT_PRESETS, MOSS_MLX_PRESETS, MOSS_TORCH_PRESETS
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS


def prepare_engine(key, report):
    from .runtime import device_spec

    if key in MOSS_MLX_PRESETS:
        from .moss_mlx import warmup_model
        warmup_model(report)
        return 'mlx'
    if key in WHISPER_PRESETS:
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
    from .speaker_embedding import ResidentEmbedding

    embedding = ResidentEmbedding()
    try:
        serve_jobs(commands, events, cancel, shutdown, read_ack, embedding)
    finally:
        embedding.close()


def serve_jobs(commands, events, cancel, shutdown, read_ack, embedding):
    from .runtime import cache_stats, release_audio
    from .transcription_process import configure_child, transcribe_job

    configure_child()
    prepared_key = None
    prepared_device = None

    while not shutdown.is_set():
        try:
            command, data = commands.get(timeout=.2)
        except Empty:
            continue
        if command == 'prepare':
            try:
                if data not in (*MOSS_AUDIT_PRESETS, PARALLEL_PRESET):
                    embedding.close()
                same_engine = any(prepared_key in family and data in family for family in (
                    WHISPER_PRESETS, MOSS_MLX_PRESETS, MOSS_TORCH_PRESETS))
                if prepared_key not in (None, data) and not same_engine:
                    from .runtime import clear_models
                    clear_models()
                    if prepared_key in MOSS_MLX_PRESETS:
                        from mlx.core import clear_cache
                        clear_cache()
                prepared_key = None
                device = prepare_engine(data, lambda value, label, target='':
                                        events.put(('stage', (value, label, target))))
                prepared_key, prepared_device = data, device
                events.put(('ready', {'pid': mp.current_process().pid, 'device': device, 'key': data,
                                     'model_loads': sum(cache_stats().values())}))
            except Exception as error:
                events.put(('error', f'{type(error).__name__}: {error}'))
        elif command == 'warm_speaker':
            if prepared_key in (*MOSS_AUDIT_PRESETS, PARALLEL_PRESET):
                embedding.warm(prepared_device)
        elif command == 'transcribe':
            config, checkpoint = data
            try:
                transcribe_job(config, events, cancel, checkpoint, read_ack=read_ack, report_cache=True,
                               embedding=embedding,
                               prepared_device=prepared_device if config['key'] == prepared_key else None)
            finally:
                release_audio()
        else:
            events.put(('error', '별도 화자 모델을 사용하지 않습니다. MOSS에서 전사와 화자 구분을 함께 실행하세요.'))


class ResidentService:
    """One command at a time, owned by the startup dialog and then the main window."""

    def __init__(self, target=serve):
        self.context = mp.get_context('spawn')
        self.target = target
        self.process = None
        self.prepared_key = None
        self.prepared_device = None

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

    def prewarm_speaker(self):
        if self.prepared_key not in (*MOSS_AUDIT_PRESETS, PARALLEL_PRESET) or not self.is_prepared(self.prepared_key):
            return
        try:
            self.commands.put_nowait(('warm_speaker', None))
        except Full:
            pass  # The first split job can start the model on demand.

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
        self.prepared_device = None


class WarmupWorker(QThread):
    stage = Signal(int, str, str)
    ready = Signal(dict)
    error = Signal(str)

    def __init__(self, service, key, parent=None):
        super().__init__(parent)
        self.service = service
        self.key = key

    def run(self):
        from .process_bootstrap import BOOTSTRAP_DENIED

        try:
            self.service.send('prepare', self.key)
            retried = False
            while not self.isInterruptionRequested():
                try:
                    kind, payload = self.service.events.get(timeout=.1)
                except Empty:
                    if not self.service.process.is_alive():
                        if not retried and self.service.process.exitcode == BOOTSTRAP_DENIED:
                            retried = True
                            self.service.send('prepare', self.key)
                            continue
                        raise RuntimeError(f'모델 준비 프로세스가 종료됐습니다 ({self.service.process.exitcode}).')
                    continue
                if kind == 'stage':
                    self.stage.emit(*(tuple(payload) + ('',) if len(payload) == 2 else payload))
                elif kind == 'ready':
                    if self.isInterruptionRequested():
                        break
                    self.service.prepared_key = self.key
                    self.service.prepared_device = payload.get('device')
                    self.ready.emit(payload)
                    return
                elif kind == 'error':
                    raise RuntimeError(payload)
        except Exception as error:
            self.error.emit(str(error))
        self.service.close(force=True)
