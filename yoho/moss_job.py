"""One MOSS context per recording, with memory-backed recovery and local IDs."""
from dataclasses import replace
from contextlib import ExitStack
from difflib import SequenceMatcher
from math import ceil
import re
from time import monotonic, perf_counter
from uuid import NAMESPACE_URL, uuid5

from .domain import Transcript
from .moss_presets import MOSS_FULL_SPEAKERS, MOSS_MLX_PRESETS, MOSS_ONLY_PRESETS
from .progress import length
from .moss_memory import (MIN_WINDOW_SECONDS, available_bytes, estimate_window, generation_budget,
                          out_of_memory, overlap_length, plan_windows, release_scratch)
from .transcription_recovery import DecodedText, WindowOutputError


UNKNOWN = '화자 확인 필요'
MAX_FORMAT_RETRY_SECONDS = 300
FORMAT_RECOVERY_SECONDS = 120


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


def solo_duplicate(left, right):
    common = min(left.end, right.end) - max(left.start, right.start)
    shortest = min(left.end - left.start, right.end - right.start)
    if common < .25 or common < .65 * shortest:
        return False
    a, b = comparable(left.text), comparable(right.text)
    if not a or not b:
        return False
    if min(len(a), len(b)) < 5:
        return a == b and abs(left.start - right.start) <= .4 and abs(left.end - right.end) <= .4
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= .84


def solo_groups(rows):
    """A model may emit a single line where its neighbor emitted two or three."""
    for index, first in enumerate(rows):
        last = first
        phrase = first.text
        for other, row in enumerate(rows[index + 1:index + 3], index + 1):
            if row.speaker != first.speaker or not -.2 <= row.start - last.end <= .7:
                break
            last = row
            phrase += ' ' + row.text
            yield replace(first, end=max(last.end, first.end), text=phrase), range(index, other + 1)


def solo_speaker_mapping(parts, boundary, matches, start, known, count):
    from collections import defaultdict
    from .diarization import speaker_label

    raw_labels = list(dict.fromkeys(row.speaker for row in parts if row.speaker != '미지정'))
    allowed = [speaker_label(i) for i in range(count)] if count else sorted(known)
    if not known:
        return dict(zip(raw_labels, allowed if count else map(speaker_label, range(len(raw_labels)))))

    scores = defaultdict(lambda: defaultdict(float))
    for index, row in enumerate(parts):
        if row.speaker == '미지정' or row.start >= start:
            continue
        exact = {old.speaker for old in matches[index] if old.speaker in known}
        timed = timing_anchor(row, boundary, start)
        if len(exact) == 1:
            label, strength = next(iter(exact)), 2.
        elif not exact and timed:
            label, strength = timed, 1.
        else:
            continue
        seconds = min(start, row.end) - row.start
        if seconds >= .6:
            scores[row.speaker][label] += strength * min(5., seconds)

    def confident(votes):
        ranked = sorted(votes, key=votes.get, reverse=True)
        if ranked:
            best = ranked[0]
            rival = votes[ranked[1]] if len(ranked) > 1 else 0.
            if votes[best] >= 1.2 and votes[best] - rival >= 1. and rival <= .65 * votes[best]:
                return best

    mapping = {}
    for raw in raw_labels:
        label = confident(scores[raw])
        if label and confident({other: votes.get(label, 0.) for other, votes in scores.items()}) == raw:
            mapping[raw] = label
    if count and len(raw_labels) == count and len(mapping) == count - 1 and set(mapping.values()) <= set(allowed):
        raw = next(raw for raw in raw_labels if raw not in mapping)
        if not scores[raw]:
            mapping[raw] = next(label for label in allowed if label not in mapping.values())
    return mapping


def solo_evidence(parts, existing, start, read_start, count):
    parts = sorted(parts, key=lambda row: row.start)
    boundary = sorted((row for row in existing if row.end > read_start and row.start < start),
                      key=lambda row: row.start)
    known = {row.speaker for row in existing
             if re.fullmatch('[A-Z]+', row.speaker) or row.speaker.startswith('확인 · ')}
    matches = [[old for old in boundary if solo_duplicate(row, old)] for row in parts]
    mapping = solo_speaker_mapping(parts, [row for row in boundary if row.speaker in known],
                                   matches, start, known, count)
    return parts, boundary, matches, mapping


