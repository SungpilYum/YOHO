"""Editable transcript row operations and their reversible changes."""
from copy import deepcopy
from dataclasses import dataclass
from uuid import uuid4

from .domain import Segment
from .revisions import edit, is_edited
from .review_warnings import visible_warning


@dataclass(frozen=True)
class RowEdit:
    before: tuple[Segment, ...]
    after: tuple[Segment, ...]
    previous_id: str | None
    following_id: str | None
    before_focus: str | None
    after_focus: str | None
    column: int
    before_ranges: tuple[tuple[float, float], ...]
    after_ranges: tuple[tuple[float, float], ...]


def insertion_bounds(previous, following, position, duration):
    if previous is not None and following is not None:
        return previous.start, max(previous.start, following.end)
    if following is not None:
        return 0., following.end
    if previous is not None:
        return previous.start, max(previous.end, duration)
    return (0., duration) if duration > 0 else (position, position)


def split_row(row, at, cursor=None):
    """Keep the complete AI alternative if no reliable AI text split exists."""
    first, second = deepcopy(row), deepcopy(row)
    first.end = second.start = at
    second.id = uuid4().hex
    second.expression = second.expression_source = ''
    second.expression_evidence = {}
    second.versions.pop('expression', None)
    if cursor is None:
        second.text = ''
        second.text_edited = False
        second.versions.pop('text', None)
        second.review_warnings.pop('text', None)
        second.reviewed.pop('text', None)
        return first, second

    # Qt text cursor offsets are in UTF-16 code units, including supplementary characters.
    encoded = row.text.encode('utf-16-le')
    cut = max(0, min(len(encoded), cursor * 2))
    if 0 < cut < len(encoded) and 0xDC00 <= int.from_bytes(encoded[cut:cut + 2], 'little') <= 0xDFFF:
        cut += 2
    first_text = encoded[:cut].decode('utf-16-le').rstrip()
    second_text = encoded[cut:].decode('utf-16-le').lstrip()
    original = row.versions.get('text', {}).get('ai', None if row.text_edited else row.text)
    can_split_original = original == row.text
    for part, text, alternative in ((first, first_text, first_text if can_split_original else original),
                                    (second, second_text, second_text if can_split_original else None)):
        part.text = text
        part.text_edited = True
        part.versions['text'] = {'ai': alternative, 'user': text, 'active': 'user'}
        part.reviewed.pop('text', None)
    return first, second


def merged_row(rows):
    result = deepcopy(rows[0])
    result.start = min(row.start for row in rows)
    result.end = max(row.end for row in rows)
    result.reviewed = {}
    for field in ('speaker', 'text'):
        warnings = dict.fromkeys(row.review_warnings[field] for row in rows if row.review_warnings.get(field))
        if warnings:
            result.review_warnings[field] = '\n'.join(warnings)
    for field in ('text', 'expression'):
        separator = ' ' if field == 'text' else '\n'
        visible = separator.join(text for row in rows if (text := getattr(row, field).strip()))
        if field == 'expression' and not visible and not any(row.expression for row in rows):
            continue
        originals = [row.versions.get(field, {}).get('ai', None if is_edited(row, field) else getattr(row, field))
                     for row in rows]
        ai = None if None in originals else separator.join(text for value in originals if (text := value.strip()))
        result.versions[field] = {'ai': ai, 'user': visible, 'active': 'user'}
        setattr(result, field, visible)
        if field == 'text':
            result.text_edited = True
        else:
            result.expression_source = 'edited'
            result.expression_evidence = {}
    if any(row.speaker != result.speaker for row in rows[1:]):
        edit(result, 'speaker', '미지정')
    return result


def consecutive_runs(rows):
    """Half-open runs of adjacent rows with the same, reviewable identity resolved."""
    previous = None
    start = 0
    for index, row in enumerate(rows):
        label = row.speaker
        uncertain = (label in ('', '미지정', '화자 확인 필요') or label.startswith('확인 ·')
                     or row.revision_unmatched or visible_warning(row, 2))
        speaker = None if uncertain else label
        if speaker is None or speaker != previous:
            if previous and index - start > 1:
                yield start, index
            start = index
        previous = speaker
    if previous and len(rows) - start > 1:
        yield start, len(rows)


def merged_turn(rows):
    """Combine the visible values without treating an untouched AI turn as edited."""
    result = merged_row(rows)
    for field, separator in (('text', ' '), ('expression', '\n'), ('speaker', None)):
        def combine(values):
            if any(value is None for value in values):
                return None
            if separator is None:
                return values[0] if len(set(values)) == 1 else None
            return separator.join(value.strip() for value in values if value.strip())

        originals, alternatives = [], []
        has_user = active_user = False
        for row in rows:
            current = getattr(row, field)
            version = row.versions.get(field, {})
            edited = is_edited(row, field)
            originals.append(version.get('ai', None if edited else current))
            alt = version.get('user')
            alternatives.append(current if alt is None else alt)
            has_user |= edited or alt is not None
            active_user |= edited
        display = getattr(result, field)
        result.versions[field] = {'ai': combine(originals), 'active': 'user' if active_user else 'ai',
                                  'user': display if active_user else combine(alternatives) if has_user else None}
        if field == 'expression':
            result.expression_source = 'edited' if active_user else 'auto' if display else ''
        else:
            setattr(result, field + '_edited', active_user)
    # Retain the original timing and per-cell alternatives, including mixed active versions.
    from dataclasses import asdict
    result.versions['text']['parts'] = [asdict(row) for row in rows]
    result.review_warnings = {field: '\n'.join(dict.fromkeys(reasons))
                              for column, field in ((2, 'speaker'), (3, 'text'))
                              if (reasons := [reason for row in rows if (reason := visible_warning(row, column))])}
    return result
