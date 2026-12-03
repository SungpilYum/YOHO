"""Compare offline MOSS runs with a strict device requirement."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import time

from . import __version__
from .domain import atomic_write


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
    parser.add_argument('--device', choices=['cpu', 'mps', 'cuda'], required=True)
    parser.add_argument('--language', choices=['en', 'ko'], default='en')
    args = parser.parse_args(argv)
    os.environ['YOHO_DEVICE'] = args.device
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    # A separate worker launched via spawn imports the package's offline defaults.
    # The inference process also rejects outbound socket calls directly.
    def offline(*_args, **_kwargs):
        raise RuntimeError('Network disabled in the benchmark')

    socket.socket.connect = offline
    socket.create_connection = offline
    result = {'ok': False, 'version': __version__, 'requested_device': args.device}
    try:
        started = time.perf_counter()
        import torch
        from .engine import transcribe_session
        from .moss import MODEL_REVISION
        from .runtime import device_spec

        device, dtype = device_spec()
        initialization = time.perf_counter() - started
        result.update(device=device, dtype=str(dtype), hardware=hardware_name(device, torch),
                      platform=platform.platform(), torch=torch.__version__, model_revision=MODEL_REVISION,
                      language=args.language, speakers=2, initialization_s=round(initialization, 3))
        if device != args.device:
            raise RuntimeError(f'Requested {args.device}, but this environment selected {device}')
        with args.audio.open('rb') as audio:
            result['audio_sha256'] = hashlib.file_digest(audio, 'sha256').hexdigest()
        runs = []
        for name in ('cold', 'warm'):
            first_row = None
            started = time.perf_counter()

            def partial(doc):
                nonlocal first_row
                if doc.segments and first_row is None:
                    first_row = time.perf_counter() - started

            doc = transcribe_session(args.audio, key='moss', language=args.language, num_speakers=2,
                                     expressions=False, partial=partial)
            elapsed = time.perf_counter() - started
            duration = doc.resume_data.get('duration', 0)
            if first_row is None or not duration or not doc.resume_data.get('complete'):
                raise RuntimeError('Benchmark needs a completed transcript with spoken audio')
            runs.append({'run': name, 'first_rows_s': round(first_row, 3), 'total_s': round(elapsed, 3),
                         'audio_s': duration, 'audio_seconds_per_second': round(duration / elapsed, 3),
                         'rows': len(doc.segments), 'detected_speakers': doc.detected_speakers,
                         'used_window_recovery': '구간 복구' in doc.model})
        result.update(ok=True, runs=runs)
    except Exception as error:
        result['error'] = f'{type(error).__name__}: {error}'
    atomic_write(args.report, json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result['ok'] else 1