def merge_solo_window(parts, existing, start, read_start, end, recording, count, context, edited_ranges=(),
                      *, trace=None, owned_end=None, hints=None):
    """Connect overlapping MOSS turns without loading a speaker embedding model."""
    from .revisions import merge

    parts, boundary, matches, mapping = solo_evidence(parts, existing, start, read_start, None if hints else count)
    if hints:
        # Trust complementary evidence, but leave conflicting IDs for final verification.
        conflicts = {raw for raw in hints.keys() & mapping.keys() if hints[raw] != mapping[raw]}
        by_label = {label: raw for raw, label in hints.items()}
        for raw, label in mapping.items():
            if label in by_label and by_label[label] != raw:
                conflicts.update((raw, by_label[label]))
        mapping = {raw: label for raw, label in (mapping | hints).items() if raw not in conflicts}
    old_groups = [group for group, _ in solo_groups(boundary)]
    grouped = {index for group, indices in solo_groups(parts)
               if any(solo_duplicate(group, old) and mapping.get(group.speaker, old.speaker) == old.speaker for old in boundary)
               for index in indices}

    def user_reviewed_time(row):
        midpoint = (row.start + row.end) / 2
        return any(low <= midpoint <= high for low, high in edited_ranges)

    replacements, added, used = {}, [], set()
    for index, raw in enumerate(parts):
        if owned_end is not None and (raw.end <= start or raw.start >= owned_end):
            continue
        speaker = mapping.get(raw.speaker, '미지정')
        compatible = [row for row in matches[index] if speaker == '미지정' or row.speaker in (speaker, '미지정')]
        old = compatible[0] if len(compatible) == 1 else None
        if old and old.id in used:
            continue
        if index in grouped or any(solo_duplicate(raw, group) and speaker in (group.speaker, '미지정') for group in old_groups):
            continue
        depth = round(max(0., min(raw.start - read_start, end - raw.end)), 3)
        if old:
            used.add(old.id)
            replace_text = depth > context.get(old.id, 0.) and not user_reviewed_time(old)
            if not (replace_text or old.speaker == '미지정' and speaker != '미지정'):
                continue
            if speaker == '미지정':
                speaker = old.speaker
            row = (replace(raw, id=old.id, speaker=speaker) if replace_text else
                   replace(old, speaker=speaker, review_warnings=dict(old.review_warnings)))
            merge(row, old, prefer_user=False)
            replacements[old.id] = row
            if trace is not None:
                trace[old.id] = raw.speaker
            if replace_text:
                context[old.id] = depth
        elif compatible:
            continue  # Multiple matching rows already account for this speech.
        elif raw.end <= start and user_reviewed_time(raw):
            continue  # A resumed overlap must respect saved row removals and merges.
        else:
            key = uuid5(NAMESPACE_URL, f'{recording}/{start:.6f}/{raw.start:.3f}/{index}').hex
            context[key] = depth
            added.append(replace(raw, id=key, speaker=speaker))
            if trace is not None:
                trace[key] = raw.speaker
    return replacements, added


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
    if key in MOSS_MLX_PRESETS:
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


def replace_pending_windows(data, index, stop, replacements, audit, *, recover_format=False):
    """Replace an unfinished span without moving its completed neighbors in audio time."""
    windows = data['windows']
    shift = len(replacements) - (stop - index)
    windows[index:stop] = replacements

    def moved(key):
        return key if key < index else key + shift

    for field in ('completed', 'empty_windows', 'silent_windows', 'format_windows'):
        if field in data:
            data[field] = [moved(key) for key in data[field] if not index <= key < stop]
    if recover_format:
        pending = data.setdefault('format_windows', [])
        pending.extend(range(index, index + len(replacements)))
    if audit:
        entries = {str(moved(int(key))): value for key, value in audit.windows.items() if not index <= int(key) < stop}
        audit.windows.clear()
        audit.windows.update(entries)
        audit.state.pop('report', None)
    data['window_revision'] = int(data.get('window_revision', 0)) + 1


