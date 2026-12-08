"""Resolve provisional speaker groups using a wider, MOSS-only comparison."""
from collections import Counter, defaultdict
from math import ceil
import re

from .moss_recovery import RATE
from .review_warnings import mark_speaker
from .revisions import update_ai

MAX_BRIDGE_SECONDS = 355
ANCHOR_LOOKBACK = 105


def ai_value(row, field):
    return row.versions.get(field, {}).get('ai', getattr(row, field))


def confirmed(label):
    return bool(label and re.fullmatch('[A-Z]+', label))


def compare_speakers(replay, reference, labels):
    from .moss_job import solo_duplicate

    evidence = defaultdict(lambda: defaultdict(dict))
    for row in replay:
        if row.speaker == '미지정':
            continue
        matches = [old for old in reference if solo_duplicate(row, old)]
        if len({old.speaker for old in matches}) != 1:
            continue
        old = max(matches, key=lambda item: min(item.end, row.end) - max(item.start, row.start))
        overlap = min(old.end, row.end) - max(old.start, row.start)
        votes = evidence[old.speaker][row.speaker]
        votes[old.id] = max(votes.get(old.id, 0.), min(5., overlap))

    summary = {label: {raw: {'rows': len(votes), 'seconds': round(sum(votes.values()), 3)}
                        for raw, votes in scores.items()} for label, scores in evidence.items()}
    anchors = defaultdict(list)
    for label, scores in summary.items():
        if confirmed(label):
            for raw, vote in scores.items():
                if vote['rows'] >= 2:
                    anchors[raw].append(label)

    aliases = {}
    for label in labels:
        ranked = sorted(summary.get(label, {}).items(), key=lambda item: item[1]['seconds'], reverse=True)
        if not ranked:
            continue
        raw, best = ranked[0]
        rivals = sum(vote['seconds'] for _, vote in ranked[1:])
        if best['rows'] < 2 or best['seconds'] < 3 or rivals > .25 * best['seconds']:
            continue
        if len(anchors[raw]) == 1:
            anchor = anchors[raw][0]
            seconds = summary[anchor][raw]['seconds']
            conflict = sum(vote['seconds'] for other, vote in summary[anchor].items() if other != raw)
            if seconds >= 3 and conflict <= .25 * seconds:
                aliases[label] = anchor
    return aliases, summary


def recover_speakers(doc, samples, through, capacity, decode, cancel, status, device):
    from dataclasses import replace
    from .engine import check_cancel
    from .moss import parse_output
    from .moss_memory import out_of_memory, release_scratch

    data = doc.resume_data
    checks = data.get('moss_boundary_checks', [])
    check_count = len(checks)
    checked = {label for check in checks for label in check['groups']}
    scopes = defaultdict(lambda: defaultdict(list))
    usable = []
    for row in sorted(doc.segments, key=lambda row: row.start):
        label, text = ai_value(row, 'speaker'), ai_value(row, 'text')
        if not label or row.revision_unmatched:
            continue
        if not confirmed(label) and not label.startswith('확인 · '):
            continue
        if label.startswith('확인 · ') and label not in checked:
            scopes[label.rpartition('/')[0]][label].append(row)
        if text:
            usable.append((row, label, text))

    for groups in scopes.values():
        groups = {label: rows for label, rows in groups.items() if len(rows) >= 2}
        if not groups:
            continue
        first = min(rows[0].start for rows in groups.values())
        # Use the first occurrence of each group as a boundary, even when resuming with later rows.
        latest = max(rows[0].start for rows in groups.values())
        left = max(0., 5 * round((first - ANCHOR_LOOKBACK) / 5))
        right = min(through, left + min(capacity, MAX_BRIDGE_SECONDS), 5 * ceil((latest + 120) / 5))
        if right < latest + 3:
            continue
        old = [replace(row, speaker=label, text=text) for row, label, text in usable
               if row.end > left and row.start < right]
        if not any(confirmed(row.speaker) for row in old):
            continue
        check_cancel(cancel)
        status('앞뒤 대화로 화자 연결을 다시 확인 중…')
        event = {'groups': list(groups), 'input_s': [round(left, 3), round(right, 3)]}
        chunk = samples[round(left * RATE):round(right * RATE)]
        try:
            raw = decode(chunk)
        except (RuntimeError, MemoryError) as error:
            if not out_of_memory(error):
                raise
            release_scratch(device)
            event['outcome'] = 'memory_limit'
        else:
            check_cancel(cancel)
            replay = [replace(row, start=row.start + left, end=row.end + left)
                      for row in parse_output(raw, len(chunk) / RATE)]
            aliases, evidence = compare_speakers(replay, old, groups)
            trace = data.get('moss_speaker_trace', {})
            for label, replacement in aliases.items():
                for row in groups[label]:
                    update_ai(row, 'speaker', replacement)
                    mark_speaker(row, replacement)
                    if row.id in trace:
                        trace[row.id]['linked'] = replacement
            event.update(outcome='linked' if aliases else 'insufficient_evidence', aliases=aliases, matches=evidence,
                         last_timestamp_s=round(max((row.end for row in replay), default=left), 3),
                         raw_speakers=dict(Counter(row.speaker for row in replay)),
                         linked_rows={label: len(groups[label]) for label in aliases})
            if aliases:
                data['speaker_revision'] = data.get('speaker_revision', 0) + 1
        data.setdefault('moss_boundary_checks', []).append(event)
    return len(data.get('moss_boundary_checks', ())) > check_count
