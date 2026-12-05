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
from .moss_presets import MOSS_MLX_PRESETS, MOSS_PRESETS


def configure_child():
    if os.environ.get('YOHO_VALIDATION_OFFLINE')=='1':
        import socket
        def blocked(*args,**kwargs):raise RuntimeError('Network blocked in release verification')
        socket.socket.connect=blocked;socket.create_connection=blocked
    parent=mp.parent_process()
    if parent is not None:
        def watch_parent():
            while True:
                import time
                time.sleep(1)
                if not parent.is_alive():
                    os._exit(74)  # Prior atomic snapshot remains usable; don't orphan model processes.
        threading.Thread(target=watch_parent,daemon=True).start()


def child(config, events, cancel, checkpoint, read_ack=None):
    configure_child()
    try:
        transcribe_job(config, events, cancel, checkpoint, read_ack=read_ack)
    finally:
        from .speaker_process import close_speaker_worker
        close_speaker_worker()


def publish_snapshot(checkpoint, doc, events, read_ack):
    try:
        atomic_write(Path(checkpoint), encode_document(doc))
    except PermissionError as error:
        if getattr(error, 'winerror', None) not in (5, 32, 33):
            raise
        raise RuntimeError('진행 파일을 교체할 수 없습니다. 파일을 사용 중인 다른 프로그램을 닫은 뒤 다시 시도하세요.') from error
    if read_ack is not None:
        read_ack.clear()
    events.put(('partial', None))
    # The GUI worker closes the file before acknowledging, even if rendering takes longer.
    if read_ack is not None and not read_ack.wait(15):
        raise TimeoutError('진행 파일 읽기 응답이 지연되었습니다.')


def transcribe_job(config, events, cancel, checkpoint, *, read_ack=None, report_cache=False,
                   prepared_device=None, embedding=None):
    from . import engine
    from .runtime import MPSExecutionError
    from .whisper_backend import WHISPER_PRESETS, WhisperAcceleratorError, release_accelerator

    current = config.get('resume')
    checkpoint = Path(checkpoint)
    has_published = False
    whisper_cpu_retry = False
    last_speaker_log = None

    def publish(doc):
        nonlocal has_published, last_speaker_log
        publish_snapshot(checkpoint, doc, events, read_ack)
        has_published = True
        data = doc.resume_data
        if data.get('moss_window_log'):
            marker = len(data['moss_window_log']), len(data.get('moss_boundary_checks', ())), bool(data.get('complete'))
            if marker != last_speaker_log:
                from .diagnostics import record_moss_speakers

                record_moss_speakers(data)
                last_speaker_log = marker
    try:
        if config.get('range_review'):
            from .range_review import retranscribe
            doc = retranscribe(config, cancel, lambda v: events.put(('status', v)))
            publish(doc)
            events.put(('result', None))
            return
        for attempt in range(3):
            failed_whisper_device = None
            try:
                doc=engine.transcribe_session(Path(config['audio']),key=config['key'],language=config['language'],
                    num_speakers=config['num_speakers'],hotwords=config['hotwords'],expressions=config['expressions'],
                    status=lambda v:events.put(('status',v)),progress=lambda v:events.put(('progress',v)),
                    speaker_progress=lambda stage, value: events.put(('speaker_progress', (stage, value))),
                    execution=lambda *value: events.put(('execution', value)),
                    whisper_device='cpu' if whisper_cpu_retry else prepared_device if config['key'] in WHISPER_PRESETS else None,
                    cancel=cancel,partial=publish,**({'resume':current} if current and current.resume_data else {}),
                    embedding=embedding,
                    **{key: config[key] for key in ('memory_policy', 'window_limit', 'speaker_policy') if key in config})
                publish(doc)
                info = None
                if report_cache:
                    from .runtime import cache_stats
                    info = {'moss_model_loads': sum(count for key, count in cache_stats().items()
                                                   if isinstance(key, tuple) and key[0] in ('moss', 'moss-mlx'))}
                    if embedding is not None:
                        info.update(er_starts=embedding.starts, er_submissions=embedding.submissions)
                events.put(('result', info))
                return
            except WhisperAcceleratorError as error:
                if whisper_cpu_retry:
                    raise
                whisper_cpu_retry = True
                failed_whisper_device = error.device
            except Exception as exc:
                if config['key'] in MOSS_MLX_PRESETS or 'memory_policy' in config and config['key'] in MOSS_PRESETS:
                    raise
                mps_error = isinstance(exc, MPSExecutionError)
                keep_gpu = os.environ.get('YOHO_SPEAKER_PROVIDER') in ('cuda', 'coreml')
                if attempt == (1 if keep_gpu else 2) or not (mps_error or isinstance(exc, MemoryError) or 'out of memory' in str(exc).lower()):
                    raise
            # Leave the exception scope before releasing model references held by its traceback.
            if has_published:
                current = decode_document(checkpoint.read_text(encoding='utf-8'))
            if report_cache:
                events.put(('model_invalidated', None))
            if failed_whisper_device:
                release_accelerator(failed_whisper_device)
                events.put(('status', 'Whisper GPU 실행에 실패해 저장된 위치부터 CPU로 이어서 처리합니다…'))
                continue
            from .runtime import clear_models
            clear_models()
            os.environ['YOHO_MOSS_BATCH_SIZE'] = '1'
            if not keep_gpu and (mps_error or attempt == 1):
                os.environ['YOHO_DEVICE'] = 'cpu'
            if mps_error and not keep_gpu:
                events.put(('status', 'Apple GPU에서 처리를 계속할 수 없어 저장된 지점부터 CPU로 이어서 처리합니다…'))
            else:
                target = 'CPU로' if attempt == 1 else '작은 처리 묶음으로'
                events.put(('status', f'메모리 부족 · 완료된 구간은 보관하고 {target} 재시도합니다.'))
    except engine.Cancelled:
        events.put(('cancelled',None))
    except Exception as exc:
        events.put(('error',f'{type(exc).__name__}: {exc} · 저장된 대사는 복구할 수 있습니다.'))


