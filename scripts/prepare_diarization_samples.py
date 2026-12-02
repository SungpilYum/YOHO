"""Public sherpa-onnx example audio, downloaded for local testing only."""
from pathlib import Path
import shutil
from huggingface_hub import hf_hub_download

root = Path(__file__).resolve().parents[1] / "samples"
root.mkdir(exist_ok=True)
for name in ["1-two-speakers-en.wav", "0-four-speakers-zh.wav"]:
    source = hf_hub_download("csukuangfj/speaker-embedding-models", name,
        revision="a8055d6daef723a6a4ecf4de233708575bf4994f")
    shutil.copy2(source, root / name)
print("Prepared public example audio for local tests.")
