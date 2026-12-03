"""One-command developer setup/run/test/build. Application inference stays offline."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import urllib.request
import venv
import zipfile

ROOT = Path(__file__).resolve().parent
TORCH = '2.11.0'
SPEAKER_CUDA_WHEEL = 'sherpa_onnx-2.0.1+cuda12.cudnn9-cp313-cp313-win_amd64.whl'
SPEAKER_CUDA_SHA = '21b5bd9166b225f6e8209451fba6d058ff5a74220bb09b992a214a6742a000bc'
SPEAKER_CUDA_LIBS = ('_sherpa_onnx.cp313-win_amd64.pyd', 'onnxruntime.dll',
                     'onnxruntime_providers_cuda.dll', 'onnxruntime_providers_shared.dll')
INNO_URL = 'https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe'
INNO_SHA = '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0'


def run(command, env=None, hide=True):
    options = {}
    if os.name == 'nt' and hide:
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        options['startupinfo'] = startup
    print('>', ' '.join(map(str, command)), flush=True)
    with subprocess.Popen(list(map(str, command)), cwd=ROOT, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding='utf-8', errors='replace', **options) as process:
        for line in process.stdout:
            print(line, end='', flush=True)
        code = process.wait()
        if code:
            raise subprocess.CalledProcessError(code, command)


def online_environment():
    env = os.environ.copy()
    for key in ('HF_HUB_OFFLINE', 'TRANSFORMERS_OFFLINE', 'YOHO_BUILD_MODEL_ROOT', 'YOHO_CODE_ONLY'):
        env.pop(key, None)
    env['HF_HUB_DISABLE_TELEMETRY'] = '1'
    env['PYTHONUTF8'] = '1'
    env['PIP_DISABLE_PIP_VERSION_CHECK'] = '1'
    return env


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def download(url, target, expected):
    target = Path(target)
    if target.is_file() and sha(target) == expected:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + '.partial')
    print('Downloading:', url, flush=True)
    with urllib.request.urlopen(url, timeout=120) as source, temporary.open('wb') as output:
        while chunk := source.read(1024 * 1024):
            output.write(chunk)
    if sha(temporary) != expected:
        raise RuntimeError('Download checksum mismatch: ' + target.name)
    os.replace(temporary, target)
    return target


def ensure_environment(backend):
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError('Use Python 3.13 (64-bit). Windows: py -3.13 bootstrap.py run')
    if platform.machine().lower() not in ('amd64', 'x86_64', 'arm64', 'aarch64'):
        raise RuntimeError('A 64-bit Python installation is required.')
    if backend == 'nvidia' and (sys.platform != 'win32' or platform.machine().lower() not in ('amd64','x86_64')):
        raise RuntimeError('The pinned NVIDIA build targets Windows x64; use --backend cpu here.')
    folder = ROOT / '.yoho-env' / backend
    python = folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not python.is_file():
        print('Creating isolated environment:', folder, flush=True)
        venv.EnvBuilder(with_pip=True).create(folder)
    requirement = ROOT / ('requirements-windows.lock.txt' if os.name == 'nt' else 'requirements-portable.lock.txt')
    mlx_requirements = ROOT / 'requirements-macos-mlx.lock.txt' if sys.platform == 'darwin' and platform.machine() == 'arm64' else None
    stamp = folder / 'yoho-setup.json'
    state = {'requirements': sha(requirement), 'backend': backend, 'torch': TORCH, 'python': list(sys.version_info[:2])}
    if mlx_requirements:
        state['mlx_requirements'] = sha(mlx_requirements)
    try:
        prepared = json.loads(stamp.read_text(encoding='utf-8')) == state
    except (OSError, ValueError):
        prepared = False
    if not prepared:
        env = online_environment()
        if os.name == 'nt':
            variant = 'cu128' if backend == 'nvidia' else 'cpu'
            run([python, '-m', 'pip', 'install', '--no-deps', '--index-url', 'https://download.pytorch.org/whl/' + variant,
                 'torch==' + TORCH + '+' + variant], env)
        else:
            run([python, '-m', 'pip', 'install', '--no-deps', '--index-url', 'https://pypi.org/simple', 'torch==' + TORCH], env)
        install = [python, '-m', 'pip', 'install', '--index-url', 'https://pypi.org/simple', '-r', requirement]
        if mlx_requirements:
            # Keep the Metal binaries compatible with the bundle's macOS 14 minimum.
            wheels = folder / 'macos14-wheels'
            run([python, '-m', 'pip', 'download', '--only-binary=:all:', '--no-deps',
                 '--platform', 'macosx_14_0_arm64', '--dest', wheels, 'mlx==0.32.4', 'mlx-metal==0.32.4'], env)
            install.extend(['-r', mlx_requirements, *sorted(wheels.glob('mlx*.whl'))])
        run(install, env)
        stamp.write_text(json.dumps(state, indent=2), encoding='utf-8')
    run([python, '-m', 'pip', 'install', '--no-deps', '--no-build-isolation', '-e', ROOT], online_environment())
    return python


def model_valid(component):
    directory = ROOT / component['directory']
    required = {**component['manifest']['files'], **component.get('extra_files', {})}
    return all((directory / name).is_file() and (directory / name).stat().st_size == info['size']
               and sha(directory / name) == info['sha256'] for name, info in required.items())


def ensure_models(python, expressions=False):
    lock = json.loads((ROOT / 'models.lock.json').read_text(encoding='utf-8'))
    keys = ['turbo', 'diarization', 'moss'] + (['sensevoice', 'qwen3'] if expressions else [])
    if sys.platform == 'darwin' and platform.machine() == 'arm64':
        keys.append('moss-mlx')
    prepared = set()
    for key in keys:
        component = lock['models'][key]
        print('Checking model:', key, flush=True)
        if not model_valid(component):
            if 'url' in component:
                for name, info in component['manifest']['files'].items():
                    download(component['url'] + '/' + name, ROOT / component['directory'] / name, info['sha256'])
            elif component['prepare'] not in prepared:
                run([python, ROOT / 'scripts' / component['prepare']], online_environment())
                prepared.add(component['prepare'])
            if not model_valid(component):
                raise RuntimeError('Pinned model checksum mismatch: ' + key)
        # The tracked lock is authoritative, including when a manifest was missing.
        (ROOT / component['directory'] / 'manifest.json').write_text(
            json.dumps(component['manifest'], indent=2), encoding='utf-8')
    print('All selected model SHA-256 checks passed.', flush=True)


def ensure_speaker_cuda():
    base = 'https://huggingface.co/csukuangfj2/sherpa-onnx-wheels/resolve/main/cuda/2.0.1/'
    wheel = download(base + SPEAKER_CUDA_WHEEL, ROOT / '.tools/downloads' / SPEAKER_CUDA_WHEEL, SPEAKER_CUDA_SHA)
    destination = ROOT / 'models/speaker-cuda'
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as package:
        paths = {name: 'sherpa_onnx/lib/' + name for name in SPEAKER_CUDA_LIBS}
        paths['SHERPA-ONNX-LICENSE'] = next(name for name in package.namelist() if name.endswith('/licenses/LICENSE'))
        for name, path in paths.items():
            target = destination / name
            data = package.read(path)
            if not target.is_file() or sha(target) != hashlib.sha256(data).hexdigest():
                temporary = target.with_suffix(target.suffix + '.partial')
                temporary.write_bytes(data)
                os.replace(temporary, target)


def ensure_inno():
    compiler = ROOT / '.tools' / 'InnoSetup' / 'ISCC.exe'
    if not compiler.is_file():
        installer = download(INNO_URL, ROOT / '.tools' / 'downloads' / 'innosetup-7.1.1-x64.exe', INNO_SHA)
        run([installer, '/SP-', '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CURRENTUSER',
             '/PORTABLE=1', '/DIR=' + str(compiler.parent)])
    if not compiler.is_file():
        raise RuntimeError('Inno Setup installation failed: ' + str(compiler))
    return compiler


def checksums(directory):
    files = [p for p in sorted(directory.iterdir()) if p.suffix in ('.exe', '.bin', '.zip')]
    (directory / 'SHA256SUMS.txt').write_text(''.join(sha(p) + '  ' + p.name + '\n' for p in files), encoding='utf-8')


def build(python, args):
    run([python, '-m', 'pytest', '-q'])
    env = online_environment()
    env.update(YOHO_CORE_ONLY='1', YOHO_BUILD_MODEL_ROOT=str(ROOT / 'models'))
    if args.backend == 'nvidia':
        env['YOHO_BUILD_SPEAKER_CUDA'] = '1'
    stage = ROOT / 'dist' / args.backend
    run([python, '-m', 'PyInstaller', '--noconfirm', '--workpath', ROOT / 'build' / args.backend,
         '--distpath', stage, ROOT / 'YOHO.spec'], env)
    package = stage / 'YOHO'
    if sys.platform == 'darwin':
        package = stage / 'YOHO.app'
        run([python, ROOT / 'scripts/collect_licenses.py', package / 'Contents/Resources', '--public', '--macos'])
        # Resource notices are added after PyInstaller signs the bundle. Reseal
        # with a free ad-hoc signature; no Developer ID or notarization is used.
        run(['codesign', '--force', '--deep', '--sign', '-', package])
        run(['codesign', '--verify', '--deep', '--strict', '--verbose=2', package])
    else:
        run([python, ROOT / 'scripts/collect_licenses.py', package, '--public'])
        run([python, ROOT / 'scripts/package_integrity.py', 'create', package])
    if args.installer:
        if sys.platform == 'darwin':
            run([python, ROOT / 'scripts/macos_release.py', 'package', package])
            print('Mac distribution:', ROOT / 'dist/releases-macos', flush=True)
            return
        if os.name != 'nt':
            raise RuntimeError('--installer requires Windows or macOS.')
        compiler = ensure_inno()
        output = ROOT / 'dist' / 'releases'
        output.mkdir(parents=True, exist_ok=True)
        version = __import__('yoho').__version__
        base = 'YOHO-' + version + '-Windows-' + ('GPU-Setup' if args.backend == 'nvidia' else 'Setup')
        command = [compiler, '/DPackageRoot=' + str(package), '/O' + str(output), '/F' + base]
        if args.backend == 'nvidia':
            command.append('/DGPUDistribution')
        run(command + [ROOT / 'installer.iss'])
        if args.backend == 'nvidia':
            with zipfile.ZipFile(output / ('YOHO-' + version + '-Windows-GPU.zip'), 'w', zipfile.ZIP_STORED, allowZip64=True) as archive:
                for path in sorted(output.glob(base + '*')):
                    if path.suffix in ('.exe', '.bin'):
                        archive.write(path, path.name)
                archive.writestr('INSTALL.txt', 'Extract ALL files, then run ' + base + '.exe. Keep .bin files beside it.\n')
        if args.expressions:
            run([compiler, '/DModelRoot=' + str(ROOT / 'models'), '/O' + str(output), ROOT / 'installer-expressions.iss'])
        checksums(output)
        print('Installer output:', output, flush=True)
    print('Portable application:', package, flush=True)


def smoke(python, backend):
    lock = json.loads((ROOT / 'models.lock.json').read_text(encoding='utf-8'))['smoke_sample']
    sample = ROOT / 'samples' / lock['file']
    if not sample.is_file() or sha(sample) != lock['sha256']:
        run([python, ROOT / 'scripts/prepare_diarization_samples.py'], online_environment())
    if sha(sample) != lock['sha256']:
        raise RuntimeError('Public smoke audio checksum mismatch')
    report = ROOT / 'build' / 'verification' / 'source-smoke.json'
    report.parent.mkdir(parents=True, exist_ok=True)
    env = online_environment()
    env.update(QT_QPA_PLATFORM='offscreen', YOHO_SMOKE_ENGINE='moss', YOHO_SMOKE_LANGUAGE='en',
               YOHO_SMOKE_SPEAKERS='2', YOHO_SMOKE_EXPRESSIONS='0', YOHO_SMOKE_EXPECT_GRAPH='0',
               YOHO_DEVICE='cpu' if backend == 'cpu' else 'auto')
    env.pop('YOHO_SMOKE_EXPECT_DEVICE', None)
    if backend == 'cpu':env['YOHO_SMOKE_EXPECT_DEVICE']='cpu'
    run([python, ROOT / 'run_yoho.py', '--smoke-test', sample, report], env)
    result = json.loads(report.read_text(encoding='utf-8'))
    if not result.get('ok'):
        raise RuntimeError('Smoke test failed: ' + result.get('error', str(report)))
    print('Offline ASR, playback, editing and export smoke passed:', report, flush=True)


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['setup', 'run', 'test', 'verify', 'build'])
    parser.add_argument('--backend', choices=['cpu', 'nvidia'], default='cpu')
    parser.add_argument('--expressions', action='store_true', help='Also download optional nonverbal AI models')
    parser.add_argument('--installer', action='store_true', help='Build a Windows installer or macOS disk image')
    parser.add_argument('--smoke', action='store_true', help='Download pinned public audio and test actual offline inference')
    args = parser.parse_args()
    python = ensure_environment(args.backend)
    if args.command == 'test':
        run([python, '-m', 'pytest', '-q'])
        return
    ensure_models(python, args.expressions)
    if args.backend == 'nvidia':
        ensure_speaker_cuda()
    if args.command == 'run':
        run([python, ROOT / 'run_yoho.py'], hide=False)
    elif args.command == 'build':
        build(python, args)
    elif args.command == 'verify' and args.smoke:
        smoke(python, args.backend)


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, subprocess.CalledProcessError, OSError) as error:
        print('YOHO preparation failed:', error, file=sys.stderr)
        sys.exit(1)
