"""Local transactional .yoho work files, identified by complete audio bytes."""
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from uuid import uuid4
from contextlib import closing, contextmanager
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from platformdirs import user_data_path
from .domain import Transcript

APPLICATION_ID = 0x594F484F
FORMAT_VERSION = 2


@dataclass(frozen=True)
class AudioIdentity:
    digest: str
    size: int
    mtime_ns: int
    ctime_ns: int

    def unchanged(self, path):
        stat=Path(path).stat()
        return (stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns)==(self.size,self.mtime_ns,self.ctime_ns)


def fingerprint(path, cancel=None, progress=lambda _:None):
    path=Path(path)
    cancel=cancel or Event()
    before=path.stat()
    digest=hashlib.sha256()
    read=0
    with path.open('rb') as stream:
        while True:
            if cancel.is_set():
                raise InterruptedError('파일 확인을 취소했습니다.')
            chunk=stream.read(4*1024*1024)
            if not chunk:break
            digest.update(chunk);read+=len(chunk)
            progress(min(100,round(read/max(before.st_size,1)*100)))
    after=path.stat()
    identity=AudioIdentity(digest.hexdigest(),after.st_size,after.st_mtime_ns,after.st_ctime_ns)
    if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise ValueError('확인 중 녹음 파일이 바뀌었습니다. 파일을 다시 선택해 주세요.')
    return identity


def encode_document(doc):
    return json.dumps(doc.to_data(),ensure_ascii=False,separators=(',',':'))


def decode_document(payload):
    return Transcript.from_data(json.loads(payload))


