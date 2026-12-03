"""Run the YOHO workbench with an isolated library of fictional examples."""
import argparse
import math
import struct
import sys
import wave
from pathlib import Path

from platformdirs import user_data_path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from yoho.domain import Segment, Transcript
from yoho.preferences import Preferences
from yoho.revisions import edit
from yoho.workbench import Workbench, WorkPane
from yoho.workspace import encode_document, fingerprint
from examples.rounded_controls import EditableTitle


PREVIEW_ROOT = user_data_path("YOHO UI Preview", appauthor=False)
EXAMPLE_LINES = (
    ("A", "오늘은 어디서부터 이야기해볼까요?"),
    ("B", "지난주에 있었던 일부터 천천히 이야기하고 싶어요."),
    ("A", "괜찮습니다. 편한 속도로 말씀해 주세요."),
    ("B", "처음에는 설명하기 어렵다고 생각했는데, 지금은 조금 정리가 된 것 같아요."),
    ("A", "조금 정리가 됐다고 느끼신 부분을 같이 살펴볼까요?"),
    ("B", "그 이야기를 해보면 다음에 뭘 할지 알 수 있을 것 같아요."),
)


class PreviewPreferences(Preferences):
    @staticmethod
    def path():
        return PREVIEW_ROOT / "preferences.json"

    def save(self):
        self.path().parent.mkdir(parents=True, exist_ok=True)
        super().save()


def sample_recording(path, pitch):
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Short, quiet markers make seeking and segmented playback testable without private recordings.
    frequency = 16000
    frames = bytearray()
    for tick in range(24 * frequency):
        phase = tick % (4 * frequency)
        level = 550 * math.sin(2 * math.pi * pitch * tick / frequency) if 1000 < phase < 4400 else 0
        frames.extend(struct.pack("<h", round(level)))
    with wave.open(str(path), "wb") as recording:
        recording.setparams((1, 2, frequency, 0, "NONE", "not compressed"))
        recording.writeframes(frames)


def seed_examples(store):
    fixtures = store.root.parent / "example-recordings"
    original = fixtures / "예시-연결용.wav"
    linked = fixtures / "예시-재생용.wav"
    sample_recording(original, 480)
    sample_recording(linked, 360)
    if (fixtures / "seeded").exists():
        return original
    identities = {path: fingerprint(path) for path in (original, linked)}
    for index, (name, client, session, connected) in enumerate((
        ("녹음 01", "", None, True),
        ("첫 상담", "내담자 A", 1, True),
        ("녹음 02", "내담자 A", None, True),
        ("두 번째 상담", "내담자 A", 2, True),
        ("초기 면담", "내담자 B", 1, True),
        ("녹음 03", "", None, False),
        ("세 번째 상담", "내담자 A", 3, True),
    )):
        audio = linked if connected else fixtures / "이전 폴더" / "녹음 03.wav"
        rows = [Segment(4*i, 4*i+3.1, line, speaker) for i, (speaker, line) in enumerate(EXAMPLE_LINES)]
        doc = Transcript(str(audio), rows, model="화면 샘플", detected_speakers=2,
                         speaker_names={"A": "상담자", "B": "내담자"},
                         resume_data={"duration": 24, "until": 24, "complete": True})
        if index == 6:
            edit(rows[1], "text", "지난주에 있었던 일부터 천천히 말해보고 싶어요.")
        path, _ = store.create(identities[linked if connected else original], audio, doc)
        store.save(path, encode_document(doc), {},
                   {"preview_title": name, "preview_client": client, "preview_session": session, "preview_fixture": True})
    (fixtures / "seeded").touch()
    return original


class PreviewWindow(Workbench):
    def __init__(self, root=PREVIEW_ROOT, preferences=None, inference=None):
        from yoho.resident import ResidentService

        root = Path(root)
        super().__init__(workspace_root=root / "workspace", catalog_path=root / "clients.json",
                         preferences=preferences or PreviewPreferences.load(),
                         inference=inference or ResidentService(), preview=True)
        self.example_audio = seed_examples(self.store)


class RoundedPreviewWindow(PreviewWindow):
    def apply_colors(self):
        super().apply_colors()
        self.setStyleSheet("""
            QToolButton#titlePencil {background:transparent;border:1px solid transparent;}
            QToolButton#titlePencil:hover {background:%(hover)s;border-color:%(line)s;}
            QToolButton#titlePencil:focus {border-color:%(focus)s;}
            QLineEdit#roundedTitleInput {font-size:27px;font-weight:700;padding:3px 7px;}
        """ % self.colors)
        for pane in self.panes():
            if hasattr(pane, "preview_title"):
                pane.preview_title.pencil.setIcon(QIcon(self.control_icons["pencil"]))

    def add_tab(self, title):
        pane = super().add_tab(title)
        layout = pane.centralWidget().layout()
        placeholder = QWidget()
        layout.replaceWidget(pane.editor_heading, placeholder)
        pane.preview_title = EditableTitle(pane)
        layout.replaceWidget(placeholder, pane.preview_title)
        placeholder.deleteLater()
        pane.preview_title.pencil.setIcon(QIcon(self.control_icons["pencil"]))
        return pane

    def open_editor_sample(self):
        sample = next((path for path, meta in self.all_works()
                       if meta.get("preview_fixture") and meta.get("preview_session") == 3), None)
        return sample is not None and self.open_saved(sample)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--theme", choices=("light", "dark"))
    parser.add_argument("--editor-sample", action="store_true", help="open the example transcript when launched")
    parser.add_argument("--warm-model", action="store_true", help="prepare the full local model before opening")
    options = parser.parse_args()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("YOHO UI Preview")
    preferences = PreviewPreferences.load()
    if options.theme:
        preferences.theme = options.theme
    inference = None
    if options.warm_model:
        from yoho.resident import ResidentService
        from yoho.startup import StartupDialog
        from yoho.theme import apply_theme
        apply_theme(preferences)
        inference = ResidentService()
        splash = StartupDialog(inference, preferences.engine, theme=preferences.theme)
        if splash.exec() != QDialog.DialogCode.Accepted:
            inference.close(force=True)
            return 1
    window = RoundedPreviewWindow(preferences=preferences, inference=inference)
    window.show()
    if options.editor_sample:
        window.open_editor_sample()
    return app.exec()


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    sys.exit(main())

