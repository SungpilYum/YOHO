"""Pinned, bundled ASR model. No runtime downloads or external cache lookup."""
from dataclasses import dataclass
from pathlib import Path
import os
from threading import Event
import sys
import json
from time import perf_counter
from .domain import Segment, Transcript
from .moss_presets import MOSS_PRESETS
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS, WPE_PRESET

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_OFFLINE"] = "1"


@dataclass(frozen=True)
class ModelSpec:
    label: str
    repo: str
    engine: str


MODEL_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
MODEL_REPO = "dropbox-dash/faster-whisper-large-v3-turbo"
MODELS = {"turbo": ModelSpec("Whisper large-v3-turbo", MODEL_REPO, "whisper")}
MODEL_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.json", "preprocessor_config.json")


def model_root() -> Path:
    # Frozen apps use their own installation; source runs use the repository.
    base = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return base / "models"


def model_path(key: str = "turbo") -> Path:
    if key != "turbo":
        raise ValueError("이 버전은 동봉된 Whisper large-v3-turbo 모델만 사용합니다.")
    return model_root() / "turbo"


def ready(key: str = "turbo") -> bool:
    p = model_path(key)
    try:
        manifest = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        return (manifest["repo"] == MODEL_REPO and manifest["revision"] == MODEL_REVISION
                and all((p / name).is_file() and (p / name).stat().st_size == manifest["files"][name]["size"]
                        for name in MODEL_FILES))
    except (OSError, ValueError, KeyError, TypeError):
        return False


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event):
    if cancel.is_set():
        raise Cancelled("변환을 취소했습니다.")


def transcribe_session(audio, expressions=False, status=lambda _: None, progress=lambda _: None,
                       cancel=None, partial=lambda _: None, **kwargs):
    """Keep original ASR intact; run expression analysis only after ASR returns."""
    cancel = cancel or Event()
    doc = transcribe(audio, status=status, progress=lambda p: progress(round(p * .65) if expressions else p),
                     cancel=cancel, partial=partial, **kwargs)
    from .domain import insert_silence_rows
    insert_silence_rows(doc)
    doc.processing_state = "expressions" if expressions and doc.segments else "complete"
    partial(doc)
    if expressions and doc.segments:
        check_cancel(cancel)
        from .expressions import annotate
        try:
            doc = annotate(doc, status=status, progress=lambda p: progress(65 + round(p * .35)), cancel=cancel,
                           partial=partial)
        except Cancelled:
            raise
        except Exception as exc:
            # Keep the successfully transcribed recording available for correction.
            doc.expression_status = f"실패 · {type(exc).__name__}: {exc}"
            status(doc.expression_status)
    doc.processing_state = "complete"
    progress(100)
    return doc


def prepare_whisper(device='cpu'):
    from .whisper_backend import load
    from .runtime import cached_model

    return cached_model(('whisper', device), lambda: load(device))


def transcribe(audio: Path, key="turbo", language="ko", status=lambda _: None,
               progress=lambda _: None, cancel=None, num_speakers=None, hotwords="", partial=lambda _: None,
               resume=None, speaker_progress=None, execution=lambda *_: None, profile=lambda *_: None,
               whisper_device=None, memory_policy='maximum', window_limit=None, speaker_policy=None,
               embedding=None) -> Transcript:
    from .diarization import validate_count
    validate_count(num_speakers)
    cancel = cancel or Event()
    check_cancel(cancel)
    if key in MOSS_PRESETS:
        from .moss import transcribe as transcribe_moss
        return transcribe_moss(audio, language, num_speakers, hotwords, status, progress, cancel,
                               partial=partial, resume=resume, speaker_progress=speaker_progress,
                               execution=execution, profile=profile, key=key,
                               memory_policy=memory_policy, window_limit=window_limit, speaker_policy=speaker_policy,
                               embedding=embedding)
    if key not in WHISPER_PRESETS or not ready('turbo'):
        raise ValueError("동봉 모델 파일이 없거나 손상되었습니다. YOHO 설치 프로그램으로 다시 설치하세요.")
    if not audio.is_file():
        raise FileNotFoundError(audio)
    from .whisper_backend import WhisperAcceleratorError, preferred_device, segments
    speaker_progress = speaker_progress or (lambda *_: None)
    status("녹음을 읽는 중…")
    from .runtime import load_audio
    started = perf_counter()
    samples = load_audio(audio)
    profile('audio_decode', perf_counter() - started)
    check_cancel(cancel)
    spec = MODELS['turbo']
    device = whisper_device or preferred_device()
    status(f"{spec.label} 불러오는 중…")
    started = perf_counter()
    try:
        model = prepare_whisper(device)
    except (OSError, ImportError, RuntimeError, MemoryError, IndexError) as error:
        if device == 'cpu':
            raise
        raise WhisperAcceleratorError(str(error), device) from error
    profile('model_prepare', perf_counter() - started)
    execution('asr', 'turbo', device)
    offset=float(resume.resume_data.get('until',0)) if resume else 0.0
    rows = segments(model, device, samples[round(offset * 16000):], language, hotwords, cancel)
    result = Transcript(str(audio.resolve()), model=f"{spec.repo}@{MODEL_REVISION}",
        language=language or (resume.language if resume else 'auto'),
        speaker_mode='manual', detected_speakers=None, processing_state="transcribing")
    from .resume import signature,prepare
    integrated_speakers = key in (PARALLEL_PRESET, WPE_PRESET)
    result = prepare(result, signature(audio, key, language, num_speakers if integrated_speakers else None, hotwords,
        memory_policy='stable', speaker_policy=speaker_policy if integrated_speakers else None), resume)
    result.resume_data['duration']=len(samples)/16000
    if key == WPE_PRESET:
        from .wpe import transcribe_wpe
        return transcribe_wpe(result, rows, samples, offset, num_speakers, speaker_policy,
                              status, progress, partial, cancel, execution, profile, speaker_progress)
    if key == PARALLEL_PRESET:
        from .whisper_speakers import transcribe_with_speakers
        return transcribe_with_speakers(result, rows, samples, offset, num_speakers, speaker_policy, embedding,
                                       status, progress, partial, cancel, execution, profile)
    partial(result)
    status("음성을 텍스트로 변환 중…")
    started = perf_counter()
    for s, detected_language in rows:
        profile('asr_decode', perf_counter() - started)
        check_cancel(cancel)
        result.language = detected_language
        s.start+=offset;s.end+=offset
        for word in s.words or []:
            word.start+=offset;word.end+=offset
        result.segments.append(Segment(s.start, s.end, s.text.strip()))
        result.resume_data['until']=max(s.end, result.resume_data.get('until', 0))
        partial(result)
        progress(min(99, round(s.end / max(len(samples)/16000, 0.01) * 100)))
        started = perf_counter()
    profile('asr_decode', perf_counter() - started)
    check_cancel(cancel)
    progress(100)
    result.processing_state = "complete"
    result.resume_data['complete']=True
    return result
