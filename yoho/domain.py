from dataclasses import dataclass, asdict, field
from pathlib import Path
import json
import math
import os
import tempfile
import time
import csv
import io
from uuid import uuid4, uuid5, NAMESPACE_URL
from .text_format import format_fillers


def timestamp(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    s, ms = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02}.{ms:03}"


def short_timestamp(seconds: float) -> str:
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def nonverbal_note(value: str) -> str:
    value = value.strip()
    while value.startswith('(') and value.endswith(')'):
        depth = 0
        for i, char in enumerate(value):
            if char == '(':
                depth += 1
            elif char == ')':
                depth -= 1
            if depth == 0:
                break
        if i != len(value) - 1 or depth != 0:
            break
        value = value[1:-1].strip()
    return f'({value})' if value else ''


@dataclass
class Segment:
    start: float
    end: float
    text: str
    speaker: str = "미지정"
    expression: str = ""
    expression_source: str = ""
    expression_evidence: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: uuid4().hex, compare=False)
    text_edited: bool = False
    speaker_edited: bool = False
    versions: dict = field(default_factory=dict)
    revision_unmatched: bool = False
    review_warnings: dict[str, str] = field(default_factory=dict)
    reviewed: dict[str, str] = field(default_factory=dict)

    def __post_init__(self):
        if not all(math.isfinite(v) for v in (self.start, self.end)) or not 0 <= self.start <= self.end:
            raise ValueError("올바르지 않은 구간 시간입니다.")
        if not isinstance(self.text, str) or not isinstance(self.speaker, str):
            raise ValueError("텍스트와 화자는 문자열이어야 합니다.")
        if not isinstance(self.expression, str) or self.expression_source not in ("", "auto", "edited"):
            raise ValueError("올바르지 않은 표현 주석입니다.")
        if not isinstance(self.expression_evidence, dict):
            raise ValueError("표현 단서는 객체여야 합니다.")
        if type(self.speaker_edited) is not bool:
            raise ValueError("올바르지 않은 화자 수정 표시입니다.")
        if not isinstance(self.versions,dict):raise ValueError('올바르지 않은 수정 이력입니다.')
        for metadata in (self.review_warnings, self.reviewed):
            if not isinstance(metadata, dict) or any(
                    key not in ('speaker', 'text') or not isinstance(value, str)
                    for key, value in metadata.items()):
                raise ValueError('올바르지 않은 확인 상태입니다.')
        for key,state in self.versions.items():
            if key not in ('text','speaker','expression') or not isinstance(state,dict) or state.get('active') not in ('ai','user'):
                raise ValueError('올바르지 않은 수정 이력입니다.')
            if any(state.get(k) is not None and not isinstance(state[k],str) for k in ('ai','user')):
                raise ValueError('올바르지 않은 수정 내용입니다.')

    def counseling_pieces(self, filler_parentheses):
        parts = self.versions.get('text', {}).get('parts')
        if parts:
            sources = [Segment(**part) for part in parts]
            if (self.text == ' '.join(row.text.strip() for row in sources if row.text.strip())
                    and self.expression == '\n'.join(row.expression.strip() for row in sources if row.expression.strip())):
                return [piece for row in sources for piece in row.counseling_pieces(filler_parentheses)]
        text = format_fillers(self.text, filler_parentheses, self.text_edited).strip()
        note = nonverbal_note(self.expression)
        return [' '.join(filter(None, [text, note]))] if text or note else []


def insert_silence_rows(doc):
    """Cover interior playback gaps once, leaving editorial deletions intact on reopen."""
    if doc.resume_data.get('silence_rows_added'):
        return
    previous_end = None
    before = {}
    for row in sorted(doc.segments, key=lambda r: r.start):
        if row.end <= row.start:
            continue
        if previous_end is not None:
            if row.start - previous_end >= 2 - 1e-9:
                # Round the displayed duration at the source audio's 16 kHz precision.
                samples = round(row.start * 16000) - round(previous_end * 16000)
                seconds = (samples + 8000) // 16000
                key = f"{doc.resume_data.get('signature', {}).get('audio_sha256')}/silence/{previous_end}/{row.start}"
                before[row.id] = Segment(previous_end, row.start, f'(침묵 {seconds}초)', '',
                                         id=uuid5(NAMESPACE_URL, key).hex)
        previous_end = max(previous_end or 0, row.end)
    if before:
        ordered = []
        for row in doc.segments:
            if row.id in before:
                ordered.append(before[row.id])
            ordered.append(row)
        doc.segments = ordered
    doc.resume_data['silence_rows_added'] = True


