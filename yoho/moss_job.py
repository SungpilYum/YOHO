"""One MOSS context per recording, with memory-backed recovery and local IDs."""
from dataclasses import replace
from contextlib import ExitStack
from difflib import SequenceMatcher
import re
from time import monotonic, perf_counter
from uuid import NAMESPACE_URL, uuid5

from .domain import Transcript
from .progress import length
from .moss_memory import (MIN_WINDOW_SECONDS, available_bytes, estimate_window, generation_budget,
                          out_of_memory, overlap_length, plan_windows, release_scratch)
from .transcription_recovery import DecodedText, WindowOutputError


UNKNOWN = '화자 확인 필요'


class DraftOutput:
    def __init__(self, emit):
        self.emit = emit
        self.last = monotonic()

    def due(self):
        return monotonic() - self.last >= 4

    def __call__(self, text):
        self.last = monotonic()
        self.emit(text)


def comparable(text):
    return re.sub(r'[^\w]+', '', text.casefold())


def same_utterance(left, right):
    common = min(left.end, right.end) - max(left.start, right.start)
    shortest = min(left.end - left.start, right.end - right.start)
    if common < .35 or shortest <= 0 or common / shortest < .7:
        return False
    first, second = comparable(left.text), comparable(right.text)
    return min(len(first), len(second)) >= 5 and SequenceMatcher(None, first, second, autojunk=False).ratio() >= .92


def timing_anchor(row, boundary, start):
    prefix_end = min(row.end, start)
    if prefix_end - row.start < .35:
        return None
    spans = {}
    for old in boundary:
        left, right = max(row.start, old.start), min(prefix_end, old.end)
        if right > left:
            spans.setdefault(old.speaker, []).append((left, right))
    scores = sorted(((length(ranges), label) for label, ranges in spans.items()), reverse=True)
    if scores:
        coverage, label = scores[0]
        rival = scores[1][0] if len(scores) > 1 else 0
        if coverage >= max(.35, .7 * (prefix_end - row.start)) and rival <= coverage / 4:
            return label
    return None


def merge_window(parts, existing, start, recording_id, block=0, count=None, *,
                 defer_unknown=False, raw_ids=None, strong=None):
    from .diarization import speaker_label

    allowed = tuple(speaker_label(index) for index in range(count)) if count is not None else None
    by_raw = {}
    by_global = {}
    boundary = [row for row in existing if row.end > start - 30]
    def accepted(label):
        return label in allowed if allowed is not None else re.fullmatch('[A-Z]+', label)

    known_boundary = [row for row in boundary if accepted(row.speaker)]
    matches = []
    exact = {}
    for row in parts:
        matched = [old for old in boundary if same_utterance(row, old)]
        matches.append(bool(matched))
        labels = {old.speaker for old in matched if accepted(old.speaker)}
        if len(labels) == 1:
            exact[row.speaker] = exact.get(row.speaker, 0) + 1
        if not labels and (allowed is not None or defer_unknown):
            label = timing_anchor(row, known_boundary, start)
            if label:
                labels.add(label)
        if len(labels) == 1 and row.speaker != '미지정':
            label = next(iter(labels))
            by_raw.setdefault(row.speaker, set()).add(label)
            by_global.setdefault(label, set()).add(row.speaker)
    raw_labels = dict.fromkeys(row.speaker for row in parts if row.speaker != '미지정')
    has_fixed_labels = allowed is not None and any(row.speaker in allowed for row in existing)
    if has_fixed_labels or (existing and allowed is None):
        mapping = {raw: label for raw, labels in by_raw.items() if len(labels) == 1
                   for label in labels if len(by_global[label]) == 1}
        if allowed is None and not defer_unknown:
            for index, raw in enumerate(raw_labels):
                mapping.setdefault(raw, f'확인 · {block + 1}{speaker_label(index)}')
        elif count is not None and len(raw_labels) == count and len(mapping) == count - 1:
            remaining = next(raw for raw in raw_labels if raw not in mapping)
            if remaining not in by_raw:
                mapping[remaining] = next(label for label in allowed if label not in mapping.values())
    elif allowed is not None:
        mapping = dict(zip(raw_labels, allowed))
    else:
        mapping = {raw: speaker_label(index) for index, raw in enumerate(raw_labels)}
    if strong is not None:
        strong.update(raw for raw in mapping if exact.get(raw, 0) >= 2)
    merged = []
    for index, row in enumerate(parts):
        if matches[index] or row.end <= start:
            continue
        # Keep IDs stable when a private partial write becomes a completed block.
        row_id = uuid5(NAMESPACE_URL, f'{recording_id}/{start:.6f}/{row.start:.3f}/{index}').hex
        if raw_ids is not None:
            raw_ids[row_id] = row.speaker
        fallback = '미지정' if allowed is not None or defer_unknown else UNKNOWN
        merged.append(replace(row, id=row_id, speaker=mapping.get(row.speaker, fallback)))
    return merged


