import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from yoho.workspace_check import exercise


def test_real_gui_crash_restores_uncommitted_draft_and_last_cell(tmp_path):
    import wave
    audio=tmp_path/'synthetic.wav'
    with wave.open(str(audio),'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(16000)
        stream.writeframes(b'\0\0'*16000*10)
    result=exercise(audio,tmp_path/'result.json')
    assert result['ok'] and result['forced_app_exit'] and result['forced_exit_code'] != 0
    assert result['recovered_transcript_visible'] and result['saved_speakers_visible'] and result['resume_button_visible']
    assert result['draft_and_cursor_restored'] and result['cell_restored']
    assert result['work_history']==2 and result['playback_restored_without_autoplay']