class TranscriptionWorker(Worker):
    def __init__(self, config, checkpoint, parent=None, target=child, service=None, command='transcribe'):
        super().__init__(None,parent,context={'operation':'transcription_process'})
        self.config=deepcopy(config);self.checkpoint=str(checkpoint)
        self.process=None
        self.target=target
        self.service=service
        self.command=command
        self.job_info = None

    def run(self):
        import time
        service = self.service
        events = process = None
        read_ack = None
        stopped=False;cancelled_at=None;forced=False
        try:
            if service is None:
                context=mp.get_context('spawn');events=context.Queue(maxsize=4);cancel=context.Event()
                args = (self.config, events, cancel, self.checkpoint)
                if self.target is child:
                    read_ack = context.Event()
                    args += (read_ack,)
                process=context.Process(target=self.target,args=args)
                process.start()
            else:
                service.send(self.command, (self.config, self.checkpoint))
                process, events, cancel = service.process, service.events, service.cancel
                read_ack = service.read_ack
            self.process=process
            while True:
                if self.cancel.is_set():
                    cancel.set()
                    if cancelled_at is None:cancelled_at=time.monotonic()
                    elif time.monotonic()-cancelled_at>15:
                        forced=True;process.terminate();self.cancelled.emit();stopped=True;break
                try:kind,value=events.get(timeout=.1)
                except queue.Empty:
                    if not process.is_alive():break
                    continue
                if kind in ('result','error','cancelled'):stopped=True
                if kind in ('partial','result'):
                    if kind == 'result':
                        self.job_info = value
                    contents = Path(self.checkpoint).read_text(encoding='utf-8')
                    if kind == 'partial' and read_ack is not None:
                        read_ack.set()
                    value = decode_document(contents)
                if kind in ('speaker_progress', 'execution'):
                    getattr(self, kind).emit(*value)
                elif kind == 'cancelled':
                    self.cancelled.emit()
                elif kind == 'model_invalidated':
                    service.prepared_key = None
                else:
                    getattr(self,kind).emit(value)
                if stopped:break
            if service is None:
                process.join(timeout=3)
                if process.is_alive():process.terminate();process.join(timeout=3)
            if not stopped:
                self.error.emit(f'전사 프로세스가 종료됐습니다 (코드 {process.exitcode}). 저장된 결과는 유지됩니다. 전사 이어서를 선택하세요.')
        except Exception as exc:
            self.error.emit(str(exc))
        finally:
            if service is not None:
                if forced or not stopped or not process.is_alive():
                    service.close(force=True)
            else:
                if process is not None and process.pid and process.is_alive():process.terminate();process.join(timeout=3)
                if events is not None:events.close();events.cancel_join_thread()
