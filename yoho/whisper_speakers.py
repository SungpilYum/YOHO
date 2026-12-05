"""Extract speaker vectors behind Whisper and connect them across the recording."""
from contextlib import ExitStack
from math import ceil
from time import perf_counter

import numpy as np

from .diarization import EMBEDDING_REVISION, model_path, speaker_label
from .domain import Segment
from .speaker_audit import fit_clusters
from .speaker_embedding import EmbeddingWorker, RATE, SpeakerBootstrapError, unit, unpack
from .speaker_update import merge_speaker


BATCH_ROWS = 6
MIN_CLIP_SECONDS = 1.2
TURN_PAUSE_SECONDS = .55
MIN_MATCH = .40
MIN_MARGIN = .10


def speech_clips(row):
    span = row.end - row.start
    if span < MIN_CLIP_SECONDS:
        return []
    count = ceil(span / 4)
    return [[row.start + span * i / count, row.start + span * (i + 1) / count] for i in range(count)]


def dialogue_rows(part, offset):
    """Split at timed pauses before publishing editable row IDs."""
    words = getattr(part, 'words', None) or ()
    text = part.text.strip()
    if not text:
        return []
    if len(words) < 2 or ' '.join(''.join(word.word for word in words).split()) != ' '.join(text.split()):
        return [Segment(float(part.start) + offset, float(part.end) + offset, text)]
    boundaries = [0, *(i for i in range(1, len(words)) if words[i].start - words[i - 1].end >= TURN_PAUSE_SECONDS), len(words)]
    if len(boundaries) == 2:
        return [Segment(float(part.start) + offset, float(part.end) + offset, text)]
    return [Segment(float(words[a].start) + offset, float(words[b - 1].end) + offset,
                    ''.join(word.word for word in words[a:b]).strip()) for a, b in zip(boundaries, boundaries[1:])]


def silhouette(points, labels):
    sample = np.linspace(0, len(points) - 1, min(256, len(points)), dtype=int)
    labels = labels[sample]
    kinds = np.unique(labels)
    if len(kinds) < 2 or len(kinds) == len(sample):
        return None
    selected = points[sample]
    distances = np.maximum(0, 1 - selected @ selected.T)
    values = []
    for index, row in enumerate(distances):
        same = labels == labels[index]
        size = int(same.sum())
        if size < 2:
            values.append(0.)
            continue
        within = (row[same].sum() - row[index]) / (size - 1)
        other = min(row[labels == label].mean() for label in kinds if label != labels[index])
        values.append((other - within) / max(other, within, 1e-9))
    return float(np.mean(values))


def cluster(points, expected, fixed):
    center = unit(points.mean(axis=0))
    count = len(points)
    candidates = {1: (np.stack([center]), np.zeros(count, dtype=int), None)}
    automatic_limit = min(12, max(2, round(count**.5)))
    maximum = min(count, expected if fixed and expected else max(automatic_limit, (expected or 0) + 1))
    exemplars = [points[int(np.argmax(points @ center))]]
    for size in range(2, maximum + 1):
        distances = np.max(points @ np.stack(exemplars).T, axis=1)
        choice = int(np.argmin(distances))
        if distances[choice] > .999:
            break
        exemplars.append(points[choice])
        names = list(range(size))
        centers, labels = fit_clusters(points, names, dict(enumerate(exemplars)))
        sizes = np.bincount(labels, minlength=size)
        if np.any(sizes == 0) or (size != expected and np.any(sizes < 2)):
            continue
        candidates[size] = (centers, labels, silhouette(points, labels))
    best = max(candidates, key=lambda n: (candidates[n][2] or 0.) - .02 * (n - 1))
    if fixed and expected:
        best = max(candidates)
    elif expected in candidates and (expected == 1 or (candidates[expected][2] or 0.) >= .15
                                     or (candidates[expected][2] or 0.) + .06 >= (candidates[best][2] or 0.)):
        best = expected
    centers, labels, score = candidates[best]
    order = sorted(range(len(centers)), key=lambda label: int(np.flatnonzero(labels == label)[0]))
    return centers[order], score


def finish_speakers(doc, evidence, count, fixed):
    from .review_warnings import SPEAKER, mark_speaker

    points_by_row = {row.id: [unpack(value) for value in evidence[row.id]['vectors']]
                     for row in doc.segments if row.id in evidence}
    points = [point for group in points_by_row.values() for point in group]
    centers, score = cluster(np.stack(points), count, fixed) if points else ([], None)
    names = [speaker_label(i) for i in range(len(centers))]
    warned = 0
    for row in doc.segments:
        vectors = points_by_row.get(row.id) or ()
        label = '미지정'
        weak = True
        if vectors and names:
            scores = np.stack(vectors) @ np.stack(centers).T
            means = np.median(scores, axis=0)
            ranked = np.argsort(means)
            best = ranked[-1]
            mixed = len(set(np.argmax(scores, axis=1))) > 1
            if not mixed and means[best] >= MIN_MATCH:
                label = names[best]
                weak = len(names) > 1 and means[best] - means[ranked[-2]] < MIN_MARGIN
        merge_speaker(row, label)
        mark_speaker(row, label)
        if weak:
            row.review_warnings['speaker'] = SPEAKER
            warned += 1
    doc.detected_speakers = len({row.speaker for row in doc.segments if row.speaker != '미지정'})
    doc.resume_data['parallel_speaker_report'] = {'silhouette': score, 'samples': len(points),
        'review_rows': warned, 'speaker_count_review': bool(count and (doc.detected_speakers != count
            or count > 1 and (score is None or score < .15)))}


