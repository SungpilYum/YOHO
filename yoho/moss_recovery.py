"""Verify the speech covered by a MOSS-only window and repair missing stretches."""
from collections import Counter
from dataclasses import replace
import re

from .diarization import speaker_label
from .progress import length, union
from .review_warnings import TAIL
from .revisions import update_ai

RATE = 16000
LOOKBACK_SECONDS = 60
MAX_INPUT_SECONDS = 180
MAX_REPAIRS = 4
MIN_GAP_SECONDS = 10
CONTEXT_SHIFT_SECONDS = 12


def confirmed(row):
    return bool(re.fullmatch('[A-Z]+', row.speaker))


def uncovered_speech(samples, rows, start, end, ignored=()):
    """Only run voice detection on substantial uncovered parts of the recording."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    covered = union((max(start, a), min(end, b)) for a, b in (
        *[(row.start, row.end) for row in rows if row.text.strip()], *ignored))
    left = start
    for right, next_left in [*covered, (end, end)]:
        if right - left >= MIN_GAP_SECONDS:
            audio = samples[round(left * RATE):round(right * RATE)]
            spans = get_speech_timestamps(audio, VadOptions(min_silence_duration_ms=500, speech_pad_ms=50))
            if sum(span['end'] - span['start'] for span in spans) >= 4 * RATE:
                yield left, right
        left = max(left, next_left)


def repair_window(doc, samples, parts, start, read_start, end, recording, count, decode, cancel, status, device):
    from .engine import check_cancel
    from .moss import parse_output
    from .moss_job import merge_solo_window, solo_evidence, timing_anchor
    from .moss_memory import out_of_memory, release_scratch

    data = doc.resume_data
    context = data.setdefault('moss_row_context', {})
    edited = data.get('row_edit_ranges', ())
    trace = {}
    source_pass = {}
    replacements, rows = merge_solo_window(parts, doc.segments, start, read_start, end, recording, count,
                                           context, edited, trace=trace)
    primary_ids = {row.id for row in rows}
    existing_ids = {row.id for row in doc.segments}
    added = {row.id: row for row in rows}
    entries = []
    attempts = []
    empty_gap = None
    capacity = min(end - read_start, MAX_INPUT_SECONDS)

    def current_rows():
        return [replacements.get(row.id, row) for row in doc.segments] + list(added.values())

    def input_bounds(first, last, previous, shift):
        anchor = max((row.end for row in previous if confirmed(row) and row.end <= first + .01), default=None)
        left = max(0., (anchor if anchor is not None else first) - LOOKBACK_SECONDS, first - capacity / 2)
        left = min(first, left + shift)
        return left, min(last, left + capacity)

    def retry(reason, first, last, previous, *, shift=0):
        check_cancel(cancel)
        left, right = input_bounds(first, last, previous, shift)
        if right <= first + .5:
            return left, first, []
        status('빠진 대사를 복구 중…' if reason == 'missing_dialogue' else '앞선 대화로 화자를 다시 연결 중…')
        chunk = samples[round(left * RATE):round(right * RATE)]
        event = {'reason': reason, 'target_s': [round(first, 3), round(right, 3)],
                 'input_s': [round(left, 3), round(right, 3)]}
        entries.append(event)
        try:
            raw = decode(chunk)
        except (RuntimeError, MemoryError) as error:
            if not out_of_memory(error):
                raise
            release_scratch(device)
            event['outcome'] = 'memory_limit'
            return left, right, []
        result = parse_output(raw, len(chunk) / RATE)
        for row in result:
            row.start += left
            row.end += left
        event.update(rows=len(result), raw_speakers=dict(Counter(row.speaker for row in result)),
                     outcome='output' if result else 'no_timed_rows')
        return left, right, result

    # A window can contain valid early rows and still omit several minutes of speech.
    while len(entries) < MAX_REPAIRS and capacity >= MIN_GAP_SECONDS + 2:
        previous = current_rows()
        gap = next(uncovered_speech(samples, previous, start, end, [*edited, *attempts]), None)
        if gap is None:
            break
        first, last = gap
        shifted = gap == empty_gap
        left, right, candidate = retry('missing_dialogue', first, last, previous,
                                       shift=CONTEXT_SHIFT_SECONDS if shifted else 0)
        if right <= first:
            break
        changes, recovered = merge_solo_window(candidate, previous, first, left, right, recording, count,
                                               context, edited, trace=trace, owned_end=right)
        for key, row in changes.items():
            (replacements if key in existing_ids else added)[key] = row
            source_pass[key] = len(entries)
        added.update((row.id, row) for row in recovered)
        source_pass.update((row.id, len(entries)) for row in recovered)
        entries[-1]['accepted_rows'] = len(recovered)
        if not recovered and (shifted or left >= first):
            attempts.append((first, right))
        empty_gap = gap if not recovered and not shifted else None

    def unlinked(after):
        return sorted((row for row in added.values() if row.speaker == '미지정' and row.end > after),
                      key=lambda row: row.start)

    cursor = start
    while len(entries) < MAX_REPAIRS:
        unknown = unlinked(cursor)
        if len(unknown) < 3 or length((row.start, row.end) for row in unknown) < 12:
            break
        previous = current_rows()
        first = max(cursor, unknown[0].start)
        anchors = [row for row in previous if confirmed(row)]
        if not any(row.end <= first + .01 for row in anchors):
            break
        left, right, candidate = retry('speaker_link', first, min(end, first + 65), previous)
        if right <= first or not candidate:
            break
        _, _, _, verified = solo_evidence(candidate, anchors, first, left, count)
        trusted = [replace(row, speaker=verified[row.speaker]) for row in candidate if row.speaker in verified]
        _, _, _, remap = solo_evidence(parts, trusted, right, left, count)
        changed = 0
        for row in unknown:
            raw = trace.get(row.id)
            label = remap.get(raw) if row.id in primary_ids else None
            if not label and left <= row.start < right:
                label = timing_anchor(row, trusted, right)
            if label:
                update_ai(row, 'speaker', label)
                changed += 1
        entries[-1]['linked_rows'] = changed
        if not changed:
            break
        cursor = right

    # A valid local speaker is still useful when its identity cannot be tied to earlier audio.
    unresolved = {}
    for row in unlinked(start):
        raw = trace.get(row.id)
        if row.speaker == '미지정' and raw and raw != '미지정':
            group = source_pass.get(row.id, 0)
            label = unresolved.setdefault((group, raw), f'확인 · {start:.1f}/{speaker_label(len(unresolved))}')
            update_ai(row, 'speaker', label)

    remaining = list(uncovered_speech(samples, current_rows(), start, end, edited))
    if remaining:
        for first, last in remaining:
            previous = max((row for row in added.values() if row.end <= first + .01), key=lambda row: row.end, default=None)
            if previous is not None:
                previous.review_warnings['text'] = TAIL
        data.setdefault('moss_unresolved_gaps', []).extend([round(a, 3), round(b, 3)] for a, b in remaining)

    saved_trace = data.setdefault('moss_speaker_trace', {})
    for row in (*replacements.values(), *added.values()):
        if row.id in trace:
            saved_trace[row.id] = {'start_s': round(row.start, 3), 'end_s': round(row.end, 3),
                                   'raw': trace[row.id] if trace[row.id] != '미지정' else None,
                                   'linked': row.speaker, 'recovery_pass': source_pass.get(row.id, 0)}
    data.setdefault('moss_window_log', []).append({'window_s': [round(start, 3), round(end, 3)],
        'initial_last_timestamp_s': round(max((row.end for row in parts), default=0.), 3),
        'raw_speakers': dict(Counter(row.speaker for row in parts)),
        'retries': entries, 'unresolved_gaps': [[round(a, 3), round(b, 3)] for a, b in remaining]})
    return replacements, sorted(added.values(), key=lambda row: row.start)
