"""Local-only error details, without audio contents or transcript text."""
import json
import traceback
from datetime import datetime, timezone
from .preferences import Preferences
from .domain import atomic_write
from . import __version__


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
