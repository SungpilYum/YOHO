# Build on each target OS. Include the pinned model in the installation.
from PyInstaller.utils.hooks import collect_all
datas, binaries, hiddenimports = [], [], []
datas.append(("yoho/assets/nanum-square-round", "yoho/assets/nanum-square-round"))
datas.append(("yoho/assets/branding", "yoho/assets/branding"))
for package in ["faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "sherpa_onnx", "transformers"]:
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
from pathlib import Path
import json
import os
import sys
brand_assets = Path(SPECPATH) / "yoho/assets/branding"
if sys.platform == 'darwin' and os.environ.get('YOHO_MAC_WHISPER_METAL') == '1':
    marker = Path(SPECPATH) / 'build' / 'whisper-metal-enabled'
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text('CTranslate2 MPS\n', encoding='utf-8')
    datas.append((str(marker), 'models'))
if os.environ.get("YOHO_BUILD_SPEAKER_CUDA") == "1":
    from bootstrap import SPEAKER_CUDA_LIBS
    native_path = Path(SPECPATH) / "models/speaker-cuda"
    for name in (*SPEAKER_CUDA_LIBS, "SHERPA-ONNX-LICENSE"):
        datas.append((str(native_path / name), "models/speaker-cuda"))
if os.environ.get("YOHO_BUILD_MODEL_ROOT"):
    import yoho.engine as build_engine
    build_engine.model_root = lambda: Path(os.environ["YOHO_BUILD_MODEL_ROOT"])
if sys.platform == 'darwin':
    from yoho.moss_mlx import ready as mlx_ready, model_path as mlx_path
    if not mlx_ready():
        raise RuntimeError('Run python bootstrap.py setup to prepare Apple GPU MOSS')
    for package in ('mlx', 'mlx_audio.stt.models.moss_transcribe_diarize'):
        d, b, h = collect_all(package)
        datas += d
        binaries += b
        hiddenimports += h
    datas.extend((str(path), 'models/moss-mlx') for path in mlx_path().iterdir() if path.is_file())
from yoho.engine import model_path, ready, MODEL_FILES
if not ready():
    raise RuntimeError("Run scripts/prepare_model.py before building")
model_dir = model_path()
manifest = json.loads((model_dir / "manifest.json").read_text(encoding="utf-8"))
import hashlib
for name in MODEL_FILES:
    with (model_dir / name).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != manifest["files"][name]["sha256"]:
        raise RuntimeError(f"Model checksum mismatch: {name}")
for name in [*MODEL_FILES, "manifest.json", "MODEL-LICENSE.txt", "README.md"]:
    datas.append((str(model_dir / name), "models/turbo"))
from yoho.diarization import model_path as diarization_path, ready as diarization_ready, FILES
if not diarization_ready():
    raise RuntimeError("Run scripts/prepare_diarization.py before building")
dp = diarization_path()
dm = json.loads((dp / "manifest.json").read_text(encoding="utf-8"))
for name in FILES:
    with (dp / name).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != dm["files"][name]["sha256"]:
        raise RuntimeError(f"Diarization model checksum mismatch: {name}")
for path in dp.iterdir():
    if path.is_file():
        datas.append((str(path), "models/diarization"))
from yoho.moss import model_path as moss_path, ready as moss_ready
if not moss_ready():
    raise RuntimeError("Run scripts/prepare_moss.py before building")
mp = moss_path()
mm = json.loads((mp / "manifest.json").read_text(encoding="utf-8"))
for name, info in mm["files"].items():
    with (mp / name).open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != info["sha256"]:
        raise RuntimeError(f"MOSS model checksum mismatch: {name}")
    datas.append((str(mp / name), "models/moss"))
datas.append((str(mp / "manifest.json"), "models/moss"))
datas.append(("yoho/vendor/moss/LICENSE", "licenses/OpenMOSS"))
datas.append(("yoho/vendor/moss/SOURCE.txt", "licenses/OpenMOSS"))

from yoho.expressions import model_paths as expression_paths, ready as expressions_ready
if os.environ.get('YOHO_CORE_ONLY')!='1' and not expressions_ready():
    raise RuntimeError("Run scripts/prepare_expressions.py before building")
for ep in ([] if os.environ.get('YOHO_CORE_ONLY')=='1' else expression_paths()):
    em = json.loads((ep / "manifest.json").read_text(encoding="utf-8"))
    for name, info in em["files"].items():
        with (ep / name).open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != info["sha256"]:
            raise RuntimeError(f"Expression model checksum mismatch: {ep.name}/{name}")
        datas.append((str(ep / name), f"models/expressions/{ep.name}"))
    datas.append((str(ep / "manifest.json"), f"models/expressions/{ep.name}"))
a = Analysis(["run_yoho.py"], pathex=[], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=["PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "tensorflow", "jax", "flax"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="YOHO", console=False,
          icon=str(brand_assets / "yoho.ico") if sys.platform == "win32" else None,
          target_arch="arm64" if sys.platform == "darwin" else None)
# Code-only hotfixes can reuse an integrity-checked installation with identical
# dependencies and model manifests. Normal releases always collect all files.
if os.environ.get("YOHO_CODE_ONLY") != "1":
    if sys.platform == "darwin":
        # Build the bundle directly: a second COLLECT would duplicate all models.
        from yoho import __version__
        app = BUNDLE(exe, a.binaries, a.datas, name="YOHO.app",
                     icon=str(brand_assets / "yoho.icns"),
                     bundle_identifier="org.yoho.transcript", version=__version__,
                     info_plist={"LSMinimumSystemVersion": "14.0", "CFBundleDisplayName": "YOHO",
                                 "NSHighResolutionCapable": True,
                                 "CFBundleVersion": __version__})
    else:
        coll = COLLECT(exe, a.binaries, a.datas, name="YOHO")
