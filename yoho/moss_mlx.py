"""Local Apple GPU implementation of the same MOSS window decoder."""
import json
import platform
import sys


KEY = 'moss-mlx'
MODEL_REPO = 'Maxkuo/MOSS-Transcribe-Diarize-mlx-q8'
MODEL_REVISION = '395eb8ac8b47a61c3a91a6e883a19ef4ab064c2c'
FILES = ('config.json', 'model.safetensors', 'tokenizer.json', 'tokenizer_config.json',
         'preprocessor_config.json', 'chat_template.jinja')


def model_path():
    from .engine import model_root
    return model_root() / KEY


def ready():
    path = model_path()
    try:
        manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        return (manifest['repo'] == MODEL_REPO and manifest['revision'] == MODEL_REVISION
                and all((path / name).stat().st_size == manifest['files'][name]['size'] for name in FILES))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def offered():
    return sys.platform == 'darwin' and platform.machine() == 'arm64' and ready()


def prepare_model(report=lambda *_: None):
    if not offered():
        raise RuntimeError('동봉된 Apple Silicon용 MOSS 모델을 확인할 수 없습니다.')
    import mlx.core as mx
    if not mx.metal.is_available():
        raise RuntimeError('Apple GPU를 사용할 수 없습니다. 설정에서 MOSS 호환 모델을 선택하세요.')
    from mlx_audio.stt.utils import load_model
    from .runtime import cached_model

    def load():
        report(-1, 'MOSS 가중치를 Apple GPU 메모리에 올리는 중…', 'mlx')
        mx.set_default_device(mx.gpu)
        mx.set_cache_limit(256 * 1024**2)
        return load_model(model_path(), strict=True)

    return cached_model((KEY, MODEL_REVISION), load)


def decode(model, samples, prompt, cancel=None, limit=4096, *, draft=None):
    from .engine import check_cancel
    from .transcription_recovery import WindowOutputError

    tokens = []
    with_tokens = model.stream_generate(samples, prompt=prompt, max_tokens=limit)
    try:
        for token, _ in with_tokens:
            if cancel is not None:
                check_cancel(cancel)
            tokens.append(int(token))
            if draft is not None and draft.due():
                draft(model._tokenizer.decode(tokens, skip_special_tokens=True))
    finally:
        with_tokens.close()
    if cancel is not None and len(tokens) >= limit:
        raise WindowOutputError('정밀 분석 결과가 길이 제한에 도달했습니다.')
    return model._tokenizer.decode(tokens, skip_special_tokens=True)


def warmup_model(report):
    import numpy as np
    from .moss import transcription_prompt

    model = prepare_model(report)
    report(-1, '첫 음성 연산을 준비하는 중…', 'mlx')
    decode(model, np.zeros(16000, dtype=np.float32), transcription_prompt('ko', 2), limit=2)