def decode_torch(model, tokenizer, processor, samples, prompt, cancel, limit, draft, device, dtype, profile):
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList
    from .engine import check_cancel
    from .runtime import accelerator_call, move_inputs

    class Stop(StoppingCriteria):
        def __call__(self, input_ids, scores, **kwargs):
            return cancel.is_set()

    class Stream:
        def __init__(self):
            self.prompt_seen = False
            self.tokens = []

        def put(self, value):
            if not self.prompt_seen:
                self.prompt_seen = True
                return
            self.tokens.extend(value.reshape(-1).tolist())
            if draft.due():
                draft(tokenizer.decode(self.tokens, skip_special_tokens=True))

        def end(self):
            pass

    messages = [{'role': 'user', 'content': [{'type': 'audio', 'audio': 'local'},
                                              {'type': 'text', 'text': prompt}]}]
    rendered = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    started = perf_counter()
    prepared = processor(text=rendered, audio=[samples], max_length=131072, return_tensors='pt')
    profile('model_inputs', perf_counter() - started)
    streamer = Stream()
    started = perf_counter()
    with accelerator_call(device), torch.inference_mode():
        inputs = move_inputs(prepared, device, dtype)
        output = model.generate(**inputs, max_new_tokens=limit, do_sample=False, streamer=streamer,
                                stopping_criteria=StoppingCriteriaList([Stop()]))
        generated = output[0, inputs['input_ids'].shape[1]:].cpu()
    profile('asr_decode', perf_counter() - started)
    check_cancel(cancel)
    return DecodedText(tokenizer.decode(generated, skip_special_tokens=True), len(generated) >= limit)


def audible_tail(samples, last_end):
    """Flag sustained audio after the last transcript row, including early EOS."""
    import numpy as np

    seconds = len(samples) / 16000
    tail_start = round((last_end + 6) * 16000)
    tail_seconds = (len(samples) - tail_start) // 16000
    if tail_seconds < 3 or seconds - last_end < 8:
        return False
    frame = samples[tail_start:tail_start + tail_seconds * 16000].reshape((-1, 16000))
    peak = float(np.max(np.abs(samples[::8])))
    if peak <= 1e-6:
        return False
    audible = np.sqrt(np.mean(frame * frame, axis=1)) > max(.0005, peak * .025)
    return int(np.count_nonzero(audible)) >= max(3, round(tail_seconds * .15))


def prepare_decoder(key, cancel, profile):
    from . import moss, moss_mlx
    from .runtime import device_spec

    started = perf_counter()
    if key == moss_mlx.KEY:
        device, cache_bytes = 'mlx', 2
        model = moss_mlx.prepare_model()
        identity = f'{moss_mlx.MODEL_REPO}@{moss_mlx.MODEL_REVISION}'

        def decode(chunk, prompt, limit, draft):
            started = perf_counter()
            result = moss_mlx.decode(model, chunk, prompt, cancel, limit, draft=draft)
            profile('asr_decode', perf_counter() - started)
            return result
    else:
        device, dtype = device_spec()
        cache_bytes = 4 if device == 'cpu' else 2
        model, tokenizer, processor = moss.prepare_model(device, dtype)
        identity = f'{moss.MODEL_REPO}@{moss.MODEL_REVISION}'

        def decode(chunk, prompt, limit, draft):
            return decode_torch(model, tokenizer, processor, chunk, prompt, cancel, limit, draft, device, dtype, profile)

    profile('model_prepare', perf_counter() - started)
    return decode, device, cache_bytes, identity


