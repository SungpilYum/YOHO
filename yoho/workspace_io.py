"""Background file lookup and coalesced SQLite writes; GUI objects stay on GUI thread."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event,Lock
import time
from PySide6.QtCore import QObject,QThread,Signal
from .workspace import fingerprint,encode_document


class WorkspaceLookup(QThread):
    result=Signal(object)
    error=Signal(str)
    progress=Signal(int)

    def __init__(self, store, audio):
        super().__init__()
        self.store,self.audio=store,audio
        self.cancel=Event()

    def run(self):
        try:
            identity=fingerprint(self.audio,self.cancel,self.progress.emit)
            items=self.store.list(identity)
            if not self.cancel.is_set():self.result.emit((identity,items))
        except InterruptedError:
            pass
        except Exception as exc:
            if not self.cancel.is_set():self.error.emit(str(exc))


class WorkspaceWriter(QObject):
    saved=Signal(object)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store=store
        self.executor=ThreadPoolExecutor(max_workers=1,thread_name_prefix='YOHO-save')
        self.lock=Lock()
        self.futures={}
        self.revisions={}
        self.closed=False

    def submit(self, path, doc, view, revision, summary, checkpoint=False, ticket=None):
        path=str(path)
        def write():
            try:
                document=encode_document(doc) if self.revisions.get(path)!=revision else None
                saved=self.store.save(path,document,view,summary,checkpoint)
                self.revisions[path]=revision
                if not self.closed:self.saved.emit({'path':path,'ticket':ticket,'saved_ns':saved,'error':'','summary':summary})
                return saved
            except Exception as exc:
                if not self.closed:self.saved.emit({'path':path,'ticket':ticket,'saved_ns':0,'error':str(exc),'summary':summary})
                raise
        with self.lock:
            previous=self.futures.get(path)
            if previous is not None and not previous.done():previous.cancel()
            self.futures[path]=self.executor.submit(write)

    def flush(self, timeout=15):
        deadline=time.monotonic()+timeout
        with self.lock:futures=list(self.futures.values())
        for future in futures:
            if not future.cancelled():future.result(timeout=max(.01,deadline-time.monotonic()))

    def close(self):
        self.flush()
        self.closed=True
        self.executor.shutdown(wait=True,cancel_futures=False)