class VectorQueue:
    def __init__(self, samples, rows, evidence, resident, resources):
        self.samples = samples
        self.rows = rows
        self.evidence = evidence
        self.resident = resident
        self.resources = resources
        self.model = model_path() / 'embedding.onnx'
        self.worker = None
        self.active = []
        self.retry = False
        self.error = None

    def poll(self, wait=0):
        if self.error:
            return False
        changed = False
        try:
            if self.active:
                result = self.worker.result(wait)
                if result is None:
                    return False
                for key in self.active:
                    self.evidence[key]['vectors'] = result.get(key, [])
                self.active = []
                changed = True
            batch = {}
            for row in self.rows:
                item = self.evidence[row.id]
                if 'vectors' in item:
                    continue
                if not item['clips']:
                    item['vectors'] = []
                    changed = True
                    continue
                batch[row.id] = [self.samples[round(a * RATE):round(b * RATE)].copy() for a, b in item['clips']]
                if len(batch) == BATCH_ROWS:
                    break
            if batch:
                if self.worker is None:
                    if not self.model.is_file():
                        raise OSError('동봉된 화자 모델을 읽을 수 없습니다.')
                    if self.resident:
                        self.worker = self.resident.prepare(self.model, 2)
                    else:
                        self.worker = EmbeddingWorker(self.model, 2)
                        self.resources.callback(self.worker.close)
                self.worker.submit(batch)
                self.active = list(batch)
                if self.resident:
                    self.resident.submissions += 1
        except SpeakerBootstrapError as error:
            if self.retry:
                self.error = error
            else:
                self.retry = True
                (self.resident or self.worker).close()
                self.worker = None
                self.active = []
        except (OSError, RuntimeError, ValueError) as error:
            self.error = error
        return changed


def transcribe_with_speakers(doc, rows, samples, offset, count, policy, resident,
                             status, progress, partial, cancel, execution, profile):
    from .engine import check_cancel

    data = doc.resume_data
    doc.speaker_mode = 'auto' if count is None else 'hint' if policy != 'fixed' else 'fixed'
    doc.requested_speakers = count
    doc.diarization_model = 'ERes2Net'
    vectors = data.setdefault('parallel_speakers', {'model': EMBEDDING_REVISION, 'rows': {}})
    evidence = vectors['rows']
    for row in doc.segments:
        evidence.setdefault(row.id, {'clips': speech_clips(row)})
    previously_done = sum('vectors' in value for value in evidence.values())
    last_published = 0.
    data.pop('complete', None)
    data.pop('parallel_speaker_report', None)
    execution('speakers', 'ERes2Net', 'cpu')

    def publish(phase, *, force=False):
        nonlocal last_published
        now = perf_counter()
        if not force and now - last_published < .45:
            return
        last_published = now
        done = sum('vectors' in value for value in evidence.values()) - previously_done
        data['speaker_revision'] = data.get('speaker_revision', 0) + 1
        data['parallel_progress'] = dict(phase=phase, done=done, total=len(evidence) - previously_done)
        partial(doc)

    with ExitStack() as resources:
        queue = VectorQueue(samples, doc.segments, evidence, resident, resources)
        if resident:
            resources.callback(lambda: resident.close() if queue.active or queue.error else None)
        queue.poll()
        publish('extracting', force=True)
        if not data.get('asr_complete'):
            status('음성을 텍스트로 변환 중…')
            started = perf_counter()
            first = not doc.segments
            try:
                for part, language in rows:
                    profile('asr_decode', perf_counter() - started)
                    check_cancel(cancel)
                    doc.language = language
                    end = float(part.end) + offset
                    data['until'] = max(data.get('until', 0), end)
                    for row in dialogue_rows(part, offset):
                        doc.segments.append(row)
                        evidence[row.id] = {'clips': speech_clips(row)}
                    queue.poll()
                    publish('extracting', force=first and bool(doc.segments))
                    first = first and not doc.segments
                    progress(min(99, round(end / max(data['duration'], .01) * 100)))
                    started = perf_counter()
            finally:
                publish('extracting', force=True)
        check_cancel(cancel)
        data['asr_complete'] = True
        status('전사 완료 · 화자 연결 중…')
        publish('extracting', force=True)
        last = perf_counter()
        while any('vectors' not in item for item in evidence.values()):
            check_cancel(cancel)
            if queue.poll(.1):
                publish('extracting')
                last = perf_counter()
            if queue.error or perf_counter() - last > 45:
                raise RuntimeError('화자 분석이 중단됐습니다. 저장된 대사와 화자 벡터부터 이어서 처리할 수 있습니다.') from queue.error
        publish('clustering', force=True)
        finish_speakers(doc, evidence, count, policy == 'fixed')
        check_cancel(cancel)
        data['parallel_progress']['phase'] = 'complete'
        data['complete'] = True
        doc.processing_state = 'complete'
        progress(100)
        return doc
