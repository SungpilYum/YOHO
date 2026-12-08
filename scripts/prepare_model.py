"""Build-time only: fetch an immutable model revision and write its checksums."""
import os
import sys
from pathlib import Path
import hashlib
import json
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoho.engine import MODEL_REPO, MODEL_REVISION, MODEL_FILES, model_path
# Inference enforces offline mode; this developer-only command explicitly downloads.
os.environ.pop("HF_HUB_OFFLINE", None)
from huggingface_hub import snapshot_download

p = model_path()
snapshot_download(MODEL_REPO, revision=MODEL_REVISION, local_dir=p,
                  allow_patterns=[*MODEL_FILES, "README.md"])
license_text = (Path(__file__).resolve().parents[1] / 'licenses/models/whisper-LICENSE.txt').read_bytes()
(p / "MODEL-LICENSE.txt").write_bytes(license_text)
files = {}
for name in MODEL_FILES:
    with (p / name).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    files[name] = {"size": (p / name).stat().st_size, "sha256": digest}
manifest = {"repo": MODEL_REPO, "revision": MODEL_REVISION, "files": files}
(p / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
(Path(__file__).resolve().parents[1] / "docs/model-manifest.json").write_text(
    json.dumps(manifest, indent=2), encoding="utf-8")
print(f"Pinned model prepared: {p}")
