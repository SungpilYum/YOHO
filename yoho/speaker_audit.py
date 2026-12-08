"""Follow committed MOSS windows and audit session-wide speaker consistency."""
from collections import defaultdict
from pathlib import Path
import re
from time import monotonic

import numpy as np

from .diarization import EMBEDDING_REVISION, model_path, speaker_label
from .speaker_embedding import EmbeddingWorker, RATE, SpeakerBootstrapError, unit, unpack

UNKNOWN = '미지정'
MIN_SIM = .40
MIN_MARGIN = .10


def canonical(label):
    return bool(re.fullmatch('[A-Z]+', label))


def representative_ranges(parts, raw, start, end):
    spans = []
    for row in parts:
        if row.speaker != raw or row.end <= start or row.start >= end:
            continue
        a, b = max(start, row.start), min(end, row.end)
        if spans and a <= spans[-1][1] + .25:
            spans[-1] = (spans[-1][0], max(b, spans[-1][1]))
        else:
            spans.append((a, b))
    for row in parts:
        if row.speaker == raw:
            continue
        low, high = row.start-.1, row.end+.1
        spans = [(a, b) for first, last in spans for a, b in
                 ((first, min(last, low)), (max(first, high), last)) if b-a >= 2]
    clips = []
    for a, b in spans:
        duration = b-a
        if duration >= 8.5:
            clips.extend(((a, a+4), (b-4, b)))
        elif duration >= 2:
            half = min(duration, 4)/2
            mid = (a+b)/2
            clips.append((mid-half, mid+half))
    return sorted(clips, key=lambda span: span[1]-span[0], reverse=True)[:2]


def vectors(group):
    return [unpack(value) for value in group.get('vectors', ())]


def choice(points, centers, margin=MIN_MARGIN):
    if not points or not centers:
        return None
    names = list(centers)
    sims = np.stack(points) @ np.stack(list(centers.values())).T
    means = np.median(sims, axis=0)
    order = np.argsort(means)
    best = int(order[-1])
    runner = means[order[-2]] if len(order) > 1 else .25
    if means[best] < MIN_SIM or means[best]-runner < margin:
        return None
    if len(names) > 1 and not np.all(np.argmax(sims, axis=1) == best):
        return None
    return names[best], float(means[best]-runner)


def coherent(points):
    return len(points) >= 2 and float(points[0] @ points[1]) >= .45


def ai_label(row):
    return row.versions.get('speaker', {}).get('ai') or row.speaker


def apply_label(row, label):
    from .speaker_update import merge_speaker
    from .review_warnings import mark_speaker
    if ai_label(row) != label:
        merge_speaker(row, label)
    mark_speaker(row, label)


def fit_clusters(samples, names, seeds):
    """Fit cosine K-means using persistent names as the initial orientation."""
    centers = np.stack([seeds[name] for name in names])
    previous = None
    for _ in range(24):
        labels = np.argmax(samples @ centers.T, axis=1)
        if previous is not None and np.array_equal(previous, labels):
            break
        for index in range(len(names)):
            selected = samples[labels == index]
            if len(selected):
                centers[index] = unit(selected.mean(axis=0))
        previous = labels
    return centers, np.argmax(samples @ centers.T, axis=1)


