"""Build-time only: pin MOSS weights; runtime never downloads or executes remote code."""
import sys
import os
import hashlib
import json
import urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoho.moss import MODEL_REPO, MODEL_REVISION
os.environ.pop("HF_HUB_OFFLINE", None)
from huggingface_hub import snapshot_download

p = Path(__file__).resolve().parents[1] / "models/moss"
snapshot_download(MODEL_REPO, revision=MODEL_REVISION, local_dir=p,
    allow_patterns=["*.json", "*.safetensors", "*.txt", "*.jinja", "README.md"])
license_path = Path(__file__).resolve().parents[1] / "yoho/vendor/moss/LICENSE"
(p / "LICENSE").write_bytes(license_path.read_bytes())
# Package the reviewed, vendored implementation; never fetch executable model code.
vendor = Path(__file__).resolve().parents[1] / 'yoho/vendor/moss'
for name in ('configuration_moss_transcribe_diarize.py', 'modeling_moss_transcribe_diarize.py',
             'processing_moss_transcribe_diarize.py'):
    (p / name).write_bytes((vendor / name).read_bytes())
files = {}
for f in p.iterdir():
    if f.is_file() and f.name != "manifest.json":
        with f.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        files[f.name] = {"size": f.stat().st_size, "sha256": digest}
manifest = {"repo": MODEL_REPO, "revision": MODEL_REVISION, "files": files}
for f in [p/"manifest.json", p.parents[1]/"docs/moss-manifest.json"]:
    f.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print("Prepared fixed local MOSS model:", p)
