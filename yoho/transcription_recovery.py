"""Bounded, offline recovery for invalid MOSS output; never the default path."""
import os


class WindowOutputError(RuntimeError):
    pass


def recover_window(samples, language, hotwords, turns, cancel):
    from .engine import check_cancel, model_path, ready
    from .runtime import cached_model
    from .diarization import attribute_segment
    from faster_whisper import WhisperModel
    check_cancel(cancel)
    if not ready('turbo'):
        raise WindowOutputError('동봉된 보조 전사 모델을 읽을 수 없습니다. YOHO를 다시 설치해 주세요.')
    model=cached_model('whisper',lambda:WhisperModel(str(model_path('turbo')),device='cpu',compute_type='int8',
        cpu_threads=min(8,os.cpu_count() or 4),local_files_only=True))
    check_cancel(cancel)
    segments,_=model.transcribe(samples,language=language or None,beam_size=5,vad_filter=True,
        vad_parameters={'min_silence_duration_ms':400},word_timestamps=True,
        condition_on_previous_text=False,hotwords=hotwords or None)
    parts=[]
    for segment in segments:
        check_cancel(cancel)
        parts.extend(attribute_segment(segment,turns))
    check_cancel(cancel)
    if not parts:
        raise WindowOutputError('이 음성 구간의 전사를 복구하지 못했습니다. 앞서 완성된 구간은 유지됩니다.')
    return parts
