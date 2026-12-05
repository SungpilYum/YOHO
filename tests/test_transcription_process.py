import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from threading import Event
from PySide6.QtWidgets import QApplication
from yoho.transcription_process import TranscriptionWorker,child
from yoho.domain import Transcript,Segment,atomic_write
from yoho.workspace import encode_document,decode_document
import pytest


def crash_target(config,events,cancel,checkpoint):
    doc=Transcript(config['audio'],[Segment(0,2,'강제 종료 전 결과','A')],resume_data={'until':2})
    atomic_write(Path(checkpoint),encode_document(doc))
    os._exit(57)


def test_actual_child_death_leaves_disk_checkpoint_and_gui_alive(tmp_path):
    app=QApplication.instance() or QApplication([])
    path=tmp_path/'progress.json';errors=[]
    worker=TranscriptionWorker({'audio':'a.wav'},path,target=crash_target)
    worker.error.connect(errors.append);worker.start()
    deadline=time.monotonic()+15
    while worker.isRunning() and time.monotonic()<deadline:app.processEvents();time.sleep(.02)
    assert worker.wait(1000)
    app.processEvents()
    assert errors and '57' in errors[0]
    assert decode_document(path.read_text(encoding='utf-8')).segments[0].text=='강제 종료 전 결과'


@pytest.mark.skipif(os.name != 'nt', reason='Windows replacement of an open file')
def test_windows_checkpoint_retries_only_a_temporary_lock(tmp_path, monkeypatch):
    checkpoint = tmp_path / 'file.yoho.progress.json'
    atomic_write(checkpoint, 'previous checkpoint')
    replace = os.replace
    denied = Event()

    def observe_denial(source, destination):
        try:
            replace(source, destination)
        except PermissionError as error:
            assert error.winerror in (5, 32, 33)
            denied.set()
            raise

    monkeypatch.setattr(os, 'replace', observe_denial)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with checkpoint.open('r', encoding='utf-8') as reader:
            retry = pool.submit(atomic_write, checkpoint, 'next checkpoint')
            assert denied.wait(5)
            assert reader.read() == 'previous checkpoint'
        retry.result(timeout=5)
    assert checkpoint.read_text(encoding='utf-8') == 'next checkpoint'

    with checkpoint.open('r', encoding='utf-8') as reader:
        with pytest.raises(PermissionError, match='WinError'):
            atomic_write(checkpoint, 'failed checkpoint')
        assert reader.read() == 'next checkpoint'


def test_memory_retry_is_disk_first_and_changes_batch_then_cpu(tmp_path,monkeypatch):
    from yoho import engine,runtime
    monkeypatch.setenv('YOHO_DEVICE','auto');monkeypatch.setenv('YOHO_MOSS_BATCH_SIZE','2')
    monkeypatch.setattr(runtime,'clear_models',lambda:None)
    calls=[];path=tmp_path/'p.json';events=Queue()
    doc=Transcript('a',[Segment(0,1,'AI','A')],resume_data={'until':1})
    def run(*args,**kwargs):
        calls.append((os.environ.get('YOHO_MOSS_BATCH_SIZE'),os.environ.get('YOHO_DEVICE'),kwargs.get('resume')))
        kwargs['partial'](doc)
        assert path.exists()
        if len(calls)<3:raise MemoryError('out of memory')
        return doc
    monkeypatch.setattr(engine,'transcribe_session',run)
    child({'audio':'a','key':'moss','language':'ko','num_speakers':2,'hotwords':'','expressions':False},events,Event(),str(path))
    assert calls[0][:2]==('2','auto') and calls[1][:2]==('1','auto') and calls[2][:2]==('1','cpu')
    assert calls[1][2].resume_data['until']==1
    kinds=[]
    while not events.empty():kinds.append(events.get()[0])
    assert 'result' in kinds and 'error' not in kinds


