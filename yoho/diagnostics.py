"""Local-only error details, without audio contents or transcript text."""
import json
import traceback
from datetime import datetime, timezone
from .preferences import Preferences
from .domain import atomic_write
from . import __version__


def record_moss_speakers(data):
    try:
        path = Preferences.path().parent / 'logs' / 'last-moss-speakers.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps({'version': __version__, 'time': datetime.now(timezone.utc).isoformat(),
            'duration_s': data.get('duration'), 'complete': bool(data.get('complete')),
            'windows': data.get('moss_window_log', []), 'rows': data.get('moss_speaker_trace', {}),
            'boundary_checks': data.get('moss_boundary_checks', [])},
            ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError):
        pass


def record_error(exc, context):
    try:
        path=Preferences.path().parent/'logs'/'last-error.json'
        path.parent.mkdir(parents=True,exist_ok=True)
        atomic_write(path,json.dumps({'version':__version__,
            'time':datetime.now(timezone.utc).isoformat(),'options':context,
            'error_type':type(exc).__name__,'error':str(exc),
            'traceback':traceback.format_exc()},ensure_ascii=False,indent=2))
    except Exception:
        pass  # Diagnostics cannot obscure the original error.
