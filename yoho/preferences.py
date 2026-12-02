from dataclasses import dataclass, asdict, fields
import json
from platformdirs import user_config_path
from .domain import atomic_write


@dataclass
class Preferences:
    engine: str = "moss"
    language: str = "ko"
    hotwords: str = ""
    playback_rate: float = 1.0
    expressions: bool = False
    filler_parentheses: bool = False
    transcript_font_px: int = 16

    @staticmethod
    def path():
        return user_config_path("YOHO", appauthor=False) / "preferences.json"

    @classmethod
    def load(cls):
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
            p = cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})
            if p.engine not in ("moss", "turbo") or p.language not in ("ko", "en", ""):
                return cls()
            if not isinstance(p.hotwords, str) or p.playback_rate not in (.5, .75, 1., 1.25, 1.5, 2.):
                return cls()
            if type(p.expressions) is not bool or type(p.filler_parentheses) is not bool:
                return cls()
            if type(p.transcript_font_px) is not int or not 12 <= p.transcript_font_px <= 30:
                p.transcript_font_px = 16
            return p
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self):
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, json.dumps(asdict(self), ensure_ascii=False, indent=2))
