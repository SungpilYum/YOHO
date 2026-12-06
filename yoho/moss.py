"""Pinned local MOSS joint transcription/diarization, with shared speaker and text inference."""
import json
import re
import os
from pathlib import Path
from .domain import Segment
from .diarization import speaker_label

MODEL_REPO = "OpenMOSS-Team/MOSS-Transcribe-Diarize"
MODEL_REVISION = "10304d926740cf5a5cee05a268086e3265197910"
REQUIRED_FILES = ("config.json", "model-00000-of-00001.safetensors", "model.safetensors.index.json",
                  "tokenizer.json", "tokenizer_config.json", "preprocessor_config.json", "chat_template.jinja", "processor_config.json")
DEFAULT_PROMPT = "请将音频转写为文本，每一段需以起始时间戳和说话人编号（[S01]、[S02]、[S03]…）开头，正文为对应的语音内容，并在段末标注结束时间戳，以清晰标明该段语音范围。"
PATTERN = re.compile(r"\[(\d+(?:\.\d+)?)\]\s*(?:\[(S\d+)\])?(.*?)\[(\d+(?:\.\d+)?)\]", re.DOTALL)


def model_path():
    from .engine import model_root
    return model_root() / "moss"


def ready():
    p = model_path()
    try:
        m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        return (m["revision"] == MODEL_REVISION and m["repo"] == MODEL_REPO
                and all((p / f).stat().st_size == m["files"][f]["size"] for f in REQUIRED_FILES))
    except (OSError, KeyError, ValueError, TypeError):
        return False


def parse_output(text, duration):
    segments = []
    for match in PATTERN.finditer(text):
        start, end = float(match[1]), float(match[4])
        body = match[3].strip()
        if not body or body.startswith("[S") or not 0 <= start < end or start >= duration:
            continue
        segments.append(Segment(start, min(end, duration), body, match[2] or "미지정"))
    return sorted(segments, key=lambda s: s.start)


def relabel(segments):
    mapping = {}
    for segment in sorted(segments, key=lambda s: s.start):
        if segment.speaker == "미지정":
            continue
        if segment.speaker not in mapping:
            mapping[segment.speaker] = speaker_label(len(mapping))
        segment.speaker = mapping[segment.speaker]
    return segments


def link_group_speakers(group, turns):
    """Keep joint speaker identities; link missing labels per utterance."""
    from .diarization import speaker_at
    weights_by_label = {}
    for segment, label in group:
        if label == "미지정":
            continue
        weights = weights_by_label.setdefault(label, {})
        for turn in turns:
            weights[turn.speaker] = weights.get(turn.speaker, 0) + max(0, min(segment.end, turn.end) - max(segment.start, turn.start))
    mapping = {label: max(weights, key=weights.get) if weights and max(weights.values()) > 0 else "미지정"
               for label, weights in weights_by_label.items()}
    for segment, label in group:
        segment.speaker = speaker_at(segment.start, segment.end, turns) if label == "미지정" else mapping[label]


def analysis_windows(duration, speech):
    """Keep each CPU inference inside one Whisper frontend window (30 s)."""
    boundaries = [0]
    while duration - boundaries[-1] > 30:
        start = boundaries[-1]
        target = start + 25
        gaps = [(a["end"] + b["start"]) / 32000 for a, b in zip(speech, speech[1:])
                if start + 20 <= (a["end"] + b["start"]) / 32000 <= start + 30]
        boundaries.append(min(gaps, key=lambda v: abs(v-target)) if gaps else target)
    boundaries.append(duration)
    return list(zip(boundaries, boundaries[1:]))


def window_groups(windows, batch_size):
    """Show the first completed window immediately; batch later windows only."""
    if not windows:
        return []
    return [[(0, windows[0])]] + [list(enumerate(windows[start:start + batch_size], start))
                                  for start in range(1, len(windows), batch_size)]