def replan_pending_windows(data, maximum, *, solo, overlap, audit=None, retry_index=None, prefer_first=True):
    windows = data['windows']
    completed = set(data['completed'])
    format_windows = set(data.get('format_windows', ()))
    spans = []
    index = retry_index if retry_index is not None else 0
    while index < len(windows):
        if index in completed:
            index += 1
            continue
        stop = index + 1
        if index not in format_windows:
            while stop < len(windows) and stop not in completed and stop not in format_windows:
                stop += 1
        spans.append((index, stop))
        index = stop

    for index, stop in reversed(spans):
        start, end = windows[index][0], windows[stop - 1][1]
        relative = plan_windows(end - start, maximum, solo=solo, prior_audio=start > 0,
                                overlap=overlap, prefer_first=prefer_first and index == retry_index)
        replacements = [[start + left, start + right] for left, right in relative]
        replacements[0][0], replacements[-1][1] = start, end
        if replacements != windows[index:stop]:
            replace_pending_windows(data, index, stop, replacements, audit, recover_format=index in format_windows)


def transcribe_moss(audio, language, count, hotwords, status, progress, cancel, partial,
                    resume, execution, profile, key, memory_policy, window_limit=None,
                    speaker_policy=None, embedding=None, speaker_progress=None):
    from .engine import check_cancel
    from .resume import prepare, signature
    from .runtime import load_audio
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
    # The old policy is part of a checkpoint's identity, even though all processing now
    # uses the same adaptive planner.
    saved_policy = resume.resume_data.get('signature', {}).get('memory_policy') if resume else None
    settings = signature(audio, key, language, count, hotwords, memory_policy=saved_policy or 'maximum',
                         speaker_policy=speaker_policy)
    doc = prepare(Transcript(str(audio.resolve()), model=identity, language=language or 'auto',
                             speaker_mode='auto' if count is None else 'fixed' if fixed else 'hint',
                             requested_speakers=count,
                             diarization_model='MOSS', processing_state='transcribing'), settings, resume)
    data = doc.resume_data
    data.pop('moss_window_progress', None)
    solo = key in MOSS_ONLY_PRESETS
    full_speakers = key == MOSS_FULL_SPEAKERS
    if resume:
        draft_ids = set(data.pop('draft_ids', ()))
        doc.segments = [row for row in doc.segments if row.id not in draft_ids]
        if failed := set(data.get('empty_windows', ())):
            data['completed'] = [index for index in data['completed'] if index not in failed]
            data['format_windows'] = sorted(set(data.get('format_windows', ())) | failed)
            evidence = data.get('speaker_audit', {})
            for index in failed:
                evidence.get('windows', {}).pop(str(index), None)
            evidence.pop('report', None)
        data.pop('asr_complete', None)
        data.pop('complete', None)
        if fixed is not None:
            from .diarization import speaker_label

            allowed = {speaker_label(index) for index in range(fixed)}
            for row in doc.segments:
                if (row.speaker not in allowed and not row.speaker_edited
                        and not (solo and row.speaker.startswith('확인 · '))):
                    row.speaker = '미지정'
                    if 'speaker' in row.versions:
                        row.versions['speaker']['ai'] = row.speaker
    data['duration'] = duration
    free = available_bytes(device)
    maximum = max(MIN_WINDOW_SECONDS, estimate_window(free, cache_bytes, 'maximum', device))
    if window_limit is not None:
        maximum = min(maximum, window_limit)
    try:
        if resume:
            windows = data['windows']
            if not data.get('moss_adaptive_plan'):
                replan_pending_windows(data, maximum, solo=solo, overlap=not full_speakers)
            maximum = min(maximum, data.get('moss_input_limit', maximum))
        elif full_speakers and maximum >= 30:
            from faster_whisper.vad import get_speech_timestamps, VadOptions
            from .moss import analysis_windows

            speech = get_speech_timestamps(samples, VadOptions(min_silence_duration_ms=350))
            windows = [list(bounds) for bounds in analysis_windows(duration, speech)]
        else:
            windows = plan_windows(duration, maximum, solo=solo)
    except MemoryError as error:
        error.add_note(f'MOSS {device}: {free // 1024**2} MiB available, {maximum}s window, {memory_policy}')
        raise
    data['windows'] = windows
    data['moss_adaptive_plan'] = True
    if len(windows) > 1 and not full_speakers:
        status(f'메모리에 맞춰 녹음을 {len(windows)}개 구간으로 처리합니다.')
    with ExitStack() as resources:
        def open_audit():
            from .speaker_audit import SpeakerAudit, canonical

            audit = SpeakerAudit(doc, samples, device, fixed, cancel, resident=embedding)
            resources.callback(audit.close)
            for index in data['completed']:
                if str(index) not in audit.windows:
                    start, end = windows[index]
                    rows = [row for row in doc.segments if start <= row.start < end and canonical(row.speaker)]
                    audit.record(index, start, end, rows, rows, {row.id: row.speaker for row in rows}, set())
            return audit

        whole = None
        if full_speakers:
            from .moss_full_speakers import FullSpeakerPass
            from .speaker_process import SpeakerSession

            doc.diarization_model = 'MOSS + pyannote·ERes2Net'
            report = speaker_progress or (lambda *_: None)
            execution('speakers', 'full-speakers', 'cpu')
            session = resources.enter_context(SpeakerSession(cancel, lambda value: report('analyze', value), provider='cpu'))
            whole = FullSpeakerPass(doc, samples, fixed, session, profile, report)
        return transcribe_windows(doc, samples, windows, decode, None if solo or whole else open_audit,
                                  language, count, fixed, speaker_policy, hotwords, device, status, progress, cancel, partial,
                                  whole=whole, bridge_capacity=maximum)


