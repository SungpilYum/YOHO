"""Re-transcribe a selected time range while leaving its row structure intact."""
from pathlib import Path

from .domain import Transcript

CONTEXT_SECONDS = 4


def match_rows(selected, candidates, all_rows=None):
    """Accept only reciprocal, unique temporal matches."""
    reference = selected if all_rows is None else all_rows

    def overlap(left, right):
        return max(0, min(left.end, right.end) - max(left.start, right.start))

    def best(source, rows):
        ranked = sorted(((overlap(source, row), index, row) for index, row in enumerate(rows)),
                        reverse=True)
        if not ranked:
            return None
        amount, _, row = ranked[0]
        if amount < .55 * max(source.end - source.start, row.end - row.start) or amount <= 0:
            return None
        if len(ranked) > 1 and ranked[1][0] >= amount * .65:
            return None
        return row

    matches = {}
    for original in selected:
        candidate = best(original, candidates)
        if candidate is not None and best(candidate, reference) is original:
            matches[original.id] = candidate.text
    return matches


def apply_candidates(doc, ids, candidates):
    from .review_warnings import RETRY, mark_text_language
    from .revisions import update_ai

    selected = [row for row in doc.segments if row.id in ids]
    targets = match_rows(selected, candidates, doc.segments)
    for row in selected:
        if row.id in targets:
            update_ai(row, 'text', targets[row.id], prefer_user=True)
            row.review_warnings.pop('text', None)
            mark_text_language(row, 'ko')
        else:
            row.review_warnings['text'] = RETRY
    return len(targets), len(selected)


def retranscribe(config, cancel, status):
    from .engine import check_cancel
    from .moss import parse_output, transcription_prompt
    from .moss_job import DraftOutput, prepare_decoder
    from .moss_memory import generation_budget
    from .runtime import load_audio

    check_cancel(cancel)
    audio = Path(config['audio'])
    status('선택 구간의 원음을 읽는 중…')
    samples = load_audio(audio)
    first, last = config['range_review']
    left = max(0, round((first - CONTEXT_SECONDS) * 16000))
    right = min(len(samples), round((last + CONTEXT_SECONDS) * 16000))
    chunk = samples[left:right]
    duration = len(chunk) / 16000
    if not duration or generation_budget(duration) < 512:
        raise ValueError('선택 구간이 유효하지 않습니다. 더 짧은 범위를 선택해 주세요.')
    status('선택 구간을 한국어로 다시 전사 중…')
    decode, _, _, _ = prepare_decoder(config['key'], cancel, lambda *_: None)
    prompt = transcription_prompt('ko', hotwords=config.get('hotwords', ''), complete=True)
    result = decode(chunk, prompt, generation_budget(duration), DraftOutput(lambda _: None))
    check_cancel(cancel)
    offset = left / 16000
    rows = parse_output(result, duration)
    for row in rows:
        row.start += offset
        row.end += offset
    return Transcript(str(audio), rows)
