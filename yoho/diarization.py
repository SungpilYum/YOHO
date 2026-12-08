"""Local speaker segmentation, embeddings and clustering; no network access."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
from .domain import Segment

SEGMENTATION_REPO = "csukuangfj/sherpa-onnx-pyannote-segmentation-3-0"
SEGMENTATION_REVISION = "9403a6902bb58e3d5ae8c7e77c3422de279db2e0"
EMBEDDING_REPO = "csukuangfj/speaker-embedding-models"
EMBEDDING_REVISION = "a8055d6daef723a6a4ecf4de233708575bf4994f"
EMBEDDING_FILE = "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
FILES = ("segmentation.onnx", "embedding.onnx")
AUTO_THRESHOLD = 0.5


@dataclass(frozen=True)
class Turn:
    start: float
    end: float
    speaker: str


def model_path():
    from .engine import model_root
    return model_root() / "diarization"


def ready():
    p = model_path()
    try:
        m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        return (m["segmentation_revision"] == SEGMENTATION_REVISION
                and m["embedding_revision"] == EMBEDDING_REVISION
                and all((p / name).stat().st_size == m["files"][name]["size"] for name in FILES))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def speaker_label(index):
    # A..Z, AA..AZ, ... keeps labels usable for large groups too.
    label = ""
    while True:
        index, remainder = divmod(index, 26)
        label = chr(65 + remainder) + label
        if index == 0:
            return label
        index -= 1


def validate_count(num_speakers):
    if num_speakers is not None and (isinstance(num_speakers, bool)
            or not isinstance(num_speakers, int) or not 1 <= num_speakers <= 50):
        raise ValueError("화자 수는 1명에서 50명 사이의 정수로 지정하세요.")


def prepare_diarizer(num_speakers, provider):
    from .runtime import cached_model

    if provider == "cuda":
        from .speaker_cuda import load_runtime
        sherpa_onnx, _, _ = load_runtime()
    else:
        import sherpa_onnx
    if not ready():
        raise ValueError("동봉된 화자 구분 모델이 없거나 손상되었습니다. YOHO를 다시 설치하세요.")
    p = model_path()
    threads = min(4, os.cpu_count() or 1)
    config = sherpa_onnx.OfflineSpeakerDiarizationConfig(
        segmentation=sherpa_onnx.OfflineSpeakerSegmentationModelConfig(
            pyannote=sherpa_onnx.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=str(p / "segmentation.onnx")), num_threads=threads, provider=provider),
        embedding=sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(p / "embedding.onnx"), num_threads=threads, provider=provider),
        clustering=sherpa_onnx.FastClusteringConfig(
            num_clusters=num_speakers if num_speakers is not None else -1,
            threshold=AUTO_THRESHOLD),
        min_duration_on=0.2, min_duration_off=0.3)
    if not config.validate():
        raise RuntimeError("화자 구분 모델을 읽을 수 없습니다.")
    def load():
        diarizer = sherpa_onnx.OfflineSpeakerDiarization(config)
        if provider == "cuda":
            from .speaker_cuda import require_cuda_provider
            require_cuda_provider()
        return diarizer

    return cached_model(("speaker", str(p), provider), load), config


def diarize(samples, num_speakers=None, progress=lambda _: None, cancel=None, *, provider="cpu"):
    from .engine import check_cancel
    from threading import Event

    cancel = cancel or Event()
    validate_count(num_speakers)
    check_cancel(cancel)
    sd, config = prepare_diarizer(num_speakers, provider)
    sd.set_config(config)
    def callback(done, total):
        progress(min(99, round(done / max(total, 1) * 100)))
        return 1 if cancel.is_set() else 0
    result = sd.process(samples, callback=callback).sort_by_start_time()
    check_cancel(cancel)
    mapping, turns = {}, []
    for r in result:
        if r.speaker not in mapping:
            mapping[r.speaker] = speaker_label(len(mapping))
        turns.append(Turn(r.start, r.end, mapping[r.speaker]))
    progress(100)
    return turns


def speaker_at(start, end, turns):
    if not turns:
        return "미지정"
    # Largest temporal overlap, with midpoint distance as deterministic tie breaker.
    best = max(turns, key=lambda t: (
        max(0, min(end, t.end) - max(start, t.start)),
        -abs((start + end) / 2 - (t.start + t.end) / 2)))
    gap = max(best.start - end, start - best.end, 0)
    return best.speaker if gap <= 1.0 else "미지정"


def attribute_segment(segment, turns):
    """Split ASR segments at word-level speaker changes; preserve word text."""
    words = getattr(segment, "words", None)
    if not words:
        return [Segment(segment.start, segment.end, segment.text.strip(),
                        speaker_at(segment.start, segment.end, turns))]
    groups = []
    for word in words:
        speaker = speaker_at(word.start, word.end, turns)
        if groups and groups[-1].speaker == speaker:
            groups[-1].end = word.end
            groups[-1].text += word.word
        else:
            groups.append(Segment(word.start, word.end, word.word, speaker))
    for group in groups:
        group.text = group.text.strip()
    return [g for g in groups if g.text]
