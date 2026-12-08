"""Per-cell review notices and durable acknowledgements."""
from hashlib import sha256

from .revisions import FIELDS

SPEAKER = '화자 연결이 모호합니다. 녹음을 듣고 화자를 확인해 주세요.'
ENGLISH = '영어로 전사됨 · 원음의 언어를 확인해 주세요.'
TAIL = '이 대사 뒤에 소리가 남아 있습니다. 끝부분 누락 여부를 확인해 주세요.'
RETRY = '새 전사 결과를 이 줄과 연결할 수 없습니다. 원음을 확인해 주세요.'


def warning_token(row, field):
    reason = row.review_warnings.get(field)
    if not reason:
        return None
    ai = row.versions.get(field, {}).get('ai')
    value = getattr(row, field) if ai is None else ai
    return sha256((reason + '\0' + value).encode('utf-8')).hexdigest()


def visible_warning(row, column):
    field = FIELDS.get(column)
    token = warning_token(row, field)
    return row.review_warnings[field] if token and row.reviewed.get(field) != token else ''


def acknowledge(row, field=None):
    changed = False
    for name in (field,) if field else ('speaker', 'text'):
        if (token := warning_token(row, name)) and row.reviewed.get(name) != token:
            row.reviewed[name] = token
            changed = True
    return changed


def mark_speaker(row, label):
    if label in ('미지정', '화자 확인 필요') or label.startswith('확인 ·'):
        row.review_warnings['speaker'] = SPEAKER
    else:
        row.review_warnings.pop('speaker', None)


def mark_text_language(row, language):
    from .transcription_language import looks_like_english

    text = row.versions.get('text', {}).get('ai') or row.text
    if language == 'ko' and looks_like_english(text):
        row.review_warnings['text'] = ENGLISH