def transcribe_moss(audio, language, count, hotwords, status, progress, cancel, partial,
                    resume, execution, profile, key, memory_policy, window_limit=None,
                    speaker_policy=None, embedding=None):
    from .engine import check_cancel
    from .resume import prepare, signature
    from .runtime import load_audio
    from .speaker_audit import SpeakerAudit, canonical

    check_cancel(cancel)
    status('녹음을 읽는 중…')
    started = perf_counter()
    samples = load_audio(audio)
    duration = len(samples) / 16000
    profile('audio_decode', perf_counter() - started)
    status('MOSS 모델 준비 중…')
    decode, device, cache_bytes, identity = prepare_decoder(key, cancel, profile)
    execution('asr', key, device)
    fixed = count if speaker_policy != 'hint' else None
    settings = signature(audio, key, language, count, hotwords, memory_policy=memory_policy,
                         speaker_policy=speaker_policy)
    doc = prepare(Transcript(str(audio.resolve()), model=identity, language=language or 'auto',
                             speaker_mode='auto' if count is None else 'fixed' if fixed else 'hint',
                             requested_speakers=count,
                             diarization_model='MOSS', processing_state='transcribing'), settings, resume)
    data = doc.resume_data
    if resume:
        draft_ids = set(data.pop('draft_ids', ()))
        doc.segments = [row for row in doc.segments if row.id not in draft_ids]
        if fixed is not None:
            from .diarization import speaker_label

            allowed = {speaker_label(index) for index in range(fixed)}
            for row in doc.segments:
                if row.speaker not in allowed and not row.speaker_edited:
                    row.speaker = '미지정'
                    if 'speaker' in row.versions:
                        row.versions['speaker']['ai'] = row.speaker
    data['duration'] = duration
    free = available_bytes(device)
    maximum = estimate_window(free, cache_bytes, memory_policy, device)
    if window_limit is not None:
        maximum = min(maximum, window_limit)
    try:
        windows = data['windows'] if resume else plan_windows(duration, maximum)
    except MemoryError as error:
        error.add_note(f'MOSS {device}: {free // 1024**2} MiB available, {maximum}s window, {memory_policy}')
        raise
    data['windows'] = windows
    if len(windows) > 1:
        status(f'메모리에 맞춰 녹음을 {len(windows)}개 구간으로 처리합니다.')
    with ExitStack() as resources:
        def open_audit():
            audit = SpeakerAudit(doc, samples, device, fixed, cancel, resident=embedding)
            resources.callback(audit.close)
            for index in data['completed']:
                if str(index) not in audit.windows:
                    start, end = windows[index]
                    rows = [row for row in doc.segments if start <= row.start < end and canonical(row.speaker)]
                    audit.record(index, start, end, rows, rows, {row.id: row.speaker for row in rows}, set())
            return audit

        return transcribe_windows(doc, samples, windows, decode, open_audit, language, count, fixed, speaker_policy,
                                  hotwords, device, status, progress, cancel, partial)


