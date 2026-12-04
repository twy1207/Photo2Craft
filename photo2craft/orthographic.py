"""Grid-aligned reference images and face coordinates for six-view review."""
from dataclasses import dataclass
from typing import Literal

import numpy as np
from PIL import Image, ImageColor

from .compile import COLORS
from .surfaces import exposed_levels

Direction = Literal['front', 'right', 'back', 'left', 'top', 'bottom']
CELL_PIXELS = 12


@dataclass(frozen=True)
class Face:
    axis: int
    high: bool
    across: int
    up: int
    reverse_across: bool = False
    reverse_up: bool = True

    def screen(self, lateral):
        axes = [i for i in range(3) if i != self.axis]
        screen = lateral if axes == [self.up, self.across] else lateral.swapaxes(0, 1)
        return screen[::-1 if self.reverse_up else 1, ::-1 if self.reverse_across else 1]

    def cells(self, rows, cols, depth, size):
        points = np.empty((len(rows), 3), dtype=int)
        points[:, self.axis] = depth
        points[:, self.across] = size[self.across] - 1 - cols if self.reverse_across else cols
        points[:, self.up] = size[self.up] - 1 - rows if self.reverse_up else rows
        return points

    def visible_levels(self, occupied):
        return self.screen(exposed_levels(occupied, self.axis, int(self.high)))

    def layer_support(self, occupied, level):
        """Map each cell to a nearby exposed block, preferring the nominated wall."""
        sign = 1 if self.high else -1
        rays = np.moveaxis(occupied, self.axis, -1)
        support = np.full(rays.shape[:2], -1, dtype=int)
        for offset in (0, -sign, -2 * sign, sign):
            depth = level + offset
            if not 0 <= depth < rays.shape[-1]:
                continue
            neighbor = depth + sign
            visible = rays[..., depth]
            if 0 <= neighbor < rays.shape[-1]:
                visible = visible & ~rays[..., neighbor]
            support[(support < 0) & visible] = depth
        return self.screen(support)

    def wall_candidates(self, occupied):
        levels = self.visible_levels(occupied)
        height, width = levels.shape
        candidates = []
        for level in range(occupied.shape[self.axis]):
            y, x = np.nonzero(levels == level)
            if len(x) < 12 or np.ptp(x) < 2 or np.ptp(y) < 2:
                continue
            bounds = np.array([x.min()/width, y.min()/height, (x.max()+1)/width, (y.max()+1)/height])
            candidates.append({'depth': level, 'visible_cells': len(x),
                               'bounds_xyxy': np.rint(1000 * bounds).astype(int).tolist()})
        return sorted(candidates, key=lambda item: -item['visible_cells'])[:8]


FACES = {
    'front': Face(2, False, 0, 1),
    'right': Face(0, True, 2, 1),
    'back': Face(2, True, 0, 1, reverse_across=True),
    'left': Face(0, False, 2, 1, reverse_across=True),
    'top': Face(1, True, 0, 2, reverse_up=False),
    'bottom': Face(1, False, 0, 2, reverse_up=False),
}
FACADES = tuple(name for name, face in FACES.items() if face.axis != 1)


def depth_image(depth, face, shape):
    values = face.screen(depth)
    finite = np.isfinite(values)
    rgb = np.full(values.shape + (3,), (24, 36, 48), dtype=np.uint8)
    distance = shape[face.axis] - values[finite] if face.high else values[finite]
    light = np.rint(230 - 136 * np.clip(distance / shape[face.axis], 0, 1)).astype(np.uint8)
    rgb[finite] = light[:, None]
    return image_cells(rgb)


def blocks_image(occupied, materials, face):
    levels = face.visible_levels(occupied)
    rgb = np.full(levels.shape + (3,), (24, 36, 48), dtype=np.uint8)
    rows, cols = np.nonzero(levels >= 0)
    if len(rows):
        cells = face.cells(rows, cols, levels[rows, cols], occupied.shape)
        names = materials[tuple(cells.T)]
        for name in np.unique(names):
            selected = names == name
            rgb[rows[selected], cols[selected]] = ImageColor.getrgb(COLORS[str(name)])
    return image_cells(rgb)


def image_cells(rgb):
    height, width = rgb.shape[:2]
    return Image.fromarray(rgb).resize((width * CELL_PIXELS, height * CELL_PIXELS), Image.Resampling.NEAREST)