def test_moss_speaker_log_contains_raw_and_linked_ids_without_dialogue(tmp_path, monkeypatch):
    import json
    from yoho import engine
    from yoho.preferences import Preferences
    from yoho.transcription_process import transcribe_job

    monkeypatch.setattr(Preferences, 'path', staticmethod(lambda: tmp_path / 'preferences.json'))
    row = Segment(0, 2, '사용자 대화는 기록하지 않음', 'A')
    trace = {'start_s': 0, 'end_s': 2, 'raw': 'S02', 'linked': 'A'}
    boundary_check = {'groups': ['확인 · 12.0/A'], 'aliases': {'확인 · 12.0/A': 'A'}, 'outcome': 'linked'}
    doc = Transcript('개인 녹음.wav', [row], resume_data={'complete': True, 'duration': 2,
        'moss_window_log': [{'window_s': [0, 2], 'retries': []}], 'moss_speaker_trace': {row.id: trace},
        'moss_boundary_checks': [boundary_check]})
    monkeypatch.setattr(engine, 'transcribe_session', lambda *args, **kwargs: doc)
    config = {'audio': '개인 녹음.wav', 'key': 'moss-only', 'language': 'ko', 'num_speakers': 2,
              'hotwords': '', 'expressions': False, 'memory_policy': 'stable'}
    transcribe_job(config, Queue(), Event(), tmp_path / 'progress.json')
    contents = (tmp_path / 'logs' / 'last-moss-speakers.json').read_text(encoding='utf-8')
    record = json.loads(contents)
    assert record['rows'][row.id] == trace and record['boundary_checks'] == [boundary_check]
    assert row.text not in contents and doc.audio_path not in contents


def test_mps_operation_failure_retries_on_cpu_from_saved_window(tmp_path, monkeypatch):
    from yoho import engine, runtime

    monkeypatch.setenv('YOHO_DEVICE', 'auto')
    monkeypatch.setenv('YOHO_MOSS_BATCH_SIZE', '1')
    monkeypatch.setattr(runtime, 'clear_models', lambda: None)
    path = tmp_path / 'progress.json'
    events = Queue()
    doc = Transcript('a', [Segment(0, 1, '완료된 구간', 'A')], resume_data={'completed': [0]})
    calls = []

    def run(*args, **kwargs):
        device = os.environ['YOHO_DEVICE']
        calls.append(device)
        if device == 'auto':
            kwargs['partial'](doc)
            with runtime.accelerator_call('mps'):
                raise NotImplementedError('an operation is unavailable on MPS')
        assert device == 'cpu' and kwargs['resume'].resume_data['completed'] == [0]
        assert decode_document(path.read_text(encoding='utf-8')).segments[0].text == '완료된 구간'
        return doc

    monkeypatch.setattr(engine, 'transcribe_session', run)
    config = dict(audio='a', key='moss', language='ko', num_speakers=2, hotwords='', expressions=False)
    child(config, events, Event(), str(path))
    assert calls == ['auto', 'cpu']
    assert [kind for kind, _ in list(events.queue)].count('result') == 1
    assert not any(kind == 'error' for kind, _ in list(events.queue))


def test_whisper_gpu_failure_releases_model_and_resumes_cpu(tmp_path, monkeypatch):
    from yoho import engine, whisper_backend

    path = tmp_path / 'whisper.progress.json'
    events, calls = Queue(), []
    doc = Transcript('a', [Segment(0, 1, '완료된 대사', 'A')], resume_data={'until': 1})
    monkeypatch.setattr(whisper_backend, 'release_accelerator', lambda device: calls.append(device))

    def transcribe(*args, **kwargs):
        if kwargs['whisper_device'] is None:
            kwargs['partial'](doc)
            raise whisper_backend.WhisperAcceleratorError('CUDA stopped', 'cuda')
        calls.append(kwargs['whisper_device'])
        assert kwargs['resume'].segments[0].id == doc.segments[0].id
        return doc

    monkeypatch.setattr(engine, 'transcribe_session', transcribe)
    config = dict(audio='a', key='turbo', language='ko', num_speakers=2, hotwords='', expressions=False)
    child(config, events, Event(), str(path))
    assert calls == ['cuda', 'cpu']
    assert list(events.queue)[-1][0] == 'result'


def test_native_metal_index_error_reports_an_accelerator_error():
    from yoho.whisper_backend import WhisperAcceleratorError, segments

    class FailingModel:
        def transcribe(self, *_args, **_kwargs):
            raise IndexError('vector')

    with pytest.raises(WhisperAcceleratorError) as error:
        list(segments(FailingModel(), 'mps', [], 'ko', '', Event()))
    assert error.value.device == 'mps'
