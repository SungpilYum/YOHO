import json
from pathlib import Path
from yoho import engine


def test_frozen_model_path_ignores_user_cache_and_override(tmp_path, monkeypatch):
    monkeypatch.setattr(engine.sys, "frozen", True, raising=False)
    monkeypatch.setattr(engine.sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setenv("YOHO_MODEL_DIR", str(tmp_path / "external-cache"))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf-cache"))
    assert engine.model_path() == tmp_path / "models" / "turbo"


def test_bundle_rejects_missing_truncated_and_wrong_revision(tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "model_root", lambda: tmp_path)
    p = tmp_path / "turbo"
    p.mkdir()
    assert not engine.ready()
    manifest = {"repo": engine.MODEL_REPO, "revision": engine.MODEL_REVISION, "files": {}}
    for name in engine.MODEL_FILES:
        (p / name).write_bytes(b"test")
        manifest["files"][name] = {"size": 4}
    marker = p / "manifest.json"
    marker.write_text(json.dumps(manifest))
    assert engine.ready()
    (p / "model.bin").write_bytes(b"t")
    assert not engine.ready()
    (p / "model.bin").write_bytes(b"test")
    manifest["revision"] = "different-revision"
    marker.write_text(json.dumps(manifest))
    assert not engine.ready()
