import hashlib
import json
from pathlib import Path
import pytest
import bootstrap


def test_download_rejects_corruption_and_does_not_activate_partial(tmp_path):
    source=tmp_path/'upstream';source.write_bytes(b'correct payload')
    output=tmp_path/'download.exe'
    with pytest.raises(RuntimeError,match='checksum'):
        bootstrap.download(source.as_uri(),output,'0'*64)
    assert not output.exists()
    bootstrap.download(source.as_uri(),output,hashlib.sha256(source.read_bytes()).hexdigest())
    assert output.read_bytes()==source.read_bytes()


def test_model_hash_check_catches_same_size_changes(tmp_path,monkeypatch):
    monkeypatch.setattr(bootstrap,'ROOT',tmp_path)
    path=tmp_path/'models'/'a';path.mkdir(parents=True)
    (path/'weights').write_bytes(b'1234')
    component={'directory':'models/a','manifest':{'files':{'weights':{'size':4,'sha256':hashlib.sha256(b'1234').hexdigest()}}}}
    assert bootstrap.model_valid(component)
    (path/'weights').write_bytes(b'4321')
    assert not bootstrap.model_valid(component)


def test_missing_package_license_triggers_preparation(tmp_path,monkeypatch):
    monkeypatch.setattr(bootstrap,'ROOT',tmp_path)
    directory=tmp_path/'models/a';directory.mkdir(parents=True)
    (directory/'weights').write_bytes(b'weight')
    component={'directory':'models/a','manifest':{'files':{'weights':{
        'size':6,'sha256':hashlib.sha256(b'weight').hexdigest()}}},
        'extra_files':{'LICENSE':{'size':7,'sha256':hashlib.sha256(b'license').hexdigest()}}}
    assert not bootstrap.model_valid(component)
    (directory/'LICENSE').write_bytes(b'license')
    assert bootstrap.model_valid(component)


def test_reuses_verified_models_and_recreates_trusted_manifest(tmp_path,monkeypatch):
    monkeypatch.setattr(bootstrap,'ROOT',tmp_path)
    models={}
    for key in ('turbo','moss','diarization','moss-mlx'):
        path=tmp_path/'models'/key;path.mkdir(parents=True)
        (path/'weights').write_bytes(key.encode())
        models[key]={'directory':'models/'+key,'prepare':'unused.py','manifest':{'files':{'weights':{
            'size':len(key),'sha256':hashlib.sha256(key.encode()).hexdigest()}}}}
    (tmp_path/'models.lock.json').write_text(json.dumps({'models':models}))
    monkeypatch.setattr(bootstrap,'run',lambda *args,**kwargs:pytest.fail('Verified models must not download'))
    bootstrap.ensure_models('python')
    assert json.loads((tmp_path/'models/moss/manifest.json').read_text())==models['moss']['manifest']
