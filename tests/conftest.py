import pytest


@pytest.fixture(autouse=True)
def isolated_workspaces(tmp_path,monkeypatch):
    from yoho.workspace import WorkspaceStore
    monkeypatch.setattr(WorkspaceStore,'default_root',staticmethod(lambda:tmp_path/'workspaces'))
