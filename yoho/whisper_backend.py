"""Offline Whisper engines selected independently of the speaker provider."""
from importlib.util import find_spec
import os
from pathlib import Path
import platform
import sys
from types import SimpleNamespace


class WhisperAcceleratorError(RuntimeError):
    def __init__(self, message, device='mlx'):
        super().__init__(message)
        self.device = device


def cuda_libraries():
    override = os.environ.get('YOHO_WHISPER_CUDA_DLL_DIR')
    if override:
        return Path(override)
    if getattr(sys, 'frozen', False):
        return Path(sys._MEIPASS) / 'torch' / 'lib'
    torch = find_spec('torch')
    return Path(torch.origin).parent / 'lib' if torch and torch.origin else None


def preferred_device():
    requested = os.environ.get('YOHO_DEVICE', 'auto')
    if sys.platform == 'win32' and requested in ('auto', 'cuda'):
        folder = cuda_libraries()
        if folder and all((folder / name).is_file() for name in ('cublas64_12.dll', 'cudnn64_9.dll')):
            import ctranslate2
            try:
                if ctranslate2.get_cuda_device_count() and 'int8_float16' in ctranslate2.get_supported_compute_types('cuda'):
                    return 'cuda'
            except RuntimeError:
                pass
    if sys.platform == 'darwin' and platform.machine() == 'arm64' and requested in ('auto', 'mps'):
        if mlx_path() and find_spec('mlx_whisper'):
            try:
                import mlx.core as mx
                if mx.metal.is_available():
                    return 'mlx'
            except (ImportError, OSError, RuntimeError):
                pass
    return 'cpu'


def mlx_path():
    from .engine import model_root
    path = model_root() / 'turbo-mlx'
    weights = path / 'weights.safetensors'
    if weights.is_file() and weights.stat().st_size == 1613977612 and (path / 'config.json').is_file():
        return path
    return None


def load(device):
    if device == 'mlx':
        return MetalWhisper()
    from faster_whisper import WhisperModel
    from .engine import model_path, ready

    if not ready('turbo'):
        raise ValueError('동봉된 Whisper 모델을 읽을 수 없습니다.')
    if device == 'cuda':
        # CTranslate2 opens these DLLs by name when the first audio is encoded.
        libraries = str(cuda_libraries())
        entries = os.environ.get('PATH', '').split(os.pathsep)
        if libraries not in entries:
            os.environ['PATH'] = os.pathsep.join([libraries, *entries])
    return WhisperModel(str(model_path('turbo')), device=device,
                        compute_type='int8_float16' if device == 'cuda' else 'int8',
                        cpu_threads=min(8, os.cpu_count() or 4), local_files_only=True)


class MetalWhisper:
    def __init__(self):
        import mlx.core as mx
        from mlx_whisper.transcribe import ModelHolder

        path = mlx_path()
        if path is None or not mx.metal.is_available():
            raise WhisperAcceleratorError('Apple Metal과 동봉된 Whisper MLX 모델이 필요합니다.')
        self.path = str(path)
        with mx.stream(mx.default_stream(mx.gpu)):
            ModelHolder.get_model(self.path, mx.float16)

    def decode(self, samples, language, hotwords):
        import mlx.core as mx
        from mlx_whisper import transcribe

        with mx.stream(mx.default_stream(mx.gpu)):
            return transcribe(samples, path_or_hf_repo=self.path, language=language or None,
                              initial_prompt=hotwords or None, word_timestamps=True,
                              temperature=0.0, condition_on_previous_text=False, verbose=None)

    def segments(self, samples, language, hotwords, cancel):
        from .engine import check_cancel
        # Bound the native call so completed text can be saved and cancellation can take effect
        # between windows. A small overlap allows the decoder to see boundary words.
        import numpy as np
        from faster_whisper.vad import VadOptions, get_speech_timestamps

        speech = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=400))
        length = len(samples) / 16000
        for left in range(0, len(samples), 25 * 16000):
            check_cancel(cancel)
            right = min(len(samples), left + 25 * 16000)
            if not any(interval['start'] < right and interval['end'] > left for interval in speech):
                continue
            start = max(0, left - 16000)
            audio = np.ascontiguousarray(samples[start:min(len(samples), right + 16000)])
            data = self.decode(audio, language, hotwords)
            language = data['language']
            for item in data['segments']:
                words = []
                for word in item.get('words', []):
                    a = word['start'] + start / 16000
                    b = min(length, word['end'] + start / 16000)
                    if left / 16000 <= (a + b) / 2 < right / 16000:
                        words.append(SimpleNamespace(start=a, end=b, word=word['word']))
                if words:
                    yield SimpleNamespace(start=words[0].start, end=words[-1].end,
                                          text=''.join(word.word for word in words), words=words), language


def segments(model, device, samples, language, hotwords, cancel):
    from .engine import Cancelled
    try:
        if device == 'mlx':
            yield from model.segments(samples, language, hotwords, cancel)
        else:
            rows, info = model.transcribe(samples, language=language or None,
                beam_size=5, vad_filter=True, vad_parameters={'min_silence_duration_ms': 400},
                word_timestamps=True, condition_on_previous_text=False, hotwords=hotwords or None)
            for row in rows:
                yield row, info.language
    except Cancelled:
        raise
    except (OSError, ImportError, RuntimeError, MemoryError) as error:
        if device == 'cpu':
            raise
        raise WhisperAcceleratorError(str(error), device) from error


def release_accelerator(device):
    from .runtime import forget_model
    forget_model(('whisper', device))
    if device == 'mlx' and 'mlx_whisper.transcribe' in sys.modules:
        from mlx_whisper.transcribe import ModelHolder
        import mlx.core as mx

        ModelHolder.model = ModelHolder.model_path = None
        mx.clear_cache()
