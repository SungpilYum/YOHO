"""Pinned local MOSS joint transcription/diarization, with bounded CPU windows."""
import json
import re
import os
from pathlib import Path
from time import perf_counter
from .domain import Transcript, Segment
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


def transcription_prompt(language, num_speakers=None, hotwords='', repair=False):
    from .transcription_language import language_instruction
    prompt = DEFAULT_PROMPT + language_instruction(language)
    if num_speakers:
        prompt += f" There are exactly {num_speakers} speakers in this recording."
    if hotwords:
        prompt += " Vocabulary (use only if heard): " + hotwords[:2000]
    if repair:
        prompt += ' 严格使用 [起始时间][S01]原文[结束时间] 格式，每一段都必须包含说话人编号。韩语正文必须使用한글，禁止英语翻译。'
    return prompt


def transcribe(audio, language, num_speakers, hotwords, status, progress, cancel,
               partial=lambda _: None, resume=None, speaker_progress=None,
               execution=lambda *_: None, profile=lambda *_: None, key='moss'):
    from .speaker_process import SpeakerSession
    stage = speaker_progress or (lambda *_: None)
    report = (lambda p: stage('analyze', p)) if speaker_progress else None
    with SpeakerSession(cancel, report) as session:
        return _transcribe(audio, language, num_speakers, hotwords, status, progress, cancel,
                           partial, session, resume, stage, execution, profile, key)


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
    from faster_whisper.vad import get_vad_model
    from .runtime import accelerator_call, move_inputs

    model, _, processor = prepare_model(device, dtype, report)
    report(88, '음성 구간 탐지기를 준비하는 중…')
    get_vad_model()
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


