"""Developer build only: download pinned expression models and license notices."""
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.request

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
from yoho.expressions import (SOUND_REPO, SOUND_REVISION, CONTEXT_REPO, CONTEXT_REVISION,
                              SOUND_FILES, CONTEXT_FILES)
os.environ.pop("HF_HUB_OFFLINE", None)
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
from huggingface_hub import snapshot_download

for folder, repo, revision, required in [("sensevoice", SOUND_REPO, SOUND_REVISION, SOUND_FILES),
                                        ("qwen3", CONTEXT_REPO, CONTEXT_REVISION, CONTEXT_FILES)]:
    path = root / "models" / "expressions" / folder
    snapshot_download(repo, revision=revision, local_dir=path, allow_patterns=list(required) + ["README.md"])
    if folder == "sensevoice":
        license_url = "https://raw.githubusercontent.com/modelscope/FunASR/aa2a1e52d18ab3ccbbe3ffca54f50f14b4b7e663/MODEL_LICENSE"
        (path / "MODEL-LICENSE.txt").write_bytes(urllib.request.urlopen(license_url, timeout=60).read())
        (path / "SOURCE.txt").write_text(
            f"SenseVoiceSmall by FunASR/FunAudioLLM (Alibaba Group).\n"
            f"Original model: https://huggingface.co/FunAudioLLM/SenseVoiceSmall\n"
            f"ONNX conversion by sherpa-onnx: {repo}@{revision}\n"
            f"Model license (FunASR v1.1): {license_url}\n", encoding="utf-8", newline="\n")
    files = {}
    for name in [*required, "README.md"]:
        file = path / name
        with file.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        files[name] = {"size": file.stat().st_size, "sha256": digest}
    manifest = {"repo": repo, "revision": revision, "files": files}
    text = json.dumps(manifest, indent=2)
    (path / "manifest.json").write_text(text, encoding="utf-8")
    (root / "docs" / f"expressions-{folder}-manifest.json").write_text(text, encoding="utf-8")
    print(f"Prepared {folder}: {path}", flush=True)
