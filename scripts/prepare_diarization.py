"""Build-time download of pinned, redistributable diarization models."""
import sys
from pathlib import Path
import hashlib
import json
import urllib.request
import shutil
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yoho.diarization import (SEGMENTATION_REPO, SEGMENTATION_REVISION,
    EMBEDDING_REPO, EMBEDDING_REVISION, EMBEDDING_FILE, FILES)
from huggingface_hub import hf_hub_download

root = Path(__file__).resolve().parents[1]
p = root / "models/diarization"
p.mkdir(parents=True, exist_ok=True)
for repo, revision, name, output in [
    (SEGMENTATION_REPO, SEGMENTATION_REVISION, "model.onnx", "segmentation.onnx"),
    (EMBEDDING_REPO, EMBEDDING_REVISION, EMBEDDING_FILE, "embedding.onnx"),
    (SEGMENTATION_REPO, SEGMENTATION_REVISION, "LICENSE", "SEGMENTATION-LICENSE.txt"),
    (SEGMENTATION_REPO, SEGMENTATION_REVISION, "README.md", "SEGMENTATION-README.md"),
]:
    source = hf_hub_download(repo, name, revision=revision)
    shutil.copy2(source, p / output)
(p / "EMBEDDING-LICENSE.txt").write_bytes((root / 'licenses/models/3D-Speaker-LICENSE.txt').read_bytes())
(p / "SOURCES.txt").write_text(
    f"Segmentation: https://huggingface.co/{SEGMENTATION_REPO}/tree/{SEGMENTATION_REVISION}\n"
    f"Embedding: https://huggingface.co/{EMBEDDING_REPO}/tree/{EMBEDDING_REVISION}/{EMBEDDING_FILE}\n"
    "Embedding model by ModelScope/3D-Speaker (Apache-2.0), converted by sherpa-onnx.\n",
    encoding="utf-8", newline="\n")
manifest = {"segmentation_revision": SEGMENTATION_REVISION,
            "embedding_revision": EMBEDDING_REVISION, "files": {}}
for name in FILES:
    with (p / name).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest["files"][name] = {"size": (p / name).stat().st_size, "sha256": digest}
for dest in [p / "manifest.json", root / "docs/diarization-manifest.json"]:
    dest.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print("Prepared pinned diarization models:", p)
