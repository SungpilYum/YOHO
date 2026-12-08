"""The original MOSS-local labels aligned to a full-recording speaker timeline."""
from collections import defaultdict
from dataclasses import asdict, replace
from time import perf_counter

from .diarization import Turn
from .moss import link_group_speakers
from .review_warnings import mark_speaker
from .revisions import update_ai


class FullSpeakerPass:
    def __init__(self, doc, samples, count, session, profile, report):
        self.data = doc.resume_data
        self.sources = self.data.setdefault('full_speaker_sources', {})
        self.groups = defaultdict(list)
        for row in doc.segments:
            if saved := self.sources.get(row.id):
                start, label = saved
                self.groups[start].append((row, label))
        self.profile = profile
        self.report = report
        self.task = None
        self.turns = None
        if 'full_speaker_turns' in self.data:
            self.turns = [Turn(**turn) for turn in self.data['full_speaker_turns']]
            self.apply_groups()
            report('cached', -1)
        else:
            report('prepare', -1)
            self.started = perf_counter()
            self.ended = None
            self.task = session.submit(samples, count)
            self.task.future.add_done_callback(self.record_completion)

    def record_completion(self, _future):
        self.ended = perf_counter()

    def add(self, parts, start, recording):
        from uuid import NAMESPACE_URL, uuid5

        rows = []
        for index, part in enumerate(parts):
            key = uuid5(NAMESPACE_URL, f'{recording}/{start:.6f}/{part.start:.3f}/{index}').hex
            row = replace(part, id=key, speaker='미지정')
            self.sources[key] = [start, part.speaker]
            self.groups[start].append((row, part.speaker))
            rows.append(row)
        if self.turns is not None:
            self.apply_groups()
        return rows

    def apply_groups(self):
        for group in self.groups.values():
            candidates = [(replace(row), raw_label) for row, raw_label in group]
            link_group_speakers(candidates, self.turns)
            for (row, _), (candidate, _) in zip(group, candidates):
                if row.speaker != candidate.speaker:
                    update_ai(row, 'speaker', candidate.speaker)
                mark_speaker(row, candidate.speaker)
        self.groups.clear()

    def poll(self, *, wait=False):
        if self.task is None or (not wait and not self.task.done()):
            return False
        started = perf_counter()
        self.turns = self.task.result()
        self.task = None
        self.profile('speaker_analysis', (self.ended or perf_counter()) - self.started)
        if wait:
            self.profile('speaker_wait', perf_counter() - started)
        self.data['full_speaker_turns'] = [asdict(turn) for turn in self.turns]
        self.apply_groups()
        self.data['speaker_revision'] = int(self.data.get('speaker_revision', 0)) + 1
        self.report('complete', 100)
        return True
