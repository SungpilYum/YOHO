"""Persistent client management, history and batch export for the local workspace."""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import cmp_to_key
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unicodedata
from uuid import uuid4

from PySide6.QtCore import QCollator, QLocale, QLockFile, Qt

from .domain import atomic_write
from .workspace import WorkspaceStore


def client_key(name):
    return unicodedata.normalize("NFC", name.strip()).casefold()


class ClientCatalog:
    sections = ("clients", "assignments", "sessions", "trash")
    limit = 10

    def __init__(self, path):
        self.path = Path(path)
        self.data = {**{key: {} for key in self.sections}, "history": [], "cursor": 0}
        self._serialized = None
        self.reload()

    def reload(self):
        data = {**{key: {} for key in self.sections}, "history": [], "cursor": 0}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            raw = None
        except OSError:
            return
        try:
            saved = json.loads(raw) if raw is not None else {}
            data.update({key: saved[key] for key in self.sections if isinstance(saved.get(key), dict)})
            if isinstance(saved.get("history"), list):
                history = saved["history"][-self.limit:]
                discarded = len(saved["history"]) - len(history)
                position = int(saved.get("cursor", len(saved["history"]))) - discarded
                data.update(history=history, cursor=max(0, min(len(history), position)))
        except (ValueError, TypeError, AttributeError):
            return
        self.data, self._serialized = data, raw

    @property
    def clients(self):
        return self.data["clients"]

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock = QLockFile(str(self.path) + ".lock")
        if not lock.tryLock(150):
            raise OSError("다른 YOHO 창에서 내담자 목록을 저장 중입니다. 잠시 후 다시 시도하세요.")
        try:
            try:
                current = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                current = None
            if current != self._serialized:
                self.reload()
                raise OSError("다른 YOHO 창에서 내담자 목록이 바뀌었습니다. 목록을 확인하고 다시 시도하세요.")
            yield
        finally:
            lock.unlock()

    def write(self, data):
        serialized = json.dumps(data, ensure_ascii=False, indent=2)
        atomic_write(self.path, serialized)
        self.data, self._serialized = data, serialized

    def save(self, data):
        with self.locked():
            self.write(data)

    def append_history(self, step, data=None):
        history = (self.data["history"][:self.data["cursor"]] + [step])[-self.limit:]
        self.save({**(self.data if data is None else data), "history": history, "cursor": len(history)})

    def commit(self, title, updates, *, remove=()):
        # A patch stores presence as well as value. None marks explicit unassignment.
        changes = []
        for section, pairs in updates.items():
            for entry, value in pairs.items():
                before = [entry in self.data[section], self.data[section].get(entry)]
                after = [True, value]
                if before != after:
                    changes.append([section, entry, before, after])
        for section, entry in remove:
            if entry in self.data[section]:
                changes.append([section, entry, [True, self.data[section][entry]], [False, None]])
        if not changes:
            return False
        self.append_history({"title": title, "changes": changes}, self.apply_patch(changes, forward=True))
        return True

    def apply_patch(self, changes, *, forward):
        data = {**self.data, **{section: self.data[section].copy() for section in self.sections}}
        for section, entry, before, after in changes:
            exists, value = after if forward else before
            if exists:
                data[section][entry] = value
            else:
                data[section].pop(entry, None)
        return data

    def history_step(self, forward):
        position = self.data["cursor"] if forward else self.data["cursor"] - 1
        history = self.data["history"]
        return history[position] if 0 <= position < len(history) else None

    def replay(self, forward):
        step = self.history_step(forward)
        if not step:
            return False
        self.save({**self.apply_patch(step.get("changes", ()), forward=forward),
                   "cursor": self.data["cursor"] + (1 if forward else -1)})
        return True

    def discard_history_step(self, forward):
        cursor = self.data["cursor"]
        position = cursor if forward else cursor - 1
        history = self.data["history"]
        if 0 <= position < len(history):
            self.save({**self.data, "history": history[:position] + history[position + 1:],
                       "cursor": cursor - (position < cursor)})

    def validate_name(self, name, key=None):
        name = unicodedata.normalize("NFC", name.strip())
        if not name or len(name) > 80:
            raise ValueError("이름을 1~80자로 입력하세요.")
        if any(other != key and client_key(label) == client_key(name) for other, label in self.clients.items()):
            raise ValueError("같은 이름의 내담자가 이미 있습니다.")
        return name

    def change_name(self, name, key=None):
        name = self.validate_name(name, key)
        title = "내담자 이름 변경" if key else "내담자 추가"
        key = key or uuid4().hex
        self.commit(title, {"clients": {key: name}})
        return key

    def import_labels(self, works):
        clients = self.clients.copy()
        assignments = self.data["assignments"].copy()
        existing = {client_key(name): key for key, name in clients.items()}
        for path, meta in works:
            name = meta.get("preview_client")
            if path.stem not in assignments and isinstance(name, str) and name.strip():
                key = existing.setdefault(client_key(name), uuid4().hex)
                clients.setdefault(key, name.strip())
                assignments[path.stem] = key
        if clients != self.clients or assignments != self.data["assignments"]:
            self.save({**self.data, "clients": clients, "assignments": assignments})

    def assign(self, paths, key):
        if key is not None and key not in self.clients:
            raise ValueError("내담자를 찾을 수 없습니다.")
        changes = dict.fromkeys((path.stem for path in paths if self.owner(path) != key), key)
        return self.commit(f"축어록 {len(changes)}개 이동",
                           {"assignments": changes, "sessions": dict.fromkeys(changes)})

    def set_work_details(self, path, name, session):
        existing = next((key for key, alias in self.clients.items() if client_key(alias) == client_key(name)), None)
        new = {uuid4().hex: self.validate_name(name)} if name and existing is None else {}
        key = existing or next(iter(new), None)
        return self.commit("내담자·회기 지정", {"clients": new, "assignments": {path.stem: key},
                                                    "sessions": {path.stem: session if key else None}})

    def delete(self, clients, paths, *, related_paths=()):
        clients = set(clients)
        trashed = {path.stem: True for path in paths}
        released = {path.stem: None for path in related_paths if path.stem not in trashed}
        if clients:
            title = f"내담자 {len(clients)}명 삭제"
            if trashed:
                title += f" · 축어록 {len(trashed)}개 휴지통"
        else:
            title = f"축어록 {len(trashed)}개 휴지통"
        return self.commit(title, {"trash": trashed, "assignments": released, "sessions": released},
                           remove=(("clients", client) for client in clients))

    def owner(self, path):
        key = self.data["assignments"].get(path.stem)
        return key if key in self.clients else None

    def session(self, path, meta):
        if path is None or self.owner(path) is None:
            return None
        return self.data["sessions"].get(path.stem, meta.get("preview_session"))

    def trashed(self, path):
        return bool(self.data["trash"].get(path.stem))

    def restore(self, stems):
        return self.commit("휴지통에서 축어록 복원", {}, remove=(("trash", stem) for stem in stems))

    def purge(self, stems, remove_work):
        """Keep failed items in the trash and forget history for files that were purged."""
        with self.locked():
            removed, failures = set(), []
            for stem in stems:
                if not self.data["trash"].get(stem):
                    continue
                try:
                    remove_work(stem)
                except OSError as error:
                    failures.append(str(error))
                else:
                    removed.add(stem)
            if not removed:
                return failures
            data = {**self.data}
            for section in ("trash", "assignments", "sessions"):
                data[section] = {key: value for key, value in data[section].items() if key not in removed}
            history, cursor = [], 0
            for index, step in enumerate(data["history"]):
                if step.get("work") in removed:
                    continue
                if "changes" in step:
                    changes = [change for change in step["changes"] if change[0] == "clients" or change[1] not in removed]
                    if not changes:
                        continue
                    step = {**step, "changes": changes}
                history.append(step)
                cursor += index < data["cursor"]
            self.write({**data, "history": history, "cursor": cursor})
            return failures

    def named_clients(self):
        collator = QCollator(QLocale("ko_KR"))
        collator.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        return sorted(self.clients.items(), key=cmp_to_key(lambda a, b: collator.compare(a[1], b[1])))