def _transcribe(audio, language, num_speakers, hotwords, status, progress, cancel, partial, executor,
                resume=None, speaker_progress=lambda *_: None, execution=lambda *_: None,
                profile=lambda *_: None, key='moss'):
    from .engine import check_cancel
    from .speaker_process import speaker_provider
    from faster_whisper.vad import get_speech_timestamps, VadOptions
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList
    from .runtime import accelerator_call, cached_model, device_spec, move_inputs, load_audio
    check_cancel(cancel)
    use_mlx = key == 'moss-mlx'
    if use_mlx:
        from . import moss_mlx
        device, dtype = 'mlx', None
        identity = f'{moss_mlx.MODEL_REPO}@{moss_mlx.MODEL_REVISION}'
    else:
        device, dtype = device_spec()
        identity = f'{MODEL_REPO}@{MODEL_REVISION}'
    device_label = {'cuda': 'GPU (CUDA)', 'mps': 'GPU (Apple Metal)',
                    'mlx': 'Apple GPU (MLX)', 'cpu': 'CPU'}[device]
    check_cancel(cancel)
    status("녹음을 읽고 발화 구간을 찾는 중…")
    started = perf_counter()
    samples = load_audio(audio)
    profile('audio_decode', perf_counter() - started)
    duration = len(samples) / 16000
    started = perf_counter()
    speech = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=350), sampling_rate=16000)
    profile('vad', perf_counter() - started)
    doc = Transcript(str(Path(audio).resolve()), model=identity, language=language or "auto",
        speaker_mode="auto" if num_speakers is None else "fixed", requested_speakers=num_speakers,
        detected_speakers=0, diarization_model=f"MOSS joint SATS · {identity}", processing_state="transcribing")
    from .resume import signature,prepare
    doc=prepare(doc,signature(audio,key,language,num_speakers,hotwords),resume)
    doc.resume_data['duration']=duration
    if not speech:
        doc.processing_state = "complete"
        doc.resume_data['complete']=True
        progress(100)
        return doc
    # Longer recordings use global acoustic labels to keep identity consistent across windows.
    global_turns = None
    speaker_future = None
    speaker_started = 0

    def submit_speakers():
        nonlocal speaker_started
        speaker_started = perf_counter()
        execution('speakers', 'pyannote + ERes2Net', speaker_provider())
        speaker_progress('prepare', -1)
        return executor.submit(samples, num_speakers)

    def speaker_result():
        started = perf_counter()
        turns = speaker_future.result()
        profile('speaker_wait', perf_counter() - started)
        profile('speaker_job', perf_counter() - speaker_started)
        speaker_progress('apply', -1)
        return turns

    if doc.resume_data.get('turns') and doc.resume_data.get('turns_complete_audio',True):
        from .diarization import Turn
        global_turns=[Turn(**t) for t in doc.resume_data['turns']]
        execution('speakers', '저장된 화자 분석', '작업 파일')
        speaker_progress('cached', -1)
    elif duration > 30:
        status("긴 녹음의 화자 연결을 분석하는 중…")
        speaker_future = submit_speakers()
    else:
        execution('speakers', key, device)
        speaker_progress('joint', -1)
    groups=[]
    linked_count = 0
    def link_groups():
        nonlocal linked_count
        for group in groups[linked_count:]:
            link_group_speakers(group, global_turns)
        linked_count = len(groups)
    windows = [list(span) for span in analysis_windows(duration, speech)]
    if resume and doc.resume_data.get('windows')!=windows:
        raise ValueError('전사 구간 계획이 달라 새 작업이 필요합니다.')
    raw_labels=doc.resume_data.get('raw_speakers',{})
    groups.extend([[(s,raw_labels.get(s.id,s.speaker)) for s in doc.segments if a<=s.start<b] for a,b in windows])
    doc.resume_data['windows']=windows
    doc.resume_data['silent_windows']=[i for i,(start,end) in enumerate(windows) if not any(t['start']<end*16000 and t['end']>start*16000 for t in speech)]
    partial(doc)
    status(f"정밀 분석 모델 준비 중 · {device_label}…")
    started = perf_counter()
    if use_mlx:
        model = moss_mlx.prepare_model()
    else:
        model, tokenizer, processor = prepare_model(device, dtype)
    profile('model_prepare', perf_counter() - started)
    execution('asr', key, device)
    prompt = transcription_prompt(language, num_speakers, hotwords)
    class Stop(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            return cancel.is_set()
    if not use_mlx:
        messages = [{"role": "user", "content": [{"type": "audio", "audio": "local"}, {"type": "text", "text": prompt}]}]
        rendered = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    optimized = device == "cuda" and os.environ.get("YOHO_MOSS_DECODER", "graph") != "reference"
    from .fast_decode import GreedyGraphDecoder, left_pad_inputs
    decoder = cached_model(("moss_decoder", str(model_path()), device), lambda: GreedyGraphDecoder(model)) if optimized else None
    from .transcription_recovery import WindowOutputError, recover_window
    recovered_windows = 0
    batch_size = 2 if optimized else 1
    if os.environ.get("YOHO_MOSS_BATCH_SIZE") == "1":
        batch_size = 1

    def reference_decode(chunk, repair=False):
        if use_mlx:
            started = perf_counter()
            ml_prompt = transcription_prompt(language, num_speakers, hotwords, repair=True) if repair else prompt
            output = moss_mlx.decode(model, chunk, ml_prompt, cancel)
            profile('asr_decode', perf_counter() - started)
            return output
        text = rendered
        if repair:
            retry_messages = [{"role": "user", "content": [{"type": "audio", "audio": "local"},
                {"type": "text", "text": transcription_prompt(language, num_speakers, hotwords, repair=True)}]}]
            text = processor.apply_chat_template(retry_messages, tokenize=False, add_generation_prompt=True)
        started = perf_counter()
        prepared = processor(text=text, audio=[chunk], max_length=131072, return_tensors="pt")
        profile('model_inputs', perf_counter() - started)
        started = perf_counter()
        with accelerator_call(device), torch.inference_mode():
            inputs = move_inputs(prepared, device, dtype)
            output = model.generate(**inputs, max_new_tokens=4096, do_sample=False,
                                    stopping_criteria=StoppingCriteriaList([Stop()]))
            generated = output[0, inputs["input_ids"].shape[1]:].cpu()
        profile('asr_decode', perf_counter() - started)
        if len(generated) >= 4096:
            raise WindowOutputError("정밀 분석 결과가 길이 제한에 도달했습니다.")
        return tokenizer.decode(generated, skip_special_tokens=True)

    for batch in window_groups(windows, batch_size):
        check_cancel(cancel)
        batch = [(i, span) for i, span in batch if i not in doc.resume_data['completed'] and any(t["start"] < span[1]*16000 and t["end"] > span[0]*16000 for t in speech)]
        if not batch:
            continue
        label = {'ko': '한국어', 'en': '영어'}.get(language, '언어 자동')
        status(f"음성 변환 중 · {batch[0][0]+1}/{len(windows)} 구간 · {label} · {device_label}…")
        chunks = [samples[round(start*16000):round(end*16000)] for _, (start, end) in batch]
        generated_rows = None
        if decoder is not None:
            started = perf_counter()
            inputs = processor(text=[rendered] * len(chunks), audio=chunks, max_length=131072, return_tensors="pt")
            if len(chunks) > 1:
                inputs = left_pad_inputs(inputs, tokenizer.pad_token_id or tokenizer.eos_token_id)
            inputs = move_inputs(inputs, device, dtype)
            profile('model_inputs', perf_counter() - started)
            started = perf_counter()
            generated_rows = decoder.decode(inputs, cancel)
            profile('asr_decode', perf_counter() - started)
        for row, (i, (start, end)) in enumerate(batch):
            check_cancel(cancel)
            try:
                raw = tokenizer.decode(generated_rows[row], skip_special_tokens=True) if generated_rows is not None else reference_decode(chunks[row])
                parts = parse_output(raw, end-start)
                if not parts and generated_rows is not None:
                    parts = parse_output(reference_decode(chunks[row]), end-start)
                if language == 'ko':
                    from .transcription_language import repair_korean_output
                    parts = repair_korean_output(parts, chunks[row],
                        lambda: parse_output(reference_decode(chunks[row], repair=True), end-start), status, cancel)
                if not parts:
                    raise WindowOutputError("정밀 분석 결과의 시간·화자 정보를 읽지 못했습니다.")
            except WindowOutputError:
                check_cancel(cancel)
                status(f"{i+1}/{len(windows)} 구간을 복구하는 중…")
                if global_turns is None and speaker_future is not None and speaker_future.done():
                    global_turns = speaker_result()
                if global_turns is not None:
                    from .diarization import Turn
                    relative_turns = [Turn(t.start-start, t.end-start, t.speaker) for t in global_turns]
                elif os.environ.get("YOHO_SPEAKER_PROVIDER") in ("cuda", "coreml"):
                    # When the full analysis is in flight, publish the rescued text
                    # immediately and attach speakers after the existing task finishes.
                    relative_turns = executor.submit(chunks[row], num_speakers).result() if speaker_future is None else []
                else:
                    # Don't gate an early text result on diarization of the whole recording.
                    # A short window may only contain one of the requested speakers.
                    # Reconcile these window-local labels when the global turns arrive.
                    from .diarization import diarize
                    local_count = num_speakers if speaker_future is None else None
                    relative_turns = diarize(chunks[row], local_count, cancel=cancel)
                execution('asr', 'MOSS + Whisper 구간 복구', f'{device_label} + CPU')
                started = perf_counter()
                parts = recover_window(chunks[row], language, hotwords, relative_turns, cancel)
                profile('window_recovery', perf_counter() - started)
                execution('asr', key, device)
                recovered_windows += 1
                from .engine import MODEL_REPO as RECOVERY_REPO, MODEL_REVISION as RECOVERY_REVISION
                doc.model = f"{identity} + {RECOVERY_REPO}@{RECOVERY_REVISION} (구간 복구 {recovered_windows}개)"
            for segment in parts:
                segment.start += start
                segment.end += start
            if speaker_future is None and any(s.speaker == "미지정" for s in parts):
                status("누락된 화자 표시를 음성으로 확인하는 중…")
                speaker_future = submit_speakers()
            groups.append([(s, s.speaker) for s in parts])
            doc.resume_data.setdefault('raw_speakers',{}).update({s.id:s.speaker for s in parts})
            if global_turns is None and speaker_future is not None and speaker_future.done():
                global_turns = speaker_result()
            if global_turns is not None:
                link_groups()
            elif speaker_future is not None:
                for s in parts:
                    s.speaker = "미지정"
            doc.segments.extend(parts)
            if global_turns is None and speaker_future is None:
                relabel(doc.segments)
            doc.detected_speakers = None if speaker_future is not None and global_turns is None else len({s.speaker for s in doc.segments if s.speaker != "미지정"})
            doc.resume_data['completed'].append(i)
            doc.resume_data['until']=end
            if global_turns is not None and not doc.resume_data.get('turns_complete_audio'):
                from dataclasses import asdict
                doc.resume_data['turns']=[asdict(t) for t in global_turns]
                doc.resume_data['turns_complete_audio']=True
            partial(doc)
            progress(10 + round((i+1)/len(windows)*89))
    doc.segments.sort(key=lambda s: s.start)
    if speaker_future is not None:
        status("화자 연결 마무리 중…")
        if global_turns is None:
            global_turns = speaker_result()
        link_groups()
        from dataclasses import asdict
        doc.resume_data['turns']=[asdict(t) for t in global_turns]
        doc.resume_data['turns_complete_audio']=True
        partial(doc)
    elif global_turns is None:
        relabel(doc.segments)
    doc.detected_speakers = len({s.speaker for s in doc.segments if s.speaker != "미지정"})
    progress(100)
    doc.processing_state = "complete"
    doc.resume_data['complete']=True
    return doc
