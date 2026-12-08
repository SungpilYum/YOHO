"""Fetch three successive EDACC conversation turns, concatenate for a smoke test.
Not a continuous recording: original pauses/overlap are not preserved.
Source: https://huggingface.co/datasets/edinburghcstr/edacc
"""
import io
import json
import sys
import time
import urllib.request
import wave
from pathlib import Path
import numpy as np
from faster_whisper.audio import decode_audio

root = Path(__file__).resolve().parents[1]
target = root / "samples"
target.mkdir(exist_ok=True)
url = ("https://datasets-server.huggingface.co/rows?dataset=edinburghcstr/edacc"
       f"&config=default&split=validation&offset=4&length=3&yoho={int(time.time())}")
data = json.load(urllib.request.urlopen(url, timeout=90))
chunks, reference = [], []
position = 0
for entry in data["rows"]:
    row = entry["row"]
    raw = urllib.request.urlopen(row["audio"][0]["src"], timeout=90).read()
    audio = decode_audio(io.BytesIO(raw), sampling_rate=16000)
    chunks.append(audio)
    reference.append({"speaker": row["speaker"], "text": row["text"],
                      "start": position / 16000, "end": (position + len(audio)) / 16000})
    chunks.append(np.zeros(6400, dtype=np.float32))
    position += len(audio) + 6400
audio = np.concatenate(chunks)
with wave.open(str(target / "edacc-dialogue.wav"), "wb") as out:
    out.setnchannels(1)
    out.setsampwidth(2)
    out.setframerate(16000)
    out.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
(target / "reference.json").write_text(json.dumps(reference, indent=2), encoding="utf-8")
print(f"Saved {len(audio)/16000:.2f}s of two-person conversation, three reassembled turns.")
