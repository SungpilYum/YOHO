"""Offline cold/warm GPU/CPU timing, model reuse and partial-result checks."""
import json
from pathlib import Path
import socket
import sys
import time

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from yoho.engine import transcribe_session
from yoho.runtime import cache_stats, device_spec
import torch


def blocked(*args, **kwargs):
    raise RuntimeError("Network blocked")


socket.socket.connect = blocked
socket.create_connection = blocked
audio = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "samples/edacc-dialogue.wav"
report = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "docs/speed-v060.json"
runs = []
for label in ("cold", "warm"):
    started = time.perf_counter()
    events = []
    def partial(doc):
        events.append({"seconds": round(time.perf_counter() - started, 3),
                       "rows": len(doc.segments), "phase": doc.processing_state})
    doc = transcribe_session(audio, key="moss", language="en", num_speakers=2,
                            partial=partial, status=lambda s: print(s, flush=True))
    assert doc.expression_status == "완료", doc.expression_status
    assert doc.segments and doc.processing_state == "complete"
    assert events and any(e["phase"] == "transcribing" and e["rows"] for e in events)
    first = next(e["seconds"] for e in events if e["rows"])
    run = {"run": label, "seconds": round(time.perf_counter() - started, 3),
           "first_rows_seconds": first, "segments": len(doc.segments), "events": events,
           "model_loads": {str(k): v for k, v in cache_stats().items()}}
    runs.append(run)
    doc.save(report.with_suffix(f".{label}.yoho.json"))
    print(json.dumps(run), flush=True)
assert all(v == 1 for v in cache_stats().values())
report.write_text(json.dumps({"ok": True, "network": "blocked", "device": device_spec()[0],
    "torch": torch.__version__, "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
    "runs": runs}, ensure_ascii=False, indent=2), encoding="utf-8")
