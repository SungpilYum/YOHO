"""Keep transcription in the selected spoken language, without translating it."""
import re
from .transcription_recovery import WindowOutputError


def language_instruction(language):
    if language == 'ko':
        return (' 音频语言为韩语（Korean）。韩语语音必须用韩文（한글）逐字转写。'
                '不要翻译成英语，不要用拉丁字母音译。保留音频中实际说出的外语词。')
    if language == 'en':
        return ' Language: English.'
    return ''


def looks_like_english_only(parts):
    return looks_like_english(' '.join(part.text for part in parts))


def looks_like_english(text):
    return not re.search(r'[가-힣ㄱ-ㅎㅏ-ㅣ]',text) and len(re.findall(r'[A-Za-z]',text)) >= 12 and len(re.findall(r'[A-Za-z]+',text)) >= 3


def audio_is_korean(samples, cancel):
    """Verify suspicious English output acoustically; genuine English stays valid.

    Only runs on a mismatch candidate and reuses the already bundled SenseVoice
    cache. It does not change expression analysis or its annotations.
    """
    import os
    import sherpa_onnx
    from .engine import check_cancel
    from .expressions import model_paths, tag_name
    from .runtime import cached_model
    check_cancel(cancel)
    path,_=model_paths()
    recognizer=cached_model(('sensevoice',str(path)),lambda: sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(path/'model.int8.onnx'),tokens=str(path/'tokens.txt'),
        num_threads=min(4,os.cpu_count() or 1),provider='cpu',language='auto',use_itn=False))
    for offset in range(0,len(samples),16*16000):
        check_cancel(cancel)
        chunk=samples[offset:offset+16*16000]
        if len(chunk)<2560:
            continue
        stream=recognizer.create_stream()
        stream.accept_waveform(16000,chunk)
        recognizer.decode_stream(stream)
        check_cancel(cancel)
        if tag_name(getattr(stream.result,'lang','')).lower() in ('ko','korean'):
            return True
    return False


def repair_korean_output(parts, samples, retry, status, cancel, verify=None):
    if parts and not looks_like_english_only(parts):
        return parts
    if parts:
        status('한국어 출력 확인 중…')
        if not (verify or audio_is_korean)(samples,cancel):
            return parts
    status('한국어 원문으로 해당 구간을 다시 전사하는 중…')
    repaired=retry()
    if not repaired or looks_like_english_only(repaired):
        raise WindowOutputError('한국어 원문 전사를 확인하지 못했습니다. 해당 구간의 결과는 확정하지 않았습니다. 원음을 확인한 뒤 다시 시도해 주세요.')
    return repaired
