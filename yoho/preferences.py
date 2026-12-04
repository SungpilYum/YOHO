from dataclasses import dataclass, asdict, field, fields
import json
import re
from platformdirs import user_config_path
from .domain import atomic_write


def default_engine():
    from .moss_mlx import offered
    return 'moss-mlx' if offered() else 'moss'


@dataclass
class Preferences:
    engine: str = field(default_factory=default_engine)
    language: str = "ko"
    hotwords: str = ""
    playback_rate: float = 1.0
    expressions: bool = False
    filler_parentheses: bool = False
    transcript_font_px: int = 16
    layout_density: str = 'standard'
    theme: str = 'light'
    light_ai: str = '#000000'
    light_user: str = '#1565c0'
    dark_ai: str = '#e6edf3'
    dark_user: str = '#7db7ff'
    memory_policy: str = 'stable'
    limit_speakers: bool = False
    developer_mode: bool = False

    @staticmethod
    def path():
        return user_config_path("YOHO", appauthor=False) / "preferences.json"

    @classmethod
    def load(cls):
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
            p = cls(**{f.name: data[f.name] for f in fields(cls) if f.name in data})
            if p.theme not in ('light','dark'):p.theme='light'
            defaults=cls()
            if p.engine == 'moss' and defaults.engine == 'moss-mlx' and not data.get('engine_choice_saved'):
                p.engine = defaults.engine
            if p.engine == 'moss-mlx' and defaults.engine != 'moss-mlx':
                p.engine = defaults.engine
            for name in ('light_ai','light_user','dark_ai','dark_user'):
                if not isinstance(getattr(p,name),str) or not re.fullmatch(r'#[0-9a-fA-F]{6}',getattr(p,name)):
                    setattr(p,name,getattr(defaults,name))
            if p.engine not in ('moss', 'moss-mlx', 'turbo') or p.language not in ('ko', 'en', ''):
                return cls()
            if not isinstance(p.hotwords, str) or p.playback_rate not in (.5, .75, 1., 1.25, 1.5, 2.):
                return cls()
            if type(p.expressions) is not bool or type(p.filler_parentheses) is not bool:
                return cls()
            if type(p.transcript_font_px) is not int or not 12 <= p.transcript_font_px <= 30:
                p.transcript_font_px = 16
            if p.layout_density not in ('standard', 'compact'):
                p.layout_density = 'standard'
            if p.memory_policy not in ('stable', 'maximum'):
                p.memory_policy = 'stable'
            for name in ('limit_speakers', 'developer_mode'):
                if type(getattr(p, name)) is not bool:
                    setattr(p, name, False)
            return p
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self):
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data['engine_choice_saved'] = True
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
