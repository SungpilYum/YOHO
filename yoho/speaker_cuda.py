"""Load the isolated Windows CUDA build of the speaker-analysis runtime."""
from ctypes import WinDLL, c_void_p, windll
from functools import lru_cache
from importlib.util import find_spec, module_from_spec, spec_from_file_location
import os
from pathlib import Path
import sys

from .engine import model_root


@lru_cache(maxsize=1)
def load_runtime():
    directory = model_root() / "speaker-cuda"
    extension = directory / "_sherpa_onnx.cp313-win_amd64.pyd"
    if not extension.is_file():
        raise RuntimeError("동봉된 GPU 화자 분석 런타임을 찾을 수 없습니다. YOHO NVIDIA 실행본을 사용하세요.")

    if getattr(sys, "frozen", False):
        torch_lib = Path(sys._MEIPASS) / "torch" / "lib"
    else:
        torch_lib = Path(next(iter(find_spec("torch").submodule_search_locations))) / "lib"

    # ONNX Runtime also loads CUDA libraries by name during session construction.
    os.environ["PATH"] = os.pathsep.join((str(torch_lib), str(directory), os.environ.get("PATH", "")))
    handles = (os.add_dll_directory(str(directory)), os.add_dll_directory(str(torch_lib)))
    library = WinDLL(str(directory / "onnxruntime.dll"))
    spec = spec_from_file_location("_sherpa_onnx", extension)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, library, handles


def require_cuda_provider():
    get_module = windll.kernel32.GetModuleHandleW
    get_module.restype = c_void_p
    if not get_module("onnxruntime_providers_cuda.dll"):
        raise RuntimeError("화자 분석에 필요한 CUDA 실행 공급자를 시작하지 못했습니다.")
