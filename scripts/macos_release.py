"""Native Apple Silicon packaging and installed-image verification (no paid signing)."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from yoho import __version__


def run(command, **kwargs):
    print('>', ' '.join(map(str, command)), flush=True)
    return subprocess.run(list(map(str, command)), check=True, **kwargs)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require_mac():
    if sys.platform != 'darwin' or platform.machine() != 'arm64':
        raise RuntimeError('Build on native Apple Silicon macOS with arm64 Python.')


def verify_models(app):
    # PyInstaller cross-links Resources/Frameworks inside a .app; resolve only
    # to files inside this bundle, never to the build machine's model directory.
    model_root = app / 'Contents/Resources/models'
    lock = json.loads((ROOT / 'models.lock.json').read_text(encoding='utf-8'))
    count = 0
    for key in ('turbo', 'moss', 'moss-mlx'):
        component = lock['models'][key]
        directory = model_root / Path(component['directory']).name
        required = {**component['manifest']['files'], **component.get('extra_files', {})}
        for name, info in required.items():
            path = (directory / name).resolve()
            if not path.is_relative_to(app.resolve()):
                raise RuntimeError('Model escaped application bundle: ' + name)
            if not path.is_file() or path.stat().st_size != info['size'] or sha(path) != info['sha256']:
                raise RuntimeError('Bundled model mismatch: ' + key + '/' + name)
            count += 1
    return count


def package(app):
    require_mac()
    app = app.resolve()
    run(['codesign', '--verify', '--deep', '--strict', app])
    count = verify_models(app)
    stage = app.parent
    applications = stage / 'Applications'
    if not applications.exists():
        applications.symlink_to('/Applications', target_is_directory=True)
    shutil.copy2(ROOT / 'docs/INSTALL-MACOS.md', stage / 'INSTALL-MACOS.txt')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    (stage / 'BUILD-INFO.json').write_text(json.dumps({
        'version': __version__, 'commit': commit, 'architecture': 'arm64',
        'minimum_macos': '14.0', 'inference': 'mps-bfloat16-and-coreml-or-cpu', 'model_files_verified': count,
        'signing': 'ad-hoc', 'notarized': False,
    }, indent=2), encoding='utf-8')
    output = ROOT / 'dist/releases-macos'
    output.mkdir(parents=True, exist_ok=True)
    base = 'YOHO-' + __version__ + '-macOS-AppleSilicon'
    image = output / (base + '.full.dmg')
    run(['hdiutil', 'create', '-ov', '-format', 'UDZO', '-volname', 'YOHO',
         '-srcfolder', stage, image])
    if image.stat().st_size >= 2 * 1024 ** 3:
        run(['hdiutil', 'segment', '-segmentSize', '1800m', '-o', output / (base + '.dmg'), image])
        image.unlink()
    else:
        image.replace(output / (base + '.dmg'))
    images = sorted([*output.glob('*.dmg'), *output.glob('*.dmgpart')])
    if not images or any(p.stat().st_size >= 2 * 1024 ** 3 for p in images):
        raise RuntimeError('Release assets must each be below 2 GiB.')
    shutil.copy2(ROOT / 'docs/INSTALL-MACOS.md', output / 'INSTALL-MACOS.txt')
    (output / 'SHA256SUMS-MACOS.txt').write_text(
        ''.join(sha(p) + '  ' + p.name + '\n' for p in images), encoding='utf-8')
    print(json.dumps({p.name: p.stat().st_size for p in images}), flush=True)


def verify(image):
    require_mac()
    reports = ROOT / 'build/verification/macos'
    reports.mkdir(parents=True, exist_ok=True)
    lock = json.loads((ROOT / 'models.lock.json').read_text(encoding='utf-8'))['smoke_sample']
    sample = ROOT / 'samples' / lock['file']
    if not sample.is_file() or sha(sample) != lock['sha256']:
        run([sys.executable, ROOT / 'scripts/prepare_diarization_samples.py'])
    if sha(sample) != lock['sha256']:
        raise RuntimeError('Pinned public test audio mismatch')
    with tempfile.TemporaryDirectory(prefix='yoho-macos-') as folder:
        mount = Path(folder) / 'volume'
        mount.mkdir()
        run(['hdiutil', 'attach', '-readonly', '-nobrowse', '-mountpoint', mount, image.resolve()])
        try:
            app = mount / 'YOHO.app'
            executable = app / 'Contents/MacOS/YOHO'
            run(['file', executable])
            run(['codesign', '--verify', '--deep', '--strict', app])
            import plistlib
            with (app / 'Contents/Info.plist').open('rb') as stream:
                plist = plistlib.load(stream)
            assert plist['CFBundleDisplayName'] == 'YOHO'
            assert (app / 'Contents/Resources' / plist['CFBundleIconFile']).is_file()
            model_files = verify_models(app)
            env = os.environ.copy()
            env.update(QT_QPA_PLATFORM='offscreen', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                       YOHO_DEVICE='cpu', YOHO_SMOKE_ENGINE='moss', YOHO_SMOKE_LANGUAGE='en',
                       YOHO_SMOKE_SPEAKERS='2', YOHO_SMOKE_EXPRESSIONS='0',
                       YOHO_SMOKE_EXPECT_DEVICE='cpu', YOHO_SMOKE_EXPECT_GRAPH='0')
            for mode, filename in (('--smoke-test', 'frozen-smoke.json'),
                                   ('--workspace-smoke', 'workspace-smoke.json')):
                report = reports / filename
                run([executable, mode, sample.resolve(), report], env=env, timeout=900)
                data = json.loads(report.read_text(encoding='utf-8'))
                if not data.get('ok'):
                    raise RuntimeError(filename + ': ' + data.get('traceback', str(data)))
                if mode == '--workspace-smoke':
                    assert data['forced_app_exit'] and data['recovered_transcript_visible']
                    assert data['saved_speakers_visible'] and data['resume_button_visible']
                print(filename, json.dumps(data, ensure_ascii=False), flush=True)
            chrome = reports / 'editor-window.json'
            run([executable, '--window-frame-smoke', sample.resolve(), Path(folder) / 'editor-window-work', chrome],
                env=env, timeout=120)
            editor_window = json.loads(chrome.read_text(encoding='utf-8'))
            assert editor_window['ok'] and editor_window['frameless_maximize_restore']
            assert editor_window['live_speaker_controls_right']
            model_switch = reports / 'model-switch.json'
            run([executable, '--model-switch-smoke', Path(folder) / 'model-switch-work', model_switch],
                env={**env, 'YOHO_DEVICE':'auto'}, timeout=300)
            assert json.loads(model_switch.read_text(encoding='utf-8'))['model_switch_prepared']
            env.update(YOHO_DEVICE='auto', YOHO_RESIDENT_ENGINE='moss-mlx',
                       YOHO_RESIDENT_EXPECT_DEVICE='mlx', YOHO_RESIDENT_CHECK_SWITCH='1')
            report = reports / 'resident-mlx.json'
            run([executable, '--resident-smoke', sample.resolve(), Path(folder) / 'resident-mlx', report],
                env=env, timeout=900)
            mlx_result = json.loads(report.read_text(encoding='utf-8'))
            if not mlx_result.get('ok') or not mlx_result.get('model_switch_prepared'):
                raise RuntimeError('Frozen Apple GPU MOSS verification failed: ' + str(mlx_result))
            assert mlx_result['active_model_and_device_visible']
            assert mlx_result['offline_speaker_audit'] and mlx_result['developer_details_available']
            assert mlx_result['single_window_skips_er'] and mlx_result['resident_er_reused']
            assert mlx_result['expanded_progress_details'] and mlx_result['range_review_preserves_edits']
            assert mlx_result['empty_window_stays_on_progress']
            import wave
            long_sample = Path(folder) / 'three-windows.wav'
            with wave.open(str(sample), 'rb') as source, wave.open(str(long_sample), 'wb') as output:
                output.setparams(source.getparams())
                output.writeframes(source.readframes(source.getnframes()) * 4)
            report = reports / 'resume-mlx.json'
            run([executable, '--release-smoke', long_sample, report], timeout=900,
                env={**env, 'YOHO_RELEASE_SMOKE_ENGINE': 'moss-mlx', 'YOHO_SPEAKER_PROVIDER': 'coreml',
                     'YOHO_VALIDATION_OFFLINE': '1'})
            resume = json.loads(report.read_text(encoding='utf-8'))
            if not resume.get('ok') or not resume.get('user_edit_preserved') or not resume.get('resumed_with_numeric_progress'):
                raise RuntimeError('Frozen Apple GPU MOSS resume failed: ' + str(resume))
            assert resume['live_completed_rows'] and resume['open_editor_preserved'] and resume['fixed_speakers_limited']
            assert resume['speaker_audit_recovered'] and resume['speaker_audit_samples'] > 0
            whisper = reports / 'whisper-transcript-only.json'
            run([executable, '--benchmark-moss', sample.resolve(), whisper, '--model', 'turbo',
                 '--device', 'cpu', '--runs', '1'], env=env, timeout=900)
            whisper_report = json.loads(whisper.read_text(encoding='utf-8'))
            assert whisper_report['ok'] and whisper_report['runs'][0]['detected_speakers'] is None
            env.pop('YOHO_RESIDENT_ENGINE')
            env.pop('YOHO_RESIDENT_CHECK_SWITCH')
            probe = run([sys.executable, '-c', 'import torch; print(torch.backends.mps.is_available())'],
                        capture_output=True, text=True)
            mps_available = probe.stdout.strip() == 'True'
            if mps_available:
                report = reports / 'mps-benchmark.json'
                run([executable, '--benchmark-moss', sample.resolve(), report, '--device', 'mps'],
                    env=env, timeout=900)
                data = json.loads(report.read_text(encoding='utf-8'))
                if not data.get('ok') or data.get('device') != 'mps':
                    raise RuntimeError('Frozen MPS benchmark failed: ' + str(data))
                env.update(YOHO_DEVICE='mps', YOHO_RESIDENT_EXPECT_DEVICE='mps')
                report = reports / 'resident-mps-coreml.json'
                run([executable, '--resident-smoke', sample.resolve(), Path(folder) / 'resident', report],
                    env=env, timeout=900)
                assert json.loads(report.read_text(encoding='utf-8'))['ok']
                print('MPS benchmark:', json.dumps(data), flush=True)
            else:
                print('This build runner does not expose a Metal GPU to PyTorch.', flush=True)
            if os.environ.get('YOHO_MAC_WHISPER_METAL') == '1':
                report = reports / 'whisper-metal-benchmark.json'
                reference = Path(folder) / 'reference.txt'
                reference.write_text(lock['transcript'], encoding='utf-8')
                run([executable, '--benchmark-moss', sample.resolve(), report, '--model', 'turbo',
                     '--device', 'mps', '--compare-cpu', '--reference', reference], env=env, timeout=900)
                validate_whisper_acceleration(report)
            (reports / 'distribution.json').write_text(json.dumps({
                'ok': True, 'architecture': platform.machine(), 'macos': platform.mac_ver()[0],
                'bundled_models_verified': model_files, 'read_only_image_launch': True,
                'ad_hoc_signature_valid': True, 'physical_m2_tested': False,
                'borderless_editor_window': True, 'live_speaker_controls_right': True,
                'frozen_mps': 'passed' if mps_available else 'unavailable_on_runner',
                'frozen_mlx': 'passed', 'model_switch_prepared': True,
                'frozen_mlx_resume': 'passed', 'faster_whisper_transcript_only': True,
                'forced_app_recovery': 'passed',
                'live_completed_rows': True, 'fixed_speakers_limited': True, 'active_model_and_device_visible': True,
                'offline_speaker_audit': True, 'developer_details_available': True, 'expected_count_is_hint': True,
                'single_window_skips_er': True, 'resident_er_reused': True,
                'expanded_progress_details': True, 'range_review_preserves_edits': True,
                'empty_window_stays_on_progress': True,
                'speaker_audit_recovered': True,
                'whisper_metal': os.environ.get('YOHO_MAC_WHISPER_METAL') == '1',
            }, indent=2), encoding='utf-8')
        finally:
            run(['hdiutil', 'detach', mount])


def validate_mlx(report):
    data = json.loads(report.read_text(encoding='utf-8'))
    language = data.get('language')
    comparison = data.get('comparison', {})
    unit = 'character' if language == 'ko' else 'word'
    if (not data.get('ok') or data.get('device') != 'mlx'
            or language == 'en' and not comparison.get('same_speaker_count')
            or any(run['used_window_recovery'] for run in data.get('runs', ()))
            or comparison.get(f'gpu_{unit}_errors', float('inf'))
            > comparison.get(f'mps_{unit}_errors', 0) + max(1, comparison.get('reference_units', 0) * .04)):
        raise RuntimeError('Apple GPU MOSS validation failed: ' + str(data))


def validate_whisper_acceleration(report):
    result = json.loads(Path(report).read_text(encoding='utf-8'))
    comparison = result['comparison']
    unit = 'character' if result['language'] == 'ko' else 'word'
    if not (result['ok'] and comparison['elapsed_speedup'] > 1
            and comparison[f'gpu_{unit}_errors'] <= comparison[f'cpu_{unit}_errors']
            and comparison['same_language'] and comparison['same_speaker_count']):
        raise RuntimeError('Whisper Metal speed and transcript checks failed: ' + str(comparison))
    print('Whisper Metal comparison:', json.dumps(comparison), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['package', 'verify', 'check-whisper', 'check-mlx'])
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    {'package': package, 'verify': verify, 'check-whisper': validate_whisper_acceleration,
     'check-mlx': validate_mlx}[args.command](args.path)
