"""Extract local voice vectors from short clips in one low-priority process."""
from base64 import b64decode, b64encode
import multiprocessing as mp
import os
from queue import Empty

import numpy as np


RATE = 16000
DIMENSIONS = 512


def unit(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-9)


def pack(vector):
    return b64encode(np.asarray(vector, dtype='<f4').tobytes()).decode('ascii')


def unpack(value):
    vector = np.frombuffer(b64decode(value, validate=True), dtype='<f4')
    if vector.shape != (DIMENSIONS,) or not np.isfinite(vector).all() or np.linalg.norm(vector) < .9:
        raise ValueError('저장된 화자 벡터를 읽을 수 없습니다.')
    return vector


def extractor(model, threads):
    import sherpa_onnx
    config = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=threads, provider='cpu')
    result = sherpa_onnx.SpeakerEmbeddingExtractor(config)
    if result.dim != DIMENSIONS:
        raise ValueError('지원하지 않는 화자 임베딩 모델입니다.')
    return result


def embed(model, samples):
    stream = model.create_stream()
    stream.accept_waveform(RATE, samples)
    stream.input_finished()
    if not model.is_ready(stream):
        return None
    vector = np.asarray(model.compute(stream), dtype=np.float32)
    return pack(unit(vector)) if np.isfinite(vector).all() and np.linalg.norm(vector) > 0 else None


def _work(model, threads, commands, replies, started):
    started.set()
    from .transcription_process import configure_child
    configure_child()
    try:
        if os.name == 'nt':
            import ctypes
            kernel = ctypes.windll.kernel32
            kernel.GetCurrentProcess.restype = ctypes.c_void_p
            kernel.SetPriorityClass.argtypes = (ctypes.c_void_p, ctypes.c_uint32)
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x4000)  # BELOW_NORMAL_PRIORITY_CLASS
        elif hasattr(os, 'nice'):
            os.nice(8)
    except OSError:
        pass
    try:
        encoder = extractor(model, threads)
        while (task := commands.get()) is not None:
            vectors = {label: [value for clip in clips if (value := embed(encoder, clip)) is not None]
                       for label, clips in task.items()}
            replies.put((True, vectors))
    except (OSError, RuntimeError, ValueError, ImportError) as error:
        replies.put((False, type(error).__name__))


class EmbeddingWorker:
    def __init__(self, model, threads):
        context = mp.get_context('spawn')
        self.commands, self.replies = context.Queue(1), context.Queue(1)
        self.started = context.Event()
        self.process = context.Process(target=_work, args=(model, threads, self.commands, self.replies, self.started))
        self.process.start()

    def submit(self, clips):
        self.commands.put_nowait(clips)

    def result(self, timeout=0):
        try:
            ok, value = self.replies.get(timeout=timeout)
        except Empty:
            if not self.process.is_alive():
                from .process_bootstrap import BOOTSTRAP_DENIED
                if self.process.exitcode == BOOTSTRAP_DENIED:
                    raise SpeakerBootstrapError('Windows에서 화자 점검을 시작할 수 없습니다.') from None
                raise RuntimeError('화자 벡터 작업이 종료되었습니다.')
            return None
        if not ok:
            raise RuntimeError(f'화자 벡터 추출에 실패했습니다 ({value}).')
        return value

    def close(self):
        if self.process.is_alive() and not self.started.is_set():
            self.started.wait(.75)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(.5)
            if self.process.is_alive():
                self.process.kill()
        self.process.join(1)
        for channel in (self.commands, self.replies):
            channel.cancel_join_thread()
            channel.close()


class SpeakerBootstrapError(RuntimeError):
    pass


class ResidentEmbedding:
    """Start ER without waiting for ONNX to load and reuse it between jobs."""

    def __init__(self):
        self.worker = None
        self.starts = 0
        self.submissions = 0

    def prepare(self, model, threads):
        if self.worker is None or not self.worker.process.is_alive():
            self.close()
            self.worker = EmbeddingWorker(model, threads)
            self.starts += 1
        return self.worker

    def warm(self, device):
        from .diarization import model_path

        model = model_path() / 'embedding.onnx'
        if model.is_file():
            try:
                self.prepare(model, 1 if device == 'cpu' else 2)
            except (OSError, RuntimeError, ValueError):
                pass

    def close(self):
        if self.worker is not None:
            self.worker.close()
            self.worker = None