def transcribe_windows(doc, samples, windows, decode, open_audit, language, count, fixed, speaker_policy,
                       hotwords, device, status, progress, cancel, partial):
    import numpy as np
    from . import moss
    from .engine import check_cancel
    from .review_warnings import TAIL, mark_speaker, mark_text_language

    data = doc.resume_data
    recording = data['signature']['audio_sha256']
    duration = data['duration']
    partial(doc)
    index = len(data['completed'])
    saved_draft = None
    audit = open_audit() if len(windows) > 1 else None
    while index < len(windows):
        check_cancel(cancel)
        if audit and audit.poll():
            partial(doc)
        status('대사와 화자를 함께 처리 중…')
        start, end = windows[index]
        read_start = max(0., start - overlap_length(end - start)) if index else start
        chunk = samples[round(read_start * 16000):round(end * 16000)]

        def parse(raw):
            parts = moss.parse_output(raw, len(chunk) / 16000)
            for row in parts:
                row.start += read_start
                row.end += read_start
            return parts

        def save_draft(raw):
            nonlocal saved_draft
            if audit and audit.poll():
                partial(doc)
            parts = parse(raw)
            if not parts:
                return
            staged = merge_window(parts, doc.segments, start, recording, index, fixed, defer_unknown=True)
            if staged:
                for row in staged:
                    mark_text_language(row, language)
                    mark_speaker(row, row.speaker)
                until = max(row.end for row in staged)
                saved_draft = replace(doc, segments=[*doc.segments, *staged], resume_data={
                    **data, 'draft_ids': [row.id for row in staged], 'until': until})
                partial(saved_draft)

        limit = generation_budget(len(chunk) / 16000)
        if limit < 512:
            raise WindowOutputError('MOSS 결과를 생성할 문맥 공간이 부족합니다.')
        draft = DraftOutput(save_draft)
        silent = chunk.size == 0 or float(np.max(np.abs(chunk[::8]))) <= 1e-6
        incomplete_tail = False
        if silent:
            parts = []
        else:
            exhausted = False
            try:
                raw = decode(chunk, moss.transcription_prompt(language, count, hotwords,
                                                               speaker_policy=speaker_policy), limit, draft)
                parts = parse(raw)
                last_end = max((row.end - read_start for row in parts), default=0.)
                incomplete_tail = bool(parts) and (getattr(raw, 'truncated', False) or audible_tail(chunk, last_end))
            except (MemoryError, RuntimeError) as error:
                if not out_of_memory(error) or end - start < 2 * MIN_WINDOW_SECONDS:
                    raise
                exhausted = True
            if exhausted:
                release_scratch(device)
                midpoint = (start + end) / 2
                windows[index:index + 1] = [[start, midpoint], [midpoint, end]]
                if audit is None:
                    audit = open_audit()
                status(f'메모리 부족으로 남은 녹음을 더 작은 구간으로 처리합니다. 전체 {len(windows)}개 구간')
                partial(saved_draft if saved_draft is not None else doc)
                continue
        if audit:
            audit.poll()
        raw_ids, strong = {}, set()
        rows = merge_window(parts, doc.segments, start, recording, index, fixed, defer_unknown=True,
                            raw_ids=raw_ids, strong=strong)
        for row in rows:
            mark_speaker(row, row.speaker)
            mark_text_language(row, language)
        if incomplete_tail and rows:
            last = max(rows, key=lambda row: row.end)
            previous = last.review_warnings.get('text')
            last.review_warnings['text'] = f'{previous}\n{TAIL}' if previous else TAIL
        if not silent and not parts:
            data.setdefault('empty_windows', []).append(index)
        doc.segments.extend(rows)
        if audit:
            audit.record(index, start, end, parts, rows, raw_ids, strong)
        data['completed'].append(index)
        data['until'] = end
        doc.detected_speakers = len({row.speaker for row in doc.segments if re.fullmatch('[A-Z]+', row.speaker)})
        status('완료한 구간을 저장 중…')
        partial(doc)
        if audit:
            audit.poll()
        saved_draft = None
        progress(min(99, round(end * 100 / duration)))
        index += 1
    doc.segments.sort(key=lambda row: row.start)
    if audit:
        audit.finish(status, partial)
    doc.detected_speakers = len({row.speaker for row in doc.segments if re.fullmatch('[A-Z]+', row.speaker)})
    doc.processing_state = 'complete'
    data['complete'] = True
    progress(100)
    return doc
