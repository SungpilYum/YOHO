"""End-of-transcription speaker verification using the recording's own voices."""
from collections import defaultdict
import re

import numpy as np

from .moss import parse_output
from .moss_memory import out_of_memory, release_scratch
from .moss_recovery import RATE
from .progress import length
from .review_warnings import mark_speaker
from .revisions import update_ai

MAX_INPUT = 180
PAD = round(.45 * RATE)


def references(rows, *, per_speaker=2, min_duration=2.5):
    anchors = {}
    for label in sorted({r.speaker for r in rows if re.fullmatch('[A-Z]+', r.speaker)}):
        candidates = sorted((r for r in rows if r.speaker == label and r.end > r.start
                             and r.end - r.start >= min_duration
                             and r.text.strip() and not r.review_warnings.get('speaker')
                             and r.versions.get('speaker', {}).get('user') in (None, label)),
                            key=lambda r: (r.start - r.end, r.start))
        clips = []
        for r in candidates:
            mid = (r.start + r.end) / 2
            half = min(4, r.end - r.start) / 2
            a, b = mid - half, mid + half
            if any(t.speaker != label and t.start < b and t.end > a for t in rows):
                continue
            if all(a >= y + 1 or b <= x - 1 for x, y in clips):
                clips.append((a, b))
            if len(clips) == per_speaker:
                break
        if len(clips) != per_speaker:
            return {}
        anchors[label] = clips
    return anchors if len(anchors) >= 2 else {}


def dominant(a, b, rows):
    spans = defaultdict(list)
    for row in rows:
        lo, hi = max(a, row.start), min(b, row.end)
        if hi > lo:
            spans[row.speaker].append((lo, hi))
    scores = {label: length(intervals) for label, intervals in spans.items()}
    if scores:
        best = max(scores, key=scores.get)
        if best != '미지정' and scores[best] >= max((b - a) * .5, sum(scores.values()) * .7):
            return best
    return None


def window_prefix(samples, rows, before):
    """Return one clean reference per established speaker on the synthetic input clock."""
    previous = [row for row in rows if row.end <= before and not row.revision_unmatched]
    anchors = references(previous, per_speaker=1, min_duration=0.)
    if not anchors:
        return None, {}
    pad = np.zeros(PAD, dtype=samples.dtype)
    pieces, spans = [], {}
    pos = 0
    for label, (bounds,) in anchors.items():
        start, end = bounds
        clip = samples[round(start * RATE):round(end * RATE)]
        spans[label] = (pos / RATE, (pos + len(clip)) / RATE)
        pieces.extend((clip, pad))
        pos += len(clip) + PAD
    return np.concatenate(pieces), spans


def prefix_mapping(rows, spans):
    mapping = {}
    for label, (start, end) in spans.items():
        # Still play short responses as hints, but don't certify an ID from a tiny fragment.
        if end - start < .6:
            return {}
        raw = dominant(start, end, rows)
        if raw is None or raw in mapping:
            return {}
        mapping[raw] = label
    return mapping


def classify(samples, anchors, group, decode):
    labels = list(anchors)
    pieces = [anchors[s][0] for s in labels] + [(r.start, r.end) for r in group]
    pieces.extend(anchors[s][1] for s in reversed(labels))
    audio, spans = [], []
    pad = np.zeros(PAD, dtype=samples.dtype)
    pos = 0
    for a, b in pieces:
        clip = samples[round(a * RATE):round(b * RATE)]
        audio.extend((pad, clip))
        pos += PAD
        spans.append((pos / RATE, (pos + len(clip)) / RATE))
        pos += len(clip)
    raw = decode(np.concatenate(audio))
    if getattr(raw, 'truncated', False):
        return {}
    rows = parse_output(raw, pos / RATE)
    ids = [dominant(a, b, rows) for a, b in spans]
    first = ids[:len(labels)]
    if None in first or len(set(first)) != len(labels) or first != ids[-len(labels):][::-1]:
        return {}
    mapping = dict(zip(first, labels))
    target_ids = ids[len(labels):len(labels) + len(group)]
    return {r.id: mapping[raw_id] for r, raw_id in zip(group, target_ids) if raw_id in mapping}


def recover_final(doc, samples, capacity, decode, cancel, status, partial, device):
    from .engine import check_cancel

    data = doc.resume_data
    state = data.get('moss_final_speakers', {})
    done = set(state.get('done', ()))
    targets = sorted((r for r in doc.segments if r.id not in done and not r.speaker_edited
                      and r.versions.get('speaker', {}).get('user') is None and
                      (r.speaker in ('미지정', '화자 확인 필요') or r.speaker.startswith('확인 ·'))),
                     key=lambda r: r.start)
    if not targets:
        return
    if not state:
        state = data['moss_final_speakers'] = {'anchors': references(doc.segments), 'done': []}
    anchors = state['anchors']
    if not anchors:
        return
    data['asr_complete'] = True
    partial(doc)
    cap = min(MAX_INPUT, capacity, state.get('limit', MAX_INPUT))
    fixed = sum(round(b * RATE) - round(a * RATE) + PAD for clips in anchors.values() for a, b in clips)
    cursor = 0
    while cursor < len(targets):
        check_cancel(cancel)
        end, size = cursor, fixed
        while end < len(targets):
            row = targets[end]
            cost = round(row.end * RATE) - round(row.start * RATE) + PAD
            if size + cost > cap * RATE:
                break
            size += cost
            end += 1
        updates = {}
        if end > cursor:
            status(f'마지막 화자 확인 중 · {cursor+1}–{end} / {len(targets)}행')
            try:
                updates = classify(samples, anchors, targets[cursor:end], decode)
            except (MemoryError, RuntimeError) as exc:
                if not out_of_memory(exc):
                    raise
                release_scratch(device)
                cap = state['limit'] = int(size / RATE * .85)
                continue
        else:
            end += 1  # References plus this single line exceed the device limit; leave it for review.
        check_cancel(cancel)
        for row in targets[cursor:end]:
            if row.id in updates:
                update_ai(row, 'speaker', updates[row.id], prefer_user=True)
                mark_speaker(row, row.speaker)
                trace = data.get('moss_speaker_trace', {}).get(row.id)
                if trace is not None:
                    trace['linked'] = row.speaker
            state['done'].append(row.id)
        data['speaker_revision'] = data.get('speaker_revision', 0) + 1
        partial(doc)
        cursor = end
