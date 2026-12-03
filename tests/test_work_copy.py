from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from yoho.app import MainWindow
from yoho.domain import Segment, Transcript, atomic_write
from yoho.preferences import Preferences
from yoho.revisions import edit
from yoho.workspace import WorkspaceStore, encode_document, fingerprint
from yoho.workspace_check import wait


def test_work_file_export_includes_newer_transcription_checkpoint(tmp_path):
    audio = tmp_path / "original.wav"
    audio.write_bytes(b"same recording bytes")
    identity = fingerprint(audio)
    store = WorkspaceStore(tmp_path / "works")
    first = Segment(0, 1, "AI 원문", "A")
    signature = {"audio_sha256": identity.digest}
    saved = Transcript(str(audio), [first], resume_data={"signature": signature, "until": 1})
    edit(first, "text", "사용자 교정")
    view = {"cell": {"segment_id": first.id, "column": 3}, "playback_ms": 120}
    path, _ = store.create(identity, audio, saved, view)
    latest = Transcript(str(audio), [Segment(0, 1, "AI 원문", "A", id=first.id),
                                    Segment(1, 2, "아직 화면에 저장되기 전 대화", "B")],
                        resume_data={"signature": signature, "until": 2})
    atomic_write(Path(str(path) + ".progress.json"), encode_document(latest))
    output = tmp_path / "transfer.yoho"
    store.copy_work(path, output, include_progress=True)
    exported, position, metadata, _ = store.load(output, identity)
    assert [segment.text for segment in exported.segments] == ["사용자 교정", "아직 화면에 저장되기 전 대화"]
    assert exported.resume_data["until"] == 2 and metadata["segments"] == 2 and position == view
    assert len(store.load(path)[0].segments) == 1


def test_work_copy_keeps_wal_edits_and_view_when_imported_into_light(tmp_path):
    app = QApplication.instance() or QApplication([])
    original = tmp_path / 'original.wav'
    original.write_bytes(b'same recording bytes')
    store = WorkspaceStore(tmp_path / 'full')
    original_doc = Transcript(str(original), [Segment(0, 1, 'AI 원문', 'A')],
        resume_data={'completed': [0], 'signature': {'engine': 'moss'}, 'windows': [[0, 1], [1, 2]]})
    path, _ = store.create(fingerprint(original), original, original_doc)
    edit(original_doc.segments[0], 'text', 'Full 교정')
    view = {'cell': {'segment_id': original_doc.segments[0].id, 'column': 3}, 'playback_ms': 120}
    transfer = tmp_path / 'transfer'
    transfer.mkdir()
    copied = transfer / 'shared.yoho'
    with store._connect(path, True):
        store.save(path, encode_document(original_doc), view, {}, checkpoint=True)
        store.copy_work(path, copied)
    with pytest.raises(FileExistsError):
        store.copy_work(path, copied)
    original.rename(transfer / original.name)
    window = MainWindow(preferences=Preferences(), workspace_root=tmp_path / 'light', light=True)
    errors = []
    window.show_error = errors.append
    window.show()
    try:
        assert window.load_path(copied)
        wait(app, lambda: window.workspace.path is not None and not window.workspace.suspended)
        assert not errors
        window.speaker_mode.setCurrentIndex(window.speaker_mode.findData('auto'))
        assert window.speaker_count.isHidden()
        imported, imported_view, _, _ = window.workspace.store.load(window.workspace.path)
        assert imported.segments[0].text == 'Full 교정'
        assert imported.segments[0].versions['text']['ai'] == 'AI 원문'
        assert imported.resume_data == original_doc.resume_data
        assert imported_view == view and Path(imported.audio_path) == transfer / original.name
        window.table.item(0, 3).setText('Light 교정')
        returned = transfer / 'returned.yoho'
        assert window.workspace.save_copy(returned)
        result, _, _, _ = store.load(returned, fingerprint(transfer / original.name))
        assert result.segments[0].text == 'Light 교정'
        assert result.resume_data == original_doc.resume_data
        assert store.load(copied)[0].segments[0].text == 'Full 교정'
    finally:
        window.close()
