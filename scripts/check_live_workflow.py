"""Real CUDA workers: display/edit before completion, then reuse models in a new thread."""
import json
import os
from pathlib import Path
import socket
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from PySide6.QtWidgets import QApplication
from yoho.app import MainWindow
from yoho.domain import Transcript
from yoho.preferences import Preferences
from yoho.runtime import cache_stats, device_spec

def blocked(*args, **kwargs):
    raise RuntimeError("Network blocked")
socket.socket.connect = blocked
socket.create_connection = blocked
app = QApplication([])
w = MainWindow(preferences=Preferences(language="en"))
errors = []
w.show_error = errors.append
runs = []
for number in range(2):
    w.doc = Transcript(str(root / "samples/edacc-dialogue.wav"))
    w.set_doc()
    start = time.perf_counter()
    first = None
    w.start_transcription()
    deadline = start + 300
    while w.worker and time.perf_counter() < deadline:
        app.processEvents()
        if w.table.rowCount() and first is None:
            first = time.perf_counter() - start
            assert w.table.isEnabled()
            w.table.item(0, 3).setText("작업 중 사용자가 교정한 내용")
            w.table.item(0, 4).setText("(직접 듣고 수정한 표현)")
        time.sleep(.01)
    assert w.worker is None and not errors, errors
    assert first is not None and w.doc.processing_state == "complete"
    assert w.doc.segments[0].text == "작업 중 사용자가 교정한 내용"
    assert w.doc.segments[0].expression == "(직접 듣고 수정한 표현)"
    assert not w.table.item(0, 3).icon().isNull() and not w.table.item(0, 4).icon().isNull()
    project = root / "docs" / f"live-v060-{number}.yoho.json"
    w.doc.save(project)
    restored = Transcript.load(project)
    assert restored.segments[0].text_edited and restored.segments[0].expression_source == "edited"
    runs.append({"first_rows_seconds": round(first, 3), "seconds": round(time.perf_counter() - start, 3)})
assert all(count == 1 for count in cache_stats().values())
w.dirty = False
w.close()
(root / "docs/live-v060.json").write_text(json.dumps({"ok": True, "network": "blocked", "device": device_spec()[0],
    "worker_runs": runs, "live_edits_and_markers_preserved": True,
    "model_loads": {str(k): v for k, v in cache_stats().items()}}, indent=2), encoding="utf-8")
