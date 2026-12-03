"""Public sherpa-onnx example audio, downloaded for local testing only."""
from pathlib import Path
import json
import shutil
from huggingface_hub import hf_hub_download

root = Path(__file__).resolve().parents[1] / "samples"
root.mkdir(exist_ok=True)
for name in ["1-two-speakers-en.wav", "0-four-speakers-zh.wav"]:
    source = hf_hub_download("csukuangfj/speaker-embedding-models", name,
        revision="a8055d6daef723a6a4ecf4de233708575bf4994f")
    shutil.copy2(source, root / name)
lock = json.loads((root.parent / 'models.lock.json').read_text(encoding='utf-8'))['smoke_sample']
(root / '1-two-speakers-en.txt').write_text(lock['transcript'] + '\n', encoding='utf-8')
print("Prepared public example audio for local tests.")
