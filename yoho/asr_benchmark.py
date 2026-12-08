"""Profile offline transcription with a strict execution-device check."""
import argparse
from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import time
import re

from . import __version__
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS
from .domain import atomic_write
from .moss_presets import MOSS_MLX_PRESETS, MOSS_PRESETS, MOSS_TORCH_PRESETS


def hardware_name(backend, torch):
    if backend == 'cuda':
        return torch.cuda.get_device_name(0)
    if platform.system() == 'Darwin':
        try:
            return subprocess.check_output(
                ['/usr/sbin/sysctl', '-n', 'machdep.cpu.brand_string'], text=True, timeout=3
            ).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return platform.processor() or platform.machine()


def run(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('audio', type=Path)
    parser.add_argument('report', type=Path)
    parser.add_argument('--device', choices=['auto', 'cpu', 'mps', 'mlx', 'cuda'], required=True)
    parser.add_argument('--export-txt', type=Path, help='Save the completed counseling transcript')
    parser.add_argument('--model', choices=[*MOSS_PRESETS, *WHISPER_PRESETS], default='moss')
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument('--compare-cpu', action='store_true')
    comparison.add_argument('--compare-mps', action='store_true')
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--runs', type=int, choices=[1, 2], default=2)
    parser.add_argument('--speaker-provider', choices=['cpu', 'cuda', 'coreml'], default='cpu')
    parser.add_argument('--speaker-policy', choices=['fixed', 'hint'])
    parser.add_argument('--language', choices=['en', 'ko'], default='en')
    args = parser.parse_args(argv)
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    # A separate worker launched via spawn imports the package's offline defaults.
    # The inference process also rejects outbound socket calls directly.
    def offline(*_args, **_kwargs):
        raise RuntimeError('Network disabled in the benchmark')

    socket.socket.connect = offline
    socket.create_connection = offline
    result = {'ok': False, 'version': __version__, 'model': args.model, 'requested_device': args.device}
    device = args.device
    try:
        with args.audio.open('rb') as audio:
            result['audio_sha256'] = hashlib.file_digest(audio, 'sha256').hexdigest()
        baseline = None
        if args.compare_cpu or args.compare_mps:
            from .speaker_process import close_speaker_worker
            from .runtime import clear_models
            baseline_device = 'mps' if args.compare_mps else 'cpu'
            baseline_key = 'moss' if args.model == 'moss-mlx' else args.model
            device = baseline_device
            baseline, baseline_doc = measure(args, baseline_device, baseline_key)
            close_speaker_worker()
            clear_models()
        device = args.device
        acceleration, gpu_doc = measure(args, args.device)
        if args.export_txt:
            gpu_doc.export_counseling(args.export_txt)
            if not args.export_txt.read_text(encoding='utf-8-sig').strip():
                raise RuntimeError('Empty transcript export')
        result.update(acceleration, ok=True)
        if baseline:
            def dialogue(doc):
                return re.sub(r'[^\w]+', '', ' '.join(s.text for s in doc.segments).casefold())

            original, accelerated = dialogue(baseline_doc), dialogue(gpu_doc)
            similarity = SequenceMatcher(None, original, accelerated, autojunk=False).ratio()
            result[baseline_device] = baseline
            result['comparison'] = {
                'elapsed_speedup': round(baseline['runs'][-1]['total_s'] / acceleration['runs'][-1]['total_s'], 3),
                'asr_speedup': round(baseline['runs'][-1]['stages_s']['asr_decode'] /
                                     acceleration['runs'][-1]['stages_s']['asr_decode'], 3),
                'normalized_text_similarity': round(similarity, 4),
                'same_speaker_count': baseline_doc.detected_speakers == gpu_doc.detected_speakers,
                'same_language': baseline_doc.language == gpu_doc.language,
            }
            if args.reference:
                tokens = normalized_characters if args.language == 'ko' else normalized_words
                expected = tokens(args.reference.read_text(encoding='utf-8'))
                unit = 'character' if args.language == 'ko' else 'word'
                for label, doc in ((baseline_device, baseline_doc), ('gpu', gpu_doc)):
                    recognized = tokens(' '.join(segment.text for segment in doc.segments))
                    result['comparison'][f'{label}_{unit}_errors'] = edit_distance(expected, recognized)
                result['comparison']['reference_units'] = len(expected)
    except Exception as error:
        result['error'] = f'{type(error).__name__}: {error}'
        result['failed_device'] = device
        if getattr(error, '__notes__', None):
            result['details'] = error.__notes__
    atomic_write(args.report, json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 1


def normalized_words(text):
    return re.sub(r'[^\w\s]+', '', text.casefold()).split()


def normalized_characters(text):
    return re.sub(r'[^\w]+', '', text.casefold())


def edit_distance(reference, recognized):
    previous = list(range(len(recognized) + 1))
    for i, source in enumerate(reference, 1):
        row = [i]
        for j, target in enumerate(recognized, 1):
            row.append(min(previous[j] + 1, row[-1] + 1, previous[j - 1] + (source != target)))
        previous = row
    return previous[-1]


def measure(args, device, key=None):
    key = key or args.model
    os.environ['YOHO_DEVICE'] = device
    os.environ['YOHO_SPEAKER_PROVIDER'] = args.speaker_provider
    started = time.perf_counter()
    import torch
    from .engine import MODEL_REVISION as whisper_revision, transcribe_session
    from .moss import MODEL_REVISION as moss_revision
    from .runtime import device_spec
    from .whisper_backend import preferred_device

    if key in MOSS_MLX_PRESETS:
        from .moss_mlx import MODEL_REVISION as revision
        import mlx.core as mx
        actual, dtype = ('mlx' if mx.metal.is_available() else 'unavailable'), 'int8 decoder / bf16 audio'
    elif key in MOSS_TORCH_PRESETS:
        actual, dtype = device_spec()
        revision = moss_revision
    else:
        actual = preferred_device()
        dtype = {'cuda': 'int8_float16', 'cpu': 'int8', 'mps': 'float16'}[actual]
        revision = whisper_revision
    if device != 'auto' and actual != device:
        raise RuntimeError(f'Requested {device}, but this environment selected {actual}')
    initialization = time.perf_counter() - started
    data = dict(device=actual, dtype=str(dtype), hardware=hardware_name(actual, torch),
                platform=platform.platform(), torch=torch.__version__,
                model_revision=revision,
                language=args.language, speaker_provider=args.speaker_provider,
                speakers=2, initialization_s=round(initialization, 3), runs=[])
    for name in ('cold', 'warm')[:args.runs]:
        first_row = None
        stages = defaultdict(float)
        calls = defaultdict(int)
        backends = {}
        started = time.perf_counter()

        def partial(doc):
            nonlocal first_row
            if doc.segments and first_row is None:
                first_row = time.perf_counter() - started

        def profile(name, elapsed):
            stages[name] += elapsed
            calls[name] += 1

        def execution(phase, model, device):
            backends[phase] = {'model': model, 'device': device}

        doc = transcribe_session(args.audio, key=key, language=args.language, num_speakers=2,
                                 expressions=False, partial=partial, profile=profile, execution=execution,
                                 whisper_device=actual if key in WHISPER_PRESETS and device != 'auto' else None,
                                 speaker_policy=args.speaker_policy or ('hint' if key == PARALLEL_PRESET else None))
        elapsed = time.perf_counter() - started
        duration = doc.resume_data.get('duration', 0)
        if first_row is None or not duration or not doc.resume_data.get('complete'):
            raise RuntimeError('Benchmark needs a completed transcript with spoken audio')
        if backends.get('asr', {}).get('device') != actual:
            raise RuntimeError(f'ASR execution did not confirm {actual}')
        data['runs'].append({'run': name, 'first_rows_s': round(first_row, 3), 'total_s': round(elapsed, 3),
                     'audio_s': duration, 'audio_seconds_per_second': round(duration / elapsed, 3),
                     'rows': len(doc.segments), 'detected_speakers': doc.detected_speakers,
                     'speaker_policy': doc.resume_data.get('signature', {}).get('speaker_policy', 'fixed'),
                     'window_count': len(doc.resume_data.get('windows', ())),
                     'window_revision': doc.resume_data.get('window_revision', 0),
                     'decode_calls': calls['asr_decode'], 'last_timestamp_s': max(row.end for row in doc.segments),
                     'unspecified_rows': sum(row.speaker == '미지정' for row in doc.segments),
                     'wpe_provisional_count': doc.resume_data.get('wpe_provisional_count'),
                     'parallel_speaker_report': doc.resume_data.get('parallel_speaker_report'),
                     'used_window_recovery': '구간 복구' in doc.model,
                     'backends': backends, 'stages_s': {key: round(value, 4) for key, value in stages.items()}})
    return data, doc
