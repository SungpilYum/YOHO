"""One reusable model instance per role; automatic CUDA, Metal or CPU execution."""
from contextlib import contextmanager
from threading import RLock
import os
import platform
import sys

_lock = RLock()
_models = {}
_loads = {}
_audio = {}


def load_audio(path):
    from pathlib import Path
    from faster_whisper.audio import decode_audio
    path = Path(path).resolve()
    stat = path.stat()
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    with _lock:
        if key not in _audio:
            samples = decode_audio(str(path), sampling_rate=16000)
            _audio.clear()
            _audio[key] = samples
        return _audio[key]


def device_spec(*, allow_mps=True):
    import torch
    requested = os.environ.get("YOHO_DEVICE", "auto")
    if requested in ("auto", "cuda"):
        try:
            # Bundled PyTorch cu128 binaries target Turing (7.5) and newer.
            if torch.cuda.is_available() and torch.cuda.get_device_capability()>=(7,5):
                return "cuda", torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        except (RuntimeError,AssertionError):
            pass
    if requested in ("auto", "mps") and allow_mps and sys.platform == "darwin" and platform.machine() == "arm64":
        if torch.backends.mps.is_available():
            # Keep the pinned model's native precision and avoid FP32 weight expansion.
            return "mps", torch.bfloat16
    return "cpu", torch.float32


class MPSExecutionError(RuntimeError):
    """Metal inference failed on an operation or allocation that CPU can retry."""


@contextmanager
def accelerator_call(device):
    try:
        yield
    except (RuntimeError, MemoryError, TypeError) as error:
        detail = str(error).lower()
        if device == "mps" and (
            isinstance(error, (NotImplementedError, MemoryError))
            or any(marker in detail for marker in ("mps", "metal", "out of memory", "bfloat16"))
        ):
            raise MPSExecutionError(str(error)) from error
        raise


def cached_model(role, factory):
    with _lock:
        if role not in _models:
            _models[role] = factory()
            _loads[role] = _loads.get(role, 0) + 1
        return _models[role]


def cache_stats():
    with _lock:
        return dict(_loads)


def forget_model(role):
    with _lock:
        _models.pop(role, None)


def release_audio():
    with _lock:
        _audio.clear()


def clear_models():
    with _lock:
        _models.clear()
        _loads.clear()
        _audio.clear()
    import gc
    gc.collect()
    import torch
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    if torch.backends.mps.is_available():
        torch.mps.empty_cache()


def move_inputs(inputs, device, dtype):
    """Only floating tensors change precision; IDs and masks retain integer types."""
    return {key: value.to(device=device, dtype=dtype) if value.is_floating_point()
            else value.to(device=device) for key, value in inputs.items()}
