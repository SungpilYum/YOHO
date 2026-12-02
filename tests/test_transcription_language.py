from threading import Event
from types import SimpleNamespace
import pytest
from yoho.domain import Segment
from yoho.moss import DEFAULT_PROMPT, transcription_prompt
from yoho.transcription_language import repair_korean_output, audio_is_korean


def test_korean_prompts_require_hangul_but_keep_other_defaults():
    assert '한글' in transcription_prompt('ko')
    assert '不要翻译成英语' in transcription_prompt('ko')
    assert transcription_prompt('') == DEFAULT_PROMPT
    assert transcription_prompt('en') == DEFAULT_PROMPT+' Language: English.'
    assert 'exactly 2 speakers' in transcription_prompt('ko',2,'치료')
    assert '치료' in transcription_prompt('ko',2,'치료',repair=True)


def test_translated_korean_is_retried_before_publication():
    wrong=[Segment(0,1,'I have been feeling very tired lately.')]
    correct=[Segment(0,1,'요즘 너무 피곤해요.')]
    calls=[]
    result=repair_korean_output(wrong,[],lambda: calls.append('retry') or correct,
        lambda _:None,Event(),verify=lambda *_:True)
    assert result==correct and calls==['retry']


def test_real_english_quotes_and_korean_do_not_get_overwritten():
    english=[Segment(0,1,'How are you doing today?')]
    korean=[Segment(0,1,'요즘 AI 연구를 해요.')]
    def unexpected(*args): raise AssertionError('unnecessary retry')
    assert repair_korean_output(english,[],unexpected,lambda _:None,Event(),verify=lambda *_:False)==english
    assert repair_korean_output(korean,[],unexpected,lambda _:None,Event(),verify=unexpected)==korean


def test_unrepaired_translation_is_not_committed():
    wrong=[Segment(0,1,'I have been feeling very tired lately.')]
    with pytest.raises(RuntimeError,match='한국어 원문'):
        repair_korean_output(wrong,[],lambda:wrong,lambda _:None,Event(),verify=lambda *_:True)


def test_missing_speaker_format_retries_and_preserves_original_spans():
    recovered=[Segment(1.2,3.4,'그렇군요.','S01')]
    assert repair_korean_output([],[],lambda:recovered,lambda _:None,Event())==recovered


def test_acoustic_verification_uses_sensevoice_language_tag(monkeypatch):
    import yoho.runtime
    import numpy as np
    class Recognizer:
        def create_stream(self):
            return SimpleNamespace(result=SimpleNamespace(lang='<|ko|>'),accept_waveform=lambda *_:None)
        def decode_stream(self,stream): pass
    monkeypatch.setattr(yoho.runtime,'cached_model',lambda *_:Recognizer())
    assert audio_is_korean(np.zeros(16000,dtype=np.float32),Event())
