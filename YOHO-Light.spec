from pathlib import Path
import sys

if sys.platform != 'win32':
    raise RuntimeError('This editor preview is built on Windows.')

a = Analysis(['run_yoho_light.py'], pathex=[],
             datas=[('yoho/assets/nanum-square-round', 'yoho/assets/nanum-square-round'),
                    ('yoho/assets/branding', 'yoho/assets/branding')], excludes=[
    'torch', 'transformers', 'huggingface_hub', 'safetensors', 'tokenizers',
    'faster_whisper', 'ctranslate2', 'sherpa_onnx', 'onnxruntime', 'numpy',
    'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
    'yoho.resident', 'yoho.startup', 'yoho.transcription_process', 'yoho.moss',
    'yoho.expressions', 'yoho.speaker_process', 'yoho.speaker_update',
    'yoho.smoke', 'yoho.release_check', 'yoho.resident_check', 'yoho.asr_benchmark', 'yoho.fast_decode',
])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='YOHO-Light', console=False,
          icon=str(Path(SPECPATH) / "yoho/assets/branding/yoho.ico"))
coll = COLLECT(exe, a.binaries, a.datas, name='YOHO-Light')
