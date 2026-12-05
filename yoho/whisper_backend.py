"""Offline Whisper engines selected independently of the speaker provider."""
from importlib.util import find_spec
import os
from pathlib import Path
import platform
import sys

PARALLEL_PRESET = 'turbo-er'
WPE_PRESET = 'turbo-pyannote-er'
WHISPER_PRESETS = ('turbo', PARALLEL_PRESET, WPE_PRESET)


def parallel_preset_available():
    folder = cuda_libraries()
    return bool(sys.platform == 'win32' and folder and (folder / 'torch_cuda.dll').is_file())


class WhisperAcceleratorError(RuntimeError):
    def __init__(self, message, device):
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
        from .engine import model_root
        enabled = (model_root() / 'whisper-metal-enabled').is_file() or (
            not getattr(sys, 'frozen', False) and os.environ.get('YOHO_MAC_WHISPER_METAL') == '1')
        if enabled:
            import ctranslate2
            try:
                if 'float16' in ctranslate2.get_supported_compute_types('mps'):
                    return 'mps'
            except (ValueError, RuntimeError):
                pass
    return 'cpu'


def load(device):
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
                        compute_type={'cpu': 'int8', 'cuda': 'int8_float16', 'mps': 'float16'}[device],
                        cpu_threads=min(8, os.cpu_count() or 4), local_files_only=True)


def segments(model, device, samples, language, hotwords, cancel):
    from .engine import Cancelled, check_cancel
    try:
        check_cancel(cancel)
        rows, info = model.transcribe(samples, language=language or None,
            beam_size=5, vad_filter=True, vad_parameters={'min_silence_duration_ms': 400},
            word_timestamps=True, condition_on_previous_text=False, hotwords=hotwords or None)
        for row in rows:
            yield row, info.language
    except Cancelled:
        raise
    except (OSError, ImportError, RuntimeError, MemoryError, IndexError) as error:
        if device == 'cpu':
            raise
        raise WhisperAcceleratorError(str(error), device) from error


def release_accelerator(device):
    from .runtime import forget_model
    forget_model(('whisper', device))