class LibraryStore(WorkspaceStore):
    work_suffixes = (".yoho", ".yoho.progress.json", ".yoho-wal", ".yoho-shm", ".yoho-journal")

    def __init__(self, root, catalog):
        super().__init__(root)
        self.catalog = catalog

    def list(self, identity):
        return [item for item in super().list(identity) if not self.catalog.trashed(Path(item["path"]))]

    def work_files(self):
        root = self.root.resolve()
        return (path for path in self.root.glob("*/*.yoho")
                if not path.is_symlink() and path.parent.resolve() == root / path.parent.name)

    def remove_trashed(self, stem):
        if not re.fullmatch(r"[a-f0-9]{32}", stem):
            raise OSError("휴지통 작업 식별 정보가 올바르지 않습니다.")
        root = self.root.resolve()
        for folder in root.glob("*"):
            if not folder.is_dir() or folder.is_symlink() or folder.resolve() != folder:
                continue
            if not re.fullmatch(r"[a-f0-9]{64}", folder.name):
                continue
            paths = [folder / (stem + suffix) for suffix in self.work_suffixes]
            if not any(path.exists() or path.is_symlink() for path in paths):
                continue
            lock = QLockFile(str(paths[0]) + ".lock")
            lock.setStaleLockTime(0)
            if not lock.tryLock(150):
                raise OSError("다른 YOHO 창에서 휴지통의 축어록을 사용 중입니다.")
            try:
                for path in paths:
                    path.unlink(missing_ok=True)
            finally:
                lock.unlock()


