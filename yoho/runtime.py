"""One reusable model instance per role; automatic CUDA/CPU execution."""
from threading import RLock
import os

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


def device_spec():
    import torch
    # Explicit CPU mode is useful for regression checks and unsupported machines.
    if os.environ.get("YOHO_DEVICE", "auto") != "cpu":
        try:
            # Bundled PyTorch cu128 binaries target Turing (7.5) and newer.
            if torch.cuda.is_available() and torch.cuda.get_device_capability()>=(7,5):
                return "cuda", torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        except (RuntimeError,AssertionError):
            pass
    return "cpu", torch.float32


def cached_model(role, factory):
    with _lock:
        if role not in _models:
            _models[role] = factory()
            _loads[role] = _loads.get(role, 0) + 1
        return _models[role]


def cache_stats():
    with _lock:
        return dict(_loads)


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


def move_inputs(inputs, device, dtype):
    """Only floating tensors change precision; IDs and masks retain integer types."""
    return {key: value.to(device=device, dtype=dtype) if value.is_floating_point()
            else value.to(device=device) for key, value in inputs.items()}
