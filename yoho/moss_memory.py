"""Estimate a safe whole-context input from the device's current headroom."""
import math


CONTEXT_TOKENS = 131_072
AUDIO_TOKENS_PER_SECOND = 12.5
TIMESTAMP_TOKENS_PER_SECOND = 1.0
# Allow for timestamps, speaker tags and dense speech in the generated transcript.
OUTPUT_TOKENS_PER_SECOND = 12
PROMPT_ALLOWANCE = 1024
OVERLAP_SECONDS = 24
MOSS_ONLY_OVERLAP_SECONDS = 60
MIN_WINDOW_SECONDS = 15
MIB = 1024**2
MEMORY_RETRY_FRACTION = .85


def generation_budget(seconds):
    audio_tokens = math.ceil(seconds * (AUDIO_TOKENS_PER_SECOND + TIMESTAMP_TOKENS_PER_SECOND))
    return min(CONTEXT_TOKENS - audio_tokens - PROMPT_ALLOWANCE,
               max(512, math.ceil(seconds * OUTPUT_TOKENS_PER_SECOND) + 256))


def available_bytes(device):
    import psutil

    if device == 'cuda':
        import torch
        free, _ = torch.cuda.mem_get_info()
        reserved = torch.cuda.memory_reserved() - torch.cuda.memory_allocated()
        return free + max(0, reserved)
    available = psutil.virtual_memory().available
    if device == 'mlx':
        import mlx.core as mx
        limit = mx.device_info()['max_recommended_working_set_size']
        return min(available, max(0, limit - mx.get_active_memory()))
    if device == 'mps':
        import torch
        limit = torch.mps.recommended_max_memory() - torch.mps.driver_allocated_memory()
        return min(available, max(0, limit))
    return available


def estimate_window(free, cache_bytes, policy, device='mlx'):
    # A cache token has keys and values for all 28 layers, eight KV heads,
    # and 128 dimensions per head. Weights are already loaded when sampled.
    per_token = 2 * 28 * 8 * 128 * cache_bytes
    tokens_per_second = AUDIO_TOKENS_PER_SECOND + TIMESTAMP_TOKENS_PER_SECOND + OUTPUT_TOKENS_PER_SECOND
    fraction, reserve = (.82, 768 * MIB) if policy == 'maximum' else (.60, 1280 * MIB)
    # On smaller unified-memory devices, keep a share of the remaining memory
    # free instead of making the desktop reserve larger than the whole budget.
    reserve = min(reserve, free // 4)
    budget = free * fraction - reserve - PROMPT_ALLOWANCE * per_token
    if budget <= 0:
        return 0
    linear = per_token * tokens_per_second
    if device == 'mlx':
        return math.floor(budget / linear)
    # Torch can materialize one float32 attention score per input-token pair
    # and query head. On a 10 GiB RTX 3080 this was an 8.46 GiB allocation
    # for 15 minutes, before the generated transcript used any cache space.
    quadratic = 16 * 4 * (AUDIO_TOKENS_PER_SECOND + TIMESTAMP_TOKENS_PER_SECOND)**2
    return math.floor(2 * budget / (linear + math.sqrt(linear**2 + 4 * quadratic * budget)))


def plan_windows(duration, maximum, *, solo=False, prior_audio=False, overlap=True, prefer_first=False):
    context_limit = (CONTEXT_TOKENS - 2 * PROMPT_ALLOWANCE) / (
        AUDIO_TOKENS_PER_SECOND + TIMESTAMP_TOKENS_PER_SECOND + OUTPUT_TOKENS_PER_SECOND)
    maximum = min(maximum, 90 * 60, context_limit)
    if maximum < min(duration, MIN_WINDOW_SECONDS):
        raise MemoryError('전사에 필요한 여유 메모리가 부족합니다. 다른 앱을 닫은 뒤 다시 시도하세요.')
    preceding = overlap_length(duration, solo=solo) if prior_audio and overlap else 0
    if duration + preceding <= maximum:
        return [[0.0, duration]]
    if overlap:
        # Reserve enough context for a window that follows already processed audio.
        owned = max(maximum - MOSS_ONLY_OVERLAP_SECONDS, maximum / 2) if solo else max(
            maximum - OVERLAP_SECONDS, maximum / 1.25)
    else:
        owned = maximum
    if prefer_first:
        first = owned if prior_audio else maximum
        if first < duration:
            remainder = plan_windows(duration - first, maximum, solo=solo, prior_audio=True, overlap=overlap)
            return [[0.0, first], *[[first + start, first + end] for start, end in remainder]]
    count = math.ceil(duration / owned)
    return [[duration * i / count, duration * (i + 1) / count] for i in range(count)]


def overlap_length(length, *, solo=False):
    return min(MOSS_ONLY_OVERLAP_SECONDS, length) if solo else min(OVERLAP_SECONDS, length / 4)


def out_of_memory(error):
    if isinstance(error, MemoryError):
        return True
    detail = str(error).casefold()
    markers = ('out of memory', 'insufficient memory', 'failed to allocate', 'cannot allocate memory',
               'exceeded the memory limit', 'maximum allowed memory',
               'memory allocation failed', 'allocation exceeds', 'allocator limit')
    return any(marker in detail for marker in markers)


def release_scratch(device):
    import gc
    gc.collect()
    if device == 'mlx':
        import mlx.core as mx
        mx.clear_cache()
    elif device == 'cuda':
        import torch
        torch.cuda.empty_cache()
    elif device == 'mps':
        import torch
        torch.mps.empty_cache()
