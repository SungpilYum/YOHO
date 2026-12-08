from dataclasses import dataclass, asdict, field, fields
import json
import re
from platformdirs import user_config_path
from .domain import atomic_write
from .moss_presets import MOSS_AUDIT_PRESETS, MOSS_FULL_SPEAKERS, MOSS_ONLY, MOSS_ONLY_MLX, MOSS_ONLY_PRESETS, MOSS_PRESETS
from .whisper_backend import PARALLEL_PRESET, WHISPER_PRESETS, parallel_preset_available

DEVELOPER_ENGINES = (*MOSS_AUDIT_PRESETS, MOSS_FULL_SPEAKERS, 'turbo')
LEGACY_INKS = {'light_ai': '#000000', 'light_user': '#1565c0',
               'dark_ai': '#e6edf3', 'dark_user': '#7db7ff'}


def default_engine():
    from .moss_mlx import offered
    return MOSS_ONLY_MLX if offered() else MOSS_ONLY


@dataclass
class Preferences:
    engine: str = field(default_factory=default_engine)
    language: str = "ko"
    hotwords: str = ""
    playback_rate: float = 1.0
    expressions: bool = False
    filler_parentheses: bool = False
    transcript_font_px: int = 16
    layout_density: str = 'compact'
    theme: str = 'light'
    light_ai: str = '#253349'
    light_user: str = '#205B99'
    dark_ai: str = '#DFE3EA'
    dark_user: str = '#9AC9FC'
    memory_policy: str = 'maximum'
    limit_speakers: bool = False
    developer_mode: bool = False
    general_engine: str | None = None
    dialogue_font: str = ''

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
            for name, legacy in LEGACY_INKS.items():
                value = getattr(p, name)
                if (not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value)
                        or ('ink_palette' not in data and value.lower() == legacy)):
                    setattr(p, name, getattr(defaults, name))
            if p.engine not in (*MOSS_PRESETS, *WHISPER_PRESETS) or p.language not in ('ko', 'en', ''):
                return cls()
            if not isinstance(p.hotwords, str) or p.playback_rate not in (.5, .75, 1., 1.25, 1.5, 2.):
                return cls()
            if type(p.expressions) is not bool or type(p.filler_parentheses) is not bool:
                return cls()
            if type(p.transcript_font_px) is not int or not 12 <= p.transcript_font_px <= 30:
                p.transcript_font_px = 16
            if not isinstance(p.dialogue_font, str):
                p.dialogue_font = ''
            # Old profiles saved 'standard' even if the user never chose a layout.
            if p.layout_density not in ('compact', 'spacious'):
                p.layout_density = defaults.layout_density
            p.memory_policy = defaults.memory_policy
            for name in ('limit_speakers', 'developer_mode'):
                if type(getattr(p, name)) is not bool:
                    setattr(p, name, False)
            parallel = parallel_preset_available()
            if p.general_engine != PARALLEL_PRESET or not parallel:
                p.general_engine = None
            if (p.engine in MOSS_ONLY_PRESETS or (p.engine == PARALLEL_PRESET and not parallel)):
                p.engine = defaults.engine
            elif p.engine in DEVELOPER_ENGINES and not p.developer_mode:
                p.engine = p.general_engine or defaults.engine
            elif p.engine == 'moss-mlx' and defaults.engine != MOSS_ONLY_MLX:
                p.engine = 'moss'
            if p.engine not in DEVELOPER_ENGINES:
                p.general_engine = None
            return p
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self):
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data['ink_palette'] = 'blue-black'
        data['engine_choice_saved'] = True
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))