@dataclass
class Transcript:
    audio_path: str
    segments: list[Segment] = field(default_factory=list)
    model: str = ""
    language: str = "ko"
    timestamp_kind: str = "model"
    speaker_mode: str = "manual"
    requested_speakers: int | None = None
    detected_speakers: int | None = None
    diarization_model: str = ""
    speaker_names: dict[str, str] = field(default_factory=dict)
    expression_model: str = ""
    expression_status: str = ""
    processing_state: str = "complete"
    resume_data: dict = field(default_factory=dict)

    media_duration: float = 0.0

    @property
    def audio_duration(self):
        return self.media_duration or self.resume_data.get('duration')

    def speaker_name(self, speaker: str) -> str:
        return self.speaker_names.get(speaker, speaker)

    def rename_speaker(self, speaker: str, name: str):
        if speaker not in {s.speaker for s in self.segments}:
            raise ValueError("해당 화자가 축어록에 없습니다.")
        name = name.strip()
        if "\n" in name or "\r" in name or len(name) > 80:
            raise ValueError("화자 이름은 줄바꿈 없이 80자 이내로 입력하세요.")
        if name:
            self.speaker_names[speaker] = name
        else:
            self.speaker_names.pop(speaker, None)

    def to_data(self):
        data = asdict(self)
        if measured := data.pop('media_duration'):
            data['resume_data']['audio_duration'] = measured
        review = {}
        for row in data["segments"]:
            warnings, reviewed = row.pop("review_warnings"), row.pop("reviewed")
            if warnings or reviewed:
                review[row["id"]] = {"review_warnings": warnings, "reviewed": reviewed}
        if review:
            data["resume_data"]["row_review"] = review
        return data

    @classmethod
    def from_data(cls, data):
        # Keep the serialized Segment shape readable by earlier YOHO releases.
        data['media_duration'] = data.get('resume_data', {}).pop('audio_duration', 0.)
        review = data.get("resume_data", {}).pop("row_review", {})
        if not isinstance(review, dict):
            raise ValueError('올바르지 않은 확인 상태입니다.')
        for row in data["segments"]:
            metadata = review.get(row.get("id"), {})
            if not isinstance(metadata, dict):
                raise ValueError('올바르지 않은 확인 상태입니다.')
            for field in ("review_warnings", "reviewed"):
                if field in metadata:
                    row[field] = metadata[field]
        data["segments"] = [Segment(**row) for row in data["segments"]]
        doc = cls(**data)
        state = doc.resume_data
        if (state.get("complete") and state.get("signature", {}).get("engine")
                and not state.get("empty_windows") and not state.get("format_windows")):
            insert_silence_rows(doc)
        return doc

    def save(self, path: Path):
        data = self.to_data()
        data["version"] = 5
        # Relative paths allow moving a project together with its audio.
        try:
            data["audio_path"] = os.path.relpath(self.audio_path, path.parent)
        except ValueError:
            pass
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))

    @classmethod
    def load(cls, path: Path):
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if data.pop("version", None) not in (1, 2, 3, 4, 5):
            raise ValueError("지원하지 않는 프로젝트 버전입니다.")
        audio = Path(data["audio_path"])
        data["audio_path"] = str((path.parent / audio).resolve()) if not audio.is_absolute() else str(audio)
        return cls.from_data(data)

    def export_txt(self, path: Path, include_timestamps=True, include_speakers=True, include_metadata=True, filler_parentheses=False):
        lines = ["YOHO · You Only Hear Once", f"녹음: {Path(self.audio_path).name}",
                 f"모델: {self.model}", ""] if include_metadata else []
        if self.diarization_model and include_metadata:
            mode = {"auto": "자동 감지", "hint": f"예상 {self.requested_speakers}명",
                    "fixed": f"최대 {self.requested_speakers}명"}.get(self.speaker_mode, self.speaker_mode)
            lines.extend([f"화자 구분: {mode} · 감지 {self.detected_speakers}명", ""])
        if self.timestamp_kind == "vad":
            lines.extend(["시간은 음성 감지 구간 기준이며 단어별 정렬 시간이 아닙니다.", ""])
        if include_metadata and self.processing_state != "complete":
            lines.extend(["진행 중 저장한 축어록입니다. 아직 처리되지 않은 구간이 있을 수 있습니다.", ""])
        for s in self.segments:
            label = " ".join(filter(None, [f"[{timestamp(s.start)} – {timestamp(s.end)}]" if include_timestamps else "",
                                           self.speaker_name(s.speaker) if include_speakers else ""]))
            note = nonverbal_note(s.expression)
            expression = f"\n{note}" if note else ""
            lines.append((label + "\n" if label else "") + format_fillers(s.text, filler_parentheses, s.text_edited) + expression + "\n")
        atomic_write(path, "\n".join(lines), encoding="utf-8-sig")

    def export_srt(self, path: Path, include_speakers=True, filler_parentheses=False):
        lines = []
        for i, s in enumerate(self.segments, 1):
            text = (f"{self.speaker_name(s.speaker)}: " if include_speakers and s.speaker else "") + format_fillers(s.text, filler_parentheses, s.text_edited)
            lines.append(f"{i}\n{timestamp(s.start).replace('.', ',')} --> {timestamp(s.end).replace('.', ',')}\n{text}\n")
        atomic_write(path, "\n".join(lines), encoding="utf-8-sig")

    def export_counseling(self, path: Path, include_timestamps=False, merge_consecutive=True,
                          number_speakers=True, filler_parentheses=False, *, client=None, session=None):
        content = self.counseling_text(include_timestamps, merge_consecutive, number_speakers,
                                       filler_parentheses, client=client, session=session)
        atomic_write(path, content, encoding="utf-8-sig")

    def counseling_text(self, include_timestamps=False, merge_consecutive=True, number_speakers=True,
                        filler_parentheses=False, *, client=None, session=None, turn_limit=None):
        """Render turns without changing the editable, timed source segments."""
        groups = []
        for segment in self.segments:
            if merge_consecutive and groups and groups[-1][0].speaker == segment.speaker:
                groups[-1].append(segment)
            else:
                if turn_limit is not None and len(groups) >= turn_limit:
                    break
                groups.append([segment])
        counts, lines = {}, []
        if client is not None or session is not None:
            session_text = f'{session}회기' if session else '미지정'
            lines.append(f'내담자: {client or "미지정"}\n회기: {session_text}')
        duration = self.audio_duration
        if duration:
            heading = f'전체 상담 시간: {short_timestamp(duration)}'
            if lines:
                lines[0] += '\n' + heading
            else:
                lines.append(heading)
        for group in groups:
            speaker = group[0].speaker
            counts[speaker] = counts.get(speaker, 0) + 1
            label = self.speaker_name(speaker)
            if number_speakers and speaker:
                label += str(counts[speaker])
            pieces = []
            for segment in group:
                pieces.extend(segment.counseling_pieces(filler_parentheses))
            time = f"[{timestamp(min(s.start for s in group))} – {timestamp(max(s.end for s in group))}] " if include_timestamps else ""
            prefix = f"{label}: " if label else ""
            lines.append(f"{time}{prefix}{' '.join(pieces)}")
        return "\n\n".join(lines) + ("\n" if lines else "")

    def export_csv(self, path: Path, filler_parentheses=False):
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow(["start", "end", "speaker_id", "speaker", "text", "expression", "expression_source", "expression_evidence"])
        for s in self.segments:
            writer.writerow([timestamp(s.start), timestamp(s.end), s.speaker, self.speaker_name(s.speaker), format_fillers(s.text, filler_parentheses, s.text_edited),
                             s.expression, s.expression_source, json.dumps(s.expression_evidence, ensure_ascii=False)])
        atomic_write(path, stream.getvalue(), encoding="utf-8-sig")


def atomic_write(path: Path, text: str, encoding="utf-8"):
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".yoho-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows may briefly deny replacement while a scanner or another app opens the file.
        # Keep the previous file and retry moving the already-flushed temporary file.
        for delay in (.025, .05, .1, .2, .4, None):
            try:
                os.replace(tmp, path)
                break
            except PermissionError as error:
                if delay is None or getattr(error, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
