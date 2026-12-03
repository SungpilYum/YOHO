"""Pinned, bundled ASR model. No runtime downloads or external cache lookup."""
from dataclasses import dataclass
from pathlib import Path
import os
from threading import Event
import sys
import json
from .domain import Segment, Transcript

os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_OFFLINE"] = "1"


@dataclass(frozen=True)
class ModelSpec:
    label: str
    repo: str
    engine: str


MODEL_REVISION = "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf"
MODEL_REPO = "dropbox-dash/faster-whisper-large-v3-turbo"
MODELS = {"turbo": ModelSpec("Whisper large-v3-turbo · CPU INT8", MODEL_REPO, "whisper")}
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


def prepare_whisper():
    from faster_whisper import WhisperModel
    from .runtime import cached_model

    if not ready('turbo'):
        raise ValueError('동봉된 Whisper 모델을 읽을 수 없습니다.')
    return cached_model('whisper', lambda: WhisperModel(str(model_path('turbo')), device='cpu', compute_type='int8',
                        cpu_threads=min(8, os.cpu_count() or 4), local_files_only=True))


def transcribe(audio: Path, key="turbo", language="ko", status=lambda _: None,
               progress=lambda _: None, cancel=None, num_speakers=None, hotwords="", partial=lambda _: None,
               resume=None, speaker_progress=None) -> Transcript:
    from .diarization import diarize, attribute_segment, validate_count
    validate_count(num_speakers)
    cancel = cancel or Event()
    check_cancel(cancel)
    if key == "moss":
        from .moss import transcribe as transcribe_moss
        return transcribe_moss(audio, language, num_speakers, hotwords, status, progress, cancel,
                               partial=partial, resume=resume, speaker_progress=speaker_progress)
    if not ready(key):
        raise ValueError("동봉 모델 파일이 없거나 손상되었습니다. YOHO 설치 프로그램으로 다시 설치하세요.")
    if not audio.is_file():
        raise FileNotFoundError(audio)
    from faster_whisper.audio import decode_audio
    status("녹음을 읽는 중…")
    from .runtime import load_audio
    samples = load_audio(audio)
    check_cancel(cancel)
    mode = "자동 감지" if num_speakers is None else f"{num_speakers}명 지정"
    status(f"화자 구분 중 · {mode}…")
    def report_speakers(value):
        progress(round(value * 0.25))
        if speaker_progress:
            speaker_progress('analyze', min(value, 99))

    if speaker_progress:
        speaker_progress('prepare', -1)
    turns = diarize(samples, num_speakers, report_speakers, cancel)
    if speaker_progress:
        speaker_progress('apply', -1)
    check_cancel(cancel)
    spec = MODELS[key]
    status(f"{spec.label} 불러오는 중…")
    model = prepare_whisper()
    check_cancel(cancel)
    offset=float(resume.resume_data.get('until',0)) if resume else 0.0
    segments, info = model.transcribe(samples[round(offset*16000):], language=language or None,
        beam_size=5, vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
        word_timestamps=True, condition_on_previous_text=False, hotwords=hotwords or None)
    result = Transcript(str(audio.resolve()), model=f"{spec.repo}@{MODEL_REVISION}", language=info.language,
        speaker_mode="auto" if num_speakers is None else "fixed", requested_speakers=num_speakers,
        detected_speakers=len({t.speaker for t in turns}), diarization_model="pyannote-3.0 + 3D-Speaker ERes2Net / sherpa-onnx",
        processing_state="transcribing")
    from .resume import signature,prepare
    result=prepare(result,signature(audio,key,language,num_speakers,hotwords),resume)
    result.resume_data['duration']=len(samples)/16000
    partial(result)
    status("음성을 텍스트로 변환 중…")
    for s in segments:
        check_cancel(cancel)
        s.start+=offset;s.end+=offset
        for word in s.words or []:
            word.start+=offset;word.end+=offset
        result.segments.extend(attribute_segment(s, turns))
        result.resume_data['until']=s.end
        partial(result)
        progress(min(99, 25 + round(s.end / max(len(samples)/16000, 0.01) * 74)))
    check_cancel(cancel)
    progress(100)
    result.processing_state = "complete"
    result.resume_data['complete']=True
    return result
