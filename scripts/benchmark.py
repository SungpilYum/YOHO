"""Run real local inference with network sockets blocked, report WER/time/peak RSS."""
import argparse
import json
import re
import socket
import sys
import threading
import time
from pathlib import Path
import psutil
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoho.engine import transcribe


def words(text):
    return re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower())


def distance(a, b):
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        curr = [i]
        for j, y in enumerate(b, 1):
            curr.append(min(curr[-1]+1, prev[j]+1, prev[j-1]+(x != y)))
        prev = curr
    return prev[-1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="turbo", choices=["turbo"])
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    refs = json.loads((root / "samples/reference.json").read_text())
    def blocked(*a, **k):
        raise RuntimeError("Network disabled for inference test")
    socket.socket.connect = blocked
    socket.create_connection = blocked
    running = True
    peak = [0]
    def monitor():
        while running:
            peak[0] = max(peak[0], psutil.Process().memory_info().rss)
            time.sleep(.05)
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    start = time.perf_counter()
    doc = transcribe(root / "samples/edacc-dialogue.wav", key=args.model, language="en", status=print)
    elapsed = time.perf_counter() - start
    running = False
    thread.join()
    ref = words(" ".join(r["text"] for r in refs))
    hyp = words(" ".join(s.text for s in doc.segments))
    doc.save(root / f"samples/{args.model}.yoho.json")
    doc.export_txt(root / f"samples/{args.model}.txt")
    result = {"model": args.model, "seconds": round(elapsed, 2), "peak_rss_mb": round(peak[0]/1024**2),
              "reference_words": len(ref), "word_errors": distance(ref, hyp),
              "wer": round(distance(ref,hyp)/max(len(ref),1), 4),
              "network": "socket connections blocked", "segments": len(doc.segments),
              "hypothesis": " ".join(s.text for s in doc.segments)}
    (root / f"docs/benchmark-{args.model}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
