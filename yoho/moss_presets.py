"""MOSS preset keys shared by the UI and inference process."""

MOSS_ONLY = 'moss-only'
MOSS_ONLY_MLX = 'moss-only-mlx'
MOSS_FULL_SPEAKERS = 'moss-full-speakers'
MOSS_ONLY_PRESETS = (MOSS_ONLY, MOSS_ONLY_MLX)
MOSS_MLX_PRESETS = ('moss-mlx', MOSS_ONLY_MLX)
MOSS_TORCH_PRESETS = ('moss', MOSS_ONLY, MOSS_FULL_SPEAKERS)
MOSS_AUDIT_PRESETS = ('moss', 'moss-mlx')
MOSS_PRESETS = (*MOSS_AUDIT_PRESETS, *MOSS_ONLY_PRESETS, MOSS_FULL_SPEAKERS)
