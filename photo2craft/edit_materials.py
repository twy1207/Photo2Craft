"""Building materials available for editing and Java export."""

from .compile import COLORS


EDIT_COLORS = {
    **COLORS,
    'birch_planks': '#c8b77a',
    'spruce_planks': '#7a5a34',
    'smooth_stone': '#a3a3a3',
    'calcite': '#d9dbd7',
    'smooth_quartz': '#eee6de',
    'deepslate_bricks': '#414141',
    'mud_bricks': '#957150',
    'terracotta': '#985d43',
    'white_terracotta': '#d2b1a1',
    'light_gray_terracotta': '#876b62',
    'gray_terracotta': '#3a2a24',
    'red_terracotta': '#8e3d2f',
    'brown_terracotta': '#4d3324',
}

# Dark to light, with related materials and comparable hues within each group.
# Glass, foliage and materials without a suitable companion are left out.
BRIGHTNESS_GROUPS = (
    ('black_concrete', 'gray_concrete', 'light_gray_concrete', 'white_concrete'),
    ('dark_oak_planks', 'spruce_planks', 'oak_planks', 'birch_planks'),
    ('stone', 'polished_andesite', 'smooth_stone'),
    ('calcite', 'smooth_quartz'),
    ('deepslate_tiles', 'deepslate_bricks', 'polished_deepslate'),
    ('bricks', 'mud_bricks'),
    ('gray_terracotta', 'light_gray_terracotta', 'white_terracotta'),
    ('brown_terracotta', 'red_terracotta', 'terracotta'),
)

VIEWER_COLORS = {f'minecraft:{name}': color for name, color in EDIT_COLORS.items()}
VIEWER_BRIGHTNESS = tuple(tuple(f'minecraft:{name}' for name in group) for group in BRIGHTNESS_GROUPS)