class WorkspaceStore:
    @staticmethod
    def default_root():
        from . import __version__
        return user_data_path('YOHO',appauthor=False)/('workspace-preview' if '.dev' in __version__ else 'workspace')

    def __init__(self, root=None):
        self.root=Path(root) if root is not None else self.default_root()

    @staticmethod
    @contextmanager
    def _connect(path, write=False):
        connection=sqlite3.connect(str(path) if write else Path(path).resolve().as_uri()+'?mode=ro',
            uri=not write,timeout=10)
        connection.row_factory=sqlite3.Row
        try:
            if write:
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute('PRAGMA synchronous=FULL')
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _validate(connection):
        if connection.execute('PRAGMA application_id').fetchone()[0]!=APPLICATION_ID or connection.execute('PRAGMA user_version').fetchone()[0] not in (1,FORMAT_VERSION):
            raise ValueError('지원하는 YOHO 작업 파일이 아닙니다.')

    def create(self, identity, audio, doc, view=None):
        if len(identity.digest)!=64 or any(c not in '0123456789abcdef' for c in identity.digest):
            raise ValueError('올바르지 않은 녹음 식별 정보입니다.')
        directory=self.root/identity.digest
        directory.mkdir(parents=True,exist_ok=True)
        path=directory/(uuid4().hex+'.yoho')
        now=time.time_ns()
        with self._connect(path,True) as db:
            db.execute(f'PRAGMA application_id={APPLICATION_ID}')
            db.execute(f'PRAGMA user_version={FORMAT_VERSION}')
            db.executescript('''CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE state(key TEXT PRIMARY KEY,payload TEXT NOT NULL);
                CREATE TABLE checkpoints(id INTEGER PRIMARY KEY,saved_ns INTEGER NOT NULL,document TEXT NOT NULL,view TEXT NOT NULL);''')
            meta={'id':path.stem,'audio_sha256':identity.digest,'audio_size':identity.size,
                'audio_path':str(Path(audio).resolve()),'audio_name':Path(audio).name,
                'created_ns':now,'saved_ns':now,'segments':len(doc.segments),
                'phase':'new' if not doc.segments and not doc.model and doc.processing_state=='complete' else doc.processing_state}
            db.executemany('INSERT INTO meta VALUES(?,?)',[(k,json.dumps(v,ensure_ascii=False)) for k,v in meta.items()])
            db.executemany('INSERT INTO state VALUES(?,?)',
                           [('document', encode_document(doc)), ('view', json.dumps(view or {}, ensure_ascii=False))])
        return path,meta

    def copy_work(self, source, destination, *, include_progress=False):
        """Publish a standalone database snapshot, including commits still in the WAL."""
        destination = Path(destination)
        if destination.exists():
            raise FileExistsError('같은 이름의 파일이 있습니다. 다른 이름을 선택하세요.')
        fd, name = tempfile.mkstemp(dir=destination.parent, suffix='.part')
        os.close(fd)
        temporary = Path(name)
        try:
            with self._connect(source) as original:
                self._validate(original)
                copy = sqlite3.connect(temporary)
                try:
                    original.backup(copy)
                    copy.execute('PRAGMA journal_mode=DELETE')
                    self._validate(copy)
                finally:
                    copy.close()
            if include_progress:
                self._restore_copy_progress(source, temporary)
            if os.name == 'nt':
                temporary.rename(destination)  # Windows rename refuses an existing destination.
            else:
                os.link(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)

    def _restore_copy_progress(self, source, snapshot):
        from .resume import recover_progress

        saved, view, meta, recovered = self.load(snapshot)
        identity = AudioIdentity(meta["audio_sha256"], meta["audio_size"], 0, 0)
        document = recover_progress(saved, source, identity)
        if document is saved and not recovered:
            return
        with closing(sqlite3.connect(snapshot)) as db, db:
            db.executemany("INSERT OR REPLACE INTO state VALUES(?,?)", (
                ("document", encode_document(document)), ("view", json.dumps(view, ensure_ascii=False))))
            db.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)", (
                ("segments", json.dumps(len(document.segments))), ("phase", json.dumps(document.processing_state))))

    def inspect(self, path):
        with self._connect(path) as db:
            self._validate(db)
            meta={row['key']:json.loads(row['value']) for row in db.execute('SELECT * FROM meta')}
            if not isinstance(meta.get('audio_sha256'),str) or len(meta['audio_sha256'])!=64:
                raise ValueError('작업의 녹음 식별 정보가 올바르지 않습니다.')
            return meta

    def set_title(self, path, title):
        with self._connect(path, True) as db:
            self._validate(db)
            db.execute("INSERT OR REPLACE INTO meta VALUES('title',?)",
                       (json.dumps(title, ensure_ascii=False),))

    def list(self, identity):
        result=[]
        for path in (self.root/identity.digest).glob('*.yoho'):
            try:
                meta=self.inspect(path)
                if meta['audio_sha256']!=identity.digest:
                    raise ValueError('녹음 식별 정보가 일치하지 않습니다.')
                result.append({'path':str(path),**meta})
            except (sqlite3.Error,ValueError,KeyError,TypeError,OSError) as exc:
                result.append({'path':str(path),'saved_ns':0,'error':str(exc)})
        return sorted(result,key=lambda item:item['saved_ns'],reverse=True)

    def load(self, path, identity=None):
        meta=self.inspect(path)
        if identity is not None and meta['audio_sha256']!=identity.digest:
            raise ValueError('이 작업에 연결된 녹음과 다른 파일입니다.')
        with self._connect(path) as db:
            state={r['key']:r['payload'] for r in db.execute('SELECT * FROM state')}
            candidates=[(state.get('document',''),state.get('view','{}'),False)]
            candidates.extend((r['document'],r['view'],True) for r in db.execute('SELECT * FROM checkpoints ORDER BY id DESC'))
            for document,view,recovered in candidates:
                try:
                    doc=decode_document(document)
                    ui=json.loads(view)
                    if not isinstance(ui,dict):raise ValueError('올바르지 않은 작업 위치입니다.')
                    if not doc.audio_duration and isinstance(ui.get('duration_ms'), (int, float)) and ui['duration_ms'] > 0:
                        doc.media_duration = ui['duration_ms'] / 1000
                    return doc,ui,meta,recovered
                except (ValueError,KeyError,TypeError):
                    continue
        raise ValueError('이 작업의 저장 내용과 복구본을 읽을 수 없습니다.')

    def save(self, path, document, view, summary, checkpoint=False):
        """All data/UI/metadata belong to one SQLite commit; never partial rows."""
        with self._connect(path,True) as db:
            self._validate(db)
            db.execute('BEGIN IMMEDIATE')
            db.execute(f'PRAGMA user_version={FORMAT_VERSION}')
            previous={r['key']:r['payload'] for r in db.execute('SELECT * FROM state')}
            old_time=json.loads(db.execute("SELECT value FROM meta WHERE key='saved_ns'").fetchone()[0])
            now=max(time.time_ns(),old_time+1)
            last=db.execute('SELECT * FROM checkpoints ORDER BY id DESC LIMIT 1').fetchone()
            periodic=last is None or now-last['saved_ns']>=300*1_000_000_000
            view_payload=json.dumps(view,ensure_ascii=False)
            point_document=(document if document is not None else previous['document']) if checkpoint else previous.get('document')
            point_view=view_payload if checkpoint else previous.get('view','{}')
            distinct=last is None or point_document!=last['document'] or point_view!=last['view']
            if previous and distinct and (checkpoint or (document is not None and periodic)):
                db.execute('INSERT INTO checkpoints(saved_ns,document,view) VALUES(?,?,?)',
                    (now if checkpoint else old_time,point_document,point_view))
                db.execute('DELETE FROM checkpoints WHERE id NOT IN (SELECT id FROM checkpoints ORDER BY id DESC LIMIT 5)')
            if document is not None:
                db.execute("INSERT OR REPLACE INTO state VALUES('document',?)",(document,))
            db.execute("INSERT OR REPLACE INTO state VALUES('view',?)",(view_payload,))
            updates={**summary,'saved_ns':now}
            db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',[(k,json.dumps(v,ensure_ascii=False)) for k,v in updates.items()])
        return now
