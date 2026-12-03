import hashlib
import json
import pytest
from scripts import macos_release


def bundled_models(tmp_path, monkeypatch):
    monkeypatch.setattr(macos_release, 'ROOT', tmp_path)
    app = tmp_path / 'YOHO.app'
    models = {}
    for name in ('turbo', 'diarization', 'moss', 'moss-mlx'):
        directory = app / 'Contents/Resources/models' / name
        directory.mkdir(parents=True)
        (directory / 'weights').write_bytes(b'original')
        models[name] = {'directory': 'models/' + name, 'manifest': {'files': {
            'weights': {'size': 8, 'sha256': hashlib.sha256(b'original').hexdigest()}}}}
    (tmp_path / 'models.lock.json').write_text(json.dumps({'models': models}))
    return app, models


def test_installed_mac_model_check_reads_bundle_and_rejects_same_size_corruption(tmp_path, monkeypatch):
    app, _ = bundled_models(tmp_path, monkeypatch)
    assert macos_release.verify_models(app) == 4
    (app / 'Contents/Resources/models/moss/weights').write_bytes(b'corrupt!')
    with pytest.raises(RuntimeError, match='Bundled model mismatch: moss/weights'):
        macos_release.verify_models(app)


def test_mac_model_check_rejects_files_outside_bundle(tmp_path, monkeypatch):
    app, models = bundled_models(tmp_path, monkeypatch)
    models['moss']['manifest']['files'] = {'../../../../../outside': {'size': 0, 'sha256': ''}}
    (tmp_path / 'models.lock.json').write_text(json.dumps({'models': models}))
    with pytest.raises(RuntimeError, match='escaped application bundle'):
        macos_release.verify_models(app)
