"""Whisper Turbo with an independent whole-recording speaker timeline."""
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from threading import Event
from time import perf_counter

import numpy as np

from .diarization import speaker_label
from .domain import Segment
from .engine import check_cancel
from .runtime import cached_model
from .speaker_update import merge_speaker
from .wpe_speakers import FPS, WholeRecordingSpeakers


UNKNOWN = '미지정'
PROVISIONAL = '화자 근거가 부족해 임시로 배정했습니다. 녹음을 듣고 화자를 확인해 주세요.'


class SpeakerLabels:
    def __init__(self, timeline):
        self.raw = timeline.raw
        self.exclusive = timeline.exclusive
        self.ends = [end for _, end, _ in self.exclusive]
        self.votes = timeline.probabilities
        durations = {}
        for start, end, speaker in self.raw:
            durations[speaker] = durations.get(speaker, 0.) + end - start
        self.default = max(durations, key=durations.get) if durations else 'A'

    def word(self, a, b):
        rank = ((-1., 0., 0.), UNKNOWN)
        index = bisect_left(self.ends, a - .20)
        while index < len(self.exclusive):
            start, end, speaker = self.exclusive[index]
            if start > b + .20:
                break
            overlap = max(0., min(b, end) - max(a, start))
            gap = max(a - end, start - b, 0.)
            rank = max(rank, ((overlap, -gap, -abs((a+b-start-end)/2)), speaker))
            index += 1
        return rank[1] if rank[0][0] > 0 or (rank[0][0] == 0 and -rank[0][1] <= .20) else UNKNOWN

    def fallback(self, start, end):
        a, b = max(0, round(start * FPS)), round(end * FPS)
        if self.votes.shape[1]:
            soft = self.votes[a:b].sum(axis=0)
            best = soft.max()
            if best > 0 and np.count_nonzero(soft == best) == 1:
                return speaker_label(int(soft.argmax()))
        left = max((turn for turn in self.raw if 0 <= start-turn[1] <= 1),
                   key=lambda turn: turn[1], default=None)
        right = min((turn for turn in self.raw if 0 <= turn[0]-end <= 1),
                    key=lambda turn: turn[0], default=None)
        nearby = [turn for turn in (left, right) if turn]
        if nearby:
            return min(nearby, key=lambda turn: max(start-turn[1], turn[0]-end))[2]
        return self.default


def edited(row):
    return (row.text_edited or row.speaker_edited or row.expression_source == 'edited' or
            any(version.get('user') is not None for version in row.versions.values()))


def attach_speakers(doc, timeline):
    labels = SpeakerLabels(timeline)
    evidence = doc.resume_data.get('wpe_words', {})
    result = []
    for parent in doc.segments:
        if edited(parent):
            groups = [(parent, labels.word(parent.start, parent.end))]
        else:
            groups = []
            words = evidence.get(parent.id) or [(parent.start, parent.end, parent.text)]
            for start, end, text in words:
                speaker = labels.word(start, end)
                if groups and groups[-1][1] == speaker:
                    row = groups[-1][0]
                    row.end = max(row.end, end)
                    row.text += text
                else:
                    row = Segment(start, end, text, id=parent.id) if not groups else Segment(start, end, text)
                    groups.append((row, speaker))
        for row, speaker in groups:
            provisional = speaker == UNKNOWN
            speaker = labels.fallback(row.start, row.end) if provisional else speaker
            merge_speaker(row, speaker)
            if provisional and not row.speaker_edited:
                row.review_warnings['speaker'] = PROVISIONAL
            else:
                row.review_warnings.pop('speaker', None)
            row.text = row.text.strip()
            result.append(row)
    doc.segments = result
    doc.detected_speakers = len({row.speaker for row in result})
    doc.resume_data['wpe_provisional_count'] = sum(row.review_warnings.get('speaker') == PROVISIONAL for row in result)


class SpeakerCancellation:
    def __init__(self, cancel):
        self.cancel = cancel
        self.stop = Event()

    def is_set(self):
        return self.cancel.is_set() or self.stop.is_set()


def transcribe_wpe(doc, rows, samples, offset, count, policy, status, progress, partial,
                   cancel, execution, profile, speaker_progress):
    data = doc.resume_data
    doc.diarization_model = 'Pyannote · ERes2Net'
    doc.requested_speakers = count
    doc.speaker_mode = 'auto' if count is None else 'hint' if policy == 'hint' else 'fixed'
    words = data.setdefault('wpe_words', {})
    drafts = data.setdefault('draft_ids', [])
    data.pop('complete', None)
    speaker_cancel = SpeakerCancellation(cancel)

    def analyze():
        began = perf_counter()
        analyzer = cached_model('wpe-speakers', WholeRecordingSpeakers)
        timeline = analyzer.analyze(samples, count, policy != 'hint', speaker_cancel,
                                    lambda value: speaker_progress('analyze', value))
        profile('wpe_diarization', perf_counter() - began)
        return timeline

    execution('speakers', 'wpe-speakers', 'cpu')
    speaker_progress('prepare', 0)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(analyze)
        try:
            partial(doc)
            if not data.get('asr_complete'):
                status('음성을 텍스트로 변환 중…')
                saved_at = began = perf_counter()
                for part, language in rows:
                    now = perf_counter()
                    profile('asr_decode', now - began)
                    check_cancel(cancel)
                    doc.language = language
                    end = float(part.end) + offset
                    data['until'] = max(data['until'], end)
                    if part.text.strip():
                        row = Segment(float(part.start) + offset, end, part.text.strip())
                        timed = [(float(w.start) + offset, float(w.end) + offset, w.word)
                                 for w in part.words or () if w.end >= w.start and w.word.strip()]
                        if ''.join(''.join(word for _, _, word in timed).split()) == ''.join(row.text.split()):
                            words[row.id] = timed
                        doc.segments.append(row)
                        drafts.append(row.id)
                    if now - saved_at >= .50 or len(doc.segments) == 1:
                        partial(doc)
                        saved_at = now
                    progress(min(99, round(end / max(data['duration'], .01) * 100)))
                    began = perf_counter()
                data['asr_complete'] = True
                data['speaker_revision'] = data.get('speaker_revision', 0) + 1
                partial(doc)
            status('전사 완료 · 화자 연결 중…')
            while True:
                check_cancel(cancel)
                try:
                    timeline = future.result(timeout=.1)
                    break
                except TimeoutError:
                    if future.done():
                        raise
            check_cancel(cancel)
            attach_speakers(doc, timeline)
            data.pop('draft_ids', None)
            data.pop('wpe_words', None)
            data['speaker_revision'] = data.get('speaker_revision', 0) + 1
            data['complete'] = True
            doc.processing_state = 'complete'
            speaker_progress('complete', 100)
            progress(100)
            return doc
        finally:
            speaker_cancel.stop.set()
            if not data.get('complete'):
                partial(doc)