EXTENSIONS = {"txt": ".txt", "counseling": ".txt", "srt": ".srt", "csv": ".csv", "project": ".yoho.json", "yoho": ".yoho"}


@dataclass(frozen=True)
class ExportOptions:
    kind: str
    timestamps: bool
    speakers: bool
    merge: bool
    numbers: bool
    fillers: bool

    @classmethod
    def from_dialog(cls, dialog, fillers):
        return cls(dialog.format.currentData(), dialog.timestamps.isChecked(), dialog.speakers.isChecked(),
                   dialog.merge_consecutive.isChecked(), dialog.number_speakers.isChecked(), fillers)

    def write(self, document, path, *, client=None, session=None):
        if self.kind == "counseling":
            document.export_counseling(path, include_timestamps=self.timestamps, merge_consecutive=self.merge,
                                       number_speakers=self.numbers, filler_parentheses=self.fillers,
                                       client=client, session=session)
        elif self.kind == "txt":
            document.export_txt(path, self.timestamps, self.speakers, include_metadata=False,
                                filler_parentheses=self.fillers)
        elif self.kind == "srt":
            document.export_srt(path, self.speakers, filler_parentheses=self.fillers)
        elif self.kind == "csv":
            document.export_csv(path, filler_parentheses=self.fillers)
        elif self.kind == "project":
            document.save(path)
        else:
            raise ValueError("이 형식은 YOHO 작업 파일에서 내보내야 합니다.")


def export_stem(title, client, session, created_ns):
    date = datetime.fromtimestamp(created_ns / 1e9).strftime("%Y-%m-%d")
    if client and session:
        title = f"{client}_{session}회기"
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")[:140].rstrip(" .")
    return f"{safe or '축어록'}_{date}"


def export_batch_file(write, directory, stem, extension):
    """Publish a separate file and reserve an available name without overwriting."""
    with TemporaryDirectory(prefix=".yoho-export-", dir=directory) as temp:
        staged = Path(temp) / ("output" + extension)
        write(staged)
        attempt = 1
        while True:
            suffix = f" ({attempt})" if attempt > 1 else ""
            destination = directory / f"{stem}{suffix}{extension}"
            try:
                if os.name == "nt":
                    staged.rename(destination)
                else:
                    os.link(staged, destination)
            except FileExistsError:
                attempt += 1
            else:
                return destination