class SpeakerAudit:
    def __init__(self, doc, samples, device, limit, cancel, resident=None):
        self.doc = doc
        self.samples = samples
        self.limit = limit
        self.cancel = cancel
        self.background = device != 'cpu'
        self.model = Path(model_path()) / 'embedding.onnx'
        self.available = self.model.is_file()
        self.state = doc.resume_data.setdefault('speaker_audit', {'model': EMBEDDING_REVISION, 'windows': {}})
        if self.state.get('model') != EMBEDDING_REVISION:
            self.state = doc.resume_data['speaker_audit'] = {'model': EMBEDDING_REVISION, 'windows': {}}
        self.windows = self.state['windows']
        self.profiles = defaultdict(list)
        self.worker = None
        self.resident = resident
        self.active = None
        self.failed = False
        self.bootstrap_retried = False
        for window in self.windows.values():
            for group in window['groups'].values():
                if label := group.get('anchor'):
                    self.profiles[label].extend(vectors(group))

    def record(self, index, start, end, parts, rows, raw_ids, strong):
        groups = {}
        for row in rows:
            raw = raw_ids[row.id]
            if raw not in groups:
                clips = representative_ranges(parts, raw, start, end) if raw != UNKNOWN else []
                groups[raw] = {'ids': [], 'baseline': row.speaker,
                               'clips': [list(clip) for clip in clips],
                               'overlap': raw in strong}
            groups[raw]['ids'].append(row.id)
        self.windows[str(index)] = dict(start=start, end=end, groups=groups,
                                       status='pending' if any(g['clips'] for g in groups.values()) else 'insufficient')

    def _bump(self):
        data = self.doc.resume_data
        data['speaker_revision'] = int(data.get('speaker_revision', 0)) + 1
        self.doc.detected_speakers = len({row.speaker for row in self.doc.segments if canonical(row.speaker)})

    def _accept(self, window, extracted):
        rows = {row.id: row for row in self.doc.segments}
        centers = {name: unit(np.stack(vals).mean(axis=0)) for name, vals in self.profiles.items() if vals}
        known = {ai_label(row) for row in rows.values() if canonical(ai_label(row))}
        proposals = defaultdict(list)
        for raw, group in window['groups'].items():
            group['vectors'] = extracted.get(raw, [])
            points = vectors(group)
            if match := choice(points, centers):
                proposals[match[0]].append((match[1], raw))
        proposed = {items[0][1]: label for label, items in proposals.items() if len(items) == 1}
        used = {g['baseline'] for g in window['groups'].values() if canonical(g['baseline'])}
        for raw, group in window['groups'].items():
            points = vectors(group)
            before = group['baseline']
            label = before
            match = proposed.get(raw)
            # Change a connected pair only during the session-wide audit.
            if not canonical(before) and match and match not in used:
                label = match
            elif (not canonical(before) and not match and self.limit is None and centers and coherent(points)
                  and known <= centers.keys() and len(known) < 50
                  and float(np.max(np.stack(points) @ np.stack(list(centers.values())).T)) < .32):
                label = next(speaker_label(i) for i in range(51) if speaker_label(i) not in known)
                known.add(label)
            if canonical(label):
                used.add(label)
                compatible = not centers or match == label or label not in centers and (
                    max(float(v @ ref) for v in points for ref in centers.values()) < .45 if points else False)
                if points and compatible and (len(points) == 1 or coherent(points)):
                    group['anchor'] = label
                    self.profiles[label].extend(points)
                for key in group['ids']:
                    if key in rows:
                        apply_label(rows[key], label)
            group['online'] = label
        window['status'] = 'done'
        self._bump()

    def poll(self, *, finishing=False):
        if not self.available or self.failed or (not self.background and not finishing):
            return False
        changed = False
        try:
            if self.active is not None:
                result = self.worker.result(.1 if finishing else 0)
                if result is None:
                    return False
                self._accept(self.active, result)
                self.active = None
                changed = True
            window = next((item for item in self.windows.values() if item['status'] == 'pending'), None)
            if window is not None:
                if self.worker is None:
                    threads = 2 if self.background else 1
                    self.worker = (self.resident.prepare(self.model, threads) if self.resident
                                   else EmbeddingWorker(self.model, threads))
                selections = {raw: [self.samples[round(a*RATE):round(b*RATE)].copy() for a, b in group['clips']]
                              for raw, group in window['groups'].items() if group['clips']}
                self.worker.submit(selections)
                if self.resident:
                    self.resident.submissions += 1
                self.active = window
        except SpeakerBootstrapError:
            if self.bootstrap_retried:
                self.failed = True
            else:
                self.bootstrap_retried = True
                if self.resident:
                    self.resident.close()
                elif self.worker:
                    self.worker.close()
                self.worker = self.active = None
        except (OSError, RuntimeError, ValueError):
            self.failed = True
        return changed

    def finish(self, status, publish):
        from .engine import check_cancel
        pending = any(window['status'] == 'pending' for window in self.windows.values())
        if pending and self.available:
            status('전사 완료 · 화자 연결 중…')
            self.doc.resume_data['asr_complete'] = True
            publish(self.doc)
            last = monotonic()
            while not self.failed and any(w['status'] == 'pending' for w in self.windows.values()):
                check_cancel(self.cancel)
                changed = self.poll(finishing=True)
                if changed:
                    last = monotonic()
                    publish(self.doc)
                if monotonic() - last > 45:
                    self.failed = True
        check_cancel(self.cancel)
        self.report()

    def close(self):
        if self.resident is not None:
            if self.failed or self.active is not None:
                self.resident.close()
        elif self.worker is not None:
            self.worker.close()

    def report(self):
        groups = [(index, window, group) for index, window in self.windows.items()
                  for group in window['groups'].values()]
        decoded = {id(group): vectors(group) for _, _, group in groups}
        samples = [(index, id(group), v, group.get('online', group['baseline']))
                   for index, _, group in groups for v in decoded[id(group)]]
        profile = {name: unit(np.stack(vals).mean(axis=0)) for name, vals in self.profiles.items() if vals}
        labels = list(profile)
        votes = defaultdict(set)
        rows = {row.id: row for row in self.doc.segments}
        result = {'samples': len(samples), 'labels': labels, 'windows': [], 'points': [],
                  'agreement': None, 'silhouette': None, 'corrected': 0,
                  'available': self.available, 'failed': self.failed}
        if len(profile) >= 2 and len(samples) > len(profile):
            features = np.stack([sample[2] for sample in samples])
            centers, assigned = fit_clusters(features, labels, profile)
            similarity_to_anchors = np.stack(list(profile.values())) @ centers.T
            if len(labels) == 2 and sum(similarity_to_anchors.diagonal()) < sum(np.fliplr(similarity_to_anchors).diagonal()):
                centers = centers[::-1]
                assigned = 1-assigned
            # Linear scores for the whole recording, bounded exact silhouette for display.
            seen = [i for i, sample in enumerate(samples) if canonical(sample[3])]
            result['agreement'] = (sum(labels[assigned[i]] == samples[i][3] for i in seen) / len(seen)
                                   if seen else None)
            subset = np.linspace(0, len(features)-1, min(256, len(features)), dtype=int)
            distances = np.maximum(0, 1-features[subset] @ features[subset].T)
            subset_labels = assigned[subset]
            silhouettes = []
            for j, label in enumerate(subset_labels):
                same = (subset_labels == label) & (np.arange(len(subset)) != j)
                others = [distances[j, subset_labels == k].mean() for k in set(subset_labels) if k != label]
                if same.any() and others:
                    a, b = float(distances[j, same].mean()), float(min(others))
                    silhouettes.append((b-a)/max(a,b,1e-9))
            if silhouettes:
                result['silhouette'] = float(np.mean(silhouettes))
            similarities = features @ centers.T
            for i, (index, group_id, _, name) in enumerate(samples):
                scores = similarities[i]
                order = np.argsort(scores)
                x = float(scores[0]-scores[1]) if len(labels) == 2 else float(scores[order[-1]]-scores[order[-2]])
                result['points'].append([int(index), labels[assigned[i]], name, round(x, 4)])
                votes[group_id].add(labels[assigned[i]])
        sums = {name: np.sum(values, axis=0) for name, values in self.profiles.items() if values}
        for index, window in self.windows.items():
            local = defaultdict(list)
            for group in window['groups'].values():
                if label := group.get('anchor'):
                    local[label].extend(decoded[id(group)])
            other_centers = {name: unit(total-np.sum(local[name], axis=0)) for name,total in sums.items()
                             if len(self.profiles[name])-len(local[name]) >= 2}
            result['windows'].append(self._check_window(index, window, rows, decoded, other_centers, votes))
        result['corrected'] = sum(window['status'] == 'corrected' for window in result['windows'])
        self.state['report'] = result

    def _check_window(self, index, window, rows, decoded, centers, votes):
        groups = list(window['groups'].values())
        outcomes = [(group, choice(decoded[id(group)], centers, .17)) for group in groups]
        changes = [(group, match[0]) for group, match in outcomes
                   if match and canonical(group.get('online', group['baseline']))
                   and match[0] != group.get('online', group['baseline'])]
        before = {group.get('online', group['baseline']) for group, _ in changes}
        after = {target for _, target in changes}
        decision, reason = 'ok', '대표 발화의 화자 연결이 일치합니다.'
        corrections = []
        result_labels = [match[0] for _, match in outcomes if match]
        if (int(index) > 0 and len(changes) == 2 and len(before) == 2 and before == after and
                all(coherent(decoded[id(group)]) and not group['overlap'] and votes[id(group)] == {target}
                    for group, target in changes) and len(result_labels) == len(set(result_labels))):
            for group, target in changes:
                for key in group['ids']:
                    if key in rows:
                        corrections.append([key, ai_label(rows[key]), target])
                        apply_label(rows[key], target)
            decision, reason = 'corrected', '두 화자가 서로 바뀐 구역을 교정했습니다.'
            self._bump()
        elif changes or any(not canonical(group.get('online', group['baseline'])) for group in groups):
            decision, reason = 'review', '일부 화자 연결의 근거가 서로 다르거나 부족합니다.'
            from .review_warnings import SPEAKER
            for group, _ in changes:
                for key in group['ids']:
                    if key in rows:
                        rows[key].review_warnings['speaker'] = SPEAKER
        elif not groups or any(match is None for _, match in outcomes):
            decision, reason = 'insufficient', '다른 구역과 비교할 대표 발화가 부족합니다.'
        return dict(index=int(index), start=window['start'], end=window['end'], status=decision,
                    reason=reason, corrections=corrections)