def transcribe_windows(doc, samples, windows, decode, open_audit, language, count, fixed, speaker_policy,
                       hotwords, device, status, progress, cancel, partial, *, whole=None, bridge_capacity=0):
    import numpy as np
    from . import moss
    from .engine import check_cancel
    from .review_warnings import TAIL, mark_speaker, mark_text_language

    data = doc.resume_data
    recording = data['signature']['audio_sha256']
    duration = data['duration']
    partial(doc)
    index = 0
    saved_draft = None
    solo = open_audit is None and whole is None
    if solo:
        from .moss_recovery import repair_window
        from .moss_final_speakers import prefix_mapping, recover_final, window_prefix

        def retry_audio(chunk):
            return decode(chunk, moss.transcription_prompt(language, count, hotwords, complete=True,
                          speaker_policy=speaker_policy, require_timestamps=True),
                          generation_budget(len(chunk) / 16000), DraftOutput(lambda _: None))

        def replay(chunk):
            return decode(chunk, moss.transcription_prompt(language, count, hotwords,
                          speaker_policy=speaker_policy, require_timestamps=True),
                          generation_budget(len(chunk) / 16000), DraftOutput(lambda _: None))

        # Older checkpoints could mark a window complete even with a missing tail.
        completed = data['completed']
        if completed and len(completed) < len(windows) and not data.get('moss_window_log'):
            last = max(completed)
            start, end = windows[last]
            saved = max((row for row in doc.segments if start <= row.start < end),
                        key=lambda row: row.end, default=None)
            if saved and TAIL in saved.review_warnings.get('text', '') and saved.end < end:
                read_start = max(0., saved.end - overlap_length(end - start, solo=True))
                _, repaired = repair_window(doc, samples, [], saved.end, read_start, end, recording,
                                            fixed, retry_audio, cancel, status, device)
                if not data['moss_window_log'][-1]['unresolved_gaps']:
                    warnings = [warning for warning in saved.review_warnings.pop('text').splitlines() if warning != TAIL]
                    if warnings:
                        saved.review_warnings['text'] = '\n'.join(warnings)
                for row in repaired:
                    mark_speaker(row, row.speaker)
                    mark_text_language(row, language)
                doc.segments.extend(repaired)
                partial(doc)
    audit = open_audit() if open_audit and len(windows) > 1 else None
    unhinted_retry = None
    while index < len(windows):
        check_cancel(cancel)
        if index in data['completed']:
            index += 1
            continue
        if (audit and audit.poll()) or (whole and whole.poll()):
            partial(doc)
        start, end = windows[index]
        recovering = index in data.get('format_windows', ())
        status('시간표시가 빠진 구간을 다시 전사 중…' if recovering else '대사와 화자를 함께 처리 중…')
        read_start = max(0., start - overlap_length(end - start, solo=solo)) if index and whole is None else start
        chunk = samples[round(read_start * 16000):round(end * 16000)]
        silent = chunk.size == 0 or float(np.max(np.abs(chunk[::8]))) <= 1e-6
        prefix, spans = None, {}
        if solo and start > 0 and not silent and unhinted_retry != (start, end):
            prefix, spans = window_prefix(samples, doc.segments, start)
        offset = len(prefix) / 16000 if prefix is not None else 0.
        if offset and bridge_capacity and offset + len(chunk) / 16000 > bridge_capacity + .0001:
            available = int(bridge_capacity - offset)
            if available >= MIN_WINDOW_SECONDS:
                replan_pending_windows(data, available, solo=True, overlap=True, retry_index=index, prefer_first=False)
                partial(doc)
                continue
            # Keep native overlap and final review when the references alone exhaust the budget.
            prefix, spans, offset = None, {}, 0.
        model_audio = np.concatenate((prefix, chunk)) if offset else chunk
        prefix_labels = list(spans)
        last_reference_end = max((end_s for _, end_s in spans.values()), default=0.)
        hints = {}
        if len(windows) > 1:
            data['moss_window_progress'] = {'index': index, 'percent': 0}

        def recording_rows(decoded):
            parts = []
            for row in decoded:
                if row.end <= offset or row.start < last_reference_end:
                    continue
                parts.append(replace(row, start=read_start + max(0., row.start - offset),
                                     end=read_start + (row.end - offset)))
            return parts

        def save_draft(raw):
            nonlocal saved_draft
            if (audit and audit.poll()) or (whole and whole.poll()):
                partial(doc)
            parts = recording_rows(moss.parse_output(raw, len(model_audio) / 16000))
            if not parts:
                return
            state = data.get('moss_window_progress')
            if state is not None:
                tail = max(row.end for row in parts)
                percent = min(99, max(0, int(100 * (tail - read_start) / (end - read_start))))
                state['percent'] = max(state['percent'], percent)
            if (solo or whole) and state is not None:
                partial(doc)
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
            elif state is not None:
                partial(doc)

        limit = generation_budget(len(model_audio) / 16000)
        if limit < 512:
            raise WindowOutputError('MOSS 결과를 생성할 문맥 공간이 부족합니다.')
        draft = DraftOutput(save_draft)
        incomplete_tail = False
        needs_split = None
        if silent:
            parts = []
        elif recovering and end - start > MAX_FORMAT_RETRY_SECONDS:
            needs_split = 'format'
        else:
            try:
                def recognize(require_format):
                    raw = decode(model_audio, moss.transcription_prompt(
                        language, count, hotwords, complete=require_format, speaker_policy=speaker_policy,
                        require_timestamps=solo or (require_format and end - start <= FORMAT_RECOVERY_SECONDS)),
                        limit, draft)
                    decoded = moss.parse_output(raw, len(model_audio) / 16000)
                    return raw, decoded, recording_rows(decoded)

                raw, decoded, parts = recognize(recovering)
                if spans and (not parts or any(row.start < last_reference_end and
                                               row.end > offset for row in decoded)):
                    # Model merged the splice or only transcribed references. Recover the native audio.
                    model_audio, offset, last_reference_end, spans = chunk, 0., 0., {}
                    limit = generation_budget(len(chunk) / 16000)
                    raw, decoded, parts = recognize(True)
                elif not parts and not recovering and end - start <= MAX_FORMAT_RETRY_SECONDS:
                    status('시간표시가 빠진 구간을 다시 전사 중…')
                    if state := data.get('moss_window_progress'):
                        state['percent'] = 0
                        partial(doc)
                    raw, decoded, parts = recognize(True)
                if spans:
                    hints = prefix_mapping(decoded, spans)
                if not parts:
                    needs_split = 'format'
                last_end = max((row.end - read_start for row in parts), default=0.)
                incomplete_tail = bool(parts) and (getattr(raw, 'truncated', False) or audible_tail(chunk, last_end))
            except (MemoryError, RuntimeError) as error:
                if not out_of_memory(error):
                    raise
                if end - read_start <= MIN_WINDOW_SECONDS:
                    if not offset:
                        raise
                    unhinted_retry = (start, end)
                    release_scratch(device)
                    continue
                needs_split = 'memory'
        if needs_split:
            if needs_split == 'format' and end - start < 2 * MIN_WINDOW_SECONDS:
                data['empty_windows'] = sorted(set(data.get('empty_windows', ())) | {index})
                data['format_windows'] = sorted(set(data.get('format_windows', ())) | {index})
                partial(doc)
                from .progress import clock_text
                raise WindowOutputError(f'{clock_text(start)}–{clock_text(end)} 구간에서 시간표시가 있는 대사를 읽지 못했습니다.')
            if needs_split == 'memory':
                from .moss_memory import MEMORY_RETRY_FRACTION

                release_scratch(device)
                reduced = max(MIN_WINDOW_SECONDS, int((end - read_start) * MEMORY_RETRY_FRACTION))
                bridge_capacity = min(bridge_capacity or reduced, reduced)
                data['moss_input_limit'] = bridge_capacity
                replan_pending_windows(data, bridge_capacity, solo=solo, overlap=whole is None,
                                       audit=audit, retry_index=index)
                message = f'메모리 부족 · 겹침 포함 최대 {bridge_capacity}초로 다시 시도합니다.'
            else:
                reserve = overlap_length(FORMAT_RECOVERY_SECONDS / 2, solo=True) if solo else overlap_length(FORMAT_RECOVERY_SECONDS)
                pieces = max(2, ceil((end - start) / (FORMAT_RECOVERY_SECONDS - reserve)))
                edges = [start + (end - start) * part / pieces for part in range(pieces)] + [end]
                replace_pending_windows(data, index, index + 1, [list(pair) for pair in zip(edges, edges[1:])],
                                        audit, recover_format=True)
                message = '시간표시가 빠져 해당 구간을 더 작게 나눠 전사합니다.'
                saved_draft = None
            data.pop('moss_window_progress', None)
            if audit is None and open_audit:
                audit = open_audit()
            status(f'{message} 전체 {len(windows)}개 구간')
            if saved_draft is not None:
                saved_draft.resume_data = {**data, 'draft_ids': saved_draft.resume_data['draft_ids'],
                                          'until': saved_draft.resume_data['until']}
            partial(saved_draft if saved_draft is not None else doc)
            continue
        if audit:
            audit.poll()
        raw_ids, strong = {}, set()
        replacements = {}
        if whole:
            whole.poll()
            rows = whole.add(parts, start, recording)
        elif solo:
            replacements, rows = repair_window(doc, samples, parts, start, read_start, end, recording,
                                               fixed, retry_audio, cancel, status, device, hints=hints)
            if prefix is not None:
                data['moss_window_log'][-1]['speaker_hints'] = {
                    'seconds': len(prefix) / 16000, 'speakers': list(prefix_labels), 'recognized': hints}
        else:
            rows = merge_window(parts, doc.segments, start, recording, index, fixed, defer_unknown=True,
                                raw_ids=raw_ids, strong=strong)
        for row in (*rows, *replacements.values()):
            mark_speaker(row, row.speaker)
            mark_text_language(row, language)
        if incomplete_tail and rows and not solo:
            last = max(rows, key=lambda row: row.end)
            previous = last.review_warnings.get('text')
            last.review_warnings['text'] = f'{previous}\n{TAIL}' if previous else TAIL
        if replacements:
            doc.segments = [replacements.get(row.id, row) for row in doc.segments]
        doc.segments.extend(rows)
        for field in ('empty_windows', 'format_windows'):
            if index in data.get(field, ()):
                data[field].remove(index)
        if audit:
            audit.record(index, start, end, parts, rows, raw_ids, strong)
        data['completed'] = sorted([*data['completed'], index])
        data.pop('moss_window_progress', None)
        data['until'] = max(data.get('until', 0), end)
        doc.detected_speakers = len({row.speaker for row in doc.segments if re.fullmatch('[A-Z]+', row.speaker)})
        status('완료한 구간을 저장 중…')
        partial(doc)
        if audit:
            audit.poll()
        saved_draft = None
        progress(min(99, round(length(windows[number] for number in data['completed']) * 100 / duration)))
        index += 1
    if solo:
        if bridge_capacity:
            recover_final(doc, samples, bridge_capacity, replay, cancel, status, partial, device)
        from .domain import insert_silence_rows
        insert_silence_rows(doc)
    doc.segments.sort(key=lambda row: row.start)
    if audit:
        audit.finish(status, partial)
    if whole and whole.task is not None:
        if not whole.task.done():
            data['asr_complete'] = True
            status('전사 완료 · 전체 화자 분석 중…')
            partial(doc)
        if whole.poll(wait=True):
            partial(doc)
    doc.detected_speakers = len({row.speaker for row in doc.segments if re.fullmatch('[A-Z]+', row.speaker)})
    doc.processing_state = 'complete'
    data['complete'] = True
    progress(100)
    return doc