def transcription_prompt(language, num_speakers=None, hotwords='', repair=False, complete=False, *,
                         speaker_policy=None, require_timestamps=False):
    from .transcription_language import language_instruction
    prompt = DEFAULT_PROMPT + language_instruction(language)
    if num_speakers and speaker_policy == 'hint':
        prompt += (f" Around {num_speakers} speakers are expected. This is an estimate. "
                   "Give each distinct voice its own speaker ID, including any additional speakers you hear.")
    elif num_speakers:
        prompt += f" There are exactly {num_speakers} speakers in this recording."
    if hotwords:
        prompt += " Vocabulary (use only if heard): " + hotwords[:2000]
    if repair:
        prompt += ' 严格使用 [起始时间][S01]原文[结束时间] 格式，每一段都必须包含说话人编号。韩语正文必须使用한글，禁止英语翻译。'
    if complete:
        prompt += ' 请从开头转写到这段音频的最后一句话。重复说过的话也要逐次保留时间戳，不要省略，也不要提前结束。'
    if require_timestamps:
        prompt += ' 每段严格输出 [起始秒数][S01]说出的原话[结束秒数]。开始和结束的秒数都必须放在方括号内。禁止省略时间戳。'
    return prompt


def transcribe(audio, language, num_speakers, hotwords, status, progress, cancel,
               partial=lambda _: None, resume=None, speaker_progress=None,
               execution=lambda *_: None, profile=lambda *_: None, key='moss', memory_policy='maximum',
               window_limit=None, speaker_policy=None, embedding=None):
    from .moss_job import transcribe_moss
    return transcribe_moss(audio, language, num_speakers, hotwords, status, progress, cancel,
                           partial, resume, execution, profile, key, memory_policy, window_limit, speaker_policy, embedding,
                           speaker_progress=speaker_progress)


def prepare_model(device, dtype, report=lambda *_: None):
    """Use the same cache for startup preparation and every transcription job."""
    import torch
    from .runtime import accelerator_call, cached_model

    if not ready():
        raise ValueError("동봉된 정밀 분석 모델이 없거나 손상되었습니다. YOHO를 다시 설치하세요.")
    torch.set_num_threads(min(8, os.cpu_count() or 1))
    p = model_path()

    def load_model():
        from transformers import WhisperFeatureExtractor
        from transformers.models.qwen2.tokenization_qwen2 import Qwen2Tokenizer
        from .vendor.moss.modeling_moss_transcribe_diarize import MossTranscribeDiarizeForConditionalGeneration
        from .vendor.moss.configuration_moss_transcribe_diarize import MossTranscribeDiarizeConfig
        from .vendor.moss.processing_moss_transcribe_diarize import MossTranscribeDiarizeProcessor

        report(20, 'MOSS 가중치를 읽는 중…')
        config = MossTranscribeDiarizeConfig.from_pretrained(p, local_files_only=True)
        model = MossTranscribeDiarizeForConditionalGeneration.from_pretrained(
            p, config=config, local_files_only=True, dtype=dtype, attn_implementation="sdpa")
        report(65, '선택한 장치의 메모리에 모델을 올리는 중…')
        model = model.to(device).eval()
        report(82, '음성·텍스트 입력을 준비하는 중…')
        tokenizer = Qwen2Tokenizer.from_pretrained(p, local_files_only=True)
        feature = WhisperFeatureExtractor.from_pretrained(p, local_files_only=True)
        settings = json.loads((p / "processor_config.json").read_text())
        processor = MossTranscribeDiarizeProcessor(feature, tokenizer,
            audio_tokens_per_second=settings["audio_tokens_per_second"], audio_merge_size=settings["audio_merge_size"],
            time_marker_every_seconds=settings["time_marker_every_seconds"], enable_time_marker=settings["enable_time_marker"],
            chat_template=(p / "chat_template.jinja").read_text(encoding="utf-8"))
        return model, tokenizer, processor

    with accelerator_call(device):
        if device == "mps":
            torch.mps.set_per_process_memory_fraction(1.0)
        return cached_model(("moss", str(p), device), load_model)


def warmup_model(device, dtype, report):
    import numpy as np
    import torch
    from .runtime import accelerator_call, move_inputs

    model, _, processor = prepare_model(device, dtype, report)
    report(92, '첫 음성 연산을 준비하는 중…')
    message = [{'role': 'user', 'content': [{'type': 'audio', 'audio': 'local'},
        {'type': 'text', 'text': transcription_prompt('ko', 2)}]}]
    prompt = processor.apply_chat_template(message, tokenize=False, add_generation_prompt=True)
    sample = np.zeros(16000, dtype=np.float32)
    with accelerator_call(device), torch.inference_mode():
        inputs = move_inputs(processor(text=prompt, audio=[sample], max_length=131072, return_tensors='pt'), device, dtype)
        model.generate(**inputs, max_new_tokens=2, do_sample=False).cpu()
        if device == 'cuda':
            torch.cuda.synchronize()
