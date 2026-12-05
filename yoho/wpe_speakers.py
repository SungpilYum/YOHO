"""Whole-recording Pyannote segmentation with CPU ERes2Net speaker linking."""
from base64 import b64decode
from dataclasses import dataclass
from math import ceil

import numpy as np

from .diarization import model_path, speaker_label
from .engine import check_cancel
from .speaker_embedding import RATE, embed, extractor
from .whisper_speakers import MIN_MATCH, cluster


FPS = 100
ACTIVITY = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1],
                     [1, 1, 0], [1, 0, 1], [0, 1, 1]], dtype=bool)


def runs(mask):
    boundaries = np.flatnonzero(np.diff(mask, prepend=False, append=False))
    return zip(boundaries[::2], boundaries[1::2])


def turns(active):
    return sorted((a / FPS, b / FPS, speaker_label(index))
                  for index, signal in enumerate(active.T) for a, b in runs(signal))


@dataclass
class SpeakerTimeline:
    raw: list
    exclusive: list
    probabilities: np.ndarray
    vector_count: int = 0


class WholeRecordingSpeakers:
    def __init__(self):
        import onnxruntime as ort

        path = model_path()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path / 'segmentation.onnx'), options,
                                            providers=['CPUExecutionProvider'])
        self.embedding = extractor(path / 'embedding.onnx', 2)
        metadata = self.session.get_modelmeta().custom_metadata_map
        self.window = int(metadata['window_size'])
        self.receptive = int(metadata['receptive_field_size'])
        self.stride = int(metadata['receptive_field_shift'])
        self.input = self.session.get_inputs()[0].name

    def local_activities(self, samples, cancel):
        if not len(samples):
            return
        last = max(0, len(samples) - self.window)
        starts = sorted(set(range(0, last + 1, self.window // 10)) | {last})
        for offset in range(0, len(starts), 8):
            check_cancel(cancel)
            batch_starts = starts[offset:offset + 8]
            chunks = np.stack([np.pad(samples[a:a+self.window], (0, max(0, self.window-len(samples)+a)))
                               for a in batch_starts])
            output = self.session.run(None, {self.input: chunks[:, None, :]})[0]
            for start, prediction in zip(batch_starts, output):
                yield start, ACTIVITY[np.argmax(prediction, axis=1)]

    def vector(self, samples, start, local, channel):
        clean = local[:, channel] & (local.sum(axis=1) == 1)
        pieces = []
        remaining = 4 * RATE
        for a, b in sorted(runs(clean), key=lambda pair: pair[1] - pair[0], reverse=True):
            if not remaining:
                break
            origin = start + self.receptive // 2 - self.stride // 2
            begin, end = origin + a * self.stride, origin + b * self.stride
            if end - begin < .15 * RATE:
                continue
            clip = samples[begin:min(end, begin + remaining)]
            if len(clip):
                pieces.append(clip)
                remaining -= len(clip)
        if 4 * RATE - remaining < 1.2 * RATE:
            return None
        value = embed(self.embedding, np.concatenate(pieces))
        return np.frombuffer(b64decode(value), dtype='<f4') if value else None

    def analyze(self, samples, count, fixed, cancel, report):
        windows, points = [], []
        last = max(0, len(samples) - self.window)
        step = max(1, self.window // 10)
        window_count = last // step + 1 + bool(last % step)
        for start, local in self.local_activities(samples, cancel):
            check_cancel(cancel)
            mapping = []
            for channel in range(local.shape[1]):
                vector = self.vector(samples, start, local, channel) if local[:, channel].any() else None
                mapping.append(len(points) if vector is not None else None)
                if vector is not None:
                    points.append(vector)
            windows.append((start, local, mapping))
            report(round(len(windows) / window_count * 90))

        size = ceil(len(samples) / RATE * FPS)
        if not points:
            return SpeakerTimeline([], [], np.empty((size, 0), dtype=np.float32))
        check_cancel(cancel)
        points = np.stack(points)
        centers, _ = cluster(points, count, fixed)
        similarity = points @ centers.T
        labels = np.where(similarity.max(axis=1) >= MIN_MATCH, similarity.argmax(axis=1), -1)
        probabilities = self.combine(windows, labels, size, len(centers), cancel)
        active = probabilities >= .5
        elite = probabilities.argmax(axis=1)
        exclusive = active & (elite[:, None] == np.arange(len(centers)))
        return SpeakerTimeline(turns(active), turns(exclusive), probabilities, len(points))

    def combine(self, windows, labels, size, count, cancel):
        votes = np.zeros((size, count), dtype=np.float32)
        coverage = np.zeros(size, dtype=np.float32)
        unresolved = []
        for start, local, mapping in windows:
            check_cancel(cancel)
            a = max(0, round(start / RATE * FPS))
            b = min(size, round((start + self.window) / RATE * FPS))
            relative = np.arange(a, b) * RATE / FPS - start
            indexes = np.rint((relative - self.receptive // 2) / self.stride).astype(int)
            weight = (.25 + .75 * (1 - np.abs(relative / self.window * 2 - 1))).astype(np.float32)
            present = local[np.clip(indexes, 0, len(local)-1)].copy()
            present[(indexes < 0) | (indexes >= len(local))] = False
            known = np.zeros((b-a, count), dtype=bool)
            missing = []
            for channel, point in enumerate(mapping):
                activity = present[:, channel]
                if point is not None and labels[point] >= 0:
                    known[:, labels[point]] |= activity
                elif activity.any():
                    missing.append(activity)
            coverage[a:b] += weight
            votes[a:b] += known * weight[:, None]
            if missing:
                unresolved.append((a, b, weight, known, missing))
        reference = votes.copy()
        for a, b, weight, known, missing in unresolved:
            check_cancel(cancel)
            for activity in missing:
                support = reference[a:b][activity].copy()
                support[known[activity]] = 0
                amount = support.sum(axis=0)
                best = int(amount.argmax())
                if amount[best] >= 3 and amount[best] >= .75 * amount.sum():
                    votes[a:b, best] += weight * activity
        return votes / np.maximum(coverage[:, None], 1e-9)
