"""Crash-isolated ASR with disk-first snapshots; GUI owns the user's work file."""
from copy import deepcopy
from pathlib import Path
import multiprocessing as mp
import os
import queue
import threading
from .worker import Worker
from .workspace import encode_document,decode_document
from .domain import atomic_write


def child(config, events, cancel, checkpoint):
    if os.environ.get('YOHO_VALIDATION_OFFLINE')=='1':
        import socket
        def blocked(*args,**kwargs):raise RuntimeError('Network blocked in release verification')
        socket.socket.connect=blocked;socket.create_connection=blocked
    from . import engine
    from .runtime import MPSExecutionError
    parent=mp.parent_process()
    if parent is not None:
        def watch_parent():
            while not cancel.wait(1):
                if not parent.is_alive():
                    os._exit(74)  # Prior atomic snapshot remains usable; don't orphan model processes.
        threading.Thread(target=watch_parent,daemon=True).start()
    current=config.pop('resume',None)
    def publish(doc):
        nonlocal current
        current=deepcopy(doc)
        atomic_write(Path(checkpoint),encode_document(doc))
        events.put(('partial',None))
    try:
        for attempt in range(3):
            try:
                doc=engine.transcribe_session(Path(config['audio']),key=config['key'],language=config['language'],
                    num_speakers=config['num_speakers'],hotwords=config['hotwords'],expressions=config['expressions'],
                    status=lambda v:events.put(('status',v)),progress=lambda v:events.put(('progress',v)),
                    cancel=cancel,partial=publish,**({'resume':current} if current and current.resume_data else {}))
                publish(doc);events.put(('result',None));return
            except Exception as exc:
                mps_error = isinstance(exc, MPSExecutionError)
                if attempt == 2 or not (mps_error or isinstance(exc, MemoryError) or 'out of memory' in str(exc).lower()):
                    raise
            # Leave the exception scope before releasing model references held by its traceback.
            from .runtime import clear_models
            clear_models()
            os.environ['YOHO_MOSS_BATCH_SIZE'] = '1'
            if mps_error or attempt == 1:
                os.environ['YOHO_DEVICE'] = 'cpu'
            if mps_error:
                events.put(('status', 'Apple GPU에서 처리를 계속할 수 없어 저장된 지점부터 CPU로 이어서 처리합니다…'))
            else:
                target = 'CPU로' if attempt == 1 else '작은 처리 묶음으로'
                events.put(('status', f'메모리 부족 · 완료된 구간은 보관하고 {target} 재시도합니다.'))
    except engine.Cancelled:
        events.put(('cancelled',None))
    except Exception as exc:
        events.put(('error',f'{type(exc).__name__}: {exc} · 저장된 구간부터 다시 이어서 처리할 수 있습니다.'))
    finally:
        from .speaker_process import close_speaker_worker
        close_speaker_worker()


class TranscriptionWorker(Worker):
    def __init__(self, config, checkpoint, parent=None, target=child):
        super().__init__(None,parent,context={'operation':'transcription_process'})
        self.config=deepcopy(config);self.checkpoint=str(checkpoint)
        self.process=None
        self.target=target

    def run(self):
        import time
        context=mp.get_context('spawn');events=context.Queue(maxsize=4);cancel=context.Event()
        process=context.Process(target=self.target,args=(self.config,events,cancel,self.checkpoint))
        self.process=process
        stopped=False;cancelled_at=None
        try:
            process.start()
            while True:
                if self.cancel.is_set():
                    cancel.set()
                    if cancelled_at is None:cancelled_at=time.monotonic()
                    elif time.monotonic()-cancelled_at>15:
                        process.terminate();self.cancelled.emit();stopped=True;break
                try:kind,value=events.get(timeout=.1)
                except queue.Empty:
                    if not process.is_alive():break
                    continue
                if kind in ('result','error','cancelled'):stopped=True
                if kind in ('partial','result'):
                    value=decode_document(Path(self.checkpoint).read_text(encoding='utf-8'))
                getattr(self,kind).emit() if kind=='cancelled' else getattr(self,kind).emit(value)
                if stopped:break
            process.join(timeout=3)
            if process.is_alive():process.terminate();process.join(timeout=3)
            if not stopped:
                self.error.emit(f'전사 프로세스가 종료됐습니다 (코드 {process.exitcode}). 저장된 결과는 유지됩니다. 전사 이어서를 선택하세요.')
        except Exception as exc:
            self.error.emit(str(exc))
        finally:
            if process.pid and process.is_alive():process.terminate();process.join(timeout=3)
            events.close();events.cancel_join_thread()
