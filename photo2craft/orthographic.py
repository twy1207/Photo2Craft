"""Grid-aligned reference images and face coordinates for six-view review."""
from dataclasses import dataclass
from typing import Literal

import numpy as np
from PIL import Image, ImageColor

from .compile import COLORS
from .surfaces import exposed_levels, orthographic_hits

Direction = Literal['front', 'right', 'back', 'left', 'top', 'bottom']
CELL_PIXELS = 12
BACKGROUND_RGB = (24, 36, 48)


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


def mesh_texture_image(model, positions, shape, face, *, include_opacity=False):
    """Sample the visible GLB texture on the same axes as the block grid."""
    from trimesh.visual.color import uv_to_color

    material = getattr(model.visual, 'material', None)
    texture = getattr(material, 'baseColorTexture', None)
    uv = getattr(model.visual, 'uv', None)
    if texture is None or uv is None or not np.isfinite(uv).all():
        return None

    lateral = [face.up, face.across]
    size = shape[lateral] * CELL_PIXELS
    points = positions.copy()
    points[:, lateral] *= CELL_PIXELS
    for axis, limit, reverse in zip(lateral, size, (face.reverse_up, face.reverse_across)):
        if reverse:
            points[:, axis] = limit - points[:, axis]

    triangles = points[model.faces]
    texcoords = uv[model.faces]
    depths = np.full(int(np.prod(size)), np.inf)
    samples = np.zeros((len(depths), 2))
    for cells, depth, faces, u, v in orthographic_hits(triangles, size, lateral, face.axis):
        distance = -depth if face.high else depth
        keys = cells[:, 0] * size[1] + cells[:, 1]
        order = np.lexsort((distance, keys))
        _, first = np.unique(keys[order], return_index=True)
        selected = order[first]
        selected = selected[distance[selected] < depths[keys[selected]]]
        coordinates = texcoords[faces[selected]]
        depths[keys[selected]] = distance[selected]
        samples[keys[selected]] = (coordinates[:, 0] + u[selected, None] * (coordinates[:, 1] - coordinates[:, 0])
                                   + v[selected, None] * (coordinates[:, 2] - coordinates[:, 0]))

    visible = np.flatnonzero(np.isfinite(depths))
    pixels = np.full((len(depths), 3), BACKGROUND_RGB, dtype=np.uint8)
    texels = uv_to_color(samples[visible], texture)
    factor = getattr(material, 'baseColorFactor', None)
    if factor is not None:
        texels = np.rint(texels * (factor / 255)).astype(np.uint8)
    opaque = texels[:, 3] >= 128
    pixels[visible[opaque]] = texels[opaque, :3]
    image = Image.fromarray(pixels.reshape((*size, 3)))
    if include_opacity:
        mask = np.zeros(len(depths), dtype=bool)
        mask[visible] = opaque
        return image, mask.reshape(size)
    return image


def depth_image(depth, face, shape):
    values = face.screen(depth)
    finite = np.isfinite(values)
    rgb = np.full(values.shape + (3,), BACKGROUND_RGB, dtype=np.uint8)
    distance = shape[face.axis] - values[finite] if face.high else values[finite]
    light = np.rint(230 - 136 * np.clip(distance / shape[face.axis], 0, 1)).astype(np.uint8)
    rgb[finite] = light[:, None]
    return image_cells(rgb)


def blocks_image(occupied, materials, face):
    levels = face.visible_levels(occupied)
    rgb = np.full(levels.shape + (3,), BACKGROUND_RGB, dtype=np.uint8)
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
