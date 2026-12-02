"""Real audio regression checks using sherpa-onnx's public test recordings."""
import json
import socket
import sys
import time
from pathlib import Path
from dataclasses import asdict
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from faster_whisper.audio import decode_audio
from yoho.diarization import diarize
from yoho.engine import transcribe
from yoho.domain import Transcript
import numpy as np

root = Path(__file__).resolve().parents[1]
def blocked(*a, **k):
    raise RuntimeError("Network disabled for real-audio diarization tests")
socket.socket.connect = blocked
socket.create_connection = blocked
cases = []
for filename, seconds, expected in [("1-two-speakers-en.wav", 8, 1),
                                    ("1-two-speakers-en.wav", None, 2),
                                    ("0-four-speakers-zh.wav", 26, 3),
                                    ("0-four-speakers-zh.wav", None, 4)]:
    audio = decode_audio(str(root / "samples" / filename), sampling_rate=16000)
    if seconds:
        audio = audio[:seconds * 16000]
    for requested in [None, expected]:
        start = time.perf_counter()
        turns = diarize(audio, requested)
        count = len({t.speaker for t in turns})
        assert count == expected, (filename, requested, count, expected)
        cases.append({"file": filename, "first_seconds": seconds, "requested": requested,
            "expected": expected, "detected": count, "seconds": round(time.perf_counter()-start,2),
            "turns": [asdict(t) for t in turns]})
        print(filename, seconds, requested, count, flush=True)
assert diarize(np.zeros(32000, dtype=np.float32)) == []
for requested in [None, 2]:
    doc = transcribe(root / "samples/1-two-speakers-en.wav", language="en", num_speakers=requested)
    assert doc.detected_speakers == 2
    assert {s.speaker for s in doc.segments} == {"A", "B"}
    stem = "auto" if requested is None else "fixed"
    doc.save(root / f"samples/diarization-{stem}.yoho.json")
    doc.export_txt(root / f"samples/diarization-{stem}.txt")
    assert Transcript.load(root / f"samples/diarization-{stem}.yoho.json") == doc
    print("ASR + diarization + project/TXT:", stem, "passed", flush=True)
(root / "docs/diarization-regression.json").write_text(
    json.dumps({"network": "blocked", "cases": cases, "asr_modes": ["auto", "fixed"]}, indent=2), encoding="utf-8")
